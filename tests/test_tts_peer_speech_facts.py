"""Current-state facts of the peer rows timeline speech reads (timeline speech peer events plan, Task 3)."""

import asyncio

import pytest
from django.db import connection
from django.test import AsyncClient
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from twicc.core.models import (
    Peer,
    PeerMessage,
    PeerMessageDirection,
    PeerMessageStatus,
    PeerReconnectDirection,
    PeerState,
    Project,
    Session,
    SessionType,
    TimelineEvent,
    TimelineKind,
)
from twicc.core.services.session_timeline import record_event_sync
from twicc.request_origin import ACTOR_EXTERNAL, VIA_PEER, RequestOrigin
from twicc.tts.peer_speech import PEER_SPEECH_KINDS
from twicc.tts.peer_speech_facts import _LIMIT_ERROR, MAX_EVENT_IDS, PeerSpeechFacts, peer_speech_facts

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def client(settings):
    settings.TWICC_PASSWORD_HASH = ""
    return AsyncClient()


def _peer(**kw):
    defaults = {"name": "Alice", "base_url": "https://alice.example.com", "state": PeerState.ACTIVE}
    defaults.update(kw)
    return Peer.objects.create(**defaults)


def _message(peer, status=PeerMessageStatus.PENDING, message_id="pm_" + "c" * 16):
    return PeerMessage.objects.create(
        peer=peer, direction=PeerMessageDirection.IN, message_id=message_id, thread_id=message_id,
        title="Answer", payload={"text": "body"}, origin={"sent_at": "2026-07-24T12:00:00+00:00"}, status=status,
    )


def _session(name, *, hidden=False):
    now = timezone.now()
    project = Project.objects.create(id=f"-tmp-{name}", directory=f"/tmp/{name}")
    return Session.objects.create(
        id=f"sess-{name}", project=project, provider="claude_code", file_path=f"{name}.jsonl",
        type=SessionType.SESSION, title=name, created_at=now, last_new_content_at=now, hidden=hidden,
    )


def _origin(peer):
    return RequestOrigin(ACTOR_EXTERNAL, VIA_PEER, peer.id, "x")


def _request_row(kind, peer, *, reconnect=False, reason=""):
    row = record_event_sync(
        kind, origin=_origin(peer), reason=reason,
        data={"peer_id": peer.id, "base_url": peer.base_url, "direction": "received", "reconnect": reconnect},
    )
    assert row is not None
    return row


def _peer_row(kind, peer, *, session=None, reason="", **data):
    row = record_event_sync(
        kind, session_id=session.id if session else None, project_id=session.project_id if session else None,
        origin=_origin(peer), reason=reason, data={"peer_id": peer.id, **data},
    )
    assert row is not None
    return row


def _received(peer, message, *, session=None):
    return _peer_row(
        TimelineKind.PEER_MESSAGE_RECEIVED, peer, session=session,
        message_pk=message.pk, message_id=message.message_id, direction="in", title=message.title,
    )


def _facts(row):
    return peer_speech_facts([row.id])[row.id]


def test_the_name_is_the_current_local_name_never_the_claimed_one():
    peer = _peer(name="Alice")
    row = _peer_row(TimelineKind.PEER_BROKEN, peer, reason="remote_credential_rejected")
    Peer.objects.filter(pk=peer.pk).update(name="Bob")
    assert _facts(row).peer_name == "Bob"

    unnamed = _peer(name="", remote_display_name="Mallory", base_url="https://mallory.example.com")
    row = _peer_row(TimelineKind.PEER_BROKEN, unnamed, reason="remote_credential_rejected")
    assert _facts(row).peer_name == ""


def test_a_received_message_is_settled_once_it_is_no_longer_pending():
    peer = _peer()
    message = _message(peer)
    row = _received(peer, message)
    assert _facts(row).settled is False
    for status in (PeerMessageStatus.DELIVERED, PeerMessageStatus.DONE, PeerMessageStatus.REFUSED):
        PeerMessage.objects.filter(pk=message.pk).update(status=status)
        assert _facts(row).settled is True
    message.delete()
    assert _facts(row).settled is True


def test_a_first_pairing_request_is_settled_once_accepted_refused_or_gone():
    peer = _peer(name="", state=PeerState.PENDING_RECEIVED)
    received = _request_row(TimelineKind.PEER_REQUEST_RECEIVED, peer)
    verified = _request_row(TimelineKind.PEER_REQUEST_VERIFIED, peer)
    assert _facts(received).settled is False
    assert _facts(verified).settled is False

    Peer.objects.filter(pk=peer.pk).update(state=PeerState.ACTIVE, name="Alice")
    assert _facts(received).settled is True
    assert _facts(verified).settled is True

    peer.delete()
    assert _facts(received).settled is True
    assert _facts(verified).settled is True


