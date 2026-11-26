"""Background work: what still runs behind an agent, whatever its state says.

Covers the provider-agnostic snapshot, its bookkeeping in both agents (Claude
Code tasks, Codex unified-exec processes), its publication (front message +
``ProcessRun`` column), the idle auto-stop it blocks, and the Codex watcher
relay for processes that exit after their turn.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import orjson
import psutil
import pytest
from claude_agent_sdk import SystemMessage, UserMessage
from django.utils import timezone

from twicc.agent.base_manager import BaseAgentManager
from twicc.agent.shell_notice import ShellOwner
from twicc.agent.states import AgentInfo, AgentState, build_background_work, serialize_agent_info
from twicc.core.enums import Provider
from twicc.core.models import Project, ProcessRun, Session, SessionItem
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent, _ShellTask
from twicc.providers.codex.agent.agent import CodexAgent, _TrackedShell
from twicc.providers.helpers import AgentSettings


def _shell(backgrounded: bool = True) -> _ShellTask:
    return _ShellTask(backgrounded=backgrounded, tool_use_id=None, owner=ShellOwner.MAIN, owner_ref=None,
                      description=None, command=None, output_path=None, started_at=time.time())


def _with_publication_state(agent):
    agent._background_work_refresh_task = None
    agent._background_work_dirty = False
    agent._published_background_work = None
    agent._background_work_callback = None
    agent._background_work_broadcast_failures = 0
    return agent


def _claude_agent() -> ClaudeCodeAgent:
    agent = ClaudeCodeAgent("claude-1", "p", "/tmp", AgentSettings(), AsyncMock(), AsyncMock(), AsyncMock())
    agent.session_id = "claude-1"
    agent.state = AgentState.ASSISTANT_TURN
    agent._live_background_tasks = {}
    agent._live_monitor_tasks = set()
    agent._live_workflow_tasks = {}
    agent._ended_workflow_tasks = set()
    agent._live_shell_tasks = {}
    agent._listed_background_tasks = set()
    agent._wakeup_refresh_handle = None
    agent._pending_wakeup_at = None
    agent._waiting_label_active = False
    agent._broadcast_process_label = AsyncMock()
    agent._pending_requests = {}
    agent._init_shell_notice_state()
    agent._init_claude_shell_notice_state()
    return _with_publication_state(agent)


def _codex_agent() -> CodexAgent:
    agent = CodexAgent("codex-1", "p", "/tmp", AgentSettings(), AsyncMock(), AsyncMock(), work_dirs=[])
    agent.session_id = "codex-1"
    agent.state = AgentState.USER_TURN
    agent._live_subagents = {}
    agent._live_shells = {}
    agent._first_shell_started_at = None
    agent._recently_ended_shells = {}
    agent._goal_continuation_active = False
    agent._subagent_hold_active = False
    agent._manual_compaction = False
    agent._pending_requests = {}
    agent._init_shell_notice_state()
    agent._init_codex_shell_notice_state()
    return _with_publication_state(agent)


def _child(pid: int, created: float, cmdline: list[str], status: str = "sleeping"):
    return SimpleNamespace(pid=pid, create_time=lambda: created, cmdline=lambda: cmdline, status=lambda: status)


def _task(subtype: str, task_id: str, **data) -> SystemMessage:
    return SystemMessage(subtype=subtype, data={"subtype": subtype, "task_id": task_id, **data})


def _task_list(*task_ids: str) -> SystemMessage:
    tasks = [{"task_id": task_id, "task_type": "local_bash", "description": ""} for task_id in task_ids]
    return SystemMessage(subtype="background_tasks_changed", data={"subtype": "background_tasks_changed", "tasks": tasks})


def _command_event(method: str, process_id: str | None, thread_id: str = "codex-1"):
    item = SimpleNamespace(type="commandExecution", process_id=process_id, command="sleep 60")
    return method, SimpleNamespace(thread_id=thread_id, item=item)


# ---------------------------------------------------------------------------
# The snapshot
# ---------------------------------------------------------------------------


class TestSnapshotShape:
    def test_nothing_running_is_none(self):
        assert build_background_work() is None

    def test_one_fixed_shape_whatever_runs(self):
        assert build_background_work(shells=2) == {
            "subagents": 0, "shells": 2, "monitors": 0, "workflows": 0,
            "scheduled_wakeup_at": None, "goal": False,
        }

    def test_wakeup_is_iso_utc(self):
        snapshot = build_background_work(scheduled_wakeup_at=0.0)
        assert snapshot["scheduled_wakeup_at"] == "1970-01-01T00:00:00+00:00"

    def test_serialized_only_when_something_runs(self):
        base = AgentInfo(
            session_id="s", project_id="p", provider=Provider.CLAUDE_CODE,
            state=AgentState.USER_TURN, previous_state=None,
            started_at=0.0, state_changed_at=0.0, last_activity=0.0,
        )
        assert "background_work_in_progress" not in serialize_agent_info(base)
        busy = base._replace(background_work_in_progress=build_background_work(shells=1))
        assert serialize_agent_info(busy)["background_work_in_progress"]["shells"] == 1

    def test_a_dead_or_ephemeral_agent_reports_nothing(self):
        agent = _claude_agent()
        agent._live_shell_tasks["b1"] = _shell()
        assert agent.background_work_snapshot()["shells"] == 1
        agent.state = AgentState.DEAD
        assert agent.background_work_snapshot() is None
        agent.state = AgentState.USER_TURN
        agent.ephemeral = True
        assert agent.background_work_snapshot() is None


# ---------------------------------------------------------------------------
# Claude Code bookkeeping
# ---------------------------------------------------------------------------


class TestClaudeTracking:
    def test_only_backgrounded_shells_count(self):
        agent = _claude_agent()
        asyncio.run(agent._update_live_tasks(_task("task_started", "fg", task_type="local_bash", is_backgrounded=False)))
        asyncio.run(agent._update_live_tasks(_task("task_started", "bg", task_type="local_bash", is_backgrounded=True)))
        assert agent.background_shell_count() == 1

    def test_a_shell_moved_to_the_background_starts_counting(self):
        agent = _claude_agent()
        asyncio.run(agent._update_live_tasks(_task("task_started", "b1", task_type="local_bash", is_backgrounded=False)))
        asyncio.run(agent._update_live_tasks(_task("task_updated", "b1", patch={"is_backgrounded": True})))
        assert agent.background_shell_count() == 1

    def test_the_terminal_event_releases_the_shell(self):
        agent = _claude_agent()
        asyncio.run(agent._update_live_tasks(_task("task_started", "b1", task_type="local_bash", is_backgrounded=True)))
        asyncio.run(agent._update_live_tasks(_task("task_notification", "b1", status="completed")))
        assert agent.background_shell_count() == 0
        assert agent.current_background_work() is None

    def test_a_monitor_is_not_a_shell(self):
        agent = _claude_agent()
        asyncio.run(agent._update_live_tasks(_task("task_started", "m1", task_type="local_bash", is_backgrounded=True)))
        asyncio.run(agent._update_live_monitor_tasks(UserMessage(
            content="Monitor started (task m1, timeout 600000ms).",
            tool_use_result={"taskId": "m1", "timeoutMs": 600000},
        )))
        work = agent.current_background_work()
        assert (work["shells"], work["monitors"]) == (0, 1)
        # And a late task_started for an already-known Monitor stays out too.
        asyncio.run(agent._update_live_tasks(_task("task_started", "m1", task_type="local_bash", is_backgrounded=True)))
        assert agent.background_shell_count() == 0

    def test_subagents_and_wakeup_are_reported(self):
        agent = _claude_agent()
        asyncio.run(agent._update_live_tasks(_task("task_started", "a1", task_type="local_agent")))
        agent._pending_wakeup_at = time.time() + 600
        work = agent.current_background_work()
        assert work["subagents"] == 1
        assert work["scheduled_wakeup_at"] is not None
        agent._pending_wakeup_at = time.time() - 1
        assert agent.current_background_work()["scheduled_wakeup_at"] is None

    def test_the_cli_task_list_drops_a_shell_whose_end_went_missing(self):
        agent = _claude_agent()
        asyncio.run(agent._update_live_tasks(_task("task_started", "b1", task_type="local_bash", is_backgrounded=True)))
        asyncio.run(agent._update_live_tasks(_task("task_started", "b2", task_type="local_bash", is_backgrounded=True)))
        # b2 is not listed yet: a shell may start before any list names it.
        asyncio.run(agent._update_live_tasks(_task_list("b1")))
        assert agent.background_shell_count() == 2
        # b1 was listed and is now gone: its terminal event went missing.
        asyncio.run(agent._update_live_tasks(_task_list("b2")))
        assert list(agent._live_shell_tasks) == ["b2"]

    def test_a_pending_wakeup_publishes_again_when_it_comes_due(self, monkeypatch):
        from twicc.providers.claude_code.agent import agent as agent_module

        agent = _claude_agent()
        published = []
        agent._schedule_background_work_refresh = lambda: published.append(agent.current_background_work())
        # Virtual wall clock: the timer below advances it by the delay the
        # agent asked for, so the publication still sees the deadline passed
        # without the test sleeping the real 1.1 s.
        clock = [time.time()]
        monkeypatch.setattr(agent_module, "time", SimpleNamespace(time=lambda: clock[0]))
        delays = []

        async def run():
            loop = asyncio.get_running_loop()
            real_call_later = loop.call_later

            def call_later(delay, callback, *args):
                delays.append(delay)

                def fire():
                    clock[0] += delay
                    callback(*args)

                return real_call_later(0, fire)

            # Due in 0.1 s: the timer fires 1 s past the deadline.
            agent._pending_wakeup_at = clock[0] + 0.1
            loop.call_later = call_later
            try:
                agent._arm_wakeup_refresh()
            finally:
                del loop.call_later
            assert agent._wakeup_refresh_handle is not None
            assert agent.current_background_work() is not None
            await asyncio.sleep(0.05)

        asyncio.run(run())
        assert delays == [pytest.approx(1.1)]
        assert published and published[-1] is None


# ---------------------------------------------------------------------------
# Codex bookkeeping
# ---------------------------------------------------------------------------


class TestCodexTracking:
    def test_started_then_completed_process(self):
        agent = _codex_agent()
        agent._note_command_execution(*_command_event("item/started", "30127"))
        assert agent.background_shell_count() == 1
        agent._note_command_execution(*_command_event("item/completed", "30127"))
        assert agent.background_shell_count() == 0

    def test_items_without_a_process_are_ignored(self):
        agent = _codex_agent()
        agent._note_command_execution(*_command_event("item/started", None))
        assert agent._live_shells == {}

    def test_a_subagent_process_counts_and_is_released_per_thread(self):
        """Its items never reach our stream: the watcher relays its rollout."""
        agent = _codex_agent()
        asyncio.run(agent.notify_shells_started("child", {"7": time.time()}))
        agent._note_command_execution(*_command_event("item/started", "7"))
        # Same process id, other thread: only the named thread's entry goes.
        asyncio.run(agent.notify_shells_exited("child", ["7"]))
        assert list(agent._live_shells) == [("codex-1", "7")]
        asyncio.run(agent.notify_shells_exited("codex-1", ["7"]))
        assert agent.has_live_shells() is False

    def test_another_thread_item_on_our_stream_is_ignored(self):
        agent = _codex_agent()
        agent._note_command_execution(*_command_event("item/started", "7", thread_id="child"))
        assert agent._live_shells == {}

    def test_an_announcement_right_after_the_end_does_not_revive(self):
        agent = _codex_agent()
        asyncio.run(agent.notify_shells_exited("child", ["7"]))
        asyncio.run(agent.notify_shells_started("child", {"7": time.time()}))
        assert agent._live_shells == {}

    def test_the_manager_remembers_ends_even_for_an_agent_tracking_nothing(self):
        """The end lands in an earlier watcher batch than the announcement."""
        from twicc.providers.codex.agent.manager import CodexAgentManager

        agent = _codex_agent()
        manager = CodexAgentManager.__new__(CodexAgentManager)
        manager._agents = {"codex-1": agent}
        asyncio.run(manager.notify_shells_exited("child", ["7"]))
        asyncio.run(manager.notify_shells_started("codex-1", "child", {"7": time.time()}))
        assert agent._live_shells == {}

    def test_goal_and_subagents_are_reported(self):
        agent = _codex_agent()
        agent._live_subagents = {"child": "/root/a"}
        agent._goal_continuation_active = True
        work = agent.current_background_work()
        assert (work["subagents"], work["goal"], work["monitors"]) == (1, True, 0)


class TestCodexShellProbe:
    """The safety net for a process killed without an end event."""

    def _children(self, monkeypatch, children):
        monkeypatch.setattr(
            "twicc.providers.codex.agent.agent.psutil.Process",
            lambda pid: SimpleNamespace(children=lambda recursive: children),
        )

    def test_only_a_fresh_non_helper_child_may_run_a_command(self, monkeypatch):
        from twicc.providers.codex.agent.agent import command_processes_may_run

        since = 1000.0
        mcp = _child(1, since - 60, ["hey", "mcp"])  # started before any command
        host = _child(2, since + 5, ["/x/codex-code-mode-host"])  # helper
        zombie = _child(3, since + 5, ["sleep", "1"], status="zombie")
        self._children(monkeypatch, [mcp, host, zombie])
        assert command_processes_may_run(4242, since) is False
        self._children(monkeypatch, [mcp, host, _child(4, since + 9, ["sleep", "240"])])
        assert command_processes_may_run(4242, since) is True

    def test_a_child_that_cannot_be_inspected_is_a_doubt(self, monkeypatch):
        from twicc.providers.codex.agent.agent import command_processes_may_run

        def denied():
            raise psutil.AccessDenied(9)

        child = SimpleNamespace(pid=9, create_time=denied, cmdline=list, status=lambda: "sleeping")
        self._children(monkeypatch, [child])
        assert command_processes_may_run(4242, 0.0) is True

    def test_the_probe_reaches_back_before_the_first_start(self):
        """psutil creation times are rounded to the boot second."""
        agent = _codex_agent()
        agent.get_pid = lambda: 4242
        agent._track_shell(("codex-1", "1"), 1000.0)
        assert agent.shell_probe() == (4242, 995.0)

    def test_a_relayed_start_is_placed_well_before_its_announcement(self):
        """The subagent's process spawned a yield (and a relay lag) earlier."""
        agent = _codex_agent()
        asyncio.run(agent.notify_shells_started("child", {"7": 1000.0}))
        assert agent._live_shells[("child", "7")].started_at == 940.0
        assert agent._first_shell_started_at == 940.0

    def test_an_unreadable_process_table_proves_nothing(self, monkeypatch):
        from twicc.providers.codex.agent.agent import command_processes_may_run

        def boom(pid):
            raise psutil.NoSuchProcess(pid)

        monkeypatch.setattr("twicc.providers.codex.agent.agent.psutil.Process", boom)
        assert command_processes_may_run(4242, 0.0) is None

    def test_no_command_process_drops_only_the_shells_old_enough(self):
        agent = _codex_agent()
        now = time.time()
        agent._track_shell(("codex-1", "old"), now - 60)
        agent._track_shell(("codex-1", "young"), now - 1)  # its process may not be spawned yet
        assert agent.drop_gone_shells(now) is True
        assert list(agent._live_shells) == [("codex-1", "young")]

    def _idle_agent(self, monkeypatch):
        agent = _codex_agent()
        agent._track_shell(("codex-1", "1"), time.time() - 60)
        agent.get_pid = lambda: 4242
        agent.last_activity = 0.0
        agent._schedule_background_work_refresh = MagicMock()
        monkeypatch.setattr(type(agent), "pending_requests", property(lambda self: ()))
        return agent

    def test_the_idle_check_drops_gone_shells_before_deciding(self, monkeypatch):
        from twicc.providers.codex.agent.manager import CodexAgentManager

        agent = self._idle_agent(monkeypatch)
        monkeypatch.setattr("twicc.providers.codex.agent.manager.command_processes_may_run", lambda pid, since: False)
        manager = CodexAgentManager.__new__(CodexAgentManager)

        result = asyncio.run(manager._check_agent_timeout(agent, time.time()))

        assert agent._live_shells == {}
        agent._schedule_background_work_refresh.assert_called_once()
        # With the stale shell gone, the idle session times out as usual.
        assert result is not None and result[0] == "timeout_user_turn"

    @pytest.mark.parametrize("may_run", [True, None])
    def test_any_doubt_keeps_the_session_alive(self, monkeypatch, may_run):
        from twicc.providers.codex.agent.manager import CodexAgentManager

        agent = self._idle_agent(monkeypatch)
        monkeypatch.setattr(
            "twicc.providers.codex.agent.manager.command_processes_may_run", lambda pid, since: may_run,
        )
        manager = CodexAgentManager.__new__(CodexAgentManager)

        assert asyncio.run(manager._check_agent_timeout(agent, time.time())) is None
        assert agent.has_live_shells()


