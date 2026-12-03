"""Periodic waits that share their event-loop wake-ups.

Each periodic task of the server (heartbeat, MCP events supervisor, dev manifest watchers, flush tasks…)
used to sleep its period from the end of its last tick: each one woke the event loop on its own clock.
Here a tick falls on the multiples of the task's period on the loop's monotonic clock. asyncio runs every
timer due at the same instant in one loop iteration, so the tasks whose periods divide each other (5, 10,
30 s) wake the loop once per shared instant instead of once each.

A task keeps its period: between two ticks, exactly the period (it no longer drifts by the time a tick
takes). Only the first tick comes sooner, within one period of the start.
"""

from __future__ import annotations

import asyncio
import math


def next_tick(period: float, now: float) -> float:
    """The first multiple of ``period`` after ``now``."""
    return (math.floor(now / period) + 1) * period


async def sleep_until_tick(period: float) -> None:
    """Sleep until the next multiple of ``period`` on the running loop's clock."""
    loop = asyncio.get_running_loop()
    waiter = loop.create_future()
    handle = loop.call_at(next_tick(period, loop.time()), _release, waiter)
    try:
        await waiter
    finally:
        handle.cancel()


async def stopped_before_tick(stop_event: asyncio.Event, period: float) -> bool:
    """Wait for the next tick of ``period`` or for ``stop_event``: ``True`` when it is set (before or at the tick)."""
    if stop_event.is_set():
        return True
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout_at(next_tick(period, loop.time())):
            await stop_event.wait()
    except TimeoutError:
        return stop_event.is_set()
    return True


def _release(waiter: asyncio.Future) -> None:
    if not waiter.done():
        waiter.set_result(None)
