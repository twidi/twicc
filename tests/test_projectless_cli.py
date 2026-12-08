"""CLI, RPC and MCP surfaces of projectless sessions.

``create-session`` picks the session folder by the table of the design (§4.4):
``--projectless`` always gives a new folder; the reserved id ``projectless`` or
the root path joins the caller's folder when the caller is a projectless
session, else gives a new folder; a path inside a session folder (given, or the
cwd default) joins that folder. Every project argument accepts the reserved id
and the paths at or inside the root. Project and workspace edits refuse it.
Design: docs/plans/2026-12-05-projectless-sessions-design.md §4.4.
The retired ``--ephemeral`` option is refused, and names projectless sessions
(docs/plans/2026-12-07-remove-ephemeral-sessions-design.md D3).
The transport is faked (no backend); the commands and the rows are real.
"""

from __future__ import annotations

import asyncio
import importlib
import os

import pytest
from django.utils import timezone
from typer.testing import CliRunner

from twicc import search as search_mod
from twicc.cli import app
from twicc.cli._drop_request import bootstrap_local, transport, whoami
from twicc.cli._drop_request.polling import PollOutcome
from twicc.core.models import Project, Session, SessionType
from twicc.mcp import server as mcp_server
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.rpc.invoker import invoke


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    path = tmp_path / "data"
    path.mkdir()
    monkeypatch.setenv("TWICC_DATA_DIR", str(path))
    return path


@pytest.fixture
def root(data_dir):
    path = projectless_root()
    os.makedirs(path)
    return path


@pytest.fixture
def folder(root):
    path = f"{root}/abc123"
    os.mkdir(path)
    return path


@pytest.fixture
def other_folder(root):
    path = f"{root}/zzz999"
    os.mkdir(path)
    return path


@pytest.fixture
def projectless_project(db):
    return Project.objects.create(id=PROJECTLESS_PROJECT_ID)


@pytest.fixture
def ordinary_dir(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    return os.path.realpath(path)


def _caller(project, folder):
    return Session.objects.create(
        id="caller", project=project, provider="claude_code", file_path="caller.jsonl",
        type=SessionType.SESSION, projectless_folder=folder,
    )


@pytest.fixture
def fake_transport(monkeypatch, data_dir):
    """The submitted ``(kind, payload)`` pairs; every request answers ``created``."""
    calls: list = []

    class _Submission:
        request_uuid = "req"

        def outcome(self):
            return PollOutcome("created", {
                "session_id": "new-session", "provider": "claude_code", "project_id": PROJECTLESS_PROJECT_ID,
            }, True)

        def cleanup(self):
            pass

    def submit(payload, *, kind):
        calls.append((kind, payload))
        return _Submission()

    monkeypatch.setattr(transport, "ensure_server_available", lambda: None)
    monkeypatch.setattr(transport, "submit", submit)
    monkeypatch.setattr(transport, "wait", lambda sub, timeout_seconds: sub.outcome())
    # The empty data dir has no settings.json: without ``disabledProviders``, create-session
    # refuses every provider with ``no_provider_configured``.
    monkeypatch.setattr(bootstrap_local, "read_synced_settings", lambda: {
        "disabledProviders": [], "defaultProvider": "claude_code",
    })
    return calls


@pytest.fixture
def submitted(fake_transport, monkeypatch, db):
    """CLI mode, a human caller (no session in the PID ancestry)."""
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: None)
    return fake_transport


def _invoke(*args):
    return CliRunner().invoke(app, list(args))


def _create(*args):
    return _invoke("create-session", "hi", *args)


def _payload(calls):
    [(kind, payload)] = calls
    assert kind == "session:create"
    return payload


def _assert_projectless(payload, folder):
    assert payload["project_id"] == PROJECTLESS_PROJECT_ID
    assert "directory" not in payload
    if folder is None:
        assert "projectless_folder" not in payload
    else:
        assert payload["projectless_folder"] == folder


# --- create-session: which folder ----------------------------------------------


def test_flag_new_folder(submitted):
    result = _create("--projectless")
    assert result.exit_code == 0, result.output
    _assert_projectless(_payload(submitted), None)


def test_reserved_id_from_human_is_new_folder(submitted):
    result = _create("--project", "projectless")
    assert result.exit_code == 0, result.output
    _assert_projectless(_payload(submitted), None)


