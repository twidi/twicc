"""What a watcher slice costs the semantic decision runtime, and what it still wakes.

Every live slice with new lines commits under the writer lease through ``_fulfill_pending``. The
slice can only matter to the runtime when its scheduler waits on that session's sources: pending
references, an unbound turn, or effects to retry. Any other slice must run no cycle at all, and a
cycle with nothing to do must read in one executor job.

The started runtimes below poll once a minute (``RETRY_SECONDS``): an outcome within seconds can
only come from a wake. Outcomes are compared as short tuples.
"""

import asyncio
import time
from types import SimpleNamespace

import pytest
from django.db import connection

from tests.test_completion_publication import bridge, open_candidate
from tests.test_timeline_messages import content_row_factory, live_session
from twicc.agent.completion_types import NativeMessageRef
from twicc.core.enums import Provider

__all__ = ['bridge', 'content_row_factory', 'live_session']
pytestmark = pytest.mark.django_db(transaction=True)


def _native(f, native_id):
    return NativeMessageRef('claude_uuid' if f.provider == 'claude_code' else 'codex_item', native_id,
                            None if f.provider == 'claude_code' else 'native-turn')


def _live_agents(monkeypatch, *session_ids):
    """Sessions whose agent still runs: their missing references may still arrive."""
    from twicc.agent import registry

    agents = SimpleNamespace(active_session_ids=lambda: frozenset(session_ids))
    monkeypatch.setattr(registry, 'get_agent_manager_registry', lambda: agents)


def _writer(monkeypatch):
    from twicc.providers import db_writer

    monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
    monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())


async def _until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not await predicate():
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(.01)
    return True


class _Started:
    """The real decision task, polling once a minute, with its runtime, cycles and waits observable."""

    def __init__(self, monkeypatch):
        from twicc import timeline_decision_task as runtime

        self.runtime = runtime
        self.created = []
        self.waiting = set()
        monkeypatch.setattr(runtime, 'RETRY_SECONDS', 60)
        created = self.created

        class Recorded(runtime.DecisionRuntime):
            def __init__(self):
                super().__init__()
                self.cycles = []
                created.append(self)

            async def schedule_cycle(self):
                self.cycles.append('schedule')
                await super().schedule_cycle()

            async def deadline_cycle(self):
                self.cycles.append('deadline')
                await super().deadline_cycle()

        monkeypatch.setattr(runtime, 'DecisionRuntime', Recorded)
        original_wait = runtime._wait
        waiting = self.waiting

        async def tracked(event, seconds):
            waiting.add(event)
            try:
                await original_wait(event, seconds)
            finally:
                waiting.discard(event)

        monkeypatch.setattr(runtime, '_wait', tracked)

    async def __aenter__(self):
        self.stop = asyncio.Event()
        self.task = asyncio.create_task(self.runtime.start_timeline_decision_task(self.stop))
        assert await _until(self.idle), 'The runtime must settle after its startup cycles.'
        return self

    async def __aexit__(self, *exc):
        self.stop.set()
        await self.task

    @property
    def worker(self):
        return self.created[0]

    async def idle(self):
        if not self.created:
            return False
        worker = self.worker
        return ({worker.wake, worker.deadline_wake} <= self.waiting
                and not worker.wake.is_set() and not worker.deadline_wake.is_set())

    async def read(self, function):
        return await self.runtime._admitted(function)


async def _slice(f, *records, **kwargs):
    """One watcher slice under the writer lease, as the live watcher commits it."""
    from twicc.providers import db_writer

    await db_writer.run_under_db_write_lock(lambda: asyncio.to_thread(f.append, *records, **kwargs))


def _outcome(session_id):
    """Short tuples of what the timeline published and decided for ``session_id``."""
    from twicc.core.models import LogicalTurn, TimelineDecision, TimelineEvent

    events = tuple((event.kind, (event.data or {}).get('text')) for event in TimelineEvent.objects.filter(
        session_id=session_id).exclude(kind__in=('turn.started', 'turn.ended')).order_by('pk'))
    decisions = tuple(sorted(TimelineDecision.objects.filter(session_id=session_id).values_list(
        'kind', 'status', 'force_pending')))
    turns = tuple(LogicalTurn.objects.filter(session_id=session_id).order_by('position').values_list(
        'storage_incarnation', flat=True))
    return events, decisions, tuple(value is not None for value in turns)


