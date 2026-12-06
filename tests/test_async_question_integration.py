"""Recorded Codex questions converge through ingestion, delivery, and recompute."""

import asyncio
import queue
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest

from tests.content_storage_helpers import read_current
from asgiref.sync import sync_to_async
from django.test import Client
from openai_codex.errors import JsonRpcError
from openai_codex.generated.v2_all import ItemCompletedNotification, ItemStartedNotification, TurnSteerResponse
from openai_codex.models import Notification

from tests.async_question_helpers import TIMELINE_SINCE, logged_queries
from tests.async_question_rollout import record, user
from tests.statistics_threads import keep_writer_threads
from tests.test_codex_send_fallback import Turn, cleanup
from twicc.agent import AgentState, SendDeliveryError
from twicc.auth.session_auth import bind_session
from twicc.core.enums import Provider
from twicc.core.models import AsyncQuestionState, Project, Session, SessionItem
from twicc.core.services import question_live_set
from twicc.core.services.question_live_set import committed_state, memory_snapshot
from twicc.providers import db_writer
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.codex.agent.manager import CodexAgentManager
from twicc.providers.codex.client_ids import parse_client_id
from twicc.providers.codex.compute import get_compute
from twicc.providers.helpers import AgentSettings
from twicc.providers.live_sync import LiveSyncLimits

# The lines are dated 2026-10-05: freeze the clock one day later so the content storage sees hot sessions.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("frozen_now"),
    pytest.mark.frozen_now_at(datetime(2026, 10, 6, 9, 12, tzinfo=UTC)),
]

# Recorded question content from the two protocol observations in spec section 2.
OBSERVED = [
    ("call_ttjW3C3wndpxnPwKZ5J55uGd", "Should clicking a process state open its session?",
     ["Yes, open the session", "No, show its state only"]),
    ("second-observed-question", "Should the tooltip retain the session action menu?",
     ["Yes, retain the menu.", "No, remove the menu."]),
]


def canonical_question(number=0, *, turn="t1", second=1):
    item_id, title, options = OBSERVED[number]
    return record("item_completed", turn=turn, second=second, thread_id="integration-session", item={
        "type": "AgentMessage", "id": item_id, "delivery": "async", "phase": "final_answer",
        "content": [{"type": "Text", "text": title}],
        "questions": [{"title": title, "options": options}],
    })


def sdk_question(number=0, *, turn="t1", second=1, started=False):
    item_id, title, options = OBSERVED[number]
    model = ItemStartedNotification if started else ItemCompletedNotification
    return Notification("item/started" if started else "item/completed", model.model_validate({
        "threadId": "integration-session", "turnId": turn,
        "startedAtMs" if started else "completedAtMs": int(
            datetime.fromisoformat(f"2026-10-05T09:12:{second:02d}+00:00").timestamp() * 1000
        ),
        "item": {"type": "agentMessage", "id": item_id, "delivery": "async", "phase": "final_answer",
                 "text": title, "questions": [{"title": title, "options": options}]},
    }))


ITEM_IDS = [item[0] for item in OBSERVED]


@pytest.fixture(autouse=True)
def kept_writer_threads(monkeypatch):
    # ``harness.run`` starts a DB writer: its workers keep their connection and their compiled queries.
    keep_writer_threads(monkeypatch)


def source_user(text, *, client_id=None, second=31):
    value = user(text, turn="reply", second=second)
    if client_id is not None:
        value["payload"]["item"]["client_id"] = client_id
    return value


def snapshot(session_id):
    """What a snapshot load answers for the observed questions: the live set, plus the session's widget flag."""
    widget = Session.objects.filter(id=session_id).values_list("question_widget", flat=True).first()
    return {**memory_snapshot(session_id, item_ids=ITEM_IDS), "widget_enabled": widget is not False}


def delivered_client_id(harness):
    """The client id of the last input delivered to the Codex thread (``tw1-…``, design §5.3)."""
    return harness.thread.turn_with_policy.await_args.kwargs["client_user_message_id"]


def stored_send(session, request_id="send-1"):
    return committed_state(session.id)["sends"].get(request_id)


def projection(snapshot):
    return {key: snapshot[key] for key in ("batches", "resolutions", "widget_enabled")}


