"""The Codex send path of the manager: tw1 client ids, structured and plain sends, fences, reconcile.

Design: ``docs/plans/2026-11-24-codex-question-state-design.md`` §5.3, §5.5, §5.10.
"""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from asgiref.sync import sync_to_async

from tests.async_question_helpers import (
    dismiss,
    open_question,
    prepare_structured,
    question,
    raises_code,
    structured_submission,
    user,
    writer_scope,
)
from twicc.agent import AgentState, SendDeliveryError
from twicc.agent.completion_types import NativeMessageRef
from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.core.services import async_questions as service
from twicc.core.services import question_live_set
from twicc.core.services.question_live_set import committed_state, memory_snapshot
from twicc.providers import db_writer
from twicc.providers.codex.agent.manager import CodexAgentManager
from twicc.providers.codex.client_ids import client_boundary, parse_client_id
from twicc.providers.helpers import AgentSettings

pytestmark = pytest.mark.django_db(transaction=True)

# After the real clock: a question opened at this instant is after every admission of these tests.
LATER = datetime(2099, 1, 1, tzinfo=UTC)
NO_SELECTION = {"revision": 1, "batch_ids": [], "answers": []}


def answer_text(value="Yes"):
    """The answers block of the helper question (``Keep the menu?``) answered with ``value``."""
    return f"::: Answers to your questions\n\n**Question:** Keep the menu?\n\n**Answer:** {value}\n\n:::"


def response(value="Yes"):
    return {
        "revision": 1,
        "batch_ids": ["q1"],
        "answers": [{"item_id": "q1", "index": 0, "kind": "option", "value": value}],
    }


@pytest.fixture
def harness(monkeypatch):
    """A Codex session without question, and a fake live agent; tests open their batches."""
    project = Project.objects.create(id="send-project", directory="/tmp")
    session = Session.objects.create(
        id="send-session", project=project, provider=Provider.CODEX, file_path="send.jsonl"
    )
    agent = SimpleNamespace(
        state=AgentState.USER_TURN,
        agent_settings=AgentSettings(),
        apply_agent_settings=AsyncMock(),
        send=AsyncMock(return_value=True),
    )
    manager = CodexAgentManager()
    manager._agents[session.id] = agent
    monkeypatch.setattr(manager, "_check_ephemeral_readonly", lambda *_: None)

    async def send(text="", payload=None, origin="human", request_id="send-1", images=None):
        async with writer_scope():
            return await manager.send_to_session(
                session.id,
                project.id,
                "/tmp",
                text,
                AgentSettings(),
                async_questions=payload,
                request_id=request_id,
                send_origin=origin,
                images=images,
            )

    return SimpleNamespace(session=session, agent=agent, manager=manager, send=send)


@pytest.fixture
def completion_harness(harness):
    """Service sends exercise real completion receipts around native delivery."""
    from tests.agent_helpers import InitializedAgent

    agent = InitializedAgent(harness.session.id, harness.session.project_id)
    agent._set_state(AgentState.USER_TURN)
    agent.apply_agent_settings = AsyncMock()

    async def deliver(text, *, completion_token, completion_cursor, **kwargs):
        agent._completion_source_floor = completion_cursor
        agent._completion_input_pending(completion_token)
        if agent.send.return_value:
            agent._completion_activity()
        agent._completion_input_settled(completion_token, 'accepted' if agent.send.return_value else 'rejected')
        return agent.send.return_value

    agent.send = AsyncMock(side_effect=deliver, return_value=True)
    harness.manager._bind_completion_callbacks(agent)
    harness.manager._agents[harness.session.id] = agent
    harness.agent = agent
    return harness


def delivered(harness):
    """The ``submission`` of the last send the fake agent received."""
    return harness.agent.send.await_args.kwargs["submission"]


def last_client_id(harness):
    return delivered(harness)["client_message_id"]


def ready_ids(harness):
    return [batch["item_id"] for batch in memory_snapshot(harness.session.id)["batches"]]


def resolution(harness, item_id="q1"):
    return memory_snapshot(harness.session.id, item_ids=[item_id])["resolutions"].get(item_id)


def stored(harness, request_id="send-1"):
    """The stored structured send ``request_id`` (memory), ``None`` when none is stored."""
    return (committed_state(harness.session.id) or {"sends": {}})["sends"].get(request_id)


def unknown_delivery(harness, request_id="send-1"):
    """The send ``request_id`` has an unknown delivery: the row keeps ``prepared``, memory marks it (§5.5)."""
    return (stored(harness, request_id)["status"] == "prepared"
            and question_live_set.has_uncertain_mark(harness.session.id, request_id))


def link_line(harness, client_id, *, line):
    """The source user line of ``client_id`` reaches a live slice."""
    fact = user(f"u{line}", line=line, at=datetime.now(UTC), client_id=client_id)
    service.apply_source_facts(harness.session.id, [fact], group_lines=(line, line), last_line=line)


def forbid_writer_lock(monkeypatch):
    async def forbidden(*args, **kwargs):
        raise AssertionError("this send path takes no writer lock")

    monkeypatch.setattr(db_writer, "run_under_db_write_lock", forbidden)


# -- Client id -----------------------------------------------------------------------------------


