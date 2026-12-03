"""Periodic tasks share their event-loop wake-ups: their ticks fall on the multiples of their periods.

The wake-up counts come from a virtual-time event loop: its clock jumps over each sleep of the selector, and
each sleep with a timeout counts as one wake-up. No real time passes; the counts are exact.
"""

import asyncio
import itertools
import selectors

import pytest

from twicc.periodic_ticks import next_tick, sleep_until_tick, stopped_before_tick


class _VirtualSelector(selectors.DefaultSelector):
    def __init__(self):
        super().__init__()
        self.now = 1000.37  # Not on any grid: a server starts at any instant.
        self.wakeups = 0

    def select(self, timeout=None):
        if timeout is None or timeout > 0:
            assert timeout is not None, "the loop would sleep forever"
            self.wakeups += 1
            self.now += timeout
        return super().select(0)


class _VirtualLoop(asyncio.SelectorEventLoop):
    def __init__(self):
        self.virtual = _VirtualSelector()
        super().__init__(self.virtual)

    def time(self):
        return self.virtual.now


def _run_virtual(main):
    loop = _VirtualLoop()
    try:
        result = loop.run_until_complete(main())
    finally:
        loop.close()
    return result, loop.virtual.wakeups


# The periods of the server's always-on periodic tasks: heartbeat and MCP events supervisor (5 s), dev tips and
# help watchers and token flush (10 s), share views, artifact denials, shared-thread check, quota warm-up (30 s),
# status pages of two providers (120 s).
PERIODS = (5, 5, 10, 10, 10, 30, 30, 30, 30, 120, 120)
DURATION = 600


def _count(wait_once):
    """Wake-ups for ``DURATION`` virtual seconds of every task of ``PERIODS``, each started at its own instant."""
    ticks = []

    async def periodic(index, period, end):
        await asyncio.sleep(0.013 * (index + 1))  # The tasks start one after the other.
        loop = asyncio.get_running_loop()
        while loop.time() < end:
            await wait_once(period)
            ticks.append(period)

    async def main():
        end = asyncio.get_running_loop().time() + DURATION
        await asyncio.gather(*(periodic(index, period, end) for index, period in enumerate(PERIODS)))

    _, wakeups = _run_virtual(main)
    return wakeups, ticks


def test_aligned_ticks_wake_the_loop_once_per_shared_instant():
    aligned, ticks = _count(sleep_until_tick)
    drifting, drifting_ticks = _count(asyncio.sleep)
    # Each task keeps its rate: as many ticks either way (give or take the last one of each task).
    assert abs(len(ticks) - len(drifting_ticks)) <= len(PERIODS)
    # One wake-up per multiple of 5 s, plus the staggered starts and the last tick of each period past the end,
    # instead of one per tick of each task.
    assert aligned <= DURATION / 5 + len(PERIODS) + len(set(PERIODS))
    assert drifting >= len(drifting_ticks)
    print(f"wake-ups for {DURATION} s: {drifting} drifting, {aligned} aligned")


def test_the_stop_wait_shares_the_same_ticks():
    async def wait_once(period, stop=asyncio.Event()):
        assert await stopped_before_tick(stop, period) is False

    aligned, _ = _count(wait_once)
    assert aligned <= DURATION / 5 + len(PERIODS) + len(set(PERIODS))


def test_a_tick_is_the_next_multiple_of_the_period():
    assert next_tick(5, 12.3) == 15
    assert next_tick(5, 15) == 20  # Strictly after: a task that ticks on time does not tick twice.
    assert next_tick(10, 12) == 20
    assert next_tick(30, 29.99) == 30


def test_ticks_after_the_first_are_one_period_apart_whatever_the_tick_takes():
    instants = []

    async def main():
        loop = asyncio.get_running_loop()
        for _ in range(4):
            await sleep_until_tick(5)
            instants.append(loop.time())
            await asyncio.sleep(0.7)  # The work of a tick does not push the next one back.

    _run_virtual(main)
    assert [round(b - a, 6) for a, b in itertools.pairwise(instants)] == [5, 5, 5]
    assert instants[0] - 1000.37 <= 5