def recompute(session):
    """Run the CPU producer and the guarded application against canonical rows."""
    compute, results = get_compute(), queue.Queue()
    before = snapshot(session.id)
    compute.compute_session_metadata(session.id, results, run_id=0)
    assert snapshot(session.id) == before
    applied = 0
    while not results.empty():
        message = orjson.loads(results.get_nowait())
        if message.get("type") == "session_complete":
            assert compute.apply_session_complete(message).outcome == "applied"
            applied += 1
    assert applied == 1
    return snapshot(session.id)


@pytest.fixture
def harness(tmp_path, monkeypatch, settings):
    project = Project.objects.create(id="integration-project", directory=str(tmp_path))
    path = tmp_path / "rollout.jsonl"
    path.touch()
    session = Session.objects.create(id="integration-session", project=project, provider=Provider.CODEX,
                                     file_path=str(path))
    layer = SimpleNamespace(group_send=AsyncMock())
    monkeypatch.setattr("twicc.providers.codex.question_snapshots.get_channel_layer", lambda: layer)
    monkeypatch.setattr("twicc.providers.codex.agent.agent.log_stream_event", lambda *_: None)
    monkeypatch.setattr("twicc.providers.codex.agent.agent.apply_pending_context", lambda _, text: text)
    clock = SimpleNamespace(second=0)
    dates = SimpleNamespace(now=lambda _: datetime(2026, 10, 5, 9, 12, clock.second, tzinfo=UTC),
                            fromtimestamp=datetime.fromtimestamp)
    monkeypatch.setattr("twicc.providers.codex.agent.agent.datetime", dates)
    # The admission instant of a send (its tw1 client id) reads this clock.
    monkeypatch.setattr("twicc.providers.codex.client_ids.datetime", dates)
    sdk = SimpleNamespace(_client=SimpleNamespace(_sync=SimpleNamespace(_approval_handler=None),
                                                 request=AsyncMock(return_value=TurnSteerResponse(turn_id="reply"))),
                          _ensure_initialized=AsyncMock())
    turn = Turn("reply", [])
    turn.thread_id, turn._codex = session.id, sdk
    thread = SimpleNamespace(id=session.id, turn_with_policy=AsyncMock(return_value=turn))
    agent = CodexAgent(session.id, project.id, str(tmp_path), AgentSettings(permission_mode="yolo"), sdk, thread)
    agent._set_state(AgentState.USER_TURN)
    agent._notify_state_change = AsyncMock()
    agent._broadcast_stream_event = AsyncMock()
    agent._reconcile_context = AsyncMock()
    agent._handle_error = AsyncMock()
    agent._try_arm_subagent_hold = AsyncMock(return_value=False)
    agent.apply_agent_settings = AsyncMock()
    manager = CodexAgentManager()
    manager._agents[session.id] = agent
    monkeypatch.setattr(manager, "_check_ephemeral_readonly", lambda *_: None)
    settings.TWICC_PASSWORD_HASH = "integration-password-hash"
    settings.TWICC_DEV_LOCAL_BYPASS = False

    def browser():
        client = Client()
        auth = client.session
        bind_session(auth, settings.TWICC_PASSWORD_HASH)
        auth.save()
        return client

    def hydrate(client=None):
        response = (client or browser()).get(
            f"/api/projects/{project.id}/sessions/{session.id}/async-questions/?"
            + "&".join(f"item_ids={item_id}" for item_id in ITEM_IDS)
        )
        assert response.status_code == 200
        return response.json()

    def ingest(values):
        with path.open("ab") as rollout:
            for value in values:
                rollout.write(orjson.dumps(value) + b"\n")
        # As the watcher does: the timeline starts before these lines, so a user line is published.
        result = get_compute().sync_session_slice(session.id, path, limits=LiveSyncLimits(),
                                                  timeline_since=TIMELINE_SINCE)
        assert result.lines_processed == len(values)
        assert not result.has_more
        return snapshot(session.id)

    async def send(text="", payload=None, *, origin="human", request_id="send-1", images=None):
        clock.second = 30
        return await manager.send_to_session(session.id, project.id, str(tmp_path), text,
                                             AgentSettings(permission_mode="yolo"), async_questions=payload,
                                             send_origin=origin, request_id=request_id, images=images)

    def run(callback):
        async def execute():
            db_writer.start_db_writer()
            try:
                return await callback()
            finally:
                await cleanup(agent)
                await db_writer.stop_db_writer()
        return asyncio.run(execute())

    return SimpleNamespace(session=session, path=path, agent=agent, manager=manager, sdk=sdk, thread=thread,
                           turn=turn, layer=layer, clock=clock, ingest=ingest, send=send, run=run,
                           browser=browser, hydrate=hydrate)


