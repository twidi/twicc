"""The runtime SQLite backend records queries only when asked, even in debug mode."""

import pytest
from django.conf import settings
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext, override_settings

from twicc.db.backends.runtime.base import DatabaseWrapper


def test_the_runtime_settings_use_the_runtime_backend():
    assert settings.DATABASES["default"]["ENGINE"] == "twicc.db.backends.runtime"
    assert isinstance(connections["default"], DatabaseWrapper)


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_debug_mode_does_not_record_every_query():
    connection.queries_log.clear()
    with connection.cursor() as cursor:
        cursor.execute("SELECT %s", [1])
    assert len(connection.queries_log) == 0


@pytest.mark.django_db
@override_settings(DEBUG=True)
def test_an_explicit_capture_still_records_the_queries():
    with CaptureQueriesContext(connection) as captured, connection.cursor() as cursor:
        cursor.execute("SELECT %s", [1])
    assert [query["sql"] for query in captured.captured_queries] == ["SELECT 1"]
