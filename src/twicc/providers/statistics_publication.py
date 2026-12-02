"""Publish prepared replacements through bounded background writer transactions."""
import asyncio
from datetime import date
from decimal import Decimal

from django.db import connection, transaction

from twicc.core.models import DailyActivity, Project, Session, WeeklyActivity, Workflow
from twicc.core.prepared_queries import PreparedList, PreparedUpdate, PreparedValues
from twicc.providers.contribution_revisions import DailyKey
from twicc.providers.statistics_prepare import ActivityValues, PreparedTreeCosts

SESSION_PUBLICATION_LIMIT = 256
#: Most cost rows in one ``statistics_updated`` frame. The in-memory channel layer
#: deep-copies a message once per member of ``updates``, on the event loop: a
#: bounded frame bounds each copy, and the loop runs other work between frames.
STATISTICS_FRAME_ROWS = 1000


class BackgroundInvalidated(RuntimeError):
    """The consumer must retain its batch and prepare it again."""


async def _publish(function, /, *args):
    from twicc.providers.db_writer import publish_statistics_sync

    return await publish_statistics_sync(function, *args)


# The writes of every batch, under the writer lock, compiled once (``twicc.core.prepared_queries``).
_IDENTITIES = PreparedValues(
    lambda ids: Session.objects.filter(pk__in=ids).order_by().values_list('id', 'storage_incarnation'),
    ids=PreparedList(str),
)
_ACTIVITY_FIELDS = tuple(ActivityValues._fields)


def _activity_rows(model):
    """The row update of one key: a project's, and the global one (no project, ``IS NULL``)."""
    return (
        PreparedUpdate(lambda project, provider, day: model.objects.filter(project_id=project, provider=provider, date=day),
                       _ACTIVITY_FIELDS, project='\0prepared-project', provider='\0prepared-provider',
                       day=date(2000, 1, 3)),
        PreparedUpdate(lambda provider, day: model.objects.filter(project__isnull=True, provider=provider, date=day),
                       _ACTIVITY_FIELDS, provider='\0prepared-provider', day=date(2000, 1, 3)),
    )


_ACTIVITY_ROWS = {DailyActivity: _activity_rows(DailyActivity), WeeklyActivity: _activity_rows(WeeklyActivity)}
_PROJECT_COST = PreparedUpdate(lambda project: Project.objects.filter(pk=project), ('total_cost',),
                               project='\0prepared-project')


def _validate(prepared, costs, own):
    identities = {row.session_id: row.storage_incarnation for row in costs}
    identities.update((row.session_id, row.storage_incarnation) for row in own)
    current = dict(_IDENTITIES(ids=identities))
    if current != identities:
        raise BackgroundInvalidated('Statistics source identity changed during preparation')


def _write_costs(prepared, costs, own):
    _validate(prepared, costs, own)
    quote = connection.ops.quote_name
    table = quote(Session._meta.db_table)
    def parameters(fields, rows):
        return [[Session._meta.get_field(field).get_db_prep_save(value, connection)
                 for field, value in zip(fields, row)] for row in rows]
    with connection.cursor() as cursor:
        if costs:
            fields = ('self_cost', 'subagents_cost', 'total_cost', 'id')
            cursor.executemany(
                f'UPDATE {table} SET self_cost=%s, subagents_cost=%s, total_cost=%s WHERE id=%s',
                parameters(fields, [(row.self_cost, row.subagents_cost, row.total_cost, row.session_id)
                                    for row in costs]),
            )
        if own:
            fields = ('self_cost', 'items_cost_computed_through_at', 'id')
            cursor.executemany(
                f'UPDATE {table} SET self_cost=%s, items_cost_computed_through_at=%s WHERE id=%s',
                parameters(fields, [(row.self_cost, row.observed_at, row.session_id) for row in own]),
            )


def _session_slice(prepared, costs, own, dailies=()):
    """One writer transaction: a slice of the tree costs, then the daily rows."""
    with transaction.atomic():
        if costs or own:
            _write_costs(prepared, costs, own)
        for key, values in dailies:
            _write_activity(DailyActivity, key, values)


async def publish_tree_costs(prepared: PreparedTreeCosts, *, dailies=()) -> None:
    """Publish the tree costs, with the batch's daily rows in the last transaction.

    The daily rows read item costs, never session costs: they share its writer transaction.
    """
    own = {row.session_id: row for row in prepared.own_updates}
    costs = {row.session_id: row for row in prepared.session_costs}
    ids = tuple(dict.fromkeys((*costs, *own)))
    starts = range(0, len(ids), SESSION_PUBLICATION_LIMIT)
    if not starts and dailies:
        starts = range(1)  # No tree cost to write: one transaction for the others.
    for start in starts:
        batch = ids[start:start + SESSION_PUBLICATION_LIMIT]
        last = start + SESSION_PUBLICATION_LIMIT >= len(ids)
        await _publish(_session_slice, prepared, tuple(costs[sid] for sid in batch if sid in costs),
                       tuple(own[sid] for sid in batch if sid in own), tuple(dailies) if last else ())
        await asyncio.sleep(0)