# ---------------------------------------------------------------------------
# Publication
# ---------------------------------------------------------------------------


class TestPublication:
    def test_changes_are_coalesced_and_published_once(self):
        agent = _codex_agent()
        agent.BACKGROUND_WORK_DEBOUNCE_SECONDS = 0.01
        agent._broadcast_stream_event = AsyncMock()
        agent._background_work_callback = AsyncMock()

        async def run():
            # A one-second command: start and end land before the debounce.
            agent._note_command_execution(*_command_event("item/started", "1"))
            agent._note_command_execution(*_command_event("item/completed", "1"))
            # A long one.
            agent._note_command_execution(*_command_event("item/started", "2"))
            await agent._background_work_refresh_task

        asyncio.run(run())
        agent._broadcast_stream_event.assert_awaited_once()
        message = agent._broadcast_stream_event.await_args.args[0]
        assert message["type"] == "process_background_work"
        assert message["background_work_in_progress"]["shells"] == 1
        agent._background_work_callback.assert_awaited_once()

    def test_an_unchanged_snapshot_publishes_nothing(self):
        agent = _codex_agent()
        agent._broadcast_stream_event = AsyncMock()
        agent._background_work_callback = AsyncMock()
        asyncio.run(agent._publish_background_work())
        agent._broadcast_stream_event.assert_not_awaited()
        agent._background_work_callback.assert_not_awaited()

    def test_a_snapshot_published_by_a_transition_is_not_republished(self):
        agent = _codex_agent()
        agent._live_shells[("codex-1", "1")] = _TrackedShell(0.0, None)
        agent._broadcast_stream_event = AsyncMock()
        agent.note_background_work_published(agent.background_work_snapshot())
        asyncio.run(agent._publish_background_work())
        agent._broadcast_stream_event.assert_not_awaited()

    def test_a_failed_broadcast_is_retried(self):
        agent = _codex_agent()
        agent.BACKGROUND_WORK_DEBOUNCE_SECONDS = 0.01
        agent._live_shells[("codex-1", "1")] = _TrackedShell(0.0, None)
        agent._broadcast_stream_event = AsyncMock(side_effect=[RuntimeError("down"), None])
        agent._background_work_callback = AsyncMock()

        async def run():
            await agent._publish_background_work()
            # The row is still written, and a retry is on its way.
            agent._background_work_callback.assert_awaited_once()
            await agent._background_work_refresh_task

        asyncio.run(run())
        assert agent._broadcast_stream_event.await_count == 2
        assert agent._background_work_broadcast_failures == 0

    def test_a_transition_racing_a_refresh_publishes_the_current_value_again(self):
        """The work changed while the transition awaited its DB write."""
        agent = _codex_agent()
        stale = AgentInfo(
            session_id="codex-1", project_id="p", provider=Provider.CODEX,
            state=AgentState.USER_TURN, previous_state=None,
            started_at=0.0, state_changed_at=0.0, last_activity=0.0,
            background_work_in_progress=build_background_work(shells=1),
        )
        # The shell ended meanwhile: the agent runs nothing any more.
        agent.get_info = lambda: stale
        manager = BaseAgentManager()
        manager._agents[agent.session_id] = agent
        manager._persist_process_run_transition = AsyncMock()
        manager._broadcast_info = AsyncMock()
        agent._schedule_background_work_refresh = MagicMock()
        agent.ephemeral = False

        asyncio.run(BaseAgentManager._on_state_change(manager, agent))

        agent._schedule_background_work_refresh.assert_called_once()


