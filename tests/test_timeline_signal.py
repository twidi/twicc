"""The ``timeline_changed`` signal (display design 2026-10-15, sections 9.1 and 9.3)."""

import asyncio
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.db import transaction
from django.utils import timezone

from twicc.core.models import Project, Session, TimelineActor, TimelineEvent, TimelineKind
from twicc.core.services import timeline_signal
from twicc.core.services.session_timeline import (
    EventSpec, insert_event_rows, record_event_sync, record_events_bulk_sync,
)
from twicc.providers import db_writer

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def reset_signal():
    timeline_signal.stop_timeline_signal()
    yield
    timeline_signal.stop_timeline_signal()


@pytest.fixture
def project():
    return Project.objects.create(id="-tl-signal", directory="/tmp/tl-signal")


@pytest.fixture
def pokes(monkeypatch):
    """Count the pokes writers request (the module function, replaced where writers look it up)."""
    calls = []
    monkeypatch.setattr(timeline_signal, "poke", lambda: calls.append(1))
    return calls


class SentMessages(list):
    """Record messages and let a test wait for actual delivery."""

    async def wait(self, count=1):
        async with asyncio.timeout(3):
            while len(self) < count:
                await asyncio.sleep(0.001)
        # A burst can start several flush tasks in a broken implementation.
        # Drain them before checking the exact message count.
        await asyncio.gather(*timeline_signal._flushes)


@pytest.fixture
def sent(monkeypatch):
    """The messages the signal sends to the ``updates`` group."""
    messages = SentMessages()

    async def group_send(group, message):
        messages.append((group, message))

    monkeypatch.setattr(timeline_signal, "get_channel_layer", lambda: SimpleNamespace(group_send=group_send))
    return messages


def make_event(**fields):
    return TimelineEvent.objects.create(
        kind=TimelineKind.TURN_STARTED, occurred_at=timezone.now(), actor=TimelineActor.AGENT,
        session_id="s1", **fields,
    )


def run_loop(scenario, debug=False):
    """Run ``scenario`` on a fresh loop with the signal started (the throttle comes from ``short_throttle``)."""
    async def runner():
        timeline_signal.start_timeline_signal(asyncio.get_running_loop())
        try:
            return await scenario()
        finally:
            timeline_signal.stop_timeline_signal()

    return asyncio.run(runner(), debug=debug)


@pytest.fixture
def short_throttle(monkeypatch):
    monkeypatch.setattr(timeline_signal, "THROTTLE_SECONDS", 0.05)
    return 0.05


async def window_end():
    """Return once a window requested before this call has ended and the send it started is done.

    One loop step runs the pending ``_arm``. A sleep that starts after it and lasts the window ends after the
    window: the loop runs its timers in the order of their deadlines, whatever the load. So a signal that
    must not be sent is seen here when it is sent, with no fixed margin.
    """
    await asyncio.sleep(0)
    await asyncio.sleep(timeline_signal.THROTTLE_SECONDS + 0.001)
    await asyncio.gather(*timeline_signal._flushes)


# -- Writers request the signal after the commit ---------------------------------------------------------------


def test_a_single_write_requests_the_signal_only_after_the_commit(pokes):
    with transaction.atomic():
        assert record_event_sync(TimelineKind.TURN_STARTED, session_id="s1", actor=TimelineActor.AGENT)
        assert pokes == []
    assert pokes == [1]


def test_a_write_outside_any_transaction_requests_the_signal_at_once(pokes):
    record_event_sync(TimelineKind.TURN_STARTED, session_id="s1", actor=TimelineActor.AGENT)
    assert pokes == [1]


def test_a_rolled_back_write_sends_nothing(pokes):
    with pytest.raises(RuntimeError), transaction.atomic():
        record_event_sync(TimelineKind.TURN_STARTED, session_id="s1", actor=TimelineActor.AGENT)
        raise RuntimeError("the caller fails afterwards")
    assert pokes == [] and TimelineEvent.objects.count() == 0


def test_a_dedupe_hit_sends_nothing(pokes):
    kwargs = {"session_id": "s1", "actor": TimelineActor.SYSTEM, "dedupe_key": "k", "data": {"origin": "sync"}}
    assert record_event_sync(TimelineKind.SESSION_CREATED, **kwargs) is not None
    assert pokes == [1]
    assert record_event_sync(TimelineKind.SESSION_CREATED, **kwargs) is None
    assert pokes == [1]


def test_a_failed_insert_sends_nothing(pokes):
    assert record_event_sync(TimelineKind.TURN_STARTED, session_id="s1", actor=TimelineActor.AGENT,
                             data={"bogus": 1}) is None
    assert record_event_sync(TimelineKind.TURN_STARTED, session_id="s1", actor="system", precision=None) is None
    assert pokes == []


