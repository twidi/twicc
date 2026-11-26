"""Schema-2 Codex question state: rules R0-R7, the in-memory relevance gate and the snapshot shape.

Pure functions on plain dicts, with no Django and no I/O. Every rule returns a new state and never
changes its input or a dict nested in it: an unchanged result is the input object itself.
Design: ``docs/plans/2026-11-24-codex-question-state-design.md`` §5.2 (shapes), §5.6 (rules),
§5.7 (gate), §5.8 (snapshot).

Shapes:

- ready batch: ``{"item_id", "turn_id", "at", "line", "status": "ready", "questions"}``;
- tombstone: ``{"item_id", "status": "sent" | "dismissed", "request_id"}``, plus ``"also_sent"`` only when
  non-empty;
- structured send, keyed by ``request_id``: ``{"request_id", "client_message_id", "boundary", "status",
  "answer_records"?, "typed_text"?, "published"?}``, ``published`` only when true;
- ``legacy_origins``: ``{client_id: origin}`` of old non-human sends, kept only while a batch is ready.
"""

from collections.abc import Callable, Iterable, Iterator
from copy import deepcopy
from datetime import datetime
from typing import NamedTuple

from twicc.core.ui_messages import UiMessageError

from .async_questions import QuestionFact, _compare, _ordered, _time
from .client_ids import client_boundary, parse_client_id

SCHEMA = 2

_LINKABLE = frozenset({"prepared", "uncertain"})


class Submission(NamedTuple):
    """A human submission at its boundary (keys ``at``, ``line``, ``batch_ids``, ``excluded_batch_ids``)."""

    request_id: str | None
    boundary: dict
    structured: bool = False


class GroupResult(NamedTuple):
    """``state`` is the input object itself when nothing changed.

    ``changed``: the state must be written. ``snapshot_changed``: the snapshot content changed (``revision``
    moved). ``resolutions``: the tombstones this group created or changed, ``{item_id: resolution}``.
    """

    state: dict
    changed: bool
    snapshot_changed: bool
    resolutions: dict[str, dict]


# The question line, and a ``stop(line_num, timestamp)`` predicate; yields the stored user facts
# outside the current group, in line order.
SourceScan = Callable[[int, Callable[[int, datetime | None], bool]], Iterator[QuestionFact]]


def new_state(revision: int) -> dict:
    return {"schema": SCHEMA, "revision": revision, "batches": {}, "sends": {}, "legacy_origins": {}}


def _is_ready(batch: dict) -> bool:
    return batch["status"] == "ready"


def ready_batches(state: dict) -> list[dict]:
    """The ready batches of ``state``, in source order (``_ordered``)."""
    return _ordered([batch for batch in state["batches"].values() if _is_ready(batch)])


def ready_not_after(state: dict, at: str) -> bool:
    """A ready batch is not after ``at`` (ISO 8601): a plain human send admitted at ``at`` can resolve it."""
    admission = {"at": at}
    return any(_compare(batch, admission) <= 0 for batch in state["batches"].values() if _is_ready(batch))


def send_is_done(state: dict, send: dict) -> bool:
    """The facts of §5.9 that end the structured send ``send`` of ``state`` all hold.

    Only an ``accepted`` send leaves, except one with an empty ``batch_ids`` (it resolves nothing); and
    (1) it is ``published``, and (2) none of its ``excluded_batch_ids`` is still ready (a replay of its
    line, which carries no selection, must not resolve an excluded batch). End condition (0), its send
    path ended or its status is ``accepted``, is the caller's: only the live set knows the send path.
    """
    boundary = send["boundary"]
    if send["status"] != "accepted" and boundary.get("batch_ids"):
        return False
    if not send.get("published"):
        return False
    batches = state["batches"]
    return not any(
        item_id in batches and _is_ready(batches[item_id]) for item_id in boundary.get("excluded_batch_ids", ())
    )


def tombstone_proves(batch: dict, request_id: str) -> bool:
    """The tombstone ``batch`` proves that the structured send ``request_id`` was accepted (design §5.2).

    A ``sent`` tombstone that ``request_id`` resolved, or any tombstone that lists it in ``also_sent``. A
    ``dismissed`` tombstone's ``request_id`` is a dismissal id: it proves no send. A ready batch proves nothing
    (status ``ready``, no ``also_sent``).
    """
    sent_by_it = batch["status"] == "sent" and batch["request_id"] == request_id
    return sent_by_it or request_id in batch.get("also_sent", ())


def _resolution(tombstone: dict) -> dict:
    resolution = {"status": tombstone["status"], "request_id": tombstone["request_id"]}
    if tombstone.get("also_sent"):
        resolution["also_sent"] = list(tombstone["also_sent"])
    return resolution


