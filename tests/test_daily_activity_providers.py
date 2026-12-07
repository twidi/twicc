"""The ``providers`` split of ``/api/daily-activity/``: sessions per provider, whatever the provider filter."""

from datetime import timedelta
from decimal import Decimal

import orjson
import pytest
from asgiref.sync import async_to_sync
from django.test import RequestFactory
from django.utils import timezone

from twicc import views
from twicc.core.models import DailyActivity, Project

pytestmark = pytest.mark.django_db


def get(path, project_id=None):
    response = async_to_sync(views.daily_activity)(RequestFactory().get(path), project_id)
    assert response.status_code == 200
    return orjson.loads(response.content)


@pytest.fixture
def activity():
    today = timezone.now().date()
    old = today - timedelta(days=400)
    project = Project.objects.create(id="p", directory="/tmp/p")
    other = Project.objects.create(id="q", directory="/tmp/q")
    rows = [
        # Global rows (project=None).
        (None, "claude_code", today, 3),
        (None, "codex", today, 2),
        (None, "claude_code", today - timedelta(days=1), 4),
        (None, "codex", old, 5),
        (None, "codex", today - timedelta(days=2), 0),
        # Per-project rows.
        (project, "claude_code", today, 1),
        (other, "codex", today, 7),
    ]
    for owner, provider, day, sessions in rows:
        DailyActivity.objects.create(
            project=owner,
            provider=provider,
            date=day,
            session_count=sessions,
            user_message_count=sessions * 10,
            cost=Decimal("1.5"),
        )
    return today


def test_global_split_lists_daily_sessions_and_all_time_totals(activity):
    today = activity
    data = get("/api/daily-activity/")
    assert data["providers"] == {
        "claude_code": {
            "daily": [
                {"date": (today - timedelta(days=1)).isoformat(), "session_count": 4},
                {"date": today.isoformat(), "session_count": 3},
            ],
            "session_count": 7,
        },
        # The 400-day-old row counts in the total only; the zero-session day is left out.
        "codex": {"daily": [{"date": today.isoformat(), "session_count": 2}], "session_count": 7},
    }


def test_split_ignores_the_provider_filter(activity):
    filtered = get("/api/daily-activity/?provider=codex")
    assert filtered["totals"]["session_count"] == 7
    assert set(filtered["providers"]) == {"claude_code", "codex"}
    assert filtered["providers"]["claude_code"]["session_count"] == 7


def test_split_follows_the_project_scope(activity):
    today = activity
    assert get("/api/projects/p/daily-activity/", "p")["providers"] == {
        "claude_code": {"daily": [{"date": today.isoformat(), "session_count": 1}], "session_count": 1},
    }
    workspace = get("/api/daily-activity/?project_ids=p,q")["providers"]
    assert {provider: split["session_count"] for provider, split in workspace.items()} == {"claude_code": 1, "codex": 7}


def test_provider_filter_takes_one_or_several_providers(activity):
    assert get("/api/daily-activity/?provider=codex")["totals"]["session_count"] == 7
    assert get("/api/daily-activity/?provider=claude_code,codex")["totals"]["session_count"] == 14
    assert get("/api/daily-activity/")["totals"]["session_count"] == 14


def test_provider_filter_rejects_an_unknown_provider(activity):
    response = async_to_sync(views.daily_activity)(
        RequestFactory().get("/api/daily-activity/?provider=codex,nope"), None
    )
    assert response.status_code == 400