def _spy_slices(monkeypatch):
    """Record each ``_fulfill_pending`` a slice runs and whether it held the writer lease (the live case)."""
    from twicc.core.services import timeline_messages
    from twicc.providers import db_writer

    calls = []
    original = timeline_messages._fulfill_pending

    def spied(session_id):
        calls.append((session_id, db_writer._holds_db_write_lease()))
        return original(session_id)

    monkeypatch.setattr(timeline_messages, '_fulfill_pending', spied)
    return calls


# ---- Slices the scheduler does not wait on --------------------------------------------------------------


def test_a_slice_the_scheduler_does_not_wait_on_runs_no_cycle(live_session, monkeypatch):
    f = live_session
    _live_agents(monkeypatch, f.session.id)
    f.append(f.message('old', 'Old source text.'), capture=False)
    slices = _spy_slices(monkeypatch)

    async def scenario():
        _writer(monkeypatch)
        async with _Started(monkeypatch) as started:
            worker = started.worker
            assert worker.pending_sources == {} and not worker.effects_pending
            before = list(worker.cycles)
            await _slice(f, f.message('next', 'More text.', final=None), capture=False)
            await _slice(f, f.message('more', 'Even more text.', final=None))
            # A slice asks for a wake from its own thread, before it returns (``signal_source``): the request is
            # already on the loop. A few loop steps run it and start the cycle it wakes.
            for _ in range(10):
                await asyncio.sleep(0)
            assert await started.idle()
            assert worker.cycles == before  # No schedule, no deadline cycle: no executor job.

    asyncio.run(scenario())
    assert slices and all(leased for _, leased in slices), 'Exercise the live (leased) slice path.'


def test_the_source_wake_concerns_only_the_sessions_and_work_that_wait_on_sources(monkeypatch):
    """Unit view of the guard: only the scheduler wakes, and only for what a slice can unblock."""
    from twicc import timeline_decision_task as runtime

    async def scenario():
        worker = runtime.DecisionRuntime()

        async def woken(session_id):
            worker.wake.clear()
            worker.deadline_wake.clear()
            worker.signal_source(session_id)
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert not worker.deadline_wake.is_set()  # Deadlines never depend on sources.
            return worker.wake.is_set()

        assert not await woken('x')
        worker.pending_sources['x'] = []
        assert await woken('x') and not await woken('y')
        worker.pending_sources.clear()
        worker.unbound_sessions = frozenset({'y'})
        assert await woken('y') and not await woken('x')
        worker.unbound_sessions = frozenset()
        worker.effects_pending = True  # Effects are global: any new source may fulfill one.
        assert await woken('x') and await woken('y')
        worker.effects_pending = False
        worker.effect_cursor = 'next-page'
        assert await woken('x')
        await worker.stop()

    asyncio.run(scenario())


# ---- Slices the scheduler waits on: same outcomes as before, within a wake ------------------------------


def test_a_slice_bringing_a_pending_reference_wakes_its_recovery(live_session, monkeypatch):
    from twicc.core.services.session_timeline import record_event_sync

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    f.append(f.message('old', 'Old source text.'), capture=False)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [_native(f, 'late')._asdict()]})

    async def scenario():
        _writer(monkeypatch)
        async with _Started(monkeypatch) as started:
            assert f.session.id in started.worker.pending_sources
            before = await started.read(lambda: _outcome(f.session.id))
            await _slice(f, f.message('late', 'The delayed answer.', final=None), capture=False)

            async def recovered():
                return await started.read(lambda: _outcome(f.session.id)) != before
            assert await _until(recovered)
            assert await _until(started.idle)
            assert started.worker.pending_sources == {}
            return before, await started.read(lambda: _outcome(f.session.id))

    before, after = asyncio.run(scenario())
    # Recorded from the runtime before the source wake existed (every slice woke a full cycle).
    assert before == ((), (), ())
    if f.provider == 'claude_code':
        assert after == ((), (('message', 'pending', False),), ())
    else:
        assert after == ((('assistant_message.sent', 'The delayed answer.'),), (), ())


