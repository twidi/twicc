"""Thread lanes of the agents: one lane per agent object, closed once at the agent's real end.

Design: docs/plans/2026-11-27-shared-thread-lanes-design.md, section 4.2 (the
"Agent" and "Process-wide monitors" rows) and section 4.3. The lane tests use
the ``lane_db`` fixture (tests/thread_lanes_helpers.py): lanes on, lane threads
on a WAL file, and a leak check at teardown (no open lane, no orphan). The
tests marked "lanes off" use no fixture: lanes stay off, as in the rest of the
suite.

The agents are ``InitializedAgent`` subclasses (tests/agent_helpers.py): a
real ``BaseAgent.__init__`` (it opens the lane) without a provider process.
The base manager is the ``Manager`` of tests/test_agent_start_failure.py,
with the DB persistence of ``_register_and_start`` skipped.
"""

import ast
import asyncio
import contextvars
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from asgiref.sync import SyncToAsync, sync_to_async

from tests.agent_helpers import InitializedAgent
from tests.test_agent_start_failure import Manager
import twicc
from twicc import thread_lanes
from twicc.agent import base_agent, base_manager
from twicc.agent.base_manager import BaseAgentManager
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.providers import db_writer
from twicc.providers.helpers import AgentSettings
from twicc.thread_lanes import (
    THREAD_NAME_PREFIX,
    close_thread_lane,
    open_thread_lane,
    run_in_thread_lane,
    thread_lane_report,
)

pytestmark = pytest.mark.asyncio

WAIT = 5
SESSION_ID = "agent-0001-lane"
AGENT_LANE_PREFIX = f"{THREAD_NAME_PREFIX}agent:codex:agent-00"


def _current_lane():
    return SyncToAsync.thread_sensitive_context.get(None)


def _thread_name() -> str:
    return threading.current_thread().name


def _lane_names() -> list[str]:
    return [lane["name"] for lane in thread_lane_report()["lanes"]]


@asynccontextmanager
async def _no_admission():
    yield


async def _skip_write(coro_factory, *, content_activity=False):
    """Stand-in for ``run_under_db_write_lock``: the ``ProcessRun`` persistence is not under test."""


def _manager(monkeypatch, create=None) -> Manager:
    """A base manager whose ``_register_and_start`` runs without the DB writer, broadcasts or monitors."""
    manager = Manager(create or AsyncMock())
    monkeypatch.setattr(db_writer, "storage_admission", _no_admission)
    monkeypatch.setattr(base_manager, "run_under_db_write_lock", _skip_write)
    manager._broadcast_session_updated = AsyncMock()
    manager._on_state_change = AsyncMock()
    manager._ensure_timeout_monitor_running = lambda: None
    return manager


class LaneAgent(InitializedAgent):
    """An agent without a provider process. Its ``interrupt_or_kill`` records the reasons."""

    def __init__(self, session_id: str = SESSION_ID) -> None:
        super().__init__(session_id, "project")
        self.kill_reasons: list[str] = []

    async def interrupt_or_kill(self, reason: str) -> None:
        self.kill_reasons.append(reason)


class LoopAgent(LaneAgent):
    """``start`` spawns a message loop that ends with ``_transition_to_dead``, as the providers do."""

    async def start(self, text, on_state_change, resume, **kwargs):
        self._state_change_callback = on_state_change
        self.release = asyncio.Event()
        self.loop_task = self._spawn(self._message_loop(), name=f"loop-{self.session_id}")

    async def _message_loop(self) -> None:
        await asyncio.wait_for(self.release.wait(), WAIT)
        self.loop_thread = await sync_to_async(_thread_name)()
        await self._transition_to_dead()


