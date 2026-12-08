"""Pure tests of the provider-neutral question answer records.

Spec: ``docs/plans/2026-11-18-timeline-question-answers-spec.md`` §5.
"""

from __future__ import annotations

import orjson
import pytest

from twicc.agent.states import PendingRequest
from twicc.providers.question_answers import (
    ASYNC_TOOL_NAME,
    WIDGET,
    Answerer,
    AnswerValue,
    answer_record,
    answers_from_values,
    elicitation_record,
    entry_payload,
    interrupted_record,
    is_recorded_question,
    recorded_questions,
    selections_from_ui,
    split_values,
)


AT = "2026-11-18T12:00:00+00:00"


def _pending(tool_name: str, tool_input, *, request_type: str = "ask_user_question",
             request_id: str = "req-1") -> PendingRequest:
    return PendingRequest(
        request_id=request_id,
        request_type=request_type,
        tool_name=tool_name,
        tool_input=tool_input,
        created_at=1_700_000_000.0,
    )


claude_pending = _pending("AskUserQuestion", {"questions": [
    {"header": "DB", "question": "Which database?", "multiSelect": False,
     "options": [{"label": "PostgreSQL", "description": "server"},
                 {"label": "SQLite", "description": "file"}]},
    {"header": "Cache", "question": "Which cache?", "multiSelect": False,
     "options": [{"label": "Redis", "description": ""},
                 {"label": "Memcached", "description": ""}]},
]})

multi_pending = _pending("AskUserQuestion", {"questions": [
    {"header": "Pick", "question": "Which ones?", "multiSelect": True,
     "options": [{"label": "A, B", "description": ""}, {"label": "C", "description": ""}]},
]})

secret_pending = _pending("toolRequestUserInput", {"questions": [
    {"id": "pin", "header": "PIN", "question": "Your PIN?", "isSecret": True,
     "isOther": True, "options": None},
]})

form_pending = _pending("elicitationForm", {
    "message": "Pick a target",
    "requestedSchema": {"type": "object", "properties": {
        "env": {"type": "string", "title": "Environment", "description": "Where to deploy",
                "enum": ["p", "s"], "enumNames": ["Prod", "Staging"]},
        "tags": {"type": "array", "items": {"enum": ["x", "y"]}},
        "mode": {"type": "string", "oneOf": [{"const": "a", "title": "Auto"}]},
        "confirm": {"type": "boolean"},
        "count": {"type": "integer"},
        "note": {"type": "string"},
    }},
})


# --- answer_record ------------------------------------------------------------


def test_claude_submit_records_options_and_free_text():
    record = answer_record(claude_pending, action="submit", answerer=WIDGET, at=AT,
                           answers={"1": AnswerValue(("PostgreSQL",)),
                                    "2": AnswerValue(text="none for now")})
    assert record["outcome"] == "answered" and record["tool_name"] == "AskUserQuestion"
    assert record["request_id"] == "req-1" and record["answered_at"] == AT
    assert record["message"] is None
    assert record["answerer"] == {"source": "widget", "session_id": None}
    assert [(q["id"], q["status"], q["options"], q["text"]) for q in record["questions"]] == [
        ("1", "answered", ["PostgreSQL"], None), ("2", "answered", [], "none for now")]
    assert [(q["header"], q["question"], q["description"], q["value"])
            for q in record["questions"]] == [
        ("DB", "Which database?", None, None), ("Cache", "Which cache?", None, None)]


def test_record_has_the_shared_key_order():
    record = answer_record(claude_pending, action="cancel", answers={}, answerer=WIDGET, at=AT)
    assert list(record) == ["request_id", "tool_name", "outcome", "answered_at",
                            "answerer", "message", "questions"]
    assert list(record["questions"][0]) == ["id", "header", "question", "description",
                                            "status", "options", "text", "value"]


def test_cli_answerer_keeps_the_calling_session():
    record = answer_record(claude_pending, action="submit", at=AT,
                           answers={"1": AnswerValue(("SQLite",)), "2": AnswerValue(("Redis",))},
                           answerer=Answerer("cli", "sess-42"))
    assert record["answerer"] == {"source": "cli", "session_id": "sess-42"}


