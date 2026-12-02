"""Prepare selective own costs and launcher totals on a reader thread."""

import logging
import string
from collections import OrderedDict
from datetime import UTC, date, datetime, timedelta
from decimal import Context, Decimal
from threading import current_thread, main_thread
from time import monotonic
from typing import NamedTuple

from django.db import connection, transaction
from django.db.models import BooleanField, Count, ExpressionWrapper, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Lower, TruncDate

from twicc.core.models import DailyActivity, Session, SessionItem, SessionType, StatisticsQueueEntry, Workflow
from twicc.core.prepared_queries import PreparedList, PreparedValues
from twicc.core.query_hints import unindexed
from twicc.providers.compute_tree import load_native_tree, native_tree_links, order_native_tree
from twicc.providers.contribution_revisions import DailyKey
from twicc.providers.live_aggregates import persisted_cost
from twicc.providers.statistics_queue import take_changed_cost_sessions

logger = logging.getLogger(__name__)


class PreparedOwnCost(NamedTuple):
    session_id: str
    observed_at: datetime | None
    self_cost: Decimal | None
    storage_incarnation: str


class SessionCosts(NamedTuple):
    session_id: str
    self_cost: Decimal | None
    subagents_cost: Decimal | None
    total_cost: Decimal | None
    storage_incarnation: str | None = None


class PreparedTreeCosts(NamedTuple):
    own_updates: tuple[PreparedOwnCost, ...]
    session_costs: tuple[SessionCosts, ...]
    project_ids: tuple[str, ...]
    workflow_ids: tuple[int, ...]


# The fixed-shape reads of every batch's tree costs, compiled once (``twicc.core.prepared_queries``; a
# large tree's member lists share a padded shape). Their rows go to sets and dicts: no ordering.
_EXISTING = PreparedValues(
    lambda ids: Session.objects.filter(pk__in=ids).order_by().values_list('id'), ids=PreparedList(str),
)
_COST_FIELDS = ('project_id', 'storage_incarnation', 'last_updated_at', 'items_cost_computed_through_at',
                'self_cost', 'subagents_cost', 'total_cost')
_MEMBER_ROWS = PreparedValues(
    lambda ids: Session.objects.filter(pk__in=ids).order_by().values_list('id', 'mtime', *_COST_FIELDS),
    ids=PreparedList(str),
)
_OWN_COSTS = PreparedValues(
    lambda ids: SessionItem.objects.filter(session_id__in=ids, cost__isnull=False).order_by().values(
        'session_id').annotate(own_cost=Sum('cost')).values_list('session_id', 'own_cost'),
    ids=PreparedList(str),
)
_WORKFLOWS = PreparedValues(
    lambda ids: Workflow.objects.filter(session_id__in=ids).order_by('pk').values_list('pk'), ids=PreparedList(str),
)


def _surviving_roots(root_ids) -> tuple[str, ...]:
    """Ignore deleted queue inputs inside the caller's reader snapshot."""
    roots = tuple(dict.fromkeys(root_ids))
    surviving = {row[0] for row in _EXISTING(ids=roots)}
    return tuple(root for root in roots if root in surviving)


def _surviving_native_trees(root_ids):
    """Ignore deleted queue inputs inside the caller's reader snapshot.

    Validate every surviving tree normally. Malformed surviving membership must
    still fail the batch, so unfinished work cannot be acknowledged.
    """
    return tuple(load_native_tree(root) for root in _surviving_roots(root_ids))


def prepare_tree_costs(root_ids: tuple[str, ...], force_cost_session_ids=(), partials: 'CostPartials | None' = None,
                       unhinted_root_ids=(), day_cost_sessions=(), failed: bool = False) -> PreparedTreeCosts:
    """Use one thread-owned read snapshot, without writer admission.

    The statistics executor owns this thread and its Django connection.
    Explicit background IDs force a fresh sum even if an earlier calculator
    already restored the marker. Other equal or regressing timestamps retain
    cached own costs.

    Each tree is loaded as :func:`load_native_tree` loads it, with one read of its members' rows (their
    mtimes and costs) and its validated launcher parents reused for the accumulation.

    ``partials``: the consumer's cost cache. A changed member's own cost then adds the sum of its cost items
    outside the live UTC day, kept by :class:`OwnCostBases`, to its items of the live day, instead of summing
    every item of its life. Before the snapshot, the bases take what can have changed them since: a batch
    that failed since the last call (``failed``), the notes (:meth:`CostPartials.take_notes`), and the days
    the batch's entries name (``day_cost_sessions``, ``QueueBatch.day_cost_sessions``); in the snapshot, the
    members of ``unhinted_root_ids``, the roots queued without days (any of their items may have changed).
    """
    if current_thread() is main_thread():
        raise RuntimeError('Statistics preparation requires a dedicated reader thread')
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError('Statistics preparation requires its own read transaction')
    forced = set(force_cost_session_ids)
    bases = None
    if partials is not None:
        bases = partials.bases
        bases.begin()
        if failed:
            bases.drop_all()
        partials.take_notes()
        bases.take_hints(day_cost_sessions)
        # A session an entry names on another day than the live one: summed in full while the entry is queued
        # (a retry and a restart see it again), whether or not a stale base was read for it before.
        forced.update(bases.off_day_sessions(day_cost_sessions))
    unhinted = set(unhinted_root_ids)
    with transaction.atomic():
        trees, rows, parents = [], {}, {}
        for root in _surviving_roots(root_ids):
            tree_members, tree_parents = native_tree_links(root)
            mtimes = {}
            for sid, mtime, *values in _MEMBER_ROWS(ids=tree_members):
                mtimes[sid] = mtime
                rows[sid] = dict(zip(_COST_FIELDS, values))
            trees.append(order_native_tree(root, tree_members, tree_parents, mtimes))
            # Validated per tree: a member's launcher is in its own tree. A member without one attaches to its root.
            parents.update(tree_parents)
        members = tuple(dict.fromkeys(sid for tree in trees for sid in tree.member_ids))
        if bases is not None:
            bases.drop(sid for tree in trees if tree.root_id in unhinted for sid in tree.member_ids)
            # A member whose base left after a cost was read with it may have stored a wrong cost: summed again.
            forced.update(bases.suspects(members))
        changed = tuple(sid for sid in members if (
            sid in forced
            or rows[sid]['items_cost_computed_through_at'] is None
            or rows[sid]['last_updated_at'] is None
            or rows[sid]['last_updated_at'] > rows[sid]['items_cost_computed_through_at']
        ))
        if bases is None:
            sums = dict(_OWN_COSTS(ids=changed))
            summed = {sid: persisted_cost(sums.get(sid)) for sid in changed}
        else:
            summed = bases.own_costs(changed, {sid: rows[sid]['items_cost_computed_through_at'] for sid in changed},
                                     forced)
        own = {sid: summed[sid] if sid in summed else persisted_cost(rows[sid]['self_cost']) for sid in members}
        updates = tuple(PreparedOwnCost(
            sid, rows[sid]['last_updated_at'], own[sid], rows[sid]['storage_incarnation'],
        ) for sid in changed)
        costs = []
        for tree in trees:
            descendants = dict.fromkeys(tree.member_ids)
            for sid in tree.ordered_source_ids:
                subagents = descendants[sid]
                total = (own[sid] or Decimal(0)) + (subagents or Decimal(0))
                values = (own[sid], persisted_cost(subagents), persisted_cost(total) if total > 0 else None)
                # Only this consumer writes these columns: a session whose stored costs already
                # match needs no write (most of a large tree, at each batch).
                if values != (rows[sid]['self_cost'], rows[sid]['subagents_cost'], rows[sid]['total_cost']):
                    costs.append(SessionCosts(sid, *values, rows[sid]['storage_incarnation']))
                if sid != tree.root_id:
                    # Unlinked components attach once to the native root. Known
                    # launcher descendants accumulate into their direct parent.
                    parent = parents.get(sid, tree.root_id)
                    if own[sid] is not None or subagents is not None:
                        descendants[parent] = (descendants[parent] or Decimal(0)) + total
        projects = tuple(sorted({row['project_id'] for row in rows.values()}))
        workflows = tuple(row[0] for row in _WORKFLOWS(ids=members))
    return PreparedTreeCosts(updates, tuple(costs), projects, workflows)


