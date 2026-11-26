"""Codex async-question services on the small schema-2 row.

Each service decides in memory first (the live set, ``question_live_set``), and reads the row only when a
write can follow. The rules are pure (``providers/codex/question_rules.py``); this module loads, writes and
publishes. Design: ``docs/plans/2026-11-24-codex-question-state-design.md`` §5.5-§5.9.

- A mutation runs under ``run_under_db_write_lock``, or inside a compute apply or a live slice that already
  holds the DB writer. It never calls the provider.
- A mutation checks the session (Codex, ``SessionType.SESSION``, no parent) only when a write follows: a
  group, an outcome or a publication that the memory gate drops makes no query at all.
- A changed row is written once, then the live set takes it at the commit (``replace_on_commit``), and a
  snapshot change is broadcast at the commit with the resolutions that the write created or changed.
- A structured send leaves only on certain facts (§5.9): every write removes, in that same write, the
  sends that are done (``send_is_done``) and whose end condition (0) holds. A done send that its running
  send path kept is removed later by the live set's deferred task (``remove_done_send``).
- Inside ``question_slice`` (one live slice), the row is loaded at most once, every change stays in the
  slice scope, and the scope writes once at its normal exit. Outside a slice, each mutation writes at once.
- The memory gate reads the committed state: outside a slice, do not chain two mutations of one session in
  one transaction (the second gate would not see the first write).
"""

import time
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime
from typing import NamedTuple

import orjson
from django.db import transaction

from twicc.core.content_storage.readers import (
    DEFAULT_BYTE_BUDGET,
    DEFAULT_ROW_BUDGET,
    current_read_size,
    effective_current,
    load_current,
)
from twicc.core.enums import ItemKind, Provider
from twicc.core.models import AsyncQuestionState, Session, SessionItem, SessionType
from twicc.core.services import question_live_set
from twicc.core.ui_messages import UiMessageError
from twicc.providers.codex.async_questions import (
    QuestionFact,
    async_answer_records,
    build_question_boundary,
    extract_async_question_facts,
    format_question_answers,
    validate_question_answers,
)
from twicc.providers.codex.question_rules import (
    _LINKABLE,
    GroupResult,
    SourceScan,
    Submission,
    _resolution,
    apply_dismissal,
    apply_group,
    apply_submission,
    new_state,
    ready_not_after,
    relevant_facts,
    send_by_client_id,
    send_is_done,
    snapshot_of,
    tombstone_proves,
)

# The fields of a structured send that only its timeline publication reads.
_PUBLICATION_FIELDS = ("answer_records", "typed_text")
_OUTCOMES = frozenset({"prepared", "accepted", "rejected", "uncertain"})


class PreparedQuestionSend(NamedTuple):
    text: str
    submission: dict


def _invalid() -> UiMessageError:
    return UiMessageError("async_questions_invalid", "backend.questions.invalid")


def _session(session_id: str, *, mutation: bool = False) -> Session | None:
    session = (
        Session.objects.filter(id=session_id)
        .only(
            "provider",
            "type",
            "parent_session_id",
            "question_widget",
        )
        .first()
    )
    if (
        session is None
        or session.provider != Provider.CODEX
        or session.type != SessionType.SESSION
        or session.parent_session_id
    ):
        if mutation:
            raise _invalid()
        return None
    return session


def _widget_enabled(session: Session) -> bool:
    return session.question_widget is not False


def _publish(session_id: str, snapshot: dict) -> None:
    from twicc.providers.codex.question_snapshots import publish_question_snapshot_on_commit

    publish_question_snapshot_on_commit(session_id, snapshot)


# -- Loaded row and slice scope ------------------------------------------------------------------


class _Row:
    """One loaded row and what its write must carry; its state is replaced, never changed in place."""

    __slots__ = ("changed", "exists", "resolutions", "session", "snapshot_changed", "state")

    def __init__(self, session: Session, state: dict, *, exists: bool) -> None:
        self.session = session
        self.state = state
        self.exists = exists
        self.changed = False
        self.snapshot_changed = False
        self.resolutions: dict[str, dict] = {}

    def take(self, state: dict, *, snapshot_changed: bool = False, resolutions: dict | None = None) -> None:
        self.state = state
        self.changed = True
        self.snapshot_changed |= snapshot_changed
        if resolutions:
            self.resolutions.update(resolutions)

    def take_group(self, result: GroupResult) -> None:
        if result.changed:
            self.take(result.state, snapshot_changed=result.snapshot_changed, resolutions=result.resolutions)


