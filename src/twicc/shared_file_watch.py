"""One ``watchfiles`` watch for the directories TwiCC watches all the time.

Each directory watcher used its own ``watchfiles.awatch``. Every ``awatch`` keeps a worker
thread in Rust code that sleeps ``step`` (50 ms by default) and then takes the GIL to check signals and
its stop event, even when nothing changes: about 25 wakeups and 80-110 ms of CPU per minute
for each directory, plus GIL handoffs with the event loop.

At startup, :func:`start_shared_watch` starts ONE ``awatch`` over the directories that exist
then (the session sources of the enabled providers, the Claude plans, the artifacts, the CLI
drop requests, the hybrid hooks). :func:`watch_directory` is the drop-in replacement of
``awatch(directory, ...)`` for the watchers: a declared directory gets its changes from the
shared watch; any other one (created later, a provider enabled at runtime, a test) gets its
own ``awatch``, exactly as before.

What the shared watch keeps from ``awatch``:

- the ``awatch`` default ``debounce``; ``step`` is :data:`WATCH_STEP_MS` for the shared watch and
  for each directory's own ``awatch``;
- each subscriber's ``watch_filter`` (``DefaultFilter`` by default), applied to its own paths;
- a batch is a ``set`` of ``(Change, path)``; batches that arrive while the subscriber is busy
  are merged into one set, as the Rust watcher merges the changes it collects between two calls;
- ``stop_event`` ends the iteration; a cancellation while waiting sets the ``stop_event``;
- an error of the shared watch (the OS watch limit reached while adding a new subdirectory,
  ...) does not stop the watchers: each subscriber goes on with its own ``awatch``, which
  raises its own error if its directory cannot be watched. They rebuild in the declared order
  (small directories first). Two limits, only after such an error: at the OS watch limit, the
  LAST directories to rebuild (the largest trees) can fail instead of the one that grew (the
  error does not tell which directory caused it); and the changes recorded since the last
  batch (one to two ``step``, up to ``debounce`` during a burst) plus those made during the rebuild are
  lost, as the Rust watcher drops them with the error.

One difference: the Rust watcher returns a batch once its set of changes stops growing for one
``step``, or after ``debounce``. A burst of NEW distinct paths under one directory (an agent
writing many artifact files) therefore delays the other directories' batches, up to
``debounce``. Inside one directory, this already happened.

Arming: the Rust watcher exists, and records every change, as soon as ``awatch`` starts
running. :func:`start_shared_watch` returns only then, so a watcher that subscribes after it
misses nothing it would have seen with its own ``awatch``.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Callable, Iterable
from pathlib import Path

from watchfiles import Change, DefaultFilter, awatch

from twicc.thread_lanes import thread_lane_task

logger = logging.getLogger(__name__)

# The Rust loop wakes up once per ``step``, even when nothing changes, to take the GIL and check
# its stop event; a batch also needs one quiet ``step`` to close. 100 ms (the default is 50) halves
# those idle wake-ups (about 44 ms of CPU per minute) and gives fewer, larger live slices under
# load, for about 75 ms more latency per change (one to two steps: 100-200 ms instead of 50-100).
WATCH_STEP_MS = 100

FileChange = tuple[Change, str]
WatchFilter = Callable[[Change, str], bool] | None

_DEFAULT_FILTER = object()


class _Subscriber:
    """The changes of one directory, waiting for its watcher to take them."""

    def __init__(self, root: str, watch_filter: WatchFilter):
        self.declared = root
        # A watched directory can be a symlink (a worktree's ``artifacts``). inotify reports the
        # changes under the given path, FSEvents (macOS) under the resolved one: accept both.
        self.roots = tuple(dict.fromkeys((root, os.path.realpath(root))))
        self.prefixes = tuple(path if path.endswith(os.sep) else path + os.sep for path in self.roots)
        self.watch_filter = watch_filter
        self.pending: set[FileChange] = set()
        self.ready = asyncio.Event()
        self.ended = False
        self.failure: BaseException | None = None

    def offer(self, changes: set[FileChange]) -> None:
        mine = {
            change for change in changes
            if (change[1] in self.roots or change[1].startswith(self.prefixes))
            and (self.watch_filter is None or self.watch_filter(change[0], change[1]))
        }
        if mine:
            self.pending |= mine
            self.ready.set()

    def end(self, failure: BaseException | None) -> None:
        self.ended = True
        self.failure = failure
        self.ready.set()


class SharedWatch:
    """One ``awatch`` over fixed directories, dispatching each change to its directory's subscribers."""

    def __init__(self, roots: Iterable[Path | str]):
        self.roots: tuple[str, ...] = tuple(dict.fromkeys(str(root) for root in roots))
        self._subscribers: set[_Subscriber] = set()
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None
        self.running = False

    def covers(self, root: str) -> bool:
        return self.running and root in self.roots

    async def start(self) -> None:
        """Start the watch; return once the Rust watcher records changes."""
        # No timeout (0): without a change, the thread never comes back to the event loop. The stop
        # needs none, the Rust loop checks the stop event at each step.
        changes = awatch(*self.roots, watch_filter=None, stop_event=self._stop, rust_timeout=0,
                         step=WATCH_STEP_MS)
        # ``awatch`` creates its Rust watcher before its first ``await``: once this first
        # step has run, every later change is recorded.
        first = asyncio.ensure_future(anext(changes))
        await asyncio.sleep(0)
        if first.done():
            first.result()  # a construction error (missing directory, watch limit) is raised here
        self.running = True
        # A process-wide dispatcher: its own lane, not the caller's.
        self._task = thread_lane_task("shared-file-watch", self._run(changes, first), task_name="twicc-shared-file-watch")

    async def _run(self, changes: AsyncIterator[set[FileChange]], first: asyncio.Future) -> None:
        failure = None
        try:
            batch = await first
            while True:
                for subscriber in tuple(self._subscribers):
                    subscriber.offer(batch)
                batch = await anext(changes)
        except StopAsyncIteration:
            pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — handed to every subscriber, as each awatch raised its own
            failure = exc
            logger.exception("Shared file watch failed")
        finally:
            self.running = False
            # In the declared order: after a failure, the watchers resume, and build their own
            # watch, in this order (start_shared_watch's caller lists the small directories first).
            order = {root: index for index, root in enumerate(self.roots)}
            for subscriber in sorted(self._subscribers, key=lambda subscriber: order[subscriber.declared]):
                subscriber.end(failure)
            await changes.aclose()

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)

    def subscribe(self, root: str, watch_filter: WatchFilter) -> _Subscriber:
        subscriber = _Subscriber(root, watch_filter)
        self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: _Subscriber) -> None:
        self._subscribers.discard(subscriber)


