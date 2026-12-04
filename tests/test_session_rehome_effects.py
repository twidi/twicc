import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from twicc import projects, search, workspaces
from twicc.agent.registry import get_agent_manager_registry
from twicc.core.models import ArtifactBookmark, Project, Session
from twicc.core.services import artifact_bookmark_mutation, session_rehome, session_update, session_visibility
from twicc.providers import subagents_signal


pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def effects(monkeypatch):
    Project.objects.create(id="a")
    project = Project.objects.create(id="b", directory="/srv/b")
    Session.objects.create(id="s", project=project, provider="claude_code")
    sent = []
    calls = []

    async def send(group, frame):
        sent.append(frame["data"])
        calls.append(frame["data"]["type"])

    layer = SimpleNamespace(group_send=send)
    for module in (artifact_bookmark_mutation, session_rehome, session_update, session_visibility):
        monkeypatch.setattr(module, "get_channel_layer", lambda: layer)
    registry = get_agent_manager_registry()
    update = Mock(side_effect=lambda *args: calls.append("update"))
    stop = AsyncMock(return_value="stopped")
    state = AsyncMock()
    reindex = AsyncMock(side_effect=lambda *args: calls.append("reindex"))
    noted = Mock()
    monkeypatch.setattr(registry, "update_rehomed_agent", update)
    monkeypatch.setattr(registry, "stop_rehomed_agent", stop)
    monkeypatch.setattr(session_visibility, "_broadcast_live_process_state", state)
    monkeypatch.setattr(subagents_signal, "note_subagent_changed", noted)
    monkeypatch.setattr(search, "areindex_session", reindex)
    for module, name in ((projects, "ensure_project_color"), (projects, "ensure_worktree_link"),
                         (workspaces, "auto_add_project_to_workspaces")):
        monkeypatch.setattr(module, name, AsyncMock())
    return SimpleNamespace(sent=sent, calls=calls, registry=registry, update=update, stop=stop,
                           state=state, reindex=reindex, noted=noted, layer=layer)


def queue(old="a", new="b", hidden=False):
    session_rehome._pending_rehomes.append(
        session_rehome.RehomeOutcome("s", "claude_code", old, new, ("sub", "sub2"), hidden)
    )


def test_visible_session_frames_and_subagents(effects):
    queue()
    asyncio.run(session_rehome.run_pending_rehome_effects())
    assert [f["type"] for f in effects.sent] == [
        "session_updated", "project_updated", "project_updated", "session_rehomed",
    ]
    assert effects.sent[-1] == {"type": "session_rehomed", "session_id": "s", "old_project_id": "a", "new_project_id": "b"}
    assert [call.args for call in effects.noted.call_args_list] == [("sub",), ("sub2",)]
    effects.update.assert_called_once_with("s", "b", "/srv/b")


def test_hidden_session(effects):
    Session.objects.filter(pk="s").update(hidden=True)
    queue(hidden=True)
    asyncio.run(session_rehome.run_pending_rehome_effects())
    assert [f["type"] for f in effects.sent] == ["project_updated", "project_updated"]


@pytest.mark.parametrize("initial,final", [("idle", "updated"), ("idle", "stopped"), ("updated", None)])
def test_agent_state_and_order(effects, initial, final):
    effects.update.side_effect = lambda *args: effects.calls.append("update") or initial
    effects.stop.side_effect = lambda *args: effects.calls.append("stop") or final
    queue()
    asyncio.run(session_rehome.run_pending_rehome_effects())
    assert effects.calls[0] == "update"
    if initial == "idle":
        assert effects.calls.index("session_rehomed") < effects.calls.index("stop") < effects.calls.index("reindex")
    else:
        effects.stop.assert_not_awaited()
    if "updated" in (initial, final):
        effects.state.assert_awaited_once_with("s")
    else:
        effects.state.assert_not_awaited()


def test_detached_runner_drains_second_move_after_slow_stop(effects):
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        async def stop(*args):
            entered.set()
            await release.wait()

        effects.update.side_effect = None
        effects.update.return_value = "idle"
        effects.stop.side_effect = stop
        queue()
        session_rehome.start_pending_rehome_effects()
        try:
            await asyncio.wait_for(entered.wait(), 2)
            queue("b", "a")
            session_rehome.start_pending_rehome_effects()
            await asyncio.sleep(0)
            assert effects.update.call_count == 1
        finally:
            release.set()
            await session_rehome.wait_rehome_effects()

    asyncio.run(scenario())
    assert [f["new_project_id"] for f in effects.sent if f["type"] == "session_rehomed"] == ["b", "a"]


def test_failed_row_broadcast_preserves_later_effects(effects, monkeypatch):
    monkeypatch.setattr(session_update, "broadcast_session_row", AsyncMock(side_effect=RuntimeError))
    queue()
    asyncio.run(session_rehome.run_pending_rehome_effects())
    assert effects.sent[-1]["type"] == "session_rehomed"
    effects.reindex.assert_awaited_once_with("s")


