"""Durable root invalidations owned by the source writer transaction."""

import asyncio
import threading
from datetime import date
from collections.abc import Callable, Iterable, Mapping
from typing import NamedTuple

from django.db import connection, transaction

from twicc.core.prepared_queries import PreparedValues
from twicc.providers.contribution_revisions import DailyKey

from twicc.core.models import StatisticsQueueEntry


class QueueBatch(NamedTuple):
    max_id: int
    root_ids: tuple[str, ...]
    force_cost_session_ids: tuple[str, ...] = ()
    # ``(root_id, daily keys)`` for each root whose every entry named the days it changed;
    # any other root recalculates every day of its tree.
    root_daily_keys: tuple = ()
    # ``(day, session ids)`` for each day an entry named: the sessions whose cost items changed that
    # day (``twicc.providers.statistics_prepare.CostPartials``), or ``None`` when an entry named the day
    # without its sessions (the form of the earlier versions): that day's costs are read again in full.
    day_cost_sessions: tuple = ()
    former_projects: tuple[tuple[str, tuple[str, ...]], ...] = ()


def queued_daily_key(entry) -> tuple[DailyKey, tuple[str, ...] | None]:
    """One ``daily_keys`` entry of the queue: its key and the sessions whose costs changed, ``None`` if unknown.

    ``[project, provider, "YYYY-MM-DD", [session ids]]``, or ``[project, provider, "YYYY-MM-DD"]``
    as the versions before the session ids wrote it (entries can outlive an upgrade). The other way
    round, a checkout between the day keys and the session ids (unreleased: no tag holds either)
    refuses the 4-item entries and keeps its batch for retry: empty the queue table before going back.
    """
    project, provider, day, *sessions = entry
    return DailyKey(project, provider, date.fromisoformat(day)), (tuple(sessions[0]) if sessions else None)


_wakeup: tuple[asyncio.AbstractEventLoop, Callable[[], None]] | None = None


def install_queue_wakeup(callback: Callable[[], None] | None) -> None:
    """Bind the consumer callback on its owning main-process event loop."""
    global _wakeup
    _wakeup = (asyncio.get_running_loop(), callback) if callback is not None else None


def _notify_consumer() -> None:
    binding = _wakeup
    if binding is not None:
        loop, callback = binding
        if not loop.is_closed():
            loop.call_soon_threadsafe(callback)


def _daily_key_entries(daily_keys) -> list | None:
    """The queue JSON of ``daily_keys``: a mapping gives each key its sessions, a plain iterable of keys none."""
    if daily_keys is None:
        return None
    order = sorted(set(daily_keys), key=lambda key: (key.provider, key.day, key.project_id or ''))
    if isinstance(daily_keys, Mapping):
        return [[key.project_id, key.provider, key.day.isoformat(), sorted(set(daily_keys[key]))] for key in order]
    return [[key.project_id, key.provider, key.day.isoformat()] for key in order]


def append_roots(
    root_ids: Iterable[str], *, force_cost_session_ids: Iterable[str] = (), daily_keys=None,
    former_project_ids: Iterable[str] = (),
) -> None:
    """Append once per root in this call, atomically with the source writes.

    ``daily_keys``: the daily activity keys this change can affect, when the caller knows
    them; ``None`` recalculates every day of each root's tree. A mapping gives each key the
    sessions whose cost items changed on its day (the cost cache refreshes only those); a plain
    iterable of keys names no session, and the cost of each of its days is read again in full.
    """
    if not connection.in_atomic_block:
        raise RuntimeError('Statistics queue append requires the source writer transaction')
    roots = tuple(dict.fromkeys(root_ids))
    if not roots:
        return
    forced = sorted(set(force_cost_session_ids))
    former = sorted(set(former_project_ids)) or None
    keys = _daily_key_entries(daily_keys)
    StatisticsQueueEntry.objects.bulk_create(
        [StatisticsQueueEntry(root_session_id=root_id, force_cost_session_ids=forced, daily_keys=keys,
                              former_project_ids=former)
         for root_id in roots], batch_size=500,
    )
    transaction.on_commit(_notify_consumer)


