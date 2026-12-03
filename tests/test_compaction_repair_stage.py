"""The Codex compaction history repair stage of the daily maintenance (design §5, §7).

The stage walks the Codex sessions page by page, prepares one item at a time, publishes each plan through
one background write, and keeps its restart hint and done marker (§7.5, §7.6). The fakes run every ORM call
off the event loop thread, as the codec worker and the writer do.
"""

import asyncio
import itertools
import logging
import time

import pytest
from django.utils import timezone

from tests import test_content_storage_admission
from tests.test_compaction_repair import IMAGE, compacted, decoded, make_item, make_session, merge_pair, reduced
from tests.test_content_compression_sweep import _hot_root
from twicc import content_maintenance_task as maintenance
from twicc.core.content_storage import compaction_repair
from twicc.core.content_storage.compaction_repair import (
    RepairState,
    publish_repair,
    read_repair_state,
    repair_candidates,
    repair_session_page,
    write_repair_done,
    write_repair_hint,
)
from twicc.core.content_storage.maintenance_metrics import MaintenanceMetrics
from twicc.core.enums import ItemKind
from twicc.core.models import ContentCompressionSweep, SessionItem, SessionItemContent
from twicc.providers.compute_work import ComputeWorkState

writer_state = test_content_storage_admission.writer_state
# ``immediate_content_transaction()`` refuses to run inside the plain ``django_db`` atomic wrapper.
pytestmark = pytest.mark.django_db(transaction=True)

STATE_WRITERS = (write_repair_hint, write_repair_done)


@pytest.fixture
def sweep_row():
    """The row a recorded maintenance pass leaves: the stage runs only after it exists."""
    return ContentCompressionSweep.objects.create(pk=1, completed_at=timezone.now())


@pytest.fixture
def maintenance_logs(caplog, monkeypatch):
    monkeypatch.setattr(maintenance.logger, 'disabled', False)
    monkeypatch.setattr(maintenance.logger, 'propagate', True)
    caplog.set_level(logging.INFO, logger=maintenance.__name__)
    return caplog


@pytest.fixture
def walk_clock(monkeypatch):
    """Each clock read advances 125 ms: a walk reads the clock at its start and at its end only."""
    ticks = itertools.count()
    monkeypatch.setattr(maintenance, 'perf_counter', lambda: next(ticks) * 0.125)


def walk_summaries(logs):
    """The arguments of every end-of-walk line: (end, committed, stale, refused, failed, elapsed ms, max hold ms)."""
    return [record.args for record in logs.records
            if record.name == maintenance.__name__ and record.msg.startswith('Compaction history repair walk ')]


class Fakes:
    """The stage's three callables. Each records what it runs; each runs its ORM work in a worker thread."""

    def __init__(self, outcomes=None, after_publish=None, after_prepare=None, holds=None):
        # (function, args) for every ``prepare`` and ``write_state`` call, in order.
        self.ran = []
        # Item id of every ``publish_one`` call, in order.
        self.published = []
        # Scripted ``publish_one`` results by item id; an absent id is published for real.
        self.outcomes = outcomes or {}
        # Scripted publication hold, in ms, by item id; an absent id holds 0 ms.
        self.holds = holds or {}
        self.after_publish = after_publish
        # Called as ``after_prepare(fakes, function, result)`` after each ``prepare`` call.
        self.after_prepare = after_prepare
        self.stop_event = asyncio.Event()

    async def prepare(self, function, *args):
        self.ran.append((function, args))
        result = await asyncio.to_thread(function, *args)
        if self.after_prepare is not None:
            self.after_prepare(self, function, result)
        return result

    async def publish_one(self, plan):
        self.published.append(plan.item_id)
        if plan.item_id in self.outcomes:
            outcome = self.outcomes[plan.item_id]
        else:
            outcome = await asyncio.to_thread(publish_repair, plan, frozenset())
            if self.after_publish is not None:
                self.after_publish(self, plan)
        if outcome is None:
            return None
        return maintenance.RepairPublication(outcome, self.holds.get(plan.item_id, 0.0))

    async def write_state(self, function, *args):
        self.ran.append((function, args))
        await asyncio.to_thread(function, *args, frozenset())

    @property
    def functions(self):
        return [function for function, _args in self.ran]

    @property
    def states(self):
        return [(function, args) for function, args in self.ran if function in STATE_WRITERS]

    @property
    def pages(self):
        return [args for function, args in self.ran if function is repair_session_page]


