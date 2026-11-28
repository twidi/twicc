"""The in-memory live set of the Codex question sessions (main process).

It holds the committed schema-2 state of every ``AsyncQuestionState`` row, and the fences. It tells,
without DB access, whether a session must read or write its row. Design:
``docs/plans/2026-11-24-codex-question-state-design.md`` §5.4 (live set), §5.7 (gates), §5.9 (fences).

- ``load_live_set`` builds it at backend start, before the watcher, the initial sync and the timeline
  task start, with one query. No other function reads the DB, and nothing loads lazily.
- Every write of a row calls ``replace_on_commit`` or ``drop_sessions_on_commit``: the set follows the
  commit, and a rolled-back write leaves it unchanged.
- One ``threading.Lock`` guards it (event loop, compute worker thread, ``on_commit`` callbacks). An entry
  and its stored state are replaced, never changed in place: a reader keeps a consistent state after the
  lock is released. The set keeps its own copy of every state it receives, and ``committed_state`` returns
  a copy: no caller can change the memory.
- The readers are plain functions: call them directly from the event loop.
- Two marks per structured send live in memory only (§5.5): ``in_flight`` while its send path runs (set
  just before its prepare, ended when the path leaves the session gate), and ``uncertain`` when its delivery
  became unknown while it was ``prepared``. The row keeps ``prepared``: no reader of the row tells the two
  apart, and the mark keeps the rank guard (a later ``rejected`` never removes it). An ``uncertain`` mark
  ends when its send leaves ``prepared`` (linked, accepted or removed) or with its session.
- The end of a structured send (§5.5, §5.9): every write removes the done sends in that write
  (``send_is_done`` and ``end_allowed``). ``check_send_end`` covers the send that a write could not remove
  because its send path still ran: it runs at the end mark of that path, at the commit of the write that
  kept it for that reason only (``replace_on_commit(…, kept_in_flight=…)``), and at the load. A send that
  is not done (a ``prepared`` send whose line never comes, D20) is never checked again by later commits.
  A done send still stored gets the ``removal_pending`` mark and one event-loop task that removes it under
  the writer lock (``removal_task``). A loop that is not bound or is closed schedules nothing: the next
  load checks it again.
"""

import asyncio
import contextvars
import logging
import threading
from collections.abc import Callable, Iterable
from copy import deepcopy
from typing import NamedTuple

from django.db import transaction

from twicc.providers.codex.question_rules import (
    _LINKABLE,
    ready_not_after,
    send_is_done,
    snapshot_of,
    tombstone_proves,
)
from twicc.thread_lanes import thread_lane_task

logger = logging.getLogger(__name__)


class _Entry(NamedTuple):
    """The committed state of one question session, with its ``client_message_id → request_id`` index."""

    state: dict
    request_ids: dict[str, str]


_lock = threading.Lock()
_entries: dict[str, _Entry] = {}
# Memory only (design D14): a fence ends with the process, or with the deletion of its session.
_fences: dict[str, frozenset[str]] = {}
# Memory only (design §5.5): the structured sends whose send path runs, and the ``prepared`` ones whose
# delivery is unknown, by session.
_in_flight: dict[str, frozenset[str]] = {}
_uncertain: dict[str, frozenset[str]] = {}
# Memory only (design §5.5): the done sends whose deferred removal is scheduled, by session; the loop that
# runs those removals (bound at the server start, before the load), and the tasks it runs.
_removal_pending: dict[str, frozenset[str]] = {}
_loop: asyncio.AbstractEventLoop | None = None
_removal_tasks: set[asyncio.Task] = set()


def _entry_of(state: dict) -> _Entry:
    """Index the sends by client id; the first send wins, as ``send_by_client_id`` reads them."""
    request_ids: dict[str, str] = {}
    for request_id, send in state["sends"].items():
        client_id = send["client_message_id"]
        if client_id is not None:
            request_ids.setdefault(client_id, request_id)
    return _Entry(state, request_ids)


def _entry(session_id: str) -> _Entry | None:
    with _lock:
        return _entries.get(session_id)


# -- Load and commit updates ---------------------------------------------------------------------


