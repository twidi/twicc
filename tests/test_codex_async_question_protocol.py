"""Protocol tests: normalization, source chronology on the schema-2 rules, and send validation.

The source chronology tests run the pure rules (``question_rules``) on source facts and structured sends.
The tests that replay source lines in every arrival order run the service on stored rows (R1 scan).
"""

from copy import deepcopy
from itertools import permutations

import orjson
import pytest

from tests.async_question_helpers import (
    AT,
    AT2,
    FIXED_AT,
    Q_AT,
    SEC,
    cid,
    goal_line,
    question,
    ready,
    send,
    state_with,
    store_rows,
    tombstone,
    turn_end_line,
    user,
    user_line,
    user_row,
)
from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.core.services.async_questions import apply_source_facts
from twicc.core.services.question_live_set import committed_state
from twicc.providers.codex.async_questions import (
    AsyncQuestion,
    QuestionFact,
    build_question_boundary,
    extract_async_question_facts,
    format_question_answers,
    normalize_questions,
    question_fact,
    validate_question_answers,
)
from twicc.providers.codex.client_ids import build_client_id
from twicc.providers.codex.question_rules import (
    Submission,
    apply_dismissal,
    apply_group,
    apply_submission,
    new_state,
    relevant_facts,
    snapshot_of,
)


def at(second):
    return f"2026-10-05T09:12:{second:02d}Z"


def statuses(state: dict) -> dict[str, str]:
    return {item_id: batch["status"] for item_id, batch in state["batches"].items()}


def test_boundary_holds_batches_and_admission_chronology_only():
    assert build_question_boundary(new_state(1), at=at(4)) == {
        "at": at(4),
        "line": None,
        "batch_ids": [],
        "excluded_batch_ids": [],
    }


def test_a_boundary_does_not_grow_with_the_session_history():
    """Each boundary once listed every settled turn: the state grew with turns x submissions."""
    short = new_state(1)
    long = state_with(*(tombstone(f"q{index}", "sent", f"r{index}") for index in range(1, 40)))
    assert build_question_boundary(long, at=at(9)) == build_question_boundary(short, at=at(9))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, []),
        ({"title": "Wrong container"}, []),
        ([None, {"title": " "}, {"title": 7}, {"title": "Question"}], [AsyncQuestion(3, "Question", [])]),
        (
            [{"title": " Quelle option ? ", "options": ["Oui", None, "", " ", "Oui", 3, "Non"]}],
            [AsyncQuestion(0, " Quelle option ? ", ["Oui", "Non"])],
        ),
        ([{"title": "Free text", "options": "bad"}], [AsyncQuestion(0, "Free text", [])]),
    ],
)
def test_normalization_preserves_source_indexes_and_valid_labels(raw, expected):
    assert normalize_questions(raw) == expected


@pytest.mark.parametrize(
    ("item_id", "second", "line", "title", "options"),
    [
        (
            "call_ttjW3C3wndpxnPwKZ5J55uGd",
            6,
            5674,
            "Should clicking a process state open its session?",
            ["Yes, open the session", "No, show its state only"],
        ),
        (
            "second-observed-question",
            55,
            5707,
            "Should the tooltip retain the session action menu?",
            ["Yes, retain the menu.", "No, remove the menu."],
        ),
    ],
)
def test_canonical_message_opens_one_batch_keyed_by_its_item_id(item_id, second, line, title, options):
    item = {
        "type": "AgentMessage",
        "id": item_id,
        "delivery": "async",
        "phase": "final_answer",
        "text": title,
        "content": [{"type": "Text", "text": title}],
        "questions": [{"title": title, "options": options}],
    }
    canonical = question_fact(
        {
            "type": "event_msg",
            "payload": {"type": "item_completed", "turn_id": "t1", "thread_id": "session", "item": item},
        },
        source="jsonl",
        at=at(second),
        line=line,
    )
    assert canonical.key == f"question:{item_id}"
    state = apply_group(new_state(1), [canonical, canonical]).state
    assert list(state["batches"]) == [item_id]
    assert state["batches"][item_id]["line"] == line
    assert state["batches"][item_id]["questions"] == [{"index": 0, "title": title, "options": options}]
    assert state["batches"][item_id]["status"] == "ready"
    assert apply_group(state, [canonical]).state is state
    assert orjson.loads(orjson.dumps(state)) == state


