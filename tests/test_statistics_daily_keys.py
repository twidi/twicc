"""A statistics batch recalculates only the days a change can affect, when its source knows them."""
import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from django.db import transaction

from twicc.core.enums import ItemKind
from twicc.providers.contribution_revisions import DailyKey
from twicc.providers.live_aggregates import ItemContribution, SessionContribution, changed_daily_keys

CREATED = datetime(2026, 9, 20, 10, tzinfo=UTC)
LATER = datetime(2026, 9, 29, 23, 30, tzinfo=UTC)


def session(**changes):
    values = {'session_id': 's', 'project_id': 'p', 'provider': 'claude_code', 'parent_session_id': None,
              'type': 'session', 'hidden': False, 'created_at': CREATED, 'user_message_count': 1}
    values.update(changes)
    return SessionContribution(**values)


def item(kind=None, cost=None, timestamp=LATER):
    return ItemContribution('s', 'p', 'claude_code', timestamp, kind, cost)


def keys(*days):
    return {key for day in days for key in (DailyKey('p', 'claude_code', day), DailyKey(None, 'claude_code', day))}


def test_a_costed_item_changes_its_own_day_only():
    assert changed_daily_keys([], [item(cost=Decimal(1))], [session()], [session()]) == keys(date(2026, 9, 29))


def test_a_user_message_also_changes_its_session_creation_day():
    # The message count, applied from these items, may make the session count on its creation day.
    assert changed_daily_keys([], [item(kind=ItemKind.USER_MESSAGE)], [session(user_message_count=0)],
                              [session(user_message_count=0)]) == keys(date(2026, 9, 29), date(2026, 9, 20))
    assert changed_daily_keys([], [item(kind=ItemKind.USER_MESSAGE, timestamp=None)], [session()],
                              [session()]) == keys(date(2026, 9, 20))


def test_items_that_count_nowhere_change_no_day():
    assert changed_daily_keys([], [item(kind=ItemKind.ASSISTANT_MESSAGE)], [session()], [session()]) == set()


@pytest.mark.parametrize('change', [
    {'hidden': True}, {'type': 'subagent'}, {'parent_session_id': 'other'}, {'created_at': LATER},
    {'project_id': 'q'},
])
def test_any_other_session_change_recalculates_every_day(change):
    assert changed_daily_keys([], [], [session()], [session(**change)]) is None


def test_a_new_or_gone_session_recalculates_every_day():
    assert changed_daily_keys([], [], [], [session()]) is None
    assert changed_daily_keys([], [], [session()], []) is None


def test_a_user_message_of_an_unknown_session_recalculates_every_day():
    assert changed_daily_keys([], [item(kind=ItemKind.USER_MESSAGE)], [], []) is None


@pytest.mark.django_db(transaction=True)
def test_the_queue_merges_the_days_of_a_root_and_any_entry_without_days_wins():
    from twicc.providers.statistics_queue import append_roots, capture_queue

    with transaction.atomic():
        append_roots(['a', 'b'], daily_keys=keys(date(2026, 9, 29)))
        append_roots(['a'], daily_keys=keys(date(2026, 9, 20)))
        append_roots(['b'])
    hinted = dict(capture_queue().root_daily_keys)
    assert set(hinted) == {'a'}
    assert set(hinted['a']) == keys(date(2026, 9, 29), date(2026, 9, 20))


@pytest.mark.django_db(transaction=True)
def test_a_hinted_batch_recalculates_only_its_days(monkeypatch):
    from twicc.core.models import DailyActivity, Project, Session, SessionItem
    from twicc.providers import db_writer, statistics_prepare
    from twicc.providers.statistics_queue import append_roots, capture_queue
    from twicc.providers.statistics_runtime import StatisticsConsumer

    project = Project.objects.create(id='p')
    root = Session.objects.create(id='s', project=project, provider='claude_code', file_path='s',
        storage_incarnation='s', created_at=CREATED, last_updated_at=LATER, user_message_count=2)
    for line, moment in enumerate((CREATED, LATER), 1):
        SessionItem.objects.create(session=root, line_num=line, kind='user_message', cost=Decimal(1), timestamp=moment)
    # A stale row the hint does not cover must stay as it is: only the hinted days are read.
    DailyActivity.objects.create(project=project, provider='claude_code', date=date(2026, 9, 20),
                                 user_message_count=7, session_count=7, cost=Decimal(7))
    with transaction.atomic():
        append_roots([root.id], daily_keys=keys(date(2026, 9, 29)))
    batch = capture_queue()

    async def admitted(function, *args):
        return await asyncio.to_thread(function, *args)

    monkeypatch.setattr(db_writer, 'publish_statistics_sync', admitted)
    monkeypatch.setattr(statistics_prepare, 'prepare_affected_days',
                        lambda roots: pytest.fail('a hinted root never scans every day'))

    async def scenario():
        consumer = StatisticsConsumer()
        try:
            await consumer.run_batch(batch)
        finally:
            await consumer.close()

    asyncio.run(scenario())
    assert DailyActivity.objects.get(project=project, date=date(2026, 9, 29)).cost == Decimal(1)
    assert DailyActivity.objects.get(project=project, date=date(2026, 9, 20)).cost == Decimal(7)


@pytest.mark.django_db(transaction=True)
def test_contribution_changes_queue_the_days_they_affect():
    from twicc.core.models import Project, Session, SessionItem, StatisticsQueueEntry
    from twicc.providers.live_aggregates import apply_contribution_changes, item_contributions, session_contribution

    project = Project.objects.create(id='p')
    root = Session.objects.create(id='s', project=project, provider='claude_code', file_path='s',
        created_at=CREATED, user_message_count=1)
    contribution = session_contribution(root)
    with transaction.atomic():
        SessionItem.objects.create(session=root, line_num=1, cost=Decimal(1), timestamp=LATER)
        apply_contribution_changes([], item_contributions(root.items.all()),
                                   before_sessions=[contribution], after_sessions=[contribution])
    assert StatisticsQueueEntry.objects.get().daily_keys == [
        [None, 'claude_code', '2026-09-29'], ['p', 'claude_code', '2026-09-29']]
