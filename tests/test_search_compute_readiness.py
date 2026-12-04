from __future__ import annotations

import asyncio

import pytest
from django.conf import settings
from watchfiles import Change

from tests.db_write_helpers import run_with_direct_writes

import twicc.providers.sessions_watcher as watcher_module
from twicc.providers.live_sync import SearchMessage
import twicc.search_indexing_task as indexing
from twicc import search
from twicc.core.models import Project, Session, SessionType
from twicc.providers.sessions_watcher import (
    BaseSessionsWatcher,
    IndexingRequest,
    ParsedSessionFile,
)
from twicc.search_indexing_task import (
    _index_session,
    remove_obsolete_session_documents,
)

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def reset_reindex_state():
    indexing._pending_reindex_ids.clear()
    indexing._session_reindex_task = None
    indexing._indexing_tasks.clear()
    indexing._shutting_down = False
    yield
    indexing._pending_reindex_ids.clear()
    indexing._session_reindex_task = None
    indexing._indexing_tasks.clear()
    indexing._shutting_down = False


def _session(session_id: str, compute_version: int, title: str | None = None):
    project, _ = Project.objects.get_or_create(id="search-readiness-project")
    return Session.objects.create(
        id=session_id,
        project=project,
        provider="claude_code",
        file_path=f"{session_id}.jsonl",
        type=SessionType.SESSION,
        compute_version=compute_version,
        title=title,
    )


def test_obsolete_session_is_deleted_and_not_indexed(monkeypatch):
    stale = _session("stale-index", settings.CLAUDE_CODE_COMPUTE_VERSION - 1, title="old title")
    calls = []
    monkeypatch.setattr(search, "delete_session_documents", lambda sid: calls.append(("delete", sid)))
    monkeypatch.setattr(search, "commit", lambda: calls.append(("commit", None)))
    monkeypatch.setattr(search, "index_document", lambda *_args, **_kwargs: calls.append(("index", None)))

    class Buffer:
        async def add(self, _session_id):
            raise AssertionError("obsolete session was marked indexed")

    run_with_direct_writes(lambda: _index_session(stale.id, Buffer()))

    assert calls == [("delete", stale.id), ("commit", None)]


def test_session_becoming_obsolete_during_index_is_deleted_again(monkeypatch):
    ready = _session("racing-index", settings.CLAUDE_CODE_COMPUTE_VERSION, title="current title")
    calls = []

    def index_document(*_args, **_kwargs):
        calls.append(("index", ready.id))
        Session.objects.filter(id=ready.id).update(
            compute_version=settings.CLAUDE_CODE_COMPUTE_VERSION - 1,
        )

    monkeypatch.setattr(search, "delete_session_documents", lambda sid: calls.append(("delete", sid)))
    monkeypatch.setattr(search, "commit", lambda: calls.append(("commit", None)))
    monkeypatch.setattr(search, "index_document", index_document)

    class Buffer:
        async def add(self, _session_id):
            raise AssertionError("racing session was marked indexed")

    run_with_direct_writes(lambda: _index_session(ready.id, Buffer()))

    assert calls == [
        ("delete", ready.id),
        ("index", ready.id),
        ("delete", ready.id),
        ("commit", None),
    ]


def test_startup_removes_only_obsolete_documents(monkeypatch):
    ready = _session("ready-startup", settings.CLAUDE_CODE_COMPUTE_VERSION)
    stale = _session("stale-startup", settings.CLAUDE_CODE_COMPUTE_VERSION - 1)
    deleted = []
    commits = []
    monkeypatch.setattr(search, "delete_session_documents", deleted.append)
    monkeypatch.setattr(search, "commit", lambda: commits.append(True))

    removed = run_with_direct_writes(remove_obsolete_session_documents)

    assert removed == 1
    assert deleted == [stale.id]
    assert ready.id not in deleted
    assert commits == [True]


def test_requested_reindexes_coalesce_behind_one_task(monkeypatch):
    calls = []
    monkeypatch.setattr(search, "is_initialized", lambda: True)

    async def fake_index(session_id, _buffer):
        calls.append(session_id)
        await asyncio.sleep(0)

    monkeypatch.setattr(indexing, "_index_session", fake_index)

    async def scenario():
        first = indexing.request_session_reindex("one")
        second = indexing.request_session_reindex("two")
        assert first is second
        await first

    asyncio.run(scenario())

    assert set(calls) == {"one", "two"}


