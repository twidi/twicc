"""Pure async-question protocol: source facts, chronology, answer validation and formatting.

A stored rollout line gives at most one ``QuestionFact`` (a question, or a user line with its
origin and client id). Facts remain JSON-compatible so compute processes can return them without
writing session state. A submission boundary contains ``at``, optional canonical ``line``, and
immutable ``batch_ids`` / ``excluded_batch_ids``. The rules that turn facts into the schema-2
state live in ``question_rules.py``.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import NamedTuple

from twicc.cli._drop_request.sender_header import SHELL_NOTICE_HEADER, has_sender_header
from twicc.core.ui_messages import UiMessageError
from twicc.providers.question_answers import (
    ASYNC_TOOL_NAME,
    WIDGET,
    AnswerValue,
    answerer_payload,
    counted_outcome,
    entry_payload,
)

from .canonical import completed_item, user_message_text


class AsyncQuestion(NamedTuple):
    index: int
    title: str
    options: list[str]


class QuestionFact(NamedTuple):
    key: str
    kind: str
    at: str
    turn_id: str | None
    item_id: str | None
    line: int | None
    data: dict


def _identifier(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def normalize_questions(raw: object) -> list[AsyncQuestion]:
    """Keep original question indexes and source text; discard invalid entries."""
    if not isinstance(raw, list):
        return []
    questions = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict) or _identifier(entry.get("title")) is None:
            continue
        options = []
        raw_options = entry.get("options")
        if isinstance(raw_options, list):
            for option in raw_options:
                if _identifier(option) is not None and option not in options:
                    options.append(option)
        questions.append(AsyncQuestion(index, entry["title"], options))
    return questions


# Text markers of the internal user lines that carry no ``twiccOriginalContent``.
_INTERNAL_PREFIXES = ("<twicc-resume>", '<codex_internal_context source="goal">')
_INTERNAL_TEXTS = frozenset({"/compact", "/plan", "/goal clear", "Retry the exact action I just approved."})
_PLAN_PREFIX = "/plan"


def _notification_item(record: dict) -> tuple[dict | None, dict | None]:
    """The ``(item, payload)`` of a completed item: SDK notification, rollout line, or bare item."""
    if "method" in record:
        payload = record.get("params")
        if record["method"] != "item/completed" or not isinstance(payload, dict):
            return None, None
    elif record.get("type") == "event_msg":
        payload = record.get("payload")
        if not isinstance(payload, dict) or payload.get("type") != "item_completed":
            return None, None
    else:
        return record, record
    item = payload.get("item")
    return (item, payload) if isinstance(item, dict) else (None, None)


def question_fact(record: dict, *, source: str, at: str, line: int | None = None) -> QuestionFact | None:
    """Normalize a completed SDK or canonical async question; anything else gives ``None``.

    A raw SDK item is accepted when its caller already establishes completion.
    SDK notifications must explicitly be ``item/completed``.
    """
    if not isinstance(record, dict):
        return None
    item, payload = _notification_item(record)
    if item is None or item.get("type") not in {"AgentMessage", "agentMessage"} or item.get("delivery") != "async":
        return None
    item_id = _identifier(item.get("id"))
    if item_id is None:
        return None
    questions = normalize_questions(item.get("questions"))
    if not questions:
        return None
    turn_id = _identifier(payload.get("turn_id")) or _identifier(payload.get("turnId"))
    return QuestionFact(
        f"question:{item_id}",
        "question",
        at,
        turn_id,
        item_id,
        line,
        {"source": source, "questions": [question._asdict() for question in questions]},
    )


def is_question_record(record: dict) -> bool:
    """Tell whether a stored rollout line is an async question (``AgentMessage`` with ``delivery == "async"``)."""
    item = completed_item(record)
    return item is not None and item.get("type") == "AgentMessage" and item.get("delivery") == "async"


def _user_item(record: dict) -> dict | None:
    item = completed_item(record)
    return item if item is not None and item.get("type") == "UserMessage" else None


def user_client_id(record: dict) -> str | None:
    """The client id of a stored ``UserMessage`` line, else ``None``.

    Codex rollout files write ``client_id``; ``clientId`` is the app-server notification spelling.
    """
    item = _user_item(record)
    if item is None:
        return None
    client_id = item.get("client_id") or item.get("clientId")
    return client_id if isinstance(client_id, str) and client_id else None


def classify_user_text(record: dict) -> str:
    """R0: the origin (``human``, ``agent`` or ``internal``) of a stored user line without TwiCC client id.

    ``record`` is the stored form, after ``transform_inline``: the ``<twicc:attachments>`` manifest
    is out of the text and the ``<twicc:context>`` blocks are gone, so a sender header is a prefix.
    """
    # TwiCC-built lines (``/goal <objective>``, ``/goal clear``, ``/compact``, ...) keep the native source.
    if isinstance(record.get("twiccOriginalContent"), dict):
        return "internal"
    text = (user_message_text(record) or "").strip()
    if record.get("twiccPlanCommand"):
        # ``_restore_plan_prefix`` puts ``/plan `` in front of a human prompt, or a bare ``/plan``
        # in front of an attachment-only prompt: the prompt keeps its own origin.
        text = text.removeprefix(_PLAN_PREFIX).removeprefix(" ").lstrip()
    if text.startswith(SHELL_NOTICE_HEADER):
        return "internal"
    if has_sender_header(text):
        return "agent"
    if text.startswith(_INTERNAL_PREFIXES) or text in _INTERNAL_TEXTS:
        return "internal"
    if text.startswith("Message Type:") and "\nSender:" in text:
        return "agent"
    return "human"


def extract_async_question_facts(record: dict, *, line: int, user_lines: bool = True) -> list[QuestionFact]:
    """Extract the question facts of one stored rollout line: at most one fact.

    A question gives a ``question`` fact. With ``user_lines``, a ``UserMessage`` gives a
    ``user_submission`` fact with its R0 origin and its client id. ``record`` is the stored
    form (after ``transform_inline``): the live and batch compute hooks call this after the
    in-place transform, and the R1 scan reads stored rows. No other line gives a fact.
    """
    at = record.get("timestamp")
    if not isinstance(at, str):
        return []
    fact = question_fact(record, source="jsonl", at=at, line=line)
    if fact is not None:
        return [fact]
    if not user_lines:
        return []
    item = _user_item(record)
    item_id = _identifier(item.get("id")) if item is not None else None
    if item_id is None:
        return []
    data = {"origin": classify_user_text(record), "source_item_id": item_id}
    client_id = user_client_id(record)
    if client_id is not None:
        data["client_message_id"] = client_id
    payload = record["payload"]
    turn_id = _identifier(payload.get("turn_id")) or _identifier(payload.get("turnId"))
    return [QuestionFact(f"user:{item_id}", "user_submission", at, turn_id, item_id, line, data)]


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _compare(left: dict, right: dict) -> int:
    """Canonical rollout lines win; source timestamps join facts without lines."""
    left_line, right_line = left.get("line"), right.get("line")
    if left_line is not None and right_line is not None:
        return (left_line > right_line) - (left_line < right_line)
    left_at, right_at = _time(left["at"]), _time(right["at"])
    return (left_at > right_at) - (left_at < right_at)


def _ordered(values: list[dict]) -> list[dict]:
    """Anchor SDK facts to ordered source lines without a cyclic comparator.

    Source timestamps can disagree with rollout lines. Pairwise sorting then
    becomes nontransitive. Keep each rollout's line sequence intact and insert
    unlined facts before the first source anchor at or after their timestamp.
    """

    def time_key(value):
        return _time(value["at"]), value.get("key", value.get("item_id", ""))

    rollouts = {}
    unlined = []
    for value in values:
        if value.get("line") is None:
            unlined.append(value)
        else:
            rollouts.setdefault(value.get("data", {}).get("rollout_id"), []).append(value)
    unlined.sort(key=time_key)
    ordered = []
    index = 0
    for rollout in sorted(rollouts.values(), key=lambda entries: min(time_key(entry) for entry in entries)):
        for anchor in sorted(rollout, key=lambda entry: (entry["line"], time_key(entry))):
            while index < len(unlined) and _time(unlined[index]["at"]) <= _time(anchor["at"]):
                ordered.append(unlined[index])
                index += 1
            ordered.append(anchor)
    return ordered + unlined[index:]


def build_question_boundary(
    state: dict,
    *,
    at: str,
    line: int | None = None,
    batch_ids: list[str] | None = None,
) -> dict:
    """Capture completed batches and source chronology at human admission.

    Unknown older source questions use admission chronology. The boundary holds
    no turn or group list: none gates eligibility, and each one held every
    settled turn of the session, so every submission grew with the history.
    """
    ready_ids = [item_id for item_id, batch in state.get("batches", {}).items() if batch["status"] == "ready"]
    selected = ready_ids if batch_ids is None else list(batch_ids)
    return {
        "at": at,
        "line": line,
        "batch_ids": selected,
        "excluded_batch_ids": [item_id for item_id in ready_ids if item_id not in selected],
    }


def validate_question_answers(snapshot: dict, response: dict | None) -> list[dict]:
    """Validate immutable membership; a newer snapshot revision alone is valid."""
    if response is None:
        return []
    if not isinstance(response, dict):
        raise UiMessageError("async_questions_invalid", "backend.codex.asyncQuestionsInvalid")  # noqa: TRY004 - Public API requires ValueError.
    ids, answers = response.get("batch_ids"), response.get("answers")
    if not isinstance(ids, list) or not isinstance(answers, list):
        raise UiMessageError("async_questions_invalid", "backend.codex.asyncQuestionsInvalid")  # noqa: TRY004 - Public API requires ValueError.
    if any(_identifier(item_id) is None for item_id in ids) or len(set(ids)) != len(ids):
        raise UiMessageError("async_questions_invalid", "backend.codex.asyncQuestionsInvalid")
    batches = {batch["item_id"]: batch for batch in snapshot.get("batches", [])}
    for item_id in ids:
        if (
            item_id in snapshot.get("resolutions", {})
            or item_id not in batches
            or batches[item_id].get("status") != "ready"
        ):
            raise UiMessageError("async_questions_stale", "backend.codex.asyncQuestionsStale")
    valid, seen = [], set()
    for answer in answers:
        if not isinstance(answer, dict):
            raise UiMessageError("async_questions_invalid", "backend.codex.asyncQuestionsInvalid")  # noqa: TRY004 - Public API requires ValueError.
        item_id, index, kind, value = (answer.get(field) for field in ("item_id", "index", "kind", "value"))
        if not isinstance(item_id, str) or item_id not in ids or type(index) is not int or not isinstance(value, str):
            raise UiMessageError("async_questions_invalid", "backend.codex.asyncQuestionsInvalid")
        question = next((entry for entry in batches[item_id]["questions"] if entry["index"] == index), None)
        identity = (item_id, index)
        if question is None or identity in seen or kind not in ("option", "other"):
            raise UiMessageError("async_questions_invalid", "backend.codex.asyncQuestionsInvalid")
        seen.add(identity)
        if kind == "option" and value not in question["options"]:
            raise UiMessageError("async_questions_invalid", "backend.codex.asyncQuestionsInvalid")
        if value.strip():
            valid.append({"item_id": item_id, "index": index, "kind": kind, "value": value})
    return valid


def _answer_order(batches: list[dict]) -> list[dict]:
    """The order of the answered batches, shared by the agent text and the records."""
    # Snapshots already have source order; explicit source metadata permits sorting.
    return _ordered(batches) if all(batch.get("at") for batch in batches) else batches


def format_question_answers(batches: list[dict], answers: list[dict], text: str) -> str:
    """Build one normal message, preserving question, option, and user language."""
    selected = {
        (answer["item_id"], answer["index"]): answer["value"]
        for answer in answers
        if isinstance(answer.get("value"), str) and answer["value"].strip()
    }
    sections = []
    for batch in _answer_order(batches):
        for question in sorted(batch["questions"], key=lambda entry: entry["index"]):
            value = selected.get((batch["item_id"], question["index"]))
            if value is not None:
                sections.append(f"**Question:** {question['title']}\n\n**Answer:** {value}")
    if not sections:
        return text
    body = "\n\n".join(sections)
    # Match the code-comment generator: use more colons than any body line starts with.
    # Normalize line endings only for scanning, as Markdown does before parsing.
    runs = re.findall(r"^ {0,3}(:{3,})", body.replace("\r\n", "\n").replace("\r", "\n"), re.MULTILINE)
    marker = ":" * (max((len(run) for run in runs), default=2) + 1)
    message = f"{marker} Answers to your questions\n\n{body}\n\n{marker}"
    if text.strip():
        message += f"\n\n{text}"
    return message


def _async_answer_value(answer: dict | None) -> AnswerValue | None:
    """An ``option`` answer is a selected label; an ``other`` answer is free text."""
    if answer is None:
        return None
    if answer["kind"] == "option":
        return AnswerValue(options=(answer["value"],))
    return AnswerValue(text=answer["value"])


def async_answer_records(
    batches: list[dict], answers: list[dict], *, at: str, batch_ids: list[str],
) -> list[dict]:
    """One answer record per sent batch, in the order ``format_question_answers`` uses.

    ``batches`` are all the snapshot batches given to the formatter: they are
    ordered first, then only those in ``batch_ids`` are kept. Ordering the sent
    subset alone could differ, as an unsent batch can anchor an unlined one.
    ``answers`` are the validated answers of :func:`validate_question_answers`.
    A question without an answer is ``skipped``; a batch without any is ``skipped``.
    """
    selected = {(answer["item_id"], answer["index"]): answer for answer in answers}
    sent = set(batch_ids)
    records = []
    for batch in _answer_order(batches):
        if batch["item_id"] not in sent:
            continue
        entries = [
            entry_payload(
                {
                    "id": str(question["index"]),
                    "header": "",
                    "question": question["title"],
                    "description": None,
                    "secret": False,
                },
                _async_answer_value(selected.get((batch["item_id"], question["index"]))),
            )
            for question in sorted(batch["questions"], key=lambda entry: entry["index"])
        ]
        records.append({
            "request_id": batch["item_id"],
            "tool_name": ASYNC_TOOL_NAME,
            "outcome": counted_outcome(entries, none="skipped"),
            "answered_at": at,
            "answerer": answerer_payload(WIDGET),
            "message": None,
            "questions": entries,
        })
    return records
