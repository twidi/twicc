"""Codex idleness while a rejected shell ending holds the logical turn open.

After Codex ends its turn with a background shell still running, the ending
classifier can reject the ending: TwiCC keeps displaying ``ASSISTANT_TURN``
although the SDK runs nothing. The shell notice and the shell reconciliation
must treat that state as idle (background shell notice design, §3.1: idle is
the real state, not the displayed one). Otherwise a shell that never ends
keeps the session in ``ASSISTANT_TURN`` and nobody tells the agent.
"""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

from tests.test_codex_completion import cleanup, make_agent
from tests.test_semantic_shell_completion import capture
from twicc.agent.shell_notice import SHELL_NOTICE_DELAY_SECONDS
from twicc.agent.states import AgentState
from twicc.providers.codex.agent.manager import CodexAgentManager

SHELL = ("completion-codex", "81050")
SHELL_KEY = "completion-codex:81050"


def held_agent(monkeypatch):
    """A Codex agent whose turn ended with a live shell and a rejected ending.

    Must run inside a running loop (the completion controller reads its clock).
    """
    agent = make_agent(ephemeral=False)
    agent.state = AgentState.ASSISTANT_TURN
    agent._track_shell(SHELL, 10.0, "uv run pytest -k queued_create")
    context = capture(agent, monkeypatch)
    assert context.payload["shell_refs"], "the ending must carry the live shell"
    agent._completion_ending_rejected(context)
    return agent


def make_manager(agent):
    manager = CodexAgentManager.__new__(CodexAgentManager)
    manager._agents = {agent.session_id: agent}
    manager._lock = asyncio.Lock()
    return manager


def test_rejected_shell_ending_is_idle_for_the_notice(monkeypatch):
    async def scenario():
        agent = held_agent(monkeypatch)
        # TwiCC still displays a working turn, and the logical turn is open.
        assert agent.state == AgentState.ASSISTANT_TURN
        assert agent.completion_controller.is_open
        assert agent.provider_idle() is True
        assert agent.shell_notice_state().idle is True
        cleanup(agent)
    asyncio.run(scenario())


def test_actual_root_work_is_not_idle(monkeypatch):
    async def scenario():
        agent = held_agent(monkeypatch)
        agent._actual_root_active = True
        assert agent.provider_idle() is False
        assert agent.shell_notice_state().idle is False
        cleanup(agent)
    asyncio.run(scenario())


def test_held_ending_exclusions_still_apply(monkeypatch):
    async def scenario():
        agent = held_agent(monkeypatch)
        agent._manual_compaction = True
        assert agent.provider_idle() is False
        assert agent.shell_notice_state().idle is False
        agent._manual_compaction = False
        agent._goal_continuation_active = True
        assert agent.shell_notice_state().idle is False
        agent._goal_continuation_active = False
        agent._pending_requests = {"request": SimpleNamespace(created_at=0.0)}
        assert agent.shell_notice_state().idle is False
        agent._pending_requests = {}
        assert agent.shell_notice_state().idle is True
        cleanup(agent)
    asyncio.run(scenario())


def test_starting_and_dead_agents_are_not_idle():
    async def scenario():
        agent = make_agent(ephemeral=False)
        agent._track_shell(SHELL, 10.0, "uv run pytest")
        assert agent.state == AgentState.STARTING
        assert agent.provider_idle() is False
        assert agent.shell_notice_state().idle is False
        agent.state = AgentState.ASSISTANT_TURN
        agent._completion_activity()
        agent._completion_provider_ended()
        agent.state = AgentState.DEAD
        assert agent.provider_idle() is False
        cleanup(agent)
    asyncio.run(scenario())


def test_working_state_without_completion_activity_is_not_idle():
    async def scenario():
        agent = make_agent(ephemeral=False)
        agent._track_shell(SHELL, 10.0, "uv run pytest")
        agent.state = AgentState.ASSISTANT_TURN
        assert agent._has_actual_turn_work() is False
        assert agent.provider_idle() is False
        assert agent.shell_notice_state().idle is False
        cleanup(agent)
    asyncio.run(scenario())


def test_notice_reaches_an_agent_held_by_a_rejected_shell_ending(monkeypatch):
    async def scenario():
        agent = held_agent(monkeypatch)
        scheduled = []
        agent._schedule_turn = lambda text, images, **kwargs: scheduled.append(text)
        manager = make_manager(agent)

        await manager._shell_notice_step(agent)
        assert agent._shell_notice_idle_since is not None
        assert agent._shell_notice_task is None

        agent._shell_notice_idle_since = time.time() - SHELL_NOTICE_DELAY_SECONDS - 1
        await manager._shell_notice_step(agent)
        assert agent._shell_notice_task is not None
        await agent._shell_notice_task

        [text] = scheduled
        assert "background shell(s) still running" in text
        assert "uv run pytest -k queued_create" in text
        assert agent._shell_notice_notified == {SHELL_KEY}
        # The notice opens a real turn: the agent is no longer idle.
        assert agent._actual_root_active is True
        assert agent.provider_idle() is False
        cleanup(agent)
    asyncio.run(scenario())


def test_reconciliation_runs_while_a_rejected_shell_ending_holds_the_turn(monkeypatch):
    monkeypatch.setattr("twicc.providers.codex.agent.manager.command_processes_may_run",
                        lambda pid, since: False)

    async def scenario():
        agent = held_agent(monkeypatch)
        agent.get_pid = lambda: 123
        agent._schedule_background_work_refresh = MagicMock()
        manager = make_manager(agent)
        manager._state_based_timeout = lambda agent, now: None

        await manager._check_agent_timeout(agent, time.time())

        assert agent._live_shells == {}
        agent._schedule_background_work_refresh.assert_called_once()
        cleanup(agent)
    asyncio.run(scenario())


def test_reconciliation_skips_actual_root_work(monkeypatch):
    monkeypatch.setattr("twicc.providers.codex.agent.manager.command_processes_may_run",
                        lambda pid, since: False)

    async def scenario():
        agent = held_agent(monkeypatch)
        agent._actual_root_active = True
        agent.get_pid = lambda: 123
        agent._schedule_background_work_refresh = MagicMock()
        manager = make_manager(agent)
        manager._state_based_timeout = lambda agent, now: None

        await manager._check_agent_timeout(agent, time.time())

        assert set(agent._live_shells) == {SHELL}
        cleanup(agent)
    asyncio.run(scenario())


def test_hardcoded_command_allowed_while_a_rejected_shell_ending_holds_the_turn(monkeypatch):
    async def scenario():
        agent = held_agent(monkeypatch)
        ran = []

        async def run_hardcoded_command(command):
            ran.append(command.name)

        async def apply_agent_settings(settings):
            return None

        agent.run_hardcoded_command = run_hardcoded_command
        agent.apply_agent_settings = apply_agent_settings
        manager = make_manager(agent)
        await manager._dispatch_hardcoded_command(
            agent.session_id, "project", "/tmp", SimpleNamespace(name="compact", args=""), None,
        )
        assert ran == ["compact"]
        cleanup(agent)
    asyncio.run(scenario())
