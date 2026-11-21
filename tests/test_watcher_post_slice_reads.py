"""The reads after a live slice run in one pass on the writer's worker, not on the shared thread."""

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

    path = provider_home.claude / "projects" / "-tmp-reads" / "reads-session.jsonl"
    path.parent.mkdir(parents=True)
    records = [
        {"type": "user", "uuid": "u1", "timestamp": "2026-10-04T12:00:00Z", "cwd": "/tmp/reads",
         "message": {"role": "user", "content": "Read it once"}},
        {"type": "assistant", "uuid": "a1", "timestamp": "2026-10-04T12:00:01Z", "message": {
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
        update_project_metadata_after_slice(project.id, recount=recount)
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
    update_project_metadata_after_slice(project.id, recount=False)
    project.refresh_from_db()
    assert project.mtime == 100
    with CaptureQueriesContext(connection) as queries:
        update_project_metadata_after_slice(project.id, recount=False)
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
    with CaptureQueriesContext(connection) as queries:
        watcher_module._read_after_slice(before, project, parent, [1], [], case == "subagent")
    counted = _project_queries(queries.captured_queries)
    assert counted["count"] == (1 if case == "first-message" else 0)
    assert counted["mtime"] == (0 if case == "subagent" else 1)
    project.refresh_from_db()
    if case == "subagent":
        assert (project.sessions_count, project.mtime) == (0, 0)
    else:
        assert project.mtime == 300
        assert project.sessions_count == (1 if case == "first-message" else 0)
