"""Close the test database connections of ended threads, at a safe moment.

The test database is a shared-cache in-memory SQLite: every thread that runs a
query opens its own connection to it. Django never closes an in-memory
connection (``DatabaseWrapper.close`` skips it, or the database would vanish),
so the connection of an ended thread lives on in its ``DatabaseWrapper``. That
wrapper sits in reference cycles: only the cyclic garbage collector frees it,
at any later allocation, on any thread.

When that collection runs inside a SQLite function written in Python (Django's
``django_datetime_trunc`` behind ``TruncDate``, for example), the thread
already holds the shared cache's B-tree mutex for its own statement. Closing
the collected connection takes the same mutex, which is not recursive: the
thread deadlocks for good. pytest-timeout fails the test, but the awaiting test
code still waits for the stuck thread, and the run hangs. The real database is
a WAL file without shared cache: production cannot meet this.

:func:`install` keeps a reference to the raw connection of each in-memory
connection a thread other than the main thread opens, so the collector can
never close it. :func:`close_dead_thread_connections`, called after each test
on the main thread (outside any SQLite function), closes the raw connections
of the threads that have ended. Closing one connection of a shared cache keeps
the database, which the main thread's connection holds open. A connection of a
live thread, or of the main thread, is never closed. A closed connection that
the collector frees later does nothing: its finalizer has no database left to
close.
"""

import sqlite3
import threading
import weakref
from typing import NamedTuple

from django.db.backends.signals import connection_created

_DISPATCH_UID = "tests.dead_thread_connections"


class _ThreadConnection(NamedTuple):
    thread: weakref.ref  # to the threading.Thread that opened the connection
    raw: sqlite3.Connection


_lock = threading.Lock()
_open: list[_ThreadConnection] = []


def _remember(sender, connection, **kwargs) -> None:
    """``connection_created`` receiver: runs on the thread that opened the connection."""
    if connection.vendor != "sqlite" or not connection.is_in_memory_db():
        return
    thread = threading.current_thread()
    if thread is threading.main_thread():
        return
    with _lock:
        _open.append(_ThreadConnection(weakref.ref(thread), connection.connection))


def install() -> None:
    """Track the in-memory connections of non-main threads, for the whole test run."""
    connection_created.connect(_remember, dispatch_uid=_DISPATCH_UID)


def close_dead_thread_connections() -> int:
    """Close the raw connections of ended threads; return how many were closed."""
    with _lock:
        dead = []
        alive = []
        for entry in _open:
            thread = entry.thread()
            (alive if thread is not None and thread.is_alive() else dead).append(entry)
        _open[:] = alive
    # Outside the lock: a close can wait for a statement of another thread.
    for entry in dead:
        entry.raw.close()
    return len(dead)
