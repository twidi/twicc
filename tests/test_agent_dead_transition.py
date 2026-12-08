"""An agent dies once: one DEAD transition, one DEAD callback, and ``wait_for_dead`` covers it.

``wait_for_dead`` returns once the DEAD state-change callback is done. Its callers
(``BaseAgentManager.shutdown`` before the DB writer stops, the Claude interrupt path
before a restart) rely on it: no lifecycle write of that agent may start later.

Several paths can reach the death of one agent at the same time: a manual stop, a
settings restart from a USER_TURN callback, a provider error. Each checks ``DEAD`` and
then awaits before it calls ``_transition_to_dead``, so two of them can both pass the
check. Only the first transition may set DEAD and run the DEAD callback. A later one
waits for that callback, unless it runs inside it. A state change or a notification
after DEAD runs nothing.
"""

import asyncio

import pytest

from tests.agent_helpers import InitializedAgent
from twicc.agent.states import AgentState

WAIT = 5


class RecordingAgent(InitializedAgent):
    """An agent without a provider process. Its state-change callback records each state it sees."""

    def __init__(self) -> None:
        super().__init__("dead-once-agent", "project")
        self.notified: list[AgentState] = []
        self.gate: asyncio.Event | None = None
        self._state_change_callback = self._record

    async def _record(self, agent) -> None:
        self.notified.append(agent.state)
        if self.gate is not None:
            await asyncio.wait_for(self.gate.wait(), WAIT)

    async def interrupt_or_kill(self, reason: str) -> None:
        await self._transition_to_dead()


async def _until(condition) -> None:
    async with asyncio.timeout(WAIT):
        while not condition():
            await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_a_late_second_transition_runs_no_second_dead_callback():
    """A stop that passed its DEAD check before the first death ends after ``wait_for_dead``."""
    agent = RecordingAgent()
    await agent._transition_to_dead()
    assert await agent.wait_for_dead(timeout=WAIT)
    revision = agent._state_revision

    await agent._transition_to_dead()

    assert agent.notified == [AgentState.DEAD]
    assert agent._state_revision == revision


@pytest.mark.asyncio
async def test_a_concurrent_second_transition_waits_for_the_first_dead_callback():
    agent = RecordingAgent()
    agent.gate = asyncio.Event()
    first = asyncio.create_task(agent._transition_to_dead())
    await _until(lambda: agent.notified)
    second = asyncio.create_task(agent._transition_to_dead())
    for _ in range(5):
        await asyncio.sleep(0)
    # The DEAD callback still runs: the second caller cannot treat the agent as gone yet.
    assert not second.done()
    assert not agent._dead_callback_done_event.is_set()

    agent.gate.set()
    await asyncio.wait_for(asyncio.gather(first, second), WAIT)

    assert agent.notified == [AgentState.DEAD]
    assert agent._dead_callback_done_event.is_set()


@pytest.mark.asyncio
async def test_a_transition_from_inside_the_dead_callback_neither_waits_nor_notifies_again():
    agent = RecordingAgent()

    async def stop_again(dying) -> None:
        agent.notified.append(dying.state)
        if len(agent.notified) == 1:
            await dying.interrupt_or_kill("manual")

    agent._state_change_callback = stop_again
    await asyncio.wait_for(agent._transition_to_dead(), WAIT)

    assert agent.notified == [AgentState.DEAD]
    assert await agent.wait_for_dead(timeout=WAIT)


@pytest.mark.asyncio
async def test_a_state_change_after_dead_keeps_dead_and_notifies_nothing():
    """A completion commit that sets USER_TURN on an agent that died meanwhile."""
    agent = RecordingAgent()
    await agent._transition_to_dead()
    revision = agent._state_revision

    agent._set_state(AgentState.USER_TURN)
    await agent._notify_state_change()

    assert agent.state == AgentState.DEAD
    assert agent._state_revision == revision
    assert agent.notified == [AgentState.DEAD]


