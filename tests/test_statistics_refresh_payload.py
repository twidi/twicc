"""The statistics broadcasts carry the changed costs and the projects of the changed days."""
import asyncio
import threading
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from channels.layers import get_channel_layer
from django.db import transaction

from tests.statistics_threads import keep_reader_threads, on_reader, to_kept_thread

NOW = datetime(2026, 10, 14, tzinfo=UTC)
DRAINED = {'type': 'test_frames_drained'}


def make_tree(project_id='payload', root_id='root', child_id='child', *, root_cost=None, child_cost=Decimal('2.25'),
              hidden=False):
    """A root and its subagent, each with an item cost, queued for one batch."""
    from twicc.core.models import Project, Session, SessionItem, StatisticsQueueEntry

    project = Project.objects.get_or_create(id=project_id)[0]
    root = Session.objects.create(id=root_id, project=project, provider='claude_code', file_path=root_id,
        created_at=NOW, last_updated_at=NOW, user_message_count=1, hidden=hidden)
    child = Session.objects.create(id=child_id, project=project, provider='claude_code', file_path=child_id,
        parent_session=root, type='subagent', created_at=NOW, last_updated_at=NOW)
    SessionItem.objects.create(session=root, line_num=1, timestamp=NOW, kind='user_message', cost=root_cost)
    SessionItem.objects.create(session=child, line_num=1, cost=child_cost, timestamp=NOW)
    StatisticsQueueEntry.objects.create(root_session_id=root.id)


@pytest.fixture
def admitted(monkeypatch):
    """Run the writer functions on a plain thread; ``failures`` makes named calls raise once each."""
    from twicc.providers import db_writer

    failures = []

    async def admitted(function, *args):
        if function.__name__ in failures:
            failures.remove(function.__name__)
            raise RuntimeError(f'{function.__name__} interrupted')
        return await to_kept_thread(function, *args)
    monkeypatch.setattr(db_writer, 'publish_statistics_sync', admitted)
    keep_reader_threads(monkeypatch)
    return failures


async def receive_all(layer, channel):
    """Every frame sent to the channel until now.

    A batch awaits each of its sends, and the layer delivers a channel's messages in order: a mark sent
    here follows them all. The deadline only ends a test whose mark was lost.
    """
    await layer.send(channel, {'type': 'broadcast', 'data': DRAINED})
    messages = []
    while (data := (await asyncio.wait_for(layer.receive(channel), 10))['data']) != DRAINED:
        messages.append(data)
    return messages


def run_batches(consumer_runs):
    """Run ``consumer_runs(run)`` on one consumer; ``run()`` runs a fresh batch and returns its frames.

    ``run(fails=True)`` expects the batch to raise and still returns the frames sent before.
    """
    from twicc.providers.statistics_queue import capture_queue
    from twicc.providers.statistics_runtime import StatisticsConsumer

    async def scenario():
        layer = get_channel_layer()
        channel = await layer.new_channel()
        await layer.group_add('updates', channel)
        consumer = StatisticsConsumer()

        async def run(fails=False):
            batch = await to_kept_thread(capture_queue)
            if fails:
                with pytest.raises(RuntimeError, match='interrupted'):
                    await consumer.run_batch(batch)
            else:
                await consumer.run_batch(batch)
            return await receive_all(layer, channel)
        try:
            return await consumer_runs(run)
        finally:
            await consumer.close()
            await layer.group_discard('updates', channel)
    return asyncio.run(scenario())


def frame(messages, kind):
    frames = [message for message in messages if message['type'] == kind]
    assert len(frames) == 1, frames
    return frames[0]


def row(session_id, self_cost, subagents_cost, total_cost):
    return {'id': session_id, 'self_cost': self_cost, 'subagents_cost': subagents_cost, 'total_cost': total_cost}


@pytest.mark.django_db(transaction=True)
def test_statistics_updated_carries_the_rows_read_at_notification_time(admitted, monkeypatch):
    from twicc.core.models import Session
    from twicc.providers import statistics_publication as publication

    make_tree(root_cost=Decimal('1.5'))
    original = publication.publish_derived

    async def publish_derived(**kwargs):
        # A later write between the preparation and the notification: the payload follows the database.
        await to_kept_thread(Session.objects.filter(pk='child').update, self_cost=Decimal(9))
        await original(**kwargs)
    monkeypatch.setattr(publication, 'publish_derived', publish_derived)

    async def runs(run):
        return await run()
    messages = run_batches(runs)
    updated = frame(messages, 'statistics_updated')
    assert updated['root_ids'] == ['root']
    assert updated['project_ids'] == ['payload']
    assert updated['sessions'] == [row('child', 9.0, None, 2.25), row('root', 1.5, 2.25, 3.75)]