def test_a_non_empty_batch_requests_one_signal_and_an_all_duplicate_batch_none(pokes):
    specs = [EventSpec(TimelineKind.ARCHIVED_STARTED, session_id=f"s{i}") for i in range(3)]
    assert record_events_bulk_sync(specs) == 3
    assert pokes == [1]
    keyed = [EventSpec(TimelineKind.SESSION_CREATED, session_id="k", dedupe_key="x", data={"origin": "sync"})]
    assert record_events_bulk_sync(keyed) == 1
    assert pokes == [1, 1]
    assert record_events_bulk_sync(keyed) == 0
    assert pokes == [1, 1]


def test_a_batch_requests_the_signal_only_after_the_commit(pokes):
    with transaction.atomic():
        assert record_events_bulk_sync([EventSpec(TimelineKind.ARCHIVED_STARTED, session_id="s1")]) == 1
        assert pokes == []
    assert pokes == [1]


def test_an_empty_batch_sends_nothing(pokes):
    assert record_events_bulk_sync([]) == 0
    assert pokes == []


def test_the_bulk_archive_requests_the_signal(project, pokes):
    from twicc.core.services.session_update import archive_sessions_bulk

    for sid in ("a", "b"):
        Session.objects.create(id=sid, file_path=f"{sid}.jsonl", project=project, provider="codex")
    archive_sessions_bulk({"a", "b"})
    assert pokes == [1]


def test_the_batch_fallback_requests_the_signal_per_row_written(pokes, monkeypatch):
    from twicc.core.services import session_timeline

    def failing_batch(rows):
        raise RuntimeError("batch insert failed")

    monkeypatch.setattr(session_timeline, "insert_event_rows", failing_batch)
    assert record_events_bulk_sync([EventSpec(TimelineKind.ARCHIVED_STARTED, session_id="s1")]) == 1
    assert pokes == [1]


def test_the_raw_batch_insert_itself_is_silent(pokes):
    rows = [TimelineEvent(
        session_id="s1", kind=TimelineKind.TURN_STARTED, occurred_at=timezone.now(), actor=TimelineActor.AGENT,
        data={},
    )]
    assert insert_event_rows(rows) == 1
    assert pokes == []


def test_the_creation_rows_request_one_signal_after_commit_and_none_when_nothing_is_written(project, pokes):
    from twicc.core.services.timeline_backfill import write_creation_row_sync

    Session.objects.create(id="a", file_path="a.jsonl", project=project, provider="codex",
                           created_at=timezone.now(), archived=True)
    with transaction.atomic():
        assert write_creation_row_sync("a") == 1
        assert pokes == []
    assert pokes == [1]
    assert write_creation_row_sync("a") == 0
    assert pokes == [1]


def test_a_rolled_back_transaction_requests_no_signal(project, pokes):
    from twicc.core.services.timeline_backfill import write_creation_row_sync

    Session.objects.create(id="a", file_path="a.jsonl", project=project, provider="codex", created_at=timezone.now())
    with pytest.raises(RuntimeError), transaction.atomic():
        write_creation_row_sync("a")
        raise RuntimeError("compute failed later")
    assert pokes == [] and TimelineEvent.objects.count() == 0


def test_a_failing_poke_does_not_fail_the_writer(monkeypatch):
    def boom():
        raise RuntimeError("signal broken")

    monkeypatch.setattr(timeline_signal, "poke", boom)
    event = record_event_sync(TimelineKind.TURN_STARTED, session_id="s1", actor=TimelineActor.AGENT)
    assert event is not None and TimelineEvent.objects.count() == 1


