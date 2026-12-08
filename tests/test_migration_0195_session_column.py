"""Migration 0195: a dropped ``Session`` column takes the runtime state of its flagged rows."""

from datetime import UTC, datetime

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

MIGRATE_FROM = ("core", "0194_projectless")
MIGRATE_TO = ("core", "0195_remove_session_hybrid")
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
AUTO_RESUME = {"at": "2026-11-30T13:00:00Z", "reason": "rate_limit"}


def _apps(target):
    executor = MigrationExecutor(connection)
    executor.migrate([target])
    return executor.loader.project_state([target]).apps


def _seed(apps, session_id, *, flagged):
    project, _ = apps.get_model("core", "Project").objects.get_or_create(id="migration-project")
    apps.get_model("core", "Session").objects.create(
        id=session_id, project=project, provider="claude_code",
        file_path=f"{session_id}.jsonl", hybrid=flagged, auto_resume=AUTO_RESUME,
    )
    run = apps.get_model("core", "ProcessRun").objects.create(
        provider="claude_code", session_id=session_id, started_at=NOW,
        state="user_turn", last_state_change_at=NOW,
    )
    # One cron hangs on the run (it would also go through the cascade), one has no run.
    for suffix, cron_run in (("run", run), ("detached", None)):
        apps.get_model("core", "SessionCron").objects.create(
            provider="claude_code", cron_id=f"cron-{session_id}-{suffix}", session_id=session_id,
            process_run=cron_run, cron_expr="*/5 * * * *", recurring=True, prompt="tick",
            created_at=NOW, next_fire=NOW,
        )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("historical_migration_database", [MIGRATE_FROM], indirect=True)
def test_flagged_rows_lose_their_crons_runs_and_auto_resume(historical_migration_database):
    apps = _apps(MIGRATE_FROM)
    _seed(apps, "flagged", flagged=True)
    _seed(apps, "normal", flagged=False)

    apps = _apps(MIGRATE_TO)
    Session = apps.get_model("core", "Session")
    ProcessRun = apps.get_model("core", "ProcessRun")
    SessionCron = apps.get_model("core", "SessionCron")

    assert Session.objects.get(pk="flagged").auto_resume is None
    assert not ProcessRun.objects.filter(session_id="flagged").exists()
    assert not SessionCron.objects.filter(session_id="flagged").exists()

    assert Session.objects.get(pk="normal").auto_resume == AUTO_RESUME
    assert ProcessRun.objects.filter(session_id="normal").count() == 1
    assert SessionCron.objects.filter(session_id="normal").count() == 2