@pytest.mark.parametrize("origin", ["human", "agent", "internal"])
def test_every_delivered_send_carries_tw1_client_id(harness, origin):
    before = datetime.now(UTC)
    asyncio.run(harness.send("hi", origin=origin, request_id="r1"))
    after = datetime.now(UTC)
    parsed = parse_client_id(last_client_id(harness))
    assert parsed.origin == origin and parsed.request_id == "r1"
    assert before.replace(microsecond=before.microsecond // 1000 * 1000) <= parsed.admitted_at <= after


def test_generated_request_id_is_the_one_in_the_client_id(harness):
    asyncio.run(harness.send("hi", request_id=None))
    submission = delivered(harness)
    assert parse_client_id(submission["client_message_id"]).request_id == submission["request_id"]
    assert submission["request_id"]


@pytest.mark.parametrize("request_id,origin", [("  ", "human"), ("r1", "robot")])
def test_invalid_request_id_or_origin_is_refused(harness, request_id, origin):
    with raises_code("async_questions_invalid"):
        asyncio.run(harness.send("hi", origin=origin, request_id=request_id))
    harness.agent.send.assert_not_awaited()


def test_tw1_client_id_is_the_one_delivered_and_reserved(harness):
    async def scenario():
        async with writer_scope():
            agent, _sdk, thread, _turn = runtime_agent(harness)
            try:
                assert await harness.manager.send_to_session(
                    harness.session.id, harness.session.project_id, "/tmp", "hi", AgentSettings(),
                    request_id="r1", send_origin="human",
                ) is True
                delivered_id = thread.turn_with_policy.await_args.kwargs["client_user_message_id"]
                assert parse_client_id(delivered_id).request_id == "r1"
                # The timeline and the completion match the user line by this ref.
                assert NativeMessageRef("codex_client", delivered_id) in agent._timeline_input_refs.values()
            finally:
                await stop_turn(agent)

    asyncio.run(scenario())


# -- Plain sends ---------------------------------------------------------------------------------


@pytest.mark.parametrize("origin", ["human", "agent", "internal"])
@pytest.mark.parametrize("attachment", [False, True])
def test_plain_sends_carry_their_origin_and_only_human_resolves(harness, origin, attachment):
    open_question(harness.session.id, "q1", line=1)
    asyncio.run(harness.send("" if attachment else "next", origin=origin, images=[{}] if attachment else None))
    submission = delivered(harness)
    parsed = parse_client_id(submission["client_message_id"])
    assert (parsed.origin, parsed.request_id) == (origin, "send-1")
    assert submission["origin"] == origin and submission["recorded"] is False
    assert submission["boundary"] == client_boundary(parsed)
    assert committed_state(harness.session.id)["sends"] == {}  # a plain send is never stored
    assert resolution(harness) == ({"status": "sent", "request_id": "send-1"} if origin == "human" else None)


def test_plain_send_makes_no_question_query(harness, query_log):
    asyncio.run(harness.send("hi", request_id="r1"))
    assert query_log.count("core_asyncquestionstate") == 0
    assert harness.agent.send.await_count == 1


def test_plain_human_send_before_every_ready_batch_reads_nothing(harness, query_log):
    open_question(harness.session.id, "q1", line=1, at=LATER)
    query_log.clear()
    asyncio.run(harness.send("hi", request_id="r1"))
    assert query_log.count("core_asyncquestionstate") == 0
    assert ready_ids(harness) == ["q1"]


@pytest.mark.parametrize("origin", ["agent", "internal"])
def test_plain_non_human_send_takes_no_writer_lock(harness, monkeypatch, origin):
    open_question(harness.session.id, "q1", line=1)
    forbid_writer_lock(monkeypatch)
    assert asyncio.run(harness.send("hi", origin=origin)) is True
    assert ready_ids(harness) == ["q1"]


def test_scheduled_outcome_is_left_to_the_agent(harness):
    """A scheduled delivery writes its outcome from the agent's turn task only."""
    open_question(harness.session.id, "q1", line=1)

    async def schedule(text, *, submission, **kwargs):
        submission["scheduled"] = True
        submission["_delivery_future"] = asyncio.get_running_loop().create_future()
        submission["_delivery_future"].set_result(True)
        return True

    harness.agent.send.side_effect = schedule
    assert asyncio.run(harness.send("next")) is True
    assert ready_ids(harness) == ["q1"]


def test_native_source_association_preserves_agent_origin(harness):
    open_question(harness.session.id, "q1", line=1)
    asyncio.run(harness.send("next", origin="agent"))
    # The line of an agent send reads as human by its text; its client id carries its origin.
    link_line(harness, last_client_id(harness), line=2)
    assert ready_ids(harness) == ["q1"]
    assert committed_state(harness.session.id)["sends"] == {}


def test_repeated_plain_request_is_delivered_again(harness):
    """D3: no caller sends the same id twice (F5); a plain send leaves nothing to find."""
    asyncio.run(harness.send("hi", request_id="r1"))
    asyncio.run(harness.send("hi", request_id="r1"))
    assert harness.agent.send.await_count == 2


# -- Structured sends ----------------------------------------------------------------------------


def test_answer_only_is_a_real_message(harness):
    open_question(harness.session.id, "q1", line=1)
    assert asyncio.run(harness.send(payload=response())) is True
    assert harness.agent.send.await_args.args[0] == answer_text()
    assert resolution(harness)["status"] == "sent"
    submission = delivered(harness)
    assert submission["recorded"] is True and submission["origin"] == "human"
    assert stored(harness)["client_message_id"] == submission["client_message_id"]


def test_combined_send_retains_source_language_and_attachment(harness):
    open_question(harness.session.id, "q1", line=1)
    image = {"source": {"data": "abc"}}
    asyncio.run(harness.send("Gardez ceci.", response("No"), images=[image]))
    assert harness.agent.send.await_count == 1
    assert harness.agent.send.await_args.args[0] == f"{answer_text('No')}\n\nGardez ceci."
    assert harness.agent.send.await_args.kwargs["images"] == [image]


def test_structured_send_boundary_is_its_admission(harness):
    open_question(harness.session.id, "q1", line=1)
    asyncio.run(harness.send("next", response()))
    parsed = parse_client_id(last_client_id(harness))
    assert stored(harness)["boundary"]["at"] == parsed.admitted_at.isoformat()


def test_non_human_structured_send_is_refused(harness):
    open_question(harness.session.id, "q1", line=1)
    with raises_code("async_questions_invalid"):
        asyncio.run(harness.send("hi", {"revision": 1, "batch_ids": ["q1"], "answers": []}, origin="agent",
                                 request_id="r1"))
    harness.agent.send.assert_not_awaited()
    assert stored(harness, "r1") is None


def test_empty_batch_ids_with_ready_batch_is_structured_and_excludes_all(harness):
    open_question(harness.session.id, "q1", line=1)
    asyncio.run(harness.send("hi", NO_SELECTION, request_id="r1"))
    assert committed_state(harness.session.id)["sends"]["r1"]["boundary"]["excluded_batch_ids"] == ["q1"]
    assert delivered(harness)["recorded"] is True
    assert ready_ids(harness) == ["q1"]


def test_empty_batch_ids_without_ready_batch_is_plain(harness):
    asyncio.run(harness.send("hi", NO_SELECTION, request_id="r1"))
    assert committed_state(harness.session.id) is None
    assert delivered(harness)["recorded"] is False


@pytest.mark.parametrize("command", ["/compact", "/plan", "/goal objective"])
def test_answers_plus_raw_command_reject_before_delivery(harness, command):
    open_question(harness.session.id, "q1", line=1)
    harness.manager._dispatch_hardcoded_command = AsyncMock()
    with raises_code("async_questions_command"):
        asyncio.run(harness.send(command, response()))
    assert ready_ids(harness) == ["q1"]
    harness.agent.send.assert_not_awaited()


def test_commands_and_settings_do_not_record_boundary(harness):
    open_question(harness.session.id, "q1", line=1)
    harness.manager._dispatch_hardcoded_command = AsyncMock()
    asyncio.run(harness.send("/compact"))
    asyncio.run(harness.send())
    assert committed_state(harness.session.id)["sends"] == {}
    assert ready_ids(harness) == ["q1"]


def test_empty_structured_submission_is_validated_from_memory(harness, query_log):
    open_question(harness.session.id, "q1", line=1)
    dismiss(harness.session.id, "q1")
    query_log.clear()
    with raises_code("async_questions_stale"):
        asyncio.run(harness.send("", {"revision": 1, "batch_ids": ["q1"], "answers": []}))
    assert query_log.count("core_asyncquestionstate") == 0


@pytest.mark.parametrize("failure", [False, SendDeliveryError("busy", code="agent_starting")])
def test_definite_rejection_keeps_ready(harness, failure):
    open_question(harness.session.id, "q1", line=1)
    if failure is False:
        harness.agent.send.return_value = False
    else:
        harness.agent.send.side_effect = failure
    if failure:
        with pytest.raises(SendDeliveryError):
            asyncio.run(harness.send("next", response()))
    else:
        assert asyncio.run(harness.send("next", response())) is False
    assert ready_ids(harness) == ["q1"]
    assert stored(harness) is None  # its input never left (design §5.9)


def test_uncertain_delivery_prohibits_replay_until_its_line_links_it(harness):
    open_question(harness.session.id, "q1", line=1)
    harness.agent.send.side_effect = TimeoutError("delivery unknown")
    for _ in range(2):
        with raises_code("send_uncertain"):
            asyncio.run(harness.send("next", response()))
    assert harness.agent.send.await_count == 1
    assert unknown_delivery(harness)
    link_line(harness, last_client_id(harness), line=2)
    assert stored(harness)["status"] == "accepted"
    assert asyncio.run(harness.send("next", response())) is True
    assert harness.agent.send.await_count == 1
    assert resolution(harness)["status"] == "sent"


def test_question_created_during_delivery_remains_ready(harness):
    open_question(harness.session.id, "q1", line=1)

    async def delivery(*args, **kwargs):
        await sync_to_async(open_question)(harness.session.id, "q2", line=2, at=LATER)
        return True

    harness.agent.send.side_effect = delivery
    asyncio.run(harness.send("next", response()))
    assert ready_ids(harness) == ["q2"]
    assert resolution(harness)["status"] == "sent"


def test_partial_answers_resolve_presented_batches(harness):
    fact = question("q1", line=1)
    second = {"index": 1, "title": "Keep it?", "options": ["Oui", "Non"]}
    fact = fact._replace(data={**fact.data, "questions": [*fact.data["questions"], second]})
    service.apply_source_facts(harness.session.id, [fact], group_lines=(1, 1), last_line=1)
    asyncio.run(harness.send(payload=response()))
    assert "Keep it?" not in harness.agent.send.await_args.args[0]
    assert resolution(harness)["status"] == "sent"


def test_stale_answer_rejects_without_send(harness):
    open_question(harness.session.id, "q1", line=1)
    dismiss(harness.session.id, "q1")
    with raises_code("async_questions_stale"):
        asyncio.run(harness.send("keep draft", response()))
    harness.agent.send.assert_not_awaited()


def test_bookkeeping_failure_after_delivery_remains_uncertain(harness, monkeypatch):
    open_question(harness.session.id, "q1", line=1)
    original = service.record_send_outcome

    def outcome(session_id, submission, status):
        if status == "accepted":
            raise OSError("bookkeeping unavailable")
        return original(session_id, submission, status)

    monkeypatch.setattr(service, "record_send_outcome", outcome)
    with raises_code("send_uncertain"):
        asyncio.run(harness.send("next", response()))
    assert harness.agent.send.await_count == 1
    assert ready_ids(harness) == ["q1"]
    assert unknown_delivery(harness)


def test_late_steering_source_keeps_excluded_and_newer_questions_available(harness):
    open_question(harness.session.id, "q1", line=1)
    open_question(harness.session.id, "q2", line=2)
    asyncio.run(harness.send("next", response()))
    before = stored(harness)["boundary"]
    assert before["excluded_batch_ids"] == ["q2"]
    open_question(harness.session.id, "q3", line=3, at=LATER)
    link_line(harness, last_client_id(harness), line=4)
    assert ready_ids(harness) == ["q2", "q3"]
    assert stored(harness)["boundary"] == before


def test_definite_rejected_request_can_retry(harness):
    open_question(harness.session.id, "q1", line=1)
    prepare_structured(harness.session.id, "send-1", batch_ids=["q1"])
    service.record_send_outcome(harness.session.id, structured_submission("send-1"), "rejected")
    assert stored(harness) is None
    assert asyncio.run(harness.send("next", response())) is True
    assert harness.agent.send.await_count == 1


def test_rejected_send_retried_under_its_request_id_formats_once(harness):
    open_question(harness.session.id, "q1", line=1)
    harness.agent.send.return_value = False
    assert asyncio.run(harness.send("next", response())) is False
    assert stored(harness) is None
    harness.agent.send.return_value = True
    assert asyncio.run(harness.send("next", response())) is True
    text = harness.agent.send.await_args.args[0]
    assert text == f"{answer_text()}\n\nnext"
    assert stored(harness)["status"] == "accepted"


def test_codex_start_failure_is_rejected_and_answers_stay_ready(harness, monkeypatch):
    open_question(harness.session.id, "q1", line=1)
    harness.manager._agents.clear()
    monkeypatch.setattr(harness.manager, "_create_agent", AsyncMock(side_effect=OSError("spawn failed")))
    with pytest.raises(SendDeliveryError) as caught:
        asyncio.run(harness.send("next", response()))
    assert caught.value.code == "agent_start_failed"
    assert caught.value.reason == "start_failed"
    assert ready_ids(harness) == ["q1"]
    assert stored(harness) is None


def test_codex_command_launch_failure_is_reported(harness, monkeypatch):
    harness.manager._agents.clear()
    monkeypatch.setattr(harness.manager, "_create_agent", AsyncMock(side_effect=OSError("spawn failed")))
    with pytest.raises(SendDeliveryError) as caught:
        asyncio.run(harness.send("/compact"))
    assert caught.value.code == "agent_start_failed"


# -- Repeated request ids and fences (memory) ----------------------------------------------------


def test_repeated_accepted_structured_request_returns_true_without_read(harness, query_log):
    open_question(harness.session.id, "q1", line=1)
    assert asyncio.run(harness.send("hi", response(), request_id="r1")) is True
    query_log.clear()
    assert asyncio.run(harness.send("hi", response(), request_id="r1")) is True
    assert query_log.count("core_asyncquestionstate") == 0
    assert harness.agent.send.await_count == 1


@pytest.mark.parametrize("status", ["prepared", "uncertain"])
def test_repeated_unresolved_structured_request_is_not_delivered_again(harness, query_log, status):
    open_question(harness.session.id, "q1", line=1)
    prepare_structured(harness.session.id, "r1", batch_ids=["q1"])
    if status == "uncertain":
        service.record_send_outcome(harness.session.id, structured_submission("r1"), "uncertain")
    query_log.clear()
    with raises_code("send_uncertain"):
        asyncio.run(harness.send("hi", response(), request_id="r1"))
    assert query_log.count("core_asyncquestionstate") == 0
    harness.agent.send.assert_not_awaited()


@pytest.mark.parametrize("payload", [None, response()])
def test_fenced_request_is_not_admitted(harness, payload):
    open_question(harness.session.id, "q1", line=1)
    question_live_set.fence(harness.session.id, ["r7"])
    with raises_code("async_questions_not_admitted"):
        asyncio.run(harness.send("hi", payload, request_id="r7"))
    harness.agent.send.assert_not_awaited()
    assert ready_ids(harness) == ["q1"]


# -- Reconcile (memory) --------------------------------------------------------------------------


def test_reconcile_reads_neither_project_nor_settings(harness, query_log, monkeypatch):
    forbid_writer_lock(monkeypatch)
    result = asyncio.run(harness.manager.reconcile_question_sends(harness.session.id, ["r1"]))
    assert result == {"requests": {"r1": "not_admitted"}, "snapshot": {"resolutions": {}}}
    assert query_log.count("core_project") == 0 and query_log.count("core_asyncquestionstate") == 0
    # A delayed frame of the reconciled id is never admitted.
    with raises_code("async_questions_not_admitted"):
        asyncio.run(harness.send("hi", request_id="r1"))
    harness.agent.send.assert_not_awaited()


def test_reconcile_answers_a_stored_send_from_memory(harness, query_log, monkeypatch):
    open_question(harness.session.id, "q1", line=1)
    assert asyncio.run(harness.send("hi", response(), request_id="r1")) is True
    query_log.clear()
    forbid_writer_lock(monkeypatch)
    result = asyncio.run(harness.manager.reconcile_question_sends(harness.session.id, ["r1"]))
    assert result == {
        "requests": {"r1": "accepted"},
        "snapshot": {"resolutions": {"q1": {"status": "sent", "request_id": "r1"}}},
    }
    assert query_log.count("core_asyncquestionstate") == 0


def test_reconcile_waits_for_the_send_gate(harness):
    open_question(harness.session.id, "q1", line=1)

    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        async def deliver(*args, **kwargs):
            entered.set()
            await release.wait()
            return True

        harness.agent.send.side_effect = deliver
        async with writer_scope():
            sending = asyncio.create_task(harness.send("next", response(), request_id="gate-1"))
            await entered.wait()
            reconcile = asyncio.create_task(
                harness.manager.reconcile_question_sends(harness.session.id, ["gate-1"])
            )
            await asyncio.sleep(0)
            assert not reconcile.done()
            release.set()
            assert await sending is True
            return await reconcile

    assert asyncio.run(scenario())["requests"] == {"gate-1": "accepted"}


# -- WebSocket, CLI and payload service entries --------------------------------------------------


@pytest.mark.parametrize("provider,existing", [("codex", False), ("claude_code", True)])
def test_ws_rejects_structured_fields_on_draft_and_other_provider(harness, monkeypatch, provider, existing):
    from twicc.asgi import WSConsumer
    from twicc import asgi

    monkeypatch.setattr(asgi, "get_session_provider", AsyncMock(return_value=provider if existing else None))
    consumer = WSConsumer()
    consumer.send_json = AsyncMock()
    asyncio.run(
        consumer._handle_send_message_admitted(
            {
                "session_id": harness.session.id,
                "project_id": harness.session.project_id,
                "provider": provider,
                "text": "next",
                "request_id": "browser-1",
                "async_questions": response(),
            }
        )
    )
    frame = consumer.send_json.await_args.args[0]
    assert frame["code"] == "async_questions_invalid"
    assert frame["request_id"] == "browser-1"
    assert frame["session_id"] == harness.session.id


def test_ws_answer_only_passes_raw_text_and_trusted_origin(harness, monkeypatch):
    from twicc.asgi import WSConsumer
    from twicc import asgi

    monkeypatch.setattr(asgi, "ensure_provider_running", lambda *_: None)
    monkeypatch.setattr(asgi, "get_project_directory", AsyncMock(return_value="/tmp"))
    # Settings-only early return must recognize selected answers without a live process.
    manager = SimpleNamespace(get_agent_info=lambda *_: None, send_to_session=AsyncMock(return_value=True))
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda *_: manager))
    helpers = SimpleNamespace(resolve_agent_settings=lambda s: s, enforce_agent_settings_consistency=lambda s: s)
    monkeypatch.setattr(asgi, "get_provider_helpers", lambda *_: helpers)

    async def run():
        async with writer_scope():
            consumer = WSConsumer()
            consumer.send_json = AsyncMock()
            consumer.channel_layer = SimpleNamespace(group_send=AsyncMock())
            await consumer._handle_send_message_admitted(
                {
                    "session_id": harness.session.id,
                    "project_id": harness.session.project_id,
                    "text": "",
                    "request_id": "browser-1",
                    "async_questions": response(),
                    "send_origin": "agent",
                }
            )
            return consumer

    consumer = asyncio.run(run())
    assert manager.send_to_session.await_args.args[3] == ""
    assert manager.send_to_session.await_args.kwargs["async_questions"] == response()
    assert manager.send_to_session.await_args.kwargs["send_origin"] == "human"
    assert manager.send_to_session.await_args.kwargs["request_id"] == "browser-1"
    assert consumer.send_json.await_args.args[0]["type"] == "send_ack"


