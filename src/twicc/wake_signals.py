"""Wait for the first of several signals with one future, not one task per signal.

``asyncio.wait`` on ``event.wait()`` coroutines wraps each in a task: three tasks for a wait on three
signals, each with its first step, its done callbacks, its cancellation step and the gather that collects
it. The long-running loops that wait on several signals at every turn (background compute, content
maintenance, launcher lookups) use :func:`wait_any` instead: one future, resolved by the first signal.

A signal is a :class:`WakeEvent` or a :class:`WakeQueue` (an ``asyncio.Event`` / ``asyncio.Queue`` that also
resolves the futures watching it), or any ``asyncio.Future``. A plain ``asyncio.Event`` still works: it gets
its own task, as before.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable


class _Watched:
    """Futures that the next change of their signal resolves."""

    __slots__ = ()

    def _watch(self, waiter: asyncio.Future) -> None:
        self._watchers.append(waiter)

    def _unwatch(self, waiter: asyncio.Future) -> None:
        try:
            self._watchers.remove(waiter)
        except ValueError:
            pass  # Already resolved by this signal.

    def _wake_watchers(self) -> None:
        watchers, self._watchers = self._watchers, []
        for waiter in watchers:
            if not waiter.done():
                waiter.set_result(None)


class WakeEvent(_Watched, asyncio.Event):
    """An ``asyncio.Event`` that :func:`wait_any` waits on without a task. Same thread rule: its loop only."""

    def __init__(self) -> None:
        super().__init__()
        self._watchers: list[asyncio.Future] = []

    def ready(self) -> bool:
        return self.is_set()

    def set(self) -> None:
        super().set()
        self._wake_watchers()


class WakeQueue(_Watched, asyncio.Queue):
    """An ``asyncio.Queue`` that :func:`wait_any` waits on, without a task, until it holds an item.

    The wait takes no item: the caller reads the queue itself after the wait, in order.
    """

    def __init__(self, maxsize: int = 0) -> None:
        super().__init__(maxsize)
        self._watchers: list[asyncio.Future] = []

    def ready(self) -> bool:
        return not self.empty()

    def put_nowait(self, item) -> None:
        # ``Queue.put`` ends with ``put_nowait`` too.
        super().put_nowait(item)
        self._wake_watchers()


def _ready(source) -> bool:
    if isinstance(source, _Watched):
        return source.ready()
    if isinstance(source, asyncio.Future):
        return source.done()
    return source.is_set()


def _release(waiter: asyncio.Future) -> None:
    if not waiter.done():
        waiter.set_result(None)


async def wait_any(sources: Iterable, timeout: float | None = None) -> None:
    """Return once a source is ready (event set, queue not empty, future done) or after ``timeout`` seconds.

    Returns after one pass of the event loop when a source is already ready, as a wait on tasks did: a loop
    that waits again at once never holds the event loop. A cancellation leaves nothing behind (no timer, no
    watcher, no task). Raises nothing of the sources: the caller reads their state after the wait.
    """
    sources = tuple(sources)
    if any(_ready(source) for source in sources):
        await asyncio.sleep(0)
        return
    loop = asyncio.get_running_loop()
    waiter = loop.create_future()
    watched, futures, fallbacks = [], [], []

    def release(_done) -> None:
        _release(waiter)

    for source in sources:
        if isinstance(source, _Watched):
            source._watch(waiter)
            watched.append(source)
        elif isinstance(source, asyncio.Future):
            source.add_done_callback(release)
            futures.append(source)
        else:
            # A plain ``asyncio.Event``: its ``wait()`` needs a task.
            task = loop.create_task(source.wait())
            task.add_done_callback(release)
            fallbacks.append(task)
    timer = loop.call_later(timeout, _release, waiter) if timeout is not None else None
    try:
        await waiter
    finally:
        if timer is not None:
            timer.cancel()
        for source in watched:
            source._unwatch(waiter)
        for future in futures:
            future.remove_done_callback(release)
        for task in fallbacks:
            task.cancel()
        if fallbacks:
            await asyncio.gather(*fallbacks, return_exceptions=True)
