"""Create a projectless session in a new or an existing session folder.

The creation service reserves a new folder, or checks a joined one, runs
every validation, then creates the folder and its trust row just before the
first stash. A refused creation leaves no folder, no row and no stash.
Design: docs/plans/2026-12-05-projectless-sessions-design.md §4.2, §4.4.
No test starts Codex: the autouse fixture replaces the provider trust writers.
"""

from __future__ import annotations

import asyncio
import os
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from twicc import asgi
from twicc.agent import ephemeral as ephemeral_runs
from twicc.asgi import WSConsumer
from twicc.core.enums import Provider
from twicc.core.models import Project, ProjectlessFolder
from twicc.core.services import projectless_folders as folders
from twicc.core.services import trust
from twicc.core.services.session_creation import SessionCreationResult, create_session_from_payload
from twicc.paths import path_to_project_id
from twicc.pending_agent_settings import pop_pending_agent_settings
from twicc.pending_session_attributes import get_pending_session_attributes, pop_pending_session_attributes
from twicc.pending_titles import pop_pending_title
from twicc.project_agent_defaults import resolve_project_agent_defaults, resolve_project_default_provider
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.projects import ensure_projectless_project_sync
from twicc.providers import db_writer

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("fresh_data_dir", "provider_home")]

SESSION_ID = "projectless-new"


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


@pytest.fixture(autouse=True)
def clean_stashes():
    ephemeral_runs.clear()
    yield
    for session_id in (SESSION_ID,):
        pop_pending_title(session_id)
        pop_pending_agent_settings(session_id)
        pop_pending_session_attributes(session_id)
    ephemeral_runs.clear()


@pytest.fixture
def manager(monkeypatch):
    """The agent manager of the creation: a recorder."""
    fake = SimpleNamespace(create_session=AsyncMock(side_effect=lambda session_id, *args, **kwargs: session_id))
    monkeypatch.setattr("twicc.core.services.session_creation.ensure_provider_running", lambda provider: None)
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry",
                        lambda: SimpleNamespace(get=lambda provider: fake))
    return fake


def run(coro_fn):
    """Run ``coro_fn()`` with a live DB writer, as the backend does."""
    async def wrapper():
        db_writer.start_db_writer()
        try:
            return await coro_fn()
        finally:
            await db_writer.stop_db_writer()

    return asyncio.run(wrapper())


def payload(**extra):
    return {
        "session_id": SESSION_ID, "project_id": PROJECTLESS_PROJECT_ID, "provider": Provider.CODEX.value,
        "text": "Work", "layout": {}, **extra,
    }


def create(data, **kwargs):
    return run(lambda: create_session_from_payload(data, **kwargs))


def make_folder(name="abc123"):
    path = os.path.join(projectless_root(), name)
    os.makedirs(path)
    return path


def root_children():
    root = projectless_root()
    return sorted(os.listdir(root)) if os.path.isdir(root) else []


def assert_nothing_created(manager):
    manager.create_session.assert_not_awaited()
    assert ProjectlessFolder.objects.count() == 0
    assert pop_pending_title(SESSION_ID) is None
    assert pop_pending_agent_settings(SESSION_ID) is None
    assert get_pending_session_attributes(SESSION_ID) is None


def test_new_folder(manager):
    result = create(payload())

    assert result.success, result.errors
    assert result.project_id == PROJECTLESS_PROJECT_ID
    session_id, project_id, cwd = manager.create_session.await_args.args[:3]
    assert (session_id, project_id) == (SESSION_ID, PROJECTLESS_PROJECT_ID)
    assert os.path.dirname(cwd) == projectless_root()
    assert re.fullmatch(r"[a-z0-9]{6}", os.path.basename(cwd))
    assert os.path.isdir(cwd)
    assert root_children() == [os.path.basename(cwd)]
    folder = ProjectlessFolder.objects.get(path=cwd)
    # Projected for the provider of the new session only.
    assert (folder.projected_codex, folder.projected_claude) == (True, False)
    assert get_pending_session_attributes(SESSION_ID).projectless_folder == cwd
    assert Project.objects.filter(pk=PROJECTLESS_PROJECT_ID).exists()


