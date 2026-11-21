"""The reads after a live slice run in one pass on the writer's worker, not on the shared thread."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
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