def test_empty_queue(effects):
    async def scenario():
        session_rehome.start_pending_rehome_effects()
        await session_rehome.wait_rehome_effects()
    asyncio.run(scenario())
    assert effects.sent == []
    effects.reindex.assert_not_awaited()


def test_writer_payload_starts_effects(effects, monkeypatch, compute_executor_started):
    from queue import Queue
    from twicc.providers import db_writer

    async def scenario():
        for name in ("_async_queue", "_background_async_queue"):
            monkeypatch.setattr(db_writer, name, asyncio.Queue())
        for name in ("_thread_queue", "_subprocess_queue"):
            monkeypatch.setattr(db_writer, name, Queue())
        monkeypatch.setattr(db_writer, "_write_coordinator", db_writer.WriterCoordinator())
        process = AsyncMock(side_effect=lambda *args: queue())
        monkeypatch.setattr(db_writer, "_process_thread_message", process)
        db_writer._thread_queue.put(object())
        await db_writer._drain_one()
        await session_rehome.wait_rehome_effects()
    asyncio.run(scenario())
    assert effects.sent[-1]["type"] == "session_rehomed"


def test_watcher_pushes_new_directory_to_registry(effects, provider_home, monkeypatch, compute_executor_started):
    import orjson
    from watchfiles import Change
    from twicc.core.models import SessionType
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.sessions_watcher import ParsedSessionFile

    project = Project.objects.create(id="-srv-b")
    path = provider_home.claude / "projects" / project.id / "watch.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(orjson.dumps({"type": "user", "uuid": "u1", "cwd": "/srv/b",
                                   "message": {"role": "user", "content": "hello"}}) + b"\n")
    watcher = ClaudeCodeSessionsWatcher()
    session = Session.objects.create(id="watch", project=project, provider="claude_code", file_path=str(path), title="Watch", title_origin="user",
                                     compute_version=watcher.get_compute().compute_version)
    parsed = ParsedSessionFile(project.id, session.id, SessionType.SESSION, str(path))
    set_directory = Mock()
    monkeypatch.setattr(effects.registry, "set_project_directory", set_directory)
    asyncio.run(watcher.sync_and_broadcast(path, parsed, Change.modified, effects.layer))
    set_directory.assert_called_once_with(project.id, "/srv/b")


def test_bookmarks_and_destination_project_effects(effects):
    for path in ("index.html", "notes.md"):
        ArtifactBookmark.objects.create(session_id="s", project_id="b", relative_path=path)
    queue()
    asyncio.run(session_rehome.run_pending_rehome_effects())
    bookmarks = [f["bookmark"] for f in effects.sent if f["type"] == "artifact_bookmark_updated"]
    assert {(b["relative_path"], b["project_id"]) for b in bookmarks} == {("index.html", "b"), ("notes.md", "b")}
    assert effects.sent[-1]["type"] == "session_rehomed"
    for operation in (workspaces.auto_add_project_to_workspaces, projects.ensure_worktree_link, projects.ensure_project_color):
        operation.assert_awaited_once_with("b", "/srv/b")


@pytest.mark.parametrize("hidden_at_commit", [False, True])
def test_hidden_root_keeps_bookmarks_and_subagent_notifications(effects, hidden_at_commit):
    ArtifactBookmark.objects.create(session_id="s", project_id="b", relative_path="index.html")
    queue(hidden=hidden_at_commit)
    Session.objects.filter(pk="s").update(hidden=True)
    asyncio.run(session_rehome.run_pending_rehome_effects())
    assert [frame["type"] for frame in effects.sent] == [
        "project_updated", "project_updated", "artifact_bookmark_updated",
    ]
    assert effects.sent[-1]["bookmark"]["project_id"] == "b"
    assert [call.args for call in effects.noted.call_args_list] == [("sub",), ("sub2",)]
    effects.reindex.assert_awaited_once_with("s")


