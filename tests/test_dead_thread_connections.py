"""An ended thread's test database connection is closed after the test, never by the garbage collector."""

import gc
import threading
import weakref

import pytest
from django.db import connection

from twicc.core.models import Project

from tests import dead_thread_connections

pytestmark = pytest.mark.django_db(transaction=True)


class _Probe:
    """A SQLite function: its connection keeps a reference to it until that connection closes."""

    def __call__(self):
        return 1


def _start_thread(work=None, hold=None):
    """Run ``work`` on a new thread's own connection; return the thread and a weak reference to its probe.

    The thread waits on ``hold`` (an event), when given, before it ends.
    """
    opened = threading.Event()
    probes = []

    def run():
        connection.ensure_connection()
        probe = _Probe()
        connection.connection.create_function("probe", 0, probe)
        probes.append(weakref.ref(probe))
        del probe  # Only the connection keeps it.
        if work is not None:
            work()
        opened.set()
        if hold is not None:
            hold.wait()

    thread = threading.Thread(target=run)
    thread.start()
    assert opened.wait(10)
    return thread, probes[0]


def test_ended_thread_connection_is_closed_after_the_test_not_by_the_collector():
    thread, probe = _start_thread(work=lambda: Project.objects.create(id="written-by-thread"))
    thread.join()
    gc.collect()
    # Kept open: a collection inside a SQLite function cannot close it (and deadlock).
    assert probe() is not None

    assert dead_thread_connections.close_dead_thread_connections() >= 1
    assert probe() is None
    # The shared in-memory database keeps the thread's data.
    assert Project.objects.filter(id="written-by-thread").exists()


def test_live_thread_and_main_thread_connections_stay_open():
    connection.ensure_connection()
    main_raw = connection.connection
    hold = threading.Event()
    thread, probe = _start_thread(hold=hold)
    try:
        dead_thread_connections.close_dead_thread_connections()
        assert probe() is not None
        assert connection.connection is main_raw
        assert main_raw.execute("SELECT 1").fetchone() == (1,)
    finally:
        hold.set()
        thread.join()

    dead_thread_connections.close_dead_thread_connections()
    assert probe() is None
    assert main_raw.execute("SELECT 1").fetchone() == (1,)