class FailingStartAgent(LaneAgent):
    """``start`` raises; ``interrupt_or_kill`` (the manager's cleanup) spawns an agent task.

    With ``sdk_reader``, ``start`` also creates a task with ``loop.create_task``,
    as the provider SDKs do: it is not an agent task (not in ``_lane_tasks``).
    """

    def __init__(self, *, sdk_reader: bool = False, cleanup_waits: bool = True) -> None:
        super().__init__()
        self.with_sdk_reader = sdk_reader
        self.reader_go = asyncio.Event()
        self.cleanup_go = asyncio.Event()
        if not cleanup_waits:
            self.cleanup_go.set()
        self.lane_closed_when_start_ended: bool | None = None
        self.lane_closed_when_cleanup_started: bool | None = None
        self.cleanup_task: asyncio.Task | None = None

    async def start(self, text, on_state_change, resume, **kwargs):
        lane = self._thread_lane
        asyncio.current_task().add_done_callback(
            lambda _task: setattr(self, "lane_closed_when_start_ended", lane.closed),
        )
        if self.with_sdk_reader:
            self.sdk_reader = asyncio.get_running_loop().create_task(self._sdk_reader())
        raise RuntimeError("connect failed")

    async def _sdk_reader(self) -> None:
        await asyncio.wait_for(self.reader_go.wait(), WAIT)
        self.reader_thread = await sync_to_async(_thread_name)()

    async def interrupt_or_kill(self, reason: str) -> None:
        self.kill_reasons.append(reason)
        self.lane_closed_when_cleanup_started = self._thread_lane.closed
        self.cleanup_task = self._spawn(self._cleanup(), name=f"cleanup-{self.session_id}")

    async def _cleanup(self) -> None:
        await asyncio.wait_for(self.cleanup_go.wait(), WAIT)
        self.cleanup_lane = _current_lane()
        self.cleanup_thread = await sync_to_async(_thread_name)()


async def _start(manager: Manager, directory) -> None:
    # ``report_start_failure=False``: the raw exception propagates, and no log
    # record keeps a traceback (and through it the agent and its lane) alive.
    await manager._start_agent(
        SESSION_ID, "project", str(directory), "hi", resume=True, settings=AgentSettings(),
        report_start_failure=False,
    )


# --- The agent's end -----------------------------------------------------------------------------------------


async def test_lane_closes_after_message_loop_returns(lane_db, monkeypatch):
    agent = LoopAgent()
    lane = agent._thread_lane
    assert lane.name == f"agent:codex:{SESSION_ID[:8]}"
    manager = _manager(monkeypatch)

    await manager._register_and_start(agent, "hi", resume=True)
    # The start task ended; the message loop still runs.
    assert not lane.closed

    agent.release.set()
    await asyncio.wait_for(agent.loop_task, WAIT)
    await asyncio.sleep(0)

    assert agent.state == AgentState.DEAD
    assert agent.loop_thread.startswith(AGENT_LANE_PREFIX)
    assert lane.closed
    assert _lane_names() == []


async def test_close_is_requested_once_and_idempotent(lane_db, monkeypatch):
    closes = []
    real_close = base_agent.close_thread_lane

    def spy(lane):
        closes.append(lane)
        real_close(lane)

    monkeypatch.setattr(base_agent, "close_thread_lane", spy)
    agent = LaneAgent()
    lane = agent._thread_lane
    go = asyncio.Event()

    async def work():
        await asyncio.wait_for(go.wait(), WAIT)
        return await sync_to_async(_thread_name)()

    task = agent._spawn(work(), name="work")
    agent._request_lane_close()
    agent._request_lane_close()
    # An agent task still runs: the request waits for it.
    assert not lane.closed
    assert closes == []

    go.set()
    assert (await asyncio.wait_for(task, WAIT)).startswith(AGENT_LANE_PREFIX)
    await asyncio.sleep(0)
    assert lane.closed

    # Later requests, the death included, change nothing.
    agent._request_lane_close()
    agent._state_change_callback = AsyncMock()
    await agent._transition_to_dead()
    assert closes == [lane]


# --- Failed starts -------------------------------------------------------------------------------------------


async def test_failed_start_closes_the_lane_after_the_cleanup(lane_db, monkeypatch, tmp_path):
    agent = FailingStartAgent(sdk_reader=True)
    lane = agent._thread_lane
    manager = _manager(monkeypatch, AsyncMock(return_value=agent))

    with pytest.raises(RuntimeError, match="connect failed"):
        await _start(manager, tmp_path)

    # (1) No close request when the start task ends: the cleanup still needs the lane.
    # The start task's done callbacks run after the caller's wakeup: let them run.
    await asyncio.sleep(0)
    assert agent.lane_closed_when_start_ended is False
    assert agent.lane_closed_when_cleanup_started is False
    assert agent.kill_reasons == ["startup-failed"]
    # (2) The failure path requested the close; the cleanup task still runs.
    assert not lane.closed
    agent.cleanup_go.set()
    await asyncio.wait_for(agent.cleanup_task, WAIT)
    await asyncio.sleep(0)
    assert agent.cleanup_lane is lane
    assert agent.cleanup_thread.startswith(AGENT_LANE_PREFIX)
    assert lane.closed

    # (3) The SDK reader is not an agent task: after the close it is an orphan.
    agent.reader_go.set()
    await asyncio.wait_for(agent.sdk_reader, WAIT)
    assert not agent.reader_thread.startswith(THREAD_NAME_PREFIX)
    assert lane.name in thread_lane_report()["orphans"]


