"""One future waits on several signals: no task per signal, nothing left behind."""

import asyncio

import pytest

from twicc.wake_signals import WakeEvent, WakeQueue, wait_any


def run_counting_tasks(main):
    """Run ``main()`` and return its result with the names of the tasks created meanwhile (``main`` excluded)."""
    created = []

    async def counted():
        loop = asyncio.get_running_loop()

        def factory(loop, coro, **kwargs):
            created.append(getattr(coro, "__qualname__", type(coro).__name__))
            return asyncio.Task(coro, loop=loop, **kwargs)

        loop.set_task_factory(factory)
        try:
            return await main()
        finally:
            loop.set_task_factory(None)

    return asyncio.run(counted()), created


@pytest.mark.parametrize("signal", ["event", "queue", "future"])
def test_a_signal_ends_the_wait_without_any_task(signal):
    async def main():
        loop = asyncio.get_running_loop()
        event, queue, future = WakeEvent(), WakeQueue(), loop.create_future()
        trigger = {"event": event.set, "queue": lambda: queue.put_nowait("item"),
                   "future": lambda: future.set_result(None)}[signal]
        start = loop.time()
        loop.call_later(0.001, trigger)
        await wait_any((event, queue, future), timeout=5)
        assert loop.time() - start < 4
        assert event._watchers == [] and queue._watchers == []
        return event.is_set(), queue.qsize(), future.done()

    states, created = run_counting_tasks(main)
    assert created == []
    assert states == {"event": (True, 0, False), "queue": (False, 1, False), "future": (False, 0, True)}[signal]


def test_the_wait_takes_no_item_from_a_queue():
    async def main():
        queue = WakeQueue()
        asyncio.get_running_loop().call_later(0.001, lambda: (queue.put_nowait(1), queue.put_nowait(2)))
        await wait_any((queue,))
        await queue.put(3)  # ``put`` goes through ``put_nowait``.
        return [queue.get_nowait() for _ in range(queue.qsize())]

    assert asyncio.run(main()) == [1, 2, 3]


def test_the_timeout_ends_the_wait():
    async def main():
        loop = asyncio.get_running_loop()
        event = WakeEvent()
        start = loop.time()
        await wait_any((event,), timeout=0.02)
        assert loop.time() - start >= 0.015
        assert event._watchers == []
        assert not [handle for handle in loop._scheduled if not handle.cancelled()]

    asyncio.run(main())


def test_a_ready_signal_returns_after_one_loop_pass():
    """As the wait on tasks did: a loop that waits again at once still lets the event loop run."""
    async def main():
        loop = asyncio.get_running_loop()
        event, ran = WakeEvent(), []
        event.set()
        loop.call_soon(ran.append, True)
        await wait_any((event,))
        return list(ran)  # As it is when the wait returns.

    result, created = run_counting_tasks(main)
    assert result == [True] and created == []


def test_a_plain_event_still_works_with_its_own_task():
    async def main():
        event = asyncio.Event()
        asyncio.get_running_loop().call_later(0.001, event.set)
        await wait_any((event, WakeEvent()), timeout=5)
        return event.is_set()

    result, created = run_counting_tasks(main)
    assert result is True and created == ["Event.wait"]


def test_a_cancelled_wait_leaves_nothing_behind():
    async def main():
        loop = asyncio.get_running_loop()
        event, queue, future, plain = WakeEvent(), WakeQueue(), loop.create_future(), asyncio.Event()
        waiting = asyncio.ensure_future(wait_any((event, queue, future, plain), timeout=60))
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert event._watchers == [] and queue._watchers == []
        assert not [handle for handle in loop._scheduled if not handle.cancelled()]
        assert [task for task in asyncio.all_tasks() if task is not asyncio.current_task()] == []
        future.set_result(None)  # No callback of the finished wait runs any more.
        event.set()
        queue.put_nowait(1)
        await asyncio.sleep(0)

    asyncio.run(main())


def test_the_signals_the_long_running_waits_watch_are_wake_events():
    """Their waits then take no task for them (a plain ``asyncio.Event`` would take one each)."""
    from twicc.core.enums import Provider
    from twicc.providers.background_compute_task import ComputeContext
    from twicc.providers.compute_work import ComputeWorkState
    from twicc.providers.writer_signals import WriterSignals

    async def main():
        return WriterSignals(asyncio.get_running_loop()).sources

    assert isinstance(asyncio.run(main()), WakeEvent)
    assert isinstance(ComputeWorkState().changed, WakeEvent)
    assert isinstance(ComputeContext(Provider.CLAUDE_CODE, 1, 'unused:factory').stop_event, WakeEvent)
