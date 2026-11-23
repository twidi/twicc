"""The periodic content maintenance pass redoes nothing a previous pass already settled."""

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from django.utils import timezone

from tests import content_storage_helpers, test_content_storage_admission
from tests.content_storage_helpers import _public_dictionary
from tests.test_content_root_state import session
from twicc import content_maintenance_task as maintenance
from twicc.core.content_storage.maintenance_cache import MaintenanceSessionCache
from twicc.core.models import ContentCompressionSweep, Session, SessionItem
from twicc.providers.compute_work import ComputeWorkState

content_row_factory = content_storage_helpers.content_row_factory
writer_state = test_content_storage_admission.writer_state
pytestmark = pytest.mark.django_db


@pytest.fixture
def session_cache():
    cache = MaintenanceSessionCache()
    yield cache
    cache.close()


def owner(name, *, cold):
    from twicc.providers.helpers import get_provider_helpers

    _public_dictionary('codex')
    age = timedelta(days=31) if cold else timedelta(days=1)
    return session(name, archived=True, created_at=timezone.now() - age, content_storage_version=1,
                   storage_incarnation=f'inc-{name}', content_state_epoch=0,
                   compute_version=get_provider_helpers('codex').current_compute_version)


def referenced(row, by, line=1):
    SessionItem.objects.create(session=by, line_num=line, content='', current_content=row)
    return row


def state(**fields):
    now = timezone.now()
    return maintenance.SweepState(fields.get('completed_at', now), fields.get('full_completed_at', now),
                                  frozenset(fields.get('cold', ())), fields.get('policies', {}))


# A: the schedule survives a restart.

def test_a_restart_soon_after_a_pass_waits_a_day_after_it():
    now = timezone.now()
    assert maintenance.first_pass_delay(None, now) == maintenance.INITIAL_DELAY
    recent = state(completed_at=now - timedelta(hours=2))
    assert maintenance.first_pass_delay(recent, now) == pytest.approx(maintenance.INTERVAL - 2 * 3600)
    old = state(completed_at=now - timedelta(days=3))
    assert maintenance.first_pass_delay(old, now) == maintenance.INITIAL_DELAY
    ahead = state(completed_at=now + timedelta(days=5))  # The clock moved back since that pass.
    assert maintenance.first_pass_delay(ahead, now) == maintenance.INTERVAL


@pytest.mark.django_db(transaction=True)
def test_a_completed_pass_records_its_cold_sessions_and_the_next_start_waits(
    writer_state, compute_executor_started, monkeypatch, settings,
):
    settings.SESSION_DIRS_CLEANUP_ENABLED = False
    cold, hot = owner('cold', cold=True), owner('hot', cold=False)
    timeouts = []

    async def wait(stop, wake, timeout):
        timeouts.append(timeout)
        stop.set()

    monkeypatch.setattr(maintenance, 'INITIAL_DELAY', 0)
    monkeypatch.setattr(maintenance, '_wait', wait)
    asyncio.run(maintenance.start_content_maintenance_task(asyncio.Event(), compute_work=ComputeWorkState()))
    sweep = ContentCompressionSweep.objects.get()
    assert sweep.full_completed_at == sweep.completed_at  # The first pass is a full one.
    assert set(sweep.cold_session_ids) == {cold.id} and hot.id not in sweep.cold_session_ids
    assert sweep.policy_versions == maintenance.compression_policy_versions()
    passes = []
    monkeypatch.setattr(maintenance, 'read_sweep_state', lambda: (passes.append(True), maintenance.SweepState(
        sweep.completed_at, sweep.full_completed_at, frozenset(sweep.cold_session_ids), sweep.policy_versions))[1])
    timeouts.clear()
    asyncio.run(maintenance.start_content_maintenance_task(asyncio.Event(), compute_work=ComputeWorkState()))
    assert passes == [True]  # Read once for the schedule: no pass ran.
    assert timeouts[0] == pytest.approx(maintenance.INTERVAL, abs=60)


# B: an incremental pass reads only the content of sessions turned cold since the previous pass.