def test_join_folder(manager):
    path = make_folder()

    result = create(payload(projectless_folder=path))

    assert result.success, result.errors
    assert manager.create_session.await_args.args[2] == path
    assert root_children() == ["abc123"]
    assert ProjectlessFolder.objects.get(path=path).projected_codex is True
    assert get_pending_session_attributes(SESSION_ID).projectless_folder == path


def test_ws_frame_forwards_folder(monkeypatch):
    path = make_folder()
    service = AsyncMock(return_value=SessionCreationResult(True, SESSION_ID, "codex", PROJECTLESS_PROJECT_ID, None))
    helpers = SimpleNamespace(
        resolve_agent_settings=lambda settings: settings,
        enforce_agent_settings_consistency=lambda settings: settings,
    )
    monkeypatch.setattr(asgi, "create_session_from_payload", service)
    monkeypatch.setattr(asgi, "ensure_provider_running", lambda provider: None)
    monkeypatch.setattr(asgi, "get_provider_helpers", lambda provider: helpers)
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda provider: None))
    consumer = WSConsumer()
    consumer.send_json = AsyncMock()
    consumer.channel_layer = SimpleNamespace(group_send=AsyncMock())

    async def scenario():
        await consumer._handle_send_message({
            "type": "send_message", "session_id": SESSION_ID, "project_id": PROJECTLESS_PROJECT_ID,
            "provider": "codex", "text": "hi", "request_id": "req-1", "projectless_folder": path,
        })
        while asgi._DETACHED_TASKS:
            await asyncio.gather(*list(asgi._DETACHED_TASKS), return_exceptions=True)

    asyncio.run(scenario())

    service.assert_awaited_once()
    sent = service.await_args.args[0]
    assert (sent["project_id"], sent["projectless_folder"]) == (PROJECTLESS_PROJECT_ID, path)
    assert all(call.args[0].get("type") != "error" for call in consumer.send_json.await_args_list)


def test_join_missing_folder_refused(manager):
    path = os.path.join(projectless_root(), "zzz999")

    result = create(payload(projectless_folder=path))

    assert not result.success
    assert (result.errors[0].field, result.errors[0].code) == ("project_id", "projectless_folder_not_found")
    assert not os.path.exists(path)
    assert_nothing_created(manager)


@pytest.mark.parametrize("target", ["root", "subdirectory", "lookalike", "not a string"])
def test_join_root_or_subdirectory_refused(manager, fresh_data_dir, target):
    sub = os.path.join(make_folder(), "sub")
    os.makedirs(sub)
    lookalike = os.path.join(str(fresh_data_dir), "projectless-old", "abc123")
    os.makedirs(lookalike)
    value = {"root": projectless_root(), "subdirectory": sub, "lookalike": lookalike, "not a string": 12}[target]

    result = create(payload(projectless_folder=value))

    assert not result.success
    assert (result.errors[0].field, result.errors[0].code) == ("project_id", "projectless_folder_not_found")
    assert root_children() == ["abc123"]
    assert_nothing_created(manager)


@pytest.mark.parametrize("extra", [{"worktree_branch": "feature"}, {"worktree_path": "/tmp/worktree"}])
def test_worktree_keys_refused(manager, extra):
    result = create(payload(**extra))

    assert not result.success
    assert (result.errors[0].field, result.errors[0].code) == ("project_id", "invalid_project")
    assert root_children() == []
    assert_nothing_created(manager)


def test_refused_creation_leaves_nothing(manager):
    result = create(payload(title="   "))

    assert not result.success
    assert result.errors[0].code == "invalid_title"
    assert root_children() == []
    assert_nothing_created(manager)


def test_reserved_folder_conflict_keeps_the_existing_folder(manager, monkeypatch):
    """A reserved name taken on disk meanwhile is refused; the existing folder stays as it was."""
    path = make_folder()
    with open(os.path.join(path, "keep.txt"), "w") as file:
        file.write("keep")
    monkeypatch.setattr("twicc.core.services.session_creation.reserve_session_folder", lambda: path)

    result = create(payload())

    assert not result.success
    assert (result.errors[0].field, result.errors[0].code) == ("project_id", "projectless_folder_conflict")
    with open(os.path.join(path, "keep.txt")) as file:
        assert file.read() == "keep"
    assert root_children() == ["abc123"]
    assert_nothing_created(manager)


