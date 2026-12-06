"""A clock that jumps over every wait of the event loop: a timer fires when it is next, not after a real delay.

Code that paces itself reads ``time.monotonic()`` or ``time.time()`` and arms loop timers (``asyncio.sleep``,
``asyncio.timeout``, ``loop.call_later``). On the real clock, a test of that code waits for every delay and its
bounds race the load of the machine. Here both clocks are one :class:`VirtualClock`, and the loop moves it:

- each turn of the loop takes one microsecond, whatever CPU time its callbacks use: the time never stands
  still, so a code that waits for "a little later" always gets there, and a poll that never ends reaches its guard;
- the loop has only timers left: the clock jumps to the next one, at once;
- a thread works for the loop (``run_in_executor``, so ``sync_to_async`` and ``asyncio.to_thread`` too): the
  clock follows the real time, so a guard around a thread that never returns still fires.

The order of the timers and the delays between them are the real ones: a wait of 0.3 s measures 0.3 s, plus the
microseconds of the turns that ran.

A wait that the real clock makes too long for a test costs nothing here. So a scenario has the time limit of a
test (``SCENARIO_LIMIT_SECONDS``, on the virtual clock): a code that waits two minutes where it must answer at
once still fails its test.

Install the clock in place of the ``time`` module of the code under test
(``monkeypatch.setattr(module, 'time', clock)``), read the same clock in the test, and run the scenario with
:meth:`VirtualClock.run`. Every other ``time`` attribute falls through to the real module.

Not for a scenario that waits for a subprocess, a socket or a thread that reports outside ``run_in_executor``:
the loop cannot tell that work is in flight, and jumps to the next timer.
"""

import asyncio
from collections.abc import Coroutine
import time

# The time one turn of the loop takes: far above the float resolution of a clock value, far below any delay
# a test measures.
TURN_SECONDS = 1e-6
# The ``timeout`` of a test in ``pyproject.toml``: what ends a scenario that waits too long on the real clock.
SCENARIO_LIMIT_SECONDS = 120.0


class VirtualClock:
    """The wall clock and the monotonic clock of one scenario, both moved by the loop that runs it."""

    def __init__(self) -> None:
        self._wall = time.time()
        self._monotonic = time.monotonic()
        self._elapsed = 0.0

    def time(self) -> float:
        return self._wall + self._elapsed

    def monotonic(self) -> float:
        return self._monotonic + self._elapsed

    def advance(self, seconds: float) -> None:
        self._elapsed += seconds

    def run[T](self, main: Coroutine[object, object, T], *, limit: float | None = SCENARIO_LIMIT_SECONDS) -> T:
        """``asyncio.run(main)`` on a loop that follows this clock.

        ``TimeoutError`` when the scenario lasts more than *limit* seconds of this clock (``None``: no limit).
        """

        async def bounded() -> T:
            async with asyncio.timeout(limit):
                return await main

        with asyncio.Runner(loop_factory=lambda: _VirtualClockLoop(self)) as runner:
            return runner.run(bounded())

    def __getattr__(self, name: str) -> object:
        return getattr(time, name)


class _VirtualClockLoop(asyncio.SelectorEventLoop):
    """An event loop whose waits for a timer move the clock instead of blocking."""

    def __init__(self, clock: VirtualClock) -> None:
        super().__init__()
        self._clock = clock
        self._thread_work = 0
        wait_for_io = self._selector.select

        def select(timeout: float | None = None) -> list:
            if timeout is None or self._thread_work:
                # Only a thread (or a file descriptor) can wake the loop before its next timer: the time
                # passes for real until then.
                started = time.monotonic()
                events = wait_for_io(timeout)
                clock.advance(time.monotonic() - started)
                return events
            events = wait_for_io(0)
            clock.advance(TURN_SECONDS if events else timeout + TURN_SECONDS)
            return events

        self._selector.select = select

    def time(self) -> float:
        return self._clock.monotonic()

    def run_in_executor(self, executor, func, *args):
        future = super().run_in_executor(executor, func, *args)
        self._thread_work += 1
        future.add_done_callback(self._thread_work_done)
        return future

    def _thread_work_done(self, _future: asyncio.Future) -> None:
        self._thread_work -= 1

    async def shutdown_default_executor(self, timeout: float | None = None) -> None:
        # The join of the executor threads runs in a thread, under a timer: it is thread work too.
        self._thread_work += 1
        try:
            await super().shutdown_default_executor(timeout)
        finally:
            self._thread_work -= 1