def walk(**kwargs) -> Fakes:
    """Run the stage once with fresh fakes."""
    fakes = Fakes(**kwargs)
    asyncio.run(maintenance.repair_compaction_history(
        fakes.prepare, fakes.publish_one, fakes.write_state, fakes.stop_event))
    return fakes


def marker_written(fakes) -> bool:
    return [function for function, _args in fakes.states] == [write_repair_done]


def rewrite_item(content_row_factory, session, line=1, message='summary'):
    """An item whose current row holds a full ``compacted`` line (no distinct original)."""
    text = compacted(message)
    row = content_row_factory(text, False, session_ids=[session.id])
    return make_item(session, line, row), row, text


def refused_item(content_row_factory, session, line=1, message='refused'):
    """An item whose reduced text another row already holds: its publication is refused."""
    item, row, text = rewrite_item(content_row_factory, session, line, message)
    content_row_factory(reduced(text), False, session_ids=[session.id])
    return item, row, text


def corrupt_item(content_row_factory, session, line=1):
    """An item whose current row no longer matches its digest (``ContentIntegrityError``)."""
    item, row, text = rewrite_item(content_row_factory, session, line, 'corrupt')
    SessionItemContent.objects.filter(pk=row.pk).update(payload=text.replace('corrupt', 'Corrupt').encode())
    return item, row


# --- Walks with fake callables (§7) ---

def test_repairing_walk_resets_the_hint_then_confirmation_walk_writes_the_marker(sweep_row, content_row_factory):
    _item, row, text = rewrite_item(content_row_factory, make_session('s'))
    repairing = walk()
    assert repairing.states == [(write_repair_hint, ('s',)), (write_repair_hint, (None,))]
    assert decoded(row) == reduced(text)
    assert read_repair_state() == RepairState(None, None)
    confirmation = walk()
    assert marker_written(confirmation)
    assert confirmation.published == []
    assert read_repair_state().done_at is not None


def test_resumed_walk_never_writes_the_marker(sweep_row, content_row_factory):
    _item, skipped, text = rewrite_item(content_row_factory, make_session('a'))
    make_session('b')
    write_repair_hint('a', frozenset())
    resumed = walk()
    assert resumed.pages == [('a',), ('b',)]
    assert resumed.states == [(write_repair_hint, (None,))]
    assert read_repair_state() == RepairState(None, None)
    # The pages before the hint are not read again by this walk.
    assert decoded(skipped) == text


def test_failed_and_refused_items_do_not_block_the_marker(
        sweep_row, content_row_factory, maintenance_logs, walk_clock):
    session = make_session('s')
    failed, corrupt = corrupt_item(content_row_factory, session, 1)
    refused, refused_row, refused_text = refused_item(content_row_factory, session, 2)
    fakes = walk(holds={refused.pk: 4.5})
    assert fakes.published == [refused.pk]
    assert marker_written(fakes)
    assert read_repair_state().done_at is not None
    assert decoded(refused_row) == refused_text
    failures = [record for record in maintenance_logs.records
                if record.name == maintenance.__name__ and 'corrupt content' in record.getMessage()]
    assert len(failures) == 1 and failures[0].levelno == logging.INFO
    assert failures[0].args == (failed.pk, corrupt.pk, None)
    summary = [record.getMessage() for record in maintenance_logs.records
               if record.name == maintenance.__name__ and 'committed' in record.getMessage()]
    assert summary == [('Compaction history repair walk complete: 0 committed, 0 stale, 1 refused, 1 failed, '
                        '125.0 ms elapsed, 4.5 ms max publication hold')]


def test_walk_line_reports_the_longest_publication_hold(sweep_row, content_row_factory, maintenance_logs, walk_clock):
    session = make_session('s')
    first, _row, _text = rewrite_item(content_row_factory, session, 1, 'first')
    second, _row, _text = rewrite_item(content_row_factory, session, 2, 'second')
    third, _row, _text = rewrite_item(content_row_factory, session, 3, 'third')
    walk(outcomes={first.pk: 'committed', second.pk: 'stale', third.pk: 'committed'},
         holds={first.pk: 2.0, second.pk: 7.25, third.pk: 3.0})
    assert walk_summaries(maintenance_logs) == [('complete', 2, 1, 0, 0, 125.0, 7.25)]


