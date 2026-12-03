"""A live slice of a known session runs its locked database work in one hop to the writer's worker.

The session read, the project registration, the slice and the reads after it run in one call of
``run_compute_sync``: each hop from the event loop to a worker thread and back costs about 1.4 ms of
writer lock. The steps keep their order and their failure behaviour.
"""

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from asgiref.sync import SyncToAsync
from watchfiles import Change

from twicc import search
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionItem, SessionType
from twicc.providers import sessions_watcher as watcher_module
from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
from twicc.providers.sessions_watcher import ParsedSessionFile

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("compute_executor_started")]

PROJECT_ID = "-tmp-one-hop"
RECORDS = [
    {"type": "user", "uuid": "u1", "timestamp": "2026-10-04T12:00:00Z", "cwd": "/tmp/one-hop",
     "message": {"role": "user", "content": "Count the hops"}},
    {"type": "assistant", "uuid": "a1", "timestamp": "2026-10-04T12:00:01Z", "message": {
        "id": "msg-a1", "role": "assistant", "model": "claude-sonnet-4-5",
        "content": [{"type": "text", "text": "One"}]}},
]


@pytest.fixture
def known_session(provider_home, monkeypatch):
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    path = provider_home.claude / "projects" / PROJECT_ID / "one-hop.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in RECORDS))
    watcher = ClaudeCodeSessionsWatcher()
    project = Project.objects.create(id=PROJECT_ID, directory="/tmp/one-hop")
    session = Session.objects.create(id="one-hop", project=project, provider=Provider.CLAUDE_CODE,
                                     compute_version=watcher.get_compute().compute_version,
                                     title="Known", title_origin="user")
    parsed = ParsedSessionFile(project.id, session.id, SessionType.SESSION, str(path))
    return SimpleNamespace(watcher=watcher, path=path, parsed=parsed, session=session)


class Hops:
    """Counts the hops of the code under test: writer-worker calls and thread-sensitive calls."""

    def __init__(self, monkeypatch):
        self.compute = []
        self.thread_sensitive = []
        self.active = False
        original_compute = watcher_module.run_compute_sync
        original_call = SyncToAsync.__call__

        async def counted_compute(function, *args, **kwargs):
            if self.active:
                self.compute.append(getattr(function, "__name__", repr(function)))
            return await original_compute(function, *args, **kwargs)

        async def counted_call(stage, *args, **kwargs):
            if self.active and stage._thread_sensitive:
                self.thread_sensitive.append(getattr(stage.func, "__name__", repr(stage.func)))
            return await original_call(stage, *args, **kwargs)

        monkeypatch.setattr(watcher_module, "run_compute_sync", counted_compute)
        monkeypatch.setattr(SyncToAsync, "__call__", counted_call)


def _channel(sent):
    async def group_send(group, envelope):
        sent.append(envelope["data"])
    return SimpleNamespace(group_send=AsyncMock(side_effect=group_send))


def test_a_known_session_s_slice_takes_one_worker_hop_and_no_shared_thread_hop(known_session, monkeypatch):
    hops = Hops(monkeypatch)
    sent = []

    async def scenario():
        hops.active = True
        try:
            return await known_session.watcher.sync_and_broadcast(
                known_session.path, known_session.parsed, Change.modified, _channel(sent))
        finally:
            hops.active = False

    result = asyncio.run(scenario())
    assert hops.compute == ["_locked_slice"]
    assert hops.thread_sensitive == []
    assert result.disposition == "drained"
    assert SessionItem.objects.filter(session_id="one-hop").count() == 2
    assert [message["type"] for message in sent] == ["session_updated", "session_items_added", "project_updated"]
    added = sent[1]
    assert [item["line_num"] for item in added["items"]] == [1, 2]
    assert sent[0]["session"]["user_message_count"] == 1
    assert sent[2]["project"]["sessions_count"] == 1


def test_the_committed_hook_runs_before_the_post_slice_reads_end(known_session, monkeypatch):
    """The provider facts of a committed slice are recorded at once: a slow read after it does not delay them."""
    loop_seen = []
    entered = threading.Event()
    release = threading.Event()
    original_read = watcher_module._read_after_slice

    def slow_read(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original_read(*args, **kwargs)

    hooked_sessions = []

    def hook(session, result):
        hooked_sessions.append(session)
        loop_seen.append((threading.current_thread() is threading.main_thread(),
                          release.is_set(), list(result.updates.new_line_nums), session.user_message_count))

    monkeypatch.setattr(watcher_module, "_read_after_slice", slow_read)
    monkeypatch.setattr(known_session.watcher, "_after_live_slice_committed", hook)

    async def scenario():
        task = asyncio.create_task(known_session.watcher.sync_and_broadcast(
            known_session.path, known_session.parsed, Change.modified, _channel([])))
        try:
            for _ in range(500):
                if loop_seen:
                    break
                await asyncio.sleep(0.01)
        finally:
            release.set()
        return await task

    asyncio.run(scenario())
    # Recorded on the event loop before the read ended, with the row as it was before the slice.
    assert loop_seen == [(True, False, [1, 2], 0)]
    assert entered.is_set()
    # The reads refreshed their own row, not the hook's.
    assert hooked_sessions[0].user_message_count == 0


def test_a_failed_post_slice_read_still_runs_the_committed_steps_first(known_session, monkeypatch):
    from twicc.providers import compute_work

    steps = []
    monkeypatch.setattr(watcher_module, "_read_after_slice",
                        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("read failed")))
    monkeypatch.setattr(known_session.watcher, "_after_live_slice_committed",
                        lambda session, result: steps.append("hook"))
    monkeypatch.setattr(compute_work, "notify_committed_source_changed",
                        lambda provider, session_id: steps.append(("notify", session_id)))
    sent = []

    async def scenario():
        await known_session.watcher.sync_and_broadcast(
            known_session.path, known_session.parsed, Change.modified, _channel(sent))

    with pytest.raises(RuntimeError, match="read failed"):
        asyncio.run(scenario())
    assert steps == ["hook", ("notify", "one-hop")]
    assert sent == []
    # The slice itself committed.
    assert SessionItem.objects.filter(session_id="one-hop").count() == 2