def test_a_slice_bringing_an_unbound_turn_source_wakes_its_binding(live_session, monkeypatch):
    from uuid import uuid4
    from django.utils import timezone
    from twicc.core.models import LogicalTurn

    f = live_session
    f.append(f.message('old', 'Old source text.'), capture=False)
    LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider, run_id=uuid4(),
        ordinal=1, position=1, source_floor=0, opened_at=timezone.now(), first_ref=_native(f, 'late')._asdict())

    async def scenario():
        _writer(monkeypatch)
        async with _Started(monkeypatch) as started:
            before = await started.read(lambda: _outcome(f.session.id))
            await _slice(f, f.message('late', 'The turn answer.', final=None), capture=False)

            async def bound():
                return (await started.read(lambda: _outcome(f.session.id)))[2] == (True,)
            assert await _until(bound)
            return before, await started.read(lambda: _outcome(f.session.id))

    # Recorded from the runtime before the source wake existed (every slice woke a full cycle).
    assert asyncio.run(scenario()) == (((), (), (False,)), ((), (), (True,)))


def test_a_slice_bringing_a_forced_final_wakes_its_effect_retry(bridge, live_session, monkeypatch):
    from datetime import timedelta
    from django.utils import timezone
    from twicc import provider_homes
    from twicc.core.models import TimelineDecision

    manager, agent = bridge
    f = live_session
    # No live agent and a fully read file: recovery abandons the session's references, so the
    # effects to retry are the only reason left for this slice to wake the runtime.
    _live_agents(monkeypatch)
    for name in ('claude_projects_dir', 'codex_sessions_dir'):
        monkeypatch.setattr(provider_homes, name, lambda: f.path.parent)
    f.append(f.message('progress', 'Working'))
    f.session.refresh_from_db()
    agent.session_id, agent.project_id = f.session.id, f.session.project_id
    agent.provider = manager.provider = Provider(f.provider)
    agent.process_run.session_id, agent.process_run.provider = f.session.id, f.provider
    agent.process_run.save(update_fields=['session_id', 'provider'])
    manager._agents = {f.session.id: agent}
    agent._completion_storage_incarnation = f.session.storage_incarnation
    agent._completion_history_epoch = f.session.history_epoch

    async def scenario():
        open_candidate(manager, agent)
        agent.completion_controller.provider_ended(0, final_ref=_native(f, 'last'))
        await manager._confirm_completion(agent, agent.completion_controller.candidate())
        row = await asyncio.to_thread(lambda: TimelineDecision.objects.get(kind='ending'))
        assert row.status == 'accepted' and row.force_pending
        # Claude's progress message waits for its classification: its ready time would wake the
        # scheduler within the test. Push it out, so the effects are the only reason left.
        await asyncio.to_thread(lambda: TimelineDecision.objects.filter(kind='message', status='pending').update(
            not_before=timezone.now() + timedelta(hours=1)))
        try:
            async with _Started(monkeypatch) as started:
                worker = started.worker
                assert worker.effects_pending
                assert f.session.id not in worker.pending_sources
                assert f.session.id not in getattr(worker, 'unbound_sessions', ())  # (absent before the source wake)
                # A captured Claude line admits a message decision, whose admission wakes the runtime
                # by itself: without capture, only the effect retry (the source wake) can publish it.
                await _slice(f, f.message('last', 'Exact final'), capture=f.provider != 'claude_code')

                async def fulfilled():
                    return not (await started.read(lambda: TimelineDecision.objects.get(pk=row.pk))).force_pending
                assert await _until(fulfilled)
                return await started.read(lambda: _outcome(f.session.id))
        finally:
            agent._cancel_completion_timer()

    # Recorded from the runtime before the source wake existed (every slice woke a full cycle).
    if f.provider == 'claude_code':
        assert asyncio.run(scenario()) == (
            (('assistant_message.sent', 'Exact final'),),
            (('ending', 'accepted', False), ('message', 'accepted', False), ('message', 'pending', False)), (True,))
    else:
        assert asyncio.run(scenario()) == (
            (('assistant_message.sent', 'Working'), ('assistant_message.sent', 'Exact final')),
            (('ending', 'accepted', False),), (True,))


# ---- One executor job for a cycle with nothing to do ----------------------------------------------------


