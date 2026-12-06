"""Android push transport: what one push reuses from the previous ones, and what it never does.

A push reuses CPU work only: the parsed VAPID key, the signed VAPID token of the
push service for a short time, and a TLS context with its CA bundle loaded. It
still encrypts its payload with a fresh key, opens its own connection and closes
it after the answer, and never retries a request.

Every test talks to a local server on 127.0.0.1: no push service is contacted.
"""

import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import http_ece
import orjson
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


class _Server(ThreadingHTTPServer):
    # Twelve workers connect at once: a shorter backlog drops a connection request, and its retry waits one second.
    request_queue_size = 64


class PushService:
    """A local push endpoint that records connections and requests.

    ``behaviour`` maps a request number (1-based, over the whole server) to one of
    ``"close"`` (read the request, close the connection, answer nothing) or an
    HTTP status. Other requests get ``201``.
    """

    def __init__(self, tls_context=None):
        self.connections = 0
        self.closed = 0
        self.requests = []
        self.behaviour = {}
        self.set_cookie = False
        service = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                service.connections += 1
                self.connection_number = service.connections
                super().setup()

            def finish(self):
                super().finish()
                service.closed += 1

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                service.requests.append(
                    {"connection": self.connection_number, "path": self.path, "headers": {name.lower(): value for name, value in self.headers.items()}, "body": body}
                )
                action = service.behaviour.get(len(service.requests), 201)
                if action == "close":
                    self.close_connection = True
                    return
                self.send_response(action)
                if service.set_cookie:
                    self.send_header("Set-Cookie", "tracker=1; Path=/")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = _Server(("127.0.0.1", 0), Handler)
        if tls_context is not None:
            self.server.socket = tls_context.wrap_socket(self.server.socket, server_side=True)
            self.server.handle_error = lambda *args: None  # A refused handshake is the expected outcome.
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        scheme, host = ("https", "localhost") if tls_context else ("http", "127.0.0.1")
        self.origin = f"{scheme}://{host}:{self.server.server_address[1]}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def push_service():
    service = PushService()
    yield service
    service.stop()


@pytest.fixture
def transport(monkeypatch, tmp_path):
    """Fresh transport state, a real VAPID key file, and a controllable wall clock."""
    from twicc.android_push import storage, transport

    monkeypatch.setattr(storage, "get_data_dir", lambda: tmp_path)
    storage.configuration()  # Writes the instance VAPID key, like the first enrolment.
    monkeypatch.setattr(transport, "_vapid", None)
    monkeypatch.setattr(transport, "tls_contexts", transport._TLSContexts())
    clock = {"wall": time.time()}
    monkeypatch.setattr(transport, "_wall_time", lambda: clock["wall"])
    monkeypatch.setattr(transport, "test_clock", clock, raising=False)
    return transport


@pytest.fixture
def logged(monkeypatch):
    """Warnings of the delivery module (the ``twicc`` loggers do not propagate to caplog)."""
    from twicc.android_push import delivery

    messages = []
    monkeypatch.setattr(delivery.logger, "warning", lambda message, *args: messages.append(message % args))
    return messages


@pytest.fixture
def receiver():
    return ec.generate_private_key(ec.SECP256R1())


def device_for(endpoint, receiver):
    public = receiver.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {
        "device_id": "00000000-0000-4000-8000-000000000001",
        "subscription": {
            "endpoint": endpoint,
            "keys": {
                "p256dh": base64.urlsafe_b64encode(public).decode().rstrip("="),
                "auth": base64.urlsafe_b64encode(b"a" * 16).decode().rstrip("="),
            },
        },
    }


def advance(transport, seconds):
    transport.test_clock["wall"] += seconds


