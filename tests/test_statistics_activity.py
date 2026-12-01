from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.db import connection, connections
from django.db.models import Q
from django.test.utils import CaptureQueriesContext
from twicc.core.models import DailyActivity, Project, Session, SessionItem

pytestmark = pytest.mark.django_db(transaction=True)


def read(name, *args):
    def run():
        from twicc.providers import statistics_prepare
        try:
            with CaptureQueriesContext(connection) as queries:
                result = getattr(statistics_prepare, name)(*args)
            return result, [q['sql'] for q in queries]
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(run).result()


def root(sid, project='p', provider='claude_code', hidden=False):
    p, _ = Project.objects.get_or_create(id=project)
    return Session.objects.create(id=sid, project=p, provider=provider, file_path=f'/test/{sid}',
                                  created_at=datetime(2026, 10, 11, 23, tzinfo=UTC),
                                  hidden=hidden, user_message_count=1)


def item(session, day, cost=None):
    SessionItem.objects.create(session=session, line_num=day, content='{}', kind='user_message',
                               timestamp=datetime(2026, 10, day, tzinfo=UTC), cost=cost)


def test_days_and_daily_include_unrelated_trees_and_filters():
    from twicc.providers.contribution_revisions import DailyKey
    a, b, hidden = root('a'), root('b'), root('hidden', hidden=True)
    item(a, 11); item(a, 12, Decimal('1.25')); item(b, 12, Decimal(2))
    item(hidden, 12, Decimal(3)); item(root('other', 'q', 'codex'), 12, Decimal(9))
    keys, _ = read('prepare_affected_days', ('a', 'a', 'hidden'))
    assert set(keys) == {DailyKey(p, 'claude_code', date(2026, 10, d)) for p in ('p', None) for d in (11, 12)}
    assert len(keys) == 4
    values, queries = read('prepare_daily', DailyKey('p', 'claude_code', date(2026, 10, 12)))
    assert values == (2, 0, Decimal('6.25'))
    assert not any('"content"' in sql for sql in queries)
    assert read('prepare_daily', DailyKey(None, 'claude_code', date(2026, 10, 11)))[0] == (1, 2, Decimal(0))


def test_weekly_reads_daily_only_and_project_roots():
    from twicc.providers.contribution_revisions import DailyKey
    a = root('a'); a.total_cost = Decimal(5); a.save()
    Session.objects.create(id='child', project=a.project, provider=a.provider, file_path='/child',
                           type='subagent', parent_session=a, total_cost=Decimal(3))
    for d, cost in ((11, 99), (12, 2), (18, 3), (19, 99)):
        DailyActivity.objects.create(project=a.project, provider=a.provider, date=date(2026, 10, d),
                                     cost=cost, user_message_count=1, session_count=1)
    values, queries = read('prepare_weekly', DailyKey('p', a.provider, date(2026, 10, 12)))
    assert values == (2, 2, Decimal(5))
    assert not any('core_sessionitem' in sql for sql in queries)
    assert read('prepare_project_cost', 'p')[0] == Decimal(5)


@pytest.mark.parametrize('name,args', [
    ('prepare_affected_days', ((),)),
    ('prepare_daily', (None,)), ('prepare_weekly', (None,)),
    ('prepare_project_cost', ('p',)), ('prepare_workflow_cost', (1,)),
])
def test_preparation_rejects_main_thread(name, args):
    from twicc.providers import statistics_prepare
    with pytest.raises(RuntimeError, match='reader thread'):
        getattr(statistics_prepare, name)(*args)


def test_global_day_spans_projects_and_zero_conventions():
    from twicc.providers.contribution_revisions import DailyKey
    a, b = root('a'), root('b', project='q')
    item(a, 12, Decimal(1)); item(b, 12, Decimal(2))
    assert read('prepare_daily', DailyKey(None, a.provider, date(2026, 10, 12)))[0] == (2, 0, Decimal(3))
    assert read('prepare_weekly', DailyKey(None, a.provider, date(2026, 10, 12)))[0] == (0, 0, Decimal(0))
    assert read('prepare_project_cost', 'q')[0] is None