def test_reserved_id_from_projectless_caller_joins(submitted, monkeypatch, projectless_project, folder):
    caller = _caller(projectless_project, folder)
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: caller)
    result = _create("--project", "projectless")
    assert result.exit_code == 0, result.output
    payload = _payload(submitted)
    _assert_projectless(payload, folder)
    assert payload["spawned_by_session_id"] == "caller"


def test_root_path_from_projectless_caller_joins(submitted, monkeypatch, projectless_project, folder, root):
    caller = _caller(projectless_project, folder)
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: caller)
    result = _create("--project", root)
    assert result.exit_code == 0, result.output
    _assert_projectless(_payload(submitted), folder)


def test_root_path_from_human_is_new_folder(submitted, root):
    result = _create("--project", root)
    assert result.exit_code == 0, result.output
    _assert_projectless(_payload(submitted), None)


def test_path_inside_folder_joins(submitted, monkeypatch, projectless_project, folder, other_folder):
    # The given folder wins over the caller's own folder.
    caller = _caller(projectless_project, folder)
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: caller)
    sub = os.path.join(other_folder, "src")
    os.mkdir(sub)
    result = _create("--project", sub)
    assert result.exit_code == 0, result.output
    _assert_projectless(_payload(submitted), other_folder)


def test_cwd_default_inside_folder_joins(submitted, monkeypatch, folder):
    monkeypatch.chdir(folder)
    result = _create()
    assert result.exit_code == 0, result.output
    _assert_projectless(_payload(submitted), folder)


def test_cwd_default_outside_is_unchanged(submitted, monkeypatch, ordinary_dir):
    from twicc.paths import path_to_project_id

    monkeypatch.chdir(ordinary_dir)
    result = _create()
    assert result.exit_code == 0, result.output
    payload = _payload(submitted)
    assert payload["project_id"] == path_to_project_id(ordinary_dir)
    assert payload["directory"] == ordinary_dir
    assert "projectless_folder" not in payload


def test_flag_from_projectless_caller_is_new_folder(submitted, monkeypatch, projectless_project, folder):
    caller = _caller(projectless_project, folder)
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: caller)
    monkeypatch.chdir(folder)
    result = _create("--projectless")
    assert result.exit_code == 0, result.output
    _assert_projectless(_payload(submitted), None)


def test_flag_conflicts(submitted, ordinary_dir):
    for extra in (["--project", ordinary_dir], ["--worktree-branch", "feature/x"], ["--worktree-path", "/tmp/wt"]):
        result = _create("--projectless", *extra)
        assert result.exit_code == 2, (extra, result.output)
        assert "--projectless" in result.output
    assert submitted == []


# --- create-session over MCP ---------------------------------------------------


@pytest.fixture
def mcp_caller(transactional_db, fake_transport, folder):
    project = Project.objects.create(id=PROJECTLESS_PROJECT_ID)
    _caller(project, folder)
    return fake_transport


def _mcp_create(project):
    return asyncio.run(mcp_server.dispatch_tool(
        "create_session", {"prompt": "hi", "project": project}, session_id="caller",
    ))


def test_mcp_caller_with_own_cwd_joins(mcp_caller, folder):
    result = _mcp_create(folder)
    assert result["exit_code"] == 0, result
    payload = _payload(mcp_caller)
    _assert_projectless(payload, folder)
    assert payload["spawned_by_session_id"] == "caller"


def test_mcp_caller_with_reserved_id_joins(mcp_caller, folder):
    result = _mcp_create("projectless")
    assert result["exit_code"] == 0, result
    _assert_projectless(_payload(mcp_caller), folder)


def test_mcp_external_caller_with_reserved_id_is_new_folder(transactional_db, fake_transport, monkeypatch):
    from twicc.core.models import McpConnection, McpOAuthClient
    from twicc.mcp.identity import ExternalCaller, external_caller

    # The audit row of an external call goes through the DB writer: no background worker here.
    monkeypatch.setattr("twicc.providers.db_writer._db_write_lock", asyncio.Lock())
    monkeypatch.setattr("twicc.providers.db_writer._db_writer_stop_event", asyncio.Event())
    Project.objects.create(id=PROJECTLESS_PROJECT_ID)
    client = McpOAuthClient.objects.create(id="client")
    connection = McpConnection.objects.create(id="connection", client=client, resource="https://mcp.example/mcp")
    token = external_caller.set(ExternalCaller(connection.id, "Test owner"))
    try:
        result = asyncio.run(mcp_server.dispatch_tool(
            "create_session", {"prompt": "hi", "project": "projectless"}, session_id=None,
        ))
    finally:
        external_caller.reset(token)
    assert result["exit_code"] == 0, result
    _assert_projectless(_payload(fake_transport), None)