def test_stale_result_resets_the_hint(sweep_row, content_row_factory):
    item, row, text = rewrite_item(content_row_factory, make_session('s'))
    fakes = walk(outcomes={item.pk: 'stale'})
    # A page without a commit writes no hint; a stale walk is no confirmation.
    assert fakes.states == [(write_repair_hint, (None,))]
    assert read_repair_state() == RepairState(None, None)
    assert decoded(row) == text


@pytest.mark.parametrize('stop', ['publication', 'event'])
def test_stop_mid_walk_writes_no_state_and_resumes_from_hint(
        sweep_row, content_row_factory, monkeypatch, maintenance_logs, walk_clock, stop):
    monkeypatch.setattr(compaction_repair, 'PAGE_SIZE', 1)
    rewrite_item(content_row_factory, make_session('a'))
    second, second_row, second_text = rewrite_item(content_row_factory, make_session('b'), 1, 'second')

    def stop_after_b(fakes, plan):
        if plan.item_id == second.pk:
            fakes.stop_event.set()

    if stop == 'publication':
        # ``background_write`` returned False: the maintenance stops.
        stopped = walk(outcomes={second.pk: None})
        assert decoded(second_row) == second_text
    else:
        stopped = walk(after_publish=stop_after_b)
        assert decoded(second_row) == reduced(second_text)
    assert stopped.states == [(write_repair_hint, ('a',))]
    assert read_repair_state() == RepairState('a', None)
    # One line per walk: a stop keeps the counts of the partial walk.
    stopped_committed = 1 if stop == 'publication' else 2
    assert walk_summaries(maintenance_logs) == [('stopped', stopped_committed, 0, 0, 0, 125.0, 0.0)]
    maintenance_logs.clear()

    resumed = walk()
    assert resumed.pages[0] == ('a',)
    expected = [(write_repair_hint, ('b',))] if stop == 'publication' else []
    assert resumed.states == [*expected, (write_repair_hint, (None,))]
    assert decoded(second_row) == reduced(second_text)
    assert read_repair_state() == RepairState(None, None)
    resumed_committed = 1 if stop == 'publication' else 0
    assert walk_summaries(maintenance_logs) == [('complete', resumed_committed, 0, 0, 0, 125.0, 0.0)]


@pytest.mark.parametrize('stop', ['before_page', 'before_item', 'before_end_state'])
def test_stop_ends_the_walk_at_once_without_state(
        sweep_row, content_row_factory, monkeypatch, maintenance_logs, walk_clock, stop):
    monkeypatch.setattr(compaction_repair, 'PAGE_SIZE', 1)
    if stop == 'before_page':
        # A first page without candidates, then a page with an item: the stop comes between the two pages.
        make_session('a')
        _item, row, text = rewrite_item(content_row_factory, make_session('b'))
        trigger, when = repair_candidates, (lambda result: result == [])
    elif stop == 'before_item':
        _item, row, text = rewrite_item(content_row_factory, make_session('s'))
        trigger, when = repair_candidates, (lambda result: result != [])
    else:
        # No candidate: without the stop, this first walk would write the done marker.
        make_session('s')
        row = None
        trigger, when = repair_session_page, (lambda result: result == [])

    def stop_after(fakes, function, result):
        if function is trigger and when(result):
            fakes.stop_event.set()

    fakes = walk(after_prepare=stop_after)
    assert fakes.published == []
    assert fakes.states == []
    assert read_repair_state() == RepairState(None, None)
    assert walk_summaries(maintenance_logs) == [('stopped', 0, 0, 0, 0, 125.0, 0.0)]
    if stop == 'before_page':
        assert fakes.pages == [(None,)]
    if row is not None:
        assert decoded(row) == text


def test_other_preparation_error_ends_the_stage_without_state(
        sweep_row, content_row_factory, monkeypatch, maintenance_logs):
    rewrite_item(content_row_factory, make_session('s'))

    def vanished(candidate):
        raise SessionItemContent.DoesNotExist

    monkeypatch.setattr(maintenance, 'prepare_repair', vanished)
    fakes = Fakes()
    with pytest.raises(SessionItemContent.DoesNotExist):
        asyncio.run(maintenance.repair_compaction_history(
            fakes.prepare, fakes.publish_one, fakes.write_state, fakes.stop_event))
    assert fakes.states == [] and fakes.published == []
    assert read_repair_state() == RepairState(None, None)
    # The call site logs the propagated error: the walk adds no line.
    assert walk_summaries(maintenance_logs) == []


