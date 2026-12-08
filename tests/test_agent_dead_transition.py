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
from types import SimpleNamespace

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


@pytest.mark.asyncio
async def test_a_first_transition_that_raises_leaves_the_death_to_a_later_call():
    """No owner exists until the agent is DEAD: a later stop retries instead of waiting forever."""
    agent = RecordingAgent()
    real_set_state = agent._set_state
    calls = []

    def failing_once(new_state):
        calls.append(new_state)
        if len(calls) == 1:
            raise RuntimeError("transition bug")
        return real_set_state(new_state)

    agent._set_state = failing_once
    with pytest.raises(RuntimeError, match="transition bug"):
        await agent._transition_to_dead()
    assert agent.state != AgentState.DEAD

    await asyncio.wait_for(agent._transition_to_dead(), WAIT)

    assert agent.state == AgentState.DEAD
    assert agent.notified == [AgentState.DEAD]
    assert await agent.wait_for_dead(timeout=WAIT)


@pytest.mark.asyncio
async def test_a_failing_death_cleanup_still_ends_dead():
    """The SDK log release and the completion bookkeeping are best effort: the death goes on."""
    agent = RecordingAgent()

    def broken() -> None:
        raise RuntimeError("cleanup bug")

    agent._sdk_debug_log_path = broken
    agent._completion_enabled = True
    agent._completion_terminate = lambda outcome: broken()

    await asyncio.wait_for(agent._transition_to_dead(), WAIT)

    assert agent.state == AgentState.DEAD
    assert agent.notified == [AgentState.DEAD]
    assert await agent.wait_for_dead(timeout=WAIT)


@pytest.mark.asyncio
async def test_a_cancelled_joiner_raises_and_the_first_transition_still_completes():
    agent = RecordingAgent()
    agent.gate = asyncio.Event()
    first = asyncio.create_task(agent._transition_to_dead())
    await _until(lambda: agent.notified)
    joiner = asyncio.create_task(agent._transition_to_dead())
    for _ in range(5):
        await asyncio.sleep(0)

    joiner.cancel()
    with pytest.raises(asyncio.CancelledError):
        await joiner
    assert not first.done()

    agent.gate.set()
    await asyncio.wait_for(first, WAIT)
    assert agent._dead_callback_done_event.is_set()
    assert agent.notified == [AgentState.DEAD]


@pytest.mark.asyncio
async def test_journal_work_started_by_the_dead_callback_ends_before_wait_for_dead():
    """A persist task spawned during the DEAD callback must not write after ``wait_for_dead``."""
    agent = RecordingAgent()
    release = asyncio.Event()
    persisted = []

    async def persist() -> None:
        await asyncio.wait_for(release.wait(), WAIT)
        persisted.append(True)

    async def callback(dying) -> None:
        dying.notified.append(dying.state)
        dying._completion_own_task(persist())

    agent._state_change_callback = callback
    first = asyncio.create_task(agent._transition_to_dead())
    await _until(lambda: agent.notified)
    for _ in range(5):
        await asyncio.sleep(0)
    assert not agent._dead_callback_done_event.is_set()

    release.set()
    assert await agent.wait_for_dead(timeout=WAIT)
    assert persisted == [True]
    await asyncio.wait_for(first, WAIT)


@pytest.mark.asyncio
@pytest.mark.parametrize("order", [("manual", "apply-settings"), ("apply-settings", "manual")])
async def test_overlapping_claude_kills_keep_the_deliberate_reason(monkeypatch, tmp_path, order):
    """The DEAD callback reads ``kill_reason``: a settings kill must not turn a user's stop into a restart."""
    from tests.test_agent_start_failure import make_started_claude_agent

    agent = make_started_claude_agent(monkeypatch, str(tmp_path))
    del agent._transition_to_dead
    release = asyncio.Event()

    async def shutdown_sdk_client() -> None:
        await asyncio.wait_for(release.wait(), WAIT)

    agent._shutdown_sdk_client = shutdown_sdk_client
    reasons: list[str] = []

    async def record(dying) -> None:
        reasons.append(dying.kill_reason)

    agent._state_change_callback = record
    kills = [asyncio.create_task(agent.kill(reason)) for reason in order]
    for _ in range(5):
        await asyncio.sleep(0)
    release.set()
    await asyncio.wait_for(asyncio.gather(*kills), WAIT)

    assert reasons == ["manual"]


@pytest.mark.parametrize("first", ["manual", "force", "archived", "shutdown"])
@pytest.mark.parametrize("later", ["apply-settings", "error", "auth_required", "shutdown", "manual"])
def test_a_later_stop_path_never_replaces_a_final_reason(first, later):
    agent = RecordingAgent()
    agent._note_kill_reason(first)
    agent._note_kill_reason(later)
    assert agent.kill_reason == first


def test_a_final_reason_replaces_a_restartable_one():
    agent = RecordingAgent()
    agent._note_kill_reason("apply-settings")
    agent._note_kill_reason("shutdown")
    assert agent.kill_reason == "shutdown"


def test_a_codex_stop_keeps_the_deliberate_reason_of_a_stop_in_flight():
    from unittest.mock import AsyncMock

    from tests.test_codex_goal_steering import agent_fixture

    async def run():
        agent, _router, _client = agent_fixture()
        agent._codex.close = AsyncMock()
        agent.kill_reason = "manual"  # set by ``kill_agent`` before its stop
        await agent.interrupt_or_kill("shutdown")
        assert agent.state == AgentState.DEAD
        assert agent.kill_reason == "manual"

    asyncio.run(run())


# --- Claude pending-settings restarts ------------------------------------------------------------------------


