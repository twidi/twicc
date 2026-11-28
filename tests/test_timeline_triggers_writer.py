"""The ``turn_trigger.received`` writer and the expected cron / wake-up prompt lines (spec 2026-11-27 §5, §6, §8)."""

import logging
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tests.timeline_helpers import log_records_of
from twicc.agent.turn_triggers import TriggerCause, TriggerSource
from twicc.core.models import Project, Session, TimelineEvent
from twicc.core.services.timeline_triggers import (
    LINE_EXPECTATIONS,
    TriggerWrite,
    capture_trigger_lines,
    prompt_text,
    record_turn_trigger,
)
from twicc.core.timeline import TimelineKind

pytestmark = pytest.mark.django_db


@pytest.fixture
def session():
    session = Session.objects.create(id=f"trigger-{uuid4()}", project=Project.objects.create(id=f"p-{uuid4()}"),
                                     provider="claude_code", file_path="trigger.jsonl")
    yield session
    LINE_EXPECTATIONS._by_session.pop(session.id, None)  # Test isolation: the registry is process-wide.


def make_write(session, cause, *, storage_incarnation="inc-1", history_epoch=3):
    return TriggerWrite(session_id=session.id, project_id=session.project_id, provider="claude_code",
                        occurred_at=timezone.now(), cause=cause, storage_incarnation=storage_incarnation,
                        history_epoch=history_epoch)


def trigger_events(session):
    return list(TimelineEvent.objects.filter(session_id=session.id, kind=TimelineKind.TURN_TRIGGER_RECEIVED))


def user_line(uuid, content):
    return {"uuid": uuid, "type": "user", "message": {"role": "user", "content": content}}


def test_record_turn_trigger_writes_one_event_with_payload(session):
    text = 'Background command "x" completed (exit code 0)'
    cause = TriggerCause(source=TriggerSource.BACKGROUND_TASK, text=text, status="completed", key="task:t1")
    write = make_write(session, cause)

    event = record_turn_trigger(write, text=text)

    assert event is not None
    assert trigger_events(session) == [event]
    event.refresh_from_db()
    assert event.data == {"source": "background_task", "text": text, "status": "completed",
                          "storage_incarnation": "inc-1", "history_epoch": 3}
    assert event.actor == "system"
    assert event.via is None
    assert event.provider == "claude_code"
    assert event.occurred_at == write.occurred_at
    assert event.dedupe_key is None


def test_record_turn_trigger_uses_captured_origin_for_attachments_only(session):
    origin = {"actor": "agent", "via": "mcp_internal", "actor_ref": "parent-session", "actor_name": "Parent"}
    cause = TriggerCause(source=TriggerSource.ATTACHMENTS_ONLY, attachment_count=2, origin=origin, key="tok")

    event = record_turn_trigger(make_write(session, cause, storage_incarnation=None, history_epoch=None), text=None)

    event.refresh_from_db()
    assert event.data == {"source": "attachments_only", "attachment_count": 2}
    assert (event.actor, event.via, event.actor_ref, event.actor_name) == ("agent", "mcp_internal", "parent-session", "Parent")


def test_record_turn_trigger_keeps_the_source_ref(session):
    source_ref = {"kind": "claude_uuid", "native_id": "u1", "turn_id": None}
    cause = TriggerCause(source=TriggerSource.CRON, line_uuid="u1", source_ref=source_ref, key="u1")

    event = record_turn_trigger(make_write(session, cause), text="Scheduled check")

    event.refresh_from_db()
    assert event.data["source_refs"] == [source_ref]
    assert event.data["text"] == "Scheduled check"


