"""Period costs of the usage message (``twicc.usage.compute_period_costs``).

The oracle is the raw sum over ``SessionItem``: every cost item of the provider with
``timestamp >= start``. The daily rows are written by the real statistics path
(``prepare_daily`` on a reader thread, then the consumer's row write).
"""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from django.db import connection
from django.db.models import Sum
from django.test.utils import CaptureQueriesContext

from twicc import usage
from twicc.core.enums import Provider
from twicc.core.models import DailyActivity, Project, Session, SessionItem, UsageSnapshot

from tests.row_snapshots import built_once
from tests.statistics_threads import on_reader

pytestmark = pytest.mark.django_db(transaction=True)

CLAUDE, CODEX = Provider.CLAUDE_CODE, Provider.CODEX
_line_nums: dict[str, int] = {}


def _session(sid, provider, project="p"):
    owner, _ = Project.objects.get_or_create(id=project)
    return Session.objects.create(id=sid, project=owner, provider=provider.value, file_path=f"/test/{sid}")


def _item(session, timestamp, cost):
    line_num = _line_nums[session.id] = _line_nums.get(session.id, 0) + 1
    SessionItem.objects.create(session=session, line_num=line_num, content="{}", kind="assistant_message",
                               timestamp=timestamp, cost=cost)


def _oracle(provider, start):
    """The raw sum the usage message used before the daily rows."""
    return SessionItem.objects.filter(
        session__provider=provider.value, timestamp__gte=start, cost__isnull=False,
    ).aggregate(total=Sum("cost"))["total"] or Decimal(0)


def _publish_days(first, last, providers=(CLAUDE, CODEX), projects=(None, "p", "q")):
    """Publish the daily rows of ``[first, last]`` as the statistics consumer does: prepare, then write."""
    from twicc.providers.contribution_revisions import DailyKey
    from twicc.providers.statistics_prepare import prepare_daily
    from twicc.providers.statistics_publication import _activity

    keys = []
    day = first
    while day <= last:
        keys.extend(DailyKey(project, provider.value, day) for provider in providers for project in projects)
        day += timedelta(days=1)

    for key, values in on_reader(lambda: [(day_key, prepare_daily(day_key)) for day_key in keys]):
        _activity(DailyActivity, key, values)


def _item_sql(queries):
    return [query["sql"] for query in queries if "core_sessionitem" in query["sql"]]


@pytest.fixture
def seeded():
    """Costs around a 7-day window starting at 2026-11-03 13:30 UTC, for both providers."""
    return built_once("usage_period_costs.seeded", _seed)


def _seed():
    _line_nums.clear()
    claude, claude_q, codex = _session("c1", CLAUDE), _session("c2", CLAUDE, "q"), _session("x1", CODEX)
    start = datetime(2026, 11, 3, 13, 30, tzinfo=UTC)
    rows = [
        (claude, start - timedelta(microseconds=1), "100.000001"),  # Just before the window.
        (claude, start, "0.100001"),  # Exactly at the start.
        (claude, start + timedelta(hours=1), "0.2"),
        (claude_q, datetime(2026, 11, 3, 23, 59, 59, 999999, tzinfo=UTC), "0.333333"),
        (claude, datetime(2026, 11, 4, tzinfo=UTC), "1.000007"),  # Next midnight: a full day.
        (claude, datetime(2026, 11, 5, 12, tzinfo=UTC), "2.5"),
        (claude_q, datetime(2026, 11, 7, 1, tzinfo=UTC), "0.000001"),
        (claude, datetime(2026, 11, 10, 9, tzinfo=UTC), "3.141593"),
        (codex, start - timedelta(hours=2), "50"),
        (codex, start, "7.000003"),
        (codex, datetime(2026, 11, 4, 0, 0, 1, tzinfo=UTC), "0.7"),
        (codex, datetime(2026, 11, 9, 23, tzinfo=UTC), "0.1"),
    ]
    for session, timestamp, cost in rows:
        _item(session, timestamp, Decimal(cost))
    _item(claude, start + timedelta(hours=2), None)  # No cost: never summed.
    _publish_days(datetime(2026, 11, 1).date(), datetime(2026, 11, 12).date())
    return start