def _write_activity(model, key, values):
    """``update_or_create`` of the key's row: one row per project, provider and day, written by this consumer only.

    The update of a missing row changes nothing: the row is created. (SQLite does not enforce the unique
    key on the global rows, whose project is NULL; this consumer never creates a second one.)
    """
    written = values._asdict()
    project_row, global_row = _ACTIVITY_ROWS[model]
    if key.project_id is None:
        updated = global_row(written, provider=key.provider, day=key.day)
    else:
        updated = project_row(written, project=key.project_id, provider=key.provider, day=key.day)
    if not updated:
        model.objects.create(project_id=key.project_id, provider=key.provider, date=key.day, **written)


def _activity(model, key, values):
    with transaction.atomic():
        _write_activity(model, key, values)


async def publish_daily(key: DailyKey, values: ActivityValues) -> None:
    await _publish(_activity, DailyActivity, key, values)
    await asyncio.sleep(0)


async def publish_weekly(key: DailyKey, values: ActivityValues) -> None:
    _require_monday(key)
    await _publish(_activity, WeeklyActivity, key, values)
    await asyncio.sleep(0)


def _require_monday(key: DailyKey) -> None:
    if key.day.weekday() != 0:
        raise ValueError('Weekly activity date must be Monday')


def _write_project(project_id, value):
    _PROJECT_COST({'total_cost': value}, project=project_id)


def _project(project_id, value):
    with transaction.atomic():
        _write_project(project_id, value)


def _derived(projects, workflows, weeklies):
    """One writer transaction: the values read back after the first publication."""
    with transaction.atomic():
        for project_id, value in projects:
            _write_project(project_id, value)
        for workflow_id, cost, phases_cost in workflows:
            _write_workflow(workflow_id, cost, phases_cost)
        for key, values in weeklies:
            _write_activity(WeeklyActivity, key, values)


async def publish_derived(*, projects=(), workflows=(), weeklies=()) -> None:
    """Publish together the project and workflow costs (from the session costs) and weekly rows (from the daily rows)."""
    for key, _ in weeklies:
        _require_monday(key)
    if projects or workflows or weeklies:
        await _publish(_derived, tuple(projects), tuple(workflows), tuple(weeklies))
        await asyncio.sleep(0)


async def publish_project_cost(project_id: str, value: Decimal | None) -> None:
    await _publish(_project, project_id, value)
    await asyncio.sleep(0)


def _write_workflow(workflow_id, cost, phases_cost):
    Workflow.objects.filter(pk=workflow_id).update(cost=cost, phases_cost=phases_cost)


def _workflow(workflow_id, cost, phases_cost):
    with transaction.atomic():
        _write_workflow(workflow_id, cost, phases_cost)


async def publish_workflow_cost(workflow_id: int, cost: Decimal, phases_cost: dict[str, float]) -> None:
    await _publish(_workflow, workflow_id, cost, phases_cost)
    await asyncio.sleep(0)


async def notify_statistics_published(
    root_ids: tuple[str, ...], project_ids: tuple[str, ...], workflow_owner_ids: tuple[str, ...],
    sessions: tuple[dict, ...] = (), activity_project_ids: tuple[str, ...] = (), *,
    updated_root_ids: tuple[str, ...] | None = None,
) -> None:
    """Notify clients after derived publication, before queue acknowledgement.

    ``updated_root_ids``: the roots that get a ``session_updated`` (``None``: every one of ``root_ids``).
    The consumer names only the roots whose costs changed, and passes in ``workflow_owner_ids`` only the
    owners of the workflows whose costs changed. ``root_ids`` of ``statistics_updated`` stays the whole batch's.

    ``sessions``: the costs of the changed sessions, so clients apply them without a read.
    The payload dicts of ``read_notified_costs``, sent as they are (built on the reader
    thread, never on the loop). More than ``STATISTICS_FRAME_ROWS`` rows go out in
    several ``statistics_updated`` frames, each with the same ``root_ids`` and ``project_ids``.
    ``activity_project_ids``: the projects of the batch's daily rows.
    """
    from channels.layers import get_channel_layer
    from twicc.providers.db_writer import broadcast_session_updated, _broadcast_project_updated

    for root_id in dict.fromkeys(root_ids if updated_root_ids is None else updated_root_ids):
        await broadcast_session_updated(root_id)
    for project_id in dict.fromkeys(project_ids):
        await _broadcast_project_updated(project_id)
    layer = get_channel_layer()
    for owner_id in dict.fromkeys(workflow_owner_ids):
        await layer.group_send('updates', {'type': 'broadcast', 'data': {
            'type': 'workflow_changed', 'session_id': owner_id,
        }})
    unique_roots = list(dict.fromkeys(root_ids))
    unique_projects = list(dict.fromkeys(project_ids))
    # One frame even without a row: ``root_ids`` and ``project_ids`` keep their meaning.
    for start in range(0, max(len(sessions), 1), STATISTICS_FRAME_ROWS):
        if start:
            await asyncio.sleep(0)
        await layer.group_send('updates', {'type': 'broadcast', 'data': {
            'type': 'statistics_updated', 'root_ids': unique_roots, 'project_ids': unique_projects,
            'sessions': list(sessions[start:start + STATISTICS_FRAME_ROWS]),
        }})
    await layer.group_send('updates', {'type': 'broadcast', 'data': {
        'type': 'activity_updated', 'project_ids': list(dict.fromkeys(activity_project_ids)),
    }})
