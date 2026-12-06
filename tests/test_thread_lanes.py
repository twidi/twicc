"""Thread lanes: each root runs its sync calls on its own thread (``twicc.thread_lanes``).

Design: docs/plans/2026-11-27-shared-thread-lanes-design.md, sections 3, 4.1,
4.3 and 4.5. Every lane test uses the ``lane_db`` fixture
(tests/thread_lanes_helpers.py): lanes on, lane threads on a WAL file, and a
leak check at teardown.
"""

import asyncio
import contextvars
import gc
import logging
import os
import subprocess
import sys
import threading
import time
import weakref
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import pytest
from asgiref.sync import SyncToAsync, ThreadSensitiveContext, sync_to_async
from django.db import connection, connections

from twicc import sync_diagnostics, thread_lanes
from twicc.core.models import Project
from twicc.thread_lanes import (
    close_thread_lane,
    enter_thread_lane,
    open_thread_lane,
    run_in_thread_lane,
    spawn_in_thread_lane,
    thread_lane_report,
    thread_lane_task,
    wait_closed_lanes,
)

WAIT = 5
LANE_PREFIX = "twicc-lane-"

_probe = contextvars.ContextVar("thread_lanes_probe", default="unset")


def _thread() -> threading.Thread:
    return threading.current_thread()


async def _thread_name() -> str:
    return (await sync_to_async(_thread)()).name


def _shared_thread() -> threading.Thread:
    return SyncToAsync.single_thread_executor.submit(_thread).result(WAIT)


def _current_lane():
    return SyncToAsync.thread_sensitive_context.get(None)


async def _wait_event(event: threading.Event) -> None:
    assert await asyncio.to_thread(event.wait, WAIT), "the lane call never started"


def _capture_logger(monkeypatch, caplog, logger) -> None:
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "disabled", False)
    monkeypatch.setattr(logger, "propagate", False)
    monkeypatch.setattr(logger, "level", logging.WARNING)


# The fixture


@pytest.mark.asyncio
async def test_lane_db_fixture_isolation(lane_db, tmp_path):
    def write_and_describe():
        Project.objects.create(id="lane-only", directory=str(tmp_path))
        database = connections["default"]
        return database.settings_dict["NAME"], database.is_in_memory_db()

    def read_back():
        return Project.objects.filter(id="lane-only").exists()

    lane = open_thread_lane("isolation")
    try:
        name, in_memory = await run_in_thread_lane(lane, sync_to_async(write_and_describe)())
    finally:
        close_thread_lane(lane)
    assert name == str(lane_db)
    assert in_memory is False

    # A new lane opens the same file: the row is there.
    lane = open_thread_lane("isolation-check")
    try:
        assert await run_in_thread_lane(lane, sync_to_async(read_back)()) is True
    finally:
        close_thread_lane(lane)

    # The main thread and the shared thread still read the in-memory database.
    # So does a thread that is not a lane.
    assert connection.is_in_memory_db()
    assert await sync_to_async(lambda: connections["default"].is_in_memory_db())() is True
    assert await sync_to_async(read_back)() is False
    assert await asyncio.to_thread(read_back) is False


# Threads


@pytest.mark.asyncio
async def test_call_runs_on_named_lane_thread(lane_db):
    lane = open_thread_lane("named")
    try:
        name = await run_in_thread_lane(lane, _thread_name())
    finally:
        close_thread_lane(lane)
    assert name.startswith(f"{LANE_PREFIX}named")
    assert name != _shared_thread().name


@pytest.mark.asyncio
async def test_two_lanes_run_at_the_same_time(lane_db):
    # Each lane blocks its thread until the other lane arrives: on one thread
    # the second call would wait behind the first, and the barrier would break.
    barrier = threading.Barrier(2, timeout=WAIT)
    first, second = open_thread_lane("first"), open_thread_lane("second")
    try:
        await asyncio.gather(
            run_in_thread_lane(first, sync_to_async(barrier.wait)()),
            run_in_thread_lane(second, sync_to_async(barrier.wait)()),
        )
    finally:
        close_thread_lane(first)
        close_thread_lane(second)
    assert not barrier.broken


