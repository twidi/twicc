"""The statistics reader keeps each recent UTC day's cost per session, and re-reads only the changed sessions.

A live batch read every cost item of its day, for each provider, to publish one day's cost: the
read grew with the day's activity (about 13 ms at the end of a busy day, 30 ms on the heaviest).
The cost of a day is now the sum of its sessions' costs, kept on the reader thread
(``statistics_prepare.CostPartials``): a batch re-reads only the sessions its queue entries name.

- Every value a batch publishes equals a full recompute of its key (``prepare_daily``), digit for
  digit: varied data, deleted sessions, sessions moved between projects, two providers, the UTC
  day boundary, retries and duplicate entries, entries of the earlier queue form, a new UTC day.
- A live batch runs the same statements whatever the number of cost items of its day.
- The periodic rebuild reports a session whose cached cost differed: a write path that names no session.
"""

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from django.db import connection, transaction

from twicc.core.enums import ItemKind
from twicc.core.models import DailyActivity, Project, Session, SessionItem, StatisticsQueueEntry, WeeklyActivity
from twicc.providers.contribution_revisions import DailyKey
from twicc.providers.live_aggregates import (
    ItemContribution, SessionContribution, apply_contribution_changes, changed_daily_keys, item_contributions,
    session_contribution,
)

from tests.row_snapshots import built_once
from tests.statistics_threads import admitted, keep_reader_threads, on_reader

pytestmark = pytest.mark.django_db(transaction=True)

DAY = date(2026, 11, 30)


def at(days: int, hour: int, minute: int = 0, second: int = 0, micro: int = 0) -> datetime:
    return datetime.combine(DAY + timedelta(days=days), datetime.min.time(), tzinfo=UTC).replace(
        hour=hour, minute=minute, second=second, microsecond=micro)


_PRODUCER_FIELDS = ('project_id', 'provider', 'parent_session_id', 'type', 'hidden', 'created_at', 'user_message_count',
                    'storage_incarnation')


def producer_session(sid) -> Session:
    """The session ``sid`` as a producer holds it: the columns ``session_contribution`` reads, and no other.

    A session row has about a hundred columns: Django builds and compiles their read at each call, several
    times the cost of the write that follows. This read is compiled once (``twicc.core.prepared_models``).
    """
    from twicc.core.prepared_models import prepared_first_only

    session = prepared_first_only(Session, sid, _PRODUCER_FIELDS)
    if session is None:
        raise Session.DoesNotExist(sid)
    return session


def empty_tables(*models) -> None:
    """Empty the tables of ``models`` between two worlds of one test, in the given order (children first).

    One statement per table: ``QuerySet.delete`` reads every row and follows every relation to collect the
    rows to delete with it. A row left in another table that references a deleted one fails the commit.
    """
    with transaction.atomic(), connection.cursor() as cursor:
        for model in models:
            cursor.execute(f'DELETE FROM {connection.ops.quote_name(model._meta.db_table)}')


def fresh(keys) -> list:
    """A full recompute of each key (every cost item of its day), on a reader thread."""
    from twicc.providers.statistics_prepare import prepare_daily

    return on_reader(lambda: [prepare_daily(key) for key in keys])


def record(values) -> tuple:
    return values.user_message_count, values.session_count, str(values.cost)


class Clock:
    def __init__(self):
        self.now = 1_000.0

    def __call__(self):
        return self.now


class Today:
    def __init__(self, day):
        self.day = day

    def __call__(self):
        return self.day