def test_claude_partial_marks_the_rest_skipped():
    record = answer_record(claude_pending, action="partial",
                           answers={"1": AnswerValue(("SQLite",))}, answerer=WIDGET, at=AT)
    assert record["outcome"] == "partial"
    assert [q["status"] for q in record["questions"]] == ["answered", "skipped"]


def test_cancel_declines_every_question():
    record = answer_record(claude_pending, action="cancel",
                           answers={"1": AnswerValue(("SQLite",))}, answerer=WIDGET, at=AT)
    assert record["outcome"] == "declined"
    assert {q["status"] for q in record["questions"]} == {"skipped"}
    assert all(q["options"] == [] and q["text"] is None for q in record["questions"])


def test_a_submit_with_no_answer_is_declined():
    # Codex reads an empty answer map as a decline.
    record = answer_record(secret_pending, action="submit", answers={}, answerer=WIDGET, at=AT)
    assert record["outcome"] == "declined"


def test_multi_select_keeps_a_label_that_contains_a_comma():
    record = answer_record(multi_pending, action="submit",
                           answers={"1": AnswerValue(("A, B", "C"))}, answerer=WIDGET, at=AT)
    assert record["questions"][0]["options"] == ["A, B", "C"]


def test_a_secret_answer_keeps_no_value():
    record = answer_record(secret_pending, action="submit",
                           answers={"pin": AnswerValue(text="hunter2")}, answerer=WIDGET, at=AT)
    assert record["outcome"] == "answered"
    entry = record["questions"][0]
    assert entry["status"] == "secret"
    assert entry["options"] == [] and entry["text"] is None and entry["value"] is None
    assert b"hunter2" not in orjson.dumps(record)


def test_unknown_action_raises():
    with pytest.raises(ValueError):
        answer_record(claude_pending, action="accept", answers={}, answerer=WIDGET, at=AT)


# --- recorded_questions ---------------------------------------------------------


def test_recorded_questions_normalizes_claude_options():
    questions = recorded_questions(multi_pending)
    assert questions == [{
        "id": "1", "header": "Pick", "question": "Which ones?", "description": None,
        "options": [{"label": "A, B", "value": "A, B"}, {"label": "C", "value": "C"}],
        "multi_select": True, "secret": False, "kind": "choice",
    }]


def test_recorded_questions_keeps_codex_ids_and_secret_flag():
    question = recorded_questions(secret_pending)[0]
    assert question["id"] == "pin" and question["secret"] is True
    assert question["kind"] == "choice" and question["options"] == []


def test_recorded_questions_is_empty_out_of_scope():
    assert recorded_questions(_pending("Bash", {"command": "ls"}, request_type="tool_approval")) == []
    assert recorded_questions(_pending("toolRequestUserInput", {"questions": [
        {"id": "mcp_tool_call_approval_c1", "question": "Allow?"}]})) == []


def test_recorded_questions_classifies_form_fields():
    questions = recorded_questions(form_pending)
    assert [(q["id"], q["kind"], q["multi_select"]) for q in questions] == [
        ("env", "select", False), ("tags", "multiselect", True), ("mode", "select", False),
        ("confirm", "boolean", False), ("count", "number", False), ("note", "text", False)]
    env = questions[0]
    assert env["question"] == "Environment" and env["description"] == "Where to deploy"
    assert env["header"] == "" and env["secret"] is False
    assert env["options"] == [{"label": "Prod", "value": "p"}, {"label": "Staging", "value": "s"}]
    assert questions[1]["options"] == [{"label": "x", "value": "x"}, {"label": "y", "value": "y"}]
    assert questions[2]["options"] == [{"label": "Auto", "value": "a"}]
    # A field without a title uses its name.
    assert questions[5]["question"] == "note" and questions[5]["description"] is None


def test_form_skips_unsupported_and_optionless_fields():
    pending = _pending("elicitationForm", {"requestedSchema": {"properties": {
        "obj": {"type": "object"},
        "junk": True,
        "empty_enum": {"type": "string", "enum": []},
        "free_array": {"type": "array"},
        "bad_variants": {"type": "string", "oneOf": [{"const": 1}, "x"]},
        "partial_names": {"type": "string", "enum": ["a", "b"], "enumNames": ["Alpha"]},
        "any_of": {"type": "array", "items": {"anyOf": [{"const": "k"}]}},
        "kept": {"type": "number"},
    }}})
    questions = recorded_questions(pending)
    assert [q["id"] for q in questions] == ["partial_names", "any_of", "kept"]
    assert questions[0]["options"] == [{"label": "Alpha", "value": "a"},
                                       {"label": "b", "value": "b"}]
    assert questions[1]["options"] == [{"label": "k", "value": "k"}]