class ActivityValues(NamedTuple):
    user_message_count: int
    session_count: int
    cost: Decimal


def _require_reader_thread():
    if current_thread() is main_thread():
        raise RuntimeError('Statistics preparation requires a dedicated reader thread')
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError('Statistics preparation requires its own read transaction')


def _reader_snapshot(function):
    """Give each executor operation an independent, thread-owned snapshot."""
    from functools import wraps

    @wraps(function)
    def wrapped(*args, **kwargs):
        _require_reader_thread()
        with transaction.atomic():
            return function(*args, **kwargs)
    return wrapped


@_reader_snapshot
def prepare_affected_days(root_ids: tuple[str, ...], partials: 'CostPartials | None' = None) -> tuple[DailyKey, ...]:
    """Every day the trees of ``root_ids`` count on, for roots queued without days.

    ``partials``: the consumer's cost cache, whose every cached day re-reads at its next use these trees'
    members it holds, and those this read finds with a cost item on it (:meth:`CostPartials.mark_stale`):
    an entry without days names no session, and a live entry of the same batch can name one of those days,
    which then takes its costs from the cache.
    """
    members = {sid for tree in _surviving_native_trees(root_ids) for sid in tree.member_ids}
    keys, found = set(), {}
    # Discover surviving dates even after visibility or hierarchy changes.
    # Eligibility belongs to prepare_daily, so formerly eligible days reach zero.
    rows = SessionItem.objects.filter(session_id__in=members, timestamp__isnull=False).filter(
        Q(cost__isnull=False) | Q(kind='user_message'),
    ).order_by().annotate(
        day=TruncDate('timestamp', tzinfo=UTC),
        costed=ExpressionWrapper(Q(cost__isnull=False), output_field=BooleanField()),
    ).values_list('session_id', 'session__project_id', 'session__provider', 'day', 'costed').distinct().iterator()
    for sid, project, provider, day, costed in rows:
        keys.update((DailyKey(project, provider, day), DailyKey(None, provider, day)))
        if costed:
            found.setdefault(day, set()).add(sid)
    if partials is not None:
        partials.mark_stale(members, found)
    for project, provider, created in Session.objects.filter(
        pk__in=members, created_at__isnull=False,
    ).values_list('project_id', 'provider', 'created_at'):
        day = created.astimezone(UTC).date()
        keys.update((DailyKey(project, provider, day), DailyKey(None, provider, day)))
    return tuple(sorted(keys, key=lambda key: (key.provider, key.day, key.project_id or '')))


def _aggregate_row(queryset, **aggregates):
    """``queryset.aggregate(**aggregates)`` as a ``values_list`` QuerySet that a prepared query can hold.

    A constant ``values()`` adds no ``GROUP BY``: the same statement as ``aggregate()``, one row.
    """
    return queryset.order_by().values(one=Value(1)).annotate(**aggregates).values_list(*aggregates)


_SAMPLE_START, _SAMPLE_END = datetime(2000, 1, 1, tzinfo=UTC), datetime(2000, 1, 2, tzinfo=UTC)
_DAY_SHAPES: dict[tuple[bool, ...], tuple[PreparedValues, PreparedValues, PreparedValues]] = {}