def test_folder_reservation_reads_the_db_through_sync_to_async(manager, monkeypatch):
    """The reservation runs ORM queries: it runs where ``sync_to_async`` runs, not on the event loop."""
    import threading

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
        return probe, await create_session_from_payload(payload())

    probe, result = run(scenario)

    assert result.success, result.errors
    assert threads == [probe]


@pytest.mark.parametrize("inside", [False, True])
def test_directory_hint_inside_root_refused(manager, inside):
    directory = os.path.join(projectless_root(), "x") if inside else projectless_root()
    project_id = path_to_project_id(directory)

    result = create(payload(project_id=project_id, directory=directory))

    assert not result.success
    assert (result.errors[0].field, result.errors[0].code) == ("project_id", "invalid_project")
    assert not Project.objects.filter(pk=project_id).exists()
    manager.create_session.assert_not_awaited()


def test_ignores_projectless_defaults(fresh_data_dir):
    """A new projectless session resolves the general defaults.

    Defaults stored on the projectless project (an older version accepted them)
    are ignored, and a project at the data dir, a path ancestor of every session
    folder, gives nothing either.
    """
    project = ensure_projectless_project_sync()
    project.default_provider = Provider.CLAUDE_CODE.value
    project.default_agent_settings = {"codex": {"selected_model": "projectless-model"}}
    project.save(update_fields=["default_provider", "default_agent_settings"])
    Project.objects.create(
        id=path_to_project_id(str(fresh_data_dir)), directory=str(fresh_data_dir),
        default_provider=Provider.CODEX.value,
        default_agent_settings={"codex": {"selected_model": "ancestor-model", "effort": "low"}},
    )
    folder = make_folder()

    for directory in (None, folder):
        assert resolve_project_default_provider(PROJECTLESS_PROJECT_ID, directory=directory) is None
        assert resolve_project_agent_defaults(PROJECTLESS_PROJECT_ID, "codex", directory=directory) == {}


def test_ignores_projectless_defaults_without_a_row(fresh_data_dir):
    """Before the projectless row exists, a session folder still inherits nothing by path."""
    Project.objects.create(
        id=path_to_project_id(str(fresh_data_dir)), directory=str(fresh_data_dir),
        default_provider=Provider.CODEX.value,
        default_agent_settings={"codex": {"selected_model": "ancestor-model"}},
    )
    folder = make_folder()

    assert not Project.objects.filter(pk=PROJECTLESS_PROJECT_ID).exists()
    assert resolve_project_default_provider(PROJECTLESS_PROJECT_ID, directory=folder) is None
    assert resolve_project_agent_defaults(PROJECTLESS_PROJECT_ID, "codex", directory=folder) == {}


# --- the retired ``ephemeral`` key (docs/plans/2026-12-07-remove-ephemeral-sessions-design.md D3) ---


def record_reservations(monkeypatch):
    """Record each creation claim and each folder reservation the creation makes."""
    from twicc.core.services import session_creation

    claims, reserved = [], []
    real_reserve = ephemeral_runs.reserve
    real_folder = session_creation.reserve_session_folder

    def reserve(*args, **kwargs):
        claims.append(args[0])
        return real_reserve(*args, **kwargs)

    def reserve_folder():
        reserved.append(True)
        return real_folder()

    monkeypatch.setattr(ephemeral_runs, "reserve", reserve)
    monkeypatch.setattr(session_creation, "reserve_session_folder", reserve_folder)
    return claims, reserved


def test_drop_create_with_ephemeral_is_refused_before_any_reservation(manager, monkeypatch):
    from twicc.cli._drop_request.validation import EPHEMERAL_REMOVED_MESSAGE
    from twicc.core.models import Session
    from twicc.core.services.session_creation import create_session_from_drop_payload

    claims, reserved = record_reservations(monkeypatch)

    result = run(lambda: create_session_from_drop_payload(payload(ephemeral=True)))

    assert not result.success
    error = result.errors[0]
    assert (error.field, error.code, error.message) == ("ephemeral", "ephemeral_removed", EPHEMERAL_REMOVED_MESSAGE)
    assert error.message.ui_message == {"key": "backend.sessions.ephemeral_removed", "params": {}}
    assert (claims, reserved) == ([], [])
    assert ephemeral_runs._claims == {}
    assert root_children() == []
    assert not Session.objects.filter(pk=SESSION_ID).exists()
    assert_nothing_created(manager)


