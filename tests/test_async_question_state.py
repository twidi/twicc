"""Codex async-question services on the small schema-2 row (design §5.5-§5.9, tests of §7)."""

import asyncio
from copy import deepcopy

import pytest
from asgiref.sync import sync_to_async
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.async_question_helpers import (
    AT,
    AT2,
    FIXED_AT,
    Q_AT,
    SEC,
    answer,
    cid,
    dismiss,
    open_question,
    plain_submission,
    prepare_structured,
    put_state,
    question,
    set_widget,
    spy,
    store_rows,
    structured_submission,
    table_count,
    user,
    user_row,
    writer_scope,
)
from tests.row_copies import own_copies
from tests.row_snapshots import built_once
from twicc.core.content_storage import readers
from twicc.core.enums import Provider
from twicc.core.models import AsyncQuestionState, Project, Session, SessionItem, SessionType
from twicc.core.services import async_questions as service
from twicc.core.services import question_live_set
from twicc.core.services.async_questions import (
    apply_source_facts,
    dismiss_question_batch,
    prepare_question_send,
    question_slice,
    reconcile_from_memory,
    record_publication,
    record_send_outcome,
    refresh_question_widget_snapshot,
    send_outcome_needs_write,
    submission_answers,
)
from twicc.core.services.question_live_set import committed_state, has_uncertain_mark, is_fenced, memory_snapshot
from twicc.providers.codex.async_questions import QuestionFact
from twicc.providers.codex.client_ids import build_client_id

pytestmark = pytest.mark.django_db(transaction=True)

SID = "questions-session"


def _session_rows():
    project = Project.objects.create(id="questions-project", directory="/test/questions")
    return Session.objects.create(id=SID, project=project, provider=Provider.CODEX, file_path="questions.jsonl")


@pytest.fixture(autouse=True)
def session():
    # The same two rows for every test: created once per run (see ``tests/row_snapshots.py``).
    return own_copies(built_once("async_question_state.session", _session_rows))


def row_state() -> dict:
    return AsyncQuestionState.objects.get(session_id=SID).state


def ready_ids() -> list[str]:
    return [batch["item_id"] for batch in memory_snapshot(SID)["batches"]]


def batch(item_id: str) -> dict:
    return committed_state(SID)["batches"][item_id]


def sent(request_id: str | None) -> dict:
    return {"status": "sent", "request_id": request_id}


def outcome(request_id: str, status: str) -> None:
    record_send_outcome(SID, structured_submission(request_id), status)


# -- Design tests named by the plan ---------------------------------------------------------------


def test_session_without_question_makes_no_query(django_assert_num_queries):  # 1
    with django_assert_num_queries(0):
        apply_source_facts(SID, [user("u1", line=5, origin="human")], group_lines=(5, 5), last_line=5)
        assert submission_answers(SID, "tw1-h-abc-r1") is None
        record_publication(SID, "tw1-h-abc-r1")


def test_agent_lines_make_no_query_with_open_question(django_assert_num_queries):  # 2
    open_question(SID, "q1", line=10)
    with django_assert_num_queries(0):
        apply_source_facts(SID, [user("u1", line=12, origin="agent")], group_lines=(12, 12), last_line=12)
        apply_source_facts(SID, [user("u2", line=13, origin="internal")], group_lines=(13, 13), last_line=13)


def test_human_line_reads_once_and_writes_once():  # 2
    open_question(SID, "q1", line=10)
    with CaptureQueriesContext(connection) as ctx:
        apply_source_facts(SID, [user("u1", line=12, origin="human")], group_lines=(12, 12), last_line=12)
    assert table_count(ctx, "SELECT", "core_asyncquestionstate") == 1
    assert table_count(ctx, "UPDATE", "core_asyncquestionstate") == 1


def test_human_line_before_every_ready_batch_makes_no_query(django_assert_num_queries):  # 19
    open_question(SID, "q1", line=10)
    with django_assert_num_queries(0):
        apply_source_facts(SID, [user("u1", line=8, origin="human")], group_lines=(8, 8), last_line=10)


def test_question_replayed_after_its_reply_resolves_from_source_rows():  # 9; protocol :675
    store_rows(SID, [user_row(5, "answer")])
    apply_source_facts(SID, [question("q1", line=1)], group_lines=(1, 1), last_line=5)
    assert committed_state(SID)["batches"]["q1"]["status"] == "sent"


def test_group_lines_are_not_read_again_by_the_scan(monkeypatch):  # 9, second half
    store_rows(SID, [user_row(3, "in group"), user_row(5, "after group")])
    ranges = spy(monkeypatch, service, "_source_rows")
    apply_source_facts(
        SID, [question("q1", line=1), user("u3", line=3, origin="human")], group_lines=(1, 3), last_line=5
    )
    assert [{k: v for k, v in call.items() if k != "stop"} for call in ranges] == [{"gt": 3, "lte": 5}]
    assert committed_state(SID)["batches"]["q1"] == {"item_id": "q1", "status": "sent", "request_id": None}


def test_scan_reads_the_range_between_the_question_and_the_group(monkeypatch):  # 9
    store_rows(SID, [user_row(4, "between", client_id=build_client_id("human", AT, "r4"))])
    ranges = spy(monkeypatch, service, "_source_rows")
    apply_source_facts(SID, [question("q1", line=2)], group_lines=(6, 6), last_line=6)
    assert [{k: v for k, v in call.items() if k != "stop"} for call in ranges] == [{"gt": 2, "lt": 6}]
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": "r4"}


def test_a_stop_in_the_first_range_skips_the_second(monkeypatch):  # 9
    store_rows(SID, [user_row(4, "reply"), user_row(5, "later"), user_row(8, "much later")])
    ranges = spy(monkeypatch, service, "_source_rows")
    apply_source_facts(SID, [question("q1", line=2)], group_lines=(6, 6), last_line=9)
    assert [{k: v for k, v in call.items() if k != "stop"} for call in ranges] == [{"gt": 2, "lt": 6}]
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": None}


