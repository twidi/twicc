"""Every trust read of a projectless session answers the decision of its session folder.

The projectless project has no directory: its trust is the decision of the
session folder that contains the session directory
(``trust.project_is_untrusted(project_id, directory=...)``). A site that holds
an agent passes the agent cwd; a site with no agent reads the folder from the
session row. Slash commands of a projectless session are global only.
Design: docs/plans/2026-12-05-projectless-sessions-design.md §4.3, §4.6.
No test starts Codex: the autouse fixture replaces the provider trust writers.
"""

from __future__ import annotations

import ast
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from asgiref.sync import async_to_sync
from django.test import RequestFactory

from twicc import synced_settings, views
from twicc.cli._drop_request.bootstrap_local import load_local_bootstrap
from twicc.cli._drop_request.session_lookup import lookup_session
from twicc.cli._drop_request.settings_resolution import prepare_settings
from twicc.core.enums import Provider
from twicc.core.models import Command, ProjectlessFolder, Session
from twicc.core.services import projectless_folders as folders, trust
from twicc.core.services.attachments import target as attachment_target
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.projects import ensure_projectless_project_sync
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
from twicc.providers.claude_code.ws import _clamp_setmode_permissions_for_trust
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.helpers import AgentSettings

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("fresh_data_dir", "provider_home")]

SESSION_ID = "projectless-session"
SOURCE_ROOT = Path(__file__).resolve().parent.parent / "src" / "twicc"


@pytest.fixture(autouse=True)
def quiet_trust(monkeypatch):
    """Never write provider trust files, never start a Codex app-server."""
    monkeypatch.setattr(trust, "_claude_write", lambda directory, trusted: None)
    monkeypatch.setattr(trust, "_claude_clear", lambda directory: None)
    monkeypatch.setattr(trust, "_codex_write", AsyncMock(return_value=True))
    monkeypatch.setattr(trust, "_codex_clear", AsyncMock(return_value=True))
    monkeypatch.setattr(trust, "_projection_locks", {})
    monkeypatch.setattr(folders, "get_channel_layer", lambda: None)
    monkeypatch.setattr("twicc.providers.db_writer._db_write_lock", asyncio.Lock())
    monkeypatch.setattr("twicc.providers.db_writer._db_writer_stop_event", asyncio.Event())


@pytest.fixture
def folder():
    path = os.path.join(projectless_root(), "k3x9q2")
    os.makedirs(path)
    ProjectlessFolder.objects.create(path=path, trusted=False)
    return path


@pytest.fixture
def session(folder):
    project = ensure_projectless_project_sync()
    return Session.objects.create(
        id=SESSION_ID, project=project, provider=Provider.CLAUDE_CODE, file_path="k3x9q2/s.jsonl",
        projectless_folder=folder, cwd=folder, created_at="2026-12-05T00:00:00Z",
    )


def set_folder_trust(path, trusted):
    async_to_sync(folders.set_folder_trust)(path, trusted)


def set_trust_by_default(value):
    synced_settings.write_synced_settings({**synced_settings.read_synced_settings(), "projectlessTrustByDefault": value})


# --- agents ------------------------------------------------------------------


def claude_agent(cwd):
    return ClaudeCodeAgent(
        SESSION_ID, PROJECTLESS_PROJECT_ID, cwd, AgentSettings(permission_mode="bypassPermissions"),
        AsyncMock(return_value=None), AsyncMock(), AsyncMock(),
    )


def codex_agent(cwd):
    return CodexAgent(
        SESSION_ID, PROJECTLESS_PROJECT_ID, cwd, AgentSettings(permission_mode="yolo"),
        AsyncMock(), SimpleNamespace(id=SESSION_ID, inject_message=AsyncMock()), work_dirs=[],
    )


def hybrid_clamped_mode(cwd, mode):
    agent = SimpleNamespace(
        is_hybrid=True, project_id=PROJECTLESS_PROJECT_ID, cwd=cwd, agent_settings=AgentSettings(permission_mode="default"),
    )
    settings = asyncio.run(ClaudeCodeAgentManager._hybrid_trust_clamped(agent, AgentSettings(permission_mode=mode)))
    return settings.permission_mode


def test_agents_read_folder_decision(folder):
    subdirectory = os.path.join(folder, "sub")
    claude = claude_agent(folder)
    claude_in_subdirectory = claude_agent(subdirectory)
    codex = codex_agent(folder)

    def flags():
        return (
            asyncio.run(claude._resolve_untrusted_now()),
            asyncio.run(claude_in_subdirectory._resolve_untrusted_now()),
            asyncio.run(codex._project_untrusted_now()),
        )

    assert flags() == (True, True, True)
    assert hybrid_clamped_mode(folder, "bypassPermissions") == "default"

    set_folder_trust(folder, True)

    assert flags() == (False, False, False)
    assert hybrid_clamped_mode(folder, "bypassPermissions") == "bypassPermissions"

    set_folder_trust(folder, False)

    assert flags() == (True, True, True)


def test_agent_in_another_folder_keeps_its_own_decision(folder):
    other = os.path.join(projectless_root(), "other1")
    os.makedirs(other)
    ProjectlessFolder.objects.create(path=other, trusted=True)

    assert asyncio.run(claude_agent(folder)._resolve_untrusted_now()) is True
    assert asyncio.run(claude_agent(other)._resolve_untrusted_now()) is False


# --- sites with no agent: the session row --------------------------------------


def clamp_setmode(mode):
    permissions = [{"type": "setMode", "mode": mode, "destination": "session"}]
    asyncio.run(_clamp_setmode_permissions_for_trust(SESSION_ID, permissions))
    return permissions[0]["mode"]