def test_visibility_changes_between_project_and_move_frames(effects, monkeypatch):
    broadcast = session_visibility._broadcast_project_updated

    async def hide_after_project_frame(project_id):
        await broadcast(project_id)
        if project_id == "b":
            await Session.objects.filter(pk="s").aupdate(hidden=True)

    monkeypatch.setattr(session_visibility, "_broadcast_project_updated", hide_after_project_frame)
    queue()
    asyncio.run(session_rehome.run_pending_rehome_effects())
    assert [frame["type"] for frame in effects.sent] == ["session_updated", "project_updated", "project_updated"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", ["applied", "failed"])
async def test_real_watcher_first_releases_writer_while_control_is_pending(reply, provider_home, tmp_path, monkeypatch):
    from asgiref.sync import sync_to_async

    from tests.test_agent_hidden_broadcast_gate import _make_agent
    from tests.test_claude_rehome_watcher import append
    from tests.test_session_move_targets import project
    from twicc.agent.states import AgentState
    from twicc.core.enums import Provider
    from twicc.core.models import TimelineEvent, TimelineKind
    from twicc.core.services import session_move
    from twicc.providers import db_writer, state
    from twicc.providers.claude_code import session_move as adapter
    from twicc.providers.claude_code.agent import move_recovery
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.session_move import ProviderMoveResult

    source = await sync_to_async(project)(tmp_path / "source", trust=True, trust_imported=True)
    dest = await sync_to_async(project)(tmp_path / "destination", trust=True, trust_imported=True)
    watcher = ClaudeCodeSessionsWatcher()
    initial = watcher.projects_dir / source.pk / "observed.jsonl"
    final = watcher.projects_dir / dest.pk / initial.name
    final.parent.mkdir(parents=True, exist_ok=True)
    append(initial, source.directory)
    from twicc.agent import session_move_gate
    monkeypatch.setattr(session_move_gate, "_sessions", {})
    monkeypatch.setattr(session_move, "_operations", {})
    monkeypatch.setattr(move_recovery, "get_db_dir", lambda: tmp_path / "db")
    monkeypatch.setattr(state, "_states", {Provider.CLAUDE_CODE: state.ProviderState.RUNNING})
    monkeypatch.setattr(state, "read_synced_settings", lambda: {"disabledProviders": []})
    entered, release = asyncio.Event(), asyncio.Event()

    async def control(target, actual, **kwargs):
        assert actual is agent
        initial.rename(final)
        # Production process_path commits the transition, schedules effects and drains.
        await watcher.process_path(final)
        await asyncio.wait_for(session_move._witnesses["observed"].observed.wait(), 5)
        entered.set()
        await release.wait()
        return ProviderMoveResult(reply)

    monkeypatch.setattr(adapter, "move_session", control)
    manager = get_agent_manager_registry().get(Provider.CLAUDE_CODE)
    agent = _make_agent("observed")
    agent.provider = Provider.CLAUDE_CODE
    agent.state = AgentState.USER_TURN
    agent.project_id = source.pk
    agent.is_hybrid = False
    stop = AsyncMock()
    monkeypatch.setattr(agent, "interrupt_or_kill", stop)
    monkeypatch.setattr(agent, "note_interrupt_requested", AsyncMock())
    monkeypatch.setattr(manager, "_broadcast_info", AsyncMock())
    monkeypatch.setattr("twicc.agent.base_manager._cancel_auto_resume_on_stop", Mock())
    db_writer.start_db_writer()
    op = None
    try:
        await watcher.process_path(initial)
        monkeypatch.setitem(manager._agents, "observed", agent)
        preview = await session_move.preview_move("observed", dest.pk)
        op = session_move.start_move("owner", "watcher-first", preview, None)
        await asyncio.wait_for(entered.wait(), 5)
        # A second writer finishes before the provider replies. The pending
        # watcher effect holds neither the manager nor the DB lease.
        updated = await asyncio.wait_for(db_writer.run_under_db_write_lock(
            lambda: Project.objects.filter(pk=source.pk).aupdate(stale=False)), 2)
        assert updated == 1
        stop.assert_not_awaited()
        release.set()
        await asyncio.wait_for(op.task, 5)
        await asyncio.wait_for(session_rehome.wait_rehome_effects(), 5)
        assert await TimelineEvent.objects.filter(session_id="observed", kind=TimelineKind.SESSION_PROJECT_CHANGED
                                                 ).acount() == 1
        if reply == "applied":
            assert (op.phase, agent.project_id, agent.cwd) == ("succeeded", dest.pk, dest.directory)
            stop.assert_not_awaited()
        else:
            assert op.phase == "awaiting_observation"
            stop.assert_awaited_once()
    finally:
        release.set()
        if op:
            await op.task
        await session_rehome.wait_rehome_effects()
        watcher.stop_watcher()
        await watcher._drain_changes()
        await db_writer.stop_db_writer()


def test_waiting_mover_does_not_delay_other_session_idle_stop(effects, monkeypatch):
    from twicc.core.services import session_move

    async def scenario():
        entered, release, stopped = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def wait(*args):
            entered.set()
            await release.wait()

        async def stop(sid, *args):
            if sid == "other":
                stopped.set()

        monkeypatch.setattr(session_move, "observe_rehome", wait)
        effects.update.side_effect = lambda *args: "idle"
        effects.stop.side_effect = stop
        session_rehome._pending_rehomes.append(
            session_rehome.RehomeOutcome("s", "claude_code", "a", "b", (), False, object()))
        session_rehome.start_pending_rehome_effects()
        try:
            await asyncio.wait_for(entered.wait(), 2)
            session_rehome._pending_rehomes.append(
                session_rehome.RehomeOutcome("other", "claude_code", "a", "b", (), False))
            session_rehome.start_pending_rehome_effects()
            await asyncio.wait_for(stopped.wait(), .3)
        finally:
            release.set()
            await session_rehome.wait_rehome_effects()

    asyncio.run(scenario())