# --- split_values / entry_payload / selections_from_ui ---------------------------


def test_split_values_separates_labels_from_free_text():
    question = {"options": [{"label": "Yes", "value": "Yes"}]}
    assert split_values(question, ["Yes"]) == AnswerValue(("Yes",))
    assert split_values(question, ["maybe"]) == AnswerValue(text="maybe")
    assert split_values(question, [" "]) == AnswerValue()


def test_split_values_keeps_input_order_of_labels():
    question = {"options": [{"label": "A", "value": "A"}, {"label": "B", "value": "B"}]}
    assert split_values(question, ["B", "", "A"]) == AnswerValue(("B", "A"))


def test_answers_from_values_splits_each_asked_question():
    values = {"1": ["PostgreSQL"], "2": ["my own cache"], "9": ["unknown question"]}
    assert answers_from_values(claude_pending, values) == {
        "1": AnswerValue(("PostgreSQL",)), "2": AnswerValue(text="my own cache"),
    }


def test_answers_from_values_keeps_the_label_order_of_a_multi_select():
    # A label holding a comma stays one option: values are never joined then split.
    assert answers_from_values(multi_pending, {"1": ["C", "A, B"]}) == {"1": AnswerValue(("C", "A, B"))}


def test_answers_from_values_is_empty_for_a_non_recorded_request():
    approval = _pending("Bash", {"command": "ls"}, request_type="tool_approval")
    assert answers_from_values(approval, {"1": ["x"]}) == {}
    assert answers_from_values(claude_pending, {}) == {}


def test_selections_from_ui_drops_blank_values_like_split_values():
    selections = selections_from_ui({
        "1": {"options": ["", " ", "A"], "text": "  "},
        "2": {"options": [""], "text": "   "},
        "3": {"options": [], "text": "  keep me  "},
    })
    assert selections == {"1": AnswerValue(("A",)), "2": AnswerValue(),
                          "3": AnswerValue(text="  keep me  ")}
    question = {"options": [{"label": "A", "value": "A"}]}
    assert selections["2"] == split_values(question, ["", "   "])
    assert entry_payload({"id": "2"}, selections["2"])["status"] == "skipped"


def test_entry_payload_without_value_is_skipped():
    question = {"id": "0", "header": "", "question": "Why?"}
    for value in (None, AnswerValue()):
        entry = entry_payload(question, value)
        assert entry["status"] == "skipped" and entry["description"] is None
    assert entry_payload(question, AnswerValue(value=False))["status"] == "answered"


def test_selections_from_ui_rejects_any_other_shape():
    assert selections_from_ui({"1": {"options": ["A"], "text": None}}) == {"1": AnswerValue(("A",))}
    assert selections_from_ui({"1": {"options": [], "text": ""}}) == {"1": AnswerValue()}
    assert selections_from_ui({"1": {"options": [], "text": "x"}}) == {"1": AnswerValue(text="x")}
    for raw in (None, [], {"1": "A"}, {"1": {"options": "A", "text": None}},
                {1: {"options": [], "text": None}}, {"1": {"options": [1], "text": None}},
                {"1": {"options": [], "text": 3}}, {"1": {"text": None}}, {"1": {"options": []}}):
        assert selections_from_ui(raw) is None


# --- elicitation_record ------------------------------------------------------------


def test_elicitation_accept_maps_labels_and_values():
    record = elicitation_record(form_pending, {"action": "accept", "content": {
        "env": "s", "tags": ["x", "y"], "mode": "a", "confirm": False, "count": 3}}, at=AT)
    assert record["outcome"] == "partial" and record["message"] == "Pick a target"
    assert record["tool_name"] == "elicitationForm"
    assert record["answerer"] == {"source": "widget", "session_id": None}
    assert [(q["id"], q["status"], q["options"], q["text"], q["value"])
            for q in record["questions"]] == [
        ("env", "answered", ["Staging"], None, None), ("tags", "answered", ["x", "y"], None, None),
        ("mode", "answered", ["Auto"], None, None), ("confirm", "answered", [], None, False),
        ("count", "answered", [], None, 3), ("note", "skipped", [], None, None)]


