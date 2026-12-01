"""One TLS context per thread for the outbound HTTPS clients of the backend.

A client that builds its own TLS context loads the whole CA bundle: about
9 ms of CPU for each ``httpx.AsyncClient()``, ``httpx.Client()`` or
``httpx.get()``. The backend builds such clients on recurring paths: the
status pages (every 2 minutes per provider, on the event loop thread), the
usage quotas, the version check, the price sync, the telemetry, every
OpenRouter call, peer message, artifact proxy fetch and MCP fetch. Each of
them passes ``verify=shared_ssl_context()`` instead: the bundle loads once
per thread.

The context is the one httpx builds by itself (``httpx.create_ssl_context``):
same CA source, same ``SSL_CERT_FILE`` / ``SSL_CERT_DIR`` handling, same
certificate and host name checks. Only its creation moves: it reads the
environment and the CA bundle at the first call of a thread. The CA bundle
is then fixed for the life of that thread (the event loop thread lives as
long as the process): a change of CA bundle needs a restart.

Why one context per thread, not one per process: httpcore writes its ALPN
list on the context (``set_alpn_protocols``) before each connection. Two
threads that share a context would write and read it at the same time. In
one thread, clients use the context one at a time.

Rules for these contexts:

- **httpx only.** urllib3 (``requests``) changes the settings of a context
  it receives (``verify_mode``, sometimes ``check_hostname``): never give it
  one of them.
- **HTTP/1.1 clients only.** httpcore writes ``["http/1.1"]`` for every
  TwiCC client. A client with ``http2=True`` would write another list: it
  needs its own context.
- **Never change them.** A client that needs other TLS settings builds its
  own context.
"""

from __future__ import annotations

import ssl
import threading

import httpx

# ``contexts``: ``{trust_env: ssl.SSLContext}`` of the current thread.
_local = threading.local()


def shared_ssl_context(*, trust_env: bool = True) -> ssl.SSLContext:
    """Return the current thread's TLS context for an httpx client with this ``trust_env``.

    ``trust_env`` must match the client's own ``trust_env``: it decides
    whether ``SSL_CERT_FILE`` / ``SSL_CERT_DIR`` replace the certifi bundle,
    as in httpx. A creation error (an unreadable ``SSL_CERT_FILE``) is
    raised to the caller and the next call tries again.
    """
    contexts = getattr(_local, "contexts", None)
    if contexts is None:
        contexts = _local.contexts = {}
    context = contexts.get(trust_env)
    if context is None:
        context = contexts[trust_env] = httpx.create_ssl_context(trust_env=trust_env)
    return context