def resolved_permission_mode(mode):
    # A started TwiCC writes this key: without it, the CLI refuses every provider.
    synced_settings.write_synced_settings({**synced_settings.read_synced_settings(), "disabledProviders": []})
    resolved = lookup_session(SESSION_ID)
    result = prepare_settings(
        resolved, overrides={"permission_mode": mode}, unset_fields=[], preset=None,
        bootstrap=load_local_bootstrap(),
    )
    assert not isinstance(result, list), result
    updates, _ = result
    return updates["permission_mode"]


def test_ws_and_settings_resolution_read_row_folder(session, folder):
    assert lookup_session(SESSION_ID).projectless_folder == folder
    assert clamp_setmode("bypassPermissions") != "bypassPermissions"
    assert resolved_permission_mode("bypassPermissions") != "bypassPermissions"

    set_folder_trust(folder, True)

    assert clamp_setmode("bypassPermissions") == "bypassPermissions"
    assert resolved_permission_mode("bypassPermissions") == "bypassPermissions"


# --- no bare call ----------------------------------------------------------------

# A trust read for a project id with no directory answers "untrusted" for a
# projectless session. These files keep one on purpose: ``views.py`` answers
# the projectless project before its read; ``cli/create_session/command.py``
# is handled by the projectless creation task.
BARE_CALL_ALLOWED = {"views.py", "cli/create_session/command.py"}


def _is_trust_read(node: ast.AST) -> bool:
    return (isinstance(node, ast.Name) and node.id == "project_is_untrusted") or (
        isinstance(node, ast.Attribute) and node.attr == "project_is_untrusted"
    )


def _bare_calls(tree: ast.AST) -> list[int]:
    """Line numbers of ``project_is_untrusted`` calls with no ``directory=`` argument.

    Direct calls and wrapped ones (``sync_to_async(project_is_untrusted)(...)``,
    ``asyncio.to_thread(project_is_untrusted, ...)``) both count.
    """
    lines = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        called = (
            _is_trust_read(func)
            # sync_to_async(project_is_untrusted)(...)
            or (isinstance(func, ast.Call) and bool(func.args) and _is_trust_read(func.args[0]))
            # asyncio.to_thread(project_is_untrusted, ...)
            or (isinstance(func, ast.Attribute) and func.attr == "to_thread"
                and bool(node.args) and _is_trust_read(node.args[0]))
        )
        if called and "directory" not in {keyword.arg for keyword in node.keywords}:
            lines.append(node.lineno)
    return sorted(lines)


def test_no_bare_call():
    offenders = []
    for path in sorted(SOURCE_ROOT.rglob("*.py")):
        relative = path.relative_to(SOURCE_ROOT).as_posix()
        if relative in BARE_CALL_ALLOWED or relative == "core/services/trust.py":
            continue
        source = path.read_text()
        if "project_is_untrusted" not in source:
            continue
        offenders += [f"{relative}:{line}" for line in _bare_calls(ast.parse(source))]
    assert offenders == []


def test_bare_call_detector():
    """The detector sees every call shape in use."""
    source = """
project_is_untrusted(project_id)
sync_to_async(project_is_untrusted)(project_id)
asyncio.to_thread(project_is_untrusted, project_id)
trust.project_is_untrusted(project_id)
project_is_untrusted(project_id, directory=cwd)
sync_to_async(project_is_untrusted)(project_id, directory=cwd)
asyncio.to_thread(project_is_untrusted, project_id, directory=cwd)
"""
    assert _bare_calls(ast.parse(source)) == [2, 3, 4, 5]


# --- composer attachments ----------------------------------------------------------


def write_platform_settings(directory):
    settings = Path(directory) / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_bytes(orjson.dumps({"env": {"CLAUDE_CODE_USE_BEDROCK": "1"}}))


def test_attachment_target_in_folder(folder):
    subdirectory = os.path.join(folder, "sub")
    write_platform_settings(folder)

    assert attachment_target._project_is_trusted(folder) is False
    assert attachment_target._project_is_trusted(subdirectory) is False
    assert attachment_target._claude_platform(folder) == attachment_target.PLATFORM_FIRST_PARTY

    set_folder_trust(folder, True)

    assert attachment_target._project_is_trusted(folder) is True
    assert attachment_target._project_is_trusted(subdirectory) is True
    assert attachment_target._claude_platform(folder) == attachment_target.PLATFORM_THIRD_PARTY


def test_attachment_target_in_reserved_folder():
    """A session folder with no row yet (reserved, not created) follows the global setting."""
    path = folders.reserve_session_folder()

    assert attachment_target._project_is_trusted(path) is False
    set_trust_by_default(True)
    assert attachment_target._project_is_trusted(path) is True
    # The root itself is not a session folder: never trusted.
    assert attachment_target._project_is_trusted(projectless_root()) is False


# --- slash commands --------------------------------------------------------------


def test_commands_global_only(monkeypatch, folder):
    project = ensure_projectless_project_sync()
    Command.objects.create(provider=Provider.CLAUDE_CODE.value, name="global", activation_char="/", description="g")
    Command.objects.create(
        provider=Provider.CLAUDE_CODE.value, project=project, name="scoped", activation_char="/", description="s",
    )
    set_folder_trust(folder, True)
    # Whatever the trust: the projectless project answers global commands only.
    monkeypatch.setattr(trust, "project_is_untrusted", lambda project_id, **kwargs: False)

    request = RequestFactory().get("/", {"provider": Provider.CLAUDE_CODE.value, "activation_char": "/"})
    response = async_to_sync(views.commands)(request, PROJECTLESS_PROJECT_ID)

    assert response.status_code == 200
    assert [command["name"] for command in orjson.loads(response.content)["commands"]] == ["global"]
