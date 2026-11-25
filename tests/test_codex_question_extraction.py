"""Source extraction of the Codex question facts from the stored form (design §5.6 R0, F2).

The extraction reads a rollout record after ``transform_inline``: the ``<twicc:attachments>`` manifest
is out of the text, the ``<twicc:context>`` blocks are gone, and TwiCC-built lines carry
``twiccOriginalContent``. It returns at most one fact: a question, or a user line with its origin.
"""

from pathlib import Path

import pytest

from tests.async_question_rollout import question, record, user
from twicc.context_injection import build_context_block
from twicc.core.services.attachments.manifest import build_manifest
from twicc.core.services.attachments.types import AttachmentManifest, ManifestEntry
from twicc.providers.codex.async_questions import (
    classify_user_text,
    extract_async_question_facts,
    is_question_record,
    question_fact,
    user_client_id,
)
from twicc.providers.codex.compute import CodexSessionCompute

SESSION_ID = "s"


# -- Record builders ----------------------------------------------------------------------------


def stored_user(text: str, *, client_id: str | None = None, plan: bool = False) -> dict:
    """A canonical ``event_msg`` / ``item_completed`` ``UserMessage`` line, as stored."""
    line = user(text)
    if client_id is not None:
        # Codex rollout files write ``client_id``.
        line["payload"]["item"]["client_id"] = client_id
    if plan:
        line["twiccPlanCommand"] = True
    return line


def question_record(item_id: str) -> dict:
    return question(item=item_id)


def _raw_user_response_item(text: str) -> dict:
    """The raw user ``response_item`` that Codex writes for an injected item."""
    return {
        "timestamp": "2026-10-05T09:12:05Z",
        "type": "response_item",
        "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]},
    }


def goal_set_record(objective: str) -> dict:
    """The goal continuation context that ``transform_inline`` rewrites into ``/goal <objective>``."""
    return _raw_user_response_item(
        f'<codex_internal_context source="goal">\n<objective>\n{objective}\n</objective>\n</codex_internal_context>'
    )


def goal_clear_record() -> dict:
    return _raw_user_response_item("/goal clear")


def compact_record() -> dict:
    return _raw_user_response_item("/compact")


def raw_user_with_context_and_manifest(text: str) -> dict:
    """A raw attachment send: the manifest part, then a ``<twicc:context>`` block before the text."""
    manifest = build_manifest(
        AttachmentManifest(
            SESSION_ID,
            Path(f"/home/u/.twicc/artifacts/{SESSION_ID}/attachments"),
            (ManifestEntry(1, "movie.mp4", "video", 1, 1, "file", "movie.mp4"),),
        )
    )
    context = build_context_block({"session_id": SESSION_ID})
    line = user("")
    line["payload"]["item"]["content"] = [
        {"type": "text", "text": manifest, "text_elements": []},
        {"type": "text", "text": f"{context}\n\n{text}", "text_elements": []},
    ]
    return line


def task_started() -> dict:
    return record("task_started")


def task_complete() -> dict:
    return record("task_complete")


def turn_aborted() -> dict:
    return record("turn_aborted", reason="interrupted")


def goal_updated() -> dict:
    return record("thread_goal_updated", goal={"id": "g1", "objective": "fix it", "status": "active"})


@pytest.fixture
def codex_compute():
    compute = CodexSessionCompute()
    # Batch mode: the per-session scan state starts empty, so no DB seed lookup runs.
    compute.begin_session_compute(SESSION_ID)
    return compute


# -- R0 classification --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,origin",
    [
        (":: message from session `x`\n\nhi", "agent"),
        (":: message via `x`\n\nhi", "agent"),
        (":: notice from TwiCC\n\nshell ended", "internal"),
        ("<twicc-resume>retry</twicc-resume>", "internal"),
        ('<codex_internal_context source="goal">x</codex_internal_context>', "internal"),
        ("/compact", "internal"),
        ("/plan", "internal"),
        ("/goal clear", "internal"),
        ("Retry the exact action I just approved.", "internal"),
        ("Message Type: x\nSender: y", "agent"),
        ("Message Type: x", "human"),
        ("plain reply", "human"),
        ("  plain reply  ", "human"),
    ],
)
def test_classify_user_text(text, origin):
    assert classify_user_text(stored_user(text)) == origin


def test_twicc_original_content_wins_over_text():
    line = stored_user("plain reply")
    line["twiccOriginalContent"] = {"type": "message", "role": "user"}
    assert classify_user_text(line) == "internal"


def test_plan_prefix_on_prompt_stays_human():
    assert classify_user_text(stored_user("/plan", plan=True)) == "human"
    assert classify_user_text(stored_user("/plan fix it", plan=True)) == "human"


@pytest.mark.parametrize(
    "text,origin",
    [
        ("/plan :: message from session `x`\n\nhi", "agent"),
        ("/plan :: notice from TwiCC\n\nshell ended", "internal"),
        # Two spaces: the notice check must see the text with its leading space removed.
        ("/plan  :: notice from TwiCC\n\nx", "internal"),
        ("/plan /goal clear", "internal"),
    ],
)
def test_plan_prefix_is_removed_before_the_header_checks(text, origin):
    assert classify_user_text(stored_user(text, plan=True)) == origin


