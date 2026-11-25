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
  lock is released. A caller never changes a state it reads or passes here.
- The readers are plain functions: call them directly from the event loop.
"""

import threading
from collections.abc import Iterable
from typing import NamedTuple

from django.db import transaction

from twicc.providers.codex.async_questions import _compare
from twicc.providers.codex.question_rules import _LINKABLE, ready_batches, snapshot_of


class _Entry(NamedTuple):
    """The committed state of one question session, with its ``client_message_id → request_id`` index."""

    state: dict
    request_ids: dict[str, str]


_lock = threading.Lock()
_entries: dict[str, _Entry] = {}
# Memory only (design D14): a fence ends with the process.
_fences: dict[str, frozenset[str]] = {}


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
    """Replace the whole set with the committed rows: one query on the whole table."""
    from twicc.core.models import AsyncQuestionState

    entries = {
        session_id: _entry_of(state)
        for session_id, state in AsyncQuestionState.objects.values_list("session_id", "state")
    }
    with _lock:
        _entries.clear()
        _entries.update(entries)


def reset_live_set() -> None:
    """An empty, loaded set, without fences (tests)."""
    with _lock:
        _entries.clear()
        _fences.clear()


def _replace(session_id: str, state: dict) -> None:
    entry = _entry_of(state)
    with _lock:
        _entries[session_id] = entry


def _drop(session_ids: tuple[str, ...]) -> None:
    with _lock:
        for session_id in session_ids:
            _entries.pop(session_id, None)


def replace_on_commit(session_id: str, state: dict) -> None:
    """Make ``state`` the committed state of ``session_id`` when the current transaction commits."""
    transaction.on_commit(lambda: _replace(session_id, state), robust=True)


def drop_sessions_on_commit(session_ids: Iterable[str]) -> None:
    """Remove the sessions when the current transaction commits (their rows go by cascade)."""
    ids = tuple(session_ids)
    if ids:
        transaction.on_commit(lambda: _drop(ids), robust=True)


# -- Readers -------------------------------------------------------------------------------------


def committed_state(session_id: str) -> dict | None:
    """The committed state of ``session_id``, ``None`` without row. Never change it."""
    entry = _entry(session_id)
    return entry.state if entry is not None else None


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
    if entry is None:
        return False
    admission = {"at": at}
    return any(_compare(batch, admission) <= 0 for batch in ready_batches(entry.state))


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
    return send["request_id"]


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
    return snapshot_of(committed_state(session_id), widget_enabled=None, item_ids=item_ids)
