"""Prepare selective own costs and launcher totals on a reader thread."""

import string
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import current_thread, main_thread
from typing import NamedTuple

from django.db import connection, transaction
from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Lower, TruncDate

from twicc.core.models import DailyActivity, Session, SessionItem, SessionType, Workflow
from twicc.core.prepared_queries import PreparedList, PreparedValues
from twicc.core.query_hints import unindexed
from twicc.providers.compute_tree import load_native_tree, native_tree_links, order_native_tree
from twicc.providers.contribution_revisions import DailyKey
from twicc.providers.live_aggregates import persisted_cost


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


def prepare_tree_costs(root_ids: tuple[str, ...], force_cost_session_ids=()) -> PreparedTreeCosts:
    """Use one thread-owned read snapshot, without writer admission.

    The statistics executor owns this thread and its Django connection.
    Explicit background IDs force a fresh sum even if an earlier calculator
    already restored the marker. Other equal or regressing timestamps retain
    cached own costs.

    Each tree is loaded as :func:`load_native_tree` loads it, with one read of its members' rows (their
    mtimes and costs) and its validated launcher parents reused for the accumulation.
    """
    if current_thread() is main_thread():
        raise RuntimeError('Statistics preparation requires a dedicated reader thread')
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError('Statistics preparation requires its own read transaction')
    forced = set(force_cost_session_ids)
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
        changed = tuple(sid for sid in members if (
            sid in forced
            or rows[sid]['items_cost_computed_through_at'] is None
            or rows[sid]['last_updated_at'] is None
            or rows[sid]['last_updated_at'] > rows[sid]['items_cost_computed_through_at']
        ))
        sums = dict(_OWN_COSTS(ids=changed))
        changed_set = set(changed)
        own = {sid: persisted_cost(sums.get(sid) if sid in changed_set else rows[sid]['self_cost'])
               for sid in members}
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


def _reader_snapshot(function):
    """Give each executor operation an independent, thread-owned snapshot."""
    from functools import wraps

    @wraps(function)
    def wrapped(*args, **kwargs):
        if current_thread() is main_thread():
            raise RuntimeError('Statistics preparation requires a dedicated reader thread')
        if connection.in_atomic_block or not connection.get_autocommit():
            raise RuntimeError('Statistics preparation requires its own read transaction')
        with transaction.atomic():
            return function(*args, **kwargs)
    return wrapped


@_reader_snapshot
def prepare_affected_days(root_ids: tuple[str, ...]) -> tuple[DailyKey, ...]:
    members = {sid for tree in _surviving_native_trees(root_ids) for sid in tree.member_ids}
    keys = set()
    # Discover surviving dates even after visibility or hierarchy changes.
    # Eligibility belongs to prepare_daily, so formerly eligible days reach zero.
    rows = SessionItem.objects.filter(session_id__in=members, timestamp__isnull=False).filter(
        Q(cost__isnull=False) | Q(kind='user_message'),
    ).order_by().annotate(day=TruncDate('timestamp', tzinfo=UTC)).values_list(
        'session__project_id', 'session__provider', 'day',
    ).distinct().iterator()
    for project, provider, day in rows:
        keys.update((DailyKey(project, provider, day), DailyKey(None, provider, day)))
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


def _daily_values(keys) -> dict[DailyKey, ActivityValues]:
    """The activity of each key's day, each day read once for all the keys of its provider.

    The partial day indexes (``idx_item_cost_all``, ``idx_item_user_all``) drive the item reads:
    the session columns are kept out of the planner's choice, otherwise SQLite (no ANALYZE) starts
    from every session of the provider, and the read grows with the whole history.
    """
    days = {}
    for key in keys:
        days.setdefault((key.provider, key.day), {})[key.project_id] = None
    values = {}
    for (provider, day), keyed in days.items():
        start, end = DailyActivity.date_range(day)
        # The global key first, then the projects by id: one shape per number of projects, whatever the key order.
        projects = sorted(keyed, key=lambda project: (project is not None, project or ''))
        scopes = tuple(project is None for project in projects)
        given = {f'project{index}': project for index, project in enumerate(projects) if project is not None}
        messages, sessions, costs = (read(provider=provider, start=start, end=end, **given)[0]
                                     for read in _day_shape(scopes))
        for index, project in enumerate(projects):
            values[DailyKey(project, provider, day)] = ActivityValues(
                messages[index], sessions[index], costs[index] or Decimal(0))
    return values


@_reader_snapshot
def prepare_daily(key: DailyKey) -> ActivityValues:
    """One day's activity, read from that day's items only (see :func:`_daily_values`)."""
    return _daily_values((key,))[key]


@_reader_snapshot
def prepare_dailies(keys: tuple[DailyKey, ...]) -> tuple[tuple[DailyKey, ActivityValues], ...]:
    """:func:`prepare_daily` of each key, in order, in one snapshot and one read per provider and day."""
    values = _daily_values(keys)
    return tuple((key, values[key]) for key in keys)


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