@pytest.mark.parametrize(
    "item",
    [
        {"type": "agentMessage", "id": "q", "text": "A question?"},
        {"type": "agentMessage", "id": "q", "delivery": "sync", "questions": [{"title": "Q"}]},
        {"type": "agentMessage", "id": "", "delivery": "async", "questions": [{"title": "Q"}]},
        {"type": "CommandExecution", "id": "q", "delivery": "async", "questions": [{"title": "Q"}]},
        {"type": "agentMessage", "id": "q", "delivery": "async", "questions": [None]},
    ],
)
def test_non_question_items_are_ignored(item):
    assert question_fact({"method": "item/completed", "params": {"item": item}}, source="sdk", at=at(1)) is None


def test_started_sdk_and_non_completed_canonical_items_are_ignored():
    item = {"type": "agentMessage", "id": "q", "delivery": "async", "questions": [{"title": "Q"}]}
    assert question_fact({"method": "item/started", "params": {"item": item}}, source="sdk", at=at(1)) is None
    assert (
        question_fact(
            {"type": "event_msg", "payload": {"type": "item_started", "item": item}}, source="jsonl", at=at(1)
        )
        is None
    )


# -- Source lines in every arrival order (service on stored rows, R1 scan) -----------------------

SID = "protocol-session"


@pytest.fixture
def codex_session():
    project = Project.objects.create(id="protocol-project", directory="/test/protocol")
    return Session.objects.create(id=SID, project=project, provider=Provider.CODEX, file_path="protocol.jsonl")


def replay(arrival: list) -> dict:
    """Apply each source line as its own group, in ``arrival`` order, and return the committed state.

    A question is a ``QuestionFact``; a user line is a ``user_row``, stored before its group, as a live slice
    stores its rows. Each group reads the stored user lines up to the last line arrived so far.
    """
    last_line = 0
    for entry in arrival:
        if isinstance(entry, QuestionFact):
            fact = entry
        else:
            store_rows(SID, [entry])
            [fact] = extract_async_question_facts(orjson.loads(entry["content"]), line=entry["line_num"])
        last_line = max(last_line, fact.line)
        apply_source_facts(SID, [fact], group_lines=(fact.line, fact.line), last_line=last_line)
    return committed_state(SID)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("arrival", list(permutations(range(2))))
def test_human_line_retires_the_older_question_in_any_arrival_order(codex_session, arrival):
    lines = [question("q1", line=1), user_row(3, "Steer the answer")]
    state = replay([lines[index] for index in arrival])
    assert state["batches"]["q1"]["status"] == "sent"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("arrival", list(permutations(range(2))))
def test_late_question_after_human_reply_stays_sent(codex_session, arrival):
    lines = [question("q1", line=1), user_row(3, "Reply", client_id=cid("r1"))]
    state = replay([lines[index] for index in arrival])
    assert state["batches"]["q1"] == tombstone("q1", "sent", "r1")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("arrival", list(permutations(range(3))))
def test_human_reply_retires_every_prior_question_in_any_arrival_order(codex_session, arrival):
    lines = [
        question("q1", line=1),
        question("q2", line=4, at=Q_AT + SEC)._replace(turn_id="t2"),
        user_row(5, "Reply"),
    ]
    state = replay([lines[index] for index in arrival])
    assert statuses(state) == {"q1": "sent", "q2": "sent"}


# -- Source chronology on the schema-2 rules -----------------------------------------------------


def test_rollout_lines_override_conflicting_timestamps():
    state = apply_group(new_state(1), [question("q1", line=10, at=AT2), user("u1", line=12, at=Q_AT)]).state
    assert state["batches"]["q1"]["status"] == "sent"


def test_a_later_human_line_resolves_the_question_in_its_own_group():
    state = apply_group(new_state(1), [question("q1", line=10, at=AT2)]).state
    state = apply_group(state, [user("u1", line=12, at=Q_AT)]).state
    assert state["batches"]["q1"]["status"] == "sent"


