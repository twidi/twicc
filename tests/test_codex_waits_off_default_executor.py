"""Codex waits never park on asyncio's default executor.

asyncio's default executor (``asyncio.to_thread``, ``run_in_executor(None)``) has
``min(32, CPUs + 4)`` threads for the whole process: the git panel, file reads,
Android push, search and most other blocking helpers queue on it. A running
Codex turn waits for its next event for the whole turn, a goal continuation
for the whole goal, and an RPC until the app-server answers. Each of these
waits held one default-executor thread, so enough concurrent Codex work queued
every other ``to_thread`` job behind it.

The tests drive the REAL vendored SDK client through TwiCC's wrappers, with the
fake app-server process of ``test_codex_router_memory``. Each loop gets a small
recording default executor, so the tests do not depend on the CPU count.
"""

from __future__ import annotations

import asyncio
import ast
import gc
import random
import re
import threading
import time
import weakref
from contextlib import aclosing
from pathlib import Path
from typing import Any

import pytest
from openai_codex import TextInput
from openai_codex._goal import _GoalOperationState
from openai_codex._message_router import _TurnSubscription
from openai_codex.errors import TransportClosedError
from openai_codex.generated.v2_all import ModelListResponse

from tests.test_codex_router_memory import (
    STEP_TIMEOUT,
    THREAD_ID,
    FakeAppServer,
    _wait_until,
    consume,
    delta,
    rate_limits,
    start_client,
    turn_completed,
    turn_started,
)
from tests.executor_helpers import RecordingDefaultExecutor, threads_parked_in
from twicc.providers.codex.agent.goal_continuation import GoalContinuation
from twicc.providers.codex.sdk_wrappers import TwiccAsyncThread


DEFAULT_WORKERS = 2
GOAL_THREAD_ID = "thread-goal"


def codex_jobs(executor: RecordingDefaultExecutor) -> list[str]:
    return [name for name in executor.jobs if name.startswith(("openai_codex", "twicc.providers.codex"))]


def goal_updated(thread_id: str, status: str) -> dict[str, Any]:
    return {"method": "thread/goal/updated", "params": {"threadId": thread_id, "goal": {
        "objective": "Do the work", "status": status, "tokensUsed": 0, "timeUsedSeconds": 0,
        "threadId": thread_id, "createdAt": 0, "updatedAt": 0}}}


def on_thread(message: dict[str, Any], thread_id: str) -> dict[str, Any]:
    return {**message, "params": {**message["params"], "threadId": thread_id}}


class SilentAppServer(FakeAppServer):
    """Never answers ``model/list``: the request waits until the transport closes."""

    def receive(self, message: dict[str, Any]) -> None:
        if message.get("method") == "model/list":
            self.requests.append(("model/list", message.get("params") or {}))
            return
        super().receive(message)


async def read_goal(continuation: GoalContinuation) -> list[str]:
    methods = []
    async with aclosing(continuation.stream()) as stream:
        async for event in stream:
            methods.append(event.method)
    return methods