async def test_failed_start_cleanup_spawns_no_closed_lane_warning(lane_db, monkeypatch, tmp_path, caplog):
    agent = FailingStartAgent(cleanup_waits=False)
    lane = agent._thread_lane
    manager = _manager(monkeypatch, AsyncMock(return_value=agent))
    # The test logging config disables the ``twicc`` loggers and stops their propagation.
    monkeypatch.setattr(thread_lanes.logger, "handlers", [caplog.handler])
    monkeypatch.setattr(thread_lanes.logger, "disabled", False)
    monkeypatch.setattr(thread_lanes.logger, "propagate", False)
    monkeypatch.setattr(thread_lanes.logger, "level", logging.WARNING)

    with caplog.at_level(logging.WARNING):
        with pytest.raises(RuntimeError, match="connect failed"):
            await _start(manager, tmp_path)
        await asyncio.wait_for(agent.cleanup_task, WAIT)
        await asyncio.sleep(0)

    assert [record for record in caplog.records if record.name == "twicc.thread_lanes"] == []
    # The cleanup's ``self._spawn`` ran on the agent lane itself, still open
    # (not on a new lane of the same name).
    assert agent.cleanup_lane is lane
    assert agent.cleanup_thread.startswith(AGENT_LANE_PREFIX)
    assert lane.closed


# --- Hybrid boot adoption ------------------------------------------------------------------------------------


class AdoptedAgent(LaneAgent):
    """Stands for ``HybridClaudeAgent`` in the boot adoption."""

    provider = Provider.CLAUDE_CODE
    built: list["AdoptedAgent"] = []

    def __init__(self, *, session_id, project_id, cwd, agent_settings):
        super().__init__(session_id)
        AdoptedAgent.built.append(self)


@pytest.fixture
def hybrid_rows(transactional_db):
    """Two hybrid sessions with a project directory (read by the adoption on an ``asyncio.to_thread`` worker)."""
    from twicc.core.models import Project, Session

    project = Project.objects.create(id="-lane-adopt", directory="/tmp/lane-adopt")
    ids = ["adopt-1-aaaa", "adopt-2-bbbb"]
    for session_id in ids:
        Session.objects.create(
            id=session_id, file_path=f"{session_id}.jsonl", project=project,
            provider=Provider.CLAUDE_CODE.value, hybrid=True,
        )
    AdoptedAgent.built = []
    yield ids
    AdoptedAgent.built = []


def _adoption_manager(monkeypatch, session_ids, *, pane_status, register):
    from twicc.providers.claude_code.agent.hybrid import tmux as hybrid_tmux
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    monkeypatch.setattr(
        hybrid_tmux, "list_hybrid_sessions",
        lambda: [hybrid_tmux.HYBRID_SESSION_PREFIX + session_id for session_id in session_ids],
    )
    monkeypatch.setattr(hybrid_tmux, "pane_status", pane_status)
    monkeypatch.setattr("twicc.providers.claude_code.agent.hybrid.agent.HybridClaudeAgent", AdoptedAgent)
    manager = ClaudeCodeAgentManager()
    manager._register_and_start = register
    return manager


async def test_failed_adoption_closes_the_lane(lane_db, hybrid_rows, monkeypatch):
    async def register(agent, text, *, resume, adopt):
        raise RuntimeError("attach failed")

    manager = _adoption_manager(
        monkeypatch, hybrid_rows[:1], pane_status=lambda session_id: (123, False), register=register,
    )
    await manager.adopt_running_hybrid_sessions()

    [agent] = AdoptedAgent.built
    assert agent._thread_lane.closed


