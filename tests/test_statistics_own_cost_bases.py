"""The statistics reader sums a changed session's own cost from a cached base and the live day's items.

A changed member's own cost was the ``SUM`` of every cost item of its whole life, at every batch that
changed it: about 1.4 µs per item, 10 ms for a 7,000-item coordinator root, 26 ms for a 31,000-item
Codex session, growing with the session's life. The reader now keeps, per session, the sum of its cost
items outside the live UTC day (``statistics_prepare.OwnCostBases``) and reads only the live day's items.

- A live batch runs the same statements and the same SQLite VM steps whatever the session's history.
- The stored costs equal a full recompute after every batch: varied data, late items, corrected and
  moved costs, a deleted member, a background recompute, a rollout migration, a workflow save, an
  undated cost item, a failed publication, the UTC day boundary.
- A base made stale by a change committed between a batch's capture and its read heals at the next batch;
  the periodic rebuild reports and heals a write path that named nothing.

The workflow saves queue their root without a day (R3a), and the stale marking of a root queued without
days keeps the members that each cached day holds, plus those the affected-days read finds there (R3b).
"""

import logging
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.db.models import Sum
from django.test.utils import CaptureQueriesContext

from twicc.core.models import AgentLink, Session, SessionItem, StatisticsQueueEntry, Workflow
from twicc.providers.contribution_revisions import DailyKey
from twicc.providers.live_aggregates import (
    apply_contribution_changes, item_contributions, persisted_cost, session_contribution,
)
from tests.statistics_threads import admitted, on_reader
from tests.row_snapshots import built_once
from tests.test_statistics_cost_partials import DAY, World, at, empty_tables, fresh, producer_session

pytestmark = pytest.mark.django_db(transaction=True)

TODAY = DAY + timedelta(days=1)


@pytest.fixture
def world(monkeypatch):
    world = World(monkeypatch)
    try:
        yield world
    finally:
        world.close()


@pytest.fixture
def cost_warnings(monkeypatch):
    """The warnings of the statistics reader's logger, whatever the logging configuration earlier tests left."""
    from twicc.providers import statistics_prepare

    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Keep(logging.WARNING)
    monkeypatch.setattr(statistics_prepare.logger, 'disabled', False)
    monkeypatch.setattr(statistics_prepare.logger, 'level', logging.WARNING)
    statistics_prepare.logger.addHandler(handler)
    try:
        yield records
    finally:
        statistics_prepare.logger.removeHandler(handler)


# ---------------------------------------------------------------------------
# Producers: each write moves the session's update time forward, as the live slices do
# ---------------------------------------------------------------------------


def updated(world):
    world.updates = getattr(world, 'updates', 0) + 1
    return at(9, 0) + timedelta(seconds=world.updates)


def live(world, sid, *specs):
    """A live slice of ``sid``: new items ``(moment, cost)``, in one source transaction."""
    session = producer_session(sid)
    with transaction.atomic():
        before = session_contribution(session)
        first = world.lines[sid] + 1
        world.lines[sid] += len(specs)
        ids = [row.pk for row in SessionItem.objects.bulk_create(
            SessionItem(session_id=sid, line_num=line, content='', kind='assistant_message',
                        cost=None if cost is None else Decimal(cost), timestamp=moment)
            for line, (moment, cost) in enumerate(specs, first))]
        Session.objects.filter(pk=sid).update(last_updated_at=updated(world))
        apply_contribution_changes([], item_contributions(SessionItem.objects.filter(pk__in=ids)),
                                   before_sessions=[before], after_sessions=[session_contribution(session)])


def fix(world, sid, line, **changes):
    """A live slice that replays a line: its cost or its timestamp changed."""
    session = producer_session(sid)
    rows = SessionItem.objects.filter(session_id=sid, line_num=line)
    with transaction.atomic():
        before = item_contributions(rows)
        rows.update(**{field: Decimal(value) if field == 'cost' else value for field, value in changes.items()})
        Session.objects.filter(pk=sid).update(last_updated_at=updated(world))
        apply_contribution_changes(before, item_contributions(rows), before_sessions=[session_contribution(session)],
                                   after_sessions=[session_contribution(session)])


def launch(parent, child):
    AgentLink.objects.create(session_id=parent, agent_id=child, tool_use_line_num=1, tool_use_id=child)


def stored_own(sid):
    return Session.objects.values_list('self_cost', flat=True).get(pk=sid)