def claims(authorization):
    token = authorization.split(" ", 1)[1].split(",")[0].removeprefix("t=")
    body = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def wait_until(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def post(device, payload=None):
    from twicc.android_push import delivery

    delivery._post(device, payload or {"type": "test"})


# --- VAPID key -----------------------------------------------------------------


def test_vapid_key_is_parsed_once_across_pushes_and_reloaded_when_the_file_changes(
    transport, push_service, receiver, monkeypatch
):
    import py_vapid
    from py_vapid import Vapid02
    from twicc.android_push import storage

    parses = []
    real_load = py_vapid.serialization.load_der_private_key
    monkeypatch.setattr(
        py_vapid.serialization, "load_der_private_key", lambda *args, **kwargs: parses.append(1) or real_load(*args, **kwargs)
    )
    device = device_for(f"{push_service.origin}/push/a", receiver)
    for _ in range(5):
        post(device)
    assert len(push_service.requests) == 5
    assert len(parses) == 1
    first_key = push_service.requests[0]["headers"]["authorization"].rsplit("k=", 1)[1]

    # The key file is replaced the way storage writes it (atomic rename).
    replacement = ec.generate_private_key(ec.SECP256R1())
    storage.atomic_write(
        storage.directory() / "vapid-private.pem",
        replacement.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()),
    )
    post(device)
    assert len(parses) == 2
    authorization = push_service.requests[-1]["headers"]["authorization"]
    new_key = authorization.rsplit("k=", 1)[1]
    assert new_key != first_key
    expected = base64.urlsafe_b64encode(
        replacement.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    ).decode().rstrip("=")
    assert new_key == expected
    assert Vapid02.verify(authorization)


def test_missing_vapid_key_is_a_logged_transport_failure(transport, push_service, receiver, logged):
    from twicc.android_push import storage

    (storage.directory() / "vapid-private.pem").unlink()
    post(device_for(f"{push_service.origin}/push/a", receiver))
    assert push_service.requests == []
    assert logged == ["Android push transport failed (FileNotFoundError)"]


# --- VAPID token -----------------------------------------------------------------


# --- VAPID token -----------------------------------------------------------------


def test_vapid_token_is_reused_for_a_short_time_only(transport, push_service, receiver):
    from py_vapid import Vapid02

    device = device_for(f"{push_service.origin}/push/a", receiver)
    post(device)
    first = push_service.requests[-1]["headers"]["authorization"]
    assert Vapid02.verify(first)
    issued = claims(first)
    assert issued["aud"] == push_service.origin
    assert issued["sub"] == "https://twidi.com"
    # Same lifetime as pywebpush gives each token today: 12 hours, never above the 24 hours of RFC 8292.
    assert issued["exp"] == int(transport.test_clock["wall"]) + 12 * 3600

    # Within the reuse time: the same token, still valid for more than 11 h 45.
    advance(transport, transport.VAPID_TOKEN_REUSE_SECONDS - 1)
    post(device)
    assert push_service.requests[-1]["headers"]["authorization"] == first
    assert issued["exp"] - transport.test_clock["wall"] > 11 * 3600 + 45 * 60

    # Past it: a new token, with a new expiry.
    advance(transport, 1)
    post(device)
    renewed = push_service.requests[-1]["headers"]["authorization"]
    assert renewed != first
    assert Vapid02.verify(renewed)
    assert claims(renewed)["exp"] == int(transport.test_clock["wall"]) + 12 * 3600


def test_wall_clock_set_backwards_signs_a_new_token(transport, push_service, receiver):
    """A token signed while the clock ran ahead would carry an ``exp`` too far in the future."""
    device = device_for(f"{push_service.origin}/push/a", receiver)
    advance(transport, 20 * 3600)  # The wall clock runs 20 h ahead...
    post(device)
    advance(transport, -20 * 3600)  # ...then NTP corrects it.
    post(device)
    first, second = (request["headers"]["authorization"] for request in push_service.requests)
    assert second != first
    assert claims(second)["exp"] - transport.test_clock["wall"] == pytest.approx(12 * 3600, abs=1)
    # Even one second back: never reused.
    advance(transport, -1)
    post(device)
    assert push_service.requests[-1]["headers"]["authorization"] != second


