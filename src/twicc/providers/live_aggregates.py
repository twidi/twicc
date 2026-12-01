"""Bounded source counts and native-root statistics invalidations."""

from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import NamedTuple

from django.db import connection

from twicc.core.enums import ItemKind
from twicc.core.models import Session, SessionItem
from twicc.core.prepared_queries import PreparedList, PreparedValues

COST_QUANTUM = Decimal("0.000001")


class ItemContribution(NamedTuple):
    session_id: str
    project_id: str
    provider: str
    timestamp: datetime | None
    kind: str | None
    cost: Decimal | None


class SessionContribution(NamedTuple):
    session_id: str
    project_id: str
    provider: str
    parent_session_id: str | None
    type: str
    hidden: bool
    created_at: datetime | None
    user_message_count: int
    storage_incarnation: str = ""


def persisted_cost(value: Decimal | str | float | None) -> Decimal | None:
    """SQLite does not enforce DecimalField scale at write time."""
    return None if value is None else Decimal(str(value)).quantize(COST_QUANTUM)


def session_contribution(session: Session) -> SessionContribution:
    return SessionContribution(session.id, session.project_id, session.provider, session.parent_session_id,
                               session.type, session.hidden, session.created_at, session.user_message_count,
                               session.storage_incarnation)


_CONTRIBUTION_FIELDS = ('session_id', 'session__project_id', 'session__provider', 'timestamp', 'kind', 'cost')


def item_contributions(queryset) -> list[ItemContribution]:
    """Read persisted Decimal values, never unrounded provider calculations."""
    return [ItemContribution(*row) for row in queryset.order_by().values_list(*_CONTRIBUTION_FIELDS)]


# The contributions every live slice reads, by line, compiled once (``twicc.core.prepared_queries``).
_LINE_CONTRIBUTIONS = PreparedValues(
    lambda session_id, lines: SessionItem.objects.filter(session_id=session_id, line_num__in=lines)
    .order_by().values_list('line_num', *_CONTRIBUTION_FIELDS),
    session_id='\0prepared-session', lines=PreparedList(int),
)


# The roots of a slice's statistics invalidation that still exist, compiled once per count (no statement
# for none, as with the QuerySet). Sorted by the caller: no ordering.
_EXISTING_SESSIONS = PreparedValues(
    lambda ids: Session.objects.filter(pk__in=ids).order_by().values_list('id'), ids=PreparedList(str),
)


def session_line_contributions(session_id: str, line_nums) -> dict[int, ItemContribution]:
    """:func:`item_contributions` of the session's items at ``line_nums``, by line number, in one read."""
    return {row[0]: ItemContribution(*row[1:]) for row in _LINE_CONTRIBUTIONS(session_id=session_id, lines=line_nums)}


def inserted_item_contribution(session, item) -> ItemContribution:
    """The contribution of a row a live slice just inserted, from the values it inserted.

    The same values :func:`item_contributions` reads back: the slice rounds ``cost`` as the
    database stores it (:func:`persisted_cost`) before the insert, and ``kind`` is the plain string
    (an enum member hashes apart from its value, and the contributions are counted).
    """
    return ItemContribution(session.id, session.project_id, session.provider, item.timestamp,
                            None if item.kind is None else str(item.kind), item.cost)


def changed_roots(before_items, after_items, before_sessions, after_sessions) -> frozenset[str]:
    """Resolve relevant bounded source changes through native parent ownership."""
    from twicc.providers.contribution_revisions import _native_root

    before = {s.session_id: s for s in before_sessions}
    after = {s.session_id: s for s in after_sessions}
    def relevant(items):
        return Counter(i for i in items if i.cost is not None or i.kind == ItemKind.USER_MESSAGE)
    old_items, new_items = relevant(before_items), relevant(after_items)
    changed = {i.session_id for i in (old_items - new_items) | (new_items - old_items)}
    for sid in before.keys() | after.keys():
        old, new = before.get(sid), after.get(sid)
        if old is None or new is None or (old._replace(created_at=None) != new._replace(created_at=None)
              or (old.created_at != new.created_at and (old.user_message_count or new.user_message_count))):
            changed.add(sid)
    roots = set()
    for sid in sorted(changed):
        for states in (before, after):
            state = states.get(sid)
            if state is None:
                row = Session.objects.filter(pk=sid).first()
                state = session_contribution(row) if row is not None else None
            if state is not None and (root := _native_root(state, states)) is not None:
                roots.add(root.session_id)
    return frozenset(roots)