def test_record_turn_trigger_never_raises(session, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("twicc.core.services.timeline_triggers.record_event_sync", boom)
    cause = TriggerCause(source=TriggerSource.UNKNOWN, key="c1")

    assert record_turn_trigger(make_write(session, cause), text=None) is None


def test_record_turn_trigger_makes_no_read(session):
    cause = TriggerCause(source=TriggerSource.UNKNOWN, key="c1")
    write = make_write(session, cause)

    with CaptureQueriesContext(connection) as queries:
        record_turn_trigger(write, text=None)

    statements = [query["sql"].lstrip().upper() for query in queries.captured_queries]
    statements = [sql for sql in statements if not sql.startswith(("SAVEPOINT", "RELEASE SAVEPOINT"))]
    assert len([sql for sql in statements if sql.startswith("INSERT")]) == 1, statements
    assert not [sql for sql in statements if sql.startswith("SELECT")], statements
    assert len(statements) == 1, statements


def test_capture_stores_text_until_armed(session):
    LINE_EXPECTATIONS.expect(session.id, "u1")
    item = SimpleNamespace(line_num=1)

    capture_trigger_lines(session.id, [(item, user_line("u1", "Scheduled check of the build"))])

    assert trigger_events(session) == []
    assert LINE_EXPECTATIONS.text_for(session.id, "u1") == "Scheduled check of the build"
    assert LINE_EXPECTATIONS.has(session.id)


def test_capture_ignores_unexpected_lines(session, django_assert_num_queries):
    LINE_EXPECTATIONS.expect(session.id, "u1")

    with django_assert_num_queries(0):
        capture_trigger_lines(session.id, [(SimpleNamespace(line_num=1), user_line("other", "Not the prompt"))])

    assert LINE_EXPECTATIONS.text_for(session.id, "u1") is None
    assert LINE_EXPECTATIONS.text_for(session.id, "other") is None


def test_slice_writes_armed_cron_trigger_once(session, django_capture_on_commit_callbacks):
    source_ref = {"kind": "claude_uuid", "native_id": "u1", "turn_id": None}
    cause = TriggerCause(source=TriggerSource.CRON, line_uuid="u1", source_ref=source_ref, key="u1")
    LINE_EXPECTATIONS.expect(session.id, "u1")
    LINE_EXPECTATIONS.arm(session.id, "u1", make_write(session, cause))
    record = (SimpleNamespace(line_num=1), user_line("u1", [{"type": "text", "text": "Scheduled check"}]))

    with django_capture_on_commit_callbacks(execute=True):
        capture_trigger_lines(session.id, [record])
        # Written means committed: the expectation stays until the commit.
        assert LINE_EXPECTATIONS.has(session.id)

    events = trigger_events(session)
    assert len(events) == 1
    assert events[0].data["text"] == "Scheduled check"
    assert events[0].data["source"] == "cron"
    assert not LINE_EXPECTATIONS.has(session.id)

    with django_capture_on_commit_callbacks(execute=True):
        capture_trigger_lines(session.id, [record])
    assert len(trigger_events(session)) == 1


def armed_cron(session, line_uuid="u1"):
    source_ref = {"kind": "claude_uuid", "native_id": line_uuid, "turn_id": None}
    cause = TriggerCause(source=TriggerSource.CRON, line_uuid=line_uuid, source_ref=source_ref, key=line_uuid)
    LINE_EXPECTATIONS.expect(session.id, line_uuid)
    LINE_EXPECTATIONS.arm(session.id, line_uuid, make_write(session, cause))
    return (SimpleNamespace(line_num=1), user_line(line_uuid, "Scheduled check"))


def test_same_armed_line_twice_in_one_batch_writes_once(session, django_capture_on_commit_callbacks):
    record = armed_cron(session)

    with django_capture_on_commit_callbacks(execute=True):
        capture_trigger_lines(session.id, [record, record])

    assert len(trigger_events(session)) == 1
    assert not LINE_EXPECTATIONS.has(session.id)


def test_rolled_back_slice_keeps_the_armed_write_for_the_retry(session, django_capture_on_commit_callbacks):
    record = armed_cron(session)

    with pytest.raises(RuntimeError), transaction.atomic():
        capture_trigger_lines(session.id, [record])
        raise RuntimeError("slice retried")

    assert trigger_events(session) == []
    assert LINE_EXPECTATIONS.has(session.id)
    assert LINE_EXPECTATIONS._by_session[session.id]["u1"].write is not None  # Still armed.

    with django_capture_on_commit_callbacks(execute=True):
        capture_trigger_lines(session.id, [record])

    assert len(trigger_events(session)) == 1
    assert not LINE_EXPECTATIONS.has(session.id)


def test_armed_line_already_met_is_written_at_the_next_slice(session, django_capture_on_commit_callbacks):
    """Armed + text present → written at the next slice, even when that slice does not meet the line."""
    LINE_EXPECTATIONS.expect(session.id, "u1")
    # Met before the arming: the text is kept, nothing is written.
    capture_trigger_lines(session.id, [(SimpleNamespace(line_num=1), user_line("u1", "Scheduled check"))])
    assert trigger_events(session) == []
    cause = TriggerCause(source=TriggerSource.CRON, line_uuid="u1", key="u1")
    LINE_EXPECTATIONS.arm(session.id, "u1", make_write(session, cause))

    with django_capture_on_commit_callbacks(execute=True):
        capture_trigger_lines(session.id, [(SimpleNamespace(line_num=2), user_line("other", "Not the prompt"))])

    (event,) = trigger_events(session)
    assert event.data["text"] == "Scheduled check"
    assert not LINE_EXPECTATIONS.has(session.id)
    with django_capture_on_commit_callbacks(execute=True):
        capture_trigger_lines(session.id, [])
    assert len(trigger_events(session)) == 1


def test_armed_line_met_with_an_empty_prompt_is_written_without_text(session, django_capture_on_commit_callbacks):
    LINE_EXPECTATIONS.expect(session.id, "u1")
    capture_trigger_lines(session.id, [(SimpleNamespace(line_num=1), user_line("u1", "   "))])
    cause = TriggerCause(source=TriggerSource.WAKEUP, line_uuid="u1", key="u1")
    LINE_EXPECTATIONS.arm(session.id, "u1", make_write(session, cause))

    with django_capture_on_commit_callbacks(execute=True):
        capture_trigger_lines(session.id, [])

    (event,) = trigger_events(session)
    assert event.data["source"] == "wakeup"
    assert "text" not in event.data
    assert not LINE_EXPECTATIONS.has(session.id)


def test_capture_with_only_unmet_expectations_makes_no_query(session, django_assert_num_queries):
    record = armed_cron(session)  # Armed, never met.
    LINE_EXPECTATIONS.expect(session.id, "u2")
    capture_trigger_lines(session.id, [(SimpleNamespace(line_num=1), user_line("u2", "Met, not armed"))])

    with django_assert_num_queries(0):
        capture_trigger_lines(session.id, [(record[0], user_line("other", "Not the prompt"))])

    assert trigger_events(session) == []


def test_empty_prompt_text_is_absent(session, django_capture_on_commit_callbacks):
    LINE_EXPECTATIONS.expect(session.id, "u1")
    context_only = "<twicc:context>\nsession: abc\n</twicc:context>\n"

    capture_trigger_lines(session.id, [(SimpleNamespace(line_num=1), user_line("u1", context_only))])

    assert LINE_EXPECTATIONS.text_for(session.id, "u1") is None
    record = armed_cron(session, "u2")
    record = (record[0], user_line("u2", "   "))
    with django_capture_on_commit_callbacks(execute=True):
        capture_trigger_lines(session.id, [record])
    (event,) = trigger_events(session)
    assert "text" not in event.data


def test_record_turn_trigger_skips_a_cause_without_source(session):
    cause = TriggerCause(source=None, key="ordinary")

    # A handler on the logger itself: an earlier logging config of the suite can disable it for caplog.
    with log_records_of(logging.getLogger("twicc.core.services.timeline_triggers")) as records:
        assert record_turn_trigger(make_write(session, cause), text="hello") is None

    assert trigger_events(session) == []
    assert any("without a source" in record.getMessage() for record in records)


def test_arm_is_a_no_op_for_a_line_no_longer_expected(session):
    cause = TriggerCause(source=TriggerSource.WAKEUP, line_uuid="u1", key="u1")

    LINE_EXPECTATIONS.arm(session.id, "u1", make_write(session, cause))

    assert not LINE_EXPECTATIONS.has(session.id)
    assert LINE_EXPECTATIONS.text_for(session.id, "u1") is None


def test_discard_many_removes_only_the_given_lines(session):
    for uuid in ("u1", "u2", "u3"):
        LINE_EXPECTATIONS.expect(session.id, uuid)
    capture_trigger_lines(session.id, [(SimpleNamespace(line_num=1), user_line("u3", "kept"))])

    LINE_EXPECTATIONS.discard_many(session.id, ["u1", "u2"])

    assert LINE_EXPECTATIONS.has(session.id)
    assert LINE_EXPECTATIONS.text_for(session.id, "u3") == "kept"
    LINE_EXPECTATIONS.discard(session.id, "u3")
    assert not LINE_EXPECTATIONS.has(session.id)


def test_expect_keeps_the_captured_text(session):
    LINE_EXPECTATIONS.expect(session.id, "u1")
    capture_trigger_lines(session.id, [(SimpleNamespace(line_num=1), user_line("u1", "prompt"))])

    LINE_EXPECTATIONS.expect(session.id, "u1")

    assert LINE_EXPECTATIONS.text_for(session.id, "u1") == "prompt"


def test_capture_without_expectation_makes_no_query(session, django_assert_num_queries):
    record = (SimpleNamespace(line_num=1), user_line("u1", "Scheduled check"))

    with django_assert_num_queries(0):
        capture_trigger_lines(session.id, [record])

    assert not LINE_EXPECTATIONS.has(session.id)


def test_prompt_text_strips_context_and_joins_text_blocks():
    context = "<twicc:context>\nsession: abc\n</twicc:context>\n"
    assert prompt_text(user_line("u", f"{context}Run the check")) == "Run the check"
    blocks = [
        {"type": "text", "text": f"{context}First"},
        {"type": "image", "source": {"type": "base64", "data": "..."}},
        {"type": "text", "text": "Second"},
    ]
    assert prompt_text(user_line("u", blocks)) == "First\nSecond"
    assert prompt_text({"uuid": "u", "type": "user"}) == ""
    assert prompt_text(user_line("u", "  padded  ")) == "padded"
