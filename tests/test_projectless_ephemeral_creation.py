"""Create an ephemeral projectless session: temporary folders, join refusals, run ends.

An ephemeral session without a folder to join gets a new temporary folder
(cases A and B). An agent's ephemeral session can run in an existing normal
folder (case C), which it never lists. No creation joins a temporary folder.
A failed start and each way an ephemeral agent leaves its manager schedule
the folder decision, without waiting for it.
Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.1, §4.2.
"""

from __future__ import annotations

import asyncio
import os
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from tests import test_projectless_creation as creation
from tests.agent_start_helpers import start_claude_agent
from tests.test_ephemeral_lifecycle import Agent, Manager
from tests.test_projectless_creation import SESSION_ID, make_folder, payload, run
from twicc import backend_stop, synced_settings
from twicc.agent import ephemeral as ephemeral_runs
from twicc.agent import ephemeral_results
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.core.models import Project, ProjectlessFolder
from twicc.core.services import projectless_folders as folders
from twicc.core.services import temporary_folder_cleanup as cleanup
from twicc.core.services import temporary_folders
from twicc.core.services.session_creation import create_session_from_drop_payload, create_session_from_payload
from twicc.paths import path_to_project_id
from twicc.pending_session_attributes import get_pending_session_attributes, set_pending_session_attributes
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.providers.helpers import AgentSettings

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("fresh_data_dir", "provider_home")]

# The fixtures of the projectless creation tests, the two autouse ones included.
provider_writes = creation.provider_writes
clean_stashes = creation.clean_stashes
manager = creation.manager

TEMPORARY_TEXT = "This run works in a temporary folder."
KEPT_TEXT = "This run works in a directory that belongs to other sessions or to the project."
# An agent creation carries a non-interactive mode and no question widget (the Codex payload).
AGENT_SETTINGS = {"permission_mode": "strict", "question_widget": False}


def ephemeral_payload(**extra):
    return payload(ephemeral=True, **extra)


def agent_payload(**extra):
    return payload(ephemeral=True, **AGENT_SETTINGS, **extra)


def error_of(result):
    assert not result.success
    return result.errors[0].field, result.errors[0].code


def capture_addendum(manager):
    """Make the fake manager record the system-prompt addendum of the creation."""
    seen = []

    def create(session_id, *args, **kwargs):
        seen.append(get_pending_session_attributes(session_id).system_prompt_addendum)
        return session_id

    manager.create_session.side_effect = create
    return seen


def list_existing(name="tmp001", run_id="other-run"):
    """List a folder (created on disk with a file) as temporary for ``run_id``."""
    path = os.path.join(projectless_root(), name)
    os.makedirs(path)
    Path(path, "notes.txt").write_text("run output")
    assert temporary_folders.list_folder(path, run_id=run_id)
    return path


class Gate:
    """Block a function that runs in a worker thread until ``open()``."""

    def __init__(self):
        self.entered = threading.Event()
        self._gate = threading.Event()

    def wrap(self, function):
        def blocked(*args, **kwargs):
            self.entered.set()
            self._gate.wait(30)
            return function(*args, **kwargs)

        return blocked

    def open(self):
        self._gate.set()

    async def wait_entered(self):
        assert await asyncio.to_thread(self.entered.wait, 10)


# --- creation -------------------------------------------------------------------------


def test_ui_ephemeral_projectless_creates_a_temporary_folder(manager, monkeypatch):
    projected = AsyncMock()
    monkeypatch.setattr("twicc.core.services.session_creation.ensure_folder_projected", projected)
    addenda = capture_addendum(manager)

    result = run(lambda: create_session_from_payload(ephemeral_payload(), allow_ephemeral=True))

    assert result.success, result.errors
    session_id, project_id, cwd = manager.create_session.await_args.args[:3]
    assert (session_id, project_id) == (SESSION_ID, PROJECTLESS_PROJECT_ID)
    assert manager.create_session.await_args.kwargs["ephemeral"] is True
    assert os.path.dirname(cwd) == projectless_root()
    assert os.path.isdir(cwd)
    assert temporary_folders.is_temporary(cwd)
    entry = temporary_folders.get_by_run(SESSION_ID)
    assert (entry.path, entry.live) == (cwd, True)
    assert ProjectlessFolder.objects.count() == 0
    projected.assert_not_awaited()
    assert TEMPORARY_TEXT in addenda[0]
    assert KEPT_TEXT not in addenda[0]


