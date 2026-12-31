"""Real registration storage and Android notification delivery rules."""

import asyncio
import base64
from importlib import import_module
from uuid import uuid4

import orjson
import pytest
from django.test import Client
from twicc.auth.session_auth import bind_session
from twicc.core.ui_messages import ui_message

TITLE = ui_message("session.notifications.finished", {"provider": "Codex"})
BODY = ui_message("session.notifications.body", {"project": "Project", "session": "Session"})


@pytest.fixture
def push_server(settings, monkeypatch, tmp_path, db):
    from twicc.android_push import storage

    settings.TWICC_PASSWORD_HASH = "password"
    monkeypatch.setattr(storage, "get_data_dir", lambda: tmp_path)
    session = import_module(settings.SESSION_ENGINE).SessionStore()
    bind_session(session, "password")
    session.save()
    client = Client()
    client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key
    return client, tmp_path


def choices(**overrides):
    return {"user_turn": True, "pending_request": False, "extra_usage": False, "peer": False} | overrides


def registration():
    return {"device_id": str(uuid4()), "name": "Phone", "enabled": True, "preferences": choices(), "notification_payload_version": 2}


def subscription(token="sample"):
    return {
        "endpoint": f"https://fcm.googleapis.com/fcm/send/{token}",
        "keys": {
            "p256dh": base64.urlsafe_b64encode(b"\x04" + b"x" * 64).decode().rstrip("="),
            "auth": base64.urlsafe_b64encode(b"a" * 16).decode().rstrip("="),
        },
    }


def test_configuration_is_automatic_private_and_stable(push_server):
    client, root = push_server
    assert Client().get("/api/android-push/").status_code == 401
    first = client.get("/api/android-push/")
    second = client.get("/api/android-push/")
    assert first.status_code == 200
    assert first.json() == second.json()
    assert len(first.json()["public_key"]) == 87
    assert "no-store" in first["Cache-Control"]
    assert (root / "android-push/vapid-private.pem").stat().st_mode & 0o777 == 0o600


def test_grant_renews_endpoint_without_browser_cookies_and_revokes(push_server, settings):
    client, root = push_server
    body = registration()
    response = client.post("/api/android-push/", data=body, content_type="application/json")
    assert response.status_code == 200
    token = response.json()["token"]
    native = Client()
    update = {"device_id": body["device_id"], "subscription": subscription()}
    assert native.put("/api/auth/android-push/", data=update, content_type="application/json").status_code == 401
    assert (
        native.put(
            "/api/auth/android-push/",
            data=update,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        ).status_code
        == 200
    )
    path = root / "android-push/devices" / f"{body['device_id']}.json"
    saved = orjson.loads(path.read_bytes())
    assert token not in path.read_text()
    assert saved["subscription"] == subscription()
    assert path.stat().st_mode & 0o777 == 0o600
    settings.TWICC_PASSWORD_HASH = "changed"
    assert (
        native.put(
            "/api/auth/android-push/",
            data=update,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        ).status_code
        == 401
    )
    settings.TWICC_PASSWORD_HASH = "password"
    assert (
        native.delete(
            "/api/auth/android-push/",
            data={"device_id": body["device_id"]},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        ).status_code
        == 200
    )
    assert not path.exists()
    assert (
        native.put(
            "/api/auth/android-push/",
            data=update,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        ).status_code
        == 401
    )


def test_registration_requires_boolean_choices_and_fcm_endpoint(push_server):
    client, _ = push_server
    body = registration()
    body["preferences"]["user_turn"] = "yes"
    assert client.post("/api/android-push/", data=body, content_type="application/json").status_code == 400
    body = registration()
    grant = client.post("/api/android-push/", data=body, content_type="application/json").json()["token"]
    update = {"device_id": body["device_id"], "subscription": subscription()}
    update["subscription"]["endpoint"] = "https://localhost/private"
    assert (
        Client()
        .put(
            "/api/auth/android-push/",
            data=update,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {grant}",
        )
        .status_code
        == 400
    )


