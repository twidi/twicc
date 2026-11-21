"""Peer-messaging timeline kinds, payloads, origin and recording (spec 2026-11-20-timeline-peer-events)."""

import copy
from datetime import timedelta

import pytest
from django.utils import timezone

from tests.db_write_helpers import run_with_direct_writes
from twicc.core.models import (
    Peer, PeerMessage, PeerMessageDirection, PeerMessageStatus, PeerState, Project, Session, TimelineEvent,
    TimelineKind,
)
from twicc.core.services.session_timeline import record_event_sync
from twicc.core.services.timeline_peers import (
    UNAUTHENTICATED_ROWS_PER_DAY, UNAUTHENTICATED_WINDOW, PeerLabel, claimed_label, message_place_sync,
    peer_label, peer_origin, record_peer_event, record_peer_message_event, record_peer_renamed,
    record_peer_request_event, record_unauthenticated_peer_request_event,
)
from twicc.core.timeline import validate_data
from twicc.request_origin import VIA_PEER, VIA_VALUES, RequestOrigin, agent_cli_origin, origin_scope

PEER_KINDS = [k for k in TimelineKind.values if k.startswith(("peer_request.", "peer.", "peer_message."))]


def test_the_eighteen_peer_kinds_exist():
    assert len(PEER_KINDS) == 18
    assert "peer_request.received" in PEER_KINDS and "peer_message.resolved" in PEER_KINDS


def test_peer_payloads_fill_their_defaults():
    assert validate_data("peer_request.received", {"peer_id": "p1", "base_url": "https://a.example"}) == {
        "peer_id": "p1", "base_url": "https://a.example", "label": None, "claimed": False,
        "direction": "received", "reconnect": False}
    assert validate_data(
        "peer_message.sent", {"peer_id": "p1", "message_pk": 3, "message_id": "m", "direction": "out"},
    )["title"] == ""
    with pytest.raises(ValueError):
        validate_data("peer.renamed", {"peer_id": "p1", "old": "a", "new": "b", "token": "x"})


def test_peer_via_is_a_known_via():
    assert VIA_PEER == "peer" and VIA_PEER in VIA_VALUES


# --- Recording module ---------------------------------------------------------------------------------------


def boom(*args, **kwargs):
    raise RuntimeError("boom")


def under(origin, factory):
    """Run ``factory()`` with lock-guarded writes run directly, inside an origin scope."""

    async def runner():
        with origin_scope(origin):
            return await factory()

    return run_with_direct_writes(runner)


def _peer(**kw):
    defaults = {"name": "Alice", "remote_display_name": "alice-claim", "base_url": "https://alice.example",
                "state": PeerState.ACTIVE}
    defaults.update(kw)
    return Peer.objects.create(**defaults)


def _message(peer, message_id, *, direction=PeerMessageDirection.IN, thread_id=None, reply_to_message=None,
             **kw):
    return PeerMessage.objects.create(
        peer=peer, direction=direction, message_id=message_id,
        thread_id=thread_id or (reply_to_message.thread_id if reply_to_message else message_id),
        reply_to=reply_to_message.message_id if reply_to_message else "", reply_to_message=reply_to_message,
        status=PeerMessageStatus.PENDING, payload={"text": "secret text"}, **kw,
    )


@pytest.fixture
def project():
    return Project.objects.create(id="-tl-peers-a", directory="/tmp/tl-peers-a")


@pytest.fixture
def other_project():
    return Project.objects.create(id="-tl-peers-b", directory="/tmp/tl-peers-b")


@pytest.fixture
def session(project):
    return Session.objects.create(id="tl-peers-s1", file_path="tl-peers-s1.jsonl", project=project)


@pytest.fixture
def other_session(other_project):
    return Session.objects.create(id="tl-peers-s2", file_path="tl-peers-s2.jsonl", project=other_project)