def test_case_c_never_lists_the_caller_folder(manager):
    path = make_folder()
    folders.ensure_folder_sync(path)
    addenda = capture_addendum(manager)

    async def scenario():
        result = await create_session_from_payload(
            agent_payload(projectless_folder=path), allow_ephemeral=True, agent_creation=True,
        )
        assert result.success, result.errors
        assert manager.create_session.await_args.args[2] == path
        assert not temporary_folders.is_temporary(path)
        assert temporary_folders.entries() == []

        cleanup.schedule_run_ended(SESSION_ID)
        assert not cleanup._tasks
        await cleanup.drain()

    run(scenario)
    assert os.path.isdir(path)
    assert ProjectlessFolder.objects.filter(path=path).exists()
    assert KEPT_TEXT in addenda[0]
    assert TEMPORARY_TEXT not in addenda[0]


def test_ui_ephemeral_with_a_folder_to_join_is_refused(manager):
    path = make_folder()

    result = run(lambda: create_session_from_payload(
        ephemeral_payload(projectless_folder=path), allow_ephemeral=True,
    ))

    assert error_of(result) == ("ephemeral", "ephemeral_join_unsupported")
    manager.create_session.assert_not_awaited()
    assert temporary_folders.entries() == []
    assert os.listdir(projectless_root()) == ["abc123"]


@pytest.mark.parametrize("target", ["folder", "inside"])
@pytest.mark.parametrize("kind", ["ephemeral", "normal"])
def test_creation_in_a_temporary_folder_is_refused(manager, kind, target):
    folder = list_existing()
    value = folder if target == "folder" else os.path.join(folder, "sub")
    if kind == "ephemeral":
        call = lambda: create_session_from_payload(  # noqa: E731
            agent_payload(projectless_folder=value), allow_ephemeral=True, agent_creation=True,
        )
    else:
        call = lambda: create_session_from_payload(payload(projectless_folder=value))  # noqa: E731

    result = run(call)

    assert error_of(result) == ("project_id", "projectless_folder_temporary")
    assert result.errors[0].message == f"Session folder {value!r} is temporary: no session can join it."
    manager.create_session.assert_not_awaited()
    assert ProjectlessFolder.objects.count() == 0
    assert [entry.path for entry in temporary_folders.entries()] == [folder]


def test_ephemeral_in_a_missing_folder_is_not_found(manager):
    path = os.path.join(projectless_root(), "zzz999")

    result = run(lambda: create_session_from_payload(
        agent_payload(projectless_folder=path), allow_ephemeral=True, agent_creation=True,
    ))

    assert error_of(result) == ("project_id", "projectless_folder_not_found")
    manager.create_session.assert_not_awaited()
    assert not os.path.exists(path)


def test_creation_refused_while_deleting(manager, monkeypatch):
    folder = list_existing(run_id="r")
    gate = Gate()
    monkeypatch.setattr(cleanup, "remove_folder_tree", gate.wrap(cleanup.remove_folder_tree))

    async def scenario():
        cleanup.schedule_run_ended("r")
        try:
            await gate.wait_entered()
            during = await create_session_from_payload(payload(projectless_folder=folder))
        finally:
            gate.open()
        await cleanup.drain()
        after = await create_session_from_payload(payload(projectless_folder=folder))
        return during, after

    during, after = run(scenario)

    assert error_of(during) == ("project_id", "projectless_folder_temporary")
    assert error_of(after) == ("project_id", "projectless_folder_not_found")
    assert not os.path.lexists(folder)
    manager.create_session.assert_not_awaited()