@pytest.mark.django_db(transaction=True)
def test_hidden_rows_are_left_out_of_the_payload(admitted):
    make_tree(hidden=True)

    async def runs(run):
        return await run()
    updated = frame(run_batches(runs), 'statistics_updated')
    assert updated['sessions'] == [row('child', 2.25, None, 2.25)]


@pytest.mark.django_db(transaction=True)
def test_a_failure_after_a_committed_slice_still_notifies_its_rows_next_time(admitted, monkeypatch):
    from twicc.core.models import Session
    from twicc.providers import statistics_publication as publication

    make_tree()
    original = publication.publish_derived
    failed = []

    async def publish_derived(**kwargs):
        if not failed:
            failed.append(True)
            raise RuntimeError('derived publication interrupted')
        await original(**kwargs)
    monkeypatch.setattr(publication, 'publish_derived', publish_derived)

    async def runs(run):
        first = await run(fails=True)
        # The tree costs are committed: the retry prepares no changed row.
        assert await to_kept_thread(lambda: Session.objects.get(pk='root').total_cost) == Decimal('2.25')
        return first, await run()
    first, second = run_batches(runs)
    assert not [message for message in first if message['type'] == 'statistics_updated']
    assert frame(second, 'statistics_updated')['sessions'] == [
        row('child', 2.25, None, 2.25), row('root', None, 2.25, 2.25)]


@pytest.mark.django_db(transaction=True)
def test_a_failure_between_cost_slices_still_notifies_the_committed_slice_next_time(admitted, monkeypatch):
    from twicc.core.models import Session
    from twicc.providers import statistics_publication as publication

    make_tree()
    # One session per writer slice: the batch's two cost rows go in two transactions.
    monkeypatch.setattr(publication, 'SESSION_PUBLICATION_LIMIT', 1)
    original = publication._publish
    slices = []

    async def publish(function, /, *args):
        if function is publication._session_slice:
            slices.append(args[1][0].session_id)
            if len(slices) == 2:
                raise RuntimeError('second slice interrupted')
        return await original(function, *args)
    monkeypatch.setattr(publication, '_publish', publish)

    async def runs(run):
        first = await run(fails=True)
        committed = await to_kept_thread(lambda: Session.objects.get(pk=slices[0]).total_cost)
        return first, committed, await run()
    first, committed, second = run_batches(runs)
    assert not [message for message in first if message['type'] == 'statistics_updated']
    # The first slice committed its row: the retry prepares it as unchanged, yet notifies it.
    assert committed == Decimal('2.25')
    assert slices[2:] == [slices[1]]
    assert frame(second, 'statistics_updated')['sessions'] == [
        row('child', 2.25, None, 2.25), row('root', None, 2.25, 2.25)]


@pytest.mark.django_db(transaction=True)
def test_a_failed_notification_keeps_the_ids_for_the_next_attempt(admitted, monkeypatch):
    from twicc.providers import statistics_publication as publication

    make_tree()
    original = publication.notify_statistics_published
    failed = []

    async def notify(*args, **kwargs):
        if not failed:
            failed.append(True)
            raise RuntimeError('notification interrupted')
        await original(*args, **kwargs)
    monkeypatch.setattr(publication, 'notify_statistics_published', notify)

    async def runs(run):
        return await run(fails=True), await run()
    first, second = run_batches(runs)
    assert not [message for message in first if message['type'] == 'statistics_updated']
    assert frame(second, 'statistics_updated')['sessions'] == [
        row('child', 2.25, None, 2.25), row('root', None, 2.25, 2.25)]