def test_android_does_not_suppress_push_but_browsers_do(monkeypatch):
    from twicc import presence

    monkeypatch.setattr(presence, "_last_active", {})
    monkeypatch.setattr(presence, "_browser_clients", {})
    clock = [1000.0]
    monkeypatch.setattr(presence.time, "monotonic", lambda: clock[0])
    presence.touch("mobile", "android", "phone")
    assert presence.is_user_present()
    assert not presence.is_browser_present()
    presence.touch("desktop", "browser", "computer")
    assert presence.is_browser_present()
    clock[0] += 301
    assert not presence.is_browser_present()
    # A late native handshake corrects this connection's earlier classification.
    presence.touch("mobile", "browser", "phone")
    presence.touch("mobile", "android", "phone")
    assert not presence.is_browser_present()


@pytest.mark.django_db(transaction=True)
def test_delivery_respects_choices_permission_and_browser_presence(push_server, monkeypatch):
    from twicc.core.models import Project, Session

    project = Project.objects.create(id="p", directory="/tmp/android-push")
    Session.objects.create(id="s", project=project, provider="codex", file_path="s.jsonl")
    from twicc.android_push import storage, delivery
    from twicc import presence

    client, _ = push_server
    body = registration()
    grant = client.post("/api/android-push/", data=body, content_type="application/json").json()["token"]
    Client().put(
        "/api/auth/android-push/",
        data={"device_id": body["device_id"], "subscription": subscription()},
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {grant}",
    )
    sent = []

    async def send(device, payload):
        sent.append(payload)

    monkeypatch.setattr(delivery, "_send_one", send)
    monkeypatch.setattr(presence, "is_browser_present", lambda: False)
    asyncio.run(delivery.send("pending_request", TITLE, BODY))
    assert sent == []
    asyncio.run(delivery.send("user_turn", TITLE, BODY, path="/project/p/session/s"))
    assert len(sent) == 1
    assert sent[0]["path"] == "/project/p/session/s"
    monkeypatch.setattr(presence, "is_browser_present", lambda: True)
    asyncio.run(delivery.send("user_turn", TITLE, BODY))
    assert len(sent) == 1
    device = storage.read_device(body["device_id"])
    device["enabled"] = False
    storage.save_device(device)
    monkeypatch.setattr(presence, "is_browser_present", lambda: False)
    asyncio.run(delivery.send("user_turn", TITLE, BODY))
    assert len(sent) == 1


def test_real_events_do_not_require_apprise_targets(monkeypatch):
    from types import SimpleNamespace
    from twicc import external_notifications as events
    from twicc.android_push import delivery
    from twicc.agent.states import AgentState

    sent = []
    monkeypatch.setattr(delivery, "dispatch", lambda *args, **kw: sent.append((args, kw)))
    monkeypatch.setattr(events, "read_synced_settings", dict)
    monkeypatch.setattr(events, "_last_seen", {})
    monkeypatch.setattr(events, "get_provider_helpers", lambda _: SimpleNamespace(LABEL="Codex"))
    info = SimpleNamespace(
        session_id="s",
        project_id="p",
        provider="codex",
        state=AgentState.USER_TURN,
        pending_requests=[],
        background_work_in_progress={},
    )
    events.notify_agent_event(info, "Session", "Project", None)
    events.notify_agent_event(info, "Session", "Project", None)
    assert len(sent) == 1
    assert sent[0][0][0] == "user_turn"
    assert sent[0][1]["path"] == "/project/p/session/s"
    info.pending_requests = [SimpleNamespace(request_type="ask_user_question")]
    events.notify_agent_event(info, "Session", "Project", None, True)
    assert sent[-1][0][0] == "pending_request"
    events.notify_extra_usage_started(
        "codex", SimpleNamespace(extra_usage_utilization=None, extra_usage_remaining_credits=20), {}
    )
    assert sent[-1][0][0] == "extra_usage"
    assert sent[-1][1]["action"] == "home"
    peer = SimpleNamespace(name="Alice", remote_display_name="Alice", base_url="https://peer.example")
    events.notify_peer_request(peer)
    assert sent[-1][1]["action"] == "peerRequests"
    events.notify_peer_message(
        SimpleNamespace(id=42, peer=peer, reply_to_message_id=None, title="Question", payload={"text": "Hello"})
    )
    assert sent[-1][1]["action"] == "peerInbox"
    assert sent[-1][1]["detail"] == "42"