def structured(snapshot, *, answer=True):
    return {"revision": snapshot["revision"], "batch_ids": [batch["item_id"] for batch in snapshot["batches"]],
            "answers": [{"item_id": OBSERVED[0][0], "index": 0, "kind": "option",
                         "value": OBSERVED[0][2][0]}] if answer else []}


def test_recorded_questions_hydrate_and_send_partial_answers_text_and_attachment_once(harness, monkeypatch):
    from twicc import asgi
    from twicc.asgi import WSConsumer

    records = [
        canonical_question(),
        {"timestamp": "2026-10-05T09:12:02Z", "type": "response_item",
         "payload": {"type": "function_call", "call_id": "tool-1", "name": "exec_command", "arguments": "{}"}},
        {"timestamp": "2026-10-05T09:12:03Z", "type": "response_item",
         "payload": {"type": "function_call_output", "call_id": "tool-1", "output": "done"}},
        record("item_completed", second=4, item={"type": "AgentMessage", "id": "final",
                                                "phase": "final_answer", "content": [{"type": "Text",
                                                "text": "A long final response. " * 100}]}),
    ]
    assert harness.ingest(records)["batches"][0]["status"] == "ready"
    harness.ingest([record("task_complete", second=5), canonical_question(1, turn="t2", second=6),
                    record("task_complete", turn="t2", second=7)])
    ready = harness.hydrate()
    assert [(batch["item_id"], batch["status"]) for batch in ready["batches"]] == [
        (OBSERVED[0][0], "ready"), (OBSERVED[1][0], "ready"),
    ]
    original = [read_current(item) for item in
                SessionItem.objects.filter(session=harness.session).order_by("line_num")]
    image = {"source": {"type": "base64", "media_type": "image/png", "data": "YWJj"}}
    expected = ("::: Answers to your questions\n\n**Question:** " + OBSERVED[0][1] + "\n\n**Answer:** " + OBSERVED[0][2][0]
                + "\n\n:::\n\nLimit the tooltip width to 24rem.")
    monkeypatch.setattr(asgi, "ensure_provider_running", lambda *_: None)
    monkeypatch.setattr(asgi, "get_project_directory", AsyncMock(return_value=harness.session.project.directory))
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda *_: harness.manager))
    helpers = SimpleNamespace(resolve_agent_settings=lambda value: value,
                              enforce_agent_settings_consistency=lambda value: value)
    monkeypatch.setattr(asgi, "get_provider_helpers", lambda *_: helpers)
    consumer = WSConsumer()
    consumer.send_json = AsyncMock()
    consumer.channel_layer = SimpleNamespace(group_send=AsyncMock())
    harness.clock.second = 30
    assert harness.run(lambda: consumer._handle_send_message_admitted({
        "session_id": harness.session.id, "project_id": harness.session.project_id, "request_id": "send-1",
        "text": "Limit the tooltip width to 24rem.", "async_questions": structured(ready), "images": [image],
        "send_origin": "internal", "permission_mode": "yolo",
    }, ()))
    consumer.send_json.assert_awaited_once_with({"type": "send_ack", "request_id": "send-1",
                                                "session_id": harness.session.id})
    harness.thread.turn_with_policy.assert_awaited_once()
    call = harness.thread.turn_with_policy.await_args
    delivered = parse_client_id(call.kwargs["client_user_message_id"])
    assert (delivered.origin, delivered.request_id) == ("human", "send-1")
    assert call.args[0][0].url == "data:image/png;base64,YWJj"
    assert call.args[0][1].text == expected
    assert OBSERVED[1][1] not in expected
    resolved = harness.hydrate()
    assert resolved["batches"] == []
    assert resolved["resolutions"] == {item[0]: {"status": "sent", "request_id": "send-1"} for item in OBSERVED}
    send = stored_send(harness.session)
    # The stored send keeps no text and no route (design §5.2); its answers wait for its line.
    assert send["status"] == "accepted" and send["answer_records"]
    assert not {"text", "origin", "delivery_route", "source_item_id"} & send.keys()
    harness.ingest([source_user(expected, client_id=delivered_client_id(harness))])
    assert [read_current(item) for item in
            SessionItem.objects.filter(session=harness.session).order_by("line_num")][:-1] == original
    assert projection(recompute(harness.session)) == projection(resolved)
    # Its line published its answers, its last fact: the same write removed it (design §5.9).
    assert stored_send(harness.session) is None