class World:
    """Sessions and items written as the producers write them; one consumer for every batch, as in production."""

    def __init__(self, monkeypatch):
        from twicc.providers import db_writer, statistics_publication as publication
        from twicc.providers.statistics_prepare import CostPartials
        from twicc.providers.statistics_queue import take_changed_cost_sessions
        from twicc.providers.statistics_runtime import StatisticsConsumer

        take_changed_cost_sessions()  # Forget the notes of earlier tests.
        keep_reader_threads(monkeypatch)
        for pid in ('p', 'q'):
            Project.objects.create(id=pid)
        self.lines: dict[str, int] = {}
        self.clock, self.today = Clock(), Today(DAY + timedelta(days=1))
        self.consumer = StatisticsConsumer()
        self.consumer.cost_partials = CostPartials(clock=self.clock, today=self.today)
        self.published: list = []
        self.fail_publication = 0
        publish = publication.publish_tree_costs

        async def tree_costs(prepared, *, dailies=()):
            if self.fail_publication:
                self.fail_publication -= 1
                raise RuntimeError('publication fails')
            self.published.append(tuple(dailies))
            await publish(prepared, dailies=dailies)

        self.notified = []

        async def notify(roots, project_ids, owners, **kwargs):
            self.notified.append((project_ids, kwargs['activity_project_ids']))

        monkeypatch.setattr(db_writer, 'publish_statistics_sync', admitted)
        monkeypatch.setattr(publication, 'publish_tree_costs', tree_costs)
        monkeypatch.setattr(publication, 'notify_statistics_published', notify)

    def close(self):
        async def close():
            await self.consumer.close()
        asyncio.run(close())

    def restart(self):
        from twicc.providers.statistics_prepare import CostPartials
        from twicc.providers.statistics_runtime import StatisticsConsumer

        self.close()
        self.consumer = StatisticsConsumer()
        self.consumer.cost_partials = CostPartials(clock=self.clock, today=self.today)

    def last_notified_project_ids(self):
        return self.notified[-1][0]

    def session(self, sid, *, project='p', provider='claude_code', parent=None, created=None):
        session = Session.objects.create(
            id=sid, project_id=project, provider=provider, file_path=f'/test/{sid}', parent_session_id=parent,
            type='subagent' if parent else 'session', storage_incarnation=f'inc-{sid}',
            created_at=created or at(0, 1), last_updated_at=at(0, 1))
        self.lines[sid] = 0
        with transaction.atomic():
            apply_contribution_changes([], [], before_sessions=[], after_sessions=[session_contribution(session)])
        return session

    def spawn(self, parent, sids):
        """Subagents of ``parent`` created in one source transaction: one write, and one change of their tree."""
        sessions = Session.objects.bulk_create(
            Session(id=sid, project_id='p', provider='claude_code', file_path=f'/test/{sid}', parent_session_id=parent,
                    type='subagent', storage_incarnation=f'inc-{sid}', created_at=at(0, 1), last_updated_at=at(0, 1))
            for sid in sids)
        self.lines.update(dict.fromkeys(sids, 0))
        with transaction.atomic():
            apply_contribution_changes([], [], before_sessions=[],
                                       after_sessions=[session_contribution(session) for session in sessions])

    def items(self, sid, *specs):
        """New items ``(moment, cost[, kind])`` of one session, in one source transaction."""
        session = producer_session(sid)
        with transaction.atomic():
            before = session_contribution(session)
            first = self.lines[sid] + 1
            self.lines[sid] += len(specs)
            ids = [row.pk for row in SessionItem.objects.bulk_create(
                SessionItem(session_id=sid, line_num=line, content='', kind=kind[0] if kind else 'assistant_message',
                            cost=None if cost is None else Decimal(cost), timestamp=moment)
                for line, (moment, cost, *kind) in enumerate(specs, first))]
            Session.objects.filter(pk=sid).update(last_updated_at=specs[-1][0])
            apply_contribution_changes([], item_contributions(SessionItem.objects.filter(pk__in=ids)),
                                       before_sessions=[before], after_sessions=[session_contribution(session)])

    def correct(self, sid, line, **changes):
        """An existing item's cost or timestamp changed by a live slice (a replayed line)."""
        session = producer_session(sid)
        rows = SessionItem.objects.filter(session_id=sid, line_num=line)
        with transaction.atomic():
            before = item_contributions(rows)
            rows.update(**{field: Decimal(value) if field == 'cost' else value for field, value in changes.items()})
            Session.objects.filter(pk=sid).update(last_updated_at=at(3, 0, 0, self.lines[sid]))
            apply_contribution_changes(before, item_contributions(rows), before_sessions=[session_contribution(session)],
                                       after_sessions=[session_contribution(session)])

    def move(self, sid, project):
        session = producer_session(sid)
        with transaction.atomic():
            before = session_contribution(session)
            Session.objects.filter(pk=sid).update(project_id=project)
            session.refresh_from_db()
            apply_contribution_changes([], [], before_sessions=[before], after_sessions=[session_contribution(session)])

    def silent(self, sid, line, cost):
        """A cost written without any queue entry or note: a write path that misses its hint."""
        SessionItem.objects.filter(session_id=sid, line_num=line).update(cost=Decimal(cost))

    def batch(self, between=None):
        """Capture the queue and run one batch; ``between`` writes after the capture, before the batch reads."""
        from twicc.providers.statistics_queue import capture_queue

        batch = capture_queue()
        assert batch is not None
        if between is not None:
            between()

        async def run():
            await self.consumer.run_batch(batch)
        asyncio.run(run())
        return batch

    def exact(self, published=None):
        """Every value of the last batch equals a full recompute of its key, digit for digit."""
        published = self.published[-1] if published is None else published
        assert published, 'the batch published no daily row'
        keys = [key for key, _ in published]
        assert [record(values) for _, values in published] == [record(values) for values in fresh(keys)], keys
        for key, values in published:
            row = DailyActivity.objects.get(project_id=key.project_id, provider=key.provider, date=key.day)
            assert row.cost == values.cost.quantize(Decimal('0.000001')), key

    def published_value(self, key):
        return dict(self.published[-1])[key]


@pytest.fixture
def world(monkeypatch):
    world = World(monkeypatch)
    try:
        yield world
    finally:
        world.close()


@pytest.fixture
def cache_warnings(monkeypatch):
    """The warnings of the statistics reader's logger, whatever the logging configuration earlier tests left.

    ``settings_test.LOGGING`` disables the loggers that exist when it is applied: not caplog's propagation.
    """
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


def two_providers(world):
    """Two providers, two projects, a subagent, and costs on both sides of the UTC midnight.

    The first rows of a test, written by the producers once per run and copied back for the next tests
    (``built_once``): sessions, items and queue entries are the same at each call.
    """
    def build():
        world.session('a')
        world.session('b', provider='codex')
        world.session('c', project='q')
        world.session('c1', project='q', parent='c')
        world.session('d', project='q', provider='codex')
        world.items('a', (at(1, 8), None, 'user_message'), (at(1, 8, 1), '0.125'))
        world.items('b', (at(1, 9), '0.333333'))
        world.items('c', (at(0, 23, 59, 59, 999_999), '1.000001'), (at(1, 0), '2.5'))
        world.items('c1', (at(1, 10), '0.000001'))
        world.items('d', (at(1, 11), '3'))
        return tuple(world.lines.items())

    world.lines.update(built_once('statistics_cost_partials.two_providers', build))


