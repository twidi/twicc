"""The stop category of a logical turn, from its note to its ``turn.ended`` row.

Spec: ``docs/plans/2026-11-21-timeline-speech-stop-errors-spec.md`` (§4, §5.3, §5.5).
"""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.utils import timezone

from twicc import backend_stop
from twicc.agent.base_agent import BaseAgent
from twicc.agent.completion import CompletionController
from twicc.agent.completion_types import CompletionSnapshot
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, TimelineEvent, TimelineKind
from twicc.core.timeline import validate_data
from twicc.providers.helpers import AgentSettings


class Agent(BaseAgent):  # as tests/test_completion_publication.py
    provider = Provider.CODEX

    def get_pid(self):
        return None


# The backend stop flag is reset for every test by the autouse fixture of tests/conftest.py.


def test_turn_ended_stores_the_stop_error_only_when_set():
    assert "stop_error" not in validate_data("turn.ended", {})
    assert "stop_error" not in validate_data("turn.ended", {"stop_error": None})
    assert validate_data("turn.ended", {"stop_error": "limit"})["stop_error"] == "limit"


@pytest.mark.parametrize("outcome", ["normal", "ended", "provider_error"])
def test_the_controller_keeps_a_category_only_on_a_provider_error(outcome):
    controller = CompletionController(run_id="run")
    controller.activity(0.0)
    closed = controller.terminate(outcome, 1.0, stop_error="limit")
    assert closed.stop_error == ("limit" if outcome == "provider_error" else None)
    controller.activity(2.0)
    assert controller.snapshot().stop_error is None


def test_a_note_binds_to_the_open_turn_only():
    async def scenario():
        agent = Agent("s", "p", "/tmp", AgentSettings())
        agent._completion_note_stop_error("limit")  # no open turn: ignored
        agent._completion_activity()
        agent._completion_note_stop_error("auth")
        agent._completion_note_stop_error("limit", replace=False)  # keeps "auth"
        first = agent._completion_terminate("provider_error")
        assert first.stop_error == "auth"
        agent._completion_activity()
        second = agent._completion_terminate("provider_error")  # no note: the default
        assert second.stop_error == "crash"
        agent._completion_activity()
        agent._completion_note_stop_error("limit")
        assert agent._completion_terminate("ended").stop_error is None
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_no_open_turn_skips_the_crash_classification():
    agent = Agent("s", "p", "/tmp", AgentSettings())
    agent._completion_stop_error_note = ("old-turn", "limit")
    agent._crash_stop_error = lambda *args: pytest.fail("classified a death with no open turn")
    assert agent._completion_take_stop_error("provider_error") is None
    assert agent._completion_stop_error_note is None


@pytest.mark.parametrize("cause", ["flag", "shutdown"])
def test_an_external_stop_withholds_the_default_crash(cause):
    async def scenario():
        agent = Agent("s", "p", "/tmp", AgentSettings())
        agent._completion_activity()
        if cause == "flag":
            backend_stop.mark_backend_stop_requested()
        else:
            agent.kill_reason = "shutdown"
        assert agent._completion_terminate("provider_error").stop_error is None
        agent._cancel_completion_timer()
    asyncio.run(scenario())


@pytest.mark.parametrize(("kill_reason", "stop_requested", "status", "expected"), [
    (None, False, -9, "crash"), (None, False, None, "crash"), ("error", False, -9, "crash"),
    ("startup-failed", False, None, "crash"), ("agent-start-failed", False, None, "crash"),
    ("manual", False, -9, None), ("force", False, -9, None), ("archived", False, -9, None),
    ("apply-settings", False, -9, None), ("shutdown", False, None, None), (None, True, -9, None),
    (None, False, -15, None), (None, False, 0, None),
])
def test_a_requested_or_external_stop_is_no_crash(kill_reason, stop_requested, status, expected):
    agent = Agent("s", "p", "/tmp", AgentSettings())
    agent.kill_reason = kill_reason
    agent._stop_requested = stop_requested
    assert agent._crash_stop_error(status) == expected


def test_a_death_closes_the_turn_with_its_noted_category():
    async def scenario():
        agent = Agent("s", "p", "/tmp", AgentSettings())
        agent._completion_activity()
        agent._completion_note_stop_error("auth")
        agent.error = "boom"
        agent._set_state(AgentState.DEAD)
        assert agent.completion_controller.snapshot().outcome == "provider_error"
        assert agent.completion_controller.snapshot().stop_error == "auth"
    asyncio.run(scenario())


@pytest.mark.django_db
@pytest.mark.parametrize(("outcome", "stop_error", "stored"), [
    ("provider_error", "limit", "limit"), ("provider_error", None, None),
    ("ended", None, None), ("normal", None, None),
])
def test_the_boundary_writes_the_category_of_its_snapshot(outcome, stop_error, stored):
    from twicc.agent.timeline_hooks import record_logical_turn_boundary
    project = Project.objects.create(id="stop-p", directory="/tmp/stop-p")
    session = Session.objects.create(id="stop-s", project=project, provider="codex")
    snapshot = CompletionSnapshot(str(uuid4()), str(uuid4()), 1, 2, None, (), outcome, stop_error)
    agent = SimpleNamespace(session_id=session.pk, project_id=project.pk, provider=Provider.CODEX,
                            _completion_endings={}, _timeline_refs_for_turn=lambda *a, **k: [],
                            _timeline_origins_for_refs=lambda refs: [])
    event_id = record_logical_turn_boundary(agent=agent, snapshot=snapshot, kind=TimelineKind.TURN_ENDED,
                                            occurred_at=timezone.now(), background_work=None)
    data = TimelineEvent.objects.get(pk=event_id).data
    assert data.get("stop_error") == stored
    assert ("stop_error" in data) is (stored is not None)