@pytest.mark.parametrize(
    "record",
    [
        turn_end_line(),
        {"timestamp": AT.isoformat(), "type": "event_msg",
         "payload": {"type": "turn_aborted", "turn_id": "t1", "reason": "interrupted"}},
        goal_line(),
    ],
    ids=["completed", "interrupted", "goal"],
)
def test_turn_lines_give_no_fact_and_leave_the_question_ready(record):
    assert extract_async_question_facts(record, line=11) == []
    state = apply_group(new_state(1), [question("q1", line=10)]).state
    assert state["batches"]["q1"]["status"] == "ready"


def test_question_stays_ready_while_no_group_brings_a_submission():
    state = apply_group(new_state(1), [question("q1", line=10)]).state
    result = apply_group(state, [])
    assert result.state is state and not result.changed
    assert state["batches"]["q1"]["status"] == "ready"


@pytest.mark.parametrize("one_group", [True, False])
def test_questions_of_later_turns_leave_earlier_questions_ready(one_group):
    facts = [question("q1", line=10), question("q2", line=14, at=AT)._replace(turn_id="t2")]
    groups = [facts] if one_group else [[fact] for fact in facts]
    state = new_state(1)
    for group in groups:
        state = apply_group(state, group).state
    assert statuses(state) == {"q1": "ready", "q2": "ready"}


def test_internal_continuation_line_keeps_questions_ready():
    [continuation] = extract_async_question_facts(
        user_line('<codex_internal_context source="goal">Continue the goal.</codex_internal_context>'), line=13
    )
    assert continuation.data["origin"] == "internal"
    state = apply_group(new_state(1), [question("q1", line=10), continuation]).state
    assert statuses(state) == {"q1": "ready"}
    state = apply_group(state, [question("q2", line=14, at=AT)]).state
    assert statuses(state) == {"q1": "ready", "q2": "ready"}


@pytest.mark.parametrize("origin", ["agent", "internal"])
@pytest.mark.parametrize("by_client_id", [False, True], ids=["text", "client-id"])
def test_nonhuman_submissions_do_not_retire_questions(origin, by_client_id):
    if by_client_id:  # The client id wins over a text that reads as human.
        line = user("u1", line=12, origin="human", client_id=build_client_id(origin, FIXED_AT, "r1"))
    else:
        line = user("u1", line=12, origin=origin)
    state = apply_group(state_with(ready("q1", line=10)), [line]).state
    assert state["batches"]["q1"]["status"] == "ready"


@pytest.mark.parametrize("status", ["prepared", "rejected", "uncertain"])
def test_unaccepted_submissions_do_not_retire_questions(status):
    """Only an accepted structured send resolves a new batch (R1 (a)); q2 is before its admission."""
    state = state_with(ready("q1", line=10), send("r1", status=status, batch_ids=["q1"]))
    state = apply_group(state, [question("q2", line=12)]).state
    assert statuses(state) == {"q1": "ready", "q2": "ready"}


def test_prepared_submission_preserves_boundary_when_delivery_is_accepted():
    prepared = send("r1", status="prepared", batch_ids=["q1"])
    state = apply_group(state_with(ready("q1", line=10), prepared), [question("q2", line=15, at=AT)]).state
    assert statuses(state) == {"q1": "ready", "q2": "ready"}
    line = user("u-r1", line=20, at=AT2, client_id=cid("r1"))
    state = apply_group(state, [line]).state
    assert state["batches"]["q1"] == tombstone("q1", "sent", "r1")
    assert state["batches"]["q2"]["status"] == "ready"
    assert state["sends"]["r1"] == {**prepared, "status": "accepted"}
    assert apply_group(state, [line]).state is state


def test_known_ready_batch_retires_but_future_question_stays():
    accepted = send("r1", status="accepted", batch_ids=["q1"])
    state = state_with(ready("q1", line=10), accepted)
    state = apply_submission(state, Submission("r1", accepted["boundary"], True)).state
    state = apply_group(state, [question("q1", line=10), question("q2", line=12, at=AT)]).state
    assert statuses(state) == {"q1": "sent", "q2": "ready"}