def load_live_set() -> None:
    """Replace the whole set with the committed rows: one query on the whole table.

    A row that is not schema 2 stops the load: the set never starts from rows it cannot read. Migrations
    run before it, so such a row was written after 0183 (by an older TwiCC, after a downgrade).
    It runs once, at the server start, before any send path: it replaces every session, so it drops every
    mark and every fence of the memory too. Then it runs the end check of every stored send
    (``check_send_end``): a removal lost with the previous process is scheduled again, on the loop
    ``bind_event_loop`` bound.
    """
    from twicc.core.models import AsyncQuestionState

    entries = {}
    for session_id, state in AsyncQuestionState.objects.values_list("session_id", "state"):
        if not isinstance(state, dict) or state.get("schema") != 2:
            raise RuntimeError(
                f"The async question row of session {session_id} is not schema 2. Migration 0183 is applied,"
                " so a later write stored this row in schema 1 (an older TwiCC, after a downgrade)."
                " Convert or delete this row."
            )
        entries[session_id] = _entry_of(state)
    with _lock:
        _entries.clear()
        _entries.update(entries)
        _fences.clear()
        _in_flight.clear()
        _uncertain.clear()
        _removal_pending.clear()
    for session_id, entry in entries.items():
        _check_sends(session_id, entry)


def reset_live_set() -> None:
    """An empty, loaded set, without fences, marks nor bound loop (tests)."""
    global _loop
    with _lock:
        _entries.clear()
        _fences.clear()
        _in_flight.clear()
        _uncertain.clear()
        _removal_pending.clear()
        _loop = None
        _removal_tasks.clear()


def _is_prepared(session_id: str, request_id: str) -> bool:
    """The stored send ``request_id`` is ``prepared``; the caller holds ``_lock``."""
    entry = _entries.get(session_id)
    send = entry.state["sends"].get(request_id) if entry is not None else None
    return send is not None and send["status"] == "prepared"


def _keep_prepared_marks(session_id: str) -> None:
    """End the ``uncertain`` marks of the sends that are no longer ``prepared``; the caller holds ``_lock``."""
    marks = _uncertain.get(session_id)
    if marks is None:
        return
    kept = frozenset(request_id for request_id in marks if _is_prepared(session_id, request_id))
    if kept:
        _uncertain[session_id] = kept
    else:
        del _uncertain[session_id]


def _store(session_id: str, entry: _Entry, kept_in_flight: tuple[str, ...] = ()) -> None:
    with _lock:
        _entries[session_id] = entry
        _keep_prepared_marks(session_id)
    # A send path can end between the write and its commit: the write kept these sends (done, but in flight
    # and not accepted), and their end mark saw the previous state.
    for request_id in kept_in_flight:
        check_send_end(session_id, request_id)


def _drop(session_ids: tuple[str, ...]) -> None:
    with _lock:
        for session_id in session_ids:
            _entries.pop(session_id, None)
            _fences.pop(session_id, None)
            _in_flight.pop(session_id, None)
            _uncertain.pop(session_id, None)
            _removal_pending.pop(session_id, None)


def replace_on_commit(session_id: str, state: dict, *, kept_in_flight: Iterable[str] = ()) -> None:
    """Make ``state`` the committed state of ``session_id`` when the current transaction commits.

    The copy and its index are built now: a later change of ``state`` does not reach the set, and a
    malformed state raises inside the transaction. The commit callback stores the entry, then runs the end
    check of ``kept_in_flight``: the done sends the write kept only because their send path ran.
    """
    entry = _entry_of(deepcopy(state))
    kept = tuple(kept_in_flight)
    transaction.on_commit(lambda: _store(session_id, entry, kept), robust=True)


def drop_sessions_on_commit(session_ids: Iterable[str]) -> None:
    """Remove the sessions when the current transaction commits (their rows go by cascade)."""
    ids = tuple(session_ids)
    if ids:
        transaction.on_commit(lambda: _drop(ids), robust=True)


# -- Readers -------------------------------------------------------------------------------------


def committed_state(session_id: str) -> dict | None:
    """A copy of the committed state of ``session_id``, ``None`` without row."""
    entry = _entry(session_id)
    return deepcopy(entry.state) if entry is not None else None


def has_state(session_id: str) -> bool:
    """``session_id`` is a question session: it has a committed row."""
    return _entry(session_id) is not None


def read_committed[T](session_id: str, reader: Callable[[dict | None], T]) -> T:
    """``reader(state)`` on the stored committed state (``None`` without row), with no copy.

    ``reader`` must be pure: it must not change the state or keep a reference to it. Its result must
    not hold a part of the state either (copy what it returns). It runs outside the lock: an entry is
    replaced, never changed in place.
    """
    entry = _entry(session_id)
    return reader(entry.state if entry is not None else None)


