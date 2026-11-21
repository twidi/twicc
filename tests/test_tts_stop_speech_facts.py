"""Whether the error stops timeline speech reads are still unhandled (timeline speech error stops plan, Task 8)."""

import asyncio
import itertools
from datetime import timedelta

import pytest
from django.test import AsyncClient
from django.utils import timezone

from twicc.core.models import Project, Session, SessionType, TimelineKind
from twicc.core.services.session_timeline import record_event_sync
from twicc.tts.stop_speech_facts import unhandled_stops

pytestmark = pytest.mark.django_db(transaction=True)

_BASE = timezone.now() - timedelta(days=1)
_clock = itertools.count(1)  # seconds after _BASE: every row has a later occurred_at


@pytest.fixture
def client(settings):
    settings.TWICC_PASSWORD_HASH = ""
    return AsyncClient()


def _session(name):
    now = timezone.now()
    project = Project.objects.create(id=f"-tmp-{name}", directory=f"/tmp/{name}")
    return Session.objects.create(
        id=f"sess-{name}", project=project, provider="codex", file_path=f"{name}.jsonl",
        type=SessionType.SESSION, title=name, created_at=now, last_new_content_at=now,
    )


def _row(kind, session, **data):
    row = record_event_sync(
        kind, session_id=session.id, project_id=session.project_id, provider="codex", actor="agent",
        occurred_at=_BASE + timedelta(seconds=next(_clock)), data=data,
    )
    assert row is not None
    return row


def _ended(session):
    return _row(TimelineKind.TURN_ENDED, session, stop_error="limit")


def _started(session):
    return _row(TimelineKind.TURN_STARTED, session)


def test_a_stop_without_a_later_turn_is_unhandled():
    ended = _ended(_session("a"))
    assert unhandled_stops([ended.id]) == {ended.id: True}


def test_a_later_turn_start_handles_the_stop():
    session = _session("a")
    ended = _ended(session)
    _started(session)
    assert unhandled_stops([ended.id]) == {ended.id: False}


def test_unhandled_stops_compares_ids_per_session():
    s, other, other2 = _session("s"), _session("other"), _session("other2")
    _started(s)
    ended_s = _ended(s)
    _started(other)
    ended_other2 = _ended(other2)
    assert unhandled_stops([ended_s.id, ended_other2.id]) == {ended_s.id: True, ended_other2.id: True}
    _started(s)
    assert unhandled_stops([ended_s.id, ended_other2.id]) == {ended_s.id: False, ended_other2.id: True}


def test_other_kinds_and_unknown_ids_are_absent():
    session = _session("a")
    wait = _row(TimelineKind.AWAITING_INPUT_STARTED, session, request_type="question")
    started = _started(session)
    assert unhandled_stops([wait.id, started.id, 999999]) == {}
    assert unhandled_stops([]) == {}


def test_a_batch_costs_at_most_two_queries(django_assert_max_num_queries):
    sessions = [_session(f"s{index}") for index in range(3)]
    ids = []
    for session in sessions:
        ids.append(_ended(session).id)
        _started(session)
        ids.append(_ended(session).id)
    with django_assert_max_num_queries(2):
        result = unhandled_stops(ids)
    assert result == {event_id: index % 2 == 1 for index, event_id in enumerate(ids)}


def test_the_endpoint_returns_one_item_per_stop_in_request_order(client):
    session = _session("a")
    handled = _ended(session)
    other_kind = _started(session)
    unhandled = _ended(session)
    response = asyncio.run(
        client.get("/api/tts/stop-speech/", {"event_ids": f"{handled.id},{other_kind.id},{unhandled.id}"})
    )
    assert response.status_code == 200
    assert response.json() == {"items": [
        {"event_id": handled.id, "unhandled": False},
        {"event_id": unhandled.id, "unhandled": True},
    ]}


def test_the_endpoint_refuses_a_bad_id_list(client):
    response = asyncio.run(client.get("/api/tts/stop-speech/", {"event_ids": "0"}))
    assert response.status_code == 400
    assert response.json()["error"]
    assert response.json()["ui_message"]["key"] == "backend.tts.eventIdsRange"

    many = ",".join(str(value) for value in range(1, 102))
    response = asyncio.run(client.get("/api/tts/stop-speech/", {"event_ids": many}))
    assert response.status_code == 400
    assert response.json()["ui_message"]["key"] == "backend.tts.eventIdsLimit"

    response = asyncio.run(client.post("/api/tts/stop-speech/"))
    assert response.status_code == 405
    assert response["Allow"] == "GET"