# ---------------------------------------------------------------------------
# Idle auto-stop
# ---------------------------------------------------------------------------


class TestIdleTimeout:
    def _idle_agent(self, shells: int):
        return SimpleNamespace(
            state=AgentState.USER_TURN,
            pending_requests=(),
            last_activity=0.0,
            background_shell_count=lambda: shells,
        )

    def test_an_idle_session_times_out(self):
        manager = BaseAgentManager.__new__(BaseAgentManager)
        result = manager._state_based_timeout(self._idle_agent(0), time.time())
        assert result is not None and result[0] == "timeout_user_turn"

    def test_a_background_shell_keeps_it_alive(self):
        manager = BaseAgentManager.__new__(BaseAgentManager)
        assert manager._state_based_timeout(self._idle_agent(1), time.time()) is None


# ---------------------------------------------------------------------------
# ProcessRun persistence
# ---------------------------------------------------------------------------


async def _direct(factory, **kwargs):
    return await factory()


@pytest.fixture
def unlocked_writes(monkeypatch):
    monkeypatch.setattr("twicc.agent.base_manager.run_under_db_write_lock", _direct)


@pytest.mark.django_db(transaction=True)
class TestProcessRunColumn:
    def _run(self) -> ProcessRun:
        now = timezone.now()
        return ProcessRun.objects.create(
            provider="codex", session_id="codex-1", started_at=now,
            last_state_change_at=now, state=AgentState.USER_TURN.value,
        )

    def test_the_refresh_path_writes_the_current_value(self, unlocked_writes):
        """What the agent runs once the lock is held, not the queued value."""
        run = self._run()
        agent = _codex_agent()
        agent._live_shells[("codex-1", "1")] = _TrackedShell(0.0, None)
        agent.process_run = run
        agent.provider = Provider.CODEX
        manager = BaseAgentManager.__new__(BaseAgentManager)

        asyncio.run(manager._persist_background_work(agent, None))

        run.refresh_from_db()
        assert run.background_work_in_progress == build_background_work(shells=1)
        assert run.state == AgentState.USER_TURN.value

    def test_a_transition_writes_it_and_dead_clears_it(self, unlocked_writes, monkeypatch):
        run = self._run()
        agent = _codex_agent()
        agent.process_run = run
        agent.provider = Provider.CODEX
        agent._pending_requests = {}
        agent.get_pid = lambda: None
        agent._live_shells[("codex-1", "1")] = _TrackedShell(0.0, None)
        manager = BaseAgentManager.__new__(BaseAgentManager)

        asyncio.run(manager._persist_process_run_transition(agent, AgentState.USER_TURN))
        run.refresh_from_db()
        assert run.background_work_in_progress == build_background_work(shells=1)

        helpers = SimpleNamespace(should_keep_dead_process_run=lambda *a, **k: True)
        monkeypatch.setattr("twicc.providers.helpers.get_provider_helpers", lambda provider: helpers)
        asyncio.run(manager._persist_process_run_transition(agent, AgentState.DEAD))
        run.refresh_from_db()
        assert run.background_work_in_progress is None