@pytest.mark.parametrize("command", ["send-message", "send-messages"])
@pytest.mark.parametrize("caller", ["human", "self_agent", "external_mcp"])
def test_cli_private_origin_and_generated_request_id(harness, monkeypatch, command, caller):
    from typer.testing import CliRunner
    from twicc.cli import app
    from twicc.cli._drop_request import transport, whoami
    from twicc.cli._drop_request.polling import PollOutcome
    from twicc.mcp.identity import external_caller, ExternalCaller

    monkeypatch.setattr(whoami, "resolve_current_session", lambda: harness.session if caller == "self_agent" else None)
    monkeypatch.setattr(transport, "ensure_server_available", lambda: None)
    outcome = PollOutcome("sent", {"session_id": harness.session.id, "provider": "codex"}, True)
    seen = []

    class Submission:
        request_uuid = "transport-1"

        def cleanup(self):
            pass

        def was_received(self):
            return True

        def poll(self):
            return outcome

    def submit(payload, **kwargs):
        seen.append(payload)
        return Submission()

    monkeypatch.setattr(transport, "submit", submit)
    monkeypatch.setattr(transport, "wait", lambda *args, **kwargs: outcome)
    token = external_caller.set(ExternalCaller("external-1", "Other agent") if caller == "external_mcp" else None)
    try:
        args = [command, harness.session.id, "--no-expand"]
        args += ["next"] if command == "send-message" else ["--message", "next"]
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 0, result.output
    finally:
        external_caller.reset(token)
    assert len(seen) == 1
    assert seen[0]["_send_origin"] == ("human" if caller == "human" else "agent")
    from uuid import UUID

    UUID(seen[0]["_send_request_id"])
    if caller == "self_agent":
        assert seen[0]["text"] == "next"  # Self-send has no sender header; private origin still identifies the agent.