@pytest.mark.parametrize("provider", [CLAUDE, CODEX])
@pytest.mark.parametrize("start", [
    datetime(2026, 11, 3, 13, 30, tzinfo=UTC),  # Partial first day.
    datetime(2026, 11, 4, tzinfo=UTC),  # Exactly 00:00 UTC.
    datetime(2026, 11, 3, 23, 59, 59, 999999, tzinfo=UTC),  # Last instant of a day.
    datetime(2026, 11, 2, 22, tzinfo=UTC),  # A day before every cost.
    datetime(2026, 11, 10, 9, tzinfo=UTC),  # On the last item.
    datetime(2026, 11, 11, 6, tzinfo=UTC),  # After every cost: empty.
    datetime(2026, 11, 3, 22, 30, tzinfo=timezone(timedelta(hours=-5))),  # Not UTC: 2026-11-04 03:30 UTC.
])
def test_by_day_sum_equals_the_raw_sum(seeded, provider, start):
    expected = _oracle(provider, start)
    assert usage._sum_costs_since_by_day(provider, start) == expected
    assert usage._sum_costs_since(provider, start) == expected


def test_partial_first_day_reads_its_part_only(seeded):
    with CaptureQueriesContext(connection) as queries:
        assert usage._sum_costs_since_by_day(CLAUDE, seeded) == Decimal("7.274935")
    [sql] = _item_sql(queries)
    assert "'2026-11-03 13:30:00'" in sql and "'2026-11-04 00:00:00'" in sql


def test_start_at_midnight_reads_daily_rows_only(seeded):
    start = datetime(2026, 11, 4, tzinfo=UTC)
    with CaptureQueriesContext(connection) as queries:
        assert usage._sum_costs_since_by_day(CLAUDE, start) == Decimal("6.641601")
    assert _item_sql(queries) == []


def test_missing_daily_row_means_zero(seeded):
    # The days without cost lose their rows, as ``PeriodicActivity.recalculate`` deletes all-zero rows.
    assert DailyActivity.objects.filter(cost=0).delete()[0] > 0
    for provider in (CLAUDE, CODEX):
        assert usage._sum_costs_since_by_day(provider, seeded) == _oracle(provider, seeded)
    # Without any row, only the raw part of the first day counts.
    DailyActivity.objects.filter(provider=CODEX.value).delete()
    assert usage._sum_costs_since_by_day(CODEX, seeded) == Decimal("7.000003")


def test_one_value_per_date(seeded):
    row = DailyActivity.objects.get(project__isnull=True, provider=CLAUDE.value, date=datetime(2026, 11, 5).date())
    DailyActivity.objects.create(project=None, provider=row.provider, date=row.date, cost=row.cost)
    assert usage._sum_costs_since_by_day(CLAUDE, seeded) == _oracle(CLAUDE, seeded)


def test_provider_without_rows():
    _session("c1", CLAUDE)
    start = datetime(2026, 11, 3, 13, 30, tzinfo=UTC)
    assert usage._sum_costs_since_by_day(CODEX, start) == Decimal(0)
    assert usage._sum_costs_since(CODEX, start) == Decimal(0)


NOW = datetime(2026, 11, 10, 14, tzinfo=UTC)
MIDNIGHT = datetime(2026, 11, 10, tzinfo=UTC)


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


@pytest.fixture
def frozen_usage_now(monkeypatch):
    monkeypatch.setattr(usage, "datetime", _FrozenDatetime)


def _snapshot(provider, five_hour_resets_at=None, seven_day_resets_at=None):
    return UsageSnapshot(provider=provider.value, fetched_at=NOW,
                         five_hour_resets_at=five_hour_resets_at, five_hour_utilization=20.0,
                         seven_day_resets_at=seven_day_resets_at, seven_day_utilization=20.0)