def test_the_stop_ends_the_wait_before_the_tick():
    async def main():
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        start = loop.time()
        loop.call_later(1, stop.set)
        assert await stopped_before_tick(stop, 30) is True
        assert loop.time() - start == pytest.approx(1)
        assert await stopped_before_tick(stop, 30) is True  # Already set: no wait.
        assert loop.time() - start == pytest.approx(1)

    _run_virtual(main)


def test_a_cancelled_wait_leaves_no_timer():
    async def main():
        loop = asyncio.get_running_loop()
        for wait in (lambda: sleep_until_tick(5), lambda: stopped_before_tick(asyncio.Event(), 5)):
            task = asyncio.ensure_future(wait())
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not [handle for handle in loop._scheduled if not handle.cancelled()]

    _run_virtual(main)


# --- The server's periodic tasks use the shared ticks, with their own period. ---------------------------------

def _record_stop_waits(monkeypatch, module):
    periods = []

    async def stopped(stop_event, period):
        periods.append(period)
        stop_event.set()  # The loop stops after its first wait.
        return True

    monkeypatch.setattr(module, "stopped_before_tick", stopped)
    return periods


def _stop_wait_loops():
    from twicc import db_connections, quota_wakeup_task
    from twicc.artifacts import denial_tracking
    from twicc.auth import tokens
    from twicc.share import view_tracking
    return [
        (tokens, "LAST_USED_FLUSH_INTERVAL", tokens.start_last_used_flush_task),
        (view_tracking, "_FLUSH_INTERVAL", view_tracking.start_share_view_flush_task),
        (denial_tracking, "_FLUSH_INTERVAL", denial_tracking.start_denial_flush_task),
        (db_connections, "SHARED_THREAD_CHECK_INTERVAL", db_connections.check_shared_thread_connection),
        (quota_wakeup_task, "_TICK_INTERVAL", quota_wakeup_task.start_quota_wakeup_task),
    ]


@pytest.mark.parametrize("index", range(5))
def test_the_flush_and_check_loops_wait_on_the_shared_ticks(monkeypatch, index):
    module, interval, loop = _stop_wait_loops()[index]
    periods = _record_stop_waits(monkeypatch, module)
    asyncio.run(loop(asyncio.Event()))
    assert periods == [getattr(module, interval)]


@pytest.mark.parametrize("module_name, task", [
    ("twicc.tips_manifest", "start_tips_watcher_task"),
    ("twicc.help_manifest", "start_help_watcher_task"),
])
def test_the_dev_manifest_watchers_wait_on_the_shared_ticks(monkeypatch, module_name, task):
    import importlib

    module = importlib.import_module(module_name)
    monkeypatch.setenv("TWICC_DEBUG", "1")
    periods = _record_stop_waits(monkeypatch, module)
    asyncio.run(getattr(module, task)(asyncio.Event()))
    assert periods == [10]


def test_the_status_page_loop_waits_on_the_shared_ticks(monkeypatch):
    from twicc.core.enums import Provider
    from twicc.providers import statuspage_task

    monkeypatch.setattr(statuspage_task, "_stop_events", {})
    checks = []

    async def check_once(provider, **kwargs):
        checks.append(provider)

    monkeypatch.setattr(statuspage_task, "check_once", check_once)
    periods = _record_stop_waits(monkeypatch, statuspage_task)
    asyncio.run(statuspage_task.start_statuspage_task(Provider.CLAUDE_CODE))
    assert checks == [Provider.CLAUDE_CODE] and periods == [statuspage_task.STATUSPAGE_INTERVAL]


def test_the_heartbeat_touches_its_file_on_each_shared_tick(monkeypatch):
    from twicc import heartbeat
    from twicc.paths import get_data_dir

    periods = []
    path = get_data_dir() / heartbeat.HEARTBEAT_FILENAME
    path.unlink(missing_ok=True)

    async def tick(period):
        assert path.exists()
        periods.append(period)
        if len(periods) == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(heartbeat, "sleep_until_tick", tick)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(heartbeat.heartbeat_loop())
    assert periods == [5, 5]