@pytest.mark.parametrize('project', ['p', None])
def test_daily_cost_sum_uses_partial_cost_index(project):
    from twicc.providers.contribution_revisions import DailyKey
    a, b = root('a'), root('b')
    item(a, 12, Decimal('1.25')); item(b, 12)
    values, queries = read('prepare_daily', DailyKey(project, a.provider, date(2026, 10, 12)))
    assert values == (2, 0, Decimal('1.25'))
    cost_sql, = [sql for sql in queries if 'SUM(' in sql]
    with connection.cursor() as cursor:
        cursor.execute('EXPLAIN QUERY PLAN ' + cost_sql)
        plan = ' '.join(row[3] for row in cursor.fetchall())
    assert 'idx_item_cost_' in plan


@pytest.mark.parametrize('project', ['p', None])
def test_daily_reads_start_from_the_day_not_from_every_session(project):
    """Each daily read drives through a day index: its cost follows the day's activity, not the history."""
    from twicc.providers.contribution_revisions import DailyKey
    for index in range(30):  # Many sessions, few active that day: the plan must not start from them.
        root(f'old-{index}')
    a = root('a')
    item(a, 12, Decimal('1.25'))
    _, queries = read('prepare_daily', DailyKey(project, a.provider, date(2026, 10, 12)))
    plans = []
    with connection.cursor() as cursor:
        for sql in queries:
            if sql.startswith('SELECT'):
                cursor.execute('EXPLAIN QUERY PLAN ' + sql)
                plans.append(' / '.join(row[3] for row in cursor.fetchall()))
    assert len(plans) == 3, plans
    messages, sessions, cost = plans
    assert messages.startswith('SEARCH core_sessionitem USING INDEX idx_item_user_all'), messages
    assert 'idx_session_daily_created' in sessions, sessions
    assert cost.startswith('SEARCH core_sessionitem USING INDEX idx_item_cost_all'), cost


def test_daily_values_match_a_plain_reading_of_the_day():
    """Same values as reading the day without any planner hint, over projects, providers and visibility."""
    from django.db.models import Sum

    from twicc.core.models import SessionType
    from twicc.providers.contribution_revisions import DailyKey

    sessions = [root('a'), root('b', project='q'), root('hidden', hidden=True), root('codex', provider='codex'),
                root('quiet')]
    Session.objects.filter(pk='quiet').update(user_message_count=0)
    child = Session.objects.create(id='child', project=sessions[0].project, provider='claude_code', file_path='/c',
                                   type='subagent', parent_session=sessions[0], user_message_count=1,
                                   created_at=datetime(2026, 10, 12, 5, tzinfo=UTC))
    line = 0
    for owner in (*sessions, child):
        for day, kind, cost in ((11, 'user_message', None), (12, 'user_message', Decimal('0.5')),
                                (12, 'assistant_message', Decimal('2.25')), (12, 'assistant_message', None),
                                (13, 'assistant_message', Decimal(4))):
            line += 1
            SessionItem.objects.create(session=owner, line_num=line, content='{}', kind=kind, cost=cost,
                                       timestamp=datetime(2026, 10, day, 12, tzinfo=UTC))

    def plain(key):
        start, end = DailyActivity.date_range(key.day)
        items = SessionItem.objects.filter(session__provider=key.provider, timestamp__gte=start, timestamp__lt=end)
        counted = Session.objects.filter(provider=key.provider, created_at__gte=start, created_at__lt=end,
                                         type=SessionType.SESSION, hidden=False, user_message_count__gt=0)
        if key.project_id is not None:
            items = items.filter(session__project_id=key.project_id)
            counted = counted.filter(project_id=key.project_id)
        return (items.filter(kind='user_message', session__type=SessionType.SESSION, session__hidden=False).count(),
                counted.count(), items.filter(cost__isnull=False).aggregate(cost=Sum('cost'))['cost'] or Decimal(0))

    for project in ('p', 'q', None):
        for provider in ('claude_code', 'codex'):
            for day in (11, 12, 13):
                key = DailyKey(project, provider, date(2026, 10, day))
                assert tuple(read('prepare_daily', key)[0]) == plain(key), key