@pytest.fixture
def seeded_around_now(frozen_usage_now):
    """Costs over the 8 days before ``NOW`` and the hour after, published, for both providers."""
    built_once("usage_period_costs.seeded_around_now", _seed_around_now)


def _seed_around_now():
    _line_nums.clear()
    sessions = {CLAUDE: _session("c1", CLAUDE), CODEX: _session("x1", CODEX, "q")}
    for factor, session in enumerate(sessions.values(), start=1):
        for hours in (-200, -170, -100, -30, -5, -2, -1, 0, 1, 13):
            _item(session, MIDNIGHT + timedelta(hours=hours), Decimal(factor) * Decimal("0.123457"))
        _item(session, MIDNIGHT - timedelta(microseconds=1), Decimal("0.5"))
        _item(session, NOW + timedelta(hours=1), Decimal("0.250003"))  # A future timestamp.
    _publish_days(MIDNIGHT.date() - timedelta(days=9), MIDNIGHT.date() + timedelta(days=1))


@pytest.mark.parametrize("provider", [CLAUDE, CODEX])
@pytest.mark.parametrize("seven_day_start", [
    MIDNIGHT - timedelta(hours=36),  # Started on a past day, partial.
    MIDNIGHT - timedelta(days=3),  # Started at 00:00 UTC.
    MIDNIGHT + timedelta(minutes=30),  # Started today.
    NOW + timedelta(minutes=30),  # Starts in the future: elapsed <= 0.
], ids=["partial", "midnight", "today", "future"])
@pytest.mark.parametrize("five_hour_start", [
    None,  # No 5-hour window.
    MIDNIGHT - timedelta(hours=2),  # Across midnight.
    NOW - timedelta(hours=1, minutes=10),  # Started today.
    NOW + timedelta(minutes=30),  # Starts in the future: elapsed <= 0.
], ids=["none", "midnight", "today", "future"])
def test_period_costs_equal_the_raw_sums(seeded_around_now, provider, seven_day_start, five_hour_start):
    snapshot = _snapshot(
        provider,
        five_hour_resets_at=None if five_hour_start is None else five_hour_start + timedelta(hours=5),
        seven_day_resets_at=seven_day_start + timedelta(days=7),
    )
    result = usage.compute_period_costs(snapshot)
    assert result["seven_day"]["spent"] == round(float(_oracle(provider, seven_day_start)), 4) > 0
    if seven_day_start > NOW:
        assert result["seven_day"]["estimated_period"] is None
    else:
        assert result["seven_day"]["estimated_period"] is not None
    if five_hour_start is None:
        assert result["five_hour"] == {"spent": 0.0, "estimated_period": None, "estimated_monthly": None,
                                       "capped": False, "cutoff_at": None}
    else:
        assert result["five_hour"]["spent"] == round(float(_oracle(provider, five_hour_start)), 4) > 0


def test_no_window_reads_nothing():
    snapshot = _snapshot(CLAUDE)
    with CaptureQueriesContext(connection) as queries:
        result = usage.compute_period_costs(snapshot)
    assert queries.captured_queries == []
    assert result["five_hour"]["spent"] == result["seven_day"]["spent"] == 0.0


@pytest.mark.parametrize("end", [None, datetime(2026, 11, 4, tzinfo=UTC)])
def test_raw_sum_plan_starts_from_the_timestamp_index(seeded, end):
    """No probe per session of the provider: the window's timestamps drive ``idx_item_cost_all``."""
    with CaptureQueriesContext(connection) as queries:
        usage._sum_costs_since(CLAUDE, seeded, end)
    [sql] = _item_sql(queries)
    with connection.cursor() as cursor:
        cursor.execute(f"EXPLAIN QUERY PLAN {sql}")
        plan = [row[3] for row in cursor.fetchall()]
    assert any("core_sessionitem" in step and "idx_item_cost_all" in step for step in plan), plan
    assert not any("idx_item_cost_session" in step or "core_session_provider" in step for step in plan), plan