def test_waiting_codex_turns_and_goals_leave_the_default_executor_free() -> None:
    """More waiting turns than default-executor threads: a short ``to_thread`` job still runs at once."""
    turns = DEFAULT_WORKERS + 2

    async def scenario() -> weakref.ref:
        default = RecordingDefaultExecutor(max_workers=DEFAULT_WORKERS)
        asyncio.get_running_loop().set_default_executor(default)
        server = FakeAppServer()
        codex = start_client(server)
        try:
            thread = TwiccAsyncThread(codex, THREAD_ID)
            handles = []
            for index in range(turns):
                server.turn_ids.append(f"turn-{index}")
                handles.append(await asyncio.wait_for(thread.turn_with_policy(TextInput("go")), STEP_TIMEOUT))
            readers = [asyncio.create_task(consume(handle)) for handle in handles]
            goal = GoalContinuation(codex, GOAL_THREAD_ID)
            goal_reader = asyncio.create_task(read_goal(goal))
            # Every stream waits for its first event. The defaults hold the
            # objects: the scenario deletes their names before it returns.
            await _wait_until(lambda router=codex._client._sync._router, state=goal.state: (
                len(router._turn_condition.async_waiters) == turns and len(state._notifications.async_waiters) == 1))

            started = asyncio.get_running_loop().time()
            assert await asyncio.wait_for(asyncio.to_thread(lambda: "done"), 2) == "done"
            assert asyncio.get_running_loop().time() - started < 1
            assert threads_parked_in(_TurnSubscription.next, _GoalOperationState.next_notification) == []

            # An RPC while the turns wait: ``turn/interrupt``.
            await asyncio.wait_for(handles[0].interrupt(), STEP_TIMEOUT)
            for index in range(turns):
                server.emit(turn_started(f"turn-{index}"))
                server.emit(delta(f"turn-{index}", "x"))
                server.emit(turn_completed(f"turn-{index}"))
            server.emit(on_thread(turn_started("goal-turn"), GOAL_THREAD_ID))
            server.emit(on_thread(turn_completed("goal-turn"), GOAL_THREAD_ID))
            server.emit(goal_updated(GOAL_THREAD_ID, "complete"))

            results = await asyncio.wait_for(asyncio.gather(*readers), STEP_TIMEOUT)
            assert [[event.method for event in events] for events in results] == [
                ["turn/started", "item/agentMessage/delta", "turn/completed"]] * turns
            assert await asyncio.wait_for(goal_reader, STEP_TIMEOUT) == [
                "turn/started", "turn/completed", "thread/goal/updated"]
            await asyncio.wait_for(codex.close(), STEP_TIMEOUT)
        finally:
            server.terminate()   # wakes any SDK wait left, without needing an executor thread
        assert codex_jobs(default) == []
        codex._client._sync._reader_thread.join(STEP_TIMEOUT)
        ref = weakref.ref(codex._client._sync)
        server.stdout.close()
        del codex, thread, handles, readers, goal, goal_reader, server
        for _ in range(3):
            await asyncio.sleep(0)
        return ref

    ref = asyncio.run(scenario())
    gc.collect()
    assert ref() is None


def test_a_pending_codex_rpc_waits_on_the_codex_pool_and_ends_when_the_transport_closes() -> None:
    async def scenario() -> None:
        default = RecordingDefaultExecutor(max_workers=DEFAULT_WORKERS)
        asyncio.get_running_loop().set_default_executor(default)
        server = SilentAppServer()
        codex = start_client(server)
        try:
            request = asyncio.create_task(codex._client.request("model/list", {}, response_model=ModelListResponse))
            await _wait_until(lambda: ("model/list", {}) in server.requests)
            from openai_codex.client import CodexClient
            parked = threads_parked_in(CodexClient._request_raw)
            assert len(parked) == 1
            assert parked[0].startswith("twicc-codex-wait")
            assert await asyncio.wait_for(asyncio.to_thread(lambda: "done"), 2) == "done"

            server.terminate()   # the app-server exits: the pending request fails at once
            with pytest.raises(TransportClosedError):
                await asyncio.wait_for(request, STEP_TIMEOUT)
            await asyncio.wait_for(codex.close(), STEP_TIMEOUT)
        finally:
            server.terminate()
        assert codex_jobs(default) == []
        server.stdout.close()

    asyncio.run(scenario())