def _wants_user_lines(state: dict) -> bool:
    if state["legacy_origins"]:
        return True
    return any(batch["status"] == "ready" for batch in state["batches"].values())


def wants_user_lines(session_id: str) -> bool:
    """A ready batch or a ``legacy_origins`` entry: the user lines of the session must be extracted.

    A pending structured send does not count: its line is found by its client id
    (``is_pending_client_id``).
    """
    entry = _entry(session_id)
    return entry is not None and _wants_user_lines(entry.state)


def _send_for_client(entry: _Entry | None, client_id: str | None) -> dict | None:
    if entry is None or client_id is None:
        return None
    request_id = entry.request_ids.get(client_id)
    return entry.state["sends"][request_id] if request_id is not None else None


def is_pending_client_id(session_id: str, client_id: str | None) -> bool:
    """``client_id`` is the client id of a ``prepared`` or ``uncertain`` structured send."""
    send = _send_for_client(_entry(session_id), client_id)
    return send is not None and send["status"] in _LINKABLE


def has_ready_batch_not_after(session_id: str, at: str) -> bool:
    """A ready batch is not after ``at`` (ISO 8601): a plain human send admitted at ``at`` can resolve it."""
    entry = _entry(session_id)
    return entry is not None and ready_not_after(entry.state, at)


def fence(session_id: str, request_ids: Iterable[str]) -> None:
    """Fence ``request_ids``: a later send with one of them is not admitted."""
    added = frozenset(request_ids)
    if not added:
        return
    with _lock:
        _fences[session_id] = _fences.get(session_id, frozenset()) | added


def is_fenced(session_id: str, request_id: str) -> bool:
    with _lock:
        return request_id in _fences.get(session_id, ())


def mark_in_flight(session_id: str, request_id: str) -> None:
    """The send path of the structured send ``request_id`` runs (set just before its prepare)."""
    with _lock:
        _in_flight[session_id] = _in_flight.get(session_id, frozenset()) | {request_id}


def end_in_flight(session_id: str, request_id: str) -> None:
    """The send path of ``request_id`` ends: it leaves the session gate, after its last outcome write.

    Then the end check runs: a send whose facts completed during its flight can leave now.
    """
    with _lock:
        _remove_mark(_in_flight, session_id, request_id)
    check_send_end(session_id, request_id)


def in_flight(session_id: str, request_id: str) -> bool:
    with _lock:
        return request_id in _in_flight.get(session_id, ())


def _remove_mark(marks: dict[str, frozenset[str]], session_id: str, request_id: str) -> None:
    """Remove ``request_id`` from the marks of ``session_id``; the caller holds ``_lock``."""
    kept = marks.get(session_id, frozenset()) - {request_id}
    if kept:
        marks[session_id] = kept
    else:
        marks.pop(session_id, None)


def _path_allows_end(session_id: str, request_id: str, status: str) -> bool:
    """End condition (0): the send path ended, or the status is ``accepted``; the caller holds ``_lock``."""
    return status == "accepted" or request_id not in _in_flight.get(session_id, ())


def end_allowed(session_id: str, request_id: str, status: str) -> bool:
    """End condition (0) of the structured send ``request_id`` with the stored ``status`` (design §5.9).

    Its send path ended, or its status is already ``accepted`` (final; a later outcome write on a missing
    send is a no-op).
    """
    with _lock:
        return _path_allows_end(session_id, request_id, status)


def mark_uncertain(session_id: str, request_id: str) -> None:
    """The delivery of the ``prepared`` send ``request_id`` is unknown; any other send gets no mark."""
    with _lock:
        if _is_prepared(session_id, request_id):
            _uncertain[session_id] = _uncertain.get(session_id, frozenset()) | {request_id}


def has_uncertain_mark(session_id: str, request_id: str) -> bool:
    with _lock:
        return request_id in _uncertain.get(session_id, ())


# -- End of a structured send (§5.5) --------------------------------------------------------------


def bind_event_loop(loop: asyncio.AbstractEventLoop) -> None:
    """The loop that runs the deferred removals; the server binds it before ``load_live_set``."""
    global _loop
    with _lock:
        _loop = loop


def _check_sends(session_id: str, entry: _Entry) -> None:
    for request_id in entry.state["sends"]:
        check_send_end(session_id, request_id)


