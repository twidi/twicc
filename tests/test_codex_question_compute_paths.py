"""The Codex question facts on the live slice, the batch compute and the timeline capture.

Design ``docs/plans/2026-11-24-codex-question-state-design.md`` §5.6 (R0 on the stored form, R1, R3), §5.7 (when
a group reads and writes), §5.9 (publication) and §5.10 (each path). The live slice extracts the user lines only
when the session wants them (memory), the batch compute only from its compute hint, and the timeline capture of a
TwiCC user line consumes its structured send.
"""

import queue
from pathlib import Path

import pytest
from django.db.models import F
from django.db.models.query import QuerySet

from tests.async_question_helpers import (
    AT,
    AT2,
    BEFORE_TIMELINE_SINCE,
    FROZEN_AT,
    SEC,
    SID,
    T0,
    cid,
    dismiss,
    goal_line,
    open_question,
    precreate_user_message_event,
    prepare_structured,
    question_line,
    timeline_event_answers,
    tombstone_session,
    turn_end_line,
    user_line,
)
from twicc.context_injection import build_context_block
from twicc.core.services.attachments.manifest import build_manifest
from twicc.core.services.attachments.types import AttachmentManifest, ManifestEntry
from twicc.core.models import AsyncQuestionState, SessionItem, TimelineEvent
from twicc.core.services import question_live_set, timeline_messages
from twicc.core.services.question_live_set import committed_state, load_live_set, reset_live_set
from twicc.core.services.session_timeline import EventWrite
from twicc.providers.codex.client_ids import build_client_id

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("frozen_now"),
    pytest.mark.frozen_now_at(FROZEN_AT),
]


def _batches(session_id: str) -> dict:
    state = committed_state(session_id)
    return state["batches"] if state is not None else {}


def fresh_db(codex_compute, session_id, lines):
    """A first full compute of ``lines``: no row, no stored line, an empty live set."""
    AsyncQuestionState.objects.filter(session_id=session_id).delete()
    SessionItem.objects.filter(session_id=session_id).delete()
    reset_live_set()
    codex_compute.apply(codex_compute.run(session_id, lines=lines, hint=None))
    return _batches(session_id)


def recompute(codex_compute, session_id, lines):
    """A full compute of ``lines``, then a recompute of the same rows with the hint of the result."""
    fresh_db(codex_compute, session_id, lines)
    codex_compute.apply(codex_compute.run(session_id))
    return _batches(session_id)


def recompute_after_renumbering(codex_compute, session_id, lines):
    """As ``recompute``, after a rollout rewrite that moved every stored line by 100."""
    fresh_db(codex_compute, session_id, lines)
    SessionItem.objects.filter(session_id=session_id).update(line_num=F("line_num") + 100)
    codex_compute.apply(codex_compute.run(session_id))
    return _batches(session_id)


def open_live(codex_slice, *item_ids):
    """Open the batches from their question lines, through the live slice (lines 1..n)."""
    codex_slice.ingest([question_line(item_id) for item_id in item_ids])


# -- Live slice -----------------------------------------------------------------------------------


def test_slice_without_question_session_makes_no_question_query(codex_slice, query_log):  # 1
    codex_slice.ingest([user_line("hi"), turn_end_line(), goal_line()])
    assert query_log.count("core_asyncquestionstate") == 0


def test_slice_opens_a_question_and_its_reply_resolves_it(codex_slice):
    codex_slice.ingest([question_line("q1"), user_line("answer")])
    assert committed_state(SID)["batches"]["q1"]["status"] == "sent"


def test_reply_in_a_later_slice_resolves_the_question(codex_slice):
    open_live(codex_slice, "q1")
    codex_slice.ingest([user_line("answer")])
    assert committed_state(SID)["batches"]["q1"]["status"] == "sent"


def test_prepared_send_links_in_live_slice_after_restart(codex_slice):  # Review Focus 3, 8
    open_live(codex_slice, "q1")
    prepare_structured(SID, "r1", batch_ids=["q1"])
    reset_live_set()
    load_live_set()  # restart
    codex_slice.ingest([user_line("**Question:**…", client_id=cid("r1"))])
    # Linked (q1 resolved by r1), then published and removed in the same slice write (design §5.9).
    assert committed_state(SID)["batches"]["q1"] == {"item_id": "q1", "status": "sent", "request_id": "r1"}
    assert "r1" not in committed_state(SID)["sends"]


