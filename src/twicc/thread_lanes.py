"""Thread lanes: each root runs its sync calls on its own thread, not asgiref's shared one.

Design: docs/plans/2026-11-27-shared-thread-lanes-design.md.

A thread lane is one worker thread with its own DB connection. The code of its
tasks runs its sync parts (``sync_to_async``, thread-sensitive) on the lane's
thread, in order, as on the shared thread. Different lanes run at the same time.

The mechanism is asgiref's own (3.12.1, ``SyncToAsync.__call__``): a
thread-sensitive call whose context holds a ``ThreadSensitiveContext`` in
``SyncToAsync.thread_sensitive_context`` runs on the executor registered for
that object in ``SyncToAsync.context_to_thread_executor``. A lane is such an
object, with an executor registered at open (measured, and closing a
connection left inside a transaction after each call).

Lifetime: each lane has one owner that closes it (a root's ``finally``,
:func:`thread_lane_task`, an agent's end). :func:`close_thread_lane` never
blocks the loop: a join thread closes the lane's connections after the calls
already queued, then ends the thread. A lane that ran no call has no thread:
it closes inline, with no join thread. A task that outlives its lane keeps
working: its next call gets asgiref's own executor for the closed lane, an
"orphan" counted by :func:`thread_lane_report`.

Off (:func:`lanes_enabled` false: the ``THREAD_LANES_ENABLED`` setting, or an
in-memory database): :func:`open_thread_lane` returns ``None`` and every
function given ``None`` keeps today's behaviour, the shared thread.

Lanes, the executor registry and the open set are read and written on the
event loop's thread only (asgiref writes ``context_to_thread_executor`` there).
"""

import asyncio
import contextvars
import logging
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from time import monotonic
from typing import Any

from asgiref.sync import SyncToAsync, ThreadSensitiveContext
from django.conf import settings
from django.db import connections

from twicc.db_connections import close_if_broken
from twicc.logging_context import current_provider
from twicc.sync_diagnostics import log_slow

logger = logging.getLogger(__name__)

THREAD_NAME_PREFIX = "twicc-lane-"


def _in_memory_database() -> bool:
    """Whether the default database is in memory (the test database). Overridden by lane tests."""
    return connections["default"].is_in_memory_db()


def lanes_enabled() -> bool:
    """Lanes are on when the setting allows them and the database is a file.

    Read at call time. A shared-cache in-memory SQLite gives "database table is
    locked" to a second thread: no lanes there, whatever the setting.
    """
    if not settings.THREAD_LANES_ENABLED:
        return False
    return not _in_memory_database()


@dataclass(slots=True)
class ThreadLaneStats:
    """Counters of one lane. ``calls`` is written by the submitting thread, the rest by the lane thread."""

    calls: int = 0
    queue_ms: float = 0.0
    run_ms: float = 0.0
    max_queue_ms: float = 0.0
    max_run_ms: float = 0.0


def _lane_thread_initializer() -> None:
    """Run on each new lane thread before its first call. A no-op: the test hook."""


def _run_lane_thread_initializer() -> None:
    # Looks the hook up at call time, so a test can replace the module global.
    _lane_thread_initializer()


class ThreadLaneExecutor(ThreadPoolExecutor):
    """The single-thread executor of one lane: each call is measured, then a broken connection is closed.

    The slow-call logs carry the provider of the submitting task: they run on
    the lane thread outside the call's own context.

    It references its stats, never its lane: asgiref keys executors by the lane
    in a ``WeakKeyDictionary``, which must not be kept alive by its value.
    """

    def __init__(self, name: str, stats: ThreadLaneStats) -> None:
        super().__init__(
            max_workers=1,
            thread_name_prefix=f"{THREAD_NAME_PREFIX}{name}",
            initializer=_run_lane_thread_initializer,
        )
        self.lane_name = name
        self.stats = stats

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future:
        stats = self.stats
        name = self.lane_name
        submitted = monotonic()
        stats.calls += 1
        # Read on the submitting (loop) thread, in the calling task's context.
        provider = current_provider.get()

        def run() -> Any:
            started = monotonic()
            queue_ms = (started - submitted) * 1000
            stats.queue_ms += queue_ms
            stats.max_queue_ms = max(stats.max_queue_ms, queue_ms)
            log_slow("lane_queue", queue_ms, lane=name, provider=provider)
            try:
                return fn(*args, **kwargs)
            finally:
                run_ms = (monotonic() - started) * 1000
                stats.run_ms += run_ms
                stats.max_run_ms = max(stats.max_run_ms, run_ms)
                try:
                    close_if_broken()
                except Exception:
                    logger.exception("Thread lane %s: closing a broken connection failed", name)
                log_slow("lane_run", run_ms, lane=name, provider=provider)

        return super().submit(run)


