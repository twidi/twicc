"""What one Android push reuses from the previous ones: CPU work only, never a connection.

A push used to re-read and parse the VAPID key, sign a new VAPID token, and load
the CA bundle into a new TLS context for its new connection. Now:

- **VAPID key**: parsed once, parsed again only when the key file changes (storage
  replaces it with an atomic rename, so its inode changes).
- **VAPID token** (the ``Authorization`` header): signed per push-service origin
  and sent again for at most ``VAPID_TOKEN_REUSE_SECONDS`` (see there).
- **TLS context**: taken from a free list instead of built for each connection
  (see ``_TLSContexts``): the CA bundle no longer loads for each push (about
  5 ms of CPU). Verification is unchanged.

Unchanged: each push encrypts its payload with a fresh key (Web Push protocol),
and each push opens its own connection and closes it after the answer, in a
throwaway session, exactly like ``requests.post``. A kept-alive connection could
be dead without any sign (a network change, a NAT or a load balancer that forgot
it): a request written into it is lost. Nothing is retried either (the adapter
keeps requests' default ``Retry(0, read=False)``).
"""

from __future__ import annotations

import os
import queue
import ssl
import threading
import time
from functools import cache
from typing import NamedTuple
from urllib.parse import urlparse

import requests
from py_vapid import Vapid
from requests.adapters import HTTPAdapter
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.exceptions import SSLError
from urllib3.util.ssl_ import create_urllib3_context, resolve_cert_reqs, resolve_ssl_version

# Lifetime of a VAPID token: the 12 hours pywebpush sets on each token it signs.
# RFC 8292 accepts at most 24 hours after the request.
VAPID_TOKEN_SECONDS = 12 * 60 * 60
# A token is sent again only within this time after its signature, by our wall
# clock. Its remaining validity at each request thus stays between 11 h 45 and
# 12 h, as close as possible to the 12 h of a token signed for each push: a push
# service clock may run up to 11 h 45 ahead of ours (12 h for a fresh token)
# before it sees the token as expired. A wall clock set backwards makes the age
# negative: the token is signed again, so ``exp`` never ends up more than 12 h
# ahead of the request.
VAPID_TOKEN_REUSE_SECONDS = 15 * 60
VAPID_SUBJECT = "https://twidi.com"

_lock = threading.Lock()


class _VapidState(NamedTuple):
    file_signature: tuple
    vapid: Vapid
    tokens: dict  # push-service origin -> (Authorization header, signed at)


_vapid: _VapidState | None = None


def _wall_time() -> float:
    return time.time()


def _load_vapid(content: bytes) -> Vapid:
    # Same parsing as ``Vapid.from_file``, without its "generate a key if missing" branch.
    if b"-----BEGIN" in content:
        return Vapid.from_pem(content)
    return Vapid.from_der(content)