class _SliceScope:
    __slots__ = ("row", "session_id")

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.row: _Row | None = None


_slice: ContextVar[_SliceScope | None] = ContextVar("question_slice", default=None)


def _scope_for(session_id: str) -> _SliceScope | None:
    scope = _slice.get()
    return scope if scope is not None and scope.session_id == session_id else None


def _scoped_row(session_id: str) -> _Row | None:
    """The row the current slice already loaded for ``session_id``, else ``None``."""
    scope = _scope_for(session_id)
    return scope.row if scope is not None else None


def _gate_relevant(session_id: str, facts: list[QuestionFact]) -> bool:
    """A fact of the group can change the state: the slice state once loaded, else the committed one."""
    row = _scoped_row(session_id)
    if row is not None:
        return bool(relevant_facts(row.state, facts))
    return question_live_set.read_committed(session_id, lambda state: bool(relevant_facts(state, facts)))


def _gate_send_status(session_id: str, request_id: str) -> str | None:
    row = _scoped_row(session_id)
    if row is None:
        return question_live_set.send_status(session_id, request_id)
    send = row.state["sends"].get(request_id)
    return send["status"] if send is not None else None


def _gate_ready_not_after(session_id: str, at: str) -> bool:
    row = _scoped_row(session_id)
    if row is None:
        return question_live_set.has_ready_batch_not_after(session_id, at)
    return ready_not_after(row.state, at)


def _load(session_id: str, session: Session | None = None) -> _Row:
    """Check the session, then read the row; a missing row starts at the current Unix second."""
    if session is None:
        session = _session(session_id, mutation=True)
    stored = AsyncQuestionState.objects.filter(session_id=session_id).values_list("state", flat=True).first()
    if stored is None:
        return _Row(session, new_state(int(time.time())), exists=False)
    return _Row(session, stored, exists=True)


def _done(session_id: str, state: dict, request_id: str) -> bool:
    """The structured send ``request_id`` of ``state`` can leave now: its facts and end condition (0) hold."""
    send = state["sends"][request_id]
    return send_is_done(state, send) and question_live_set.end_allowed(session_id, request_id, send["status"])


def _without_done_sends(session_id: str, state: dict) -> tuple[dict, tuple[str, ...]]:
    """``state`` without its done structured sends (``state`` itself when none is done), and the ids of the
    done sends it keeps only because of end condition (0): in flight and not ``accepted``.
    """
    done: list[str] = []
    kept_in_flight: list[str] = []
    for request_id, send in state["sends"].items():
        if not send_is_done(state, send):
            continue
        if question_live_set.end_allowed(session_id, request_id, send["status"]):
            done.append(request_id)
        else:
            kept_in_flight.append(request_id)
    if done:
        state = {**state, "sends": {key: send for key, send in state["sends"].items() if key not in done}}
    return state, tuple(kept_in_flight)


def _commit(session_id: str, row: _Row) -> None:
    """Write a changed row once, then register the live-set update and the broadcast for the commit.

    The write removes every done structured send: the write that brings the last fact of a send removes it.
    """
    if not row.changed:
        return
    row.state, kept_in_flight = _without_done_sends(session_id, row.state)
    if row.exists:
        AsyncQuestionState.objects.filter(session_id=session_id).update(state=row.state)
    else:
        AsyncQuestionState.objects.create(session_id=session_id, state=row.state)
        row.exists = True
    question_live_set.replace_on_commit(session_id, row.state, kept_in_flight=kept_in_flight)
    if row.snapshot_changed:
        _publish(
            session_id,
            snapshot_of(row.state, widget_enabled=_widget_enabled(row.session), resolutions=row.resolutions),
        )


@contextmanager
def _mutation(session_id: str, session: Session | None = None) -> Iterator[_Row]:
    """The row to change: the slice row (loaded once, written at the slice exit), or a row written at once."""
    scope = _scope_for(session_id)
    if scope is not None:
        if scope.row is None:
            scope.row = _load(session_id, session)
        yield scope.row
        return
    with transaction.atomic():
        row = _load(session_id, session)
        yield row
        _commit(session_id, row)