@pytest.mark.asyncio
async def test_a_notification_from_another_path_after_dead_runs_no_dead_callback():
    agent = RecordingAgent()
    await agent._transition_to_dead()

    await agent._notify_state_change()

    assert agent.notified == [AgentState.DEAD]


@pytest.mark.asyncio
async def test_two_concurrent_claude_kills_run_one_dead_callback(monkeypatch, tmp_path):
    """The race the runtime tests traced: a manual stop and a settings-restart kill.

    Both kills pass the DEAD check, then await the SDK shutdown. The first one
    ends the agent and releases ``wait_for_dead``. The second one ends later.
    """
    from tests.test_agent_start_failure import make_started_claude_agent

    agent = make_started_claude_agent(monkeypatch, str(tmp_path))
    del agent._transition_to_dead
    shutdowns = [asyncio.Event(), asyncio.Event()]
    pending = iter(shutdowns)

    async def shutdown_sdk_client() -> None:
        await asyncio.wait_for(next(pending).wait(), WAIT)

    agent._shutdown_sdk_client = shutdown_sdk_client
    notified: list[AgentState] = []

    async def record(dying) -> None:
        notified.append(dying.state)

    agent._state_change_callback = record
    manual = asyncio.create_task(agent.kill("manual"))
    settings = asyncio.create_task(agent.kill("apply-settings"))
    for _ in range(5):
        await asyncio.sleep(0)

    shutdowns[0].set()
    await asyncio.wait_for(manual, WAIT)
    assert await agent.wait_for_dead(timeout=WAIT)
    assert notified == [AgentState.DEAD]

    shutdowns[1].set()
    await asyncio.wait_for(settings, WAIT)

    assert notified == [AgentState.DEAD]
    assert agent.state == AgentState.DEAD


@pytest.mark.django_db(transaction=True)
def test_a_pending_settings_restart_skips_an_agent_that_died_during_its_checks():
    """A USER_TURN callback applies startup settings while the agent is stopped.

    The callback reads the session's crons, an await. A stop ends the agent
    meanwhile. The callback must then neither stop it again nor restart the
    session with the parked text: the agent is no longer the live one.
    """
    from unittest.mock import AsyncMock

    from tests.test_approval_interrupt_reporting import _claude_agent_for_settings
    from twicc.core.enums import Provider
    from twicc.core.models import Project, Session
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
    from twicc.providers.helpers import AgentSettings, get_provider_helpers

    project = Project.objects.create(id="-p")
    session = Session.objects.create(id="s1", file_path="s1.jsonl", project=project, provider=Provider.CLAUDE_CODE)
    helpers = get_provider_helpers(Provider.CLAUDE_CODE)
    current = helpers.enforce_agent_settings_consistency(helpers.resolve_agent_settings(AgentSettings.from_session(session)))
    Session.objects.filter(id="s1").update(effort="max" if current.effort != "max" else "low")  # a startup change
    agent, parent = _claude_agent_for_settings(current)
    manager = ClaudeCodeAgentManager.__new__(ClaudeCodeAgentManager)
    parked = {"text": "parked"}
    manager._pending_after_restart = {agent.session_id: parked}
    manager._agents = {agent.session_id: agent}
    manager._restart_after_kill = AsyncMock()
    manager._broadcast_agent_state = AsyncMock()
    manager._finish_deferred_completion_handoff = lambda token: None
    manager._parked_release_after_start = lambda session_id, pending: None

    async def session_has_crons(dying) -> bool:
        # A stop ends the agent during this await.
        dying.state = AgentState.DEAD
        del manager._agents[dying.session_id]
        return False

    manager._session_has_crons = session_has_crons
    manager._check_session_writable = AsyncMock(return_value=None)
    asyncio.run(manager._apply_pending_settings(agent))

    parent.note_interrupt_requested.assert_not_awaited()
    parent.interrupt_or_kill.assert_not_awaited()
    manager._restart_after_kill.assert_not_awaited()
    assert manager._pending_after_restart == {agent.session_id: parked}
