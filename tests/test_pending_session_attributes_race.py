"""The pending creation attributes and the Session row never both look absent to a reader.

A session created from TwiCC keeps its creation attributes (``hidden``, the spawn
links, the addendum, ...) in an in-process buffer until the watcher creates its
row. The watcher creates the row inside a transaction. A reader on another
thread uses another SQLite connection: it does not see the row before the
commit. So the buffer entry must stay until the commit, and a reader that finds
no entry must look at the row again (the entry goes away just after the commit).

These tests run the writer and the readers on separate threads over a real WAL
database file, the configuration of a running TwiCC.
"""

import sqlite3
import threading
from contextlib import closing

import pytest
from django.db import connection, connections, transaction

from twicc import pending_session_attributes
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.core.services import session_timeline
from twicc.pending_session_attributes import (
    get_pending_session_attributes,
    read_session_visibility_flags,
    set_pending_session_attributes,
)
from twicc.providers.sessions_watcher import BaseSessionsWatcher, ParsedSessionFile

WAIT = 20
PROJECT = "-pending-race"
PARENT = "pending-race-parent"
NEW = "pending-race-new"


class _Compute:
    provider = Provider.CLAUDE_CODE
    compute_version = 1


class _Watcher(BaseSessionsWatcher):
    def get_compute(self):
        return _Compute()


def _create_new_session() -> Session:
    return _Watcher().create_session_sync(
        ParsedSessionFile(PROJECT, NEW, SessionType.SESSION, "new.jsonl"),
        Project.objects.get(id=PROJECT),
    )


def _set_new_pending() -> None:
    set_pending_session_attributes(
        NEW,
        hidden=True,
        mute_on_user_turn=True,
        spawned_by_id=PARENT,
        spawn_root_id=PARENT,
        annotations={"task": "worker"},
        system_prompt_addendum="the addendum",
        hybrid=True,
    )


@pytest.fixture
def wal_database(transactional_db, tmp_path):
    """A WAL database file with the schema, a project and the parent session."""
    Project.objects.create(id=PROJECT, directory=str(tmp_path))
    Session.objects.create(id=PARENT, project_id=PROJECT, provider=Provider.CLAUDE_CODE, file_path="/parent")
    path = tmp_path / "race.sqlite3"
    connection.ensure_connection()
    with closing(sqlite3.connect(path)) as destination:
        connection.connection.backup(destination)
        destination.execute("PRAGMA journal_mode=WAL")
    return path


class _Thread:
    """Run one function on a new thread whose default connection opens the WAL file."""

    def __init__(self, path, function):
        self.result = None
        self.error = None

        def run():
            database = connections["default"]
            database.settings_dict = {**database.settings_dict, "NAME": str(path)}
            try:
                self.result = function()
            except BaseException as error:  # reported by join()
                self.error = error
            finally:
                connections.close_all()

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def join(self):
        self.thread.join(WAIT)
        assert not self.thread.is_alive(), "thread did not finish"
        if self.error is not None:
            raise self.error
        return self.result


def _wait_for_the_watcher(paused, writer):
    """Wait until the watcher holds the row uncommitted; report its own error if it failed first."""
    if not paused.inside.wait(WAIT):
        writer.join()
        pytest.fail("the watcher never reached the row insert")


class _PausedCreation:
    """Hold the watcher inside its transaction, after the row insert, until released."""

    def __init__(self, monkeypatch):
        self.inside = threading.Event()
        self.release = threading.Event()
        original = session_timeline.record_session_created

        def paused(*args, **kwargs):
            self.inside.set()
            assert self.release.wait(WAIT), "creation never released"
            return original(*args, **kwargs)

        monkeypatch.setattr(session_timeline, "record_session_created", paused)


def _read_during_creation(path, monkeypatch, read):
    """``read()`` on its own thread while the watcher holds the new row uncommitted."""
    _set_new_pending()
    paused = _PausedCreation(monkeypatch)
    writer = _Thread(path, _create_new_session)
    try:
        _wait_for_the_watcher(paused, writer)
        value = _Thread(path, read).join()
    finally:
        paused.release.set()
    writer.join()
    return value


def _baseline_attributes():
    from twicc.agent.base_agent import read_baseline_attributes

    return read_baseline_attributes(NEW, None)


def _work_dirs_spawn_root():
    from twicc.agent.work_dirs import read_spawn_root_id

    return read_spawn_root_id(NEW, None)


def _hybrid_flag():
    from twicc.providers.claude_code.agent.manager import read_hybrid_flag

    return read_hybrid_flag(NEW)


def _addendum():
    from twicc.pending_session_attributes import read_system_prompt_addendum

    return read_system_prompt_addendum(NEW)


def _hybrid_agent_addendum():
    from types import SimpleNamespace

    from twicc.providers.claude_code.agent.hybrid.agent import HybridClaudeAgent

    return HybridClaudeAgent._read_system_prompt_addendum(SimpleNamespace(session_id=NEW))


