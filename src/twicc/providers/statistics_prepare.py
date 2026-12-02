"""Prepare selective own costs and launcher totals on a reader thread."""

import logging
import string
from collections import OrderedDict
from datetime import UTC, date, datetime, timedelta
from decimal import Context, Decimal
from threading import current_thread, main_thread
from time import monotonic
from typing import NamedTuple

from django.core.exceptions import ImproperlyConfigured
from django.db import connection, transaction
from django.db.models import (
    BooleanField, CharField, Count, ExpressionWrapper, F, Field, OuterRef, Q, Subquery, Sum, Value,
)
from django.db.models.functions import Cast, Lower, TruncDate

from twicc.core.models import (
    AgentLink, DailyActivity, Session, SessionItem, SessionType, StatisticsQueueEntry, Workflow,
)
from twicc.core.prepared_queries import PreparedList, PreparedValues
from twicc.core.query_hints import unindexed
from twicc.providers.compute_tree import (
    NativeTreeError, load_native_tree, native_tree_links, order_native_tree, resolve_native_root,
)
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
                       unhinted_root_ids=(), day_cost_sessions=(), failed: bool = False,
                       queued_through: int | None = None) -> PreparedTreeCosts:
    """Use one thread-owned read snapshot, without writer admission.

    The statistics executor owns this thread and its Django connection.
    Explicit background IDs force a fresh sum even if an earlier calculator
    already restored the marker. Other equal or regressing timestamps retain
    cached own costs.

    A tree read in full is loaded as :func:`load_native_tree` loads it, with one read of its members' rows (their
    mtimes and costs) and its validated launcher parents reused for the accumulation. Its changed members are
    the members whose cost marker is behind their update time, the forced ones and the ones the batch names.

    ``partials``: the consumer's cost cache. A changed member's own cost then adds the sum of its cost items
    outside the live UTC day, kept by :class:`OwnCostBases`, to its items of the live day, instead of summing
    every item of its life. Before the snapshot, the bases take what can have changed them since: a batch
    that failed since the last call (``failed``), the notes (:meth:`CostPartials.take_notes`), and the days
    the batch's entries name (``day_cost_sessions``, ``QueueBatch.day_cost_sessions``); in the snapshot, the
    members of ``unhinted_root_ids``, the roots queued without days (any of their items may have changed).

    With ``partials``, a tree read in full stays in its :class:`TreeCache`: a later batch of that root reads
    only the members it names (``day_cost_sessions``, forced, noted, suspects) and adds their changes up
    to the root in memory (see :class:`TreeCache` for what reads a tree in full again). ``queued_through``:
    the last queue entry of the batch (``QueueBatch.max_id``), for the drift report of the periodic rebuild.
    """
    if current_thread() is main_thread():
        raise RuntimeError('Statistics preparation requires a dedicated reader thread')
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError('Statistics preparation requires its own read transaction')
    forced = set(force_cost_session_ids)
    bases = cache = None
    if partials is not None:
        bases, cache = partials.bases, partials.trees
        bases.begin()
        if failed:
            # A slice of the batch may be published, or none: the cached stored costs may be wrong either way.
            bases.drop_all()
            cache.clear()
        partials.take_notes()
        bases.take_hints(day_cost_sessions)
        # A session an entry names on another day than the live one: summed in full while the entry is queued
        # (a retry and a restart see it again), whether or not a stale base was read for it before.
        forced.update(bases.off_day_sessions(day_cost_sessions))
    unhinted = set(unhinted_root_ids)
    # The sessions whose cost items the batch's entries say changed. ``None`` for a day: an entry of the earlier
    # queue form, which names no session.
    named = set(forced)
    dayless = False
    for _, sessions in day_cost_sessions:
        if sessions is None:
            dayless = True
        else:
            named.update(sessions)
    with transaction.atomic():
        roots = _surviving_roots(root_ids)
        if cache is None:
            trees = {root: _read_tree(root) for root in roots}
        else:
            cache.follow()
            for root in root_ids:
                if root not in roots or root in unhinted or dayless:
                    cache.drop(root)
            trees = cache.load(roots, named, queued_through)
        members = tuple(dict.fromkeys(sid for tree in trees.values() for sid in tree.member_ids))
        if bases is not None:
            bases.drop(sid for root, tree in trees.items() if root in unhinted for sid in tree.member_ids)
            # A member whose base left after a cost was read with it may have stored a wrong cost: summed again.
            forced.update(bases.suspects(members))
            named.update(forced)
        if cache is not None:
            # A changed member of a kept tree has its row read again; a missing row (a deleted member) reads its tree.
            trees = cache.refresh(trees, named)
        changed = tuple(sid for tree in trees.values() for sid in tree.member_ids if tree.changed(sid, named))
        if bases is None:
            sums = dict(_OWN_COSTS(ids=changed))
            own = {sid: persisted_cost(sums.get(sid)) for sid in changed}
        else:
            # Only a missing marker matters to the bases (the whole life is summed).
            markers = {sid: None if read.unmarked else True for tree in trees.values() for sid, read in tree.read.items()}
            own = bases.own_costs(changed, {sid: markers[sid] for sid in changed}, forced)
        updates = tuple(PreparedOwnCost(
            sid, _stored_datetime(trees[root].read[sid].updated), own[sid], trees[root].rows[sid].storage_incarnation,
        ) for root in trees for sid in trees[root].member_ids if sid in own)
        costs = []
        for tree in trees.values():
            costs.extend(tree.accumulate(own))
        projects = tuple(sorted({row.project_id for tree in trees.values() for row in tree.rows.values()}))
        workflows = tuple(sorted({pk for tree in trees.values() for pk in tree.workflows}))
        if cache is not None:
            cache.loaded(trees)
    return PreparedTreeCosts(updates, tuple(costs), projects, workflows)


