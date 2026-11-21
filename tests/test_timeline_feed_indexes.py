"""The feed indexes of ``TimelineEvent`` (timeline feed performance spec 2026-11-21, section 3.4)."""

import importlib
import inspect

import pytest
from django.db import connection, migrations

from twicc.core.models import TimelineEvent

pytestmark = pytest.mark.django_db


def _constraints():
    with connection.cursor() as cursor:
        return connection.introspection.get_constraints(cursor, "core_timelineevent")


def _model_index(name):
    (index,) = [index for index in TimelineEvent._meta.indexes if index.name == name]
    return index


def test_the_kind_project_index_leads_with_the_kind():
    # Never ``project`` first (spec section 1.2): a project-first index changes today's scope-driven plans.
    assert _constraints()["idx_timeline_kind_project"]["columns"] == ["kind", "project_id", "occurred_at"]
    assert _model_index("idx_timeline_kind_project").fields == ["kind", "project", "occurred_at"]


def test_the_external_index_leads_with_via_and_keeps_its_condition():
    assert _constraints()["idx_timeline_external"]["columns"] == ["via", "occurred_at", "id"]
    with connection.cursor() as cursor:
        cursor.execute("SELECT sql FROM sqlite_master WHERE name = 'idx_timeline_external'")
        (sql,) = cursor.fetchone()
    assert "\"actor\" = 'external'" in sql, sql
    assert '"via" IS NOT NULL' in sql, sql


def test_migration_0177_imports_no_application_code():
    module = importlib.import_module("twicc.core.migrations.0177_timeline_feed_indexes")
    source = inspect.getsource(module)
    import_lines = [line for line in source.splitlines() if line.startswith(("import ", "from "))]
    assert import_lines == ["from django.db import migrations, models"]
    assert [type(op) for op in module.Migration.operations] == [
        migrations.AddIndex, migrations.RemoveIndex, migrations.AddIndex,
    ]