def test_refusal_of_a_non_string_folder(manager):
    list_existing()

    result = run(lambda: create_session_from_payload(payload(projectless_folder=123)))

    assert error_of(result) == ("project_id", "projectless_folder_not_found")
    manager.create_session.assert_not_awaited()


def test_folder_that_became_normal_accepts_a_join(manager):
    folder = list_existing(run_id="r")
    folders.ensure_folder_sync(folder)
    assert not temporary_folders.is_temporary(folder)

    result = run(lambda: create_session_from_payload(payload(projectless_folder=folder)))

    assert result.success, result.errors
    assert manager.create_session.await_args.args[2] == folder


def test_failed_start_deletes_the_temporary_folder(manager, monkeypatch):
    manager.create_session.side_effect = RuntimeError("boom")
    gate = Gate()
    monkeypatch.setattr(cleanup, "folder_used", gate.wrap(cleanup.folder_used))

    async def scenario():
        try:
            result = await create_session_from_payload(ephemeral_payload(), allow_ephemeral=True)
            folder = manager.create_session.await_args.args[2]
            # The refusal comes back while the decision still waits.
            assert os.path.isdir(folder)
            assert cleanup._tasks
            assert temporary_folders.get_by_run(SESSION_ID).live is False
        finally:
            gate.open()
        await cleanup.drain()
        return result, folder

    result, folder = run(scenario)

    assert error_of(result) == ("session", "manager_busy")
    assert not os.path.lexists(folder)
    assert temporary_folders.entries() == []


def test_failed_normal_creation_schedules_nothing(manager, monkeypatch):
    manager.create_session.side_effect = RuntimeError("boom")
    scheduled = Mock()
    monkeypatch.setattr(cleanup, "schedule_run_ended", scheduled)

    result = run(lambda: create_session_from_payload(payload()))

    assert error_of(result) == ("session", "manager_busy")
    scheduled.assert_not_called()


def test_conflict_keeps_the_existing_folder(manager, monkeypatch):
    path = make_folder()
    Path(path, "keep.txt").write_text("keep")
    monkeypatch.setattr("twicc.core.services.session_creation.reserve_session_folder", lambda: path)
    scheduled = Mock()
    monkeypatch.setattr(cleanup, "schedule_run_ended", scheduled)

    result = run(lambda: create_session_from_payload(ephemeral_payload(), allow_ephemeral=True))

    assert error_of(result) == ("project_id", "projectless_folder_conflict")
    assert Path(path, "keep.txt").read_text() == "keep"
    assert temporary_folders.entries() == []
    manager.create_session.assert_not_awaited()
    scheduled.assert_not_called()


def test_cancel_after_registration_keeps_the_run_live(manager, monkeypatch):
    scheduled = Mock()
    monkeypatch.setattr(cleanup, "schedule_run_ended", scheduled)

    async def scenario():
        started = asyncio.Event()

        async def create(session_id, *args, **kwargs):
            ephemeral_runs.mark_registered(session_id)
            started.set()
            await asyncio.Event().wait()

        manager.create_session.side_effect = create
        task = asyncio.create_task(create_session_from_payload(ephemeral_payload(), allow_ephemeral=True))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(scenario)

    scheduled.assert_not_called()
    assert temporary_folders.get_by_run(SESSION_ID).live is True


# --- agent manager ----------------------------------------------------------------------


@pytest.mark.parametrize("listed", [True, False])
def test_start_skips_projection_in_a_temporary_folder(monkeypatch, listed):
    folder = list_existing() if listed else make_folder()
    projected = AsyncMock()
    monkeypatch.setattr(folders, "ensure_folder_projected", projected)
    agent_manager = Manager()
    agent_manager._check_launch_directory = AsyncMock()
    agent_manager._start_agent_with_admission = AsyncMock(return_value="started")

    result = run(lambda: agent_manager._start_agent(
        "draft", PROJECTLESS_PROJECT_ID, folder, "prompt", False, settings=AgentSettings(),
    ))

    assert result == "started"
    if listed:
        projected.assert_not_awaited()
    else:
        projected.assert_awaited_once()