def test_mcp_normal_caller_with_reserved_id_is_new_folder(transactional_db, fake_transport, ordinary_dir):
    from twicc.paths import path_to_project_id

    Project.objects.create(id=PROJECTLESS_PROJECT_ID)
    project = Project.objects.create(id=path_to_project_id(ordinary_dir), directory=ordinary_dir)
    Session.objects.create(
        id="normal-caller", project=project, provider="claude_code", file_path="normal-caller.jsonl",
        type=SessionType.SESSION,
    )
    result = asyncio.run(mcp_server.dispatch_tool(
        "create_session", {"prompt": "hi", "project": "projectless"}, session_id="normal-caller",
    ))
    assert result["exit_code"] == 0, result
    payload = _payload(fake_transport)
    _assert_projectless(payload, None)
    assert payload["spawned_by_session_id"] == "normal-caller"


# --- project arguments ---------------------------------------------------------


@pytest.fixture
def two_sessions(projectless_project, folder, ordinary_dir):
    ordinary = Project.objects.create(id="-tmp-ordinary", directory=ordinary_dir)
    now = timezone.now()
    for sid, project, session_folder in (("pl-s", projectless_project, folder), ("ord-s", ordinary, None)):
        Session.objects.create(
            id=sid, project=project, provider="claude_code", file_path=f"{sid}.jsonl",
            type=SessionType.SESSION, created_at=now, user_message_count=1,
            projectless_folder=session_folder,
        )


@pytest.fixture
def index(tmp_path, monkeypatch, db):
    from twicc import paths

    monkeypatch.setattr(paths, "get_search_dir", lambda: tmp_path / "search-index")
    search_mod.init_search_index()
    try:
        yield
    finally:
        search_mod.shutdown_search_index()


def test_project_argument_accepts_reserved_id_and_paths(data_dir, two_sessions, folder, index, monkeypatch):
    project = invoke(["project", "projectless"])
    assert project.exit_code == 0, project.error
    assert project.result["id"] == PROJECTLESS_PROJECT_ID

    for value in ("projectless", folder, os.path.join(folder, ".")):
        listing = invoke(["sessions", "--project", value])
        assert listing.exit_code == 0, (value, listing.error)
        assert [item["id"] for item in listing.result["items"]] == ["pl-s"], value

    now = timezone.now()
    for sid, project_id in (("pl-s", PROJECTLESS_PROJECT_ID), ("ord-s", "-tmp-ordinary")):
        search_mod.index_document(
            session_id=sid, project_id=project_id, line_num=1, body="needle",
            from_role="user", timestamp=now, archived=False,
        )
    search_mod.commit()
    found = invoke(["search", "needle", "--project", "projectless"])
    assert found.exit_code == 0, found.error
    assert {hit["session_id"] for hit in found.result["items"]} == {"pl-s"}

    seen: dict = {}

    def capture(name):
        def main(**kwargs):
            seen[name] = kwargs["project"]
        return main

    # ``twicc.cli.timeline`` as an attribute is the command function: patch the module.
    for name in ("timeline", "artifacts"):
        monkeypatch.setattr(importlib.import_module(f"twicc.cli.{name}"), "main", capture(name))
    for name in ("timeline", "artifacts"):
        assert invoke([name, "--project", "projectless"]).exit_code == 0
    assert seen == {"timeline": PROJECTLESS_PROJECT_ID, "artifacts": PROJECTLESS_PROJECT_ID}


def test_project_payload_has_marker(data_dir, projectless_project):
    result = invoke(["project", "projectless"])
    assert result.exit_code == 0, result.error
    assert result.result["projectless"] is True


# --- refused edits -------------------------------------------------------------


def _errors(result):
    import orjson

    return [(e["field"], e["code"]) for e in orjson.loads(result.output)["errors"]]