async def test_cancelled_adoption_closes_the_lane_and_propagates(lane_db, hybrid_rows, monkeypatch):
    async def register(agent, text, *, resume, adopt):
        raise asyncio.CancelledError

    manager = _adoption_manager(
        monkeypatch, hybrid_rows[:1], pane_status=lambda session_id: (123, False), register=register,
    )
    with pytest.raises(asyncio.CancelledError):
        await manager.adopt_running_hybrid_sessions()

    [agent] = AdoptedAgent.built
    assert agent._thread_lane.closed


async def test_failed_adoption_step_before_the_agent_exists_leaves_the_previous_agent_lane_open(
    lane_db, hybrid_rows, monkeypatch,
):
    first, second = hybrid_rows

    def pane_status(session_id):
        if session_id == second:
            raise RuntimeError("tmux status failed")
        return 123, False

    async def register(agent, text, *, resume, adopt):
        manager._agents[agent.session_id] = agent

    manager = _adoption_manager(monkeypatch, hybrid_rows, pane_status=pane_status, register=register)
    await manager.adopt_running_hybrid_sessions()

    # The second iteration failed before its agent existed: the first agent is live.
    [agent] = AdoptedAgent.built
    assert agent.session_id == first
    assert not agent._thread_lane.closed
    agent._request_lane_close()
    assert agent._thread_lane.closed


# --- Codex construction failure ------------------------------------------------------------------------------


async def test_codex_create_agent_failure_after_construction_closes_the_lane(lane_db, monkeypatch):
    from tests.test_codex_attachment_delivery import _install_creation_fakes
    from twicc.providers.codex.agent import manager as manager_module
    from twicc.providers.codex.agent.agent import CodexAgent
    from twicc.providers.codex.agent.manager import CodexAgentManager

    codex = _install_creation_fakes(monkeypatch, [], "canonical-lane")
    # The real agent class: its ``BaseAgent.__init__`` opens the lane.
    monkeypatch.setattr(manager_module, "CodexAgent", CodexAgent)
    codex._client = SimpleNamespace(_sync=SimpleNamespace(_approval_handler=lambda method, params: {}))
    built = []

    async def seed_fails(self, *, pending_id):
        built.append(self)
        raise RuntimeError("seed failed")

    monkeypatch.setattr(CodexAgent, "_seed_context_baseline", seed_fails)

    with pytest.raises(RuntimeError, match="seed failed"):
        await CodexAgentManager()._create_agent(
            "draft-lane", "project-id", "/tmp", resume=False, settings=AgentSettings(permission_mode="yolo"),
        )

    [agent] = built
    assert agent._thread_lane.closed
    assert codex.closed


async def test_codex_agent_construction_failure_after_the_base_init_closes_the_lane(lane_db, monkeypatch):
    from twicc.providers.codex.agent.agent import CodexAgent

    opened = []
    real_open = base_agent.open_thread_lane

    def spy(name):
        lane = real_open(name)
        opened.append(lane)
        return lane

    monkeypatch.setattr(base_agent, "open_thread_lane", spy)
    # No ``_client``: the SDK approval-handler patch, the last step of
    # ``CodexAgent.__init__`` after ``BaseAgent.__init__``, raises.
    with pytest.raises(AttributeError):
        CodexAgent(
            session_id="codex-init-fail", project_id="project", cwd="/tmp", settings=AgentSettings(),
            codex=SimpleNamespace(), thread=None,
        )

    [lane] = opened
    assert lane.closed
    assert _lane_names() == []


# --- Agents built with ``__new__`` and lanes off -------------------------------------------------------------


async def test_agent_built_with_new_spawns_a_plain_task_and_dies_cleanly():
    agent = object.__new__(LaneAgent)

    async def work():
        return _current_lane()

    task = agent._spawn(work(), name="plain")
    assert await asyncio.wait_for(task, WAIT) is None

    agent.session_id = "agent-new"
    agent._set_state = lambda state: None
    agent._notify_state_change = AsyncMock()
    agent._turn_trigger_expected = ()
    agent._turn_trigger_discard = lambda ids: None
    agent._dead_callback_done_event = asyncio.Event()
    await agent._transition_to_dead()
    assert agent._dead_callback_done_event.is_set()
    agent._request_lane_close()


_START_MARK = contextvars.ContextVar("start_mark", default=None)