def send_by_client_id(state: dict, client_id: str | None) -> dict | None:
    """The structured send whose client id is ``client_id``, else ``None``."""
    if client_id is None:
        return None
    return next((send for send in state["sends"].values() if send["client_message_id"] == client_id), None)


def submission_of_line(state: dict, fact: QuestionFact) -> tuple[Submission | None, bool]:
    """R3: the submission of a source user line, and whether it linked a structured send.

    A link replaces the send in ``state["sends"]`` with an ``accepted`` copy: the caller owns ``state``.
    """
    client_id = fact.data.get("client_message_id")
    send = send_by_client_id(state, client_id)
    if send is not None:
        if send["status"] not in _LINKABLE:
            return None, False  # Its acceptance already applied it.
        state["sends"][send["request_id"]] = {**send, "status": "accepted"}
        return Submission(send["request_id"], send["boundary"], True), True
    return _plain_submission(state, fact), False


def _plain_submission(state: dict, fact: QuestionFact) -> Submission | None:
    """R3 steps 1b-3: the submission of a user line that is not a structured send, else ``None``."""
    client_id = fact.data.get("client_message_id")
    if client_id is not None and client_id in state["legacy_origins"]:
        return None  # An old non-human send.
    parsed = parse_client_id(client_id)
    if parsed is not None:
        return Submission(parsed.request_id, client_boundary(parsed)) if parsed.origin == "human" else None
    if fact.data.get("origin") != "human":
        return None
    return Submission(None, {"at": fact.at, "line": fact.line, "batch_ids": [], "excluded_batch_ids": []})


def eligible(batch: dict, submission: Submission) -> bool:
    """A submission resolves a batch it selects, or a batch not after its boundary that it does not exclude."""
    boundary = submission.boundary
    if batch["item_id"] in boundary.get("excluded_batch_ids", ()):
        return False
    if batch["item_id"] in boundary.get("batch_ids", ()):
        return True
    return _compare(batch, boundary) <= 0


# -- Group processing ----------------------------------------------------------------------------


def _working_copy(state: dict) -> dict:
    """Copy the top-level dicts; a nested batch or send is replaced, never changed in place."""
    return {
        **state,
        "batches": dict(state["batches"]),
        "sends": dict(state["sends"]),
        "legacy_origins": dict(state["legacy_origins"]),
    }


def _position(batch: dict, fact: dict) -> dict:
    """The position fields of a ready batch that a question fact changes.

    A new ``turn_id`` wins; a lined fact gives its ``line`` and ``at``; an unlined fact moves an unlined
    batch only to an earlier ``at``.
    """
    changes = {}
    if fact.get("turn_id") is not None and fact["turn_id"] != batch.get("turn_id"):
        changes["turn_id"] = fact["turn_id"]
    if fact.get("line") is not None:
        if fact["line"] != batch.get("line"):
            changes["line"] = fact["line"]
        if fact["at"] != batch["at"]:
            changes["at"] = fact["at"]
    elif batch.get("line") is None and _time(fact["at"]) < _time(batch["at"]):
        changes["at"] = fact["at"]
    return changes


def _pre_pass(work: dict, ordered: list[dict]) -> bool:
    """Move each ready batch to the position of its question fact; its first questions stay."""
    moved = False
    for fact in ordered:
        if fact["kind"] != "question":
            continue
        batch = work["batches"].get(fact["item_id"])
        if batch is None or not _is_ready(batch):
            continue
        changes = _position(batch, fact)
        if changes:
            work["batches"][fact["item_id"]] = {**batch, **changes}
            moved = True
    return moved


def _open(work: dict, fact: dict) -> dict:
    batch = {
        "item_id": fact["item_id"],
        "turn_id": fact.get("turn_id"),
        "at": fact["at"],
        "line": fact.get("line"),
        "status": "ready",
        "questions": deepcopy(fact["data"]["questions"]),
    }
    work["batches"][fact["item_id"]] = batch
    return batch


def _add_late(late: list[tuple[str, str]], item_id: str, submission: Submission) -> None:
    """A structured submission that selects ``item_id`` but does not resolve it goes to ``also_sent``."""
    if submission.structured and item_id in submission.boundary.get("batch_ids", ()):
        late.append((item_id, submission.request_id))


def _consider(best: dict[str, Submission], late: list[tuple[str, str]], batch: dict, submission: Submission) -> None:
    """R7: keep the earliest eligible submission of the group for ``batch``."""
    if not eligible(batch, submission):
        return
    item_id = batch["item_id"]
    current = best.get(item_id)
    if current is None:
        best[item_id] = submission
    elif _compare(submission.boundary, current.boundary) < 0:
        best[item_id] = submission
        _add_late(late, item_id, current)
    else:
        _add_late(late, item_id, submission)


