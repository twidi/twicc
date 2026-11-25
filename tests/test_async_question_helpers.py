"""The shared async question test helpers do what the later tests rely on."""

import asyncio
import sys
import types

import pytest
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext

from tests.async_question_helpers import (
    AT,
    AT2,
    FIXED_AT,
    Q_AT,
    cid,
    question,
    raises_code,
    ready,
    record_calls,
    send,
    spy,
    state_with,
    table_count,
    tombstone,
    user,
    writer_scope,
)
from twicc.agent.exceptions import SendDeliveryError
from twicc.core.models import AsyncQuestionState, Project
from twicc.providers import db_writer
from twicc.providers.codex import question_snapshots
from twicc.providers.codex.client_ids import ParsedClientId, parse_client_id


def _count_projects_in_this_thread() -> int:
    try:
        return Project.objects.count()
    finally:
        connections.close_all()


@pytest.mark.django_db(transaction=True)
def test_query_log_sees_a_query_of_another_thread(query_log):
    assert asyncio.run(asyncio.to_thread(_count_projects_in_this_thread)) == 0
    assert query_log.count("core_project") == 1
    assert query_log.count("SELECT COUNT(*) AS __count FROM core_project") == 1
    query_log.clear()
    assert query_log.sql == [] and query_log.count("core_project") == 0


@pytest.mark.django_db
def test_query_log_counts_whole_words_only(query_log):
    Project.objects.count()
    assert query_log.count("core_project") == 1
    assert query_log.count("core_proj") == 0


@pytest.mark.django_db
def test_query_log_counts_question_table_queries(query_log):
    assert not AsyncQuestionState.objects.filter(session_id="s1").exists()
    assert query_log.count("core_asyncquestionstate") == 1


def test_query_log_rejects_a_quoted_fragment(query_log):
    with pytest.raises(ValueError):
        query_log.count('"core_asyncquestionstate"')


def test_broadcasts_patches_a_module_level_import(request, monkeypatch):
    caller = types.ModuleType("twicc.question_caller_for_test")
    caller.publish_question_snapshot_on_commit = question_snapshots.publish_question_snapshot_on_commit
    monkeypatch.setitem(sys.modules, caller.__name__, caller)
    broadcasts = request.getfixturevalue("broadcasts")
    caller.publish_question_snapshot_on_commit("s1", {"revision": 4})
    assert broadcasts == [{"session_id": "s1", "snapshot": {"revision": 4}}]


@pytest.mark.django_db
def test_table_count_filters_verb_and_table():
    with CaptureQueriesContext(connection) as ctx:
        Project.objects.count()
    assert table_count(ctx, "SELECT", "core_project") == 1
    assert table_count(ctx, "ANY", "core_project") == 1
    assert table_count(ctx, "UPDATE", "core_project") == 0
    assert table_count(ctx, "ANY", "core_asyncquestionstate") == 0


def test_nested_writer_scope_starts_once_and_keeps_the_outer_writer(monkeypatch):
    order = record_calls(monkeypatch, [(db_writer, "start_db_writer"), (db_writer, "stop_db_writer")])

    async def scenario():
        async with writer_scope():
            assert db_writer.is_db_writer_started()
            async with writer_scope():
                assert db_writer.is_db_writer_started()
            assert db_writer.is_db_writer_started()
        assert not db_writer.is_db_writer_started()

    asyncio.run(scenario())
    assert order == ["start_db_writer", "stop_db_writer"]


def test_raises_code_checks_the_code():
    with raises_code("agent_dead") as error:
        raise SendDeliveryError("free text", code="agent_dead")
    assert str(error.value) == "free text"
    with pytest.raises(AssertionError), raises_code("agent_dead"):
        raise SendDeliveryError("free text", code="send_failed")


def test_spy_records_keywords_and_calls_through(monkeypatch):
    async def fetch(value, *, scale):
        return value * scale

    module = types.SimpleNamespace(add=lambda a, *, b: a + b, fetch=fetch)
    added = spy(monkeypatch, module, "add")
    fetched = spy(monkeypatch, module, "fetch")
    assert module.add(1, b=2) == 3
    assert asyncio.run(module.fetch(2, scale=5)) == 10
    assert added == [{"b": 2}] and fetched == [{"scale": 5}]


def test_broadcasts_records_each_publication(broadcasts):
    question_snapshots.publish_question_snapshot_on_commit("s1", {"revision": 3})
    assert broadcasts == [{"session_id": "s1", "snapshot": {"revision": 3}}]


def test_state_with_files_sends_and_batches_apart():
    sent = send("r1", status="prepared", batch_ids=["q1"], published=True)
    state = state_with(ready("q2", line=5), tombstone("q1", "sent", "r1"), sent)
    assert state["schema"] == 2 and state["revision"] == 1 and state["legacy_origins"] == {}
    assert set(state["batches"]) == {"q1", "q2"} and state["sends"] == {"r1": sent}
    assert sent["boundary"] == {
        "at": FIXED_AT.isoformat(), "line": None, "batch_ids": ["q1"], "excluded_batch_ids": [],
    }
    assert sent["published"] is True
    assert sent["client_message_id"] == cid("r1")
    assert send("r1", status="prepared", client_message_id="other")["client_message_id"] == "other"
    assert "published" not in send("r2", status="accepted")
    assert "also_sent" not in tombstone("q1", "sent", "r1")
    assert tombstone("q1", "sent", "r1", also_sent=["r2"])["also_sent"] == ["r2"]


def test_cid_is_the_human_client_id_admitted_at_fixed_at():
    assert parse_client_id(cid("r-1")) == ParsedClientId("human", FIXED_AT, "r-1")


def test_fact_builders_use_iso_strings_and_the_question_order():
    assert Q_AT < FIXED_AT < AT < AT2
    fact = question("q1", line=10)
    assert (fact.kind, fact.at, fact.item_id, fact.line) == ("question", Q_AT.isoformat(), "q1", 10)
    reply = user("u1", line=12, origin="agent", client_id="cid-a")
    assert reply.kind == "user_submission" and reply.at == AT.isoformat()
    assert reply.data == {"origin": "agent", "source_item_id": "u1", "client_message_id": "cid-a"}
    assert ready("q1", line=10)["questions"] == fact.data["questions"]