def test_shutdown_rejects_new_session_reindexes(monkeypatch):
    monkeypatch.setattr(search, "is_initialized", lambda: True)

    async def scenario():
        indexing.stop_search_index_task()

        task = indexing.request_session_reindex("late-session")

        assert task is None
        assert "late-session" not in indexing._pending_reindex_ids

    asyncio.run(scenario())


def test_watcher_removes_obsolete_session_without_indexing_or_marking(monkeypatch):
    stale = _session("stale-watcher", settings.CLAUDE_CODE_COMPUTE_VERSION - 1)
    Session.objects.filter(id=stale.id).update(search_version=settings.CURRENT_SEARCH_VERSION)
    calls = []

    class Watcher(BaseSessionsWatcher):
        def get_compute(self):
            return type("Compute", (), {"provider": "claude_code"})()

    watcher = Watcher()
    parsed = ParsedSessionFile(
        stale.project_id,
        stale.id,
        SessionType.SESSION,
        stale.file_path,
        title="known",
    )

    async def sync_and_broadcast(*_args):
        return watcher_module.SessionChangeResult('drained', indexing=IndexingRequest(stale.id, [1], False))

    async def unlocked(factory, **kwargs):
        return await factory()

    async def get_session(_session_id):
        return await Session.objects.aget(id=stale.id)

    async def fail_index(*_args):
        raise AssertionError("obsolete session was indexed")

    watcher.sync_and_broadcast = sync_and_broadcast
    watcher._index_messages_for_search = fail_index
    monkeypatch.setattr(watcher_module, "run_under_db_write_lock", unlocked)
    monkeypatch.setattr(watcher_module, "get_session_by_id", get_session)
    monkeypatch.setattr(search, "is_initialized", lambda: True)
    monkeypatch.setattr(search, "delete_session_documents", lambda session_id: calls.append(("delete", session_id)))
    monkeypatch.setattr(search, "commit", lambda: calls.append(("commit", None)))

    run_with_direct_writes(
        lambda: watcher._process_parsed_session_change(
            stale.file_path,
            parsed,
            Change.modified,
            None,
        )
    )

    assert calls == [("delete", stale.id), ("commit", None)]
    stale.refresh_from_db()
    assert stale.search_version is None


def test_incremental_indexing_never_rewrites_the_search_version(monkeypatch):
    """A current session only gains its new lines; an invalidation landing meanwhile stays."""
    current = _session("current-watcher", settings.CLAUDE_CODE_COMPUTE_VERSION)
    Session.objects.filter(id=current.id).update(search_version=settings.CURRENT_SEARCH_VERSION)
    indexed = []

    class Watcher(BaseSessionsWatcher):
        def get_compute(self):
            return type("Compute", (), {"provider": "claude_code"})()

    watcher = Watcher()
    parsed = ParsedSessionFile(current.project_id, current.id, SessionType.SESSION, current.file_path, title="known")

    async def sync_and_broadcast(*_args):
        return watcher_module.SessionChangeResult('drained', indexing=IndexingRequest(
            current.id, [1], False, search_messages=(SearchMessage(1, "find me later", "user", None),)))

    async def unlocked(factory, **kwargs):
        return await factory()

    async def get_session(_session_id):
        return await Session.objects.aget(id=current.id)

    async def index_then_archive(session, messages):
        indexed.append((session.id, [message.line_num for message in messages]))
        # An archive resets the version while the new lines are being indexed.
        await Session.objects.filter(id=session.id).aupdate(search_version=0)

    async def no_rebuild(_session_id):
        raise AssertionError("a current session was rebuilt")

    watcher.sync_and_broadcast = sync_and_broadcast
    watcher._index_messages_for_search = index_then_archive
    monkeypatch.setattr(watcher_module, "run_under_db_write_lock", unlocked)
    monkeypatch.setattr(watcher_module, "get_session_by_id", get_session)
    monkeypatch.setattr(search, "areindex_session", no_rebuild)
    monkeypatch.setattr(search, "is_initialized", lambda: True)

    run_with_direct_writes(
        lambda: watcher._process_parsed_session_change(current.file_path, parsed, Change.modified, None)
    )

    assert indexed == [(current.id, [1])]
    current.refresh_from_db()
    assert current.search_version == 0