def test_done_marker_makes_only_the_state_query(sweep_row, content_row_factory):
    rewrite_item(content_row_factory, make_session('s'))
    write_repair_done(timezone.now(), frozenset())
    fakes = walk()
    assert fakes.functions == [read_repair_state]
    assert fakes.published == []


def test_no_sweep_row_makes_only_the_state_query(content_row_factory):
    rewrite_item(content_row_factory, make_session('s'))
    fakes = walk()
    assert fakes.functions == [read_repair_state]


def test_each_item_is_one_background_write(sweep_row, content_row_factory):
    session = make_session('s')
    rewrite, _row, _text = rewrite_item(content_row_factory, session, 1, 'rewrite')
    merged, _current, _original, _reduced = merge_pair(content_row_factory, make_session('t'))
    done_row = content_row_factory(reduced(compacted('done')), False, session_ids=['s'])
    make_item(session, 2, done_row)  # already reduced: skipped
    make_item(session, 3)  # inline: skipped
    refused, _row, _text = refused_item(content_row_factory, session, 4)
    stale, _row, _text = rewrite_item(content_row_factory, session, 5, 'stale')
    fakes = walk(outcomes={stale.pk: 'stale'})
    # One call per prepared plan, whatever its outcome, in line order within each session.
    assert fakes.published == [rewrite.pk, refused.pk, stale.pk, merged.pk]


def test_no_candidate_writes_the_marker_on_the_first_walk(sweep_row, content_row_factory):
    session = make_session('s')
    make_item(session, 1, content_row_factory(compacted(), False, session_ids=['s']), kind=ItemKind.USER_MESSAGE.value)
    # A Claude session's compaction is not walked.
    rewrite_item(content_row_factory, make_session('claude', provider='claude_code'), 1, 'claude')
    fakes = walk()
    assert fakes.functions == [read_repair_state, repair_session_page, repair_candidates, repair_session_page,
                               write_repair_done]
    assert fakes.pages == [(None,), ('s',)]
    assert read_repair_state().done_at is not None


def test_pair_with_different_reduced_texts_publishes_both_rows(sweep_row, content_row_factory):
    session = make_session('s')
    current_text, original_text = compacted('current'), compacted('original')
    current = content_row_factory(current_text, False, session_ids=['s'])
    original = content_row_factory(original_text, False, session_ids=['s'])
    item = make_item(session, 1, current, original)
    fakes = walk()
    assert fakes.published == [item.pk]
    assert decoded(current) == reduced(current_text)
    assert decoded(original) == reduced(original_text)
    item.refresh_from_db()
    assert (item.current_content_id, item.original_content_id) == (current.pk, original.pk)


def test_pages_without_candidates_or_with_only_refused_items_advance_the_cursor(
        sweep_row, content_row_factory, monkeypatch):
    monkeypatch.setattr(compaction_repair, 'PAGE_SIZE', 1)
    make_session('a')
    refused_item(content_row_factory, make_session('b'))
    _item, row, text = rewrite_item(content_row_factory, make_session('c'))
    fakes = walk()
    assert fakes.pages == [(None,), ('a',), ('b',), ('c',)]
    # Only the page with a commit writes the hint.
    assert fakes.states == [(write_repair_hint, ('c',)), (write_repair_hint, (None,))]
    assert decoded(row) == reduced(text)


def test_override_between_two_walks_delays_the_marker_by_one_walk(sweep_row, content_row_factory):
    session = make_session('s')
    item, row, text = rewrite_item(content_row_factory, session)
    assert walk().states[-1] == (write_repair_hint, (None,))
    assert decoded(row) == reduced(text)
    # A compute override of the not yet confirmed item interns a full text again.
    full = content_row_factory(compacted('overridden'), False, session_ids=['s'])
    SessionItem.objects.filter(pk=item.pk).update(current_content=full)
    second = walk()
    assert second.published == [item.pk]
    assert second.states[-1] == (write_repair_hint, (None,))
    assert read_repair_state().done_at is None
    assert marker_written(walk())


