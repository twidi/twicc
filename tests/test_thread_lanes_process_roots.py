"""Thread lanes of the process roots: orchestrator tasks and the writer path.

Design: docs/plans/2026-11-27-shared-thread-lanes-design.md, section 4.2 (rows
"Provider orchestrator tasks", "DB writer task", "Provider hot toggles",
"Session-change consumer"). Every test uses the ``lane_db`` fixture
(tests/thread_lanes_helpers.py): lanes on, lane threads on a WAL file, and a
leak check at teardown (no open lane, no orphan).

Each root is started from inside a foreign lane: a root that inherited its
caller's lane would run its sync calls on ``twicc-lane-foreign``. Its body is
replaced by a probe that records the thread of a ``sync_to_async`` call.
"""

import asyncio
import logging
import threading
from collections.abc import Awaitable, Callable
from types import SimpleNamespace

import pytest
from asgiref.sync import SyncToAsync, sync_to_async

from twicc.core.enums import Provider
from twicc.logging_context import ProviderFilter, current_provider
from twicc.thread_lanes import THREAD_NAME_PREFIX, close_thread_lane, open_thread_lane, run_in_thread_lane

pytestmark = pytest.mark.asyncio

WAIT = 5


def _observe() -> tuple[str, str | None]:
    """Run on the sync thread: its name and the provider tag a log record gets there."""
    record = logging.LogRecord("probe", logging.INFO, __file__, 0, "probe", None, None)
    ProviderFilter().filter(record)
    return threading.current_thread().name, record.provider


class Recorder:
    """Collects what each probe saw: the sync thread, the provider tag and the probe's task."""

    def __init__(self, expected: int) -> None:
        self.seen: list[tuple[str, str]] = []
        self.tasks: list[asyncio.Task] = []
        self.expected = expected
        self.complete = asyncio.Event()

    async def probe(self, *_args, **_kwargs) -> None:
        self.tasks.append(asyncio.current_task())
        self.seen.append(await sync_to_async(_observe)())
        if len(self.seen) >= self.expected:
            self.complete.set()


async def orchestrator_task_probe(recorder: Recorder) -> None:
    """A module-level coroutine: ``_create_task`` names its lane after this qualified name."""
    await recorder.probe()


def _registry():
    from twicc.orchestrator import OrchestratorRegistry

    return OrchestratorRegistry()


# Each case starts its root (inside the foreign lane) and returns its cleanup, or None.
Case = Callable[[Recorder, pytest.MonkeyPatch, object], Awaitable[Callable[[], Awaitable[None]] | None]]


async def _orchestrator_task(recorder, monkeypatch, tmp_path):
    _registry().get(Provider.CODEX)._create_task(orchestrator_task_probe(recorder))


async def _codex_runtime_predownload(recorder, monkeypatch, tmp_path):
    from twicc import orchestrator

    monkeypatch.setattr(orchestrator.OrchestratorRegistry, "_predownload_codex_runtime", recorder.probe)
    monkeypatch.setattr(orchestrator, "get_enabled_providers", list)
    await _registry().start_all(asyncio.Event(), asyncio.Event())


async def _provider_start(recorder, monkeypatch, tmp_path):
    from twicc.orchestrator import OrchestratorRegistry

    monkeypatch.setattr(OrchestratorRegistry, "finish_start", recorder.probe)
    _registry().schedule_finish_start(Provider.CLAUDE_CODE, trigger_search_reindex=False)


async def _provider_kick(recorder, monkeypatch, tmp_path):
    from twicc.orchestrator import OrchestratorRegistry

    monkeypatch.setattr(OrchestratorRegistry, "finish_start", recorder.probe)
    monkeypatch.setattr(OrchestratorRegistry, "_kick_search_after_compute", recorder.probe)
    _registry().schedule_finish_start(Provider.CLAUDE_CODE)


async def _provider_stop(recorder, monkeypatch, tmp_path):
    from twicc.orchestrator import OrchestratorRegistry

    monkeypatch.setattr(OrchestratorRegistry, "finish_shutdown", recorder.probe)
    _registry().schedule_finish_shutdown(Provider.CODEX)


async def _db_writer(recorder, monkeypatch, tmp_path):
    from twicc.providers import db_writer

    monkeypatch.setattr(db_writer, "_db_writer_loop", recorder.probe)
    db_writer.start_db_writer()
    return db_writer.stop_db_writer


async def _statistics(recorder, monkeypatch, tmp_path):
    from twicc.providers.statistics_runtime import StatisticsConsumer

    monkeypatch.setattr(StatisticsConsumer, "_run", recorder.probe)
    consumer = StatisticsConsumer()
    consumer.start()
    return consumer.close