def whole_life(sid):
    return persisted_cost(SessionItem.objects.filter(session_id=sid, cost__isnull=False).aggregate(
        total=Sum('cost'))['total'])


def trees_exact():
    """Every stored cost equals a full recompute: each own cost is the sum of all its cost items, and a
    recalculation of every tree, every member forced, finds nothing to write."""
    from twicc.providers.statistics_prepare import prepare_tree_costs

    # ``whole_life`` of every session, in one read.
    totals = dict(SessionItem.objects.filter(cost__isnull=False).order_by().values_list('session_id')
                  .annotate(total=Sum('cost')))
    for sid, own in Session.objects.values_list('id', 'self_cost'):
        assert own == persisted_cost(totals.get(sid)), sid
    roots = tuple(Session.objects.filter(parent_session_id__isnull=True).order_by('id').values_list('id', flat=True))
    every = tuple(Session.objects.values_list('id', flat=True))
    assert on_reader(prepare_tree_costs, roots, every).session_costs == ()


def bases(world):
    return world.consumer.cost_partials.bases


# ---------------------------------------------------------------------------
# R2: the read of a live batch does not grow with the session's life
# ---------------------------------------------------------------------------


def tree_batch_cost(world, monkeypatch, history: int):
    """The statements and SQLite VM steps of the tree costs of one live batch of a session with ``history``
    cost items on earlier days."""
    from twicc.providers import statistics_prepare

    world.session('long')
    live(world, 'long', *((at(-1 - index % 9, index % 24, index % 60), '0.010001') for index in range(history)))
    live(world, 'long', (at(1, 1), '0.5'))
    world.batch()  # The first read of the session: its whole life, and its base.
    live(world, 'long', (at(1, 2), '0.25'))
    world.batch()  # Compiles the shapes of a live batch.
    measured = []
    original = statistics_prepare.prepare_tree_costs

    def counted(*args):
        connection.ensure_connection()
        steps = [0]

        def tick():
            steps[0] += 1
            return 0

        connection.connection.set_progress_handler(tick, 1)
        try:
            with CaptureQueriesContext(connection) as queries:
                result = original(*args)
        finally:
            connection.connection.set_progress_handler(None, 1)
        measured.append((steps[0], [query['sql'] for query in queries]))
        return result

    monkeypatch.setattr(statistics_prepare, 'prepare_tree_costs', counted)
    live(world, 'long', (at(1, 3), '0.125'))
    world.batch()
    monkeypatch.setattr(statistics_prepare, 'prepare_tree_costs', original)
    trees_exact()
    (steps, statements), = measured
    return steps, statements


def test_a_live_batch_reads_the_same_rows_whatever_the_session_history(monkeypatch):
    from twicc.core.models import DailyActivity, Project, WeeklyActivity

    def run(history):
        world = World(monkeypatch)
        try:
            return tree_batch_cost(world, monkeypatch, history)
        finally:
            world.close()
            empty_tables(StatisticsQueueEntry, DailyActivity, WeeklyActivity, SessionItem, Session, Project)

    small, large = run(3), run(400)
    assert small == large
    statements = large[1]
    # No read of the session's whole life: one read of its live day, through its index range.
    assert not any('core_sessionitem' in sql and 'timestamp' not in sql for sql in statements), statements
    day, = [sql for sql in statements if 'SUM(' in sql]
    with connection.cursor() as cursor:
        cursor.execute('EXPLAIN QUERY PLAN ' + day)
        plan = ' '.join(row[3] for row in cursor.fetchall())
    assert 'USING INDEX idx_item_cost_session (session_id=? AND timestamp>? AND timestamp<?)' in plan, plan


# ---------------------------------------------------------------------------
# R2: exactness
# ---------------------------------------------------------------------------