def payload_send(harness, monkeypatch, payload):
    import twicc.core.services.send_message as sends
    from twicc.agent.registry import get_agent_manager_registry

    registry = get_agent_manager_registry()
    monkeypatch.setattr(registry, "get", lambda *_: harness.manager)
    monkeypatch.setattr(sends, "ensure_provider_running", lambda *_: None)

    async def run():
        async with writer_scope():
            return await sends.send_message_to_session_from_payload(payload)

    return asyncio.run(run())


@pytest.mark.parametrize("origin", ["human", "agent", "internal"])
def test_payload_service_forwards_private_provenance(completion_harness, monkeypatch, origin):
    harness = completion_harness
    open_question(harness.session.id, "q1", line=1)
    result = payload_send(harness, monkeypatch, {
        "session_id": harness.session.id, "text": "  next  ", "_send_origin": origin, "_send_request_id": "cli-1",
    })
    assert result.success
    assert harness.agent.send.await_args.args[0] == "  next  "
    parsed = parse_client_id(delivered(harness)["client_message_id"])
    assert (parsed.origin, parsed.request_id) == (origin, "cli-1")
    assert (resolution(harness) is not None) == (origin == "human")


def test_payload_service_does_not_claim_delivery_when_manager_returns_false(completion_harness, monkeypatch):
    harness = completion_harness
    open_question(harness.session.id, "q1", line=1)
    harness.agent.send.return_value = False
    result = payload_send(harness, monkeypatch, {
        "session_id": harness.session.id, "text": "next", "_send_origin": "human", "_send_request_id": "cli-false",
    })
    assert not result.success
    assert ready_ids(harness) == ["q1"]