# The sessions whose cost items changed without a queue entry that names them (a deleted tree has no root
# left to queue, a background compute applies its item rows before its tree completes), noted at commit
# for the statistics reader's cost cache. Process-local: the writer and the consumer share the process,
# and a restart empties the cache too. ``None``: too many to keep, the cache is read again in full.
CHANGED_COST_SESSIONS_LIMIT = 10_000
_changed_cost_sessions: set[str] | None = set()
_changed_cost_sessions_lock = threading.Lock()


def note_changed_cost_sessions(session_ids: Iterable[str]) -> None:
    """Tell the cost cache, once this transaction commits, that these sessions' cost items changed."""
    ids = frozenset(session_ids)
    if not ids:
        return

    def note():
        global _changed_cost_sessions
        with _changed_cost_sessions_lock:
            if _changed_cost_sessions is not None:
                _changed_cost_sessions.update(ids)
                if len(_changed_cost_sessions) > CHANGED_COST_SESSIONS_LIMIT:
                    _changed_cost_sessions = None

    transaction.on_commit(note)


def take_changed_cost_sessions() -> frozenset[str] | None:
    """The noted sessions since the last call (``None``: too many, read every cost again), and forget them."""
    global _changed_cost_sessions
    with _changed_cost_sessions_lock:
        taken, _changed_cost_sessions = _changed_cost_sessions, set()
    return None if taken is None else frozenset(taken)


def peek_changed_cost_sessions() -> frozenset[str] | None:
    """The noted sessions not taken yet, kept for the next :func:`take_changed_cost_sessions`."""
    with _changed_cost_sessions_lock:
        return None if _changed_cost_sessions is None else frozenset(_changed_cost_sessions)


# The consumer reads the queue once per batch (and at start or after a failure): compiled once
# (``twicc.core.prepared_queries``).
_LAST_ID = PreparedValues(lambda: StatisticsQueueEntry.objects.order_by('-id').values_list('id')[:1])
_ENTRIES = PreparedValues(
    lambda max_id: StatisticsQueueEntry.objects.filter(id__lte=max_id).order_by('id').values_list(
        'root_session_id', 'force_cost_session_ids', 'daily_keys', 'former_project_ids'),
    max_id=987_654_321,
)


def capture_queue() -> QueueBatch | None:
    """Capture a boundary and its roots in one read snapshot."""
    with transaction.atomic():
        last = _LAST_ID()
        if not last:
            return None
        max_id = last[0][0]
        roots, forced, keys, sessions = {}, set(), {}, {}
        former_projects = {}
        for root, session_ids, daily_keys, former in _ENTRIES(max_id=max_id):
            if former:
                former_projects.setdefault(root, set()).update(former)
            roots[root] = None
            forced.update(session_ids or ())
            if daily_keys is None:
                keys[root] = None  # One entry without days: every day of the root's tree.
                continue
            entries = [queued_daily_key(entry) for entry in daily_keys]
            for key, changed in entries:
                if changed is None:
                    sessions[key.day] = None  # Unknown sessions: the day's costs are read again in full.
                elif sessions.get(key.day, ()) is not None:
                    sessions[key.day] = {*sessions.get(key.day, ()), *changed}
            if keys.get(root, ()) is not None:
                keys[root] = {*keys.get(root, ()), *(key for key, _ in entries)}
        hinted = tuple((root, tuple(sorted(days, key=lambda key: (key.provider, key.day, key.project_id or ''))))
                       for root, days in keys.items() if days is not None)
        day_sessions = tuple((day, None if ids is None else tuple(sorted(ids))) for day, ids in sorted(sessions.items()))
        former = tuple((root, tuple(sorted(ids))) for root, ids in former_projects.items())
        return QueueBatch(max_id, tuple(roots), tuple(sorted(forced)), hinted, day_sessions, former)


def acknowledge_queue(max_id: int) -> None:
    """Remove only captured IDs inside the consumer publication transaction."""
    if not connection.in_atomic_block:
        raise RuntimeError('Statistics queue acknowledgement requires the writer transaction')
    StatisticsQueueEntry.objects.filter(id__lte=max_id).delete()