def test_create_project_refused(submitted, root, folder):
    for directory in (root, folder):
        result = _invoke("create-project", directory)
        assert result.exit_code == 1, result.output
        assert _errors(result) == [("DIRECTORY", "projectless_directory")]
    assert submitted == []


def test_update_project_refused(submitted, projectless_project, folder):
    for args in (["projectless", "--name", "X"], [folder, "--name", "X"],
                 ["projectless", "settings", "--provider", "claude_code", "--effort", "high"]):
        result = _invoke("update-project", *args)
        assert result.exit_code == 1, (args, result.output)
        assert _errors(result) == [("PROJECT", "projectless_project")], args
    assert submitted == []


def test_workspace_commands_refused(submitted, projectless_project, folder):
    cases = [
        (["create-workspace", "WS", "--add-project", "projectless"], "--add-project"),
        (["create-workspace", "WS", "--add-project", folder], "--add-project"),
        (["update-workspace", "ws", "--add-project", "projectless"], "--add-project"),
        (["update-workspace", "ws", "--remove-project", folder], "--remove-project"),
    ]
    for args, field in cases:
        result = _invoke(*args)
        assert result.exit_code == 1, (args, result.output)
        assert _errors(result) == [(field, "projectless_project")], args
    assert submitted == []


# --- the retired --ephemeral option --------------------------------------------
#
# Ephemeral sessions were removed (design 2026-12-07 remove-ephemeral-sessions D3):
# the option stays as a hidden refusal stub that points to projectless, hidden and
# archived sessions.


def _ephemeral_removed_error():
    from twicc.cli._drop_request.validation import EPHEMERAL_REMOVED_MESSAGE

    return {"field": "--ephemeral", "code": "ephemeral_removed", "message": EPHEMERAL_REMOVED_MESSAGE}


@pytest.mark.parametrize("extra", [[], ["--wait-reply"], ["--wait-timeout", "5"], ["--projectless", "--hidden"]])
def test_create_session_ephemeral_is_refused_before_any_contact(submitted, monkeypatch, extra):
    import orjson

    contacts = []
    monkeypatch.setattr(transport, "ensure_server_available", lambda: contacts.append("server"))
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: contacts.append("caller"))

    result = _create("--ephemeral", *extra)

    assert result.exit_code == 1, result.output
    # The refusal comes first: no other check (``--wait-timeout`` without ``--wait-reply``) speaks.
    assert orjson.loads(result.output) == {"status": "validation_error", "errors": [_ephemeral_removed_error()]}
    assert submitted == []
    assert contacts == []


def test_rpc_create_session_ephemeral_is_refused(transactional_db, fake_transport):
    import orjson
    from django.test import RequestFactory

    from twicc.mcp.dispatch import prepare_tool
    from twicc.mcp.tools import iter_mcp_tools, tools_by_name
    from twicc.rpc.generator import build_registry
    from twicc.rpc.views import dispatch

    arguments = {"prompt": "hi", "ephemeral": True}
    # Discovery does not list it: the RPC schema, the MCP tool schema and ``--help``.
    assert "ephemeral" not in build_registry()["create-session"].json_schema["properties"]
    [tool] = [tool for tool in iter_mcp_tools() if tool.name == "create_session"]
    assert "ephemeral" not in tool.input_schema["properties"]
    assert "ephemeral" not in orjson.dumps(tool.input_schema).decode()
    assert "ephemeral" not in tool.description
    help_result = _invoke("create-session", "--help")
    assert help_result.exit_code == 0, help_result.output
    assert "--ephemeral" not in help_result.output
    # Validation accepts it: an old caller gets the refusal, not an unknown field.
    assert prepare_tool("create_session", arguments, registry=tools_by_name(), external=False).arguments == arguments

    request = RequestFactory().post("/rpc/create-session", data=orjson.dumps(arguments),
                                    content_type="application/json")
    response = asyncio.run(dispatch(request, "create-session"))
    assert response.status_code == 200, response.content
    payload = orjson.loads(response.content)
    assert payload["exit_code"] == 1, payload
    assert payload["result"] == {"status": "validation_error", "errors": [_ephemeral_removed_error()]}

    mcp_result = asyncio.run(mcp_server.dispatch_tool("create_session", arguments, session_id=None))
    assert mcp_result["exit_code"] == 1, mcp_result
    assert mcp_result["result"] == {"status": "validation_error", "errors": [_ephemeral_removed_error()]}
    assert fake_transport == []