def _session_change_consumer(watcher_path: str) -> Case:
    async def case(recorder, monkeypatch, tmp_path):
        from importlib import import_module

        module_name, class_name = watcher_path.rsplit(".", 1)
        watcher_class = getattr(import_module(module_name), class_name)
        monkeypatch.setattr(watcher_class, "_consume_changes", recorder.probe)
        watcher_class()._ensure_consumer()

    return case


async def _mcp_events_writer(recorder, monkeypatch, tmp_path):
    from twicc.mcp.events.runtime import EventsRuntime

    monkeypatch.setattr(EventsRuntime, "run_writer", recorder.probe)
    EventsRuntime(data_dir=str(tmp_path))._ensure_writer()


async def _mcp_events_delivery(recorder, monkeypatch, tmp_path):
    from twicc.mcp.events.runtime import EventsRuntime

    runtime = EventsRuntime(data_dir=str(tmp_path))
    monkeypatch.setattr(runtime.delivery, "deliver", recorder.probe)
    runtime._start_delivery(SimpleNamespace(state_writes=()))


# (id, case, the lanes the probes run on in order, the provider tag they keep or None)
ROOTS = [
    ("orchestrator-task", _orchestrator_task, ["orchestrator_task_probe"], "codex"),
    ("codex-runtime-predownload", _codex_runtime_predownload, ["codex-runtime-predownload"], None),
    ("provider-start", _provider_start, ["provider-start:claude_code"], "claude_code"),
    ("provider-kick", _provider_kick, ["provider-start:claude_code", "provider-kick:claude_code"], "claude_code"),
    ("provider-stop", _provider_stop, ["provider-stop:codex"], "codex"),
    ("db-writer", _db_writer, ["db-writer"], None),
    ("statistics", _statistics, ["statistics"], None),
    (
        "session-change-consumer-claude",
        _session_change_consumer("twicc.providers.claude_code.sessions_watcher.ClaudeCodeSessionsWatcher"),
        ["session-change-consumer:claude_code"],
        None,
    ),
    (
        "session-change-consumer-codex",
        _session_change_consumer("twicc.providers.codex.sessions_watcher.CodexSessionsWatcher"),
        ["session-change-consumer:codex"],
        None,
    ),
    ("mcp-events-writer", _mcp_events_writer, ["mcp-events-writer"], None),
    ("mcp-events-delivery", _mcp_events_delivery, ["mcp-events-delivery"], None),
]


@pytest.mark.parametrize(("case", "lanes", "provider"), [row[1:] for row in ROOTS], ids=[row[0] for row in ROOTS])
async def test_root_runs_on_its_named_lane(lane_db, monkeypatch, tmp_path, case, lanes, provider):
    recorder = Recorder(expected=len(lanes))
    foreign = open_thread_lane("foreign")

    async def from_the_foreign_lane():
        # A call on the foreign lane: a root that inherits it would run there.
        await sync_to_async(_observe)()
        cleanup = await case(recorder, monkeypatch, tmp_path)
        try:
            await asyncio.wait_for(recorder.complete.wait(), WAIT)
            await asyncio.wait_for(asyncio.gather(*recorder.tasks), WAIT)
        finally:
            if cleanup is not None:
                await cleanup()

    try:
        await run_in_thread_lane(foreign, from_the_foreign_lane())
    finally:
        close_thread_lane(foreign)

    assert len(recorder.seen) == len(lanes)
    for (thread_name, tag), lane in zip(recorder.seen, lanes):
        assert thread_name.startswith(f"{THREAD_NAME_PREFIX}{lane}_"), (thread_name, lane)
        if provider is not None:
            assert tag == provider


async def test_orchestrator_task_keeps_the_provider_tag(lane_db):
    recorder = Recorder(expected=1)
    orchestrator = _registry().get(Provider.CLAUDE_CODE)
    foreign = open_thread_lane("foreign")

    async def from_the_foreign_lane():
        task = orchestrator._create_task(orchestrator_task_probe(recorder), name="probe-task")
        # The caller is not retagged; the task carries the tag and its own lane.
        assert current_provider.get() is None
        assert task.get_name() == "probe-task"
        assert task.get_context().get(current_provider) == "claude_code"
        lane = task.get_context().get(SyncToAsync.thread_sensitive_context)
        assert lane is not foreign and lane.name == "orchestrator_task_probe"
        await asyncio.wait_for(task, WAIT)
        assert lane.closed

    try:
        await run_in_thread_lane(foreign, from_the_foreign_lane())
    finally:
        close_thread_lane(foreign)

    [(thread_name, tag)] = recorder.seen
    assert thread_name.startswith(f"{THREAD_NAME_PREFIX}orchestrator_task_probe_")
    assert tag == "claude_code"
