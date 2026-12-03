"""The parent row a subagent's live slice sends: only when the slice changed it.

A subagent's slice writes no field of its root but two: a plan doc it writes is folded into the
root's ``plan_paths``, and a title directive can target the root. Its costs go out with
``statistics_updated``. So the watcher reads and sends the root's ``session_updated`` only for those
two, once, and never for a hidden root.
"""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from watchfiles import Change

from twicc import search
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.providers import sessions_watcher as watcher_module
from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
from tests.db_write_helpers import run_with_writer

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("frozen_now"),
    # The lines are dated 2026-10-04: one day later, the content storage sees a hot session.
    pytest.mark.frozen_now_at(datetime(2026, 10, 5, 12, tzinfo=UTC)),
]

ROOT = "11111111-1111-4111-8111-111111111111"
AGENT = "a0123456789abcdef"


def claude_line(kind, second, uuid, parent, content, **extra):
    message = {"role": kind, "content": content}
    if kind == "assistant":
        message.update(id=f"msg-{uuid}", model="claude-sonnet-4-5")
    return {"type": kind, "uuid": uuid, "parentUuid": parent, "sessionId": ROOT, "isSidechain": True,
            "agentId": AGENT, "timestamp": f"2026-10-04T12:00:{second:02d}Z", "message": message, **extra}


def ordinary_lines(directory):
    return [
        claude_line("user", 0, "u1", None, "Look around", cwd=directory),
        claude_line("assistant", 1, "a1", "u1", [{"type": "text", "text": "Looking"}], cwd=directory),
    ]


def plan_doc_lines(directory):
    return [
        claude_line("user", 0, "u1", None, "Write the plan", cwd=directory),
        claude_line("assistant", 1, "a1", "u1", [{
            "type": "tool_use", "id": "toolu_w", "name": "Write",
            "input": {"file_path": f"{directory}/docs/plans/x.md", "content": "# Plan"},
        }], cwd=directory),
    ]


def title_lines(directory):
    return [
        claude_line("user", 0, "u1", None, "Rename", cwd=directory),
        {"type": "custom-title", "customTitle": "From the subagent", "sessionId": ROOT},
    ]


LINES = {"ordinary": ordinary_lines, "plan-doc": plan_doc_lines, "title": title_lines}


def run_claude_subagent_slice(provider_home, tmp_path, monkeypatch, case, *, known, hidden=False):
    """One slice of a Claude subagent file of ``case`` lines: its ``LiveSyncUpdates`` and the frames sent.

    ``known``: the subagent row exists (the slice runs in ``_locked_slice``); otherwise the watcher
    creates it first (the slice and its reads run in their own hops).
    """
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    directory = str(tmp_path / "repo")
    (tmp_path / "repo" / "docs" / "plans").mkdir(parents=True)
    project = Project.objects.create(id="-tmp-parent-frame", directory=directory)
    root = Session.objects.create(id=ROOT, project=project, provider=Provider.CLAUDE_CODE, file_path=f"{ROOT}.jsonl",
                                  user_message_count=1, title="Root title", title_origin="auto", hidden=hidden)
    watcher = ClaudeCodeSessionsWatcher()
    if known:
        Session.objects.create(id=AGENT, project=project, provider=Provider.CLAUDE_CODE, type=SessionType.SUBAGENT,
                               parent_session=root, file_path=f"{project.id}/{ROOT}/subagents/agent-{AGENT}.jsonl",
                               compute_version=watcher.get_compute().compute_version)
    path = provider_home.claude / "projects" / project.id / ROOT / "subagents" / f"agent-{AGENT}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"".join(orjson.dumps(line) + b"\n" for line in LINES[case](directory)))
    parsed = asyncio.run(watcher.parse_session_file(path))
    assert parsed is not None and parsed.type == SessionType.SUBAGENT

    results = []
    original_sync = watcher_module._sync_live_session_items

    def recording_sync(*args, **kwargs):
        result = original_sync(*args, **kwargs)
        results.append(result)
        return result

    monkeypatch.setattr(watcher_module, "_sync_live_session_items", recording_sync)
    sent = []

    async def group_send(group, envelope):
        sent.append(envelope["data"])

    async def scenario():
        channel = SimpleNamespace(group_send=AsyncMock(side_effect=group_send))
        await watcher._process_parsed_session_change(path, parsed, Change.modified, channel)

    run_with_writer(scenario)
    updates, = [result.updates for result in results]
    return updates, sent


def frames(sent, kind, session_id=None):
    return [message for message in sent if message["type"] == kind
            and (session_id is None or message.get("session", {}).get("id", message.get("session_id")) == session_id)]


@pytest.mark.parametrize("known", [True, False], ids=["locked-slice", "creation-path"])
def test_an_ordinary_subagent_slice_sends_no_parent_frame(provider_home, tmp_path, monkeypatch, known):
    updates, sent = run_claude_subagent_slice(provider_home, tmp_path, monkeypatch, "ordinary", known=known)
    assert updates.folded_ancestor_id is None
    assert ROOT not in updates.title_updated_session_ids
    assert frames(sent, "session_updated", ROOT) == []
    # The rest of the slice's frames still go out.
    assert len(frames(sent, "session_updated", AGENT)) == 1
    added, = frames(sent, "session_items_added", AGENT)
    assert [item["line_num"] for item in added["items"]] == [1, 2]
    assert added["parent_session_id"] == ROOT
    assert len(frames(sent, "project_updated")) == 1


