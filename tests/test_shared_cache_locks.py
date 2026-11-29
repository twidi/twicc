"""The test database waits on a shared-cache table lock (``tests/shared_cache_locks.py``)."""

import sqlite3
import threading

import pytest
from django.db import connection

from tests import shared_cache_locks


@pytest.fixture
def held_table_lock(db):
    """Another connection of the shared cache holds a write on ``core_project``; released on demand."""
    from twicc.core.models import Project

    Project.objects.create(id="locked")
    other = sqlite3.connect(connection.settings_dict["NAME"], uri=True, isolation_level=None, check_same_thread=False)
    released = threading.Event()

    def release():
        if not released.is_set():
            released.set()
            other.execute("ROLLBACK")

    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute("UPDATE core_project SET mtime = mtime + 1 WHERE id = 'locked'")
        yield release
    finally:
        release()
        other.close()


@pytest.mark.django_db(transaction=True)
def test_a_read_waits_for_the_lock_and_stays_one_query(held_table_lock):
    executed = []

    def count(execute, sql, params, many, context):
        executed.append(sql)
        return execute(sql, params, many, context)

    timer = threading.Timer(0.2, held_table_lock)
    timer.start()
    try:
        with connection.execute_wrapper(count), connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM core_project WHERE id = 'locked'")
            assert cursor.fetchone() == (1,)
    finally:
        timer.cancel()
    assert len(executed) == 1


@pytest.mark.django_db(transaction=True)
def test_a_lock_held_too_long_still_fails(held_table_lock, monkeypatch):
    from django.db import OperationalError

    monkeypatch.setattr(shared_cache_locks, "WAIT_SECONDS", 0.05)
    with pytest.raises(OperationalError, match="database table is locked"), connection.cursor() as cursor:
        cursor.execute("SELECT COUNT(*) FROM core_project")