def _pending_settings_case():
    """A registered idle Claude agent whose stored startup settings changed, with a parked send.

    Needs the DB (``django_db(transaction=True)``): the manager reads the session row in a thread.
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
    manager._stop_event = asyncio.Event()  # a running manager
    manager._pending_after_restart = {agent.session_id: {"text": "parked", "completion_token": "token"}}
    manager._agents = {agent.session_id: agent}
    manager._cron_restart_tasks = {}
    manager._restart_after_kill = AsyncMock()
    manager._broadcast_agent_state = AsyncMock()
    manager.handoffs = []
    manager._finish_deferred_completion_handoff = manager.handoffs.append
    manager._parked_release_after_start = lambda session_id, pending: None
    manager._session_has_crons = AsyncMock(return_value=False)
    manager._check_session_writable = AsyncMock(return_value=None)
    return manager, agent, parent


def _assert_no_restart(manager) -> None:
    manager._restart_after_kill.assert_not_awaited()
    manager._broadcast_agent_state.assert_not_awaited()


@pytest.mark.django_db(transaction=True)
def test_a_pending_settings_restart_skips_an_agent_that_died_during_its_checks():
    """A USER_TURN callback applies startup settings while the agent is stopped.

    The callback reads the session's crons, an await. A stop ends the agent
    meanwhile. The callback must then neither stop it again nor restart the
    session with the parked text: the agent is no longer the live one.
    """
    manager, agent, parent = _pending_settings_case()
    parked = dict(manager._pending_after_restart)

    async def session_has_crons(dying) -> bool:
        # A stop ends the agent during this await.
        dying.state = AgentState.DEAD
        del manager._agents[dying.session_id]
        return False

    manager._session_has_crons = session_has_crons
    asyncio.run(manager._apply_pending_settings(agent))

    parent.note_interrupt_requested.assert_not_awaited()
    parent.interrupt_or_kill.assert_not_awaited()
    _assert_no_restart(manager)
    assert manager._pending_after_restart == parked


@pytest.mark.django_db(transaction=True)
def test_a_pending_settings_restart_skips_an_idle_agent_that_is_no_longer_registered():
    """Still USER_TURN, but replaced by another agent of the session during the checks."""
    manager, agent, parent = _pending_settings_case()

    async def session_has_crons(replaced) -> bool:
        manager._agents[replaced.session_id] = SimpleNamespace(state=AgentState.STARTING)  # its successor
        return False

    manager._session_has_crons = session_has_crons
    asyncio.run(manager._apply_pending_settings(agent))

    assert agent.state == AgentState.USER_TURN
    parent.note_interrupt_requested.assert_not_awaited()
    parent.interrupt_or_kill.assert_not_awaited()
    _assert_no_restart(manager)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("stop", ["shutdown", "shutdown ended", "stop reason", "stop request"])
def test_a_stop_during_the_settings_kill_wins_over_the_restart(stop):
    """A shutdown, or a user's stop, arrives while the apply-settings kill runs.

    That stop owns the session: no STARTING broadcast, no new agent, and the
    parked text is dropped (its handoff ends), never re-sent. A shutdown shows
    as its set stop event, or as no stop event once it ended. A user's stop
    shows as its reason, or as its request in flight (``kill_agent`` marks the
    agent stopping).
    """
    manager, agent, parent = _pending_settings_case()

    async def kill(reason) -> None:
        if stop == "shutdown":
            manager._stop_event.set()
        elif stop == "shutdown ended":
            manager._stop_event.set()
            manager._stop_event = None
        elif stop == "stop reason":
            agent.kill_reason = "manual"
        else:
            agent._stop_requested = True
        agent.state = AgentState.DEAD

    parent.interrupt_or_kill.side_effect = kill
    asyncio.run(manager._apply_pending_settings(agent))

    parent.interrupt_or_kill.assert_awaited_once_with(reason="apply-settings")
    _assert_no_restart(manager)
    assert manager._pending_after_restart == {}
    assert manager.handoffs == ["token"]


@pytest.mark.parametrize("stop", ["shutdown", "shutdown ended", "force"])
def test_a_stop_during_the_inline_settings_kill_wins_over_the_restart(stop):
    """The same race on a user's send that carries a startup change."""
    from tests.test_timeline_origin_markers import HIGH, _idle_manager

    started = []

    async def scenario():
        manager, agent = _idle_manager(started)
        manager._stop_event = asyncio.Event()  # a running manager

        async def kill(reason) -> None:
            if stop == "shutdown":
                manager._stop_event.set()
            elif stop == "shutdown ended":
                manager._stop_event.set()
                manager._stop_event = None
            else:
                agent.kill_reason = "force"
                agent._stop_requested = True
            agent.state = AgentState.DEAD

        agent.interrupt_or_kill.side_effect = kill
        delivered = await manager.send_to_session("s1", "-p", "/tmp", "hello", HIGH)
        return manager, delivered

    manager, delivered = asyncio.run(scenario())
    assert delivered is False
    assert started == []
    assert manager._pending_after_restart == {}


@pytest.mark.django_db(transaction=True)
def test_a_pending_settings_restart_runs_before_the_first_start_completed():
    """No stop event yet (the first start of the manager's lifecycle runs): no shutdown, the restart runs.

    That first start can complete during the kill and create the stop event: still no shutdown.
    """
    manager, agent, parent = _pending_settings_case()
    manager._stop_event = None

    async def kill(reason) -> None:
        manager._stop_event = asyncio.Event()
        agent.state = AgentState.DEAD

    parent.interrupt_or_kill.side_effect = kill
    asyncio.run(manager._apply_pending_settings(agent))
    manager._restart_after_kill.assert_awaited_once()