@contextmanager
def question_slice(session_id: str) -> Iterator[None]:
    """One live slice of ``session_id``: one row load at most, one write at its normal exit.

    Inside it, ``apply_source_facts``, ``record_publication`` and ``submission_answers`` share the slice
    state. On a normal exit, a changed state is written once, with one broadcast that carries every new
    resolution of the slice. An exception discards every change of the slice.
    """
    if _slice.get() is not None:
        raise RuntimeError("question slices do not nest")
    scope = _SliceScope(session_id)
    token = _slice.set(scope)
    try:
        yield
    finally:
        _slice.reset(token)
    if scope.row is not None and scope.row.changed:
        with transaction.atomic():
            _commit(session_id, scope.row)


# -- Source facts (live slice, compute apply) ----------------------------------------------------


def _source_rows(
    session_id: str,
    *,
    gt: int,
    lt: int | None = None,
    lte: int | None = None,
    stop: Callable[[int, datetime | None], bool],
) -> Generator[QuestionFact, None, bool]:
    """The facts of the stored user lines after line ``gt`` (and before ``lt`` / up to ``lte``), in line order.

    Returns whether ``stop`` ended the read (a row that stopped it exists in the range).

    The rows are read as metadata first: ``stop(line_num, timestamp)`` runs on each row before its content
    is fetched, and ends the read. The content of the rows that pass is loaded in pages that start at one
    row and double up to the read budgets, so a stop wastes at most about as much as it needed. ``stop``
    only moves earlier as the yielded rows apply, so each loaded row is checked again before it is yielded.
    """
    rows = SessionItem.objects.filter(session_id=session_id, kind=ItemKind.USER_MESSAGE, line_num__gt=gt)
    if lt is not None:
        rows = rows.filter(line_num__lt=lt)
    if lte is not None:
        rows = rows.filter(line_num__lte=lte)
    metadata = (
        rows.annotate(_size=current_read_size()).order_by("line_num").values_list("id", "line_num", "timestamp", "_size")
    )
    page: list[int] = []
    page_size, page_limit = 0, 1
    for row_id, line_num, timestamp, cost in metadata.iterator(chunk_size=DEFAULT_ROW_BUDGET):
        if stop(line_num, timestamp):
            # The rows already in the page passed ``stop``: apply them, then end the read.
            if page:
                yield from _page_facts(page, stop)
            return True
        if page and page_size + cost > DEFAULT_BYTE_BUDGET:
            if (yield from _page_facts(page, stop)):
                return True
            page, page_size, page_limit = [], 0, min(page_limit * 2, DEFAULT_ROW_BUDGET)
        page.append(row_id)
        page_size += cost
        if len(page) >= page_limit:
            if (yield from _page_facts(page, stop)):
                return True
            page, page_size, page_limit = [], 0, min(page_limit * 2, DEFAULT_ROW_BUDGET)
    if not page:
        return False
    return (yield from _page_facts(page, stop))


def _page_facts(
    row_ids: list[int], stop: Callable[[int, datetime | None], bool]
) -> Generator[QuestionFact, None, bool]:
    """Load one page of rows, then yield the facts of each row until ``stop``; return whether it stopped."""
    items = list(
        SessionItem.objects.filter(pk__in=row_ids)
        .only("id", "line_num", "timestamp", "current_content_id")
        .order_by("line_num")
    )
    load_current(items)
    for item in items:
        if stop(item.line_num, item.timestamp):
            return True
        yield from extract_async_question_facts(orjson.loads(effective_current(item)), line=item.line_num)
    return False


def _source_scan(session_id: str, group_lines: tuple[int, int], last_line: int) -> SourceScan:
    """R1 (b): the stored user lines outside the group, in two line ranges, each read only when not empty."""
    first, last = group_lines

    def scan(question_line: int, stop: Callable[[int, datetime | None], bool]) -> Iterator[QuestionFact]:
        stopped = False
        if question_line + 1 < first:
            stopped = yield from _source_rows(session_id, gt=question_line, lt=first, stop=stop)
        # A stop in the first range also stops the second one: its rows are all later.
        if not stopped and last < last_line:
            yield from _source_rows(session_id, gt=last, lte=last_line, stop=stop)

    return scan