def test_a_reconnection_request_is_settled_once_cleared():
    peer = _peer(state=PeerState.BROKEN, reconnect_direction=PeerReconnectDirection.RECEIVED)
    received = _request_row(TimelineKind.PEER_REQUEST_RECEIVED, peer, reconnect=True)
    verified = _request_row(TimelineKind.PEER_REQUEST_VERIFIED, peer, reconnect=True)
    assert _facts(received).settled is False
    assert _facts(verified).settled is False

    Peer.objects.filter(pk=peer.pk).update(state=PeerState.REVOKED)
    assert _facts(received).settled is False

    Peer.objects.filter(pk=peer.pk).update(reconnect_direction="")
    assert _facts(received).settled is True
    assert _facts(verified).settled is True


def test_a_newer_request_settles_the_older_rows():
    peer = _peer(name="", state=PeerState.PENDING_RECEIVED)
    older = _request_row(TimelineKind.PEER_REQUEST_RECEIVED, peer)
    older_verified = _request_row(TimelineKind.PEER_REQUEST_VERIFIED, peer)
    newer = _request_row(TimelineKind.PEER_REQUEST_RECEIVED, peer)
    facts = peer_speech_facts([older.id, older_verified.id, newer.id])
    assert facts[older.id].settled is True
    assert facts[older_verified.id].settled is True
    assert facts[newer.id].settled is False


def test_a_withdrawal_names_the_reconnection_request_it_closes():
    peer = _peer(state=PeerState.BROKEN, reconnect_direction=PeerReconnectDirection.RECEIVED)
    _request_row(TimelineKind.PEER_REQUEST_RECEIVED, peer)
    reconnect = _request_row(TimelineKind.PEER_REQUEST_RECEIVED, peer, reconnect=True)
    cancelled = _request_row(TimelineKind.PEER_REQUEST_CANCELLED, peer, reconnect=True, reason="withdrawn")
    # A later reconnection request is not the one this withdrawal closes.
    _request_row(TimelineKind.PEER_REQUEST_RECEIVED, peer, reconnect=True)
    facts = _facts(cancelled)
    assert facts.request_event_id == reconnect.id
    assert facts.settled is False

    # A first-pairing request between them is not a reconnection request.
    second = _peer(base_url="https://second.example.com")
    second_reconnect = _request_row(TimelineKind.PEER_REQUEST_RECEIVED, second, reconnect=True)
    _request_row(TimelineKind.PEER_REQUEST_RECEIVED, second)
    second_cancelled = _request_row(TimelineKind.PEER_REQUEST_CANCELLED, second, reconnect=True, reason="withdrawn")
    assert _facts(second_cancelled).request_event_id == second_reconnect.id

    other = _peer(base_url="https://other.example.com")
    lonely = _request_row(TimelineKind.PEER_REQUEST_CANCELLED, other, reconnect=True, reason="withdrawn")
    assert _facts(lonely).request_event_id is None
    # Only a withdrawal names a request.
    assert _facts(reconnect).request_event_id is None


def test_a_deleted_peer_gives_no_name_and_settles_its_requests():
    peer = _peer(name="Alice", state=PeerState.PENDING_RECEIVED)
    received = _request_row(TimelineKind.PEER_REQUEST_RECEIVED, peer)
    broken = _peer_row(TimelineKind.PEER_BROKEN, peer, reason="remote_credential_rejected")
    peer.delete()
    facts = peer_speech_facts([received.id, broken.id])
    assert facts[received.id] == PeerSpeechFacts(received.id, "", True, None, False)
    assert facts[broken.id] == PeerSpeechFacts(broken.id, "", False, None, False)


def test_session_hidden_is_read_now():
    peer = _peer()
    session = _session("one")
    row = _received(peer, _message(peer), session=session)
    instance_row = _peer_row(TimelineKind.PEER_BROKEN, peer, reason="remote_credential_rejected")
    assert _facts(row).session_hidden is False
    Session.objects.filter(pk=session.pk).update(hidden=True)
    assert _facts(row).session_hidden is True
    assert _facts(instance_row).session_hidden is False


def test_rows_that_are_not_peer_speech_rows_are_absent():
    peer = _peer()
    renamed = record_event_sync(
        TimelineKind.PEER_RENAMED, origin=_origin(peer), data={"peer_id": peer.id, "old": "a", "new": "b"},
    )
    revoked = _peer_row(TimelineKind.PEER_REVOKED, peer)
    backend = record_event_sync(TimelineKind.BACKEND_STARTED, actor="system", data={"pid": 1})
    broken = _peer_row(TimelineKind.PEER_BROKEN, peer, reason="remote_credential_rejected")
    missing = broken.id + 1000
    facts = peer_speech_facts([renamed.id, revoked.id, backend.id, broken.id, missing])
    assert set(facts) == {broken.id}
    assert peer_speech_facts([]) == {}


