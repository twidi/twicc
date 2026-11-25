"""Optional questions preserve MCP conclusions and history replacement contracts."""

from tests.tree_aggregate_helpers import begin_history_replacement

from datetime import UTC, datetime

import orjson
import pytest

from tests import test_mcp_events_turns
from tests.mcp_events_helpers import append_assistant
from tests.test_async_question_integration import canonical_question, recompute, source_user
from tests.test_mcp_events_turns import agent, opened, pending, stopped_ticks
from twicc.agent.states import AgentState
from twicc.core.enums import ItemKind, Provider
from twicc.core.models import AsyncQuestionState, Session, SessionItem
from twicc.core.services import async_questions as service
from twicc.core.services.question_live_set import committed_state, memory_snapshot
from twicc.mcp import events
from twicc.mcp.events.runtime import RebaseWrite
from twicc.providers.codex.async_questions import extract_async_question_facts
from twicc.providers.codex.client_ids import build_client_id
from twicc.providers.codex.rollout_migration import (
    ReplaceCodexHistoryJob,
    _finish_replace_codex_history,
    _insert_replace_codex_history_chunk,
)

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.parametrize("env", ["codex"], indirect=True),
]
env = test_mcp_events_turns.env


def append_question(env):
    value = canonical_question()
    value["timestamp"] = env.clock.utcnow().isoformat()
    value["payload"]["thread_id"] = env.session.id
    SessionItem.objects.create(session=env.session, line_num=1, kind=ItemKind.ASSISTANT_MESSAGE,
                               timestamp=env.clock.utcnow(), content=orjson.dumps(value).decode())
    Session.objects.filter(pk=env.session.pk).update(last_line=1)
    # As the live slice of that line does: the question opens a ready batch.
    service.apply_source_facts(env.session.id, extract_async_question_facts(value, line=1),
                               group_lines=(1, 1), last_line=1)
    return value


def test_async_question_then_tools_then_final_emits_one_reply(env):
    opened(env)
    agent(env)
    append_question(env)
    env.tick()
    assert env.emissions == []
    assert env.monitor.wait.last_message.is_final is False
    assert memory_snapshot(env.session.id)["batches"][0]["status"] == "ready"
    SessionItem.objects.create(session=env.session, line_num=2, kind=ItemKind.TOOL_USE,
                               content='{"type":"response_item","payload":{"type":"function_call",'
                                       '"call_id":"tool-1","name":"exec_command","arguments":"{}"}}')
    Session.objects.filter(pk=env.session.pk).update(last_line=2)
    env.tick()
    assert env.emissions == []
    append_assistant(env.session, 3, "Actual final answer", timestamp=datetime.fromtimestamp(1001, UTC))
    env.tick()
    assert [body["data"]["reply"]["outcome"] for body in env.payloads()] == ["replied"]
    assert env.payloads()[0]["data"]["reply"]["is_final"] is True
    agent(env, state=AgentState.USER_TURN)
    stopped_ticks(env)
    assert len(env.emissions) == 1


def test_async_only_turn_keeps_questions_ready_then_emits_ended(env):
    opened(env)
    agent(env)
    append_question(env)
    env.tick()
    assert env.emissions == []
    # Schema 2 has no owner or control-return fact: the batch is ready from its source line on.
    assert memory_snapshot(env.session.id)["batches"][0]["status"] == "ready"
    agent(env, state=AgentState.USER_TURN)
    stopped_ticks(env)
    reply = env.payloads()[0]["data"]["reply"]
    assert reply["outcome"] == "ended"
    assert reply["is_final"] is False
    assert len(env.emissions) == 1


def test_async_question_keeps_blocking_request_schema(env):
    opened(env)
    append_question(env)
    agent(env, state=AgentState.USER_TURN, pending_requests=(pending("approval"),))
    env.tick()
    reply = env.payloads()[0]["data"]["reply"]
    assert reply["outcome"] == "awaiting_user_input"
    assert env.payloads()[0]["data"]["request_type"] == "tool_approval"
    assert memory_snapshot(env.session.id)["batches"][0]["status"] == "ready"


# The only test that recomputes lines dated 2026-10-05 (the others date theirs with ``env.clock``, in 1970): freeze
# the clock one day later so the content storage sees a hot session.
@pytest.mark.usefixtures("frozen_now")
@pytest.mark.frozen_now_at(datetime(2026, 10, 6, 9, 12, tzinfo=UTC))
def test_history_replacement_preserves_question_decisions_until_mcp_adopts_new_epoch(env, monkeypatch):
    from tests.async_question_rollout import record

    records = [canonical_question(), record("task_complete", second=2),
               canonical_question(1, turn="t2", second=3), record("task_complete", turn="t2", second=4)]
    for line, value in enumerate(records, 1):
        SessionItem.objects.create(session=env.session, line_num=line, content=orjson.dumps(value).decode())
    Session.objects.filter(pk=env.session.pk).update(last_line=len(records))
    recompute(env.session)
    dismissed_id = records[0]["payload"]["item"]["id"]
    sent_id = records[2]["payload"]["item"]["id"]
    service.dismiss_question_batch(env.session.id, dismissed_id, request_id="dismiss-1")
    admitted = datetime(2026, 10, 5, 9, 12, 10, tzinfo=UTC)
    client_id = build_client_id("human", admitted, "native-send-1")
    response = {"revision": memory_snapshot(env.session.id)["revision"], "batch_ids": [sent_id], "answers": []}
    prepared = service.prepare_question_send(env.session.id, "Natural answer", response, request_id="native-send-1",
                                            client_id=client_id, at=admitted.isoformat())
    service.record_send_outcome(env.session.id, {**prepared.submission, "recorded": True}, "accepted")
    source = source_user(prepared.text, client_id=client_id, second=10)
    records.append(source)
    service.apply_source_facts(env.session.id, extract_async_question_facts(source, line=5),
                               group_lines=(5, 5), last_line=5)
    before = committed_state(env.session.id)
    assert before["sends"]["native-send-1"]["status"] == "accepted"
    assert AsyncQuestionState.objects.get(session=env.session).state == before
    monkeypatch.setattr(events, "_runtime", env.runtime)
    replacement = [(line, orjson.dumps(value).decode()) for line, value in enumerate(records, 11)]
    job = ReplaceCodexHistoryJob(Provider.CODEX, env.session.id, replacement, 2000, 15, 42.0, None)
    begin_history_replacement(job)
    env.runtime._drain_commands()
    env.runtime._tick()
    assert env.monitor.pending_rebase and env.emissions == env.writes == []
    _insert_replace_codex_history_chunk(env.session.id, replacement)
    _finish_replace_codex_history(job)
    env.runtime._tick()
    assert env.monitor.pending_rebase and env.emissions == env.writes == []
    snapshot = recompute(env.session)
    assert snapshot["resolutions"] == {
        dismissed_id: {"status": "dismissed", "request_id": "dismiss-1"},
        sent_id: {"status": "sent", "request_id": "native-send-1"},
    }
    # The renumbered lines replay two tombstones and an accepted send: nothing is written.
    assert AsyncQuestionState.objects.get(session=env.session).state == before
    assert committed_state(env.session.id) == before
    env.runtime._tick()
    assert env.emissions == []
    assert isinstance(env.writes[-1], RebaseWrite)
    assert (env.monitor.numbering, env.monitor.cursor_line, env.monitor.initial_last_line) == (1, 15, 15)
    assert not env.monitor.pending_rebase
