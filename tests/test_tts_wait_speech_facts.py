"""Whether the waits timeline speech reads are still open (timeline speech waits plan, Task 3)."""

import asyncio
import itertools
from datetime import timedelta

import pytest
from django.test import AsyncClient
from django.utils import timezone

from twicc.core.models import Project, Session, SessionType, TimelineKind
from twicc.core.services.session_timeline import record_event_sync
from twicc.tts.wait_speech_facts import open_waits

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


def _started(session):
    return _row(TimelineKind.AWAITING_INPUT_STARTED, session, request_type="question")


def _ended(session):
    return _row(TimelineKind.AWAITING_INPUT_ENDED, session)


def test_a_wait_without_a_later_end_is_open():
    started = _started(_session("a"))
    assert open_waits([started.id]) == {started.id: True}


def test_a_later_end_closes_the_wait():
    session = _session("a")
    started = _started(session)
    _ended(session)
    assert open_waits([started.id]) == {started.id: False}


def test_open_waits_compares_ids_per_session():
    s, other, other2 = _session("s"), _session("other"), _session("other2")
    _ended(s)
    started_s = _started(s)
    _ended(other)
    started_other2 = _started(other2)
    assert open_waits([started_s.id, started_other2.id]) == {started_s.id: True, started_other2.id: True}
    _ended(s)
    assert open_waits([started_s.id, started_other2.id]) == {started_s.id: False, started_other2.id: True}


def test_other_kinds_and_unknown_ids_are_absent():
    session = _session("a")
    message = _row(TimelineKind.ASSISTANT_MESSAGE_SENT, session, text="Hello", source_refs=[], source_line=1)
    assert open_waits([message.id, 999999]) == {}
    assert open_waits([]) == {}


def test_a_batch_costs_at_most_two_queries(django_assert_max_num_queries):
    sessions = [_session(f"s{index}") for index in range(3)]
    ids = []
    for session in sessions:
        ids.append(_started(session).id)
        _ended(session)
        ids.append(_started(session).id)
    with django_assert_max_num_queries(2):
        result = open_waits(ids)
    assert result == {event_id: index % 2 == 1 for index, event_id in enumerate(ids)}


def test_the_endpoint_returns_one_item_per_wait_in_request_order(client):
    session = _session("a")
    closed = _started(session)
    _ended(session)
    message = _row(TimelineKind.ASSISTANT_MESSAGE_SENT, session, text="Hello", source_refs=[], source_line=1)
    opened = _started(session)
    response = asyncio.run(client.get("/api/tts/wait-speech/", {"event_ids": f"{closed.id},{message.id},{opened.id}"}))
    assert response.status_code == 200
    assert response.json() == {"items": [
        {"event_id": closed.id, "open": False},
        {"event_id": opened.id, "open": True},
    ]}


def test_the_endpoint_refuses_a_bad_id_list(client):
    response = asyncio.run(client.get("/api/tts/wait-speech/", {"event_ids": "0"}))
    assert response.status_code == 400
    assert response.json()["error"]
    assert response.json()["ui_message"]["key"] == "backend.tts.eventIdsRange"

    many = ",".join(str(value) for value in range(1, 102))
    response = asyncio.run(client.get("/api/tts/wait-speech/", {"event_ids": many}))
    assert response.status_code == 400
    assert response.json()["ui_message"]["key"] == "backend.tts.eventIdsLimit"

    response = asyncio.run(client.post("/api/tts/wait-speech/"))
    assert response.status_code == 405
    assert response["Allow"] == "GET"
