"""Timeline rows of the peer message write sites (spec 2026-11-20-timeline-peer-events, §4.2, §5.1, §6)."""

import orjson
import pytest
from django.test import AsyncClient
from django.utils import timezone

from tests.db_write_helpers import run_with_direct_writes
from twicc.core.models import (
    Peer,
    PeerMessage,
    PeerMessageDirection,
    PeerMessageStatus,
    PeerState,
    Project,
    Session,
    SessionType,
    TimelineEvent,
    TimelineKind,
)
from twicc.core.services import peer_messages
from twicc.core.services.peer_tokens import mint_token
from twicc.peer import inbound_views

pytestmark = pytest.mark.django_db(transaction=True)

ME = "https://me.example.com"
TEXT = "the secret message body"


# ── Fixtures (pattern of tests/test_peer_messages.py) ───────────────────────

@pytest.fixture
def client(settings):
    settings.TWICC_PASSWORD_HASH = ""
    return AsyncClient()


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    inbound_views._handshake_attempts.clear()
    inbound_views._verify_attempts.clear()
    yield
    inbound_views._handshake_attempts.clear()
    inbound_views._verify_attempts.clear()


@pytest.fixture(autouse=True)
def peer_host(monkeypatch):
    monkeypatch.setattr("twicc.synced_settings.read_synced_settings", lambda: {"peerBaseUrl": ME})


@pytest.fixture(autouse=True)
def broadcasts(monkeypatch):
    events = []

    async def _record(data):
        events.append(data)

    monkeypatch.setattr("twicc.core.services.peer_mutation._broadcast", _record)
    monkeypatch.setattr("twicc.core.services.peer_messages._broadcast", _record)
    return events


@pytest.fixture(autouse=True)
def status_callbacks(monkeypatch):
    calls = []

    async def _fake(base_url, *, bearer, message_id, status):
        calls.append({"message_id": message_id, "status": status})
        return 200, {}

    monkeypatch.setattr("twicc.peer.outbound.post_status", _fake)
    return calls


def _run(factory):
    """Run ``await factory()`` with lock-guarded writes run directly (the recording helpers included)."""
    return run_with_direct_writes(factory)


def _post(client, path, body, *, bearer=None):
    headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
    return _run(lambda: client.post(
        path, data=orjson.dumps(body), content_type="application/json", headers=headers,
    ))


def _patch_post_message(monkeypatch, status=202):
    async def _fake(base_url, *, bearer, body):
        return status, {}
    monkeypatch.setattr("twicc.peer.outbound.post_message", _fake)


def _active_peer(**kw):
    defaults = {
        "name": "alice", "base_url": "https://alice.example.com", "state": PeerState.ACTIVE,
        "token_ours": mint_token(), "token_theirs": "their-" + "t" * 30,
        "paired_local_base_url": ME,
    }
    defaults.update(kw)
    return Peer.objects.create(**defaults)


def _session(name):
    now = timezone.now()
    project = Project.objects.create(id=f"-tmp-{name}", directory=f"/tmp/{name}")
    return Session.objects.create(
        id=f"sess-{name}", project=project, provider="claude_code",
        file_path=f"{name}.jsonl", type=SessionType.SESSION, title=name,
        created_at=now, last_new_content_at=now,
    )


def _out_message(peer, **kw):
    message_id = kw.get("message_id", "pm_" + "b" * 16)
    defaults = {
        "peer": peer, "direction": PeerMessageDirection.OUT, "message_id": message_id,
        "thread_id": message_id, "title": "Question", "payload": {"text": TEXT},
        "origin": {"sent_at": "2026-07-24T12:00:00+00:00"}, "status": PeerMessageStatus.PENDING,
    }
    defaults.update(kw)
    return PeerMessage.objects.create(**defaults)


def _in_message(peer, **kw):
    message_id = kw.get("message_id", "pm_" + "c" * 16)
    defaults = {
        "peer": peer, "direction": PeerMessageDirection.IN, "message_id": message_id,
        "thread_id": message_id, "title": "Answer", "payload": {"text": TEXT},
        "origin": {"sent_at": "2026-07-24T12:00:00+00:00"}, "status": PeerMessageStatus.PENDING,
    }
    defaults.update(kw)
    return PeerMessage.objects.create(**defaults)


def _wire_body(**overrides):
    body = {
        "message_id": "pm_" + "a" * 16, "title": "Recap of the day",
        "payload": {"text": TEXT}, "origin": {"sent_at": "2026-07-24T12:00:00+00:00"},
    }
    body.update(overrides)
    return body


def _rows(kind=None):
    rows = TimelineEvent.objects.order_by("id")
    if kind is not None:
        rows = rows.filter(kind=kind)
    return list(rows)


def _place(row):
    return row.session_id, row.project_id


def _assert_by_peer(row, peer_id, name):
    assert (row.actor, row.via, row.actor_ref, row.actor_name) == ("external", "peer", peer_id, name)


def _assert_by_user(row):
    assert (row.actor, row.via) == ("user", "ui")


# ── peer_message.received ───────────────────────────────────────────────────

