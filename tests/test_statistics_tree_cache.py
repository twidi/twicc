"""The statistics reader keeps each recently used tree, and reads only the members a batch names.

``prepare_tree_costs`` read the launcher links, the rows and the workflows of every member of every tree of a
batch: about 33 µs per member, 9-11 ms per batch for a 290-member tree, growing with the tree's life. The
reader now keeps each tree's structure and stored costs (``statistics_prepare.TreeCache``): a live batch reads
the rows of the members it names and adds their changes up to the root in memory.

- A live batch runs the same statements and the same SQLite VM steps whatever the size of its tree.
- The stored costs equal a full recompute after every step of a long scenario: spawns, launcher links from
  any write path, native re-parenting, project moves, deletions, workflows, a background recompute, an undated
  cost item, a failed publication, the UTC day boundary, a restart, entries of the earlier queue form.
- The periodic rebuild reports and heals a kept tree that a write path changed without a signal.
"""

import logging
import re
from datetime import timedelta
from decimal import Decimal

import orjson
import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from twicc.core.models import AgentLink, Project, Session, SessionItem, StatisticsQueueEntry, Workflow
from twicc.providers.live_aggregates import apply_contribution_changes, session_contribution
from tests.statistics_threads import on_reader
from tests.row_snapshots import built_once
from tests.test_statistics_cost_partials import DAY, World, at, empty_tables, producer_session
from tests.test_statistics_own_cost_bases import launch, live, trees_exact, updated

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
def full_reads(monkeypatch):
    """The roots each batch reads in full (``statistics_prepare._read_tree``), cleared by ``step``."""
    from twicc.providers import statistics_prepare

    roots = []
    original = statistics_prepare._read_tree

    def counted(root, *args):
        roots.append(root)
        return original(root, *args)

    monkeypatch.setattr(statistics_prepare, '_read_tree', counted)
    return roots


@pytest.fixture
def tree_warnings(monkeypatch):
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


def step(world, full_reads, **kwargs) -> set[str]:
    """Run one batch; every stored cost (sessions, workflows, projects) equals a full recompute after it.

    Returns the roots the batch read in full."""
    full_reads.clear()
    world.batch(**kwargs)
    read = set(full_reads)
    everything_exact()
    return read


def everything_exact():
    from twicc.providers.statistics_prepare import prepare_project_cost, prepare_workflow_cost

    trees_exact()
    for pk, cost, phases in Workflow.objects.values_list('pk', 'cost', 'phases_cost'):
        assert (cost, phases) == on_reader(prepare_workflow_cost, pk), pk
    for pid, cost in Project.objects.values_list('id', 'total_cost'):
        assert cost == on_reader(prepare_project_cost, pid), pid


def kept(world) -> tuple[str, ...]:
    return world.consumer.cost_partials.trees.roots()


def changed_session(world, sid, **fields):
    """A session change through its producer path (``apply_contribution_changes``): its roots queued without days."""
    session = producer_session(sid)
    with transaction.atomic():
        before = session_contribution(session)
        Session.objects.filter(pk=sid).update(**fields)
        session.refresh_from_db()
        apply_contribution_changes([], [], before_sessions=[before], after_sessions=[session_contribution(session)])


def tree(world):
    """Root ``r`` with ``a`` (launched by ``r``) and ``b`` (unlinked), each with costs; ``s`` beside it.

    The first rows of a test, written by the producers once per run and copied back for the next tests
    (``built_once``): sessions, items, launcher link and queue entries are the same at each call.
    """
    def build():
        world.session('r')
        world.session('a', parent='r')
        world.session('b', parent='r')
        launch('r', 'a')
        world.session('s')
        live(world, 'r', (at(-2, 9), '1'), (at(1, 1), '0.5'))
        live(world, 'a', (at(1, 2), '0.25'))
        live(world, 'b', (at(-1, 3), '2'))
        live(world, 's', (at(1, 3), '0.125'))
        return tuple(world.lines.items()), world.updates

    lines, world.updates = built_once('statistics_tree_cache.tree', build)
    world.lines.update(lines)


# ---------------------------------------------------------------------------
# A live batch does not read the whole tree
# ---------------------------------------------------------------------------


