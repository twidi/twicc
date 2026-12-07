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
from tests.test_ephemeral_lifecycle import Agent, Manager
from tests.test_projectless_creation import SESSION_ID, make_folder, payload, run
from twicc import backend_stop
from twicc.agent import ephemeral as ephemeral_runs
from twicc.agent.states import AgentState
from twicc.core.models import ProjectlessFolder
from twicc.core.services import projectless_folders as folders
from twicc.core.services import temporary_folder_cleanup as cleanup
from twicc.core.services import temporary_folders, trust
from twicc.core.services.session_creation import create_session_from_payload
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
    from twicc.providers.claude_code import sessions_watcher
    from twicc.providers.claude_code.agent import agent as module

    captured = []
    fake = SimpleNamespace(connect=AsyncMock(), query=AsyncMock())

    def client(*, options):
        captured.append(options)
        return fake

    monkeypatch.setattr(module, "ClaudeSDKClient", client)
    monkeypatch.setattr(module, "patch_client_for_logging", lambda client, *args, **kwargs: None)
    monkeypatch.setattr(module, "attach_elicitation_handler", lambda *args: None)
    monkeypatch.setattr(sessions_watcher, "get_watcher", lambda: SimpleNamespace(request_fast_poll=lambda: None))
    monkeypatch.setattr(trust, "project_is_untrusted", lambda project, directory=None: False)
    agent = module.ClaudeCodeAgent(
        "id", "project", cwd, AgentSettings(permission_mode="default"),
        AsyncMock(), AsyncMock(), AsyncMock(), ephemeral=ephemeral,
    )
    agent._resolve_and_create_work_dirs = AsyncMock(return_value=[])
    agent._seed_context_baseline = AsyncMock()
    agent._reconcile_context = AsyncMock()
    agent._run_message_loop = AsyncMock()

    async def scenario():
        await agent.start("prompt", AsyncMock(), resume=False)
        if agent._message_loop_task:
            await agent._message_loop_task

    asyncio.run(scenario())
    assert agent.error is None
    return captured[0].env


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