def test_each_push_service_gets_a_token_for_its_own_origin(transport, receiver):
    first, second = PushService(), PushService()
    try:
        post(device_for(f"{first.origin}/push/a", receiver))
        post(device_for(f"{second.origin}/push/b", receiver))
        post(device_for(f"{first.origin}/push/c", receiver))
        assert claims(first.requests[0]["headers"]["authorization"])["aud"] == first.origin
        assert claims(second.requests[0]["headers"]["authorization"])["aud"] == second.origin
        assert first.requests[0]["headers"]["authorization"] == first.requests[1]["headers"]["authorization"]
    finally:
        first.stop()
        second.stop()


def test_wire_request_is_the_same_as_a_one_shot_webpush(transport, push_service, receiver):
    """Same method, path, headers and encrypted payload as pywebpush's one-call ``webpush``."""
    from pywebpush import webpush
    from twicc.android_push import storage

    payload = {"type": "twicc.notification", "id": "x"}
    device = device_for(f"{push_service.origin}/push/a", receiver)
    post(device, payload)
    webpush(
        subscription_info=device["subscription"],
        data=orjson.dumps(payload).decode(),
        vapid_private_key=str(storage.directory() / "vapid-private.pem"),
        vapid_claims={"sub": "https://twidi.com"},
        ttl=300,
        headers={"Urgency": "high"},
        timeout=15,
    )
    ours, reference = push_service.requests
    assert ours["path"] == reference["path"] == "/push/a"
    assert set(ours["headers"]) == set(reference["headers"])
    for name in ours["headers"]:
        if name != "authorization":
            assert ours["headers"][name] == reference["headers"][name], name
    assert ours["headers"]["ttl"] == "300"
    assert ours["headers"]["urgency"] == "high"
    assert ours["headers"]["content-encoding"] == "aes128gcm"
    assert claims(ours["headers"]["authorization"]).keys() == claims(reference["headers"]["authorization"]).keys()
    for request in (ours, reference):
        plaintext = http_ece.decrypt(request["body"], private_key=receiver, auth_secret=b"a" * 16, version="aes128gcm")
        assert orjson.loads(plaintext) == payload
    # Encryption stays per message: a fresh sender key and salt each time.
    assert ours["body"] != reference["body"]


# --- Connections -----------------------------------------------------------------


def test_each_push_opens_its_own_connection_and_closes_it(transport, push_service, receiver):
    """Like ``requests.post``: no connection outlives its push, so none can be dead when reused."""
    device = device_for(f"{push_service.origin}/push/a", receiver)
    post(device)
    assert wait_until(lambda: push_service.closed == 1)  # Closed by us right after the answer.
    post(device)
    assert [request["connection"] for request in push_service.requests] == [1, 2]
    assert wait_until(lambda: push_service.closed == 2)


def test_ambiguous_failure_on_a_fresh_connection_is_not_retried(transport, push_service, receiver, logged, monkeypatch):
    from twicc.android_push import storage

    retired = []
    monkeypatch.setattr(storage, "retire_subscription", retired.append)
    push_service.behaviour = {1: "close"}
    post(device_for(f"{push_service.origin}/push/a", receiver))
    assert len(push_service.requests) == 1
    assert logged == ["Android push transport failed (ConnectionError)"]
    assert retired == []


@pytest.mark.parametrize("status", [404, 410])
def test_gone_subscription_is_retired(transport, push_service, receiver, monkeypatch, status):
    from twicc.android_push import storage

    retired = []
    monkeypatch.setattr(storage, "retire_subscription", retired.append)
    push_service.behaviour = {1: status}
    device = device_for(f"{push_service.origin}/push/a", receiver)
    post(device)
    assert retired == [device]
    assert len(push_service.requests) == 1