def test_question_next_to_its_group_reads_no_range(monkeypatch):  # 9: both ranges empty
    ranges = spy(monkeypatch, service, "_source_rows")
    apply_source_facts(SID, [question("q1", line=5)], group_lines=(6, 6), last_line=6)
    assert ranges == [] and ready_ids() == ["q1"]


@pytest.fixture
def decoded(monkeypatch) -> list[int]:
    """The ids of the content rows the reads decode."""
    calls: list[int] = []
    original = readers.decode_content

    def decode(row, *args, **kwargs):
        calls.append(row.pk)
        return original(row, *args, **kwargs)

    monkeypatch.setattr(readers, "decode_content", decode)
    return calls


def test_scan_stops_before_loading_the_row_after_the_resolution(decoded, monkeypatch):  # 9
    store_rows(SID, [user_row(line, f"reply {line}") for line in range(3, 40)])
    stops = []
    original = service._source_rows

    def recording(session_id, **bounds):
        stop = bounds["stop"]

        def tracked(line_num, timestamp):
            stops.append(timestamp)
            return stop(line_num, timestamp)

        return original(session_id, **{**bounds, "stop": tracked})

    monkeypatch.setattr(service, "_source_rows", recording)
    with CaptureQueriesContext(connection) as ctx:
        apply_source_facts(SID, [question("q1", line=1)], group_lines=(1, 1), last_line=40)
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": None}
    assert len(decoded) == 1  # line 3 resolves; line 4 stops the scan before its content is read
    content_reads = [query["sql"] for query in ctx.captured_queries if 'FROM "core_sessionitemcontent"' in query["sql"]]
    assert len(content_reads) == 1  # the metadata read only joins it for the sizes
    assert stops and all(timestamp is not None and timestamp.tzinfo is not None for timestamp in stops)


def test_scan_pages_double_until_the_stop(decoded):  # 9: the waste stays below what the scan needed
    agent = [user_row(line, "self note", client_id=build_client_id("agent", AT, f"a{line}")) for line in range(3, 30)]
    store_rows(SID, [*agent, *(user_row(line, f"reply {line}") for line in range(30, 60))])
    apply_source_facts(SID, [question("q1", line=1)], group_lines=(1, 1), last_line=60)
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": None}
    needed = 30 - 3 + 1  # lines 3 to 30
    assert needed <= len(decoded) < 2 * needed  # pages of 1, 2, 4, 8, then 16 rows: lines 3 to 33


def test_scan_yields_no_loaded_row_after_the_stop():  # 9: a page row past the resolution is never applied
    open_question(SID, "q0", line=1)
    prepare_structured(SID, "r1", batch_ids=["q0"])

    def agent(line):
        return user_row(line, "self note", client_id=build_client_id("agent", AT, f"a{line}"))

    # Pages of 1, 2, then 4 rows: lines 6 to 9 load together; line 6 resolves q1, so line 8 is past the stop.
    store_rows(SID, [agent(3), agent(4), agent(5), user_row(6, "reply"), agent(7),
                     user_row(8, "late", client_id=cid("r1")), agent(9)])
    apply_source_facts(SID, [question("q1", line=2)], group_lines=(2, 2), last_line=9)
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": None}
    assert ready_ids() == ["q0"] and committed_state(SID)["sends"]["r1"]["status"] == "prepared"


def test_stop_with_a_partial_page_also_skips_the_second_range(monkeypatch):  # 9: unlined resolution
    open_question(SID, "q0", line=1)
    prepare_structured(SID, "r1", batch_ids=["q0"])
    store_rows(SID, [
        user_row(3, "reply", client_id=build_client_id("human", AT, "r3")),  # resolves q1 at AT, without line
        # Written earlier than the admission of r3, stored without timestamp: it never stops the scan, and it
        # waits in the page when line 5 stops it; it still applies, and wins.
        user_row(4, "earlier reply", timestamp=AT - SEC),
        user_row(5, "later", timestamp=AT + 3600 * SEC),  # stops the scan, while line 4 waits in the page
        user_row(25, "late", client_id=cid("r1")),  # second range, no timestamp: must not be read
    ])
    SessionItem.objects.filter(session_id=SID, line_num__in=[4, 25]).update(timestamp=None)
    ranges = spy(monkeypatch, service, "_source_rows")
    apply_source_facts(SID, [question("q1", line=2)], group_lines=(20, 20), last_line=30)
    assert [{k: v for k, v in call.items() if k != "stop"} for call in ranges] == [{"gt": 2, "lt": 20}]
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": None}
    assert ready_ids() == ["q0"] and committed_state(SID)["sends"]["r1"]["status"] == "prepared"


def test_stop_in_the_last_partial_page_also_skips_the_second_range(monkeypatch):  # 9
    open_question(SID, "q0", line=1)
    prepare_structured(SID, "r1", batch_ids=["q0"])

    def agent(line):
        return user_row(line, "self note", client_id=build_client_id("agent", AT, f"a{line}"))

    # Pages of 1, 2, then lines 6-7 (a partial page of 4): line 6 resolves q1, line 7 stops on its re-check.
    store_rows(SID, [agent(3), agent(4), agent(5), user_row(6, "reply"), agent(7), user_row(25, "late", client_id=cid("r1"))])
    ranges = spy(monkeypatch, service, "_source_rows")
    apply_source_facts(SID, [question("q1", line=2)], group_lines=(20, 20), last_line=30)
    assert [{k: v for k, v in call.items() if k != "stop"} for call in ranges] == [{"gt": 2, "lt": 20}]
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": None}
    assert committed_state(SID)["sends"]["r1"]["status"] == "prepared"


