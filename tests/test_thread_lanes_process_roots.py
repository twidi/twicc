"""Thread lanes of the process roots: orchestrator tasks, the writer path and the background roots.

Design: docs/plans/2026-11-27-shared-thread-lanes-design.md, section 4.2 (rows
"Provider orchestrator tasks", "DB writer task", "Provider hot toggles",
"Session-change consumer", "Startup tasks in cli/run.py", "Native TTS sessions",
"Share exports coordinator", "Search indexing sweep", "Claude title publication
workers", "Uploads"). Every test uses the ``lane_db`` fixture
(tests/thread_lanes_helpers.py): lanes on, lane threads on a WAL file, and a
leak check at teardown (no open lane, no orphan).

Each root is started from inside a foreign lane: a root that inherited its
caller's lane would run its sync calls on ``twicc-lane-foreign``. Its body is
replaced by a probe that records the thread of a ``sync_to_async`` call.
"""

import ast
import asyncio
import contextvars
import logging
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import pytest
from asgiref.sync import SyncToAsync, sync_to_async

from twicc import thread_lanes
from twicc.core.enums import Provider
from twicc.logging_context import ProviderFilter, current_provider
from twicc.thread_lanes import (
    THREAD_NAME_PREFIX,
    close_thread_lane,
    open_thread_lane,
    run_in_thread_lane,
    thread_lane_report,
)

pytestmark = pytest.mark.asyncio

WAIT = 5


class Observed(NamedTuple):
    thread_name: str
    thread_ident: int
    provider: str | None


def _observe() -> Observed:
    """Run on the sync thread: its name and ident, and the provider tag a log record gets there."""
    record = logging.LogRecord("probe", logging.INFO, __file__, 0, "probe", None, None)
    ProviderFilter().filter(record)
    thread = threading.current_thread()
    return Observed(thread.name, thread.ident, record.provider)


class Recorder:
    """Collects what each probe saw: the sync thread, the provider tag and the probe's task."""

    def __init__(self, expected: int) -> None:
        self.seen: list[Observed] = []
        self.tasks: list[asyncio.Task] = []
        self.expected = expected
        self.complete = asyncio.Event()

    async def probe(self, *_args, **_kwargs) -> None:
        self.tasks.append(asyncio.current_task())
        self.seen.append(await sync_to_async(_observe)())
        if len(self.seen) >= self.expected:
            self.complete.set()


async def orchestrator_task_probe(recorder: Recorder) -> None:
    """A module-level coroutine: ``_create_task`` names its lane ``<provider>:<this qualified name>``."""
    await recorder.probe()


async def _until(predicate: Callable[[], bool]) -> None:
    while not predicate():
        await asyncio.sleep(0.01)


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


def _watcher_class(watcher_path: str):
    from importlib import import_module

    module_name, class_name = watcher_path.rsplit(".", 1)
    return getattr(import_module(module_name), class_name)


async def _shut_down_watcher(watcher) -> None:
    watcher.stop_watcher()
    await watcher._drain_changes()


def _session_change_consumer(watcher_path: str) -> Case:
    async def case(recorder, monkeypatch, tmp_path):
        watcher_class = _watcher_class(watcher_path)
        monkeypatch.setattr(watcher_class, "_consume_changes", recorder.probe)
        watcher = watcher_class()
        watcher.prepare_start()
        watcher._ensure_consumer()
        return lambda: _shut_down_watcher(watcher)

    return case


async def _mcp_events_writer(recorder, monkeypatch, tmp_path):
    from twicc.mcp.events.runtime import EventsRuntime

    monkeypatch.setattr(EventsRuntime, "run_writer", recorder.probe)
    EventsRuntime(data_dir=str(tmp_path))._ensure_writer()


def _post_from_a_plain_thread(runtime, emission) -> None:
    """Post as the events worker does: from a plain thread, whose context is empty."""
    poster = threading.Thread(target=runtime.post_emission, args=(emission,))
    poster.start()
    poster.join(WAIT)