def test_tree_costs_match_a_full_recompute_through_varied_changes(world, monkeypatch):
    from twicc.core.enums import Provider
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.codex.rollout_migration import ReplaceCodexHistoryJob, _begin_replace_codex_history
    from twicc.providers.compute_base import BaseSessionCompute
    from twicc.providers.db_writer import DeleteSessionsPayload, _apply_delete_sessions_payload

    world.session('r')
    world.session('r1', parent='r')
    world.session('r2', parent='r')
    launch('r', 'r1')
    world.session('x', project='q', provider='codex')
    live(world, 'r', (at(-3, 9), '1.000001'), (at(0, 23, 59, 59, 999_999), '0.333333'), (at(1, 0), '2.5'))
    live(world, 'r1', (at(-2, 10), '0.75'), (at(1, 1), '0.000001'))
    live(world, 'r2', (at(-1, 11), '4.2'))
    live(world, 'x', *((at(-day, 12), '0.010001') for day in range(1, 6)), (at(1, 2), '0.5'))
    world.batch()
    trees_exact()
    assert {'r', 'r1', 'r2', 'x'} <= bases(world).sessions()

    live(world, 'r', (at(1, 3), '0.125'))  # Live slices: the base and the live day.
    live(world, 'x', (at(1, 3), '0.25'))
    world.batch()
    trees_exact()
    live(world, 'r1', (at(1, 4), '0.0625'))
    world.batch()
    trees_exact()
    live(world, 'r2', (at(-2, 5), '0.5'))  # A late item on an earlier day.
    world.batch()
    trees_exact()
    fix(world, 'r', 1, cost='2')  # An earlier day's cost corrected by a replayed line.
    world.batch()
    trees_exact()
    fix(world, 'r1', 1, timestamp=at(1, 5))  # A cost moved from an earlier day into the live day.
    world.batch()
    trees_exact()
    _apply_delete_sessions_payload(DeleteSessionsPayload(provider=Provider.CLAUDE_CODE, session_ids=['r2']))
    live(world, 'r', (at(1, 6), '0.01'))
    world.batch()
    trees_exact()

    # A background recompute rewrites an earlier day's cost before its tree completes.
    first = SessionItem.objects.get(session_id='x', line_num=1)
    assert BaseSessionCompute.apply_session_items_chunk('x', None, ['cost'], [{'id': first.pk, 'cost': '3'}], []) == 'ok'
    live(world, 'x', (at(1, 7), '0.02'))
    world.batch()
    trees_exact()
    # A rollout migration replaces the whole history, then the new history comes back.
    _begin_replace_codex_history(ReplaceCodexHistoryJob(Provider.CODEX, 'x', [], 0, 0, 0.0, None))
    world.batch()
    trees_exact()
    live(world, 'x', (at(-4, 1), '0.7'), (at(1, 8), '0.3'))
    world.batch()
    trees_exact()

    ClaudeCodeSessionsWatcher._save_workflow_run('r', 'p', 'wf_1', '{}')  # A workflow save.
    world.batch()
    trees_exact()
    live(world, 'r1', (None, '0.4'))  # A cost item without a timestamp: it counts on no day.
    world.batch()
    trees_exact()
    live(world, 'r1', (at(1, 9), '0.1'))
    world.batch()
    trees_exact()

    live(world, 'r', (at(1, 10), '0.2'))
    world.fail_publication = 1
    with pytest.raises(RuntimeError, match='publication fails'):
        world.batch()
    world.batch()  # The retry.
    trees_exact()

    world.today.day = TODAY + timedelta(days=1)  # UTC midnight.
    live(world, 'r', (at(2, 1), '0.05'))
    world.batch()
    trees_exact()
    assert bases(world).day == TODAY + timedelta(days=1)
    live(world, 'r', (at(2, 2), '0.05'))
    live(world, 'x', (at(1, 23), '0.01'))  # A late item of the day before.
    world.batch()
    trees_exact()


def late_item_after_the_capture(world, sid, moment, cost):
    """A batch captures a live slice of ``sid``; a late item of ``sid`` commits before its read."""
    live(world, sid, (at(1, 3), '0.125'))
    world.batch(between=lambda: live(world, sid, (moment, cost)))


