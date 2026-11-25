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
  after its prepare, ended when the path leaves the session gate), and ``uncertain`` when its delivery
  became unknown while it was ``prepared``. The row keeps ``prepared``: no reader of the row tells the two
  apart, and the mark keeps the rank guard (a later ``rejected`` never removes it). An ``uncertain`` mark
  ends when its send leaves ``prepared`` (linked, accepted or removed) or with its session.
"""

import threading
from collections.abc import Callable, Iterable
from copy import deepcopy
from typing import NamedTuple

from django.db import transaction

from twicc.providers.codex.question_rules import _LINKABLE, ready_batches, ready_not_after, snapshot_of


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

    A row that is not schema 2 stops the load: the set never starts from rows it cannot read.
    """
    from twicc.core.models import AsyncQuestionState

    entries = {}
    for session_id, state in AsyncQuestionState.objects.values_list("session_id", "state"):
        if not isinstance(state, dict) or state.get("schema") != 2:
            raise RuntimeError(
                f"The async question row of session {session_id} is not schema 2: run migrate (0183)"
            )
        entries[session_id] = _entry_of(state)
    with _lock:
        _entries.clear()
        _entries.update(entries)


def reset_live_set() -> None:
    """An empty, loaded set, without fences nor marks (tests)."""
    with _lock:
        _entries.clear()
        _fences.clear()
        _in_flight.clear()
        _uncertain.clear()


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


def _store(session_id: str, entry: _Entry) -> None:
    with _lock:
        _entries[session_id] = entry
        _keep_prepared_marks(session_id)


def _replace(session_id: str, state: dict) -> None:
    """Store a copy of ``state`` at once, without transaction (the ``put_state`` test helper)."""
    _store(session_id, _entry_of(deepcopy(state)))


def _drop(session_ids: tuple[str, ...]) -> None:
    with _lock:
        for session_id in session_ids:
            _entries.pop(session_id, None)
            _fences.pop(session_id, None)
            _in_flight.pop(session_id, None)
            _uncertain.pop(session_id, None)


def replace_on_commit(session_id: str, state: dict) -> None:
    """Make ``state`` the committed state of ``session_id`` when the current transaction commits.

    The copy and its index are built now: a later change of ``state`` does not reach the set, and a
    malformed state raises inside the transaction. The commit callback only stores the entry.
    """
    entry = _entry_of(deepcopy(state))
    transaction.on_commit(lambda: _store(session_id, entry), robust=True)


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
    return bool(state["legacy_origins"]) or bool(ready_batches(state))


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
    """The send path of the structured send ``request_id`` runs (set right after its prepare)."""
    with _lock:
        _in_flight[session_id] = _in_flight.get(session_id, frozenset()) | {request_id}


def end_in_flight(session_id: str, request_id: str) -> None:
    """The send path of ``request_id`` ends: it leaves the session gate, after its last outcome write."""
    with _lock:
        marks = _in_flight.get(session_id, frozenset()) - {request_id}
        if marks:
            _in_flight[session_id] = marks
        else:
            _in_flight.pop(session_id, None)


def in_flight(session_id: str, request_id: str) -> bool:
    with _lock:
        return request_id in _in_flight.get(session_id, ())


def mark_uncertain(session_id: str, request_id: str) -> None:
    """The delivery of the ``prepared`` send ``request_id`` is unknown; any other send gets no mark."""
    with _lock:
        if _is_prepared(session_id, request_id):
            _uncertain[session_id] = _uncertain.get(session_id, frozenset()) | {request_id}


def has_uncertain_mark(session_id: str, request_id: str) -> bool:
    with _lock:
        return request_id in _uncertain.get(session_id, ())


def send_status(session_id: str, request_id: str) -> str | None:
    """The status of the stored structured send ``request_id``, ``None`` when none is stored."""
    entry = _entry(session_id)
    if entry is None:
        return None
    send = entry.state["sends"].get(request_id)
    return send["status"] if send is not None else None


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