async def _started_runtime(recorder, monkeypatch, tmp_path):
    from twicc.mcp.events.runtime import EventsRuntime

    # No events worker thread: the test posts the emissions itself.
    monkeypatch.setattr(EventsRuntime, "_start_worker", lambda self: None)
    runtime = EventsRuntime(data_dir=str(tmp_path))
    monkeypatch.setattr(runtime.delivery, "deliver", recorder.probe)
    await runtime.start()
    return runtime


async def _mcp_events_delivery(recorder, monkeypatch, tmp_path):
    runtime = await _started_runtime(recorder, monkeypatch, tmp_path)
    _post_from_a_plain_thread(runtime, SimpleNamespace(state_writes=()))
    return runtime.close


async def _search_indexing(recorder, monkeypatch, tmp_path):
    from twicc import search_indexing_task

    monkeypatch.setattr(search_indexing_task, "_shutting_down", False)
    monkeypatch.setattr(search_indexing_task, "_indexing_run_lock", None)
    monkeypatch.setattr(search_indexing_task, "_indexing_tasks", [])
    monkeypatch.setattr(search_indexing_task, "start_search_index_task", recorder.probe)
    await search_indexing_task.kick_off_search_indexing()


async def _search_reindex(recorder, monkeypatch, tmp_path):
    from twicc import search_indexing_task

    monkeypatch.setattr(search_indexing_task, "_shutting_down", False)
    monkeypatch.setattr(search_indexing_task, "_indexing_run_lock", None)
    monkeypatch.setattr(search_indexing_task, "_indexing_tasks", [])
    monkeypatch.setattr(search_indexing_task, "_pending_reindex_ids", set())
    monkeypatch.setattr(search_indexing_task, "_session_reindex_task", None)
    monkeypatch.setattr(search_indexing_task, "_reindex_lane", None)
    monkeypatch.setattr(search_indexing_task.search, "is_initialized", lambda: True)
    monkeypatch.setattr(search_indexing_task, "_index_session", recorder.probe)
    search_indexing_task.request_session_reindex("session-to-reindex")


async def _message_summary(recorder, monkeypatch, tmp_path):
    from twicc.summaries import service

    source = SimpleNamespace(eligible=True, unavailable_reason=None, source_key=None, purpose="test")
    monkeypatch.setattr(service, "_prepare", lambda *_args, **_kwargs: (source, "model", "policy", {}, None))
    monkeypatch.setattr(service._SummaryRun, "generate", recorder.probe)
    handle = await service.acquire_summary({})
    return lambda: service.release_summary(handle.id)


async def _trust_projection(recorder, monkeypatch, tmp_path):
    from twicc.core.services import trust

    trust._schedule_projection(recorder.probe(), "probe")


async def _inline_export_coordinator(recorder, monkeypatch, tmp_path):
    from twicc.inline_artifacts import share_exports

    async def nothing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(share_exports, "reconcile_inline_exports", nothing)
    monkeypatch.setattr(share_exports.InlineExportCoordinator, "_load_live_shares", nothing)
    monkeypatch.setattr(share_exports.InlineExportCoordinator, "_run", recorder.probe)
    await share_exports.InlineExportCoordinator().start()


async def _shared_file_watch(recorder, monkeypatch, tmp_path):
    from twicc import shared_file_watch

    generators = []

    def fake_awatch(*_roots, **_kwargs):
        async def changes():
            yield set()

        generator = changes()
        generators.append(generator)
        return generator

    monkeypatch.setattr(shared_file_watch, "awatch", fake_awatch)
    monkeypatch.setattr(shared_file_watch.SharedWatch, "_run", recorder.probe)
    await shared_file_watch.SharedWatch([tmp_path]).start()

    async def cleanup():
        for generator in generators:
            await generator.aclose()

    return cleanup


SESSION_ID = "abcdef12-3456-7890-abcd-ef1234567890"