class ThreadLane(ThreadSensitiveContext):
    """One lane: the object asgiref keys its executor by. Its name is not unique."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name
        self.stats = ThreadLaneStats()
        self.closed = False
        self.opened_at = monotonic()

    def __repr__(self) -> str:
        state = "closed" if self.closed else "open"
        return f"<ThreadLane {self.name!r} {state}>"


# The open lanes, in opening order (a dict used as an ordered set). Strong
# references: a lane nobody closes stays listed by ``thread_lane_report``.
_open_lanes: dict[ThreadLane, None] = {}

# The join threads of closed lanes, until each ends (see ``wait_closed_lanes``).
_join_threads: set[threading.Thread] = set()
_join_lock = threading.Lock()

# Functions that reset module-level lanes between tests (see ``run_test_resets``).
_test_resets: list[Callable[[], None]] = []


def open_thread_lane(name: str) -> ThreadLane | None:
    """Open a lane named ``name``; ``None`` when lanes are off. No thread exists before the first call."""
    if not lanes_enabled():
        return None
    lane = ThreadLane(name)
    SyncToAsync.context_to_thread_executor[lane] = ThreadLaneExecutor(name, lane.stats)
    _open_lanes[lane] = None
    return lane


def enter_thread_lane(lane: ThreadLane | None) -> None:
    """Make the current task, and every task it creates afterwards, use ``lane``.

    The context is not reset: call it only in a task that is the root's own body
    and ends with the root. ``None`` does nothing.
    """
    if lane is None:
        return
    SyncToAsync.thread_sensitive_context.set(lane)


def spawn_in_thread_lane[T](
    lane: ThreadLane | None,
    coroutine: Coroutine[Any, Any, T],
    *,
    name: str | None = None,
    fresh: bool = False,
) -> asyncio.Task[T]:
    """Run ``coroutine`` as a task that uses ``lane``.

    The task gets its own copy of the current context (an empty context with
    ``fresh=True``): a shared one would leak other contextvars between tasks.
    ``None`` makes a plain task. A closed lane gets a warning, and the task runs
    in a new lane of the same name, closed when it ends: a new root, not an orphan.
    """
    if lane is not None and lane.closed:
        logger.warning(
            "Thread lane %s is closed: task %s runs in a new lane of the same name",
            lane.name, name or coroutine.cr_code.co_qualname,
        )
        return thread_lane_task(lane.name, coroutine, task_name=name, fresh=fresh)
    context = contextvars.Context() if fresh else contextvars.copy_context()
    if lane is not None:
        context.run(SyncToAsync.thread_sensitive_context.set, lane)
    return asyncio.create_task(coroutine, name=name, context=context)


async def await_like_direct[T](task: asyncio.Task[T]) -> T:
    """Await ``task`` as if its coroutine were awaited directly.

    Its result or exception is the caller's. A cancellation of the caller
    cancels the task and waits for it to end before it propagates.

    ``await task`` already forwards a cancellation of the caller to the task
    and returns its outcome, as a direct await does. The ``except`` branch runs
    when the task ended cancelled, or when the caller is cancelled after the
    task ended but before the caller resumed (the result is dropped, as the
    caller's cancellation wins). The wait loop is defensive: in both cases the
    task is already done.
    """
    try:
        return await task
    except asyncio.CancelledError:
        task.cancel()
        while not task.done():
            try:
                await asyncio.wait([task])
            except asyncio.CancelledError:
                task.cancel()
        raise


async def run_in_thread_lane[T](lane: ThreadLane | None, coroutine: Coroutine[Any, Any, T]) -> T:
    """Await ``coroutine`` in ``lane``, with the semantics of a direct ``await``. ``None``: a direct await."""
    if lane is None:
        return await coroutine
    return await await_like_direct(spawn_in_thread_lane(lane, coroutine))


def close_thread_lane(lane: ThreadLane | None) -> None:
    """Close ``lane`` without blocking the loop. Idempotent; ``None`` does nothing. Loop thread only.

    Its executor leaves asgiref's registry at once. A lane that ran no call has
    no thread (the executor starts it at the first submit): its executor shuts
    down inline. Otherwise a join thread closes the lane thread's connections,
    after the calls already queued, and ends the thread. A task still running
    in the lane gets asgiref's own executor at its next call (an orphan, see
    ``thread_lane_report``).
    """
    if lane is None or lane.closed:
        return
    lane.closed = True
    _open_lanes.pop(lane, None)
    executor = SyncToAsync.context_to_thread_executor.pop(lane, None)
    if executor is None:
        return
    if lane.stats.calls == 0:
        # Every WebSocket connection and /mcp request opens a lane; most close
        # it idle. No thread to join, no connection to close: no join thread.
        executor.shutdown(wait=False)
        return
    join_thread = threading.Thread(
        target=_join_lane_executor,
        args=(executor, lane.name),
        name=f"twicc-close-lane-{lane.name}",
        daemon=True,
    )
    with _join_lock:
        _join_threads.add(join_thread)
    join_thread.start()


def _join_lane_executor(executor: ThreadPoolExecutor, name: str) -> None:
    try:
        # Runs on the lane thread, after the calls already queued. Lane
        # maintenance, not a caller's call: submitted past the measuring
        # ``ThreadLaneExecutor.submit``, it stays out of the lane stats and of
        # the slow-call logs (it would show there with no provider).
        ThreadPoolExecutor.submit(executor, connections.close_all)
        executor.shutdown(wait=True)
    except Exception:
        logger.exception("Thread lane %s: close failed", name)
    finally:
        with _join_lock:
            _join_threads.discard(threading.current_thread())


def wait_closed_lanes(timeout: float) -> bool:
    """Wait up to ``timeout`` seconds for the closed lanes' threads to end. For tests and shutdown diagnostics."""
    deadline = monotonic() + timeout
    while True:
        with _join_lock:
            pending = list(_join_threads)
        if not pending:
            return True
        for join_thread in pending:
            remaining = deadline - monotonic()
            if remaining <= 0:
                return False
            join_thread.join(remaining)