def live_batch_cost(world, monkeypatch, members: int):
    """The statements and SQLite VM steps of the tree costs of one live batch of a ``members``-member tree."""
    from twicc.providers import statistics_prepare

    world.session('big')
    # The members in one write, their launcher links in another: what the test measures starts at the third
    # batch, on a tree the first batch reads in full whatever wrote it.
    world.spawn('big', [f'm{index:03}' for index in range(members - 1)])
    AgentLink.objects.bulk_create(
        AgentLink(session_id='big', agent_id=f'm{index:03}', tool_use_line_num=1, tool_use_id=f'm{index:03}')
        for index in range(1, members - 1, 2))
    live(world, 'big', (at(1, 1), '0.5'))
    live(world, 'm000', (at(1, 2), '0.25'))
    world.batch()  # The first batch of the tree: read in full.
    live(world, 'm000', (at(1, 3), '0.125'))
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
    live(world, 'm000', (at(1, 4), '0.0625'))
    world.batch()
    monkeypatch.setattr(statistics_prepare, 'prepare_tree_costs', original)
    everything_exact()
    (steps, statements), = measured
    return steps, statements


def test_a_live_batch_reads_the_same_rows_whatever_the_tree_size(monkeypatch):
    from twicc.core.models import DailyActivity, WeeklyActivity

    def run(members):
        world = World(monkeypatch)
        try:
            return live_batch_cost(world, monkeypatch, members)
        finally:
            world.close()
            empty_tables(StatisticsQueueEntry, DailyActivity, WeeklyActivity, AgentLink, SessionItem, Session, Project)

    def shape(cost):
        steps, statements = cost
        return steps, [re.sub(r'[0-9]+', '0', sql) for sql in statements]  # The followed link id differs.

    small, large = run(3), run(150)
    assert shape(small) == shape(large)
    statements = large[1]
    # No member list: the named member's row, and the launcher links and workflows created since the last batch.
    assert not any('"parent_session_id" IN' in sql for sql in statements), statements
    links, = [sql for sql in statements if 'core_agentlink' in sql]
    assert '"core_agentlink"."id" >' in links
    workflows, = [sql for sql in statements if 'core_workflow' in sql]
    assert '"core_workflow"."id" >' in workflows
    members, = [sql for sql in statements if '"raw_stale"' in sql]
    assert members.endswith('"core_session"."id" IN (\'m000\')')


# ---------------------------------------------------------------------------
# Exactness through every structure change
# ---------------------------------------------------------------------------