def test_source_rows_report_their_stop():
    store_rows(SID, [user_row(3, "a"), user_row(4, "b", timestamp=AT + SEC)])

    def run(stop):
        rows = service._source_rows(SID, gt=2, lte=9, stop=stop)
        facts = []
        while True:
            try:
                facts.append(next(rows).line)
            except StopIteration as end:
                return facts, end.value

    assert run(lambda line, timestamp: timestamp > AT) == ([3], True)
    assert run(lambda line, timestamp: False) == ([3, 4], False)
    assert run(lambda line, timestamp: line > 3) == ([3], True)


def test_scan_reads_legacy_content_rows():  # rows written before the content storage
    store_rows(SID, [user_row(5, "answer", client_id=build_client_id("human", AT, "r5"))], legacy=True)
    apply_source_facts(SID, [question("q1", line=1)], group_lines=(1, 1), last_line=5)
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": "r5"}


def test_new_row_revision_starts_above_old_pages(monkeypatch):  # 51, Review Focus 1
    monkeypatch.setattr(service.time, "time", lambda: 1_790_000_000.4)
    open_question(SID, "q1", line=10)
    assert committed_state(SID)["revision"] == 1_790_000_001  # created at Unix seconds, then opened


def test_plain_human_outcome_resolves_ready_batch():  # 7
    open_question(SID, "q1", line=10, at=AT)
    submission = plain_submission("r1", origin="human", admitted=AT + SEC)
    assert send_outcome_needs_write(SID, submission, "accepted")
    record_send_outcome(SID, submission, "accepted")
    assert committed_state(SID)["batches"]["q1"] == {"item_id": "q1", "status": "sent", "request_id": "r1"}
    open_question(SID, "q2", line=11, at=AT)  # a ready batch again, before the admission
    assert not send_outcome_needs_write(SID, submission, "accepted")  # only `outcome_applied` says no
    assert not send_outcome_needs_write(SID, plain_submission("r2", origin="human", admitted=AT + SEC), "rejected")
    assert not send_outcome_needs_write(SID, plain_submission("r3", origin="agent", admitted=AT + SEC), "accepted")


def test_rejected_structured_send_is_removed_at_first_rejected_write():  # 8, 22
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    record_send_outcome(SID, structured_submission("r1"), "rejected")
    assert "r1" not in committed_state(SID)["sends"]
    record_send_outcome(SID, structured_submission("r1"), "rejected")  # second write: no-op, no error


def test_widget_toggle_without_question_touches_no_question_row(broadcasts):  # 48
    set_widget(SID, False)
    with CaptureQueriesContext(connection) as ctx:
        refresh_question_widget_snapshot(SID, previous_enabled=True)
    assert table_count(ctx, "ANY", "core_asyncquestionstate") == 0
    assert broadcasts[-1]["snapshot"] == {"revision": 0, "batches": [], "resolutions": {}, "widget_enabled": False}


def test_reconcile_from_memory(django_assert_num_queries):  # 10, 35, 38
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    with django_assert_num_queries(0):
        result = reconcile_from_memory(SID, ["r1", "absent"])
    assert result["requests"] == {"r1": "uncertain", "absent": "not_admitted"} and is_fenced(SID, "absent")


def test_broadcast_carries_only_new_resolutions(broadcasts):  # 10
    open_question(SID, "q1", line=10)
    apply_source_facts(SID, [user("u1", line=12, origin="human")], group_lines=(12, 12), last_line=12)
    assert broadcasts[-1]["snapshot"]["resolutions"] == {"q1": {"status": "sent", "request_id": None}}
    apply_source_facts(SID, [question("q3", line=13)], group_lines=(13, 13), last_line=13)
    assert broadcasts[-1]["snapshot"]["resolutions"] == {}


def test_structured_prepare_stores_no_text_and_publishes_recordless():  # §5.2, 36
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    prepare_structured(SID, "r2", batch_ids=[])
    sends = committed_state(SID)["sends"]
    assert "text" not in sends["r1"] and "published" not in sends["r1"] and sends["r2"]["published"] is True


def test_publication_links_prepared_send_then_drops_records():  # 47
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1"])  # q2 excluded and still ready: the send stays
    record_publication(SID, cid("r1"))
    send = committed_state(SID)["sends"]["r1"]
    assert send["status"] == "accepted" and send["published"] is True and "answer_records" not in send
    assert committed_state(SID)["batches"]["q1"]["request_id"] == "r1"


# -- Live slice scope ---------------------------------------------------------------------------


def test_slice_loads_once_and_writes_once_with_merged_resolutions(broadcasts):  # 16
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    broadcasts.clear()
    with CaptureQueriesContext(connection) as ctx, question_slice(SID):
        apply_source_facts(SID, [user("u3", line=3, client_id=cid("r1"))], group_lines=(3, 3), last_line=3)
        assert submission_answers(SID, cid("r1"))[0][0]["request_id"] == "q1"
        record_publication(SID, cid("r1"))
        apply_source_facts(SID, [user("u4", line=4, origin="human")], group_lines=(4, 4), last_line=4)
        assert committed_state(SID)["sends"]["r1"]["status"] == "prepared"  # nothing committed inside
    assert table_count(ctx, "SELECT", "core_asyncquestionstate") == 1
    assert table_count(ctx, "UPDATE", "core_asyncquestionstate") == 1
    # Linked, published, and its excluded q2 resolved: the slice's one write removed it (design §5.9).
    assert "r1" not in committed_state(SID)["sends"] and "r1" not in row_state()["sends"]
    assert len(broadcasts) == 1
    assert broadcasts[0]["snapshot"]["resolutions"] == {"q1": sent("r1"), "q2": sent(None)}


def test_slice_discards_every_change_on_error(broadcasts):
    open_question(SID, "q1", line=1)
    before = row_state()
    broadcasts.clear()
    with pytest.raises(RuntimeError, match="boom"), question_slice(SID):
        apply_source_facts(SID, [user("u2", line=2, origin="human")], group_lines=(2, 2), last_line=2)
        raise RuntimeError("boom")
    assert row_state() == before and batch("q1")["status"] == "ready" and broadcasts == []