@pytest.mark.django_db(transaction=True)
def test_real_encryption_and_stale_endpoint_retirement(push_server, monkeypatch):
    from twicc.core.models import Project, Session

    project = Project.objects.create(id="p", directory="/tmp/android-push")
    Session.objects.create(id="s", project=project, provider="codex", file_path="s.jsonl")
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import serialization
    import http_ece
    import requests
    from twicc.android_push import delivery, storage

    client, _ = push_server
    body = registration()
    token = client.post("/api/android-push/", data=body, content_type="application/json").json()["token"]
    receiver = ec.generate_private_key(ec.SECP256R1())
    public = receiver.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    address = subscription()
    address["keys"]["p256dh"] = base64.urlsafe_b64encode(public).decode().rstrip("=")
    native = Client()
    update = {"device_id": body["device_id"], "subscription": address}
    assert (
        native.put(
            "/api/auth/android-push/",
            data=update,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        ).status_code
        == 200
    )
    captured = []

    def post(session, url, **kwargs):
        assert url == address["endpoint"]
        assert kwargs["headers"]["ttl"] == "300"
        assert kwargs["headers"]["urgency"] == "high"
        assert kwargs["headers"]["authorization"].startswith("vapid t=")
        assert kwargs["timeout"] == 15
        plaintext = http_ece.decrypt(kwargs["data"], private_key=receiver, auth_secret=b"a" * 16, version="aes128gcm")
        assert len(plaintext) <= 3900
        captured.append(orjson.loads(plaintext))
        result = requests.Response()
        result.status_code = 201
        result._content = b""
        return result

    # Each push goes through its own throwaway requests session (transport.new_session).
    monkeypatch.setattr(requests.Session, "post", post)
    monkeypatch.setattr(delivery.presence, "is_browser_present", lambda: False)
    asyncio.run(delivery.send("user_turn", TITLE, ui_message("session.notifications.body", {"project": "Project", "session": "😀" * 8000}), path="/project/p/session/s"))
    assert captured[0]["type"] == "twicc.notification"
    assert captured[0]["version"] == 2
    assert captured[0]["title_ui_message"] == TITLE
    assert "title" not in captured[0] and "body" not in captured[0]
    snapshot = storage.read_device(body["device_id"])
    # An old in-flight rejection cannot erase an endpoint that already rotated.
    update["subscription"] = subscription("rotated")
    native.put(
        "/api/auth/android-push/", data=update, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}"
    )
    storage.retire_subscription(snapshot)
    assert storage.read_device(body["device_id"])["subscription"] == update["subscription"]

    def expired(*args, **kwargs):
        result = requests.Response()
        result.status_code = 410
        result._content = b""
        return result

    monkeypatch.setattr(requests.Session, "post", expired)
    # Supply a real receiver key, even for a rejected delivery.
    update["subscription"]["keys"]["p256dh"] = address["keys"]["p256dh"]
    native.put(
        "/api/auth/android-push/", data=update, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}"
    )
    delivery._post(storage.read_device(body["device_id"]), {"type": "test"})
    assert storage.read_device(body["device_id"])["subscription"] is None
    # A scoped grant still renews an expired subscription without browser cookies.
    assert (
        native.put(
            "/api/auth/android-push/",
            data=update,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {token}",
        ).status_code
        == 200
    )