@pytest.mark.parametrize("failure", [None, "document", "commit"])
def test_failed_incremental_indexing_asks_for_a_rebuild(monkeypatch, failure):
    """The lines a failure missed would never be indexed: the session must be rebuilt."""
    current = _session("failing-index", settings.CLAUDE_CODE_COMPUTE_VERSION)
    Session.objects.filter(id=current.id).update(search_version=settings.CURRENT_SEARCH_VERSION)
    indexed = []

    def index_document(session_id, project_id, line_num, text, *args, **kwargs):
        if failure == "document":
            raise OSError("index unavailable")
        indexed.append((session_id, line_num, text))

    def commit():
        if failure == "commit":
            raise OSError("disk full")

    class Watcher(BaseSessionsWatcher):
        def get_compute(self):
            return type("Compute", (), {"provider": "claude_code"})()

    monkeypatch.setattr(search, "is_initialized", lambda: True)
    monkeypatch.setattr(search, "index_document", index_document)
    monkeypatch.setattr(search, "commit", commit)
    session = Session.objects.get(id=current.id)
    messages = (SearchMessage(1, "find me later", "user", None),)
    run_with_direct_writes(lambda: Watcher()._index_messages_for_search(session, messages))

    assert indexed == ([] if failure == "document" else [(current.id, 1, "find me later")])
    current.refresh_from_db()
    assert current.search_version == (settings.CURRENT_SEARCH_VERSION if failure is None else None)


@pytest.mark.parametrize("version", ["current", "outdated"])
def test_a_slice_without_messages_indexes_nothing(monkeypatch, version):
    """Tool calls, reasoning, metadata: nothing to index, and an outdated session waits for a message."""
    session = _session(f"no-message-{version}", settings.CLAUDE_CODE_COMPUTE_VERSION)
    Session.objects.filter(id=session.id).update(
        search_version=settings.CURRENT_SEARCH_VERSION if version == "current" else None)

    class Watcher(BaseSessionsWatcher):
        def get_compute(self):
            return type("Compute", (), {"provider": "claude_code"})()

    watcher = Watcher()
    parsed = ParsedSessionFile(session.project_id, session.id, SessionType.SESSION, session.file_path, title="known")

    async def sync_and_broadcast(*_args):
        return watcher_module.SessionChangeResult('drained', indexing=IndexingRequest(session.id, [1, 2], False))

    async def unlocked(factory, **kwargs):
        return await factory()

    async def get_session(_session_id):
        return await Session.objects.aget(id=session.id)

    calls = []

    async def record(*args):
        # Not an exception: the watcher logs and swallows indexing errors.
        calls.append(args)

    watcher.sync_and_broadcast = sync_and_broadcast
    watcher._index_messages_for_search = record
    monkeypatch.setattr(watcher_module, "run_under_db_write_lock", unlocked)
    monkeypatch.setattr(watcher_module, "get_session_by_id", get_session)
    monkeypatch.setattr(search, "areindex_session", record)
    monkeypatch.setattr(search, "is_initialized", lambda: True)

    run_with_direct_writes(
        lambda: watcher._process_parsed_session_change(session.file_path, parsed, Change.modified, None)
    )
    assert calls == []


def test_startup_deletion_invalidates_version_before_tantivy_failure(monkeypatch):
    stale = _session("interrupted-cleanup", settings.CLAUDE_CODE_COMPUTE_VERSION - 1)
    Session.objects.filter(id=stale.id).update(search_version=settings.CURRENT_SEARCH_VERSION)

    def interrupted_delete(session_id):
        # A crash at the first destructive operation must leave durable retry intent.
        assert Session.objects.get(id=session_id).search_version is None
        raise RuntimeError("interrupted deletion")

    monkeypatch.setattr(search, "delete_session_documents", interrupted_delete)
    with pytest.raises(RuntimeError, match="interrupted deletion"):
        run_with_direct_writes(remove_obsolete_session_documents)