def test_cancelling_a_waiting_turn_stream_leaves_no_waiter_and_no_turn_state() -> None:
    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        router = codex._client._sync._router
        server.turn_ids.append("turn-1")
        handle = await asyncio.wait_for(TwiccAsyncThread(codex, THREAD_ID).turn_with_policy(TextInput("go")),
                                        STEP_TIMEOUT)
        reader = asyncio.create_task(consume(handle))
        await _wait_until(lambda: len(router._turn_condition.async_waiters) == 1)

        reader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader

        assert len(router._turn_condition.async_waiters) == 0
        assert router._turn_states == {}   # the closed subscription released the turn
        server.emit(turn_started("turn-1"))   # nobody reads it: not kept
        server.emit(turn_completed("turn-1"))
        server.emit(rate_limits("codex"))   # last on the pipe: once queued, all lines were routed
        await _wait_until(lambda: router._global_notifications.qsize() == 1)
        assert router._turn_states == {}
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_cancelling_a_waiting_goal_stream_leaves_no_waiter() -> None:
    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        goal = GoalContinuation(codex, GOAL_THREAD_ID)
        reader = asyncio.create_task(read_goal(goal))
        await _wait_until(lambda: len(goal.state._notifications.async_waiters) == 1)

        reader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader

        assert len(goal.state._notifications.async_waiters) == 0
        assert goal.closed
        assert not codex._client._sync._router.has_goal(GOAL_THREAD_ID)
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_closing_a_goal_continuation_ends_its_waiting_stream() -> None:
    """``CodexAgent`` closes the continuation from another task (goal replaced, agent stopped)."""
    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        goal = GoalContinuation(codex, GOAL_THREAD_ID)
        reader = asyncio.create_task(read_goal(goal))
        await _wait_until(lambda: len(goal.state._notifications.async_waiters) == 1)

        goal.close()

        with pytest.raises(Exception) as raised:
            await asyncio.wait_for(reader, STEP_TIMEOUT)
        assert type(raised.value).__name__ == "_GoalStreamClosed"
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_closing_the_subscription_ends_a_waiting_turn_stream() -> None:
    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        server.turn_ids.append("turn-1")
        handle = await asyncio.wait_for(TwiccAsyncThread(codex, THREAD_ID).turn_with_policy(TextInput("go")),
                                        STEP_TIMEOUT)
        reader = asyncio.create_task(consume(handle))
        router = codex._client._sync._router
        await _wait_until(lambda: len(router._turn_condition.async_waiters) == 1)

        handle._subscription.close()

        with pytest.raises(TransportClosedError, match="Turn subscription closed"):
            await asyncio.wait_for(reader, STEP_TIMEOUT)
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_a_turn_stream_of_a_client_without_the_wakeups_refuses_to_wait() -> None:
    """A handle on a client whose router has no async wakeups must fail loudly, never block a thread."""
    from openai_codex._message_router import MessageRouter

    from twicc.providers.codex.sdk_wrappers import next_turn_event

    router = MessageRouter()
    subscription = router.subscribe_turn("turn-1")

    async def scenario() -> None:
        with pytest.raises(TypeError, match="async wakeups"):
            await next_turn_event(subscription)

    asyncio.run(scenario())
    subscription.close()


def test_a_cancelled_wait_for_a_turn_event_forgets_its_waiter() -> None:
    """Without the stream's own close: the wait alone leaves nothing behind, and the turn still streams."""
    from twicc.providers.codex.sdk_wrappers import TwiccAsyncCodex, next_turn_event

    from openai_codex import CodexConfig

    codex = TwiccAsyncCodex(config=CodexConfig(codex_bin="/nonexistent/codex"))
    router = codex._client._sync._router
    subscription = router.subscribe_turn("turn-1")

    async def scenario() -> None:
        waiting = asyncio.create_task(next_turn_event(subscription))
        await _wait_until(lambda: len(router._turn_condition.async_waiters) == 1)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert len(router._turn_condition.async_waiters) == 0

        reading = asyncio.create_task(next_turn_event(subscription))
        await _wait_until(lambda: len(router._turn_condition.async_waiters) == 1)
        from openai_codex.models import Notification, UnknownNotification
        with router._turn_condition:   # as the reader thread routes an event
            state = router._turn_states["turn-1"]
            state.events[state.next_event] = Notification("item/started", UnknownNotification(params={}))
            state.next_event += 1
            router._turn_condition.notify_all()
        assert (await asyncio.wait_for(reading, STEP_TIMEOUT)).method == "item/started"

    asyncio.run(scenario())
    subscription.close()