@pytest.mark.asyncio
async def test_enter_inside_inherited_lane_gets_own_thread_and_leaves_parent(lane_db):
    parent, child = open_thread_lane("parent"), open_thread_lane("child")

    async def child_body():
        # This task inherited the parent lane from its creator.
        assert _current_lane() is parent
        enter_thread_lane(child)
        return await _thread_name()

    async def parent_body():
        before = await _thread_name()
        child_name = await asyncio.create_task(child_body())
        after = await _thread_name()
        return before, child_name, after, _current_lane()

    try:
        before, child_name, after, lane_after = await run_in_thread_lane(parent, parent_body())
    finally:
        close_thread_lane(parent)
        close_thread_lane(child)
    assert before.startswith(f"{LANE_PREFIX}parent")
    assert after == before
    assert child_name.startswith(f"{LANE_PREFIX}child")
    assert lane_after is parent


@pytest.mark.asyncio
async def test_enter_none_does_nothing(lane_db):
    async def body():
        enter_thread_lane(None)
        return _current_lane()

    assert await asyncio.create_task(body()) is None


@pytest.mark.asyncio
async def test_task_created_in_lane_inherits_it(lane_db):
    lane = open_thread_lane("inherit")

    async def body():
        own = await _thread_name()
        child = await asyncio.create_task(_thread_name())
        return own, child

    try:
        own, child = await run_in_thread_lane(lane, body())
    finally:
        close_thread_lane(lane)
    assert own.startswith(f"{LANE_PREFIX}inherit")
    assert child == own


@pytest.mark.asyncio
async def test_spawn_in_thread_lane_uses_given_lane(lane_db):
    lane = open_thread_lane("given")
    try:
        task = spawn_in_thread_lane(lane, _thread_name(), name="given-task")
        assert task.get_name() == "given-task"
        name = await task
        # The caller is not in the lane: its own calls stay on the shared thread.
        assert _current_lane() is None
        assert await _thread_name() == _shared_thread().name
    finally:
        close_thread_lane(lane)
    assert name.startswith(f"{LANE_PREFIX}given")


# Contexts


@pytest.mark.asyncio
async def test_each_spawn_gets_its_own_context_copy(lane_db):
    lane = open_thread_lane("copies")

    async def task_a():
        seen = _probe.get()
        _probe.set("a")
        return seen

    async def task_b():
        return _probe.get()

    token = _probe.set("caller")
    try:
        seen_by_a = await spawn_in_thread_lane(lane, task_a())
        seen_by_b = await spawn_in_thread_lane(lane, task_b())
        seen_by_caller = _probe.get()
    finally:
        _probe.reset(token)
        close_thread_lane(lane)
    assert seen_by_a == "caller"
    assert seen_by_b == "caller"
    assert seen_by_caller == "caller"


@pytest.mark.asyncio
async def test_fresh_spawn_starts_from_an_empty_context(lane_db):
    lane = open_thread_lane("fresh")

    async def body():
        return _probe.get(), _current_lane(), await _thread_name()

    token = _probe.set("caller")
    try:
        seen, seen_lane, name = await spawn_in_thread_lane(lane, body(), fresh=True)
        seen_without_lane, lane_without_lane, _ = await spawn_in_thread_lane(None, body(), fresh=True)
    finally:
        _probe.reset(token)
        close_thread_lane(lane)
    assert seen == "unset"
    assert seen_lane is lane
    assert name.startswith(f"{LANE_PREFIX}fresh")
    assert seen_without_lane == "unset"
    assert lane_without_lane is None


# Connections and close


@pytest.mark.asyncio
async def test_open_transaction_is_closed_after_the_call(lane_db):
    def leave_a_transaction_open():
        connection.set_autocommit(False)
        return connection.connection is not None

    def describe():
        database = connections["default"]
        closed = database.connection is None
        return closed, database.get_autocommit()

    lane = open_thread_lane("transaction")
    try:
        assert await run_in_thread_lane(lane, sync_to_async(leave_a_transaction_open)()) is True
        closed, autocommit = await run_in_thread_lane(lane, sync_to_async(describe)())
    finally:
        close_thread_lane(lane)
    assert closed is True
    assert autocommit is True