def apply_source_facts(
    session_id: str, facts: list[QuestionFact], *, group_lines: tuple[int, int], last_line: int
) -> None:
    """Apply one group of source facts (R1, R3, R5, R7); ``group_lines`` are its first and last lines.

    The group reads the row only when a fact can change it (``relevant_facts``, in memory). A new question
    then reads the stored user lines outside the group, up to ``last_line``.
    """
    if not _gate_relevant(session_id, facts):
        return
    with _mutation(session_id) as row:
        row.take_group(apply_group(row.state, facts, scan=_source_scan(session_id, group_lines, last_line)))


# -- Structured send (prepare, outcome) ----------------------------------------------------------


def _with_send(state: dict, request_id: str, send: dict | None) -> dict:
    """``state`` with the send ``request_id`` replaced, or removed when ``send`` is ``None``."""
    sends = dict(state["sends"])
    if send is None:
        sends.pop(request_id, None)
    else:
        sends[request_id] = send
    return {**state, "sends": sends}


def _published(send: dict) -> dict:
    """``send`` once its line is published: ``published``, without the fields only the publication read."""
    return {**{key: value for key, value in send.items() if key not in _PUBLICATION_FIELDS}, "published": True}


def _accept(row: _Row, send: dict, *, published: bool = False) -> None:
    """Make ``send`` accepted and apply it (R5); with ``published``, also drop its publication fields."""
    accepted = {**send, "status": "accepted"}
    result = apply_submission(_with_send(row.state, send["request_id"], accepted), Submission(
        send["request_id"], send["boundary"], True,
    ))
    if published:
        accepted = _published(accepted)
    row.take(
        _with_send(result.state, send["request_id"], accepted),
        snapshot_changed=result.snapshot_changed,
        resolutions=result.resolutions,
    )


def prepare_question_send(
    session_id: str, text: str, response: dict, *, request_id: str, client_id: str, at: str
) -> PreparedQuestionSend:
    """Store a structured send before its delivery; its batches stay ready until its outcome or its line.

    ``response`` is the UI's ``async_questions``. The stored send keeps no text: its answer records and
    typed text wait for the timeline publication of its line; a send without records is published now.
    """
    if not isinstance(request_id, str) or not request_id.strip() or not isinstance(client_id, str) or not client_id:
        raise _invalid()
    if not isinstance(response, dict):
        raise _invalid()
    if question_live_set.is_fenced(session_id, request_id):
        raise UiMessageError("async_questions_not_admitted", "backend.questions.not_admitted")
    with _mutation(session_id) as row:
        # The caller holds the writer and the session gate: the memory snapshot is the row's.
        snapshot = question_live_set.memory_snapshot(session_id)
        answers = validate_question_answers(snapshot, response)
        # A structured send needs a question session; a stored one is never prepared again.
        if not row.exists or request_id in row.state["sends"]:
            raise _invalid()
        batch_ids = response["batch_ids"]
        final_text = format_question_answers(snapshot["batches"], answers, text)
        records = async_answer_records(snapshot["batches"], answers, at=at, batch_ids=batch_ids)
        send = {
            "request_id": request_id,
            "client_message_id": client_id,
            "boundary": build_question_boundary(row.state, at=at, line=None, batch_ids=batch_ids),
            "status": "prepared",
        }
        if records:
            send["answer_records"] = records
            send["typed_text"] = text
        else:
            send["published"] = True
        row.take(_with_send(row.state, request_id, send))
    return PreparedQuestionSend(final_text, deepcopy(send))


def _structured_needs_write(session_id: str, request_id: str, status: str) -> bool:
    """Whether the outcome ``status`` changes the stored structured send ``request_id``; memory only.

    No write when the send is absent (removed) or ``accepted`` (final). ``uncertain`` is never written:
    over ``prepared`` it only sets the in-memory ``uncertain`` mark (no reader of the row tells them apart).
    ``rejected`` never removes a send whose delivery is unknown (``uncertain``, stored or marked). A stored
    send is never ``rejected`` (removed at once), so a repeated status needs no write either.
    """
    stored = _gate_send_status(session_id, request_id)
    if stored is None or stored == "accepted":
        return False
    if status == "uncertain":
        question_live_set.mark_uncertain(session_id, request_id)
        return False
    return not (
        status == "rejected" and (stored == "uncertain" or question_live_set.has_uncertain_mark(session_id, request_id))
    )