# ---------------------------------------------------------------------------
# Producers: the session ids of each day, the creation day
# ---------------------------------------------------------------------------


def contribution(**changes):
    values = {'session_id': 's', 'project_id': 'p', 'provider': 'claude_code', 'parent_session_id': None,
              'type': 'session', 'hidden': False, 'created_at': at(-5, 10), 'user_message_count': 1}
    values.update(changes)
    return SessionContribution(**values)


def item(sid='s', kind=None, cost=None, moment=None):
    return ItemContribution(sid, 'p', 'claude_code', at(1, 12) if moment is None else moment, kind, cost)


def both(day, *sessions):
    return {DailyKey('p', 'claude_code', day): frozenset(sessions), DailyKey(None, 'claude_code', day): frozenset(sessions)}


def test_changed_days_name_the_sessions_whose_cost_items_changed():
    one = DAY + timedelta(days=1)
    assert changed_daily_keys([], [item(cost=Decimal(1))], [contribution()], [contribution()]) == both(one, 's')
    # A changed cost (a replayed line) names the session; so does a cost moved to another day, on both days.
    assert changed_daily_keys([item(cost=Decimal(1))], [item(cost=Decimal(2))], [contribution()],
                              [contribution()]) == both(one, 's')
    assert changed_daily_keys([item(cost=Decimal(1))], [item(cost=Decimal(1), moment=at(2, 0))], [contribution()],
                              [contribution()]) == {**both(one, 's'), **both(DAY + timedelta(days=2), 's')}
    # A user message without a cost changes its day's messages, not its costs.
    assert changed_daily_keys([], [item(kind=ItemKind.USER_MESSAGE)], [contribution(user_message_count=2)],
                              [contribution(user_message_count=2)], crossed=frozenset()) == both(one)
    assert changed_daily_keys([], [], [contribution()], [contribution(hidden=True)]) is None


def test_the_creation_day_only_when_the_message_count_crosses_zero():
    one, created = DAY + timedelta(days=1), (DAY - timedelta(days=5))
    message = [item(kind=ItemKind.USER_MESSAGE)]
    # The count was already above zero: the session already counts on its creation day.
    assert changed_daily_keys([], message, [contribution()], [contribution()], crossed=frozenset()) == both(one)
    assert changed_daily_keys([], message, [contribution(user_message_count=0)], [contribution(user_message_count=0)],
                              crossed=frozenset({'s'})) == {**both(one), **both(created)}
    # A caller that does not know the crossings keeps the creation day of every changed user message.
    assert changed_daily_keys([], message, [contribution()], [contribution()]) == {**both(one), **both(created)}


def test_contribution_changes_queue_the_creation_day_only_on_the_first_message(world):
    world.session('old', created=at(-5, 10))
    StatisticsQueueEntry.objects.all().delete()
    world.items('old', (at(1, 8), None, 'user_message'))
    assert StatisticsQueueEntry.objects.get().daily_keys == [
        [None, 'claude_code', '2026-11-25', []], ['p', 'claude_code', '2026-11-25', []],
        [None, 'claude_code', '2026-12-01', []], ['p', 'claude_code', '2026-12-01', []]]
    world.items('old', (at(1, 9), None, 'user_message'), (at(1, 9, 1), '0.5'))
    assert StatisticsQueueEntry.objects.order_by('-id').first().daily_keys == [
        [None, 'claude_code', '2026-12-01', ['old']], ['p', 'claude_code', '2026-12-01', ['old']]]
    assert Session.objects.get(pk='old').user_message_count == 2
    world.batch()
    world.exact()
    assert DailyActivity.objects.get(project_id='p', date=date(2026, 11, 25)).session_count == 1


def test_sessions_noted_outside_the_queue_count_once_committed_and_overflow_to_a_full_read(monkeypatch):
    from twicc.providers import statistics_queue
    from twicc.providers.statistics_queue import note_changed_cost_sessions, take_changed_cost_sessions

    take_changed_cost_sessions()
    with pytest.raises(ValueError), transaction.atomic():
        note_changed_cost_sessions(['rolled-back'])
        raise ValueError
    with transaction.atomic():
        note_changed_cost_sessions(['a', 'b'])
        assert statistics_queue.peek_changed_cost_sessions() == frozenset()
    assert take_changed_cost_sessions() == {'a', 'b'}
    assert take_changed_cost_sessions() == frozenset()
    monkeypatch.setattr(statistics_queue, 'CHANGED_COST_SESSIONS_LIMIT', 2)
    with transaction.atomic():
        note_changed_cost_sessions(['a', 'b', 'c'])
    assert take_changed_cost_sessions() is None  # Too many to keep: every cached day is read again.
    assert take_changed_cost_sessions() == frozenset()


def test_too_many_notes_read_every_cached_day_again_and_publish_what_changed(world, monkeypatch):
    from twicc.providers import statistics_queue

    one = DAY + timedelta(days=1)
    world.today.day = DAY + timedelta(days=2)
    two_providers(world)
    world.session('e', project='q')
    world.items('e', (at(1, 6), '4'))
    world.batch()
    monkeypatch.setattr(statistics_queue, 'CHANGED_COST_SESSIONS_LIMIT', 1)
    Session.objects.filter(pk='e').delete()
    with transaction.atomic():
        statistics_queue.note_changed_cost_sessions(['e', 'unknown'])  # Too many: the notes are lost.
    world.items('a', (at(2, 1), '0.1'))  # A batch of another day.
    world.batch()
    key = DailyKey('q', 'claude_code', one)
    assert key in dict(world.published[-1])
    world.exact()