def _apply_to_ready(work: dict, best: dict, late: list, submission: Submission) -> None:
    """R5: a submission applies to every ready batch; a structured one that selects a tombstone is late."""
    for batch in work["batches"].values():
        if _is_ready(batch):
            _consider(best, late, batch, submission)
        else:
            _add_late(late, batch["item_id"], submission)


def _stop_after(best: dict[str, Submission], item_id: str) -> Callable[[int, datetime | None], bool]:
    """Stop a scan at the first row after the current resolution of ``item_id``."""

    def stop(line_num: int, timestamp: datetime | None) -> bool:
        candidate = best.get(item_id)
        if candidate is None:
            return False
        line = candidate.boundary.get("line")
        if line is not None:
            return line_num > line
        return timestamp is not None and timestamp > _time(candidate.boundary["at"])

    return stop


def _resolve(work: dict, best: dict[str, Submission], late: list[tuple[str, str]]) -> dict[str, dict]:
    """Turn each resolved batch into a tombstone, then list each late structured send in ``also_sent``."""
    changed = set()
    for item_id, submission in best.items():
        work["batches"][item_id] = {"item_id": item_id, "status": "sent", "request_id": submission.request_id}
        changed.add(item_id)
    for item_id, request_id in late:
        tombstone = work["batches"][item_id]
        also_sent = tombstone.get("also_sent", [])
        if request_id in also_sent or (tombstone["status"] == "sent" and tombstone["request_id"] == request_id):
            continue
        work["batches"][item_id] = {**tombstone, "also_sent": [*also_sent, request_id]}
        changed.add(item_id)
    return {item_id: _resolution(work["batches"][item_id]) for item_id in changed}


def _end_legacy_origins(work: dict) -> bool:
    """``legacy_origins`` ends with the last ready batch."""
    if not work["legacy_origins"] or any(_is_ready(batch) for batch in work["batches"].values()):
        return False
    work["legacy_origins"] = {}
    return True


def _result(
    state: dict, work: dict, *, snapshot_changed: bool, changed: bool, resolutions: dict[str, dict]
) -> GroupResult:
    if not changed:
        return GroupResult(state, False, False, {})
    if snapshot_changed:
        work["revision"] = state["revision"] + 1
    return GroupResult(work, True, snapshot_changed, resolutions)


def _scan_stored_lines(work: dict, best: dict, late: list, batch: dict, scan: SourceScan) -> bool:
    """R1 (b): the stored user lines after a new batch, outside the group; tells whether a send linked.

    A line that links a structured send applies it to every ready batch (R3 step 1, R5); any other
    submission can only resolve the new batch: the other batches already met that line in its own group.
    """
    linked = False
    for row in scan(batch["line"], _stop_after(best, batch["item_id"])):
        submission, did_link = submission_of_line(work, row)
        if did_link:
            linked = True
            _apply_to_ready(work, best, late, submission)
        elif submission is not None:
            _consider(best, late, batch, submission)
    return linked


def apply_group(state: dict, facts: list[QuestionFact], *, scan: SourceScan | None = None) -> GroupResult:
    """Apply R1, R3, R5 and R7 to one group of source facts, in ``_ordered`` order, after the pre-pass."""
    work = _working_copy(state)
    ordered = _ordered([fact._asdict() for fact in facts])
    moved = _pre_pass(work, ordered)
    best: dict[str, Submission] = {}
    late: list[tuple[str, str]] = []
    opened_batches: list[dict] = []
    linked = False
    for fact in ordered:
        if fact["kind"] == "question":
            if fact["item_id"] in work["batches"]:
                continue  # R1: a known batch, ready or tombstone, never opens again.
            batch = _open(work, fact)
            opened_batches.append(batch)
            for send in work["sends"].values():  # R1 (a)
                if send["status"] == "accepted":
                    _consider(best, late, batch, Submission(send["request_id"], send["boundary"], True))
        elif fact["kind"] == "user_submission":
            submission, did_link = submission_of_line(work, QuestionFact(**fact))
            linked |= did_link
            if submission is not None:
                _apply_to_ready(work, best, late, submission)
    if scan is not None:
        # R1 (b), after the group: ``best`` already holds the group's replies, so a scan stops at the first
        # stored row after the earliest one.
        for batch in opened_batches:
            if batch["line"] is not None:
                linked |= _scan_stored_lines(work, best, late, batch, scan)
    resolutions = _resolve(work, best, late)
    legacy_ended = _end_legacy_origins(work)
    snapshot_changed = moved or bool(opened_batches) or bool(resolutions)
    return _result(
        state,
        work,
        snapshot_changed=snapshot_changed,
        changed=snapshot_changed or linked or legacy_ended,
        resolutions=resolutions,
    )


