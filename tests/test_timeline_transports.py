"""Generated transports preserve timeline selection and caller identity."""

import asyncio

import orjson
import pytest
from django.test import AsyncClient

from tests.db_write_helpers import run_with_direct_writes
from tests.test_mcp_batch_contract import validate
from tests.row_snapshots import built_once
from tests.test_timeline_api import make_event, make_events, new_event
from twicc.cli._remote import RemoteUsageError, reject_host_bound, resolve_command
from twicc.core.models import McpConnection, McpOAuthClient, Project, Session
from twicc.mcp import server
from twicc.mcp.batch import BatchRuntime
from twicc.mcp.dispatch import prepare_tool
from twicc.mcp.identity import ExternalCaller, external_caller
from twicc.mcp.tools import tools_by_name
from twicc.rpc.generator import build_registry, render_argv
from twicc.rpc.invoker import invoke

pytestmark = pytest.mark.django_db(transaction=True)


def build_history():
    project = Project.objects.create(
        id="-timeline-transport", name="Transport project", directory="/tmp/timeline-transport",
    )
    root = Session.objects.create(id="root", project=project, provider="codex", file_path="root.jsonl")
    Session.objects.create(
        id="child", project=project, provider="codex", file_path="child.jsonl", spawned_by=root,
        annotations={"team": "backend", "ready": True}, title="Child session",
    )
    events = make_events(new_event(session_id="child", project=project, at=i) for i in range(4))
    return project, tuple(events)


@pytest.fixture
def history():
    """The project and its four events. Every test starts from the same rows: they are built for the first test
    and written back for the next ones (see ``tests/row_snapshots.py``). No test changes the instances."""
    return built_once("timeline_transports.history", build_history)


def rpc(arguments):
    response = asyncio.run(AsyncClient().post(
        "/rpc/timeline", data=orjson.dumps(arguments), content_type="application/json",
    ))
    assert response.status_code == 200, response.content
    return response.json()


@pytest.mark.parametrize("filiation_visibility", [None, {}, {"include_hidden": True}, {"only_hidden": True}])
@pytest.mark.parametrize("scope", ["project", "workspace"])
@pytest.mark.parametrize("full", [False, True])
def test_explicit_arguments_match_across_transports(history, filiation_visibility, scope, full, monkeypatch):
    project, events = history
    arguments = {"project": project.id, "annotation": ["team=backend", "ready=true"], "limit": 2, "full": full}
    if scope == "workspace":
        monkeypatch.setattr("twicc.workspaces.read_workspaces", lambda: {"workspaces": [
            {"id": "transport-ws", "name": "Transport workspace", "projectIds": [project.id]},
        ]})
        del arguments["project"]
        arguments["workspace"] = "transport-ws"
    if filiation_visibility is not None:
        Session.objects.filter(pk="child").update(hidden=True)
        arguments.update(spawned_by="root", **filiation_visibility)
    local = invoke(render_argv(build_registry()["timeline"], arguments))
    http = rpc(arguments)
    internal = asyncio.run(server.dispatch_tool("timeline", arguments, session_id="root"))
    client = McpOAuthClient.objects.create(id="timeline-client")
    connection = McpConnection.objects.create(id="timeline-connection", client=client, resource="https://mcp.test/mcp")

    async def external_call():
        token = external_caller.set(ExternalCaller(connection.id, "Test"))
        try:
            prepared = prepare_tool("timeline", arguments, registry=tools_by_name(), external=True)
            return await server.execute_prepared(prepared, session_id=None)
        finally:
            external_caller.reset(token)

    external = run_with_direct_writes(external_call)
    assert local.exit_code == http["exit_code"] == internal["exit_code"] == external["exit_code"] == 0
    assert local.result == http["result"] == internal["result"] == external["result"]
    assert [e["id"] for e in local.result["items"]] == [events[3].id, events[2].id]
    assert local.result["sessions"]["child"]["title"] == "Child session"
    assert ("tasks" in local.result["sessions"]["child"]) is full
    assert ("pid" in local.result["sessions"]["child"]["process"]) is full
    assert local.result["projects"][project.id]["name"] == "Transport project"
    assert local.result["projects"][project.id]["directory"] == "/tmp/timeline-transport"
    assert {"session_title", "project_name", "project_directory"}.isdisjoint(local.result["items"][0])
    if scope == "workspace":
        assert local.result["workspace"] == {
            "id": "transport-ws", "name": "Transport workspace", "projectIds": [project.id],
        }


def test_cursor_round_trip_across_transports(history):
    _, events = history
    first = rpc({"session": "child", "limit": 2})["result"]
    second = asyncio.run(server.dispatch_tool(
        "timeline", {"session": "child", "limit": 2, "before": first["pagination"]["next_cursor"]}, session_id=None,
    ))["result"]
    assert [e["id"] for e in first["items"] + second["items"]] == [e.id for e in reversed(events)]
    assert second["pagination"]["next_cursor"] is None