def test_a_full_pass_is_due_weekly_or_on_a_policy_change():
    now = timezone.now()
    policies = {'codex': 'v1'}
    assert maintenance.full_pass_due(None, now, policies)
    assert not maintenance.full_pass_due(state(policies=policies), now, policies)
    assert maintenance.full_pass_due(state(policies=policies, full_completed_at=None), now, policies)
    week = now - maintenance.FULL_PASS_INTERVAL
    assert maintenance.full_pass_due(state(policies=policies, full_completed_at=week), now, policies)
    assert maintenance.full_pass_due(state(policies={'codex': 'v0'}), now, policies)


def test_only_the_rows_of_sessions_turned_cold_are_candidates(content_row_factory, session_cache):
    turned = owner('turned', cold=True)
    already = owner('already', cold=True)
    hot = owner('hot', cold=False)
    mine = referenced(content_row_factory('turned cold ' * 200, False, session_ids=[turned.id]), turned)
    shared = content_row_factory('shared with a hot owner ' * 200, False, session_ids=[turned.id, hot.id])
    referenced(shared, turned, 2)
    referenced(shared, hot)
    referenced(content_row_factory('already cold ' * 200, False, session_ids=[already.id]), already)
    referenced(content_row_factory('compressed ' * 200, True, session_ids=[turned.id]), turned, 3)

    cold_now = maintenance.cold_session_ids(session_cache, timezone.now())
    assert cold_now == {turned.id, already.id}
    candidates = maintenance.compression_candidates(cold_now - {already.id})
    assert candidates == sorted([mine.id, shared.id])  # Plaintext only, of the newly cold session only.
    page = maintenance.prepare_compression_batch(0, session_cache=session_cache, candidates=candidates)
    assert page.done and page.counts.scanned == 2 and page.counts.ineligible_owners == 1
    assert [entry.candidate.content_id for entry in page.entries] == [mine.id]


def test_a_candidate_page_skips_rows_compressed_since_their_selection(content_row_factory, session_cache):
    from twicc.core.models import SessionItemContent

    turned = owner('turned', cold=True)
    rows = [referenced(content_row_factory(f'row {n} ' * 200, False, session_ids=[turned.id]), turned, n)
            for n in range(1, 4)]
    candidates = [row.id for row in rows]
    SessionItemContent.objects.filter(pk__in=candidates[:2]).update(codec='zstd')
    first = maintenance.prepare_compression_batch(0, 2, session_cache=session_cache, candidates=candidates)
    assert (first.cursor, first.done, first.entries) == (candidates[1], False, ())
    second = maintenance.prepare_compression_batch(first.cursor, 2, session_cache=session_cache, candidates=candidates)
    assert second.done and [entry.candidate.content_id for entry in second.entries] == [candidates[2]]


@pytest.mark.django_db(transaction=True)
def test_an_incremental_pass_reads_no_row_of_an_already_cold_session(
    content_row_factory, writer_state, compute_executor_started, monkeypatch, settings,
):
    settings.SESSION_DIRS_CLEANUP_ENABLED = False
    turned, already = owner('turned', cold=True), owner('already', cold=True)
    mine = referenced(content_row_factory('turned cold ' * 200, False, session_ids=[turned.id]), turned)
    referenced(content_row_factory('already cold ' * 200, False, session_ids=[already.id]), already)
    ContentCompressionSweep.objects.create(
        completed_at=timezone.now() - timedelta(days=2), full_completed_at=timezone.now() - timedelta(days=2),
        cold_session_ids=[already.id], policy_versions=maintenance.compression_policy_versions())
    pages = []
    original = maintenance.prepare_compression_batch

    def batch(*args, **kwargs):
        pages.append(kwargs.get('candidates'))
        return original(*args, **kwargs)

    async def wait(stop, wake, timeout):
        stop.set()

    monkeypatch.setattr(maintenance, 'INITIAL_DELAY', 0)
    monkeypatch.setattr(maintenance, 'prepare_compression_batch', batch)
    monkeypatch.setattr(maintenance, '_wait', wait)
    asyncio.run(maintenance.start_content_maintenance_task(asyncio.Event(), compute_work=ComputeWorkState()))
    assert pages and all(candidates == [mine.id] for candidates in pages)
    mine.refresh_from_db()
    assert mine.codec == 'zstd'
    sweep = ContentCompressionSweep.objects.get()
    assert set(sweep.cold_session_ids) == {turned.id, already.id}
    assert sweep.full_completed_at < sweep.completed_at  # An incremental pass keeps the last full one.