def test_received_message_row_is_placed_by_its_thread(client):
    peer = _active_peer()
    session = _session("origin")
    sent = _out_message(peer, origin_session=session)
    res = _post(client, "/peer/messages/", _wire_body(reply_to=sent.message_id), bearer=peer.token_ours)
    assert res.status_code == 202
    received = PeerMessage.objects.get(direction=PeerMessageDirection.IN)
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_MESSAGE_RECEIVED
    assert _place(row) == (session.id, session.project_id)
    _assert_by_peer(row, peer.id, "alice")
    assert row.data == {
        "peer_id": peer.id, "message_pk": received.pk, "message_id": received.message_id,
        "direction": "in", "title": "Recap of the day", "peer_label": "alice", "peer_claimed": False,
        "status": None, "redelivery": False, "old_project_id": None, "new_project_id": None,
    }


def test_received_root_message_is_an_instance_row(client):
    peer = _active_peer(name="", remote_display_name="Alice claimed")
    assert _post(client, "/peer/messages/", _wire_body(), bearer=peer.token_ours).status_code == 202
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_MESSAGE_RECEIVED
    assert _place(row) == (None, None)
    _assert_by_peer(row, peer.id, "Alice claimed")
    assert row.data["peer_label"] == "Alice claimed" and row.data["peer_claimed"] is True


def test_replayed_message_writes_no_row(client):
    peer = _active_peer()
    assert _post(client, "/peer/messages/", _wire_body(), bearer=peer.token_ours).status_code == 202
    assert _post(client, "/peer/messages/", _wire_body(), bearer=peer.token_ours).status_code == 202
    assert len(_rows()) == 1


# ── peer_message.delivered / session_linked ─────────────────────────────────

def test_every_delivery_writes_a_row():
    peer = _active_peer()
    message = _in_message(peer)
    first, second = _session("first"), _session("second")
    assert _run(lambda: peer_messages.mark_delivered(message, session_id=first.id))[0]
    assert _run(lambda: peer_messages.mark_delivered(message, session_id=second.id, redeliver=True))[0]
    rows = _rows()
    assert [row.kind for row in rows] == [TimelineKind.PEER_MESSAGE_DELIVERED] * 2
    assert [_place(row) for row in rows] == [(first.id, first.project_id), (second.id, second.project_id)]
    assert [row.data["redelivery"] for row in rows] == [False, True]
    for row in rows:
        _assert_by_user(row)


def test_delivery_to_a_draft_then_link():
    peer = _active_peer()
    thread_session = _session("thread")
    sent = _out_message(peer, origin_session=thread_session)
    message = _in_message(peer, reply_to=sent.message_id, reply_to_message=sent, thread_id=sent.thread_id)
    assert _run(lambda: peer_messages.mark_delivered(message))[0]
    [delivered] = _rows()
    assert delivered.kind == TimelineKind.PEER_MESSAGE_DELIVERED
    # Never the thread's session: the message goes to the draft, not there (spec §5.1).
    assert _place(delivered) == (None, thread_session.project_id)
    assert delivered.data["redelivery"] is False

    draft = _session("draft")
    assert _run(lambda: peer_messages.link_delivered_session(message, draft.id))[0]
    linked = _rows(TimelineKind.PEER_MESSAGE_SESSION_LINKED)
    assert [_place(row) for row in linked] == [(draft.id, draft.project_id)]
    _assert_by_user(linked[0])
    # A late link on a message already linked fills nothing: no row.
    assert _run(lambda: peer_messages.link_delivered_session(message, thread_session.id))[0]
    assert len(_rows()) == 2


def test_done_and_refused_rows_follow_the_delivered_session():
    peer = _active_peer()
    message = _in_message(peer)
    target = _session("target")
    assert _run(lambda: peer_messages.mark_delivered(message, session_id=target.id))[0]
    assert _run(lambda: peer_messages.mark_done(message))[0]
    assert _run(lambda: peer_messages.refuse_peer_message(message))[0]
    rows = _rows()
    assert [row.kind for row in rows] == [
        TimelineKind.PEER_MESSAGE_DELIVERED, TimelineKind.PEER_MESSAGE_DONE, TimelineKind.PEER_MESSAGE_REFUSED,
    ]
    assert {_place(row) for row in rows} == {(target.id, target.project_id)}
    # A refusal of a message never delivered is an instance row.
    other = _in_message(peer, message_id="pm_" + "d" * 16)
    assert _run(lambda: peer_messages.refuse_peer_message(other))[0]
    assert _place(_rows()[-1]) == (None, None)
    # A no-op resolution writes no row.
    assert not _run(lambda: peer_messages.refuse_peer_message(other))[0]
    assert len(_rows()) == 4


# ── peer_message.project_changed ────────────────────────────────────────────

