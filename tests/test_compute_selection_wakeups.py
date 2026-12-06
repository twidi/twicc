"""Coordinator registration, classification and deadline waits."""

import asyncio
import time

import pytest

from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.providers import background_compute_task as background
from tests.test_background_compute_recovery import keep_recovery_threads
from tests.unsynced_sqlite import unsynced_connect


@pytest.mark.django_db(transaction=True)
def test_initial_done_waits_for_completed_or_explicitly_blocked_roots(monkeypatch):
    from twicc.providers.compute_work import ComputeWorkState

    project = Project.objects.create(id='classification')
    Session.objects.create(id='eligible', project=project, provider=Provider.CLAUDE_CODE, mtime=1, file_path='/test/eligible')
    Session.objects.create(id='recent', project=project, provider=Provider.CLAUDE_CODE, mtime=time.time(), file_path='/test/recent')

    async def run():
        state = ComputeWorkState()
        barrier = asyncio.Event()
        admitted = asyncio.Event()
        release = asyncio.Event()
        async def initialize(job):
            admitted.set()
            await release.wait()
            raise RuntimeError('explicit blocked outcome')
        monkeypatch.setattr('twicc.providers.db_writer.submit_async_job', initialize)
        monkeypatch.setattr(background, 'start_compute_process', lambda ctx: None)
        from twicc.providers import db_writer
        db_writer.start_db_writer()
        ctx = background.ComputeContext(Provider.CLAUDE_CODE, 123, 'unused:factory')
        task = asyncio.create_task(background.start_background_compute_task(ctx, barrier, work_state=state))
        try:
            await asyncio.wait_for(admitted.wait(), 3)
            assert state.has_pending()
            assert not barrier.is_set()
            release.set()
            await asyncio.wait_for(barrier.wait(), 3)
            assert state.has_pending()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await db_writer.stop_db_writer()
        assert not state.has_pending()
        assert not state._source_wakeups
    asyncio.run(run())


pytest_plugins = ['tests.test_background_compute_recovery']


@pytest.fixture
def recovery_runtime(recovery_runtime, monkeypatch):
    """The recovery runtime of this module, on threads kept for the run."""
    keep_recovery_threads(monkeypatch, recovery_runtime[0])
    return recovery_runtime


@pytest.mark.django_db(transaction=True)
def test_recent_root_deadline_has_no_inventory_polling(recovery_runtime, monkeypatch):
    """Once only a recent root remains, the coordinator sleeps until its source-age deadline: one wait whose
    timeout is that deadline, no session read meanwhile. The deadline alone then admits the root.

    The clocks are virtual (``tests.shifted_clock``): the deadline passes when the test advances them, never
    while the worker starts or the machine is loaded."""
    from contextlib import closing
    from django.db import connection
    from twicc.providers.compute_selection import COMPUTE_MIN_SOURCE_AGE_SECONDS
    from twicc.providers.compute_work import ComputeWorkState
    from twicc.providers import db_writer
    from tests.shifted_clock import ShiftedClock, run_shifted
    from tests.test_background_compute_recovery import versions

    path, _ = recovery_runtime
    clock = ShiftedClock()
    monkeypatch.setattr(background, 'time', clock)
    # Changed just now: recent for COMPUTE_MIN_SOURCE_AGE_SECONDS of the frozen wall clock.
    with closing(unsynced_connect(path)) as database:
        database.execute("UPDATE core_session SET mtime=? WHERE id='faulty'", (clock.time(),))
        database.commit()
    reads = []
    ordinary = background.sync_to_async
    state = ComputeWorkState()
    # Each coordinator wait: its timeout, and the session reads done before it started.
    waits = []
    parked = asyncio.Event()
    ordinary_wait = background.wait_any

    async def recorded_wait(sources, timeout=None):
        waits.append((timeout, len(reads)))
        # A status poll lasts COMPUTE_STATUS_POLL_SECONDS; any longer wait is the idle one.
        if timeout is None or timeout > 1:
            parked.set()
        await ordinary_wait(sources, timeout)
    monkeypatch.setattr(background, 'wait_any', recorded_wait)

    def reader(function):
        def read():
            assert Provider.CLAUDE_CODE in state._source_wakeups
            def record(execute, sql, params, many, context):
                if 'core_session' in sql:
                    reads.append(sql)
                return execute(sql, params, many, context)
            with connection.execute_wrapper(record):
                return function()
        return ordinary(read)
    monkeypatch.setattr(background, 'sync_to_async', reader)

    async def run():
        db_writer.start_db_writer()
        ctx = background.ComputeContext(Provider.CLAUDE_CODE, 123, 'tests.test_background_compute_recovery:RecoveryCompute')
        task = asyncio.create_task(background.start_background_compute_task(ctx, asyncio.Event(), work_state=state))
        parked_wait = asyncio.create_task(parked.wait())
        try:
            # Generous: the first worker start of a test process starts its forkserver (tests.warm_spawn).
            await asyncio.wait((task, parked_wait), timeout=30, return_when=asyncio.FIRST_COMPLETED)
            assert parked.is_set() and not task.done()
            assert versions(path) == {'faulty': None, 'healthy': 123}
            assert state.has_pending()
            timeout, reads_before = waits[-1]
            # The idle wait ends at the recent root's deadline, not at a poll.
            assert timeout is not None
            assert COMPUTE_MIN_SOURCE_AGE_SECONDS / 2 < timeout <= COMPUTE_MIN_SOURCE_AGE_SECONDS
            # Nothing wakes it before the deadline: no new wait, no session read.
            wait_count = len(waits)
            await asyncio.sleep(.25)
            assert len(waits) == wait_count
            assert len(reads) == reads_before
            assert versions(path)['faulty'] is None
            assert state.has_pending()
            # The deadline passes: the root is admitted without any notification.
            clock.advance(COMPUTE_MIN_SOURCE_AGE_SECONDS + 1)
            await asyncio.wait_for(task, 10)
            assert versions(path) == {'faulty': 123, 'healthy': 123}
            assert not state.has_pending()
        finally:
            task.cancel()
            parked_wait.cancel()
            await asyncio.gather(task, parked_wait, return_exceptions=True)
            await db_writer.stop_db_writer()
    run_shifted(run(), clock)