def send_outcome_needs_write(session_id: str, submission: dict, status: str) -> bool:
    """Whether ``record_send_outcome`` must run for this delivery outcome; memory only.

    ``submission`` is the caller's original dict (``outcome_applied`` is set on it). A structured outcome
    that needs no write (``_structured_needs_write``) takes no writer lock and reads nothing.
    """
    if submission.get("recorded"):
        return _structured_needs_write(session_id, submission["request_id"], _structured_status(status))
    return (
        status == "accepted"
        and submission.get("origin") == "human"
        and not submission.get("outcome_applied")
        and _gate_ready_not_after(session_id, submission["boundary"]["at"])
    )


def _structured_status(status: str) -> str:
    """A ``prepared`` outcome of a structured send is recorded as ``accepted``."""
    return "accepted" if status == "prepared" else status


def _structured_outcome(session_id: str, request_id: str, status: str) -> None:
    # The caller holds the writer lock: the memory gate is the committed row.
    if not _structured_needs_write(session_id, request_id, status):
        return
    with _mutation(session_id) as row:
        send = row.state["sends"].get(request_id)
        if send is None or send["status"] == "accepted":
            return  # A removed send, or a final acceptance.
        if status == "rejected":
            if send["status"] == "prepared":
                row.take(_with_send(row.state, request_id, None))  # Its input never left.
        else:
            _accept(row, send)


def _plain_outcome(session_id: str, submission: dict) -> None:
    """R5 for a plain human send accepted while a ready batch is not after its admission."""
    boundary = submission["boundary"]
    if _gate_ready_not_after(session_id, boundary["at"]):
        with _mutation(session_id) as row:
            if row.exists:
                row.take_group(apply_submission(row.state, Submission(submission["request_id"], boundary)))
    submission["outcome_applied"] = True


def record_send_outcome(session_id: str, submission: dict, status: str) -> None:
    """Record the delivery outcome of a send; ``submission`` is the caller's original dict.

    Structured (decided in memory first, ``_structured_needs_write``): ``rejected`` removes a ``prepared``
    send without ``uncertain`` mark, ``uncertain`` sets that mark on a ``prepared`` send and writes nothing,
    ``accepted`` (or ``prepared``) accepts and applies it; an accepted or absent send stays as it is.
    Plain: only an ``accepted`` human send resolves the ready batches not after its admission, once.
    """
    if not isinstance(submission, dict) or not isinstance(submission.get("request_id"), str) or status not in _OUTCOMES:
        raise _invalid()
    if submission.get("recorded"):
        _structured_outcome(session_id, submission["request_id"], _structured_status(status))
    elif status == "accepted" and submission.get("origin") == "human" and not submission.get("outcome_applied"):
        _plain_outcome(session_id, submission)


def remove_done_send(session_id: str, request_id: str) -> None:
    """The deferred removal of a done structured send (``question_live_set.removal_task``).

    The caller holds the writer lock, outside any transaction and any slice. The facts are checked again
    on the row; a send that is gone, or not done, stays as it is.
    """
    if question_live_set.send_status(session_id, request_id) is None:
        return  # Already removed: nothing to read.
    with _mutation(session_id) as row:
        if request_id in row.state["sends"] and _done(session_id, row.state, request_id):
            row.take(_with_send(row.state, request_id, None))


# -- Timeline publication ------------------------------------------------------------------------


def _unpublished_send(session_id: str, client_id: str) -> bool:
    """A structured send with ``client_id`` waits for its publication; memory only."""
    row = _scoped_row(session_id)
    if row is None:
        return question_live_set.unpublished_send_for_client(session_id, client_id) is not None
    send = send_by_client_id(row.state, client_id)
    return send is not None and not send.get("published")


def record_publication(session_id: str, client_id: str) -> None:
    """The timeline recorded the line of ``client_id`` (or will never record it): consume its send.

    A ``prepared``/``uncertain`` send is linked first (its line exists), in the same write.
    """
    if not _unpublished_send(session_id, client_id):
        return
    with _mutation(session_id) as row:
        send = send_by_client_id(row.state, client_id)
        if send is None or send.get("published"):
            return
        if send["status"] in _LINKABLE:
            _accept(row, send, published=True)
            return
        row.take(_with_send(row.state, send["request_id"], _published(send)))


