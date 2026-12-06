"""The project directory / git-root caches stay correct when sync calls run on
several threads.

A reload (``load_project_directories`` / ``load_project_git_roots``) builds a
new dict from the rows and rebinds the module global: a reader on another
thread sees the old map or the new one, never an empty one. A post-commit
single-key update (``_set_cached_directory`` / ``_set_cached_git_root``) that
lands during a reload waits on ``_cache_lock`` and is applied to the new map,
so the rebind never drops it.

The reader threads here never touch the database: the readers are dict
lookups, and the patched row helpers return rows read beforehand on the main
thread.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import NamedTuple

import pytest

from tests.observed_lock import ObservedLock
from twicc import projects
from twicc.core.models import Project

KNOWN_PROJECTS = {
    "-p-one": "/p/one",
    "-p-two": "/p/two",
    "-p-three": "/p/three",
}
RELOADS = 200
EVENT_TIMEOUT = 5.0


class CacheSpec(NamedTuple):
    """One of the two project caches, with its loader, reader and setter."""
    rows_helper: str
    load: Callable[[], None]
    get: Callable[[str], str | None]
    set_cached: Callable[[str, str | None], None]


def _directory_spec() -> CacheSpec:
    return CacheSpec(
        rows_helper="_project_directory_rows",
        load=projects.load_project_directories,
        get=projects.get_project_directory,
        set_cached=projects._set_cached_directory,
    )


def _git_root_spec() -> CacheSpec:
    return CacheSpec(
        rows_helper="_project_git_root_rows",
        load=projects.load_project_git_roots,
        get=projects.get_project_git_root,
        set_cached=projects._set_cached_git_root,
    )


# Built lazily inside each test: the attributes are looked up on the module at
# test time, so a missing helper fails the test, not the collection.
CACHE_SPECS = pytest.mark.parametrize("make_spec", [_directory_spec, _git_root_spec], ids=["directories", "git_roots"])


class _Worker(threading.Thread):
    """A thread that records the exception its target raised, for the main thread."""

    def __init__(self, target: Callable[[], None]) -> None:
        super().__init__(daemon=True)
        self._work = target
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            self._work()
        except BaseException as error:  # noqa: BLE001 - re-raised by the main thread
            self.error = error

    def check(self) -> None:
        assert not self.is_alive(), "worker thread still running"
        if self.error is not None:
            raise self.error


@pytest.fixture
def known_projects(db):
    Project.objects.bulk_create(
        Project(id=project_id, directory=path, git_root=path) for project_id, path in KNOWN_PROJECTS.items()
    )


@CACHE_SPECS
def test_reader_never_sees_an_empty_map_during_reload(known_projects, monkeypatch, make_spec):
    spec = make_spec()
    spec.load()
    rows = getattr(projects, spec.rows_helper)()
    assert dict(rows) == KNOWN_PROJECTS

    reload_in_rows_read = threading.Event()
    pass_done = threading.Event()
    stop = threading.Event()
    misses = 0
    reads = 0

    def rows_during_a_reader_pass():
        # The reader reads every known project while the reload sits between
        # its start and its end, which is where a ``clear()`` + ``update()``
        # leaves the map empty.
        pass_done.clear()
        reload_in_rows_read.set()
        assert pass_done.wait(EVENT_TIMEOUT), "the reader never read during the reload"
        return rows

    monkeypatch.setattr(projects, spec.rows_helper, rows_during_a_reader_pass)

    def read_loop():
        nonlocal misses, reads
        while True:
            reload_in_rows_read.wait()
            if stop.is_set():
                return
            reload_in_rows_read.clear()
            for project_id in KNOWN_PROJECTS:
                if spec.get(project_id) is None:
                    misses += 1
                reads += 1
            pass_done.set()

    reader = _Worker(read_loop)
    reader.start()
    try:
        for _ in range(RELOADS):
            spec.load()
    finally:
        stop.set()
        reload_in_rows_read.set()
        reader.join(EVENT_TIMEOUT)
    reader.check()

    assert reads > RELOADS, "the reader must run during the reloads for the test to mean anything"
    assert misses == 0, f"reader saw a known project as missing {misses} times out of {reads} reads"


@CACHE_SPECS
def test_on_commit_update_during_reload_is_kept(known_projects, monkeypatch, make_spec):
    spec = make_spec()
    rows = getattr(projects, spec.rows_helper)()
    in_read = threading.Event()
    release = threading.Event()

    def blocking_rows():
        # The reload is now inside its rows read: after the fix it holds
        # ``_cache_lock`` until its rebind, so the update below must wait.
        in_read.set()
        assert release.wait(EVENT_TIMEOUT), "release never set"
        return rows

    monkeypatch.setattr(projects, spec.rows_helper, blocking_rows)
    # Set once the update can go no further: it completed, or it found the lock held.
    update_settled = threading.Event()
    monkeypatch.setattr(projects, "_cache_lock", ObservedLock(update_settled))

    reload_thread = _Worker(spec.load)
    reload_thread.start()
    assert in_read.wait(EVENT_TIMEOUT), "reload never reached its rows read"

    def update():
        try:
            spec.set_cached("new", "/new")
        finally:
            update_settled.set()

    update_thread = _Worker(update)
    update_thread.start()
    # Leave the update all the time it needs to run. Without the lock it
    # completes here, on the old map, and the rebind below drops it. With the
    # lock it blocks until the reload has rebound the global.
    assert update_settled.wait(EVENT_TIMEOUT), "the update neither completed nor waited for the lock"

    release.set()
    reload_thread.join(EVENT_TIMEOUT)
    reload_thread.check()
    update_thread.join(EVENT_TIMEOUT)
    update_thread.check()

    assert spec.get("new") == "/new"
    for project_id, path in KNOWN_PROJECTS.items():
        assert spec.get(project_id) == path
