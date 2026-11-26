"""The lifecycle of a structured send: in-flight marks, outcome writes decided in memory, and its removal.

Design: ``docs/plans/2026-11-24-codex-question-state-design.md`` §5.5 (when a send is recorded) and §5.9
(lifetime of every kept item).
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock

import pytest
from asgiref.sync import sync_to_async
from openai_codex.errors import JsonRpcError
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from tests.async_question_helpers import (
    ANSWER_Q1,
    BEFORE_TIMELINE_SINCE,
    FIXED_AT,
    FROZEN_AT,
    SID,
    accept,
    agent_send_count,
    assistant_line,
    cid,
    compute_only_apply,
    dismiss,
    drain_scheduled_removals,
    in_flight,
    logged_queries,
    open_question,
    prepare_structured,
    put_state,
    raises_code,
    ready,
    recovery_publication,
    removal_pending,
    resolve,
    resolve_by_outside_line,
    runtime_agent,
    saved_turn_end_with_ref,
    send,
    state_with,
    stop_turn,
    store_row,
    structured_submission,
    table_count,
    timeline_event_answers,
    tombstone,
    user,
    user_line,
    writer_scope,
)
from twicc.agent import AgentState
from twicc.agent.completion_types import NativeMessageRef
from twicc.core.enums import Provider
from twicc.core.models import AsyncQuestionState, Project, Session
from twicc.core.services import async_questions, question_live_set
from twicc.core.services.async_questions import (
    apply_source_facts,
    reconcile_from_memory,
    record_send_outcome,
    send_outcome_needs_write,
)
from twicc.core.services.question_live_set import (
    bind_event_loop,
    committed_state,
    has_uncertain_mark,
    load_live_set,
    request_proved_accepted,
)
from twicc.core.services.timeline_messages import recover_referenced_messages
from twicc.providers.codex.agent import manager as manager_module
from twicc.providers.codex.agent.manager import CodexAgentManager
from twicc.providers.codex.question_rules import send_is_done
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


def row_sends() -> dict:
    return AsyncQuestionState.objects.get(session_id=SID).state["sends"]


def spy_end_checks(monkeypatch) -> list[tuple[str, str, bool]]:
    """Each ``check_send_end`` call, as ``(session_id, request_id, in flight)``, then call through."""
    calls = []
    check = question_live_set.check_send_end

    def recorded(session_id, request_id):
        calls.append((session_id, request_id, question_live_set.in_flight(session_id, request_id)))
        return check(session_id, request_id)

    monkeypatch.setattr(question_live_set, "check_send_end", recorded)
    return calls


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


@pytest.mark.parametrize(("route", "outcome", "error", "kept"), [
    ("scheduled", "accepted", None, "accepted"),
    ("scheduled", "rejected", -32602, None),  # the sender sees the explicit rejection itself
    ("scheduled", "uncertain", "send_uncertain", "prepared"),
    ("steer", "accepted", None, "accepted"),
    # An explicit steer rejection falls back to a normal send (`_send_after_rejected_steer`): `_open_turn`
    # writes `accepted`.
    ("steer", "rejected", None, "accepted"),
    ("steer", "uncertain", "send_uncertain", "prepared"),
])
def test_in_flight_mark_covers_the_whole_send_path(harness, outcome_writes, route, outcome, error, kept):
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
                assert getattr(failure.value, "code", None) == error

    asyncio.run(scenario())
    assert seen == [True]
    assert not question_live_set.in_flight(SID, "r1")
    stored = committed_state(SID)["sends"].get("r1")
    assert (stored["status"] if stored is not None else None) == kept
    # One write: the agent's (`accepted`, or the `rejected` that removes the send); `uncertain` writes nothing.
    assert len(outcome_writes) == (0 if kept == "prepared" else 1)


def test_send_cancelled_after_its_prepare_commits_is_rejected(harness, monkeypatch, outcome_writes):
    """Ruling B2-1: cancelled after its prepare committed and before any delivery, the input never left.

    The send path records ``rejected`` (the stored send goes at that first write), then ends its mark and
    runs its end check: the mark is set before the prepare.
    """
    open_question(SID, "q1", line=1)
    prepare = async_questions.prepare_question_send
    sending = {}

    def prepare_then_cancel(*args, **kwargs):
        prepared = prepare(*args, **kwargs)
        sending["loop"].call_soon_threadsafe(sending["task"].cancel)  # while the send awaits the writer
        return prepared

    monkeypatch.setattr(async_questions, "prepare_question_send", prepare_then_cancel)
    checks = spy_end_checks(monkeypatch)

    async def scenario():
        async with writer_scope():
            sending["loop"] = asyncio.get_running_loop()
            sending["task"] = asyncio.create_task(harness.send("Answer", PAYLOAD, request_id="r1"))
            with pytest.raises(asyncio.CancelledError):
                await sending["task"]

    asyncio.run(scenario())
    # One outcome write removed it, and q1 stays ready: `rejected` (an `accepted` would resolve q1).
    assert len(outcome_writes) == 1
    assert "r1" not in committed_state(SID)["sends"] and "r1" not in row_sends()
    assert committed_state(SID)["batches"]["q1"]["status"] == "ready"
    assert checks == [(SID, "r1", False)]  # the end mark only: no commit re-checks a send that is not done
    assert not question_live_set.in_flight(SID, "r1")


@pytest.mark.parametrize("window", ["settings-scheduled", "settings-steer", "manager-lock"])
def test_send_cancelled_before_its_input_reaches_the_agent_is_rejected(harness, outcome_writes, window):
    """Ruling B2-1: a cancellation before ``agent.send`` / ``_start_agent`` proves the input never left.

    With a live agent, ``send_to_session`` always passes a completion admission, whose ``entered`` flag
    already gives ``rejected`` (the ``settings-*`` rows). Without a live agent there is none: the
    structured submission's own ``input_entered`` flag covers that route (the ``manager-lock`` row).
    """
    open_question(SID, "q1", line=1)
    agent, sdk, thread, _turn = runtime_agent(harness)
    sdk._client.request = AsyncMock()  # a `turn/steer` would go here
    held = asyncio.Event()

    async def hold(*args, **kwargs):
        held.set()
        await asyncio.Event().wait()  # cancelled here

    if window == "manager-lock":
        del harness.manager._agents[SID]  # no live agent: the input would reach `_start_agent`
    else:
        agent._set_state(AgentState.ASSISTANT_TURN if window == "settings-steer" else AgentState.USER_TURN)
        agent.apply_agent_settings = hold

    async def scenario():
        async with writer_scope():
            if window == "manager-lock":
                await harness.manager._lock.acquire()
            try:
                task = asyncio.create_task(harness.send("Answer", PAYLOAD, request_id="r1"))
                if window == "manager-lock":
                    while not harness.manager._lock._waiters:  # the send path waits for the manager lock
                        await asyncio.sleep(0)
                    assert "r1" in committed_state(SID)["sends"]  # after its prepare committed
                else:
                    await held.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            finally:
                if window == "manager-lock":
                    harness.manager._lock.release()
            await stop_turn(agent)

    asyncio.run(scenario())
    # One outcome write removed it, and q1 stays ready: `rejected` (an `accepted` would resolve q1).
    assert len(outcome_writes) == 1
    assert "r1" not in committed_state(SID)["sends"] and "r1" not in row_sends()
    assert committed_state(SID)["batches"]["q1"]["status"] == "ready"
    assert thread.turn_with_policy.await_count == 0 and sdk._client.request.await_count == 0
    assert not question_live_set.in_flight(SID, "r1")


def test_send_failing_before_its_input_reaches_the_agent_is_rejected(harness, monkeypatch, outcome_writes):
    """Any failure before ``_start_agent`` proves the input never left, not only a cancellation.

    Without a live agent there is no completion admission: the submission's ``input_entered`` flag decides.
    A non-cancel error that ``question_send_failure_status`` reads as ``uncertain`` still gives ``rejected``.
    """
    open_question(SID, "q1", line=1)
    start_agent = AsyncMock()
    monkeypatch.setattr(harness.manager, "_start_agent", start_agent)

    def fail(*_args):
        # The admission checks run first; the check under the manager lock fails, before `_start_agent`.
        if harness.manager._lock.locked():
            raise OSError("disk unavailable")

    monkeypatch.setattr(harness.manager, "_check_ephemeral_readonly", fail)
    assert SID not in harness.manager._agents

    with pytest.raises(OSError, match="disk unavailable"):
        asyncio.run(harness.send("Answer", PAYLOAD, request_id="r1"))
    # One outcome write removed it, and q1 stays ready: `rejected` (an `accepted` would resolve q1).
    assert len(outcome_writes) == 1
    assert "r1" not in committed_state(SID)["sends"] and "r1" not in row_sends()
    assert committed_state(SID)["batches"]["q1"]["status"] == "ready"
    assert start_agent.await_count == 0
    assert not question_live_set.in_flight(SID, "r1")


@pytest.mark.parametrize("route", ["scheduled", "steer"])
def test_send_cancelled_after_its_input_reached_the_agent_stays_unknown(harness, route):
    """Once the input reached the agent, a cancellation does not prove it never left: the send stays."""
    open_question(SID, "q1", line=1)
    agent, sdk, thread, turn = runtime_agent(harness)
    entered = asyncio.Event()

    async def provider_call(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()  # cancelled while the provider call runs

    if route == "scheduled":
        thread.turn_with_policy.side_effect = provider_call
    else:
        agent._set_state(AgentState.ASSISTANT_TURN)
        agent._current_turn = turn
        agent._current_turn_ready.set()
        sdk._client.request = provider_call

    async def scenario():
        async with writer_scope():
            task = asyncio.create_task(harness.send("Answer", PAYLOAD, request_id="r1"))
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await stop_turn(agent)

    asyncio.run(scenario())
    assert committed_state(SID)["sends"]["r1"]["status"] == "prepared"
    assert committed_state(SID)["batches"]["q1"]["status"] == "ready"


def test_send_cancelled_before_its_prepare_runs_writes_nothing(harness, monkeypatch, outcome_writes):
    """Cancelled while it waits for the writer, the prepare never ran: nothing is stored, nothing is written."""
    open_question(SID, "q1", line=1)
    entered = {}

    async def held_lock(factory, **kwargs):
        entered["held"] = True
        await asyncio.Event().wait()  # never acquired: the task is cancelled here
        return await run_under_db_write_lock(factory, **kwargs)

    # The manager imports it at call time.
    monkeypatch.setattr("twicc.providers.db_writer.run_under_db_write_lock", held_lock)

    async def scenario():
        async with writer_scope():
            task = asyncio.create_task(harness.send("Answer", PAYLOAD, request_id="r1"))
            while not entered:
                await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(scenario())
    assert outcome_writes == [] and "r1" not in committed_state(SID)["sends"]
    assert not question_live_set.in_flight(SID, "r1")


def test_send_that_is_not_done_is_not_checked_by_later_commits(harness, monkeypatch):
    """A D20 send (``prepared``, its line never comes) costs no end check on the later writes of its session."""
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    checks = spy_end_checks(monkeypatch)
    resolve_by_outside_line(SID, "q1")  # one outside line resolves q1 and q2; r1 stays `prepared`
    assert committed_state(SID)["batches"]["q2"]["status"] == "sent"
    open_question(SID, "q3", line=5)
    dismiss(SID, "q3")
    assert committed_state(SID)["sends"]["r1"]["status"] == "prepared"
    assert checks == []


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


# -- Removal at the end of a structured send (design §5.5, §5.9; tests 8, 17, 21-23, 26, 30, 34, 41, 45) --

@pytest.mark.usefixtures("frozen_now")
@pytest.mark.frozen_now_at(FROZEN_AT)
def test_send_ends_on_publication_when_no_excluded_batch_is_ready(codex_slice):  # 8, 41
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    accept(SID, "r1")
    codex_slice.ingest([user_line("…", client_id=cid("r1"))])
    assert "r1" not in committed_state(SID)["sends"]
    assert "r1" not in AsyncQuestionState.objects.get(session_id=SID).state["sends"]


@pytest.mark.usefixtures("frozen_now")
@pytest.mark.frozen_now_at(FROZEN_AT)
def test_send_kept_for_excluded_batch_until_it_resolves(codex_slice):  # 17, 23
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1"])  # q2 excluded
    accept(SID, "r1")
    codex_slice.ingest([user_line("…", client_id=cid("r1"))])
    assert committed_state(SID)["sends"]["r1"] == {
        "request_id": "r1", "client_message_id": cid("r1"), "boundary": ANY, "status": "accepted", "published": True,
    }
    with CaptureQueriesContext(connection) as ctx:
        resolve_by_outside_line(SID, "q2")
    assert "r1" not in committed_state(SID)["sends"]
    assert table_count(ctx, "UPDATE", "core_asyncquestionstate") == 1  # removed in the resolution write


@pytest.mark.usefixtures("frozen_now")
@pytest.mark.frozen_now_at(FROZEN_AT)
def test_text_only_send_keeps_skipped_records_until_consumed(codex_slice):  # 45
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"], answers=[])
    accept(SID, "r1")
    assert committed_state(SID)["sends"]["r1"]["answer_records"][0]["outcome"] == "skipped"
    with CaptureQueriesContext(connection) as ctx:
        codex_slice.ingest([user_line("text only", client_id=cid("r1"))])
    assert timeline_event_answers(SID)[0][0]["outcome"] == "skipped"
    assert "r1" not in committed_state(SID)["sends"]
    assert table_count(ctx, "UPDATE", "core_asyncquestionstate") == 1  # removed in the consumption write


@pytest.mark.usefixtures("frozen_now")
@pytest.mark.frozen_now_at(FROZEN_AT)
def test_late_recovery_publication_and_no_per_slice_work(codex_slice, query_log):  # 26
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    accept(SID, "r1")
    codex_slice.ingest([user_line("…", client_id=cid("r1"), timestamp=BEFORE_TIMELINE_SINCE)])  # `_capture` skips
    assert "published" not in committed_state(SID)["sends"]["r1"]
    query_log.clear()
    codex_slice.ingest([user_line("other"), assistant_line("ok")])
    assert query_log.count("core_asyncquestionstate") == 0  # nothing per slice while it waits
    saved_turn_end_with_ref(SID, NativeMessageRef("codex_client", cid("r1")))  # what `_saved_ref_groups` reads
    with transaction.atomic():  # as the production caller `_apply_referenced_sources`
        recover_referenced_messages(SID)
    assert timeline_event_answers(SID)
    assert "r1" not in committed_state(SID)["sends"]


def test_compute_only_link_and_recovery_consumption_during_flight(harness, outcome_writes, removal_writes):  # 21, 22
    open_question(SID, "q1", line=1)

    async def during():
        await compute_only_apply(SID, [user_line("…", client_id=cid("r1"))])  # link: `accepted`, q1 resolved
        assert committed_state(SID)["sends"]["r1"]["status"] == "accepted"
        await recovery_publication(SID, cid("r1"))  # consumption
        assert "r1" not in committed_state(SID)["sends"]  # removed in the consumption write, during the flight

    async def scenario():
        async with writer_scope():
            assert await in_flight(harness, "r1", payload=PAYLOAD, outcome="accepted", during=during) is True
            await drain_scheduled_removals()

    asyncio.run(scenario())
    assert outcome_writes == [] and removal_writes == []  # no outcome write, no deferred task


def test_last_outcome_write_removes_the_send(harness, outcome_writes, removal_writes, query_log):  # §5.9
    """An empty-``batch_ids`` send whose excluded batch resolves during its flight leaves in its outcome write."""
    open_question(SID, "q1", line=1)
    empty = {"revision": 1, "batch_ids": [], "answers": []}  # structured: q1 excluded, published at prepare

    async def during():
        await compute_only_apply(SID, [user_line("outside reply")])  # resolves q1: facts (1), (2) now hold
        assert "r1" in committed_state(SID)["sends"]  # (0) fails: in flight, not accepted
        query_log.clear()

    async def scenario():
        async with writer_scope():
            assert await in_flight(harness, "r1", payload=empty, outcome="accepted", during=during) is True
            await drain_scheduled_removals()

    asyncio.run(scenario())
    assert "r1" not in committed_state(SID)["sends"] and "r1" not in row_sends()
    assert len(outcome_writes) == 1 and removal_writes == []  # removed in the outcome write, no deferred task
    assert query_log.count("UPDATE core_asyncquestionstate") == 1


def test_rejected_send_is_removed_at_first_rejected_write_and_sender_sees_it(harness, outcome_writes):  # 22
    open_question(SID, "q1", line=1)

    async def scenario():
        async with writer_scope():
            with pytest.raises(JsonRpcError) as failure:  # the sender sees the rejection
                await in_flight(harness, "r1", payload=PAYLOAD, outcome="rejected")
            assert failure.value.code == -32602

    asyncio.run(scenario())
    assert "r1" not in committed_state(SID)["sends"] and len(outcome_writes) == 1
    assert committed_state(SID)["batches"]["q1"]["status"] == "ready"


def test_deferred_removal_runs_once_outside_any_transaction(harness, removal_writes):  # 30, 34
    # The gate holds the scheduled removal task before it takes the writer lock, so the second trigger
    # below always runs while the first task is pending.
    removal_writes.gate.clear()
    open_question(SID, "q1", line=1)
    empty = {"revision": 1, "batch_ids": [], "answers": []}  # structured: q1 excluded, published at prepare

    async def during():
        await compute_only_apply(SID, [user_line("outside reply")])  # resolves q1: facts (1), (2) now hold
        assert committed_state(SID)["batches"]["q1"]["status"] == "sent"
        assert "r1" in committed_state(SID)["sends"]  # (0) fails: in flight, not accepted
        assert not removal_pending(SID, "r1")

    async def scenario():
        async with writer_scope():
            with raises_code("send_uncertain"):
                await in_flight(harness, "r1", payload=empty, outcome="uncertain", during=during)
            assert removal_pending(SID, "r1")  # set at the end mark, task scheduled
            question_live_set.check_send_end(SID, "r1")  # a second trigger while the task waits
            removal_writes.gate.set()
            await drain_scheduled_removals()

    asyncio.run(scenario())
    assert "r1" not in committed_state(SID)["sends"]
    assert "r1" not in AsyncQuestionState.objects.get(session_id=SID).state["sends"]
    assert not removal_pending(SID, "r1")
    # One task only (the `removal_pending` guard), outside any transaction.
    assert [call["in_atomic_block"] for call in removal_writes] == [False]


def test_done_sends_are_removed_at_load(harness, removal_writes):  # 34, Part A leftovers
    store_row(SID, state_with(
        tombstone("q1", "sent", "r1"),
        send("r1", status="accepted", published=True),
        send("r2", status="prepared", batch_ids=["q1"], published=True),  # legacy unlinked: waits for its line
    ))

    async def scenario():
        async with writer_scope():
            bind_event_loop(asyncio.get_running_loop())
            await asyncio.to_thread(load_live_set)
            await drain_scheduled_removals()

    asyncio.run(scenario())
    assert list(committed_state(SID)["sends"]) == ["r2"]  # status condition of `send_is_done`
    assert list(AsyncQuestionState.objects.get(session_id=SID).state["sends"]) == ["r2"]
    assert len(removal_writes) == 1


def test_closed_loop_schedules_nothing(harness):
    put_state(SID, state_with(send("r1", status="accepted", published=True)))

    async def bind():
        bind_event_loop(asyncio.get_running_loop())

    asyncio.run(bind())  # the loop closes at the end of `asyncio.run`
    question_live_set.check_send_end(SID, "r1")
    assert not removal_pending(SID, "r1")


def test_failed_removal_clears_its_mark(harness, monkeypatch):
    put_state(SID, state_with(send("r1", status="accepted", published=True)))

    def fail(session_id, request_id):
        raise RuntimeError("disk")

    monkeypatch.setattr(async_questions, "remove_done_send", fail)

    async def scenario():
        async with writer_scope():
            question_live_set.check_send_end(SID, "r1")
            assert removal_pending(SID, "r1")
            await drain_scheduled_removals()

    asyncio.run(scenario())
    assert not removal_pending(SID, "r1")
    assert "r1" in committed_state(SID)["sends"]  # the next start-up check schedules it again


@pytest.mark.parametrize(("entry", "batches", "done"), [
    ({"status": "accepted", "batch_ids": ["q1"], "published": True}, {}, True),
    ({"status": "accepted", "batch_ids": ["q1"]}, {}, False),  # (1) not published
    ({"status": "accepted", "batch_ids": ["q1"], "excluded": ["q2"], "published": True}, {"q2": "ready"}, False),  # (2)
    ({"status": "accepted", "batch_ids": ["q1"], "excluded": ["q2"], "published": True}, {"q2": "sent"}, True),
    ({"status": "prepared", "batch_ids": ["q1"], "published": True}, {}, False),  # only an accepted send leaves
    ({"status": "uncertain", "batch_ids": ["q1"], "published": True}, {}, False),
    ({"status": "prepared", "excluded": ["q2"], "published": True}, {"q2": "sent"}, True),  # empty `batch_ids`
    ({"status": "uncertain", "excluded": ["q2"], "published": True}, {"q2": "ready"}, False),
])
def test_send_is_done(entry, batches, done):
    state = state_with(
        *[ready(item_id, line=2) if status == "ready" else tombstone(item_id, status, "x")
          for item_id, status in batches.items()],
    )
    assert send_is_done(state, send("r1", **entry)) is done


def test_end_check_waits_for_the_end_of_a_non_accepted_send_path(harness):
    put_state(SID, state_with(send("r1", status="prepared", excluded=["q2"], published=True)))
    question_live_set.mark_in_flight(SID, "r1")

    async def scenario():
        async with writer_scope():
            question_live_set.check_send_end(SID, "r1")
            assert not removal_pending(SID, "r1")  # (0): in flight and not accepted
            question_live_set.end_in_flight(SID, "r1")
            assert removal_pending(SID, "r1")  # the end mark checks it
            await drain_scheduled_removals()

    asyncio.run(scenario())
    assert not removal_pending(SID, "r1")


@pytest.mark.parametrize("under_writer_lock", [False, True])
def test_send_path_that_ends_before_the_commit_of_its_last_fact(harness, removal_writes, under_writer_lock):
    """The write keeps the done send (in flight); the path ends before that write commits; the commit checks it."""
    removal_writes.gate.clear()  # the loop runs while the write's thread works: hold the task
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=[])  # q1 excluded, published at prepare
    question_live_set.mark_in_flight(SID, "r1")

    def write_then_end():
        with transaction.atomic():
            apply_source_facts(SID, [user("u-out", line=2, at=FIXED_AT)], group_lines=(2, 2), last_line=2)
            question_live_set.end_in_flight(SID, "r1")  # its end check still sees q1 ready
            assert not removal_pending(SID, "r1")

    async def scenario():
        async with writer_scope():
            if under_writer_lock:
                # As a COMPUTE_ONLY apply: the commit callback runs inside the writer lease.
                await run_under_db_write_lock(lambda: sync_to_async(write_then_end)())
            else:
                await sync_to_async(write_then_end)()
            assert removal_pending(SID, "r1")  # the commit of the write that kept it
            removal_writes.gate.set()
            await drain_scheduled_removals()

    asyncio.run(scenario())
    assert "r1" not in committed_state(SID)["sends"] and "r1" not in row_sends()
    assert len(removal_writes) == 1


def test_commit_checks_the_sends_its_write_kept_in_flight(harness):
    """The send path can end between a write that kept its done send and the commit of that write."""
    put_state(SID, state_with(send("r1", status="prepared", excluded=["q2"], published=True)))

    async def scenario():
        async with writer_scope():
            question_live_set._store(SID, question_live_set._entry_of(committed_state(SID)), ("r1",))
            assert removal_pending(SID, "r1")
            await drain_scheduled_removals()

    asyncio.run(scenario())
    assert not removal_pending(SID, "r1")


def test_load_drops_every_memory_mark(harness):
    """The load runs once at the start: it replaces every session, so no mark of the memory survives it."""
    store_row(SID, state_with(send("r1", status="prepared", batch_ids=["q1"])))
    put_state(SID, state_with(send("r1", status="prepared", batch_ids=["q1"])))
    question_live_set.mark_in_flight(SID, "r1")
    question_live_set.mark_uncertain(SID, "r1")
    load_live_set()
    assert not question_live_set.in_flight(SID, "r1") and not has_uncertain_mark(SID, "r1")


def test_removal_mark_ends_with_its_session(harness):
    async def scenario():
        async with writer_scope():
            put_state(SID, state_with(send("r1", status="accepted", published=True)))
            question_live_set.check_send_end(SID, "r1")  # done: scheduled
            assert removal_pending(SID, "r1")
            question_live_set._drop((SID,))
            assert not removal_pending(SID, "r1")
            with logged_queries() as log:
                await drain_scheduled_removals()  # the task finds no stored send: no read
            # The query log sees every thread: count only what the removal would read.
            assert log.count("core_asyncquestionstate") == 0 and log.count("core_session") == 0

    asyncio.run(scenario())


def test_deferred_removal_checks_the_facts_again_on_the_row(harness, removal_writes):
    """The task decides on the row it writes: a row where the send is not done keeps it."""
    removal_writes.gate.clear()
    kept = state_with(ready("q2", line=2), send("r1", status="accepted", excluded=["q2"], published=True))

    async def scenario():
        async with writer_scope():
            put_state(SID, state_with(send("r1", status="accepted", published=True)))  # done in memory
            question_live_set.check_send_end(SID, "r1")
            assert removal_pending(SID, "r1")
            await sync_to_async(store_row)(SID, kept)  # the row: q2 still ready, so r1 is not done
            removal_writes.gate.set()
            await drain_scheduled_removals()

    asyncio.run(scenario())
    assert len(removal_writes) == 1
    assert AsyncQuestionState.objects.get(session_id=SID).state == kept


# -- Readers of the tombstone proofs (design §5.5, §5.10, D3, D6) --------------------------------


def test_duplicate_frame_of_consumed_send_returns_true_without_reading(harness, query_log):  # 37
    open_question(SID, "q1", line=1)

    async def scenario():
        async with writer_scope():
            assert await in_flight(harness, "r1", payload=PAYLOAD, outcome="accepted") is True
            await recovery_publication(SID, cid("r1"))  # consumed and removed
            assert "r1" not in committed_state(SID)["sends"]
            query_log.clear()
            delivered_before = harness.agent_send_count()
            assert await harness.send(payload=PAYLOAD, request_id="r1") is True  # duplicate frame
            assert query_log.count("core_asyncquestionstate") == 0
            assert harness.agent_send_count() == delivered_before

    asyncio.run(scenario())


def test_late_reconcile_answers_accepted_from_tombstone(harness):  # 24, D6
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])  # tab 2 answers q1
    resolve(SID, "q1", request_id="r0")  # tab 1's send resolves q1 first
    accept(SID, "r1")  # r1 selected a tombstone
    assert committed_state(SID)["batches"]["q1"]["also_sent"] == ["r1"]

    async def scenario():
        async with writer_scope():
            await recovery_publication(SID, cid("r1"))  # removed

    asyncio.run(scenario())
    assert "r1" not in committed_state(SID)["sends"]
    with logged_queries() as log:
        result = reconcile_from_memory(SID, ["r1", "r0"])
    assert log.count("core_asyncquestionstate") == 0
    assert result["requests"] == {"r1": "accepted", "r0": "accepted"}  # `also_sent`, then a `sent` tombstone
    assert result["snapshot"]["resolutions"] == {"q1": {"status": "sent", "request_id": "r0", "also_sent": ["r1"]}}
    assert not question_live_set.is_fenced(SID, "r1") and not question_live_set.is_fenced(SID, "r0")


def test_reconcile_of_a_dismissal_id_is_not_admitted(harness):  # M1 round 2
    open_question(SID, "q1", line=1)
    dismiss(SID, "q1")  # the tombstone's `request_id` is the dismissal id `dismiss-q1`
    result = reconcile_from_memory(SID, ["dismiss-q1"])
    assert result == {"requests": {"dismiss-q1": "not_admitted"}, "snapshot": {"resolutions": {}}}
    assert question_live_set.is_fenced(SID, "dismiss-q1")


def test_proof_rules_for_sent_and_dismissed_tombstones():  # M1 round 2
    put_state(SID, state_with(tombstone("q1", "dismissed", "d1", also_sent=["r2"]), tombstone("q2", "sent", "r3")))
    assert not request_proved_accepted(SID, "d1")  # a dismissal id is not a send
    assert request_proved_accepted(SID, "r2")  # `also_sent` proves whatever the status
    assert request_proved_accepted(SID, "r3")
    assert not request_proved_accepted(SID, "r4")
    assert not request_proved_accepted("another-session", "r3")


def test_duplicate_frame_of_removed_send_without_selection_is_delivered_again(harness):  # D3
    """A removed structured send with an empty ``batch_ids`` resolved no batch: nothing proves it."""
    open_question(SID, "q1", line=1)
    empty = {"revision": 1, "batch_ids": [], "answers": []}  # structured: q1 excluded

    async def during():
        await compute_only_apply(SID, [user_line("outside reply")])  # resolves q1

    async def scenario():
        async with writer_scope():
            assert await in_flight(harness, "r1", payload=empty, outcome="accepted", during=during) is True
            assert "r1" not in committed_state(SID)["sends"]  # removed in its outcome write
            delivered_before = harness.agent_send_count()
            assert await in_flight(harness, "r1", payload=empty, outcome="accepted") is True  # duplicate frame
            assert harness.agent_send_count() == delivered_before + 1

    asyncio.run(scenario())


@pytest.mark.parametrize("payload", [None, {"revision": 1, "batch_ids": [], "answers": []}])
def test_duplicate_plain_frame_is_delivered_again_even_when_a_tombstone_names_it(harness, payload):  # D3
    """A plain send's ``request_id`` can name a tombstone (its line resolved it): a plain frame is delivered.

    An empty ``batch_ids`` without ready batch is a plain send too (design §5.5).
    """
    put_state(SID, state_with(tombstone("q1", "sent", "r1")))

    async def scenario():
        async with writer_scope():
            assert await in_flight(harness, "r1", payload=payload, outcome="accepted") is True
            assert harness.agent_send_count() == 1

    asyncio.run(scenario())


def test_non_human_frame_with_answers_stays_invalid_when_proved(harness):
    put_state(SID, state_with(tombstone("q1", "sent", "r1")))

    async def scenario():
        async with writer_scope():
            with raises_code("async_questions_invalid"):
                await harness.send("Answer", PAYLOAD, origin="agent", request_id="r1")

    asyncio.run(scenario())
