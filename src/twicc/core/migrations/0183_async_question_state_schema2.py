"""Convert every ``AsyncQuestionState`` row from schema 1 (fact journal) to schema 2.

Design: ``docs/plans/2026-11-24-codex-question-state-design.md`` §5.12 (conversion) and §5.2 (shapes).

The legacy fold below is a copy of the schema-1 reducer as it was before the redesign
(``src/twicc/providers/codex/async_questions.py`` at commit ``6a060e357``): ``_time``, ``_compare``,
``_ordered``, ``_submissions``, ``_eligible`` and the batch loop of ``reduce_question_state``. A migration
never imports application code, so the copy stays frozen here. ``_reconstruct_question_history`` is left
out: it derives only goal-return facts, which change no batch (design finding F1).
"""

from copy import deepcopy
from datetime import datetime
from functools import cmp_to_key

from django.db import migrations

SCHEMA = 2
# Keys older boundaries carry; schema 2 never stores them.
RETIRED_BOUNDARY_KEYS = ("settled_turn_ids", "group_ids")
_DELETE_CHUNK = 500


# -- Legacy fold (frozen copy) -------------------------------------------------------------------


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _compare(left: dict, right: dict) -> int:
    """Canonical rollout lines win; source timestamps join facts without lines.

    Kept verbatim, ``rollout_id`` branch included: no legacy fact carries ``rollout_id``, so both sides
    read ``None`` and the branch reduces to the line comparison.
    """
    left_line, right_line = left.get("line"), right.get("line")
    left_rollout = left.get("data", {}).get("rollout_id")
    right_rollout = right.get("data", {}).get("rollout_id")
    if left_line is not None and right_line is not None and left_rollout == right_rollout:
        return (left_line > right_line) - (left_line < right_line)
    left_at, right_at = _time(left["at"]), _time(right["at"])
    return (left_at > right_at) - (left_at < right_at)


def _ordered(values: list[dict]) -> list[dict]:
    """Anchor SDK facts to ordered source lines without a cyclic comparator."""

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


def _submissions(facts: dict) -> list[dict]:
    """Native client IDs prove delivery and prevent a second source boundary.

    Links each ``send:`` fact to its ``user:`` line in ``facts`` (copy on write), as the legacy reducer did.
    """
    sends = {
        fact["data"].get("request_id", fact["key"][5:]): fact
        for fact in facts.values()
        if fact["kind"] == "user_submission" and fact["key"].startswith("send:")
    }
    linked = set()
    for fact in facts.values():
        if fact["kind"] != "user_submission" or not fact["key"].startswith("user:"):
            continue
        data = fact["data"]
        client_id = data.get("client_message_id") or data.get("request_id")
        matching = sends.get(client_id)
        if matching is None:
            matching = next(
                (
                    send
                    for send in sends.values()
                    if send["data"].get("source_item_id") == fact.get("item_id") and fact.get("item_id")
                ),
                None,
            )
        if matching is not None:
            if matching is facts[matching["key"]]:
                matching = {**matching, "data": dict(matching["data"])}
                facts[matching["key"]] = matching
                sends[matching["data"].get("request_id", matching["key"][5:])] = matching
            matching["data"]["source_item_id"] = fact.get("item_id")
            matching["data"]["status"] = "accepted"
            linked.add(fact["key"])
    submissions = []
    uncertain = [send for send in sends.values() if send["data"].get("status") in {"prepared", "uncertain"}]
    for fact in facts.values():
        if fact["kind"] != "user_submission" or fact["key"] in linked:
            continue
        data = fact["data"]
        if data.get("origin") != "human" or data.get("status", "accepted") != "accepted":
            continue
        if fact["key"].startswith("user:") and any(
            (send["data"].get("target_turn_id") in {None, fact.get("turn_id")})
            and _compare(fact, send["data"].get("boundary", send)) >= 0
            for send in uncertain
        ):
            continue
        submissions.append(fact)
    return _ordered(submissions)