def test_a_cancelled_wait_for_a_goal_notification_forgets_its_waiter() -> None:
    from twicc.providers.codex.agent.goal_continuation import _GoalNotifications, _next_goal_item

    notifications = _GoalNotifications()

    async def scenario() -> None:
        waiting = asyncio.create_task(_next_goal_item(notifications))
        await _wait_until(lambda: len(notifications.async_waiters) == 1)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert len(notifications.async_waiters) == 0

        reading = asyncio.create_task(_next_goal_item(notifications))
        await _wait_until(lambda: len(notifications.async_waiters) == 1)
        await asyncio.to_thread(notifications.put, "from the reader thread")
        assert await asyncio.wait_for(reading, STEP_TIMEOUT) == "from the reader thread"

    asyncio.run(scenario())


SDK_CLIENT_CONSTRUCTORS = ("AsyncCodex(", "AsyncCodexClient(", "AsyncThread(", "AsyncTurnHandle(", "CodexClient(")


@pytest.fixture(scope="module")
def twicc_sources() -> list[tuple[Path, str]]:
    """Every source file of ``twicc`` with its text, read once for the source guards."""
    import twicc

    return [(path, path.read_text()) for path in sorted(Path(twicc.__file__).parent.rglob("*.py"))]


def test_twicc_builds_codex_clients_and_turn_handles_only_through_its_wrappers(twicc_sources) -> None:
    """The SDK classes park their waits on the default executor; TwiCC's subclasses do not."""
    pattern = re.compile(r"(?<![\w.])(?:openai_codex\.)?(" + "|".join(re.escape(name[:-1]) for name in
                                                                         SDK_CLIENT_CONSTRUCTORS) + r")\(")
    offenders = []
    for path, source in twicc_sources:
        # The pattern holds one of these texts: a file without them has no offending line.
        if not any(name in source for name in SDK_CLIENT_CONSTRUCTORS):
            continue
        for number, line in enumerate(source.splitlines(), start=1):
            code = line.split("#", 1)[0]
            if pattern.search(code) and not code.lstrip().startswith("class "):
                offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert offenders == []


# A ``turn`` attribute: the dot, then the name, with only blanks, line continuations and
# comments between them. The parser reads identifiers in NFKC form, so a name with a
# letter outside ASCII can be ``turn`` too.
_TURN_ATTRIBUTE = re.compile(r"\.(?:[\s\\]|#[^\n]*\n)*(?:turn(?!\w)|[A-Za-z0-9_]*[^\x00-\x7f\W])")


def _sdk_turn_calls(source: str) -> list[int]:
    """Lines of ``source`` that call ``.turn(...)`` on anything but ``super()``."""
    # Parsing is the cost: a source without a ``turn`` attribute holds no such call.
    if not _TURN_ATTRIBUTE.search(source):
        return []
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "turn"):
            continue
        owner = node.func.value
        if isinstance(owner, ast.Call) and isinstance(owner.func, ast.Name) and owner.func.id == "super":
            continue   # ``TwiccAsyncThread.turn`` wraps the SDK's
        lines.append(node.lineno)
    return lines


def test_twicc_starts_codex_turns_only_through_twicc_threads(twicc_sources) -> None:
    """``.turn(...)`` on a plain SDK thread returns a handle whose stream waits on the default executor.

    TwiCC starts turns with ``turn_with_policy``; only ``TwiccAsyncThread.turn`` calls the SDK's.
    """
    offenders = []
    for path, source in twicc_sources:
        offenders += [f"{path.name}:{line}" for line in _sdk_turn_calls(source)]
    assert offenders == []


@pytest.mark.parametrize("source,lines", [
    ("handle = await thread.turn(TextInput('go'))", [1]),
    ("handle = thread . turn (x)", [1]),
    ("handle = (thread.\n    turn)(x)", [1]),
    ("handle = thread.\\\n    turn(x)", [1]),
    ("handle = (thread.  # the SDK thread\n    turn(x))", [1]),
    ("handle = thread.\uff54urn(x)", [1]),   # the parser reads ``turn``
    ("handle = thread.tu\uff52n(x)", [1]),
    ("class T(AsyncThread):\n    async def turn(self, x):\n        return await super().turn(x)", []),
    ("handle = await thread.turn_with_policy(x)\nturn = handle.turn_id\nturn(x)", []),
])
def test_the_turn_guard_sees_every_form_of_the_call(source, lines) -> None:
    assert _sdk_turn_calls(source) == lines


