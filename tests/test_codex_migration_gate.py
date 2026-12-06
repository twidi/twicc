from __future__ import annotations

import asyncio

from watchfiles import Change

from twicc.core.models import SessionType
from twicc.providers.codex.agent.manager import CodexAgentManager
from twicc.providers.codex.migration_gate import (
    migrating,
    request_rebuild,
    take_rebuild_requests,
    gate_for,
    wait_for_migration_wake,
    wake_migration_scheduler,
)
from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher
from twicc.providers.sessions_watcher import ParsedSessionFile


def test_first_session_operation_finishes_before_migration_enters():
    async def scenario():
        first_entered = asyncio.Event()
        release_first = asyncio.Event()
        migration_entered = asyncio.Event()

        async def first_operation():
            async with gate_for("session-1"):
                first_entered.set()
                await release_first.wait()

        async def migration():
            await first_entered.wait()
            async with gate_for("session-1"):
                migration_entered.set()

        first_task = asyncio.create_task(first_operation())
        migration_task = asyncio.create_task(migration())
        await first_entered.wait()
        await asyncio.sleep(0)
        assert not migration_entered.is_set()
        release_first.set()
        await asyncio.gather(first_task, migration_task)
        assert migration_entered.is_set()

    asyncio.run(scenario())


def test_second_session_operation_waits_for_migration():
    async def scenario():
        migration_entered = asyncio.Event()
        release_migration = asyncio.Event()
        operation_entered = asyncio.Event()

        async def migration():
            async with gate_for("session-2"):
                migration_entered.set()
                await release_migration.wait()

        async def second_operation():
            await migration_entered.wait()
            async with gate_for("session-2"):
                operation_entered.set()

        migration_task = asyncio.create_task(migration())
        operation_task = asyncio.create_task(second_operation())
        await migration_entered.wait()
        await asyncio.sleep(0)
        assert not operation_entered.is_set()
        release_migration.set()
        await asyncio.gather(migration_task, operation_task)
        assert operation_entered.is_set()

    asyncio.run(scenario())


def test_unrelated_sessions_enter_concurrently():
    async def scenario():
        first_entered = asyncio.Event()
        second_entered = asyncio.Event()
        release = asyncio.Event()

        async def hold(session_id, entered):
            async with gate_for(session_id):
                entered.set()
                await release.wait()

        tasks = [
            asyncio.create_task(hold("session-a", first_entered)),
            asyncio.create_task(hold("session-b", second_entered)),
        ]
        await asyncio.wait_for(
            asyncio.gather(first_entered.wait(), second_entered.wait()),
            timeout=1,
        )
        release.set()
        await asyncio.gather(*tasks)

    asyncio.run(scenario())


def test_cancelled_waiter_does_not_keep_gate_busy():
    async def scenario():
        release = asyncio.Event()
        owner_entered = asyncio.Event()

        async def owner():
            async with gate_for("session-cancel"):
                owner_entered.set()
                await release.wait()

        async def waiter():
            async with gate_for("session-cancel"):
                raise AssertionError("cancelled waiter entered")

        owner_task = asyncio.create_task(owner())
        await owner_entered.wait()
        waiter_task = asyncio.create_task(waiter())
        await asyncio.sleep(0)
        waiter_task.cancel()
        try:
            await waiter_task
        except asyncio.CancelledError:
            pass
        release.set()
        await owner_task

        async with gate_for("session-cancel"):
            pass

    asyncio.run(scenario())


def test_scheduler_wait_wakes_immediately():
    async def scenario():
        stop_event = asyncio.Event()
        waiter = asyncio.create_task(wait_for_migration_wake(stop_event, timeout=60))
        await asyncio.sleep(0)
        wake_migration_scheduler()
        await asyncio.wait_for(waiter, timeout=1)

    asyncio.run(scenario())


def test_codex_watcher_defers_events_of_a_migrating_session():
    async def scenario():
        watcher = CodexSessionsWatcher()
        parsed = ParsedSessionFile(
            "project", "watcher-session", SessionType.SESSION, "rollout.jsonl",
        )
        assert await watcher.defer_session_change(parsed) is False
        with migrating(parsed.session_id):
            assert await watcher.defer_session_change(parsed) is True
        assert await watcher.defer_session_change(parsed) is False

    asyncio.run(scenario())


def test_watcher_skips_a_deferred_change_and_replays_it_on_demand(monkeypatch, tmp_path):
    """A deferred event never blocks the loop; ``process_path`` replays the file."""

    path = tmp_path / "rollout.jsonl"
    path.write_bytes(b"{}\n")

    async def scenario():
        watcher = CodexSessionsWatcher()
        parsed = ParsedSessionFile("project", "replay-session", SessionType.SESSION, "rollout.jsonl")
        processed: list[tuple[str, Change]] = []
        deferring = True

        async def parse(_path):
            return parsed

        async def defer(_parsed):
            return deferring

        async def process(path, _parsed, change_type, _channel_layer):
            from twicc.providers.sessions_watcher import SessionChangeResult
            processed.append((str(path), change_type))
            return SessionChangeResult('drained', watcher._queue.source_generation(path), 3)

        async def special(*_args):
            return False

        monkeypatch.setattr(watcher, "parse_session_file", parse)
        monkeypatch.setattr(watcher, "defer_session_change", defer)
        monkeypatch.setattr(watcher, "_process_parsed_session_change", process)
        monkeypatch.setattr(watcher, "maybe_handle_special_change", special)
        monkeypatch.setattr("twicc.providers.sessions_watcher.run_under_db_write_lock", lambda fn, **kwargs: fn())
        monkeypatch.setattr("twicc.providers.sessions_watcher.get_channel_layer", lambda: object())

        await watcher._process_change(Change.modified, str(path), object())
        assert processed == []

        deferring = False
        await watcher.process_path(path)
        assert processed == [(str(path), Change.modified)]
        watcher.stop_watcher()
        await watcher._consumer_task

    asyncio.run(scenario())


