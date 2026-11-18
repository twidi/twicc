"""Provider-neutral records of how a question widget was answered.

A timeline row that closes a question (``awaiting_input.ended``, or the
``user_message.sent`` of an async batch) carries one **answer record** per
request or batch. This module builds those records from the live
``PendingRequest`` and from the answer the user gave. It is pure: no database,
no Django, no I/O, so the WebSocket handlers, the CLI service and the agent
drain all build the exact same shape.

What it never does:

- Store the value of a secret question: the entry says ``secret`` and nothing else.
- Guess: a caller without exact data writes no record at all.
- Raise on a malformed ``tool_input``: it is a third party's wire format, read
  inside the WebSocket consumer and the agent drain.

Spec: ``docs/plans/2026-11-18-timeline-question-answers-spec.md`` §5.
"""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import NamedTuple

from twicc.providers.pending_question import QUESTION_ACTIONS, is_answerable


#: ``tool_name`` of a Codex async question batch record. Not a pending request:
#: the batch is answered in the composer (see ``codex/async_questions.py``).
ASYNC_TOOL_NAME = "request_user_input_async"

_ELICITATION_FORM = "elicitationForm"
_CHOICE_KINDS = frozenset({"select", "multiselect"})


class Answerer(NamedTuple):
    """Who answered: the web ``widget``, or the ``cli`` service.

    ``session_id`` is the calling session of a CLI/MCP answer, when there is one.
    """

    source: str
    session_id: str | None = None


WIDGET = Answerer("widget")


class AnswerValue(NamedTuple):
    """The answer to one question, with selected options and free text kept apart."""

    options: tuple[str, ...] = ()
    text: str | None = None
    value: bool | int | float | None = None


def is_recorded_question(pending) -> bool:
    """Whether resolving this pending request writes an answer record."""
    return pending.request_type == "ask_user_question" and (
        is_answerable(pending) or pending.tool_name == _ELICITATION_FORM
    )


# --- question normalization -------------------------------------------------


def _text(value, default):
    """A text from ``tool_input`` only when it is a ``str``."""
    return value if isinstance(value, str) else default


def _js_truthy(value) -> bool:
    """JavaScript truthiness, so the form fields match the widget's ``||`` and ``&&``.

    An empty list or dict is truthy in JavaScript, falsy in Python.
    """
    if value is None or value is False or value == "":
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value != 0 and not math.isnan(value)
    return True


def _label(value) -> str:
    return value if isinstance(value, str) else str(value)


def _choice_question(question: dict) -> dict:
    """A normalized Claude/Codex question, in the record's own question shape."""
    labels = [
        option["label"] for option in question["options"]
        if isinstance(option["label"], str) and option["label"]
    ]
    return {
        "id": question["id"],
        "header": _text(question["header"], ""),
        "question": _text(question["question"], ""),
        "description": None,
        "options": [{"label": label, "value": label} for label in labels],
        "multi_select": question["multi_select"],
        "secret": question["secret"],
        "kind": "choice",
    }


def _classify(spec: dict) -> str:
    """Mirror of ``classify`` in ``ElicitationFormBody.vue``."""
    field_type = spec.get("type")
    if field_type == "boolean":
        return "boolean"
    if field_type in ("number", "integer"):
        return "number"
    if field_type == "array":
        return "multiselect"
    if field_type == "string" and (_js_truthy(spec.get("enum")) or _js_truthy(spec.get("oneOf"))):
        return "select"
    if field_type == "string":
        return "text"
    return "unsupported"


def _form_options(spec: dict) -> list[dict]:
    """Mirror of ``optionsFor`` in ``ElicitationFormBody.vue``: ``[{label, value}]``."""
    items = spec.get("items")
    if not isinstance(items, dict):
        items = {}
    if isinstance(items.get("enum"), list):
        return [{"label": _label(value), "value": value} for value in items["enum"]]
    if isinstance(spec.get("enum"), list):
        names = spec.get("enumNames")
        if not isinstance(names, list):
            names = []
        return [
            {
                "label": _label(names[index] if index < len(names) and _js_truthy(names[index])
                                else value),
                "value": value,
            }
            for index, value in enumerate(spec["enum"])
        ]
    variants = next(
        (v for v in (spec.get("oneOf"), items.get("anyOf"), items.get("oneOf")) if isinstance(v, list)),
        [],
    )
    return [
        {
            "label": _label(variant["title"] if _js_truthy(variant.get("title")) else variant["const"]),
            "value": variant["const"],
        }
        for variant in variants
        if isinstance(variant, dict) and isinstance(variant.get("const"), str)
    ]


