"""Whole-tree state through the owner API and shared query boundary."""
import asyncio
from datetime import datetime, timedelta, UTC
from decimal import Decimal

import orjson
import pytest
from django.test import AsyncClient

from twicc.core.models import (
    AgentLink,
    AgentRunEnd,
    AgentRunEndSource,
    Project,
    Session,
    SessionItem,
    SessionType,
    Share,
    ToolResultLink,
)
from twicc.core.services.share_tokens import mint_token
from twicc.core.session_queries import build_subagents_state
from twicc.providers.claude_code.agent_runs import TERMINAL_NOTIFICATION_STATUSES
from twicc.providers.helpers import get_provider_helpers

NOW = datetime(2026, 8, 8, 12, tzinfo=UTC)


@pytest.fixture
def tree(transactional_db, settings):
    project = Project.objects.create(id="tree-project", directory="/tmp/tree-project")
    root = Session.objects.create(id="tree-root", project=project, file_path="tree/root.jsonl",
        provider="claude_code", compute_version=settings.CLAUDE_CODE_COMPUTE_VERSION,
        created_at=NOW, last_line=200, user_message_count=1)
    children = []
    for sid in ("tree-launcher", "tree-child"):
        children.append(Session.objects.create(id=sid, project=project, file_path=f"tree/{sid}.jsonl",
            provider="claude_code", parent_session=root, type=SessionType.SUBAGENT,
            compute_version=settings.CLAUDE_CODE_COMPUTE_VERSION, created_at=NOW, last_line=100))
    launcher, child = children
    for owner, target, tool, line, background in (
        (root, launcher, "spawn-launcher", 115, False), (launcher, child, "spawn-child", 60, True),
    ):
        AgentLink.objects.create(session=owner, agent_id=target.id, tool_use_id=tool,
            tool_use_line_num=line, started_at=NOW, is_background=background)
        ToolResultLink.objects.create(session=owner, tool_use_id=tool, tool_use_line_num=line,
            tool_result_line_num=line + 1, tool_result_at=NOW, tool_name="Agent")
        SessionItem.objects.create(session=owner, line_num=line, content="{}", display_level=1,
            kind="assistant_message", timestamp=NOW)
    SessionItem.objects.create(session=child, line_num=1, content="{}", display_level=1,
        kind="user_message", timestamp=NOW)
    return root, launcher, child


def queue(root, child, tool="spawn-child", line=120, timestamp=NOW, status="completed"):
    """A queued task notification, with the ``AgentRunEnd`` the Claude batch writes for a terminal one."""
    xml = (f"<task-notification><task-id>{child.id}</task-id><tool-use-id>{tool}</tool-use-id>"
           f"<status>{status}</status><result>done</result></task-notification>")
    if status in TERMINAL_NOTIFICATION_STATUSES:
        AgentRunEnd.objects.create(session=root, line_num=line, source=AgentRunEndSource.TRANSCRIPT,
            agent_id=child.id, tool_use_id=tool, ended_at=timestamp, status=status)
    return SessionItem.objects.create(session=root, line_num=line, timestamp=timestamp,
        content=orjson.dumps({"type": "queue-operation", "operation": "enqueue", "content": xml}).decode())


def test_owner_api_returns_all_launchers(tree):
    root, launcher, child = tree
    response = asyncio.run(AsyncClient().get(f"/api/projects/{root.project_id}/sessions/{root.id}/subagents/"))
    assert response.status_code == 200
    rows = {row["agent_id"]: row for row in response.json()}
    assert rows[launcher.id]["running"] is False
    assert rows[child.id]["running"] is True
    assert rows[child.id]["owner_session_id"] == launcher.id
    assert rows[child.id]["root_session_id"] == root.id
    assert asyncio.run(AsyncClient().get(
        f"/api/projects/{root.project_id}/sessions/{launcher.id}/subagents/"
    )).status_code == 404