def test_the_sdk_turn_and_run_of_a_twicc_thread_stream_without_a_thread() -> None:
    async def scenario() -> None:
        default = RecordingDefaultExecutor(max_workers=DEFAULT_WORKERS)
        asyncio.get_running_loop().set_default_executor(default)
        server = FakeAppServer()
        codex = start_client(server)
        thread = TwiccAsyncThread(codex, THREAD_ID)
        server.turn_ids.extend(["turn-1", "turn-2"])
        server.before_turn_response = [turn_started, lambda turn_id: delta(turn_id, "hi"),
                                       lambda turn_id: turn_completed(turn_id)]
        handle = await asyncio.wait_for(thread.turn(TextInput("go")), STEP_TIMEOUT)
        assert type(handle).__name__ == "TwiccAsyncTurnHandle"
        assert [event.method for event in await consume(handle)] == [
            "turn/started", "item/agentMessage/delta", "turn/completed"]
        result = await asyncio.wait_for(thread.run(TextInput("go")), STEP_TIMEOUT)
        assert result.status.value == "completed"
        await codex.close()
        server.stdout.close()
        assert [job for job in codex_jobs(default) if "next" in job] == []

    asyncio.run(scenario())


async def _ticker_runs_while(drain) -> tuple[int, int]:
    """Run ``drain()`` (returns an item count) while a ticker task counts its own turns."""
    ticks = 0
    stop = False

    async def ticker() -> None:
        nonlocal ticks
        while not stop:
            ticks += 1
            await asyncio.sleep(0)

    task = asyncio.create_task(ticker())
    await asyncio.sleep(0)
    ticks = 0
    count = await drain()
    stop = True
    await task
    return count, ticks


def test_a_buffered_turn_backlog_never_drains_in_one_loop_slice() -> None:
    events = 2000

    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        server.turn_ids.append("turn-1")
        handle = await asyncio.wait_for(TwiccAsyncThread(codex, THREAD_ID).turn_with_policy(TextInput("go")),
                                        STEP_TIMEOUT)
        server.emit(turn_started("turn-1"))
        for index in range(events):
            server.emit(delta("turn-1", str(index)))
        server.emit(turn_completed("turn-1"))
        state = handle._subscription._state
        await _wait_until(lambda: state.completed)   # the whole turn is buffered

        async def drain() -> int:
            count = 0
            async with aclosing(handle.stream()) as stream:
                async for _event in stream:   # the consumer itself never suspends
                    count += 1
            return count

        count, ticks = await _ticker_runs_while(drain)
        assert count == events + 2
        assert ticks >= count - 1
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_a_buffered_goal_backlog_never_drains_in_one_loop_slice() -> None:
    from twicc.providers.codex.agent.goal_continuation import _GoalNotifications, _next_goal_item

    items = 2000
    notifications = _GoalNotifications()
    for index in range(items):
        notifications.put(index)

    async def scenario() -> None:
        async def drain() -> int:
            return len([await _next_goal_item(notifications) for _ in range(items)])

        count, ticks = await _ticker_runs_while(drain)
        assert count == items
        assert ticks >= count - 1

    asyncio.run(scenario())


