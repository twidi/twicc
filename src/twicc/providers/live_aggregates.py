"""Bounded source counts and native-root statistics invalidations."""

from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import NamedTuple

from django.db import connection

from twicc.core.enums import ItemKind
from twicc.core.models import Session, SessionItem
from twicc.core.prepared_models import prepared_first, prepared_first_values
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
                # One prepared statement (``twicc.core.prepared_models``): the row ``.first()`` loads.
                row = prepared_first(Session, sid)
                state = session_contribution(row) if row is not None else None
            if state is not None and (root := _native_root(state, states)) is not None:
                roots.add(root.session_id)
    return frozenset(roots)


def apply_message_count_changes(before_items, after_items) -> frozenset[str]:
    """Retain the bounded source count even while background metadata is partial.

    Returns the sessions whose stored count crossed zero (from zero to more, or back to zero):
    only they start or stop counting on their creation day.
    """
    if not connection.in_atomic_block:
        raise RuntimeError('Message count changes require a caller-owned transaction')
    counts = defaultdict(int)
    for sign, items in ((-1, before_items), (1, after_items)):
        for item in items:
            counts[item.session_id] += sign * (item.kind == ItemKind.USER_MESSAGE)
    crossed = set()
    for sid, delta in counts.items():
        if delta:
            row = prepared_first_values(Session, sid, ('user_message_count',))
            current = None if row is None else row[0]
            if current is not None:
                count = max(0, current + delta)
                Session.objects.filter(pk=sid).update(user_message_count=count)
                if (current > 0) != (count > 0):
                    crossed.add(sid)
    return frozenset(crossed)


def changed_daily_keys(before_items, after_items, before_sessions, after_sessions, crossed=None):
    """The daily activity keys these changes can affect, each with the sessions whose cost items
    changed on its day, or ``None`` when any day may change.

    A daily row counts user messages and sums item costs by item day, and counts a session on
    its creation day once it has a user message. So the keys are the days of the changed items
    and, for a session whose message count crossed zero, its creation day. ``crossed``: those
    sessions (:func:`apply_message_count_changes`); ``None`` when unknown: the creation day of
    every session with a changed user message. A new session adds only its creation day, once it
    has a user message: its items count through their own changes. A creation date set or moved
    (a session's first slice sets it) moves that session count only: its old and new creation
    days. Any other session change (a gone session, visibility, type, parent, project) may move
    every day. Attribution (agent and workflow links) never moves a day: no daily row reads it.

    Each key maps to the sessions of its changed items that hold a cost (before or after the
    change): the statistics reader re-reads only their costs of that day. A key added for a
    message count or a session count maps to no session.
    """
    from twicc.providers.contribution_revisions import DailyKey

    keys = {}

    def add(project_id, provider, moment, session_id=None):
        day = moment.astimezone(UTC).date()
        for key in (DailyKey(project_id, provider, day), DailyKey(None, provider, day)):
            sessions = keys.setdefault(key, set())
            if session_id is not None:
                sessions.add(session_id)

    before = {s.session_id: s for s in before_sessions}
    after = {s.session_id: s for s in after_sessions}
    for sid in before.keys() | after.keys():
        old, new = before.get(sid), after.get(sid)
        if old is None and new is not None:
            if new.user_message_count > 0 and new.created_at is not None:
                add(new.project_id, new.provider, new.created_at)
            continue
        if old is None or new is None or (old._replace(user_message_count=0, created_at=None)
                                          != new._replace(user_message_count=0, created_at=None)):
            return None
        if old.created_at != new.created_at:
            for state in (old, new):
                if state.created_at is not None and state.user_message_count > 0:
                    add(state.project_id, state.provider, state.created_at)
    def relevant(items):
        return Counter(i for i in items if i.cost is not None or i.kind == ItemKind.USER_MESSAGE)
    old_items, new_items = relevant(before_items), relevant(after_items)
    for item in (old_items - new_items) | (new_items - old_items):
        if item.timestamp is not None:
            add(item.project_id, item.provider, item.timestamp, item.session_id if item.cost is not None else None)
        if item.kind == ItemKind.USER_MESSAGE:
            session = after.get(item.session_id) or before.get(item.session_id)
            if session is None:
                return None
            if session.created_at is not None and (crossed is None or item.session_id in crossed):
                add(session.project_id, session.provider, session.created_at)
    return {key: frozenset(sessions) for key, sessions in keys.items()}