def _count_jobs(monkeypatch):
    """Count the executor jobs the runtime starts, and the queries each runs on its own thread."""
    from twicc import timeline_decision_task as runtime

    jobs = []
    original = asyncio.to_thread

    async def counted(function, /, *args, **kwargs):
        def job():
            connection.force_debug_cursor = True
            start = len(connection.queries_log)
            try:
                return function(*args, **kwargs)
            finally:
                jobs.append((getattr(function, '__name__', repr(function)), len(connection.queries_log) - start))
                connection.force_debug_cursor = False
        return await original(job)

    monkeypatch.setattr(runtime.asyncio, 'to_thread', counted)
    return jobs


@pytest.mark.parametrize('open_call', [False, True])
def test_a_cycle_with_nothing_to_do_reads_in_one_executor_job(live_session, monkeypatch, open_call):
    from unittest.mock import AsyncMock
    from twicc import timeline_decision_task as runtime

    async def scenario():
        _writer(monkeypatch)
        monkeypatch.setattr(runtime, '_wait', AsyncMock())
        worker = runtime.DecisionRuntime()
        await worker.schedule_cycle()  # The first cycle also prunes old source misses once.
        await worker.deadline_cycle()
        if open_call:
            worker.calls['00000000000000000000000000000000'] = asyncio.get_running_loop().create_future()
            monkeypatch.setattr(worker, 'cancel_call', lambda key: worker.calls.pop(key, None))
        jobs = _count_jobs(monkeypatch)
        await worker.schedule_cycle()
        scheduled = list(jobs)
        jobs.clear()
        await worker.deadline_cycle()
        deadline = list(jobs)
        worker.calls.clear()
        await worker.stop()
        return scheduled, deadline

    scheduled, deadline = asyncio.run(scenario())
    assert len(scheduled) == 1 and len(deadline) == 1
    # Source boundaries, unbound turns, effects, candidates, next ready time (+ open calls).
    assert scheduled[0][1] <= 5 + open_call
    assert deadline[0][1] <= 2  # Due rows, next deadline.


def test_a_saturated_cycle_still_reads_no_candidates(live_session, monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from twicc import timeline_decision_task as runtime

    async def scenario():
        _writer(monkeypatch)
        monkeypatch.setattr(runtime, '_wait', AsyncMock())
        worker = runtime.DecisionRuntime()
        await worker.schedule_cycle()
        worker.workers = {str(index): object() for index in range(runtime.WORKERS)}
        monkeypatch.setattr(runtime, '_candidates', Mock(side_effect=AssertionError('saturated: no candidates')))
        monkeypatch.setattr(runtime, '_next_ready', Mock(side_effect=AssertionError('saturated: no next ready')))
        jobs = _count_jobs(monkeypatch)
        await worker.schedule_cycle()
        worker.workers = {}
        await worker.stop()
        return jobs

    assert len(asyncio.run(scenario())) == 1


# ---- Reads that follow the cycle's own writes are read after them ---------------------------------------


def test_effects_are_read_after_the_cycle_recovered_sources(live_session, monkeypatch):
    from twicc import timeline_decision_task as runtime
    from twicc.core.services.session_timeline import record_event_sync

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    f.append(f.message('answer', 'An indexed answer.', final=None), capture=False)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [_native(f, 'answer')._asdict()]})
    order = []
    for name in ('_apply_referenced_sources', '_effect_rows', '_candidates'):
        original = getattr(runtime, name)

        def recorded(*args, _name=name, _original=original, **kwargs):
            order.append(_name)
            return _original(*args, **kwargs)
        monkeypatch.setattr(runtime, name, recorded)

    async def scenario():
        from unittest.mock import AsyncMock
        _writer(monkeypatch)
        monkeypatch.setattr(runtime, '_wait', AsyncMock())
        worker = runtime.DecisionRuntime()
        await worker.schedule_cycle()
        await worker.stop()

    asyncio.run(scenario())
    assert '_apply_referenced_sources' in order
    applied = len(order) - 1 - order[::-1].index('_apply_referenced_sources')
    assert '_effect_rows' in order[applied:] and '_candidates' in order[applied:]