def test_source_user_links_to_native_client_id_without_a_second_boundary():
    uncertain = send("r1", status="uncertain")
    [line] = extract_async_question_facts(user_line("Reply", client_id=cid("r1")), line=20)
    result = apply_group(state_with(ready("q1", line=10), uncertain), [line])
    assert result.resolutions == {"q1": {"status": "sent", "request_id": "r1"}}
    assert result.state["sends"]["r1"] == {**uncertain, "status": "accepted"}


def test_source_proof_accepts_uncertain_send_but_preserves_live_agent_origin():
    human = apply_group(
        state_with(ready("q1", line=10), send("r1", status="uncertain")),
        [user("u1", line=20, client_id=cid("r1"))],
    ).state
    agent = apply_group(
        state_with(ready("q1", line=10)),
        [user("u1", line=20, client_id=build_client_id("agent", FIXED_AT, "r1"))],
    ).state
    assert human["batches"]["q1"]["status"] == "sent"
    assert agent["batches"]["q1"]["status"] == "ready"


def test_unlinked_outside_line_answers_during_uncertain_delivery():  # D5
    state = state_with(ready("q1", line=10), send("r1", status="uncertain", batch_ids=["q1"]))
    line = user("u9", line=12, origin="human")
    assert relevant_facts(state, [line]) == [line]
    assert apply_group(state, [line]).resolutions["q1"]["request_id"] is None


def test_repeated_question_text_has_distinct_batches_and_dismiss_survives_merge():
    state = apply_group(new_state(1), [question("q1"), question("q2", at=AT)]).state
    assert state["batches"]["q1"]["questions"] == state["batches"]["q2"]["questions"]
    state = apply_dismissal(state, "q1", "d1").state
    state = apply_group(state, [question("q1", line=10), question("q2", line=11, at=AT)]).state
    assert list(state["batches"]) == ["q1", "q2"]
    assert state["batches"]["q1"] == tombstone("q1", "dismissed", "d1")
    assert state["batches"]["q2"]["status"] == "ready"


def test_rules_do_not_mutate_inputs_and_the_client_id_origin_survives_recompute():
    state = state_with(ready("q1", line=10), send("r1", status="accepted", batch_ids=["q1"]))
    agent = user("u1", line=30, origin="human", client_id=build_client_id("agent", FIXED_AT, "r2"))
    human = user("u2", line=31)
    before, facts_before = deepcopy(state), deepcopy([agent, human])
    assert apply_group(state, [agent]).state["batches"]["q1"]["status"] == "ready"
    assert apply_group(state, [human]).state["batches"]["q1"]["status"] == "sent"
    assert apply_submission(state, Submission("r1", state["sends"]["r1"]["boundary"], True)).changed
    assert apply_dismissal(state, "q1", "d1").changed
    assert state == before
    assert [agent, human] == facts_before


def ready_snapshot():
    return {
        "revision": 3,
        "batches": [
            {
                "item_id": "q1",
                "status": "ready",
                "questions": [
                    {"index": 2, "title": "Keep the menu?", "options": ["Yes", "No"]},
                    {"index": 4, "title": "Details?", "options": []},
                ],
            }
        ],
        "resolutions": {},
        "widget_enabled": True,
    }


def response(answers=None, **data):
    return {"revision": 1, "batch_ids": ["q1"], "answers": answers or [], **data}


def test_optional_answers_accept_newer_snapshot_and_preserve_source_text():
    answers = [
        {"item_id": "q1", "index": 2, "kind": "option", "value": "Yes"},
        {"item_id": "q1", "index": 4, "kind": "other", "value": " Keep this text. "},
    ]
    assert validate_question_answers(ready_snapshot(), response(answers)) == answers
    assert validate_question_answers(ready_snapshot(), None) == []
    assert validate_question_answers(ready_snapshot(), response()) == []
    assert (
        validate_question_answers(
            ready_snapshot(), response([{"item_id": "q1", "index": 4, "kind": "other", "value": "  "}])
        )
        == []
    )


