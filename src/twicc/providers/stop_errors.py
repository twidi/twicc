"""
Stop categories: map a provider error to the category of a stopped turn.

A turn that ends with the outcome ``provider_error`` carries one category on
its ``turn.ended`` row (``TurnEndedData.stop_error``). Timeline speech reads a
sentence per category. The categories and the mapping are those of the
timeline speech error stops spec, sections 5.1 and 5.2
(``docs/plans/2026-11-21-timeline-speech-stop-errors-spec.md``).

This module is pure, stdlib only: compute workers import it, so it must not
import Django or any provider SDK. Its callers are the Claude SDK agent, the
Claude hybrid agent, the Codex agent, and
``ClaudeCodeSessionCompute.extract_completion_observations``.

Each table line is a frozenset of exact strings. A string lookup runs only
after an ``isinstance(value, str)`` check. An unknown or malformed value never
raises: it falls to the next rule, and finally to ``provider``.
"""

from __future__ import annotations

from enum import Enum

AUTH = "auth"
LIMIT = "limit"
UNAVAILABLE = "unavailable"
CONTEXT = "context"
REFUSED = "refused"
PROVIDER = "provider"
CRASH = "crash"

STOP_ERROR_CATEGORIES: tuple[str, ...] = (AUTH, LIMIT, UNAVAILABLE, CONTEXT, REFUSED, PROVIDER, CRASH)


# --- HTTP status rule ----------------------------------------------------------

_AUTH_HTTP_STATUSES = frozenset({401, 403})
_LIMIT_HTTP_STATUS = 429


def _usable_status(status: object) -> bool:
    """Tell whether ``status`` is an ``int`` status (a ``bool`` is not one)."""
    return isinstance(status, int) and not isinstance(status, bool)


def http_status_stop_error(status: object) -> str:
    """Map an HTTP status to a stop category.

    401 and 403 give ``auth``, 429 gives ``limit``, 500 to 599 give
    ``unavailable``, any other 4xx gives ``refused``. Anything else (absent,
    not an ``int``, a ``bool``, a 3xx, 600 and above) gives ``provider``.
    """
    if not _usable_status(status):
        return PROVIDER
    if status in _AUTH_HTTP_STATUSES:
        return AUTH
    if status == _LIMIT_HTTP_STATUS:
        return LIMIT
    if 500 <= status <= 599:
        return UNAVAILABLE
    if 400 <= status <= 499:
        return REFUSED
    return PROVIDER


# --- Claude --------------------------------------------------------------------

_CLAUDE_AUTH = frozenset({
    "authentication_failed",
    "oauth_org_not_allowed",
    "verification_required",
    "cloud_credential_error",
})
_CLAUDE_LIMIT = frozenset({"rate_limit", "billing_error"})
_CLAUDE_UNAVAILABLE = frozenset({"overloaded", "server_error"})
_CLAUDE_CONTEXT_ERROR = "invalid_request"
_CLAUDE_CONTEXT_API_ERROR = "message_over_context_limit"
_CLAUDE_REFUSED = frozenset({"invalid_request", "model_not_found", "account_on_hold"})
_CLAUDE_PROVIDER = frozenset({"max_output_tokens"})

# First match wins: the context line comes before the refused line.
_CLAUDE_TABLE: tuple[tuple[frozenset[str], str], ...] = (
    (_CLAUDE_AUTH, AUTH),
    (_CLAUDE_LIMIT, LIMIT),
    (_CLAUDE_UNAVAILABLE, UNAVAILABLE),
    (_CLAUDE_REFUSED, REFUSED),
    (_CLAUDE_PROVIDER, PROVIDER),
)


def claude_stop_error(error: object, *, api_error_status: object = None, api_error: object = None) -> str:
    """Map a Claude CLI ``error`` value to a stop category.

    ``api_error_status`` is ``ResultMessage.api_error_status`` (SDK path) or
    ``apiErrorStatus`` (hybrid line). ``api_error`` is ``apiError`` of the
    hybrid line (the SDK message has none). ``unknown``, an absent, a
    non-string or any other ``error`` falls to the HTTP status rule.
    """
    if isinstance(error, str):
        if error == _CLAUDE_CONTEXT_ERROR and api_error == _CLAUDE_CONTEXT_API_ERROR:
            return CONTEXT
        for values, category in _CLAUDE_TABLE:
            if error in values:
                return category
    return http_status_stop_error(api_error_status)