@pytest.mark.parametrize("listed", [True, False])
def test_restore_skips_a_missing_temporary_folder(monkeypatch, listed):
    """A send's restore never re-creates nor projects a listed folder (it may be under deletion)."""
    if listed:
        folder = list_existing()
        os.remove(os.path.join(folder, "notes.txt"))
    else:
        folder = make_folder()
    os.rmdir(folder)
    projected = AsyncMock()
    monkeypatch.setattr(folders, "ensure_folder_projected", projected)

    run(lambda: Manager()._restore_session_folder(PROJECTLESS_PROJECT_ID, folder))

    if listed:
        assert not os.path.exists(folder)
        projected.assert_not_awaited()
    else:
        assert os.path.isdir(folder)
        projected.assert_awaited_once()


def test_backend_stop_defers_the_decision_of_a_dead_agent():
    """A backend stop can kill the provider before TwiCC sets ``kill_reason="shutdown"``."""
    folder = list_existing(run_id="draft")
    agent_manager = Manager()
    agent_manager.notify_session_bound = AsyncMock()
    agent_manager._ensure_timeout_monitor_running = Mock()
    agent_manager._broadcast_info = AsyncMock()
    set_pending_session_attributes("draft", ephemeral=True)

    async def scenario():
        with patch("channels.layers.get_channel_layer", return_value=Mock(group_send=AsyncMock())):
            sid = await agent_manager._start_agent(
                "draft", "p", folder, "prompt", False, settings=AgentSettings(), ephemeral=True,
            )
            backend_stop.mark_backend_stop_requested()
            await agent_manager.kill_agent(sid, reason="manual")
        assert not agent_manager._agents
        assert not cleanup._tasks
        await cleanup.drain()

    run(scenario)

    assert temporary_folders.get_by_run("draft").live is False
    assert os.path.isdir(folder)
    ephemeral_runs.clear()


def test_failed_creation_during_a_backend_stop_starts_no_decision(manager):
    manager.create_session.side_effect = RuntimeError("boom")

    async def scenario():
        backend_stop.mark_backend_stop_requested()
        result = await create_session_from_payload(ephemeral_payload(), allow_ephemeral=True)
        assert not cleanup._tasks
        return result

    result = run(scenario)

    assert error_of(result) == ("session", "manager_busy")
    folder = manager.create_session.await_args.args[2]
    assert temporary_folders.get_by_run(SESSION_ID).live is False
    assert os.path.isdir(folder)


class FailingAgent(Agent):
    async def start(self, text, callback, **kwargs):
        raise RuntimeError("start")


class FailingManager(Manager):
    async def _create_agent(self, session_id, project_id, cwd, *, settings, **kwargs):
        return FailingAgent("canonical", project_id, cwd, settings, ephemeral=kwargs.get("ephemeral", False))