def test_slice_that_only_reads_its_row_writes_nothing(broadcasts):
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    before = row_state()
    broadcasts.clear()
    with CaptureQueriesContext(connection) as ctx, question_slice(SID):
        # The slice loads the row to read the answers, and changes nothing.
        assert submission_answers(SID, cid("r1"))[0][0]["request_id"] == "q1"
    assert table_count(ctx, "SELECT", "core_asyncquestionstate") == 1
    assert table_count(ctx, "UPDATE", "core_asyncquestionstate") == 0
    assert row_state() == before and broadcasts == []


def test_slice_without_relevant_fact_makes_no_query(django_assert_num_queries):
    open_question(SID, "q1", line=10)
    with django_assert_num_queries(0), question_slice(SID):
        apply_source_facts(SID, [user("u1", line=12, origin="agent")], group_lines=(12, 12), last_line=12)
        record_publication(SID, cid("r1"))


def test_slice_gate_reads_the_slice_state():
    with question_slice(SID):
        apply_source_facts(SID, [question("q1", line=1)], group_lines=(1, 1), last_line=1)
        # Nothing is committed yet: only the slice state knows q1.
        apply_source_facts(SID, [user("u2", line=2, origin="human")], group_lines=(2, 2), last_line=2)
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": None}
    assert row_state()["batches"]["q1"]["status"] == "sent"


def test_slices_do_not_nest():
    with question_slice(SID), pytest.raises(RuntimeError), question_slice(SID):
        pass


def test_outside_a_slice_each_mutation_writes_at_once():
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1"])  # q2 excluded and still ready: the send stays
    record_publication(SID, cid("r1"))
    assert row_state()["sends"]["r1"]["published"] is True


# -- Source groups ------------------------------------------------------------------------------


def test_unlined_question_moves_to_its_source_line_once():
    with CaptureQueriesContext(connection) as ctx:
        apply_source_facts(SID, [question("q1")], group_lines=(1, 1), last_line=1)
    first = committed_state(SID)["revision"]
    assert table_count(ctx, "INSERT", "core_asyncquestionstate") == 1
    apply_source_facts(SID, [question("q1", line=10)], group_lines=(10, 10), last_line=10)
    assert ready_ids() == ["q1"] and batch("q1")["line"] == 10
    assert committed_state(SID)["revision"] > first
    moved = committed_state(SID)
    with CaptureQueriesContext(connection) as ctx:
        apply_source_facts(SID, [question("q1", line=10)], group_lines=(10, 10), last_line=10)
    assert table_count(ctx, "ANY", "core_asyncquestionstate") == 0 and committed_state(SID) == moved


def test_empty_group_does_nothing(django_assert_num_queries):
    with django_assert_num_queries(0):
        apply_source_facts(SID, [], group_lines=(1, 1), last_line=1)
    open_question(SID, "q1", line=1)
    before = committed_state(SID)
    with django_assert_num_queries(0):
        apply_source_facts(SID, [], group_lines=(2, 2), last_line=2)
    assert committed_state(SID) == before


def test_replayed_question_of_a_tombstone_does_not_open_again(django_assert_num_queries):  # 12
    open_question(SID, "q1", line=1)
    dismissed = dismiss(SID, "q1")
    assert dismissed["resolutions"] == {"q1": {"status": "dismissed", "request_id": "dismiss-q1"}}
    assert dismissed["batches"] == []
    with django_assert_num_queries(0):
        apply_source_facts(SID, [question("q1", line=10)], group_lines=(10, 10), last_line=10)
    assert batch("q1") == {"item_id": "q1", "status": "dismissed", "request_id": "dismiss-q1"}
    assert dismiss(SID, "q1") == dismissed


def test_tw1_reply_stored_after_a_late_question_resolves_it():  # 9, 5
    store_rows(SID, [user_row(5, "A natural answer", client_id=build_client_id("human", AT, "send-1"))])
    apply_source_facts(SID, [question("q1", line=1)], group_lines=(1, 1), last_line=5)
    assert memory_snapshot(SID, item_ids=["q1"])["resolutions"] == {"q1": sent("send-1")}


@pytest.mark.parametrize("origin", ["agent", "internal"])
def test_non_human_tw1_reply_resolves_nothing(origin):  # 5
    store_rows(SID, [user_row(5, "Ordinary text", client_id=build_client_id(origin, AT, "send-1"))])
    apply_source_facts(SID, [question("q1", line=1)], group_lines=(1, 1), last_line=5)
    assert ready_ids() == ["q1"]


def test_line_without_the_send_client_id_counts_at_once():  # D5: no shadowing (R6)
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "uncertain")
    apply_source_facts(SID, [user("u2", line=2, origin="human")], group_lines=(2, 2), last_line=2)
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": None}
    send = committed_state(SID)["sends"]["r1"]
    assert send["status"] == "prepared" and send["boundary"]["batch_ids"] == ["q1"]
    assert has_uncertain_mark(SID, "r1")


def test_source_line_of_an_uncertain_send_links_it():  # 8
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "uncertain")
    apply_source_facts(SID, [user("u2", line=15, client_id=cid("r1"))], group_lines=(15, 15), last_line=15)
    assert memory_snapshot(SID, item_ids=["q1"])["resolutions"] == {"q1": sent("r1")}
    assert committed_state(SID)["sends"]["r1"]["status"] == "accepted"


def test_line_of_an_accepted_send_makes_no_query(django_assert_num_queries):  # 41
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "accepted")
    with django_assert_num_queries(0):
        apply_source_facts(SID, [user("u3", line=3, client_id=cid("r1"))], group_lines=(3, 3), last_line=3)
    assert ready_ids() == ["q2"]  # excluded by r1: its line resolves nothing