def _title_publication_worker(monkeypatch):
    from twicc.providers.claude_code.title_publication import TitlePublicationWorker

    decision = SimpleNamespace(session_id=SESSION_ID)
    coordinator = SimpleNamespace(current_decision=lambda _sid: decision)
    hooks = SimpleNamespace(resolve_process=lambda _sid: None)
    return TitlePublicationWorker(coordinator, hooks), decision


async def _claude_title_publication(recorder, monkeypatch, tmp_path):
    from twicc.providers.claude_code.title_publication import TitlePublicationWorker

    monkeypatch.setattr(TitlePublicationWorker, "_run", recorder.probe)
    worker, decision = _title_publication_worker(monkeypatch)
    worker.request_publication(decision)


async def _question_live_set(recorder, monkeypatch, tmp_path):
    from twicc.core.services import question_live_set

    monkeypatch.setattr(question_live_set, "removal_task", recorder.probe)
    question_live_set.schedule_removal("session", "request")


async def _tts_native_expire(recorder, monkeypatch, tmp_path):
    from twicc.tts import native_sessions

    monkeypatch.setattr(native_sessions, "DISCONNECT_TTL", 0)
    registry = native_sessions.NativeSessionRegistry()
    session = registry.open("client", ("binding",))
    registry.expire = recorder.probe
    # The expiry timer is armed inside the foreign lane: its task must not run there.
    session.disconnect()
    return session.close


async def _uploads(recorder, monkeypatch, tmp_path):
    from twicc.uploads.locks import run_guarded

    await run_guarded(recorder.probe(), label="probe")