@pytest.mark.asyncio
async def test_close_closes_connection_after_queued_calls_and_stops_thread(lane_db):
    started, gate = threading.Event(), threading.Event()
    seen = {}

    def first_call():
        database = connections["default"]
        database.ensure_connection()
        seen["thread"], seen["database"] = threading.current_thread(), database
        started.set()
        assert gate.wait(WAIT)

    def queued_call():
        seen["open_in_queued_call"] = connections["default"].connection is not None

    lane = open_thread_lane("closing")
    first = spawn_in_thread_lane(lane, sync_to_async(first_call)())
    queued = spawn_in_thread_lane(lane, sync_to_async(queued_call)())
    await _wait_event(started)
    # Both calls are submitted: the first runs, the second waits behind it.
    assert lane.stats.calls == 2
    close_thread_lane(lane)
    assert lane.closed
    gate.set()
    await asyncio.gather(first, queued)
    assert await asyncio.to_thread(wait_closed_lanes, WAIT)
    assert seen["open_in_queued_call"] is True
    assert seen["database"].connection is None
    assert not seen["thread"].is_alive()


@pytest.mark.asyncio
async def test_close_never_blocks_the_loop(lane_db):
    started, release = threading.Event(), threading.Event()
    seen = {}

    def blocking_call():
        seen["thread"] = threading.current_thread()
        started.set()
        assert release.wait(WAIT * 2)

    lane = open_thread_lane("blocking")
    task = spawn_in_thread_lane(lane, sync_to_async(blocking_call)())
    await _wait_event(started)
    began = time.monotonic()
    close_thread_lane(lane)
    assert time.monotonic() - began < 1
    assert not release.is_set()
    assert seen["thread"].is_alive()
    release.set()
    await task
    assert await asyncio.to_thread(wait_closed_lanes, WAIT)
    seen["thread"].join(WAIT)
    assert not seen["thread"].is_alive()


@pytest.mark.asyncio
async def test_close_is_idempotent(lane_db, monkeypatch):
    starts = []
    original_start = threading.Thread.start

    def counting_start(thread):
        starts.append(thread.name)
        return original_start(thread)

    monkeypatch.setattr(threading.Thread, "start", counting_start)
    first_done, go, orphan_done, end = (asyncio.Event() for _ in range(4))

    async def child():
        await _thread_name()
        first_done.set()
        await go.wait()
        await _thread_name()
        orphan_done.set()
        await end.wait()

    lane = open_thread_lane("twice")
    task = spawn_in_thread_lane(lane, child())
    await first_done.wait()
    close_thread_lane(lane)
    # The task kept in the closed lane makes a call: asgiref's orphan executor.
    go.set()
    await orphan_done.wait()
    assert thread_lane_report()["orphans"] == ["twice"]

    close_thread_lane(lane)
    close_thread_lane(None)
    # The second close neither popped the orphan executor nor started a join thread.
    assert thread_lane_report() == {"lanes": [], "orphans": ["twice"]}
    assert [name for name in starts if name.startswith("twicc-close-lane-")] == ["twicc-close-lane-twice"]
    assert lane.closed

    end.set()
    await task
    del lane, task
    await asyncio.sleep(0)
    gc.collect()
    assert thread_lane_report()["orphans"] == []
    assert await asyncio.to_thread(wait_closed_lanes, WAIT)


@pytest.mark.asyncio
async def test_close_of_an_idle_lane_starts_no_join_thread(lane_db, monkeypatch):
    starts = []
    original_start = threading.Thread.start

    def counting_start(thread):
        starts.append(thread.name)
        return original_start(thread)

    monkeypatch.setattr(threading.Thread, "start", counting_start)
    lane = open_thread_lane("idle")
    executor = SyncToAsync.context_to_thread_executor[lane]
    assert [entry["name"] for entry in thread_lane_report()["lanes"]] == ["idle"]
    close_thread_lane(lane)
    # No call ran: no lane thread, no join thread, the executor shut down inline.
    assert lane.closed
    assert starts == []
    assert executor._shutdown
    assert lane not in SyncToAsync.context_to_thread_executor
    with thread_lanes._join_lock:
        assert not thread_lanes._join_threads
    assert thread_lane_report() == {"lanes": [], "orphans": []}
    close_thread_lane(lane)
    assert starts == []