def _eligible(question: dict, submission: dict) -> bool:
    """Retire completed questions at the immutable human admission boundary."""
    boundary = submission["data"].get("boundary")
    if boundary is not None and question["item_id"] in boundary.get("excluded_batch_ids", []):
        return False
    if boundary is not None and question["item_id"] in boundary.get("batch_ids", []):
        return True
    return _compare(question, boundary if boundary is not None else submission) <= 0


def _replay(ordered: list[dict], submissions: list[dict]) -> dict:
    """The batch loop of the legacy ``reduce_question_state``: ``{item_id: batch}`` with ``resolved_request_id``."""
    dismissals = [fact for fact in ordered if fact["kind"] == "dismiss"]
    batches = {}
    for fact in ordered:
        if fact["kind"] != "question":
            continue
        item_id = fact["item_id"]
        status, request_id = "ready", None
        resolutions = []
        for submission in submissions:
            if _eligible(fact, submission):
                boundary = submission["data"].get("boundary", submission)
                resolutions.append(({**submission, "at": boundary["at"], "line": boundary.get("line")}, "sent"))
        for dismissal in dismissals:
            if item_id in dismissal["data"].get("batch_ids", []):
                resolutions.append((dismissal, "dismissed"))
        if resolutions:
            resolution, status = min(resolutions, key=cmp_to_key(lambda left, right: _compare(left[0], right[0])))
            request_id = resolution["data"].get("request_id")
        batches[item_id] = {
            "item_id": item_id,
            "turn_id": fact.get("turn_id"),
            "at": fact["at"],
            "line": fact.get("line"),
            "questions": deepcopy(fact["data"]["questions"]),
            "status": status,
            "resolved_request_id": request_id,
        }
    return batches


# -- Conversion ----------------------------------------------------------------------------------


def _schema2_batch(batch: dict) -> dict:
    if batch["status"] in {"sent", "dismissed"}:
        return {"item_id": batch["item_id"], "status": batch["status"], "request_id": batch["resolved_request_id"]}
    return {
        "item_id": batch["item_id"],
        "turn_id": batch["turn_id"],
        "at": batch["at"],
        "line": batch["line"],
        "status": "ready",
        "questions": batch["questions"],
    }


def _fenced(data: dict) -> bool:
    """A send that never left: rejected at delivery, or fenced before its admission.

    A fence (``not_admitted``) is stored with the status ``rejected`` (``retire_unadmitted_question_sends``),
    and a linked send reads ``accepted``: the status alone tells both.
    """
    return data.get("status") == "rejected"


def _boundary(data: dict) -> dict:
    boundary = data.get("boundary")
    return boundary if isinstance(boundary, dict) else {}


def _kept_send(data: dict, batches: dict) -> dict | None:
    """The schema-2 structured send of a human legacy send whose end has not come, else ``None``."""
    boundary = _boundary(data)
    records = data.get("answer_records") or []
    if not (boundary.get("batch_ids") or records) or _fenced(data):
        return None
    linked = data.get("source_item_id") is not None
    open_end = (
        (data.get("status") in {"prepared", "uncertain"} and not linked)
        or (records and not linked)
        or any(batches.get(item_id, {}).get("status") == "ready" for item_id in boundary.get("excluded_batch_ids", ()))
    )
    if not open_end:
        return None
    send = {
        "request_id": data["request_id"],
        "client_message_id": data.get("client_message_id"),
        "boundary": {key: deepcopy(value) for key, value in boundary.items() if key not in RETIRED_BOUNDARY_KEYS},
        "status": data["status"],
    }
    if linked or not records:
        # Published: a send kept only for its exclusions keeps only its boundary and ids (design §5.9).
        send["published"] = True
    else:
        send["answer_records"] = deepcopy(records)
        if "typed_text" in data:
            send["typed_text"] = data["typed_text"]
    return send