def test_ws_ephemeral_send_is_refused_before_any_reservation(monkeypatch):
    claims, reserved = record_reservations(monkeypatch)
    service = AsyncMock()
    monkeypatch.setattr(asgi, "create_session_from_payload", service)
    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr(asgi, "get_session_provider_and_project_id", lookup)
    consumer = WSConsumer()
    consumer.send_json = AsyncMock()

    async def scenario():
        await consumer._handle_send_message({
            "type": "send_message", "session_id": SESSION_ID, "project_id": PROJECTLESS_PROJECT_ID,
            "provider": "codex", "text": "hi", "request_id": "req-1", "ephemeral": True,
        })
        while asgi._DETACHED_TASKS:
            await asyncio.gather(*list(asgi._DETACHED_TASKS), return_exceptions=True)

    asyncio.run(scenario())

    consumer.send_json.assert_awaited_once()
    frame = asgi._ws_ui_messages(consumer.send_json.await_args.args[0])
    assert frame["type"] == "error"
    assert frame["code"] == "ephemeral_removed"
    assert (frame["session_id"], frame["request_id"]) == (SESSION_ID, "req-1")
    assert frame["ui_message"]["key"] == "backend.sessions.ephemeral_removed"
    assert (claims, reserved) == ([], [])
    lookup.assert_not_awaited()
    service.assert_not_awaited()
    assert ephemeral_runs._claims == {}
    assert get_pending_session_attributes(SESSION_ID) is None
    assert root_children() == []


@pytest.mark.parametrize("value", [False, None, 0, ""])
def test_falsy_ephemeral_is_ignored(manager, value):
    from twicc.core.services.session_creation import create_session_from_drop_payload

    result = run(lambda: create_session_from_drop_payload(payload(ephemeral=value)))

    assert result.success, result.errors
    cwd = manager.create_session.await_args.args[2]
    assert ProjectlessFolder.objects.filter(path=cwd).exists()
    assert get_pending_session_attributes(SESSION_ID).projectless_folder == cwd
    assert "ephemeral" not in manager.create_session.await_args.kwargs


def test_ws_falsy_ephemeral_send_reaches_normal_creation(monkeypatch):
    """A WS ``send_message`` with ``"ephemeral": False`` for a draft id is a normal creation."""
    claims, _reserved = record_reservations(monkeypatch)
    service = AsyncMock(return_value=SessionCreationResult(True, SESSION_ID, "codex", PROJECTLESS_PROJECT_ID, None))
    helpers = SimpleNamespace(
        resolve_agent_settings=lambda settings: settings,
        enforce_agent_settings_consistency=lambda settings: settings,
    )
    monkeypatch.setattr(asgi, "create_session_from_payload", service)
    monkeypatch.setattr(asgi, "get_session_provider_and_project_id", AsyncMock(return_value=None))
    monkeypatch.setattr(asgi, "ensure_provider_running", lambda provider: None)
    monkeypatch.setattr(asgi, "get_provider_helpers", lambda provider: helpers)
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda provider: None))
    consumer = WSConsumer()
    consumer.send_json = AsyncMock()
    consumer.channel_layer = SimpleNamespace(group_send=AsyncMock())

    async def scenario():
        await consumer._handle_send_message({
            "type": "send_message", "session_id": SESSION_ID, "project_id": PROJECTLESS_PROJECT_ID,
            "provider": "codex", "text": "hi", "request_id": "req-1", "ephemeral": False,
        })
        while asgi._DETACHED_TASKS:
            await asyncio.gather(*list(asgi._DETACHED_TASKS), return_exceptions=True)

    asyncio.run(scenario())

    assert claims == [SESSION_ID]
    service.assert_awaited_once()
    assert service.await_args.args[0]["session_id"] == SESSION_ID
    assert all(call.args[0].get("type") != "error" for call in consumer.send_json.await_args_list)
