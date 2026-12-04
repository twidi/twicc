import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from tests.test_agent_hidden_broadcast_gate import _make_agent
from twicc.agent.base_manager import BaseAgentManager
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.request_origin import SYSTEM_ORIGIN, capture_origin


class _Manager(BaseAgentManager):
    provider = Provider.CODEX


@pytest.fixture
def live():
    agent = _make_agent("s")
    agent.project_id = "a"
    agent.cwd = "/srv/a"
    manager = _Manager()
    manager._agents["s"] = agent
    return manager, agent


@pytest.mark.parametrize(("state", "hybrid", "result"), [
    (AgentState.USER_TURN, True, "updated"),
    (AgentState.USER_TURN, False, "idle"),
    (AgentState.ASSISTANT_TURN, False, "updated"),
    (AgentState.STARTING, False, "updated"),
    (AgentState.DEAD, False, None),
])
def test_rehome_reaction(live, state, hybrid, result):
    manager, agent = live
    agent.state = state
    agent.is_hybrid = hybrid
    assert manager.update_rehomed_agent("s", "b", "/srv/b") == result
    expected = ("b", "/srv/b") if result == "updated" else ("a", "/srv/a")
    assert (agent.project_id, agent.cwd) == expected


def test_absent_agent(live):
    manager, _ = live
    assert manager.update_rehomed_agent("missing", "b", None) is None
    assert asyncio.run(manager.stop_rehomed_agent("missing", "b", None)) is None


def test_system_stop(live, monkeypatch):
    manager, agent = live
    agent.state = AgentState.USER_TURN
    origins = []
    agent.interrupt_or_kill = AsyncMock(side_effect=lambda **kwargs: origins.append(capture_origin()))
    agent.note_interrupt_requested = AsyncMock()
    manager._broadcast_info = AsyncMock()
    cancel = Mock()
    monkeypatch.setattr("twicc.agent.base_manager._cancel_auto_resume_on_stop", cancel)
    assert asyncio.run(manager.stop_rehomed_agent("s", "b", "/srv/b")) == "stopped"
    assert (agent.kill_reason, agent.project_id) == ("manual", "a")
    assert origins == [SYSTEM_ORIGIN]
    cancel.assert_called_once_with("s", "manual")


def test_turn_started_before_stop(live, monkeypatch):
    manager, agent = live
    agent.state = AgentState.ASSISTANT_TURN
    cancel = Mock()
    monkeypatch.setattr("twicc.agent.base_manager._cancel_auto_resume_on_stop", cancel)
    assert asyncio.run(manager.stop_rehomed_agent("s", "b", "/srv/b")) == "updated"
    assert (agent.project_id, agent.cwd, agent.kill_reason) == ("b", "/srv/b", None)
    cancel.assert_not_called()


def test_directory_arrives_later(live):
    manager, agent = live
    other = _make_agent("other")
    manager._agents["other"] = other
    agent.set_project("b", None)
    assert (agent.project_id, agent.cwd) == ("b", "/srv/a")
    manager.set_project_directory("b", "/srv/b")
    assert agent.cwd == "/srv/b"
    assert other.cwd == "/tmp"