@pytest.mark.parametrize("way", ["manual", "ephemeral_done", "start_failure", "shutdown"])
def test_dead_ephemeral_agent_schedules_run_end(monkeypatch, way):
    folder = list_existing(run_id="draft")
    gate = Gate()
    monkeypatch.setattr(cleanup, "folder_used", gate.wrap(cleanup.folder_used))
    scheduled = Mock(side_effect=cleanup.schedule_run_ended)
    monkeypatch.setattr(cleanup, "schedule_run_ended", scheduled)
    agent_manager = FailingManager() if way == "start_failure" else Manager()
    agent_manager.notify_session_bound = AsyncMock()
    agent_manager._ensure_timeout_monitor_running = Mock()
    agent_manager._broadcast_info = AsyncMock()
    set_pending_session_attributes("draft", ephemeral=True)
    layer = Mock(group_send=AsyncMock())

    async def scenario():
        try:
            with patch("channels.layers.get_channel_layer", return_value=layer):
                if way == "start_failure":
                    with pytest.raises(RuntimeError, match="start"):
                        await agent_manager._start_agent(
                            "draft", "p", folder, "prompt", False, settings=AgentSettings(), ephemeral=True,
                        )
                else:
                    sid = await agent_manager._start_agent(
                        "draft", "p", folder, "prompt", False, settings=AgentSettings(), ephemeral=True,
                    )
                    agent = agent_manager._agents[sid]
                    if way == "manual":
                        await agent_manager.kill_agent(sid, reason="manual")
                    elif way == "ephemeral_done":
                        agent._set_state(AgentState.USER_TURN)
                        await agent_manager._on_state_change(agent)
                        await asyncio.sleep(0)
                        await asyncio.gather(*agent_manager._ephemeral_cleanup_tasks)
                    else:
                        await agent_manager.shutdown(timeout=1)
                    assert agent.state == AgentState.DEAD
            assert not agent_manager._agents
            frames = [call.args[1]["data"] for call in layer.group_send.call_args_list]
            results = [frame for frame in frames if frame["type"] == "ephemeral_result"]
            if way in ("manual", "ephemeral_done"):
                assert len(results) == 1
            # The kill and the frame never wait for the decision.
            assert os.path.isdir(folder)
            assert bool(cleanup._tasks) is (way != "shutdown")
        finally:
            gate.open()
        await cleanup.drain()

    run(scenario)

    scheduled.assert_called_once_with("draft", shutdown=way == "shutdown")
    if way == "shutdown":
        assert os.path.isdir(folder)
        assert temporary_folders.get_by_run("draft").live is False
    else:
        assert not os.path.lexists(folder)
        assert temporary_folders.entries() == []
    ephemeral_runs.clear()


# --- Claude Code environment --------------------------------------------------------------


def claude_env(monkeypatch, cwd, *, ephemeral):
    """Start a Claude Code agent with a fake SDK client and return the env of its options."""
    return start_claude_agent(monkeypatch, cwd, ephemeral=ephemeral).options.env


@pytest.mark.parametrize("case", ["temporary", "normal_folder", "project_ephemeral", "project"])
def test_claude_temporary_folder_run_disables_auto_memory(monkeypatch, tmp_path, case):
    if case == "temporary":
        cwd = list_existing()
    elif case == "normal_folder":
        cwd = make_folder()
    else:
        cwd = str(tmp_path)
    env = claude_env(monkeypatch, cwd, ephemeral=case != "project")

    if case == "temporary":
        assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    else:
        assert "CLAUDE_CODE_DISABLE_AUTO_MEMORY" not in env


# --- agent creation: server rules (task 5) ----------------------------------------------------


def claude_payload(**extra):
    return payload(ephemeral=True, provider=Provider.CLAUDE_CODE.value, **extra)


def drop(data):
    return run(lambda: create_session_from_drop_payload(data))


def set_synced(**values):
    synced_settings.write_synced_settings({**synced_settings.read_synced_settings(), **values})


def sent_settings(manager):
    return manager.create_session.await_args.kwargs["settings"]


OPTION_FLAGS = {
    "hidden": ({"hidden": True}, "--hidden"),
    "mute_on_user_turn": ({"mute_on_user_turn": True}, "--mute-on-user-turn"),
    "tree_detached": ({"tree_detached": True}, "--tree-detached"),
    "title": ({"title": "A title"}, "--title"),
    "annotations": ({"annotations": {"k": "v"}}, "--annotation"),
}


@pytest.mark.parametrize("option", list(OPTION_FLAGS))
def test_agent_ephemeral_refuses_unsupported_options(manager, option):
    extra, flag = OPTION_FLAGS[option]

    result = drop(agent_payload(**extra))

    assert error_of(result) == (option, "ephemeral_option_unsupported")
    message = result.errors[0].message
    assert message == f"--ephemeral cannot be combined with {flag}."
    assert message.ui_message == {"key": "backend.sessions.ephemeral_option_unsupported", "params": {"option": flag}}
    manager.create_session.assert_not_awaited()
    assert temporary_folders.entries() == []