def _add_also_sent(batches: dict, data: dict) -> None:
    """An accepted send that selected a batch another request resolved proves itself on that tombstone.

    Either status: the resolving request of a dismissed tombstone is the dismissal (as the runtime rules,
    ``question_rules._add_late``, record a late structured send on any tombstone).
    """
    if data.get("status") != "accepted":
        return
    for item_id in _boundary(data).get("batch_ids", ()):
        tombstone = batches.get(item_id)
        if tombstone is None or tombstone["status"] == "ready" or tombstone["request_id"] == data["request_id"]:
            continue
        also_sent = tombstone.setdefault("also_sent", [])
        if data["request_id"] not in also_sent:
            also_sent.append(data["request_id"])


def _legacy_origins(facts: dict, sends: list[dict], batches: dict) -> dict:
    """``client_id -> origin`` of the non-human sends whose line may still come after a ready batch."""
    ready = _ordered([batch for batch in batches.values() if batch["status"] == "ready"])
    if not ready:
        return {}
    earliest = ready[0]
    users = {
        fact["item_id"]: fact
        for fact in facts.values()
        if fact["kind"] == "user_submission" and fact["key"].startswith("user:") and fact.get("item_id")
    }
    origins = {}
    for fact in sends:
        data = fact["data"]
        if data.get("origin") not in {"agent", "internal"} or _fenced(data) or not data.get("client_message_id"):
            continue
        line = users.get(data.get("source_item_id"))
        if line is None or _compare(line, earliest) > 0:
            origins[data["client_message_id"]] = data["origin"]
    return origins


def convert_legacy_state(legacy: dict) -> dict | None:
    """The schema-2 state of a schema-1 ``legacy`` state; ``None`` when it has no batch (row deleted).

    A state already at schema 2 is returned unchanged (the same object). ``legacy`` is never changed.
    """
    if legacy.get("schema") == SCHEMA:
        return legacy
    stored = legacy.get("facts") or {}
    if not any(fact["kind"] == "question" for fact in stored.values()):
        return None
    facts = dict(stored)  # ``_submissions`` links on a copy: the input stays unchanged.
    submissions = _submissions(facts)
    ordered = _ordered(list(facts.values()))
    batches = {item_id: _schema2_batch(batch) for item_id, batch in _replay(ordered, submissions).items()}
    sends = [fact for fact in ordered if fact["kind"] == "user_submission" and fact["key"].startswith("send:")]
    kept = {}
    for fact in sends:
        data = fact["data"]
        if data.get("origin") != "human":
            continue
        send = _kept_send(data, batches)
        if send is not None:
            kept[send["request_id"]] = send
        _add_also_sent(batches, data)
    return {
        "schema": SCHEMA,
        "revision": legacy.get("revision", 0),
        "batches": batches,
        "sends": kept,
        "legacy_origins": _legacy_origins(facts, sends, batches),
    }


def forwards(apps, schema_editor) -> None:
    """Convert one row at a time; no write while a queryset iterator is open."""
    rows = apps.get_model("core", "AsyncQuestionState").objects.using(schema_editor.connection.alias)
    deleted = []
    for row_id in list(rows.values_list("id", flat=True)):
        state = rows.filter(id=row_id).values_list("state", flat=True).first()
        if state is None:
            continue
        converted = convert_legacy_state(state)
        if converted is None:
            deleted.append(row_id)
        elif converted is not state:
            rows.filter(id=row_id).update(state=converted)
    for start in range(0, len(deleted), _DELETE_CHUNK):
        rows.filter(id__in=deleted[start : start + _DELETE_CHUNK]).delete()


class Migration(migrations.Migration):
    dependencies = [("core", "0182_session_daily_created_index")]
    # The reverse is a no-op: the schema-1 fact journal is dropped and cannot be restored, so unapplying
    # leaves the schema-2 rows as they are. It is not irreversible on purpose: the full rollback test
    # (``test_complete_fresh_install_rollback_146_and_populated_replay``) unapplies every later migration.
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