def test_a_day_with_too_many_sessions_to_re_read_leaves_the_cache():
    """Half the day's sessions, at least 16 and at most 300: past that, a full read of the day is cheaper."""
    from twicc.providers.statistics_prepare import CostPartials, SessionDayCost, _CachedDay, _stale_limit

    def day(count):
        return _CachedDay({f's{index}': SessionDayCost('claude_code', 'p', Decimal(1)) for index in range(count)}, 0.0)

    assert [_stale_limit(day(count)) for count in (0, 10, 40, 600, 2000)] == [16, 16, 20, 300, 300]
    partials = CostPartials(today=lambda: DAY)
    partials.begin()
    partials._days[DAY] = day(40)
    partials.mark_stale({f's{index}' for index in range(18)} | {'not-held'}, {DAY: {'m0', 'm1'}})
    assert partials.days() == (DAY,)
    partials.mark_stale({'not-held-either'})  # A session the day does not hold, that no read found there.
    assert partials.days() == (DAY,)
    partials.mark_stale({'s39'})
    assert partials.days() == ()
    assert partials.republish_keys() == ()  # Nothing published from those sessions: nothing to publish again.


def test_the_queue_reads_both_entry_forms():
    from twicc.providers.statistics_queue import append_roots, capture_queue

    one, two = DAY + timedelta(days=1), DAY + timedelta(days=2)
    with transaction.atomic():
        append_roots(['r'], daily_keys={**both(one, 'x'), DailyKey(None, 'codex', one): frozenset({'y'})})
        append_roots(['r'], daily_keys=both(one, 'z'))
        append_roots(['s'], daily_keys=set(both(two)))  # A plain set of keys: no session named.
    # The form the versions before the session ids wrote: entries can outlive an upgrade.
    StatisticsQueueEntry.objects.create(root_session_id='t', daily_keys=[['p', 'claude_code', '2026-12-03']])
    entries = list(StatisticsQueueEntry.objects.order_by('id').values_list('daily_keys', flat=True))
    assert entries[0][0] == [None, 'claude_code', '2026-12-01', ['x']]
    assert entries[2][0] == [None, 'claude_code', '2026-12-02']
    batch = capture_queue()
    assert batch.day_cost_sessions == ((one, ('x', 'y', 'z')), (two, None), (date(2026, 12, 3), None))
    hinted = dict(batch.root_daily_keys)
    assert set(hinted['r']) == {*both(one), DailyKey(None, 'codex', one)}
    assert set(hinted['t']) == {DailyKey('p', 'claude_code', date(2026, 12, 3))}


# ---------------------------------------------------------------------------
# Exactness of the published values
# ---------------------------------------------------------------------------


def test_live_batches_publish_the_values_of_a_full_recompute(world):
    two_providers(world)
    world.batch()
    world.exact()
    # The day before: ``c`` and the creation day of ``a`` (its first message); the day: two providers, two projects.
    assert len(world.published[-1]) == 9
    world.items('a', (at(1, 12), '0.1'))
    world.batch()
    world.exact()
    world.correct('a', 2, cost='0.7')  # A cost corrected by a replayed line.
    world.batch()
    world.exact()
    world.correct('c', 2, timestamp=at(0, 23))  # A cost moved to the previous UTC day.
    world.batch()
    world.exact()
    assert {key.day for key, _ in world.published[-1]} == {DAY, DAY + timedelta(days=1)}
    world.correct('c', 1, cost='0')
    world.items('b', (at(1, 13), '0.000002'), (at(1, 13, 1), None))
    world.batch()
    world.exact()


def test_a_session_moved_to_another_project_reads_its_days_again(world):
    two_providers(world)
    world.batch()
    world.move('c', 'p')  # A session change: every day of its tree read in full, and out of the cache.
    world.batch()
    world.exact()
    world.items('a', (at(1, 14), '0.01'))
    world.batch()
    world.exact()
    assert world.published_value(DailyKey('p', 'claude_code', DAY + timedelta(days=1))).cost == Decimal('2.635')


def test_a_deleted_tree_leaves_the_cached_costs(world):
    from twicc.core.enums import Provider
    from twicc.providers.db_writer import DeleteSessionsPayload, _apply_delete_sessions_payload

    two_providers(world)
    world.batch()
    _apply_delete_sessions_payload(DeleteSessionsPayload(provider=Provider.CLAUDE_CODE, session_ids=['c']))
    assert not StatisticsQueueEntry.objects.exists()  # No root is left to queue.
    world.items('a', (at(1, 15), '0.02'))  # A later batch of the same day heals its global row.
    world.batch()
    world.exact()
    assert world.published_value(DailyKey(None, 'claude_code', DAY + timedelta(days=1))).cost == Decimal('0.145')