@pytest.mark.parametrize("status", [400, 413, 429, 500, 503])
def test_other_rejection_is_logged_once_and_not_retried(transport, push_service, receiver, monkeypatch, logged, status):
    from twicc.android_push import storage

    retired = []
    monkeypatch.setattr(storage, "retire_subscription", retired.append)
    push_service.behaviour = {1: status}
    post(device_for(f"{push_service.origin}/push/a", receiver))
    assert retired == []
    assert len(push_service.requests) == 1
    assert logged == ["Android push provider rejected a notification"]


def test_concurrent_pushes_share_one_key_and_one_token(transport, push_service, receiver, monkeypatch):
    import py_vapid

    parses = []
    real_load = py_vapid.serialization.load_der_private_key
    monkeypatch.setattr(
        py_vapid.serialization, "load_der_private_key", lambda *args, **kwargs: parses.append(1) or real_load(*args, **kwargs)
    )
    device = device_for(f"{push_service.origin}/push/a", receiver)
    errors = []

    def worker():
        try:
            for _ in range(4):
                post(device)
        except Exception as error:  # pragma: no cover - reported below
            errors.append(error)

    threads = [threading.Thread(target=worker) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert len(push_service.requests) == 48
    assert len(parses) == 1
    assert len({request["headers"]["authorization"] for request in push_service.requests}) == 1


def test_session_is_requests_post_with_a_shared_tls_context(transport):
    """Default retries (none), and the same context borrowing behind an HTTP proxy manager."""
    from urllib3.poolmanager import PoolManager

    with transport.new_session() as session:
        adapter = session.get_adapter("https://push.example/")
        assert adapter.max_retries.total == 0
        assert adapter.max_retries.read is False
        for manager in (adapter.poolmanager, adapter.proxy_manager_for("http://proxy.example:3128")):
            assert isinstance(manager, PoolManager)
            https = manager.pool_classes_by_scheme["https"]
            assert issubclass(https.ConnectionCls, transport.SharedContextConnection)
            assert not issubclass(manager.pool_classes_by_scheme["http"].ConnectionCls, transport.SharedContextConnection)


# --- TLS context of each connection --------------------------------------------------


def certificate(*names):
    """A self-signed certificate for these DNS names: (certificate PEM, server TLS context)."""
    import datetime
    import ssl

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[0])])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name) for name in names]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=_write(cert_pem), keyfile=_write(key_pem))
    return cert_pem, context


def _write(content):
    import tempfile

    with tempfile.NamedTemporaryFile(delete=False, suffix=".pem") as stream:
        stream.write(content)
    return stream.name


@pytest.fixture
def ca_loads(monkeypatch):
    """Count CA bundle loads into any context urllib3 creates."""
    import ssl

    import urllib3.util.ssl_

    loads = []

    class CountingContext(ssl.SSLContext):
        def load_verify_locations(self, *args, **kwargs):
            loads.append(args)
            return super().load_verify_locations(*args, **kwargs)

    monkeypatch.setattr(urllib3.util.ssl_, "SSLContext", CountingContext)
    return loads


def trust(monkeypatch, tmp_path, cert_pem):
    """Trust this certificate on top of certifi, through the variable requests reads."""
    import certifi

    bundle = tmp_path / "bundle.pem"
    bundle.write_bytes(open(certifi.where(), "rb").read() + b"\n" + cert_pem)
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(bundle))
    return str(bundle)


class Handshakes:
    """The context of each TLS handshake, and the contexts that two simultaneous handshakes shared."""

    def __init__(self):
        self.used = []
        self.overlaps = []
        # Seconds a handshake waits before it starts: a test sets it to make concurrent handshakes overlap.
        self.window = 0.0