# ---------------------------------------------------------------------------
# The structure and the stored costs of each recently used tree
# ---------------------------------------------------------------------------

#: The trees :class:`TreeCache` keeps, the least recently used leaving first.
COST_TREE_LIMIT = 64


class _MemberRow(NamedTuple):
    """A member's columns that the tree costs keep: its project, its identity, and its stored costs."""
    project_id: str
    storage_incarnation: str | None
    self_cost: Decimal | None
    subagents_cost: Decimal | None
    total_cost: Decimal | None


class _ReadRow(NamedTuple):
    """What a read of a member adds for the batch that read it."""
    stale: bool  # Its cost marker is unset, or behind its update time (its own cost is summed again).
    unmarked: bool  # Its cost marker is unset: its whole life is summed.
    updated: str | None  # ``last_updated_at`` as stored: the marker its own cost update writes (:func:`_stored_datetime`).


def _lean_members(ids):
    """The tree costs' columns of the listed members, without any Django conversion (:func:`_read_members`).

    Each computed column takes a plain ``Field``: Django then applies no converter (``float()``, ``int()``) to it,
    and SQLite returns it as stored (a cost as a float, a flag as 0 or 1, the update time as text).
    """
    stale = Q(last_updated_at__isnull=True) | Q(items_cost_computed_through_at__isnull=True) | Q(
        last_updated_at__gt=F('items_cost_computed_through_at'))
    raw = {f'raw_{field}': ExpressionWrapper(F(field), output_field=Field())
           for field in ('self_cost', 'subagents_cost', 'total_cost')}
    # Django stores a datetime as UTC text that sorts in time order: SQLite compares the update time and the marker.
    return Session.objects.filter(pk__in=ids).order_by().annotate(
        raw_stale=ExpressionWrapper(stale, output_field=Field()),
        raw_unmarked=ExpressionWrapper(Q(items_cost_computed_through_at__isnull=True), output_field=Field()),
        # As text: a plain datetime column would be parsed by ``sqlite3`` for every member (its declared type).
        raw_updated=Cast('last_updated_at', CharField()),
        **raw,
    ).values_list('id', 'project_id', 'storage_incarnation', 'mtime', 'raw_stale', 'raw_unmarked', 'raw_updated',
                  'raw_self_cost', 'raw_subagents_cost', 'raw_total_cost')