def test_tree_costs_stay_exact_through_structure_changes(world, full_reads, monkeypatch, tree_warnings):
    from twicc.core.enums import Provider
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.compute_base import BaseSessionCompute
    from twicc.providers.db_writer import DeleteSessionsPayload, _apply_delete_sessions_payload
    from twicc.providers.statistics_prepare import CostPartials

    tree(world)
    assert step(world, full_reads) == {'r', 's'}
    assert set(kept(world)) == {'r', 's'}

    live(world, 'a', (at(1, 4), '0.125'))  # A live slice: the kept tree.
    assert step(world, full_reads) == set()
    live(world, 'b', (at(-1, 5), '0.5'))  # A late item of an earlier day.
    assert step(world, full_reads) == set()

    world.session('c', parent='r')  # A spawn without any cost: nothing to read.
    assert step(world, full_reads) == set()
    live(world, 'c', (at(1, 5), '0.75'))  # Its first cost, named by its hint: its tree is read again.
    assert step(world, full_reads) == {'r'}
    live(world, 'c', (at(1, 6), '0.25'))
    assert step(world, full_reads) == set()

    launch('a', 'b')  # A launcher found for a kept member (any write path): read again.
    live(world, 'a', (at(1, 6), '0.01'))
    assert step(world, full_reads) == {'r'}
    assert Session.objects.get(pk='a').subagents_cost == Decimal('2.5')

    world.session('d', parent='r')
    live(world, 'd', (at(1, 7), '0.3'))
    assert step(world, full_reads) == {'r'}
    launch('b', 'd')  # A link that queues nothing, seen by a batch of another tree: ``r`` leaves the cache.
    live(world, 's', (at(1, 7), '0.01'))
    full_reads.clear()
    world.batch()
    assert full_reads == [] and 'r' not in kept(world)
    live(world, 'r', (at(1, 8), '0.01'))
    assert step(world, full_reads) == {'r'}
    assert Session.objects.get(pk='b').subagents_cost == Decimal('0.3')

    # A workflow of a kept member, and the session of one of its agents.
    world.session('wf_1:x', parent='r')
    live(world, 'wf_1:x', (at(1, 8), '0.4'))
    assert step(world, full_reads) == {'r'}
    envelope = {'workflowProgress': [{'type': 'workflow_agent', 'agentId': 'x', 'phaseIndex': 1}]}
    ClaudeCodeSessionsWatcher._save_workflow_run('a', 'p', 'wf_1', orjson.dumps(envelope).decode())
    assert step(world, full_reads) == set()
    assert Workflow.objects.get(run_id='wf_1').cost == Decimal('0.4')
    live(world, 'wf_1:x', (at(1, 9), '0.1'))
    assert step(world, full_reads) == set()
    assert Workflow.objects.get(run_id='wf_1').cost == Decimal('0.5')

    # A background recompute rewrites an earlier cost of ``b`` (noted), before its tree completes.
    first = SessionItem.objects.get(session_id='b', line_num=1)
    assert BaseSessionCompute.apply_session_items_chunk('b', None, ['cost'], [{'id': first.pk, 'cost': '3'}], []) == 'ok'
    live(world, 'r', (at(1, 9), '0.01'))
    assert step(world, full_reads) == set()
    live(world, 'a', (None, '0.2'))  # An undated cost item: its entry forces ``a``.
    assert step(world, full_reads) == set()

    world.move('a', 'q')  # A project move: queued without days.
    assert step(world, full_reads) == {'r'}
    changed_session(world, 'c', parent_session_id='s')  # Native re-parenting to another tree.
    assert step(world, full_reads) == {'r', 's'}
    _apply_delete_sessions_payload(DeleteSessionsPayload(provider=Provider.CLAUDE_CODE, session_ids=['d']))
    assert step(world, full_reads) == {'r'}

    live(world, 'b', (at(1, 10), '0.2'))
    world.fail_publication = 1
    with pytest.raises(RuntimeError, match='publication fails'):
        world.batch()
    assert step(world, full_reads) == {'r'}  # The retry reads every tree again.

    world.today.day = TODAY + timedelta(days=1)  # UTC midnight.
    live(world, 'b', (at(2, 1), '0.05'))
    assert step(world, full_reads) == set()
    world.consumer.cost_partials = CostPartials(clock=world.clock, today=world.today)  # A restart.
    live(world, 'b', (at(2, 2), '0.05'))
    assert step(world, full_reads) == {'r'}
    world.clock.now += 15 * 60  # The periodic rebuild.
    live(world, 'b', (at(2, 3), '0.05'))
    assert step(world, full_reads) == {'r'}
    assert not tree_warnings


# ---------------------------------------------------------------------------
# Each signal that reads a kept tree again
# ---------------------------------------------------------------------------


def kept_tree(world, full_reads):
    tree(world)
    step(world, full_reads)
    live(world, 'a', (at(1, 4), '0.125'))
    assert step(world, full_reads) == set()


def test_a_new_launcher_link_of_a_kept_member_reads_its_tree_again(world, full_reads):
    kept_tree(world, full_reads)
    launch('a', 'b')
    live(world, 'r', (at(1, 5), '0.01'))
    assert step(world, full_reads) == {'r'}
    assert Session.objects.get(pk='a').subagents_cost == Decimal(2)


def test_a_new_member_with_its_first_cost_reads_its_tree_again(world, full_reads):
    kept_tree(world, full_reads)
    world.session('c', parent='r')
    launch('a', 'c')
    live(world, 'c', (at(1, 5), '0.5'))
    assert step(world, full_reads) == {'r'}
    assert Session.objects.get(pk='a').total_cost == Decimal('0.875')


def test_a_noted_member_of_a_kept_tree_is_read_again(world, full_reads):
    """A background recompute rewrites a cost and notes its session; the tree completes later."""
    from twicc.providers.compute_base import BaseSessionCompute

    kept_tree(world, full_reads)
    first = SessionItem.objects.get(session_id='b', line_num=1)
    assert BaseSessionCompute.apply_session_items_chunk('b', None, ['cost'], [{'id': first.pk, 'cost': '3'}], []) == 'ok'
    live(world, 's', (at(1, 5), '0.01'))  # A batch of another tree takes the note.
    world.batch()
    live(world, 'r', (at(1, 5), '0.01'))
    assert step(world, full_reads) == set()


