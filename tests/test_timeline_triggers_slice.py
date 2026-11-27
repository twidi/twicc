"""The live slice meets the expected cron / wake-up prompt lines (spec 2026-11-27 §6 "Writing", §8)."""

from pathlib import Path

import orjson
import pytest
from django.utils import timezone

from tests.live_sync_helpers import drain_live_sync
from tests.test_claude_agent_runs import line as claude_line
from tests.test_live_sync_session_reads import BUDGETS, CLAUDE_ROOT, slice_query_count
from twicc.agent.turn_triggers import TriggerCause, TriggerSource
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, TimelineEvent
from twicc.core.services.timeline_triggers import LINE_EXPECTATIONS, TriggerWrite
from twicc.core.timeline import TimelineKind
from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("frozen_now")]

CRON_UUID = "c0c0c0c0-0000-4000-8000-000000000001"
CRON_PROMPT = "check the build status"


@pytest.fixture
def session(tmp_path):
    path = tmp_path / f"{CLAUDE_ROOT}.jsonl"
    path.touch()
    session = Session.objects.create(
        id=CLAUDE_ROOT, project=Project.objects.create(id="-tmp-triggers-slice"), provider=Provider.CLAUDE_CODE,
        file_path=str(path),
    )
    yield session
    LINE_EXPECTATIONS._by_session.pop(session.id, None)  # Test isolation: the registry is process-wide.


def write_cron_file(path: Path) -> None:
    """A user message, the assistant answer, then the cron prompt line of spec §2 (``isMeta``, scheduled)."""
    entries = (
        claude_line("user", "hello", 0, uuid="u-hello"),
        claude_line("assistant", [{"type": "text", "text": "hi"}], 1, uuid="a-hi"),
        claude_line("user", CRON_PROMPT, 2, uuid=CRON_UUID, isMeta=True, turnOrigin="scheduled"),
    )
    path.write_text("".join(f"{orjson.dumps(entry).decode()}\n" for entry in entries), encoding="utf-8")


def make_write(session) -> TriggerWrite:
    cause = TriggerCause(source=TriggerSource.CRON, line_uuid=CRON_UUID, key="cmd-1")
    return TriggerWrite(session_id=session.id, project_id=session.project_id, provider=Provider.CLAUDE_CODE,
                        occurred_at=timezone.now(), cause=cause, storage_incarnation="inc-1", history_epoch=1)


def trigger_events(session) -> list[TimelineEvent]:
    return list(TimelineEvent.objects.filter(session_id=session.id, kind=TimelineKind.TURN_TRIGGER_RECEIVED))


def slice_file(session, django_capture_on_commit_callbacks) -> None:
    path = Path(session.file_path)
    write_cron_file(path)
    with django_capture_on_commit_callbacks(execute=True):
        drain_live_sync(ClaudeCodeSessionCompute(), session, path)


def test_slice_writes_armed_cron_trigger_once(session, django_capture_on_commit_callbacks):
    LINE_EXPECTATIONS.expect(session.id, CRON_UUID)
    LINE_EXPECTATIONS.arm(session.id, CRON_UUID, make_write(session))

    slice_file(session, django_capture_on_commit_callbacks)

    [event] = trigger_events(session)
    assert event.data["source"] == "cron"
    assert event.data["text"] == CRON_PROMPT
    assert event.actor == "system"
    assert event.provider == Provider.CLAUDE_CODE
    # Written means committed: the expectation ends with the slice transaction.
    assert not LINE_EXPECTATIONS.has(session.id)


def test_slice_keeps_text_for_unarmed_expectation(session, django_capture_on_commit_callbacks):
    LINE_EXPECTATIONS.expect(session.id, CRON_UUID)

    slice_file(session, django_capture_on_commit_callbacks)

    assert trigger_events(session) == []
    assert LINE_EXPECTATIONS.text_for(session.id, CRON_UUID) == CRON_PROMPT


def test_slice_without_expectation_adds_no_statement(tmp_path):
    # Its corpus has no uuid and nothing registers an expectation: the hook returns before any work.
    assert not LINE_EXPECTATIONS.has(CLAUDE_ROOT)
    assert slice_query_count("claude_code", "root", tmp_path)[0] == BUDGETS[("claude_code", "root")]