class MarkingAgent(LaneAgent):
    async def start(self, text, on_state_change, resume, **kwargs):
        self.start_task = asyncio.current_task()
        _START_MARK.set("set inside start")


async def test_lanes_off_start_runs_in_the_callers_task(monkeypatch):
    agent = MarkingAgent()
    assert agent._thread_lane is None
    manager = _manager(monkeypatch)

    await manager._register_and_start(agent, "hi", resume=True)

    assert agent.start_task is asyncio.current_task()
    assert _START_MARK.get() == "set inside start"


# --- Process-wide monitors and the cron restart --------------------------------------------------------------


def _dead_claude_agent(session_id: str) -> SimpleNamespace:
    """A dead Claude agent eligible for the cron restart (its ``ProcessRun`` row was kept)."""
    return SimpleNamespace(
        session_id=session_id, ephemeral=False, _title_process_token=None, process_run=object(),
        kill_reason="error", get_info=lambda: SimpleNamespace(state=AgentState.DEAD, session_id=session_id),
    )


async def test_timeout_monitor_and_cron_restart_get_their_own_lanes(lane_db, monkeypatch, settings):
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    settings.CRON_AUTO_RESTART = True
    monkeypatch.setattr(BaseAgentManager, "_on_state_change", AsyncMock())
    manager = ClaudeCodeAgentManager()
    manager._completion_lifecycle_guard = lambda agent: None
    manager._completion_lifecycle_is_current = lambda agent, guard: True
    seen: dict[str, tuple] = {}
    started = {key: asyncio.Event() for key in ("timeout", "cron-expiry", "cron-restart")}

    async def record(key):
        seen[key] = (_current_lane(), await sync_to_async(_thread_name)())
        started[key].set()
        await asyncio.Event().wait()  # runs until cancelled

    manager._run_timeout_monitor = lambda: record("timeout")
    manager._run_cron_expiry_monitor = lambda: record("cron-expiry")
    manager._restart_crons_for_session = lambda session_id: record("cron-restart")
    session_id = "cron-sess-1234"
    caller = open_thread_lane("caller")

    async def from_the_caller():
        manager._ensure_timeout_monitor_running()
        await manager._on_state_change(_dead_claude_agent(session_id))

    await run_in_thread_lane(caller, from_the_caller())
    close_thread_lane(caller)
    for event in started.values():
        await asyncio.wait_for(event.wait(), WAIT)

    expected = {
        "timeout": "agent-timeout-monitor",
        "cron-expiry": "cron-expiry-monitor",
        "cron-restart": f"cron-restart:{session_id[:8]}",
    }
    for key, name in expected.items():
        lane, thread = seen[key]
        assert lane is not caller
        assert lane.name == name
        assert thread.startswith(f"{THREAD_NAME_PREFIX}{name}")

    tasks = [manager._timeout_monitor_task, manager._cron_expiry_monitor_task, manager._cron_restart_tasks[session_id]]
    assert tasks[0].get_name() == "agent-timeout-monitor"
    assert tasks[2].get_name() == f"cron-restart-{session_id}"
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.sleep(0)
    assert _lane_names() == []


async def test_the_lane_db_reset_cancels_the_monitors(lane_db, settings):
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    settings.CRON_AUTO_RESTART = True
    manager = ClaudeCodeAgentManager()
    gate = asyncio.Event()

    async def monitor():
        await gate.wait()

    manager._run_timeout_monitor = monitor
    manager._run_cron_expiry_monitor = monitor
    manager._ensure_timeout_monitor_running()
    tasks = [manager._timeout_monitor_task, manager._cron_expiry_monitor_task]
    assert sorted(_lane_names()) == ["agent-timeout-monitor", "cron-expiry-monitor"]

    thread_lanes.run_test_resets()
    try:
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), WAIT)
    finally:
        gate.set()  # without the reset, the monitors end here
    await asyncio.sleep(0)

    assert all(task.cancelled() for task in tasks)
    assert manager._timeout_monitor_task is None
    assert manager._cron_expiry_monitor_task is None
    assert _lane_names() == []


# --- Agent tasks on the agent lane (wiring A.1-A.8) ----------------------------------------------------------


def _lane_prefix(agent) -> str:
    return f"{THREAD_NAME_PREFIX}{agent._thread_lane.name}"