_LEAN_MEMBERS = PreparedValues(_lean_members, ids=PreparedList(str))
# New launcher links and workflows since the last tree costs (both tables are ``AUTOINCREMENT``: SQLite gives
# their ids in commit order, a write lock at a time, and never reuses one).
_LAST_LINK = PreparedValues(lambda: AgentLink.objects.order_by('-id').values_list('id')[:1])
_NEW_LINKS = PreparedValues(lambda after: AgentLink.objects.filter(id__gt=after).order_by().values_list(
    'id', 'agent_id'), after=987_654_321)
_LAST_WORKFLOW = PreparedValues(lambda: Workflow.objects.order_by('-id').values_list('id')[:1])
_NEW_WORKFLOWS = PreparedValues(lambda after: Workflow.objects.filter(id__gt=after).order_by().values_list(
    'id', 'session_id'), after=987_654_321)
_QUEUED_ROOTS = PreparedValues(lambda after: StatisticsQueueEntry.objects.filter(id__gt=after).order_by().values_list(
    'root_session_id'), after=987_654_321)
_COST_COLUMNS = tuple(Session._meta.get_field(name) for name in ('self_cost', 'subagents_cost', 'total_cost'))
if len({(field.max_digits, field.decimal_places) for field in _COST_COLUMNS}) != 1:
    raise ImproperlyConfigured('The session cost columns must share one decimal shape (_stored_cost)')
_COST_PLACES = Decimal(1).scaleb(-_COST_COLUMNS[0].decimal_places)
_COST_DIGITS = _COST_COLUMNS[0].context


def _stored_cost(value) -> Decimal | None:
    """A session cost column's raw value as Django returns it (``DatabaseOperations.get_decimalfield_converter``:
    15 significant digits of the float SQLite stores, quantized to the column's places), without its call chain."""
    if value is None:
        return None
    exact = _FLOAT_SUM.create_decimal_from_float(value) if isinstance(value, float) else Decimal(value)
    return exact.quantize(_COST_PLACES, context=_COST_DIGITS)


def _stored_datetime(value) -> datetime | None:
    """A datetime column's raw value as Django returns it (``DatabaseOperations.convert_datetimefield_value``)."""
    return None if value is None else connection.ops.convert_datetimefield_value(value, None, connection)


def _read_members(ids) -> dict[str, tuple[float, _MemberRow, _ReadRow]]:
    """Each listed member that exists: its mtime, its kept columns, and what its read adds, in one statement.

    Decimals converted as Django converts them; the update time stays raw, converted for a changed member only.
    """
    return {sid: (mtime, _MemberRow(project, incarnation, _stored_cost(own), _stored_cost(subagents),
                                    _stored_cost(total)), _ReadRow(bool(stale), bool(unmarked), updated))
            for sid, project, incarnation, mtime, stale, unmarked, updated, own, subagents, total
            in _LEAN_MEMBERS(ids=ids)}