def test_other_provider_payload_keeps_existing_text_normalization(harness, monkeypatch):
    import twicc.core.services.send_message as sends
    from twicc.agent.registry import get_agent_manager_registry

    harness.session.provider = Provider.CLAUDE_CODE
    harness.session.save(update_fields=["provider"])
    manager = SimpleNamespace(send_to_session=AsyncMock(return_value=True))
    monkeypatch.setattr(get_agent_manager_registry(), "get", lambda *_: manager)
    monkeypatch.setattr(sends, "ensure_provider_running", lambda *_: None)
    result = asyncio.run(
        sends.send_message_to_session_from_payload({"session_id": harness.session.id, "text": "  next  "})
    )
    assert result.success
    assert manager.send_to_session.await_args.args[3] == "next"
    assert "async_questions" not in manager.send_to_session.await_args.kwargs


# -- Gates ---------------------------------------------------------------------------------------


def test_dismissal_waits_for_send_delivery_gate(harness):
    open_question(harness.session.id, "q1", line=1)

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def deliver(*args, **kwargs):
            entered.set()
            await release.wait()
            return True

        harness.agent.send.side_effect = deliver
        async with writer_scope():
            send = asyncio.create_task(harness.send("next", response(), request_id="gate-1"))
            await entered.wait()
            dismissal = asyncio.create_task(
                harness.manager.dismiss_async_question(harness.session.id, "q1", request_id="dismiss-1")
            )
            await asyncio.sleep(0)
            assert not dismissal.done()
            release.set()
            assert await send is True
            resolved = await dismissal
            assert resolved["resolutions"]["q1"] == {"status": "sent", "request_id": "gate-1"}

    asyncio.run(run())