def test_accepted_send_boundary_resolves_late_older_questions_only():  # R1 (a); watcher lag
    open_question(SID, "q0", line=100)
    prepare_structured(SID, "r1", batch_ids=["q0"])
    outcome("r1", "accepted")
    boundary = committed_state(SID)["sends"]["r1"]["boundary"]
    apply_source_facts(
        SID,
        [question("q1", line=110, at=Q_AT), question("q2", line=130, at=AT)],
        group_lines=(110, 130),
        last_line=130,
    )
    assert memory_snapshot(SID, item_ids=["q1"])["resolutions"] == {"q1": sent("r1")}
    assert ready_ids() == ["q2"]
    apply_source_facts(SID, [user("u1", line=150, client_id=cid("r1"))], group_lines=(150, 150), last_line=150)
    assert ready_ids() == ["q2"]
    assert committed_state(SID)["sends"]["r1"]["boundary"] == boundary
    assert boundary["line"] is None and boundary["at"] == FIXED_AT.isoformat()


def test_omitted_batch_stays_and_does_not_block_an_unknown_older_question():
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "accepted")
    apply_source_facts(SID, [question("q3")], group_lines=(3, 3), last_line=3)
    assert ready_ids() == ["q2"]
    assert memory_snapshot(SID, item_ids=["q1", "q3"])["resolutions"] == {"q1": sent("r1"), "q3": sent("r1")}


def test_question_after_the_admission_stays_ready():
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "accepted")
    apply_source_facts(SID, [question("q2", at=AT)], group_lines=(2, 2), last_line=2)
    assert ready_ids() == ["q2"]


def test_structured_send_on_a_resolved_batch_is_listed_in_also_sent(broadcasts):  # 24, 31
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    apply_source_facts(SID, [user("u2", line=2, origin="human")], group_lines=(2, 2), last_line=2)
    revision = committed_state(SID)["revision"]
    outcome("r1", "accepted")
    assert batch("q1") == {"item_id": "q1", "status": "sent", "request_id": None, "also_sent": ["r1"]}
    assert committed_state(SID)["revision"] == revision + 1
    assert broadcasts[-1]["snapshot"]["resolutions"] == {
        "q1": {"status": "sent", "request_id": None, "also_sent": ["r1"]}
    }


# -- Structured prepare -------------------------------------------------------------------------


def test_prepare_formats_answers_without_retiring():
    open_question(SID, "q1", line=1)
    prepared = prepare_structured(SID, "r1", batch_ids=["q1"])
    assert prepared.text == (
        "::: Answers to your questions\n\n**Question:** Keep the menu?\n\n**Answer:** Yes\n\n:::\n\nHello"
    )
    assert prepared.submission["status"] == "prepared"
    assert prepared.submission["client_message_id"] == cid("r1")
    assert ready_ids() == ["q1"]
    assert row_state()["sends"]["r1"]["boundary"] == prepared.submission["boundary"] == {
        "at": FIXED_AT.isoformat(), "line": None, "batch_ids": ["q1"], "excluded_batch_ids": [],
    }


def test_prepare_changes_no_snapshot(broadcasts):
    open_question(SID, "q1", line=1)
    revision = committed_state(SID)["revision"]
    broadcasts.clear()
    prepare_structured(SID, "r1", batch_ids=["q1"])
    assert committed_state(SID)["revision"] == revision and broadcasts == []


def test_prepare_stores_answer_records_and_typed_text():
    open_question(SID, "q1", line=1)
    prepared = prepare_structured(SID, "r1", batch_ids=["q1"])
    assert prepared.submission["typed_text"] == "Hello"
    assert row_state()["sends"]["r1"]["answer_records"] == [{
        "request_id": "q1", "tool_name": "request_user_input_async", "outcome": "answered",
        "answered_at": FIXED_AT.isoformat(), "answerer": {"source": "widget", "session_id": None}, "message": None,
        "questions": [{"id": "0", "header": "", "question": "Keep the menu?", "description": None,
                       "status": "answered", "options": ["Yes"], "text": None, "value": None}]}]


def test_an_unanswered_batch_in_the_send_is_skipped():
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"], answers=[])
    send = row_state()["sends"]["r1"]
    assert send["answer_records"][0]["outcome"] == "skipped" and "published" not in send


def test_an_unsent_ready_batch_gets_no_answer_record():
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    assert ready_ids() == ["q1", "q2"]
    prepare_structured(SID, "r1", batch_ids=["q1"])
    send = row_state()["sends"]["r1"]
    assert [record["request_id"] for record in send["answer_records"]] == ["q1"]
    assert send["boundary"]["excluded_batch_ids"] == ["q2"]


def test_a_batch_with_some_answers_is_partial():
    two_questions = QuestionFact(
        "question:q1", "question", Q_AT.isoformat(), "t1", "q1", 1,
        {"questions": [
            {"index": 0, "title": "Keep the menu?", "options": ["Yes", "No"]},
            {"index": 1, "title": "Which color?", "options": []},
        ]},
    )
    apply_source_facts(SID, [two_questions], group_lines=(1, 1), last_line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"], answers=[{"item_id": "q1", "index": 1, "kind": "other",
                                                             "value": "Blue"}])
    record = row_state()["sends"]["r1"]["answer_records"][0]
    assert record["outcome"] == "partial"
    assert [(entry["id"], entry["status"], entry["text"]) for entry in record["questions"]] == [
        ("0", "skipped", None), ("1", "answered", "Blue"),
    ]


def test_answer_records_keep_the_formatter_batch_order():
    from twicc.providers.codex.async_questions import async_answer_records, format_question_answers

    def entry(item_id, second, line, title):
        return {"item_id": item_id, "at": (Q_AT + second * SEC).isoformat(), "line": line,
                "questions": [{"index": 0, "title": title, "options": ["Yes", "No"]}]}

    # The unsent L1 anchors the unlined U before L2. Ordering the sent subset alone gives L2, U.
    batches = [entry("L1", 5, 1, "First?"), entry("L2", 3, 2, "Second?"), entry("U", 4, None, "Third?")]
    answers = [answer("L2"), answer("U", "No")]
    text = format_question_answers(batches, answers, "")
    assert text.index("Third?") < text.index("Second?")
    records = async_answer_records(batches, answers, at=AT.isoformat(), batch_ids=["L2", "U"])
    assert [record["request_id"] for record in records] == ["U", "L2"]


