"""Timeline rows of the peer message write sites (spec 2026-11-20-timeline-peer-events, §4.2, §5.1, §6)."""

import asyncio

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
from twicc.core.services import peer_messages, peer_mutation
from twicc.core.services.peer_tokens import mint_token
from twicc.peer import inbound_views
from twicc.request_origin import agent_cli_origin, origin_scope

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
        "reply_to_ours": True, "reply_to_title": "Question",
    }


def test_a_reply_to_our_message_records_the_marker_and_our_title(client):
    peer = _active_peer()
    sent = _out_message(peer, title="Question")
    assert _post(client, "/peer/messages/", _wire_body(reply_to=sent.message_id), bearer=peer.token_ours).status_code == 202
    [row] = _rows(TimelineKind.PEER_MESSAGE_RECEIVED)
    assert row.data["reply_to_ours"] is True
    assert row.data["reply_to_title"] == "Question"
    assert row.data["title"] == "Recap of the day"


@pytest.mark.parametrize("parent", ["received", "unknown", "root"])
def test_other_received_messages_record_no_marker(client, parent):
    peer = _active_peer()
    body = _wire_body()
    if parent == "received":
        body["reply_to"] = _in_message(peer, title="Their subject").message_id
    elif parent == "unknown":
        body["reply_to"] = "pm_" + "z" * 16
    assert _post(client, "/peer/messages/", body, bearer=peer.token_ours).status_code == 202
    [row] = _rows(TimelineKind.PEER_MESSAGE_RECEIVED)
    assert (row.data["reply_to_ours"], row.data["reply_to_title"]) == (False, "")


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
    assert rows[3].data == {"peer_id": peer.id, "label": "alice", "claimed": False, "reconnect": False}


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


def test_agent_authored_send_row_names_the_agent(monkeypatch):
    """A send under an agent origin (``twicc peer-send`` from a session): the row names that session."""
    _active_peer()
    session = _session("agent")
    _patch_post_message(monkeypatch, 202)

    async def send():
        with origin_scope(agent_cli_origin(session.id)):
            return await peer_messages.send_peer_message_from_payload(
                {"peer": "alice", "title": "T", "text": TEXT, "origin_session_id": session.id},
            )

    assert _run(send).success
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_MESSAGE_SENT
    assert (row.actor, row.via, row.actor_ref) == ("agent", "cli", session.id)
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


def test_resolution_callback_of_a_failed_message_writes_its_row(client):
    """``failed`` is our verdict: the peer's answer proves the message arrived, and replaces it."""
    peer = _active_peer()
    message = _out_message(peer, status=PeerMessageStatus.FAILED, resolved_at=timezone.now())
    path = f"/peer/messages/{message.message_id}/status/"
    assert _post(client, path, {"status": "delivered"}, bearer=peer.token_ours).status_code == 200
    assert _post(client, path, {"status": "refused"}, bearer=peer.token_ours).status_code == 200
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_MESSAGE_RESOLVED
    assert row.data["status"] == "delivered"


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


# ── Cancellation: the paths that answer or call back a peer ─────────────────

def _make_pending_sent_peer():
    return Peer.objects.create(
        name="bob", base_url="https://bob.example.com", state=PeerState.PENDING_SENT, token_ours=mint_token(),
        paired_local_base_url=ME, code_confirmed_at=timezone.now(),
    )


def _cancelled_sites():
    """[id, setup() -> call factory, expected kind] of each shielded timeline write."""
    def receive():
        peer = _active_peer()
        return lambda: peer_messages.receive_peer_message(peer, _wire_body())

    def status_callback():
        peer = _active_peer()
        message = _out_message(peer)
        return lambda: peer_messages.apply_status_callback(peer, message.message_id, PeerMessageStatus.DONE)

    def delivered():
        message = _in_message(_active_peer())
        target = _session("target")
        return lambda: peer_messages.mark_delivered(message, session_id=target.id)

    def done():
        message = _in_message(_active_peer())
        return lambda: peer_messages.mark_done(message)

    def request_received():
        return lambda: peer_mutation.register_incoming_request(
            display_name="carol", base_url="https://carol.example.com", token="tok-" + "c" * 40,
        )

    def accepted():
        peer = _make_pending_sent_peer()
        return lambda: peer_mutation.apply_handshake_accept(peer.id, token="their-token", display_name="bob-remote")

    return [
        pytest.param(receive, TimelineKind.PEER_MESSAGE_RECEIVED, id="receive_peer_message"),
        pytest.param(status_callback, TimelineKind.PEER_MESSAGE_RESOLVED, id="apply_status_callback"),
        pytest.param(delivered, TimelineKind.PEER_MESSAGE_DELIVERED, id="mark_delivered"),
        pytest.param(done, TimelineKind.PEER_MESSAGE_DONE, id="resolve_without_agent"),
        pytest.param(request_received, TimelineKind.PEER_REQUEST_RECEIVED, id="register_incoming_request"),
        pytest.param(accepted, TimelineKind.PEER_ACCEPTED, id="apply_handshake_accept"),
    ]


@pytest.mark.parametrize(("setup", "kind"), _cancelled_sites())
def test_cancelled_request_still_writes_its_row(monkeypatch, setup, kind):
    """A client disconnect cancels the request while its timeline write waits for the write lock: the row
    is still written once the lock is free."""
    call = setup()
    state = {}

    async def blocking_lock(coro_factory):
        # Stand-in for the write lock of the timeline writes only: it blocks until the test releases it.
        state["waiting"].set()
        await state["release"].wait()
        result = await coro_factory()
        state["written"].set()
        return result

    monkeypatch.setattr("twicc.core.services.timeline_peers.run_under_db_write_lock", blocking_lock)

    async def scenario():
        state.update(waiting=asyncio.Event(), release=asyncio.Event(), written=asyncio.Event())
        request = asyncio.create_task(call())
        await asyncio.wait_for(state["waiting"].wait(), 5)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        state["release"].set()
        await asyncio.wait_for(state["written"].wait(), 5)

    _run(scenario)
    assert [row.kind for row in _rows()] == [kind]