_shared: SharedWatch | None = None


async def start_shared_watch(roots: Iterable[Path | str]) -> SharedWatch | None:
    """Start the process's shared watch over the existing ``roots``; ``None`` when it cannot run.

    A failure only logs: every watcher then uses its own ``awatch``, as before.
    """
    global _shared
    existing = [root for root in roots if Path(root).is_dir()]
    if not existing:
        return None
    shared = SharedWatch(existing)
    try:
        await shared.start()
    except Exception:  # noqa: BLE001
        logger.exception("Shared file watch could not start; each watcher uses its own")
        return None
    _shared = shared
    logger.info("Shared file watch on %d directories", len(shared.roots))
    return shared


async def stop_shared_watch() -> None:
    global _shared
    shared, _shared = _shared, None
    if shared is not None:
        await shared.stop()


async def _wait(subscriber: _Subscriber, stop_event) -> None:
    if stop_event is None:
        await subscriber.ready.wait()
        return
    ready = asyncio.ensure_future(subscriber.ready.wait())
    stopped = asyncio.ensure_future(stop_event.wait())
    try:
        await asyncio.wait((ready, stopped), return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (ready, stopped):
            if not task.done():
                task.cancel()


async def watch_directory(
    directory: Path | str, *, stop_event=None, watch_filter: WatchFilter = _DEFAULT_FILTER,  # type: ignore[assignment]
) -> AsyncIterator[set[FileChange]]:
    """``awatch(directory, stop_event=..., watch_filter=...)``, through the shared watch when it covers it."""
    if watch_filter is _DEFAULT_FILTER:
        watch_filter = DefaultFilter()
    root = str(directory)
    shared = _shared
    if shared is not None and shared.covers(root):
        subscriber = shared.subscribe(root, watch_filter)
        try:
            while True:
                if stop_event is not None and stop_event.is_set():
                    return
                if subscriber.pending:
                    batch, subscriber.pending = subscriber.pending, set()
                    subscriber.ready.clear()
                    yield batch
                    continue
                if subscriber.ended:
                    if subscriber.failure is None:
                        return  # the shared watch stopped: the backend shuts down
                    break  # the shared watch failed: go on with this directory's own watch
                try:
                    await _wait(subscriber, stop_event)
                except asyncio.CancelledError:
                    if stop_event is not None:
                        stop_event.set()  # as awatch does
                    raise
        finally:
            shared.unsubscribe(subscriber)
        logger.warning("Shared file watch failed: %s goes on with its own watch", root)
    async for changes in awatch(directory, stop_event=stop_event, watch_filter=watch_filter, step=WATCH_STEP_MS):
        yield changes
