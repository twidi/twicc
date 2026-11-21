"""Read-time redaction of the peer rows on the CLI/MCP listing (spec 2026-11-20-timeline-peer-events §9.3)."""

import orjson
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from twicc.core.models import (
    Peer, PeerMessage, PeerMessageDirection, PeerMessageStatus, PeerState, Project, Session, TimelineEvent,
    TimelineKind,
)
from twicc.core.services.session_timeline import record_event_sync
from twicc.core.services.timeline_feed import serialize_event
from twicc.core.services.timeline_peer_redaction import CLAIMED_ROW_KINDS, redact_peer_items
from twicc.request_origin import RequestOrigin, agent_cli_origin

pytestmark = pytest.mark.django_db

ADDRESS = "https://alice.example"
CLAIM = "alice-claim"


@pytest.fixture
def session():
    project = Project.objects.create(id="-tl-redact", directory="/tmp/tl-redact")
    return Session.objects.create(id="tl-redact-s1", file_path="tl-redact-s1.jsonl", project=project)


def _peer(**kw):
    fields = {"name": "Alice", "remote_display_name": CLAIM, "base_url": ADDRESS, "state": PeerState.ACTIVE}
    fields.update(kw)
    return Peer.objects.create(**fields)


def _message(peer, message_id, *, direction=PeerMessageDirection.IN, title="Remote title", **kw):
    return PeerMessage.objects.create(
        peer=peer, direction=direction, message_id=message_id, thread_id=message_id, title=title,
        status=kw.pop("status", PeerMessageStatus.PENDING), payload={"text": "secret text"}, **kw,
    )


def _from_peer(peer, label):
    return RequestOrigin("external", "peer", peer.id, label)


def _request_row(kind, peer, *, label=CLAIM, claimed=True, direction="received", origin=None, reason=""):
    data = {"peer_id": peer.id, "base_url": peer.base_url, "label": label, "claimed": claimed,
            "direction": direction, "reconnect": False}
    return record_event_sync(kind, origin=origin or _from_peer(peer, label), reason=reason, data=data)


def _peer_row(kind, peer, *, label="Alice", claimed=False, origin=None):
    data = {"peer_id": peer.id, "label": label, "claimed": claimed}
    return record_event_sync(kind, origin=origin or _from_peer(peer, label), data=data)


def _message_row(kind, message, *, label="Alice", claimed=False, origin=None, status=None, session_id=None,
                 **extra):
    data = {"peer_id": message.peer_id, "message_pk": message.pk, "message_id": message.message_id,
            "direction": message.direction, "title": message.title, "peer_label": label, "peer_claimed": claimed,
            "status": status, **extra}
    return record_event_sync(kind, session_id=session_id, origin=origin or _from_peer(message.peer, label), data=data)


def redacted(*rows):
    items = redact_peer_items([serialize_event(row) for row in rows])
    return items[0] if len(rows) == 1 else items


def test_inbound_title_hidden_until_a_target_session_exists(session):
    peer = _peer()
    message = _message(peer, "pm_remote")
    row = _message_row(TimelineKind.PEER_MESSAGE_RECEIVED, message)

    pending = redacted(row)["data"]
    assert "title" not in pending and "message_id" not in pending
    assert pending["message_pk"] == message.pk and pending["direction"] == "in"

    message.status, message.delivered_to_session = PeerMessageStatus.DELIVERED, session
    message.save()
    delivered = redacted(row)["data"]
    assert (delivered["title"], delivered["message_id"]) == ("Remote title", "pm_remote")

    # A delivery to a new draft that never became a session has no target session.
    message.delivered_to_session = None
    message.save()
    assert "title" not in redacted(row)["data"]

    # A later done keeps the exposure: the delivery target stays recorded.
    message.delivered_to_session, message.status = session, PeerMessageStatus.DONE
    message.save()
    done_row = _message_row(TimelineKind.PEER_MESSAGE_DONE, message, origin=agent_cli_origin(session.id))
    for item in redacted(row, done_row):
        assert (item["data"]["title"], item["data"]["message_id"]) == ("Remote title", "pm_remote")


def test_an_undelivered_reply_keeps_the_title_of_our_message(session):
    # An inbound row with no delivery target: title and message_id go, reply_to_title and reply_to_ours stay.
    peer = _peer()
    ours = _message(peer, "pm_ours", direction=PeerMessageDirection.OUT, title="Question", origin_session=session)
    reply = _message(peer, "pm_reply", reply_to="pm_ours", reply_to_message=ours)
    row = _message_row(TimelineKind.PEER_MESSAGE_RECEIVED, reply, reply_to_ours=True, reply_to_title="Question")
    redacted_item = redacted(row)
    assert "title" not in redacted_item["data"] and "message_id" not in redacted_item["data"]
    assert redacted_item["data"]["reply_to_ours"] is True
    assert redacted_item["data"]["reply_to_title"] == "Question"