@pytest.mark.django_db(transaction=True)
def test_a_retry_after_the_notification_sends_no_row(admitted):
    from twicc.core.models import StatisticsQueueEntry

    make_tree()
    admitted.append('_acknowledge')

    async def runs(run):
        first = await run(fails=True)
        assert await to_kept_thread(StatisticsQueueEntry.objects.exists)
        return first, await run()
    first, second = run_batches(runs)
    assert frame(first, 'statistics_updated')['sessions'] == [
        row('child', 2.25, None, 2.25), row('root', None, 2.25, 2.25)]
    assert frame(second, 'statistics_updated')['sessions'] == []
    assert not StatisticsQueueEntry.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_activity_updated_carries_the_non_null_projects_of_the_daily_keys(admitted):
    make_tree('beta', 'root-b', 'child-b')
    make_tree('alpha', 'root-a', 'child-a')

    async def runs(run):
        return await run()
    activity = frame(run_batches(runs), 'activity_updated')
    assert activity == {'type': 'activity_updated', 'project_ids': ['alpha', 'beta']}


@pytest.mark.django_db(transaction=True)
def test_every_daily_key_comes_with_its_global_key():
    from twicc.core.models import Project, Session, SessionItem
    from twicc.providers.contribution_revisions import DailyKey
    from twicc.providers.live_aggregates import apply_contribution_changes, item_contributions, session_contribution
    from twicc.providers.statistics_prepare import prepare_affected_days
    from twicc.providers.statistics_queue import capture_queue

    def assert_paired(keys):
        keys = set(keys)
        assert any(key.project_id is not None for key in keys)
        for key in keys:
            if key.project_id is not None:
                assert DailyKey(None, key.provider, key.day) in keys, key

    make_tree()
    assert_paired(on_reader(prepare_affected_days, ('root',)))

    project = Project.objects.create(id='hinted')
    hinted = Session.objects.create(id='hinted', project=project, provider='codex', file_path='hinted',
        created_at=NOW, user_message_count=1)
    contribution = session_contribution(hinted)
    with transaction.atomic():
        SessionItem.objects.create(session=hinted, line_num=1, cost=Decimal(1), timestamp=NOW)
        apply_contribution_changes([], item_contributions(hinted.items.all()),
                                   before_sessions=[contribution], after_sessions=[contribution])
    assert_paired(dict(capture_queue().root_daily_keys)['hinted'])


@pytest.mark.django_db(transaction=True)
def test_the_notification_read_runs_on_the_statistics_reader(admitted, monkeypatch):
    from twicc.providers import statistics_runtime

    make_tree()
    original = statistics_runtime.read_notified_costs
    threads = []

    def read_notified_costs(session_ids):
        threads.append(threading.current_thread().name)
        rows = original(session_ids)
        # The payload dicts are built here, on the reader thread.
        assert rows and all(type(row) is dict for row in rows)
        return rows
    monkeypatch.setattr(statistics_runtime, 'read_notified_costs', read_notified_costs)

    async def runs(run):
        return await run()
    run_batches(runs)
    assert len(threads) == 1
    assert threads[0].startswith('statistics-reader')


def test_read_notified_costs_builds_the_payload_dicts(db):
    """The rows leave the reader thread as payload dicts: the event loop converts nothing."""
    from twicc.core.models import Session
    from twicc.providers.statistics_runtime import read_notified_costs

    make_tree()
    Session.objects.filter(pk='root').update(self_cost=Decimal('1.5'), subagents_cost=Decimal(0),
                                             total_cost=Decimal('1.5'))
    rows = read_notified_costs(('root', 'child', 'missing'))
    assert all(type(row) is dict for row in rows)
    assert list(rows) == [row('child', None, None, None), row('root', 1.5, 0.0, 1.5)]


