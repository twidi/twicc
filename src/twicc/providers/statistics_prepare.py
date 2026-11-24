"""Prepare selective own costs and launcher totals on a reader thread."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import current_thread, main_thread
from typing import NamedTuple

from django.db import connection, transaction
from django.db.models import Sum, Q
from django.db.models.functions import TruncDate

from twicc.core.models import AgentLink, DailyActivity, Session, SessionItem, SessionType, Workflow
from twicc.core.query_hints import unindexed
from twicc.providers.compute_tree import load_native_tree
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


def _surviving_native_trees(root_ids):
    """Ignore deleted queue inputs inside the caller's reader snapshot.

    Validate every surviving tree normally. Malformed surviving membership must
    still fail the batch, so unfinished work cannot be acknowledged.
    """
    roots = tuple(dict.fromkeys(root_ids))
    surviving = set(Session.objects.filter(pk__in=roots).values_list('pk', flat=True))
    return tuple(load_native_tree(root) for root in roots if root in surviving)


def prepare_tree_costs(root_ids: tuple[str, ...], force_cost_session_ids=()) -> PreparedTreeCosts:
    """Use one thread-owned read snapshot, without writer admission.

    The statistics executor owns this thread and its Django connection.
    Explicit background IDs force a fresh sum even if an earlier calculator
    already restored the marker. Other equal or regressing timestamps retain
    cached own costs.
    """
    if current_thread() is main_thread():
        raise RuntimeError('Statistics preparation requires a dedicated reader thread')
    if connection.in_atomic_block or not connection.get_autocommit():
        raise RuntimeError('Statistics preparation requires its own read transaction')
    forced = set(force_cost_session_ids)
    with transaction.atomic():
        trees = _surviving_native_trees(root_ids)
        members = tuple(dict.fromkeys(sid for tree in trees for sid in tree.member_ids))
        rows = {row['id']: row for row in Session.objects.filter(pk__in=members).values(
            'id', 'project_id', 'storage_incarnation', 'last_updated_at',
            'items_cost_computed_through_at', 'self_cost', 'subagents_cost', 'total_cost',
        )}
        changed = tuple(sid for sid in members if (
            sid in forced
            or rows[sid]['items_cost_computed_through_at'] is None
            or rows[sid]['last_updated_at'] is None
            or rows[sid]['last_updated_at'] > rows[sid]['items_cost_computed_through_at']
        ))
        sums = dict(SessionItem.objects.filter(session_id__in=changed, cost__isnull=False).order_by().values('session_id').annotate(
            own_cost=Sum('cost'),
        ).values_list('session_id', 'own_cost')) if changed else {}
        changed_set = set(changed)
        own = {sid: persisted_cost(sums.get(sid) if sid in changed_set else rows[sid]['self_cost'])
               for sid in members}
        updates = tuple(PreparedOwnCost(
            sid, rows[sid]['last_updated_at'], own[sid], rows[sid]['storage_incarnation'],
        ) for sid in changed)
        parents = dict(AgentLink.objects.filter(agent_id__in=members).values_list('agent_id', 'session_id'))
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
        workflows = tuple(Workflow.objects.filter(session_id__in=members).order_by('pk').values_list('pk', flat=True))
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


@_reader_snapshot
def prepare_daily(key: DailyKey) -> ActivityValues:
    """One day's activity, read from that day's items only.

    The partial day indexes (``idx_item_cost_all``, ``idx_item_user_all``) drive the item reads:
    the session columns are kept out of the planner's choice, otherwise SQLite (no ANALYZE) starts
    from every session of the provider, and the read grows with the whole history.
    """
    start, end = DailyActivity.date_range(key.day)
    items = SessionItem.objects.filter(timestamp__gte=start, timestamp__lt=end).alias(
        day_provider=unindexed('session__provider')).filter(day_provider=key.provider)
    # Same condition as ``idx_session_daily_created``: SQLite uses a partial index only then.
    sessions = Session.objects.filter(provider=key.provider, created_at__gte=start, created_at__lt=end,
                                      type=SessionType.SESSION, hidden=False, user_message_count__gt=0)
    if key.project_id is not None:
        items = items.alias(day_project=unindexed('session__project_id')).filter(day_project=key.project_id)
        sessions = sessions.filter(project_id=key.project_id)
    messages = items.filter(kind='user_message', session__hidden=False).alias(
        day_type=unindexed('session__type')).filter(day_type=SessionType.SESSION).count()
    # Match the partial cost indexes. SUM already ignores NULL costs.
    costs = items.filter(cost__isnull=False)
    return ActivityValues(messages, sessions.count(), costs.aggregate(cost=Sum('cost'))['cost'] or Decimal(0))


@_reader_snapshot
def prepare_weekly(key: DailyKey) -> ActivityValues:
    if key.day.weekday() != 0:
        raise ValueError('Weekly activity date must be Monday')
    values = DailyActivity.objects.filter(project_id=key.project_id, provider=key.provider,
        date__gte=key.day, date__lt=key.day + timedelta(days=7)).aggregate(
            messages=Sum('user_message_count'), sessions=Sum('session_count'), cost=Sum('cost'))
    return ActivityValues(values['messages'] or 0, values['sessions'] or 0, values['cost'] or Decimal(0))


@_reader_snapshot
def prepare_project_cost(project_id: str) -> Decimal | None:
    value = Session.objects.filter(project_id=project_id, type=SessionType.SESSION).aggregate(
        cost=Sum('total_cost'))['cost']
    return persisted_cost(value) if value and value > 0 else None


@_reader_snapshot
def prepare_workflow_cost(workflow_id: int) -> tuple[Decimal, dict[str, float]]:
    workflow = Workflow.objects.only('run_id', 'raw_json').get(pk=workflow_id)
    import orjson

    envelope = orjson.loads(workflow.raw_json) if workflow.raw_json else {}
    return Workflow.compute_costs(workflow.run_id, envelope)
