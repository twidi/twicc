"""Make the test database wait on a table lock, as the real one waits on a busy database.

The test database is a shared-cache in-memory SQLite: every connection (one per
thread) shares one cache and locks its tables. A statement that meets a table
another connection holds fails at once with "database table is locked"
(SQLITE_LOCKED), and SQLite's busy timeout does not apply to that error. The
real database is a WAL file: a reader never blocks, and a writer waits up to
``busy_timeout`` (30 s, ``twicc.settings``). So, under load only, a test whose
read meets a background write (the DB writer, a worker) failed where production
cannot.

:func:`install` makes Django's SQLite cursor retry such a statement until the
lock is gone, for :data:`WAIT_SECONDS` at most, then lets the error through (a
real deadlock still fails the test). The retry sits under every Django execute
wrapper: one statement stays one query for the wrappers that count or check
queries, however many times SQLite was asked. Only the shared-cache error is
retried, and never an ``executemany``: SQLite runs each of its rows as one
statement, so a retry could apply the first rows twice. A single statement that
fails on a table lock changed nothing, so running it again is safe, inside a
transaction too.
"""

import sqlite3
import time

from django.db.backends.sqlite3.base import SQLiteCursorWrapper

WAIT_SECONDS = 10.0
_TABLE_LOCKED = "database table is locked"


def install() -> None:
    """Patch ``SQLiteCursorWrapper.execute`` once, for the whole test run."""
    if getattr(SQLiteCursorWrapper.execute, "waits_for_table_locks", False):
        return
    execute = SQLiteCursorWrapper.execute

    def waiting_execute(self, query, params=None):
        deadline = time.monotonic() + WAIT_SECONDS
        delay = 0.002
        while True:
            try:
                return execute(self, query, params)
            except sqlite3.OperationalError as error:
                if _TABLE_LOCKED not in str(error) or time.monotonic() >= deadline:
                    raise
            time.sleep(delay)
            delay = min(delay * 2, 0.05)

    waiting_execute.waits_for_table_locks = True
    SQLiteCursorWrapper.execute = waiting_execute