@pytest.mark.django_db(transaction=True)
def test_session_dismissals_ignore_browser_presence_and_notification_choices(push_server, monkeypatch):
    from twicc.android_push import delivery

    client, _ = push_server
    body = registration()
    body['preferences'] = choices(user_turn=False)
    token = client.post('/api/android-push/', data=body, content_type='application/json').json()['token']
    Client().put('/api/auth/android-push/', data={'device_id': body['device_id'], 'subscription': subscription()},
                 content_type='application/json', HTTP_AUTHORIZATION=f'Bearer {token}')
    monkeypatch.setattr(delivery.presence, 'is_browser_present', lambda: True)
    sent = []

    async def capture(device, payload):
        sent.append(payload)

    monkeypatch.setattr(delivery, '_send_one', capture)
    ids = [f'session-{i:03d}-' + 'a' * 70 for i in range(75)]
    asyncio.run(delivery.send_dismissals(ids + [ids[0]]))
    assert {sid for payload in sent for sid in payload['session_ids']} == set(ids)
    assert sum(len(payload['session_ids']) for payload in sent) == len(ids)
    assert all(payload['type'] == 'twicc.dismiss_sessions' for payload in sent)
    assert all(len(orjson.dumps(payload)) <= 3900 for payload in sent)
    assert all('title' not in payload and 'body' not in payload for payload in sent)


def test_session_dismissals_can_target_only_some_notification_kinds(monkeypatch):
    from twicc.android_push import delivery

    monkeypatch.setattr(delivery.storage, 'devices', lambda **_: [{'preferences': choices()}])
    sent = []

    async def capture(device, payload):
        sent.append(payload)

    monkeypatch.setattr(delivery, '_send_one', capture)
    asyncio.run(delivery.send_dismissals(['s'], kinds=['pending_request', 'pending_request']))
    asyncio.run(delivery.send_dismissals(['s']))
    asyncio.run(delivery.send_dismissals(['s'], kinds=['unknown']))
    assert [payload.get('kinds') for payload in sent] == [['pending_request'], None]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('flag', ['archived', 'hidden'])
def test_notification_delivery_drops_sessions_that_are_no_longer_visible(push_server, monkeypatch, flag):
    from twicc.android_push import delivery
    from twicc.core.models import Project, Session

    client, _ = push_server
    project = Project.objects.create(id='p', directory='/tmp/android-push')
    session = Session.objects.create(id='s', project=project, provider='codex', file_path='s.jsonl', **{flag: True})
    body = registration()
    token = client.post('/api/android-push/', data=body, content_type='application/json').json()['token']
    Client().put('/api/auth/android-push/', data={'device_id': body['device_id'], 'subscription': subscription()},
                 content_type='application/json', HTTP_AUTHORIZATION=f'Bearer {token}')
    monkeypatch.setattr(delivery.presence, 'is_browser_present', lambda: False)
    sent = []

    async def capture(device, payload):
        sent.append(payload)

    monkeypatch.setattr(delivery, '_send_one', capture)
    asyncio.run(delivery.send('user_turn', TITLE, BODY, path='/project/p/session/s'))
    assert sent == []
    setattr(session, flag, False)
    session.save(update_fields=[flag])
    asyncio.run(delivery.send('user_turn', TITLE, BODY, path='/project/p/session/s'))
    assert len(sent) == 1