def test_inline_item_does_not_block_the_marker(sweep_row):
    make_item(make_session('s'), 1)
    fakes = walk()
    assert fakes.published == []
    assert marker_written(fakes)


@pytest.mark.parametrize('shared', ['other_session', 'same_session'])
def test_shared_original_residue_then_marker_on_the_next_walk(sweep_row, content_row_factory, shared):
    session = make_session('s')
    original_text = compacted()
    current_text = compacted(guardian_history=[IMAGE])
    current = content_row_factory(current_text, False, session_ids=['s'])
    original = content_row_factory(original_text, False,
                                   session_ids=['s', 't'] if shared == 'other_session' else ['s'])
    item = make_item(session, 1, current, original)
    if shared == 'same_session':
        make_item(session, 2, original, kind=ItemKind.USER_MESSAGE.value)
    repairing = walk()
    assert repairing.published == [item.pk]
    assert repairing.states[-1] == (write_repair_hint, (None,))
    assert decoded(current) == reduced(current_text)
    confirmation = walk()
    assert confirmation.published == []
    assert marker_written(confirmation)
    # The shared original keeps its full text: accepted residue.
    assert decoded(original) == original_text


# --- The stage inside the real maintenance loop (§5) ---

def run_maintenance(monkeypatch, settings, *, work=None, on_loop=None):
    """Run one real maintenance pass; return the outcomes the periodic pass emitted."""
    from twicc.agent.registry import get_agent_manager_registry

    settings.SESSION_DIRS_CLEANUP_ENABLED = False
    monkeypatch.setattr(get_agent_manager_registry(), 'active_session_ids', frozenset)
    monkeypatch.setattr(maintenance, 'INITIAL_DELAY', 0)
    outcomes = []

    class ObservedMetrics(MaintenanceMetrics):
        def emit(self, event):
            super().emit(event)
            if self.operation_kind == 'periodic_compression' and event in ('complete', 'failure', 'cancelled'):
                outcomes.append(event)

    async def wait(stop, wake, timeout):
        stop.set()

    monkeypatch.setattr(maintenance, 'MaintenanceMetrics', ObservedMetrics)
    monkeypatch.setattr(maintenance, '_wait', wait)

    async def run():
        if on_loop is not None:
            on_loop(asyncio.get_running_loop())
        await asyncio.wait_for(maintenance.start_content_maintenance_task(
            asyncio.Event(), compute_work=work or ComputeWorkState()), timeout=60)

    asyncio.run(run())
    return outcomes


@pytest.mark.parametrize('failure', ['stage', 'recording'])
def test_stage_runs_after_a_recorded_pass_and_its_failure_keeps_the_pass_complete(
        writer_state, compute_executor_started, monkeypatch, settings, maintenance_logs, failure):
    recorded = []

    async def failing_stage(prepare, publish_one, write_state, stop_event):
        recorded.append(await prepare(maintenance.read_sweep_state))
        raise RuntimeError('repair failed')

    def failing_recording(*args):
        raise RuntimeError('recording failed')

    monkeypatch.setattr(maintenance, 'repair_compaction_history', failing_stage)
    if failure == 'recording':
        monkeypatch.setattr(maintenance, 'record_sweep_state', failing_recording)
    assert run_maintenance(monkeypatch, settings) == ['complete']
    warnings = [record for record in maintenance_logs.records
                if record.name == maintenance.__name__ and record.levelno == logging.WARNING]
    if failure == 'stage':
        # The stage ran once, after the pass was recorded.
        assert len(recorded) == 1 and recorded[0] is not None
        assert [record.getMessage() for record in warnings] == ['Codex compaction history repair failed']
        assert str(warnings[0].exc_info[1]) == 'repair failed'
    else:
        # The stage runs only after a successful recording.
        assert recorded == []
        assert [record.getMessage() for record in warnings] == ['Recording the content maintenance pass failed']