def submission_answers(session_id: str, client_id: str) -> tuple[list[dict], str] | None:
    """The answer records and typed text of the unpublished structured send ``client_id``, else ``None``."""
    if not _unpublished_send(session_id, client_id):
        return None
    scope = _scope_for(session_id)
    if scope is not None:
        if scope.row is None:
            scope.row = _load(session_id)
        state = scope.row.state
    else:
        state = AsyncQuestionState.objects.filter(session_id=session_id).values_list("state", flat=True).first()
        if state is None:
            return None
    send = send_by_client_id(state, client_id)
    if send is None or send.get("published") or not send.get("answer_records"):
        return None
    return deepcopy(send["answer_records"]), send.get("typed_text") or ""


# -- UI actions ----------------------------------------------------------------------------------


def dismiss_question_batch(session_id: str, item_id: str, *, request_id: str) -> dict:
    """R2: dismiss a ready batch; the ack carries that batch's resolution, even when already resolved."""
    if not isinstance(request_id, str) or not request_id.strip() or not isinstance(item_id, str) or not item_id.strip():
        raise _invalid()
    with _mutation(session_id) as row:
        row.take_group(apply_dismissal(row.state, item_id, request_id))
    return snapshot_of(row.state, widget_enabled=_widget_enabled(row.session), item_ids=[item_id])


@transaction.atomic
def refresh_question_widget_snapshot(session_id: str, *, previous_enabled: bool) -> None:
    """Order an effective widget change after every older snapshot.

    The settings writer calls this inside its transaction and writer lease. A question session moves its
    ``revision``; a session without row broadcasts the flag with ``revision`` 0, as its loads answer.
    """
    session = _session(session_id)
    if session is None or _widget_enabled(session) == previous_enabled:
        return
    if question_live_set.has_state(session_id):
        with _mutation(session_id, session) as row:
            if row.exists:
                row.take({**row.state, "revision": row.state["revision"] + 1}, snapshot_changed=True)
        if row.exists:
            return
    _publish(session_id, snapshot_of(None, widget_enabled=_widget_enabled(session)))


def _stored_statuses(state: dict | None, request_ids: list[str]) -> tuple[dict[str, str], dict[str, dict]]:
    """The UI status of each known structured send of ``request_ids``, and the resolutions they name.

    A stored send gives its own status. A send no longer stored is ``accepted`` when a tombstone proves it
    (``tombstone_proves``: it resolved it, or the tombstone lists it in ``also_sent``), with the resolutions
    of those tombstones (design §5.10, D6). A pure reader of the committed state: the result holds no part
    of it.
    """
    if state is None:
        return {}, {}
    statuses: dict[str, str] = {}
    resolutions: dict[str, dict] = {}
    for request_id in request_ids:
        send = state["sends"].get(request_id)
        if send is None:
            proving = [batch for batch in state["batches"].values() if tombstone_proves(batch, request_id)]
            if proving:
                statuses[request_id] = "accepted"
                resolutions.update((batch["item_id"], _resolution(batch)) for batch in proving)
            continue
        statuses[request_id] = send["status"] if send["status"] in {"accepted", "rejected"} else "uncertain"
        for item_id in send["boundary"]["batch_ids"]:
            batch = state["batches"].get(item_id)
            if batch is not None and batch["status"] != "ready":
                resolutions[item_id] = _resolution(batch)
    return statuses, resolutions


def reconcile_from_memory(session_id: str, request_ids: list[str]) -> dict:
    """The delivery status of each UI send, and the resolutions of the batches its sends name; memory only.

    An id that is neither stored, nor proved by a tombstone, nor fenced is fenced now: a delayed frame of it
    is never admitted.
    """
    statuses, resolutions = question_live_set.read_committed(
        session_id, lambda state: _stored_statuses(state, request_ids)
    )
    absent = [request_id for request_id in request_ids if request_id not in statuses]
    question_live_set.fence(session_id, absent)
    requests = {request_id: statuses.get(request_id, "not_admitted") for request_id in request_ids}
    return {"requests": requests, "snapshot": {"resolutions": resolutions}}