def apply_submission(state: dict, submission: Submission) -> GroupResult:
    """R5: one accepted human submission, as a one-submission group."""
    work = _working_copy(state)
    best: dict[str, Submission] = {}
    late: list[tuple[str, str]] = []
    _apply_to_ready(work, best, late, submission)
    resolutions = _resolve(work, best, late)
    legacy_ended = _end_legacy_origins(work)
    return _result(
        state,
        work,
        snapshot_changed=bool(resolutions),
        changed=bool(resolutions) or legacy_ended,
        resolutions=resolutions,
    )


def apply_dismissal(state: dict, item_id: str, request_id: str) -> GroupResult:
    """R2: dismiss a ready batch; a tombstone of the same batch stays as it is."""
    for other_id, batch in state["batches"].items():
        if other_id != item_id and batch["status"] == "dismissed" and batch["request_id"] == request_id:
            raise UiMessageError("async_questions_invalid", "backend.questions.invalid")
    batch = state["batches"].get(item_id)
    if batch is None:
        raise UiMessageError("async_questions_stale", "backend.questions.stale")
    if not _is_ready(batch):
        return GroupResult(state, False, False, {})
    work = _working_copy(state)
    tombstone = {"item_id": item_id, "status": "dismissed", "request_id": request_id}
    work["batches"][item_id] = tombstone
    _end_legacy_origins(work)
    return _result(state, work, snapshot_changed=True, changed=True, resolutions={item_id: _resolution(tombstone)})


# -- Relevance gate (§5.7) -----------------------------------------------------------------------


def relevant_facts(state: dict | None, facts: list[QuestionFact]) -> list[QuestionFact]:
    """The facts of a group that can change ``state``, decided in memory (``state`` is ``None`` without row).

    A question is relevant when its batch is unknown or when it moves a ready batch. A user line is relevant
    when it is not before a relevant new question, or when it links a ``prepared``/``uncertain`` structured
    send, or when it is a plain human submission with a ready batch not after its boundary.
    The facts are read and returned in ``_ordered`` order, as ``apply_group`` reads them.
    """
    values = [fact._asdict() for fact in facts]
    by_value = {id(value): fact for value, fact in zip(values, facts, strict=True)}
    ordered = [(value, by_value[id(value)]) for value in _ordered(values)]
    batches = state["batches"] if state is not None else {}
    positions = {item_id: batch for item_id, batch in batches.items() if _is_ready(batch)}
    relevant: set[int] = set()
    new_questions: list[dict] = []
    for index, (value, fact) in enumerate(ordered):
        if fact.kind != "question":
            continue
        batch = batches.get(fact.item_id)
        if batch is None:
            relevant.add(index)
            new_questions.append(value)
        elif _is_ready(batch):
            changes = _position(positions[fact.item_id], value)
            if changes:
                positions[fact.item_id] = {**positions[fact.item_id], **changes}
                relevant.add(index)
    for index, (value, fact) in enumerate(ordered):
        if fact.kind != "user_submission":
            continue
        if any(_compare(value, question) >= 0 for question in new_questions):
            relevant.add(index)
            continue
        if state is None:
            continue
        send = send_by_client_id(state, fact.data.get("client_message_id"))
        if send is not None:
            if send["status"] in _LINKABLE:
                relevant.add(index)
            continue
        submission = _plain_submission(state, fact)
        if submission is not None and any(_compare(batch, submission.boundary) <= 0 for batch in positions.values()):
            relevant.add(index)
    return [fact for index, (_value, fact) in enumerate(ordered) if index in relevant]


# -- Snapshot (§5.8) -----------------------------------------------------------------------------


def snapshot_of(
    state: dict | None,
    *,
    widget_enabled: bool | None,
    item_ids: Iterable[str] | None = None,
    resolutions: dict | None = None,
) -> dict:
    """The UI snapshot: the ready batches, the asked tombstones (``item_ids``) and a group's ``resolutions``."""
    snapshot = {
        "revision": state["revision"] if state is not None else 0,
        "batches": deepcopy(ready_batches(state)) if state is not None else [],
        "resolutions": {},
    }
    if state is not None and item_ids is not None:
        for item_id in item_ids:
            batch = state["batches"].get(item_id)
            if batch is not None and not _is_ready(batch):
                snapshot["resolutions"][item_id] = _resolution(batch)
    if resolutions:
        snapshot["resolutions"].update(deepcopy(resolutions))
    if widget_enabled is not None:
        snapshot["widget_enabled"] = widget_enabled
    return snapshot
