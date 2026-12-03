"""Clocks that a test moves forward: a source-age deadline passes when the test says so, not after a real wait.

A compute coordinator computes a source-age deadline (30 s after the source's last change) from the wall clock,
then waits for it on the event-loop clock. A test that dates a change 28.5 s in the past races the real clock
against everything that runs before its check: the worker start, the DB reads, a loaded machine. Here the wall
clock stands still, the loop clock runs with real time (threads, pipes and the worker process still do real
work), and :meth:`ShiftedClock.advance` moves both forward by the same amount at once.

Install the clock in place of the ``time`` module of the coordinator under test
(``monkeypatch.setattr(module, 'time', clock)``) and run the scenario with :func:`run_shifted`.
"""

import asyncio
from collections.abc import Coroutine
import time


class ShiftedClock:
    """A frozen wall clock and the real monotonic clock, both shifted by :meth:`advance`."""

    def __init__(self) -> None:
        self.wall = time.time()
        self.offset = 0.0

    def time(self) -> float:
        return self.wall + self.offset

    def monotonic(self) -> float:
        return time.monotonic() + self.offset

    def advance(self, seconds: float) -> None:
        self.offset += seconds


class _ShiftedLoop(asyncio.SelectorEventLoop):
    """An event loop whose timers follow :meth:`ShiftedClock.monotonic`: an advance makes past-due timers fire."""

    def __init__(self, clock: ShiftedClock) -> None:
        super().__init__()
        self._clock = clock

    def time(self) -> float:
        return self._clock.monotonic()


def run_shifted[T](main: Coroutine[object, object, T], clock: ShiftedClock) -> T:
    """``asyncio.run(main)`` on a loop that follows ``clock``."""
    with asyncio.Runner(loop_factory=lambda: _ShiftedLoop(clock)) as runner:
        return runner.run(main)
