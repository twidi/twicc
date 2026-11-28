"""A recurring cron lives as long as the Claude CLI says, not a fixed 7 days.

Since CLI 2.1.330 a recurring ``CronCreate`` result carries ``maxAgeMs`` (30
days by default, 0 = never), the CLI keeps it with the job, and it ends the job
at the first fire at or after ``created_at + maxAgeMs``. A job created by an
older CLI has no ``maxAgeMs`` and keeps the 7-day limit. The CLI also delays
each recurring fire by up to half the cron period, capped at 30 minutes.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from twicc.core.models import SessionCron
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.helpers import AgentSettings

DAY_MS = 24 * 3600 * 1000
CREATED = datetime(2026, 11, 2, 10, 0, 30, tzinfo=UTC)


# --- recurring_expires_at ---------------------------------------------------

def test_reported_lifetime_sets_the_expiry():
    assert SessionCron.recurring_expires_at(CREATED, 30 * DAY_MS) == CREATED + timedelta(days=30)


def test_zero_lifetime_never_expires():
    assert SessionCron.recurring_expires_at(CREATED, 0) is None


@pytest.mark.parametrize("missing", [None, "30", True, -1])
def test_missing_lifetime_keeps_the_legacy_seven_days(missing):
    assert SessionCron.recurring_expires_at(CREATED, missing) == CREATED + timedelta(days=7)


# --- last_fire / expired_at -------------------------------------------------

def _row(cron_expr: str, expires_at: datetime | None) -> SessionCron:
    return SessionCron(
        provider="claude_code", cron_id="c", session_id="s", cron_expr=cron_expr,
        recurring=True, prompt="p", created_at=CREATED, next_fire=CREATED, expires_at=expires_at,
    )


def test_last_fire_is_the_first_occurrence_at_or_after_the_expiry():
    cron = _row("0 * * * *", CREATED + timedelta(days=30))
    assert cron.last_fire == datetime(2026, 12, 2, 11, 0, tzinfo=UTC)


def test_hourly_cron_expires_after_the_capped_jitter():
    """Half an hour is the jitter cap, reached by an hourly cron."""
    cron = _row("0 * * * *", CREATED + timedelta(days=30))
    assert cron.expired_at == cron.last_fire + timedelta(minutes=30) + SessionCron.JITTER_SAFETY_MARGIN


def test_short_cron_expires_after_half_its_period():
    cron = _row("*/10 * * * *", CREATED + timedelta(days=30))
    assert cron.expired_at == cron.last_fire + timedelta(minutes=5) + SessionCron.JITTER_SAFETY_MARGIN


def test_cron_without_lifetime_never_expires():
    cron = _row("0 * * * *", None)
    assert cron.last_fire is None
    assert cron.expired_at is None


# --- CronCreate PostToolUse hook ---------------------------------------------

def _agent(on_created: AsyncMock) -> ClaudeCodeAgent:
    return ClaudeCodeAgent(
        "session-id", "project-id", "/tmp",
        AgentSettings(selected_model="opus", permission_mode="bypassPermissions"),
        AsyncMock(return_value=None), on_created, AsyncMock(),
    )


def _create(tool_response: dict, *, cron: str = "*/5 * * * *") -> AsyncMock:
    on_created = AsyncMock()
    asyncio.run(_agent(on_created)._handle_cron_tool_event({
        "tool_name": "CronCreate",
        "tool_input": {"cron": cron, "prompt": "tick"},
        "tool_response": tool_response,
    }))
    on_created.assert_awaited_once()
    return on_created


def test_hook_stores_the_lifetime_the_cli_reports():
    args = _create({"id": "a1", "recurring": True, "maxAgeMs": 30 * DAY_MS}).await_args.args
    created_at, expires_at = args[5], args[7]
    assert expires_at - created_at == timedelta(days=30)


def test_hook_keeps_seven_days_for_an_older_cli():
    args = _create({"id": "a2", "recurring": True}).await_args.args
    assert args[7] - args[5] == timedelta(days=7)


def test_hook_stores_no_expiry_for_a_one_shot():
    args = _create({"id": "a3", "recurring": False}, cron="0 0 1 1 *").await_args.args
    assert args[7] is None


# --- active_q -----------------------------------------------------------------

def test_active_crons_follow_each_row_lifetime(transactional_db):
    from django.utils import timezone

    from twicc.core.enums import Provider

    now = timezone.now()

    def make(cron_id: str, age: timedelta, max_age_ms) -> None:
        created_at = now - age
        SessionCron.objects.create(
            provider=Provider.CLAUDE_CODE.value, cron_id=cron_id, session_id="s", cron_expr="*/5 * * * *",
            recurring=True, prompt="p", created_at=created_at, next_fire=created_at + timedelta(minutes=5),
            expires_at=SessionCron.recurring_expires_at(created_at, max_age_ms),
        )

    make("month-lifetime-week-old", timedelta(days=8), 30 * DAY_MS)
    make("month-lifetime-past", timedelta(days=31), 30 * DAY_MS)
    make("legacy-week-old", timedelta(days=8), None)
    make("never-ends", timedelta(days=400), 0)

    active = set(SessionCron.active_for_session("s", Provider.CLAUDE_CODE).values_list("cron_id", flat=True))
    assert active == {"month-lifetime-week-old", "never-ends"}