def test_agent_ephemeral_accepts_empty_options(manager):
    result = drop(agent_payload(hidden=False, mute_on_user_turn=False, tree_detached=False, annotations={}))

    assert result.success, result.errors


def test_ui_ephemeral_keeps_its_options(manager):
    """The rules of agent creation never apply to the interface."""
    result = run(lambda: create_session_from_payload(ephemeral_payload(title="A title"), allow_ephemeral=True))

    assert result.success, result.errors
    assert "agent_created" not in manager.create_session.await_args.kwargs


def test_agent_ephemeral_requires_non_interactive_mode(manager):
    # One id per creation: a refused ephemeral id stays read-only.
    interactive = drop(claude_payload(session_id="interactive", permission_mode="default", question_widget=False))
    widget = drop(claude_payload(session_id="widget", permission_mode="dontAsk", question_widget=True))

    assert error_of(interactive) == ("--permission-mode", "hidden_requires_non_interactive")
    assert interactive.errors[0].message.ui_message["key"] == "backend.ephemeral.permission_mode"
    assert interactive.errors[0].message.startswith("--ephemeral requires a non-interactive permission_mode.")
    assert error_of(widget) == ("--question-widget", "hidden_incompatible_with_question_widget")
    assert widget.errors[0].message.ui_message["key"] == "backend.ephemeral.question_widget"
    assert widget.errors[0].message.startswith("--ephemeral is incompatible with question_widget=True.")
    manager.create_session.assert_not_awaited()

    accepted = drop(claude_payload(permission_mode="dontAsk"))

    assert accepted.success, accepted.errors
    assert sent_settings(manager).question_widget is False
    assert manager.create_session.await_args.kwargs["agent_created"] is True


@pytest.mark.parametrize("untrusted_default", ["default", "dontAsk"],
                         ids=["untrusted_default_interactive", "untrusted_default_dont_ask"])
def test_agent_ephemeral_clamps_then_checks(manager, tmp_path, untrusted_default):
    directory = tmp_path / "project"
    directory.mkdir()
    project_id = path_to_project_id(str(directory))
    Project.objects.create(id=project_id, directory=str(directory))
    set_synced(claudeCodeDefaultUntrustedPermissionMode=untrusted_default)

    result = drop(claude_payload(project_id=project_id, permission_mode="bypassPermissions", question_widget=False))

    if untrusted_default == "default":
        assert error_of(result) == ("--permission-mode", "hidden_requires_non_interactive")
        manager.create_session.assert_not_awaited()
    else:
        assert result.success, result.errors
        assert sent_settings(manager).permission_mode == "dontAsk"


@pytest.mark.parametrize("trust_by_default", [False, True])
def test_agent_ephemeral_temporary_folder_uses_the_global_setting(manager, trust_by_default):
    set_synced(projectlessTrustByDefault=trust_by_default, claudeCodeDefaultUntrustedPermissionMode="dontAsk")

    result = drop(claude_payload(permission_mode="bypassPermissions", question_widget=False))

    assert result.success, result.errors
    assert temporary_folders.is_temporary(manager.create_session.await_args.args[2])
    assert sent_settings(manager).permission_mode == ("bypassPermissions" if trust_by_default else "dontAsk")


@pytest.mark.parametrize("trusted", [False, True])
def test_agent_ephemeral_joined_folder_uses_its_decision(manager, trusted):
    path = make_folder()
    folders.ensure_folder_sync(path)
    ProjectlessFolder.objects.filter(path=path).update(trusted=trusted)
    set_synced(projectlessTrustByDefault=not trusted, claudeCodeDefaultUntrustedPermissionMode="dontAsk")

    result = drop(claude_payload(projectless_folder=path, permission_mode="bypassPermissions", question_widget=False))

    assert result.success, result.errors
    assert sent_settings(manager).permission_mode == ("bypassPermissions" if trusted else "dontAsk")