def test_concurrent_turns_with_random_cancels_and_a_mid_stream_failure_lose_no_event() -> None:
    """Reduced form of the review stress probe: a reader thread fills many turns while readers
    stream, some get cancelled, and the transport may fail mid-stream."""
    turns, deltas = 16, 120

    async def scenario(fail_mid: bool, seed: int) -> None:
        rnd = random.Random(seed)
        server = FakeAppServer()
        codex = start_client(server)
        router = codex._client._sync._router
        thread = TwiccAsyncThread(codex, THREAD_ID)
        handles = []
        for index in range(turns):
            server.turn_ids.append(f"t{index}")
            handles.append(await asyncio.wait_for(thread.turn_with_policy(TextInput("go")), STEP_TIMEOUT))
        received: list[list[str]] = [[] for _ in range(turns)]

        async def read(handle, out: list[str]) -> str:
            try:
                async for event in handle.stream():
                    out.append(event.payload.delta if event.method == "item/agentMessage/delta" else event.method)
            except TransportClosedError:
                return "closed"
            return "done"

        tasks = [asyncio.create_task(read(handle, out)) for handle, out in zip(handles, received)]
        cancelled = set(rnd.sample(range(turns), turns // 4))
        stop_at = rnd.randrange(deltas // 4, deltas) if fail_mid else None

        def produce() -> None:
            for index in range(turns):
                server.emit(turn_started(f"t{index}"))
            for step in range(deltas):
                if step == stop_at:
                    server.terminate()
                    return
                for index in range(turns):
                    server.emit(delta(f"t{index}", str(step)))
                if step % 17 == 0:
                    time.sleep(0.0005)
            for index in range(turns):
                server.emit(turn_completed(f"t{index}"))

        producer = threading.Thread(target=produce)
        producer.start()
        for index in sorted(cancelled):
            await asyncio.sleep(rnd.random() * 0.01)
            tasks[index].cancel()
        results = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 30)
        await asyncio.to_thread(producer.join, STEP_TIMEOUT)

        full = ["turn/started", *map(str, range(deltas)), "turn/completed"]
        expected = ["turn/started", *map(str, range(stop_at))] if fail_mid else full
        outcome = "closed" if fail_mid else "done"
        for index, (result, got) in enumerate(zip(results, received)):
            if isinstance(result, asyncio.CancelledError):
                assert got == full[:len(got)], index   # a prefix: nothing lost, nothing repeated
            else:
                assert (result, got) == (outcome, expected), index
        assert len(router._turn_condition.async_waiters) == 0
        await codex.close()
        server.terminate()
        server.stdout.close()

    for seed in (1, 2):
        asyncio.run(scenario(False, seed))
        asyncio.run(scenario(True, seed))


def _racing_waiters(base, race):
    """``base`` (an ``AsyncWaiters``) whose first ``add`` lets another thread change the state first.

    The thread gets 0.05 s from the moment it runs: under the owner's lock it must wait, and
    the change then wakes the new waiter. A registration outside that lock loses the change,
    and the wait never ends.
    """
    from twicc.providers.codex.sdk_wrappers import AsyncWaiters

    class RacingWaiters(AsyncWaiters):
        __slots__ = ("raced",)

        def add(self):
            if not self.raced:
                self.raced = True
                running = threading.Event()

                def run() -> None:
                    running.set()
                    race()

                racer = threading.Thread(target=run)
                racer.start()
                # The start of a thread has no bound under load: the delay counts from its first line.
                running.wait()
                racer.join(0.05)
            return super().add()

    waiters = RacingWaiters()
    waiters.raced = False
    assert len(base) == 0
    return waiters


def test_an_event_routed_while_a_turn_stream_registers_its_waiter_is_not_lost() -> None:
    from openai_codex.models import Notification, UnknownNotification

    from twicc.providers.codex.sdk_wrappers import next_turn_event

    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        router = codex._client._sync._router
        server.turn_ids.append("turn-1")
        handle = await asyncio.wait_for(TwiccAsyncThread(codex, THREAD_ID).turn_with_policy(TextInput("go")),
                                        STEP_TIMEOUT)
        event = Notification("item/started", UnknownNotification(params={"threadId": THREAD_ID, "turnId": "turn-1"}))
        condition = router._turn_condition
        condition.async_waiters = _racing_waiters(condition.async_waiters, lambda: router.route_notification(event))

        assert (await asyncio.wait_for(next_turn_event(handle._subscription), 5)).method == "item/started"
        handle._subscription.close()
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_an_item_put_while_a_goal_stream_registers_its_waiter_is_not_lost() -> None:
    from twicc.providers.codex.agent.goal_continuation import _GoalNotifications, _next_goal_item

    notifications = _GoalNotifications()
    notifications.async_waiters = _racing_waiters(notifications.async_waiters, lambda: notifications.put("item"))

    async def scenario() -> None:
        assert await asyncio.wait_for(_next_goal_item(notifications), 5) == "item"

    asyncio.run(scenario())