def test_real_wiring_grants_one_background_lease_per_published_item(
        writer_state, compute_executor_started, content_row_factory, monkeypatch, settings, maintenance_logs):
    from twicc.providers import db_writer

    _first, first_row, first_text = rewrite_item(content_row_factory, make_session('a'))
    session = make_session('b')
    _second, second_row, second_text = rewrite_item(content_row_factory, session, 1, 'second')
    _refused, refused_row, refused_text = refused_item(content_row_factory, session, 2)

    coordinator = db_writer.get_write_coordinator()
    real_try = coordinator.try_background_lease
    in_stage = [False]
    grants = []

    def try_background_lease():
        lease = real_try()
        if in_stage[0] and lease is not None:
            grants.append(lease)
        return lease

    real_stage = maintenance.repair_compaction_history

    async def stage(*args):
        in_stage[0] = True
        try:
            await real_stage(*args)
        finally:
            in_stage[0] = False

    real_publish = maintenance.publish_repair
    published = []

    def publish(plan, active):
        published.append(real_publish(plan, active))
        if len(published) == 2:
            # The hold is the time spent inside ``publish_repair``, measured by the sync wrapper.
            time.sleep(0.05)
        return published[-1]

    monkeypatch.setattr(coordinator, 'try_background_lease', try_background_lease)
    monkeypatch.setattr(maintenance, 'repair_compaction_history', stage)
    monkeypatch.setattr(maintenance, 'publish_repair', publish)
    assert run_maintenance(monkeypatch, settings) == ['complete']
    assert published == ['committed', 'committed', 'refused']
    # The hint and the end-of-walk writes take a foreground grant, never a background lease.
    assert len(grants) == len(published)
    [summary] = walk_summaries(maintenance_logs)
    assert summary[:5] == ('complete', 2, 0, 1, 0)
    elapsed_ms, max_hold_ms = summary[5:]
    assert 50 <= max_hold_ms <= elapsed_ms
    assert decoded(first_row) == reduced(first_text)
    assert decoded(second_row) == reduced(second_text)
    assert decoded(refused_row) == refused_text
    assert read_repair_state() == RepairState(None, None)


def test_compute_pending_between_preparation_and_publication_publishes_nothing(
        writer_state, compute_executor_started, content_row_factory, monkeypatch, settings):
    _item, row, text = rewrite_item(content_row_factory, make_session('s'))
    work = ComputeWorkState()
    loop = []
    real_prepare = maintenance.prepare_repair
    prepared, published, state_writes = [], [], []

    def prepare_then_compute(candidate):
        plan = real_prepare(candidate)
        prepared.append(plan)
        # A compute starts while the plan waits for its lease.
        loop[0].call_soon_threadsafe(work.set_pending, 'codex', True)
        return plan

    def publish(plan, active):
        published.append(plan)
        pytest.fail('Nothing is published while a compute is pending')

    def recording(function):
        def write(*args):
            state_writes.append(function)
            return function(*args)
        return write

    monkeypatch.setattr(maintenance, 'prepare_repair', prepare_then_compute)
    monkeypatch.setattr(maintenance, 'publish_repair', publish)
    monkeypatch.setattr(maintenance, 'write_repair_hint', recording(write_repair_hint))
    monkeypatch.setattr(maintenance, 'write_repair_done', recording(write_repair_done))
    assert run_maintenance(monkeypatch, settings, work=work, on_loop=loop.append) == ['complete']
    assert len(prepared) == 1 and prepared[0] is not None
    assert published == [] and state_writes == []
    assert decoded(row) == text
    assert read_repair_state() == RepairState(None, None)


def test_flush_certifications_still_removes_a_batch_that_certifies_nothing(
        writer_state, compute_executor_started, monkeypatch, settings):
    settings.SESSION_DIRS_CLEANUP_ENABLED = False
    _hot_root('root')
    # A recent pass: only the startup recovery and its certification flush run.
    ContentCompressionSweep.objects.create(
        completed_at=timezone.now(), full_completed_at=timezone.now(), cold_session_ids=[],
        policy_versions=maintenance.compression_policy_versions())
    batches = []

    def certify_nothing(proven, active):
        batches.append(sorted(proven))
        return 0

    async def wait(stop, wake, timeout):
        if timeout is None or timeout > 1:
            stop.set()
        await asyncio.sleep(0)

    monkeypatch.setattr(maintenance, 'certify_proven_sessions', certify_nothing)
    monkeypatch.setattr(maintenance, '_wait', wait)

    async def run():
        await asyncio.wait_for(maintenance.start_content_maintenance_task(
            asyncio.Event(), compute_work=ComputeWorkState()), timeout=30)

    asyncio.run(run())
    # The write ran: the batch leaves the pending set although it certified nothing.
    assert batches == [['root']]