def thread_lane_task[T](
    name: str | None,
    coroutine: Coroutine[Any, Any, T],
    *,
    task_name: str | None = None,
    fresh: bool = False,
) -> asyncio.Task[T]:
    """Run ``coroutine`` as a task in a new lane, closed when it ends.

    ``name=None`` names the lane after the coroutine's qualified name. The task
    runs ``coroutine`` itself (``task.get_coro()`` is it).
    """
    lane = open_thread_lane(name or coroutine.cr_code.co_qualname)
    try:
        task = spawn_in_thread_lane(lane, coroutine, name=task_name, fresh=fresh)
    except BaseException:
        # No task owns the lane (no running loop, not a coroutine): close it here.
        close_thread_lane(lane)
        raise
    if lane is not None:
        task.add_done_callback(lambda _task: close_thread_lane(lane))
    return task


def thread_lane_report() -> dict:
    """The open lanes with their counters, and the names of the orphans. Loop thread only.

    An orphan is an executor asgiref created for a closed lane: a task that
    outlived its lane and made a call since. Each one should have its own lane.
    """
    now = monotonic()
    lanes = [
        {
            "name": lane.name,
            "age_s": round(now - lane.opened_at, 1),
            "calls": lane.stats.calls,
            "queue_ms": round(lane.stats.queue_ms, 1),
            "run_ms": round(lane.stats.run_ms, 1),
            "max_queue_ms": round(lane.stats.max_queue_ms, 1),
            "max_run_ms": round(lane.stats.max_run_ms, 1),
        }
        for lane in _open_lanes
    ]
    orphans = [
        context.name
        for context in list(SyncToAsync.context_to_thread_executor.keys())
        if isinstance(context, ThreadLane) and context.closed
    ]
    return {"lanes": lanes, "orphans": orphans}


def register_test_reset(function: Callable[[], None]) -> Callable[[], None]:
    """Register ``function`` to reset a module-level lane between tests (the ``lane_db`` teardown)."""
    if function not in _test_resets:
        _test_resets.append(function)
    return function


def run_test_resets() -> None:
    """Run the registered test resets. For the ``lane_db`` fixture only."""
    for function in _test_resets:
        function()