def test_rebuild_request_is_drained_once_and_wakes_the_scheduler(monkeypatch):
    from twicc.providers.codex import migration_gate

    monkeypatch.setattr(migration_gate, "_migration_wake_generation", 0)
    monkeypatch.setattr(migration_gate, "_rebuild_requests", set())
    request_rebuild("rewritten")
    assert migration_gate._migration_wake_generation == 1
    assert take_rebuild_requests() == {"rewritten"}
    assert take_rebuild_requests() == set()


def test_codex_send_uses_gate_before_manager_lock(monkeypatch):
    async def scenario():
        manager = CodexAgentManager()
        send_entered = asyncio.Event()

        async def fake_send(*_args, **_kwargs):
            send_entered.set()
            return True

        monkeypatch.setattr(manager, "_send_to_session_under_gate", fake_send)

        async with gate_for("send-session"):
            task = asyncio.create_task(manager.send_to_session(
                "send-session", "project", "/repo", "hello", None,
            ))
            await asyncio.sleep(0)
            assert not send_entered.is_set()
        assert await task is True
        assert send_entered.is_set()

    asyncio.run(scenario())


def test_the_scheduler_wait_tells_an_explicit_wake_from_a_timeout():
    async def scenario():
        stop_event = asyncio.Event()
        await wait_for_migration_wake(stop_event, timeout=0)  # consume a wake left by another test
        assert await wait_for_migration_wake(stop_event, timeout=0.01) is False
        wake_migration_scheduler()
        assert await wait_for_migration_wake(stop_event, timeout=1) is True
        waiter = asyncio.create_task(wait_for_migration_wake(stop_event, timeout=60))
        await asyncio.sleep(0)
        wake_migration_scheduler()
        assert await asyncio.wait_for(waiter, timeout=1) is True

    asyncio.run(scenario())


def test_the_timer_wakes_the_coordinator_only_when_a_retry_can_find_work(monkeypatch):
    """A timer wake re-runs the whole candidate selection: with nothing deferred, blocked or retrying, it is skipped."""
    import functools
    import time
    from math import inf
    from types import SimpleNamespace

    from twicc.providers.codex import background_compute as codex

    class Clock:
        """The ``time`` module of the coordinator, with a monotonic clock the test moves forward."""

        ahead = 0

        def __getattr__(self, name):
            return getattr(time, name)

        def monotonic(self):
            return time.monotonic() + self.ahead

    clock = Clock()
    backstop = 60
    monkeypatch.setattr(codex, "time", clock)
    monkeypatch.setattr(codex, "_EXTERNAL_WRITER_RETRY_SECONDS", .001)
    monkeypatch.setattr(codex, "_IDLE_WAKE_BACKSTOP_SECONDS", backstop)

    async def scenario():
        stop_event = asyncio.Event()
        await wait_for_migration_wake(stop_event, timeout=0)  # consume a wake left by another test
        owner = SimpleNamespace(ctx=SimpleNamespace(stop_event=stop_event), events=asyncio.Queue(),
                                deferred=set(), _blocked_roots={}, _retry_at={})
        owner._has_timed_retries = functools.partial(codex.CodexComputeCoordinator._has_timed_retries, owner)
        ended_waits = 0
        wait_ended = asyncio.Event()

        async def counted_wait(*args):
            nonlocal ended_waits
            woken = await wait_for_migration_wake(*args)
            ended_waits += 1
            wait_ended.set()
            return woken

        monkeypatch.setattr(codex, "wait_for_migration_wake", counted_wait)
        pump = asyncio.create_task(codex.CodexComputeCoordinator._wake_pump(owner))

        async def wakes(waits=7):
            """Count the wakes of the pump over its next ``waits`` waits (timer periods, unless woken).

            The pump decides on a wake in the loop slice that ends its wait, so
            the count includes the decision of the last wait.
            """
            last = ended_waits + waits
            while ended_waits < last:
                wait_ended.clear()
                await asyncio.wait_for(wait_ended.wait(), 5)
            count = owner.events.qsize()
            while not owner.events.empty():
                assert owner.events.get_nowait() == ("wake", None)
            return count

        assert await wakes() == 0  # 7 timer periods, nothing pending
        wake_migration_scheduler()
        assert await wakes() == 1  # an explicit wake always passes
        for state, value in (("deferred", {"busy"}), ("_blocked_roots", {"root": clock.monotonic() + 5}),
                             ("_retry_at", {"failed": clock.monotonic() + 5})):
            setattr(owner, state, value)
            assert await wakes() >= 2, state  # the timer retries, as before
            setattr(owner, state, type(value)())
        # Parked work waits for a source change, never for the timer; an elapsed retry is no work.
        owner._blocked_roots, owner._retry_at = {"root": inf}, {"paused": inf, "elapsed": clock.monotonic() - 1}
        assert await wakes() == 0
        for _ in range(2):
            clock.ahead += backstop
            assert await wakes() == 1  # the backstop: one wake, then none until it elapses again
        stop_event.set()
        await asyncio.wait_for(pump, 1)
        assert await wakes(0) == 1  # the stop still wakes the run loop

    asyncio.run(scenario())