@pytest.mark.parametrize("continuation", [False, True])
def test_sdk_and_canonical_ingestion_show_questions_before_continuation_and_subagent_hold(harness, continuation):
    async def run():
        await harness.agent._handle_stream_event(sdk_question(started=True))
        assert (await sync_to_async(snapshot)(harness.session.id))["batches"] == []
        await harness.agent._handle_stream_event(sdk_question())
        # A live TwiCC agent records no question fact (F10): only the source line opens the batch.
        assert (await sync_to_async(snapshot)(harness.session.id))["batches"] == []
        collecting = await sync_to_async(harness.ingest)([canonical_question(), record("task_complete", second=2)])
        assert collecting["batches"][0]["status"] == "ready"
        first = Turn("t1", [])
        first.events, first.finished = [sdk_question()], asyncio.Event()
        first.finished.set()
        harness.agent._set_state(AgentState.ASSISTANT_TURN)

        async def hold():
            ready = await sync_to_async(snapshot)(harness.session.id)
            assert ready["batches"][0]["status"] == "ready"
            return True

        harness.agent._try_arm_subagent_hold = hold
        if continuation:
            harness.agent._auto_review_retry_after_turn = True
            second = Turn("t2", [])
            second.finished.set()

            async def open_successor(*args, **kwargs):
                before = await sync_to_async(snapshot)(harness.session.id)
                assert before["batches"][0]["status"] == "ready"
                await sync_to_async(harness.ingest)([record("task_complete", turn="t2", second=4)])
                assert (await sync_to_async(snapshot)(harness.session.id))["batches"][0]["status"] == "ready"
                return second

            harness.thread.turn_with_policy.side_effect = open_successor
        await harness.agent._run_turn("", None, turn_handle=first)
        assert harness.agent.state == AgentState.ASSISTANT_TURN

    harness.run(run)
    before = harness.hydrate()
    assert len(before["batches"]) == 1
    assert before["batches"][0]["line"] == 1
    assert before["batches"][0]["status"] == "ready"
    assert projection(recompute(harness.session)) == projection(before)


@pytest.mark.parametrize("text,before_completion,expected", [
    ("Continue working", True, "sent"),
    ("Yes, keep it", False, "sent"),
    ("/compact", False, "ready"),
    ("/goal clear", False, "ready"),
    ("<twicc-resume>Continue</twicc-resume>", False, "ready"),
    ("Message Type: MESSAGE\nTask name: /root\nSender: /root/worker\nPayload:\nDone", False, "ready"),
])
def test_incremental_and_cold_recompute_apply_the_same_source_submission_boundary(
    harness, text, before_completion, expected,
):
    values = [canonical_question()]
    if before_completion:
        # Source lines establish order even when provider timestamps differ.
        values += [user(text, turn="t1", second=9), record("task_complete", second=3)]
    else:
        values += [record("task_complete", second=2), user(text, second=3)]
    live = harness.ingest(values)
    batch_id = OBSERVED[0][0]
    if expected == "ready":
        assert live["batches"][0]["status"] == expected
    else:
        assert live["batches"] == []
        assert live["resolutions"][batch_id]["status"] == expected
    AsyncQuestionState.objects.filter(session=harness.session).delete()
    question_live_set.reset_live_set()
    assert projection(recompute(harness.session)) == projection(live)
    assert projection(harness.hydrate()) == projection(live)


