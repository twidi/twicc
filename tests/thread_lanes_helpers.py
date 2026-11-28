"""The ``lane_db`` fixture: thread lanes on, over a WAL database file.

Lanes are off in tests (``THREAD_LANES_ENABLED = False`` in ``settings_test``):
the test database is a shared-cache in-memory SQLite, where two threads get
"database table is locked". This fixture turns lanes on for one test and gives
each lane thread its own connection to a WAL copy of the test database.

Only lane threads open the file. The main thread, asgiref's shared thread and
the shared settings dict stay on the in-memory database. So:

- data a lane must read is created before the fixture takes its copy, or
  written through a lane (``await run_in_thread_lane(open_thread_lane("setup"),
  ...)``, then close that lane);
- threads that are not lanes (``asyncio.to_thread`` workers such as
  ``handle_mcp``'s authentication, Django request threads, orphan executors)
  read the in-memory database: data they read must exist before the copy, and
  they never see data written through a lane.

Every test cancels and awaits its own tasks, and closes its own lanes. At
teardown the fixture resets the module lanes, fails the test if any other lane
is still open (after closing it), waits for the closes, and checks that no
orphan is left.
"""

import gc
import sqlite3
from contextlib import closing

import pytest
from django.db import connection, connections

from twicc import thread_lanes

# Seconds the teardown waits for the closed lanes' threads.
CLOSE_WAIT = 10


@pytest.fixture
def lane_db(transactional_db, tmp_path, settings, monkeypatch):
    """Turn thread lanes on; lane threads use a WAL copy of the test database. Yields its path."""
    path = tmp_path / "lanes.sqlite3"
    connection.ensure_connection()
    with closing(sqlite3.connect(path)) as destination:
        connection.connection.backup(destination)
        destination.execute("PRAGMA journal_mode=WAL")

    def use_the_file() -> None:
        # Runs on each new lane thread, before its first call: that thread's
        # connection (Django keeps one per thread) opens the file.
        database = connections["default"]
        database.settings_dict = {**database.settings_dict, "NAME": str(path)}

    monkeypatch.setattr(thread_lanes, "_lane_thread_initializer", use_the_file)
    settings.THREAD_LANES_ENABLED = True
    monkeypatch.setattr(thread_lanes, "_in_memory_database", lambda: False)

    yield path

    left: list[str] = []
    try:
        # The module lanes (uploads, reindex, agent monitors) are closed by
        # their resets: they are not a test's leak.
        thread_lanes.run_test_resets()
    finally:
        # Any other open lane is a leak of the test. Closed anyway, so that a
        # failing test or reset does not leak lanes into later tests.
        left = [lane.name for lane in thread_lanes._open_lanes]
        for lane in list(thread_lanes._open_lanes):
            thread_lanes.close_thread_lane(lane)
    assert thread_lanes.wait_closed_lanes(CLOSE_WAIT), "a closed lane's thread did not end"
    assert left == [], f"lanes left open by the test: {left}"
    gc.collect()
    assert thread_lanes.thread_lane_report() == {"lanes": [], "orphans": []}