def test_project_change_rows():
    peer = _active_peer()
    message = _in_message(peer)
    p1 = Project.objects.create(id="-tmp-p1", directory="/tmp/p1")
    p2 = Project.objects.create(id="-tmp-p2", directory="/tmp/p2")
    assert _run(lambda: peer_messages.attach_project(message, p1.id))[0]
    # The same project again changes nothing: no row.
    assert _run(lambda: peer_messages.attach_project(message, p1.id))[0]
    assert _run(lambda: peer_messages.attach_project(message, p2.id))[0]
    assert _run(lambda: peer_messages.attach_project(message, None))[0]
    rows = _rows()
    assert [row.kind for row in rows] == [TimelineKind.PEER_MESSAGE_PROJECT_CHANGED] * 3
    assert [_place(row) for row in rows] == [(None, p1.id), (None, p2.id), (None, p2.id)]
    assert [(row.data["old_project_id"], row.data["new_project_id"]) for row in rows] == [
        (None, p1.id), (p1.id, p2.id), (p2.id, None),
    ]
    for row in rows:
        _assert_by_user(row)


# ── peer_message.sent / failed, peer.broken ─────────────────────────────────

def test_send_success_and_failure(monkeypatch):
    peer = _active_peer()

    def send(**extra):
        return _run(lambda: peer_messages.send_peer_message_from_payload(
            {"peer": "alice", "title": "T", "text": TEXT, **extra},
        ))

    _patch_post_message(monkeypatch, 202)
    assert send().success
    _patch_post_message(monkeypatch, 500)
    assert not send().success
    # Refused before any message is stored: no row.
    assert not send(text="").success
    _patch_post_message(monkeypatch, 403)
    assert not send().success

    rows = _rows()
    assert [row.kind for row in rows] == [
        TimelineKind.PEER_MESSAGE_SENT, TimelineKind.PEER_MESSAGE_FAILED,
        TimelineKind.PEER_MESSAGE_FAILED, TimelineKind.PEER_BROKEN,
    ]
    messages = list(PeerMessage.objects.order_by("pk"))
    assert [row.data["message_pk"] for row in rows[:3]] == [m.pk for m in messages]
    assert all(row.data["direction"] == "out" for row in rows[:3])
    for row in rows:
        _assert_by_user(row)
    assert rows[3].reason == "remote_credential_rejected"
    assert rows[3].data == {"peer_id": peer.id, "label": "alice", "claimed": False}


def test_broken_on_send_is_an_instance_row(monkeypatch):
    _active_peer()
    session = _session("sender")
    _patch_post_message(monkeypatch, 403)
    result = _run(lambda: peer_messages.send_peer_message_from_payload(
        {"peer": "alice", "title": "T", "text": TEXT, "origin_session_id": session.id},
    ))
    assert not result.success
    failed, broken = _rows()
    assert failed.kind == TimelineKind.PEER_MESSAGE_FAILED
    assert _place(failed) == (session.id, session.project_id)
    assert broken.kind == TimelineKind.PEER_BROKEN
    assert _place(broken) == (None, None)


def test_sent_row_is_placed_by_its_session(monkeypatch):
    _active_peer()
    session = _session("sender")
    _patch_post_message(monkeypatch, 202)
    assert _run(lambda: peer_messages.send_peer_message_from_payload(
        {"peer": "alice", "title": "T", "text": TEXT, "origin_session_id": session.id},
    )).success
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_MESSAGE_SENT
    assert _place(row) == (session.id, session.project_id)


# ── peer_message.resolved ───────────────────────────────────────────────────

def test_resolution_callback_row(client):
    peer = _active_peer()
    session = _session("sender")
    message = _out_message(peer, origin_session=session)
    path = f"/peer/messages/{message.message_id}/status/"
    assert _post(client, path, {"status": "done"}, bearer=peer.token_ours).status_code == 200
    assert _post(client, path, {"status": "refused"}, bearer=peer.token_ours).status_code == 200
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_MESSAGE_RESOLVED
    assert _place(row) == (session.id, session.project_id)
    _assert_by_peer(row, peer.id, "alice")
    assert row.data["status"] == "done"
    assert row.data["message_pk"] == message.pk and row.data["direction"] == "out"


def test_resolution_callback_of_a_failed_message_writes_no_row(client):
    peer = _active_peer()
    message = _out_message(peer, status=PeerMessageStatus.FAILED, resolved_at=timezone.now())
    path = f"/peer/messages/{message.message_id}/status/"
    assert _post(client, path, {"status": "delivered"}, bearer=peer.token_ours).status_code == 200
    assert _rows() == []


# ── Privacy ─────────────────────────────────────────────────────────────────

def test_message_rows_never_store_the_text(client, monkeypatch):
    peer = _active_peer()
    assert _post(client, "/peer/messages/", _wire_body(), bearer=peer.token_ours).status_code == 202
    received = PeerMessage.objects.get(direction=PeerMessageDirection.IN)
    target = _session("target")
    assert _run(lambda: peer_messages.mark_delivered(received, session_id=target.id, note="private note"))[0]
    _patch_post_message(monkeypatch, 202)
    assert _run(lambda: peer_messages.send_peer_message_from_payload(
        {"peer": "alice", "title": "T", "text": TEXT},
    )).success
    rows = _rows()
    assert len(rows) == 3
    for row in rows:
        assert "text" not in row.data
        dumped = orjson.dumps(row.data).decode()
        assert TEXT not in dumped and "private note" not in dumped