@pytest.mark.parametrize("origin", ["agent", "internal"])
def test_native_source_association_preserves_private_nonhuman_origin_through_full_recompute(harness, origin):
    harness.ingest([canonical_question(), record("task_complete", second=2)])
    assert harness.run(lambda: harness.send("Ordinary model-visible text", origin=origin))
    assert harness.thread.turn_with_policy.await_args.args[0][0].text == "Ordinary model-visible text"
    client_id = delivered_client_id(harness)
    assert parse_client_id(client_id).origin == origin  # the line carries its sender's origin (design §5.3)
    harness.ingest([source_user("Ordinary model-visible text", client_id=client_id)])
    before = harness.hydrate()
    assert before["batches"][0]["status"] == "ready"
    assert before["resolutions"] == {}
    assert projection(recompute(harness.session)) == projection(before)
    assert committed_state(harness.session.id)["sends"] == {}  # a plain send is never stored


def test_late_canonical_question_after_accepted_reply_does_not_reappear_on_recompute(harness):
    # Historical import can expose completion before its earlier question metadata.
    SessionItem.objects.create(session=harness.session, line_num=2,
                               content=orjson.dumps(record("task_complete", second=2)).decode())
    assert recompute(harness.session)["batches"] == []
    assert harness.run(lambda: harness.send("A natural answer"))
    assert committed_state(harness.session.id) is None  # a plain send without question stores nothing
    client_id = delivered_client_id(harness)
    SessionItem.objects.create(session=harness.session, line_num=3,
                               content=orjson.dumps(source_user("A natural answer", client_id=client_id)).decode())
    SessionItem.objects.create(session=harness.session, line_num=1, content=orjson.dumps(canonical_question()).decode())
    late = recompute(harness.session)
    assert late["batches"] == []
    assert late["resolutions"] == {OBSERVED[0][0]: {"status": "sent", "request_id": "send-1"}}
    assert projection(recompute(harness.session)) == projection(late)
    assert harness.thread.turn_with_policy.await_count == 1


@pytest.mark.parametrize("resolution", ["sent", "dismissed"])
def test_second_browser_resolution_remains_correlated_after_recompute_and_rejects_stale_send(harness, resolution):
    harness.ingest([canonical_question(), record("task_complete", second=2)])
    first_browser, second_browser = harness.browser(), harness.browser()
    presented = harness.hydrate(first_browser)
    if resolution == "sent":
        assert harness.run(lambda: harness.send("Natural reply from another browser", request_id="external"))
    else:
        harness.run(lambda: harness.manager.dismiss_async_question(harness.session.id, OBSERVED[0][0],
                                                                  request_id="external"))
        harness.thread.turn_with_policy.assert_not_awaited()
    expected = {OBSERVED[0][0]: {"status": resolution, "request_id": "external"}}
    assert harness.hydrate(second_browser)["resolutions"] == expected
    assert harness.hydrate(first_browser)["resolutions"] == expected
    assert recompute(harness.session)["resolutions"] == expected
    delivered = harness.thread.turn_with_policy.await_count
    with pytest.raises(SendDeliveryError) as failure:
        harness.run(lambda: harness.send("Keep this draft", structured(presented), request_id="stale"))
    assert failure.value.code == "async_questions_stale"
    assert harness.thread.turn_with_policy.await_count == delivered
    frames = [call.args[1]["data"] for call in harness.layer.group_send.await_args_list]
    assert any(frame["snapshot"]["resolutions"] == expected for frame in frames)


def test_uncertain_combined_send_recovers_native_acceptance_without_reformatting_or_redelivery(harness):
    ready = harness.ingest([canonical_question(), record("task_complete", second=2)])
    harness.thread.turn_with_policy.side_effect = TimeoutError("Provider reply lost")
    response = structured(ready)
    with pytest.raises(SendDeliveryError) as failure:
        harness.run(lambda: harness.send("Keep draft text", response))
    assert failure.value.code == "send_uncertain"
    before = harness.hydrate()
    assert before["batches"][0]["status"] == "ready"
    stored = stored_send(harness.session)
    # An unknown delivery is memory only (design §5.5): the row keeps `prepared`.
    assert stored["status"] == "prepared"
    assert question_live_set.has_uncertain_mark(harness.session.id, stored["request_id"])
    final_text = harness.thread.turn_with_policy.await_args.args[0][0].text
    assert final_text.count("Answers to your questions") == 1
    harness.ingest([source_user(final_text, client_id=delivered_client_id(harness))])
    with logged_queries() as queries:
        assert harness.run(lambda: harness.send("Keep draft text", response))
    assert queries.count("core_asyncquestionstate") == 0  # the duplicate frame reads no question row
    assert harness.thread.turn_with_policy.await_count == 1
    accepted = harness.hydrate()
    assert accepted["resolutions"] == {OBSERVED[0][0]: {"status": "sent", "request_id": "send-1"}}
    assert projection(recompute(harness.session)) == projection(accepted)
    # Its line linked and published it: the send is removed (design §5.9), and the duplicate frame above
    # was answered from the tombstone it resolved, with no read (§5.5).
    assert "text" not in stored and stored_send(harness.session) is None
    assert question_live_set.request_proved_accepted(harness.session.id, "send-1")