@pytest.mark.asyncio
async def test_child_alive_after_close_keeps_working_and_counts_as_orphan(lane_db):
    first_done, go, second_done, end = (asyncio.Event() for _ in range(4))

    async def child():
        first = await _thread_name()
        first_done.set()
        await go.wait()
        second = await _thread_name()
        second_done.set()
        await end.wait()
        return first, second

    lane = open_thread_lane("outlived")
    task = spawn_in_thread_lane(lane, child())
    await first_done.wait()
    close_thread_lane(lane)
    assert thread_lane_report() == {"lanes": [], "orphans": []}
    go.set()
    await second_done.wait()
    # Its next call got asgiref's own executor for the closed lane: an orphan.
    assert thread_lane_report() == {"lanes": [], "orphans": ["outlived"]}
    end.set()
    first, second = await task
    assert first.startswith(f"{LANE_PREFIX}outlived")
    assert not second.startswith(LANE_PREFIX)
    assert second != _shared_thread().name
    del lane, task
    # Yield once: the loop step that woke this test still holds the finished task.
    await asyncio.sleep(0)
    gc.collect()
    assert thread_lane_report()["orphans"] == []


@pytest.mark.asyncio
async def test_spawn_on_closed_lane_warns_and_uses_a_new_lane_of_same_name(lane_db, monkeypatch, caplog):
    _capture_logger(monkeypatch, caplog, thread_lanes.logger)

    async def body():
        return _current_lane(), await _thread_name()

    lane = open_thread_lane("reused")
    close_thread_lane(lane)
    with caplog.at_level(logging.WARNING):
        new_lane, name = await spawn_in_thread_lane(lane, body(), name="late-task")
    await asyncio.sleep(0)
    assert new_lane is not lane
    assert new_lane.name == "reused"
    assert name.startswith(f"{LANE_PREFIX}reused")
    # The new lane is closed when the task ends: a new root, not an orphan.
    assert new_lane.closed
    assert thread_lane_report()["lanes"] == []
    warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "reused" in warnings[0].getMessage()


# Direct-await semantics


@pytest.mark.asyncio
async def test_run_in_thread_lane_returns_and_raises_like_direct_await(lane_db):
    async def value():
        return 42

    async def failure():
        raise ValueError("lane failure")

    lane = open_thread_lane("direct")
    try:
        for current in (lane, None):
            assert await run_in_thread_lane(current, value()) == 42
            with pytest.raises(ValueError, match="lane failure"):
                await run_in_thread_lane(current, failure())
    finally:
        close_thread_lane(lane)


async def _cancellation_events(runner, *, swallow: bool) -> list[str]:
    """Cancel a caller that awaits ``inner`` through ``runner``; return what happened, in order."""
    events = []
    started = asyncio.Event()

    async def inner():
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            events.append("inner-cancelled")
            # Some cleanup, with a sync call: the caller must wait for it.
            await asyncio.sleep(0.01)
            await _thread_name()
            events.append("inner-cleanup-done")
            if swallow:
                return "swallowed"
            raise
        return "finished"

    async def caller():
        try:
            result = await runner(inner())
        except asyncio.CancelledError:
            events.append("caller-cancelled")
            raise
        events.append(f"caller-result:{result}")

    task = asyncio.create_task(caller())
    await started.wait()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        events.append("task-cancelled")
    return events


@pytest.mark.asyncio
async def test_run_in_thread_lane_cancellation_matches_direct_await(lane_db):
    async def direct(coroutine):
        return await coroutine

    lane = open_thread_lane("cancel")

    async def in_lane(coroutine):
        return await run_in_thread_lane(lane, coroutine)

    try:
        for swallow in (False, True):
            expected = await _cancellation_events(direct, swallow=swallow)
            assert await _cancellation_events(in_lane, swallow=swallow) == expected
    finally:
        close_thread_lane(lane)
    assert await _cancellation_events(direct, swallow=False) == [
        "inner-cancelled", "inner-cleanup-done", "caller-cancelled", "task-cancelled",
    ]
    assert await _cancellation_events(direct, swallow=True) == [
        "inner-cancelled", "inner-cleanup-done", "caller-result:swallowed",
    ]


@pytest.mark.asyncio
async def test_await_like_direct_caller_cancelled_after_the_task_ended(lane_db):
    # The task ends, then the caller is cancelled before it resumes: the
    # cancellation wins and the task's result is dropped.
    release = asyncio.Event()

    async def inner():
        await release.wait()
        return "value"

    lane = open_thread_lane("late-cancel")
    try:
        inner_task = spawn_in_thread_lane(lane, inner())
        callers = []
        # Registered before the caller's own wakeup: it runs first, once the task is done.
        inner_task.add_done_callback(lambda _task: callers[0].cancel())
        caller = asyncio.create_task(thread_lanes.await_like_direct(inner_task))
        callers.append(caller)
        await asyncio.sleep(0)
        assert not inner_task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await caller
        assert inner_task.result() == "value"
    finally:
        close_thread_lane(lane)


