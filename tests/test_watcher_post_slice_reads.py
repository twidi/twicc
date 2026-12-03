"""The reads after a live slice run in one pass on the writer's worker, not on the shared thread."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from django.db.models import F
from watchfiles import Change

from twicc import search
from twicc.core.content_storage.readers import load_current
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionItem, SessionType
from twicc.core.serializers import serialize_session_item
from twicc.providers import sessions_watcher as watcher_module
from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
from twicc.providers.sessions_watcher import ParsedSessionFile
from tests.db_write_helpers import run_with_writer

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("frozen_now"),
    # The lines are dated 2026-10-04: one day later, the content storage sees a hot session.
    pytest.mark.frozen_now_at(datetime(2026, 10, 5, 12, tzinfo=UTC)),
]


def test_a_slice_broadcasts_what_one_read_pass_returns(provider_home, monkeypatch):
    # The former one-call-per-read helpers must not run: each queued on the shared thread,
    # write lock held.
    async def shared_thread_read(*args):
        raise AssertionError("a post-slice read went through the shared thread")
    for name in ("refresh_session", "get_session_items", "get_items_metadata", "update_project_metadata",
                 "refresh_project"):
        monkeypatch.setattr(watcher_module, name, shared_thread_read)
    monkeypatch.setattr(search, "is_initialized", lambda: False)

    # The new items' texts come from the slice: the read pass decodes no content.
    def content_read(items):
        raise AssertionError("the read pass decoded a stored content")
    monkeypatch.setattr(watcher_module, "load_current", content_read)

    path = provider_home.claude / "projects" / "-tmp-reads" / "reads-session.jsonl"
    path.parent.mkdir(parents=True)
    records = [
        # Stored without its TwiCC context block: the broadcast carries the stored text, not the line.
        {"type": "user", "uuid": "u1", "timestamp": "2026-10-04T12:00:00Z", "cwd": "/tmp/reads",
         "message": {"role": "user", "content": "<twicc:context>\nkey: value\n</twicc:context>\nRead it once"}},
        # Two tool calls in a row: the second extends the group the first opened, in SQL, after the
        # first was inserted with its own group end. The broadcast carries the stored metadata.
        {"type": "assistant", "uuid": "a0", "timestamp": "2026-10-04T12:00:01Z", "message": {
            "id": "msg-a0", "role": "assistant", "model": "claude-sonnet-4-5",
            "content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/tmp/reads/a"}}]}},
        {"type": "user", "uuid": "r1", "timestamp": "2026-10-04T12:00:02Z", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "a"}]}},
        {"type": "assistant", "uuid": "a2", "timestamp": "2026-10-04T12:00:03Z", "message": {
            "id": "msg-a2", "role": "assistant", "model": "claude-sonnet-4-5",
            "content": [{"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": "/tmp/reads/b"}}]}},
        {"type": "user", "uuid": "r2", "timestamp": "2026-10-04T12:00:04Z", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t2", "content": "b"}]}},
        {"type": "assistant", "uuid": "a1", "timestamp": "2026-10-04T12:00:05Z", "message": {
            "id": "msg-a1", "role": "assistant", "model": "claude-sonnet-4-5",
            "content": [{"type": "text", "text": "Done"}]}},
    ]
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    watcher = ClaudeCodeSessionsWatcher()
    project = Project.objects.create(id="-tmp-reads", directory="/tmp/reads")
    session = Session.objects.create(id="reads-session", project=project, provider=Provider.CLAUDE_CODE,
                                     compute_version=watcher.get_compute().compute_version,
                                     title="Known", title_origin="user")
    parsed = ParsedSessionFile(project.id, session.id, SessionType.SESSION, str(path))
    sent = []

    async def group_send(group, envelope):
        sent.append(envelope["data"])

    async def scenario():
        channel = SimpleNamespace(group_send=AsyncMock(side_effect=group_send))
        await watcher._process_parsed_session_change(path, parsed, Change.modified, channel)

    run_with_writer(scenario)

    by_type = {}
    for message in sent:
        by_type.setdefault(message["type"], []).append(message)
    items = list(SessionItem.objects.filter(session=session).order_by("line_num"))
    load_current(items)
    added, = by_type["session_items_added"]
    assert added["items"] == [serialize_session_item(item) for item in items]
    assert "twicc:context" not in added["items"][0]["content"]
    # The case the read-back metadata covers: a group the slice extended after inserting its head.
    assert any(item.group_tail is not None and item.group_tail > item.line_num for item in items)
    session.refresh_from_db()
    assert by_type["session_updated"][0]["session"]["user_message_count"] == session.user_message_count == 1
    project.refresh_from_db()
    assert project.sessions_count == 1
    assert by_type["project_updated"][-1]["project"]["sessions_count"] == 1


def _project_queries(queries):
    """The reads and writes of the project metadata: the sessions count, the latest date, the update."""
    sqls = [query["sql"] for query in queries]
    return {
        "count": sum("COUNT(" in sql and 'FROM "core_session"' in sql for sql in sqls),
        "mtime": sum('"core_session"."mtime"' in sql and "ORDER BY" in sql and "COUNT(" not in sql for sql in sqls),
        "update": sum(sql.startswith('UPDATE "core_project"') for sql in sqls),
    }


def _counted_session(project, session_id, mtime, **fields):
    return Session.objects.create(id=session_id, project=project, provider=Provider.CLAUDE_CODE,
                                  created_at=datetime(2026, 10, 4, tzinfo=UTC), user_message_count=1, mtime=mtime,
                                  file_path=session_id, **fields)


@pytest.mark.parametrize("recount", [False, True])
def test_project_update_after_a_slice_counts_only_when_asked(recount):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from twicc.projects import update_project_metadata_after_slice

    project = Project.objects.create(id="after-slice", directory="/tmp/after-slice", sessions_count=1, mtime=100)
    _counted_session(project, "one", 100)
    _counted_session(project, "two", 250)  # Counted, but the stored count still says 1.
    with CaptureQueriesContext(connection) as queries:
        update_project_metadata_after_slice(project, recount=recount)
    project.refresh_from_db()
    assert (project.sessions_count, project.mtime) == (2 if recount else 1, 250)
    assert _project_queries(queries.captured_queries) == {"count": int(recount), "mtime": 1, "update": 1}


def test_project_update_after_a_slice_corrects_a_drifted_date_and_writes_only_changes():
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from twicc.projects import update_project_metadata_after_slice

    project = Project.objects.create(id="drifted", directory="/tmp/drifted", sessions_count=1, mtime=999)
    _counted_session(project, "only", 100)
    _counted_session(project, "gone", 500, stale=True)  # Stale: never the project's date.
    update_project_metadata_after_slice(project, recount=False)
    project.refresh_from_db()
    assert project.mtime == 100
    with CaptureQueriesContext(connection) as queries:
        update_project_metadata_after_slice(project, recount=False)
    assert _project_queries(queries.captured_queries)["update"] == 0


@pytest.mark.parametrize("case", ["subagent", "first-message", "next-message"])
def test_reads_after_a_slice_recount_the_project_only_when_the_session_may_change_it(case):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    project = Project.objects.create(id="reads-project", directory="/tmp/reads-project", sessions_count=0, mtime=0)
    root = Session.objects.create(id="root", project=project, provider=Provider.CLAUDE_CODE, file_path="root",
                                  created_at=datetime(2026, 10, 4, tzinfo=UTC))
    session = root
    if case == "subagent":
        session = Session.objects.create(id="child", project=project, provider=Provider.CLAUDE_CODE, file_path="child",
                                         type=SessionType.SUBAGENT, parent_session=root,
                                         created_at=datetime(2026, 10, 4, tzinfo=UTC))
    elif case == "next-message":
        Session.objects.filter(id=root.id).update(user_message_count=1)
        session.refresh_from_db()
    before = Session.objects.get(id=session.id)  # The row as the watcher held it before the slice.
    # The slice: a user message and a later file date.
    Session.objects.filter(id=session.id).update(user_message_count=F("user_message_count") + 1, mtime=300)
    SessionItem.objects.create(session=session, line_num=1, content="{}")
    parent = root if case == "subagent" else None
    # Another writer moved the project (its costs): the broadcast object carries it.
    Project.objects.filter(id=project.id).update(total_cost="1.5")
    with CaptureQueriesContext(connection) as queries:
        watcher_module._read_after_slice(before, project, parent, [1], [], case == "subagent")
    assert str(project.total_cost) == "1.500000"
    counted = _project_queries(queries.captured_queries)
    assert counted["count"] == (1 if case == "first-message" else 0)
    assert counted["mtime"] == (0 if case == "subagent" else 1)
    project.refresh_from_db()
    if case == "subagent":
        assert (project.sessions_count, project.mtime) == (0, 0)
    else:
        assert project.mtime == 300
        assert project.sessions_count == (1 if case == "first-message" else 0)


def test_a_codex_slice_broadcasts_the_stored_texts_of_its_rewritten_lines(provider_home, monkeypatch):
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

    monkeypatch.setattr(search, "is_initialized", lambda: False)
    monkeypatch.setattr(watcher_module, "load_current", lambda items: (_ for _ in ()).throw(AssertionError("read")))
    session_id = "00000000-0000-4000-8000-000000000077"
    path = provider_home.codex / "sessions" / "2026" / "10" / "04" / f"rollout-{session_id}.jsonl"
    path.parent.mkdir(parents=True)
    records = [
        {"type": "session_meta", "payload": {"id": session_id, "cwd": "/tmp/codex-reads", "source": "cli"}},
        {"type": "event_msg", "timestamp": "2026-10-04T12:00:00Z", "payload": {
            "type": "item_completed", "thread_id": session_id, "turn_id": "t1",
            "item": {"id": "u1", "type": "UserMessage", "content": [{"type": "text", "text": "Work"}]}}},
        # Stored without its history copy: the broadcast must carry that stored text.
        {"timestamp": "2026-10-04T12:00:01Z", "type": "compacted", "payload": {
            "message": "", "replacement_history": [{"type": "message", "role": "user", "content": []}]}},
    ]
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    Project.objects.create(id="codex-reads", directory="/tmp/codex-reads")
    watcher = CodexSessionsWatcher()
    parsed = asyncio.run(watcher.parse_session_file(path))
    parsed.project_id = "codex-reads"
    sent = []

    async def group_send(group, envelope):
        sent.append(envelope["data"])

    run_with_writer(lambda: watcher._process_parsed_session_change(
        path, parsed, Change.added, SimpleNamespace(group_send=AsyncMock(side_effect=group_send))))
    added, = [message for message in sent if message["type"] == "session_items_added"]
    monkeypatch.undo()
    items = list(SessionItem.objects.filter(session_id=session_id).order_by("line_num"))
    load_current(items)
    assert added["items"] == [serialize_session_item(item) for item in items]
    assert "replacement_history" not in added["items"][2]["content"]


@pytest.mark.parametrize("refresh_parent", [False, True])
def test_reads_after_a_slice_send_the_modified_lines_metadata_and_refresh_the_parent_only_when_asked(
        refresh_parent):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from twicc.core.serializers import serialize_session_items_metadata

    project = Project.objects.create(id="modified-project", directory="/tmp/modified")
    root = Session.objects.create(id="modified-root", project=project, provider=Provider.CLAUDE_CODE,
                                  file_path="modified-root", user_message_count=1)
    child = Session.objects.create(id="modified-child", project=project, provider=Provider.CLAUDE_CODE,
                                   file_path="modified-child", type=SessionType.SUBAGENT, parent_session=root)
    for line in (1, 2, 3):
        SessionItem.objects.create(session=child, line_num=line, content="{}", display_level=1,
                                   group_head=1 if line > 1 else None, group_tail=3)
    parent = Session.objects.get(id=root.id)
    # The slice folded a plan doc into the parent (another row than the one the watcher holds).
    folded = [{"path": "docs/plans/x.md", "exists": True, "source": "subagent"}]
    Session.objects.filter(id=root.id).update(plan_paths=folded)
    kwargs = {"refresh_parent": True} if refresh_parent else {}
    with CaptureQueriesContext(connection) as queries:
        reads = watcher_module._read_after_slice(child, project, parent, [3], [1], True, {3: "{}"}, **kwargs)
    assert [item["line_num"] for item in reads.new_items] == [3]
    assert reads.updated_metadata == serialize_session_items_metadata(
        SessionItem.objects.filter(session=child, line_num__in=[1]))
    assert [row["line_num"] for row in reads.updated_metadata] == [1]
    # The parent is read back only when the caller says the slice changed it (the default: no read).
    parent_reads = [query["sql"] for query in queries.captured_queries
                    if 'FROM "core_session"' in query["sql"] and root.id in query["sql"]]
    assert len(parent_reads) == int(refresh_parent)
    assert parent.plan_paths == (folded if refresh_parent else [])


def test_reads_after_a_slice_read_a_new_line_s_content_the_slice_did_not_hand_over():
    project = Project.objects.create(id="fallback-project", directory="/tmp/fallback")
    session = Session.objects.create(id="fallback", project=project, provider=Provider.CLAUDE_CODE,
                                     file_path="fallback", user_message_count=1)
    SessionItem.objects.create(session=session, line_num=1, content='{"stored": 1}')
    SessionItem.objects.create(session=session, line_num=2, content='{"stored": 2}')
    reads = watcher_module._read_after_slice(session, project, None, [1, 2], [], False, {1: '{"stored": 1}'})
    assert [item["content"] for item in reads.new_items] == ['{"stored": 1}', '{"stored": 2}']