def test_retries_and_duplicate_entries_publish_the_same_values(world):
    two_providers(world)
    world.batch()
    world.items('a', (at(1, 16), '0.3'))
    world.items('a', (at(1, 16, 1), '0.4'))
    with transaction.atomic():  # A duplicate of the last entry.
        from twicc.providers.statistics_queue import append_roots
        append_roots(['a'], daily_keys=both(DAY + timedelta(days=1), 'a'))
    world.fail_publication = 1
    with pytest.raises(RuntimeError, match='publication fails'):
        world.batch()
    assert StatisticsQueueEntry.objects.count() == 3
    world.batch()  # The retry: the same entries, the cache already holds their sessions.
    world.exact()
    assert world.published_value(DailyKey('p', 'claude_code', DAY + timedelta(days=1))).cost == Decimal('0.825')


def test_entries_of_the_earlier_form_read_their_days_again(world):
    two_providers(world)
    world.batch()
    world.items('c', (at(1, 17, 30), '0.5'))  # In the same batch, an entry naming its session for that day.
    # An item queued by the version before the session ids: its entry names the day only.
    SessionItem.objects.create(session_id='a', line_num=99, content='', kind='assistant_message',
                               cost=Decimal(5), timestamp=at(1, 17))
    StatisticsQueueEntry.objects.create(root_session_id='a', daily_keys=[
        [None, 'claude_code', (DAY + timedelta(days=1)).isoformat()],
        ['p', 'claude_code', (DAY + timedelta(days=1)).isoformat()]])
    world.batch()
    world.exact()
    # The next live batch of that day, for another session of the same provider, still holds the new cost.
    world.items('c', (at(1, 18), '0.5'))
    world.batch()
    world.exact()
    assert world.published_value(DailyKey(None, 'claude_code', DAY + timedelta(days=1))).cost == Decimal('8.625001')


def test_a_background_compute_of_a_cached_session_reaches_the_next_batch(world):
    """A background compute writes a session's item rows before its tree completes: no queue entry yet."""
    from twicc.providers.compute_base import BaseSessionCompute

    two_providers(world)
    world.batch()
    line = SessionItem.objects.get(session_id='c', line_num=2)
    assert BaseSessionCompute.apply_session_items_chunk('c', None, ['cost'], [{'id': line.pk, 'cost': '9'}], []) == 'ok'
    assert not StatisticsQueueEntry.objects.exists()
    world.items('a', (at(1, 18), '0.5'))
    world.batch()
    world.exact()
    assert world.published_value(DailyKey(None, 'claude_code', DAY + timedelta(days=1))).cost == Decimal('9.625001')


def test_a_new_utc_day_reads_the_cached_days_again(world):
    two_providers(world)
    world.batch()
    world.silent('c', 2, '7')  # A write that missed its hint, on the cached day.
    world.today.day = DAY + timedelta(days=2)
    world.items('a', (at(1, 23, 59), '0.25'))  # A late slice for the previous UTC day.
    world.batch()
    world.exact()


def test_at_most_four_days_stay_cached(world):
    world.session('a')
    world.today.day = DAY + timedelta(days=6)
    for day in range(6):
        world.items('a', (at(day, 12), '1'))
        world.batch()
    assert list(world.consumer.cost_partials.days()) == [DAY + timedelta(days=day) for day in range(2, 6)]
    world.items('a', (at(0, 13), '2'))  # An evicted day is read again in full.
    world.batch()
    world.exact()


def test_the_periodic_rebuild_reports_a_session_that_named_no_hint(world, cache_warnings):
    two_providers(world)
    world.batch()
    world.silent('c', 2, '7')
    world.items('a', (at(1, 19), '0.01'))
    world.batch()
    stale = world.published_value(DailyKey(None, 'claude_code', DAY + timedelta(days=1)))
    assert stale.cost != fresh([DailyKey(None, 'claude_code', DAY + timedelta(days=1))])[0].cost
    world.clock.now += 15 * 60
    world.items('a', (at(1, 20), '0.02'))
    world.batch()
    world.exact()
    warnings = list(cache_warnings)
    assert len(warnings) == 1, [r.getMessage() for r in warnings]
    assert "'c'" in warnings[0].getMessage() and '2026-12-01' in warnings[0].getMessage()
    cache_warnings.clear()
    world.clock.now += 15 * 60  # The next rebuild finds nothing to report.
    world.items('a', (at(1, 21), '0.03'))
    world.batch()
    world.exact()
    assert not cache_warnings


def test_the_periodic_rebuild_does_not_report_a_change_still_in_the_queue(world, cache_warnings):
    """A slice committed after the batch captured the queue is in the batch's snapshot, and named by its entry."""
    two_providers(world)
    world.batch()
    world.clock.now += 15 * 60
    world.items('a', (at(1, 19), '0.01'))
    world.batch(between=lambda: world.items('c', (at(1, 19, 1), '0.04')))
    assert not cache_warnings
    world.exact()
    world.batch()  # The entry of the slice that came between.
    world.exact()


def test_the_rebuild_before_fifteen_minutes_keeps_the_cache(world):
    two_providers(world)
    world.batch()
    world.silent('c', 2, '7')
    world.clock.now += 15 * 60 - 1
    world.items('a', (at(1, 19), '0.01'))
    world.batch()
    stale = world.published_value(DailyKey(None, 'claude_code', DAY + timedelta(days=1)))
    assert stale.cost != fresh([DailyKey(None, 'claude_code', DAY + timedelta(days=1))])[0].cost


# ---------------------------------------------------------------------------
# What a live batch reads
# ---------------------------------------------------------------------------