def _codex_agent(session_id: str = "codex-lane-0001"):
    """A real ``CodexAgent`` (its ``BaseAgent.__init__`` opens the lane) over a fake SDK client."""
    from twicc.providers.codex.agent.agent import CodexAgent

    codex = SimpleNamespace(_client=SimpleNamespace(_sync=SimpleNamespace(_approval_handler=lambda method, params: {})))
    return CodexAgent(
        session_id=session_id, project_id="project", cwd="/tmp", settings=AgentSettings(),
        codex=codex, thread=None,
    )


async def _record_lane_and_thread(record: dict) -> None:
    record["lane"] = _current_lane()
    record["thread"] = await sync_to_async(_thread_name)()


async def test_turn_task_started_from_a_ws_lane_runs_on_the_agent_lane_and_survives_the_ws(lane_db):
    agent = _codex_agent()
    go = asyncio.Event()
    seen: dict = {}

    async def run_turn(text, images, **kwargs):
        await asyncio.wait_for(go.wait(), WAIT)
        await _record_lane_and_thread(seen)

    agent._run_turn = run_turn
    ws = open_thread_lane("ws")

    async def from_the_ws():
        agent._schedule_turn("hi", None)

    await run_in_thread_lane(ws, from_the_ws())
    # The connection ends while the turn still runs.
    close_thread_lane(ws)
    go.set()
    await asyncio.wait_for(agent._turn_task, WAIT)

    assert agent._turn_task.get_name() == f"codex-turn-{agent.session_id}"
    assert seen["lane"] is agent._thread_lane
    assert seen["thread"].startswith(_lane_prefix(agent))
    assert thread_lane_report()["orphans"] == []
    await asyncio.sleep(0)
    agent._request_lane_close()
    assert agent._thread_lane.closed


async def test_sdk_reader_created_in_connect_runs_on_the_agent_lane(lane_db, monkeypatch, tmp_path):
    from tests.test_agent_start_failure import make_started_claude_agent

    seen: dict = {}
    readers: list[asyncio.Task] = []

    async def connect():
        # The SDK starts its reader with a plain ``loop.create_task`` inside ``connect()``.
        readers.append(asyncio.get_running_loop().create_task(_record_lane_and_thread(seen)))

    agent = make_started_claude_agent(monkeypatch, str(tmp_path), connect=connect)
    manager = _manager(monkeypatch)
    ws = open_thread_lane("ws")

    await run_in_thread_lane(ws, manager._register_and_start(agent, "hi", resume=True))
    close_thread_lane(ws)
    await asyncio.wait_for(asyncio.gather(*readers), WAIT)

    assert seen["lane"] is agent._thread_lane
    assert seen["thread"].startswith(_lane_prefix(agent))
    assert agent._message_loop_task.get_name() == f"claude_code-process-{agent.session_id}"
    await asyncio.wait_for(agent._message_loop_task, WAIT)
    await asyncio.sleep(0)
    agent._request_lane_close()
    assert agent._thread_lane.closed


async def test_codex_approval_from_a_plain_thread_runs_on_the_agent_lane(lane_db):
    agent = _codex_agent()
    agent._loop = asyncio.get_running_loop()
    seen: dict = {}
    entered = asyncio.Event()
    go = asyncio.Event()

    async def approval_handler(method, params):
        seen["task"] = asyncio.current_task()
        entered.set()
        await asyncio.wait_for(go.wait(), WAIT)
        await _record_lane_and_thread(seen)
        return {"decision": "accept"}

    agent._async_approval_handler = approval_handler
    responses: list[dict] = []

    def sdk_reader() -> None:
        # The Codex SDK reader is a plain ``threading.Thread``: its context is empty.
        responses.append(agent._sync_approval_handler_impl("item/commandExecution/requestApproval", {}))

    reader = threading.Thread(target=sdk_reader, name="codex-sdk-reader")
    reader.start()
    await asyncio.wait_for(entered.wait(), WAIT)

    # The handler is an agent task: a close requested while the approval waits leaves the lane open.
    assert seen["task"] in agent._lane_tasks
    assert seen["task"].get_name() == f"codex-approval-{agent.session_id}"
    agent._request_lane_close()
    assert not agent._thread_lane.closed

    go.set()
    await asyncio.to_thread(reader.join, WAIT)
    await asyncio.sleep(0)

    assert responses == [{"decision": "accept"}]
    assert seen["lane"] is agent._thread_lane
    assert seen["thread"].startswith(_lane_prefix(agent))
    assert agent._thread_lane.closed