@pytest.mark.django_db(transaction=True)
def test_selection_waits_create_no_task(recovery_runtime, monkeypatch):
    """The coordinator waits for its signals (selection change, stop, applied results, the worker's completion)
    with one future: no task per signal and per wait, through a run with a deadline wait and a status poll.

    The clocks are virtual (``tests.shifted_clock``): the run always reaches the deadline wait, which ends
    when the test advances them."""
    from contextlib import closing
    from twicc.providers.compute_selection import COMPUTE_MIN_SOURCE_AGE_SECONDS
    from twicc.providers.compute_work import ComputeWorkState
    from twicc.providers import db_writer
    from tests.shifted_clock import ShiftedClock, run_shifted
    from tests.test_background_compute_recovery import versions

    path, _ = recovery_runtime
    clock = ShiftedClock()
    monkeypatch.setattr(background, 'time', clock)
    # Changed just now: recent for COMPUTE_MIN_SOURCE_AGE_SECONDS of the frozen wall clock.
    with closing(unsynced_connect(path)) as database:
        database.execute("UPDATE core_session SET mtime=? WHERE id='faulty'", (clock.time(),))
        database.commit()
    created = []
    deadline_waits = []
    ordinary_wait = background.wait_any

    async def recorded_wait(sources, timeout=None):
        # A status poll lasts COMPUTE_STATUS_POLL_SECONDS; the longer wait is the one for the recent root.
        if timeout is not None and timeout > 1:
            deadline_waits.append(timeout)
            # Once the wait has its timer, the deadline passes. No task: the coordinator runs in the test's own.
            asyncio.get_running_loop().call_soon(clock.advance, COMPUTE_MIN_SOURCE_AGE_SECONDS + 1)
        await ordinary_wait(sources, timeout)
    monkeypatch.setattr(background, 'wait_any', recorded_wait)

    async def run():
        loop = asyncio.get_running_loop()

        def factory(loop, coro, **kwargs):
            created.append(getattr(coro, '__qualname__', type(coro).__name__))
            return asyncio.Task(coro, loop=loop, **kwargs)

        db_writer.start_db_writer()
        ctx = background.ComputeContext(Provider.CLAUDE_CODE, 123, 'tests.test_background_compute_recovery:RecoveryCompute')
        loop.set_task_factory(factory)
        try:
            # The guard runs on the shifted loop clock: it must outlast the advance.
            await asyncio.wait_for(
                background.start_background_compute_task(ctx, work_state=ComputeWorkState()),
                10 + COMPUTE_MIN_SOURCE_AGE_SECONDS + 1,
            )
        finally:
            loop.set_task_factory(None)
            await background.retire_compute_run(ctx)
            await db_writer.stop_db_writer()
        assert versions(path) == {'faulty': 123, 'healthy': 123}
    run_shifted(run(), clock)
    assert deadline_waits
    assert [name for name in created if name in ('Event.wait', 'Queue.get')] == []