def test_completion_identity_latest_and_nonterminal(tree):
    root, launcher, child = tree
    queue(root, launcher)  # same tool id but unrelated child
    queue(root, child, line=121, status="running")
    assert build_subagents_state(root)[1]["running"] is True
    later = NOW + timedelta(seconds=10)
    queue(root, child, line=122, timestamp=later)
    queue(root, child, line=123, timestamp=NOW)
    entry = build_subagents_state(root)[1]
    assert entry["running"] is False
    # The earliest closing evidence is the run's close time (design §5.4).
    assert entry["stopped_at"] == NOW.isoformat()


def test_child_idle_is_display_only(tree):
    root, launcher, child = tree
    child.last_stopped_at = NOW
    child.save(update_fields=["last_stopped_at"])
    entry = build_subagents_state(root)[1]
    assert entry["agent_stopped_at"] == NOW.isoformat()
    assert entry["stopped_at"] is None
    assert entry["running"] is True
    # ``last_stopped_at`` closes no run, for either provider.
    root.provider = "codex"
    assert build_subagents_state(root)[1]["running"] is True
    # A Codex child's own turn end after the run's start does (rule 5).
    ended = NOW + timedelta(seconds=5)
    AgentRunEnd.objects.create(session=child, line_num=2, source=AgentRunEndSource.TRANSCRIPT,
        agent_id=child.id, tool_use_id="", ended_at=ended, status="turn_complete")
    entry = build_subagents_state(root)[1]
    assert entry["running"] is False
    assert entry["stopped_at"] == ended.isoformat()


def test_only_root_cutoff_ends_tree(tree):
    root, launcher, child = tree
    launcher.last_stopped_at = NOW + timedelta(seconds=20)
    launcher.save(update_fields=["last_stopped_at"])
    assert build_subagents_state(root)[1]["running"] is True
    root.last_started_at = NOW + timedelta(seconds=30)
    assert build_subagents_state(root)[1]["running"] is False


def test_cross_project_owner_and_missing_child_row(tree):
    root, launcher, child = tree
    launcher.project = Project.objects.create(id="elsewhere", directory="/tmp/elsewhere")
    launcher.save(update_fields=["project"])
    child.delete()
    entry = build_subagents_state(root)[1]
    assert entry["owner_session_id"] == launcher.id
    assert entry["agent_slug"] is None
    assert entry["running"] is True


def spawn_call(owner, line, tool, **input_fields):
    """Turn a fixture placeholder item into the real spawning tool_use."""
    SessionItem.objects.filter(session=owner, line_num=line).update(
        content=orjson.dumps({"message": {"content": [
            {"type": "tool_use", "id": tool, "name": "Agent", "input": input_fields},
        ]}}).decode()
    )


def test_display_name_reads_the_launchers_spawn_call(tree):
    root, launcher, child = tree
    spawn_call(root, 115, "spawn-launcher", subagent_type="Explore", description="Map the sidebar")
    spawn_call(launcher, 60, "spawn-child", subagent_type="general-purpose", description="Verify the claims")
    rows = {row["agent_id"]: row for row in build_subagents_state(root)}
    assert rows[launcher.id]["display_name"] == "Explore — Map the sidebar"
    # ``general-purpose`` names nothing, so the description carries alone —
    # and the nested agent resolves from its own launcher's transcript.
    assert rows[child.id]["display_name"] == "Verify the claims"


def test_display_name_sentence_cases_an_identifier_description(tree):
    root, launcher, child = tree
    spawn_call(root, 115, "spawn-launcher", subagent_type="general-purpose", description="backend-reader")
    spawn_call(launcher, 60, "spawn-child", subagent_type="code-reviewer", description="Launcher: spawn two readers")
    rows = {row["agent_id"]: row for row in build_subagents_state(root)}
    # An identifier-shaped description reads like a Codex task name...
    assert rows[launcher.id]["display_name"] == "Backend reader"
    # ...but a real sentence stays as written, and the type is cased too.
    assert rows[child.id]["display_name"] == "Code reviewer — Launcher: spawn two readers"


def test_display_name_stays_none_without_a_usable_call(tree):
    root, _, _ = tree
    assert build_subagents_state(root)[0]["display_name"] is None