def apply_message_count_changes(before_items, after_items) -> None:
    """Retain the bounded source count even while background metadata is partial."""
    if not connection.in_atomic_block:
        raise RuntimeError('Message count changes require a caller-owned transaction')
    counts = defaultdict(int)
    for sign, items in ((-1, before_items), (1, after_items)):
        for item in items:
            counts[item.session_id] += sign * (item.kind == ItemKind.USER_MESSAGE)
    for sid, delta in counts.items():
        if delta:
            current = Session.objects.filter(pk=sid).values_list('user_message_count', flat=True).first()
            if current is not None:
                Session.objects.filter(pk=sid).update(user_message_count=max(0, current + delta))


def changed_daily_keys(before_items, after_items, before_sessions, after_sessions):
    """The daily activity keys these changes can affect, or ``None`` when any day may change.

    A daily row counts user messages and sums item costs by item day, and counts a session on
    its creation day once it has a user message. So the keys are the days of the changed items
    and, for a changed user message, its session's creation day (the message count, applied
    from these items, may cross zero). A new session adds only its creation day, once it has a
    user message: its items count through their own changes. A creation date set or moved (a
    session's first slice sets it) moves that session count only: its old and new creation days.
    Any other session change (a gone session, visibility, type, parent, project) may move every
    day. Attribution (agent and workflow links) never moves a day: no daily row reads it.
    """
    from twicc.providers.contribution_revisions import DailyKey

    def both(project_id, provider, moment):
        day = moment.astimezone(UTC).date()
        return DailyKey(project_id, provider, day), DailyKey(None, provider, day)

    before = {s.session_id: s for s in before_sessions}
    after = {s.session_id: s for s in after_sessions}
    keys = set()
    for sid in before.keys() | after.keys():
        old, new = before.get(sid), after.get(sid)
        if old is None and new is not None:
            if new.user_message_count > 0 and new.created_at is not None:
                keys.update(both(new.project_id, new.provider, new.created_at))
            continue
        if old is None or new is None or (old._replace(user_message_count=0, created_at=None)
                                          != new._replace(user_message_count=0, created_at=None)):
            return None
        if old.created_at != new.created_at:
            for state in (old, new):
                if state.created_at is not None and state.user_message_count > 0:
                    keys.update(both(state.project_id, state.provider, state.created_at))
    def relevant(items):
        return Counter(i for i in items if i.cost is not None or i.kind == ItemKind.USER_MESSAGE)
    old_items, new_items = relevant(before_items), relevant(after_items)
    for item in (old_items - new_items) | (new_items - old_items):
        if item.timestamp is not None:
            keys.update(both(item.project_id, item.provider, item.timestamp))
        if item.kind == ItemKind.USER_MESSAGE:
            session = after.get(item.session_id) or before.get(item.session_id)
            if session is None:
                return None
            if session.created_at is not None:
                keys.update(both(session.project_id, session.provider, session.created_at))
    return keys


def apply_contribution_changes(
    before_items, after_items, *, before_sessions, after_sessions, attribution_changed=False,
) -> None:
    """Commit source counts and one durable invalidation per affected native root.

    ``attribution_changed`` (agent or workflow links) invalidates the session's root even without a
    cost or activity change; it moves no daily row, whose days still come from the changed items.
    """
    if not connection.in_atomic_block:
        raise RuntimeError('Contribution changes require a caller-owned transaction')
    from twicc.providers.statistics_queue import append_roots

    apply_message_count_changes(before_items, after_items)
    roots = changed_roots(before_items, after_items, () if attribution_changed else before_sessions, after_sessions)
    # Deleted roots cannot be calculated. Historical removal is a separate path.
    append_roots(sorted(row[0] for row in _EXISTING_SESSIONS(ids=roots)),
                 daily_keys=changed_daily_keys(before_items, after_items, before_sessions, after_sessions))


def enqueue_sessions(session_ids) -> None:
    """Invalidate native roots for attribution-only mutations in this transaction."""
    from twicc.providers.statistics_queue import append_roots

    states = [session_contribution(s) for s in Session.objects.filter(pk__in=set(session_ids))]
    append_roots(sorted(changed_roots((), (), (), states)))
