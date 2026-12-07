"""The projectless project row, its folder column, and its trust setting."""

import asyncio
import os
import subprocess

import orjson
import pytest
from django.utils import timezone

from twicc import projects
from twicc.asgi import _get_project_display_name
from twicc.cli._session_payload import cli_session_payloads
from twicc.cli.settings._keys import HUMAN_ONLY_KEYS, classify_key
from twicc.core.models import Project, Session, SessionType
from twicc.core.serializers import serialize_project, serialize_session, slim_session
from twicc.paths import get_workspaces_path
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.projects import (
    ensure_project_directory,
    ensure_project_git_root,
    ensure_projectless_project_sync,
    register_project_db_only,
)
from twicc.synced_settings import SYNCED_SETTINGS_DEFAULTS
from twicc.workspaces import (
    add_project_to_workspaces,
    auto_add_project_to_workspaces,
    create_workspace_atomic,
    update_workspace_atomic,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("fresh_data_dir")]


@pytest.fixture(autouse=True)
def empty_project_caches(monkeypatch):
    monkeypatch.setattr(projects, "_project_directories", {})
    monkeypatch.setattr(projects, "_project_git_roots", {})


@pytest.fixture
def no_workspace_broadcast(monkeypatch):
    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr("twicc.workspaces._broadcast_after_write", _noop)
    monkeypatch.setattr("twicc.workspaces._broadcast_workspaces_updated", _noop)


@pytest.fixture
def folder() -> str:
    path = f"{projectless_root()}/k3x9q2"
    os.makedirs(path)
    return path


def _project_row() -> Project:
    return Project.objects.get(id=PROJECTLESS_PROJECT_ID)


def test_register_never_sets_directory():
    project, created, adopted = register_project_db_only(
        PROJECTLESS_PROJECT_ID, directory="/x", stale=True, worktree_of_id="-x",
    )
    assert created and not adopted
    row = _project_row()
    assert row.directory is None
    assert row.stale is False
    assert row.worktree_of_id is None
    assert project.directory is None

    # An existing row never adopts a directory either.
    _, created, adopted = register_project_db_only(PROJECTLESS_PROJECT_ID, directory="/x")
    assert not created and not adopted
    assert _project_row().directory is None


def test_ensure_projectless_project_sync_creates_the_row_once():
    first = ensure_projectless_project_sync()
    second = ensure_projectless_project_sync()
    assert first.id == second.id == PROJECTLESS_PROJECT_ID
    assert Project.objects.filter(id=PROJECTLESS_PROJECT_ID).count() == 1
    assert _project_row().directory is None


def test_ensure_project_directory_is_a_no_op(folder):
    ensure_projectless_project_sync()
    ensure_project_directory(PROJECTLESS_PROJECT_ID, folder)
    ensure_project_directory(PROJECTLESS_PROJECT_ID, f"{folder}/sub")
    assert _project_row().directory is None


def test_git_root_is_never_resolved(fresh_data_dir, folder):
    # The data dir, so the session folder, sits inside a git repository.
    subprocess.run(["git", "init", "-q", str(fresh_data_dir.parent)], check=True)
    ensure_projectless_project_sync()
    assert ensure_project_git_root(PROJECTLESS_PROJECT_ID, folder) is None
    assert ensure_project_git_root(PROJECTLESS_PROJECT_ID) is None
    assert _project_row().git_root is None


def test_workspace_refuses_projectless(no_workspace_broadcast):
    result = asyncio.run(create_workspace_atomic(name="Web", project_ids=["-a", PROJECTLESS_PROJECT_ID]))
    assert not result.success
    assert [(error.field, error.code) for error in result.errors] == [("--add-project", "projectless_project")]
    assert result.errors[0].message.ui_message["key"] == "backend.workspaces.projectless_project"

    created = asyncio.run(create_workspace_atomic(name="Web", auto_project_patterns=["/"]))
    assert created.success
    result = asyncio.run(update_workspace_atomic(created.workspace_id, add_projects=[PROJECTLESS_PROJECT_ID]))
    assert not result.success
    assert [(error.field, error.code) for error in result.errors] == [("--add-project", "projectless_project")]
    result = asyncio.run(update_workspace_atomic(created.workspace_id, remove_projects=[PROJECTLESS_PROJECT_ID]))
    assert not result.success
    assert [(error.field, error.code) for error in result.errors] == [("--remove-project", "projectless_project")]

    before = get_workspaces_path().read_bytes()
    asyncio.run(auto_add_project_to_workspaces(PROJECTLESS_PROJECT_ID, "/x"))
    asyncio.run(add_project_to_workspaces(PROJECTLESS_PROJECT_ID, [created.workspace_id]))
    assert get_workspaces_path().read_bytes() == before
    [workspace] = orjson.loads(before)["workspaces"]
    assert workspace["projectIds"] == []


def test_setting_default_and_human_only():
    assert SYNCED_SETTINGS_DEFAULTS["projectlessTrustByDefault"] is False
    assert "projectlessTrustByDefault" in HUMAN_ONLY_KEYS
    assert classify_key("projectlessTrustByDefault") == "human_only"


def test_serializers(folder):
    special = ensure_projectless_project_sync()
    at_root = Project.objects.create(id="-at-root", directory=projectless_root())
    ordinary = Project.objects.create(id="-srv-a", directory="/srv/a")

    assert serialize_project(special)["projectless"] is True
    assert serialize_project(special)["projectless_root"] is False
    assert serialize_project(at_root)["projectless"] is False
    assert serialize_project(at_root)["projectless_root"] is True
    assert serialize_project(ordinary)["projectless"] is False
    assert serialize_project(ordinary)["projectless_root"] is False

    session = Session.objects.create(
        id="s1", project=special, provider="claude_code", file_path="s1.jsonl", type=SessionType.SESSION,
        created_at=timezone.now(), user_message_count=1, cwd=folder, projectless_folder=folder,
    )
    other = Session.objects.create(
        id="s2", project=ordinary, provider="claude_code", file_path="s2.jsonl", type=SessionType.SESSION,
        created_at=timezone.now(), user_message_count=1, cwd="/srv/a",
    )
    assert serialize_session(session)["projectless_folder"] == folder
    assert slim_session(serialize_session(session))["projectless_folder"] == folder
    assert serialize_session(other)["projectless_folder"] is None

    payload, other_payload = cli_session_payloads([session, other])
    assert payload["project_directory"] == folder
    assert other_payload["project_directory"] == "/srv/a"


def test_backend_display_name():
    special = ensure_projectless_project_sync()
    assert _get_project_display_name(special) == "Projectless sessions"
    special.name = "Renamed"
    assert _get_project_display_name(special) == "Projectless sessions"