@pytest.mark.parametrize(
    "answer",
    [
        {"item_id": "q2", "index": 2, "kind": "option", "value": "Yes"},
        {"item_id": "q1", "index": 0, "kind": "option", "value": "Yes"},
        {"item_id": "q1", "index": True, "kind": "option", "value": "Yes"},
        {"item_id": "q1", "index": 2, "kind": "option", "value": "Invalid"},
        {"item_id": "q1", "index": 4, "kind": "option", "value": "No option"},
        {"item_id": "q1", "index": 2, "kind": "invalid", "value": "Yes"},
        {"item_id": "q1", "index": 2, "kind": "other", "value": None},
    ],
)
def test_invalid_answer_identity_or_option_has_stable_error(answer):
    with pytest.raises(ValueError, match="^async_questions_invalid$"):
        validate_question_answers(ready_snapshot(), response([answer]))


@pytest.mark.parametrize("batch_ids", [["missing"], ["q1", "q1"]])
def test_invalid_or_missing_batch_references_are_rejected(batch_ids):
    with pytest.raises(ValueError, match="^async_questions_(stale|invalid)$"):
        validate_question_answers(ready_snapshot(), response(batch_ids=batch_ids))


@pytest.mark.parametrize("status", ["collecting", "sent", "dismissed"])
def test_nonready_batch_is_stale(status):
    snapshot = ready_snapshot()
    snapshot["batches"][0]["status"] = status
    with pytest.raises(ValueError, match="^async_questions_stale$"):
        validate_question_answers(snapshot, response())


def test_resolved_batch_without_active_snapshot_is_stale():
    snapshot = ready_snapshot()
    snapshot["batches"] = []
    snapshot["resolutions"] = {"q1": {"status": "sent", "request_id": "other"}}
    with pytest.raises(ValueError, match="^async_questions_stale$"):
        validate_question_answers(snapshot, response())


def test_duplicate_answer_is_invalid():
    answer = {"item_id": "q1", "index": 2, "kind": "option", "value": "Yes"}
    with pytest.raises(ValueError, match="^async_questions_invalid$"):
        validate_question_answers(ready_snapshot(), response([answer, answer]))


def test_formatter_matches_spec_and_orders_answers_by_source():
    batches = [
        {"item_id": "q2", "at": at(2), "questions": [{"index": 0, "title": "Quelle limite ?", "options": []}]},
        {
            "item_id": "q1",
            "at": at(1),
            "questions": [
                {
                    "index": 2,
                    "title": "Should the tooltip retain the session action menu?",
                    "options": ["Yes, retain the menu."],
                },
                {"index": 4, "title": "Unanswered", "options": []},
            ],
        },
    ]
    answers = [
        {"item_id": "q2", "index": 0, "kind": "other", "value": "24rem, merci."},
        {"item_id": "q1", "index": 2, "kind": "option", "value": "Yes, retain the menu."},
    ]
    assert format_question_answers(batches, answers, "Limit the tooltip width to 24rem.") == (
        "::: Answers to your questions\n\n"
        "**Question:** Should the tooltip retain the session action menu?\n\n**Answer:** Yes, retain the menu.\n\n"
        "**Question:** Quelle limite ?\n\n**Answer:** 24rem, merci.\n\n"
        ":::\n\nLimit the tooltip width to 24rem."
    )


@pytest.mark.parametrize(
    ("answers", "text", "expected"),
    [
        ([], "Ordinary text", "Ordinary text"),
        ([], "", ""),
        (
            [{"item_id": "q1", "index": 2, "kind": "option", "value": "Yes"}],
            "",
            "::: Answers to your questions\n\n**Question:** Keep the menu?\n\n**Answer:** Yes\n\n:::",
        ),
        ([{"item_id": "q1", "index": 4, "kind": "other", "value": " "}], "Text", "Text"),
    ],
)
def test_formatter_omits_empty_sections(answers, text, expected):
    assert format_question_answers(ready_snapshot()["batches"], answers, text) == expected


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_formatter_preserves_content_and_uses_a_safe_colon_marker(newline):
    title = f"Choose?{newline}:::{newline}Keep this question"
    value = f"  First{newline}   :::::  {newline}Last  "
    batches = [{"item_id": "q1", "questions": [{"index": 2, "title": title}]}]
    answers = [{"item_id": "q1", "index": 2, "value": value}]
    assert format_question_answers(batches, answers, "  Free text\n:::::::  ") == (
        f":::::: Answers to your questions\n\n**Question:** {title}\n\n**Answer:** {value}"
        "\n\n::::::\n\n  Free text\n:::::::  "
    )


