"""SQLite database files that never wait for the disk.

A database file made for one test is read by nothing after that test: its
durability after a power cut has no value. SQLite still flushes it at every
commit of a connection left at ``synchronous=FULL``, the default (production
sets ``NORMAL`` in its ``init_command``, which the test settings do not have).
Each flush is a few milliseconds of pure waiting, and a test that runs the
compute pipeline on a WAL copy of the test database commits dozens of times.

``synchronous=OFF`` only removes the flush: journal mode, locking, transactions
and what each connection reads stay the same.
"""

import sqlite3
from contextlib import closing, contextmanager

from django.db.backends.signals import connection_created


def unsynced_connect(path, **kwargs) -> sqlite3.Connection:
    """``sqlite3.connect`` whose commits, and whose checkpoint at close, do not flush."""
    database = sqlite3.connect(path, **kwargs)
    database.execute("PRAGMA synchronous=OFF")
    return database


def copy_as_wal_file(source: sqlite3.Connection, path) -> None:
    """Copy the database behind *source* into a new WAL-mode file at *path*."""
    with closing(unsynced_connect(path)) as destination:
        source.backup(destination)
        destination.execute("PRAGMA journal_mode=WAL")


_poll_readers: dict[str, sqlite3.Connection] = {}


def poll_reader(path) -> sqlite3.Connection:
    """The connection a test keeps open to poll the database file *path*.

    A new connection parses the whole schema at its first statement: about
    3 ms on the TwiCC schema, against 0.03 ms for the statement itself. A test
    that polls every 10 ms with a connection per poll spends a quarter of its
    wait on that. An idle connection in autocommit holds no lock and no
    snapshot: each statement reads the last committed state, as a new
    connection does. Use it for single read statements only, consumed at once.
    """
    key = str(path)
    database = _poll_readers.get(key)
    if database is None:
        # The polls run on the event loop thread; a callback of the code under test can run elsewhere.
        database = _poll_readers[key] = unsynced_connect(key, check_same_thread=False)
    return database


def close_poll_readers() -> None:
    """Close the kept connections: a fixture that makes a database file calls this at its teardown."""
    while _poll_readers:
        _poll_readers.popitem()[1].close()


# Blocks can nest (a fixture built on another one): the receiver stays until the outermost ends.
_active_blocks = 0


def _switch_off_flushes(sender, connection, **kwargs):
    if connection.vendor == "sqlite" and not connection.is_in_memory_db():
        # On the DB-API connection: a Django cursor would show this statement to the execute wrappers and
        # query captures of a test that counts its queries.
        connection.connection.execute("PRAGMA synchronous=OFF")


@contextmanager
def unsynced_django_connections():
    """Every Django connection opened on a database file inside the block skips its flushes.

    Process-wide while it lasts: the writer, compute and reader threads of a
    runtime each open their own connection, at their first query.
    """
    global _active_blocks
    if not _active_blocks:
        connection_created.connect(_switch_off_flushes)
    _active_blocks += 1
    try:
        yield
    finally:
        _active_blocks -= 1
        if not _active_blocks:
            connection_created.disconnect(_switch_off_flushes)