# thread_lane_task


@pytest.mark.asyncio
async def test_thread_lane_task_closes_its_lane_when_the_coroutine_ends(lane_db):
    async def body():
        return _current_lane(), [lane["name"] for lane in thread_lane_report()["lanes"]], await _thread_name()

    lane, open_names, name = await thread_lane_task("auto", body())
    await asyncio.sleep(0)
    assert open_names == ["auto"]
    assert name.startswith(f"{LANE_PREFIX}auto")
    assert lane.closed
    assert thread_lane_report()["lanes"] == []

    # Also when the coroutine fails or is cancelled.
    async def failing():
        await _thread_name()
        raise RuntimeError("root failure")

    with pytest.raises(RuntimeError):
        await thread_lane_task("failing", failing())
    task = thread_lane_task("cancelled", asyncio.sleep(30))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)
    assert thread_lane_report()["lanes"] == []


def test_thread_lane_task_closes_its_lane_when_the_spawn_fails(lane_db):
    # No running loop: ``asyncio.create_task`` raises, and no task owns the lane.
    async def body():
        return None

    coroutine = body()
    try:
        with pytest.raises(RuntimeError, match="no running event loop"):
            thread_lane_task("no-loop", coroutine)
    finally:
        coroutine.close()
    assert thread_lane_report() == {"lanes": [], "orphans": []}


class _Root:
    async def run(self):
        return _current_lane().name


@pytest.mark.asyncio
async def test_thread_lane_task_default_name_is_the_qualname(lane_db):
    assert await thread_lane_task(None, _Root().run()) == "_Root.run"


@pytest.mark.asyncio
async def test_thread_lane_task_keeps_the_coroutine(lane_db):
    coroutine = _thread_name()
    task = thread_lane_task("keep", coroutine, task_name="kept")
    assert task.get_coro() is coroutine
    assert task.get_name() == "kept"
    assert (await task).startswith(f"{LANE_PREFIX}keep")


# Off


@pytest.mark.asyncio
async def test_lanes_off_runs_on_the_shared_thread(settings):
    shared = _shared_thread().name

    async def body():
        return _current_lane(), await _thread_name()

    for enabled in (False, True):
        # Off by the setting, then off because the test database is in memory.
        settings.THREAD_LANES_ENABLED = enabled
        assert thread_lanes.lanes_enabled() is False
        lane = open_thread_lane("off")
        assert lane is None
        enter_thread_lane(lane)
        assert await run_in_thread_lane(lane, body()) == (None, shared)
        assert await spawn_in_thread_lane(lane, body()) == (None, shared)
        assert await thread_lane_task("off", body()) == (None, shared)
        close_thread_lane(lane)
        assert thread_lane_report() == {"lanes": [], "orphans": []}


# Diagnostics


@pytest.mark.asyncio
async def test_log_slow_dedups_per_lane(lane_db, monkeypatch, caplog):
    _capture_logger(monkeypatch, caplog, sync_diagnostics.logger)
    monkeypatch.setattr(sync_diagnostics, "_last_logged", OrderedDict())
    # A fake clock for the lane measures: each reading is 250 ms after the
    # previous one, whatever the real time. Every queue and run lasts at least
    # 250 ms (above log_slow's 100 ms threshold), with no wall-clock wait.
    # 0.25 is exact in binary: the sums below have no rounding error.
    clock_lock = threading.Lock()
    readings = iter(range(1, 1_000_000))

    def fake_monotonic():
        with clock_lock:
            return next(readings) * 0.25

    monkeypatch.setattr(thread_lanes, "monotonic", fake_monotonic)

    def slow():
        pass

    first, second = open_thread_lane("slow-a"), open_thread_lane("slow-b")

    async def twice(lane):
        await run_in_thread_lane(lane, sync_to_async(slow)())
        await run_in_thread_lane(lane, sync_to_async(slow)())

    try:
        with caplog.at_level(logging.WARNING):
            await asyncio.gather(twice(first), twice(second))
    finally:
        close_thread_lane(first)
        close_thread_lane(second)
    messages = sorted(
        record.getMessage() for record in caplog.records if "operation=lane_run" in record.getMessage()
    )
    assert len(messages) == 2
    assert "lane=slow-a" in messages[0]
    assert "lane=slow-b" in messages[1]
    assert first.stats.calls >= 2
    assert first.stats.max_run_ms >= 250
    assert first.stats.run_ms >= 500