def test_labels():
    named = Peer(name="Alice", remote_display_name="alice-claim")
    assert peer_label(named) == PeerLabel("Alice", False)
    assert peer_label(Peer(remote_display_name="alice-claim")) == PeerLabel("alice-claim", True)
    assert peer_label(Peer()) == PeerLabel(None, False)
    assert claimed_label(named) == PeerLabel("alice-claim", True)
    assert claimed_label(Peer(name="Alice")) == PeerLabel(None, True)


def test_peer_origin():
    peer = Peer(id="p-origin", name="Alice")
    assert peer_origin(peer, peer_label(peer)) == RequestOrigin("external", "peer", "p-origin", "Alice")
    assert peer_origin(peer, PeerLabel(None, False)) == RequestOrigin("external", "peer", "p-origin", None)


@pytest.mark.django_db
def test_message_place_order(project, other_project, session, other_session):
    peer = _peer()
    # 1. Own session wins, with that session's project, over a hand-attached project and the thread.
    sent_root = _message(peer, "out-1", direction=PeerMessageDirection.OUT, origin_session=other_session)
    own_out = _message(peer, "out-2", direction=PeerMessageDirection.OUT, reply_to_message=sent_root,
                       origin_session=session, project=other_project)
    own_in = _message(peer, "in-1", reply_to_message=sent_root, delivered_to_session=session)
    assert message_place_sync(own_out) == (session.id, project.id)
    assert message_place_sync(own_in) == (session.id, project.id)
    # 2. Else the hand-attached project, with no session, over the thread's session.
    attached = _message(peer, "in-2", reply_to_message=sent_root, project=project)
    assert message_place_sync(attached) == (None, project.id)
    # 3. Else the thread's session and project, through the reply chain.
    reply = _message(peer, "in-3", reply_to_message=sent_root)
    assert message_place_sync(reply) == (other_session.id, other_project.id)
    # 4. Else nothing, even when another peer's thread has the same thread id and a session.
    other_peer = _peer(name="Bob", base_url="https://bob.example")
    _message(other_peer, "out-3", direction=PeerMessageDirection.OUT, thread_id="lonely", origin_session=session)
    lonely = _message(peer, "lonely")
    assert message_place_sync(lonely) == (None, None)


@pytest.mark.django_db
def test_message_place_of_a_hand_attached_thread_has_no_session(project):
    peer = _peer()
    root = _message(peer, "root", project=project)
    reply = _message(peer, "reply", reply_to_message=root)
    assert message_place_sync(reply) == (None, project.id)


@pytest.mark.django_db(transaction=True)
def test_budget_stops_the_21st_row():
    peer = Peer.objects.create(base_url="https://x.example", state="pending_received", remote_display_name="x")
    for _ in range(20):
        assert run_with_direct_writes(lambda: record_unauthenticated_peer_request_event(
            "peer_request.received", peer, label=claimed_label(peer), reconnect=False)) is not None
    assert run_with_direct_writes(lambda: record_unauthenticated_peer_request_event(
        "peer_request.cancelled", peer, label=claimed_label(peer), reconnect=True, reason="withdrawn")) is None
    assert TimelineEvent.objects.filter(via="peer").count() == 20
    assert UNAUTHENTICATED_ROWS_PER_DAY == 20 and UNAUTHENTICATED_WINDOW == timedelta(hours=24)


def _seed(kind, count, *, origin, occurred_at=None):
    for _ in range(count):
        assert record_event_sync(kind, origin=origin, occurred_at=occurred_at,
                                 data={"peer_id": "seed", "base_url": "https://seed.example"}) is not None


@pytest.mark.django_db(transaction=True)
def test_budget_window_slides():
    peer = Peer.objects.create(base_url="https://x.example", state="pending_received", remote_display_name="x")
    _seed("peer_request.received", 20, origin=peer_origin(peer, claimed_label(peer)),
          occurred_at=timezone.now() - timedelta(hours=25))
    row = run_with_direct_writes(lambda: record_unauthenticated_peer_request_event(
        "peer_request.received", peer, label=claimed_label(peer), reconnect=False))
    assert row is not None
    assert TimelineEvent.objects.count() == 21