def test_pending_send_alone_extracts_no_other_user_line(codex_slice, extract_spy):  # no forever work
    open_live(codex_slice, "q1")
    prepare_structured(SID, "r1", batch_ids=["q1"])
    dismiss(SID, "q1")  # no ready batch; r1 stays prepared
    codex_slice.ingest([user_line("unrelated"), user_line("…", client_id=cid("r1"))])
    assert [fact.data.get("client_message_id") for fact in extract_spy.user_facts] == [cid("r1")]
    # Removed: only a linked (`accepted`) send with `batch_ids` can leave (design §5.9).
    assert "r1" not in committed_state(SID)["sends"]


def test_slice_extracts_the_user_lines_after_its_first_question(codex_slice, extract_spy):
    codex_slice.ingest([user_line("before"), question_line("q1"), user_line("after")])
    assert [fact.line for fact in extract_spy.user_facts] == [3]
    assert committed_state(SID)["batches"]["q1"]["status"] == "sent"


def test_question_without_valid_questions_turns_no_user_extraction_on(codex_slice, extract_spy, query_log):
    malformed = question_line("q1")
    malformed["payload"]["item"]["questions"] = [{"title": " "}]
    codex_slice.ingest([malformed, user_line("after")])
    assert extract_spy.facts == []
    assert query_log.count("core_asyncquestionstate") == 0


def test_sender_header_behind_context_block_does_not_answer_live(codex_slice):  # 6, D1
    open_live(codex_slice, "q1")
    context = build_context_block({"session_id": SID})
    codex_slice.ingest([user_line(f"{context}\n\n:: message from session `x`\n\nhi")])
    assert committed_state(SID)["batches"]["q1"]["status"] == "ready"
    # The same slice without the header answers: the header alone kept the batch ready.
    codex_slice.ingest([user_line(f"{context}\n\nhi")])
    assert committed_state(SID)["batches"]["q1"]["status"] == "sent"


# -- Timeline publication ------------------------------------------------------------------------


def test_timeline_publication_of_plain_tw1_line_makes_no_question_query(codex_slice, query_log):  # 1
    codex_slice.ingest([user_line("hi", client_id=build_client_id("human", AT, "r1"))])
    assert query_log.count("core_asyncquestionstate") == 0
    assert TimelineEvent.objects.filter(session_id=SID, kind="user_message.sent").count() == 1


def test_structured_line_and_publication_in_one_slice_write_once(codex_slice, query_log):  # 16
    open_live(codex_slice, "q1")
    prepare_structured(SID, "r1", batch_ids=["q1"])
    query_log.clear()
    codex_slice.ingest([user_line("**Question:**…", client_id=cid("r1"))])
    assert timeline_event_answers(SID)
    assert query_log.count("SELECT core_asyncquestionstate.state") == 1
    assert query_log.count("UPDATE core_asyncquestionstate") == 1
    # Linked, published and removed in that one write (design §5.9).
    assert "r1" not in committed_state(SID)["sends"]


def test_failed_timeline_write_does_not_publish(codex_slice, monkeypatch):  # 8, 18
    open_live(codex_slice, "q1")
    prepare_structured(SID, "r1", batch_ids=["q1"])
    monkeypatch.setattr(timeline_messages, "record_event_sync_outcome", lambda *a, **k: EventWrite(None, "failed"))
    codex_slice.ingest([user_line("…", client_id=cid("r1"))])
    send = committed_state(SID)["sends"]["r1"]
    assert "published" not in send and send["answer_records"]


def test_dedupe_hit_publishes(codex_slice):  # 8 (dedupe)
    open_live(codex_slice, "q1", "q2")
    prepare_structured(SID, "r1", batch_ids=["q1"])  # q2 excluded and still ready: the send stays
    precreate_user_message_event(SID, client_id=cid("r1"))  # same dedupe key: `found`
    codex_slice.ingest([user_line("…", client_id=cid("r1"))])
    assert committed_state(SID)["sends"]["r1"]["published"] is True


def test_dedupe_hit_by_the_database_keeps_the_slice_transaction_usable(codex_slice, monkeypatch):  # A6
    """The pre-check misses, the insert fails on the unique key: the slice still commits its later writes."""
    open_live(codex_slice, "q1", "q2")
    prepare_structured(SID, "r1", batch_ids=["q1"])  # q2 excluded and still ready: the send stays
    precreate_user_message_event(SID, client_id=cid("r1"))
    real_exists, missed = QuerySet.exists, []

    def miss_the_dedupe_precheck_once(self):
        if self.model is TimelineEvent and "dedupe_key" in str(self.query) and not missed:
            missed.append(True)
            return False
        return real_exists(self)

    monkeypatch.setattr(QuerySet, "exists", miss_the_dedupe_precheck_once)
    codex_slice.ingest([user_line("…", client_id=cid("r1"))])
    assert missed
    state = committed_state(SID)
    assert state["sends"]["r1"]["published"] is True
    assert state["batches"]["q1"]["status"] == "sent"
    # Written after the failed insert, in the same slice transaction.
    assert AsyncQuestionState.objects.get(session_id=SID).state == state
    assert SessionItem.objects.filter(session_id=SID).count() == 3