def test_cleanup_then_compute_rollback_schedules_missing_session(monkeypatch, tmp_path):
    from twicc import paths
    from django.utils import timezone

    monkeypatch.setattr(paths, "get_search_dir", lambda: tmp_path / "search-index")
    search.init_search_index()
    try:
        session = _session("rollback-cleanup", settings.CLAUDE_CODE_COMPUTE_VERSION, "Borg backup")
        Session.objects.filter(id=session.id).update(search_version=settings.CURRENT_SEARCH_VERSION)
        search.index_document(session.id, session.project_id, 0, session.title, "title", timezone.now(), False)
        search.commit()
        assert search.search("Borg").total_sessions == 1

        Session.objects.filter(id=session.id).update(compute_version=settings.CLAUDE_CODE_COMPUTE_VERSION - 1)
        run_with_direct_writes(remove_obsolete_session_documents)
        assert search.search("Borg").total_sessions == 0

        Session.objects.filter(id=session.id).update(compute_version=settings.CLAUDE_CODE_COMPUTE_VERSION)
        indexed = []
        original_index = indexing._index_session

        class Buffer:
            async def add(self, row):
                indexed.append(row.session_id)

        async def index_without_writer_queue(session_id, _buffer):
            await original_index(session_id, Buffer())

        monkeypatch.setattr(indexing, "_index_session", index_without_writer_queue)
        run_with_direct_writes(indexing.start_search_index_task)
        assert indexed == [session.id]
        assert search.search("Borg").total_sessions == 1
    finally:
        search.shutdown_search_index()


@pytest.mark.parametrize("outcome", ["success", "obsolete", "commit_failure"])
def test_full_reindex_preserves_retry_until_success(monkeypatch, tmp_path, outcome):
    from twicc import paths

    monkeypatch.setattr(paths, "get_search_dir", lambda: tmp_path / "search-index")
    search.init_search_index()
    try:
        version = settings.CLAUDE_CODE_COMPUTE_VERSION - (outcome == "obsolete")
        session = _session("full-reindex-retry", version, "Borg backup")
        Session.objects.filter(id=session.id).update(search_version=settings.CURRENT_SEARCH_VERSION)
        original_delete = search.delete_session_documents

        def delete_after_invalidation(session_id):
            assert Session.objects.get(id=session_id).search_version is None
            original_delete(session_id)

        monkeypatch.setattr(search, "delete_session_documents", delete_after_invalidation)
        if outcome == "commit_failure":
            def fail_commit():
                raise RuntimeError("disk full")

            monkeypatch.setattr(search, "commit", fail_commit)
            with pytest.raises(RuntimeError, match="disk full"):
                run_with_direct_writes(lambda: search.areindex_session(session.id))
        else:
            assert run_with_direct_writes(lambda: search.areindex_session(session.id)) == (outcome == "success")
            assert search.search("Borg").total_sessions == (outcome == "success")

        session.refresh_from_db()
        assert session.search_version == (settings.CURRENT_SEARCH_VERSION if outcome == "success" else None)
    finally:
        search.shutdown_search_index()


@pytest.mark.parametrize("search_version", [None, 0])
def test_watcher_rebuilds_invalidated_session_before_marking_current(monkeypatch, tmp_path, search_version):
    from twicc import paths

    monkeypatch.setattr(paths, "get_search_dir", lambda: tmp_path / "search-index")
    search.init_search_index()
    try:
        session = _session("watcher-retry", settings.CLAUDE_CODE_COMPUTE_VERSION, "Borg history")
        Session.objects.filter(id=session.id).update(search_version=search_version)

        class Watcher(BaseSessionsWatcher):
            def get_compute(self):
                return type("Compute", (), {"provider": "claude_code"})()

        watcher = Watcher()
        parsed = ParsedSessionFile(session.project_id, session.id, SessionType.SESSION, session.file_path, title=session.title)

        # The next message rebuilds it (a slice without one waits: see the test above).
        async def sync_and_broadcast(*_args, **_kwargs):
            return watcher_module.SessionChangeResult('drained', indexing=IndexingRequest(
                session.id, [1], False, search_messages=(SearchMessage(1, "next", "user", None),)))

        async def get_session(_session_id):
            return await Session.objects.aget(id=session.id)

        watcher.sync_and_broadcast = sync_and_broadcast
        monkeypatch.setattr(watcher_module, "get_session_by_id", get_session)
        run_with_direct_writes(lambda: watcher._process_parsed_session_change(session.file_path, parsed, Change.modified, None))

        session.refresh_from_db()
        assert session.search_version == settings.CURRENT_SEARCH_VERSION
        assert search.search("Borg").total_sessions == 1
    finally:
        search.shutdown_search_index()


