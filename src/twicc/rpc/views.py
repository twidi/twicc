"""Async Django views for the /rpc/ API: dispatch, index, openapi."""

from __future__ import annotations

import asyncio
import logging

import orjson
from django.db import close_old_connections
from django.http import HttpRequest, HttpResponse

from twicc.blocking_waits import COMMAND_WAITS, REPLY_WAITS, WaitPool
from twicc.core.services.attachments.inline import INLINE_MAX_REQUEST_BYTES
from twicc.log_redaction import redact_for_log
from twicc.request_origin import origin_scope, rpc_origin
from twicc.rpc.generator import build_registry, render_argv
from twicc.rpc.invoker import invoke
from twicc.rpc.permissions import RPC_SCOPE_FULL, RPC_SCOPE_READ, cookie_scope_allows

# Child of the ``twicc`` logger, so it inherits the file handler
# (backend.log) — unlike ``django.request``, which is not wired to it.
logger = logging.getLogger(__name__)

# Returned (403) when a cookie-authenticated (read-scope) caller tries a command
# that is not in the read-only allowlist, or uses the ``argv`` escape hatch.
_READ_SCOPE_DENIED = (
    "This command requires an API token. Session-cookie authentication "
    "(e.g. from an artifact page) is limited to read-only commands."
)


def _json(payload, *, status: int = 200) -> HttpResponse:
    return HttpResponse(
        orjson.dumps(payload, option=orjson.OPT_INDENT_2),
        status=status,
        content_type="application/json",
    )


_BODY_TOO_LARGE = "Request body too large"


class _BodyTooLarge(Exception):
    """The body of a token call is above :data:`INLINE_MAX_REQUEST_BYTES`."""


def _content_length(request: HttpRequest) -> int | None:
    try:
        return int(request.headers.get("Content-Length") or "")
    except ValueError:
        return None


def _load_body(request: HttpRequest, scope: str) -> tuple[object, bool]:
    """``(body, malformed)``: read and parse the request body (blocking: a worker thread).

    A token (full-scope) call may carry inline attachments: it is read with
    ``request.read`` and capped at :data:`INLINE_MAX_REQUEST_BYTES` (Django's
    ``DATA_UPLOAD_MAX_MEMORY_SIZE`` is checked only by ``request.body``). A cookie
    (read-scope) call keeps ``request.body`` and its 12 MB cap. A body without
    ``Content-Length`` is bounded by the read itself.
    """
    if scope == RPC_SCOPE_READ:
        raw = request.body
    else:
        raw = request.read(INLINE_MAX_REQUEST_BYTES + 1)
        if len(raw) > INLINE_MAX_REQUEST_BYTES:
            raise _BodyTooLarge
    if not raw:
        return {}, False
    try:
        return orjson.loads(raw), False
    except ValueError:
        return {}, True


def _validate_body(spec, body) -> tuple[bool, dict | None]:
    """Lightweight in-house validation (presence + unknown fields)."""
    if not isinstance(body, dict):
        return False, {"error": "Body must be a JSON object."}
    schema = spec.validation_schema
    props = schema["properties"]
    unknown = sorted(k for k in body if k not in props)
    if unknown:
        return False, {"error": f"Unknown field(s): {', '.join(unknown)}"}
    missing = [r for r in schema.get("required", []) if r not in body]
    if missing:
        return False, {"error": f"Missing required field(s): {', '.join(missing)}"}
    for param in spec.params:
        if param.hidden and param.name in body and not isinstance(body[param.name], bool):
            return False, {"error": f"Field {param.name} must be a boolean."}
    return True, None


def invocation_pool(argv: list[str]) -> WaitPool:
    """The pool that runs ``argv`` in-process: polls for a session reply never delay short commands."""
    # Only command words and options: after ``--`` come free values (a prompt, ids).
    options = argv[:argv.index("--")] if "--" in argv else argv
    waits_for_reply = any(token in ("wait-reply", "--wait-reply") or token.startswith("--wait-reply=")
                          for token in options)
    return REPLY_WAITS if waits_for_reply or "--after-turn" in options else COMMAND_WAITS


def _run_invoke(argv: list[str]):
    # The invoker runs sync command logic (ORM reads / drop-file + poll) in this
    # worker thread. Bracket with close_old_connections() so per-thread DB
    # connections from read commands are not leaked.
    close_old_connections()
    try:
        return invoke(argv)
    finally:
        close_old_connections()