async def test_codex_approval_bridge_with_lanes_off_awaits_the_handler_directly():
    agent = _codex_agent()
    assert agent._thread_lane is None
    agent._loop = asyncio.get_running_loop()
    tasks: list = []

    async def approval_handler(method, params):
        tasks.append(asyncio.current_task())
        return {"decision": "accept"}

    agent._async_approval_handler = approval_handler
    responses: list[dict] = []
    reader = threading.Thread(
        target=lambda: responses.append(agent._sync_approval_handler_impl("item/commandExecution/requestApproval", {})),
    )
    reader.start()
    await asyncio.to_thread(reader.join, WAIT)

    assert responses == [{"decision": "accept"}]
    # One task, the one ``run_coroutine_threadsafe`` creates, awaits the handler: no agent task.
    [task] = tasks
    assert task.get_coro().__qualname__ == "CodexAgent._approval_on_agent_lane"
    assert agent._lane_tasks == set()


# --- The agent's death: no task spawned on its closed lane ---------------------------------------------------


def _capture_lane_warnings(monkeypatch, caplog) -> None:
    # The test logging config disables the ``twicc`` loggers and stops their propagation.
    monkeypatch.setattr(thread_lanes.logger, "handlers", [caplog.handler])
    monkeypatch.setattr(thread_lanes.logger, "disabled", False)
    monkeypatch.setattr(thread_lanes.logger, "propagate", False)
    monkeypatch.setattr(thread_lanes.logger, "level", logging.WARNING)


def _dying_claude_agent(monkeypatch, directory, disconnects: list):
    """A started Claude agent (fake SDK) with its real death path: ``_transition_to_dead`` and the SDK shutdown."""
    from tests.test_agent_start_failure import make_started_claude_agent

    agent = make_started_claude_agent(monkeypatch, directory)
    del agent._transition_to_dead
    del agent._shutdown_sdk_client

    async def disconnect():
        disconnects.append(agent._thread_lane.closed)

    agent._client_disconnect = disconnect
    return agent


async def test_claude_kill_and_error_deaths_spawn_nothing_on_the_closed_lane(lane_db, monkeypatch, tmp_path, caplog):
    _capture_lane_warnings(monkeypatch, caplog)
    manager = _manager(monkeypatch)
    disconnects: list[bool] = []

    # Normal death: a stop from a connection kills the agent.
    killed = _dying_claude_agent(monkeypatch, str(tmp_path), disconnects)
    with caplog.at_level(logging.WARNING):
        await manager._register_and_start(killed, "hi", resume=True)
        killed._client.disconnect = killed._client_disconnect
        await asyncio.wait_for(killed._message_loop_task, WAIT)
        ws = open_thread_lane("ws")
        await run_in_thread_lane(ws, killed.kill("manual"))
        close_thread_lane(ws)
        await asyncio.sleep(0)
    assert killed.state == AgentState.DEAD
    assert killed._thread_lane.closed

    # Error death: the message loop dies on an error, then shuts the SDK down in the same task.
    failing = _dying_claude_agent(monkeypatch, str(tmp_path), disconnects)
    fail = asyncio.Event()

    async def message_loop():
        await asyncio.wait_for(fail.wait(), WAIT)
        await failing._handle_error("SDK error: boom", exc=RuntimeError("boom"))

    failing._run_message_loop = message_loop
    with caplog.at_level(logging.WARNING):
        await manager._register_and_start(failing, "hi", resume=True)
        failing._client.disconnect = failing._client_disconnect
        fail.set()
        await asyncio.wait_for(failing._message_loop_task, WAIT)
        await asyncio.sleep(0)
    assert failing.state == AgentState.DEAD
    assert failing._thread_lane.closed

    # Both SDK shutdowns ran with the agent lane still open: the error death's
    # one runs after ``_transition_to_dead``, in the message loop, an agent task.
    assert disconnects == [False, False]
    assert [record for record in caplog.records if record.name == "twicc.thread_lanes"] == []


# --- Every agent task goes through ``_spawn`` ----------------------------------------------------------------