def apply_contribution_changes(
    before_items, after_items, *, before_sessions, after_sessions, attribution_changed=False,
) -> None:
    """Commit source counts and one durable invalidation per affected native root.

    ``attribution_changed`` (agent or workflow links) invalidates the session's root even without a
    cost or activity change; it moves no daily row, whose days still come from the changed items.
    """
    if not connection.in_atomic_block:
        raise RuntimeError('Contribution changes require a caller-owned transaction')
    from twicc.providers.statistics_queue import append_roots, note_changed_cost_sessions

    crossed = apply_message_count_changes(before_items, after_items)
    roots = changed_roots(before_items, after_items, () if attribution_changed else before_sessions, after_sessions)
    # A cost item without a timestamp counts on no day: no daily key names its session. Its session's cost
    # marker is reset with it, so a read that sees it sums the session's whole life (the statistics reader
    # otherwise keeps the sum outside the live day, ``statistics_prepare.OwnCostBases``), and it is noted.
    # Its entry forces its session too: the statistics reader reads again only the members a batch names
    # (``statistics_prepare.TreeCache``), and a note lands after the commit, so a batch can miss it.
    undated = {item.session_id for item in _changed_cost_items(before_items, after_items) if item.timestamp is None}
    before_projects = {s.session_id: s.project_id for s in before_sessions}
    former = {before_projects[s.session_id] for s in after_sessions
              if s.session_id in before_projects and before_projects[s.session_id] != s.project_id}
    # Deleted roots cannot be calculated. Historical removal is a separate path.
    append_roots(sorted(row[0] for row in _EXISTING_SESSIONS(ids=roots)), force_cost_session_ids=undated,
                 former_project_ids=tuple(sorted(former)),
                 daily_keys=changed_daily_keys(before_items, after_items, before_sessions, after_sessions,
                                               crossed=crossed))
    if undated:
        Session.objects.filter(pk__in=undated).update(items_cost_computed_through_at=None)
    # A gone session's cost items left with it, and a deleted tree leaves no root to queue:
    # the statistics reader's cost caches drop them (``statistics_prepare.CostPartials``).
    note_changed_cost_sessions(undated | ({s.session_id for s in before_sessions} - {s.session_id for s in after_sessions}))


def _changed_cost_items(before_items, after_items):
    """The items holding a cost, before or after the change, that the change added, removed or altered."""
    old = Counter(item for item in before_items if item.cost is not None)
    new = Counter(item for item in after_items if item.cost is not None)
    return (old - new) | (new - old)


def enqueue_sessions(session_ids, *, days_unchanged: bool = False) -> None:
    """Invalidate native roots for attribution-only mutations in this transaction.

    ``days_unchanged``: the mutation reaches no daily row (a workflow row: the daily rows count user
    messages, sessions and item costs only), so the roots are queued with no day to read; their tree
    and workflow costs are still recalculated. Otherwise every day of their trees is read again.
    """
    from twicc.providers.statistics_queue import append_roots

    states = [session_contribution(s) for s in Session.objects.filter(pk__in=set(session_ids))]
    append_roots(sorted(changed_roots((), (), (), states)), daily_keys={} if days_unchanged else None)


def upsert_workflow_run(run_id: str, session_id: str, raw_json: str) -> None:
    """Upsert a workflow run by ``run_id`` and queue its statistics, in the caller's transaction.

    A run resumed from another session (same ``run_id``) moves the row to that session, keeping its id: the
    statistics reader follows new workflow rows only by id (``statistics_prepare.TreeCache``), so both
    sessions' roots are queued without days, and both trees are read again in full (the run leaves one tree's
    workflows and joins the other's). Otherwise the save reaches no daily row (``enqueue_sessions``).
    """
    from twicc.core.models import Workflow

    previous = Workflow.objects.filter(run_id=run_id).values_list('session_id', flat=True).first()
    Workflow.objects.update_or_create(run_id=run_id, defaults={'session_id': session_id, 'raw_json': raw_json})
    if previous is not None and previous != session_id:
        enqueue_sessions([previous, session_id])
    else:
        enqueue_sessions([session_id], days_unchanged=True)
