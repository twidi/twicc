"""The question paths of the live Codex agent after the owner lifecycle removal.

Design: ``docs/plans/2026-11-24-codex-question-state-design.md`` §5.10, §5.11 (F10: a TwiCC agent never
receives a question, so it records no SDK fact, keeps no owner and reads no ``thread_read`` at resume).
"""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from openai_codex.generated.v2_all import ItemCompletedNotification, TurnCompletedNotification
from openai_codex.models import Notification

from tests.async_question_helpers import plain_submission, writer_scope
from tests.test_codex_async_question_send import runtime_agent, stop_turn
from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.core.services import async_questions as service
from twicc.providers import db_writer
from twicc.providers.codex.agent.agent import _AUTO_REVIEW_RETRY_PROMPT, CodexAgent

pytestmark = pytest.mark.django_db(transaction=True)

@pytest.fixture
def codex(monkeypatch):
    """The real ``CodexAgent`` of ``runtime_agent`` over a fake SDK; ``thread_read`` is counted."""
    from twicc.providers.codex.agent.manager import CodexAgentManager

    project = Project.objects.create(id="paths-project", directory="/tmp")
    session = Session.objects.create(id="paths-session", project=project, provider=Provider.CODEX,
                                     file_path="paths.jsonl")
    agent, sdk, thread, turn = runtime_agent(SimpleNamespace(session=session, manager=CodexAgentManager()))
    agent._work_dirs = []  # ``start()`` makes no filesystem work (``agent.py`` ``start``).
    sdk._client.thread_read = AsyncMock()
    return SimpleNamespace(agent=agent, sdk=sdk, thread=thread, turn=turn, session=session)


def thread_read_calls(codex) -> int:
    return codex.sdk._client.thread_read.await_count


def turns_started_with(codex, text: str) -> int:
    """The turn inputs built from ``text`` (``_build_turn_input`` is an ``AsyncMock`` in ``runtime_agent``)."""
    return sum(1 for call in codex.agent._build_turn_input.await_args_list if call.args[0] == text)


def sdk_question_event(item_id: str, *, turn_id: str = "t1") -> Notification:
    """A completed SDK async question (``agentMessage`` with ``delivery == "async"``)."""
    return Notification("item/completed", ItemCompletedNotification.model_validate({
        "threadId": "paths-session", "turnId": turn_id,
        "completedAtMs": int(datetime(2026, 10, 5, 9, 12, 1, tzinfo=UTC).timestamp() * 1000),
        "item": {"id": item_id, "type": "agentMessage", "text": "Choose", "phase": "final_answer",
                 "delivery": "async", "questions": [{"title": "Keep the menu?", "options": ["Yes", "No"]}]},
    }))


def sdk_turn_completed(turn_id: str, status: str) -> Notification:
    return Notification("turn/completed", TurnCompletedNotification.model_validate({
        "threadId": "paths-session", "turn": {"id": turn_id, "status": status, "items": [], "itemsView": "full"},
    }))


async def run_turn_with_status(codex, status: str) -> None:
    """Run one ``_run_turn``; every turn it opens streams one ``turn/completed`` with ``status``."""

    async def stream():
        yield sdk_turn_completed(codex.turn.id, status)

    codex.turn.stream = stream
    await codex.agent._run_turn("go", None)


# -- Agent start ---------------------------------------------------------------------------------


def test_agent_resume_makes_no_question_query(codex, query_log):
    async def scenario():
        async with writer_scope():
            try:
                await codex.agent.start("hi", AsyncMock(), resume=True)
                await asyncio.wait_for(codex.agent._current_turn_ready.wait(), 1)
            finally:
                await stop_turn(codex.agent)

    asyncio.run(scenario())
    assert query_log.count("core_asyncquestionstate") == 0
    assert thread_read_calls(codex) == 0


@pytest.mark.parametrize("resume,ensured", [(False, 1), (True, 0)])
def test_only_a_new_thread_ensures_its_session(codex, resume, ensured):
    codex.agent._ensure_async_question_session = AsyncMock()

    async def scenario():
        async with writer_scope():
            try:
                await codex.agent.start("hi", AsyncMock(), resume=resume)
            finally:
                await stop_turn(codex.agent)

    asyncio.run(scenario())
    assert codex.agent._ensure_async_question_session.await_count == ensured