@pytest.mark.django_db(transaction=True)
def test_an_applied_result_ends_the_selection_wait(recovery_runtime, monkeypatch):
    """The writer's applied results wake the coordinator: the run does not wait for the status poll."""
    from twicc.providers.compute_work import ComputeWorkState
    from twicc.providers import db_writer
    from tests.test_background_compute_recovery import versions

    path, _ = recovery_runtime
    # A poll far longer than the run: only the signals (an applied result first) can end a wait in time.
    monkeypatch.setattr(background, 'COMPUTE_STATUS_POLL_SECONDS', 30)

    async def run():
        db_writer.start_db_writer()
        ctx = background.ComputeContext(Provider.CLAUDE_CODE, 123, 'tests.test_background_compute_recovery:RecoveryCompute')
        try:
            await asyncio.wait_for(background.start_background_compute_task(ctx, work_state=ComputeWorkState()), 10)
        finally:
            await background.retire_compute_run(ctx)
            await db_writer.stop_db_writer()
        assert versions(path) == {'faulty': 123, 'healthy': 123}
    asyncio.run(run())


@pytest.mark.django_db(transaction=True)
def test_source_commit_during_final_idle_transition_restarts_selection(recovery_runtime, monkeypatch):
    from contextlib import closing
    from twicc.providers.compute_work import ComputeWorkState
    from twicc.providers import db_writer
    from tests.test_background_compute_recovery import versions

    path, _ = recovery_runtime
    state = ComputeWorkState()
    broadcast = background.broadcast_startup_progress
    injected = False

    async def progress(*args, **kwargs):
        nonlocal injected
        await broadcast(*args, **kwargs)
        if kwargs.get('completed') and not injected:
            injected = True
            with closing(unsynced_connect(path)) as database:
                database.execute("UPDATE core_session SET compute_version=NULL WHERE id='healthy'")
                database.commit()
            state.notify_source_changed(Provider.CLAUDE_CODE, 'healthy')
            await asyncio.sleep(0)

    monkeypatch.setattr(background, 'broadcast_startup_progress', progress)
    async def run():
        db_writer.start_db_writer()
        ctx = background.ComputeContext(Provider.CLAUDE_CODE, 123, 'tests.test_background_compute_recovery:RecoveryCompute')
        try:
            await asyncio.wait_for(background.start_background_compute_task(ctx, work_state=state), 10)
            assert injected
            assert versions(path) == {'faulty': 123, 'healthy': 123}
            assert not state._source_wakeups
        finally:
            await background.retire_compute_run(ctx)
            await db_writer.stop_db_writer()
    asyncio.run(run())


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('writer', ['initial_sync', 'migration'])
def test_invalidation_notifies_only_after_commit(monkeypatch, writer):
    from django.db import transaction
    from twicc.providers import compute_work, db_writer
    from twicc.providers.codex.rollout_migration import MarkSessionRebuildJob, _apply_mark_session_rebuild_job

    project = Project.objects.create(id='commit-notification')
    session = Session.objects.create(id='source', project=project, provider=Provider.CODEX,
                                     file_path='/test/source', compute_version=123)
    received = []
    monkeypatch.setattr(compute_work, 'notify_committed_source_changed', lambda *args: received.append(args))

    def apply():
        if writer == 'initial_sync':
            db_writer._apply_update_session_payload(db_writer.UpdateSessionPayload(
                Provider.CODEX, session, [], 0, 0, 100, True, False,
            ))
        else:
            _apply_mark_session_rebuild_job(MarkSessionRebuildJob(Provider.CODEX, session.id, None))

    with transaction.atomic():
        apply()
        assert received == []
        transaction.set_rollback(True)
    assert received == []
    with transaction.atomic():
        apply()
        assert received == []
    assert received == [(Provider.CODEX, 'source')]


@pytest.mark.django_db(transaction=True)
def test_higher_versions_do_not_keep_actual_work_pending(monkeypatch):
    from twicc.providers.compute_work import ComputeWorkState

    project = Project.objects.create(id='future-version')
    Session.objects.create(id='future', project=project, provider=Provider.CLAUDE_CODE,
                           file_path='/test/future', compute_version=124, mtime=1)
    monkeypatch.setattr(background, 'start_compute_process', lambda ctx: pytest.fail('no outdated native root'))
    progress = []
    async def broadcast(*args, **kwargs):
        progress.append((args[1:3], kwargs.get('completed')))
    monkeypatch.setattr(background, 'broadcast_startup_progress', broadcast)

    async def run():
        state = ComputeWorkState()
        ctx = background.ComputeContext(Provider.CLAUDE_CODE, 123, 'unused:factory')
        await asyncio.wait_for(background.start_background_compute_task(ctx, work_state=state), 2)
        assert not state.has_pending()
        assert progress[-1] == ((1, 1), True)
    asyncio.run(run())