def _day_shape(scopes: tuple[bool, ...]):
    """The three reads of one provider's day, for keys in this order (``True``: global, ``False``: a project).

    A project's values are the day's aggregates restricted by a ``FILTER`` clause, next to the
    provider's (global) ones: the rows a read of that project alone selects, met in the same scan
    order, so the same counts and the same sums.
    """
    shape = _DAY_SHAPES.get(scopes)
    if shape is not None:
        return shape
    samples = {f'project{index}': f'\0prepared-project-{index}' for index, scope in enumerate(scopes) if not scope}

    def scoped(aggregate, field, project_field, projects):
        # ``COUNT(*)`` takes no filter: a project counts its non-null primary keys, every row.
        return {f'v{index}': aggregate(field) if scope
                else aggregate('pk' if field == '*' else field, filter=Q(**{project_field: projects[f'project{index}']}))
                for index, scope in enumerate(scopes)}

    def items(provider, start, end):
        return SessionItem.objects.filter(timestamp__gte=start, timestamp__lt=end).alias(
            day_provider=unindexed('session__provider')).filter(day_provider=provider)

    def messages(provider, start, end, **projects):
        return _aggregate_row(
            items(provider, start, end).filter(kind='user_message', session__hidden=False).alias(
                day_type=unindexed('session__type')).filter(day_type=SessionType.SESSION),
            **scoped(Count, '*', 'session__project_id', projects))

    def sessions(provider, start, end, **projects):
        # Same condition as ``idx_session_daily_created``: SQLite uses a partial index only then.
        return _aggregate_row(
            Session.objects.filter(provider=provider, created_at__gte=start, created_at__lt=end,
                                   type=SessionType.SESSION, hidden=False, user_message_count__gt=0),
            **scoped(Count, '*', 'project_id', projects))

    def costs(provider, start, end, **projects):
        # Match the partial cost indexes. SUM already ignores NULL costs.
        return _aggregate_row(items(provider, start, end).filter(cost__isnull=False),
                              **scoped(Sum, 'cost', 'session__project_id', projects))

    shape = _DAY_SHAPES[scopes] = tuple(
        PreparedValues(build, provider='\0prepared-provider', start=_SAMPLE_START, end=_SAMPLE_END, **samples)
        for build in (messages, sessions, costs))
    return shape


# ---------------------------------------------------------------------------
# The cost of each recent UTC day, per session
# ---------------------------------------------------------------------------

#: The UTC days :class:`CostPartials` keeps: the live day, the previous one, and two late ones.
COST_PARTIAL_DAYS = 4
#: A cached day is read again in full this long after its last full read, and any difference reported.
COST_PARTIAL_REBUILD_SECONDS = 15 * 60
#: Bounds of the sessions a cached day may wait to re-read before it leaves the cache (:func:`_stale_limit`).
COST_PARTIAL_STALE_MAX = 300
COST_PARTIAL_STALE_MIN = 16
# ``SUM`` of a cost column, as Django converts the float SQLite returns (``DatabaseOperations._create_decimal``).
_FLOAT_SUM = Context(prec=15)
# Wide enough to add per-session sums of 15 significant digits without any rounding.
_EXACT = Context(prec=60)
# The drift report compares the costs as the daily rows store them.
_STORED_COST = Decimal('0.000001')


class SessionDayCost(NamedTuple):
    provider: str
    project_id: str
    cost: Decimal  # The session's ``SUM`` of its cost items of the day, as Django converts it.


def _session_day_costs(start, end):
    """Each session's cost of the day, through the day index (``idx_item_cost_all``), with its provider and project."""
    return SessionItem.objects.filter(timestamp__gte=start, timestamp__lt=end, cost__isnull=False).order_by().values(
        'session_id').annotate(day_cost=Sum('cost')).values_list(
        'session_id', 'session__provider', 'session__project_id', 'day_cost')


def _sessions_day_costs(ids, start, end):
    """The listed sessions' costs of the day, each read through its own index range (``idx_item_cost_session``).

    One row per listed session that still exists, its cost ``NULL`` without a cost item that day.
    """
    day_cost = SessionItem.objects.filter(
        session_id=OuterRef('pk'), timestamp__gte=start, timestamp__lt=end, cost__isnull=False,
    ).order_by().values('session_id').annotate(day_cost=Sum('cost')).values('day_cost')
    return Session.objects.filter(pk__in=ids).order_by().values_list(
        'id', 'provider', 'project_id', Subquery(day_cost))


# Compiled once (``twicc.core.prepared_queries``). The queue read serves the drift report only.
_DAY_COSTS = PreparedValues(_session_day_costs, start=_SAMPLE_START, end=_SAMPLE_END)
_SESSIONS_DAY_COSTS = PreparedValues(_sessions_day_costs, ids=PreparedList(str), start=_SAMPLE_START,
                                     end=_SAMPLE_END)
_QUEUED_DAILY_KEYS = PreparedValues(lambda: StatisticsQueueEntry.objects.order_by().values_list('daily_keys'))


def _summed(costs) -> Decimal:
    """The ``SUM`` of the cost items behind these per-session sums, as the full read of the day returns it.

    SQLite adds the floats of the day's cost items (with error compensation) and Django keeps 15
    significant digits of the result. The per-session sums hold the same items, so their exact sum
    is the same number: converted back the same way, it gives the same value and the same digits
    (a sum that a float holds exactly, ``2.5``, stays ``2.5``). Without any cost item, 0.
    Off the 6-place grid (a float error reaching the 15th digit) the two can differ in that digit
    only: the daily rows store 6 places, identical either way.
    """
    total = Decimal(0)
    for cost in costs:
        total = _EXACT.add(total, cost)
    return _FLOAT_SUM.create_decimal_from_float(float(total)) or Decimal(0)


class _CachedDay:
    __slots__ = ('built_at', 'noted', 'reread', 'sessions', 'stale')

    def __init__(self, sessions: dict[str, SessionDayCost], built_at: float):
        self.sessions = sessions
        self.built_at = built_at
        # Members of trees queued without days: re-read at the day's next use (lazy).
        self.stale: set[str] = set()
        # Sessions noted outside the queue (``statistics_queue.note_changed_cost_sessions``): re-read by the
        # next batch whatever its days, and their keys published again (a batch may have read the day
        # between their commit and their note).
        self.noted: set[str] = set()
        # Too many notes to keep: the whole day is read again by the next batch, its changed keys published.
        self.reread = False