def test_a_failing_on_commit_registration_does_not_fail_the_writer(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("on_commit broken")

    monkeypatch.setattr(timeline_signal.transaction, "on_commit", boom)
    assert record_event_sync(TimelineKind.TURN_STARTED, session_id="s1", actor=TimelineActor.AGENT) is not None
    assert record_events_bulk_sync([EventSpec(TimelineKind.ARCHIVED_STARTED, session_id="s2")]) == 1


# -- The emission ---------------------------------------------------------------------------------------------------


def test_the_throttle_is_a_third_of_a_second():
    assert timeline_signal.THROTTLE_SECONDS == 0.3


def test_a_failing_poke_at_commit_time_does_not_break_the_transaction_exit(monkeypatch):
    # ``on_commit(..., robust=True)``: the callback runs at the exit of the outer atomic block, whose caller
    # must not see the failure.
    def boom():
        raise RuntimeError("signal broken")

    monkeypatch.setattr(timeline_signal, "poke", boom)
    with transaction.atomic():
        assert record_event_sync(TimelineKind.TURN_STARTED, session_id="s1", actor=TimelineActor.AGENT) is not None
    assert TimelineEvent.objects.count() == 1


def test_a_poke_without_a_running_loop_is_a_noop():
    timeline_signal.poke()
    timeline_signal.poke_on_commit()


def test_a_poke_on_a_closed_loop_is_caught():
    loop = asyncio.new_event_loop()
    timeline_signal.start_timeline_signal(loop)
    loop.close()
    timeline_signal.poke()


def test_a_burst_sends_one_message_with_the_latest_id(sent, short_throttle):
    made = [make_event() for _ in range(3)]

    async def scenario():
        for _ in range(20):
            await asyncio.to_thread(timeline_signal.poke)
        await sent.wait()

    run_loop(scenario)
    assert sent == [("updates", {
        "type": "broadcast", "data": {"type": "timeline_changed", "latest_id": made[-1].id},
    })]


def test_pokes_from_worker_threads_reach_the_loop_safely(sent, short_throttle):
    # In debug mode asyncio refuses ``call_later`` from another thread: a poke that touched the timer directly
    # (instead of going through ``call_soon_threadsafe``) would be dropped and nothing would be sent.
    make_event()

    async def scenario():
        await asyncio.gather(*(asyncio.to_thread(timeline_signal.poke) for _ in range(5)))
        await sent.wait()

    run_loop(scenario, debug=True)
    assert len(sent) == 1


def test_a_sustained_stream_sends_at_the_throttle_rate(sent, short_throttle):
    make_event()

    async def scenario():
        for _ in range(40):
            timeline_signal.poke()
            await asyncio.sleep(0.005)
        await window_end()

    run_loop(scenario)
    # 0.2 s of pokes with a 0.05 s window: well below one signal per poke (40), well above a single one.
    assert 2 <= len(sent) <= 8


def test_the_signal_waits_for_the_window_then_a_later_poke_opens_a_new_one(sent, short_throttle):
    make_event()

    async def scenario():
        timeline_signal.poke()
        await asyncio.sleep(0.005)
        early = len(sent)
        await sent.wait()
        first = len(sent)
        timeline_signal.poke()
        await sent.wait(2)
        return early, first, len(sent)

    assert run_loop(scenario) == (0, 1, 2)


def test_an_empty_table_sends_nothing(sent, short_throttle):
    async def scenario():
        timeline_signal.poke()
        await window_end()

    run_loop(scenario)
    assert sent == []


def test_a_failed_send_is_logged_and_the_next_poke_still_works(monkeypatch, short_throttle):
    make_event()
    attempts = SentMessages()
    logged = []

    async def group_send(group, message):
        attempts.append(message)
        if len(attempts) == 1:
            raise RuntimeError("layer down")

    monkeypatch.setattr(timeline_signal, "get_channel_layer", lambda: SimpleNamespace(group_send=group_send))
    # Spy on the logger itself: other tests of the suite reconfigure the ``twicc`` loggers, so ``caplog`` is not reliable.
    monkeypatch.setattr(timeline_signal.logger, "exception", lambda message, *args: logged.append(message % args))

    async def scenario():
        timeline_signal.poke()
        await attempts.wait()
        timeline_signal.poke()
        await attempts.wait(2)

    run_loop(scenario)
    assert len(attempts) == 2
    assert logged == ["Timeline signal could not be sent"]


def test_the_emission_does_not_need_the_db_write_lock(sent, short_throttle):
    make_event()

    async def scenario():
        db_writer.start_db_writer()
        release = asyncio.Event()
        acquired = asyncio.Event()

        async def hold_the_lock():
            async def inside():
                acquired.set()
                await release.wait()

            await db_writer.run_under_db_write_lock(inside)

        holder = asyncio.create_task(hold_the_lock())
        try:
            await asyncio.wait_for(acquired.wait(), 3)
            timeline_signal.poke()
            await sent.wait()
            return len(sent)
        finally:
            release.set()
            await holder
            await db_writer.stop_db_writer()

    assert run_loop(scenario) == 1


def test_stopping_the_signal_drops_a_pending_window(sent, short_throttle):
    make_event()

    async def scenario():
        timeline_signal.poke()
        await asyncio.sleep(0)  # one loop step: the window is armed
        timeline_signal.stop_timeline_signal()
        await window_end()

    run_loop(scenario)
    assert sent == []


def test_a_restart_on_a_live_loop_does_not_fire_the_window_of_the_previous_run(sent, short_throttle):
    # Only ``timer.cancel()`` in ``stop_timeline_signal`` prevents the old window from firing: after the
    # restart the loop is set again, so ``_fire`` would otherwise flush a signal nobody asked for.
    make_event()

    async def scenario():
        timeline_signal.poke()
        await asyncio.sleep(0)  # one loop step: the window is armed
        timeline_signal.stop_timeline_signal()
        timeline_signal.start_timeline_signal(asyncio.get_running_loop())
        await window_end()

    run_loop(scenario)
    assert sent == []


def test_a_message_reaches_a_websocket_client_through_the_updates_group(short_throttle):
    """The real channel layer: a consumer in the ``updates`` group receives the unfiltered frame."""
    from channels.layers import get_channel_layer

    make_event()

    async def scenario():
        layer = get_channel_layer()
        channel = await layer.new_channel()
        await layer.group_add("updates", channel)
        timeline_signal.start_timeline_signal(asyncio.get_running_loop())
        timeline_signal.poke()
        message = await asyncio.wait_for(layer.receive(channel), timeout=2)
        timeline_signal.stop_timeline_signal()
        return message

    message = asyncio.run(scenario())
    assert message["type"] == "broadcast" and message["data"]["type"] == "timeline_changed"
    assert isinstance(message["data"]["latest_id"], int)


# -- Wiring ---------------------------------------------------------------------------------------------------------


def test_the_server_source_starts_the_signal_before_the_orchestrators_and_stops_it_at_shutdown():
    # Read the source without importing it: the import cleans the pytest process environment.
    source = Path(find_spec("twicc.cli.run").origin).read_text()
    start = source.index("start_timeline_signal(asyncio.get_running_loop())")
    orchestrators = source.index("await orchestrators.start_all(")
    cancel = source.index('await _cancel_task(title_auto_task, "Automatic title task")')
    shutdown = source[cancel:source.index("Stop cross-provider tasks first", cancel)]
    assert start < orchestrators
    assert "stop_timeline_signal()" in shutdown, "the normal shutdown stops it right after the title task"
    # The outer ``finally`` (partial start) stops the signal FIRST, so a failing cancel cannot skip it.
    outer = source[source.index("# Own partial coordinator startup"):]
    assert 0 <= outer.index("stop_timeline_signal()") < outer.index("_cancel_task(")
    assert "timeline_backfill" not in source and "_guarded_timeline_backfill" not in source
    assert "from twicc.core.services.timeline_signal import start_timeline_signal, stop_timeline_signal" in source


# Metadata resolution does not allocate a new event ID.
def resolution_fixture(project):
    session = Session.objects.create(id='final-signal', project=project, provider='codex',
        file_path='final.jsonl', storage_incarnation='source', history_epoch=0)
    ending = record_event_sync(TimelineKind.TURN_ENDED, session_id=session.id, project_id=project.id,
        provider='codex', actor='agent', dedupe_key='final-ending',
        data={'final_message': {'state': 'pending', 'storage_incarnation': 'source', 'history_epoch': 0}})
    return ending


def resolve_ending(ending):
    return record_event_sync(TimelineKind.TURN_ENDED, session_id=ending.session_id,
        project_id=ending.project_id, provider=ending.provider, occurred_at=ending.occurred_at,
        dedupe_key=ending.dedupe_key, final_message_resolution={
            'state': 'none', 'storage_incarnation': 'source', 'history_epoch': 0})


def test_final_resolution_signals_without_new_event_id(project, sent, short_throttle):
    ending = resolution_fixture(project)

    async def scenario():
        assert await asyncio.to_thread(resolve_ending, ending)
        await sent.wait()
        assert await asyncio.to_thread(resolve_ending, ending)  # Replay stays silent.
        await window_end()

    run_loop(scenario)
    assert sent == [('updates', {'type': 'broadcast', 'data': {
        'type': 'timeline_changed', 'latest_id': ending.pk, 'finalized_ending_ids': [ending.pk]}})]
    assert TimelineEvent.objects.count() == 1


def test_final_resolution_rollback_suppresses_invalidation(project, sent, short_throttle):
    ending = resolution_fixture(project)

    def rollback():
        with pytest.raises(RuntimeError), transaction.atomic():
            assert resolve_ending(ending)
            raise RuntimeError('rollback')

    async def scenario():
        await asyncio.to_thread(rollback)
        await window_end()

    run_loop(scenario)
    assert sent == []
    ending.refresh_from_db()
    assert ending.data['final_message']['state'] == 'pending'


def test_finalized_ids_coalesce_with_all_pokes_in_window(sent, short_throttle):
    latest = make_event()

    async def scenario():
        timeline_signal.poke(finalized_ending_ids=[8, 3])
        timeline_signal.poke()
        timeline_signal.poke(finalized_ending_ids=[8, 5])
        await sent.wait()
        timeline_signal.poke()
        await sent.wait(2)

    run_loop(scenario)
    assert sent[0][1]['data'] == {'type': 'timeline_changed', 'latest_id': latest.pk,
                                'finalized_ending_ids': [3, 5, 8]}
    assert sent[1][1]['data'] == {'type': 'timeline_changed', 'latest_id': latest.pk}