# -- Real agent over a fake SDK ------------------------------------------------------------------


def runtime_agent(harness):
    from openai_codex import TextInput
    from twicc.providers.codex.agent.agent import CodexAgent

    sdk = SimpleNamespace(
        _client=SimpleNamespace(_sync=SimpleNamespace(_approval_handler=None)), _ensure_initialized=AsyncMock()
    )
    turn = SimpleNamespace(id="physical-turn", thread_id=harness.session.id, _codex=sdk)
    turn.finished = asyncio.Event()

    async def stream():
        await turn.finished.wait()
        if False:
            yield

    turn.stream = stream
    thread = SimpleNamespace(id=harness.session.id, turn_with_policy=AsyncMock(return_value=turn))
    agent = CodexAgent(
        harness.session.id, harness.session.project_id, "/tmp", AgentSettings(permission_mode="yolo"), sdk, thread
    )
    agent._set_state(AgentState.USER_TURN)
    agent._notify_state_change = AsyncMock()
    agent._broadcast_stream_event = AsyncMock()
    agent._handle_error = AsyncMock()
    agent._build_turn_input = AsyncMock(return_value=[TextInput("next")])
    agent.apply_agent_settings = AsyncMock()
    harness.manager._agents[harness.session.id] = agent
    return agent, sdk, thread, turn


async def stop_turn(agent):
    if agent._turn_task:
        agent._turn_task.cancel()
        await asyncio.gather(agent._turn_task, return_exceptions=True)


async def manager_send(harness, request_id, payload=None, text="next"):
    return await harness.manager.send_to_session(
        harness.session.id, harness.session.project_id, "/tmp", text, AgentSettings(),
        request_id=request_id, send_origin="human", async_questions=payload,
    )


@pytest.mark.parametrize("outcome", ["accepted", "rejected", "uncertain"])
def test_background_start_keeps_prepared_until_provider_outcome(harness, outcome):
    from openai_codex.errors import JsonRpcError

    open_question(harness.session.id, "q1", line=1)

    async def run():
        async with writer_scope():
            agent, _sdk, thread, turn = runtime_agent(harness)
            entered, release = asyncio.Event(), asyncio.Event()

            async def open_turn(*args, **kwargs):
                entered.set()
                await release.wait()
                if outcome == "rejected":
                    raise JsonRpcError(-32602, "bad input")
                if outcome == "uncertain":
                    raise TimeoutError("unknown delivery")
                return turn

            thread.turn_with_policy.side_effect = open_turn
            try:
                sending = asyncio.create_task(manager_send(harness, "background-1", response()))
                await entered.wait()
                assert not sending.done()
                before = stored(harness, "background-1")
                assert before["status"] == "prepared"
                assert ready_ids(harness) == ["q1"]
                release.set()
                if outcome == "accepted":
                    assert await sending is True
                    await asyncio.wait_for(agent._current_turn_ready.wait(), 1)
                else:
                    with pytest.raises(Exception) as failure:
                        await sending
                    if outcome == "uncertain":
                        assert failure.value.code == "send_uncertain"
                    await agent._turn_task
                delivered_id = thread.turn_with_policy.await_args.kwargs["client_user_message_id"]
                assert delivered_id == before["client_message_id"]
                assert parse_client_id(delivered_id).request_id == "background-1"
                after = stored(harness, "background-1")
                if outcome == "rejected":
                    assert after is None
                elif outcome == "uncertain":
                    assert unknown_delivery(harness, "background-1") and after["boundary"] == before["boundary"]
                else:
                    assert after["status"] == outcome and after["boundary"] == before["boundary"]
                assert ready_ids(harness) == ([] if outcome == "accepted" else ["q1"])
                if outcome != "accepted":
                    agent._handle_error.assert_awaited_once()
            finally:
                await stop_turn(agent)

    asyncio.run(run())