@pytest.fixture
def handshakes(monkeypatch):
    """Record the context of each TLS handshake, and fail on two simultaneous handshakes with one context."""
    import urllib3.connection

    record, active = Handshakes(), set()
    lock = threading.Lock()
    real_wrap = urllib3.connection._ssl_wrap_socket_and_match_hostname

    def wrap(*args, **kwargs):
        context = kwargs["ssl_context"]
        with lock:
            record.used.append(context)
            if id(context) in active:
                record.overlaps.append(context)
            active.add(id(context))
        try:
            if record.window:
                time.sleep(record.window)
            return real_wrap(*args, **kwargs)
        finally:
            with lock:
                active.discard(id(context))

    monkeypatch.setattr(urllib3.connection, "_ssl_wrap_socket_and_match_hostname", wrap)
    return record


@pytest.fixture
def tls_service(monkeypatch, tmp_path):
    cert_pem, server_context = certificate("localhost")
    bundle = trust(monkeypatch, tmp_path, cert_pem)
    service = PushService(server_context)
    service.bundle = bundle
    yield service
    service.stop()


def test_each_connection_borrows_a_loaded_context_instead_of_loading_the_ca_bundle(
    transport, receiver, tls_service, ca_loads, handshakes
):
    used = handshakes.used
    device = device_for(f"{tls_service.origin}/push/a", receiver)
    for _ in range(4):
        post(device)
    assert len(tls_service.requests) == 4
    assert tls_service.connections == 4  # Four TCP+TLS connections, each verified...
    assert ca_loads == [(tls_service.bundle, None)]  # ...against one bundle load.
    assert len({id(context) for context in used}) == 1

    # Another thread borrows the same context once it is free: no new load.
    worker = threading.Thread(target=post, args=(device,))
    worker.start()
    worker.join()
    assert len(tls_service.requests) == 5
    assert used[4] is used[0]
    assert len(ca_loads) == 1


def test_simultaneous_handshakes_never_share_a_context(transport, receiver, tls_service, ca_loads, handshakes):
    used, overlaps = handshakes.used, handshakes.overlaps
    device = device_for(f"{tls_service.origin}/push/a", receiver)
    post(device)  # One context is now free: the first borrower below gets it.
    handshakes.window = 0.05  # Widen the window for a concurrent handshake.
    threads = [threading.Thread(target=post, args=(device,)) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    handshakes.window = 0.0
    assert len(tls_service.requests) == 7
    assert overlaps == []
    distinct = {id(context) for context in used}
    assert 2 <= len(distinct) <= 6  # As many contexts as handshakes at the same time, no more.
    assert len(ca_loads) == len(distinct)
    # They all went back to the free list: later pushes load nothing new.
    for _ in range(3):
        post(device)
    assert len(ca_loads) == len(distinct)
    assert {id(context) for context in used[7:]} <= distinct


def test_context_is_returned_and_unchanged_after_the_handshake(transport, receiver, tls_service, monkeypatch):
    """urllib3 reads the context only during the handshake: the connection holds none afterwards."""
    import ssl

    after_connect = []
    real_connect = transport.SharedContextConnection.connect

    def connect(self):
        real_connect(self)
        after_connect.append(self.ssl_context)

    monkeypatch.setattr(transport.SharedContextConnection, "connect", connect)
    device = device_for(f"{tls_service.origin}/push/a", receiver)
    post(device)
    context = transport.tls_contexts.take(tls_service.bundle, None)  # The one just given back.
    state = (context.verify_mode, context.check_hostname, context.minimum_version, context.options, context.verify_flags)
    transport.tls_contexts.give_back(tls_service.bundle, None, context)
    for _ in range(3):
        post(device)
    assert after_connect == [None] * 4
    assert (context.verify_mode, context.check_hostname, context.minimum_version, context.options, context.verify_flags) == state
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True


def test_untrusted_certificate_is_still_rejected(transport, receiver, logged, monkeypatch, ca_loads):
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)
    _, server_context = certificate("localhost")
    service = PushService(server_context)
    try:
        device = device_for(f"{service.origin}/push/a", receiver)
        post(device)
        post(device)
        assert service.requests == []
        assert logged == ["Android push transport failed (SSLError)"] * 2
        assert len(ca_loads) == 1  # A failed handshake gives its context back too.
    finally:
        service.stop()