def _attachments_only_line(client_id: str) -> dict:
    """A user line whose only content is the ``<twicc:attachments>`` manifest: no text once transformed."""
    manifest = build_manifest(AttachmentManifest(
        SID, Path(f"/home/u/.twicc/artifacts/{SID}/attachments"),
        (ManifestEntry(1, "movie.mp4", "video", 1, 1, "file", "movie.mp4"),),
    ))
    line = user_line("", client_id=client_id)
    line["payload"]["item"]["content"] = [{"type": "text", "text": manifest, "text_elements": []}]
    return line


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(_attachments_only_line, id="no-text"),
        pytest.param(lambda client_id: user_line(":: notice from TwiCC\n\nshell ended", client_id=client_id),
                     id="shell-notice"),
        pytest.param(lambda client_id: user_line("/compact", client_id=client_id), id="compaction"),
    ],
)
def test_rejected_capture_counts_as_published(codex_slice, build):  # 36
    open_live(codex_slice, "q1", "q2")
    # q2 excluded and still ready: the send stays.
    prepare_structured(SID, "r1", batch_ids=["q1"], attachments_only=True)
    assert "published" not in committed_state(SID)["sends"]["r1"]  # its skipped records wait for its line
    codex_slice.ingest([build(cid("r1"))])  # `_capture` returns for good
    assert committed_state(SID)["sends"]["r1"]["published"] is True
    assert not TimelineEvent.objects.filter(session_id=SID, kind="user_message.sent").exists()


def test_line_before_the_timeline_start_is_not_published(codex_slice):
    open_live(codex_slice, "q1")
    prepare_structured(SID, "r1", batch_ids=["q1"])
    codex_slice.ingest([user_line("…", client_id=cid("r1"), timestamp=BEFORE_TIMELINE_SINCE)])
    send = committed_state(SID)["sends"]["r1"]
    # The line links the send; a later capture (a recovery) can still publish it.
    assert send["status"] == "accepted" and "published" not in send


# -- Batch compute -------------------------------------------------------------------------------


def test_full_compute_of_tombstoned_session_makes_no_query_and_no_user_facts(codex_compute):  # 33
    tombstone_session(SID, ["q1"])
    msg = codex_compute.run(SID, lines=[question_line("q1"), user_line("hi")])
    assert [fact["kind"] for fact in msg["async_question_facts"]] == ["question"]
    assert codex_compute.apply_queries(msg, "core_asyncquestionstate") == 0


def test_new_question_in_tombstoned_session_still_opens(codex_compute):  # 33
    tombstone_session(SID, ["q1"])
    codex_compute.apply(codex_compute.run(SID, lines=[question_line("q1"), question_line("q2")]))
    assert committed_state(SID)["batches"]["q2"]["status"] == "ready"


def test_full_compute_without_question_extracts_no_user_line(codex_compute):  # 32
    assert codex_compute.run(SID, lines=[user_line("hi"), user_line("again")])["async_question_facts"] == []


def test_fresh_db_full_compute_resolves_question_and_reply(codex_compute):  # 25
    codex_compute.apply(codex_compute.run(SID, lines=[question_line("q1"), user_line("answer")]))
    assert committed_state(SID)["batches"]["q1"]["status"] == "sent"


def test_compute_extracts_the_user_lines_after_an_unknown_question_only(codex_compute):
    lines = [user_line("before"), question_line("q1"), user_line("after")]
    facts = codex_compute.run(SID, lines=lines, hint=None)["async_question_facts"]
    assert [(fact["kind"], fact["line"]) for fact in facts] == [("question", 2), ("user_submission", 3)]


def test_compute_of_a_live_session_extracts_every_user_line(codex_compute):
    open_question(SID, "q1", line=1)
    facts = codex_compute.run(SID, lines=[user_line("one"), user_line("two")])["async_question_facts"]
    assert [fact["line"] for fact in facts] == [1, 2]


def test_sender_header_behind_context_block_does_not_answer_in_compute(codex_compute):  # 6, D1
    context = build_context_block({"session_id": SID})
    header = user_line(f"{context}\n\n:: message from session `x`\n\nhi")
    assert fresh_db(codex_compute, SID, [question_line("q1"), header])["q1"]["status"] == "ready"
    # The same line without the header answers: the header alone kept the batch ready.
    plain = user_line(f"{context}\n\nhi")
    assert fresh_db(codex_compute, SID, [question_line("q1"), plain])["q1"]["status"] == "sent"