def vapid_authorization(key_path: str, endpoint: str) -> str:
    """The ``Authorization`` header for a push to ``endpoint``, signed with the key at ``key_path``."""
    global _vapid
    url = urlparse(endpoint)
    audience = f"{url.scheme}://{url.netloc}"  # As pywebpush derives it.
    with _lock:
        stat = os.stat(key_path)
        signature = (key_path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
        if _vapid is None or _vapid.file_signature != signature:
            with open(key_path, "rb") as stream:
                _vapid = _VapidState(signature, _load_vapid(stream.read()), {})
        now = _wall_time()
        cached = _vapid.tokens.get(audience)
        if cached is not None and 0 <= now - cached[1] < VAPID_TOKEN_REUSE_SECONDS:
            return cached[0]
        claims = {"sub": VAPID_SUBJECT, "aud": audience, "exp": int(now) + VAPID_TOKEN_SECONDS}
        header = _vapid.vapid.sign(claims)["Authorization"]
        _vapid.tokens[audience] = (header, now)
        return header


class _TLSContexts:
    """Free lists of TLS contexts for urllib3, one list per CA location.

    Each context is the one urllib3 builds for each connection of a ``requests``
    call with ``verify`` on: same ``create_urllib3_context`` arguments (TLS 1.2
    minimum, certificate required, host name check), same CA locations (the ones
    requests resolves: ``REQUESTS_CA_BUNDLE`` / ``CURL_CA_BUNDLE``, else
    certifi). Only its creation moves: a context and its loaded CA bundle are
    reused, so the CA bundle is then fixed for the life of the process (a change
    needs a restart), as for ``twicc.outbound_tls``.

    A handshake takes a context out of the list and gives it back once the
    handshake is over: urllib3 writes on the context (``verify_mode``, the ALPN
    list) just before the handshake, so two handshakes never share one. Once the
    handshake is over, nothing reads the context again: the connection keeps its
    own OpenSSL state. The list holds as many contexts as the peak number of
    simultaneous handshakes.

    Not ``twicc.outbound_tls.shared_ssl_context``: that one is built for httpx,
    and its own rules forbid giving it to urllib3, which writes on the context it
    receives.
    """

    def __init__(self):
        self._free: dict[tuple, queue.SimpleQueue] = {}
        self._lock = threading.Lock()

    def take(self, ca_certs: str | None, ca_cert_dir: str | None) -> ssl.SSLContext:
        key = (ca_certs, ca_cert_dir)
        with self._lock:
            free = self._free.setdefault(key, queue.SimpleQueue())
        try:
            return free.get_nowait()
        except queue.Empty:
            pass
        # The exact call urllib3 makes per connection when no context is given.
        context = create_urllib3_context(
            ssl_version=resolve_ssl_version(None),
            ssl_minimum_version=None,
            ssl_maximum_version=None,
            cert_reqs=resolve_cert_reqs("CERT_REQUIRED"),
        )
        try:
            context.load_verify_locations(ca_certs, ca_cert_dir)
        except OSError as error:
            raise SSLError(error) from error  # As urllib3 reports an unreadable CA bundle.
        return context

    def give_back(self, ca_certs: str | None, ca_cert_dir: str | None, context: ssl.SSLContext) -> None:
        with self._lock:
            free = self._free.setdefault((ca_certs, ca_cert_dir), queue.SimpleQueue())
        # Keep a few contexts (~0.7 MiB each with certifi): a burst of handshakes must not pin its peak.
        if free.qsize() < MAX_FREE_CONTEXTS:
            free.put(context)


# Free contexts kept per CA location; more simultaneous handshakes build and drop extra ones.
MAX_FREE_CONTEXTS = 4

tls_contexts = _TLSContexts()


def _uses_default_verification(conn) -> bool:
    """True for a direct HTTPS connection with requests' default verification and nothing else.

    Any other setting (a given context, client certificate, pinned fingerprint,
    TLS versions, proxy, no verification) keeps urllib3's own per-connection path.
    """
    return (
        conn.ssl_context is None
        and conn.proxy is None
        and resolve_cert_reqs(conn.cert_reqs) == ssl.CERT_REQUIRED
        and bool(conn.ca_certs or conn.ca_cert_dir)
        and not conn.ca_cert_data
        and not conn.cert_file
        and not conn.key_file
        and conn.assert_hostname is None
        and not conn.assert_fingerprint
        and conn.ssl_version is None
        and conn.ssl_minimum_version is None
        and conn.ssl_maximum_version is None
    )


class SharedContextConnection:
    """urllib3 HTTPS connection mixin: verify with a free-list context instead of a new one.

    The pool gives each connection the CA location requests chose. Given that
    location, urllib3 would build a context and load the CA bundle into it for
    the connection. Here the connection borrows a context already loaded from
    the same location for its handshake, and passes no location, so nothing
    loads again.
    """

    _twicc_verify_locations: tuple[str | None, str | None] | None = None

    def connect(self):
        if self._twicc_verify_locations is None and _uses_default_verification(self):
            self._twicc_verify_locations = (self.ca_certs, self.ca_cert_dir)
            self.ca_certs = self.ca_cert_dir = None
        if self._twicc_verify_locations is None:
            return super().connect()
        context = tls_contexts.take(*self._twicc_verify_locations)
        self.ssl_context = context
        try:
            return super().connect()  # urllib3 reads ``ssl_context`` only in here.
        finally:
            self.ssl_context = None
            tls_contexts.give_back(*self._twicc_verify_locations, context)


@cache
def _shared_context(connection_class: type) -> type:
    if issubclass(connection_class, SharedContextConnection):
        return connection_class
    return type(f"SharedContext{connection_class.__name__}", (SharedContextConnection, connection_class), {})


@cache
def _with_shared_context(pool_class: type) -> type:
    if not issubclass(pool_class, HTTPSConnectionPool) or issubclass(pool_class.ConnectionCls, SharedContextConnection):
        return pool_class
    return type(pool_class.__name__, (pool_class,), {"ConnectionCls": _shared_context(pool_class.ConnectionCls)})


def _shared_context_pools(manager):
    # Replace the mapping, never mutate it: urllib3 shares its default one.
    manager.pool_classes_by_scheme = {
        scheme: _with_shared_context(pool_class) for scheme, pool_class in manager.pool_classes_by_scheme.items()
    }
    return manager


class _SharedContextAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        _shared_context_pools(self.poolmanager)

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        return _shared_context_pools(super().proxy_manager_for(proxy, **proxy_kwargs))


def new_session() -> requests.Session:
    """A throwaway session for one push; close it after the push (``with new_session() as session``).

    It is what ``requests.post`` builds for each call (same defaults, environment
    proxies, CA bundle and ``Retry(0, read=False)``); only its HTTPS connections
    borrow their TLS context from ``tls_contexts``. Closing it closes its
    connection: nothing outlives the push.
    """
    session = requests.Session()
    adapter = _SharedContextAdapter()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session
