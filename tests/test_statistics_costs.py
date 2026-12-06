"""Selective own-cost reads and launcher hierarchy snapshots."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.statistics_threads import on_reader
from twicc.core.models import AgentLink, Project, Session, SessionItem

# The lines are dated 2026-10-14: freeze the clock one day later so the content storage sees hot sessions.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("frozen_now"),
    pytest.mark.frozen_now_at(datetime(2026, 10, 15, tzinfo=UTC)),
]
NOW = datetime(2026, 10, 14, tzinfo=UTC)


@pytest.fixture
def source():
    project = Project.objects.create(id='cost-project')

    def row(sid, parent=None, marker=None, updated=NOW, cached=None):
        return Session(
            id=sid, project=project, provider='claude_code', file_path=f'/test/{sid}',
            parent_session_id=parent, type='subagent' if parent else 'session',
            last_updated_at=updated, items_cost_computed_through_at=marker, self_cost=cached,
            storage_incarnation=f'inc-{sid}',
        )

    def create(sid, own='1', **fields):
        session = row(sid, **fields)
        session.save(force_insert=True)
        if own is not None:
            SessionItem.objects.create(session=session, line_num=1, content='{}', cost=Decimal(own))
        return session

    def create_many(sids, own, **fields):
        """The rows of ``create`` for each id, in one statement per table."""
        sessions = Session.objects.bulk_create([row(sid, **fields) for sid in sids])
        SessionItem.objects.bulk_create([
            SessionItem(session=session, line_num=1, content='{}', cost=Decimal(own)) for session in sessions
        ])

    create.many = create_many
    return create


def prepare(*roots, force_cost_session_ids=()):
    from twicc.providers.statistics_prepare import prepare_tree_costs

    def run():
        with CaptureQueriesContext(connection) as queries:
            result = prepare_tree_costs(roots, force_cost_session_ids)
        return result, [q['sql'] for q in queries.captured_queries]
    return on_reader(run)


def link(parent, child):
    AgentLink.objects.create(session_id=parent, agent_id=child, tool_use_line_num=1, tool_use_id=child)


def test_own_cost_sum_uses_partial_cost_index(source):
    source('root', '1.25')
    SessionItem.objects.create(session_id='root', line_num=2, content='{}', cost=None)
    result, queries = prepare('root')
    assert result.own_updates[0].self_cost == Decimal('1.25')
    cost_sql, = [sql for sql in queries if 'SUM(' in sql and 'core_sessionitem' in sql]
    with connection.cursor() as cursor:
        cursor.execute('EXPLAIN QUERY PLAN ' + cost_sql)
        plan = ' '.join(row[3] for row in cursor.fetchall())
    assert 'idx_item_cost_session' in plan


def test_only_changed_member_sums_items(source):
    source('root', marker=NOW, cached='1')
    source.many([f'cached-{index}' for index in range(398)], '1', parent='root', marker=NOW, cached='1')
    source('changed', '2', parent='root', marker=NOW, updated=NOW + timedelta(seconds=1), cached='1')
    result, queries = prepare('root')
    sums = [sql for sql in queries if 'SUM(' in sql and 'core_sessionitem' in sql]
    assert len(sums) == 1
    assert "'changed'" in sums[0]
    assert "'cached-" not in sums[0]
    assert [row.session_id for row in result.own_updates] == ['changed']
    assert {row.session_id: row.total_cost for row in result.session_costs}['root'] == Decimal(401)


def test_subtree_costs_include_nested_agents_once(source):
    source('root', '1')
    source('child', '2', parent='root')
    source('grandchild', '3', parent='root')
    link('root', 'child')
    link('child', 'grandchild')
    result, _ = prepare('root')
    costs = {row.session_id: row for row in result.session_costs}
    assert costs['child'].total_cost == Decimal(5)
    assert costs['root'].total_cost == Decimal(6)
    assert costs['root'].subagents_cost == Decimal(5)


def test_unlinked_member_counts_once(source):
    source('root', '1')
    source('child', '2', parent='root')
    source('grandchild', '3', parent='root')
    link('child', 'grandchild')
    result, _ = prepare('root', 'root')
    assert len(result.session_costs) == 3
    assert {row.session_id: row.total_cost for row in result.session_costs} == {
        'root': Decimal(6), 'child': Decimal(5), 'grandchild': Decimal(3),
    }


@pytest.mark.parametrize('updated', [NOW, NOW - timedelta(seconds=1)])
def test_accepted_equal_timestamp_cache_hit(source, updated):
    source('root', '9', marker=NOW, updated=updated, cached='2')
    result, queries = prepare('root')
    assert result.own_updates == ()
    assert result.session_costs[0].self_cost == Decimal(2)
    assert result.session_costs[0].storage_incarnation == 'inc-root'
    assert not any('core_sessionitem' in sql for sql in queries)


@pytest.mark.parametrize('marker,updated', [(None, NOW), (None, None), (NOW, None)])
def test_null_marker_or_source_timestamp_forces_sum(source, marker, updated):
    source('root', '3', marker=marker, updated=updated, cached='9')
    result, _ = prepare('root')
    assert result.own_updates[0].self_cost == Decimal(3)
    assert result.own_updates[0].observed_at == updated




def test_prepare_rejects_main_thread(source):
    from twicc.providers.statistics_prepare import prepare_tree_costs
    source('root')
    with pytest.raises(RuntimeError, match='thread'):
        prepare_tree_costs(('root',))


@pytest.mark.parametrize('publication', ['chunk', 'final'])
def test_actual_background_publication_resets_marker(source, publication):
    from twicc.providers.compute_base import BaseSessionCompute

    session = source('root')
    item = SessionItem.objects.get(session=session)
    Session.objects.filter(pk=session.id).update(items_cost_computed_through_at=NOW)
    if publication == 'chunk':
        assert BaseSessionCompute.apply_session_items_chunk(
            session.id, None, ['cost'], [{'id': item.id, 'cost': 2}], [],
        ) == 'ok'
    else:
        assert BaseSessionCompute.apply_session_complete({
            'session_id': session.id, 'history_facts': [],
            'item_fields': ['cost'], 'item_updates': [{'id': item.id, 'cost': 2}],
        }).outcome == 'applied'
    session.refresh_from_db()
    assert session.items_cost_computed_through_at is None



@pytest.mark.parametrize('own,expected', [(None, None), ('0', Decimal(0)), ('0.123456', Decimal('0.123456'))])
def test_own_cost_null_zero_and_precision(source, own, expected):
    source('root', own=own)
    result, _ = prepare('root')
    assert result.own_updates[0].self_cost == expected
    if expected is None:
        assert result.session_costs == ()  # Already stored as NULL: nothing to write.
    else:
        assert result.session_costs[0].total_cost == (expected if expected else None)


@pytest.mark.parametrize('own,expected', [(None, None), ('0', Decimal(0))])
def test_subagents_preserve_null_and_zero(source, own, expected):
    source('root')
    source('child', own=own, parent='root')
    result, _ = prepare('root')
    assert {row.session_id: row.subagents_cost for row in result.session_costs}['root'] == expected




@pytest.mark.parametrize('updated', [NOW, NOW - timedelta(seconds=1)])
def test_forced_member_sums_even_with_current_marker(source, updated):
    source('root', '9', marker=NOW, updated=updated, cached='2')
    source('child', '3', parent='root', marker=NOW, cached='1')
    result, queries = prepare('root', force_cost_session_ids=('root', 'missing'))
    assert [row.session_id for row in result.own_updates] == ['root']
    assert result.own_updates[0].self_cost == Decimal(9)
    sums = [sql for sql in queries if 'SUM(' in sql and 'core_sessionitem' in sql]
    assert len(sums) == 1
    assert "'child'" not in sums[0]
    assert {row.session_id: row.total_cost for row in result.session_costs}['root'] == Decimal(10)


def test_a_published_tree_writes_only_the_sessions_whose_costs_move(source):
    """A batch for one moved subagent writes it and its ancestors, never its unchanged siblings."""
    from datetime import timedelta

    from twicc.providers.statistics_prepare import SessionCosts

    source('root')
    for name in ('a', 'b', 'c'):
        source(name, parent='root')
    first, _ = prepare('root')
    assert {row.session_id for row in first.session_costs} == {'root', 'a', 'b', 'c'}
    for row in first.session_costs:  # Published as the consumer does.
        Session.objects.filter(pk=row.session_id).update(
            self_cost=row.self_cost, subagents_cost=row.subagents_cost, total_cost=row.total_cost)
    for row in first.own_updates:
        Session.objects.filter(pk=row.session_id).update(items_cost_computed_through_at=row.observed_at)
    assert prepare('root')[0].session_costs == ()  # Nothing moved: nothing to write.
    moved = Session.objects.get(pk='b')
    SessionItem.objects.create(session=moved, line_num=2, content='{}', cost=Decimal('2.5'))
    Session.objects.filter(pk='b').update(last_updated_at=NOW + timedelta(minutes=1))
    second, _ = prepare('root')
    costs = {row.session_id: row for row in second.session_costs}
    assert set(costs) == {'root', 'b'}
    assert costs['b'] == SessionCosts('b', Decimal('3.5'), None, Decimal('3.5'), 'inc-b')
    assert costs['root'].subagents_cost == Decimal('5.5') and costs['root'].total_cost == Decimal('6.5')
