"""Direct local access for passwordless instances and the dev-worktree bypass.

The IP classification reuses ``twicc.artifacts.proxy.classify_ip`` (the same
loopback / lan / public logic the artifact network broker uses for host
validation).

Trust model — deliberately the **opposite** of ``views._get_client_ip``: that
helper *trusts* forwarding headers to recover the real client IP for
rate-limiting; here we must never let a header *grant* access. A connection
counts as local only when the raw TCP peer is loopback **and** no forwarding
header is present. DNS rebinding can satisfy both conditions, even with a
matching browser Origin. Only IP literals and localhost names qualify for
local access. Never resolve a supplied hostname to decide whether to trust it.
"""

from __future__ import annotations

import re

from django.conf import settings

from twicc.artifacts.proxy import classify_ip
from twicc.core.services.origin_policy import RequestAuthority, parse_request_authority, request_authority_from_scope

# Presence of any of these means the request transited a proxy / tunnel, so a
# loopback TCP peer no longer implies a local client. Mirrors the set consulted
# by ``views._get_client_ip`` plus the standard ``Forwarded`` header.
_FORWARDING_META_KEYS = (
    "HTTP_X_FORWARDED_FOR",
    "HTTP_X_REAL_IP",
    "HTTP_CF_CONNECTING_IP",
    "HTTP_FLY_CLIENT_IP",
    "HTTP_FORWARDED",
)

# Same set as ASGI header names (lowercased bytes, per the ASGI spec).
_FORWARDING_HEADER_NAMES = frozenset(
    name.encode()
    for name in (
        "x-forwarded-for",
        "x-real-ip",
        "cf-connecting-ip",
        "fly-client-ip",
        "forwarded",
    )
)


def _ip_is_loopback(ip: str) -> bool:
    """True only for a parseable loopback address; anything unparseable
    (empty REMOTE_ADDR, ``"unknown"``, …) fails toward *not* local."""
    try:
        return classify_ip(ip) == "loopback"
    except ValueError:
        return False


_NUMERIC_HOST = re.compile(r"[0-9.]+")


def _host_allows_local_access(authority: RequestAuthority | None) -> bool:
    if authority is None:
        return False
    host = authority.hostname
    if host == "localhost" or host.endswith(".localhost"):
        return True
    # parse_request_authority already validated these as IPv6 or IPv4
    # literals and removed brackets and port. Never apply this to raw Host.
    return ":" in host or _NUMERIC_HOST.fullmatch(host) is not None


def request_is_local(request) -> bool:
    """Check the HTTP peer, forwarding headers and validated Host."""
    for key in _FORWARDING_META_KEYS:
        if key in request.META:
            return False
    if not _ip_is_loopback(request.META.get("REMOTE_ADDR", "")):
        return False
    # Direct Django callers may not have passed through PublicOriginGate.
    scope = getattr(request, "scope", None)
    authority = scope.get("twicc_authority") if scope is not None else None
    if authority is None:
        authority = parse_request_authority(request.META.get("HTTP_HOST", ""))
    return _host_allows_local_access(authority)


def scope_is_local(scope) -> bool:
    """Check the ASGI peer, forwarding headers and validated Host."""
    for name, _value in scope.get("headers") or ():
        if name in _FORWARDING_HEADER_NAMES:
            return False
    client = scope.get("client")
    if not client or not _ip_is_loopback(client[0]):
        return False
    authority = scope.get("twicc_authority") or request_authority_from_scope(scope)
    return _host_allows_local_access(authority)


def _unprotected_and_not_opted_out() -> bool:
    """The gate only applies to an instance with no password where the operator
    has not explicitly allowed insecure remote access."""
    return not settings.TWICC_PASSWORD_HASH and not settings.TWICC_ALLOW_INSECURE_REMOTE


def remote_access_blocked(request) -> bool:
    """True when an unprotected TwiCC must refuse this non-local HTTP request."""
    if not _unprotected_and_not_opted_out():
        return False
    return not request_is_local(request)


def scope_remote_access_blocked(scope) -> bool:
    """True when an unprotected TwiCC must refuse this non-local WS connection."""
    if not _unprotected_and_not_opted_out():
        return False
    return not scope_is_local(scope)