# ---------------------------------------------------------------------------
# Codex watcher relay
# ---------------------------------------------------------------------------


def _rollout_line(payload: dict, type_: str = "event_msg") -> str:
    return orjson.dumps({"timestamp": "2026-09-25T12:00:00+00:00", "type": type_, "payload": payload}).decode()


def _records(*lines: str, start: int = 1) -> tuple[tuple[int, dict], ...]:
    """The ``(line_num, parsed)`` shell records a live slice hands the relay."""
    return tuple((line_num, orjson.loads(line)) for line_num, line in enumerate(lines, start))


def _ended_line(process_id: str) -> str:
    return _rollout_line({"type": "item_completed", "item": {
        "type": "CommandExecution", "id": "exec-1", "process_id": process_id,
        "status": "completed", "exit_code": 0,
    }})


@pytest.mark.django_db(transaction=True)
def test_the_watcher_relays_processes_ended_after_their_turn():
    from twicc.agent.completion_types import NativeMessageRef
    from twicc.agent.semantic_types import ShellExitEvidence, SourceScope
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

    project = Project.objects.create(id="bg-work-project")
    session = Session.objects.create(id="codex-1", project=project, provider=Provider.CODEX)
    other = _rollout_line({"type": "item_completed", "item": {"type": "Reasoning"}})
    manager = SimpleNamespace(notify_shells_exited=AsyncMock(), notify_shells_started=AsyncMock())

    asyncio.run(CodexSessionsWatcher()._relay_shell_events(manager, session.id, None, _records(other, _ended_line("30127"))))

    manager.notify_shells_exited.assert_awaited_once_with("codex-1", ["30127"], completed_refs=(
        ShellExitEvidence("30127", NativeMessageRef("codex_item", "exec-1"), SourceScope("codex", None, 0)),
    ))
    manager.notify_shells_started.assert_not_awaited()