def test_agent_ephemeral_case_b_lists_and_deletes_the_folder(manager):
    async def scenario():
        result = await create_session_from_drop_payload(agent_payload())
        assert result.success, result.errors
        folder = manager.create_session.await_args.args[2]
        assert manager.create_session.await_args.kwargs["ephemeral"] is True
        entry = temporary_folders.get_by_run(SESSION_ID)
        assert (entry.path, entry.live) == (folder, True)
        cleanup.schedule_run_ended(SESSION_ID)
        await cleanup.drain()
        return folder

    folder = run(scenario)

    assert not os.path.lexists(folder)
    assert temporary_folders.entries() == []


def test_agent_ephemeral_unregistered_directory_is_refused(manager, tmp_path):
    directory = str(tmp_path / "unregistered")
    os.makedirs(directory)
    project_id = path_to_project_id(directory)

    result = drop(agent_payload(project_id=project_id, directory=directory))

    assert error_of(result) == ("project_id", "ephemeral_project_unregistered")
    assert result.errors[0].message == (
        f"{directory!r} is not a registered project. An ephemeral session never registers one."
    )
    assert result.errors[0].message.ui_message["key"] == "backend.sessions.ephemeral_project_unregistered"
    assert not Project.objects.filter(pk=project_id).exists()
    manager.create_session.assert_not_awaited()


def test_agent_ephemeral_registered_directory_is_accepted(manager, tmp_path):
    directory = str(tmp_path / "registered")
    os.makedirs(directory)
    project_id = path_to_project_id(directory)
    Project.objects.create(id=project_id, directory=directory)

    result = drop(agent_payload(project_id=project_id, directory=directory))

    assert result.success, result.errors
    assert manager.create_session.await_args.args[2] == directory


def test_ephemeral_refusal_order_on_the_server(manager, tmp_path):
    """The worktree refusal comes before the project checks: the CLI gives the same code (task 8)."""
    directory = str(tmp_path / "unregistered")
    os.makedirs(directory)

    result = drop(agent_payload(project_id=path_to_project_id(directory), directory=directory,
                                worktree_branch="b", worktree_path=str(tmp_path / "wt")))

    assert error_of(result) == ("ephemeral", "ephemeral_worktree_unsupported")
    manager.create_session.assert_not_awaited()


@pytest.mark.parametrize("case", ["spawner", "hybrid", "worktree", "codex_goal"])
def test_agent_ephemeral_kept_refusals(manager, case):
    extra, code = {
        "spawner": ({"spawned_by_session_id": "parent"}, "ephemeral_spawn_unsupported"),
        "hybrid": ({"hybrid": True}, "ephemeral_hybrid_conflict"),
        "worktree": ({"worktree_branch": "feature"}, "ephemeral_worktree_unsupported"),
        "codex_goal": ({"text": "/goal x"}, "ephemeral_command_unsupported"),
    }[case]

    result = drop(agent_payload(**extra))

    assert error_of(result) == ("ephemeral", code)
    manager.create_session.assert_not_awaited()


def test_agent_ephemeral_reserves_an_agent_created_admission(manager):
    seen = []

    def create(session_id, *args, **kwargs):
        seen.append((kwargs["ephemeral_admission"].agent_created, ephemeral_results.state(session_id),
                     ephemeral_runs.pending_snapshot()))
        return "canonical-id"

    manager.create_session.side_effect = create

    result = drop(agent_payload())

    assert result.success, result.errors
    assert result.session_id == "canonical-id"
    assert seen == [(True, "live", [])]
    assert ephemeral_results.state("canonical-id") == "live"
    assert ephemeral_results.run_info("canonical-id") == (Provider.CODEX.value, PROJECTLESS_PROJECT_ID)