def test_a_failed_committed_hook_stops_the_slice_s_follow_up(known_session, monkeypatch):
    from twicc.providers import compute_work

    notified = []
    monkeypatch.setattr(known_session.watcher, "_after_live_slice_committed",
                        lambda session, result: (_ for _ in ()).throw(ValueError("hook failed")))
    monkeypatch.setattr(compute_work, "notify_committed_source_changed",
                        lambda provider, session_id: notified.append(session_id))
    sent = []

    async def scenario():
        await known_session.watcher.sync_and_broadcast(
            known_session.path, known_session.parsed, Change.modified, _channel(sent))

    with pytest.raises(ValueError, match="hook failed"):
        asyncio.run(scenario())
    assert notified == []
    assert sent == []


def test_a_failed_slice_raises_before_any_follow_up(known_session, monkeypatch):
    calls = []
    monkeypatch.setattr(watcher_module, "_sync_live_session_items",
                        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("slice failed")))
    monkeypatch.setattr(watcher_module, "_read_after_slice", lambda *args, **kwargs: calls.append("read"))
    monkeypatch.setattr(known_session.watcher, "_after_live_slice_committed",
                        lambda session, result: calls.append("hook"))

    async def scenario():
        await known_session.watcher.sync_and_broadcast(
            known_session.path, known_session.parsed, Change.modified, _channel([]))

    with pytest.raises(RuntimeError, match="slice failed"):
        asyncio.run(scenario())
    assert calls == []


def test_a_known_session_whose_project_row_is_missing_announces_it_before_its_slice(known_session, monkeypatch):
    """The rare case: the project row is created by this event. It is announced before the slice runs."""
    hops = Hops(monkeypatch)
    sent = []
    order = []
    original_slice = watcher_module._sync_live_session_items

    def slice_(*args, **kwargs):
        order.append("slice")
        return original_slice(*args, **kwargs)

    slice_.__name__ = "_sync_live_session_items"
    monkeypatch.setattr(watcher_module, "_sync_live_session_items", slice_)
    known_session.parsed.project_id = "-tmp-one-hop-other"

    async def announce(project):
        order.append(("project_added", project.id))

    from twicc import projects
    monkeypatch.setattr(projects, "_broadcast_project_added", announce)

    async def scenario():
        hops.active = True
        try:
            return await known_session.watcher.sync_and_broadcast(
                known_session.path, known_session.parsed, Change.modified, _channel(sent))
        finally:
            hops.active = False

    asyncio.run(scenario())
    assert order == [("project_added", "-tmp-one-hop-other"), "slice"]
    assert Project.objects.filter(id="-tmp-one-hop-other").exists()
    assert hops.compute == ["_locked_slice", "_sync_live_session_items", "_read_after_slice"]
    assert SessionItem.objects.filter(session_id="one-hop").count() == 2


def test_a_new_session_keeps_its_creation_path(provider_home, monkeypatch):
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    path = provider_home.claude / "projects" / PROJECT_ID / "fresh.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in RECORDS))
    watcher = ClaudeCodeSessionsWatcher()
    parsed = ParsedSessionFile(PROJECT_ID, "fresh", SessionType.SESSION, str(path))
    parsed.title = "Fresh"
    hops = Hops(monkeypatch)
    sent = []

    async def scenario():
        hops.active = True
        try:
            return await watcher.sync_and_broadcast(path, parsed, Change.added, _channel(sent))
        finally:
            hops.active = False

    asyncio.run(scenario())
    assert hops.compute == ["_locked_slice", "_sync_live_session_items", "_read_after_slice"]
    assert Session.objects.get(id="fresh").title == "Fresh"
    assert SessionItem.objects.filter(session_id="fresh").count() == 2
    assert "session_items_added" in [message["type"] for message in sent]


@pytest.mark.parametrize("hooked", [True, False], ids=["provider-hook", "base-no-op"])
def test_the_committed_hook_costs_a_loop_callback_only_when_a_provider_has_one(known_session, hooked):
    from twicc.providers.sessions_watcher import BaseSessionsWatcher

    if not hooked:
        class PlainWatcher(ClaudeCodeSessionsWatcher):
            _after_live_slice_committed = BaseSessionsWatcher._after_live_slice_committed

        known_session.watcher = PlainWatcher()
    scheduled = []

    async def scenario():
        loop = asyncio.get_running_loop()
        original = loop.call_soon_threadsafe

        def counted(callback, *args, **kwargs):
            if getattr(callback, "__name__", "") == "record_committed":
                scheduled.append(callback)
            return original(callback, *args, **kwargs)

        loop.call_soon_threadsafe = counted
        await known_session.watcher.sync_and_broadcast(
            known_session.path, known_session.parsed, Change.modified, _channel([]))

    asyncio.run(scenario())
    assert len(scheduled) == (1 if hooked else 0)
    assert SessionItem.objects.filter(session_id="one-hop").count() == 2