@pytest.mark.parametrize("separator", [" ", " "])
def test_formatter_does_not_treat_unicode_separators_as_markdown_line_endings(separator):
    title = f"Choose?{separator}:::::"
    value = f"First{separator}:::"
    batches = [{"item_id": "q1", "questions": [{"index": 2, "title": title}]}]
    answers = [{"item_id": "q1", "index": 2, "value": value}]
    assert format_question_answers(batches, answers, "") == (
        f"::: Answers to your questions\n\n**Question:** {title}\n\n**Answer:** {value}\n\n:::"
    )


def test_repeated_question_group_changes_nothing():
    facts = [question("q1", line=10), question("q2", line=14, at=AT)._replace(turn_id="t2")]
    first = apply_group(new_state(1), facts)
    again = apply_group(first.state, facts)
    assert again.state is first.state and not again.changed
    assert statuses(first.state) == {"q1": "ready", "q2": "ready"}


def test_repeated_historical_provenance_does_not_overwrite_live_origin():
    state = state_with(ready("q1", line=10))
    historical = user("u1", line=30, origin="human", client_id=build_client_id("agent", FIXED_AT, "r1"))
    for _ in range(2):
        state = apply_group(state, [historical]).state
    assert state["batches"]["q1"]["status"] == "ready"


def test_accepted_known_ready_membership_survives_new_source_evidence():
    """q1 moves after the admission (a rollout replay): its ``batch_ids`` membership still resolves it."""
    accepted = send("r1", status="accepted", batch_ids=["q1"])
    state = apply_group(state_with(ready("q1", line=10), accepted), [question("q1", line=10, at=AT2)]).state
    assert state["batches"]["q1"]["at"] == AT2.isoformat()
    state = apply_submission(state, Submission("r1", accepted["boundary"], True)).state
    assert state["batches"]["q1"] == tombstone("q1", "sent", "r1")


@pytest.mark.parametrize(
    "malformed",
    [
        [],
        {"batch_ids": "q1", "answers": []},
        {"batch_ids": [None], "answers": []},
        {"batch_ids": ["q1"], "answers": [None]},
        {"batch_ids": ["q1"], "answers": [{"item_id": "q1", "index": 2, "kind": [], "value": "Yes"}]},
    ],
)
def test_malformed_responses_use_invalid_error_code(malformed):
    with pytest.raises(ValueError, match="^async_questions_invalid$"):
        validate_question_answers(ready_snapshot(), malformed)


def test_late_older_question_resolves_by_an_earlier_accepted_send():  # R1 (a)
    state = apply_group(state_with(send("r1", status="accepted")), [question("q2", line=4)]).state
    assert state["batches"]["q2"] == tombstone("q2", "sent", "r1")


@pytest.mark.parametrize("arrival", list(permutations(range(3))))
def test_rollout_batches_have_deterministic_source_order(arrival):
    facts = [question("q1", line=10, at=AT2), question("q2", line=11, at=AT), question("q3", line=12, at=Q_AT)]
    one_group = apply_group(new_state(1), [facts[index] for index in arrival]).state
    groups = new_state(1)
    for index in arrival:
        groups = apply_group(groups, [facts[index]]).state
    for state in (one_group, groups):
        assert [batch["item_id"] for batch in snapshot_of(state, widget_enabled=None)["batches"]] == ["q1", "q2", "q3"]


def test_completed_question_is_ready_before_any_submission():
    state = apply_group(new_state(1), [question("q1", line=1)]).state
    assert state["batches"]["q1"]["status"] == "ready"
    boundary = build_question_boundary(state, at=at(2))
    assert boundary["batch_ids"] == ["q1"]


def test_admission_retires_late_older_active_question_but_preserves_later_question():  # R1 (a)
    admission = build_question_boundary(new_state(1), at=FIXED_AT.isoformat())
    state = state_with({**send("r1", status="accepted"), "boundary": admission})
    state = apply_group(state, [question("q1", line=1), question("q2", line=2, at=AT)]).state
    assert statuses(state) == {"q1": "sent", "q2": "ready"}