@pytest.mark.django_db(transaction=True)
def test_budget_counts_only_unauthenticated_rows():
    # Verified rows (authored by the peer) and cancellations by the user are out of the budget.
    peer = Peer.objects.create(base_url="https://x.example", state="pending_received", remote_display_name="x")
    _seed("peer_request.verified", 20, origin=peer_origin(peer, claimed_label(peer)))
    _seed("peer_request.cancelled", 20, origin=RequestOrigin("user", "ui"))
    row = run_with_direct_writes(lambda: record_unauthenticated_peer_request_event(
        "peer_request.cancelled", peer, label=claimed_label(peer), reconnect=True, reason="withdrawn"))
    assert row is not None
    assert (row.actor, row.via, row.actor_ref, row.actor_name, row.reason) == (
        "external", "peer", peer.id, "x", "withdrawn")
    assert row.data == {"peer_id": peer.id, "base_url": "https://x.example", "label": "x", "claimed": True,
                        "direction": "received", "reconnect": True}


@pytest.mark.django_db(transaction=True)
def test_peer_rows_carry_the_peer_origin_and_no_session():
    peer = _peer()
    row = run_with_direct_writes(lambda: record_peer_event(
        "peer.accepted", peer, label=peer_label(peer), origin=peer_origin(peer, peer_label(peer))))
    assert (row.actor, row.via, row.actor_ref, row.actor_name) == ("external", "peer", peer.id, "Alice")
    assert row.session_id is None and row.project_id is None
    assert row.data == {"peer_id": peer.id, "label": "Alice", "claimed": False, "reconnect": False}


@pytest.mark.django_db(transaction=True)
def test_request_caused_rows_take_the_request_origin():
    peer = _peer(state=PeerState.BROKEN, broken_reason="remote_credential_rejected")
    broken = under(agent_cli_origin("sess-A"), lambda: record_peer_event(
        "peer.broken", peer, label=peer_label(peer), reason="remote_credential_rejected"))
    assert (broken.actor, broken.via, broken.actor_ref, broken.reason) == (
        "agent", "cli", "sess-A", "remote_credential_rejected")
    renamed = run_with_direct_writes(lambda: record_peer_renamed(peer, "Alice", "Alicia"))
    assert (renamed.kind, renamed.actor, renamed.via, renamed.session_id, renamed.project_id) == (
        "peer.renamed", "user", "ui", None, None)
    assert renamed.data == {"peer_id": peer.id, "old": "Alice", "new": "Alicia"}


@pytest.mark.django_db(transaction=True)
def test_request_row_payload_and_dedupe():
    peer = _peer(state=PeerState.PENDING_SENT, name="", remote_display_name="")
    first = run_with_direct_writes(lambda: record_peer_request_event(
        "peer_request.sent", peer, label=peer_label(peer), direction="sent", dedupe_key="peer-sent:k"))
    assert first.data == {"peer_id": peer.id, "base_url": "https://alice.example", "label": None,
                          "claimed": False, "direction": "sent", "reconnect": False}
    assert (first.actor, first.via, first.session_id, first.project_id) == ("user", "ui", None, None)
    again = run_with_direct_writes(lambda: record_peer_request_event(
        "peer_request.sent", peer, label=peer_label(peer), direction="sent", reconnect=True,
        dedupe_key="peer-sent:k"))
    assert again is None
    assert TimelineEvent.objects.filter(kind="peer_request.sent").count() == 1


@pytest.mark.django_db(transaction=True)
def test_a_deleted_peer_snapshot_keeps_its_identity():
    peer = _peer(state=PeerState.PENDING_RECEIVED, name="")
    original_id = peer.id
    snapshot = copy.copy(peer)
    peer.delete()
    row = run_with_direct_writes(lambda: record_peer_request_event(
        "peer_request.cancelled", snapshot, label=claimed_label(snapshot), direction="received", reason="deleted"))
    assert row.data["peer_id"] == original_id and row.data["label"] == "alice-claim"
    assert row.reason == "deleted"


