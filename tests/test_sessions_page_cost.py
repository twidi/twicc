"""The session list page reads what it sends and no more (``views._load_sessions_page``).

The page is chosen by sorting the ids alone: sorting whole rows made SQLite
carry every matching session (``system_prompt_addendum`` included) through a
temporary b-tree. The data dir is resolved once per page, not once per
session. These tests pin that work, not its timing.
"""

import asyncio
import threading
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from twicc import paths, views
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.views import _get_sessions_page, _load_sessions_page

PROJECT_ID = "-sessions-page-cost"


def _make_sessions(count, *, first=0):
    project, _ = Project.objects.get_or_create(id=PROJECT_ID, defaults={"directory": "/tmp/sessions-page-cost"})
    now = timezone.now()
    for index in range(first, first + count):
        Session.objects.create(
            id=f"page-cost-{index}", file_path=f"/tmp/sessions-page-cost/{index}.jsonl", project=project,
            provider=Provider.CLAUDE_CODE.value, type=SessionType.SESSION, created_at=now,
            user_message_count=1, mtime=now.timestamp() - index, system_prompt_addendum="x" * 10_000,
        )


def _visible():
    return Session.objects.filter(project_id=PROJECT_ID, type=SessionType.SESSION, hidden=False)


def _page_queries(limit):
    with CaptureQueriesContext(connection) as captured:
        page = _load_sessions_page(_visible(), limit)
    return page, [query["sql"] for query in captured.captured_queries if query["sql"].startswith("SELECT")]


@pytest.mark.django_db
def test_the_sorted_statement_reads_only_the_ids():
    _make_sessions(5)
    page, selects = _page_queries(3)
    assert [session["id"] for session in page["sessions"]] == ["page-cost-0", "page-cost-1", "page-cost-2"]
    assert page["has_more"] is True
    sorted_selects = [sql for sql in selects if "ORDER BY" in sql]
    assert len(sorted_selects) == 1
    assert sorted_selects[0].startswith('SELECT "core_session"."id" AS "pk" FROM')
    # Only the page's rows are read whole, and nothing sorts them again.
    assert len(selects) == 2


@pytest.mark.django_db
def test_the_statement_count_does_not_grow_with_the_page():
    _make_sessions(2)
    _, few = _page_queries(1000)
    _make_sessions(30, first=2)
    page, many = _page_queries(1000)
    assert len(page["sessions"]) == 32
    assert len(many) == len(few)


@pytest.mark.django_db
def test_the_data_dir_is_resolved_once_per_page():
    _make_sessions(6)
    calls = []
    real = paths.get_artifacts_dir

    def counting():
        calls.append(1)
        return real()

    with patch.object(paths, "get_artifacts_dir", counting):
        page = _load_sessions_page(_visible(), 1000)
    assert len(calls) == 1
    assert [session["artifacts_dir"] for session in page["sessions"]] == [
        str(paths.get_session_artifacts_dir(f"page-cost-{index}")) for index in range(6)
    ]


@pytest.mark.django_db(transaction=True)
def test_the_page_is_serialized_off_the_event_loop():
    _make_sessions(2)
    threads = []
    real = views.serialize_sessions

    def recording(sessions):
        threads.append(threading.current_thread())
        return real(sessions)

    async def run():
        with patch.object(views, "serialize_sessions", recording):
            page = await _get_sessions_page(PROJECT_ID, None, limit=10)
        return page, threading.current_thread()

    page, loop_thread = asyncio.run(run())
    assert [session["id"] for session in page["sessions"]] == ["page-cost-0", "page-cost-1"]
    assert threads and all(thread is not loop_thread for thread in threads)


@pytest.mark.django_db(transaction=True)
def test_the_ids_and_the_rows_are_read_in_one_snapshot():
    # Two statements: a session deleted or changed between them would be missing
    # from the rows (a 500) or out of step with the page. One atomic block keeps
    # both in the same read snapshot.
    _make_sessions(4)
    seen = []

    def record(execute, sql, params, many, context):
        if sql.startswith("SELECT") and '"core_session"' in sql:
            blocks = connection.atomic_blocks
            # Keep the block object itself: an id() of a freed block can be reused by
            # a second, separate block at the same address.
            seen.append((connection.in_atomic_block, blocks[0] if blocks else None))
        return execute(sql, params, many, context)

    assert not connection.in_atomic_block
    with connection.execute_wrapper(record):
        page = _load_sessions_page(_visible(), 2)
    assert [session["id"] for session in page["sessions"]] == ["page-cost-0", "page-cost-1"]
    assert len(seen) == 2
    assert all(in_block for in_block, _ in seen)
    assert seen[0][1] is not None and seen[0][1] is seen[1][1]
