"""Projectless refusals and payloads on the HTTP, drop-request and WebSocket surfaces.

- No project is created at or inside the projectless root.
- The projectless project accepts its agent defaults only.
- The bootstrap gives the root; the home data gives the trusted folders.
- The folder trust of a projectless session: read and decided by a human.
- A project at the root itself is read-only: no message, no new session, no move.

Design: docs/plans/2026-12-05-projectless-sessions-design.md §4.2–§4.6.
No test starts Codex: the autouse fixture replaces the provider trust writers.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from asgiref.sync import async_to_sync
from django.test import RequestFactory

from twicc import asgi, projects, views
from twicc.asgi import WSConsumer
from twicc.core.enums import Provider
from twicc.core.models import Project, ProjectlessFolder, Session
from twicc.core.services import projectless_folders as folders
from twicc.core.services import trust
from twicc.core.services.project_mutation import (
    create_project_from_payload,
    update_project_agent_settings_from_payload,
    update_project_from_payload,
)
from twicc.core.services.send_message import send_message_to_session_from_payload
from twicc.core.services.session_creation import create_session_from_payload
from twicc.core.services.session_move_targets import (
    MoveProjectRegistrations,
    MoveTargetError,
    move_targets,
    require_move_target,
)
from twicc.core.services.worktree_creation import adopt_existing_worktree, create_worktree_from_source
from twicc.paths import get_workspaces_path, path_to_project_id
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.projects import ensure_projectless_project_sync

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("fresh_data_dir", "provider_home")]

PROJECTLESS_DIRECTORY_KEY = "backend.projects.projectless_directory"


@pytest.fixture(autouse=True)
def provider_writes(monkeypatch):
    """Never start a Codex app-server; never touch the real provider files."""
    monkeypatch.setattr(trust, "_claude_write", lambda path, trusted: None)
    monkeypatch.setattr(trust, "_codex_write", AsyncMock(return_value=True))
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock(return_value=True))
    monkeypatch.setattr(trust, "_projection_locks", {})
    monkeypatch.setattr(folders, "get_channel_layer", lambda: None)


@pytest.fixture(autouse=True)
def db_writer_lock(monkeypatch):
    """Let ``run_under_db_write_lock`` run without the DB writer task."""
    monkeypatch.setattr("twicc.providers.db_writer._db_write_lock", asyncio.Lock())
    monkeypatch.setattr("twicc.providers.db_writer._db_writer_stop_event", asyncio.Event())


@pytest.fixture(autouse=True)
def empty_project_caches(monkeypatch):
    monkeypatch.setattr(projects, "_project_directories", {})
    monkeypatch.setattr(projects, "_project_git_roots", {})


@pytest.fixture
def provider_settings(monkeypatch):
    monkeypatch.setattr("twicc.providers.state.read_synced_settings", lambda: {"disabledProviders": []})


@pytest.fixture
def root():
    path = projectless_root()
    os.makedirs(path, exist_ok=True)
    return path


@pytest.fixture
def folder(root):
    path = os.path.join(root, "k3x9q2")
    os.makedirs(path)
    return path


@pytest.fixture
def projectless_session(folder):
    project = ensure_projectless_project_sync()
    ProjectlessFolder.objects.create(path=folder, trusted=False)
    return Session.objects.create(
        id="pl-session", project=project, provider=Provider.CLAUDE_CODE, file_path="k3x9q2/s.jsonl",
        projectless_folder=folder, cwd=folder,
    )


@pytest.fixture
def root_project(root):
    return Project.objects.create(id=path_to_project_id(root), directory=root)


@pytest.fixture
def root_session(root_project):
    return Session.objects.create(
        id="root-session", project=root_project, provider=Provider.CODEX, file_path="rollout.jsonl",
    )


def ui_key(response):
    return orjson.loads(response.content)["ui_message"]["key"]


def post(data):
    return RequestFactory().post("/", data=orjson.dumps(data), content_type="application/json")


def put(data):
    return RequestFactory().put("/", data=orjson.dumps(data), content_type="application/json")


def inside_root(kind):
    root = projectless_root()
    return {"root": root, "folder": os.path.join(root, "abc123"), "deep": os.path.join(root, "abc123", "sub")}[kind]


def init_repo(directory):
    subprocess.run(["git", "init", "-q", directory], check=True)
    subprocess.run(
        ["git", "-C", directory, "-c", "user.name=Test", "-c", "user.email=test@example.com",
         "commit", "-q", "--allow-empty", "-m", "Initial commit"],
        check=True,
    )


# --- project creation is refused at or inside the root ------------------------


@pytest.mark.parametrize("kind", ["root", "folder", "deep"])
@pytest.mark.parametrize("exists", [True, False])
def test_rest_project_creation_refused(kind, exists):
    directory = inside_root(kind)
    if exists:
        os.makedirs(directory, exist_ok=True)

    response = async_to_sync(views.project_list)(post({"directory": directory, "create_directory": True}))

    assert response.status_code == 400
    assert ui_key(response) == PROJECTLESS_DIRECTORY_KEY
    assert os.path.exists(directory) is exists
    assert not Project.objects.exists()


@pytest.mark.parametrize("kind", ["root", "folder", "deep"])
def test_drop_project_creation_refused(kind):
    directory = inside_root(kind)
    os.makedirs(directory, exist_ok=True)

    result = async_to_sync(create_project_from_payload)({"directory": directory})

    assert not result.success
    error = result.errors[0]
    assert (error.field, error.code) == ("DIRECTORY", "projectless_directory")
    assert error.message.ui_message["key"] == PROJECTLESS_DIRECTORY_KEY
    assert not Project.objects.exists()


@pytest.mark.parametrize("kind", ["root", "folder", "deep"])
def test_worktree_creation_refused(tmp_path, kind):
    repo = tmp_path / "repo"
    init_repo(str(repo))
    source = Project.objects.create(id=path_to_project_id(str(repo)), directory=str(repo))
    target = inside_root(kind)

    created = async_to_sync(create_worktree_from_source)(source_project_id=source.id, path=target, branch="feature")
    adopted = async_to_sync(adopt_existing_worktree)(source_project_id=source.id, path=target)

    for result in (created, adopted):
        assert not result.success
        assert (result.errors[0].field, result.errors[0].code) == ("worktree_path", "projectless_directory")
    assert not os.path.exists(target)
    assert list(Project.objects.values_list("id", flat=True)) == [source.id]


@pytest.mark.parametrize("kind", ["root", "folder", "deep"])
def test_move_registration_refused(root, kind):
    directory = inside_root(kind)
    os.makedirs(directory, exist_ok=True)
    registrations = MoveProjectRegistrations("-source", Provider.CODEX)

    with pytest.raises(MoveTargetError, match="invalid_target"):
        registrations.destination(directory)


# --- the projectless project accepts its agent defaults only -------------------


@pytest.mark.parametrize("field,value", [
    ("name", "Mine"), ("color", "#ff0000"), ("archived", True), ("worktree_directory", "/tmp/x"),
    ("default_layout_id", "single-pane"), ("browser_urls", []),
])
def test_put_refuses_other_fields(field, value):
    ensure_projectless_project_sync()

    response = async_to_sync(views.project_detail)(put({field: value}), PROJECTLESS_PROJECT_ID)

    assert response.status_code == 400
    assert ui_key(response) == "backend.projects.projectless_read_only"
    project = Project.objects.get(pk=PROJECTLESS_PROJECT_ID)
    assert (project.name, project.color, project.archived, project.worktree_directory,
            project.default_layout_id, project.browser_urls) == (None, None, False, None, None, [])


def test_put_accepts_agent_defaults():
    ensure_projectless_project_sync()
    defaults = {"codex": {"selected_model": "gpt-5"}}

    response = async_to_sync(views.project_detail)(
        put({"default_provider": "codex", "default_agent_settings": defaults}), PROJECTLESS_PROJECT_ID,
    )

    assert response.status_code == 200, response.content
    project = Project.objects.get(pk=PROJECTLESS_PROJECT_ID)
    assert (project.default_provider, project.default_agent_settings) == ("codex", defaults)


def test_patch_archive_refused():
    ensure_projectless_project_sync()
    request = RequestFactory().patch("/", data=b'{"archived": true}', content_type="application/json")

    response = async_to_sync(views.project_detail)(request, PROJECTLESS_PROJECT_ID)

    assert response.status_code == 400
    assert ui_key(response) == "backend.projects.projectless_read_only"
    assert Project.objects.get(pk=PROJECTLESS_PROJECT_ID).archived is False


@pytest.mark.parametrize("payload", [
    {"archived": True}, {"name": "Mine"}, {"color": "#ff0000"}, {"default_provider": "codex"},
])
def test_drop_request_update_refused(payload):
    """The server refuses a forged drop request as the CLI does: nothing changes."""
    ensure_projectless_project_sync()

    result = asyncio.run(update_project_from_payload({"project_id": PROJECTLESS_PROJECT_ID, **payload}))

    assert not result.success
    assert [(error.field, error.code) for error in result.errors] == [("PROJECT", "projectless_project")]
    assert result.errors[0].message.ui_message["key"] == "backend.projects.projectless_read_only"
    project = Project.objects.get(pk=PROJECTLESS_PROJECT_ID)
    assert (project.name, project.color, project.archived, project.default_provider) == (None, None, False, None)


def test_drop_request_settings_refused():
    ensure_projectless_project_sync()

    result = asyncio.run(update_project_agent_settings_from_payload({
        "project_id": PROJECTLESS_PROJECT_ID, "provider": "codex", "updates": {"selected_model": "gpt-5"},
    }))

    assert not result.success
    assert [(error.field, error.code) for error in result.errors] == [("PROJECT", "projectless_project")]
    assert Project.objects.get(pk=PROJECTLESS_PROJECT_ID).default_agent_settings in (None, {})


# --- payloads -------------------------------------------------------------------


def test_bootstrap_gives_the_root(monkeypatch):
    monkeypatch.setattr("twicc.tts.config.get_env_secret", lambda key: None)

    response = async_to_sync(views.bootstrap)(RequestFactory().get("/api/bootstrap/"))

    assert response.status_code == 200
    assert orjson.loads(response.content)["projectless_root"] == projectless_root()


def test_home_data_gives_the_trusted_folders(root):
    trusted = os.path.join(root, "aaaaaa")
    ProjectlessFolder.objects.create(path=trusted, trusted=True)
    ProjectlessFolder.objects.create(path=os.path.join(root, "bbbbbb"), trusted=False)

    response = async_to_sync(views.home_data)(RequestFactory().get("/api/home/"))

    assert orjson.loads(response.content)["projectless"] == {"trusted_folders": [trusted]}


# --- folder trust ------------------------------------------------------------------


def test_folder_trust_get(projectless_session, folder):
    request = RequestFactory().get("/", {"session_id": projectless_session.id})

    response = async_to_sync(views.projectless_folder_trust)(request)

    assert response.status_code == 200
    assert orjson.loads(response.content) == {"path": folder, "trusted": False, "session_count": 1}


@pytest.mark.asyncio
async def test_folder_trust_post_answers_before_the_projection(monkeypatch, projectless_session, folder):
    gate = asyncio.Event()
    written = []

    async def codex_write(key, trusted):
        await gate.wait()
        written.append((key, trusted))
        return True

    monkeypatch.setattr(trust, "_codex_write", codex_write)

    response = await views.projectless_folder_trust(post({"session_id": projectless_session.id, "trusted": True}))

    assert response.status_code == 200
    assert orjson.loads(response.content) == {"path": folder, "trusted": True, "session_count": 1}
    row = await ProjectlessFolder.objects.aget(path=folder)
    assert (row.trusted, row.projected_codex) == (True, False)
    assert written == []

    gate.set()
    await asyncio.gather(*trust._projection_tasks)

    row = await ProjectlessFolder.objects.aget(path=folder)
    assert (row.projected_claude, row.projected_codex) == (True, True)
    assert written == [(os.path.realpath(folder), True)]


@pytest.mark.parametrize("case", ["unknown", "ordinary", "no folder", "missing id"])
def test_folder_trust_not_found(tmp_path, folder, case):
    project = ensure_projectless_project_sync()
    session_id = {"unknown": "nope", "ordinary": "ordinary", "no folder": "no-folder", "missing id": None}[case]
    if case == "ordinary":
        other = Project.objects.create(id="-other", directory=str(tmp_path))
        Session.objects.create(id="ordinary", project=other, provider=Provider.CODEX, projectless_folder=folder)
    elif case == "no folder":
        Session.objects.create(id="no-folder", project=project, provider=Provider.CODEX)
    query = {} if session_id is None else {"session_id": session_id}

    get_response = async_to_sync(views.projectless_folder_trust)(RequestFactory().get("/", query))
    post_response = async_to_sync(views.projectless_folder_trust)(post({**query, "trusted": True}))

    assert (get_response.status_code, post_response.status_code) == (404, 404)
    assert not ProjectlessFolder.objects.filter(trusted=True).exists()


@pytest.mark.parametrize("trusted", [None, "yes", 1])
def test_folder_trust_post_needs_a_boolean(projectless_session, trusted):
    response = async_to_sync(views.projectless_folder_trust)(
        post({"session_id": projectless_session.id, "trusted": trusted}),
    )

    assert response.status_code == 400
    assert ProjectlessFolder.objects.get().trusted is False


# --- workspaces ---------------------------------------------------------------------


def test_websocket_workspace_write_drops_projectless():
    consumer = WSConsumer()
    consumer.channel_layer = SimpleNamespace(group_send=AsyncMock())
    workspaces = [
        {"id": "w1", "name": "One", "projectIds": ["-a", PROJECTLESS_PROJECT_ID, "-b"]},
        {"id": "w2", "name": "Two", "projectIds": [PROJECTLESS_PROJECT_ID]},
        {"id": "w3", "name": "Three"},
    ]

    async_to_sync(consumer._handle_update_workspaces)({"type": "update_workspaces", "workspaces": workspaces})

    expected = [
        {"id": "w1", "name": "One", "projectIds": ["-a", "-b"]},
        {"id": "w2", "name": "Two", "projectIds": []},
        {"id": "w3", "name": "Three"},
    ]
    assert orjson.loads(get_workspaces_path().read_bytes())["workspaces"] == expected
    frame = consumer.channel_layer.group_send.await_args.args[1]
    assert frame["data"] == {"type": "workspaces_updated", "workspaces": expected}


# --- a project at the root itself is read-only -----------------------------------------


def test_root_project_refuses_a_message(root_session):
    result = asyncio.run(send_message_to_session_from_payload({"session_id": root_session.id, "text": "hi"}))

    assert not result.success
    assert result.errors[0].code == "project_read_only"
    assert result.errors[0].message.ui_message["key"] == "backend.sessions.project_read_only"


@pytest.mark.parametrize("new", [False, True])
def test_root_project_refuses_a_websocket_message(monkeypatch, root_project, root_session, new):
    manager = SimpleNamespace(send_to_session=AsyncMock(), create_session=AsyncMock(), get_agent_info=lambda sid: None)
    helpers = SimpleNamespace(
        resolve_agent_settings=lambda settings: settings,
        enforce_agent_settings_consistency=lambda settings: settings,
    )
    service = AsyncMock()
    monkeypatch.setattr(asgi, "create_session_from_payload", service)
    monkeypatch.setattr(asgi, "ensure_provider_running", lambda provider: None)
    monkeypatch.setattr(asgi, "get_provider_helpers", lambda provider: helpers)
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda provider: manager))
    consumer = WSConsumer()
    consumer.send_json = AsyncMock()
    consumer.channel_layer = SimpleNamespace(group_send=AsyncMock())

    async def scenario():
        await consumer._handle_send_message({
            "type": "send_message", "session_id": "brand-new" if new else root_session.id,
            "project_id": root_project.id, "provider": "codex", "text": "hi", "request_id": "req-1",
        })
        while asgi._DETACHED_TASKS:
            await asyncio.gather(*list(asgi._DETACHED_TASKS), return_exceptions=True)

    asyncio.run(scenario())

    frames = [call.args[0] for call in consumer.send_json.await_args_list]
    errors = [frame for frame in frames if frame.get("type") == "error"]
    assert [frame["code"] for frame in errors] == ["project_read_only"]
    assert errors[0]["message"].ui_message["key"] == "backend.sessions.project_read_only"
    manager.send_to_session.assert_not_awaited()
    service.assert_not_awaited()


def test_projectless_session_without_folder_websocket_message(monkeypatch):
    """A projectless session with no folder answers its own message, not "project not found"."""
    project = ensure_projectless_project_sync()
    Session.objects.create(id="pl-no-folder", project=project, provider=Provider.CODEX, file_path="r.jsonl")
    manager = SimpleNamespace(send_to_session=AsyncMock(), create_session=AsyncMock(), get_agent_info=lambda sid: None)
    helpers = SimpleNamespace(
        resolve_agent_settings=lambda settings: settings,
        enforce_agent_settings_consistency=lambda settings: settings,
    )
    monkeypatch.setattr(asgi, "ensure_provider_running", lambda provider: None)
    monkeypatch.setattr(asgi, "get_provider_helpers", lambda provider: helpers)
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda provider: manager))
    consumer = WSConsumer()
    consumer.send_json = AsyncMock()
    consumer.channel_layer = SimpleNamespace(group_send=AsyncMock())

    async def scenario():
        await consumer._handle_send_message({
            "type": "send_message", "session_id": "pl-no-folder", "project_id": PROJECTLESS_PROJECT_ID,
            "provider": "codex", "text": "hi", "request_id": "req-1",
        })
        while asgi._DETACHED_TASKS:
            await asyncio.gather(*list(asgi._DETACHED_TASKS), return_exceptions=True)

    asyncio.run(scenario())

    frames = [call.args[0] for call in consumer.send_json.await_args_list]
    errors = [frame for frame in frames if frame.get("type") == "error"]
    assert [frame["code"] for frame in errors] == ["no_session_folder"]
    assert errors[0]["message"].ui_message["key"] == "backend.sessions.no_session_folder"
    manager.send_to_session.assert_not_awaited()


def test_root_project_refuses_a_creation(monkeypatch, root_project):
    manager = SimpleNamespace(create_session=AsyncMock())
    monkeypatch.setattr("twicc.core.services.session_creation.ensure_provider_running", lambda provider: None)
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry",
                        lambda: SimpleNamespace(get=lambda provider: manager))

    result = asyncio.run(create_session_from_payload({
        "session_id": "root-new", "project_id": root_project.id, "provider": "codex", "text": "go", "layout": {},
    }))

    assert not result.success
    assert (result.errors[0].field, result.errors[0].code) == ("project_id", "project_read_only")
    manager.create_session.assert_not_awaited()


def test_root_project_is_not_a_move_target(tmp_path, provider_settings, root_project):
    ensure_projectless_project_sync()
    source_directory = tmp_path / "source"
    source_directory.mkdir()
    source = Project.objects.create(id=path_to_project_id(str(source_directory)), directory=str(source_directory))
    other_directory = tmp_path / "other"
    other_directory.mkdir()
    other = Project.objects.create(id=path_to_project_id(str(other_directory)), directory=str(other_directory))
    session = Session.objects.create(pk="saved", project=source, file_path="rollout.jsonl", provider=Provider.CODEX)

    targets = asyncio.run(move_targets(session.pk))

    assert targets.target_ids == (other.id,)
    for target_id in (root_project.id, PROJECTLESS_PROJECT_ID):
        with pytest.raises(MoveTargetError, match="invalid_target"):
            asyncio.run(require_move_target(session.pk, source.id, target_id))


def test_root_project_trust_decision_refused(root_project):
    response = async_to_sync(views.project_trust_decide)(post({"trusted": True}), root_project.id)

    assert response.status_code == 400
    assert orjson.loads(response.content)["error"] == "projectless_project"
    assert Project.objects.get(pk=root_project.id).trust is None