async def dispatch(request: HttpRequest, command_path: str) -> HttpResponse:
    if request.method != "POST":
        return _json({"error": "Use POST."}, status=405)
    spec = build_registry().get(command_path.rstrip("/"))
    if spec is None:
        return _json({"error": f"Unknown command: {command_path}"}, status=404)

    # Authorization. The middleware authenticated the request and tagged its
    # scope; a missing tag means the gate was bypassed for an unprotected
    # instance, i.e. full access. A read-scope (session-cookie) caller may only
    # reach the read-only allowlist — and never the ``argv`` escape hatch below,
    # which would otherwise let it name any command regardless of the URL.
    scope = getattr(request, "rpc_scope", RPC_SCOPE_FULL)
    if scope == RPC_SCOPE_READ and not cookie_scope_allows(command_path):
        return _json({"error": _READ_SCOPE_DENIED}, status=403)

    if scope != RPC_SCOPE_READ:
        length = _content_length(request)
        if length is not None and length > INLINE_MAX_REQUEST_BYTES:
            return _json({"error": _BODY_TOO_LARGE}, status=413)
    try:
        body, malformed = await asyncio.to_thread(_load_body, request, scope)
    except _BodyTooLarge:
        return _json({"error": _BODY_TOO_LARGE}, status=413)
    # Only an explicit application/json content-type makes an unparseable body an
    # error; otherwise (test-client multipart, stray form posts) it falls back to
    # empty, so a valid JSON body sent without the header is still honored.
    if malformed and (request.content_type or "").startswith("application/json"):
        return _json({"error": "Malformed JSON body."}, status=400)

    # Forward-compat: the future --remote forwarder sends {"argv": [...]}.
    # The argv form bypasses body→argv rendering, so it must be allowlist-checked
    # itself: non-empty, and its first token must be an exposed top-level command
    # (denylisted commands are absent from the registry, hence rejected).
    if isinstance(body, dict) and set(body) == {"argv"} and isinstance(body["argv"], list):
        # The argv form picks the executed command from the body, bypassing the
        # URL→command mapping the read-scope check above relies on. Reserve it
        # for token callers so a cookie session can't smuggle a write command
        # through a read-only URL.
        if scope == RPC_SCOPE_READ:
            return _json({"error": _READ_SCOPE_DENIED}, status=403)
        argv = [str(x) for x in body["argv"]]
        allowed_roots = {path.split("/", 1)[0] for path in build_registry()}
        if not argv or argv[0] not in allowed_roots:
            return _json(
                {"error": "argv must start with an allowed command."}, status=400
            )
    else:
        ok, err = _validate_body(spec, body)
        if not ok:
            return _json(err, status=400)
        argv = render_argv(spec, body)

    # Execute in-process: set the transport seam's backend_loop so any mutating
    # command runs its drop-request payload straight through the service handlers
    # on this loop (no drop file, no polling). Reads are unaffected. Identity is
    # deliberately NOT bound here — /rpc/ callers are not sessions, so self/parent
    # keep failing with the clean "no TwiCC session found" error, as today.
    from twicc.cli._drop_request import transport

    loop = asyncio.get_running_loop()
    token = transport.backend_loop.set(loop)
    # The caller is the API token behind the call (None without a token record). A read-only cookie
    # call writes no event, so it sets no origin. ``WaitPool.run`` copies the context, and backend-mode
    # ``submit`` forwards the carrier into the drop payload.
    origin = None if scope == RPC_SCOPE_READ else rpc_origin(getattr(request, "rpc_token_id", None))
    try:
        with origin_scope(origin):
            result = await invocation_pool(argv).run(_run_invoke, argv)
    except Exception:
        # An exception reaching here is unexpected: invoke() already converts
        # Click/Typer failures into an InvocationResult. Anything else (ORM
        # errors, a bug in a command body, ...) would otherwise surface as a
        # bare Django 500 whose traceback never reaches backend.log — the
        # django.request logger is not wired to the file handler and DEBUG is
        # off in production. Log the full traceback ourselves and return a
        # structured 500 so the root cause is recoverable from the logs.
        logger.exception("RPC command %r failed (argv=%r)", command_path, redact_for_log(argv))
        return _json({"error": "Internal error while executing the command."}, status=500)
    finally:
        transport.backend_loop.reset(token)
    return _json({"exit_code": result.exit_code, "result": result.result, "error": result.error})


async def index(request: HttpRequest) -> HttpResponse:
    reg = build_registry()
    return _json(
        {
            "commands": [{"path": p, "summary": s.summary} for p, s in sorted(reg.items())],
            "openapi": "/rpc/openapi.json",
        }
    )


async def openapi(request: HttpRequest) -> HttpResponse:
    from twicc.rpc.openapi import build_openapi

    return _json(build_openapi(build_registry()))