def test_a_deleted_member_noted_without_an_entry_reads_its_tree_again(world, full_reads):
    """A member gone with no entry for its root: its note re-reads it, and its missing row reads the tree."""
    from twicc.providers.statistics_queue import note_changed_cost_sessions

    kept_tree(world, full_reads)
    with transaction.atomic():
        Session.objects.filter(pk='b').delete()
        note_changed_cost_sessions(['b'])
    live(world, 'a', (at(1, 5), '0.01'))
    assert step(world, full_reads) == {'r'}


def test_a_new_workflow_of_a_kept_member_is_recalculated(world, full_reads):
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher

    kept_tree(world, full_reads)
    world.session('wf_1:x', parent='r')
    live(world, 'wf_1:x', (at(1, 5), '0.4'))
    step(world, full_reads)
    envelope = {'workflowProgress': [{'type': 'workflow_agent', 'agentId': 'x', 'phaseIndex': 1}]}
    ClaudeCodeSessionsWatcher._save_workflow_run('b', 'p', 'wf_1', orjson.dumps(envelope).decode())
    assert step(world, full_reads) == set()
    assert Workflow.objects.get(run_id='wf_1').cost == Decimal('0.4')


def test_a_root_queued_without_days_reads_its_tree_again(world, full_reads):
    """A root moved to another project: both projects' costs are recalculated."""
    kept_tree(world, full_reads)
    world.move('r', 'q')
    assert step(world, full_reads) == {'r'}
    assert Project.objects.get(pk='q').total_cost == Session.objects.get(pk='r').total_cost


def test_an_entry_of_the_earlier_form_reads_its_tree_again(world, full_reads):
    """An entry of the earlier queue form names its day without its sessions."""
    kept_tree(world, full_reads)
    world.lines['b'] += 1
    SessionItem.objects.create(session_id='b', line_num=world.lines['b'], content='', kind='assistant_message',
                               cost=Decimal(2), timestamp=at(1, 5))
    Session.objects.filter(pk='b').update(last_updated_at=updated(world))
    StatisticsQueueEntry.objects.create(root_session_id='r', daily_keys=[
        [None, 'claude_code', TODAY.isoformat()], ['p', 'claude_code', TODAY.isoformat()]])
    assert step(world, full_reads) == {'r'}


def test_an_undated_cost_item_noted_after_the_read_reaches_its_tree(world, full_reads, monkeypatch):
    """Its entry forces its session: the note can land after the batch read the tree."""
    from twicc.providers import statistics_queue

    kept_tree(world, full_reads)
    note = statistics_queue.note_changed_cost_sessions
    late = []
    monkeypatch.setattr(statistics_queue, 'note_changed_cost_sessions', lambda ids: late.append(frozenset(ids)))
    live(world, 'b', (None, '0.75'))
    monkeypatch.setattr(statistics_queue, 'note_changed_cost_sessions', note)
    assert late == [{'b'}]
    assert step(world, full_reads) == set()


def test_a_failed_publication_reads_every_tree_again(world, full_reads, monkeypatch):
    """The batch kept the costs it prepared; its publication failed before writing them: its retry must write."""
    kept_tree(world, full_reads)
    live(world, 'a', (at(1, 5), '0.5'))
    world.fail_publication = 1
    with pytest.raises(RuntimeError, match='publication fails'):
        world.batch()
    assert step(world, full_reads) == {'r'}


def test_kept_trees_are_bounded(world, full_reads, monkeypatch):
    from twicc.providers import statistics_prepare

    monkeypatch.setattr(world.consumer.cost_partials.trees, '_limit', 2)
    for sid in ('x', 'y', 'z'):
        world.session(sid)
        live(world, sid, (at(1, 1), '0.5'))
        step(world, full_reads)
    assert kept(world) == ('y', 'z')
    live(world, 'x', (at(1, 2), '0.5'))
    assert step(world, full_reads) == {'x'}
    assert kept(world) == ('z', 'x')
    assert statistics_prepare.COST_TREE_LIMIT == 64


# ---------------------------------------------------------------------------
# The periodic rebuild
# ---------------------------------------------------------------------------