@pytest.mark.parametrize("route", ["steer", "goal_steer", "fallback_start", "fallback_steer"])
@pytest.mark.parametrize("text", ["", "next"])
def test_live_routes_keep_one_native_client_id(harness, route, text):
    from openai_codex.errors import JsonRpcError
    from openai_codex.generated.v2_all import TurnSteerResponse

    open_question(harness.session.id, "q1", line=1)

    async def run():
        async with writer_scope():
            agent, sdk, thread, turn = runtime_agent(harness)
            agent._set_state(AgentState.ASSISTANT_TURN)
            agent._current_turn = turn
            agent._current_turn_ready.set()
            ids = []

            async def request(method, params, **kwargs):
                assert method == "turn/steer"
                ids.append(params["clientUserMessageId"])
                if route.startswith("fallback") and len(ids) == 1:
                    raise JsonRpcError(-32600, "no active turn to steer")
                return TurnSteerResponse(turn_id="physical-turn")

            sdk._client.request = request
            if route == "goal_steer":

                async def goal(items, *, client_user_message_id):
                    ids.append(client_user_message_id)
                    return TurnSteerResponse(turn_id="physical-turn")

                agent._goal_monitor = SimpleNamespace(steer=goal)
            if route == "fallback_steer":
                thread.turn_with_policy.side_effect = JsonRpcError(-32600, "turn busy")
            try:
                assert await manager_send(harness, "route-1", response(), text=text) is True
                send = stored(harness, "route-1")
                assert send["status"] == "accepted"
                assert resolution(harness)["status"] == "sent"
                assert ids and set(ids) == {send["client_message_id"]}
                assert parse_client_id(send["client_message_id"]).request_id == "route-1"
                if route.startswith("fallback"):
                    assert thread.turn_with_policy.await_args.kwargs["client_user_message_id"] == ids[0]
            finally:
                await stop_turn(agent)

    asyncio.run(run())


def test_background_delivery_keeps_send_gate_until_native_acceptance(harness):
    open_question(harness.session.id, "q1", line=1)

    async def run():
        async with writer_scope():
            agent, _sdk, thread, turn = runtime_agent(harness)
            entered, release = asyncio.Event(), asyncio.Event()

            async def open_turn(*args, **kwargs):
                entered.set()
                await release.wait()
                return turn

            thread.turn_with_policy.side_effect = open_turn
            send = asyncio.create_task(manager_send(harness, "scheduled-gate", response()))
            dismissal = None
            try:
                await entered.wait()
                assert not send.done(), "Scheduling alone must not acknowledge provider delivery"
                dismissal = asyncio.create_task(
                    harness.manager.dismiss_async_question(harness.session.id, "q1", request_id="d")
                )
                await asyncio.sleep(0)
                assert not dismissal.done()
                release.set()
                assert await send is True
                resolved = await dismissal
                assert resolved["resolutions"]["q1"] == {"status": "sent", "request_id": "scheduled-gate"}
            finally:
                release.set()
                if dismissal:
                    await asyncio.gather(dismissal, return_exceptions=True)
                await asyncio.gather(send, return_exceptions=True)
                await stop_turn(agent)

    asyncio.run(run())


@pytest.mark.parametrize("cancel_before_start", [True, False])
def test_cancelled_scheduled_send_settles_future_and_releases_gate(harness, cancel_before_start):
    open_question(harness.session.id, "q1", line=1)

    async def run():
        async with writer_scope():
            agent, _sdk, thread, _turn = runtime_agent(harness)
            entered = asyncio.Event()

            async def open_turn(*args, **kwargs):
                entered.set()
                await asyncio.Future()

            thread.turn_with_policy.side_effect = open_turn
            if cancel_before_start:
                original = agent._schedule_turn

                def schedule(*args, **kwargs):
                    original(*args, **kwargs)
                    agent._turn_task.cancel()

                agent._schedule_turn = schedule
            sending = asyncio.create_task(manager_send(harness, "cancelled-1", response()))
            if cancel_before_start:
                with raises_code("send_uncertain"):
                    await asyncio.wait_for(sending, 1)
                thread.turn_with_policy.assert_not_awaited()
            else:
                await entered.wait()
                sending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await sending
            assert unknown_delivery(harness, "cancelled-1")
            assert ready_ids(harness) == ["q1"]
            with raises_code("send_uncertain"):
                await asyncio.wait_for(manager_send(harness, "cancelled-1", response()), 1)
            assert agent._turn_task.done()

    asyncio.run(run())


def test_dead_before_background_start_does_not_open_provider_turn(harness):
    open_question(harness.session.id, "q1", line=1)

    async def run():
        async with writer_scope():
            agent, _sdk, thread, _turn = runtime_agent(harness)
            original = agent._schedule_turn

            def schedule(*args, **kwargs):
                original(*args, **kwargs)
                agent._set_state(AgentState.DEAD)

            agent._schedule_turn = schedule
            try:
                with raises_code("agent_dead"):
                    await asyncio.wait_for(manager_send(harness, "dead-1", response()), 1)
                thread.turn_with_policy.assert_not_awaited()
                assert stored(harness, "dead-1") is None  # rejected: its input never left
                assert ready_ids(harness) == ["q1"]
            finally:
                await stop_turn(agent)

    asyncio.run(run())


@pytest.mark.parametrize("route", ["steer", "fallback_start"])
def test_provider_delivery_then_native_bookkeeping_rejection_never_replays(harness, monkeypatch, route):
    from openai_codex.errors import JsonRpcError
    from openai_codex.generated.v2_all import TurnSteerResponse

    open_question(harness.session.id, "q1", line=1)
    original = service.record_send_outcome

    def outcome(session_id, submission, status):
        if status == "accepted":
            raise JsonRpcError(-32602, "bookkeeping rejection after provider delivery")
        return original(session_id, submission, status)

    monkeypatch.setattr(service, "record_send_outcome", outcome)

    async def run():
        async with writer_scope():
            agent, sdk, thread, turn = runtime_agent(harness)
            agent._set_state(AgentState.ASSISTANT_TURN)
            agent._current_turn = turn
            agent._current_turn_ready.set()
            attempts = []

            async def request(method, params, **kwargs):
                attempts.append(params)
                if route == "fallback_start":
                    raise JsonRpcError(-32600, "no active turn to steer")
                return TurnSteerResponse(turn_id=turn.id)

            sdk._client.request = request
            try:
                with raises_code("send_uncertain"):
                    await manager_send(harness, "bookkeeping-1", response())
                assert len(attempts) == 1
                assert thread.turn_with_policy.await_count == (1 if route == "fallback_start" else 0)
            finally:
                await stop_turn(agent)

    asyncio.run(run())
    assert unknown_delivery(harness, "bookkeeping-1")
    assert ready_ids(harness) == ["q1"]