def test_host_name_is_still_checked(transport, receiver, logged, monkeypatch, tmp_path):
    cert_pem, server_context = certificate("other.test")
    trust(monkeypatch, tmp_path, cert_pem)
    service = PushService(server_context)
    try:
        post(device_for(f"{service.origin}/push/a", receiver))
        assert service.requests == []
        assert logged == ["Android push transport failed (SSLError)"]
    finally:
        service.stop()


def test_shared_context_verifies_like_the_per_connection_one(transport):
    """Same settings as the context urllib3 builds for each connection of a default ``requests`` call."""
    import ssl

    import certifi
    from urllib3.util.ssl_ import create_urllib3_context

    shared = transport.tls_contexts.take(certifi.where(), None)
    reference = create_urllib3_context(cert_reqs=ssl.CERT_REQUIRED)
    reference.load_verify_locations(certifi.where())
    for name in ("protocol", "minimum_version", "maximum_version", "options", "verify_mode", "verify_flags", "check_hostname"):
        assert getattr(shared, name) == getattr(reference, name), name
    assert shared.verify_mode == ssl.CERT_REQUIRED
    assert shared.check_hostname is True
    assert shared.minimum_version == ssl.TLSVersion.TLSv1_2
    assert shared.cert_store_stats() == reference.cert_store_stats()
    assert [cipher["name"] for cipher in shared.get_ciphers()] == [cipher["name"] for cipher in reference.get_ciphers()]


def test_free_list_lends_a_context_to_one_borrower_at_a_time(transport):
    import certifi

    first = transport.tls_contexts.take(certifi.where(), None)
    second = transport.tls_contexts.take(certifi.where(), None)
    assert second is not first
    transport.tls_contexts.give_back(certifi.where(), None, first)
    assert transport.tls_contexts.take(certifi.where(), None) is first


@pytest.mark.parametrize(
    "setting",
    [
        {},
        {"ssl_context": "given"},
        {"proxy": "proxy"},
        {"cert_reqs": "CERT_NONE"},
        {"ca_certs": None},
        {"ca_cert_data": "data"},
        {"cert_file": "client.pem"},
        {"key_file": "client.key"},
        {"assert_hostname": "other.test"},
        {"assert_fingerprint": "aa"},
        {"ssl_version": "TLSv1_2"},
        {"ssl_minimum_version": "TLSv1_3"},
        {"ssl_maximum_version": "TLSv1_3"},
    ],
)
def test_only_default_verification_takes_the_shared_context(transport, setting):
    """Any other TLS setting keeps urllib3's own per-connection context, as today."""
    from types import SimpleNamespace

    default = {
        "ssl_context": None, "proxy": None, "cert_reqs": "CERT_REQUIRED", "ca_certs": "/ca.pem", "ca_cert_dir": None,
        "ca_cert_data": None, "cert_file": None, "key_file": None, "assert_hostname": None,
        "assert_fingerprint": None, "ssl_version": None, "ssl_minimum_version": None, "ssl_maximum_version": None,
    }
    assert transport._uses_default_verification(SimpleNamespace(**(default | setting))) is (setting == {})


def test_a_burst_of_handshakes_keeps_only_a_few_free_contexts(transport):
    """Contexts built for a burst beyond the cap are dropped when given back, not kept for good."""
    import certifi

    contexts = transport._TLSContexts()
    burst = [contexts.take(certifi.where(), None) for _ in range(transport.MAX_FREE_CONTEXTS + 3)]
    for context in burst:
        contexts.give_back(certifi.where(), None, context)
    kept = []
    while True:
        try:
            kept.append(contexts._free[(certifi.where(), None)].get_nowait())
        except Exception:
            break
    assert len(kept) == transport.MAX_FREE_CONTEXTS