def test_watcher_empties_an_obsolete_session_once(monkeypatch, tmp_path):
    """Every slice of a session whose compute is not current comes to the cleanup. Once its documents
    are gone and its marker is cleared, the next slices write nothing: no marker update, no delete, no
    index commit. A document added again brings the cleanup back."""
    from django.utils import timezone

    from twicc import paths

    monkeypatch.setattr(paths, "get_search_dir", lambda: tmp_path / "search-index")
    search.init_search_index()
    try:
        stale = _session("stale-repeat", settings.CLAUDE_CODE_COMPUTE_VERSION - 1, "Borg history")
        Session.objects.filter(id=stale.id).update(search_version=settings.CURRENT_SEARCH_VERSION)
        search.index_document(stale.id, stale.project_id, 0, stale.title, "title", timezone.now(), False)
        search.commit()
        assert search.search("Borg").total_sessions == 1

        class Watcher(BaseSessionsWatcher):
            def get_compute(self):
                return type("Compute", (), {"provider": "claude_code"})()

        watcher = Watcher()
        parsed = ParsedSessionFile(stale.project_id, stale.id, SessionType.SESSION, stale.file_path, title="known")

        async def sync_and_broadcast(*_args, **_kwargs):
            return watcher_module.SessionChangeResult('drained', indexing=IndexingRequest(
                stale.id, [1], False, search_messages=(SearchMessage(1, "next", "user", None),)))

        async def get_session(_session_id):
            return await Session.objects.aget(id=stale.id)

        calls = []
        for name in ("delete_session_documents", "commit", "invalidate_sessions_search_version"):
            original = getattr(search, name)

            def spy(*args, _original=original, _name=name):
                calls.append(_name)
                return _original(*args)

            monkeypatch.setattr(search, name, spy)
        watcher.sync_and_broadcast = sync_and_broadcast
        monkeypatch.setattr(watcher_module, "get_session_by_id", get_session)

        def event():
            calls.clear()
            run_with_direct_writes(lambda: watcher._process_parsed_session_change(
                stale.file_path, parsed, Change.modified, None))
            return list(calls)

        assert event() == ["invalidate_sessions_search_version", "delete_session_documents", "commit"]
        assert search.search("Borg").total_sessions == 0
        assert Session.objects.get(id=stale.id).search_version is None
        assert event() == []
        assert event() == []
        # A document of the session indexed again (any path): the next slice removes it.
        search.index_document(stale.id, stale.project_id, 0, stale.title, "title", timezone.now(), False)
        search.commit()
        assert event() == ["delete_session_documents", "commit"]
        assert search.search("Borg").total_sessions == 0
        # A marker set again (outside a current compute): the next slice clears it.
        Session.objects.filter(id=stale.id).update(search_version=settings.CURRENT_SEARCH_VERSION)
        assert event() == ["invalidate_sessions_search_version"]
        assert Session.objects.get(id=stale.id).search_version is None
    finally:
        search.shutdown_search_index()


def test_session_documents_absent_needs_a_committed_delete_without_later_document(monkeypatch, tmp_path):
    from django.utils import timezone

    from twicc import paths

    monkeypatch.setattr(paths, "get_search_dir", lambda: tmp_path / "search-index")
    search.init_search_index()
    try:
        assert not search.session_documents_absent("s1")
        search.delete_session_documents("s1")
        assert not search.session_documents_absent("s1"), "not committed yet"
        search.commit()
        assert search.session_documents_absent("s1")
        # A document added after the delete, in the same uncommitted batch, survives the commit.
        search.delete_session_documents("s2")
        search.index_document("s2", "p", 0, "Borg", "title", timezone.now(), False)
        search.commit()
        assert not search.session_documents_absent("s2")
        assert search.search("Borg").total_sessions == 1
        # A failed commit proves nothing.
        search.delete_session_documents("s3")
        writer = search._writer

        class FailingWriter:
            def commit(self):
                raise RuntimeError("disk full")

            def __getattr__(self, name):
                return getattr(writer, name)

        monkeypatch.setattr(search, "_writer", FailingWriter())
        with pytest.raises(RuntimeError, match="disk full"):
            search.commit()
        monkeypatch.setattr(search, "_writer", writer)
        search.commit()
        assert not search.session_documents_absent("s3")
    finally:
        search.shutdown_search_index()
    # A new index starts with nothing known.
    assert not search.session_documents_absent("s1")