def _form_questions(tool_input) -> list[dict]:
    """One question per form field the widget can submit, in schema order."""
    schema = tool_input.get("requestedSchema") if isinstance(tool_input, dict) else None
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return []
    questions = []
    for name, raw_spec in properties.items():
        spec = raw_spec if isinstance(raw_spec, dict) else {}
        kind = _classify(spec)
        if kind == "unsupported":
            continue
        options = _form_options(spec) if kind in _CHOICE_KINDS else []
        if kind in _CHOICE_KINDS and not options:
            # The widget downgrades it to ``unsupported`` and never submits it.
            continue
        title = spec.get("title")
        questions.append({
            "id": _label(name),
            "header": "",
            "question": title if isinstance(title, str) and title else _label(name),
            "description": _text(spec.get("description"), None),
            "options": options,
            "multi_select": kind == "multiselect",
            "secret": False,
            "kind": kind,
        })
    return questions


def recorded_questions(pending) -> list[dict]:
    """The questions of a recorded pending request, in the order the agent asked them.

    Each is ``{"id", "header", "question", "description", "options":
    [{"label", "value"}], "multi_select", "secret", "kind"}``. ``[]`` for a
    pending request that is not a recorded question.
    """
    if not is_recorded_question(pending):
        return []
    if pending.tool_name == _ELICITATION_FORM:
        return _form_questions(pending.tool_input)
    # Imported lazily: the agent code imports this light module, and the
    # provider modules sit on its side of the import graph (the Claude one also
    # loads the SDK). A module-level import would risk a cycle.
    if pending.tool_name == "AskUserQuestion":
        from twicc.providers.claude_code.pending_question import normalize_pending_request
    else:
        from twicc.providers.codex.pending_question import normalize_pending_request
    return [_choice_question(q) for q in normalize_pending_request(pending).get("questions", [])]


# --- entries and records ------------------------------------------------------


def split_values(question: dict, values: list[str]) -> AnswerValue:
    """Split raw answer strings into selected option labels and free text.

    A value equal to an option label is an option, in input order; any other
    non-empty value is the free text (the CLI validation and the widgets never
    send two). Empty or whitespace-only values are dropped.
    """
    labels = {
        option.get("label") for option in question.get("options") or []
        if isinstance(option, dict)
    }
    options: list[str] = []
    text = None
    for value in values:
        if not isinstance(value, str) or not value.strip():
            continue
        if value in labels:
            options.append(value)
        else:
            text = value
    return AnswerValue(tuple(options), text)


def answers_from_values(pending, values: Mapping[str, list[str]]) -> dict[str, AnswerValue]:
    """Split raw ``{question id: [value, …]}`` answers over the questions the agent asked.

    An id that names no asked question is left out; ``{}`` for a pending
    request that is not a recorded question.
    """
    return {
        question["id"]: split_values(question, values[question["id"]])
        for question in recorded_questions(pending)
        if question["id"] in values
    }


def _is_empty(value: AnswerValue | None) -> bool:
    return value is None or (not value.options and not value.text and value.value is None)


def entry_payload(question: dict, value: AnswerValue | None) -> dict:
    """One question entry of a record. A secret answer keeps no value."""
    if _is_empty(value):
        status = "skipped"
    elif question.get("secret"):
        status = "secret"
    else:
        status = "answered"
    answered = status == "answered"
    return {
        "id": question.get("id", ""),
        "header": question.get("header", ""),
        "question": question.get("question", ""),
        "description": question.get("description"),
        "status": status,
        "options": list(value.options) if answered else [],
        "text": value.text if answered else None,
        "value": value.value if answered else None,
    }


def answerer_payload(answerer: Answerer | None) -> dict | None:
    """The record's ``answerer``: ``{"source", "session_id"}``, or ``None`` (``interrupted``)."""
    if answerer is None:
        return None
    return {"source": answerer.source, "session_id": answerer.session_id}


def counted_outcome(entries: list[dict], *, none: str) -> str:
    """``answered`` when every entry has an answer, ``partial`` for some, else ``none``."""
    count = sum(1 for entry in entries if entry["status"] in ("answered", "secret"))
    if count == 0:
        # Also the zero-entry case: nothing was answered, so it is never ``answered``.
        return none
    return "answered" if count == len(entries) else "partial"


def _message(pending) -> str | None:
    """The form message of an elicitation, which carries the real question."""
    if pending.tool_name != _ELICITATION_FORM or not isinstance(pending.tool_input, dict):
        return None
    message = pending.tool_input.get("message")
    return message if isinstance(message, str) and message else None


