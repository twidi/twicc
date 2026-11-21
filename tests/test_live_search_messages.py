"""A live slice hands its new chat messages to search exactly as the stored rows would give them."""

from datetime import UTC, datetime

import orjson
import pytest

from twicc.core.content_storage.readers import load_current
from twicc.core.enums import ItemKind, Provider
from twicc.core.models import Project, Session, SessionItem, SessionType
from twicc.providers.helpers import get_provider_helpers
from twicc.providers.live_sync import LiveSyncLimits

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("frozen_now"),
    # The lines are dated 2026-10-04: one day later, the content storage sees a hot session.
    pytest.mark.frozen_now_at(datetime(2026, 10, 5, 12, tzinfo=UTC)),
]

TS = "2026-10-04T12:00:00Z"


def claude_records():
    def assistant(uuid, content):
        return {"type": "assistant", "uuid": uuid, "timestamp": TS, "message": {
            "id": f"msg-{uuid}", "role": "assistant", "model": "claude-sonnet-4-5", "content": content}}
    return [
        {"type": "user", "uuid": "u1", "timestamp": TS, "cwd": "/tmp/search", "message": {
            "role": "user", "content": "<twicc:context>\nsession_id: s\n</twicc:context>\nFind the slow query"}},
        assistant("a1", [{"type": "text", "text": "Looking at the planner"}]),
        assistant("a2", [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]),
        {"type": "user", "uuid": "u2", "timestamp": TS, "message": {
            "role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}},
        assistant("a3", [{"type": "thinking", "thinking": "hmm"}]),
        {"type": "user", "uuid": "u3", "timestamp": TS, "message": {
            "role": "user", "content": [{"type": "text", "text": "And the index?"}]}},
        # A message with no text at all: nothing to index.
        {"type": "user", "uuid": "u4", "timestamp": TS, "message": {"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}]}},
    ]


def codex_records(session_id):
    def completed(item):
        return {"type": "event_msg", "timestamp": TS, "payload": {
            "type": "item_completed", "turn_id": "turn-one", "item": item}}
    return [
        {"type": "session_meta", "payload": {"id": session_id, "cwd": "/tmp/search", "source": "cli",
                                              "history_mode": "paginated"}},
        completed({"type": "UserMessage", "id": "m1", "content": [
            {"type": "text", "text": "Find the slow query", "text_elements": []}]}),
        completed({"type": "AgentMessage", "id": "m2", "content": [{"type": "Text", "text": "Looking at it"}]}),
    ]


def compute_for(provider):
    if provider == Provider.CLAUDE_CODE:
        from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
        return ClaudeCodeSessionCompute()
    from twicc.providers.codex.compute import CodexSessionCompute
    return CodexSessionCompute()


def run_slice(tmp_path, provider, session_type=SessionType.SESSION):
    project = Project.objects.create(id="search-project", directory="/tmp/search")
    parent = None
    if session_type == SessionType.SUBAGENT:
        parent = Session.objects.create(id="search-parent", project=project, provider=provider, file_path="parent")
    session = Session.objects.create(id="search-session", project=project, provider=provider, type=session_type,
                                     parent_session=parent, file_path="search-session")
    records = claude_records() if provider == Provider.CLAUDE_CODE else codex_records(session.id)
    path = tmp_path / "search-session.jsonl"
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    compute = compute_for(provider)
    result = compute.sync_session_slice(session.id, path, limits=LiveSyncLimits())
    return session, result


@pytest.mark.parametrize("provider", list(Provider))
def test_slice_messages_are_what_the_stored_rows_index(tmp_path, provider):
    session, result = run_slice(tmp_path, provider)
    helpers = get_provider_helpers(provider)
    rows = list(SessionItem.objects.filter(
        session=session, kind__in=[ItemKind.USER_MESSAGE, ItemKind.ASSISTANT_MESSAGE]).order_by("line_num"))
    load_current(rows)
    # What the watcher indexed when it read the new rows back.
    expected = [
        (row.line_num, helpers.extract_indexable_text(row),
         "user" if row.kind == ItemKind.USER_MESSAGE else "assistant", row.timestamp)
        for row in rows if helpers.extract_indexable_text(row)
    ]
    assert len(expected) >= 2, expected
    if provider == Provider.CLAUDE_CODE:
        # The image-only message is a user message row without text.
        assert any(row.kind == ItemKind.USER_MESSAGE and not helpers.extract_indexable_text(row) for row in rows)
    assert [tuple(message) for message in result.updates.search_messages] == expected
    # Injected TwiCC context never reaches search.
    assert not any("twicc:context" in message.text for message in result.updates.search_messages)


def test_subagent_slices_carry_nothing_to_index(tmp_path):
    _, result = run_slice(tmp_path, Provider.CLAUDE_CODE, SessionType.SUBAGENT)
    assert result.updates.new_line_nums
    assert result.updates.search_messages == ()