def test_claimed_rows_lose_every_peer_identity():
    peer = _peer(state=PeerState.PENDING_RECEIVED, name="")
    rows = [
        _request_row(TimelineKind.PEER_REQUEST_RECEIVED, peer),
        _request_row(TimelineKind.PEER_REQUEST_VERIFIED, peer),
        _request_row(TimelineKind.PEER_REQUEST_REFUSED, peer, origin=agent_cli_origin("sess-A")),
        _request_row(TimelineKind.PEER_REQUEST_CANCELLED, peer, reason="withdrawn"),
    ]
    # A later acceptance with a local name does not lift the rule: these rows were about a claim.
    peer.state, peer.name = PeerState.ACTIVE, "Alice"
    peer.save()

    items = redacted(*rows)
    for item in items:
        assert item["data"] == {"direction": "received", "reconnect": False}
        dumped = orjson.dumps(item).decode()
        assert peer.id not in dumped and ADDRESS not in dumped and CLAIM not in dumped and "Alice" not in dumped
    received, verified, refused, cancelled = items
    for item in (received, verified, cancelled):
        assert (item["actor"], item["via"], item["actor_ref"], item["actor_name"]) == ("external", "peer", None, None)
    assert (refused["actor"], refused["via"], refused["actor_ref"]) == ("agent", "cli", "sess-A")
    assert cancelled["reason"] == "withdrawn"
    assert TimelineKind.PEER_REQUEST_CANCELLED not in CLAIMED_ROW_KINDS


def test_active_peer_keeps_id_and_current_local_name():
    peer = _peer(name="Alicia")  # renamed since the rows were written
    accepted = _peer_row(TimelineKind.PEER_ACCEPTED, peer, label="Alice")
    sent = _request_row(TimelineKind.PEER_REQUEST_SENT, peer, label="Alice", claimed=False, direction="sent",
                        origin=RequestOrigin("user", "ui"))
    item, sent_item = redacted(accepted, sent)
    assert item["data"] == {"peer_id": peer.id, "reconnect": False, "peer_name": "Alicia"}
    assert (item["actor_ref"], item["actor_name"]) == (peer.id, "Alicia")
    assert sent_item["data"] == {"peer_id": peer.id, "direction": "sent", "reconnect": False, "peer_name": "Alicia"}
    assert (sent_item["actor"], sent_item["actor_ref"], sent_item["actor_name"]) == ("user", None, None)

    unnamed = _peer(name="", base_url="https://bob.example", remote_display_name="bob-claim")
    row = _peer_row(TimelineKind.PEER_ACCEPTED, unnamed, label="bob-claim", claimed=True)
    item = redacted(row)
    assert item["data"] == {"peer_id": unnamed.id, "reconnect": False, "peer_name": None}
    assert (item["actor_ref"], item["actor_name"]) == (unnamed.id, None)
    assert "bob-claim" not in orjson.dumps(item).decode()

    broken = _peer(state=PeerState.BROKEN, base_url="https://carol.example", name="Carol")
    item = redacted(_peer_row(TimelineKind.PEER_BROKEN, broken, label="Carol", origin=RequestOrigin("system")))
    assert item["data"] == {"peer_id": broken.id, "reconnect": False, "peer_name": "Carol"}


def test_revoked_peer_loses_its_id(session):
    peer = _peer(state=PeerState.REVOKED)
    revoked = _peer_row(TimelineKind.PEER_REVOKED, peer, origin=agent_cli_origin(session.id))
    message = _message(peer, "pm_revoked", status=PeerMessageStatus.DELIVERED, delivered_to_session=session)
    received = _message_row(TimelineKind.PEER_MESSAGE_RECEIVED, message)
    revoked_item, received_item = redacted(revoked, received)
    assert revoked_item["data"] == {"reconnect": False}
    assert (revoked_item["actor_ref"], revoked_item["actor_name"]) == (session.id, None)
    assert "peer_id" not in received_item["data"] and "peer_name" not in received_item["data"]
    assert (received_item["actor_ref"], received_item["actor_name"]) == (None, None)
    assert received_item["data"]["title"] == "Remote title"  # delivered: the title does not depend on the peer

    # A peer deleted since (a pending request) is not active either.
    gone = _peer(state=PeerState.PENDING_SENT, base_url="https://gone.example")
    row = _peer_row(TimelineKind.PEER_ACCEPTED, gone)
    gone.delete()
    item = redacted(row)
    assert item["data"] == {"reconnect": False} and (item["actor_ref"], item["actor_name"]) == (None, None)


def test_outbound_title_and_id_stay(session):
    peer = _peer()
    message = _message(peer, "pm_out", direction=PeerMessageDirection.OUT, title="Our title", origin_session=session)
    sent = _message_row(TimelineKind.PEER_MESSAGE_SENT, message, origin=agent_cli_origin(session.id),
                        session_id=session.id)
    resolved = _message_row(TimelineKind.PEER_MESSAGE_RESOLVED, message, label="Alice-old", status="done",
                            session_id=session.id)
    sent_item, resolved_item = redacted(sent, resolved)
    assert sent_item["data"] == {
        "peer_id": peer.id, "message_pk": message.pk, "message_id": "pm_out", "direction": "out",
        "title": "Our title", "status": None, "redelivery": False, "old_project_id": None, "new_project_id": None,
        "reply_to_ours": False, "reply_to_title": "", "peer_name": "Alice",
    }
    assert (sent_item["actor"], sent_item["actor_ref"], sent_item["session_id"]) == ("agent", session.id, session.id)
    assert (resolved_item["data"]["title"], resolved_item["data"]["status"]) == ("Our title", "done")
    assert (resolved_item["actor_ref"], resolved_item["actor_name"]) == (peer.id, "Alice")


