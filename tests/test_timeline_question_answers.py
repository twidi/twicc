"""Answer records: agent capture, drain, and the ``awaiting_input.ended`` row.

Spec: ``docs/plans/2026-11-18-timeline-question-answers-spec.md`` §4.2, §5.2, §7.1.

The timeline hooks run on a worker thread in production. Here they are called
**after** the event loop has returned: a hook called inside a running loop
raises ``SynchronousOnlyOperation``, which ``_never_raises`` swallows, so a
"no row" assertion would pass for the wrong reason.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from claude_agent_sdk import PermissionResultAllow

from twicc.agent.base_agent import BaseAgent
from twicc.agent.states import PendingRequest
from twicc.agent.timeline_hooks import ProcessSnapshot, record_process_changes, record_process_ended
from twicc.core.enums import Provider
from twicc.core.models import Project, TimelineEvent, TimelineKind
from twicc.core.timeline import SCHEMA_VERSION, validate_data
from twicc.providers.claude_code.agent.hybrid.agent import HybridClaudeAgent
from twicc.providers.helpers import AgentSettings


AT = "2026-11-18T12:00:00+00:00"


class _Agent(BaseAgent):
    """Minimal concrete agent: the capture and the drain live on the base class."""

    provider = Provider.CLAUDE_CODE

    async def start(self, *args, **kwargs):  # pragma: no cover - unused
        raise NotImplementedError

    async def send_message(self, *args, **kwargs):  # pragma: no cover - unused
        raise NotImplementedError

    async def stop(self, *args, **kwargs):  # pragma: no cover - unused
        raise NotImplementedError


def _make_agent(session_id="s-1", project_id="-p"):
    return _Agent(session_id=session_id, project_id=project_id, cwd="/tmp", agent_settings=AgentSettings())


def _question(request_id="q-1"):
    return PendingRequest(
        request_id=request_id,
        request_type="ask_user_question",
        tool_name="AskUserQuestion",
        tool_input={"questions": [
            {"header": "DB", "question": "Which database?", "multiSelect": False,
             "options": [{"label": "PostgreSQL", "description": ""}, {"label": "SQLite", "description": ""}]},
        ]},
        created_at=time.time(),
    )


def _approval(request_id="a-1"):
    return PendingRequest(
        request_id=request_id,
        request_type="tool_approval",
        tool_name="Bash",
        tool_input={"command": "ls"},
        created_at=time.time(),
    )


async def _cancel(task):
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


@pytest.fixture
def project():
    return Project.objects.create(id="-tl-answers", directory="/tmp/tl-answers")


def _hook_agent(session_id, **extra):
    """The ``SimpleNamespace`` agent of the hook tests (see ``tests/test_timeline_provider.py``)."""
    return SimpleNamespace(
        session_id=session_id, project_id=None, provider=Provider.CLAUDE_CODE, ephemeral=False, process_run=None,
        pending_requests=(), kill_reason=None, error=None, is_hybrid=False, auto_denied_request_ids=set(),
        **extra,
    )


def _ended_rows(session_id):
    return list(TimelineEvent.objects.filter(
        session_id=session_id, kind=TimelineKind.AWAITING_INPUT_ENDED).order_by("id"))


# ---------------------------------------------------------------------------
# Agent capture and drain
# ---------------------------------------------------------------------------


def test_an_answered_question_is_drained_once():
    agent, record = _make_agent(), {"request_id": "q-1", "outcome": "answered"}

    async def run():
        task = asyncio.create_task(agent._await_pending_request(_question("q-1")))
        await asyncio.sleep(0)
        assert agent.resolve_pending_request("q-1", "RESPONSE", answer_record=record)
        assert await task == "RESPONSE"

    asyncio.run(run())
    assert agent.drain_question_answer_records(at=AT) == [record]
    assert agent.drain_question_answer_records(at=AT) is None


def test_a_cancelled_question_drains_as_interrupted():
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_pending_request(_question("q-1")))
        await asyncio.sleep(0)
        await _cancel(task)

    asyncio.run(run())
    records = agent.drain_question_answer_records(at=AT)
    assert len(records) == 1
    assert records[0]["request_id"] == "q-1"
    assert records[0]["outcome"] == "interrupted"
    assert records[0]["answered_at"] == AT
    assert records[0]["answerer"] is None
    assert agent.drain_question_answer_records(at=AT) is None


def test_a_resolution_without_record_is_not_interrupted():
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_pending_request(_question("q-1")))
        await asyncio.sleep(0)
        assert agent.resolve_pending_request("q-1", "RESPONSE", answer_record=None)
        assert await task == "RESPONSE"

    asyncio.run(run())
    assert agent.drain_question_answer_records(at=AT) is None


def test_a_tool_approval_is_never_recorded():
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_pending_request(_approval("a-1")))
        await asyncio.sleep(0)
        await _cancel(task)

    asyncio.run(run())
    assert agent.drain_question_answer_records(at=AT) is None


def test_a_failed_resolution_keeps_the_question_open():
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_pending_request(_question("q-1")))
        await asyncio.sleep(0)
        assert not agent.resolve_pending_request("unknown", "RESPONSE", answer_record={"request_id": "unknown"})
        await _cancel(task)

    asyncio.run(run())
    records = agent.drain_question_answer_records(at=AT)
    assert [(r["request_id"], r["outcome"]) for r in records] == [("q-1", "interrupted")]


def test_a_still_pending_question_is_not_drained():
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_pending_request(_question("q-1")))
        await asyncio.sleep(0)
        assert "q-1" in agent._pending_requests
        assert agent.drain_question_answer_records(at=AT) is None
        assert "q-1" in agent._open_questions
        records = agent.drain_question_answer_records(at=AT, final=True)
        assert [(r["request_id"], r["outcome"]) for r in records] == [("q-1", "interrupted")]
        await _cancel(task)

    asyncio.run(run())
    # The final drain consumed the open question: the cancellation adds nothing.
    assert agent.drain_question_answer_records(at=AT) is None


def test_a_hybrid_gui_answer_is_recorded_and_a_terminal_reap_is_not():
    agent = HybridClaudeAgent("s-hybrid", "project", "/tmp", AgentSettings())
    agent._finalize_gui_answer = AsyncMock()
    agent._janitor_files = AsyncMock()
    record = {"request_id": "n-1", "outcome": "answered"}

    async def run():
        agent._pending_requests["n-1"] = _question("n-1")
        assert agent.resolve_pending_request("n-1", PermissionResultAllow(), answer_record=record)
        assert "n-1" not in agent._pending_requests
        assert agent.drain_question_answer_records(at=AT) == [record]
        agent._pending_requests["n-2"] = _question("n-2")
        agent._clear_all_pendings("reap")
        assert agent.drain_question_answer_records(at=AT) is None
        await asyncio.sleep(0)

    asyncio.run(run())


# ---------------------------------------------------------------------------
# Timeline hooks
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_the_ended_row_carries_the_drained_records(project):
    agent = _hook_agent(
        "answers-ended",
        drain_question_answer_records=lambda at, final=False: [{"request_id": "q-1", "outcome": "answered"}],
    )
    record_process_changes(
        agent, ProcessSnapshot("assistant_turn", True, None), new_state="assistant_turn", new_awaiting=False,
        new_work=None,
    )
    ended = TimelineEvent.objects.get(session_id=agent.session_id, kind=TimelineKind.AWAITING_INPUT_ENDED)
    assert ended.data["answers"] == [{"request_id": "q-1", "outcome": "answered"}]


@pytest.mark.django_db(transaction=True)
def test_an_ended_row_without_records_has_no_answers(project):
    agent = _hook_agent("answers-none", drain_question_answer_records=lambda at, final=False: None)
    record_process_changes(
        agent, ProcessSnapshot("assistant_turn", True, None), new_state="assistant_turn", new_awaiting=False,
        new_work=None,
    )
    ended = TimelineEvent.objects.get(session_id=agent.session_id, kind=TimelineKind.AWAITING_INPUT_ENDED)
    assert "answers" not in ended.data


@pytest.mark.django_db(transaction=True)
def test_a_record_resolved_before_its_wait_is_discarded(project):
    drain = MagicMock(side_effect=[[{"request_id": "q-1", "outcome": "answered"}], None])
    agent = _hook_agent("answers-discarded", drain_question_answer_records=drain)
    # The wait was never persisted: no awaiting row, and the record is dropped.
    record_process_changes(
        agent, ProcessSnapshot("assistant_turn", False, None), new_state="assistant_turn", new_awaiting=False,
        new_work=None,
    )
    assert not TimelineEvent.objects.filter(session_id=agent.session_id).exists()
    # A later, unrelated wait does not inherit it.
    record_process_changes(
        agent, ProcessSnapshot("assistant_turn", True, None), new_state="assistant_turn", new_awaiting=False,
        new_work=None,
    )
    assert drain.call_count == 2
    [ended] = _ended_rows(agent.session_id)
    assert "answers" not in ended.data


@pytest.mark.django_db(transaction=True)
def test_a_record_waits_for_the_end_of_a_shared_interval(project):
    agent = _make_agent(session_id="shared", project_id=project.id)
    record = {"request_id": "q-1", "outcome": "answered"}
    tasks = {}
    loop = asyncio.new_event_loop()
    try:
        async def open_both():
            tasks["q"] = asyncio.create_task(agent._await_pending_request(_question("q-1")))
            tasks["a"] = asyncio.create_task(agent._await_pending_request(_approval("a-1")))
            await asyncio.sleep(0)

        loop.run_until_complete(open_both())
        record_process_changes(
            agent, ProcessSnapshot("assistant_turn", False, None), new_state="assistant_turn", new_awaiting=True,
            new_work=None,
        )

        async def answer_question():
            assert agent.resolve_pending_request("q-1", "RESPONSE", answer_record=record)
            assert await tasks["q"] == "RESPONSE"

        loop.run_until_complete(answer_question())
        # The approval still waits: the interval stays open and the record waits with it.
        record_process_changes(
            agent, ProcessSnapshot("assistant_turn", True, None), new_state="assistant_turn", new_awaiting=True,
            new_work=None,
        )
        assert _ended_rows("shared") == []

        async def answer_approval():
            assert agent.resolve_pending_request("a-1", "ALLOW")
            assert await tasks["a"] == "ALLOW"

        loop.run_until_complete(answer_approval())
    finally:
        loop.close()
    record_process_changes(
        agent, ProcessSnapshot("assistant_turn", True, None), new_state="assistant_turn", new_awaiting=False,
        new_work=None,
    )
    [ended] = _ended_rows("shared")
    assert ended.data["answers"] == [record]


@pytest.mark.django_db(transaction=True)
def test_a_background_work_persist_does_not_drain_while_a_request_is_pending(project):
    drain = MagicMock(return_value=None)
    agent = _hook_agent("answers-stale", drain_question_answer_records=drain)
    agent.pending_requests = (_question("q-1"),)
    # A background-work persist passes the persisted (stale) ``awaiting``: the request is still live.
    record_process_changes(
        agent, ProcessSnapshot("assistant_turn", False, None), new_state="assistant_turn", new_awaiting=False,
        new_work={"shells": 1},
    )
    drain.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_a_fast_answer_survives_a_background_work_persist(project):
    agent = _make_agent(session_id="fast-answer", project_id=project.id)
    record = {"request_id": "q-1", "outcome": "answered"}
    tasks = {}
    loop = asyncio.new_event_loop()
    try:
        async def open_question():
            tasks["q"] = asyncio.create_task(agent._await_pending_request(_question("q-1")))
            await asyncio.sleep(0)

        loop.run_until_complete(open_question())
        # Answered before the ``awaiting=True`` persist ran: the request is still in ``_pending_requests``.
        assert agent.resolve_pending_request("q-1", "RESPONSE", answer_record=record)
        record_process_changes(
            agent, ProcessSnapshot("assistant_turn", False, None), new_state="assistant_turn", new_awaiting=False,
            new_work={"shells": 1},
        )
        assert loop.run_until_complete(tasks["q"]) == "RESPONSE"
    finally:
        loop.close()
    # The late started/ended pair carries the record.
    record_process_changes(
        agent, ProcessSnapshot("assistant_turn", False, None), new_state="assistant_turn", new_awaiting=True,
        new_work=None,
    )
    record_process_changes(
        agent, ProcessSnapshot("assistant_turn", True, None), new_state="assistant_turn", new_awaiting=False,
        new_work=None,
    )
    [ended] = _ended_rows("fast-answer")
    assert ended.data["answers"] == [record]


@pytest.mark.django_db(transaction=True)
def test_death_with_an_open_question_records_interrupted(project):
    agent = _make_agent(session_id="death", project_id=project.id)
    question = _question("q-1")

    async def open_question():
        asyncio.create_task(agent._await_pending_request(question))
        await asyncio.sleep(0)

    asyncio.run(open_question())
    # asyncio.run cancelled the wait and its finally ran; on DEAD it may not have run yet.
    agent._pending_requests[question.request_id] = question
    record_process_ended(agent, ProcessSnapshot("assistant_turn", True, None))
    [ended] = _ended_rows("death")
    assert ended.data["answers"][0]["request_id"] == "q-1"
    assert ended.data["answers"][0]["outcome"] == "interrupted"


@pytest.mark.django_db(transaction=True)
def test_an_ephemeral_agent_still_drains_when_its_wait_ends(project):
    drain = MagicMock(return_value=None)
    agent = _hook_agent("answers-ephemeral", drain_question_answer_records=drain)
    agent.ephemeral = True
    record_process_changes(
        agent, ProcessSnapshot("assistant_turn", True, None), new_state="assistant_turn", new_awaiting=False,
        new_work=None,
    )
    drain.assert_called_once()
    assert drain.call_args.kwargs.keys() == {"at", "final"}
    assert drain.call_args.kwargs["final"] is False
    # Also without a previous snapshot: the drain runs before every early return.
    record_process_changes(agent, None, new_state="assistant_turn", new_awaiting=False, new_work=None)
    assert drain.call_count == 2
    assert not TimelineEvent.objects.filter(session_id=agent.session_id).exists()


# ---------------------------------------------------------------------------
# Payload fields
# ---------------------------------------------------------------------------


def test_the_payload_fields_validate():
    assert validate_data(TimelineKind.AWAITING_INPUT_ENDED, {"answers": [{"x": 1}]})["answers"] == [{"x": 1}]
    assert "answers" not in validate_data(TimelineKind.AWAITING_INPUT_ENDED, {})
    message = {"text": "t", "source_refs": [], "source_line": 1}
    assert validate_data(
        TimelineKind.USER_MESSAGE_SENT, {**message, "answers": [], "answers_typed_text": "t"},
    )["answers_typed_text"] == "t"
    assert {"answers", "answers_typed_text"}.isdisjoint(validate_data(TimelineKind.USER_MESSAGE_SENT, message))
    assert SCHEMA_VERSION == 11
