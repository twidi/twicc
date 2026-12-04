"""Event-driven durable statistics calculation on one owned reader thread."""
import asyncio
import logging
from asyncio import sleep
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from functools import partial

from django.db import connections, transaction

from twicc.blocking_waits import EXTERNAL_WAITS
from twicc.core.prepared_queries import PreparedList, PreparedValues
from twicc.providers import statistics_prepare as prepare
from twicc.providers import statistics_publication as publication
from twicc.providers.statistics_queue import QueueBatch, acknowledge_queue, capture_queue, install_queue_wakeup
from twicc.thread_lanes import thread_lane_task

COLLECTION_SECONDS = 2.0
RETRY_SECONDS = 1.0
MAX_RETRY_SECONDS = 60.0
logger = logging.getLogger(__name__)


def _close_connections():
    connections.close_all()


def _owners_query(ids):
    from twicc.core.models import Workflow
    return Workflow.objects.filter(pk__in=ids).values_list('session_id').distinct()


def _notified_query(ids):
    from twicc.core.models import Session
    return Session.objects.filter(pk__in=ids, hidden=False).order_by('id').values_list(
        'id', 'self_cost', 'subagents_cost', 'total_cost')


def _stored_workflows_query(ids):
    from twicc.core.models import Workflow
    return Workflow.objects.filter(pk__in=ids).order_by().values_list('id', 'cost', 'phases_cost')


# The reads of every batch, compiled once (``twicc.core.prepared_queries``).
_OWNERS = PreparedValues(_owners_query, ids=PreparedList(int))
_NOTIFIED = PreparedValues(_notified_query, ids=PreparedList(str))
_STORED_WORKFLOWS = PreparedValues(_stored_workflows_query, ids=PreparedList(int))


def _workflow_owners(workflow_ids):
    return tuple(row[0] for row in _OWNERS(ids=workflow_ids))


def _workflow_shown(cost, phases_cost):
    """A workflow's costs as its read carries them (``views._prepare_session_workflows``)."""
    return float(cost), phases_cost


def changed_workflows(workflows) -> tuple[int, ...]:
    """The workflows whose prepared costs (``prepare_workflow_costs``) differ from the stored ones.

    Only the statistics consumer writes these columns, and it runs one batch at a time: the values
    stored before ``publish_derived`` are the values clients got after the last ``workflow_changed``
    of the workflow. A missing row counts as changed.
    """
    stored = {pk: _workflow_shown(cost, phases)
              for pk, cost, phases in _STORED_WORKFLOWS(ids=[pk for pk, _, _ in workflows])}
    return tuple(pk for pk, cost, phases in workflows if stored.get(pk) != _workflow_shown(cost, phases))


def read_notified_costs(session_ids: tuple[str, ...]) -> tuple[dict, ...]:
    """The current costs of the visible sessions among ``session_ids``, sorted by id.

    Each row is the ``statistics_updated`` payload dict (``id``, ``self_cost``,
    ``subagents_cost``, ``total_cost``), built here on the reader thread: tens of
    thousands of rows must not be converted on the event loop.
    0 stays 0 and NULL stays None. Only roots can be hidden: their subagents stay in.
    """
    def number(value):
        return float(value) if value is not None else None
    return tuple({'id': sid, 'self_cost': number(own), 'subagents_cost': number(subagents),
                  'total_cost': number(total)} for sid, own, subagents, total in _NOTIFIED(ids=session_ids))


# The reads of a batch between two of its writer transactions run as one reader job each: one thread hop instead
# of one per read. Each ``statistics_prepare`` read still takes its own snapshot (none runs inside another's
# transaction), so the reads see the database as they did when each was its own job, without the hops between.