def test_session_documents_absent_never_waits_for_the_writer_lock():
    """The watcher asks on the event loop: a commit holding the writer lock (fsync) must not block it."""
    import threading

    held, release = threading.Event(), threading.Event()

    def hold():
        with search._writer_lock:
            held.set()
            release.wait(5)

    holder = threading.Thread(target=hold)
    holder.start()
    try:
        assert held.wait(5)
        answers = []
        reader = threading.Thread(target=lambda: answers.append(search.session_documents_absent("s-lock")))
        reader.start()
        reader.join(0.5)
        assert not reader.is_alive(), "the read waited for the writer lock"
        assert answers == [False]
    finally:
        release.set()
        holder.join(5)


@pytest.mark.parametrize("during", ["sweep", "runtime", "buffered_mark"])
def test_project_move_during_search_indexing(monkeypatch, tmp_path, during):
    import threading

    from tests.db_write_helpers import run_with_writer
    from twicc import paths

    monkeypatch.setattr(paths, "get_search_dir", lambda: tmp_path / "search-index")
    search.init_search_index()
    source = _session("moving", settings.CLAUDE_CODE_COMPUTE_VERSION, "needlemove")
    destination = Project.objects.create(id="destination")
    entered, release = threading.Event(), threading.Event()
    operation = "commit" if during == "runtime" else "delete_session_documents"
    original = getattr(search, operation)

    def pause_first(*args):
        result = original(*args)
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
        return result

    async def scenario():
        buffer = indexing._MarkIndexedBuffer()
        if during == "buffered_mark":
            await indexing._index_session(source.id, buffer)
        else:
            monkeypatch.setattr(search, operation, pause_first)
            worker = asyncio.create_task(search.areindex_session(source.id) if during == "runtime"
                                         else indexing._index_session(source.id, buffer))
            assert await asyncio.to_thread(entered.wait, 3)
        await Session.objects.filter(id=source.id).aupdate(project=destination, search_version=None)
        if during == "sweep":
            replacement = asyncio.create_task(search.areindex_session(source.id))
            await asyncio.wait([replacement], timeout=0.1)
        release.set()
        if during != "buffered_mark":
            await worker
        if during == "sweep":
            await replacement
        await buffer.drain()
        if during != "sweep":
            # A stop here must leave the next boot a durable retry.
            assert (await Session.objects.aget(id=source.id)).search_version is None
            await indexing._index_session(source.id, buffer)
            await buffer.drain()

    try:
        run_with_writer(scenario)
        source.refresh_from_db()
        assert source.search_version == settings.CURRENT_SEARCH_VERSION
        assert search.search("needlemove", project_id=destination.id).total_sessions == 1
        assert search.search("needlemove", project_id="search-readiness-project").total_sessions == 0
    finally:
        release.set()
        search.shutdown_search_index()


def test_incremental_write_captured_before_move_cannot_restore_old_documents(monkeypatch, tmp_path):
    from twicc import paths
    from twicc.core.services.session_rehome import rehome_session_sync

    monkeypatch.setattr(paths, "get_search_dir", lambda: tmp_path / "search-index")
    search.init_search_index()
    source = _session("moving", settings.CLAUDE_CODE_COMPUTE_VERSION, "needlemove")
    try:
        rehome_session_sync(source.id, "destination")
        assert run_with_direct_writes(lambda: search.areindex_session(source.id))

        message = SearchMessage(1, "needlemove", "user", None)
        run_with_direct_writes(lambda: BaseSessionsWatcher()._index_messages_for_search(source, (message,)))
        assert search.search("needlemove", project_id="destination").total_sessions == 1
        assert search.search("needlemove", project_id=source.project_id).total_sessions == 0
        assert Session.objects.get(pk=source.id).search_version == settings.CURRENT_SEARCH_VERSION
    finally:
        search.shutdown_search_index()