@pytest.mark.parametrize("build", [lambda: goal_set_record("fix it"), goal_clear_record, compact_record])
def test_twicc_built_user_lines_are_internal(codex_compute, build):  # Review Focus 5
    raw = build()
    codex_compute.transform_inline(raw, session_id=SESSION_ID, line_num=7)
    assert isinstance(raw.get("twiccOriginalContent"), dict)
    [fact] = extract_async_question_facts(raw, line=7)
    assert fact.kind == "user_submission"
    assert fact.data["origin"] == "internal"
    assert "client_message_id" not in fact.data


@pytest.mark.parametrize(
    "text,origin",
    [(":: message from session `x`\n\nhi", "agent"), (":: notice from TwiCC\n\nshell ended", "internal")],
)
def test_header_after_context_block_and_manifest_is_agent(codex_compute, text, origin):  # design test 6
    raw = raw_user_with_context_and_manifest(text)
    # The raw text starts with the manifest: the header is not a prefix before the transform.
    assert classify_user_text(raw) == "human"
    codex_compute.transform_inline(raw, session_id=SESSION_ID, line_num=5)
    assert "twicc_attachments" in raw
    assert extract_async_question_facts(raw, line=5)[0].data["origin"] == origin


# -- Facts --------------------------------------------------------------------------------------


def test_user_fact_shape():
    [fact] = extract_async_question_facts(stored_user("plain reply", client_id="tw1-h-abc-r1"), line=4)
    assert fact.key == "user:u1"
    assert fact.kind == "user_submission"
    assert fact.at == "2026-10-05T09:12:03Z"
    assert fact.turn_id == "t2"
    assert fact.item_id == "u1"
    assert fact.line == 4
    assert fact.data == {"origin": "human", "source_item_id": "u1", "client_message_id": "tw1-h-abc-r1"}


def test_user_fact_has_no_successor_and_no_status():
    [fact] = extract_async_question_facts(stored_user("<twicc-resume>retry</twicc-resume>"), line=4)
    assert fact.data == {"origin": "internal", "source_item_id": "u1"}


def test_question_fact_shape():
    [fact] = extract_async_question_facts(question_record("q1"), line=2)
    assert fact == question_fact(question_record("q1"), at="2026-10-05T09:12:01Z", line=2)
    assert fact.key == "question:q1"
    assert fact.kind == "question"
    assert fact.turn_id == "t1"
    assert fact.data == {"questions": [{"index": 0, "title": "Keep the menu?", "options": ["Yes", "No"]}]}


def test_sdk_question_notification_gives_no_fact():  # F10: a TwiCC agent never records a question
    item = question_record("q1")["payload"]["item"]
    at = "2026-10-05T09:12:01Z"
    assert question_fact({"method": "item/completed", "params": {"item": item, "turnId": "t1"}}, at=at) is None
    assert question_fact(item, at=at) is None  # A bare item.
    assert question_fact({**question_record("q1"), "payload": {
        "type": "item_completed", "turn_id": "t1", "item": {**item, "type": "agentMessage"},
    }}, at=at) is None  # The SDK spelling.


def test_no_journal_facts():
    for line in (task_started(), task_complete(), turn_aborted(), goal_updated(), goal_set_record("fix it")):
        assert extract_async_question_facts(line, line=3) == []


def test_question_fact_reads_no_turn_end_and_no_user_line():
    at = "2026-10-05T09:12:01Z"
    assert question_fact(task_complete(), at=at) is None
    assert question_fact(stored_user("hi"), at=at) is None


def test_user_lines_flag_skips_user_records():
    assert extract_async_question_facts(stored_user("hi"), line=4, user_lines=False) == []
    assert extract_async_question_facts(question_record("q1"), line=4, user_lines=False)[0].kind == "question"


def test_record_without_timestamp_gives_no_fact():
    line = stored_user("hi")
    del line["timestamp"]
    assert extract_async_question_facts(line, line=4) == []


# -- Record readers -----------------------------------------------------------------------------


def test_user_client_id_reads_both_spellings():
    assert user_client_id(stored_user("hi", client_id="tw1-h-abc-r1")) == "tw1-h-abc-r1"
    line = stored_user("hi")
    line["payload"]["item"]["clientId"] = "c2"
    assert user_client_id(line) == "c2"
    assert user_client_id(stored_user("hi")) is None
    assert user_client_id(stored_user("hi", client_id="")) is None
    assert user_client_id(question_record("q1")) is None


def test_is_question_record():
    assert is_question_record(question_record("q1"))
    line = question_record("q1")
    line["payload"]["item"]["delivery"] = "sync"
    assert not is_question_record(line)
    assert not is_question_record(stored_user("hi"))
    assert not is_question_record(task_complete())