# --- Codex ---------------------------------------------------------------------

_CODEX_AUTH = frozenset({"unauthorized"})
_CODEX_LIMIT = frozenset({
    "usageLimitExceeded",
    "rateLimitExceeded",
    "sessionBudgetExceeded",
    "apiKeySpendLimitExceeded",
    "projectSpendLimitExceeded",
    "organizationSpendLimitExceeded",
})
_CODEX_UNAVAILABLE = frozenset({
    "serverOverloaded",
    "internalServerError",
    "flexUnavailable",
    "policyCapacityUnavailable",
})
_CODEX_CONTEXT = frozenset({"contextWindowExceeded"})
_CODEX_REFUSED = frozenset({
    "badRequest",
    "modelNotFound",
    "cyberPolicy",
    "bioPolicy",
    "misalignmentPolicyViolation",
    "inferenceHookDenied",
    "tooManyDenials",
})

_CODEX_TABLE: tuple[tuple[frozenset[str], str], ...] = (
    (_CODEX_AUTH, AUTH),
    (_CODEX_LIMIT, LIMIT),
    (_CODEX_UNAVAILABLE, UNAVAILABLE),
    (_CODEX_CONTEXT, CONTEXT),
    (_CODEX_REFUSED, REFUSED),
)

# Object variants that tell a connection failure when they carry no usable status.
_CODEX_CONNECTION_VARIANTS = frozenset({
    "httpConnectionFailed",
    "responseStreamConnectionFailed",
    "responseStreamDisconnected",
    "responseTooManyFailedAttempts",
})
_CODEX_HTTP_STATUS_KEY = "httpStatusCode"

_ABSENT = object()


def _normalize_codex_info(info: object) -> object:
    """Turn a ``CodexErrorInfo`` model or an enum member into its JSON form.

    A model is dumped with ``model_dump(mode="json", by_alias=True)``; a dump
    that fails counts as absent. Any other value is returned unchanged.
    """
    model_dump = getattr(info, "model_dump", None)
    if callable(model_dump):
        try:
            return model_dump(mode="json", by_alias=True)
        except Exception:  # a broken model counts as absent: never raise
            return _ABSENT
    if isinstance(info, Enum):
        return info.value
    return info


def codex_stop_error(info: object, *, unauthorized: bool = False) -> str:
    """Map a Codex ``codex_error_info`` to a stop category.

    ``info`` is a ``CodexErrorInfo`` model, an enum or string value, a one-key
    dict object variant, or ``None``. ``unauthorized=True`` (the agent's
    unauthorized check on the ``error`` notification) gives ``auth`` first.
    """
    if unauthorized is True:
        return AUTH
    value = _normalize_codex_info(info)
    if isinstance(value, str):
        for values, category in _CODEX_TABLE:
            if value in values:
                return category
        return PROVIDER
    if isinstance(value, dict) and len(value) == 1:
        ((variant, body),) = value.items()
        status = body.get(_CODEX_HTTP_STATUS_KEY) if isinstance(body, dict) else None
        if _usable_status(status):
            return http_status_stop_error(status)
        if isinstance(variant, str) and variant in _CODEX_CONNECTION_VARIANTS:
            return UNAVAILABLE
    return PROVIDER


# --- Auto-resume ---------------------------------------------------------------
#
# A ``limit`` stop can be a rate or quota limit (it heals with time: TwiCC may
# resume the turn on its own) or a spend or billing limit (it costs money: only
# the user decides). The categories above stay unchanged (timeline speech spec);
# these helpers tell the money kinds apart for the auto-resume design
# (``docs/plans/2026-12-02-provider-error-auto-resume-design.md`` §4.4).

_CLAUDE_RESUME_BLOCKED = frozenset({"billing_error"})
_CODEX_RESUME_BLOCKED = frozenset({
    "sessionBudgetExceeded",
    "apiKeySpendLimitExceeded",
    "projectSpendLimitExceeded",
    "organizationSpendLimitExceeded",
})


def claude_resume_blocked(error: object) -> bool:
    """Tell whether a Claude CLI ``error`` value is a spend or billing limit."""
    return isinstance(error, str) and error in _CLAUDE_RESUME_BLOCKED


def codex_resume_blocked(info: object) -> bool:
    """Tell whether a Codex ``codex_error_info`` is a spend or budget limit."""
    value = _normalize_codex_info(info)
    return isinstance(value, str) and value in _CODEX_RESUME_BLOCKED