def test_elicitation_accept_with_every_field_is_answered():
    record = elicitation_record(form_pending, {"action": "accept", "content": {
        "env": "zz", "tags": ["x"], "mode": "a", "confirm": True, "count": 1.5,
        "note": "hello"}}, at=AT)
    assert record["outcome"] == "answered"
    by_id = {q["id"]: q for q in record["questions"]}
    # An unknown select value keeps its text form.
    assert by_id["env"]["options"] == ["zz"]
    assert by_id["note"]["text"] == "hello" and by_id["count"]["value"] == 1.5


def test_elicitation_accept_without_content_is_partial():
    record = elicitation_record(form_pending, {"action": "accept"}, at=AT)
    assert record["outcome"] == "partial"
    assert {q["status"] for q in record["questions"]} == {"skipped"}


@pytest.mark.parametrize("action", ["decline", "cancel", "other", None])
def test_elicitation_decline_and_cancel_are_declined(action):
    record = elicitation_record(form_pending, {"action": action}, at=AT)
    assert record["outcome"] == "declined"
    assert {q["status"] for q in record["questions"]} == {"skipped"}


def test_elicitation_message_must_be_a_non_empty_string():
    for message in ("", 3, None):
        pending = _pending("elicitationForm", {"message": message, "requestedSchema": {}})
        assert elicitation_record(pending, {"action": "decline"}, at=AT)["message"] is None


# --- interrupted_record ---------------------------------------------------------------


def test_interrupted_record_has_no_answerer():
    record = interrupted_record(claude_pending, at=AT)
    assert record["outcome"] == "interrupted" and record["answerer"] is None
    assert record["answered_at"] == AT and {q["status"] for q in record["questions"]} == {"skipped"}
    assert record["message"] is None


def test_interrupted_elicitation_keeps_its_message():
    record = interrupted_record(form_pending, at=AT)
    assert record["message"] == "Pick a target" and len(record["questions"]) == 6


# --- is_recorded_question ----------------------------------------------------------------


@pytest.mark.parametrize("tool_name,request_type,question_id,expected", [
    ("AskUserQuestion", "ask_user_question", None, True),
    ("toolRequestUserInput", "ask_user_question", "q1", True),
    ("toolRequestUserInput", "ask_user_question", "mcp_tool_call_approval_c1", False),
    ("elicitationForm", "ask_user_question", None, True),
    ("elicitationUrl", "ask_user_question", None, False),
    ("planImplementation", "ask_user_question", None, False),
    ("AskUserQuestion", "tool_approval", None, False),
    ("elicitationForm", "tool_approval", None, False),
    ("Bash", "tool_approval", None, False),
])
def test_is_recorded_question(tool_name, request_type, question_id, expected):
    question = {"question": "Q?", "options": []}
    if question_id is not None:
        question["id"] = question_id
    pending = _pending(tool_name, {"questions": [question]}, request_type=request_type)
    assert is_recorded_question(pending) is expected


def test_async_tool_name():
    assert ASYNC_TOOL_NAME == "request_user_input_async"


# --- robustness -----------------------------------------------------------------------------


@pytest.mark.parametrize("tool_name", ["AskUserQuestion", "toolRequestUserInput", "elicitationForm"])
def test_a_malformed_tool_input_never_raises(tool_name):
    for tool_input in ({}, {"questions": "x"}, {"questions": [None, 3]},
                       {"questions": [{"id": 3, "header": 1, "question": ["q"],
                                       "options": [{"label": 2}, "x"]}]},
                       {"requestedSchema": {"properties": []}},
                       {"requestedSchema": "x"}, {"requestedSchema": {"properties": {"a": None}}},
                       None, "x"):
        pending = _pending(tool_name, tool_input)
        record = answer_record(pending, action="submit", answers={"1": AnswerValue(("A",))},
                               answerer=WIDGET, at=AT)
        assert isinstance(record, dict)
        assert isinstance(elicitation_record(pending, {"action": "accept", "content": "x"}, at=AT), dict)
        assert isinstance(interrupted_record(pending, at=AT), dict)
        for question in record["questions"]:
            assert isinstance(question["header"], str) and isinstance(question["question"], str)