def test_codex_display_name_reads_the_v2_task_name():
    helpers = get_provider_helpers("codex")
    call = lambda tool, args: SessionItem(content=orjson.dumps({"payload": {  # noqa: E731
        "name": "spawn_agent", "call_id": tool, "arguments": orjson.dumps(args).decode(),
    }}).decode())
    assert helpers.get_spawn_display_name(call("call_1", {"task_name": "frontend_reader"}), "call_1") == "Frontend reader"
    # A v1 spawn carries only its prompt, so nothing names the agent.
    assert helpers.get_spawn_display_name(call("call_2", {"fork_context": True}), "call_2") is None
    # Another call's item never names this one.
    assert helpers.get_spawn_display_name(call("call_3", {"task_name": "other"}), "call_1") is None


def test_owner_snapshot_metrics_carry_own_and_subagents_costs(tree):
    root, launcher, child = tree
    Session.objects.filter(id=launcher.id).update(
        self_cost=Decimal("1.25"), subagents_cost=Decimal(0), total_cost=Decimal("1.25"),
    )
    response = asyncio.run(AsyncClient().get(f"/api/projects/{root.project_id}/sessions/{root.id}/subagents/"))
    assert response.status_code == 200
    rows = {row["agent_id"]: row for row in response.json()}
    assert rows[launcher.id]["self_cost"] == 1.25
    assert rows[launcher.id]["subagents_cost"] == 0.0  # A 0 stays 0, never null.
    assert rows[launcher.id]["total_cost"] == 1.25
    # A cost the compute never wrote stays null.
    assert rows[child.id]["self_cost"] is None
    assert rows[child.id]["subagents_cost"] is None
    share = Share.objects.create(kind="session", session=root, token=mint_token(),
        options={"mode": "live", "include_subagents": True})
    shared = asyncio.run(AsyncClient().get(f"/share/{share.token}/api/subagents/")).json()
    assert {row["agent_id"] for row in shared} == {launcher.id, child.id}
    for row in shared:
        assert not {"self_cost", "subagents_cost", "total_cost"} & row.keys()


def add_root_spawns(root, content_row_factory, indexes):
    """Add one root spawn per index, its call stored in a content row (the production storage)."""
    for index in indexes:
        line = 300 + index
        tool = f"spawn-extra-{index}"
        agent = Session.objects.create(id=f"tree-extra-{index}", project_id=root.project_id,
            file_path=f"tree/extra-{index}.jsonl", provider="claude_code", parent_session=root,
            type=SessionType.SUBAGENT, created_at=NOW, last_line=10)
        AgentLink.objects.create(session=root, agent_id=agent.id, tool_use_id=tool,
            tool_use_line_num=line, started_at=NOW, is_background=False)
        call = orjson.dumps({"message": {"content": [{"type": "tool_use", "id": tool, "name": "Agent",
            "input": {"subagent_type": "Explore", "description": f"Read part {index}"}}]}}).decode()
        SessionItem.objects.create(session=root, line_num=line, content="", display_level=1,
            kind="assistant_message", timestamp=NOW,
            current_content=content_row_factory(call, index % 2 == 0, "claude_code"))


def snapshot_queries(root):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as captured:
        rows = build_subagents_state(root, include_metrics=True)
    return rows, [query["sql"] for query in captured.captured_queries]


def test_snapshot_query_count_does_not_grow_with_the_spawn_count(tree, content_row_factory):
    root, _, _ = tree
    add_root_spawns(root, content_row_factory, range(2))
    snapshot_queries(root)  # Warm the process-wide compression dictionary cache.
    _, few = snapshot_queries(root)
    add_root_spawns(root, content_row_factory, range(2, 12))
    rows, many = snapshot_queries(root)
    # Every spawn call is read in one batch: ten more links add no statement.
    assert len(many) == len(few)
    # The live snapshot reads the tree's links once and hands them to the run model.
    assert len([sql for sql in many if 'FROM "core_agentlink"' in sql]) == 1
    names = {row["agent_id"]: row["display_name"] for row in rows}
    assert names["tree-extra-0"] == "Explore — Read part 0"
    assert names["tree-extra-11"] == "Explore — Read part 11"