def _prepare_tree_slice(batch: QueueBatch, roots, full, hinted, partials, failed):
    """The tree costs, the days they touch and those days' rows: what ``publish_tree_costs`` writes."""
    tree = prepare.prepare_tree_costs(roots, batch.force_cost_session_ids, partials, full, batch.day_cost_sessions,
                                      failed, batch.max_id)
    # A root queued without days names no session: its tree's members are re-read on every cached day
    # that holds them or where the read of the tree's days finds them.
    former = dict(batch.former_projects)
    ordinary = tuple(root for root in full if root not in former)
    affected = list(prepare.prepare_affected_days(ordinary, partials)) if ordinary else []
    for root in full:
        if root in former:
            keys = prepare.prepare_affected_days((root,), partials)
            affected.extend(keys)
            affected.extend(key._replace(project_id=project) for key in keys if key.project_id is not None
                            for project in former[root])
    days = tuple(dict.fromkeys((
        *affected,
        *(key for root in roots for key in hinted.get(root, ())),
    )))
    # One read of each day for its project and global keys; the costs of a cached day from the cache.
    # The cache adds the keys it keeps to publish again (a note landed after a batch read the day, a
    # periodic full read found a wrong cost): published, with their weeks, like the others. Called
    # without days too: the noted sessions are re-read whatever the batch's days.
    dailies = prepare.prepare_dailies(days, partials, batch.day_cost_sessions)
    return tree, days, dailies


def _prepare_derived(project_ids, workflow_ids, weeks):
    """What reads the published tree costs and daily rows back: what ``publish_derived`` writes.

    With the workflows whose costs change (``changed_workflows``), read before ``publish_derived`` stores them.
    """
    projects = prepare.prepare_project_costs(project_ids) if project_ids else ()
    workflows = prepare.prepare_workflow_costs(workflow_ids) if workflow_ids else ()
    weeklies = prepare.prepare_weeklies(weeks) if weeks else ()
    changed = changed_workflows(workflows) if workflows else ()
    return projects, workflows, weeklies, changed


def _read_notified(workflow_ids, session_ids):
    """The owners of the changed workflows and the current costs of the sessions to notify."""
    return (_workflow_owners(workflow_ids) if workflow_ids else (),
            read_notified_costs(session_ids) if session_ids else ())


def _acknowledge(max_id):
    with transaction.atomic():
        acknowledge_queue(max_id)


async def _drain(future):
    """Retain thread ownership through repeated caller cancellation."""
    cancelled = False
    while not future.done():
        try:
            await asyncio.shield(future)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            # Inspect the completed future below. Pending caller cancellation
            # takes precedence over a worker failure during drainage.
            break
    if cancelled:
        # Retrieve exceptions even when cancellation takes precedence.
        if not future.cancelled():
            future.exception()
        raise asyncio.CancelledError
    return future.result()


