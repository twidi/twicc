"""Outbound HTTPS clients reuse one TLS context per thread.

Building a TLS context loads the whole CA bundle (about 9 ms of CPU). The
backend builds HTTPS clients on recurring paths (status pages, usage quotas,
version check, ...): each passes ``verify=shared_ssl_context()``, so the bundle
loads once per thread, with the same checks httpx applies by itself. One
context per thread, because httpcore writes on the context before each
connection.
"""

from __future__ import annotations

import ast
import asyncio
import ssl
import threading
from pathlib import Path

import certifi
import httpx
import pytest

import twicc
from twicc import outbound_tls
from twicc.outbound_tls import shared_ssl_context


@pytest.fixture
def fresh_contexts(monkeypatch):
    """Forget the contexts built by earlier tests, restored afterwards."""
    monkeypatch.setattr(outbound_tls, "_local", threading.local())


def test_the_context_is_built_once_per_thread_and_verifies_like_httpx(fresh_contexts):
    first = shared_ssl_context()
    assert shared_ssl_context() is first
    assert first.verify_mode == ssl.CERT_REQUIRED
    assert first.check_hostname is True
    assert first.cert_store_stats()["x509_ca"] > 0


def test_each_thread_has_its_own_context(fresh_contexts):
    contexts: dict[str, list[ssl.SSLContext]] = {}

    def collect(name):
        contexts[name] = [shared_ssl_context(), shared_ssl_context()]

    threads = [threading.Thread(target=collect, args=(name,)) for name in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    collect("main")

    for first, second in contexts.values():
        assert first is second
    assert len({id(pair[0]) for pair in contexts.values()}) == 3


def test_a_creation_error_reaches_the_caller_and_the_next_call_retries(fresh_contexts, monkeypatch, tmp_path):
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "missing.pem"))
    with pytest.raises(OSError):
        shared_ssl_context()
    monkeypatch.delenv("SSL_CERT_FILE")
    assert shared_ssl_context().cert_store_stats()["x509_ca"] > 0


def test_ssl_cert_file_applies_only_with_trust_env(fresh_contexts, monkeypatch, tmp_path):
    # One CA of the certifi bundle, alone in its own file.
    bundle = Path(certifi.where()).read_text()
    end = "-----END CERTIFICATE-----"
    single = tmp_path / "single-ca.pem"
    single.write_text(bundle[: bundle.index(end) + len(end)] + "\n")
    monkeypatch.setenv("SSL_CERT_FILE", str(single))
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)

    trusting = shared_ssl_context()
    ignoring = shared_ssl_context(trust_env=False)

    assert trusting is not ignoring
    assert trusting.cert_store_stats()["x509_ca"] == 1
    assert ignoring.cert_store_stats()["x509_ca"] > 1
    assert shared_ssl_context(trust_env=False) is ignoring


def _recording_async_client(monkeypatch, respond):
    """Replace ``httpx.AsyncClient`` by a mock-transport client; return the ``verify`` values it got."""
    seen: list[object] = []
    original = httpx.AsyncClient

    def client(*args, **kwargs):
        seen.append(kwargs.get("verify", "default"))
        return original(*args, transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return seen


def test_status_page_checks_reuse_the_shared_context(monkeypatch):
    from twicc.providers.statuspage_task import fetch_component_status

    payload = {"components": [{"name": "API", "status": "operational"}]}
    seen = _recording_async_client(monkeypatch, lambda request: httpx.Response(200, json=payload))

    async def two_checks():
        return [await fetch_component_status("https://status.example/api", "API") for _ in range(2)]

    assert asyncio.run(two_checks()) == ["operational", "operational"]
    assert len(seen) == 2
    assert all(context is shared_ssl_context() for context in seen)


def test_version_checks_reuse_the_shared_context(monkeypatch):
    from twicc.version_check_task import _check_pypi_version

    payload = {"releases": {"1.0.0": [], "1.2.0": [], "1.3.0rc1": []}}
    seen = _recording_async_client(monkeypatch, lambda request: httpx.Response(200, json=payload))

    async def two_checks():
        return [str(await _check_pypi_version()) for _ in range(2)]

    assert asyncio.run(two_checks()) == ["1.2.0", "1.2.0"]
    assert len(seen) == 2
    assert all(context is shared_ssl_context() for context in seen)


# httpx entry points that build a client, hence a TLS context unless given one.
_HTTPX_CLIENT_CALLS = {"Client", "AsyncClient", "get", "post", "put", "patch", "delete", "head", "options", "request", "stream"}
# A CLI command is its own short process: one client per process, nothing to share.
_EXEMPT_DIRECTORIES = ("cli",)


def _httpx_calls_without_verify(source: str, filename: str = "<source>") -> list[int]:
    """Lines of the calls that build an httpx client without ``verify=``.

    Covers ``httpx.AsyncClient(...)``, an aliased module (``import httpx as h``)
    and a direct import (``from httpx import AsyncClient as Client``).
    """
    # Every form names the module (``httpx.``, ``import httpx``, ``from httpx``):
    # a source without the word holds no such call, and parsing it is the cost.
    if "httpx" not in source:
        return []
    tree = ast.parse(source, filename=filename)
    modules = {"httpx"}
    functions: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {alias.asname or alias.name for alias in node.names if alias.name == "httpx"}
        elif isinstance(node, ast.ImportFrom) and node.module == "httpx":
            functions |= {alias.asname or alias.name for alias in node.names if alias.name in _HTTPX_CLIENT_CALLS}
    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        builds_client = (
            isinstance(function, ast.Attribute)
            and isinstance(function.value, ast.Name)
            and function.value.id in modules
            and function.attr in _HTTPX_CLIENT_CALLS
        ) or (isinstance(function, ast.Name) and function.id in functions)
        if builds_client and not any(keyword.arg == "verify" for keyword in node.keywords):
            lines.append(node.lineno)
    return lines


def test_the_guard_finds_every_form_of_client_call():
    source = (
        "import httpx\n"
        "import httpx as h\n"
        "from httpx import AsyncClient, Client as Sync, get\n"
        "httpx.AsyncClient(timeout=1)\n"
        "h.get('https://x')\n"
        "AsyncClient()\n"
        "Sync(timeout=2)\n"
        "get('https://x')\n"
        "AsyncClient(verify=ctx)\n"
        "httpx.Timeout(3)\n"
    )
    assert _httpx_calls_without_verify(source) == [4, 5, 6, 7, 8]


def test_every_backend_httpx_client_reuses_a_shared_context():
    source_root = Path(twicc.__file__).parent
    offenders = []
    for path in sorted(source_root.rglob("*.py")):
        relative = path.relative_to(source_root)
        if relative.parts[0] in _EXEMPT_DIRECTORIES:
            continue
        offenders += [f"{relative}:{line}" for line in _httpx_calls_without_verify(path.read_text(), str(path))]
    assert offenders == [], "pass verify=shared_ssl_context() (twicc.outbound_tls) to these httpx clients"