def test_question_generated_during_older_send_remains_ready_after_acceptance_and_recompute(harness):
    ready = harness.ingest([canonical_question(), record("task_complete", second=2)])

    async def delayed_delivery(*args, **kwargs):
        assert stored_send(harness.session)["status"] == "prepared"
        await db_writer.run_under_db_write_lock(lambda: sync_to_async(harness.ingest)([
            canonical_question(1, turn="reply", second=40), record("task_complete", turn="reply", second=41),
        ]))
        return harness.turn

    harness.thread.turn_with_policy.side_effect = delayed_delivery
    assert harness.run(lambda: harness.send("Answer the first question", structured(ready)))
    collecting = harness.hydrate()
    assert collecting["batches"][0]["status"] == "ready"
    assert [batch["item_id"] for batch in collecting["batches"]] == [OBSERVED[1][0]]
    assert collecting["resolutions"] == {OBSERVED[0][0]: {"status": "sent", "request_id": "send-1"}}
    after = harness.hydrate()
    assert after["batches"][0]["status"] == "ready"
    assert projection(recompute(harness.session)) == projection(after)


def test_definite_sdk_rejection_preserves_ready_batches_and_submission_boundary(harness):
    ready = harness.ingest([canonical_question(), record("task_complete", second=2)])
    harness.thread.turn_with_policy.side_effect = JsonRpcError(-32602, "Invalid input")
    with pytest.raises(JsonRpcError):
        harness.run(lambda: harness.send("Keep draft text", structured(ready)))
    after = harness.hydrate()
    assert after["resolutions"] == {}
    assert after["batches"][0]["status"] == "ready"
    assert projection(recompute(harness.session)) == projection(after)
    assert stored_send(harness.session) is None  # its input never left (design §5.9)
    assert harness.thread.turn_with_policy.await_args.args[0][0].text.endswith("\n\n:::\n\nKeep draft text")


@pytest.mark.parametrize("mode", ["answers", "text", "attachment"])
def test_optional_answers_use_the_normal_send_path_and_retire_ready_batches(harness, mode):
    ready = harness.ingest([canonical_question(), record("task_complete", second=2)])
    image = {"source": {"type": "base64", "media_type": "image/png", "data": "YWJj"}}
    assert harness.run(lambda: harness.send(
        "A natural answer" if mode == "text" else "", structured(ready, answer=mode == "answers"),
        images=[image] if mode == "attachment" else None,
    ))
    harness.thread.turn_with_policy.assert_awaited_once()
    inputs = harness.thread.turn_with_policy.await_args.args[0]
    if mode == "text":
        assert inputs[0].text == "A natural answer"
    elif mode == "answers":
        assert inputs[0].text == f"::: Answers to your questions\n\n**Question:** {OBSERVED[0][1]}\n\n**Answer:** {OBSERVED[0][2][0]}\n\n:::"
    else:
        assert len(inputs) == 1
        assert inputs[0].url == "data:image/png;base64,YWJj"
    resolved = harness.hydrate()
    assert resolved["batches"] == []
    assert resolved["resolutions"] == {OBSERVED[0][0]: {"status": "sent", "request_id": "send-1"}}
    assert projection(recompute(harness.session)) == projection(resolved)