def test_batch_read_accepts_timeline(history):
    prepared = validate({"calls": [
        {"id": "timeline", "name": "timeline", "arguments": {"session": "child", "limit": 1}},
    ]}, "batch_read")
    assert prepared.rejection is None

    async def valid():
        return True

    async def execute(tool, session_id, *, on_start):
        return await server.execute_prepared(tool, session_id=session_id, on_start=on_start)

    async def run():
        runtime = BatchRuntime(execute=execute, check_grant=valid)
        try:
            return await runtime.run(prepared.prepared, session_id="root")
        finally:
            await runtime.close()

    body = asyncio.run(run())
    record = body["results"][0]
    assert record["status"] == "success"
    assert record["response"]["result"]["pagination"]["has_more"] is True


def test_internal_mcp_resolves_caller_self_and_parent(history):
    self_page = asyncio.run(server.dispatch_tool("timeline", {"session": "self"}, session_id="child"))
    parent_page = asyncio.run(server.dispatch_tool("timeline", {"session": "parent"}, session_id="child"))
    assert {e["session_id"] for e in self_page["result"]["items"]} == {"child"}
    assert parent_page["exit_code"] == 0
    assert parent_page["result"]["items"] == []


@pytest.mark.parametrize("option", ["session", "spawned_by", "spawn_tree", "descendants", "siblings"])
@pytest.mark.parametrize("keyword", ["self", "parent"])
def test_external_and_remote_require_explicit_ids(option, keyword):
    with pytest.raises(ValueError, match="explicit IDs"):
        prepare_tool("timeline", {option: keyword}, registry=tools_by_name(), external=True)
    with pytest.raises(RemoteUsageError):
        reject_host_bound(resolve_command(["timeline", f"--{option.replace('_', '-')}={keyword}"]))
    assert prepare_tool("timeline", {option: "explicit"}, registry=tools_by_name(), external=True)


def test_rpc_has_no_session_identity(history, monkeypatch):
    monkeypatch.setattr("twicc.cli._drop_request.whoami._walk_ppids", lambda: iter(()))
    response = rpc({"session": "self"})
    assert response["exit_code"] != 0
    assert response["result"] is None


def test_registry_renders_repeated_and_dash_prefixed_values(history):
    project, _ = history
    arguments = {
        "project": project.id, "annotation": ["team=backend", "ready=true"],
        "state": ["starting", "assistant_turn", "awaiting_user_input", "user_turn", "dead"], "limit": 1,
    }
    first = rpc(arguments)["result"]
    arguments["before"] = first["pagination"]["next_cursor"]
    second = rpc(arguments)["result"]
    assert len(first["items"]) == len(second["items"]) == 1
    assert first["items"][0]["id"] > second["items"][0]["id"]


def test_incremental_cursor_is_exclusive_and_advances_through_pages(history):
    _, events = history
    arguments = {"session": "child", "limit": 2, "after_id": events[0].id}
    first = rpc(arguments)
    assert first["exit_code"] == 0
    page = first["result"]
    assert [item["id"] for item in page["items"]] == [events[1].id, events[2].id]
    assert page["pagination"]["has_more"]
    assert page["pagination"]["next_after_id"] == events[2].id
    next_page = rpc({**arguments, "after_id": page["pagination"]["next_after_id"]})["result"]
    assert [item["id"] for item in next_page["items"]] == [events[3].id]
    assert next_page["pagination"]["next_after_id"] == events[3].id
    assert not next_page["pagination"]["has_more"]


def test_incremental_listing_exposes_turn_id_even_for_backdated_rows(history):
    project, events = history
    from uuid import uuid4

    turn_id = str(uuid4())
    event = make_event("turn.ended", session_id="child", project=project, at=-1,
                       dedupe_key=f"turn:{turn_id}:turn.ended")
    page = rpc({"session": "child", "after_id": events[-1].id})["result"]
    item, = page["items"]
    assert item["id"] == event.id
    assert item["logical_turn_id"] == turn_id
    assert "dedupe_key" not in item


def test_incremental_listing_reads_targets_and_instance_events_in_one_snapshot(history):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    _, events = history
    instance = make_event("backend.started", session_id=None, at=-1)
    with CaptureQueriesContext(connection) as queries:
        page = invoke(["timeline", "--after-id", str(events[-2].id)]).result
    assert [item["id"] for item in page["items"]] == [events[-1].id, instance.id]
    reads = [query for query in queries if 'FROM "core_timelineevent"' in query["sql"]]
    assert len(reads) == 1
