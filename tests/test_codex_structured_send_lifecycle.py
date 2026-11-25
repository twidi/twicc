"""The lifecycle of a structured send: in-flight marks and outcome writes decided in memory.

Design: ``docs/plans/2026-11-24-codex-question-state-design.md`` §5.5 (when a send is recorded).
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from asgiref.sync import sync_to_async

from tests.async_question_helpers import (
    ANSWER_Q1,
    FIXED_AT,
    SID,
    agent_send_count,
    cid,
    compute_only_apply,
    in_flight,
    open_question,
    put_state,
    raises_code,
    send,
    state_with,
    structured_submission,
    user_line,
    writer_scope,
)
from twicc.agent import AgentState
from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.core.services import question_live_set
from twicc.core.services.async_questions import record_send_outcome, send_outcome_needs_write
from twicc.core.services.question_live_set import committed_state, has_uncertain_mark
from twicc.providers.codex.agent import manager as manager_module
from twicc.providers.codex.agent.manager import CodexAgentManager
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.providers.helpers import AgentSettings

pytestmark = pytest.mark.django_db(transaction=True)

PAYLOAD = {"revision": 1, "batch_ids": ["q1"], "answers": [ANSWER_Q1]}


@pytest.fixture
def harness(monkeypatch):
    """The Codex session ``SID`` and its manager; every send is admitted at ``FIXED_AT``.

    So ``cid(request_id)`` is the client id of the send ``request_id``. The real agent is built at the
    first ``in_flight`` call.
    """
    project = Project.objects.create(id="lifecycle-project", directory="/tmp")
    session = Session.objects.create(id=SID, project=project, provider=Provider.CODEX, file_path="lifecycle.jsonl")
    manager = CodexAgentManager()
    monkeypatch.setattr(manager, "_check_ephemeral_readonly", lambda *_: None)
    monkeypatch.setattr(manager_module, "admission_instant", lambda: FIXED_AT)
    harness = SimpleNamespace(session=session, manager=manager, runtime=None)

    async def send_message(text="", payload=None, origin="human", request_id="send-1"):
        async with writer_scope():
            return await manager.send_to_session(
                session.id, project.id, "/tmp", text, AgentSettings(),
                async_questions=payload, request_id=request_id, send_origin=origin,
            )

    harness.send = send_message
    harness.agent_send_count = lambda: agent_send_count(harness)
    return harness


async def outcome_under_lock(submission: dict, status: str) -> None:
    """``record_send_outcome`` as its callers run it: under the DB writer lock."""
    await run_under_db_write_lock(lambda: sync_to_async(record_send_outcome)(SID, submission, status))


# -- Outcome writes decided in memory (design tests 49, 52) --------------------------------------


def test_second_outcome_with_same_status_takes_no_writer_lock(harness, outcome_writes):
    open_question(SID, "q1", line=1)

    async def scenario():
        async with writer_scope():
            assert await in_flight(harness, "r1", payload=PAYLOAD, outcome="accepted", route="steer") is True

    asyncio.run(scenario())
    assert len(outcome_writes) == 1  # the agent wrote `accepted`; the manager's write is skipped
    assert committed_state(SID)["sends"]["r1"]["status"] == "accepted"


def test_uncertain_over_prepared_is_memory_only(harness, outcome_writes):
    open_question(SID, "q1", line=1)

    async def scenario():
        async with writer_scope():
            with raises_code("send_uncertain"):
                await in_flight(harness, "r1", payload=PAYLOAD, outcome="uncertain")

    asyncio.run(scenario())
    assert committed_state(SID)["sends"]["r1"]["status"] == "prepared" and has_uncertain_mark(SID, "r1")
    assert outcome_writes == []


def test_rejected_never_removes_an_uncertain_send(harness):
    open_question(SID, "q1", line=1)

    async def scenario():
        async with writer_scope():
            with raises_code("send_uncertain"):
                await in_flight(harness, "r1", payload=PAYLOAD, outcome="uncertain")
            await outcome_under_lock(structured_submission("r1"), "rejected")  # a late `rejected` evidence

    asyncio.run(scenario())
    assert committed_state(SID)["sends"]["r1"]["status"] == "prepared"
    assert has_uncertain_mark(SID, "r1")


def test_agent_accept_after_compute_only_link_takes_no_writer_lock(harness, outcome_writes):
    open_question(SID, "q1", line=1)

    async def during():
        await compute_only_apply(SID, [user_line("…", client_id=cid("r1"))])

    async def scenario():
        async with writer_scope():
            assert await in_flight(harness, "r1", payload=PAYLOAD, outcome="accepted", during=during) is True

    asyncio.run(scenario())
    assert outcome_writes == []  # the link made it `accepted`: both outcome writes are skipped
    assert committed_state(SID)["batches"]["q1"]["request_id"] == "r1"


def test_accepted_over_an_uncertain_mark_accepts_and_ends_the_mark(harness, outcome_writes):
    open_question(SID, "q1", line=1)

    async def scenario():
        async with writer_scope():
            with raises_code("send_uncertain"):
                await in_flight(harness, "r1", payload=PAYLOAD, outcome="uncertain")
            await compute_only_apply(SID, [user_line("…", client_id=cid("r1"))])  # its line links it

    asyncio.run(scenario())
    assert committed_state(SID)["sends"]["r1"]["status"] == "accepted"
    assert not has_uncertain_mark(SID, "r1")
    assert outcome_writes == []


# -- The decision, in memory ---------------------------------------------------------------------


@pytest.mark.parametrize(("stored", "status", "needed"), [
    (None, "accepted", False),           # absent: removed or never stored
    ("accepted", "accepted", False),     # final
    ("accepted", "rejected", False),
    ("accepted", "uncertain", False),
    ("uncertain", "uncertain", False),   # same status (a schema-1 `uncertain` kept by the migration)
    ("uncertain", "rejected", False),    # a rejection never removes an unknown delivery
    ("uncertain", "accepted", True),
    ("prepared", "accepted", True),
    ("prepared", "prepared", True),      # `prepared` is recorded as `accepted`
    ("prepared", "rejected", True),      # its input never left: removed
])
def test_structured_outcome_needs_write(stored, status, needed):
    sends = [send("r1", status=stored, batch_ids=["q1"])] if stored is not None else []
    put_state(SID, state_with(*sends))
    assert send_outcome_needs_write(SID, structured_submission("r1"), status) is needed
    assert not has_uncertain_mark(SID, "r1")


def test_uncertain_over_prepared_sets_the_mark_only():
    put_state(SID, state_with(send("r1", status="prepared", batch_ids=["q1"])))
    assert send_outcome_needs_write(SID, structured_submission("r1"), "uncertain") is False
    assert has_uncertain_mark(SID, "r1")
    assert send_outcome_needs_write(SID, structured_submission("r1"), "rejected") is False
    assert send_outcome_needs_write(SID, structured_submission("r1"), "accepted") is True


@pytest.mark.parametrize("stored", [None, "accepted", "uncertain"])
def test_uncertain_mark_needs_a_prepared_send(stored):
    sends = [send("r1", status=stored, batch_ids=["q1"])] if stored is not None else []
    put_state(SID, state_with(*sends))
    question_live_set.mark_uncertain(SID, "r1")
    assert not has_uncertain_mark(SID, "r1")


@pytest.mark.parametrize("after", ["accepted", None])
def test_uncertain_mark_ends_when_the_send_leaves_prepared(after):
    put_state(SID, state_with(send("r1", status="prepared", batch_ids=["q1"])))
    question_live_set.mark_uncertain(SID, "r1")
    put_state(SID, state_with(send("r1", status="prepared", batch_ids=["q1"])))  # another write: kept
    assert has_uncertain_mark(SID, "r1")
    put_state(SID, state_with(*([send("r1", status=after, batch_ids=["q1"])] if after else [])))
    assert not has_uncertain_mark(SID, "r1")


def test_marks_end_with_their_session():
    put_state(SID, state_with(send("r1", status="prepared", batch_ids=["q1"])))
    question_live_set.mark_uncertain(SID, "r1")
    question_live_set.mark_in_flight(SID, "r1")
    question_live_set._drop((SID,))
    assert not has_uncertain_mark(SID, "r1") and not question_live_set.in_flight(SID, "r1")


# -- In-flight mark ------------------------------------------------------------------------------


@pytest.mark.parametrize(("route", "outcome", "error"), [
    ("scheduled", "accepted", None),
    ("scheduled", "rejected", "rejected"),
    ("scheduled", "uncertain", "send_uncertain"),
    ("steer", "accepted", None),
    ("steer", "uncertain", "send_uncertain"),
])
def test_in_flight_mark_covers_the_whole_send_path(harness, route, outcome, error):
    open_question(SID, "q1", line=1)
    seen = []

    async def during():
        seen.append(question_live_set.in_flight(SID, "r1"))

    async def scenario():
        async with writer_scope():
            if error is None:
                assert await in_flight(harness, "r1", payload=PAYLOAD, outcome=outcome, route=route,
                                       during=during) is True
            else:
                with pytest.raises(Exception) as failure:
                    await in_flight(harness, "r1", payload=PAYLOAD, outcome=outcome, route=route, during=during)
                if error == "send_uncertain":
                    assert failure.value.code == "send_uncertain"

    asyncio.run(scenario())
    assert seen == [True]
    assert not question_live_set.in_flight(SID, "r1")


def test_plain_send_sets_no_in_flight_mark(harness, monkeypatch):
    marked = []
    monkeypatch.setattr(question_live_set, "mark_in_flight", lambda *args: marked.append(args))
    harness.manager._agents[SID] = SimpleNamespace(
        state=AgentState.USER_TURN, agent_settings=AgentSettings(), apply_agent_settings=AsyncMock(),
        send=AsyncMock(return_value=True),
    )

    async def scenario():
        assert await harness.send("hello", request_id="plain-1") is True

    asyncio.run(scenario())
    assert marked == []