def test_renamed_old_and_new_are_dropped():
    peer = _peer(name="Current")
    row = record_event_sync(TimelineKind.PEER_RENAMED, origin=RequestOrigin("user", "ui"),
                            data={"peer_id": peer.id, "old": "Alice", "new": "Alicia"})
    item = redacted(row)
    assert item["data"] == {"peer_id": peer.id, "peer_name": "Current"}
    dumped = orjson.dumps(item).decode()
    assert "Alicia" not in dumped and '"Alice"' not in dumped


def test_non_peer_rows_pass_through_without_queries():
    row = record_event_sync(TimelineKind.BACKEND_STARTED, actor="system", data={"pid": 1})
    item = serialize_event(row)
    with CaptureQueriesContext(connection) as captured:
        assert redact_peer_items([item]) == [item]
    assert len(captured) == 0


def test_the_redaction_reads_current_state_in_one_query_per_table(session):
    peers = [_peer(base_url=f"https://p{i}.example", name=f"P{i}") for i in range(4)]
    rows = []
    for index, peer in enumerate(peers):
        message = _message(peer, f"pm_{index}")
        rows += [_peer_row(TimelineKind.PEER_ACCEPTED, peer), _message_row(TimelineKind.PEER_MESSAGE_RECEIVED, message)]
    items = [serialize_event(row) for row in rows]
    with CaptureQueriesContext(connection) as captured:
        redact_peer_items(items)
    assert len(captured) == 2


_MISSING = object()


def _raw_message_row(kind, message, **overrides):
    """A message row whose stored payload is then overridden (``_MISSING`` drops the key): a malformed or future
    row, which the write-time validation would refuse."""
    row = _message_row(kind, message)
    data = {**row.data, **overrides}
    data = {key: value for key, value in data.items() if value is not _MISSING}
    TimelineEvent.objects.filter(pk=row.pk).update(data=data)
    row.refresh_from_db()
    return row


def test_unknown_direction_is_treated_as_inbound():
    peer = _peer()
    message = _message(peer, "pm_unknown")  # pending: no target session
    for direction in ("sideways", None, 1, _MISSING):
        item = redacted(_raw_message_row(TimelineKind.PEER_MESSAGE_RECEIVED, message, direction=direction))
        assert "title" not in item["data"] and "message_id" not in item["data"], direction
    # Only an explicit "out" keeps them.
    item = redacted(_raw_message_row(TimelineKind.PEER_MESSAGE_RECEIVED, message, direction="out"))
    assert (item["data"]["title"], item["data"]["message_id"]) == ("Remote title", "pm_unknown")


def test_malformed_message_pk_hides_the_inbound_title(session):
    peer = _peer()
    # Delivered to a session: a well-formed row of it shows its title. Its pk is 1, the value of ``True``.
    message = _message(peer, "pm_routed", pk=1, status=PeerMessageStatus.DELIVERED, delivered_to_session=session)
    well_formed = redacted(_raw_message_row(TimelineKind.PEER_MESSAGE_RECEIVED, message))
    assert (well_formed["data"]["title"], well_formed["data"]["message_id"]) == ("Remote title", "pm_routed")
    rows = [
        _raw_message_row(TimelineKind.PEER_MESSAGE_RECEIVED, message, message_pk=_MISSING),
        _raw_message_row(TimelineKind.PEER_MESSAGE_RECEIVED, message, message_pk=None),
        _raw_message_row(TimelineKind.PEER_MESSAGE_RECEIVED, message, message_pk=str(message.pk)),
        _raw_message_row(TimelineKind.PEER_MESSAGE_RECEIVED, message, message_pk=True),
    ]
    for row, item in zip(rows, redacted(*rows), strict=True):
        assert "title" not in item["data"] and "message_id" not in item["data"], row.data.get("message_pk")


def test_cancelled_sent_request_keeps_the_active_peer_id():
    peer = _peer()
    row = _request_row(TimelineKind.PEER_REQUEST_CANCELLED, peer, label="Alice", claimed=False, direction="sent",
                       origin=RequestOrigin("user", "ui"), reason="deleted")
    item = redacted(row)
    assert item["data"] == {"peer_id": peer.id, "direction": "sent", "reconnect": False, "peer_name": "Alice"}
    assert item["reason"] == "deleted"
    # The same row about a received request is a claimed row: no id.
    received = redacted(_request_row(TimelineKind.PEER_REQUEST_CANCELLED, peer, reason="withdrawn"))
    assert "peer_id" not in received["data"]