# -- SDK events ----------------------------------------------------------------------------------


def test_sdk_events_record_no_question_fact(codex, query_log):
    async def scenario():
        async with writer_scope():
            await codex.agent._handle_stream_event(sdk_question_event("q1"))
            await codex.agent._handle_stream_event(sdk_turn_completed("t1", "completed"))

    asyncio.run(scenario())
    assert query_log.count("core_asyncquestionstate") == 0


@pytest.mark.parametrize("status", ["completed", "interrupted", "failed", "inProgress"])
def test_every_turn_completed_sets_the_turn_outcome(codex, status):
    codex.agent._turn_outcome = "completed"
    asyncio.run(codex.agent._handle_stream_event(sdk_turn_completed("t1", status)))
    assert codex.agent._turn_outcome == status


# -- Turn outcome --------------------------------------------------------------------------------


# ``interrupted``/``failed`` return before the ``_turn_outcome`` check of ``_run_turn``; it gates the others.
@pytest.mark.parametrize("status,retries", [("completed", 1), ("inProgress", 0)])
def test_turn_outcome_gates_auto_review_retry(codex, status, retries):
    codex.agent._auto_review_retry_after_turn = True

    async def scenario():
        async with writer_scope():
            await run_turn_with_status(codex, status)

    asyncio.run(scenario())
    assert turns_started_with(codex, _AUTO_REVIEW_RETRY_PROMPT) == retries
    assert codex.agent._auto_review_retry_after_turn is False


# -- Send outcome --------------------------------------------------------------------------------


def test_finish_routes_the_original_submission_to_the_outcome_service(codex, monkeypatch):
    submission = plain_submission("r1", origin="human")
    calls = []
    monkeypatch.setattr(service, "send_outcome_needs_write", lambda *args: calls.append(("needs", *args)) or True)
    monkeypatch.setattr(service, "record_send_outcome", lambda *args: calls.append(("record", *args)))

    async def scenario():
        async with writer_scope():
            await codex.agent._finish_question_submission(submission, "accepted")

    asyncio.run(scenario())
    assert calls == [("needs", codex.session.id, submission, "accepted"),
                     ("record", codex.session.id, submission, "accepted")]
    assert calls[1][2] is submission and submission["provider_delivered"] is True


def test_finish_after_provider_delivery_is_uncertain(codex, monkeypatch):
    submission = {**plain_submission("r1", origin="human"), "provider_delivered": True}
    statuses = []
    monkeypatch.setattr(service, "send_outcome_needs_write", lambda _sid, _sub, status: statuses.append(status))
    asyncio.run(codex.agent._finish_question_submission(submission, "rejected"))
    assert statuses == ["uncertain"]


@pytest.mark.parametrize("origin", ["agent", "internal"])
def test_finish_of_a_plain_non_human_send_takes_no_writer_lock(codex, monkeypatch, query_log, origin):
    async def forbidden(*args, **kwargs):
        raise AssertionError("this outcome takes no writer lock")

    monkeypatch.setattr(db_writer, "run_under_db_write_lock", forbidden)
    asyncio.run(codex.agent._finish_question_submission(plain_submission("r1", origin=origin), "accepted"))
    assert query_log.count("core_asyncquestionstate") == 0


def test_finish_without_submission_does_nothing(codex, monkeypatch):
    monkeypatch.setattr(service, "send_outcome_needs_write", lambda *args: pytest.fail("no submission, no outcome"))
    asyncio.run(codex.agent._finish_question_submission(None, "accepted"))


# -- Removed code --------------------------------------------------------------------------------


def test_owner_lifecycle_is_gone():
    for name in (
        "_admit_async_question_owner", "_link_async_question_turn", "_continue_async_questions",
        "_settle_async_questions", "_async_question_recovery_groups", "_reconcile_async_question_owners",
        "_reconcile_question_submissions", "_record_async_question_facts", "_record_async_question_fact",
    ):
        assert not hasattr(CodexAgent, name), name