def live_batch_statements(world, sessions: int, items: int) -> list[str]:
    """The statements of ``prepare_dailies`` in one live batch of one session, on a day of many cost items."""
    from twicc.providers import statistics_prepare

    world.session('live')
    for index in range(sessions):
        sid = f'other-{index:03}'
        world.session(sid)
        world.items(sid, *((at(1, 1 + minute // 60, minute % 60), '0.01') for minute in range(items)))
    world.items('live', (at(1, 22), '0.5'))
    world.batch()  # Builds the day.
    world.items('live', (at(1, 22, 1), '0.25'))
    world.batch()  # Compiles the shapes of a live batch.
    statements = []
    original = statistics_prepare.prepare_dailies

    def counted(*args):
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as queries:
            result = original(*args)
        statements.extend(query['sql'] for query in queries)
        return result

    statistics_prepare.prepare_dailies = counted
    try:
        world.items('live', (at(1, 22, 2), '0.125'))
        world.batch()
    finally:
        statistics_prepare.prepare_dailies = original
    world.exact()
    return statements


def test_a_live_batch_reads_the_same_statements_whatever_the_day_size(monkeypatch):
    def run(sessions, items):
        world = World(monkeypatch)
        try:
            return live_batch_statements(world, sessions, items)
        finally:
            world.close()
            empty_tables(StatisticsQueueEntry, DailyActivity, WeeklyActivity, SessionItem, Session, Project)

    small, large = run(1, 1), run(30, 40)
    assert small == large
    # No read of the day's cost items: one read of the changed session's own, through its index range.
    assert not any('SUM("core_sessionitem"."cost")' in sql for sql in large), large
    costs = [sql for sql in large if 'SUM("U0"."cost")' in sql]
    assert len(costs) == 1 and '"core_session"."id" IN (\'live\')' in costs[0], large
    with connection.cursor() as cursor:
        cursor.execute('EXPLAIN QUERY PLAN ' + costs[0])
        plan = ' '.join(row[3] for row in cursor.fetchall())
    assert 'USING INDEX idx_item_cost_session (session_id=? AND timestamp>? AND timestamp<?)' in plan, plan


# ---------------------------------------------------------------------------
# Roots queued without days, healing of the periodic rebuild (independent review)
# ---------------------------------------------------------------------------


def stored_cost(key):
    return DailyActivity.objects.get(project_id=key.project_id, provider=key.provider, date=key.day).cost


def test_a_root_queued_without_days_in_a_batch_with_a_live_slice_of_the_same_day(world):
    """A Codex rollout migration deletes every item of a session and queues its root without days."""
    from twicc.providers.live_aggregates import enqueue_sessions

    two_providers(world)
    world.batch()
    with transaction.atomic():
        SessionItem.objects.filter(session_id='d').delete()
        enqueue_sessions(['d'])  # Neither a day nor a note: the batch re-reads the tree's members.
    world.items('b', (at(1, 12), '0.5'))  # A live slice of the same provider and day, in the same batch.
    world.batch()
    world.exact()
    assert world.published_value(DailyKey(None, 'codex', DAY + timedelta(days=1))).cost == Decimal('0.833333')


def test_a_project_move_in_a_batch_with_a_live_slice_of_the_same_day(world):
    two_providers(world)
    world.batch()
    world.move('c', 'p')
    world.items('a', (at(1, 14), '0.01'))
    world.batch()
    world.exact()


def test_a_root_queued_without_days_and_no_day_left_heals_the_next_batch_of_its_day(world):
    """Its tree has no cost item left: the batch reads no day, the cached day re-reads the tree at its next use."""
    from twicc.providers.live_aggregates import enqueue_sessions

    two_providers(world)
    world.batch()
    with transaction.atomic():
        SessionItem.objects.filter(session_id='d').delete()
        enqueue_sessions(['d'])
    world.batch()
    world.session('d2', project='q', provider='codex')
    world.items('d2', (at(1, 12), '0.5'))
    world.batch()
    world.exact()
    assert world.published_value(DailyKey('q', 'codex', DAY + timedelta(days=1))).cost == Decimal('0.5')


def test_the_rollout_migration_notes_its_session(world):
    """The migration's own path: every item of the session deleted, then its root queued without days."""
    from twicc.core.enums import Provider
    from twicc.providers.codex.rollout_migration import ReplaceCodexHistoryJob, _begin_replace_codex_history
    from twicc.providers.statistics_queue import peek_changed_cost_sessions

    two_providers(world)
    world.batch()
    _begin_replace_codex_history(ReplaceCodexHistoryJob(Provider.CODEX, 'd', [], 0, 0, 0.0, None))
    assert peek_changed_cost_sessions() == {'d'}
    world.items('b', (at(1, 12), '0.5'))
    world.batch()
    world.exact()
    assert world.published_value(DailyKey(None, 'codex', DAY + timedelta(days=1))).cost == Decimal('0.833333')


def test_the_periodic_rebuild_publishes_again_the_keys_it_heals(world, cache_warnings):
    """A wrong cached cost reached a key of another project; the rebuild runs in a batch of one project only."""
    from twicc.core.models import WeeklyActivity
    from twicc.providers.statistics_prepare import prepare_weekly

    one = DAY + timedelta(days=1)
    two_providers(world)
    world.batch()
    world.silent('d', 1, '7')  # Codex, project q: a write path that names no session.
    world.session('d2', project='q', provider='codex')
    world.items('d2', (at(1, 12), '0.5'))
    world.batch()
    key = DailyKey('q', 'codex', one)
    assert stored_cost(key) != fresh([key])[0].cost  # Published from the wrong cached cost.
    world.clock.now += 15 * 60
    world.items('b', (at(1, 13), '0.25'))  # Project p only: the rebuild of the day finds d.
    world.batch()
    published = dict(world.published[-1])
    assert {key, DailyKey(None, 'codex', one)} <= set(published)
    world.exact()
    assert stored_cost(key) == Decimal('7.500000')
    assert len(cache_warnings) == 1 and "'d'" in cache_warnings[0].getMessage()
    monday = DailyKey('q', 'codex', DAY)

    expected = on_reader(prepare_weekly, monday)
    assert WeeklyActivity.objects.get(project_id='q', provider='codex', date=DAY).cost == expected.cost


def test_a_note_that_lands_after_a_batch_read_heals_the_next_batch(world, monkeypatch):
    """A note lands just after its commit: a batch reading in between uses the cached cost once."""
    from twicc.core.enums import Provider
    from twicc.providers import statistics_queue
    from twicc.providers.db_writer import DeleteSessionsPayload, _apply_delete_sessions_payload

    two_providers(world)
    world.batch()
    late = []
    note = statistics_queue.note_changed_cost_sessions
    monkeypatch.setattr(statistics_queue, 'note_changed_cost_sessions', lambda ids: late.append(frozenset(ids)))
    _apply_delete_sessions_payload(DeleteSessionsPayload(provider=Provider.CLAUDE_CODE, session_ids=['c']))
    monkeypatch.setattr(statistics_queue, 'note_changed_cost_sessions', note)
    world.items('a', (at(1, 15), '0.02'))
    world.batch()  # Reads before the note lands.
    global_key = DailyKey(None, 'claude_code', DAY + timedelta(days=1))
    assert world.published_value(global_key).cost != fresh([global_key])[0].cost
    for ids in late:
        note(ids)  # The note lands.
    world.items('a', (at(1, 16), '0.03'))
    world.batch()
    world.exact()
    assert world.published_value(global_key).cost == Decimal('0.175')


def test_a_note_that_lands_after_a_batch_read_a_past_day_publishes_its_keys_again(world):
    """The batch that read the day before the note published the deleted cost; later batches never name that day."""
    from twicc.providers.statistics_queue import note_changed_cost_sessions

    one = DAY + timedelta(days=1)
    world.today.day = DAY + timedelta(days=2)  # The day of the costs is a past day.
    two_providers(world)
    world.session('e', project='q')
    world.items('e', (at(1, 6), '4'))
    world.batch()
    Session.objects.filter(pk='e').delete()  # Committed; its note has not landed yet.
    world.items('c', (at(1, 23), '0.5'))  # A late slice of that past day reads it in between.
    world.batch()
    key = DailyKey('q', 'claude_code', one)
    assert stored_cost(key) != fresh([key])[0].cost
    with transaction.atomic():
        note_changed_cost_sessions(['e'])  # The note lands.
    for index in range(3):  # Later batches of the live day only, past the periodic rebuild too.
        world.clock.now += 15 * 60
        world.items('a', (at(2, 1 + index), '0.1'))
        world.batch()
    assert stored_cost(key) == fresh([key])[0].cost.quantize(Decimal('0.000001'))
    assert stored_cost(DailyKey(None, 'claude_code', one)) == Decimal('3.125001')


def test_keys_to_publish_again_survive_a_failed_batch(world):
    from twicc.providers.statistics_queue import note_changed_cost_sessions

    one = DAY + timedelta(days=1)
    world.today.day = DAY + timedelta(days=2)
    two_providers(world)
    world.session('e', project='q')
    world.items('e', (at(1, 6), '4'))
    world.batch()
    Session.objects.filter(pk='e').delete()
    world.items('c', (at(1, 23), '0.5'))
    world.batch()
    with transaction.atomic():
        note_changed_cost_sessions(['e'])
    world.items('a', (at(2, 1), '0.1'))
    world.fail_publication = 1  # The batch that re-reads the note fails before it publishes.
    with pytest.raises(RuntimeError, match='publication fails'):
        world.batch()
    world.batch()  # Its retry: the same entries, the cache already re-read the note.
    key = DailyKey('q', 'claude_code', one)
    assert key in dict(world.published[-1])
    assert stored_cost(key) == fresh([key])[0].cost.quantize(Decimal('0.000001'))
    world.items('a', (at(2, 2), '0.1'))
    world.batch()  # Published and acknowledged: not again.
    assert key not in dict(world.published[-1])


def test_a_read_that_fails_after_the_notes_landed_keeps_their_keys(world, monkeypatch):
    from twicc.providers.statistics_prepare import CostPartials
    from twicc.providers.statistics_queue import note_changed_cost_sessions

    one = DAY + timedelta(days=1)
    world.today.day = DAY + timedelta(days=2)
    two_providers(world)
    world.session('e', project='q')
    world.items('e', (at(1, 6), '4'))
    world.batch()
    Session.objects.filter(pk='e').delete()
    world.items('c', (at(1, 23), '0.5'))
    world.batch()
    with transaction.atomic():
        note_changed_cost_sessions(['e'])
    world.items('a', (at(2, 1), '0.1'))
    settle = CostPartials.settle

    def fail(self):
        monkeypatch.setattr(CostPartials, 'settle', settle)
        raise RuntimeError('read fails')

    monkeypatch.setattr(CostPartials, 'settle', fail)
    with pytest.raises(RuntimeError, match='read fails'):
        world.batch()  # The cache is emptied: the keys of its notes stay to publish.
    world.batch()
    key = DailyKey('q', 'claude_code', one)
    assert key in dict(world.published[-1])
    assert stored_cost(key) == fresh([key])[0].cost.quantize(Decimal('0.000001'))


def window_batch_then_late_note(world, monkeypatch):
    """Delete ``c1`` (its root ``c`` survives); a batch reads the day before the note lands. Returns the note."""
    from twicc.core.enums import Provider
    from twicc.providers import statistics_queue
    from twicc.providers.db_writer import DeleteSessionsPayload, _apply_delete_sessions_payload

    late = []
    note = statistics_queue.note_changed_cost_sessions
    monkeypatch.setattr(statistics_queue, 'note_changed_cost_sessions', lambda ids: late.append(frozenset(ids)))
    _apply_delete_sessions_payload(DeleteSessionsPayload(provider=Provider.CLAUDE_CODE, session_ids=['c1']))
    monkeypatch.setattr(statistics_queue, 'note_changed_cost_sessions', note)
    world.batch()  # The surviving root ``c``: its day from the cache, ``c1`` still counted.

    def land():
        for ids in late:
            note(ids)
    return land


def test_a_day_dropped_for_a_big_dayless_tree_keeps_the_keys_of_a_note_landed_before(world, monkeypatch):
    """A workflow save queues a big tree without days: its members drop the day before the batch takes the note."""
    from twicc.providers.live_aggregates import enqueue_sessions

    one = DAY + timedelta(days=1)
    world.today.day = DAY + timedelta(days=2)
    two_providers(world)
    for index in range(20):  # More members than the day may wait to re-read.
        world.session(f'a{index:02}', parent='a')
    world.batch()
    land = window_batch_then_late_note(world, monkeypatch)
    land()
    with transaction.atomic():
        enqueue_sessions(['a'])
    world.batch()
    for index in range(2):
        world.items('a', (at(2, 1 + index), '0.1'))
        world.batch()
    for key in (DailyKey('q', 'claude_code', one), DailyKey(None, 'claude_code', one)):
        assert stored_cost(key) == fresh([key])[0].cost.quantize(Decimal('0.000001')), key


def test_a_new_utc_day_keeps_the_keys_of_a_note_landed_before(world, monkeypatch):
    one = DAY + timedelta(days=1)
    two_providers(world)  # The day of the costs is the live day.
    world.batch()
    land = window_batch_then_late_note(world, monkeypatch)
    land()
    world.today.day = DAY + timedelta(days=2)  # UTC midnight passes.
    world.items('a', (at(2, 1), '0.1'))
    world.batch()
    for key in (DailyKey('q', 'claude_code', one), DailyKey(None, 'claude_code', one)):
        assert stored_cost(key) == fresh([key])[0].cost.quantize(Decimal('0.000001')), key


def test_keys_found_while_a_batch_reads_are_published_by_the_next_batch():
    """A note taken during a batch's read can follow that read's snapshot: its keys wait for the next batch.

    (A commit inside another thread's read snapshot cannot happen on the in-memory test database: the rule is
    checked on the cache directly.)
    """
    from twicc.providers.statistics_prepare import CostPartials, SessionDayCost, _CachedDay
    from twicc.providers.statistics_queue import take_changed_cost_sessions

    take_changed_cost_sessions()
    partials = CostPartials(today=lambda: DAY)
    partials.begin()
    partials._days[DAY] = _CachedDay({'e': SessionDayCost('claude_code', 'q', Decimal(4))}, 0.0)
    partials._days[DAY].noted = {'e'}
    partials._reading = True
    partials.forget(DAY)
    partials._reading = False
    assert partials.republish_keys() == ()
    partials.begin()
    assert set(partials.republish_keys()) == {DailyKey('q', 'claude_code', DAY), DailyKey(None, 'claude_code', DAY)}


def move_whole_tree(world):
    world.session('r')
    world.session('k', parent='r')
    world.items('r', (at(0, 10), '1.00'))
    world.items('k', (at(0, 11), '0.25'))
    world.batch()
    world.today.day = DAY + timedelta(days=2)
    world.move('r', 'q')
    world.move('k', 'q')


def assert_moved_costs(world):
    world.exact()
    assert not DailyActivity.objects.filter(project_id='p', cost__gt=0).exists()
    assert not WeeklyActivity.objects.filter(project_id='p', cost__gt=0).exists()
    assert Project.objects.get(id='p').total_cost in (None, Decimal(0))
    assert Project.objects.get(id='q').total_cost == Decimal('1.25')


def test_a_whole_tree_moved_to_another_project_leaves_nothing_in_the_old_one(world):
    move_whole_tree(world)
    world.batch()
    assert_moved_costs(world)


def test_the_former_project_is_named_in_the_published_projects(world):
    move_whole_tree(world)
    world.batch()
    assert 'p' in world.last_notified_project_ids()
    assert 'p' in world.notified[-1][1]


def test_the_former_project_survives_a_restart_of_the_consumer(world):
    move_whole_tree(world)
    world.restart()
    world.batch()
    assert_moved_costs(world)