def test_candidates_are_read_after_the_cycle_applied_its_effects(live_session, monkeypatch):
    from uuid import uuid4
    from django.utils import timezone
    from twicc import timeline_decision_task as runtime
    from twicc.core.models import TimelineDecision

    f = live_session
    now = timezone.now()
    TimelineDecision.objects.create(id=uuid4(), session=f.session, provider=f.session.provider, kind='message',
        identity_key='effect', status='accepted', occurred_at=now, not_before=now, expires_at=now, payload={},
        resolved_at=now)
    order = []
    for name in ('_retry_effect', '_effect_rows', '_candidates'):
        original = getattr(runtime, name)

        def recorded(*args, _name=name, _original=original, **kwargs):
            order.append(_name)
            return None if _name == '_retry_effect' else _original(*args, **kwargs)
        monkeypatch.setattr(runtime, name, recorded)

    async def scenario():
        from unittest.mock import AsyncMock
        _writer(monkeypatch)
        monkeypatch.setattr(runtime, '_wait', AsyncMock())
        worker = runtime.DecisionRuntime()
        await worker.schedule_cycle()
        await worker.stop()

    asyncio.run(scenario())
    assert '_retry_effect' in order
    assert '_candidates' in order[order.index('_retry_effect'):]


def test_a_call_opened_after_the_cycle_read_is_not_canceled_by_it(live_session, monkeypatch):
    """The cycle checks the inference calls it read about; one opened since is still unresolved."""
    from unittest.mock import AsyncMock
    from twicc import timeline_decision_task as runtime

    async def scenario():
        _writer(monkeypatch)
        monkeypatch.setattr(runtime, '_wait', AsyncMock())
        worker = runtime.DecisionRuntime()
        def inference():
            return asyncio.create_task(asyncio.Event().wait())

        settled, opened = 'a' * 32, 'b' * 32  # Neither has a pending row: only ``settled`` was asked about.
        worker.calls[settled] = inference()
        original = worker.recover_sources

        async def recover(reads=None):
            worker.calls[opened] = inference()  # A worker starts its inference meanwhile.
            return await original(reads)

        monkeypatch.setattr(worker, 'recover_sources', recover)
        await worker.schedule_cycle()
        calls = dict(worker.calls)
        canceled = {key for key, call in calls.items() if call.cancelling()}
        for call in calls.values():
            call.cancel()
        await asyncio.gather(*calls.values(), return_exceptions=True)
        worker.calls.clear()
        await worker.stop()
        return canceled

    assert asyncio.run(scenario()) == {'a' * 32}


def test_the_first_cycle_reads_its_candidates_after_the_boot_prune(live_session, monkeypatch):
    """The prune waits for writer admission: a row that becomes ready meanwhile is claimed this cycle."""
    from unittest.mock import AsyncMock
    from twicc import timeline_decision_task as runtime

    order = []
    for name in ('_drop_old_source_misses', '_candidates', '_next_ready'):
        original = getattr(runtime, name)

        def recorded(*args, _name=name, _original=original, **kwargs):
            order.append(_name)
            return _original(*args, **kwargs)
        monkeypatch.setattr(runtime, name, recorded)

    async def scenario():
        _writer(monkeypatch)
        monkeypatch.setattr(runtime, '_wait', AsyncMock())
        worker = runtime.DecisionRuntime()
        await worker.schedule_cycle()
        await worker.stop()

    asyncio.run(scenario())
    assert order[0] == '_drop_old_source_misses'
    assert '_candidates' in order and '_next_ready' in order


def test_a_cycle_with_pending_sources_reads_only_its_sources_with_them(live_session, monkeypatch):
    """Pending sessions make every later read stale: the cycle's first job reads only sources."""
    from unittest.mock import AsyncMock
    from twicc import timeline_decision_task as runtime
    from twicc.core.services.session_timeline import record_event_sync

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    f.append(f.message('old', 'Old source text.'), capture=False)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [_native(f, 'never')._asdict()]})

    async def scenario():
        _writer(monkeypatch)
        monkeypatch.setattr(runtime, '_wait', AsyncMock())
        worker = runtime.DecisionRuntime()
        await worker.schedule_cycle()
        assert f.session.id in worker.pending_sources
        jobs = _count_jobs(monkeypatch)
        await worker.schedule_cycle()
        await worker.stop()
        return jobs

    jobs = asyncio.run(scenario())
    first = [job for job in jobs if job[0] == '_cycle_reads']
    assert first == [('_cycle_reads', 2)]  # Source boundaries and unbound turns only.
    # No read repeated: one effect read, one candidate read, one next ready read.
    assert sum(1 for name, _ in jobs if name in ('_effect_rows', '_candidates', '_next_ready')) == 3