class _Tree:
    """One native tree's structure and its members' stored costs, read in full in a batch's snapshot.

    ``rows`` holds what each member's cost columns store: as read, then as the batch publishes them (only the
    statistics consumer writes these columns). ``sums`` holds each member's exact total as its launcher parent
    adds it (``None``: no cost at all, nothing added). ``read``: the members read in the current batch.
    """
    __slots__ = ('built_at', 'children', 'dirty', 'full', 'member_ids', 'ordered', 'parents', 'position', 'read',
                 'root_id', 'rows', 'sums', 'workflows')

    def __init__(self, root_id: str, members, launchers: dict[str, str], read: dict, workflows, built_at: float):
        mtimes = {sid: values[0] for sid, values in read.items()}
        native = order_native_tree(root_id, members, launchers, mtimes)
        self.root_id = root_id
        self.member_ids = native.member_ids
        self.ordered = native.ordered_source_ids  # Deepest launcher children first, the root last.
        self.position = {sid: index for index, sid in enumerate(self.ordered)}
        # A member's launcher is in its own tree (validated); an unlinked component attaches once to the root.
        self.parents = {sid: launchers.get(sid, root_id) for sid in self.member_ids if sid != root_id}
        self.children: dict[str, list[str]] = {}
        for sid, parent in self.parents.items():
            self.children.setdefault(parent, []).append(sid)
        self.rows = {sid: values[1] for sid, values in read.items()}
        self.read = {sid: values[2] for sid, values in read.items()}
        self.sums: dict[str, Decimal | None] = {}
        self.workflows = set(workflows)
        self.dirty: set[str] = set()  # Members noted since the batch that kept the tree: read again at its next use.
        self.full = True  # Read in full by the current batch (every member accumulated).
        self.built_at = built_at

    def changed(self, sid: str, named) -> bool:
        """Whether the batch sums ``sid``'s own cost again."""
        return sid in named or (sid in self.read and (self.full and self.read[sid].stale or sid in self.dirty))

    def accumulate(self, own: dict[str, Decimal | None]) -> list[SessionCosts]:
        """Add the own costs up to the root, deepest first; the members whose stored costs change.

        ``own``: the batch's own costs (every other member keeps its stored one). A tree read in full adds up
        every member; a kept tree only the changed members and their launcher ancestors, from the other
        members' kept sums. The sums are exact (6-place decimals), whatever their order.
        """
        if self.full:
            nodes = self.ordered
        else:
            closed = set()
            for sid in own.keys() & self.rows.keys():
                while sid not in closed:
                    closed.add(sid)
                    if sid == self.root_id:
                        break
                    sid = self.parents[sid]
            nodes = sorted(closed, key=self.position.__getitem__)
        costs = []
        for sid in nodes:
            row = self.rows[sid]
            mine = own.get(sid, row.self_cost)
            subagents = None
            for child in self.children.get(sid, ()):
                part = self.sums[child]
                if part is not None:
                    subagents = part if subagents is None else subagents + part
            total = (mine or Decimal(0)) + (subagents or Decimal(0))
            self.sums[sid] = total if mine is not None or subagents is not None else None
            # Only this consumer writes these columns: a session whose stored costs already
            # match needs no write (most of a large tree, at each batch).
            if (mine, subagents, total if total > 0 else None) != (row.self_cost, row.subagents_cost, row.total_cost):
                values = (mine, persisted_cost(subagents), persisted_cost(total) if total > 0 else None)
                costs.append(SessionCosts(sid, *values, row.storage_incarnation))
                self.rows[sid] = row._replace(self_cost=values[0], subagents_cost=values[1], total_cost=values[2])
            elif sid in own:
                self.rows[sid] = row._replace(self_cost=mine)
        return costs


def _read_tree(root: str, built_at: float = 0.0) -> _Tree:
    """Read a tree in full in the caller's snapshot: its members, launchers, rows and workflows."""
    members, launchers = native_tree_links(root)
    return _Tree(root, members, launchers, _read_members(members), (row[0] for row in _WORKFLOWS(ids=members)),
                 built_at)


def _native_root_or_none(session_id: str) -> str | None:
    try:
        return resolve_native_root(session_id)
    except (Session.DoesNotExist, NativeTreeError):
        return None


