"""The export coordinator keeps live-share eligibility in memory.

A live slice of a session without a live share must not read the Share table,
reserve a generation, or wake the worker. Every in-process share mutation
updates the in-memory registry at once. A periodic reload covers expiry and
rows written outside the share mutation service.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from threading import Event

import pytest
from asgiref.sync import sync_to_async
from django.db.backends import utils as db_utils

from tests import test_inline_artifact_share_exports
from tests.test_inline_artifact_share_exports import create
from twicc.core.models import Share
from twicc.core.services import share_mutation
from twicc.inline_artifacts import share_exports as exports

case = test_inline_artifact_share_exports.case


@pytest.fixture
def share_reads(monkeypatch):
    """Count SQL statements on the Share table, from any thread."""
    statements = []
    original_execute, original_many = db_utils.CursorWrapper._execute, db_utils.CursorWrapper._executemany

    def execute(self, sql, *args):
        if '"core_share"' in sql:
            statements.append(sql)
        return original_execute(self, sql, *args)

    def executemany(self, sql, *args):
        if '"core_share"' in sql:
            statements.append(sql)
        return original_many(self, sql, *args)

    monkeypatch.setattr(db_utils.CursorWrapper, '_execute', execute)
    monkeypatch.setattr(db_utils.CursorWrapper, '_executemany', executemany)
    return statements


def counted_reloads(coordinator):
    calls = []
    original = coordinator._load_live_shares

    async def load():
        calls.append(1)
        return await original()

    coordinator._load_live_shares = load
    return calls


def recorded_reconciles(coordinator):
    seen = []
    changed = asyncio.Event()

    async def record(share_id, paths, **kwargs):
        seen.append(share_id)
        changed.set()

    coordinator._reconcile = record
    return seen, changed


# How often a wait looks at its condition, and for how long: only the first one is a wait a test pays.
POLL_SECONDS = 0.001
POLL_DEADLINE_SECONDS = 5


async def wait_idle(coordinator):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + POLL_DEADLINE_SECONDS
    while True:
        if (not coordinator._wake.is_set() and not coordinator._pending and not coordinator._active_paths
                and not coordinator._sweep):
            # One more turn lets the worker reach its wait.
            await asyncio.sleep(0.01)
            if not coordinator._wake.is_set() and not coordinator._pending:
                return
        assert loop.time() < deadline, 'coordinator never became idle'
        await asyncio.sleep(POLL_SECONDS)


async def wait_for(predicate):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + POLL_DEADLINE_SECONDS
    while not predicate():
        assert loop.time() < deadline, 'condition never became true'
        await asyncio.sleep(POLL_SECONDS)


def queues(coordinator, session_id):
    """Send one live slice and say whether it queued work for the worker."""
    coordinator._pending.clear()
    coordinator._wake.clear()
    coordinator.publication_changed(session_id)
    queued = session_id in coordinator._pending
    assert coordinator._wake.is_set() == queued
    return queued


def test_slices_without_live_share_never_read_share_table_or_wake(case, monkeypatch, share_reads):
    live = create(case, mode='live')

    async def scenario():
        coordinator = exports.InlineExportCoordinator()
        monkeypatch.setattr(exports, '_coordinator', coordinator)
        seen, changed = recorded_reconciles(coordinator)
        await coordinator.start()
        await wait_for(lambda: live.id in seen)
        await wait_idle(coordinator)
        reloads = counted_reloads(coordinator)
        share_reads.clear()
        seen.clear()
        for number in range(60):
            coordinator.publication_changed(f'unshared-{number}')
            coordinator.files_changed(f'unshared-{number}', ['inline-artifacts/widget/data/value'])
            coordinator.request_reconcile(f'unshared-{number}')
        assert not coordinator._wake.is_set()
        assert coordinator._pending == {}
        assert coordinator._reservations == {}
        await asyncio.sleep(0.1)
        assert share_reads == []
        assert seen == []
        # A slice of the shared session still reaches its share, with no full reload.
        changed.clear()
        coordinator.publication_changed(case.id)
        assert coordinator._wake.is_set()
        await asyncio.wait_for(changed.wait(), 5)
        assert seen == [live.id]
        assert reloads == []
        await coordinator.stop()

    asyncio.run(scenario())


async def loaded_coordinator(monkeypatch):
    coordinator = exports.InlineExportCoordinator()
    monkeypatch.setattr(exports, '_coordinator', coordinator)
    await coordinator._load_live_shares()
    return coordinator


def test_create_registers_live_share_without_reload(case, monkeypatch):
    async def scenario():
        coordinator = await loaded_coordinator(monkeypatch)
        reloads = counted_reloads(coordinator)
        assert not queues(coordinator, case.id)
        result = await share_mutation.create_share('session', session=case, options={'mode': 'live'})
        assert result.success, result.errors
        assert queues(coordinator, case.id)
        assert result.share_id in coordinator._reservations
        snapshot = await share_mutation.create_share('session', session=case, options={'mode': 'snapshot'})
        assert snapshot.success, snapshot.errors
        assert coordinator._shares[case.id] == {result.share_id}
        assert reloads == []

    asyncio.run(scenario())


@pytest.mark.parametrize('surface', ['service', 'payload'])
def test_share_mutations_update_memory_immediately(case, monkeypatch, surface):
    live = create(case, mode='live')

    async def scenario():
        coordinator = await loaded_coordinator(monkeypatch)
        reloads = counted_reloads(coordinator)
        share = await sync_to_async(Share.objects.select_related('session').get)(id=live.id)
        assert queues(coordinator, case.id)

        async def patch(fields):
            if surface == 'service':
                result = await share_mutation.patch_share(share, fields)
            else:
                if 'expires_at' in fields:
                    expires = fields['expires_at']
                    fields = {**fields, 'expires_at': expires.isoformat() if expires else None}
                result = await share_mutation.update_share_from_payload({'share_id': share.id, 'fields': fields})
            assert result.success, result.errors

        async def revoke(revoked):
            if surface == 'service':
                result = await share_mutation.revoke_share(share, revoked=revoked)
            elif revoked:
                result = await share_mutation.revoke_share_from_payload({'share_id': share.id})
            else:
                result = await share_mutation.unrevoke_share_from_payload({'share_id': share.id})
            assert result.success, result.errors

        share = await sync_to_async(Share.objects.select_related('session').get)(id=live.id)
        await patch({'options': {**share.options, 'include_inline_artifacts': False}})
        assert not queues(coordinator, case.id)
        share = await sync_to_async(Share.objects.select_related('session').get)(id=live.id)
        await patch({'options': {**share.options, 'include_inline_artifacts': True}})
        assert queues(coordinator, case.id)
        await revoke(True)
        assert not queues(coordinator, case.id)
        await revoke(False)
        assert queues(coordinator, case.id)
        await patch({'expires_at': datetime.now(tz=UTC) - timedelta(minutes=1)})
        assert not queues(coordinator, case.id)
        await patch({'expires_at': None})
        assert queues(coordinator, case.id)
        share = await sync_to_async(Share.objects.select_related('session').get)(id=live.id)
        await patch({'options': {**share.options, 'mode': 'snapshot'}})
        assert not queues(coordinator, case.id)
        share = await sync_to_async(Share.objects.select_related('session').get)(id=live.id)
        await patch({'options': {**share.options, 'mode': 'live'}})
        assert queues(coordinator, case.id)
        if surface == 'service':
            assert (await share_mutation.delete_share(share)).success
        else:
            assert (await share_mutation.delete_share_from_payload({'share_id': share.id})).success
        assert not queues(coordinator, case.id)
        assert case.id not in coordinator._shares
        assert reloads == []

    asyncio.run(scenario())


def test_expiry_is_checked_in_memory(case, monkeypatch):
    now = datetime.now(tz=UTC)

    async def scenario():
        coordinator = await loaded_coordinator(monkeypatch)
        reloads = counted_reloads(coordinator)
        options = {'mode': 'live'}
        coordinator.register_share('shr_memory', case.id, options, supported=True, active=True,
                                   expires_at=now + timedelta(hours=1))
        assert queues(coordinator, case.id)
        monkeypatch.setattr(exports, '_utcnow', lambda: now + timedelta(hours=2))
        assert not queues(coordinator, case.id)
        assert case.id not in coordinator._shares
        # Extending an expired share is an access change: it supersedes and requeues.
        before = exports._generations.get(exports._root_key('shr_memory'), 0)
        coordinator._worker = object()
        try:
            coordinator._pending.clear()
            coordinator.register_share('shr_memory', case.id, options, supported=True, active=True,
                                       expires_at=now + timedelta(hours=3))
        finally:
            coordinator._worker = None
        assert exports._generations.get(exports._root_key('shr_memory'), 0) > before
        assert coordinator._pending[case.id] is None
        # Same rule when no event saw the expiry before the extension.
        assert queues(coordinator, case.id)
        monkeypatch.setattr(exports, '_utcnow', lambda: now + timedelta(hours=4))
        before = exports._generations.get(exports._root_key('shr_memory'), 0)
        coordinator._worker = object()
        try:
            coordinator._pending.clear()
            coordinator.register_share('shr_memory', case.id, options, supported=True, active=True,
                                       expires_at=now + timedelta(hours=5))
        finally:
            coordinator._worker = None
        assert exports._generations.get(exports._root_key('shr_memory'), 0) > before
        assert coordinator._pending[case.id] is None
        assert reloads == []

    asyncio.run(scenario())


def test_periodic_reload_honours_out_of_band_rows(case, monkeypatch, share_reads):
    async def scenario():
        coordinator = exports.InlineExportCoordinator()
        monkeypatch.setattr(exports, '_coordinator', coordinator)
        seen, changed = recorded_reconciles(coordinator)
        await coordinator.start()
        await wait_idle(coordinator)
        # A row written outside the share mutation service stays unknown until a reload.
        row = await sync_to_async(Share.objects.create)(
            id='shr_outband', token='o' * 64, kind='session', session=case, options={'mode': 'live'})
        assert not queues(coordinator, case.id)
        reloads = counted_reloads(coordinator)
        coordinator.RELOAD_INTERVAL = 0.005
        coordinator._next_reload = asyncio.get_running_loop().time()
        coordinator._wake.set()
        await asyncio.wait_for(changed.wait(), 5)
        # The reload reconciles the newly discovered share at once.
        assert seen == [row.id]
        assert reloads
        assert coordinator._shares[case.id] == {row.id}
        # Out-of-band expiry and deletion leave memory at the next reload.
        await sync_to_async(Share.objects.filter(id=row.id).update)(
            expires_at=datetime.now(tz=UTC) - timedelta(seconds=1))
        reloads.clear()
        await wait_for(lambda: len(reloads) >= 2)
        assert case.id not in coordinator._shares
        await sync_to_async(Share.objects.filter(id=row.id).update)(expires_at=None)
        await wait_for(lambda: case.id in coordinator._shares)
        await sync_to_async(Share.objects.filter(id=row.id).delete)()
        await wait_for(lambda: case.id not in coordinator._shares)
        coordinator.RELOAD_INTERVAL = 3600
        await coordinator.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize('change', ['register', 'revoke', 'forget'])
def test_registration_during_reload_wins_over_older_rows(case, monkeypatch, change):
    live = create(case, mode='live') if change != 'register' else None

    async def scenario():
        coordinator = await loaded_coordinator(monkeypatch)
        entered, resume = Event(), Event()
        original = coordinator._fetch_share_rows

        def paused():
            rows = original()
            entered.set()
            assert resume.wait(5)
            return rows

        coordinator._fetch_share_rows = paused
        load = asyncio.create_task(coordinator._load_live_shares())
        assert await asyncio.to_thread(entered.wait, 5)
        if change == 'register':
            coordinator.register_share('shr_newer', case.id, {'mode': 'live'}, supported=True, active=True)
        elif change == 'revoke':
            coordinator.register_share(live.id, case.id, live.options, supported=True, active=False)
        else:
            coordinator.forget_share(live.id)
        resume.set()
        await load
        assert queues(coordinator, case.id) == (change == 'register')

    asyncio.run(scenario())


def test_missed_data_obligation_follows_live_shares(case, monkeypatch):
    live = create(case, mode='live')

    async def scenario():
        coordinator = await loaded_coordinator(monkeypatch)
        coordinator._missed_data.update({case.id, 'unshared'})
        # A live share with missed boot data gets a whole-data pass.
        assert queues(coordinator, case.id)
        assert coordinator._pending[case.id] is None
        # Without a live share, the obligation has no consumer: drop it, never wake.
        assert not queues(coordinator, 'unshared')
        assert 'unshared' not in coordinator._missed_data
        # A share that becomes eligible again queues a whole-data pass by itself.
        coordinator.register_share(live.id, case.id, live.options, supported=True, active=False)
        assert not queues(coordinator, case.id)
        assert case.id not in coordinator._missed_data
        coordinator._worker = object()
        try:
            coordinator._pending.clear()
            coordinator.register_share(live.id, case.id, live.options, supported=True, active=True)
        finally:
            coordinator._worker = None
        assert coordinator._pending[case.id] is None

    asyncio.run(scenario())


def test_created_share_expires_in_memory(case, monkeypatch):
    now = datetime.now(tz=UTC)

    async def scenario():
        coordinator = await loaded_coordinator(monkeypatch)
        reloads = counted_reloads(coordinator)
        result = await share_mutation.create_share('session', session=case, options={'mode': 'live'},
                                                   expires_at=now + timedelta(hours=1))
        assert result.success, result.errors
        assert queues(coordinator, case.id)
        monkeypatch.setattr(exports, '_utcnow', lambda: now + timedelta(hours=2))
        assert not queues(coordinator, case.id)
        assert reloads == []

    asyncio.run(scenario())


@pytest.mark.parametrize('caller', ['inline_exports', 'view_flush'])
def test_read_only_broadcast_with_stale_row_keeps_newer_registration(case, monkeypatch, caller):
    from twicc.share import view_tracking

    snapshot = create(case, mode='snapshot')
    stale = Share.objects.select_related('session').get(id=snapshot.id)
    real_broadcast = share_mutation.broadcast_share_updated

    async def broadcast_stale_row(share, **kwargs):
        # The caller loaded its row before the mutation below committed and registered.
        await real_broadcast(stale, **kwargs)

    async def scenario():
        coordinator = await loaded_coordinator(monkeypatch)
        assert not queues(coordinator, case.id)
        fresh = await sync_to_async(Share.objects.select_related('session').get)(id=snapshot.id)
        result = await share_mutation.patch_share(fresh, {'options': {**fresh.options, 'mode': 'live'}})
        assert result.success, result.errors
        assert queues(coordinator, case.id)
        monkeypatch.setattr(share_mutation, 'broadcast_share_updated', broadcast_stale_row)
        if caller == 'inline_exports':
            await exports.broadcast_inline_exports(snapshot.id)
        else:
            async def unlocked(factory):
                return await factory()

            async def quiet(share):
                return None

            monkeypatch.setattr('twicc.providers.db_writer.run_under_db_write_lock', unlocked)
            monkeypatch.setattr(view_tracking, '_FLUSH_INTERVAL', 0.01)
            monkeypatch.setattr(view_tracking, '_maybe_notify', quiet)
            monkeypatch.setattr(view_tracking, '_pending', {
                snapshot.id: [('2026-01-01T00:00:00+00:00', '1.1.1.1', 'UA')]})
            stop = asyncio.Event()
            flush = asyncio.create_task(view_tracking.start_share_view_flush_task(stop))
            await wait_for(lambda: not view_tracking._pending)
            # The task ends after the pass that took the views: its write and its broadcast are done.
            stop.set()
            await flush
            assert (await sync_to_async(Share.objects.get)(id=snapshot.id)).view_count == 1
        assert queues(coordinator, case.id)
        assert coordinator._shares[case.id] == {snapshot.id}

    asyncio.run(scenario())


def test_failed_periodic_reload_keeps_registry_and_worker(case, monkeypatch):
    from django.db import OperationalError

    live = create(case, mode='live')

    async def scenario():
        coordinator = exports.InlineExportCoordinator()
        monkeypatch.setattr(exports, '_coordinator', coordinator)
        seen, changed = recorded_reconciles(coordinator)
        await coordinator.start()
        await wait_idle(coordinator)
        failures = []
        original = coordinator._fetch_share_rows

        def failing():
            if not failures:
                failures.append(1)
                raise OperationalError('database is locked')
            return original()

        coordinator._fetch_share_rows = failing
        coordinator._next_reload = asyncio.get_running_loop().time()
        coordinator._wake.set()
        await wait_for(lambda: failures)
        await wait_idle(coordinator)
        # The worker survives with its previous registry and retries later.
        assert not coordinator._worker.done()
        assert coordinator._shares[case.id] == {live.id}
        assert coordinator._next_reload > asyncio.get_running_loop().time() + 30
        seen.clear()
        changed.clear()
        coordinator.publication_changed(case.id)
        await asyncio.wait_for(changed.wait(), 5)
        assert seen == [live.id]
        # The next due reload reads the table again.
        reloads = counted_reloads(coordinator)
        coordinator._next_reload = asyncio.get_running_loop().time()
        coordinator._wake.set()
        await wait_for(lambda: reloads)
        await wait_idle(coordinator)
        await coordinator.stop()

    asyncio.run(scenario())