def test_stale_resolved_response_rejects_before_preparation():
    open_question(SID, "q1", line=1)
    dismiss(SID, "q1")
    with pytest.raises(ValueError, match="async_questions_stale"):
        prepare_structured(SID, "r1", batch_ids=["q1"])
    assert row_state()["sends"] == {}


def test_invalid_option_rejects_before_preparation():
    open_question(SID, "q1", line=1)
    with pytest.raises(ValueError, match="async_questions_invalid"):
        prepare_structured(SID, "r1", batch_ids=["q1"], answers=[answer("q1", "Maybe")])
    assert row_state()["sends"] == {}


def test_fenced_request_is_not_prepared():  # 38
    open_question(SID, "q1", line=1)
    reconcile_from_memory(SID, ["r1"])
    with pytest.raises(ValueError, match="async_questions_not_admitted"):
        prepare_structured(SID, "r1", batch_ids=["q1"])
    assert row_state()["sends"] == {}


def test_stored_send_is_never_prepared_again():
    open_question(SID, "q1", line=1)
    original = prepare_structured(SID, "r1", batch_ids=["q1"])
    revision = committed_state(SID)["revision"]
    with pytest.raises(ValueError, match="async_questions_invalid"):
        prepare_structured(SID, "r1", batch_ids=["q1"])
    assert row_state()["sends"]["r1"]["boundary"] == original.submission["boundary"]
    assert committed_state(SID)["revision"] == revision


def test_prepare_without_question_row_is_refused():
    with pytest.raises(ValueError, match="async_questions_invalid"):
        prepare_question_send(SID, "Hello", {"revision": 0, "batch_ids": [], "answers": []},
                              request_id="r1", client_id=cid("r1"), at=FIXED_AT.isoformat())
    assert not AsyncQuestionState.objects.exists()


# -- Send outcomes ------------------------------------------------------------------------------


@pytest.mark.parametrize("status,remaining", [("accepted", False), ("rejected", True), ("uncertain", True)])
def test_delivery_status_controls_retirement(status, remaining):
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", status)
    assert bool(ready_ids()) is remaining
    stored = row_state()["sends"].get("r1")
    # `uncertain` over `prepared` is memory only (design §5.5): the row keeps `prepared`.
    assert (stored["status"] if stored else None) == {"accepted": "accepted", "uncertain": "prepared"}.get(status)
    snapshot = memory_snapshot(SID, item_ids=["q1"])
    apply_source_facts(SID, [question("q1", line=1)], group_lines=(1, 1), last_line=1)
    assert memory_snapshot(SID, item_ids=["q1"]) == snapshot


def test_prepared_outcome_means_accepted():
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1", "q2"])
    outcome("r1", "prepared")
    assert ready_ids() == []
    assert memory_snapshot(SID, item_ids=["q1", "q2"])["resolutions"] == {"q1": sent("r1"), "q2": sent("r1")}


def test_accepted_is_final(django_assert_num_queries):  # 52
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "accepted")
    accepted = row_state()
    with django_assert_num_queries(0):
        for late in ("rejected", "uncertain", "accepted"):
            outcome("r1", late)
    assert row_state() == accepted


def test_rejected_never_overrides_uncertain(django_assert_num_queries):
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "uncertain")
    with django_assert_num_queries(0):
        outcome("r1", "rejected")
    assert row_state()["sends"]["r1"]["status"] == "prepared" and has_uncertain_mark(SID, "r1")


def test_the_row_decides_over_a_stale_memory_gate():
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "accepted")
    accepted = row_state()
    stale = deepcopy(accepted)
    stale["sends"]["r1"]["status"] = "prepared"
    put_state(SID, stale)  # memory says `prepared`, the row says `accepted`
    with CaptureQueriesContext(connection) as ctx:
        for late in ("rejected", "uncertain", "accepted"):
            outcome("r1", late)
    assert row_state() == accepted and table_count(ctx, "UPDATE", "core_asyncquestionstate") == 0


@pytest.mark.parametrize("status", ["uncertain", "accepted"])
def test_repeated_outcome_makes_no_query(status, django_assert_num_queries):  # 49, 52
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", status)
    stored = row_state()
    with django_assert_num_queries(0):
        outcome("r1", status)
    assert row_state() == stored


def test_prepared_plain_outcome_resolves_nothing(django_assert_num_queries):
    open_question(SID, "q1", line=1)
    submission = plain_submission("r1", origin="human")
    assert not send_outcome_needs_write(SID, submission, "prepared")
    with django_assert_num_queries(0):
        record_send_outcome(SID, submission, "prepared")
    assert ready_ids() == ["q1"] and "outcome_applied" not in submission


def test_memory_gates_copy_no_state(monkeypatch):
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])

    def copy(_session_id):
        raise AssertionError("a gate copies the committed state")

    monkeypatch.setattr(question_live_set, "committed_state", copy)
    apply_source_facts(SID, [user("u0", line=1, origin="agent")], group_lines=(1, 1), last_line=1)
    assert reconcile_from_memory(SID, ["r1", "absent"])["requests"] == {"r1": "uncertain", "absent": "not_admitted"}
    set_widget(SID, False)
    refresh_question_widget_snapshot(SID, previous_enabled=True)


def test_outcome_of_an_absent_send_makes_no_query(django_assert_num_queries):  # 52
    with django_assert_num_queries(0):
        outcome("unknown", "accepted")
    assert not AsyncQuestionState.objects.exists()


