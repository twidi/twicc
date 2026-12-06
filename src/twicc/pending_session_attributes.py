"""
Pending per-session structural attributes buffer.

Same pattern as :mod:`twicc.pending_agent_settings`, but for structural
attributes and annotations that fall outside the closed ``AgentSettings``
bundle: ``hidden``, ``mute_on_user_turn``, spawned-session links, and free-form
annotations.

When the CLI / WS handler decides those values, the ``Session`` row
does not exist yet — it will be created by the provider's file watcher
on the first JSONL line. This module bridges the gap with a simple
in-memory keyed store, identical in spirit to the agent-settings
buffer.

- :func:`set_pending_session_attributes` is called by the create-session
  service before the manager spawns the agent process;
- the watcher reads the entry when it creates the row, forwards the values
  to ``Session.objects.create(...)``, and drops the entry only once that
  transaction commits.

The absence of a pending entry is signalled by ``None``.

A reader on any thread that wants the row's value when the row exists reads
the row, else the entry, else the row again (:func:`read_creation_attributes`,
:func:`read_hidden_session_ids`). Until the commit, a reader on another
connection does not see the row, and the entry is still there. Just after the
commit the entry goes away, and the second row read sees the row. A reader that
wants the creation-time values reads the entry first, then the row
(``twicc.agent.base_agent.read_baseline_attributes``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import NamedTuple

from twicc.request_origin import RequestOrigin

logger = logging.getLogger(__name__)


class PendingSessionAttributes(NamedTuple):
    hidden: bool
    mute_on_user_turn: bool
    spawned_by_id: str | None
    spawn_root_id: str | None
    annotations: dict
    # TwiCC system-prompt addendum, composed at session creation time and
    # carried through to the row by the watcher. See the comment on
    # ``Session.system_prompt_addendum`` in :mod:`twicc.core.models`.
    system_prompt_addendum: str | None
    # Hybrid CLI mode flag. Only ever True when set through the trusted
    # human path (web UI); see ``Session.hybrid`` in :mod:`twicc.core.models`.
    hybrid: bool
    # Dockable-layout intention frozen onto ``Session.layout`` at creation
    # (resolved global/project default, or the web UI draft's seeded layout).
    # ``{}`` = single pane; falls through to the model default.
    layout: dict
    ephemeral: bool = False
    # Origin of the creating request (design 2026-10-14, section 6.6): ``session.created`` and its
    # flag rows are written by the watcher long after the request, so they take it from here.
    origin: RequestOrigin | None = None
    # Spawned session shown detached from its spawner in the sidebar tree
    # (``Session.tree_detached``); display only.
    tree_detached: bool = False
    # Session folder of a new projectless session (``Session.projectless_folder``),
    # None for any other session.
    projectless_folder: str | None = None


# session_id -> PendingSessionAttributes
_pending: dict[str, PendingSessionAttributes] = {}


def set_pending_session_attributes(
    session_id: str,
    *,
    hidden: bool = False,
    mute_on_user_turn: bool = False,
    spawned_by_id: str | None = None,
    spawn_root_id: str | None = None,
    annotations: dict | None = None,
    system_prompt_addendum: str | None = None,
    hybrid: bool = False,
    layout: dict | None = None,
    ephemeral: bool = False,
    origin: RequestOrigin | None = None,
    tree_detached: bool = False,
    projectless_folder: str | None = None,
) -> None:
    """Store pending structural attributes to be applied at row creation."""
    _pending[session_id] = PendingSessionAttributes(
        hidden=hidden,
        mute_on_user_turn=mute_on_user_turn,
        spawned_by_id=spawned_by_id,
        spawn_root_id=spawn_root_id,
        annotations=annotations or {},
        system_prompt_addendum=system_prompt_addendum,
        hybrid=hybrid,
        layout=layout or {},
        ephemeral=ephemeral,
        origin=origin,
        tree_detached=tree_detached,
        projectless_folder=projectless_folder,
    )
    logger.debug(
        "Set pending session attributes for %s: hidden=%s mute_on_user_turn=%s spawned_by_id=%s "
        "spawn_root_id=%s annotations_keys=%s addendum_len=%s hybrid=%s tree_detached=%s",
        session_id, hidden, mute_on_user_turn, spawned_by_id, spawn_root_id,
        [] if ephemeral else sorted((annotations or {}).keys()),
        len(system_prompt_addendum) if system_prompt_addendum else 0,
        hybrid, tree_detached,
    )


def pop_pending_session_attributes(
    session_id: str,
) -> PendingSessionAttributes | None:
    """Get and remove the pending attributes for a session, or ``None``."""
    return _pending.pop(session_id, None)


def rekey_pending_session_attributes(old_id: str, new_id: str) -> bool:
    """Move the whole pending entry from ``old_id`` to ``new_id`` (Codex draft -> canonical id).

    The entry moves as one object, so a field added to :class:`PendingSessionAttributes` later cannot
    be forgotten by the re-key. Returns whether there was an entry to move.
    """
    entry = _pending.pop(old_id, None)
    if entry is None:
        return False
    _pending[new_id] = entry
    return True


def get_pending_session_attributes(
    session_id: str,
) -> PendingSessionAttributes | None:
    """Read the pending attributes without consuming them, or ``None``.

    Use this from code that needs the creation-time values before the row
    exists (e.g. composing the system prompt addendum at agent start time).
    The watcher drops the entry once it commits the row: a reader that must
    also see that row uses :func:`read_creation_attributes`.
    """
    return _pending.get(session_id)


def is_pending_hidden(session_id: str) -> bool:
    """Whether a session with no row yet was created hidden."""
    pending = _pending.get(session_id)
    return pending is not None and pending.hidden


class CreationAttributes(NamedTuple):
    # Field name -> value, from the row or from the pending entry.
    values: dict
    # False when the values come from the pending entry: the row does not exist
    # yet (or is not committed yet), so a caller must not cache them.
    from_row: bool


def read_creation_attributes(
    session_id: str, fields: tuple[str, ...], *, pending_id: str | None = None,
) -> CreationAttributes | None:
    """Read creation attributes of a session from its row, else from its pending entry (sync, any thread).

    ``fields`` are names shared by the ``Session`` row and
    :class:`PendingSessionAttributes` (``hidden``, ``spawn_root_id``, ...).
    ``pending_id`` is the key of the pending entry when it differs from the
    session id (Codex draft id). ``None`` when neither the row nor an entry
    exists.

    The row is read again when no entry is found: the watcher drops the entry
    just after its commit, so a reader that missed the row before the commit
    and the entry after it finds the row on that second read. The row stays
    authoritative whenever it is visible.
    """
    from twicc.core.models import Session

    def from_row() -> CreationAttributes | None:
        row = Session.objects.filter(pk=session_id).values_list(*fields).first()
        return None if row is None else CreationAttributes(dict(zip(fields, row)), from_row=True)

    found = from_row()
    if found is not None:
        return found
    pending = _pending.get(pending_id or session_id)
    if pending is not None:
        return CreationAttributes({field: getattr(pending, field) for field in fields}, from_row=False)
    return from_row()


class SessionVisibilityFlags(NamedTuple):
    hidden: bool
    mute_on_user_turn: bool
    # False when no row exists yet: the flags come from the pending entry (or
    # default to visible / unmuted) and must not be cached.
    from_row: bool


def read_session_visibility_flags(session_id: str) -> SessionVisibilityFlags:
    """Read ``hidden`` / ``mute_on_user_turn`` for a live session (sync, any thread).

    The row only appears when the watcher ingests the first JSONL line, so a
    session created hidden reads as visible until then — and every broadcast
    it makes in that window escapes the hidden gates. The pending entry holds
    the creation-time flags for exactly that window
    (:func:`read_creation_attributes`).

    A session waiting on an auto-resume series past its first failure reads as
    muted (design 2026-12-02 §4.10): the failures of the resumed turns do not
    notify. Row path only: a pending entry has no series.
    """
    from twicc.agent.auto_resume import mutes_user_turn
    from twicc.core.models import Session

    row = Session.objects.filter(pk=session_id).values_list("hidden", "mute_on_user_turn", "auto_resume").first()
    if row is not None:
        return SessionVisibilityFlags(
            hidden=bool(row[0]),
            mute_on_user_turn=row[1] is True or mutes_user_turn(row[2]),
            from_row=True,
        )
    found = read_creation_attributes(session_id, ("hidden", "mute_on_user_turn"))
    if found is None:
        return SessionVisibilityFlags(hidden=False, mute_on_user_turn=False, from_row=False)
    return SessionVisibilityFlags(
        hidden=bool(found.values["hidden"]),
        mute_on_user_turn=found.values["mute_on_user_turn"] is True,
        from_row=found.from_row,
    )


def read_hidden_session_ids(session_ids: Iterable[str]) -> set[str]:
    """The hidden ones among ``session_ids``, with the pending flag for a session with no row (sync, any thread).

    Same order of reads as :func:`read_creation_attributes`, for many sessions:
    the rows, then the pending entries of the sessions with no row, then the
    rows again for the sessions with neither.
    """
    from twicc.core.models import Session

    ids = list(dict.fromkeys(session_ids))
    rows = dict(Session.objects.filter(id__in=ids).values_list("id", "hidden"))
    hidden = {session_id for session_id, is_hidden in rows.items() if is_hidden}
    unresolved = []
    for session_id in ids:
        if session_id in rows:
            continue
        pending = _pending.get(session_id)
        if pending is None:
            unresolved.append(session_id)
        elif pending.hidden:
            hidden.add(session_id)
    if unresolved:
        hidden.update(Session.objects.filter(id__in=unresolved, hidden=True).values_list("id", flat=True))
    return hidden


def read_system_prompt_addendum(session_id: str) -> str | None:
    """The TwiCC system-prompt addendum of a session: its row, else its pending entry (sync, any thread)."""
    found = read_creation_attributes(session_id, ("system_prompt_addendum",))
    return found.values["system_prompt_addendum"] if found is not None else None