# C: a current certificate spares the probe, and a probe that proves plaintext certifies.

@pytest.mark.django_db(transaction=True)
def test_a_certified_hot_session_is_not_probed_and_a_proven_one_gets_certified(
    writer_state, monkeypatch, session_cache,
):
    certified, proven = owner('certified', cold=False), owner('proven', cold=False)
    Session.objects.filter(pk=certified.id).update(content_state_epoch=4, plaintext_verified_epoch=4)
    Session.objects.filter(pk=proven.id).update(content_state_epoch=7)
    probed = []
    original = maintenance.session_plaintext_metadata
    monkeypatch.setattr(maintenance, 'session_plaintext_metadata',
                        lambda session_id, **kwargs: probed.append(session_id) or original(session_id, **kwargs))
    plan = maintenance.recovery_promotion_plan([certified.id, proven.id], session_cache, skip_certified=True)
    assert probed == [proven.id]
    assert plan.targets == set() and plan.proven == {proven.id: (f'inc-{proven.id}', 7)}
    probed.clear()
    full = maintenance.recovery_promotion_plan([certified.id, proven.id], session_cache)
    assert sorted(probed) == sorted([certified.id, proven.id])  # A full pass probes every hot session.
    assert set(full.proven) == {proven.id}  # Already certified at its epoch: nothing to write.
    assert maintenance.certify_proven_sessions(plan.proven, frozenset()) == 1
    assert Session.objects.get(pk=proven.id).plaintext_verified_epoch == 7
    Session.objects.filter(pk=proven.id).update(content_state_epoch=8, plaintext_verified_epoch=None)
    # A reference change since the probe moved the epoch: the old proof certifies nothing.
    assert maintenance.certify_proven_sessions(plan.proven, frozenset()) == 0
    assert Session.objects.get(pk=proven.id).plaintext_verified_epoch is None
    # Nor does a proof of another storage incarnation (a rewritten history).
    assert maintenance.certify_proven_sessions({proven.id: ('rewritten', 8)}, frozenset()) == 0
    assert Session.objects.get(pk=proven.id).plaintext_verified_epoch is None


@pytest.mark.django_db(transaction=True)
def test_a_certificate_skips_the_probe_only_while_persisted_policy_holds_the_session_hot(
    writer_state, monkeypatch, session_cache,
):
    from twicc.core.content_storage.lifecycle import active_session_ids

    revived = owner('revived', cold=True)  # Hot only through runtime activity.
    Session.objects.filter(pk=revived.id).update(content_state_epoch=2, plaintext_verified_epoch=2)
    probed = []
    original = maintenance.session_plaintext_metadata
    monkeypatch.setattr(maintenance, 'session_plaintext_metadata',
                        lambda session_id, **kwargs: probed.append(session_id) or original(session_id, **kwargs))
    token = active_session_ids.set(frozenset({revived.id}))
    try:
        maintenance.recovery_promotion_plan([revived.id], session_cache, skip_certified=True)
    finally:
        active_session_ids.reset(token)
    assert probed == [revived.id]