def test_rejected_send_can_be_prepared_again_with_a_new_boundary():
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "rejected")
    retry = prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "accepted")
    assert memory_snapshot(SID, item_ids=["q1"])["resolutions"] == {"q1": sent("r1")}
    assert row_state()["sends"]["r1"]["boundary"] == retry.submission["boundary"]


def test_stored_boundary_wins_over_the_outcome_submission():
    open_question(SID, "q1", line=1)
    original = prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "uncertain")
    open_question(SID, "q2", line=2, at=AT)
    forged = {**structured_submission("r1"), "boundary": {"at": AT2.isoformat(), "line": None,
                                                          "batch_ids": ["q2"], "excluded_batch_ids": []}}
    record_send_outcome(SID, forged, "accepted")
    assert ready_ids() == ["q2"]
    assert row_state()["sends"]["r1"]["boundary"] == original.submission["boundary"]


def test_plain_sends_are_never_stored():  # §5.1
    open_question(SID, "q1", line=1)
    record_send_outcome(SID, plain_submission("r1", origin="human"), "accepted")
    assert row_state()["sends"] == {} and memory_snapshot(SID, item_ids=["q1"])["resolutions"] == {"q1": sent("r1")}


@pytest.mark.parametrize("origin", ["agent", "internal"])
def test_non_human_plain_outcome_resolves_nothing(origin, django_assert_num_queries):
    open_question(SID, "q1", line=1)
    with django_assert_num_queries(0):
        record_send_outcome(SID, plain_submission("r1", origin=origin), "accepted")
    assert ready_ids() == ["q1"]


def test_rejected_plain_outcome_resolves_nothing(django_assert_num_queries):  # 7
    open_question(SID, "q1", line=1)
    with django_assert_num_queries(0):
        record_send_outcome(SID, plain_submission("r1", origin="human"), "rejected")
    assert ready_ids() == ["q1"]


def test_plain_outcome_before_every_ready_batch_makes_no_query(django_assert_num_queries):
    open_question(SID, "q1", line=1, at=AT)
    submission = plain_submission("r1", origin="human", admitted=AT - SEC)
    assert not send_outcome_needs_write(SID, submission, "accepted")
    with django_assert_num_queries(0):
        record_send_outcome(SID, submission, "accepted")
    assert ready_ids() == ["q1"] and submission["outcome_applied"] is True


def test_outcome_flag_is_set_on_the_callers_own_dict():
    open_question(SID, "q1", line=1)
    submission = plain_submission("r1", origin="human")
    record_send_outcome(SID, submission, "accepted")
    open_question(SID, "q2", line=2, at=Q_AT)
    record_send_outcome(SID, submission, "accepted")  # the second caller sees `outcome_applied`
    assert ready_ids() == ["q2"]


def test_absent_structured_send_needs_no_outcome_write():
    assert not send_outcome_needs_write(SID, structured_submission("r1"), "rejected")


# -- Publication and timeline answers -----------------------------------------------------------


def test_submission_answers_reads_the_exact_send():
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"], answers=[{"item_id": "q1", "index": 0, "kind": "other",
                                                             "value": "Later"}])
    records, typed = submission_answers(SID, cid("r1"))
    assert records[0]["questions"][0]["text"] == "Later" and typed == "Hello"
    assert submission_answers(SID, cid("other")) is None


def test_accepting_the_send_keeps_its_answer_records():
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"], answers=[answer("q1", "No")])
    outcome("r1", "accepted")
    assert submission_answers(SID, cid("r1"))[0][0]["questions"][0]["options"] == ["No"]


def test_publication_of_an_accepted_send_keeps_its_snapshot(broadcasts):
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "accepted")
    revision = committed_state(SID)["revision"]
    broadcasts.clear()
    record_publication(SID, cid("r1"))
    assert committed_state(SID)["sends"]["r1"] == {
        "request_id": "r1", "client_message_id": cid("r1"), "status": "accepted", "published": True,
        "boundary": {"at": FIXED_AT.isoformat(), "line": None, "batch_ids": ["q1"], "excluded_batch_ids": ["q2"]},
    }
    assert committed_state(SID)["revision"] == revision and broadcasts == []
    assert submission_answers(SID, cid("r1")) is None


def test_published_send_makes_no_query(django_assert_num_queries):  # 41
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=[])
    with django_assert_num_queries(0):
        assert submission_answers(SID, cid("r1")) is None
        record_publication(SID, cid("r1"))


# -- UI actions ---------------------------------------------------------------------------------


def test_dismiss_retry_is_idempotent():
    open_question(SID, "q1", line=1)
    first = dismiss_question_batch(SID, "q1", request_id="dismiss-1")
    assert dismiss_question_batch(SID, "q1", request_id="dismiss-1") == first


def test_dismiss_ack_of_a_batch_resolved_elsewhere_carries_its_resolution():
    open_question(SID, "q1", line=1)
    apply_source_facts(SID, [user("u2", line=2, origin="human")], group_lines=(2, 2), last_line=2)
    ack = dismiss_question_batch(SID, "q1", request_id="dismiss-1")
    assert ack["resolutions"] == {"q1": sent(None)} and ack["batches"] == []


def test_dismiss_request_for_another_batch_is_invalid():
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    dismiss_question_batch(SID, "q1", request_id="dismiss-1")
    with pytest.raises(ValueError, match="async_questions_invalid"):
        dismiss_question_batch(SID, "q2", request_id="dismiss-1")


@pytest.mark.parametrize("prepared", [False, True])
def test_dismiss_requires_known_batch(prepared):
    if prepared:
        open_question(SID, "q1", line=1)
    with pytest.raises(ValueError, match="async_questions_stale"):
        dismiss_question_batch(SID, "missing", request_id="dismiss-1")


def test_completed_active_batch_can_be_dismissed():
    open_question(SID, "q1", line=1)
    result = dismiss_question_batch(SID, "q1", request_id="dismiss-active")
    assert result["resolutions"]["q1"] == {"status": "dismissed", "request_id": "dismiss-active"}