@pytest.mark.parametrize("known", [True, False], ids=["locked-slice", "creation-path"])
def test_a_folded_plan_doc_sends_the_parent_row_once(provider_home, tmp_path, monkeypatch, known):
    updates, sent = run_claude_subagent_slice(provider_home, tmp_path, monkeypatch, "plan-doc", known=known)
    assert updates.folded_ancestor_id == ROOT
    root_frame, = frames(sent, "session_updated", ROOT)
    entry, = root_frame["session"]["plan_paths"]
    assert (entry["path"], entry["source"]) == ("docs/plans/x.md", "subagent")
    assert root_frame["session"]["plan_paths"] == Session.objects.get(id=ROOT).plan_paths
    # Order kept: the subagent row, its items, the parent row, the project.
    assert [message["type"] for message in sent[:4]] == [
        "session_updated", "session_items_added", "session_updated", "project_updated"]
    assert sent[2] is root_frame


@pytest.mark.parametrize("known", [True, False], ids=["locked-slice", "creation-path"])
def test_a_title_aimed_at_the_parent_sends_the_parent_row_once(provider_home, tmp_path, monkeypatch, known):
    updates, sent = run_claude_subagent_slice(provider_home, tmp_path, monkeypatch, "title", known=known)
    assert ROOT in updates.title_updated_session_ids
    assert updates.folded_ancestor_id is None
    root_frame, = frames(sent, "session_updated", ROOT)
    assert root_frame["session"]["title"] == "From the subagent" == Session.objects.get(id=ROOT).title
    # Sent with the slice's frames, before the project (not by the title broadcasts at the end).
    assert [message["type"] for message in sent[:4]] == [
        "session_updated", "session_items_added", "session_updated", "project_updated"]
    assert sent[2] is root_frame


@pytest.mark.parametrize("case", ["plan-doc", "title"])
def test_a_hidden_parent_gets_no_frame(provider_home, tmp_path, monkeypatch, case):
    updates, sent = run_claude_subagent_slice(provider_home, tmp_path, monkeypatch, case, known=True, hidden=True)
    assert updates.folded_ancestor_id == ROOT or ROOT in updates.title_updated_session_ids
    assert frames(sent, "session_updated", ROOT) == []
    assert len(frames(sent, "session_items_added", AGENT)) == 1


@pytest.mark.parametrize("plan_doc", [False, True])
def test_a_codex_subagent_slice_sends_the_parent_row_only_for_a_folded_plan_doc(provider_home, tmp_path,
                                                                                monkeypatch, plan_doc):
    """Codex subagents (flat parenthood: the parent is the tree root) take the same path."""
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

    monkeypatch.setattr(search, "is_initialized", lambda: False)
    directory = str(tmp_path / "repo")
    (tmp_path / "repo" / "docs" / "plans").mkdir(parents=True)
    project = Project.objects.create(id="codex-parent-frame", directory=directory)
    root = Session.objects.create(id="00000000-0000-4000-8000-000000000001", project=project,
                                  provider=Provider.CODEX, file_path="root.jsonl", user_message_count=1)
    child = "00000000-0000-4000-8000-000000000002"
    path = provider_home.codex / "sessions" / "2026" / "10" / "04" / f"rollout-{child}.jsonl"
    path.parent.mkdir(parents=True)
    records = [
        {"type": "session_meta", "payload": {
            "id": child, "cwd": directory,
            "source": {"subagent": {"thread_spawn": {"parent_thread_id": root.id}}},
        }},
        {"type": "response_item", "timestamp": "2026-10-04T12:00:00Z", "payload": {
            "type": "message", "role": "user", "content": [{"type": "input_text", "text": "Work"}],
        }},
    ]
    if plan_doc:
        records.append({"type": "response_item", "timestamp": "2026-10-04T12:00:01Z", "payload": {
            "type": "function_call", "name": "exec_command", "call_id": "c1",
            "arguments": orjson.dumps({"cmd": f"tee {directory}/docs/plans/x.md"}).decode(),
        }})
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    watcher = CodexSessionsWatcher()
    parsed = asyncio.run(watcher.parse_session_file(path))
    parsed.project_id = project.id
    results = []
    original_sync = watcher_module._sync_live_session_items

    def recording_sync(*args, **kwargs):
        result = original_sync(*args, **kwargs)
        results.append(result)
        return result

    monkeypatch.setattr(watcher_module, "_sync_live_session_items", recording_sync)
    sent = []

    async def group_send(group, envelope):
        sent.append(envelope["data"])

    run_with_writer(lambda: watcher._process_parsed_session_change(
        path, parsed, Change.added, SimpleNamespace(group_send=AsyncMock(side_effect=group_send))))
    updates, = [result.updates for result in results]
    assert Session.objects.get(id=child).parent_session_id == root.id
    assert len(frames(sent, "session_items_added", child)) == 1
    root_frames = frames(sent, "session_updated", root.id)
    if plan_doc:
        assert updates.folded_ancestor_id == root.id
        root_frame, = root_frames
        entry, = root_frame["session"]["plan_paths"]
        assert (entry["path"], entry["source"]) == ("docs/plans/x.md", "subagent")
    else:
        assert updates.folded_ancestor_id is None
        assert root_frames == []