def test_the_periodic_rebuild_reports_and_heals_a_silent_structure_change(world, full_reads, tree_warnings):
    kept_tree(world, full_reads)
    AgentLink.objects.filter(session_id='r', agent_id='a').delete()  # A write path that signals nothing.
    launch('b', 'a')
    AgentLink.objects.filter(session_id='b', agent_id='a').update(id=0)  # Below the followed link id.
    live(world, 'r', (at(1, 5), '0.01'))
    full_reads.clear()
    world.batch()
    assert full_reads == []  # Unseen: wrong until the rebuild.
    assert Session.objects.get(pk='b').subagents_cost is None
    world.clock.now += 15 * 60
    live(world, 'r', (at(1, 6), '0.01'))
    assert step(world, full_reads) == {'r'}
    message, = [record.getMessage() for record in tree_warnings]
    assert 'tree cache of r' in message and "'a'" in message, message


def test_the_periodic_rebuild_does_not_report_a_change_still_in_the_queue(world, full_reads, tree_warnings):
    kept_tree(world, full_reads)
    world.clock.now += 15 * 60
    live(world, 'a', (at(1, 5), '0.01'))
    # Committed after the capture: the full read sees it, its entry waits for the next batch.
    assert step(world, full_reads, between=lambda: changed_session(world, 'b', project_id='q')) == {'r'}
    assert not tree_warnings
    assert step(world, full_reads) == {'r'}


def test_the_periodic_rebuild_does_not_report_a_new_member_or_a_noted_one(world, full_reads, tree_warnings):
    """A new member with its first cost (named by its hint) and a deleted member (noted) at the rebuild."""
    from twicc.providers.statistics_queue import note_changed_cost_sessions

    kept_tree(world, full_reads)
    world.session('c', parent='r')
    world.clock.now += 15 * 60
    with transaction.atomic():
        Session.objects.filter(pk='b').delete()
        note_changed_cost_sessions(['b'])
    live(world, 'c', (at(1, 5), '0.5'))
    assert step(world, full_reads) == {'r'}
    assert not tree_warnings


def moved_run(world, full_reads, save):
    """``wf_1`` saved by ``b`` (tree ``r``), then resumed from ``s``: its row moves to ``s``, keeping its id."""
    from twicc.providers.statistics_prepare import prepare_workflow_cost

    tree(world)
    world.session('wf_1:x', parent='r')
    live(world, 'wf_1:x', (at(1, 5), '0.4'))
    world.session('wf_1:y', parent='s')
    live(world, 'wf_1:y', (at(1, 6), '0.2'))
    step(world, full_reads)
    live(world, 's', (at(1, 6), '0.01'))
    assert step(world, full_reads) == set()
    envelope = orjson.dumps({'workflowProgress': [{'type': 'workflow_agent', 'agentId': 'x', 'phaseIndex': 1}]}).decode()
    save('b', 'wf_1', envelope)
    assert step(world, full_reads) == set()
    pk = Workflow.objects.get(run_id='wf_1').pk
    save('s', 'wf_1', envelope)
    assert Workflow.objects.get(run_id='wf_1').pk == pk and Workflow.objects.get(pk=pk).session_id == 's'
    assert step(world, full_reads) == {'r', 's'}  # Both trees queued without days.
    live(world, 'wf_1:y', (at(1, 7), '0.3'))
    assert step(world, full_reads) == set()
    assert Workflow.objects.get(pk=pk).cost == on_reader(prepare_workflow_cost, pk)[0] == Decimal('0.9')


def test_a_workflow_run_moved_by_the_watcher_recalculates_both_trees(world, full_reads):
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher

    moved_run(world, full_reads, lambda sid, run, raw: ClaudeCodeSessionsWatcher._save_workflow_run(sid, 'p', run, raw))


def test_a_workflow_run_moved_by_the_boot_backfill_recalculates_both_trees(world, full_reads):
    from twicc.core.enums import Provider
    from twicc.providers.db_writer import UpsertWorkflowPayload, _apply_upsert_workflow_payload

    moved_run(world, full_reads, lambda sid, run, raw: _apply_upsert_workflow_payload(UpsertWorkflowPayload(
        provider=Provider.CLAUDE_CODE, session_id=sid, run_id=run, raw_json=raw)))