def test_the_facts_use_a_bounded_number_of_queries(django_assert_max_num_queries):
    ids = []
    for index in range(5):
        peer = _peer(name=f"p{index}", base_url=f"https://p{index}.example.com", state=PeerState.PENDING_RECEIVED)
        session = _session(f"s{index}", hidden=index % 2 == 0)
        ids.append(_request_row(TimelineKind.PEER_REQUEST_RECEIVED, peer).id)
        ids.append(_request_row(TimelineKind.PEER_REQUEST_VERIFIED, peer).id)
        ids.append(_request_row(TimelineKind.PEER_REQUEST_CANCELLED, peer, reconnect=True, reason="withdrawn").id)
        ids.append(_received(peer, _message(peer, message_id=f"pm_{index:016d}"), session=session).id)
        ids.append(_peer_row(TimelineKind.PEER_BROKEN, peer, session=session, reason="remote_credential_rejected").id)
        ids.append(_peer_row(TimelineKind.PEER_ACCEPTED, peer).id)
    assert len(ids) == 30
    with django_assert_max_num_queries(5):
        facts = peer_speech_facts(ids)
    assert set(facts) == set(ids)


def test_endpoint_returns_items_in_request_order(client):
    peer = _peer(name="Alice")
    first = _peer_row(TimelineKind.PEER_BROKEN, peer, reason="remote_credential_rejected")
    second = _received(peer, _message(peer))
    renamed = record_event_sync(
        TimelineKind.PEER_RENAMED, origin=_origin(peer), data={"peer_id": peer.id, "old": "a", "new": "b"},
    )
    response = asyncio.run(client.get("/api/tts/peer-speech/", {"event_ids": f"{second.id},{renamed.id},{first.id}"}))
    assert response.status_code == 200
    assert response.json() == {"items": [
        {"event_id": second.id, "peer_name": "Alice", "settled": False, "request_event_id": None,
         "session_hidden": False},
        {"event_id": first.id, "peer_name": "Alice", "settled": False, "request_event_id": None,
         "session_hidden": False},
    ]}
    assert asyncio.run(client.get("/api/tts/peer-speech/")).json() == {"items": []}
    response = asyncio.run(client.post("/api/tts/peer-speech/"))
    assert response.status_code == 405
    assert response["Allow"] == "GET"


@pytest.mark.parametrize("value", ["0", "x", ",".join(str(i) for i in range(1, 102))])
def test_endpoint_rejects_bad_ids(client, value):
    response = asyncio.run(client.get("/api/tts/peer-speech/", {"event_ids": value}))
    assert response.status_code == 400
    body = response.json()
    assert body["error"]
    expected = "backend.tts.eventIdsLimit" if "," in value else "backend.tts.eventIdsRange"
    assert body["ui_message"]["key"] == expected


def _plan(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute("EXPLAIN QUERY PLAN " + sql, params)
        return " | ".join(str(row[-1]) for row in cursor.fetchall())


def test_the_events_query_searches_the_cited_ids_by_primary_key():
    # The native reader sends batches of up to 500 ids. Without ANALYZE, a plain ``kind IN (...)`` makes SQLite
    # walk ``idx_timeline_kind`` over every peer row of the history once the batch has about 30 ids.
    ids = list(range(1, 121))
    with CaptureQueriesContext(connection) as queries:
        assert peer_speech_facts(ids) == {}
    assert len(queries) == 1
    plan = _plan(queries[0]["sql"])
    assert "INTEGER PRIMARY KEY" in plan, plan
    assert "idx_timeline_kind" not in plan, plan
    # The guard can fail: the same batch with a plain kind term takes the kind index.
    plain = TimelineEvent.objects.filter(pk__in=ids, kind__in=sorted(PEER_SPEECH_KINDS)).values_list("id")
    # Exact: the bare ``idx_timeline_kind`` would also match ``idx_timeline_kind_project`` (it reads only ``id``: covering).
    assert "USING COVERING INDEX idx_timeline_kind (" in _plan(*plain.query.sql_with_params())


def test_the_limit_error_names_the_limit():
    # The English text is the catalog source: it must follow MAX_EVENT_IDS; the key stays a fixed string.
    assert _LIMIT_ERROR == (f"event_ids must contain at most {MAX_EVENT_IDS} distinct IDs.",
                            "backend.tts.eventIdsLimit")