@pytest.mark.django_db(transaction=True)
def test_a_session_whose_epoch_was_never_set_gets_certified_at_epoch_zero(writer_state, session_cache):
    """Most hot subagents never had a reference change: their epoch is still unset."""
    child = owner('child', cold=False)
    Session.objects.filter(pk=child.id).update(content_state_epoch=None)
    plan = maintenance.recovery_promotion_plan([child.id], session_cache, skip_certified=True)
    assert plan.proven == {child.id: (f'inc-{child.id}', None)}
    assert maintenance.certify_proven_sessions(plan.proven, frozenset()) == 1
    assert Session.objects.filter(pk=child.id).values_list('content_state_epoch', 'plaintext_verified_epoch').get() == (0, 0)
    probed = maintenance.recovery_promotion_plan([child.id], session_cache, skip_certified=True)
    assert probed.proven == {} and session_cache.statistics['recovery_reference_probes'] == 1
    # A reference change after the probe sets the epoch: the unset-epoch proof certifies nothing.
    Session.objects.filter(pk=child.id).update(content_state_epoch=1, plaintext_verified_epoch=None)
    assert maintenance.certify_proven_sessions({child.id: (f'inc-{child.id}', None)}, frozenset()) == 0
    assert Session.objects.filter(pk=child.id).values_list('content_state_epoch', 'plaintext_verified_epoch').get() == (1, None)


@pytest.mark.django_db(transaction=True)
def test_a_cold_session_proven_at_the_probe_gets_no_certificate(writer_state, session_cache):
    from twicc.core.content_storage.transactions import immediate_content_transaction
    from twicc.core.content_storage.state import certify_observed_plaintext_session

    cold = owner('cold', cold=True)
    with immediate_content_transaction():
        assert not certify_observed_plaintext_session(cold.id, f'inc-{cold.id}', 0)
    assert Session.objects.get(pk=cold.id).plaintext_verified_epoch is None


# D: the folder ownership index answers as the pairwise comparison does.

def test_the_folder_index_matches_the_pairwise_rule(tmp_path):
    from twicc.session_dirs_cleanup_task import _FolderUsers, _uses_folder

    root = tmp_path / 'scratch'
    for name in ('a', 'a/nested', 'b', 'target'):
        (root / name).mkdir(parents=True)
    (root / 'link').symlink_to(root / 'target')
    shared = [root / 'a' / 'nested', root / 'link', tmp_path]
    folders = [root / name for name in ('a', 'b', 'target', 'link', 'missing')] + [root / 'a' / 'nested' / 'deep']
    for paths in (shared[:1], shared[:2], shared[1:2], [root / 'b' / 'x'], []):
        users = _FolderUsers(paths)
        for folder in folders:
            assert users.uses(folder) == any(_uses_folder(path, folder) for path in paths), (paths, folder)


def test_an_unreadable_shared_path_protects_every_folder(tmp_path, monkeypatch):
    from twicc.session_dirs_cleanup_task import _FolderUsers

    loop = tmp_path / 'loop'
    loop.symlink_to(loop)
    original = Path.resolve

    def resolve(self, *args, **kwargs):
        if self == loop:
            raise RuntimeError('symlink loop')
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, 'resolve', resolve)
    assert _FolderUsers([loop]).uses(tmp_path / 'anything')
    assert not _FolderUsers([tmp_path / 'x']).uses(tmp_path / 'y')


# The dispatcher never awaits a background grant, whatever foreground demand arrives.