def test_push_timestamps_describe_the_event_not_delayed_delivery(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from twicc.android_push import delivery

    event_time = datetime(2026, 11, 7, 12, tzinfo=UTC)
    clock = [event_time]

    class Clock:
        @staticmethod
        def now(tz):
            return clock[0]

    monkeypatch.setattr(delivery, 'datetime', Clock)
    monkeypatch.setattr(delivery.presence, 'is_browser_present', lambda: False)
    monkeypatch.setattr(delivery.storage, 'devices', lambda **_: [{'preferences': choices()}])
    sent = []

    async def capture(device, payload):
        sent.append(payload)

    monkeypatch.setattr(delivery, '_send_one', capture)

    async def scenario():
        delivery.dispatch('user_turn', TITLE, BODY)
        delivery.dismiss_sessions(['s'])
        clock[0] += timedelta(seconds=30)
        await asyncio.gather(*list(delivery._tasks))

    asyncio.run(scenario())
    assert {payload['type'] for payload in sent} == {'twicc.notification', 'twicc.dismiss_sessions'}
    assert all(payload['sent_at'] == event_time.isoformat() for payload in sent)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('messages,already_read,expected', [
    ([{'type': 'session_viewed', 'session_id': 'a'}], False, ['a']),
    ([{'type': 'mark_session_read_state', 'session_id': 'a', 'unread': False}], False, ['a']),
    ([{'type': 'mark_session_read_state', 'session_id': sid, 'unread': False} for sid in ('a', 'b')], False, ['a', 'b']),
    ([{'type': 'mark_session_read_state', 'session_id': 'a', 'unread': False}], True, ['a']),
    ([{'type': 'mark_session_read_state', 'session_id': 'a', 'unread': True}], True, []),
    ([{'type': 'mark_session_read_state', 'session_id': 'missing', 'unread': False}], False, []),
    ([{'type': 'session_viewed', 'session_id': 'missing'}], False, []),
    ([{'type': 'mark_session_read_state', 'session_id': 'a'}], False, []),
], ids=['viewed', 'mark-read', 'bulk-mark-read', 'already-read', 'mark-unread', 'missing-mark-read', 'missing-viewed', 'invalid-mark'])
def test_read_actions_dismiss_only_the_target_sessions(push_server, monkeypatch, messages, already_read, expected):
    from channels.layers import InMemoryChannelLayer
    from datetime import timedelta
    from django.utils import timezone
    from tests.db_write_helpers import run_with_direct_writes
    from twicc.android_push import delivery
    from twicc.asgi import WSConsumer
    from twicc.core.models import Project, Session

    project = Project.objects.create(id='p', directory='/tmp/android-push-read')
    before = timezone.now() - timedelta(days=1) if already_read else None
    for sid in ('a', 'b', 'other'):
        Session.objects.create(id=sid, project=project, provider='codex', file_path=f'{sid}.jsonl', last_viewed_at=before)
    client, _ = push_server
    body = registration()
    body['preferences'] = choices(user_turn=False)
    token = client.post('/api/android-push/', data=body, content_type='application/json').json()['token']
    response = Client().put('/api/auth/android-push/',
        data={'device_id': body['device_id'], 'subscription': subscription()},
        content_type='application/json', HTTP_AUTHORIZATION=f'Bearer {token}')
    assert response.status_code == 200
    monkeypatch.setattr(delivery.presence, 'is_browser_present', lambda: True)
    sent = []

    async def capture(device, payload):
        sent.append(payload)

    monkeypatch.setattr(delivery, '_send_one', capture)

    async def scenario():
        consumer = WSConsumer()
        consumer.channel_layer = InMemoryChannelLayer()
        for message in messages:
            await consumer.receive_json(message)
        if delivery._tasks:
            await asyncio.gather(*list(delivery._tasks))

    run_with_direct_writes(scenario)
    # Each action schedules its own delivery. Check the recipients and their counts in any order.
    assert sorted(sid for payload in sent for sid in payload['session_ids']) == sorted(expected)
    assert all(payload['type'] == 'twicc.dismiss_sessions' for payload in sent)
    assert all('title' not in payload and 'body' not in payload for payload in sent)
    for payload in sent:
        assert payload['sent_at'] == Session.objects.get(id=payload['session_ids'][0]).last_viewed_at.isoformat()
    for sid in expected:
        assert Session.objects.get(id=sid).last_viewed_at > (before or timezone.now() - timedelta(minutes=1))
    assert Session.objects.get(id='other').last_viewed_at == before
    if any(message.get('unread') is True for message in messages):
        assert Session.objects.get(id='a').last_viewed_at is None


def renew(client, body, token, **changes):
    return client.put("/api/auth/android-push/", data={
        "device_id": body["device_id"], "subscription": subscription(), **changes,
    }, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}")


@pytest.mark.django_db(transaction=True)
def test_old_registration_does_not_receive_structured_push(push_server, monkeypatch):
    from twicc.android_push import delivery, storage

    client, _ = push_server
    body = registration()
    body.pop("notification_payload_version")
    response = client.post("/api/android-push/", data=body, content_type="application/json")
    assert response.json()["protocol"] == 1
    assert response.json()["notification_payload_version"] == 2
    assert renew(Client(), body, response.json()["token"]).status_code == 200
    sent = []

    async def capture(device, payload):
        sent.append(payload)

    monkeypatch.setattr(delivery, "_send_one", capture)
    monkeypatch.setattr(delivery.presence, "is_browser_present", lambda: False)
    asyncio.run(delivery.send("user_turn", TITLE, BODY))
    assert sent == []
    assert storage.read_device(body["device_id"]) is not None
    asyncio.run(delivery.send_dismissals(["session"]))
    assert [payload["type"] for payload in sent] == ["twicc.dismiss_sessions"]


def test_confirmed_version_survives_old_renewal(push_server):
    from twicc.android_push import storage

    client, _ = push_server
    body = registration()
    token = client.post("/api/android-push/", data=body, content_type="application/json").json()["token"]
    response = renew(Client(), body, token)
    assert response.status_code == 200
    assert response.json()["notification_payload_version"] == 2
    assert storage.read_device(body["device_id"])["notification_payload_version"] == 2


def test_upgrade_promotes_registration_without_page(push_server):
    from twicc.android_push import storage

    client, root = push_server
    body = registration()
    body.pop("notification_payload_version")
    token = client.post("/api/android-push/", data=body, content_type="application/json").json()["token"]
    assert renew(Client(), body, token).status_code == 200
    assert storage.devices(notification_payload_version=2) == []
    response = renew(Client(), body, token, notification_payload_version=2)
    assert response.status_code == 200
    assert response.json()["notification_payload_version"] == 2
    assert len(storage.devices(notification_payload_version=2)) == 1
    saved = orjson.loads((root / "android-push/devices" / f"{body['device_id']}.json").read_bytes())
    assert set(saved) == {"device_id", "name", "preferences", "enabled", "fingerprint", "token_hash", "subscription", "notification_payload_version"}
    rotated = subscription("rotated")
    assert renew(Client(), body, token, subscription=rotated).status_code == 200
    assert storage.read_device(body["device_id"])["subscription"] == rotated


@pytest.mark.parametrize("capability", [1, 3, True, "2", None, 2.0])
def test_invalid_payload_capability_preserves_auth_and_registration(push_server, capability):
    from twicc.android_push import storage

    client, _ = push_server
    body = registration()
    token = client.post("/api/android-push/", data=body, content_type="application/json").json()["token"]
    before = storage.read_device(body["device_id"])
    assert renew(Client(), body, "wrong", notification_payload_version=capability).status_code == 401
    assert renew(Client(), body, token, notification_payload_version=capability).status_code == 400
    assert storage.read_device(body["device_id"]) == before
    body["notification_payload_version"] = capability
    assert client.post("/api/android-push/", data=body, content_type="application/json").status_code == 400
    assert storage.read_device(body["device_id"]) == before


def test_legacy_reenrollment_replaces_capability_for_the_new_grant(push_server):
    from twicc.android_push import storage

    client, _ = push_server
    body = registration()
    client.post("/api/android-push/", data=body, content_type="application/json")
    body.pop("notification_payload_version")
    assert client.post("/api/android-push/", data=body, content_type="application/json").status_code == 200
    assert storage.read_device(body["device_id"]).get("notification_payload_version") != 2