@pytest.mark.parametrize("error", [RuntimeError, ValueError, asyncio.CancelledError])
def test_forget_on_any_start_exception(manager, error):
    seen = []

    def create(session_id, *args, **kwargs):
        seen.append(ephemeral_results.state(session_id))
        raise error("boom")

    manager.create_session.side_effect = create

    if error is RuntimeError:
        result = drop(agent_payload())
        assert error_of(result) == ("session", "manager_busy")
    else:
        with pytest.raises(error):
            drop(agent_payload())

    assert seen == ["live"]
    assert ephemeral_results.state(SESSION_ID) is None


def test_start_failure_forgets_the_result(monkeypatch):
    """The run end records an error at the start-failure site, then the creation fails: nothing stays."""

    class StartManager(FailingManager):
        async def _create_agent(self, session_id, project_id, cwd, *, settings, **kwargs):
            return FailingAgent("canonical", project_id, cwd, settings, ephemeral=kwargs.get("ephemeral", False),
                                agent_created=kwargs.get("agent_created", False))

        async def create_session(self, session_id, project_id, cwd, text, *, settings, ephemeral=False,
                                 ephemeral_admission=None, agent_created=False, **kwargs):
            async with self._lock:
                return await self._start_agent(
                    session_id, project_id, cwd, text, False, settings=settings, ephemeral=ephemeral,
                    ephemeral_admission=ephemeral_admission, agent_created=agent_created,
                    report_start_failure=not ephemeral,
                )

    agent_manager = StartManager()
    agent_manager._ensure_timeout_monitor_running = Mock()
    agent_manager._broadcast_info = AsyncMock()
    recorded = Mock(side_effect=ephemeral_results.record)
    monkeypatch.setattr(ephemeral_results, "record", recorded)
    monkeypatch.setattr("twicc.core.services.session_creation.ensure_provider_running", lambda provider: None)
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry",
                        lambda: SimpleNamespace(get=lambda provider: agent_manager))

    with patch("channels.layers.get_channel_layer", return_value=Mock(group_send=AsyncMock())):
        result = drop(agent_payload())

    assert error_of(result) == ("session", "manager_busy")
    assert recorded.call_args.args[:2] == (SESSION_ID, "error")
    assert ephemeral_results.state(SESSION_ID) is None
    assert ephemeral_results.state("canonical") is None
    run(cleanup.drain)


def test_start_that_outlives_its_result_entry_is_stopped(manager):
    """A provider stop forgets the live entry while the start waits: the run must not stay unreachable."""
    manager.kill_agent = AsyncMock(return_value=True)

    def create(session_id, *args, **kwargs):
        ephemeral_results.forget_provider(Provider.CODEX.value)
        return "canonical-id"

    manager.create_session.side_effect = create

    result = drop(agent_payload())

    assert error_of(result) == ("session", "agent_start_failed")
    assert result.errors[0].message.ui_message["key"] == "backend.agent.ephemeralStartFailed"
    manager.kill_agent.assert_awaited_once_with("canonical-id", reason="startup-failed")
    assert ephemeral_results.state(SESSION_ID) is None
    assert ephemeral_results.state("canonical-id") is None


def test_folder_reservation_reads_the_db_through_sync_to_async(manager, monkeypatch):
    """The reservation runs two ORM queries: it runs where ``sync_to_async`` runs, not in the default executor."""
    from asgiref.sync import sync_to_async

    from twicc.core.services import session_creation

    real_reserve = session_creation.reserve_session_folder
    threads = []

    def reserve():
        threads.append(threading.current_thread())
        return real_reserve()

    monkeypatch.setattr(session_creation, "reserve_session_folder", reserve)

    async def scenario():
        probe = await sync_to_async(threading.current_thread)()
        return probe, await create_session_from_payload(ephemeral_payload(), allow_ephemeral=True)

    probe, result = run(scenario)

    assert result.success
    assert threads == [probe]