def _stale_limit(cached: _CachedDay) -> int:
    """How many sessions a cached day may wait to re-read before it leaves the cache (a full read next time).

    Measured on 2026-12-01 (8,900 cost items): a full read costs about 2.2 µs per cost item of the day,
    a re-read about 28 µs per session (plus 0.74 µs per item of it). Re-reading half of a day's sessions
    costs no more than a full read once the day holds 6.4 items per session or more (28 x S / 2 <= 2.2 x I);
    the cap of 300 (about 8 ms) stays under half the full read of a heavy day; and below 16 sessions
    either read takes under half a millisecond. A workflow queues its tree without days at almost every
    batch: its members accumulate here until the day leaves the cache.
    """
    return min(COST_PARTIAL_STALE_MAX, max(COST_PARTIAL_STALE_MIN, len(cached.sessions) // 2))


def _row_keys(day: date, rows) -> set[DailyKey]:
    """The daily keys (the project's and the global one) of these session rows."""
    return {key for row in rows if row is not None
            for key in (DailyKey(row.project_id, row.provider, day), DailyKey(None, row.provider, day))}


class CostPartials:
    """The cost of each recent UTC day per session (``{session_id: (provider, project_id, cost)}``), at most
    :data:`COST_PARTIAL_DAYS` days, so that a batch re-reads only the sessions it changed.

    A full read of a day costs one scan of every cost item of that day, all providers together; a batch
    then re-reads only the sessions its queue entries name (``QueueBatch.day_cost_sessions``), each
    through its own index range. The values are replacements read from the batch's snapshot, never
    added deltas: a batch run again (a retry, a duplicate entry) reads the same values.

    A root queued without days (a session change: visibility, project, type, parent; a recalculation;
    a rollout migration) names no session: on every cached day, the members of its tree that the day
    holds, and those the read of the tree's days finds with a cost item that day (a first one), are
    re-read at that day's next use (:meth:`mark_stale`, from ``prepare_affected_days``). A day named without its
    sessions (an entry of the earlier queue form) is read in full by its batch and leaves the cache. A
    cached day with too many sessions to re-read leaves the cache (:func:`_stale_limit`): its next use
    reads it in full, with no drift report (nothing cached left to compare; no wrong value was
    published from those sessions, which are re-read before any use). A new UTC day empties the
    cache; a restart starts it empty.

    The sessions noted outside the queue (a deleted tree, a background compute, a rollout migration:
    ``statistics_queue.note_changed_cost_sessions``) are re-read by the next batch on every cached day,
    whatever its days. A note lands just after its commit: a batch can read a day in between and
    publish the cost of a deleted session. So the keys of every noted session whose cost changed
    (its old row and its new one) are published again.

    Each cached day is read again in full :data:`COST_PARTIAL_REBUILD_SECONDS` after its last full read.
    That periodic read reports, as one warning, the sessions whose cached cost differed (a write path
    that changed cost items without naming their session), and their keys are published again.

    The keys to publish again stay here until the consumer has published them
    (:meth:`published`, after its queue acknowledgement): a failed batch leaves them to its retry.
    A day that leaves the cache (too many stale members, a new UTC day, a full read, the oldest of
    the days, a failed read) first takes the notes landed so far, and leaves the keys of its notes
    not re-read yet to publish too; when that happens during a batch's read, the next batch publishes
    them, from a snapshot that follows the notes. These keys live in memory only: a restart between
    a note and the publication of its keys loses them (the cost the window batch published stays).

    Threading: the statistics consumer owns one instance and uses it only on its reader thread. Its
    executor has a single worker, and the consumer submits the reads of a batch one after the other
    (``StatisticsConsumer._read`` awaits each, through caller cancellation too): no lock.
    """

    def __init__(self, *, clock=monotonic, today=None):
        self._clock = clock
        self._today = today if today is not None else (lambda: datetime.now(UTC).date())
        self._days: OrderedDict[date, _CachedDay] = OrderedDict()
        self._day: date | None = None
        self._republish: set[DailyKey] = set()
        # Keys found while a batch reads its days: that snapshot can predate the note behind them, so the
        # next batch publishes them (merged by :meth:`begin`).
        self._republish_next: set[DailyKey] = set()
        self._reading = False
        # Each changed session's cost outside the live day, for the tree costs: fed by the same notes.
        self.bases = OwnCostBases(clock=clock, today=self._today)

    def days(self) -> tuple[date, ...]:
        """The cached days, the least recently used first."""
        return tuple(self._days)

    def cached(self, day: date) -> bool:
        return day in self._days

    def republish_keys(self) -> tuple[DailyKey, ...]:
        """The keys whose published values may be wrong, to prepare and publish again."""
        return tuple(sorted(self._republish, key=lambda key: (key.provider, key.day, key.project_id or '')))

    def published(self, keys) -> None:
        """The consumer published these keys and acknowledged its batch."""
        self._republish.difference_update(keys)
        self.bases.published()

    def has_work(self) -> bool:
        return bool(self._republish) or any(cached.noted or cached.reread for cached in self._days.values())

    def take_notes(self) -> None:
        """Take the notes landed until now, before the batch's tree costs (:class:`OwnCostBases`)."""
        self._take_notes()

    def _take_notes(self) -> None:
        """Give the notes landed until now to every cached day: before any day can leave the cache, so a
        day that leaves keeps the keys of its notes to publish again. And to the own-cost bases."""
        changed = take_changed_cost_sessions()
        if changed is None:
            self.bases.drop_all()
        else:
            self.bases.drop(changed)
        for cached in self._days.values():
            if changed is None:
                cached.reread = True
            else:
                cached.noted.update(changed)

    def _drop(self, day: date) -> None:
        """Remove a day; the keys of its notes not re-read yet stay to publish again."""
        self._take_notes()
        cached = self._days.pop(day, None)
        if cached is not None:
            rows = cached.sessions.values() if cached.reread else (cached.sessions.get(sid) for sid in cached.noted)
            (self._republish_next if self._reading else self._republish).update(_row_keys(day, rows))

    def invalidate(self) -> None:
        for day in tuple(self._days):
            self._drop(day)

    def forget(self, day: date) -> None:
        self._drop(day)

    def begin(self) -> None:
        """Before the batch's read snapshot: what changed outside the queue until now is visible in it."""
        self._take_notes()
        self._republish.update(self._republish_next)
        self._republish_next = set()
        today = self._today()
        if today != self._day:
            self.invalidate()
            self._day = today

    def mark_stale(self, session_ids, found=None) -> None:
        """Re-read these sessions on every cached day that holds them, at that day's next use, and on each day
        of ``found`` (``{day: session ids}``) the sessions it names (those with a cost item that day).

        A cached day holds every session with a cost item that day, except the changes that a queue entry
        or a note still names: a session it does not hold and ``found`` does not name has nothing to
        re-read there (``found`` comes from a read that sees the batch's changes).
        """
        ids = set(session_ids)
        if not ids:
            return
        self._take_notes()
        found = found or {}
        for day, cached in tuple(self._days.items()):
            cached.stale.update(ids & cached.sessions.keys(), found.get(day, ()))
            if len(cached.stale) > _stale_limit(cached):
                self._drop(day)

    def settle(self) -> None:
        """In the batch's read snapshot: re-read the noted sessions of every cached day, and keep the keys
        whose values changed to publish again."""
        now = self._clock()
        for day, cached in tuple(self._days.items()):
            if not cached.noted and not cached.reread:
                continue
            start, end = DailyActivity.date_range(day)
            if cached.reread or len(cached.noted | cached.stale) > _stale_limit(cached):
                full = self._read_day(start, end)
                self._republish.update(_row_keys(day, (
                    row for sid in cached.sessions.keys() | full.keys()
                    if cached.sessions.get(sid) != full.get(sid)
                    for row in (cached.sessions.get(sid), full.get(sid)))))
                self._days[day] = _CachedDay(full, now)
            else:
                changed = self._refresh(cached, cached.noted, start, end)
                self._republish.update(_row_keys(day, changed))
                cached.noted = set()

    def sessions(self, day: date, touched) -> dict[str, SessionDayCost]:
        """The day's costs per session, in the caller's read snapshot, after re-reading ``touched``."""
        start, end = DailyActivity.date_range(day)
        cached = self._days.get(day)
        now = self._clock()
        if cached is None:
            cached = _CachedDay(self._read_day(start, end), now)
        else:
            # The touched sessions' keys are the batch's own; a stale member's changed cost needs its keys too.
            named = set(touched)
            changed = self._refresh(cached, named, start, end)
            self._republish.update(_row_keys(day, (row for row in changed if row.session_id not in named)))
            if now - cached.built_at >= COST_PARTIAL_REBUILD_SECONDS:
                full = self._read_day(start, end)
                self._republish.update(self._report(day, cached.sessions, full))
                cached = _CachedDay(full, now)
        self._days[day] = cached
        self._days.move_to_end(day)
        while len(self._days) > COST_PARTIAL_DAYS:
            self._drop(next(iter(self._days)))
        return cached.sessions

    @staticmethod
    def _read_day(start, end) -> dict[str, SessionDayCost]:
        return {sid: SessionDayCost(provider, project, cost)
                for sid, provider, project, cost in _DAY_COSTS(start=start, end=end)}

    @staticmethod
    def _refresh(cached: _CachedDay, ids, start, end) -> list:
        """Re-read ``ids`` (and the day's stale members); the old and new rows of every one that changed."""
        ids = {*ids, *cached.stale}
        rows = {sid: SessionDayCost(provider, project, cost)
                for sid, provider, project, cost in _SESSIONS_DAY_COSTS(ids=sorted(ids), start=start, end=end)
                if cost is not None}
        changed = []
        for sid in ids:
            old, new = cached.sessions.get(sid), rows.get(sid)
            if old != new:
                changed.extend(_Changed(sid, *row) for row in (old, new) if row is not None)
            if new is None:
                cached.sessions.pop(sid, None)  # Deleted, or no cost item left that day.
            else:
                cached.sessions[sid] = new
        cached.stale = set()
        return changed

    @staticmethod
    def _report(day: date, cached: dict, full: dict) -> set[DailyKey]:
        """Warn about the sessions whose cached cost differed from the full read; return their keys."""
        def stored(row):
            return None if row is None else row._replace(cost=row.cost.quantize(_STORED_COST))

        differing = sorted(sid for sid in cached.keys() | full.keys() if stored(cached.get(sid)) != stored(full.get(sid)))
        if not differing:
            return set()
        healed = _row_keys(day, (row for sid in differing for row in (cached.get(sid), full.get(sid))))
        named = _named_elsewhere(day)
        if named is None:
            logger.debug('Statistics cost cache of %s: %d sessions differed, with changes still queued',
                         day.isoformat(), len(differing))
            return healed
        differing = [sid for sid in differing if sid not in named]
        if differing:
            missing = sum(sid not in cached for sid in differing)
            gone = sum(sid not in full for sid in differing)
            logger.warning(
                'Statistics cost cache of %s: %d of %d sessions differed from a full read (%d missing, %d gone, '
                '%d changed), e.g. %s: a write path changed their cost items without naming them',
                day.isoformat(), len(differing), len(cached.keys() | full.keys()), missing, gone,
                len(differing) - missing - gone, differing[:5])
        return healed


class _Changed(NamedTuple):
    """A session row that a re-read changed (its old or its new value), for :func:`_row_keys`."""
    session_id: str
    provider: str
    project_id: str
    cost: Decimal


def _named_elsewhere(day: date) -> set[str] | None:
    """The sessions of ``day`` that a change not captured yet names (a queue entry, a note), in the snapshot.

    ``None`` when such a change names none (a root queued without days, an entry of the earlier form).
    """
    from twicc.providers.statistics_queue import peek_changed_cost_sessions, queued_daily_key

    named = set()
    for (entries,) in _QUEUED_DAILY_KEYS():
        if entries is None:
            return None
        for entry in entries:
            key, sessions = queued_daily_key(entry)
            if key.day == day:
                if sessions is None:
                    return None
                named.update(sessions)
    noted = peek_changed_cost_sessions()
    return None if noted is None else named | noted


# ---------------------------------------------------------------------------
# The cost of each changed session outside the live UTC day
# ---------------------------------------------------------------------------

def _whole_costs(ids, start, end):
    """The listed sessions' sums of all their cost items, and of those outside ``[start, end)`` (an undated one
    too), in one walk of each session's index range (``idx_item_cost_session``). No row without a cost item."""
    outside = Q(timestamp__lt=start) | Q(timestamp__gte=end) | Q(timestamp__isnull=True)
    return SessionItem.objects.filter(session_id__in=ids, cost__isnull=False).order_by().values(
        'session_id').annotate(total=Sum('cost'), outside=Sum('cost', filter=outside)).values_list(
        'session_id', 'total', 'outside')


_WHOLE_COSTS = PreparedValues(_whole_costs, ids=PreparedList(str), start=_SAMPLE_START, end=_SAMPLE_END)


class _Base(NamedTuple):
    cost: Decimal | None  # The ``SUM`` of the session's cost items outside the base day; ``None``: none.
    read_at: float
    used: bool = False  # A cost was read with it (not only from the whole-life read that made it).


def _own_cost(base: Decimal | None, day: Decimal | None) -> Decimal | None:
    """A session's own cost from its sum outside the day and its sum of the day, as the sum of all its items.

    :func:`_summed` adds them as the whole-life ``SUM`` adds the same items: the same value once stored
    (6 places). Measured on the owner's database: 0 differences over 18,273 sessions x 6 split days.
    """
    parts = [cost for cost in (base, day) if cost is not None]
    return persisted_cost(_summed(parts)) if parts else None


class OwnCostBases:
    """Each changed session's cost outside the live UTC day (its *base*), so that a tree-costs batch reads
    only the live day's items of a changed member, not every item of its life.

    A member's own cost is ``base + its items of the live day``, the day read in the batch's snapshot
    through the session's index range. The first sum of a session on a day reads its whole life once
    (``_WHOLE_COSTS``: the whole-life sum, published as before, and the base, from the same snapshot).
    The values stay replacements read in the batch's snapshot: a retry reads the same base and day.

    A base stays exact while no item of its session outside the base day changes. Every write of such an
    item leaves a trace the cache takes before its next use (:meth:`drop`):

    - a live slice names the day of each changed cost item with its session (``QueueBatch.day_cost_sessions``):
      a day other than the base day drops the session's base, a day named without its sessions drops them all;
    - a slice that changes its session (project, parent, type, visibility, a gone session) queues its root
      without days: every member of that tree drops its base;
    - a background compute and the Codex rollout migration write the items and reset the session's cost
      marker (``items_cost_computed_through_at``) in one transaction, and note the session: a read that sees
      their items sees the reset marker, and a reset marker sums the whole life;
    - an undated cost item counts on no day: its slice resets the marker and notes the session
      (``live_aggregates.apply_contribution_changes``);
    - deleted sessions are noted (their base is no longer read).

    A change can commit between a batch's capture and its read: the read then adds a stale base, and the
    entry that names the change reaches the next batch only, which must sum that session in full even if
    its stored marker matches again. Two nets, the first one durable:

    - every session an entry names on another day than the live one is summed in full by the batches that
      capture that entry (:meth:`off_day_sessions`): the entry stays queued until its batch is acknowledged,
      through a failed batch and a restart;
    - a session whose base leaves after a cost was read with it becomes a *suspect* (:meth:`suspects`): the
      next batches of its tree sum its whole life, until one of them is acknowledged (:meth:`published`).
      This covers the roots queued without days and the notes. A base that leaves unused needs nothing:
      the cost read with it came from the same whole-life read. A failed batch drops every base (its used
      ones become suspects: a slice of the tree costs may have been published). The suspects live in
      memory: a restart between the stale read of a session and the batch that captures a root queued
      without days for it loses that suspect (the session heals at its next change). The notes need no
      suspect to survive a restart: their writes reset the cost marker, or the session is gone.

    A new UTC day empties the cache (without suspects: each base was exact for its own day); it is checked
    in the snapshot, after the queued changes are taken. It also forgets the suspects whose session is gone
    (a deleted session is noted, and never comes back in a tree). A base read :data:`COST_PARTIAL_REBUILD_SECONDS`
    ago is not used: the whole life is summed again, the published value is that sum, and a base that
    differed is reported (a write path that named nothing). A restart starts empty.

    Threading: owned by :class:`CostPartials` (``bases``), used only on the statistics reader thread.
    """

    def __init__(self, *, clock=monotonic, today=None):
        self._clock = clock
        self._today = today if today is not None else (lambda: datetime.now(UTC).date())
        self.day: date | None = None  # The day the bases leave out.
        self._bases: dict[str, _Base] = {}
        self._suspects: set[str] = set()
        # The suspects the current batch sums in full: no longer suspects once it is acknowledged.
        self._healing: set[str] = set()

    def begin(self) -> None:
        """Before a batch's tree costs."""
        self._healing = set()

    def published(self) -> None:
        """The consumer published the batch of the last tree costs and acknowledged it."""
        self._suspects.difference_update(self._healing)
        self._healing = set()

    def off_day_sessions(self, day_cost_sessions) -> set[str]:
        """The sessions a batch's entries name on another day than the live one."""
        today = self._today()
        return {sid for day, sessions in day_cost_sessions if sessions is not None and day != today for sid in sessions}

    def sessions(self) -> frozenset[str]:
        """The sessions with a base."""
        return frozenset(self._bases)

    def suspects(self, session_ids=None) -> frozenset[str]:
        """The sessions to sum again in full (among ``session_ids``)."""
        return frozenset(self._suspects if session_ids is None else self._suspects.intersection(session_ids))

    def drop(self, session_ids) -> None:
        """These sessions' items may have changed outside the base day: their bases leave."""
        for sid in session_ids:
            base = self._bases.pop(sid, None)
            if base is not None and base.used:
                self._suspects.add(sid)

    def drop_all(self) -> None:
        self._suspects.update(sid for sid, base in self._bases.items() if base.used)
        self._bases.clear()

    def take_hints(self, day_cost_sessions) -> None:
        """The days a batch's entries name (``QueueBatch.day_cost_sessions``), before its read snapshot."""
        for day, sessions in day_cost_sessions:
            if day != self.day:
                if sessions is None:
                    self.drop_all()
                else:
                    self.drop(sessions)

    def own_costs(self, changed, markers, forced) -> dict[str, Decimal | None]:
        """In the caller's read snapshot: the own cost of each ``changed`` session (``markers``: its stored cost
        marker; ``forced``: sessions to sum in full)."""
        today = self._today()
        if today != self.day:
            self._bases.clear()
            self.day = today
            if self._suspects:
                self._suspects.intersection_update(row[0] for row in _EXISTING(ids=self._suspects))
        start, end = DailyActivity.date_range(today)
        now = self._clock()
        whole, split, due = [], [], {}
        for sid in changed:
            base = self._bases.get(sid)
            if base is None or sid in forced or markers[sid] is None:
                whole.append(sid)
            elif now - base.read_at >= COST_PARTIAL_REBUILD_SECONDS:
                whole.append(sid)
                due[sid] = base
            else:
                split.append(sid)
        own = {}
        if split:
            day = {sid: cost for sid, _, _, cost in _SESSIONS_DAY_COSTS(ids=sorted(split), start=start, end=end)}
            for sid in split:
                base = self._bases[sid] = self._bases[sid]._replace(used=True)
                own[sid] = _own_cost(base.cost, day.get(sid))
        if whole:
            read = {sid: (total, outside) for sid, total, outside in _WHOLE_COSTS(ids=whole, start=start, end=end)}
            for sid in whole:
                total, outside = read.get(sid, (None, None))
                own[sid] = persisted_cost(total)
                self._bases[sid] = _Base(outside, now)
                if sid in self._suspects:
                    self._healing.add(sid)
            self._report(today, due, read)
        return own

    @staticmethod
    def _report(day: date, due: dict[str, _Base], read: dict) -> None:
        """Warn about the bases that differed from their session's items read again after the rebuild delay."""
        def stored(cost):
            return None if cost is None else cost.quantize(_STORED_COST)

        differing = sorted(sid for sid, base in due.items() if stored(base.cost) != stored(read.get(sid, (None, None))[1]))
        if not differing:
            return
        named = _named_off_day(day)
        if named is None:
            logger.debug('Statistics own cost bases: %d sessions differed, with changes still queued', len(differing))
            return
        differing = [sid for sid in differing if sid not in named]
        if differing:
            logger.warning(
                'Statistics own cost: %d of %d sessions summed again in full differed from their cost outside %s, '
                'e.g. %s: a write path changed their cost items without naming them',
                len(differing), len(due), day.isoformat(), differing[:5])


def _named_off_day(day: date) -> set[str] | None:
    """The sessions that a change not captured yet names on a day other than ``day`` (a queue entry, a note),
    in the snapshot. ``None`` when such a change names none (a root queued without days, the earlier form)."""
    from twicc.providers.statistics_queue import peek_changed_cost_sessions, queued_daily_key

    named = set()
    for (entries,) in _QUEUED_DAILY_KEYS():
        if entries is None:
            return None
        for entry in entries:
            key, sessions = queued_daily_key(entry)
            if key.day != day:
                if sessions is None:
                    return None
                named.update(sessions)
    noted = peek_changed_cost_sessions()
    return None if noted is None else named | noted


def _partial_costs(sessions: dict[str, SessionDayCost], provider: str, projects) -> list[Decimal]:
    """The cost of each of ``projects`` (``None``: every project) for ``provider``, from the day's sessions."""
    found = {project: [] for project in projects}
    every = found.get(None)
    for row in sessions.values():
        if row.provider == provider:
            if every is not None:
                every.append(row.cost)
            own = found.get(row.project_id) if row.project_id is not None else None
            if own is not None:
                own.append(row.cost)
    return [_summed(found[project]) for project in projects]


def _daily_values(keys, partials: CostPartials | None = None, day_sessions=None) -> dict[DailyKey, ActivityValues]:
    """The activity of each key's day, each day read once for all the keys of its provider.

    The partial day indexes (``idx_item_cost_all``, ``idx_item_user_all``) drive the item reads:
    the session columns are kept out of the planner's choice, otherwise SQLite (no ANALYZE) starts
    from every session of the provider, and the read grows with the whole history.

    With ``partials``, a day that ``day_sessions`` maps to the sessions whose costs changed takes its
    costs from the cache (:class:`CostPartials`), its changed sessions re-read, and so does a cached
    day it does not name (the days of a root queued without days, whose members are re-read; a key
    to publish again). A day named without its sessions, or not cached, reads every cost item of the
    day, and leaves the cache. The keys the cache keeps to publish again come out too, after ``keys``.
    """
    values, cached = {}, {}
    if partials is not None:
        partials.settle()
    pending = keys if partials is None else (*keys, *partials.republish_keys())
    while pending:
        days = {}
        for key in pending:
            days.setdefault((key.provider, key.day), {})[key.project_id] = None
        for (provider, day), keyed in days.items():
            start, end = DailyActivity.date_range(day)
            # The global key first, then the projects by id: one shape per number of projects, whatever the key order.
            projects = sorted(keyed, key=lambda project: (project is not None, project or ''))
            scopes = tuple(project is None for project in projects)
            given = {f'project{index}': project for index, project in enumerate(projects) if project is not None}
            message_read, session_read, cost_read = _day_shape(scopes)
            messages, sessions = (read(provider=provider, start=start, end=end, **given)[0]
                                  for read in (message_read, session_read))
            touched = None
            if partials is not None:
                touched = day_sessions.get(day, () if partials.cached(day) else None)
            if touched is not None:
                if day not in cached:
                    cached[day] = partials.sessions(day, touched)
                costs = _partial_costs(cached[day], provider, projects)
            else:
                if partials is not None:
                    partials.forget(day)
                costs = cost_read(provider=provider, start=start, end=end, **given)[0]
            for index, project in enumerate(projects):
                values[DailyKey(project, provider, day)] = ActivityValues(
                    messages[index], sessions[index], costs[index] or Decimal(0))
        pending = () if partials is None else tuple(key for key in partials.republish_keys() if key not in values)
    return values


@_reader_snapshot
def prepare_daily(key: DailyKey) -> ActivityValues:
    """One day's activity, read from that day's items only (see :func:`_daily_values`)."""
    return _daily_values((key,))[key]


@_reader_snapshot
def _snapshot_dailies(keys, partials, day_sessions):
    if partials is not None:
        partials._reading = True
    try:
        values = _daily_values(keys, partials, day_sessions)
    finally:
        if partials is not None:
            partials._reading = False
    given = set(keys)
    return (*((key, values[key]) for key in keys), *((key, value) for key, value in values.items() if key not in given))


def prepare_dailies(keys: tuple[DailyKey, ...], partials: CostPartials | None = None,
                    day_cost_sessions=()) -> tuple[tuple[DailyKey, ActivityValues], ...]:
    """:func:`prepare_daily` of each key, in order, in one snapshot and one read per provider and day.

    ``partials``: the consumer's cost cache, with ``day_cost_sessions`` (``QueueBatch.day_cost_sessions``):
    the same values, without a read of every cost item of a live day (see :class:`CostPartials`), then
    the keys it keeps to publish again. The consumer calls :meth:`CostPartials.published` with them once
    published.
    """
    if partials is None:
        return _snapshot_dailies(keys, None, None)
    _require_reader_thread()
    try:
        partials.begin()  # Before the snapshot: every change noted until now is visible in it.
        if not keys and not partials.has_work():
            return ()
        return _snapshot_dailies(keys, partials, dict(day_cost_sessions))
    except BaseException:
        partials.invalidate()  # A day may hold values of an unfinished read; its notes' keys stay to publish.
        raise


def _week_values(project, provider, first, last):
    return _aggregate_row(DailyActivity.objects.filter(project_id=project, provider=provider, date__gte=first,
                                                       date__lt=last),
                          messages=Sum('user_message_count'), sessions=Sum('session_count'), cost=Sum('cost'))


# One statement per weekly key and per project cost, compiled once (``twicc.core.prepared_queries``).
# The global weekly row has no project: its own shape (``IS NULL``).
_WEEK = PreparedValues(_week_values, project='\0prepared-project', provider='\0prepared-provider',
                       first=date(2000, 1, 3), last=date(2000, 1, 10))
_GLOBAL_WEEK = PreparedValues(lambda provider, first, last: _week_values(None, provider, first, last),
                              provider='\0prepared-provider', first=date(2000, 1, 3), last=date(2000, 1, 10))
_PROJECT_COST = PreparedValues(
    lambda project: _aggregate_row(Session.objects.filter(project_id=project, type=SessionType.SESSION),
                                   cost=Sum('total_cost')),
    project='\0prepared-project',
)


def _weekly_values(key: DailyKey) -> ActivityValues:
    if key.day.weekday() != 0:
        raise ValueError('Weekly activity date must be Monday')
    bounds = {'provider': key.provider, 'first': key.day, 'last': key.day + timedelta(days=7)}
    (messages, sessions, cost), = (_GLOBAL_WEEK(**bounds) if key.project_id is None
                                   else _WEEK(project=key.project_id, **bounds))
    return ActivityValues(messages or 0, sessions or 0, cost or Decimal(0))


@_reader_snapshot
def prepare_weekly(key: DailyKey) -> ActivityValues:
    return _weekly_values(key)


@_reader_snapshot
def prepare_weeklies(keys: tuple[DailyKey, ...]) -> tuple[tuple[DailyKey, ActivityValues], ...]:
    """:func:`prepare_weekly` of each key, in order, in one snapshot."""
    return tuple((key, _weekly_values(key)) for key in keys)


def _project_cost(project_id: str) -> Decimal | None:
    (value,), = _PROJECT_COST(project=project_id)
    return persisted_cost(value) if value and value > 0 else None


@_reader_snapshot
def prepare_project_cost(project_id: str) -> Decimal | None:
    return _project_cost(project_id)


@_reader_snapshot
def prepare_project_costs(project_ids: tuple[str, ...]) -> tuple[tuple[str, Decimal | None], ...]:
    """:func:`prepare_project_cost` of each project, in order, in one snapshot."""
    return tuple((project_id, _project_cost(project_id)) for project_id in project_ids)


# ``Workflow.compute_costs`` reads its run's sessions with ``id__startswith``: a LIKE on SQLite, ASCII
# case-insensitive, so a scan of every session row (about 9 ms for 18,000 sessions) for each workflow
# of a batch. While no session id holds an ASCII capital, the ids that LIKE matches are exactly those
# that start with the lower-case prefix: the same rows, read as one range of the primary key.
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
_CAPITALIZED_ID = PreparedValues(lambda: Session.objects.exclude(id=Lower('id')).order_by().values_list('id')[:1])
_PREFIXED_COSTS = PreparedValues(
    lambda low, high: Session.objects.filter(id__gte=low, id__lt=high).values_list('id', 'total_cost'),
    low='\0prepared-low', high='\0prepared-high',
)
_WORKFLOW = PreparedValues(lambda pk: Workflow.objects.filter(pk=pk).values_list('run_id', 'raw_json'), pk=987_654_321)


def _workflow_cost(workflow_id: int, capitalized: bool) -> tuple[Decimal, dict[str, float]]:
    rows = _WORKFLOW(pk=workflow_id)
    if not rows:
        raise Workflow.DoesNotExist('Workflow matching query does not exist.')
    (run_id, raw_json), = rows
    import orjson

    envelope = orjson.loads(raw_json) if raw_json else {}
    costs = None
    if not capitalized:
        low = f'{run_id}:'.translate(_ASCII_LOWER)
        costs = dict(_PREFIXED_COSTS(low=low, high=low[:-1] + chr(ord(low[-1]) + 1)))
    return Workflow.compute_costs(run_id, envelope, costs)


@_reader_snapshot
def prepare_workflow_cost(workflow_id: int) -> tuple[Decimal, dict[str, float]]:
    return _workflow_cost(workflow_id, bool(_CAPITALIZED_ID()))


@_reader_snapshot
def prepare_workflow_costs(workflow_ids: tuple[int, ...]) -> tuple[tuple[int, Decimal, dict[str, float]], ...]:
    """:func:`prepare_workflow_cost` of each workflow, in order, in one snapshot."""
    capitalized = bool(_CAPITALIZED_ID())
    return tuple((workflow_id, *_workflow_cost(workflow_id, capitalized)) for workflow_id in workflow_ids)