class TreeCache:
    """The structure and the stored costs of the recently used trees, so that a batch reads only the members
    its entries name, not every member of its tree: about 33 µs per member (9-11 ms for a 290-member tree,
    at every batch) for the launcher links, the member rows and the workflows.

    A tree is read in full (links, rows, workflows) the first time a batch uses it; later batches read the
    rows of the members they name (live hints, forced, noted, suspect, summed again in full), sum those
    members' own costs, and add them up to the root over the kept sums (:meth:`_Tree.accumulate`). The kept
    stored costs stay right: only the statistics consumer writes them, and it keeps what it publishes.

    A tree is read in full again when its structure can have changed, every signal read in the batch's
    snapshot or taken before it:

    - a root queued without days: any session change (project, parent, type, visibility, identity, a
      deleted member), a compute completion, a rollout migration (``unhinted``); an entry of the earlier
      queue form (no session named);
    - a new launcher link whose launched session is a kept member (:meth:`follow`: a link spawned or recovered
      by any write path, read by id since the last batch). Links are deleted only by a compute (whose
      completion queues the root without days), a rollout migration, and with their session;
    - a named session that no kept member is: resolved to its native root (a new member with its first cost);
    - a changed member whose row is gone (a deleted member);
    - :data:`COST_PARTIAL_REBUILD_SECONDS` after its last full read: the full read reports, as one warning, a
      kept structure or stored cost that differed (a write path that signalled nothing), and publishes the
      right values (it compares them with the stored ones);
    - a failed batch, notes too many to keep, a restart: every tree.

    A new member without any cost changes no cost: its tree reads it with its first cost, which a hint names.
    A new workflow of a kept member joins its tree (:meth:`follow`); a workflow moved to another session
    (``update_or_create`` of the same run) is seen at the next full read. The noted sessions
    (``statistics_queue.note_changed_cost_sessions``) of a kept tree are read again at its next use.

    Threading: owned by :class:`CostPartials` (``trees``), used only on the statistics reader thread.
    """

    def __init__(self, *, clock=monotonic, limit: int = COST_TREE_LIMIT):
        self._clock = clock
        self._limit = limit
        self._trees: OrderedDict[str, _Tree] = OrderedDict()
        self._roots: dict[str, str] = {}  # Kept member -> its root.
        self._links: int | None = None  # The last launcher link id followed (``None`` while nothing is kept).
        self._workflows: int | None = None

    def roots(self) -> tuple[str, ...]:
        """The kept roots, the least recently used first."""
        return tuple(self._trees)

    def clear(self) -> None:
        self._trees.clear()
        self._roots.clear()
        self._links = self._workflows = None

    def drop(self, root: str) -> None:
        tree = self._trees.pop(root, None)
        if tree is not None:
            for sid in tree.member_ids:
                if self._roots.get(sid) == root:
                    del self._roots[sid]

    def noted(self, session_ids) -> None:
        """Sessions whose cost items changed outside the queue (``None``: too many to keep)."""
        if session_ids is None:
            self.clear()
            return
        for sid in session_ids:
            root = self._roots.get(sid)
            if root is not None:
                self._trees[root].dirty.add(sid)

    def follow(self) -> None:
        """In the batch's snapshot: the launcher links and workflows created since the last call."""
        if self._links is None:
            if self._trees:
                raise RuntimeError('Tree cache without a followed link id')
            self._links = next((row[0] for row in _LAST_LINK()), 0)
            self._workflows = next((row[0] for row in _LAST_WORKFLOW()), 0)
            return
        for pk, agent in _NEW_LINKS(after=self._links):
            self._links = max(self._links, pk)
            root = self._roots.get(agent)
            if root is not None:
                self.drop(root)  # A new launcher for a kept member: its tree's structure changed.
        for pk, session in _NEW_WORKFLOWS(after=self._workflows):
            self._workflows = max(self._workflows, pk)
            root = self._roots.get(session)
            if root is not None:
                self._trees[root].workflows.add(pk)

    def load(self, roots, named, queued_through: int | None = None) -> dict[str, _Tree]:
        """In the batch's snapshot: each root's tree, kept or read in full."""
        now = self._clock()
        trees = {}
        for root in roots:
            tree = self._trees.get(root)
            if tree is not None and now - tree.built_at >= COST_PARTIAL_REBUILD_SECONDS:
                fresh = _read_tree(root, now)
                self._report(tree, fresh, queued_through)
                tree = fresh
            elif tree is None:
                tree = _read_tree(root, now)
            else:
                tree.full = False
                tree.read = {}
            trees[root] = tree
        # A named session that no tree of the batch holds: a new member of a kept tree with its first cost.
        known = {sid for tree in trees.values() for sid in tree.member_ids}
        for sid in sorted(set(named) - known):
            root = _native_root_or_none(sid)
            if root in trees and not trees[root].full:
                trees[root] = _read_tree(root, now)
                known.update(trees[root].member_ids)
            elif root is not None:
                self.drop(root)  # Kept outside the batch: read in full at its next use.
        return trees

    def refresh(self, trees: dict[str, _Tree], named) -> dict[str, _Tree]:
        """Read again the rows of each kept tree's changed members; a tree with a gone member is read in full."""
        wanted = {root: {sid for sid in tree.member_ids if sid in named or sid in tree.dirty}
                  for root, tree in trees.items() if not tree.full}
        ids = sorted(sid for sids in wanted.values() for sid in sids)
        read = _read_members(ids) if ids else {}
        now = self._clock()
        for root, sids in wanted.items():
            tree = trees[root]
            if sids - read.keys():
                trees[root] = _read_tree(root, now)
                continue
            for sid in sids:
                _, row, tree.read[sid] = read[sid]
                tree.rows[sid] = row
        return trees

    def loaded(self, trees: dict[str, _Tree]) -> None:
        """After the batch's accumulation, in its snapshot: keep its trees, as the batch publishes them."""
        for root, tree in trees.items():
            if tree.full:
                self.drop(root)
                self._trees[root] = tree
                for sid in tree.member_ids:
                    self._roots[sid] = root
            tree.dirty = set()
            tree.read = {}
            self._trees.move_to_end(root)
        while len(self._trees) > self._limit:
            self.drop(next(iter(self._trees)))

    @staticmethod
    def _report(kept: _Tree, fresh: _Tree, queued_through: int | None) -> None:
        """Warn about the members of a tree read again after the rebuild delay whose kept structure or stored
        costs differed from the full read, before any accumulation. Expected, not reported: a new member without
        stored cost (not kept until its first cost is published), a member noted since (a deleted one), a change
        still queued or noted."""
        def state(tree, sid):
            row = tree.rows.get(sid)
            return None if row is None else (tree.parents.get(sid), row)

        differing = sorted(sid for sid in kept.rows.keys() | fresh.rows.keys()
                           if state(kept, sid) != state(fresh, sid)
                           and not (sid not in kept.rows and fresh.rows[sid][2:] == (None, None, None)))
        if not differing:
            return
        from twicc.providers.statistics_queue import peek_changed_cost_sessions

        noted = peek_changed_cost_sessions()
        queued = {row[0] for row in _QUEUED_ROOTS(after=queued_through or 0)}
        if noted is None or fresh.root_id in queued:
            logger.debug('Statistics tree cache of %s: %d sessions differed, with changes still queued',
                         fresh.root_id, len(differing))
            return
        differing = [sid for sid in differing if sid not in noted and sid not in kept.dirty]
        if differing:
            logger.warning(
                'Statistics tree cache of %s: %d of %d members differed from a full read (structure or stored '
                'costs), e.g. %s: a write path changed the tree without a signal', fresh.root_id, len(differing),
                len(fresh.rows), differing[:5])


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
        # The structure and stored costs of the recently used trees, for the tree costs: fed by the same notes.
        self.trees = TreeCache(clock=clock)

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
        day that leaves keeps the keys of its notes to publish again. And to the own-cost bases and the trees."""
        changed = take_changed_cost_sessions()
        if changed is None:
            self.bases.drop_all()
        else:
            self.bases.drop(changed)
        self.trees.noted(changed)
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