# (id, case, the lanes the probes run on in order, the provider tag they keep or None)
ROOTS = [
    ("orchestrator-task", _orchestrator_task, ["codex:orchestrator_task_probe"], "codex"),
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
    ("search-indexing", _search_indexing, ["search-indexing"], None),
    ("search-reindex", _search_reindex, ["search-reindex"], None),
    ("message-summary", _message_summary, ["message-summary"], None),
    ("trust-projection", _trust_projection, ["trust-projection"], None),
    ("inline-export-coordinator", _inline_export_coordinator, ["inline-export-coordinator"], None),
    ("shared-file-watch", _shared_file_watch, ["shared-file-watch"], None),
    ("claude-title-publication", _claude_title_publication, [f"claude-title-publication:{SESSION_ID[:8]}"], None),
    ("question-live-set", _question_live_set, ["question-live-set"], None),
    ("tts-native-expire", _tts_native_expire, ["tts-native-expire"], None),
    ("uploads", _uploads, ["uploads"], None),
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
    for observed, lane in zip(recorder.seen, lanes):
        assert observed.thread_name.startswith(f"{THREAD_NAME_PREFIX}{lane}_"), (observed, lane)
        if provider is not None:
            assert observed.provider == provider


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
        assert lane is not foreign and lane.name == "claude_code:orchestrator_task_probe"
        await asyncio.wait_for(task, WAIT)
        assert lane.closed

    try:
        await run_in_thread_lane(foreign, from_the_foreign_lane())
    finally:
        close_thread_lane(foreign)

    [observed] = recorder.seen
    assert observed.thread_name.startswith(f"{THREAD_NAME_PREFIX}claude_code:orchestrator_task_probe_")
    assert observed.provider == "claude_code"


@pytest.mark.parametrize("watcher_path", [
    "twicc.providers.claude_code.sessions_watcher.ClaudeCodeSessionsWatcher",
    "twicc.providers.codex.sessions_watcher.CodexSessionsWatcher",
])
async def test_consumer_bursts_share_one_lane_per_watcher_lifecycle(lane_db, tmp_path, watcher_path):
    from twicc.providers.sessions_watcher import SessionChangeResult

    watcher = _watcher_class(watcher_path)()
    recorder = Recorder(expected=2)
    path = tmp_path / "session.jsonl"

    async def process(change, filename, layer):
        await recorder.probe()
        return SessionChangeResult("drained", watcher._queue.source_generation(path), path.stat().st_size)

    watcher._process_change = process
    watcher.prepare_start()
    lane = watcher._consumer_lane
    consumers = []
    for burst in (b"{}\n", b"{}\n{}\n"):
        path.write_bytes(burst)
        await asyncio.wait_for(watcher.process_path(path), WAIT)
        # The consumer ends when its queue is idle: the next burst restarts it.
        consumers.append(watcher._consumer_task)
        await asyncio.wait_for(watcher._consumer_task, WAIT)
    await _shut_down_watcher(watcher)

    assert consumers[0] is not consumers[1]
    first, second = recorder.seen
    assert first.thread_name.startswith(f"{THREAD_NAME_PREFIX}{watcher.consumer_lane_name}_")
    assert (first.thread_name, first.thread_ident) == (second.thread_name, second.thread_ident)
    assert lane.closed and watcher._consumer_lane is None


async def test_event_deliveries_share_one_lane_per_runtime(lane_db, monkeypatch, tmp_path):
    recorder = Recorder(expected=2)
    runtime = await _started_runtime(recorder, monkeypatch, tmp_path)
    lane = runtime.delivery_lane
    try:
        for count in (1, 2):
            # One delivery at a time: the second starts after the first ended.
            _post_from_a_plain_thread(runtime, SimpleNamespace(state_writes=()))
            await asyncio.wait_for(_until(lambda count=count: len(recorder.tasks) == count), WAIT)
            await asyncio.wait_for(recorder.tasks[-1], WAIT)
        assert not lane.closed
    finally:
        await runtime.close()

    first, second = recorder.seen
    assert first.thread_name.startswith(f"{THREAD_NAME_PREFIX}mcp-events-delivery_")
    assert (first.thread_name, first.thread_ident) == (second.thread_name, second.thread_ident)
    assert recorder.tasks[0] is not recorder.tasks[1]
    assert lane.closed


async def test_consumer_lane_outlives_a_pass_started_during_the_drain(lane_db, tmp_path):
    from watchfiles import Change

    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.session_change_queue import MigrationRelease
    from twicc.providers.sessions_watcher import SessionChangeResult

    watcher = ClaudeCodeSessionsWatcher()
    recorder = Recorder(expected=2)
    path = tmp_path / "session.jsonl"
    first_entered, release_first, release_late = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def process(change, filename, layer):
        if not recorder.seen:
            first_entered.set()
            await release_first.wait()
        else:
            # The late pass makes its sync call after the drain has ended.
            await release_late.wait()
        await recorder.probe()
        return SessionChangeResult("drained", watcher._queue.source_generation(path), 0)

    def release_during_the_drain(_task):
        # A failed release whose admission predates a later event schedules the
        # path again on the closed queue, and starts a consumer pass.
        release = MigrationRelease("session", path, "failed", False, "migration failed", 1)
        watcher.notify_migration_released(release, event_token=0)

    watcher._process_change = process
    watcher._channel_layer = object()  # A running watcher keeps its layer until the drain ends.
    watcher.prepare_start()
    lane = watcher._consumer_lane
    watcher._enqueue(path, Change.modified)
    first = watcher._consumer_task
    await asyncio.wait_for(first_entered.wait(), WAIT)
    # Added before the drain waits on the first pass: runs before the drain resumes.
    first.add_done_callback(release_during_the_drain)
    watcher.stop_watcher()
    drain = asyncio.create_task(watcher._drain_changes())
    await asyncio.sleep(0)
    release_first.set()
    await asyncio.wait_for(drain, WAIT)
    watcher._channel_layer = None

    late = watcher._consumer_task
    assert late is not first and not late.done()
    assert not lane.closed
    release_late.set()
    await asyncio.wait_for(late, WAIT)
    await asyncio.sleep(0)

    assert lane.closed and watcher._consumer_lane is None
    first_seen, late_seen = recorder.seen
    assert (first_seen.thread_name, first_seen.thread_ident) == (late_seen.thread_name, late_seen.thread_ident)
    assert thread_lane_report()["orphans"] == []


async def test_consumer_pass_after_the_drain_opens_a_fresh_lane_closed_by_the_next_drain(
    lane_db, tmp_path, monkeypatch, caplog,
):
    from watchfiles import Change

    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.session_change_queue import MigrationRelease
    from twicc.providers.sessions_watcher import SessionChangeResult

    watcher = ClaudeCodeSessionsWatcher()
    recorder = Recorder(expected=2)
    path = tmp_path / "session.jsonl"

    async def process(change, filename, layer):
        await recorder.probe()
        return SessionChangeResult("drained", watcher._queue.source_generation(path), 0)

    watcher._process_change = process
    watcher.prepare_start()
    first_lane = watcher._consumer_lane
    watcher._enqueue(path, Change.modified)
    await asyncio.wait_for(watcher._consumer_task, WAIT)
    await _shut_down_watcher(watcher)
    assert first_lane.closed and watcher._consumer_lane is None

    # A failed release after the drain schedules the path again on the closed
    # queue and starts a consumer pass: a fresh lane, not the closed one, so
    # no closed-lane warning.
    # The test logging config can disable the lane logger: capture it directly.
    for attribute, value in (("handlers", [caplog.handler]), ("disabled", False), ("propagate", False)):
        monkeypatch.setattr(thread_lanes.logger, attribute, value)
    with caplog.at_level(logging.WARNING, logger="twicc.thread_lanes"):
        release = MigrationRelease("session", path, "failed", False, "migration failed", 1)
        watcher.notify_migration_released(release, event_token=0)
        late = watcher._consumer_task
        await asyncio.wait_for(late, WAIT)
    assert not [record for record in caplog.records if record.name == "twicc.thread_lanes"]
    second_lane = watcher._consumer_lane
    assert second_lane is not None and second_lane is not first_lane and not second_lane.closed

    await _shut_down_watcher(watcher)
    assert second_lane.closed and watcher._consumer_lane is None
    first, second = recorder.seen
    assert first.thread_name.startswith(f"{THREAD_NAME_PREFIX}{watcher.consumer_lane_name}_")
    assert second.thread_name.startswith(f"{THREAD_NAME_PREFIX}{watcher.consumer_lane_name}_")
    assert thread_lane_report()["orphans"] == []


async def test_deferred_consumer_lane_close_waits_for_a_pass_started_before_it_runs(lane_db, tmp_path):
    from watchfiles import Change

    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.sessions_watcher import SessionChangeResult

    watcher = ClaudeCodeSessionsWatcher()
    recorder = Recorder(expected=2)
    path = tmp_path / "session.jsonl"
    release_first, release_next = asyncio.Event(), asyncio.Event()
    passes = []

    async def process(change, filename, layer):
        await (release_first if not recorder.seen else release_next).wait()
        await recorder.probe()
        return SessionChangeResult("drained", watcher._queue.source_generation(path), 0)

    def start_the_next_pass(_task):
        # Runs after the first pass ended, before the deferred close: the next
        # pass starts on the lane the close is about to end.
        watcher._enqueue(path, Change.modified)
        passes.append(watcher._consumer_task)

    watcher._process_change = process
    watcher.prepare_start()
    lane = watcher._consumer_lane
    watcher._enqueue(path, Change.modified)
    first = watcher._consumer_task
    first.add_done_callback(start_the_next_pass)
    # Added after ``start_the_next_pass``: runs after it.
    watcher._close_consumer_lane()
    assert not lane.closed
    release_first.set()
    await asyncio.wait_for(first, WAIT)
    await asyncio.sleep(0)

    [following] = passes
    assert following is not first and not following.done()
    assert not lane.closed and watcher._consumer_lane is lane
    release_next.set()
    await asyncio.wait_for(following, WAIT)
    await asyncio.sleep(0)

    assert lane.closed and watcher._consumer_lane is None
    first_seen, next_seen = recorder.seen
    assert (first_seen.thread_name, first_seen.thread_ident) == (next_seen.thread_name, next_seen.thread_ident)
    assert thread_lane_report()["orphans"] == []
    await _shut_down_watcher(watcher)


# The lane of each task ``run_server`` starts (wiring B.1). ``check_shared_thread_connection``
# stays a plain task: it checks the shared thread's own connection.
RUN_SERVER_LANES = {
    "title-auto", "logical-turn-cleanup", "data-backups", "timeline-decision", "search-orchestrator",
    "price-sync", "quota-wakeup", "content-maintenance", "peer-purge", "tmux-cleanup", "upload-cleanup",
    "composer-attachments-cleanup", "last-used-flush", "share-view-flush", "denial-flush", "telemetry", "auto-resume",
    "version-check", "trust-backfill", "icon-discovery", "tips-watcher", "help-watcher", "heartbeat",
    "drop-watcher", "mcp-task", "artifacts-watcher", "hybrid-hooks-watcher", "temporary-folders-startup",
}


def _called_name(call: ast.Call) -> str | None:
    function = call.func
    if isinstance(function, ast.Attribute):
        return function.attr
    if isinstance(function, ast.Name):
        return function.id
    return None


async def test_run_server_creates_no_plain_task_but_the_connection_check():
    import twicc

    # Read, not imported: importing the module loads the environment and sets Django up.
    tree = ast.parse((Path(twicc.__file__).parent / "cli" / "run.py").read_text())
    functions = {node.name: node for node in tree.body if isinstance(node, ast.AsyncFunctionDef)}
    # ``_run_server`` when the runtime diagnostic wraps the server in ``run_server``.
    server = functions.get("_run_server") or functions["run_server"]
    calls = [node for node in ast.walk(server) if isinstance(node, ast.Call)]

    plain = [call for call in calls if _called_name(call) in ("create_task", "ensure_future")]
    assert [_called_name(call.args[0]) for call in plain] == ["check_shared_thread_connection"]

    lanes = [call for call in calls if _called_name(call) == "thread_lane_task"]
    names = [call.args[0].value for call in lanes if isinstance(call.args[0], ast.Constant)]
    assert len(names) == len(lanes), "every startup lane has a literal name"
    assert sorted(names) == sorted(RUN_SERVER_LANES)


async def test_title_publication_and_question_live_set_start_from_an_empty_context(lane_db, monkeypatch):
    from twicc.core.services import question_live_set
    from twicc.providers.claude_code.title_publication import TitlePublicationWorker

    marker = contextvars.ContextVar("caller_marker")
    recorder = Recorder(expected=2)
    monkeypatch.setattr(TitlePublicationWorker, "_run", recorder.probe)
    monkeypatch.setattr(question_live_set, "removal_task", recorder.probe)
    worker, decision = _title_publication_worker(monkeypatch)
    foreign = open_thread_lane("foreign")

    async def from_the_foreign_lane():
        marker.set("caller")
        worker.request_publication(decision)
        question_live_set.schedule_removal("session", "request")
        await asyncio.wait_for(recorder.complete.wait(), WAIT)
        await asyncio.wait_for(asyncio.gather(*recorder.tasks), WAIT)

    try:
        await run_in_thread_lane(foreign, from_the_foreign_lane())
    finally:
        close_thread_lane(foreign)

    title_task, removal = recorder.tasks
    assert title_task.get_name() == f"claude-title-{SESSION_ID}"
    expected = {title_task: f"claude-title-publication:{SESSION_ID[:8]}", removal: "question-live-set"}
    for task, lane_name in expected.items():
        context = task.get_context()
        # An empty context plus the lane: neither the caller's contextvars nor its lane.
        assert marker not in context
        lane = context[SyncToAsync.thread_sensitive_context]
        assert lane.name == lane_name and lane is not foreign
        assert lane.closed


class _FakeLayer:
    async def new_channel(self, prefix):
        return f"{prefix}probe"

    async def group_add(self, group, channel):
        return None

    async def group_discard(self, group, channel):
        return None


async def test_native_tts_session_tasks_share_the_session_lane_and_close_with_it(lane_db, monkeypatch):
    from twicc.tts import native_sessions, native_timeline

    recorder = Recorder(expected=3)
    monkeypatch.setattr(native_sessions.NativeSession, "_prepare", recorder.probe)
    monkeypatch.setattr(native_timeline.TimelineListener, "_watch", recorder.probe)
    monkeypatch.setattr(native_timeline, "get_channel_layer", _FakeLayer)
    foreign = open_thread_lane("foreign")
    sessions = []

    async def from_the_foreign_lane():
        # Opened from a connection lane: the session's lane is its own.
        session = native_sessions.NativeSessionRegistry().open("client", ("binding",))
        sessions.append(session)
        session._reserve({"generation": 1, "reading_id": "reading"}, {}, {})
        session.coordinator._spawn(recorder.probe())
        await session.coordinator._subscribe()
        await asyncio.wait_for(recorder.complete.wait(), WAIT)
        await asyncio.wait_for(asyncio.gather(*recorder.tasks), WAIT)
        assert not session._thread_lane.closed
        await session.close()

    try:
        await run_in_thread_lane(foreign, from_the_foreign_lane())
    finally:
        close_thread_lane(foreign)

    [session] = sessions
    lane = session._thread_lane
    assert lane.name == "tts-native" and lane is not foreign
    assert [task.get_name() for task in recorder.tasks] == [
        "native-tts-prepare", "native-timeline", "native-timeline-updates",
    ]
    first, *others = recorder.seen
    assert first.thread_name.startswith(f"{THREAD_NAME_PREFIX}tts-native_")
    for observed in others:
        assert (observed.thread_name, observed.thread_ident) == (first.thread_name, first.thread_ident)
    assert lane.closed
    assert thread_lane_report()["orphans"] == []


async def test_run_guarded_runs_on_the_uploads_lane_with_an_empty_context(lane_db):
    from twicc.uploads import locks

    marker = contextvars.ContextVar("caller_marker")
    recorder = Recorder(expected=2)
    foreign = open_thread_lane("foreign")

    async def from_the_foreign_lane():
        marker.set("caller")
        for _ in range(2):
            await locks.run_guarded(recorder.probe(), label="probe")

    try:
        await run_in_thread_lane(foreign, from_the_foreign_lane())
    finally:
        close_thread_lane(foreign)

    lane = locks.uploads_lane()
    assert lane.name == "uploads" and not lane.closed
    first, second = recorder.seen
    assert first.thread_name.startswith(f"{THREAD_NAME_PREFIX}uploads_")
    assert (first.thread_name, first.thread_ident) == (second.thread_name, second.thread_ident)
    for task in recorder.tasks:
        context = task.get_context()
        assert marker not in context
        assert context[SyncToAsync.thread_sensitive_context] is lane
    # One process-wide lane, never closed: only the test reset closes it.
    assert lane in thread_lanes._open_lanes
    thread_lanes.run_test_resets()
    assert lane.closed
    assert locks.uploads_lane() is not lane


def _isolated_reindex(monkeypatch, process):
    from twicc import search_indexing_task

    monkeypatch.setattr(search_indexing_task, "_shutting_down", False)
    monkeypatch.setattr(search_indexing_task, "_stop_event", None)
    monkeypatch.setattr(search_indexing_task, "_indexing_run_lock", None)
    monkeypatch.setattr(search_indexing_task, "_indexing_tasks", [])
    monkeypatch.setattr(search_indexing_task, "_pending_reindex_ids", set())
    monkeypatch.setattr(search_indexing_task, "_session_reindex_task", None)
    monkeypatch.setattr(search_indexing_task, "_reindex_lane", None)
    monkeypatch.setattr(search_indexing_task.search, "is_initialized", lambda: True)
    monkeypatch.setattr(search_indexing_task, "_index_session", process)
    return search_indexing_task


async def test_reindex_restart_during_a_deferred_close_opens_a_fresh_lane(lane_db, monkeypatch):
    release, draining = asyncio.Event(), asyncio.Event()
    recorder = Recorder(expected=2)
    search_indexing_task = _isolated_reindex(monkeypatch, recorder.probe)

    async def drain(_buffer):
        # The first runner holds here, after its loop: a later request is left
        # to ``restart_if_needed``, not picked up by that loop.
        if not draining.is_set():
            draining.set()
            await release.wait()

    monkeypatch.setattr(search_indexing_task._MarkIndexedBuffer, "drain", drain)
    runner = search_indexing_task.request_session_reindex("running")
    await asyncio.wait_for(draining.wait(), WAIT)
    lane = search_indexing_task._reindex_lane
    search_indexing_task.stop_search_index_task()
    # A restart while the stopped runner still runs: the request returns that
    # runner, then ``restart_if_needed`` starts the next one when it ends.
    search_indexing_task.start_pending_session_reindexes()
    assert search_indexing_task.request_session_reindex("restarted") is runner
    release.set()
    await asyncio.wait_for(runner, WAIT)
    await asyncio.sleep(0)
    restarted = search_indexing_task._session_reindex_task
    assert restarted is not None and restarted is not runner
    await asyncio.wait_for(restarted, WAIT)

    reopened = search_indexing_task._reindex_lane
    assert lane.closed and reopened is not lane and not reopened.closed
    first, second = recorder.seen
    assert first.thread_name.startswith(f"{THREAD_NAME_PREFIX}search-reindex_")
    assert second.thread_name.startswith(f"{THREAD_NAME_PREFIX}search-reindex_")
    assert thread_lane_report()["orphans"] == []


async def test_reindex_runner_restarts_share_one_lane_closed_by_the_stop(lane_db, monkeypatch):
    recorder = Recorder(expected=2)
    search_indexing_task = _isolated_reindex(monkeypatch, recorder.probe)
    foreign = open_thread_lane("foreign")
    runners = []

    async def from_the_foreign_lane():
        for session_id in ("first", "second"):
            # A runner ends when its queue is empty: the next request starts another one.
            runners.append(search_indexing_task.request_session_reindex(session_id))
            await asyncio.wait_for(runners[-1], WAIT)

    try:
        await run_in_thread_lane(foreign, from_the_foreign_lane())
    finally:
        close_thread_lane(foreign)

    lane = search_indexing_task._reindex_lane
    assert runners[0] is not runners[1]
    first, second = recorder.seen
    assert first.thread_name.startswith(f"{THREAD_NAME_PREFIX}search-reindex_")
    assert (first.thread_name, first.thread_ident) == (second.thread_name, second.thread_ident)
    assert not lane.closed
    search_indexing_task.stop_search_index_task()
    assert lane.closed
    assert thread_lane_report()["orphans"] == []


async def test_reindex_lane_closes_after_the_running_runner_and_at_the_reset(lane_db, monkeypatch):
    release = asyncio.Event()
    recorder = Recorder(expected=1)

    async def process(*_args, **_kwargs):
        await recorder.probe()
        await release.wait()

    search_indexing_task = _isolated_reindex(monkeypatch, process)
    runner = search_indexing_task.request_session_reindex("running")
    await asyncio.wait_for(recorder.complete.wait(), WAIT)
    lane = search_indexing_task._reindex_lane
    search_indexing_task.stop_search_index_task()
    # The running runner keeps its lane until it ends; the module forgets it.
    assert not lane.closed and search_indexing_task._reindex_lane is None
    release.set()
    await asyncio.wait_for(runner, WAIT)
    await asyncio.sleep(0)
    assert lane.closed

    # A restart opens a new lane; the test reset closes it.
    monkeypatch.setattr(search_indexing_task, "_shutting_down", False)
    restarted = search_indexing_task.request_session_reindex("restarted")
    await asyncio.wait_for(restarted, WAIT)
    reopened = search_indexing_task._reindex_lane
    assert reopened is not lane and not reopened.closed
    thread_lanes.run_test_resets()
    assert reopened.closed and search_indexing_task._reindex_lane is None
    assert thread_lane_report()["orphans"] == []