def test_a_large_payload_is_split_into_frames_of_at_most_1000_rows(monkeypatch):
    """2,500 rows: three ``statistics_updated`` frames, each row once, each frame with the same ids."""
    from twicc.providers import db_writer
    from twicc.providers import statistics_publication as publication

    sent = []

    class Layer:
        async def group_send(self, group, message):
            sent.append((group, message['data']))

    async def broadcast(_id):
        pass
    monkeypatch.setattr('channels.layers.get_channel_layer', lambda: Layer())
    monkeypatch.setattr(db_writer, 'broadcast_session_updated', broadcast)
    monkeypatch.setattr(db_writer, '_broadcast_project_updated', broadcast)
    rows = tuple(row(f's{index:05d}', 1.0, None, 1.0) for index in range(2500))

    asyncio.run(publication.notify_statistics_published(('root', 'root'), ('p',), (), sessions=rows,
                                                        activity_project_ids=('p',)))
    frames = [data for _group, data in sent if data['type'] == 'statistics_updated']
    assert [len(data['sessions']) for data in frames] == [1000, 1000, 500]
    for data in frames:
        assert data['root_ids'] == ['root'] and data['project_ids'] == ['p']
    sent_rows = [session for data in frames for session in data['sessions']]
    # The very dicts read on the reader thread: no conversion on the loop.
    assert len(sent_rows) == len(rows) and all(a is b for a, b in zip(sent_rows, rows))
    assert [data['type'] for _group, data in sent][-1] == 'activity_updated'

    sent.clear()
    asyncio.run(publication.notify_statistics_published(('root',), ('p',), (), sessions=rows[:1000]))
    assert [len(data['sessions']) for _group, data in sent if data['type'] == 'statistics_updated'] == [1000]
    sent.clear()
    asyncio.run(publication.notify_statistics_published(('root',), ('p',), ()))
    assert [data['sessions'] for _group, data in sent if data['type'] == 'statistics_updated'] == [[]]


# ---------------------------------------------------------------------------
# A batch sends no ``session_updated``: the three costs it writes reach clients in ``statistics_updated``.
# A workflow owner's ``workflow_changed`` goes out only when the batch changed the workflow's costs: the
# statistics consumer is the only writer of these cost columns, so an unchanged value is a value every client
# already holds. ``project_updated`` still goes out for every project.
# ---------------------------------------------------------------------------

def add_cost(root_id, session_id, line_num, cost=Decimal(1)):
    """A new cost item of ``session_id``, queued as a slice queues it (naming the session), off the event loop."""
    from twicc.core.models import SessionItem, StatisticsQueueEntry

    def write():
        SessionItem.objects.create(session_id=session_id, line_num=line_num, cost=cost, timestamp=NOW)
        StatisticsQueueEntry.objects.create(root_session_id=root_id, force_cost_session_ids=[session_id])
    return to_kept_thread(write)


def requeue(root_id='root'):
    from twicc.core.models import StatisticsQueueEntry

    return to_kept_thread(StatisticsQueueEntry.objects.create, root_session_id=root_id)


def row_frames(messages):
    """The row frames of a batch, as short ``(type, id)`` pairs."""
    keys = {'session_updated': lambda m: m['session']['id'], 'project_updated': lambda m: m['project']['id'],
            'workflow_changed': lambda m: m['session_id']}
    return sorted((m['type'], keys[m['type']](m)) for m in messages if m['type'] in keys)


def cost_ids(messages):
    """The ids of the cost rows a batch's ``statistics_updated`` frames carry."""
    return sorted(row['id'] for m in messages if m['type'] == 'statistics_updated' for row in m['sessions'])


def make_workflow(root_id='root', run_id='run', agent_cost=Decimal(4)):
    """A workflow of ``root_id`` with one run-prefixed agent that costs ``agent_cost``."""
    from twicc.core.models import Session, SessionItem, Workflow

    root = Session.objects.get(pk=root_id)
    agent = Session.objects.create(id=f'{run_id}:agent', project_id=root.project_id, provider='claude_code',
        file_path=f'{run_id}-agent', parent_session=root, type='subagent', created_at=NOW, last_updated_at=NOW)
    SessionItem.objects.create(session=agent, line_num=1, cost=agent_cost, timestamp=NOW)
    Workflow.objects.create(session=root, run_id=run_id, raw_json='{"workflowProgress": []}')
    return agent


@pytest.mark.django_db(transaction=True)
def test_a_batch_without_any_cost_change_sends_no_row_frame(admitted):
    make_tree()
    make_workflow()

    async def runs(run):
        first = await run()
        await requeue()
        return first, await run()
    first, second = run_batches(runs)
    assert row_frames(first) == [('project_updated', 'payload'), ('workflow_changed', 'root')]
    assert 'root' in cost_ids(first)
    # Nothing changed: the batch still says so in its statistics and activity frames; no root, no workflow.
    assert row_frames(second) == [('project_updated', 'payload')]
    assert frame(second, 'statistics_updated') == {'type': 'statistics_updated', 'root_ids': ['root'],
                                                   'project_ids': ['payload'], 'sessions': []}
    frame(second, 'activity_updated')