def _hot_root(name):
    root = owner(name, cold=False)
    Session.objects.filter(pk=root.id).update(content_state_epoch=0)
    return root


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('recorded', [False, True], ids=['full', 'incremental'])
def test_a_foreground_promotion_during_the_probe_does_not_stall_the_pass(
    writer_state, compute_executor_started, monkeypatch, settings, recorded,
):
    settings.SESSION_DIRS_CLEANUP_ENABLED = False
    root = _hot_root('root')
    if recorded:
        ContentCompressionSweep.objects.create(
            completed_at=timezone.now() - timedelta(days=2), full_completed_at=timezone.now() - timedelta(days=1),
            cold_session_ids=[], policy_versions=maintenance.compression_policy_versions())
    original = maintenance.recovery_promotion_plan
    probes = []

    def plan(ids, cache, **kwargs):
        probes.append(kwargs.get('skip_certified'))
        # A foreground promotion request registers its demand while the probe runs.
        maintenance.request_root_promotion(root.id)
        return original(ids, cache, **kwargs)

    async def wait(stop, wake, timeout):
        if timeout is None or timeout > 1:
            stop.set()
        await asyncio.sleep(0)

    original_batch = maintenance.prepare_compression_batch

    def batch(*args, **kwargs):
        # Another one arrives on the last compression page, right before the pass records its state.
        maintenance.request_root_promotion(root.id)
        return original_batch(*args, **kwargs)

    from twicc.providers import db_writer
    from twicc.providers.write_coordinator import WritePriority

    coordinator = db_writer.get_write_coordinator()
    real_acquire = coordinator.acquire
    awaited_background = []

    async def acquire(resources, priority):
        # A queued background grant waits for every foreground demand: the dispatcher never awaits one.
        if priority is WritePriority.BACKGROUND:
            awaited_background.append(resources)
        return await real_acquire(resources, priority)

    monkeypatch.setattr(coordinator, 'acquire', acquire)
    monkeypatch.setattr(maintenance, 'INITIAL_DELAY', 0)
    monkeypatch.setattr(maintenance, 'recovery_promotion_plan', plan)
    monkeypatch.setattr(maintenance, 'prepare_compression_batch', batch)
    monkeypatch.setattr(maintenance, '_wait', wait)

    async def run():
        await asyncio.wait_for(
            maintenance.start_content_maintenance_task(asyncio.Event(), compute_work=ComputeWorkState()), timeout=30)

    asyncio.run(run())
    sweep = ContentCompressionSweep.objects.get()
    assert sweep.completed_at > timezone.now() - timedelta(minutes=1)
    assert Session.objects.get(pk=root.id).plaintext_verified_epoch == 0
    # Startup recovery trusts certificates; the periodic pass does too unless it is a full one.
    assert probes == [True, recorded]
    assert awaited_background == []


@pytest.mark.django_db(transaction=True)
def test_certifications_are_written_one_page_per_lease(writer_state, compute_executor_started, monkeypatch, settings):
    settings.SESSION_DIRS_CLEANUP_ENABLED = False
    roots = [_hot_root(f'root-{n}') for n in range(3)]
    ContentCompressionSweep.objects.create(
        completed_at=timezone.now(), full_completed_at=timezone.now(), cold_session_ids=[],
        policy_versions=maintenance.compression_policy_versions())
    batches = []
    original = maintenance.certify_proven_sessions

    def certify(proven, active):
        batches.append(len(proven))
        return original(proven, active)

    async def wait(stop, wake, timeout):
        if timeout is None or timeout > 1:
            stop.set()
        await asyncio.sleep(0)

    monkeypatch.setattr(maintenance, 'TREE_PAGE_SIZE', 2)
    monkeypatch.setattr(maintenance, 'certify_proven_sessions', certify)
    monkeypatch.setattr(maintenance, '_wait', wait)
    asyncio.run(maintenance.start_content_maintenance_task(asyncio.Event(), compute_work=ComputeWorkState()))
    assert batches == [2, 1]
    assert all(Session.objects.get(pk=root.id).plaintext_verified_epoch == 0 for root in roots)


@pytest.mark.django_db(transaction=True)
def test_a_hot_subagent_under_a_cold_root_is_probed_once(writer_state, session_cache):
    from twicc.providers.helpers import get_provider_helpers

    root = owner('root', cold=True)
    child = session('child', type='subagent', parent_session=root, created_at=timezone.now() - timedelta(days=1),
                    content_storage_version=1, storage_incarnation='inc-child',
                    compute_version=get_provider_helpers('codex').current_compute_version)
    first = maintenance.recovery_promotion_plan([root.id, child.id], session_cache, skip_certified=True)
    assert first.targets == set() and set(first.proven) == {child.id}  # The cold root is not probed.
    assert maintenance.certify_proven_sessions(first.proven, frozenset()) == 1
    probes = session_cache.statistics['recovery_reference_probes']
    again = maintenance.recovery_promotion_plan([root.id, child.id], session_cache, skip_certified=True)
    assert again.proven == {} and session_cache.statistics['recovery_reference_probes'] == probes