def test_steer_race_survives_recompute_renumbering_and_fresh_db(codex_compute):  # 4
    steer = user_line("now", client_id=build_client_id("human", T0, "r1"), at=T0 + 3 * SEC)
    lines = [question_line("q1", at=T0 + SEC), steer]
    for run in (fresh_db, recompute, recompute_after_renumbering):
        assert run(codex_compute, SID, lines)["q1"]["status"] == "ready"
    # The rewrite moved the ready batch: the recompute persisted its new position.
    assert committed_state(SID)["batches"]["q1"]["line"] == 101


def test_origin_from_client_id_in_recompute(codex_compute):  # 5
    lines = [
        question_line("q1"),
        user_line("self note", client_id=build_client_id("agent", AT, "r1")),
        user_line("<twicc-resume>go", client_id=build_client_id("human", AT2, "r2")),
    ]
    state = recompute(codex_compute, SID, lines)
    assert state["q1"] == {"item_id": "q1", "status": "sent", "request_id": "r2"}  # D12: a `h` resume still counts


def test_private_agent_origin_survives_full_recompute(codex_compute):  # test_codex_recompute_persistence.py
    lines = [question_line("q1"), user_line("headerless self-send", client_id=build_client_id("agent", AT, "r1"))]
    assert recompute(codex_compute, SID, lines)["q1"]["status"] == "ready"


def test_batch_compute_links_carried_client_id(codex_compute):  # 8
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    dismiss(SID, "q1")
    msg = codex_compute.run(SID, lines=[user_line("x"), user_line("…", client_id=cid("r1"))])
    assert [fact["data"].get("client_message_id") for fact in msg["async_question_facts"]] == [cid("r1")]
    codex_compute.apply(msg)
    assert committed_state(SID)["sends"]["r1"]["status"] == "accepted"


def test_accepted_and_published_line_makes_no_question_query(codex_slice, codex_compute, query_log):  # 41
    open_live(codex_slice, "q1", "q2")  # q2 stays ready: the session stays live,
    prepare_structured(SID, "r1", batch_ids=["q1"])  # so the send's line IS extracted again
    codex_slice.ingest([user_line("…", client_id=cid("r1"))])
    assert committed_state(SID)["sends"]["r1"]["published"] is True
    query_log.clear()
    msg = codex_compute.run(SID, lines=codex_slice.lines)  # the same rollout again, full compute
    assert [fact["kind"] for fact in msg["async_question_facts"]] == ["question", "question", "user_submission"]
    codex_compute.apply(msg)
    assert query_log.count("core_asyncquestionstate") == 0


def test_compute_hint_is_read_from_memory(codex_compute):
    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    assert question_live_set.compute_hint(SID) == {"known_ids": ["q1"], "live": True, "client_ids": [cid("r1")]}


def test_compute_worker_passes_the_command_hint_to_the_batch_compute(codex_compute, monkeypatch):  # 8, §5.9
    """A prepared send of a session without ready batch: only the hint's client id makes its line a fact."""
    from types import SimpleNamespace

    import orjson

    from twicc.providers import background_compute_task as background

    open_question(SID, "q1", line=1)
    prepare_structured(SID, "r1", batch_ids=["q1"])
    dismiss(SID, "q1")  # not live: without the hint, no user line is extracted
    codex_compute.store(SID, [user_line("x"), user_line("…", client_id=cid("r1"))])
    commands = queue.Queue()
    commands.put({"session_id": SID, "tree_completion": None, "async_question_hint": question_live_set.compute_hint(SID)})
    commands.put(None)
    messages = []
    result_queue = SimpleNamespace(put=lambda message: messages.append(orjson.loads(message)), close=lambda: None)
    compute = codex_compute.compute
    monkeypatch.setattr(background, "_set_pdeathsig_linux", lambda: None)
    monkeypatch.setattr("signal.signal", lambda *args: None)
    monkeypatch.setattr(background, "_resolve_factory", lambda path: lambda: compute)
    monkeypatch.setattr(background, "current_provider", SimpleNamespace(set=lambda value: None))
    background.compute_worker_main(commands, result_queue, None, SimpleNamespace(is_set=lambda: False), "test", 1)
    [complete] = [message for message in messages if message["type"] == "session_complete"]
    assert [fact["data"].get("client_message_id") for fact in complete["async_question_facts"]] == [cid("r1")]
    # The hint ends with its job.
    assert compute._async_question_hint is None