# Every module of the agent code: ``agent/`` and each provider's ``agent/``, recursively.
_SCANNED_PATTERNS = ("agent/**/*.py", "providers/*/agent/**/*.py")
# Process-wide (c) sites, not agent tasks: the hooks watcher's tasks inherit its root's lane.
_EXEMPT_FILES = frozenset({"providers/claude_code/agent/hybrid/hooks_watcher.py"})
_TASK_CALLS = frozenset({"create_task", "ensure_future", "run_coroutine_threadsafe", "Task"})
_LANE_CALLS = frozenset({"thread_lane_task", "run_in_thread_lane"})
# The (b) sites of wiring A: a race or helper task awaited inside one call. It
# stays on the caller's lane. (Enclosing function, call) -> (expected count, reason).
_RACE_ALLOWLIST = {
    ("arm_location_change", "create_task"): (
        1, "the SQLite fence commit, shielded and joined before the move reservation can clear it"),
    ("BaseAgent._transition_to_dead", "create_task"): (
        1, "the DEAD notify task, shield-looped until done before the lane close is requested"),
    ("BaseAgent._race_force", "ensure_future"): (
        2, "the raced wait and the force-kill wait, cancelled and awaited in the call's finally"),
    ("BaseAgentManager.shutdown", "create_task"): (
        1, "the per-agent shutdown stops, awaited with a timeout in the call, the rest cancelled"),
    ("BaseAgentManager._prepare_attachment_plan", "ensure_future"): (
        1, "an asyncio.to_thread prepare step (default executor), shielded and awaited in the call"),
    ("ClaudeCodeAgentManager._reconcile_inactive_title", "create_task"): (
        1, "an asyncio.to_thread JSONL rename (default executor), shield-looped in the call"),
    ("CodexAgent.interrupt_or_kill", "ensure_future"): (
        1, "the force-kill wait, raced with the turn task inside the call"),
}
# The Codex approval bridge, called from the SDK reader thread: the coroutine it
# hands to ``run_coroutine_threadsafe`` enters the agent lane through ``_spawn``.
_BRIDGE = ("CodexAgent._sync_approval_handler_impl", "run_coroutine_threadsafe")
_BRIDGE_COROUTINE = "_approval_on_agent_lane"


def _call_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _scopes(tree: ast.AST):
    """Yield (enclosing function, node) for every node of ``tree``."""

    def walk(node, scope: tuple[str, ...]):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                yield (".".join((*scope, child.name)), child)
                yield from walk(child, (*scope, child.name))
                continue
            yield (".".join(scope), child)
            yield from walk(child, scope)

    yield from walk(tree, ())


def _scanned_modules(root: Path) -> list[str]:
    return sorted({str(path.relative_to(root)) for pattern in _SCANNED_PATTERNS for path in root.glob(pattern)})


async def test_every_agent_task_goes_through_spawn():
    root = Path(twicc.__file__).parent
    modules = _scanned_modules(root)
    assert "providers/codex/agent/agent.py" in modules
    assert "providers/claude_code/agent/hybrid/agent.py" in modules
    assert _EXEMPT_FILES <= set(modules)
    offenders = []
    counts: dict[tuple[str, str], int] = {}
    lane_routed = []
    spawning_bridge = False
    for relative in modules:
        if relative in _EXEMPT_FILES:
            continue
        tree = ast.parse((root / relative).read_text(), filename=relative)
        for function, node in _scopes(tree):
            if not isinstance(node, ast.Call):
                continue
            call = _call_name(node)
            if function == f"CodexAgent.{_BRIDGE_COROUTINE}" and call == "_spawn":
                spawning_bridge = True
            if call not in _TASK_CALLS:
                continue
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Call) and _call_name(first) in _LANE_CALLS | {_BRIDGE_COROUTINE}:
                lane_routed.append((function, call))
                continue
            if (function, call) in _RACE_ALLOWLIST:
                counts[(function, call)] = counts.get((function, call), 0) + 1
                continue
            offenders.append(f"{relative}:{node.lineno} {function}: {call}")

    assert offenders == [], "agent tasks must go through self._spawn / agent._spawn (or a lane call)"
    assert counts == {pair: count for pair, (count, _reason) in _RACE_ALLOWLIST.items()}
    assert lane_routed == [_BRIDGE]
    assert spawning_bridge, f"CodexAgent.{_BRIDGE_COROUTINE} must run the handler through self._spawn"