def _hidden_ids():
    from twicc.pending_session_attributes import read_hidden_session_ids

    return read_hidden_session_ids([NEW, PARENT])


def _spawn_ancestors():
    from twicc.core.spawn_ancestors import get_spawn_ancestors

    return get_spawn_ancestors(NEW)


# (id, read, value during the uncommitted creation, value once the row is committed)
READERS = [
    ("visibility-flags", lambda: read_session_visibility_flags(NEW), (True, True, False), (True, True, True)),
    ("hidden-session-ids", _hidden_ids, {NEW}, {NEW}),
    ("spawn-ancestors", _spawn_ancestors, (PARENT,), (PARENT,)),
    ("work-dirs-spawn-root", _work_dirs_spawn_root, PARENT, PARENT),
    ("system-prompt-addendum", _addendum, "the addendum", "the addendum"),
    ("hybrid-agent-addendum", _hybrid_agent_addendum, "the addendum", "the addendum"),
    ("hybrid-flag", _hybrid_flag, True, True),
    ("context-baseline", _baseline_attributes, (True, {"task": "worker"}), (True, {"task": "worker"})),
]


@pytest.fixture(autouse=True)
def no_cached_spawn_chains():
    from twicc.core.spawn_ancestors import clear_spawn_ancestors_cache

    clear_spawn_ancestors_cache()
    yield
    clear_spawn_ancestors_cache()


@pytest.mark.parametrize(
    ("read", "expected"),
    [pytest.param(read, during, id=name) for name, read, during, _ in READERS],
)
def test_a_reader_during_the_row_creation_sees_the_creation_attributes(wal_database, monkeypatch, read, expected):
    assert _read_during_creation(wal_database, monkeypatch, read) == expected


def test_the_pending_entry_goes_away_once_the_row_is_committed(wal_database):
    _set_new_pending()
    _Thread(wal_database, _create_new_session).join()

    assert get_pending_session_attributes(NEW) is None
    assert _Thread(wal_database, lambda: read_session_visibility_flags(NEW)).join() == (True, True, True)


@pytest.mark.parametrize(
    ("read", "expected"),
    [pytest.param(read, committed, id=name) for name, read, _, committed in READERS],
)
def test_a_reader_that_misses_the_entry_after_the_commit_reads_the_row_again(wal_database, monkeypatch, read, expected):
    """The reader looks for the entry only after the watcher committed the row and dropped the entry.

    A row-first reader found no row before the commit; the context baseline
    reads the entry first. Either way the answer must come from the row.
    """
    reader_at_entry = threading.Event()
    writer_done = threading.Event()
    gated: list[int] = []

    class GatedBuffer(dict):
        def get(self, key, default=None):
            if threading.get_ident() in gated and key == NEW:
                reader_at_entry.set()
                assert writer_done.wait(WAIT), "the watcher never finished"
            return super().get(key, default)

    monkeypatch.setattr(pending_session_attributes, "_pending", GatedBuffer())
    _set_new_pending()
    paused = _PausedCreation(monkeypatch)
    writer = _Thread(wal_database, _create_new_session)
    try:
        _wait_for_the_watcher(paused, writer)

        def gated_read():
            gated.append(threading.get_ident())
            return read()

        reader = _Thread(wal_database, gated_read)
        assert reader_at_entry.wait(WAIT), "the reader never looked for the entry"
    finally:
        paused.release.set()
    writer.join()
    assert get_pending_session_attributes(NEW) is None
    writer_done.set()

    assert reader.join() == expected


def test_a_failed_creation_keeps_the_entry_for_the_next_attempt(wal_database, monkeypatch):
    original = session_timeline.record_session_created
    failures = []

    def fail_once(*args, **kwargs):
        if not failures:
            failures.append(True)
            raise RuntimeError("creation failed")
        return original(*args, **kwargs)

    monkeypatch.setattr(session_timeline, "record_session_created", fail_once)
    _set_new_pending()

    with pytest.raises(RuntimeError, match="creation failed"):
        _create_new_session()
    assert get_pending_session_attributes(NEW) is not None
    assert not Session.objects.filter(id=NEW).exists()

    session = _create_new_session()
    assert session.hidden is True
    assert session.system_prompt_addendum == "the addendum"
    assert get_pending_session_attributes(NEW) is None


def test_a_creation_inside_an_outer_transaction_keeps_the_entry_until_the_outer_commit(wal_database):
    """The Codex agent creates the row inside its own atomic block (``ensure``)."""
    _set_new_pending()

    with transaction.atomic():
        _create_new_session()
        assert get_pending_session_attributes(NEW) is not None

    assert get_pending_session_attributes(NEW) is None
    assert Session.objects.get(id=NEW).hidden is True