@pytest.mark.django_db(transaction=True)
def test_the_watcher_relays_a_subagent_s_process_starts_to_its_parent():
    """A subagent's shell items never reach its parent's stream."""
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

    project = Project.objects.create(id="bg-work-project")
    Session.objects.create(id="codex-1", project=project, provider=Provider.CODEX, file_path="a.jsonl")
    child = Session.objects.create(
        id="codex-child", project=project, provider=Provider.CODEX, parent_session_id="codex-1",
        file_path="b.jsonl",
    )
    call = _rollout_line(
        {"type": "function_call", "call_id": "call_ec", "name": "exec_command",
         "arguments": orjson.dumps({"cmd": "npm run dev"}).decode()},
        type_="response_item",
    )
    running = _rollout_line(
        {"type": "function_call_output", "call_id": "call_ec",
         "output": "Process running with session ID 555\nOutput:\n"},
        type_="response_item",
    )
    short_lived = _rollout_line(
        {"type": "function_call_output", "call_id": "call_ec",
         "output": "Process running with session ID 777\nOutput:\n"},
        type_="response_item",
    )
    manager = SimpleNamespace(notify_shells_exited=AsyncMock(), notify_shells_started=AsyncMock())

    asyncio.run(CodexSessionsWatcher()._relay_shell_events(
        manager, child.id, "codex-1", _records(call, running, _ended_line("777"), short_lived)))

    # Starts go out before ends, so the process ended before its
    # announcement nets out on the agent side.
    started_at = datetime.fromisoformat("2026-09-25T12:00:00+00:00").timestamp()
    manager.notify_shells_started.assert_awaited_once_with(
        "codex-1", "codex-child", {"555": started_at, "777": started_at},
    )
    manager.notify_shells_exited.assert_awaited_once_with("codex-child", ["777"])


@pytest.mark.django_db(transaction=True)
def test_the_watcher_ignores_the_parent_history_copied_into_a_forked_subagent():
    """The parent's processes, copied into a fork, never end in the fork's rollout."""
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

    project = Project.objects.create(id="bg-work-project")
    Session.objects.create(id="codex-1", project=project, provider=Provider.CODEX, file_path="a.jsonl")
    child = Session.objects.create(
        id="codex-child", project=project, provider=Provider.CODEX, parent_session_id="codex-1",
        file_path="b.jsonl",
    )

    def line(ordinal: int, payload: dict, type_: str) -> str:
        return orjson.dumps({
            "timestamp": "2026-09-25T12:00:00+00:00", "ordinal": ordinal, "type": type_, "payload": payload,
        }).decode()

    def announcing(ordinal: int, process_id: str) -> str:
        return line(ordinal, {"type": "function_call_output", "call_id": f"call_{process_id}",
                              "output": f"Process running with session ID {process_id}\nOutput:\n"}, "response_item")

    meta = line(0, {"id": "codex-child", "forked_from_id": "codex-1", "subagent_history_start_ordinal": 3},
                "session_meta")
    copied_end = line(2, {"type": "item_completed", "item": {
        "type": "CommandExecution", "id": "exec-1", "process_id": "333", "status": "completed", "exit_code": 0,
    }}, "event_msg")
    # The fork fields are the only line read back: line 1, the child's ``session_meta``.
    SessionItem.objects.create(session=child, line_num=1, content=meta)
    manager = SimpleNamespace(notify_shells_exited=AsyncMock(), notify_shells_started=AsyncMock())

    asyncio.run(CodexSessionsWatcher()._relay_shell_events(
        manager, child.id, "codex-1", _records(announcing(1, "111"), copied_end, announcing(3, "555"), start=2)))

    started_at = datetime.fromisoformat("2026-09-25T12:00:00+00:00").timestamp()
    manager.notify_shells_started.assert_awaited_once_with("codex-1", "codex-child", {"555": started_at})
    manager.notify_shells_exited.assert_not_awaited()