def test_dismiss_ack_cannot_change_the_committed_state():
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    ack = dismiss_question_batch(SID, "q1", request_id="dismiss-1")
    original = deepcopy(committed_state(SID))
    ack["batches"][0]["questions"][0]["options"].clear()
    assert committed_state(SID) == original == row_state()


@pytest.mark.parametrize("setting,enabled", [(None, True), (True, True), (False, False)])
def test_snapshots_carry_the_live_widget_flag(broadcasts, setting, enabled):
    set_widget(SID, setting)
    open_question(SID, "q1", line=1)
    assert broadcasts[-1]["snapshot"]["widget_enabled"] is enabled
    assert dismiss_question_batch(SID, "q1", request_id="d1")["widget_enabled"] is enabled


def test_widget_toggle_of_a_question_session_moves_its_revision(broadcasts):  # 46
    open_question(SID, "q1", line=1)
    revision = committed_state(SID)["revision"]
    set_widget(SID, False)
    refresh_question_widget_snapshot(SID, previous_enabled=True)
    assert committed_state(SID)["revision"] == row_state()["revision"] == revision + 1
    snapshot = broadcasts[-1]["snapshot"]
    assert snapshot["revision"] == revision + 1 and snapshot["widget_enabled"] is False
    assert [entry["item_id"] for entry in snapshot["batches"]] == ["q1"]


def test_unchanged_widget_flag_does_nothing(broadcasts):
    open_question(SID, "q1", line=1)
    revision = committed_state(SID)["revision"]
    broadcasts.clear()
    refresh_question_widget_snapshot(SID, previous_enabled=True)
    assert committed_state(SID)["revision"] == revision and broadcasts == []


@pytest.mark.parametrize("initial_hidden,committed_hidden", [(True, True), (False, True), (True, False)])
def test_question_publication_uses_committed_session_visibility(monkeypatch, initial_hidden, committed_hidden):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from django.db import transaction

    layer = SimpleNamespace(group_send=AsyncMock())
    monkeypatch.setattr("twicc.providers.codex.question_snapshots.get_channel_layer", lambda: layer)
    Session.objects.filter(pk=SID).update(hidden=initial_hidden)
    with transaction.atomic():
        apply_source_facts(SID, [question("q1", line=1)], group_lines=(1, 1), last_line=1)
        Session.objects.filter(pk=SID).update(hidden=committed_hidden)
        layer.group_send.assert_not_awaited()  # Published at commit only.
    if committed_hidden:
        layer.group_send.assert_not_awaited()
    else:
        layer.group_send.assert_awaited_once()
        data = layer.group_send.await_args.args[1]["data"]
        assert (data["type"], data["session_id"]) == ("async_questions_updated", SID)
        assert [entry["item_id"] for entry in data["snapshot"]["batches"]] == ["q1"]


def test_reconcile_reports_accepted_and_the_named_resolutions():  # 10
    open_question(SID, "q1", line=1)
    open_question(SID, "q2", line=2)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    outcome("r1", "accepted")
    result = reconcile_from_memory(SID, ["r1"])
    assert result == {"requests": {"r1": "accepted"}, "snapshot": {"resolutions": {"q1": sent("r1")}}}


def test_reconcile_keeps_a_fence_and_fences_absent_ids_of_a_session_without_row():  # 38
    first = reconcile_from_memory(SID, ["r1"])
    assert first == {"requests": {"r1": "not_admitted"}, "snapshot": {"resolutions": {}}}
    assert reconcile_from_memory(SID, ["r1"]) == first and is_fenced(SID, "r1")
    assert not AsyncQuestionState.objects.exists()


# -- Session checks and writer ------------------------------------------------------------------


def test_mutations_run_under_the_db_writer():
    from twicc.providers import db_writer

    async def run():
        async with writer_scope():
            await db_writer.run_under_db_write_lock(lambda: sync_to_async(apply_source_facts)(
                SID, [question("q1", line=1)], group_lines=(1, 1), last_line=1,
            ))
            await db_writer.run_under_db_write_lock(lambda: sync_to_async(prepare_structured)(
                SID, "r1", batch_ids=["q1"],
            ))
            await db_writer.run_under_db_write_lock(lambda: sync_to_async(record_send_outcome)(
                SID, structured_submission("r1"), "accepted",
            ))

    asyncio.run(run())
    assert memory_snapshot(SID, item_ids=["q1"])["resolutions"] == {"q1": sent("r1")}


@pytest.mark.parametrize(
    "provider,session_type,parent",
    [
        (Provider.CLAUDE_CODE, SessionType.SESSION, False),
        (Provider.CODEX, SessionType.SUBAGENT, True),
        (Provider.CODEX, SessionType.SESSION, True),
    ],
)
def test_other_provider_or_child_is_read_empty_and_mutation_rejected(session, provider, session_type, parent):
    child = Session.objects.create(
        id="other", project=session.project, provider=provider, type=session_type,
        parent_session=session if parent else None, file_path="other.jsonl",
    )
    assert memory_snapshot(child.id)["batches"] == []
    for mutation in [
        lambda: apply_source_facts(child.id, [question("q1", line=1)], group_lines=(1, 1), last_line=1),
        lambda: prepare_question_send(child.id, "Hello", {"revision": 0, "batch_ids": [], "answers": []},
                                      request_id="r1", client_id=cid("r1"), at=FIXED_AT.isoformat()),
        lambda: dismiss_question_batch(child.id, "q1", request_id="dismiss-1"),
    ]:
        with pytest.raises(ValueError, match="async_questions_invalid"):
            mutation()
    outcome_of_child = structured_submission("r1")
    record_send_outcome(child.id, outcome_of_child, "accepted")  # nothing stored: a no-op, as for any session
    assert not AsyncQuestionState.objects.filter(session_id=child.id).exists()


def test_session_delete_cascades_question_state(session):
    open_question(SID, "q1", line=1)
    session.delete()
    assert not AsyncQuestionState.objects.exists()