@pytest.mark.django_db(transaction=True)
def test_writer_outcome_does_not_release_slot_before_worker_status(recovery_runtime, monkeypatch):
    from contextlib import closing
    from twicc.providers import db_writer
    from twicc.providers.compute_work import ComputeWorkState
    from tests.test_background_compute_recovery import versions

    path, _ = recovery_runtime
    with closing(unsynced_connect(path)) as database:
        database.execute("UPDATE core_session SET parent_session_id='healthy', type='subagent' WHERE id='faulty'")
        database.commit()
    withheld = []
    submitted = []
    start = background.start_compute_process
    submit = db_writer.submit_async_job

    def hold_status(ctx):
        start(ctx)
        ordinary = ctx.status_queue.put
        def put(status, *args, **kwargs):
            if status.get('session_id') == 'faulty':
                withheld.append((status, ordinary))
            else:
                ordinary(status, *args, **kwargs)
        ctx.status_queue.put = put

    async def record(job):
        if isinstance(job, db_writer.InitializeComputeStorageJob):
            submitted.append(job.session_id)
        return await submit(job)
    monkeypatch.setattr(background, 'start_compute_process', hold_status)
    monkeypatch.setattr(db_writer, 'submit_async_job', record)

    async def run():
        state = ComputeWorkState()
        db_writer.start_db_writer()
        ctx = background.ComputeContext(Provider.CLAUDE_CODE, 123, 'tests.test_background_compute_recovery:RecoveryCompute')
        task = asyncio.create_task(background.start_background_compute_task(ctx, work_state=state))
        try:
            async with asyncio.timeout(5):
                while versions(path)['faulty'] != 123 or not withheld:
                    await asyncio.sleep(.01)
            await asyncio.sleep(.1)
            assert submitted == ['faulty']
            assert state.has_pending()
            status, send = withheld.pop()
            send(status)
            await asyncio.wait_for(task, 5)
            assert submitted == ['faulty', 'healthy']
            assert not state.has_pending()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await db_writer.stop_db_writer()
    asyncio.run(run())


@pytest.mark.django_db(transaction=True)
def test_initial_progress_failure_recovers_without_releasing_actual_work(recovery_runtime, monkeypatch):
    from twicc.providers import db_writer
    from twicc.providers.compute_work import ComputeWorkState
    from tests.test_background_compute_recovery import versions

    path, _ = recovery_runtime
    state = ComputeWorkState()
    broadcast = background.broadcast_startup_progress
    first = True
    recovering, release = asyncio.Event(), asyncio.Event()

    async def progress(*args, **kwargs):
        nonlocal first
        if first:
            first = False
            raise RuntimeError('one initial progress failure')
        await broadcast(*args, **kwargs)

    async def retry(stop, delay):
        assert state.has_pending()
        recovering.set()
        await release.wait()
        return not stop.is_set()

    monkeypatch.setattr(background, 'broadcast_startup_progress', progress)
    monkeypatch.setattr(background, '_wait_for_retry_delay', retry)

    async def run():
        db_writer.start_db_writer()
        ctx = background.ComputeContext(Provider.CLAUDE_CODE, 123, 'tests.test_background_compute_recovery:RecoveryCompute')
        task = asyncio.create_task(background.start_background_compute_task(ctx, work_state=state))
        recovery_wait = asyncio.create_task(recovering.wait())
        try:
            await asyncio.wait(
                (task, recovery_wait), timeout=3,
                return_when=asyncio.FIRST_COMPLETED,
            )
            assert state.has_pending()
            assert not task.done()
            assert recovering.is_set()
            assert versions(path) == {'faulty': None, 'healthy': None}
            release.set()
            await asyncio.wait_for(task, 10)
            assert versions(path) == {'faulty': 123, 'healthy': 123}
            assert not state.has_pending()
        finally:
            release.set()
            task.cancel()
            recovery_wait.cancel()
            await asyncio.gather(task, recovery_wait, return_exceptions=True)
            await db_writer.stop_db_writer()
    asyncio.run(run())