@pytest.mark.parametrize(("record", "subagent", "expected"), [
    ({"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "CommandExecution"}}}, False, True),
    ({"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "Reasoning"}}}, True, False),
    ({"type": "response_item", "payload": {"type": "function_call_output", "output": "x"}}, True, True),
    ({"type": "response_item", "payload": {"type": "custom_tool_call_output", "output": "x"}}, True, True),
    # A start is a subagent signal only: its live parent is the one that cannot see it.
    ({"type": "response_item", "payload": {"type": "function_call_output", "output": "x"}}, False, False),
    ({"type": "response_item", "payload": {"type": "function_call", "name": "exec_command"}}, True, False),
    ({"type": "event_msg", "payload": {"type": "agent_message", "message": "CommandExecution session_id"}}, True, False),
])
def test_a_codex_shell_signal_record_is_a_type_check(record, subagent, expected):
    from twicc.providers.codex.compute import CodexSessionCompute
    assert CodexSessionCompute().is_shell_signal_record(record, subagent=subagent) is expected


@pytest.mark.django_db
def test_a_live_slice_hands_the_relay_its_own_shell_records(tmp_path):
    from twicc.providers.codex.compute import CodexSessionCompute
    from twicc.providers.live_sync import LiveSyncLimits

    project = Project.objects.create(id="bg-work-project")
    session = Session.objects.create(id="codex-1", project=project, provider=Provider.CODEX, file_path="r.jsonl")
    path = tmp_path / "r.jsonl"
    ended = _ended_line("30127")
    output = _rollout_line({"type": "function_call_output", "call_id": "c", "output": "Process running with session ID 5"},
                           type_="response_item")
    path.write_text("\n".join([_rollout_line({"type": "agent_message", "message": "hi"}), ended, output]) + "\n")
    result = CodexSessionCompute().sync_session_slice(session.id, path, limits=LiveSyncLimits(500))
    # A root session: only the end; the output would be a start, read for a subagent only.
    assert result.updates.shell_records == ((2, orjson.loads(ended)),)


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("compute_executor_started")
def test_the_watcher_hands_the_slice_s_shell_records_to_the_relay_hook(provider_home, monkeypatch):
    from watchfiles import Change

    from twicc.providers import sessions_watcher
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

    session_id = "00000000-0000-4000-8000-000000000042"
    path = provider_home.codex / "sessions" / "2026" / "09" / "07" / f"rollout-{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = orjson.dumps({"type": "session_meta", "payload": {"id": session_id, "cwd": "/tmp/bg", "source": "cli"}})
    user = orjson.dumps({"type": "response_item", "timestamp": "2026-09-07T00:00:00Z", "payload": {
        "type": "message", "role": "user", "content": [{"type": "input_text", "text": "Work"}]}})
    ended = _ended_line("30127")
    path.write_bytes(b"\n".join([meta, user, ended.encode()]) + b"\n")
    Project.objects.create(id="bg-project", directory="/tmp/bg")
    watcher = CodexSessionsWatcher()
    parsed = asyncio.run(watcher.parse_session_file(path))
    parsed.project_id = "bg-project"
    monkeypatch.setattr(sessions_watcher, "broadcast_message", AsyncMock())
    seen = []

    async def hook(session, new_line_nums, shell_records=()):
        seen.append((list(new_line_nums), shell_records))

    monkeypatch.setattr(watcher, "_after_any_new_lines_synced", hook)
    asyncio.run(watcher.sync_and_broadcast(path, parsed, Change.added, None))
    assert seen == [([1, 2, 3], ((3, orjson.loads(ended)),))]


@pytest.mark.django_db(transaction=True)
def test_the_relay_skips_another_thread_s_records_and_reads_no_start_without_a_live_parent(monkeypatch):
    from twicc.providers.codex import sessions_watcher as codex_watcher

    project = Project.objects.create(id="bg-work-project")
    Session.objects.create(id="codex-1", project=project, provider=Provider.CODEX, file_path="a.jsonl")
    child = Session.objects.create(id="codex-child", project=project, provider=Provider.CODEX,
                                   parent_session_id="codex-1", file_path="b.jsonl")
    foreign = _rollout_line({"type": "item_completed", "thread_id": "someone-else", "item": {
        "type": "CommandExecution", "id": "exec-9", "process_id": "999", "status": "completed"}})
    running = _rollout_line({"type": "function_call_output", "call_id": "c",
                             "output": "Process running with session ID 555\nOutput:\n"}, type_="response_item")
    read = []
    original = codex_watcher.announced_running_process_id
    monkeypatch.setattr(codex_watcher, "announced_running_process_id", lambda parsed: read.append(parsed) or original(parsed))
    manager = SimpleNamespace(notify_shells_exited=AsyncMock(), notify_shells_started=AsyncMock())
    asyncio.run(codex_watcher.CodexSessionsWatcher()._relay_shell_events(
        manager, child.id, None, _records(foreign, running)))
    manager.notify_shells_exited.assert_not_awaited()
    manager.notify_shells_started.assert_not_awaited()
    assert read == []


def test_a_batch_without_shell_records_relays_nothing(monkeypatch):
    from twicc.providers.codex import sessions_watcher as codex_watcher

    def refuse():
        raise AssertionError("the manager was consulted")

    monkeypatch.setattr("twicc.providers.codex.agent.manager.get_codex_agent_manager", refuse)
    asyncio.run(codex_watcher.CodexSessionsWatcher()._after_any_new_lines_synced(
        SimpleNamespace(id="codex-1", parent_session_id=None), [1, 2, 3], ()))


@pytest.mark.django_db(transaction=True)
def test_the_relay_runs_off_the_shared_thread(monkeypatch):
    from twicc.providers.codex import sessions_watcher as codex_watcher

    project = Project.objects.create(id="bg-work-project")
    Session.objects.create(id="codex-1", project=project, provider=Provider.CODEX)
    calls = []
    original = codex_watcher.database_sync_to_async

    def recording(function, **kwargs):
        calls.append(kwargs)
        return original(function, **kwargs)

    monkeypatch.setattr(codex_watcher, "database_sync_to_async", recording)
    manager = SimpleNamespace(notify_shells_exited=AsyncMock(), notify_shells_started=AsyncMock())
    asyncio.run(codex_watcher.CodexSessionsWatcher()._relay_shell_events(
        manager, "codex-1", None, _records(_ended_line("1"))))
    assert calls == [{"thread_sensitive": False}]
    manager.notify_shells_exited.assert_awaited_once()


# ---------------------------------------------------------------------------
# Claude Code: a restart that would kill background shells waits for them
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
class TestDeferredSettings:
    def _setup(self, shells: int):
        from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
        from twicc.providers.helpers import AgentSettings, get_provider_helpers

        project = Project.objects.create(id="bg-settings-project")
        session = Session.objects.create(
            id="claude-1", project=project, provider=Provider.CLAUDE_CODE, file_path="c.jsonl",
        )
        helpers = get_provider_helpers(Provider.CLAUDE_CODE)
        current = helpers.enforce_agent_settings_consistency(
            helpers.resolve_agent_settings(AgentSettings.from_session(session)),
        )
        # A startup setting now differs in the DB from what the agent runs with.
        Session.objects.filter(id=session.id).update(effort="max" if current.effort != "max" else "low")

        agent = _claude_agent()
        agent.state = AgentState.USER_TURN
        agent.agent_settings = current
        agent.process_run = None
        agent.project_id = project.id
        agent.interrupt_or_kill = AsyncMock()
        for index in range(shells):
            agent._live_shell_tasks[f"b{index}"] = _shell()
        manager = ClaudeCodeAgentManager.__new__(ClaudeCodeAgentManager)
        manager._pending_after_restart = {}
        manager._deferred_settings_tasks = {}
        manager._agents = {agent.session_id: agent}
        manager._lock = asyncio.Lock()
        manager.DEFERRED_SETTINGS_GRACE_SECONDS = 0
        return manager, agent

    def test_the_restart_waits_while_a_shell_runs(self):
        manager, agent = self._setup(shells=1)
        asyncio.run(manager._apply_pending_settings(agent))
        agent.interrupt_or_kill.assert_not_awaited()

    def test_without_shells_the_restart_happens(self):
        manager, agent = self._setup(shells=0)
        asyncio.run(manager._apply_pending_settings(agent))
        agent.interrupt_or_kill.assert_awaited_once_with(reason="apply-settings")

    def test_what_needs_no_restart_still_applies_while_shells_run(self):
        manager, agent = self._setup(shells=1)
        agent.apply_live_settings = AsyncMock()
        # An idle setting (the model) changes too, next to the startup one.
        Session.objects.filter(id="claude-1").update(
            selected_model="sonnet" if agent.agent_settings.selected_model != "sonnet" else "opus",
        )
        asyncio.run(manager._apply_pending_settings(agent))
        agent.interrupt_or_kill.assert_not_awaited()
        agent.apply_live_settings.assert_awaited_once()

    def test_the_last_shell_ending_applies_what_waited(self):
        manager, agent = self._setup(shells=1)
        manager._apply_pending_settings = AsyncMock()

        async def run():
            await manager._after_background_work_change(agent)  # a shell still runs
            assert manager._deferred_settings_tasks == {}
            agent._live_shell_tasks.clear()
            await manager._after_background_work_change(agent)
            await manager._deferred_settings_tasks["claude-1"]

        asyncio.run(run())
        manager._apply_pending_settings.assert_awaited_once_with(agent)
        assert manager._deferred_settings_tasks == {}

    def test_a_new_agent_on_the_session_gets_its_own_check(self):
        manager, agent = self._setup(shells=0)
        manager.DEFERRED_SETTINGS_GRACE_SECONDS = 60
        manager._apply_pending_settings = AsyncMock()
        successor = _claude_agent()
        successor.state = AgentState.USER_TURN

        async def run():
            await manager._after_background_work_change(agent)
            first = manager._deferred_settings_tasks["claude-1"]
            await manager._after_background_work_change(agent)  # same agent: deduped
            assert manager._deferred_settings_tasks["claude-1"] is first
            manager._agents["claude-1"] = successor
            manager.DEFERRED_SETTINGS_GRACE_SECONDS = 0
            await manager._after_background_work_change(successor)
            second = manager._deferred_settings_tasks["claude-1"]
            assert second is not first
            await asyncio.gather(first, second, return_exceptions=True)
            assert first.cancelled()

        asyncio.run(run())
        manager._apply_pending_settings.assert_awaited_once_with(successor)
        assert manager._deferred_settings_tasks == {}

    @pytest.mark.parametrize("change", ["turn_started", "agent_replaced", "shell_started"])
    def test_the_deferred_apply_rechecks_under_the_lock(self, change):
        """A turn the shell's end woke up, a new agent, a new shell: all win."""
        manager, agent = self._setup(shells=0)
        manager._apply_pending_settings = AsyncMock()

        async def run():
            await manager._after_background_work_change(agent)
            if change == "turn_started":
                agent.state = AgentState.ASSISTANT_TURN
            elif change == "agent_replaced":
                manager._agents["claude-1"] = _claude_agent()
            else:
                agent._live_shell_tasks["b9"] = _shell()
            await manager._deferred_settings_tasks["claude-1"]

        asyncio.run(run())
        manager._apply_pending_settings.assert_not_awaited()

    def test_a_send_with_a_startup_change_does_not_kill_the_shells(self, monkeypatch):
        from twicc.providers.helpers import AgentSettings

        manager, agent = self._setup(shells=1)
        agent.apply_live_settings = AsyncMock()
        agent.send = AsyncMock(return_value=True)
        monkeypatch.setattr(manager, "_check_ephemeral_readonly", lambda session_id: None)
        requested = AgentSettings.from_session(Session.objects.get(id="claude-1"))

        delivered = asyncio.run(manager.send_to_session(
            "claude-1", "bg-settings-project", "/tmp", "hello", requested, cancel_cron_restart=False,
        ))

        assert delivered is True
        agent.interrupt_or_kill.assert_not_awaited()
        agent.apply_live_settings.assert_awaited_once()
        agent.send.assert_awaited_once()


@pytest.mark.parametrize(("shells", "title"), [
    (0, "Codex finished working"),
    (1, "Codex finished its turn — 1 background shell still running"),
    (2, "Codex finished its turn — 2 background shells still running"),
])
def test_the_external_notification_says_when_a_shell_still_runs(shells, title):
    from unittest.mock import patch

    from twicc import external_notifications

    settings = {"externalNotificationTargets": [{
        "url": "json://example.test", "enabled": True, "tested": True, "awayOnly": False,
        "notifyUserTurn": True, "notifyPendingRequest": True,
    }]}
    info = AgentInfo(
        session_id="bg-notify", project_id="p", provider=Provider.CODEX,
        state=AgentState.USER_TURN, previous_state=AgentState.ASSISTANT_TURN,
        started_at=1.0, state_changed_at=2.0, last_activity=2.0,
        background_work_in_progress=build_background_work(shells=shells),
    )
    spawned = []
    external_notifications._last_seen.clear()
    with patch.object(external_notifications, "read_synced_settings", return_value=settings), \
            patch.object(external_notifications, "get_provider_helpers", return_value=SimpleNamespace(LABEL="Codex")), \
            patch.object(external_notifications, "_send", new=lambda urls, title, body: (urls, title, body)), \
            patch.object(external_notifications, "_spawn", spawned.append):
        external_notifications.notify_agent_event(info, "Session", "Project", None, False)
    external_notifications._last_seen.clear()

    assert [sent[1] for sent in spawned] == [title]



@pytest.mark.django_db
class TestCronSerialization:
    def _cron(self, **kwargs):
        from datetime import UTC, datetime, timedelta

        from twicc.core.models import SessionCron

        created = datetime.now(UTC) - timedelta(hours=3)
        defaults = {
            "provider": Provider.CLAUDE_CODE, "cron_id": "c1", "session_id": "s", "cron_expr": "*/5 * * * *",
            "recurring": True, "prompt": "p", "created_at": created, "next_fire": created + timedelta(minutes=5),
        }
        defaults.update(kwargs)
        return SessionCron(**defaults)

    def test_a_recurring_cron_reports_its_upcoming_run(self):
        now = time.time()
        next_fire = self._cron().serialize()["next_fire"]
        assert now < next_fire <= now + 5 * 60 + 1

    def test_a_one_shot_cron_keeps_its_stored_run(self):
        cron = self._cron(recurring=False)
        assert cron.serialize()["next_fire"] == cron.next_fire.timestamp()

    def test_an_unparsable_expression_keeps_the_stored_first_run(self):
        cron = self._cron(cron_expr="not a cron")
        assert cron.serialize()["next_fire"] == cron.next_fire.timestamp()


@pytest.mark.parametrize(("pending_after", "state_after", "dismissed"), [
    (0, AgentState.ASSISTANT_TURN, True),   # auto-denied: the agent works on
    (0, AgentState.USER_TURN, True),        # answered, then the turn ended
    (1, AgentState.DEAD, True),             # the agent died while it waited
    (1, AgentState.ASSISTANT_TURN, False),  # one of two requests is still open
])
def test_a_resolved_pending_request_clears_only_its_phone_notification(pending_after, state_after, dismissed):
    from unittest.mock import patch

    from twicc import external_notifications
    from twicc.agent.states import PendingRequest

    def request(index):
        return PendingRequest(request_id=f"r{index}", request_type="tool_approval", tool_name="Bash",
                              tool_input={}, created_at=1.0)

    def snapshot(state, pending):
        return AgentInfo(
            session_id="pending-notify", project_id="p", provider=Provider.CODEX,
            state=state, previous_state=None, started_at=1.0, state_changed_at=2.0, last_activity=2.0,
            pending_requests=tuple(request(index) for index in range(pending)),
        )

    calls = []
    external_notifications._last_seen.clear()
    with patch.object(external_notifications, "read_synced_settings", return_value={}), \
            patch.object(external_notifications.android_push, "dispatch"), \
            patch.object(external_notifications.android_push, "dismiss_sessions",
                         new=lambda ids, **kwargs: calls.append((ids, kwargs))):
        external_notifications.notify_agent_event(snapshot(AgentState.ASSISTANT_TURN, 2), "S", "P", None, False)
        external_notifications.notify_agent_event(snapshot(state_after, pending_after), "S", "P", None, False)
    external_notifications._last_seen.clear()

    assert calls == ([(["pending-notify"], {"kinds": ("pending_request",)})] if dismissed else [])