@pytest.mark.asyncio
async def test_log_slow_carries_the_provider_of_the_submitting_task(lane_db, monkeypatch, caplog):
    from twicc.logging_context import current_provider

    _capture_logger(monkeypatch, caplog, sync_diagnostics.logger)
    monkeypatch.setattr(sync_diagnostics, "_last_logged", OrderedDict())
    # Each clock reading is 250 ms after the previous one: every queue and run is slow.
    clock_lock = threading.Lock()
    readings = iter(range(1, 1_000_000))

    def fake_monotonic():
        with clock_lock:
            return next(readings) * 0.25

    monkeypatch.setattr(thread_lanes, "monotonic", fake_monotonic)
    lane = open_thread_lane("slow-provider")

    async def tagged():
        current_provider.set("codex")
        await sync_to_async(lambda: None)()

    try:
        with caplog.at_level(logging.WARNING):
            await spawn_in_thread_lane(lane, tagged())
    finally:
        close_thread_lane(lane)
    # The lane's own close runs on its thread too: once it is over, nothing it
    # does may show as a slow call without the caller's provider.
    assert await asyncio.to_thread(wait_closed_lanes, WAIT)
    messages = [record.getMessage() for record in caplog.records if "lane=slow-provider" in record.getMessage()]
    assert any("operation=lane_queue" in message for message in messages)
    assert any("operation=lane_run" in message for message in messages)
    assert all("provider=codex" in message for message in messages)


@pytest.mark.asyncio
async def test_thread_lane_report_lists_open_lanes(lane_db):
    lane = open_thread_lane("reported")
    try:
        await run_in_thread_lane(lane, _thread_name())
        report = thread_lane_report()
    finally:
        close_thread_lane(lane)
    assert report["orphans"] == []
    [entry] = report["lanes"]
    assert set(entry) == {"name", "age_s", "calls", "queue_ms", "run_ms", "max_queue_ms", "max_run_ms"}
    assert entry["name"] == "reported"
    assert entry["calls"] == 1
    assert entry["age_s"] >= 0


# asgiref internals the module relies on (asgiref 3.12.1)


@pytest.mark.asyncio
async def test_asgiref_contract(lane_db):
    assert isinstance(SyncToAsync.thread_sensitive_context, contextvars.ContextVar)
    assert isinstance(SyncToAsync.context_to_thread_executor, weakref.WeakKeyDictionary)

    context = ThreadSensitiveContext()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="contract")
    SyncToAsync.context_to_thread_executor[context] = executor

    async def body():
        SyncToAsync.thread_sensitive_context.set(context)
        return await _thread_name()

    try:
        name = await asyncio.create_task(body())
    finally:
        SyncToAsync.context_to_thread_executor.pop(context, None)
        await asyncio.to_thread(executor.shutdown, True)
    assert name.startswith("contract")


# The switch


def test_settings_switch_reads_env(tmp_path):
    def read(case, **extra):
        environment = {key: value for key, value in os.environ.items() if not key.startswith("TWICC_")}
        environment.pop("DJANGO_SETTINGS_MODULE", None)
        # One data directory per interpreter: the three import the settings at the same time.
        data_dir = tmp_path / case
        data_dir.mkdir()
        environment.update(TWICC_DATA_DIR=str(data_dir), **extra)
        result = subprocess.run(
            [sys.executable, "-c", "import twicc.settings as s; print(s.THREAD_LANES_ENABLED)"],
            env=environment, capture_output=True, text=True, timeout=60, check=True,
        )
        return result.stdout.strip().splitlines()[-1]

    with ThreadPoolExecutor(max_workers=3) as interpreters:
        one = interpreters.submit(read, "one", TWICC_NO_THREAD_LANES="1")
        yes = interpreters.submit(read, "yes", TWICC_NO_THREAD_LANES="yes")
        unset = interpreters.submit(read, "unset")
    assert one.result() == "False"
    assert yes.result() == "False"
    assert unset.result() == "True"