def test_grouped_days_read_each_day_once_with_the_values_of_one_key_reads():
    """Every key of a provider's day comes from one read of that day (a ``FILTER`` per project)."""
    from twicc.providers.contribution_revisions import DailyKey
    a, b, hidden = root('a'), root('b', project='q'), root('hidden', project='q', hidden=True)
    codex = root('codex', provider='codex')
    line = 0
    for owner in (a, b, hidden, codex):
        for day, kind, cost in ((11, 'user_message', None), (12, 'user_message', Decimal('0.5')),
                                (12, 'assistant_message', Decimal('2.25')), (13, 'assistant_message', Decimal(4))):
            line += 1
            SessionItem.objects.create(session=owner, line_num=line, content='{}', kind=kind, cost=cost,
                                       timestamp=datetime(2026, 10, day, 12, tzinfo=UTC))
    keys = tuple(DailyKey(project, provider, date(2026, 10, day)) for provider in ('claude_code', 'codex')
                 for day in (11, 12, 13) for project in (None, 'p', 'q'))
    grouped, queries = read('prepare_dailies', keys)
    assert [key for key, _ in grouped] == list(keys)
    assert all(values == read('prepare_daily', key)[0] for key, values in grouped)
    selects = [sql for sql in queries if sql.startswith('SELECT')]
    assert len(selects) == 3 * 2 * 3  # Three reads per provider and day, whatever the number of its keys.
    assert dict(grouped)[DailyKey('q', 'claude_code', date(2026, 10, 12))] == (1, 0, Decimal('5.5'))


def test_prepared_aggregates_run_the_statement_of_aggregate():
    """A constant ``values()`` adds no ``GROUP BY``: the prepared reads are the ``aggregate()`` statements."""
    from django.db.models import Sum

    from twicc.core.query_hints import unindexed
    from twicc.providers.contribution_revisions import DailyKey

    a = root('a')
    item(a, 12, Decimal('1.25'))
    day = date(2026, 10, 12)
    _, queries = read('prepare_dailies', (DailyKey(None, 'claude_code', day), DailyKey('p', 'claude_code', day)))
    start, end = DailyActivity.date_range(day)
    items = SessionItem.objects.filter(timestamp__gte=start, timestamp__lt=end).alias(
        day_provider=unindexed('session__provider')).filter(day_provider='claude_code').filter(cost__isnull=False)
    with CaptureQueriesContext(connection) as expected:
        items.aggregate(v0=Sum('cost'), v1=Sum('cost', filter=Q(session__project_id='p')))
    assert expected.captured_queries[0]['sql'] in queries
    assert not any('GROUP BY' in sql for sql in queries)
    _, queries = read('prepare_weeklies', (DailyKey('p', 'claude_code', date(2026, 10, 12)),))
    with CaptureQueriesContext(connection) as expected:
        DailyActivity.objects.filter(project_id='p', provider='claude_code', date__gte=date(2026, 10, 12),
                                     date__lt=date(2026, 10, 19)).aggregate(
            messages=Sum('user_message_count'), sessions=Sum('session_count'), cost=Sum('cost'))
    assert expected.captured_queries[0]['sql'] in queries
    assert read('prepare_weeklies', ())[0] == ()


def test_project_cost_reads_only_the_project_index():
    a = root('a')
    a.total_cost = Decimal('1.5')
    a.save()
    value, queries = read('prepare_project_cost', 'p')
    assert value == Decimal('1.5')
    cost_sql, = [sql for sql in queries if 'SUM(' in sql]
    with connection.cursor() as cursor:
        cursor.execute('EXPLAIN QUERY PLAN ' + cost_sql)
        plan = ' '.join(row[3] for row in cursor.fetchall())
    assert 'COVERING INDEX idx_session_project_type_cost' in plan, plan


def test_day_keys_in_any_order_share_one_shape():
    """The global key first, then projects by id: one prepared shape per number of projects."""
    from twicc.providers import statistics_prepare
    from twicc.providers.contribution_revisions import DailyKey
    a, b = root('a'), root('b', project='q')
    item(a, 12, Decimal('1.25'))
    item(b, 12, Decimal(2))
    day = date(2026, 10, 12)
    keys = [DailyKey(None, 'claude_code', day), DailyKey('p', 'claude_code', day), DailyKey('q', 'claude_code', day)]
    statistics_prepare._DAY_SHAPES.clear()
    first, _ = read('prepare_dailies', tuple(keys))
    second, _ = read('prepare_dailies', tuple(reversed(keys)))
    assert list(statistics_prepare._DAY_SHAPES) == [(True, False, False)]
    assert dict(first) == dict(second)
    assert dict(first)[DailyKey('q', 'claude_code', day)] == (1, 0, Decimal(2))
    assert [key for key, _ in second] == list(reversed(keys))
    read('prepare_dailies', (DailyKey('q', 'claude_code', day), DailyKey('p', 'claude_code', day)))
    assert list(statistics_prepare._DAY_SHAPES) == [(True, False, False), (False, False)]
