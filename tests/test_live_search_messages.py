"""A live slice hands its new chat messages to search exactly as the stored rows would give them."""

import hashlib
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


def run_slice(tmp_path, provider, session_type=SessionType.SESSION, timeline_since=None):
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
    result = compute.sync_session_slice(session.id, path, limits=LiveSyncLimits(), timeline_since=timeline_since)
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
    # The parsed records served the timeline capture inside the slice: they never reach the watcher.
    assert result.updates.message_records == ()
    # Injected TwiCC context never reaches search.
    assert not any("twicc:context" in message.text for message in result.updates.search_messages)


def test_subagent_slices_carry_nothing_to_index(tmp_path):
    _, result = run_slice(tmp_path, Provider.CLAUDE_CODE, SessionType.SUBAGENT)
    assert result.updates.new_line_nums
    assert result.updates.search_messages == ()


def _timeline(session):
    from twicc.core.models import TimelineDecision, TimelineEvent
    events = list(TimelineEvent.objects.filter(session_id=session.id).order_by("id").values_list(
        "kind", "occurred_at", "data", "dedupe_key"))
    decisions = list(TimelineDecision.objects.filter(session=session).order_by("created_at").values_list(
        "kind", "identity_key", "status", "occurred_at"))
    return events, decisions


@pytest.mark.parametrize("provider", list(Provider))
def test_the_timeline_capture_from_the_slice_equals_the_read_back(tmp_path, monkeypatch, provider):
    from datetime import timedelta
    from twicc.core.services import timeline_messages

    real = timeline_messages.record_indexed_messages
    runs = {}
    for path_name in ("memory", "read-back"):
        from twicc.core.models import LogicalTurn, TimelineDecision, TimelineEvent
        for model in (TimelineDecision, TimelineEvent, LogicalTurn, Session, Project):
            model.objects.all().delete()

        def capture(session_id, *, session=None, records=None, read_back=path_name == "read-back", **kwargs):
            if read_back:
                session = records = None
            return real(session_id, session=session, records=records, **kwargs)

        monkeypatch.setattr(timeline_messages, "record_indexed_messages", capture)
        project = Project.objects.create(id="search-project", directory="/tmp/search")
        # A fixed incarnation: the events carry it, and their dedupe keys hash it.
        session = Session.objects.create(id="search-session", project=project, provider=provider,
                                         file_path="search-session", storage_incarnation="fixed-incarnation")
        records = claude_records() if provider == Provider.CLAUDE_CODE else codex_records(session.id)
        path = tmp_path / f"{path_name}.jsonl"
        path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
        compute = compute_for(provider)
        since = datetime(2026, 10, 4, tzinfo=UTC) - timedelta(days=1)
        while compute.sync_session_slice(session.id, path, limits=LiveSyncLimits(1), timeline_since=since).has_more:
            pass
        runs[path_name] = _timeline(session)
    assert runs["memory"] == runs["read-back"]
    assert runs["memory"][0] or runs["memory"][1], "the scenario captures something"


def test_the_capture_reads_neither_the_session_nor_the_new_lines_back(tmp_path, monkeypatch):
    from twicc.core.services import timeline_messages

    # Recorded, not raised: the capture logs and swallows its own errors.
    reads, gets, captured = [], [], []
    real_read = timeline_messages._read
    monkeypatch.setattr(timeline_messages, "_read", lambda *args: reads.append(args) or real_read(*args))
    manager = timeline_messages.Session.objects
    real_get = manager.get
    real = timeline_messages.record_indexed_messages

    def spy(*args, **kwargs):
        monkeypatch.setattr(manager, "get", lambda *a, **k: gets.append(k) or real_get(*a, **k))
        try:
            captured.append(True)
            return real(*args, **kwargs)
        finally:
            monkeypatch.setattr(manager, "get", real_get)
    monkeypatch.setattr(timeline_messages, "record_indexed_messages", spy)
    # With a timeline start, the capture goes all the way (without one it stops before reading).
    run_slice(tmp_path, Provider.CODEX, timeline_since=datetime(2026, 10, 3, tzinfo=UTC))
    assert captured, "the capture ran"
    assert reads == []
    assert gets == []


def test_an_enriched_tool_result_reaches_the_capture_as_stored(tmp_path, monkeypatch):
    from twicc.core.services import timeline_messages
    from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute

    def enrich(self, parsed, session_id, line_num):
        return orjson.dumps({**parsed, "toolUseResult": {"originalFile": "enriched"}}).decode()
    monkeypatch.setattr(ClaudeCodeSessionCompute, "transform_tool_result_with_cache", enrich)
    seen = {}
    real = timeline_messages.record_indexed_messages

    def spy(session_id, *, records=None, **kwargs):
        for item, parsed in records or ():
            seen[item.line_num] = parsed
        return real(session_id, records=records, **kwargs)
    monkeypatch.setattr(timeline_messages, "record_indexed_messages", spy)
    session, _ = run_slice(tmp_path, Provider.CLAUDE_CODE)
    # Line 4 is the tool result: its record is its stored, enriched content.
    stored = SessionItem.objects.get(session=session, line_num=4)
    load_current([stored])
    from twicc.core.content_storage.readers import effective_current
    assert seen[4] == orjson.loads(effective_current(stored))
    assert seen[4]["toolUseResult"] == {"originalFile": "enriched"}


@pytest.mark.parametrize("reused", ["none", "plain", "compressed"])
def test_a_live_slice_promotes_only_a_reused_compressed_content(tmp_path, content_row_factory, reused):
    """Hot contents are inserted plain: only a reused compressed row can need the promotion's reads."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from twicc.core.models import SessionItemContent

    project = Project.objects.create(id="promote-project", directory="/tmp/promote")
    session = Session.objects.create(id="promote-session", project=project, provider=Provider.CODEX,
                                     file_path="promote-session")
    records = codex_records(session.id)
    path = tmp_path / "promote-session.jsonl"
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    # The second line, already stored for another session (plain or compressed).
    line = orjson.dumps(records[1]).decode()
    if reused != "none":
        content_row_factory(line, reused == "compressed", "codex", session_ids=["elsewhere"])
    compute = compute_for(Provider.CODEX)
    with CaptureQueriesContext(connection) as queries:
        compute.sync_session_slice(session.id, path, limits=LiveSyncLimits())
    stored = SessionItemContent.objects.get(sha256=hashlib.sha256(line.encode()).digest())
    assert stored.codec == "plain"
    assert bytes(stored.payload) == line.encode()
    # The promotion's own check (the stored non-plain contents of the inserted lines) runs only then.
    checks = [q["sql"] for q in queries.captured_queries
              if 'FROM "core_sessionitemcontent"' in q["sql"] and '"codec" = ' in q["sql"] and "NOT" in q["sql"]]
    assert bool(checks) is (reused == "compressed"), checks