def test_cold_resume_keeps_submission_through_agent_start(harness, monkeypatch):
    open_question(harness.session.id, "q1", line=1)

    async def run():
        async with writer_scope():
            agent, _sdk, thread, _turn = runtime_agent(harness)
            harness.manager._agents.clear()
            agent._work_dirs = []
            captured = {}

            async def start(session_id, project_id, cwd, text, *, resume, settings, images, submission):
                captured.update(resume=resume, submission=submission, images=images, settings=settings)
                harness.manager._agents[session_id] = agent
                await agent.start(text, AsyncMock(), resume=resume, images=images, submission=submission)
                return session_id

            monkeypatch.setattr(harness.manager, "_start_agent", start)
            try:
                assert await manager_send(harness, "cold-1", response()) is True
                assert captured["resume"] is True
                assert captured["submission"]["request_id"] == "cold-1"
                delivered_id = thread.turn_with_policy.await_args.kwargs["client_user_message_id"]
                assert delivered_id == captured["submission"]["client_message_id"]
                assert parse_client_id(delivered_id).request_id == "cold-1"
            finally:
                await stop_turn(agent)

    asyncio.run(run())


def test_real_agent_sends_one_combined_text_with_images(harness, monkeypatch):
    from twicc.providers.codex.agent.agent import CodexAgent

    open_question(harness.session.id, "q1", line=1)
    monkeypatch.setattr("twicc.providers.codex.agent.agent.apply_pending_context", lambda _, text: text)

    async def run():
        async with writer_scope():
            agent, _sdk, thread, _turn = runtime_agent(harness)
            agent._build_turn_input = CodexAgent._build_turn_input.__get__(agent, CodexAgent)
            agent._reconcile_context = AsyncMock()
            image = {"source": {"type": "base64", "media_type": "image/png", "data": "YWJj"}}
            try:
                assert await harness.manager.send_to_session(
                    harness.session.id, harness.session.project_id, "/tmp", "Gardez ceci.", AgentSettings(),
                    images=[image], request_id="sdk-combined", send_origin="human", async_questions=response("No"),
                ) is True
                assert thread.turn_with_policy.await_count == 1
                items = thread.turn_with_policy.await_args.args[0]
                assert items[0].url == "data:image/png;base64,YWJj"
                assert items[1].text == f"{answer_text('No')}\n\nGardez ceci."
            finally:
                await stop_turn(agent)

    asyncio.run(run())


def cold_send(harness, monkeypatch, prepare):
    """Run one cold send through the real agent start; ``prepare(agent, thread)`` installs the failure."""
    open_question(harness.session.id, "q1", line=1)

    async def run():
        async with writer_scope():
            agent, _sdk, thread, _turn = runtime_agent(harness)
            harness.manager._agents.clear()
            agent._work_dirs = []
            del agent._handle_error  # runtime_agent mocks it; these tests read the kill_reason that it assigns
            agent.report_start_failure = True
            agent._codex = SimpleNamespace(close=AsyncMock())
            agent._transition_to_dead = AsyncMock()
            prepare(agent, thread)

            async def start(session_id, project_id, cwd, text, *, resume, settings, images, submission):
                harness.manager._agents[session_id] = agent
                await agent.start(text, AsyncMock(), resume=resume, images=images, submission=submission)
                return session_id

            monkeypatch.setattr(harness.manager, "_start_agent", start)
            try:
                with pytest.raises(SendDeliveryError) as caught:
                    await manager_send(harness, "cold-1", response())
                return agent, thread, caught.value
            finally:
                await stop_turn(agent)

    return asyncio.run(run())


def test_codex_failure_before_the_turn_opens_is_a_start_failure(harness, monkeypatch):
    def prepare(agent, _thread):
        agent._build_turn_input = AsyncMock(side_effect=RuntimeError("bad input"))

    agent, thread, error = cold_send(harness, monkeypatch, prepare)
    assert (error.code, error.reason) == ("agent_start_failed", "start_failed")
    assert agent.kill_reason == "agent-start-failed"
    thread.turn_with_policy.assert_not_awaited()


def test_codex_failure_while_the_turn_opens_stays_uncertain(harness, monkeypatch):
    def prepare(_agent, thread):
        thread.turn_with_policy = AsyncMock(side_effect=OSError("connection lost"))

    agent, _thread, error = cold_send(harness, monkeypatch, prepare)
    assert error.code == "send_uncertain"
    assert agent.kill_reason == "error"


def test_codex_new_session_failure_before_the_turn_reaches_the_wait(harness):
    async def run():
        async with writer_scope():
            agent, _sdk, thread, _turn = runtime_agent(harness)
            agent._work_dirs = []
            del agent._handle_error
            agent.report_start_failure = True
            agent._codex = SimpleNamespace(close=AsyncMock())
            agent._transition_to_dead = AsyncMock()
            agent._build_turn_input = AsyncMock(side_effect=RuntimeError("bad input"))
            harness.manager._bind_completion_callbacks(agent)
            await agent.start("hi", AsyncMock(), resume=False, completion_token="t")
            await agent._turn_task
            with pytest.raises(SendDeliveryError) as caught:
                await harness.manager.wait_for_completion_input("t")
            assert (caught.value.code, caught.value.reason) == ("agent_start_failed", "start_failed")
            thread.turn_with_policy.assert_not_awaited()

    asyncio.run(run())
