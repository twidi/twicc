"""Wait until a task is queued on an ``asyncio.Lock``, instead of sleeping long enough for it to get there."""

import asyncio
from collections.abc import Callable


async def until_queued(lock: asyncio.Lock, *, unless: Callable[[], object] = lambda: False, timeout: float = 5.0) -> None:
    """Return once a task waits for ``lock``.

    A task queued on a lock stays there until the holder releases it, so the state
    the caller checks next is settled. ``unless`` ends the wait for a task that went
    on without queuing (it is done, or its effect is visible): the caller's own
    assertion then fails at once, not after ``timeout``.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    # ``Lock`` keeps one future per suspended ``acquire`` in ``_waiters``; there is no public view of it.
    while not (lock._waiters or unless()):
        if loop.time() > deadline:
            raise AssertionError("no task queued on the lock")
        await asyncio.sleep(0.001)