def check_send_end(session_id: str, request_id: str) -> None:
    """Schedule the removal of the stored send ``request_id`` when it is done; memory only.

    Done: ``send_is_done`` and end condition (0). A send with a scheduled removal (``removal_pending``)
    schedules nothing more. The task runs on the bound loop (``call_soon_threadsafe``: a commit callback
    can run on the compute worker thread while the writer lock is still held, and the lock is not
    reentrant). Without a loop, or with a closed one, nothing is scheduled: the next load checks again.
    """
    with _lock:
        entry = _entries.get(session_id)
        send = entry.state["sends"].get(request_id) if entry is not None else None
        if (
            send is None
            or request_id in _removal_pending.get(session_id, ())
            or not _path_allows_end(session_id, request_id, send["status"])
            or not send_is_done(entry.state, send)
        ):
            return
        loop = _loop
        if loop is None or loop.is_closed():
            return
        _removal_pending[session_id] = _removal_pending.get(session_id, frozenset()) | {request_id}
    try:
        # A fresh context: a commit callback runs inside the writer's ``sync_to_async`` thread, whose context
        # holds asgiref's executor marker and the writer lease; the task must inherit neither.
        loop.call_soon_threadsafe(schedule_removal, session_id, request_id, context=contextvars.Context())
    except RuntimeError:  # The loop closed meanwhile (shutdown).
        _end_removal(session_id, request_id)


def _end_removal(session_id: str, request_id: str) -> None:
    with _lock:
        _remove_mark(_removal_pending, session_id, request_id)


def schedule_removal(session_id: str, request_id: str) -> None:
    """Start the removal task of ``request_id``; runs on the bound loop."""
    # From an empty context (see ``check_send_end``), in its own lane: not the shared thread.
    task = thread_lane_task("question-live-set", removal_task(session_id, request_id), fresh=True)
    _removal_tasks.add(task)
    task.add_done_callback(_removal_tasks.discard)


async def removal_task(session_id: str, request_id: str) -> None:
    """Remove the done send under the writer lock (``remove_done_send`` checks it again on the row).

    The ``removal_pending`` mark ends with the task, on success or failure: a failed removal is checked
    again by the next load.
    """
    from asgiref.sync import sync_to_async

    from twicc.core.services import async_questions
    from twicc.providers.db_writer import run_under_db_write_lock

    try:
        await run_under_db_write_lock(lambda: sync_to_async(async_questions.remove_done_send)(session_id, request_id))
    except Exception:
        logger.exception("Cannot remove the done structured send %s of session %s", request_id, session_id)
    finally:
        _end_removal(session_id, request_id)


def removal_pending(session_id: str, request_id: str) -> bool:
    with _lock:
        return request_id in _removal_pending.get(session_id, ())


def send_status(session_id: str, request_id: str) -> str | None:
    """The status of the stored structured send ``request_id``, ``None`` when none is stored."""
    entry = _entry(session_id)
    if entry is None:
        return None
    send = entry.state["sends"].get(request_id)
    return send["status"] if send is not None else None


def request_proved_accepted(session_id: str, request_id: str) -> bool:
    """A tombstone proves that the structured send ``request_id`` was accepted (``tombstone_proves``).

    It answers for a send that is no longer stored (design §5.5, §5.10): a ``sent`` tombstone it resolved,
    or a tombstone that lists it in ``also_sent``. A dismissal id proves nothing.
    """
    entry = _entry(session_id)
    return entry is not None and any(
        tombstone_proves(batch, request_id) for batch in entry.state["batches"].values()
    )


def unpublished_send_for_client(session_id: str, client_id: str) -> str | None:
    """The ``request_id`` of the structured send with ``client_id`` and no ``published``, else ``None``."""
    entry = _entry(session_id)
    send = _send_for_client(entry, client_id)
    if send is None or send.get("published"):
        return None
    return entry.request_ids[client_id]


def compute_hint(session_id: str) -> dict | None:
    """What a batch compute needs to extract only the facts that can change the row; ``None`` without row."""
    entry = _entry(session_id)
    if entry is None:
        return None
    state = entry.state
    return {
        "known_ids": list(state["batches"]),
        "live": _wants_user_lines(state),
        "client_ids": [
            send["client_message_id"]
            for send in state["sends"].values()
            if send["status"] in _LINKABLE and send["client_message_id"] is not None
        ],
    }


def memory_snapshot(session_id: str, *, item_ids: Iterable[str] = ()) -> dict:
    """The UI snapshot from memory, without the widget flag; ``revision`` 0 without row."""
    entry = _entry(session_id)
    # ``snapshot_of`` copies what it returns: the stored state needs no copy here.
    return snapshot_of(entry.state if entry is not None else None, widget_enabled=None, item_ids=item_ids)