@pytest.mark.django_db(transaction=True)
def test_each_row_frame_follows_its_own_value(admitted):
    """A cost change outside the workflow moves the root and the project, not the workflow."""
    make_tree()
    agent = make_workflow()

    async def runs(run):
        await run()
        await add_cost('root', 'child', 2)
        outside = await run()
        await add_cost('root', agent.id, 2)
        return outside, await run()
    outside, inside = run_batches(runs)
    assert row_frames(outside) == [('project_updated', 'payload')]
    assert cost_ids(outside) == ['child', 'root']
    assert row_frames(inside) == [('project_updated', 'payload'), ('workflow_changed', 'root')]
    assert cost_ids(inside) == sorted([agent.id, 'root'])


@pytest.mark.django_db(transaction=True)
def test_a_batch_sends_no_session_updated_and_only_the_changed_root_costs(admitted):
    """Two trees of one batch: no ``session_updated``; only the root whose costs moved has a cost row."""
    make_tree('alpha', 'root-a', 'child-a')
    make_tree('beta', 'root-b', 'child-b')

    async def runs(run):
        await run()
        await add_cost('root-a', 'child-a', 2)
        await requeue('root-b')
        return await run()
    messages = run_batches(runs)
    assert row_frames(messages) == [('project_updated', 'alpha'), ('project_updated', 'beta')]
    assert cost_ids(messages) == ['child-a', 'root-a']
    assert frame(messages, 'statistics_updated')['root_ids'] == ['root-a', 'root-b']
    assert frame(messages, 'statistics_updated')['project_ids'] == ['alpha', 'beta']


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('interrupted', ['_derived', 'notification'])
def test_a_failed_batch_still_sends_its_row_frames_next_time(admitted, monkeypatch, interrupted):
    """The retry finds every value already written, yet sends the frames the failed batch did not."""
    from twicc.providers import statistics_publication as publication

    make_tree()
    make_workflow()
    if interrupted == 'notification':
        original = publication.notify_statistics_published
        failed = []

        async def notify(*args, **kwargs):
            if not failed:
                failed.append(True)
                raise RuntimeError('notification interrupted')
            await original(*args, **kwargs)
        monkeypatch.setattr(publication, 'notify_statistics_published', notify)
    else:
        admitted.append(interrupted)

    async def runs(run):
        first = await run(fails=True)
        return first, await run()
    first, second = run_batches(runs)
    assert not [kind for kind, _ in row_frames(first) if kind != 'project_updated']
    assert row_frames(second) == [('project_updated', 'payload'), ('workflow_changed', 'root')]
    assert 'root' in cost_ids(second)


@pytest.mark.django_db(transaction=True)
def test_a_cost_moved_between_phases_with_the_same_total_sends_workflow_changed(admitted):
    """The phase split alone changed (an agent's phase moved in the envelope): the pane shows it."""
    import orjson
    from twicc.core.models import Session, SessionItem, Workflow

    make_tree()
    for agent_id, cost in (('a', Decimal(4)), ('b', Decimal(3))):
        agent = Session.objects.create(id=f'run:{agent_id}', project_id='payload', provider='claude_code',
            file_path=f'run-{agent_id}', parent_session_id='root', type='subagent', created_at=NOW,
            last_updated_at=NOW)
        SessionItem.objects.create(session=agent, line_num=1, cost=cost, timestamp=NOW)

    def envelope(phase_of_a):
        return orjson.dumps({'workflowProgress': [
            {'type': 'workflow_agent', 'agentId': 'a', 'phaseIndex': phase_of_a},
            {'type': 'workflow_agent', 'agentId': 'b', 'phaseIndex': 2},
        ]}).decode()
    Workflow.objects.create(session_id='root', run_id='run', raw_json=envelope(1))

    async def runs(run):
        first = await run()
        await to_kept_thread(lambda: Workflow.objects.filter(run_id='run').update(raw_json=envelope(2)))
        await requeue()
        return first, await run()
    first, second = run_batches(runs)
    assert ('workflow_changed', 'root') in row_frames(first)
    assert row_frames(second) == [('project_updated', 'payload'), ('workflow_changed', 'root')]
    workflow = Workflow.objects.get(run_id='run')
    assert (workflow.cost, workflow.phases_cost) == (Decimal(7), {'2': 7.0})