@pytest.mark.django_db(transaction=True)
def test_message_rows_take_the_place_of_the_message(project, other_project, session, other_session):
    peer = _peer()
    sent_root = _message(peer, "out-1", direction=PeerMessageDirection.OUT, origin_session=other_session,
                         title="Hello")
    reply = _message(peer, "in-1", reply_to_message=sent_root, title="Re: Hello")
    # The label comes from the ``peer`` argument; the message is read with a deferred payload, and its
    # ``peer`` relation is never loaded (a lazy load would raise in async code).
    loaded = PeerMessage.objects.defer("payload").get(pk=reply.pk)
    snapshot = copy.copy(peer)
    snapshot.name = "Alice (local)"
    received = run_with_direct_writes(lambda: record_peer_message_event(
        "peer_message.received", loaded, peer=snapshot, origin=peer_origin(snapshot, peer_label(snapshot))))
    assert (received.session_id, received.project_id) == (other_session.id, other_project.id)
    assert (received.actor, received.via, received.actor_ref, received.actor_name) == (
        "external", "peer", peer.id, "Alice (local)")
    assert received.data == {
        "peer_id": peer.id, "message_pk": reply.pk, "message_id": "in-1", "direction": "in",
        "title": "Re: Hello", "peer_label": "Alice (local)", "peer_claimed": False, "status": None,
        "redelivery": False, "old_project_id": None, "new_project_id": None,
        "reply_to_ours": False, "reply_to_title": "",
    }
    # A delivery to a draft keeps the place's project and drops its session.
    delivered = run_with_direct_writes(lambda: record_peer_message_event(
        "peer_message.delivered", loaded, peer=peer, without_session=True, redelivery=True))
    assert (delivered.session_id, delivered.project_id) == (None, other_project.id)
    assert (delivered.actor, delivered.via) == ("user", "ui")
    assert delivered.data["redelivery"] is True
    # Explicit place.
    changed = run_with_direct_writes(lambda: record_peer_message_event(
        "peer_message.project_changed", loaded, peer=peer, use_place=False, project_id=project.id,
        old_project_id=None, new_project_id=project.id))
    assert (changed.session_id, changed.project_id) == (None, project.id)
    assert (changed.data["old_project_id"], changed.data["new_project_id"]) == (None, project.id)
    linked = run_with_direct_writes(lambda: record_peer_message_event(
        "peer_message.session_linked", loaded, peer=peer, use_place=False, session_id=session.id,
        project_id=project.id))
    assert (linked.session_id, linked.project_id) == (session.id, project.id)
    resolved = run_with_direct_writes(lambda: record_peer_message_event(
        "peer_message.resolved", sent_root, peer=peer, origin=peer_origin(peer, peer_label(peer)),
        status="done"))
    assert (resolved.session_id, resolved.data["status"], resolved.data["direction"]) == (
        other_session.id, "done", "out")
    assert all("text" not in row.data for row in TimelineEvent.objects.all())


@pytest.mark.django_db(transaction=True)
def test_a_failing_write_returns_none(monkeypatch):
    peer = Peer.objects.create(base_url="https://x.example", state="pending_received", remote_display_name="x")
    message = _message(peer, "in-1")
    monkeypatch.setattr("twicc.core.services.timeline_peers.record_event_sync", boom)
    assert run_with_direct_writes(lambda: record_unauthenticated_peer_request_event(
        "peer_request.received", peer, label=claimed_label(peer), reconnect=False)) is None
    assert run_with_direct_writes(lambda: record_peer_request_event(
        "peer_request.sent", peer, label=peer_label(peer), direction="sent")) is None
    assert run_with_direct_writes(lambda: record_peer_event("peer.revoked", peer, label=peer_label(peer))) is None
    assert run_with_direct_writes(lambda: record_peer_renamed(peer, "a", "b")) is None
    assert run_with_direct_writes(lambda: record_peer_message_event(
        "peer_message.received", message, peer=peer)) is None
    monkeypatch.undo()
    monkeypatch.setattr("twicc.core.services.timeline_peers.message_place_sync", boom)
    assert run_with_direct_writes(lambda: record_peer_message_event("peer_message.sent", message, peer=peer)) is None
    assert TimelineEvent.objects.count() == 0
