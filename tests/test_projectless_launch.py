"""A projectless session runs in its session folder: launch, guards and tools.

The session directory of a projectless session is its session folder, never
``Project.directory`` (the projectless project has none). Design:
docs/plans/2026-12-05-projectless-sessions-design.md §4.2, §4.8.
No test starts Codex: the autouse fixture replaces the provider trust writers.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from twicc import asgi
from twicc.agent.exceptions import AgentStartError
from twicc.agent.system_prompt import build_dynamic_block, mutable_context_fields_for_session
from twicc.asgi import WSConsumer
from twicc.cli._drop_request.session_lookup import lookup_session
from twicc.core.enums import Provider
from twicc.core.models import Project, ProjectlessFolder, Session
from twicc.core.services import process_kill, session_update, trust
from twicc.core.services import projectless_folders as folders
from twicc.core.services.send_message import send_message_to_session_from_payload
from twicc.file_tree import validate_path
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.projects import ensure_projectless_project_sync
from twicc.providers import db_writer
from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
from twicc.providers.helpers import AgentSettings
from twicc.roots import allowed_base_dirs
from twicc.terminal import get_terminal_cwd

# The sessions are dated 2026-12-05: freeze the clock one day later so the content storage sees hot sessions.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("fresh_data_dir", "provider_home", "frozen_now"),
    pytest.mark.frozen_now_at(datetime(2026, 12, 6, tzinfo=UTC)),
]

SESSION_ID = "projectless-session"


@pytest.fixture(autouse=True)
def provider_writes(monkeypatch):
    """Record the provider trust writes; never start a Codex app-server."""
    writes = []

    def claude_write(path, trusted):
        writes.append((Provider.CLAUDE_CODE, path, trusted))

    async def codex_write(key, trusted):
        writes.append((Provider.CODEX, key, trusted))
        return True

    monkeypatch.setattr(trust, "_claude_write", claude_write)
    monkeypatch.setattr(trust, "_codex_write", codex_write)
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock(return_value=True))
    monkeypatch.setattr(trust, "_projection_locks", {})
    monkeypatch.setattr(folders, "get_channel_layer", lambda: None)
    return writes


@pytest.fixture
def folder():
    path = os.path.join(projectless_root(), "k3x9q2")
    os.makedirs(path)
    return path


@pytest.fixture
def session(folder):
    project = ensure_projectless_project_sync()
    ProjectlessFolder.objects.create(path=folder, trusted=False)
    return Session.objects.create(
        id=SESSION_ID, project=project, provider=Provider.CLAUDE_CODE, file_path="k3x9q2/s.jsonl",
        projectless_folder=folder, cwd=folder, created_at="2026-12-05T00:00:00Z",
    )


def run(coro_fn):
    """Run ``coro_fn()`` with a live DB writer, as the backend does."""
    async def wrapper():
        db_writer.start_db_writer()
        try:
            return await coro_fn()
        finally:
            await db_writer.stop_db_writer()

    return asyncio.run(wrapper())


def launching_manager(monkeypatch):
    """A Claude Code manager whose provider launch is a recorder."""
    manager = ClaudeCodeAgentManager()
    launch = AsyncMock(side_effect=lambda session_id, *args, **kwargs: session_id)
    monkeypatch.setattr(manager, "_start_agent_with_admission", launch)
    return manager, launch


def resume(manager, cwd, **kwargs):
    return manager._start_agent(
        SESSION_ID, PROJECTLESS_PROJECT_ID, cwd, "hi", resume=True, settings=AgentSettings(), **kwargs,
    )


class FakeManager:
    def __init__(self, *, live=False):
        self.sent = []
        self.live = live

    def get_agent_info(self, session_id):
        return object() if self.live else None

    def get_live_agent(self, session_id):
        return None

    async def send_to_session(self, session_id, project_id, cwd, *args, **kwargs):
        self.sent.append((session_id, project_id, cwd))
        return True


@pytest.fixture
def quiet_services(monkeypatch):
    """Neutral provider helpers, registry and side effects for the session services."""
    fake = FakeManager()
    helpers = SimpleNamespace(
        resolve_agent_settings=lambda settings: settings,
        enforce_agent_settings_consistency=lambda settings: settings,
        validate_title=lambda title: SimpleNamespace(error=None, title=title.strip()),
    )
    registry = MagicMock()
    registry.get.return_value = fake
    registry.kill_agent = AsyncMock(return_value=False)
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry", lambda: registry)
    monkeypatch.setattr("twicc.core.services.send_message.ensure_provider_running", lambda provider: None)
    monkeypatch.setattr("twicc.core.services.send_message.get_provider_helpers", lambda provider: helpers)
    monkeypatch.setattr(session_update, "ensure_provider_running", lambda provider: None)
    monkeypatch.setattr(session_update, "get_provider_helpers", lambda provider: helpers)
    monkeypatch.setattr(session_update, "get_channel_layer", lambda: None)
    monkeypatch.setattr("twicc.search.is_initialized", lambda: False)
    monkeypatch.setattr("twicc.terminal.kill_all_tmux_terminals", lambda *args, **kwargs: None)
    monkeypatch.setattr("twicc.title_auto_task.request_title_check", lambda *args, **kwargs: None)
    return fake


# --- resume ------------------------------------------------------------------


def test_resume_uses_folder(monkeypatch, session, folder):
    manager, launch = launching_manager(monkeypatch)

    # The caller's cwd is ignored on a resume: the row decides.
    assert run(lambda: manager.send_to_session(SESSION_ID, PROJECTLESS_PROJECT_ID, "/elsewhere", "hi", AgentSettings()))

    assert launch.await_args.args[:3] == (SESSION_ID, PROJECTLESS_PROJECT_ID, folder)


def test_send_service_uses_folder(session, folder, quiet_services):
    result = run(lambda: send_message_to_session_from_payload({"session_id": SESSION_ID, "text": "hi"}))

    assert result.success, result.errors
    assert quiet_services.sent == [(SESSION_ID, PROJECTLESS_PROJECT_ID, folder)]


def test_websocket_send_uses_folder(monkeypatch, session, folder):
    manager = FakeManager()
    helpers = SimpleNamespace(
        resolve_agent_settings=lambda settings: settings,
        enforce_agent_settings_consistency=lambda settings: settings,
    )

    async def run_directly(fn):
        return await fn()

    monkeypatch.setattr(asgi, "ensure_provider_running", lambda provider: None)
    monkeypatch.setattr(asgi, "get_provider_helpers", lambda provider: helpers)
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda provider: manager))
    monkeypatch.setattr(asgi, "run_under_db_write_lock", run_directly)
    consumer = WSConsumer()
    consumer.send_json = AsyncMock()
    consumer.channel_layer = SimpleNamespace(group_send=AsyncMock())

    async def scenario():
        await consumer._handle_send_message({
            "type": "send_message", "session_id": SESSION_ID, "project_id": PROJECTLESS_PROJECT_ID,
            "provider": "claude_code", "text": "hi", "request_id": "req-1",
        })
        while asgi._DETACHED_TASKS:
            await asyncio.gather(*list(asgi._DETACHED_TASKS), return_exceptions=True)

    asyncio.run(scenario())

    assert manager.sent == [(SESSION_ID, PROJECTLESS_PROJECT_ID, folder)]


def test_saved_content_uses_folder(monkeypatch, session, folder):
    manager = ClaudeCodeAgentManager()
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(manager, "send_to_session", send)

    assert run(lambda: manager._send_saved_content(SESSION_ID, {"text": "hi"}, "token"))

    assert send.await_args.args[:4] == (SESSION_ID, PROJECTLESS_PROJECT_ID, folder, "hi")


def test_hybrid_adoption_uses_folder(monkeypatch, session, folder):
    from twicc.providers.claude_code.agent.hybrid import tmux as hybrid_tmux

    Session.objects.filter(pk=SESSION_ID).update(hybrid=True)
    built = []

    class AdoptedAgent:
        def __init__(self, **kwargs):
            built.append(kwargs)

    monkeypatch.setattr(hybrid_tmux, "list_hybrid_sessions", lambda: [hybrid_tmux.HYBRID_SESSION_PREFIX + SESSION_ID])
    monkeypatch.setattr(hybrid_tmux, "pane_status", lambda session_id: (123, False))
    monkeypatch.setattr("twicc.providers.claude_code.agent.hybrid.agent.HybridClaudeAgent", AdoptedAgent)
    manager = ClaudeCodeAgentManager()
    manager._register_and_start = AsyncMock()

    asyncio.run(manager.adopt_running_hybrid_sessions())

    assert [(agent["project_id"], agent["cwd"]) for agent in built] == [(PROJECTLESS_PROJECT_ID, folder)]
    manager._register_and_start.assert_awaited_once()


# --- guards ------------------------------------------------------------------


def test_update_and_stop_accept_projectless(session, quiet_services):
    assert lookup_session(SESSION_ID).directory == session.projectless_folder

    for update, payload in (
        (session_update.update_session_title_from_payload, {"title": "Renamed"}),
        (session_update.update_session_archived_from_payload, {"archived": True}),
        (process_kill.kill_session_process_from_payload, {}),
    ):
        result = run(lambda update=update, payload=payload: update({"session_id": SESSION_ID, **payload}))
        assert result.success, (update.__name__, result.errors)

    session.refresh_from_db()
    assert (session.title, session.archived) == ("Renamed", True)


def test_settings_update_restarts_in_folder(session, folder, quiet_services):
    quiet_services.live = True

    result = run(lambda: session_update.update_session_settings_from_payload(
        {"session_id": SESSION_ID, "updates": {"effort": "high"}},
    ))

    assert result.success, result.errors
    assert quiet_services.sent == [(SESSION_ID, PROJECTLESS_PROJECT_ID, folder)]


# --- launch: folder, trust projection ------------------------------------------


def test_folder_recreated_before_launch(monkeypatch, session, folder):
    shutil.rmtree(folder)
    manager, launch = launching_manager(monkeypatch)

    assert run(lambda: resume(manager, folder)) == SESSION_ID

    assert os.path.isdir(folder)
    assert launch.await_args.args[2] == folder


def test_folder_recreated_before_a_send_to_a_live_agent(provider_writes, session, folder):
    # A live process keeps the folder path: the send re-creates the folder and projects its trust.
    shutil.rmtree(folder)

    run(lambda: ClaudeCodeAgentManager()._restore_session_folder(PROJECTLESS_PROJECT_ID, folder))

    assert os.path.isdir(folder)
    assert (Provider.CLAUDE_CODE, folder, False) in provider_writes


def test_folder_restore_ignores_other_projects(tmp_path):
    missing = os.path.join(projectless_root(), "zz9zz9")

    run(lambda: ClaudeCodeAgentManager()._restore_session_folder("-some-project", missing))

    assert not os.path.exists(missing)


@pytest.mark.parametrize("manager_class", ["claude", "codex"])
def test_send_to_session_restores_the_folder_first(monkeypatch, session, folder, manager_class):
    from twicc.providers.codex.agent.manager import CodexAgentManager

    manager = ClaudeCodeAgentManager() if manager_class == "claude" else CodexAgentManager()

    class Stop(Exception):
        pass

    restore = AsyncMock(side_effect=Stop)
    monkeypatch.setattr(manager, "_restore_session_folder", restore)

    with pytest.raises(Stop):
        run(lambda: manager.send_to_session(SESSION_ID, PROJECTLESS_PROJECT_ID, folder, "hi", AgentSettings()))

    restore.assert_awaited_once_with(PROJECTLESS_PROJECT_ID, folder)


def test_cron_cwd_in_subdirectory(monkeypatch, session, folder):
    subdirectory = os.path.join(folder, "sub")
    Session.objects.filter(pk=SESSION_ID).update(cwd=subdirectory)
    shutil.rmtree(folder)
    manager, launch = launching_manager(monkeypatch)

    with pytest.raises(AgentStartError) as caught:
        run(lambda: resume(manager, subdirectory, use_cron_cwd=True))

    assert caught.value.reason == "working_directory_missing"
    assert os.path.isdir(folder)
    assert not os.path.exists(subdirectory)
    launch.assert_not_awaited()


def test_no_folder_is_a_start_error(monkeypatch, session, folder):
    Session.objects.filter(pk=SESSION_ID).update(projectless_folder=None, cwd=None)
    shutil.rmtree(projectless_root())
    manager, launch = launching_manager(monkeypatch)

    with pytest.raises(AgentStartError) as caught:
        run(lambda: resume(manager, folder))

    assert caught.value.reason == "working_directory_missing"
    assert not os.path.exists(projectless_root())
    launch.assert_not_awaited()


def test_root_is_never_created_as_a_session_folder(monkeypatch, session):
    shutil.rmtree(projectless_root())
    manager, launch = launching_manager(monkeypatch)

    # A new session whose cwd is the root itself: the root is not a session folder.
    with pytest.raises(AgentStartError):
        run(lambda: manager._start_agent(
            "new", PROJECTLESS_PROJECT_ID, projectless_root(), "hi", resume=False, settings=AgentSettings(),
        ))

    assert not os.path.exists(projectless_root())
    assert not ProjectlessFolder.objects.filter(path=projectless_root()).exists()


def test_first_launch_projects_trust_once(monkeypatch, session, folder, provider_writes):
    manager, launch = launching_manager(monkeypatch)

    run(lambda: resume(manager, folder))
    row = ProjectlessFolder.objects.get(path=folder)
    assert provider_writes == [(Provider.CLAUDE_CODE, folder, False)]
    assert (row.projected_claude, row.projected_codex) == (True, False)

    run(lambda: resume(manager, folder))
    row.refresh_from_db()
    assert provider_writes == [(Provider.CLAUDE_CODE, folder, False)]
    assert (row.projected_claude, row.projected_codex) == (True, False)
    assert launch.await_count == 2


def test_ordinary_session_launch_never_projects(monkeypatch, tmp_path, provider_writes):
    directory = tmp_path / "work"
    directory.mkdir()
    Project.objects.create(id="-work", directory=str(directory))
    Session.objects.create(id=SESSION_ID, project_id="-work", provider=Provider.CLAUDE_CODE, file_path="s.jsonl")
    projected = AsyncMock()
    monkeypatch.setattr(folders, "ensure_folder_projected", projected)
    manager, launch = launching_manager(monkeypatch)

    run(lambda: manager._start_agent(SESSION_ID, "-work", str(directory), "hi", resume=True, settings=AgentSettings()))

    projected.assert_not_awaited()
    assert provider_writes == []
    assert launch.await_args.args[2] == str(directory)


def test_projection_waits_outside_the_db_write_lock(monkeypatch, session, folder):
    """A start that waits for the folder's projection lock never holds the DB write lock.

    ``set_folder_trust`` holds the projection lock and then waits for the DB
    write lock. A start holding the DB write lock while it waits for the
    projection lock would deadlock with it.
    """
    class WatchedLock(asyncio.Lock):
        def __init__(self):
            super().__init__()
            self.contended = asyncio.Event()

        async def acquire(self):
            if self.locked():
                self.contended.set()
            return await super().acquire()

    manager, launch = launching_manager(monkeypatch)

    async def scenario():
        lock = WatchedLock()
        trust._projection_locks[os.path.realpath(folder)] = lock
        await lock.acquire()
        starting = asyncio.create_task(resume(manager, folder))
        await asyncio.wait_for(lock.contended.wait(), 30)

        async def write():
            return True

        # What ``set_folder_trust`` does while it holds the projection lock.
        assert await asyncio.wait_for(db_writer.run_under_db_write_lock(write), 30)
        lock.release()
        return await asyncio.wait_for(starting, 30)

    assert run(scenario) == SESSION_ID
    launch.assert_awaited_once()


# --- tools ---------------------------------------------------------------------


def test_terminal_cwd_is_folder(session, folder):
    assert asyncio.run(get_terminal_cwd(session_id=SESSION_ID)) == (folder, False)


def test_terminal_cwd_prefers_git_directory(session, folder):
    git_directory = os.path.join(folder, "repo")
    os.makedirs(git_directory)
    Session.objects.filter(pk=SESSION_ID).update(git_directory=git_directory)

    assert asyncio.run(get_terminal_cwd(session_id=SESSION_ID)) == (git_directory, False)


def test_file_tree_allows_folder(session, folder, tmp_path):
    # The session runs in a subdirectory: the whole folder stays reachable.
    Session.objects.filter(pk=SESSION_ID).update(cwd=os.path.join(folder, "sub"))
    inside = os.path.join(folder, "notes")
    _, path, error = validate_path(PROJECTLESS_PROJECT_ID, inside, SESSION_ID)
    assert error is None
    assert path == inside

    other_directory = tmp_path / "other"
    other_directory.mkdir()
    Project.objects.create(id="-other", directory=str(other_directory))
    Session.objects.create(id="other", project_id="-other", provider=Provider.CLAUDE_CODE, file_path="o.jsonl")
    _, _, error = validate_path("-other", inside, "other")
    assert error is not None and error.status_code == 403


def test_base_dirs_take_the_folder_of_a_projectless_row_only(session, folder):
    """Only a row of the projectless project gives its session folder as a file root."""
    projectless_row = Session.objects.get(pk=SESSION_ID)
    assert folder in allowed_base_dirs(projectless_row.project, projectless_row)

    other = Project(id="-srv-a", directory="/srv/a")
    stray = Session(id="stray", project=other, projectless_folder=folder, cwd="/srv/a")
    assert allowed_base_dirs(other, stray) == ["/srv/a"]


def test_context_block_names_folder(session, folder):
    settings = AgentSettings(**{field: None for field in AgentSettings._fields})
    block = build_dynamic_block(
        provider="claude_code", project_id=PROJECTLESS_PROJECT_ID, resolved_settings=settings,
        session_id=SESSION_ID, projectless_folder=folder,
    )
    [line] = [line for line in block.splitlines() if line.startswith("- project:")]
    assert line == f"- project: projectless (name: Projectless sessions) — {folder}"

    # The per-turn reconciliation states the same value: no spurious re-injection.
    fields = asyncio.run(mutable_context_fields_for_session(SESSION_ID))
    assert fields["project"] == f"projectless (name: Projectless sessions) — {folder}"