class StatisticsConsumer:
    def __init__(self, wakeup: asyncio.Event | None = None):
        self.wakeup = wakeup if wakeup is not None else asyncio.Event()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='statistics-reader')
        self._task = None
        self._closing = None
        # The sessions whose costs a batch wrote and no notification carried yet: a batch can
        # fail after a committed cost slice, and its retry no longer sees those rows as changed.
        self._notify_pending: set[str] = set()
        # The same for the workflows whose costs a batch changed: ``workflow_changed`` goes out for a changed
        # workflow only (``changed_workflows``), and the retry of a failed batch sees no change any more.
        self._notify_pending_workflows: dict[int, None] = {}
        # The cost of each recent day per session (``statistics_prepare.CostPartials``): used only on the
        # executor's single worker thread, through ``_read``. It holds the own-cost bases and the kept trees of
        # the tree costs too.
        self.cost_partials = prepare.CostPartials()
        # A batch failed since the last tree costs: their bases and kept trees leave at the next one (on the
        # reader thread).
        self._batch_failed = False

    def start(self) -> None:
        if self._task is not None or self._closing is not None:
            raise RuntimeError('Statistics consumer already started or closed')
        # Started from the DB writer task, it gets its own lane.
        self._task = thread_lane_task('statistics', self._run())
        install_queue_wakeup(self.wake)

    def wake(self) -> None:
        self.wakeup.set()

    async def _read(self, function, /, *args):
        future = asyncio.get_running_loop().run_in_executor(self._executor, partial(function, *args))
        return await _drain(future)

    async def _run(self):
        retry = RETRY_SECONDS
        # At the start and after a failure, the queue can hold entries no wake-up announces (queued before
        # the start, kept by the failed batch): it is read before waiting. Otherwise a wake-up comes only
        # from the commit of an append (``statistics_queue.append_roots``), so it is not read again before
        # the collection or after the batch.
        inspect = True
        while True:
            try:
                if inspect:
                    self.wakeup.clear()
                    if await self._read(capture_queue) is None:
                        inspect = False
                        continue
                    inspect = False
                else:
                    await self.wakeup.wait()
                await sleep(COLLECTION_SECONDS)
                # Cleared just before the capture: an append committed from now on wakes the next round. Its
                # wake-up can land after a capture that already holds it: one empty capture then.
                self.wakeup.clear()
                batch = await self._read(capture_queue)
                if batch is not None:
                    await self.run_batch(batch)
                retry = RETRY_SECONDS
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception('Statistics calculation failed; retaining queue for retry')
                inspect = True
                await sleep(retry)
                retry = min(retry * 2, MAX_RETRY_SECONDS)

    async def run_batch(self, batch: QueueBatch) -> None:
        try:
            await self._run_batch(batch)
        except BaseException:
            self._batch_failed = True
            raise

    async def _run_batch(self, batch: QueueBatch) -> None:
        roots = tuple(dict.fromkeys(batch.root_ids))
        # A root whose entries all named their changed days recalculates only those days.
        hinted = dict(batch.root_daily_keys)
        full = tuple(root for root in roots if root not in hinted)
        # Two writer transactions per batch, not one per value: the tree costs with the daily
        # rows (they read item costs only), then what reads them back: project and workflow
        # costs (from the session costs) and weekly rows (from the daily rows). A changed member's
        # own cost reads its items of the live day only (``statistics_prepare.OwnCostBases``).
        # A kept tree reads only the members the batch names (``statistics_prepare.TreeCache``).
        tree, days, dailies = await self._read(_prepare_tree_slice, batch, roots, full, hinted, self.cost_partials,
                                               self._batch_failed)
        self._batch_failed = False
        days = tuple(dict.fromkeys((*days, *(key for key, _ in dailies))))
        self._notify_pending.update(row.session_id for row in tree.session_costs)
        await publication.publish_tree_costs(tree, dailies=tuple(dailies))
        former = tuple(project for _, projects in batch.former_projects for project in projects)
        project_ids = tuple(dict.fromkeys((*tree.project_ids, *former)))
        workflow_ids = tuple(dict.fromkeys(tree.workflow_ids))
        weeks = tuple(dict.fromkeys(day._replace(day=day.day - timedelta(days=day.day.weekday())) for day in days))
        projects, workflows, weeklies, changed = await self._read(
            _prepare_derived, project_ids, workflow_ids, weeks,
        ) if project_ids or workflow_ids or weeks else ((), (), (), ())
        self._notify_pending_workflows.update(dict.fromkeys(changed))
        await publication.publish_derived(projects=tuple(projects), workflows=tuple(workflows), weeklies=tuple(weeklies))
        workflows_changed = tuple(self._notify_pending_workflows)
        # The values the database holds now, not the prepared ones: a later write may have won.
        owners, costs = ((), ()) if not workflows_changed and not self._notify_pending else await self._read(
            _read_notified, workflows_changed, tuple(self._notify_pending))
        activity = tuple(dict.fromkeys((*(day.project_id for day in days if day.project_id is not None), *former)))
        # No root ``session_updated``: a batch writes only the three costs of its sessions, and
        # ``statistics_updated`` carries them (``costs``: every visible session whose costs a batch wrote and no
        # notification carried yet, roots included). ``_notify_pending`` lives in memory: a batch that wrote
        # costs and was not notified before a server restart sends no frame for them; every client reconnects
        # and reads again then.
        await publication.notify_statistics_published(
            roots, project_ids, owners, sessions=costs, activity_project_ids=activity,
        )
        self._notify_pending.clear()
        self._notify_pending_workflows.clear()
        from twicc.providers.db_writer import publish_statistics_sync
        await publish_statistics_sync(_acknowledge, batch.max_id)
        # Published and acknowledged: the cache stops keeping the daily keys to publish again, and the own-cost
        # bases stop summing in full the suspects this batch summed.
        await self._read(self.cost_partials.published, tuple(key for key, _ in dailies))

    async def _close(self):
        install_queue_wakeup(None)
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        try:
            await self._read(_close_connections)
        finally:
            await EXTERNAL_WAITS.run(self._executor.shutdown, wait=True)

    async def close(self) -> None:
        if self._closing is None:
            self._closing = asyncio.create_task(self._close())
        await _drain(self._closing)