def test_a_late_item_committed_after_the_capture_heals_at_the_next_batch(world):
    world.session('r')
    live(world, 'r', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    live(world, 'r', (at(1, 2), '0.25'))
    world.batch()
    late_item_after_the_capture(world, 'r', at(-1, 4), '2')
    # Its read saw the late item, its base did not: wrong until the next batch, which names the late day.
    assert stored_own('r') == Decimal('1.875') != whole_life('r')
    world.batch()
    trees_exact()


def test_a_late_item_before_midnight_heals_after_it(world):
    """The late item names a day other than the base's: it counts against that base, whatever the new day."""
    world.session('r')
    live(world, 'r', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    late_item_after_the_capture(world, 'r', at(0, 4), '2')
    assert stored_own('r') != whole_life('r')
    world.today.day = TODAY + timedelta(days=1)
    world.batch()
    trees_exact()


def test_a_background_recompute_after_the_capture_reads_the_whole_life(world, monkeypatch):
    """A recompute resets the session's cost marker with its item writes: a read that sees them sums the whole
    life, even before its note lands."""
    from twicc.providers import statistics_queue
    from twicc.providers.compute_base import BaseSessionCompute

    world.session('x', provider='codex')
    live(world, 'x', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    late = []
    note = statistics_queue.note_changed_cost_sessions
    first = SessionItem.objects.get(session_id='x', line_num=1)

    def recompute():
        monkeypatch.setattr(statistics_queue, 'note_changed_cost_sessions', lambda ids: late.append(frozenset(ids)))
        assert BaseSessionCompute.apply_session_items_chunk('x', None, ['cost'], [{'id': first.pk, 'cost': '3'}],
                                                            []) == 'ok'
        monkeypatch.setattr(statistics_queue, 'note_changed_cost_sessions', note)

    live(world, 'x', (at(1, 2), '0.25'))
    world.batch(between=recompute)
    trees_exact()
    assert late == [{'x'}]


def test_an_undated_cost_item_resets_the_cost_marker_and_is_noted(world, monkeypatch):
    from twicc.providers import statistics_queue

    world.session('r')
    live(world, 'r', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    live(world, 'r', (None, '0.75'))
    assert Session.objects.get(pk='r').items_cost_computed_through_at is None
    assert statistics_queue.peek_changed_cost_sessions() == {'r'}
    world.batch()
    trees_exact()
    # The same, committed after the capture of a batch and noted after its read: the reset marker suffices.
    late = []
    note = statistics_queue.note_changed_cost_sessions

    def undated():
        monkeypatch.setattr(statistics_queue, 'note_changed_cost_sessions', lambda ids: late.append(frozenset(ids)))
        live(world, 'r', (None, '0.125'))
        monkeypatch.setattr(statistics_queue, 'note_changed_cost_sessions', note)

    live(world, 'r', (at(1, 2), '0.25'))
    world.batch(between=undated)
    trees_exact()


def test_a_partial_publication_after_a_stale_read_heals_on_retry(world, monkeypatch):
    """The first slice of a batch writes a member's own cost read with a stale base, then the batch fails:
    its retry recalculates that member although its stored marker matches again."""
    from twicc.providers import statistics_publication as publication

    world.session('r')
    world.session('r1', parent='r')
    launch('r', 'r1')
    live(world, 'r', (at(1, 1), '0.5'))
    live(world, 'r1', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    monkeypatch.setattr(publication, 'SESSION_PUBLICATION_LIMIT', 1)
    publish = publication._publish
    failing = [1]

    async def last_slice_fails(function, *args):
        if failing[0] and args[-1]:  # The last slice carries the daily rows.
            failing[0] = 0
            raise RuntimeError('publication fails')
        return await publish(function, *args)

    monkeypatch.setattr(publication, '_publish', last_slice_fails)
    live(world, 'r', (at(1, 2), '0.25'))
    with pytest.raises(RuntimeError, match='publication fails'):
        world.batch(between=lambda: live(world, 'r1', (at(-1, 4), '2')))
    assert stored_own('r1') != whole_life('r1')  # Written by the first slice.
    assert bases(world).sessions() >= {'r', 'r1'}  # Dropped at the start of the next batch, not here.
    world.batch()
    trees_exact()
    # The retry summed again in full every session the failed batch read through a base.
    assert not any(bases(world)._bases[sid].used for sid in ('r', 'r1'))


def test_a_slice_that_changes_its_session_and_an_earlier_day_reads_the_whole_life(world):
    """A slice that changes its session queues its root without days: the earlier day of its new item is named
    nowhere, so every member of the tree leaves its base."""
    world.session('r')
    world.session('r1', parent='r')
    live(world, 'r1', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    live(world, 'r1', (at(1, 2), '0.25'))
    world.batch()
    session = producer_session('r1')
    with transaction.atomic():
        before = session_contribution(session)
        world.lines['r1'] += 1
        row = SessionItem.objects.create(session_id='r1', line_num=world.lines['r1'], content='',
                                         kind='assistant_message', cost=Decimal(2), timestamp=at(-1, 5))
        Session.objects.filter(pk='r1').update(storage_incarnation='inc-r1-2', last_updated_at=updated(world))
        session.refresh_from_db()
        apply_contribution_changes([], item_contributions(SessionItem.objects.filter(pk=row.pk)),
                                   before_sessions=[before], after_sessions=[session_contribution(session)])
    assert queued_days() == [None]
    world.batch()
    trees_exact()


def test_a_recompute_committed_during_the_publication_reaches_the_next_batch(world, monkeypatch):
    """A recompute commits after a batch's read and before its publication, which writes the cost marker the
    recompute reset: its note takes the session's base away, so its next live batch sums the whole life."""
    from twicc.providers import statistics_publication as publication
    from twicc.providers.compute_base import BaseSessionCompute

    world.session('x', provider='codex')
    live(world, 'x', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    publish = publication.publish_tree_costs
    first = SessionItem.objects.get(session_id='x', line_num=1)

    async def recompute_first(prepared, **kwargs):
        monkeypatch.setattr(publication, 'publish_tree_costs', publish)
        await admitted(BaseSessionCompute.apply_session_items_chunk, 'x', None, ['cost'],
                       [{'id': first.pk, 'cost': '3'}], [])
        await publish(prepared, **kwargs)

    monkeypatch.setattr(publication, 'publish_tree_costs', recompute_first)
    live(world, 'x', (at(1, 2), '0.25'))
    world.batch()
    assert Session.objects.get(pk='x').items_cost_computed_through_at is not None  # Written over the reset.
    live(world, 'x', (at(1, 3), '0.125'))
    world.batch()
    trees_exact()


def test_the_periodic_rebuild_reports_and_heals_a_stale_base(world, cost_warnings):
    world.session('r')
    live(world, 'r', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    world.silent('r', 1, '7')  # A write path that names nothing.
    live(world, 'r', (at(1, 2), '0.25'))
    world.batch()
    assert stored_own('r') == Decimal('1.75')  # Read with the base of the earlier read.
    world.clock.now += 15 * 60
    live(world, 'r', (at(1, 3), '0.125'))
    world.batch()
    trees_exact()
    message, = [record.getMessage() for record in cost_warnings]
    assert 'own cost' in message and "'r'" in message, message


def test_the_periodic_rebuild_does_not_report_a_change_still_in_the_queue(world, cost_warnings):
    world.session('r')
    live(world, 'r', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    world.clock.now += 15 * 60
    late_item_after_the_capture(world, 'r', at(-1, 4), '2')
    assert not cost_warnings
    world.batch()
    trees_exact()


def test_a_new_utc_day_reads_each_changed_session_once_in_full(world):
    world.session('r')
    live(world, 'r', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    assert bases(world).day == TODAY
    world.today.day = TODAY + timedelta(days=1)
    live(world, 'r', (at(2, 1), '0.25'))
    world.batch()
    trees_exact()
    assert bases(world).day == TODAY + timedelta(days=1) and 'r' in bases(world).sessions()


# ---------------------------------------------------------------------------
# R3a: workflow saves name no day
# ---------------------------------------------------------------------------


def queued_days():
    return [entry.daily_keys for entry in StatisticsQueueEntry.objects.order_by('id')]


def test_every_workflow_save_queues_its_root_without_a_day(monkeypatch):
    """A workflow row reaches no daily row (user messages, sessions and item costs only): its root is queued
    to recalculate its tree and workflow costs, with no day to read. The rollout migration, which rewrites
    items, still queues every day."""
    from twicc.core.enums import Provider
    from twicc.core.models import Project
    from twicc.providers.claude_code import workflow_synthesis
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.codex.rollout_migration import ReplaceCodexHistoryJob, _begin_replace_codex_history
    from twicc.providers.db_writer import UpsertWorkflowPayload, _apply_upsert_workflow_payload

    Project.objects.create(id='p')
    Session.objects.create(id='r', project_id='p', provider='claude_code', file_path='/r', type='session')
    Session.objects.create(id='r1', project_id='p', provider='claude_code', file_path='/r1', type='subagent',
                           parent_session_id='r')
    Session.objects.create(id='x', project_id='p', provider='codex', file_path='/x', type='session')

    def saved(save):
        StatisticsQueueEntry.objects.all().delete()
        save()
        return queued_days()

    assert saved(lambda: ClaudeCodeSessionsWatcher._save_workflow_run('r1', 'p', 'wf_1', '{}')) == [[]]
    assert saved(lambda: ClaudeCodeSessionsWatcher._save_workflow_script('r1', 'wf_2', 'one')) == [[]]
    assert saved(lambda: ClaudeCodeSessionsWatcher._save_workflow_script('r1', 'wf_2', 'two')) == [[]]
    assert saved(lambda: _apply_upsert_workflow_payload(UpsertWorkflowPayload(
        provider=Provider.CLAUDE_CODE, session_id='r1', run_id='wf_3', raw_json='{}'))) == [[]]
    Workflow.objects.filter(run_id='wf_2').update(synthesis={'templates': []})
    monkeypatch.setattr(workflow_synthesis, 'build_state1', lambda *args: {'synthetic': True})
    assert saved(lambda: workflow_synthesis.rebuild_state1('wf_2')) == [[]]
    assert set(StatisticsQueueEntry.objects.values_list('root_session_id', flat=True)) == {'r'}
    assert saved(lambda: _begin_replace_codex_history(ReplaceCodexHistoryJob(Provider.CODEX, 'x', [], 0, 0, 0.0,
                                                                             None))) == [None]


def test_a_workflow_save_batch_reads_no_day_and_recalculates_the_workflow_cost(world, monkeypatch):
    import orjson

    from twicc.providers import statistics_prepare
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher

    world.session('r')
    world.session('wf_1:a', parent='r')
    live(world, 'r', (at(1, 1), '0.5'))
    live(world, 'wf_1:a', (at(1, 2), '1.25'))
    world.batch()
    days = world.consumer.cost_partials.days()
    calls = []
    for name in ('prepare_affected_days', 'prepare_dailies'):
        original = getattr(statistics_prepare, name)
        monkeypatch.setattr(statistics_prepare, name, lambda *args, original=original, name=name: (
            calls.append((name, args[0])), original(*args))[1])
    monkeypatch.setattr(world.consumer.cost_partials, 'mark_stale', lambda *args: calls.append(('mark_stale',)))
    envelope = {'workflowProgress': [{'type': 'workflow_agent', 'agentId': 'a', 'phaseIndex': 1}]}
    ClaudeCodeSessionsWatcher._save_workflow_run('r', 'p', 'wf_1', orjson.dumps(envelope).decode())
    world.batch()
    assert calls == [('prepare_dailies', ())]
    assert world.consumer.cost_partials.days() == days
    workflow = Workflow.objects.get(run_id='wf_1')
    assert (workflow.cost, workflow.phases_cost) == (Decimal('1.25'), {'1': 1.25})


# ---------------------------------------------------------------------------
# R3b: a root queued without days re-reads only what each cached day can hold
# ---------------------------------------------------------------------------


def big_tree(world):
    """A root ``a`` with more cost-free members than a cached day may wait to re-read, and ``b`` beside it.

    The first rows of a test, written by the producers once per run and copied back for the next tests
    (``built_once``); each test runs its own first batch.
    """
    def build():
        world.session('a')
        world.session('b')
        for index in range(20):
            world.session(f'a{index:02}', parent='a')
        live(world, 'a', (at(1, 1), '0.5'))
        live(world, 'b', (at(1, 1), '0.25'))
        return tuple(world.lines.items()), world.updates

    lines, world.updates = built_once('statistics_own_cost_bases.big_tree', build)
    world.lines.update(lines)
    world.batch()
    assert world.consumer.cost_partials.cached(TODAY)


def test_a_big_tree_queued_without_days_keeps_the_cached_days(world):
    from twicc.providers.live_aggregates import enqueue_sessions

    big_tree(world)
    with transaction.atomic():
        enqueue_sessions(['a'])
    world.batch()
    assert world.consumer.cost_partials.cached(TODAY)
    live(world, 'b', (at(1, 2), '0.125'))
    world.batch()
    world.exact()


def test_a_cached_member_that_loses_its_cost_in_a_slice_without_days_is_read_again(world):
    """A slice that moves a member to another project and removes its cost item of a cached day: the read of the
    tree's days no longer finds it there, the cached day still holds it."""
    big_tree(world)
    live(world, 'a03', (at(1, 3), '2'))
    world.batch()
    session = producer_session('a03')
    rows = SessionItem.objects.filter(session_id='a03')
    with transaction.atomic():
        before, before_items = session_contribution(session), item_contributions(rows)
        rows.delete()
        Session.objects.filter(pk='a03').update(project_id='q', last_updated_at=updated(world))
        session.refresh_from_db()
        apply_contribution_changes(before_items, [], before_sessions=[before],
                                   after_sessions=[session_contribution(session)])
    assert queued_days() == [None]
    world.batch()
    assert world.consumer.cost_partials.cached(TODAY)
    live(world, 'b', (at(1, 4), '0.125'))
    world.batch()
    world.exact()
    assert world.published_value(DailyKey('p', 'claude_code', TODAY)).cost == Decimal('0.875')


def test_a_first_cost_of_a_member_in_a_slice_without_days_reaches_the_cached_day(world):
    """A slice that changes its session (here its storage incarnation) queues its root without days: its first cost item of
    a cached day is found by the read of the tree's days, not by the day's sessions."""
    big_tree(world)
    session = producer_session('a05')
    with transaction.atomic():
        before = session_contribution(session)
        world.lines['a05'] += 1
        row = SessionItem.objects.create(session_id='a05', line_num=world.lines['a05'], content='',
                                         kind='assistant_message', cost=Decimal(3), timestamp=at(1, 5))
        Session.objects.filter(pk='a05').update(storage_incarnation='inc-a05-2', last_updated_at=updated(world))
        session.refresh_from_db()
        apply_contribution_changes([], item_contributions(SessionItem.objects.filter(pk=row.pk)),
                                   before_sessions=[before], after_sessions=[session_contribution(session)])
    assert queued_days() == [None]
    world.batch()
    world.exact()
    live(world, 'b', (at(1, 6), '0.125'))
    world.batch()
    world.exact()
    assert world.published_value(DailyKey(None, 'claude_code', TODAY)).cost == Decimal('3.875')


def test_a_first_cost_written_by_a_background_compute_reaches_the_cached_day(world):
    """A background compute notes its session: the cached day re-reads it whatever the stale marking."""
    from twicc.providers.compute_base import BaseSessionCompute
    from twicc.providers.live_aggregates import enqueue_sessions

    big_tree(world)
    live(world, 'a07', (at(1, 5), None))  # No cost yet: nothing to queue.
    line = SessionItem.objects.get(session_id='a07', line_num=1)
    assert BaseSessionCompute.apply_session_items_chunk('a07', None, ['cost'], [{'id': line.pk, 'cost': '2'}], []) == 'ok'
    with transaction.atomic():
        enqueue_sessions(['a'])  # Its completion, queued without days.
    world.batch()
    live(world, 'b', (at(1, 6), '0.125'))
    world.batch()
    world.exact()
    assert world.published_value(DailyKey(None, 'claude_code', TODAY)).cost == Decimal('2.875')


def test_the_affected_days_read_finds_each_member_with_a_cost_on_each_day(world):
    from twicc.providers.statistics_prepare import CostPartials, prepare_affected_days

    world.session('a')
    world.session('a1', parent='a')
    live(world, 'a', (at(0, 1), '0.5'), (at(1, 1), '0.5'))
    live(world, 'a1', (at(1, 2), '1'), (at(1, 3), None))
    marked = []

    class Spy(CostPartials):
        def mark_stale(self, session_ids, found=None):
            marked.append((set(session_ids), {day: set(ids) for day, ids in (found or {}).items()}))

    keys = on_reader(prepare_affected_days, ('a',), Spy())
    assert {key.day for key in keys} == {DAY, TODAY}
    assert marked == [({'a', 'a1'}, {DAY: {'a'}, TODAY: {'a', 'a1'}})]
    assert fresh([DailyKey(None, 'claude_code', TODAY)])[0].cost == Decimal('1.5')


# ---------------------------------------------------------------------------
# R2: healing that survives a failed batch, a restart, and deleted sessions (independent review)
# ---------------------------------------------------------------------------


def stale_read_of(world, sid='r'):
    """``sid`` with a base used by a live batch, then a live batch whose read adds a stale base: a late item of an
    earlier day committed between its capture and its read. Its stored own cost is wrong until healed."""
    world.session(sid)
    live(world, sid, (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    live(world, sid, (at(1, 2), '0.25'))
    world.batch()
    late_item_after_the_capture(world, sid, at(-1, 4), '2')
    assert stored_own(sid) != whole_life(sid)


def test_a_healing_batch_that_fails_before_writing_heals_on_retry(world):
    stale_read_of(world)
    world.fail_publication = 1
    with pytest.raises(RuntimeError, match='publication fails'):
        world.batch()
    world.batch()  # The retry: the same entries.
    trees_exact()


def test_a_restart_between_a_stale_read_and_its_healing_batch(world):
    """The entry that names the late item's day is still queued: the batch after the restart sums the session."""
    from twicc.providers.statistics_prepare import CostPartials

    stale_read_of(world)
    world.consumer.cost_partials = CostPartials(clock=world.clock, today=world.today)  # A restart.
    world.batch()
    trees_exact()


def dayless_slice(world, sid, moment, cost):
    """A slice that changes its session (its storage incarnation) and adds a cost item: its root queued without days."""
    session = producer_session(sid)
    with transaction.atomic():
        before = session_contribution(session)
        world.lines[sid] += 1
        row = SessionItem.objects.create(session_id=sid, line_num=world.lines[sid], content='',
                                         kind='assistant_message', cost=Decimal(cost), timestamp=moment)
        Session.objects.filter(pk=sid).update(storage_incarnation=f'inc-{sid}-{world.lines[sid]}',
                                              last_updated_at=updated(world))
        session.refresh_from_db()
        apply_contribution_changes([], item_contributions(SessionItem.objects.filter(pk=row.pk)),
                                   before_sessions=[before], after_sessions=[session_contribution(session)])


def test_a_suspect_stays_one_until_its_healing_batch_is_acknowledged(world):
    """The stale read comes from a slice queued without days, which names no session: only the suspect, kept
    until a batch that summed it in full is acknowledged, heals it when that batch fails before writing."""
    world.session('r')
    live(world, 'r', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    live(world, 'r', (at(1, 2), '0.25'))
    world.batch()
    live(world, 'r', (at(1, 3), '0.125'))
    world.batch(between=lambda: dayless_slice(world, 'r', at(-1, 4), '2'))
    assert stored_own('r') != whole_life('r')
    world.fail_publication = 1
    with pytest.raises(RuntimeError, match='publication fails'):
        world.batch()
    assert bases(world).suspects() == {'r'}
    world.batch()
    trees_exact()
    assert bases(world).suspects() == frozenset()


def test_a_new_utc_day_forgets_the_suspects_of_deleted_sessions(world):
    from twicc.core.enums import Provider
    from twicc.providers.db_writer import DeleteSessionsPayload, _apply_delete_sessions_payload

    world.session('r')
    world.session('r1', parent='r')
    world.session('s')
    live(world, 'r1', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    live(world, 's', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    live(world, 'r1', (at(1, 2), '0.25'))
    live(world, 's', (at(1, 2), '0.25'))
    world.batch()  # Both bases used.
    _apply_delete_sessions_payload(DeleteSessionsPayload(provider=Provider.CLAUDE_CODE, session_ids=['r1']))
    world.fail_publication = 1
    live(world, 'r', (at(1, 3), '0.1'))
    with pytest.raises(RuntimeError, match='publication fails'):
        world.batch()
    live(world, 'r', (at(1, 4), '0.1'))
    world.today.day = TODAY + timedelta(days=1)
    world.batch()  # The failure made ``s`` a suspect, and the note of the deletion ``r1``.
    assert bases(world).suspects() == {'s'}  # ``s`` exists: its tree may still come back.
    live(world, 's', (at(2, 1), '0.5'))
    world.batch()
    trees_exact()
    assert bases(world).suspects() == frozenset()


def test_an_entry_of_the_earlier_form_on_an_earlier_day_reads_the_whole_life(world):
    """An entry of the earlier queue form names a day without its sessions: every base leaves."""
    world.session('r')
    live(world, 'r', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    world.lines['r'] += 1
    SessionItem.objects.create(session_id='r', line_num=world.lines['r'], content='', kind='assistant_message',
                               cost=Decimal(2), timestamp=at(-1, 4))
    Session.objects.filter(pk='r').update(last_updated_at=updated(world))
    StatisticsQueueEntry.objects.create(root_session_id='r', daily_keys=[
        [None, 'claude_code', DAY.isoformat()], ['p', 'claude_code', DAY.isoformat()]])
    world.batch()
    trees_exact()


def test_a_stale_read_from_a_slice_without_days_before_midnight_heals_after_it(world):
    """The root queued without days reaches the first batch of the new day: its members leave their bases (and
    the used ones become suspects) before the new day empties the cache."""
    world.session('r')
    live(world, 'r', (at(-2, 9), '1'), (at(1, 1), '0.5'))
    world.batch()
    live(world, 'r', (at(1, 2), '0.25'))
    world.batch(between=lambda: dayless_slice(world, 'r', at(-1, 4), '2'))
    assert stored_own('r') != whole_life('r')
    world.today.day = TODAY + timedelta(days=1)
    world.batch()
    trees_exact()