def test_disabled_widget_hydration_keeps_canonical_transcript_and_recompute_state(harness):
    harness.session.question_widget = False
    harness.session.save(update_fields=["question_widget"])
    ready = harness.ingest([canonical_question(), record("task_complete", second=2)])
    assert ready["widget_enabled"] is False
    assert ready["batches"][0]["status"] == "ready"
    assert harness.hydrate() == ready
    assert projection(recompute(harness.session)) == projection(ready)
    source = orjson.loads(read_current(SessionItem.objects.get(session=harness.session, line_num=1)))
    assert source == canonical_question()


@pytest.mark.parametrize("delivery", [
    "rejected", "accepted", "uncertain", "not_admitted",
])
def test_browser_request_reconciliation_never_redelivers(harness, monkeypatch, delivery):
    """A reconcile answers from memory only: no ``thread_read``, no redelivery (design §5.10, D6, D21)."""
    monkeypatch.setattr("twicc.views.get_agent_manager_registry", lambda: SimpleNamespace(get=lambda _: harness.manager))
    ready = harness.ingest([canonical_question(), record("task_complete", second=2)])
    payload = structured(ready)
    harness.sdk._client.thread_read = AsyncMock(side_effect=AssertionError("a reconcile never reads the thread"))
    if delivery == "rejected":
        harness.thread.turn_with_policy.side_effect = JsonRpcError(-32602, "Invalid input")
        with pytest.raises(JsonRpcError):
            harness.run(lambda: harness.send("Keep text", payload))
    elif delivery in {"accepted", "uncertain"}:
        harness.thread.turn_with_policy.side_effect = TimeoutError("Lost reply")
        with pytest.raises(SendDeliveryError):
            harness.run(lambda: harness.send("Keep text", payload))
        if delivery == "accepted":
            # Only the source line settles an uncertain send: it links it.
            harness.ingest([source_user("Keep text", client_id=delivered_client_id(harness))])
    count = harness.thread.turn_with_policy.await_count
    client = harness.browser()

    async def reconcile():
        return await sync_to_async(client.post)(
            f"/api/projects/{harness.session.project_id}/sessions/{harness.session.id}/async-questions/reconcile/",
            data=orjson.dumps({"request_ids": ["send-1"]}), content_type="application/json",
        )

    response = harness.run(reconcile)
    assert response.status_code == 200
    # A rejected structured send is removed at its outcome: a late reconcile answers `not_admitted` (D6).
    assert response.json()["requests"] == {"send-1": "not_admitted" if delivery == "rejected" else delivery}
    assert harness.thread.turn_with_policy.await_count == count
    harness.sdk._client.thread_read.assert_not_awaited()
    if delivery == "accepted":
        assert response.json()["snapshot"]["resolutions"][OBSERVED[0][0]]["request_id"] == "send-1"
    else:
        assert harness.hydrate()["batches"][0]["status"] == "ready"
    if delivery == "not_admitted":
        recompute(harness.session)
        # A delayed original socket frame cannot race a fresh explicit Retry.
        with pytest.raises(SendDeliveryError) as failure:
            harness.run(lambda: harness.send("Keep text", payload))
        assert failure.value.code == "async_questions_not_admitted"
        assert harness.thread.turn_with_policy.await_count == 0
        assert harness.run(lambda: harness.send("Keep text", payload, request_id="fresh-retry"))
        assert harness.thread.turn_with_policy.await_count == 1


def test_sdk_async_completion_keeps_question_identity_and_native_stream_end(harness):
    harness.run(lambda: harness.agent._handle_stream_event(sdk_question()))
    # A live TwiCC agent records no question fact (F10): the source line opens the batch.
    assert harness.hydrate()["batches"] == []
    events = [call.args[0] for call in harness.agent._broadcast_stream_event.call_args_list]
    assert [event["type"] for event in events] == ["stream_block_stop", "stream_block_end"]
    assert events[-1]["message_id"] == events[-1]["uuid"] == OBSERVED[0][0]
    harness.ingest([canonical_question()])
    snapshot = harness.hydrate()
    assert [(batch["item_id"], batch["status"]) for batch in snapshot["batches"]] == [(OBSERVED[0][0], "ready")]
    assert snapshot["batches"][0]["line"] == 1
    content = orjson.loads(read_current(SessionItem.objects.get(session=harness.session, line_num=1)))
    assert content["payload"]["item"]["id"] == events[-1]["uuid"]
    assert content["payload"]["item"]["delivery"] == "async"
