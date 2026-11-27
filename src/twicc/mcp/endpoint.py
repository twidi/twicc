"""Raw-ASGI MCP entry with separate internal and external authentication.

The origin gate marks requests from the dedicated public MCP host. Those
requests require OAuth. Direct local requests retain automatic session-token
or API-token access. Application cookies never authenticate MCP calls.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from time import monotonic
from typing import NamedTuple

import anyio

import orjson

from twicc.auth.local_access import scope_remote_access_blocked
from twicc.auth.tokens import verify_token
from twicc.mcp import mcp_enabled
from twicc.mcp.identity import TOKEN_ID_SCOPE_KEY, TOKEN_PREFIX, resolve_session_token
from twicc.mcp.server import get_session_manager
from twicc.thread_lanes import close_thread_lane, enter_thread_lane, open_thread_lane

logger = logging.getLogger(__name__)

_started = False


def _bearer(scope) -> str:
    for key, value in scope.get("headers") or ():
        if key == b"authorization":
            return value.decode("latin-1").removeprefix("Bearer ").strip()
    return ""


class McpAuth(NamedTuple):
    """Who a local MCP request is: a session (session token) or an API token (its record id)."""

    session_id: str | None
    token_id: str | None


def _authenticate(scope) -> McpAuth | None:
    token = _bearer(scope)
    if token.startswith(TOKEN_PREFIX):
        session_id = resolve_session_token(token)
        return McpAuth(session_id, None) if session_id is not None else None
    if token:
        record = verify_token(token)
        return McpAuth(None, record.id) if record is not None else None
    return None


async def _plain_response(send, status: int, body: dict, *, headers=()) -> None:
    payload = orjson.dumps(body)
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), *headers],
        }
    )
    await send({"type": "http.response.body", "body": payload})


async def handle_mcp(scope, receive, send) -> None:
    """ASGI handler for every /mcp request, loopback and external.

    Each request runs in its own thread lane (``mcp``), closed when it ends
    (thread-lanes design §4.2). The SDK's server task and the tool calls'
    worker threads copy the request's context, so they use it too. The server
    runs each request in its own task, which ends with it: the lane is never
    reset. Lanes off: ``open_thread_lane`` returns ``None`` and nothing changes.
    """
    lane = open_thread_lane("mcp")
    enter_thread_lane(lane)
    try:
        await _handle_mcp(scope, receive, send)
    finally:
        close_thread_lane(lane)


async def _handle_mcp(scope, receive, send) -> None:
    if scope["type"] != "http":  # pragma: no cover — router only sends http
        return
    if not mcp_enabled() or not _started:
        await _plain_response(send, 503, {"error": "MCP server not available."})
        return
    if scope.get("twicc_external_mcp"):
        from twicc.mcp.oauth.provider import provider
        from twicc.mcp.oauth.config import base_url, RESOURCE_METADATA
        from twicc.mcp.identity import external_caller, ExternalCaller, external_grant, ExternalGrant
        from twicc.core.models import McpConnection
        from starlette.responses import Response

        if scope.get("method") == "OPTIONS":
            await Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type, MCP-Protocol-Version, MCP-Session-Id",
                },
            )(scope, receive, send)
            return

        async def cors_send(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", []).extend(
                    [
                        (b"access-control-allow-origin", b"*"),
                        (b"access-control-expose-headers", b"WWW-Authenticate, MCP-Session-Id"),
                    ]
                )
            await send(message)

        auth_started = monotonic()
        access = await provider.load_access_token(_bearer(scope))
        if access is None:
            await _plain_response(
                cors_send,
                401,
                {"error": "OAuth authorization required."},
                headers=[
                    (
                        b"www-authenticate",
                        (
                            'Bearer resource_metadata="' + base_url() + RESOURCE_METADATA + '", scope="twicc:full"'
                        ).encode(),
                    ),
                ],
            )
            return
        connection = await McpConnection.objects.aget(pk=access.subject)
        scope["twicc_mcp_auth_ms"] = (monotonic() - auth_started) * 1000
        token = external_caller.set(ExternalCaller(connection.id, connection.name))
        grant_token = external_grant.set(ExternalGrant(connection.id, access.resource, access.expires_at))
        try:
            from twicc.mcp.server import get_external_session_manager

            await get_external_session_manager().handle_request(scope, receive, cors_send)
        finally:
            external_grant.reset(grant_token)
            external_caller.reset(token)
        return
    if scope_remote_access_blocked(scope):
        await _plain_response(send, 403, {"error": "Remote access is disabled."})
        return
    # ``_authenticate`` reads the token/secret files; keep that off the event loop,
    # matching the /rpc/ auth middleware's sync_to_async convention.
    auth_started = monotonic()
    auth = await asyncio.to_thread(_authenticate, scope)
    if auth is None:
        await _plain_response(
            send,
            401,
            {"error": "A TwiCC MCP session token or API token is required."},
            headers=[(b"www-authenticate", b"Bearer")],
        )
        return
    scope["twicc_mcp_auth_ms"] = (monotonic() - auth_started) * 1000
    scope[TOKEN_ID_SCOPE_KEY] = auth.token_id
    # The session manager expects to own the path; it treats the mount point
    # as the endpoint regardless of the exact path value.
    await get_session_manager().handle_request(scope, receive, send)


@contextlib.asynccontextmanager
async def mcp_lifespan():
    """Run the session manager's task group (call once, from run.py or tests)."""
    global _started
    manager = get_session_manager()
    from twicc.mcp.server import get_external_session_manager

    from twicc.mcp import server
    from twicc.mcp.events import set_runtime
    from twicc.mcp.events.delivery import VerificationService
    from twicc.mcp.events.methods import EventMethods
    from twicc.mcp.events.runtime import EventsRuntime

    async with manager.run(), get_external_session_manager().run():
        batch = events = verification = None
        try:
            batch = server.start_batch_runtime()
            events = EventsRuntime()
            verification = VerificationService()
            server._event_methods = EventMethods(events, verification)
            set_runtime(events)
            await events.start()
            _started = True
            logger.info("MCP server ready at /mcp")
            yield
        finally:
            _started = False
            with anyio.CancelScope(shield=True):
                try:
                    # Every callback runs even when another close fails. Retained
                    # resources also close when startup stops before readiness.
                    async with contextlib.AsyncExitStack() as closing:
                        if batch is not None:
                            closing.push_async_callback(batch.close)
                        if verification is not None:
                            closing.push_async_callback(verification.aclose)
                        if events is not None:
                            closing.push_async_callback(events.close)
                finally:
                    server._batch_runtime = None
                    server._event_methods = None
                    set_runtime(None)


async def start_mcp_task(shutdown_event) -> None:
    """run.py background task: keep the session manager alive until shutdown."""
    if not mcp_enabled():
        logger.info("MCP server disabled (TWICC_NO_MCP)")
        return
    async with mcp_lifespan():
        while not shutdown_event.is_set():
            try:
                await asyncio.wait_for(shutdown_event.wait(), timeout=60)
            except TimeoutError:
                from twicc.mcp.oauth.storage import cleanup, cleanup_event_subscriptions, changed

                try:
                    if await cleanup():
                        await changed()
                except Exception:
                    logger.exception("MCP OAuth cleanup failed")
                try:
                    await cleanup_event_subscriptions()
                except Exception:
                    logger.exception("MCP event subscription cleanup failed")
