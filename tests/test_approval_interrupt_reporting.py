"""The manager reports every interrupt and stop to the agent's pending approvals.

Spec 2026-11-23 (approval timeout setting), section 4.1: the instant that counts
is when the interrupt or the stop is requested, before anything is sent to the
provider. Each manager path calls ``note_interrupt_requested`` (or, for a hard
kill, the sync ``mark_interrupt_requested``) first.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest

from twicc.agent.base_manager import BaseAgentManager
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.providers.codex.agent.manager import CodexAgentManager
from twicc.providers.helpers import AgentSettings


def make_agent(session_id="s1", *, state=AgentState.ASSISTANT_TURN):
    """A mock agent whose calls are recorded, in order, on one parent mock."""
    parent = MagicMock()
    parent.note_interrupt_requested = AsyncMock()
    parent.mark_interrupt_requested = Mock(return_value=False)
    parent.soft_interrupt = AsyncMock(return_value=True)
    parent.interrupt_or_kill = AsyncMock()
    parent.mark_stopping = Mock(return_value=False)
    parent.request_force_kill = Mock()
    parent.wait_for_dead = AsyncMock(return_value=True)
    parent.get_pid = Mock(return_value=None)
    agent = SimpleNamespace(
        session_id=session_id,
        state=state,
        kill_reason=None,
        _stop_requested=False,
        note_interrupt_requested=parent.note_interrupt_requested,
        mark_interrupt_requested=parent.mark_interrupt_requested,
        soft_interrupt=parent.soft_interrupt,
        interrupt_or_kill=parent.interrupt_or_kill,
        mark_stopping=parent.mark_stopping,
        request_force_kill=parent.request_force_kill,
        wait_for_dead=parent.wait_for_dead,
        get_pid=parent.get_pid,
        get_info=Mock(return_value={}),
    )
    return agent, parent


def make_manager(*agents):
    manager = CodexAgentManager()
    for agent in agents:
        manager._agents[agent.session_id] = agent
    return manager


def call_names(parent):
    return [name for name, _args, _kwargs in parent.mock_calls]


def test_interrupt_agent_reports_before_the_soft_interrupt():
    agent, parent = make_agent()
    manager = make_manager(agent)
    assert asyncio.run(manager.interrupt_agent(agent.session_id)) is True
    assert parent.mock_calls[:2] == [call.note_interrupt_requested(stop=False), call.soft_interrupt()]


def test_interrupt_agent_reports_even_when_nothing_is_sent():
    agent, parent = make_agent()
    parent.soft_interrupt.return_value = False
    manager = make_manager(agent)
    assert asyncio.run(manager.interrupt_agent(agent.session_id)) is False
    parent.note_interrupt_requested.assert_awaited_once_with(stop=False)


@pytest.mark.parametrize("state", [AgentState.USER_TURN, AgentState.STARTING, AgentState.DEAD])
def test_interrupt_agent_reports_nothing_outside_an_assistant_turn(state):
    agent, parent = make_agent(state=state)
    manager = make_manager(agent)
    assert asyncio.run(manager.interrupt_agent(agent.session_id)) is False
    parent.note_interrupt_requested.assert_not_awaited()
    parent.soft_interrupt.assert_not_awaited()


def test_kill_agent_reports_a_stop_before_interrupt_or_kill():
    agent, parent = make_agent()
    manager = make_manager(agent)
    assert asyncio.run(manager.kill_agent(agent.session_id, reason="manual")) is True
    names = call_names(parent)
    assert names.index("note_interrupt_requested") < names.index("mark_stopping")
    assert names.index("note_interrupt_requested") < names.index("interrupt_or_kill")
    parent.note_interrupt_requested.assert_awaited_once_with(stop=True)


def test_kill_agent_keeps_the_reason_set_before_the_report():
    agent, parent = make_agent()
    seen = []
    parent.note_interrupt_requested.side_effect = lambda **_kwargs: seen.append(agent.kill_reason)
    manager = make_manager(agent)
    asyncio.run(manager.kill_agent(agent.session_id, reason="archived"))
    assert seen == ["archived"]


def test_kill_agent_reports_nothing_for_a_dead_agent():
    agent, parent = make_agent(state=AgentState.DEAD)
    manager = make_manager(agent)
    assert asyncio.run(manager.kill_agent(agent.session_id)) is False
    parent.note_interrupt_requested.assert_not_awaited()


def test_shutdown_reports_a_stop_for_each_agent():
    agents = [make_agent("s1")[0], make_agent("s2")[0]]
    manager = make_manager(*agents)
    asyncio.run(manager.shutdown(timeout=1))
    for agent in agents:
        agent.note_interrupt_requested.assert_awaited_once_with(stop=True)
        agent.interrupt_or_kill.assert_awaited_once_with(reason="shutdown")


def test_shutdown_reports_before_interrupt_or_kill():
    agent, parent = make_agent()
    manager = make_manager(agent)
    asyncio.run(manager.shutdown(timeout=1))
    names = call_names(parent)
    assert names.index("note_interrupt_requested") < names.index("interrupt_or_kill")


def test_hard_kill_marks_the_stop_before_the_force_kill():
    agent, parent = make_agent()
    manager = make_manager(agent)
    manager._broadcast_info = AsyncMock()
    assert asyncio.run(manager.hard_kill_agent(agent.session_id)) is True
    names = call_names(parent)
    assert names.index("mark_interrupt_requested") < names.index("request_force_kill")
    parent.mark_interrupt_requested.assert_called_once_with(stop=True)


class StartManager(BaseAgentManager):
    provider = Provider.CODEX

    def __init__(self, create):
        super().__init__()
        self._create_agent = create
        self._check_session_writable = AsyncMock(return_value=None)


def test_start_failure_cleanup_reports_a_stop_before_interrupt_or_kill(tmp_path):
    agent, parent = make_agent("s", state=AgentState.STARTING)
    agent.start_failure = None
    agent.handoff_attempted = True
    manager = StartManager(AsyncMock(return_value=agent))
    manager._register_and_start = AsyncMock(side_effect=RuntimeError("late"))
    with pytest.raises(RuntimeError):
        asyncio.run(manager._start_agent("s", "p", str(tmp_path), "hi", resume=True, settings=AgentSettings()))
    names = call_names(parent)
    assert names.index("note_interrupt_requested") < names.index("interrupt_or_kill")
    parent.note_interrupt_requested.assert_awaited_once_with(stop=True)


# --- Claude apply-settings kills -----------------------------------------------------------------------------


def _claude_agent_for_settings(settings):
    """An idle Claude agent mock, its calls recorded in order, for an apply-settings kill."""
    agent, parent = make_agent(state=AgentState.USER_TURN)
    agent.agent_settings = settings
    agent.background_shell_count = lambda: 0
    agent.process_run = None
    agent.project_id = "-p"
    agent.cwd = "/tmp"
    return agent, parent


def test_inline_apply_settings_kill_reports_a_stop_first():
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    agent, parent = _claude_agent_for_settings(AgentSettings(effort="low"))
    manager = ClaudeCodeAgentManager()
    manager._agents = {agent.session_id: agent}
    manager._lock = asyncio.Lock()
    manager._pending_after_restart = {}
    manager._cron_restart_tasks = {}
    manager._check_creation_claim = lambda *a, **k: None
    manager._check_session_writable = AsyncMock(return_value=(agent.project_id, agent.cwd))
    manager._cancel_cron_restart_task = lambda session_id, refusal: None
    # A settings-only change in USER_TURN: the kill restarts nothing.
    assert asyncio.run(manager.send_to_session(agent.session_id, "-p", "/tmp", "", AgentSettings(effort="high"))) is False
    names = call_names(parent)
    assert names.index("note_interrupt_requested") < names.index("interrupt_or_kill")
    parent.note_interrupt_requested.assert_awaited_once_with(stop=True)
    parent.interrupt_or_kill.assert_awaited_once_with(reason="apply-settings")


@pytest.mark.django_db(transaction=True)
def test_pending_apply_settings_kill_reports_a_stop_first():
    from twicc.core.models import Project, Session
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
    from twicc.providers.helpers import get_provider_helpers

    project = Project.objects.create(id="-p")
    session = Session.objects.create(id="s1", file_path="s1.jsonl", project=project, provider=Provider.CLAUDE_CODE)
    helpers = get_provider_helpers(Provider.CLAUDE_CODE)
    current = helpers.enforce_agent_settings_consistency(helpers.resolve_agent_settings(AgentSettings.from_session(session)))
    Session.objects.filter(id="s1").update(effort="max" if current.effort != "max" else "low")  # a startup change
    agent, parent = _claude_agent_for_settings(current)
    manager = ClaudeCodeAgentManager.__new__(ClaudeCodeAgentManager)
    manager._pending_after_restart = {}
    manager._agents = {agent.session_id: agent}
    manager._stop_event = asyncio.Event()  # a running manager
    asyncio.run(manager._apply_pending_settings(agent))
    names = call_names(parent)
    assert names.index("note_interrupt_requested") < names.index("interrupt_or_kill")
    parent.note_interrupt_requested.assert_awaited_once_with(stop=True)
    parent.interrupt_or_kill.assert_awaited_once_with(reason="apply-settings")