def _record(pending, *, outcome: str, answerer: Answerer | None, at: str,
            entries: list[dict]) -> dict:
    return {
        "request_id": pending.request_id,
        "tool_name": pending.tool_name,
        "outcome": outcome,
        "answered_at": at,
        "answerer": answerer_payload(answerer),
        "message": _message(pending),
        "questions": entries,
    }


def answer_record(pending, *, action: str, answers: Mapping[str, AnswerValue],
                  answerer: Answerer, at: str) -> dict:
    """The record of an ``AskUserQuestion`` / ``toolRequestUserInput`` resolution.

    ``action`` is ``submit``, ``partial`` or ``cancel``; ``answers`` is keyed by
    the question ids of :func:`recorded_questions`. The outcome is counted from
    the answers, not read from the action: a ``submit`` with no answer is a
    decline (Codex reads an empty answer map as one).
    """
    if action not in QUESTION_ACTIONS:
        raise ValueError(f"unknown question action: {action!r}")
    questions = recorded_questions(pending)
    if action == "cancel":
        entries = [entry_payload(question, None) for question in questions]
        return _record(pending, outcome="declined", answerer=answerer, at=at, entries=entries)
    entries = [
        # An empty id names no question (an unreadable Claude entry).
        entry_payload(question, answers.get(question["id"]) if question["id"] else None)
        for question in questions
    ]
    return _record(pending, outcome=counted_outcome(entries, none="declined"),
                   answerer=answerer, at=at, entries=entries)


def selections_from_ui(raw) -> dict[str, AnswerValue] | None:
    """Validate the widget's ``{id: {"options": [str, …], "text": str | None}}``.

    Any other shape returns ``None``: the caller then writes no record rather
    than guess (a stale bundle sends no ``selections`` at all).
    """
    if not isinstance(raw, dict):
        return None
    selections: dict[str, AnswerValue] = {}
    for question_id, entry in raw.items():
        if not isinstance(question_id, str) or not isinstance(entry, dict):
            return None
        if "options" not in entry or "text" not in entry:
            return None
        options, text = entry["options"], entry["text"]
        if not isinstance(options, list) or not all(isinstance(o, str) for o in options):
            return None
        if text is not None and not isinstance(text, str):
            return None
        # Blank values are dropped, like :func:`split_values` does for the CLI,
        # so both paths mark a blank answer ``skipped``. Kept text is not stripped.
        selections[question_id] = AnswerValue(
            tuple(option for option in options if option.strip()),
            text if text is not None and text.strip() else None,
        )
    return selections


def _same(left, right) -> bool:
    """JSON equality that keeps ``True`` apart from ``1``."""
    return left == right and isinstance(left, bool) == isinstance(right, bool)


def _option_label(question: dict, value) -> str:
    for option in question["options"]:
        if _same(option["value"], value):
            return option["label"]
    return _label(value)


def _form_value(question: dict, value) -> AnswerValue | None:
    """The answer of one form field, from the value the widget submitted."""
    kind = question["kind"]
    if kind == "select" and value is not None:
        return AnswerValue((_option_label(question, value),))
    if kind == "multiselect" and isinstance(value, list) and value:
        return AnswerValue(tuple(_option_label(question, v) for v in value))
    if kind == "text" and isinstance(value, str) and value:
        return AnswerValue(text=value)
    if kind == "boolean" and isinstance(value, bool):
        return AnswerValue(value=value)
    if kind == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
        return AnswerValue(value=value)
    return None


def elicitation_record(pending, response: dict, *, at: str) -> dict:
    """The record of an ``elicitationForm`` resolution, from its wire response.

    ``accept`` is ``answered`` when every field has a value, else ``partial``
    (never ``declined``); ``decline``, ``cancel`` or anything else is ``declined``.
    """
    questions = recorded_questions(pending)
    if not isinstance(response, dict) or response.get("action") != "accept":
        entries = [entry_payload(question, None) for question in questions]
        return _record(pending, outcome="declined", answerer=WIDGET, at=at, entries=entries)
    content = response.get("content") or {}
    if not isinstance(content, dict):
        content = {}
    entries = [entry_payload(question, _form_value(question, content.get(question["id"])))
               for question in questions]
    outcome = "partial" if any(entry["status"] == "skipped" for entry in entries) else "answered"
    return _record(pending, outcome=outcome, answerer=WIDGET, at=at, entries=entries)


def interrupted_record(pending, *, at: str) -> dict:
    """The record of a question that ended with no decision (process stop, interrupt)."""
    entries = [entry_payload(question, None) for question in recorded_questions(pending)]
    return _record(pending, outcome="interrupted", answerer=None, at=at, entries=entries)
