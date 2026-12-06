"""Transcript preparation must let the watcher acquire writer admission."""

import asyncio

import orjson

import pytest

from tests.test_completion_publication import bridge, open_candidate
from tests.test_timeline_messages import content_row_factory, live_session
from twicc.agent.completion_types import NativeMessageRef
from twicc.agent.semantic_types import Classification
from twicc.core.enums import Provider
from twicc.core.prepared_models import prepared_refresh

__all__ = ['bridge', 'content_row_factory', 'live_session']
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize('block_context', [False, True])
def test_shell_context_reads_release_writer_for_indexing(bridge, live_session, monkeypatch, block_context):
    from threading import Event
    from twicc import timeline_decision_task as runtime
    from twicc.core.content_storage import readers
    from twicc.providers import db_writer

    manager, agent = bridge
    f = live_session
    f.append(f.message('user', 'Run the full suite.', user=True),
             f.message('final', 'The suite is still running.'), capture=False)
    prepared_refresh(f.session)
    agent.session_id, agent.project_id = f.session.pk, f.session.project_id
    agent.provider = manager.provider = Provider(f.provider)
    agent.process_run.session_id, agent.process_run.provider = f.session.pk, f.provider
    agent.process_run.save(update_fields=['session_id', 'provider'])
    manager._agents = {f.session.pk: agent}
    agent._completion_storage_incarnation = f.session.storage_incarnation
    agent._completion_history_epoch = f.session.history_epoch
    agent.completion_shell_snapshot = lambda: ({
        'key': 'tests', 'owner': 'root', 'command': 'uv run pytest',
        'description': 'Run the suite', 'started_at': None, 'start_line': None,
        'owner_ref': 'root', 'generation': 1, 'output_path': None, 'tool_id': 'tool',
    },)
    monkeypatch.setattr(runtime, '_live_ending', lambda row: (manager, agent)
        if agent._completion_pending_ending is not None
        and agent._completion_pending_ending.id == str(row.pk) else None)
    original_decode = readers.decode_content
    observations = []
    preparing, release_read = Event(), Event()
    if block_context:
        from twicc.core.services import timeline_messages
        capture = timeline_messages.capture_message_context

        def slow_context(*args, **kwargs):
            preparing.set()
            assert release_read.wait(3), 'The test must release preparation.'
            return capture(*args, **kwargs)

        monkeypatch.setattr(timeline_messages, 'capture_message_context', slow_context)

    def decode(content):
        observations.append(db_writer._holds_db_write_lease())
        return original_decode(content)

    async def classify(request, **kwargs):
        assert request.payload['previous_messages'][-1]['text'] == 'The suite is still running.'
        return Classification('NO', 'Tests must finish.'), 'provider'

    async def no_wait(*args):
        return None

    monkeypatch.setattr(runtime, 'classify', classify)
    monkeypatch.setattr(runtime, '_wait', no_wait)

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        open_candidate(manager, agent)
        agent.completion_controller.provider_ended(0, final_ref=NativeMessageRef(
            'claude_uuid' if f.provider == 'claude_code' else 'codex_item', 'final',
            None if f.provider == 'claude_code' else 'native-turn'))
        await manager._confirm_completion(agent, agent.completion_controller.candidate())
        monkeypatch.setattr(readers, 'decode_content', decode)
        worker = runtime.DecisionRuntime()
        try:
            if block_context:
                scheduling = asyncio.create_task(worker.schedule_cycle())
                assert await asyncio.to_thread(preparing.wait, 2)
                indexing = asyncio.create_task(db_writer.run_under_db_write_lock(lambda: asyncio.to_thread(
                    f.append, f.message('later', 'Unrelated later source.'), capture=False)))
                try:
                    # A stalled source reader cannot prevent real ingestion.
                    await asyncio.wait_for(asyncio.shield(indexing), 1)
                finally:
                    release_read.set()
                await indexing
                await scheduling
            else:
                await worker.schedule_cycle()
            await asyncio.gather(*tuple(worker.workers.values()))
        finally:
            await worker.stop()
            agent._cancel_completion_timer()

    asyncio.run(scenario())
    assert observations, 'Exercise real transcript decompression.'
    if not block_context:
        assert not any(observations), 'Source preparation must not own writer admission.'


def test_new_candidate_does_not_read_previous_context_under_ingestion_lock(live_session, monkeypatch):
    from twicc.core.content_storage import readers
    from twicc.core.models import TimelineDecision
    from twicc.providers import db_writer

    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Only Claude messages need classification.')
    f.append(f.message('user', 'Implement the fix.', user=True), capture=False)
    original_decode = readers.decode_content
    old_ids = set(f.session.items.values_list('current_content_id', flat=True))
    old_reads_under_lock = []

    def decode(content):
        if content.pk in old_ids and db_writer._holds_db_write_lease():
            import traceback
            if any(frame.name == 'capture_message_context' for frame in traceback.extract_stack()):
                old_reads_under_lock.append(content.pk)
        return original_decode(content)

    monkeypatch.setattr(readers, 'decode_content', decode)

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        await db_writer.run_under_db_write_lock(lambda: asyncio.to_thread(
            f.append, f.message('answer', 'The fix is ready.')))

    asyncio.run(scenario())
    assert TimelineDecision.objects.filter(kind='message').count() == 1
    assert old_reads_under_lock == []


def _live_agents(monkeypatch, *session_ids):
    """Sessions whose agent still runs: their missing references may still arrive."""
    from types import SimpleNamespace

    from twicc.agent import registry

    agents = SimpleNamespace(active_session_ids=lambda: frozenset(session_ids))
    monkeypatch.setattr(registry, 'get_agent_manager_registry', lambda: agents)


def test_recovery_retries_only_missing_references_after_new_indexing(live_session, monkeypatch):
    from twicc import timeline_decision_task as runtime
    from twicc.core.content_storage import readers
    from twicc.core.models import TimelineDecision
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    f.append(f.message('old', 'Old source text.'), capture=False)
    old_ids = set(f.session.items.values_list('current_content_id', flat=True))
    native = NativeMessageRef('claude_uuid' if f.provider == 'claude_code' else 'codex_item',
                             'late', None if f.provider == 'claude_code' else 'native-turn')
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [native._asdict()]})
    decoded = []
    original_decode = readers.decode_content

    def decode(content):
        decoded.append(content.pk)
        assert not db_writer._holds_db_write_lease()
        return original_decode(content)

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
            assert f.session.id in worker.pending_sources
            monkeypatch.setattr(readers, 'decode_content', decode)
            await worker.recover_sources()
            assert decoded == []  # No new indexed data: no repeated search.
            await asyncio.to_thread(f.append, f.message('late', 'The delayed answer.', final=None), capture=False)
            decoded.clear()
            await worker.recover_sources()
            assert worker.pending_sources == {}
            assert worker.source_misses == {}  # A resolved session keeps no retry state.
            assert not old_ids.intersection(decoded)
            if f.provider == 'claude_code':
                row = await asyncio.to_thread(TimelineDecision.objects.get, kind='message')
                assert row.payload['target'] == {'text': 'The delayed answer.'}
            else:
                assert await asyncio.to_thread(f.texts) == ['The delayed answer.']
        finally:
            await worker.stop()

    asyncio.run(scenario())


def test_recovery_reads_past_a_lost_turn_ending_without_references(live_session, monkeypatch):
    """A lost turn closed at boot stores ``message_refs: null``: recovery reads past it, then the next boundary."""
    from twicc import timeline_decision_task as runtime
    from twicc.core.models import TimelineEvent
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    # The boot reconciliation writes the turn end of a lost process with no references.
    lost = record_event_sync('turn.ended', session_id=f.session.id, actor='system', data={'background_work': None})
    assert TimelineEvent.objects.get(pk=lost.pk).data['message_refs'] is None
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native = NativeMessageRef(kind, 'later', None if f.provider == 'claude_code' else 'native-turn')
    later = record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                              data={'message_refs': [native._asdict()]})

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
            assert worker.source_event_cursor == later.pk
            assert native in worker.pending_source_refs[f.session.id]
        finally:
            await worker.stop()

    asyncio.run(scenario())


def test_recovery_reads_a_missing_reference_again_only_after_new_items_or_groups(live_session, monkeypatch):
    """A reference that never resolves costs no read while its session and its pending groups stay unchanged."""
    from twicc import timeline_decision_task as runtime
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    f.append(f.message('old', 'Old source text.'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [NativeMessageRef(kind, 'never', native_turn)._asdict()]})
    reads = []
    original = runtime._prepare_referenced_sources

    def recorded(session_id, groups, *args, **kwargs):
        reads.append(session_id)
        return original(session_id, groups, *args, **kwargs)

    monkeypatch.setattr(runtime, '_prepare_referenced_sources', recorded)

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
            assert reads == [f.session.id] and f.session.id in worker.pending_sources
            await worker.recover_sources()
            await worker.recover_sources()
            assert reads == [f.session.id]  # Nothing changed: no read at all.
            await asyncio.to_thread(f.append, f.message('other', 'An unrelated answer.', final=None), capture=False)
            await worker.recover_sources()
            assert reads == [f.session.id] * 2  # A newer item may hold the reference.
            await worker.recover_sources()
            assert reads == [f.session.id] * 2
            await asyncio.to_thread(record_event_sync, 'turn.ended', session_id=f.session.id, actor='agent',
                                    data={'message_refs': [NativeMessageRef(kind, 'other', native_turn)._asdict()]})
            await worker.recover_sources()
            assert reads == [f.session.id] * 3  # A new pending group is always read.
            assert f.session.id in worker.pending_sources  # 'never' still waits.
        finally:
            await worker.stop()

    asyncio.run(scenario())


def test_a_missing_reference_is_abandoned_once_its_session_stopped_and_was_read(live_session, monkeypatch):
    """Only a live agent writes the awaited message: a stopped, fully read session stops the search."""
    from twicc import provider_homes
    from twicc import timeline_decision_task as runtime
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    for name in ('claude_projects_dir', 'codex_sessions_dir'):
        monkeypatch.setattr(provider_homes, name, lambda: f.path.parent)
    f.append(f.message('old', 'Old source text.'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [NativeMessageRef(kind, 'never', native_turn)._asdict()]})
    reads = []
    original = runtime._prepare_referenced_sources

    def recorded(session_id, groups, *args, **kwargs):
        reads.append(session_id)
        return original(session_id, groups, *args, **kwargs)

    monkeypatch.setattr(runtime, '_prepare_referenced_sources', recorded)

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            _live_agents(monkeypatch, f.session.id)
            await worker.recover_sources()
            assert f.session.id in worker.pending_sources  # The agent may still write it.
            _live_agents(monkeypatch)  # The agent stops, its last line not read yet.
            with f.path.open('ab') as stream:
                stream.write(orjson.dumps(f.message('tail', 'An unread tail.', final=None)) + b'\n')
            await worker.recover_sources()
            assert f.session.id in worker.pending_sources
            await asyncio.to_thread(f.append, capture=False)  # The watcher reads the tail.
            await worker.recover_sources()
            assert worker.pending_sources == {} and worker.source_misses == {}
            reads.clear()
            await worker.recover_sources()
            assert reads == []
        finally:
            await worker.stop()

    asyncio.run(scenario())


def test_a_missing_reference_of_a_session_stopping_later_is_abandoned_without_a_new_read(
        live_session, monkeypatch):
    """A session skipped as unchanged is abandoned as soon as its agent is gone."""
    from twicc import provider_homes
    from twicc import timeline_decision_task as runtime
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    for name in ('claude_projects_dir', 'codex_sessions_dir'):
        monkeypatch.setattr(provider_homes, name, lambda: f.path.parent)
    f.append(f.message('old', 'Old source text.'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [NativeMessageRef(kind, 'never', native_turn)._asdict()]})

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            _live_agents(monkeypatch, f.session.id)
            await worker.recover_sources()
            await worker.recover_sources()
            assert f.session.id in worker.pending_sources
            _live_agents(monkeypatch)
            await worker.recover_sources()
            assert worker.pending_sources == {} and worker.source_misses == {}
        finally:
            await worker.stop()

    asyncio.run(scenario())


def test_recovery_does_not_resurrect_expired_decisions_on_later_pages(live_session, monkeypatch):
    from datetime import timedelta
    from django.utils import timezone
    from twicc import timeline_decision_task as runtime
    from twicc.core.models import TimelineDecision
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    f.append(f.message('old', 'A previously hidden message.'), capture=False)
    native = NativeMessageRef('claude_uuid' if f.provider == 'claude_code' else 'codex_item',
                             'old', None if f.provider == 'claude_code' else 'native-turn')
    for _ in range(2):
        record_event_sync('turn.started', session_id=f.session.id, actor='agent', data={'message_refs': []})
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
        occurred_at=timezone.now() - timedelta(days=3), data={'message_refs': [native._asdict()]})
    monkeypatch.setattr(runtime, 'BATCH_SIZE', 2)

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()  # Reads every page of boundaries in one cycle.
            assert not worker.source_events_pending
            assert worker.pending_sources == {}
        finally:
            await worker.stop()

    asyncio.run(scenario())
    assert f.texts() == []
    assert not TimelineDecision.objects.exists()


def test_unbound_source_recovery_rotates_past_missing_sessions(live_session, monkeypatch):
    from uuid import uuid4
    from django.utils import timezone
    from twicc import timeline_decision_task as runtime
    from twicc.core.models import LogicalTurn, Session
    from twicc.providers import db_writer

    f = live_session
    f.append(f.message('answer', 'An indexed answer.'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    for index in range(2):
        session = Session.objects.create(id=f'missing-{index}', file_path=f'missing-{index}.jsonl',
                                         project=f.session.project, provider=f.provider)
        LogicalTurn.objects.create(id=uuid4(), session_id=session.id, provider=f.provider, run_id=uuid4(),
            ordinal=1, position=1, source_floor=0, opened_at=timezone.now(),
            first_ref=NativeMessageRef(kind, 'missing', native_turn)._asdict())
    turn = LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider, run_id=uuid4(),
        ordinal=1, position=1, source_floor=0, opened_at=timezone.now(),
        first_ref=NativeMessageRef(kind, 'answer', native_turn)._asdict())
    monkeypatch.setattr(runtime, 'BATCH_SIZE', 2)

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
            await asyncio.to_thread(turn.refresh_from_db)
            assert turn.storage_incarnation is None
            await worker.recover_sources()
            await asyncio.to_thread(turn.refresh_from_db)
            await asyncio.to_thread(f.session.refresh_from_db)
            assert turn.storage_incarnation == f.session.storage_incarnation
            assert turn.history_epoch == f.session.history_epoch
        finally:
            await worker.stop()

    asyncio.run(scenario())


def _mid_turn_message(f, line_uuid, source_uuid, text):
    """The attachment the Claude CLI writes for a message sent while the agent works."""
    return {'type': 'attachment', 'uuid': line_uuid, 'parentUuid': 'previous', 'isSidechain': False,
            'timestamp': f.message('x', '')['timestamp'], 'sessionId': f.session.id,
            'attachment': {'type': 'queued_command', 'commandMode': 'prompt', 'source_uuid': source_uuid,
                           'prompt': [{'type': 'text', 'text': text}]}}


def test_a_claude_message_sent_mid_turn_is_a_user_message_in_the_chat_and_the_timeline(live_session):
    from twicc.core.enums import ItemKind

    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude only: the CLI records a mid-turn message as a queued_command attachment')
    f.append(_mid_turn_message(f, 'attachment-line', 'sent-message', 'Also check the logs.'))
    item = f.session.items.get(line_num=1)
    assert item.kind == ItemKind.USER_MESSAGE
    assert f.texts() == ['Also check the logs.']
    # A queued command stays an attachment: the goal lifecycle reads it there.
    command = _mid_turn_message(f, 'command-line', 'sent-command', '/goal ship it')
    f.append(command)
    assert f.session.items.get(line_num=2).kind == ItemKind.SYSTEM


def test_the_decision_task_resolves_a_claude_message_sent_mid_turn(live_session, monkeypatch):
    from twicc import timeline_decision_task as runtime
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude only: the CLI records a mid-turn message as a queued_command attachment')
    f.append(_mid_turn_message(f, 'attachment-line', 'sent-message', 'Also check the logs.'), capture=False)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [NativeMessageRef('claude_uuid', 'sent-message')._asdict()]})

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
            assert worker.pending_sources == {}
            assert worker.source_misses == {}
        finally:
            await worker.stop()

    asyncio.run(scenario())


def test_a_gone_source_file_counts_as_fully_read(live_session, monkeypatch, tmp_path):
    from twicc import provider_homes
    from twicc import timeline_decision_task as runtime

    f = live_session
    for name in ('claude_projects_dir', 'codex_sessions_dir'):
        monkeypatch.setattr(provider_homes, name, lambda: tmp_path / 'elsewhere')
    assert runtime._source_fully_read(f.session.id)  # No file can receive another line.
    for name in ('claude_projects_dir', 'codex_sessions_dir'):
        monkeypatch.setattr(provider_homes, name, lambda: f.path.parent)
    f.path.write_bytes(b'{}\n')
    assert not runtime._source_fully_read(f.session.id)  # Three bytes the watcher has not read.


def test_a_restart_reads_only_items_added_after_a_persisted_miss(live_session, monkeypatch):
    """A miss survives the process: a new runtime with an empty locator reads nothing, then only new items."""
    from twicc import timeline_decision_task as runtime
    from twicc.core.content_storage import readers
    from twicc.core.models import TimelineSourceMiss
    from twicc.core.services import timeline_source_reads
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    for line in range(3):
        f.append(f.message(f'old-{line}', f'Old source text {line}.'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [NativeMessageRef(kind, 'never', native_turn)._asdict()]})
    decoded = []
    original_decode = readers.decode_content

    def decode(content):
        decoded.append(content.pk)
        return original_decode(content)

    async def recover():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        timeline_source_reads._locators.clear()  # A new process: nothing remembered in memory.
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
            return worker
        finally:
            await worker.stop()

    asyncio.run(recover())
    assert TimelineSourceMiss.objects.filter(session_id=f.session.id).count() == 1
    monkeypatch.setattr(readers, 'decode_content', decode)
    worker = asyncio.run(recover())
    assert decoded == []  # Nothing newer than the persisted search: no source read at all.
    assert f.session.id in worker.pending_sources
    f.append(f.message('newer', 'A newer line.', final=None), capture=False)
    newest = f.session.items.order_by('-line_num').first().current_content_id
    decoded.clear()  # The slice itself reads its previous line.
    asyncio.run(recover())
    assert decoded == [newest]
    f.append(f.message('never', 'It came after all.', final=None), capture=False)
    asyncio.run(recover())
    assert not TimelineSourceMiss.objects.filter(session_id=f.session.id).exists()  # Found: forgotten.


def test_a_persisted_miss_survives_a_later_read_of_other_references(live_session, monkeypatch):
    """Startup reads turn boundaries in batches: a batch that does not ask for a missed reference keeps it."""
    from twicc import provider_homes
    from twicc import timeline_decision_task as runtime
    from twicc.core.models import TimelineSourceMiss
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    for name in ('claude_projects_dir', 'codex_sessions_dir'):
        monkeypatch.setattr(provider_homes, name, lambda: f.path.parent)
    _live_agents(monkeypatch)  # A stopped session, read to the end: its missed search is abandoned.
    f.append(f.message('answer', 'An indexed answer.'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    never, answer = NativeMessageRef(kind, 'never', native_turn), NativeMessageRef(kind, 'answer', native_turn)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': [never._asdict()]})

    def persisted():
        return list(TimelineSourceMiss.objects.values_list('ref', flat=True))

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
            assert worker.pending_sources == {}  # Abandoned, its proof persisted.
            assert await asyncio.to_thread(persisted) == [runtime._ref_key(never)]
            # The next batch of boundaries names only a reference that exists.
            await asyncio.to_thread(record_event_sync, 'turn.ended', session_id=f.session.id, actor='agent',
                                    data={'message_refs': [answer._asdict()]})
            await worker.recover_sources()
        finally:
            await worker.stop()

    asyncio.run(scenario())
    assert persisted() == [runtime._ref_key(never)]


def _recover_in_new_process(monkeypatch):
    """One recovery pass of a fresh runtime with an empty locator, as after a restart."""
    from twicc import timeline_decision_task as runtime
    from twicc.core.services import timeline_source_reads
    from twicc.providers import db_writer

    async def recover():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        timeline_source_reads._locators.clear()
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
            return worker
        finally:
            await worker.stop()

    return asyncio.run(recover())


def test_a_reference_to_a_line_never_published_is_not_read_again_after_a_restart(live_session, monkeypatch):
    """A compaction summary named as a turn's message is found once, then never searched again."""
    from twicc import timeline_decision_task as runtime
    from twicc.core.content_storage import readers
    from twicc.core.models import TimelineSourceMiss
    from twicc.core.services.session_timeline import record_event_sync

    f = live_session
    from django.utils import timezone

    if f.provider != 'claude_code':
        pytest.skip('Only a Claude user echo names a line that is not a message (a compaction summary).')
    _live_agents(monkeypatch, f.session.id)
    summary = {'type': 'user', 'uuid': 'summary', 'timestamp': timezone.now().isoformat(), 'isCompactSummary': True,
               'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'Summary of the conversation.'}]}}
    f.append(f.message('old', 'Old source text.'), summary, capture=False)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [NativeMessageRef('claude_uuid', 'summary', None)._asdict()]})
    applied = []
    original_apply = runtime._apply_referenced_sources
    monkeypatch.setattr(runtime, '_apply_referenced_sources', lambda *args: applied.append(args) or original_apply(*args))

    worker = _recover_in_new_process(monkeypatch)
    assert worker.pending_sources == {}
    assert applied == []  # Nothing in it can be published.
    assert list(TimelineSourceMiss.objects.values_list('ref', 'found_line')) == [('claude_uuid:summary:', 2)]
    decoded = []
    original_decode = readers.decode_content
    monkeypatch.setattr(readers, 'decode_content', lambda content: decoded.append(content.pk) or original_decode(content))
    _recover_in_new_process(monkeypatch)
    assert decoded == []
    assert list(TimelineSourceMiss.objects.values_list('ref', 'found_line')) == [('claude_uuid:summary:', 2)]


def test_a_found_line_of_an_api_message_is_not_settled(live_session, monkeypatch):
    """An API message id can gain lines later: its group stays searched, even when nothing in it is a message."""
    from twicc.core.enums import ItemKind
    from twicc.core.models import TimelineSourceMiss
    from twicc.core.services.session_timeline import record_event_sync

    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Only Claude lines carry an API message id.')
    _live_agents(monkeypatch, f.session.id)
    f.append(f.message('quiet', 'No response requested.', message_id='msg-1'), capture=False)
    assert f.session.items.get(line_num=1).kind == ItemKind.SYSTEM
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [NativeMessageRef('claude_uuid', 'quiet', None)._asdict()]})
    _recover_in_new_process(monkeypatch)
    assert not TimelineSourceMiss.objects.filter(found_line__isnull=False).exists()


def test_old_persisted_misses_are_dropped_once_per_process(live_session, monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    from twicc import timeline_decision_task as runtime
    from twicc.core.models import TimelineSourceMiss
    from twicc.providers import db_writer

    old = timezone.now() - runtime.SOURCE_MISS_RETENTION - timedelta(minutes=1)
    TimelineSourceMiss.objects.create(session_id='gone', ref='claude_uuid:x:', floor=0, watermark=1, recorded_at=old)
    TimelineSourceMiss.objects.create(session_id='kept', ref='claude_uuid:y:', floor=0, watermark=1,
                                      recorded_at=timezone.now())

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
        finally:
            await worker.stop()

    asyncio.run(scenario())
    assert list(TimelineSourceMiss.objects.values_list('session_id', flat=True)) == ['kept']


def test_a_persisted_miss_of_another_source_scope_is_ignored(live_session):
    from django.utils import timezone

    from twicc import timeline_decision_task as runtime
    from twicc.core.models import TimelineSourceMiss

    f = live_session
    f.append(f.message('old', 'Old source text.'), capture=False)
    prepared_refresh(f.session)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    ref = NativeMessageRef(kind, 'never', native_turn)
    for incarnation in ('rewritten-history', f.session.storage_incarnation):
        TimelineSourceMiss.objects.update_or_create(session_id=f.session.id, ref=runtime._ref_key(ref), defaults={
            'floor': 0, 'watermark': 10 ** 9, 'storage_incarnation': incarnation,
            'history_epoch': f.session.history_epoch, 'recorded_at': timezone.now()})
        *_, misses = runtime._prepare_referenced_sources(f.session.id, [{ref}])
        assert bool(misses.known) is (incarnation == f.session.storage_incarnation)


def test_a_message_sent_mid_turn_is_published_by_a_bounded_recovery(live_session, monkeypatch):
    """A reference no turn names is read within its turn's bounds, and published from that same read."""
    from datetime import timedelta

    from django.utils import timezone

    from twicc.core.services.session_timeline import record_event_sync

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    old = timezone.now() - timedelta(days=1)
    turn = '00000000-0000-4000-8000-0000000000bb'

    def at(record, moment):
        record['timestamp'] = moment.isoformat()
        return record

    f.append(*(at(f.message(f'before-{n}', f'Before {n}.'), old - timedelta(hours=2)) for n in range(3)),
             at(f.message('mid', 'Sent while working.', user=True), old), capture=False)
    f.append(at(f.message('after', 'After.'), old + timedelta(hours=3)), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    record_event_sync('turn.started', session_id=f.session.id, actor='agent', occurred_at=old - timedelta(minutes=1),
                      dedupe_key=f'turn:{turn}:turn.started', data={'message_refs': []})
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', occurred_at=old + timedelta(minutes=1),
                      dedupe_key=f'turn:{turn}:turn.ended',
                      data={'message_refs': [NativeMessageRef(kind, 'mid', native_turn)._asdict()]})
    worker = _recover_in_new_process(monkeypatch)
    assert f.texts() == ['Sent while working.']
    assert worker.pending_sources == {}


def _old_turn(f, turn, old, refs, *, journal_ref=None):
    """Lines before, during and long after a day-old turn, its two boundaries, and its journal row."""
    from datetime import timedelta
    from uuid import UUID, uuid4

    from twicc.core.models import LogicalTurn
    from twicc.core.services.session_timeline import record_event_sync

    def at(record, moment):
        record['timestamp'] = moment.isoformat()
        return record

    f.append(at(f.message('during', 'During the turn.'), old), capture=False)
    f.append(*(at(f.message(f'after-{n}', f'After {n}.'), old + timedelta(hours=3)) for n in range(3)), capture=False)
    prepared_refresh(f.session)
    record_event_sync('turn.started', session_id=f.session.id, actor='agent', occurred_at=old - timedelta(minutes=1),
                      dedupe_key=f'turn:{turn}:turn.started', data={'message_refs': [ref._asdict() for ref in refs]})
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', occurred_at=old + timedelta(minutes=1),
                      dedupe_key=f'turn:{turn}:turn.ended', data={'message_refs': []})
    if journal_ref is not None:
        LogicalTurn.objects.create(
            id=UUID(turn), session_id=f.session.id, provider=f.provider, run_id=uuid4(), ordinal=1, position=1,
            source_floor=0, opened_at=old - timedelta(minutes=1), closed_at=old + timedelta(minutes=1),
            storage_incarnation=f.session.storage_incarnation, history_epoch=f.session.history_epoch,
            first_ref=journal_ref._asdict())
    return [f.session.items.get(line_num=line).current_content_id for line in (2, 3, 4)]


def _decoded(monkeypatch):
    from twicc.core.content_storage import readers

    decoded = []
    original = readers.decode_content
    monkeypatch.setattr(readers, 'decode_content', lambda content: decoded.append(content.pk) or original(content))
    return decoded


@pytest.mark.parametrize('journal', [True, False], ids=['named-by-its-turn', 'noted-at-its-opening'])
def test_a_reference_of_a_closed_turn_is_not_read_past_its_closing(live_session, monkeypatch, journal):
    """A closed turn's reference, named by its journal row or noted by its opening, stops at its closing."""
    from datetime import timedelta

    from django.utils import timezone

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    never = NativeMessageRef(kind, 'never', native_turn)
    after = _old_turn(f, '00000000-0000-4000-8000-0000000000cc', timezone.now() - timedelta(days=1), [never],
                      journal_ref=never if journal else None)
    decoded = _decoded(monkeypatch)
    worker = _recover_in_new_process(monkeypatch)
    assert f.session.id in worker.pending_sources
    assert decoded and not set(decoded) & set(after)  # The lines written hours after its closing stay unread.


@pytest.mark.parametrize('journal', [True, False], ids=['named-by-its-turn', 'noted-at-its-opening'])
def test_a_restart_reuses_the_closed_bounds_of_a_persisted_miss(live_session, monkeypatch, journal):
    """A closed turn's lines never change: the next process does not compute its bounds again."""
    from datetime import timedelta

    from django.utils import timezone

    from twicc.core.models import TimelineSourceMiss
    from twicc.core.services import timeline_messages

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    never = NativeMessageRef(kind, 'never', native_turn)
    _old_turn(f, '00000000-0000-4000-8000-0000000000dd', timezone.now() - timedelta(days=1), [never],
              journal_ref=never if journal else None)
    _recover_in_new_process(monkeypatch)
    bounds = list(TimelineSourceMiss.objects.values_list('floor', 'ceiling'))
    assert len(bounds) == 1 and bounds[0][1] is not None
    computed = []
    original = timeline_messages._source_line_at
    monkeypatch.setattr(timeline_messages, '_source_line_at', lambda *args: computed.append(args) or original(*args))
    worker = _recover_in_new_process(monkeypatch)
    assert computed == []
    assert f.session.id in worker.pending_sources
    assert list(TimelineSourceMiss.objects.values_list('floor', 'ceiling')) == bounds


def test_a_settled_reference_computes_no_bound_after_a_restart(live_session, monkeypatch):
    """A reference settled as never published is dropped before its turn's bounds are computed."""
    from datetime import timedelta

    from django.utils import timezone

    from twicc.core.models import TimelineSourceMiss
    from twicc.core.services import timeline_messages

    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Only a Claude user echo names a line that is not a message (a compaction summary).')
    _live_agents(monkeypatch, f.session.id)
    old = timezone.now() - timedelta(days=1)
    f.append({'type': 'user', 'uuid': 'summary', 'timestamp': old.isoformat(), 'isCompactSummary': True,
              'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'Summary.'}]}}, capture=False)
    _old_turn(f, '00000000-0000-4000-8000-0000000000ee', old, [NativeMessageRef('claude_uuid', 'summary', None)])
    _recover_in_new_process(monkeypatch)
    assert list(TimelineSourceMiss.objects.values_list('found_line', flat=True)) == [1]
    computed = []
    original = timeline_messages._source_line_at
    monkeypatch.setattr(timeline_messages, '_source_line_at', lambda *args: computed.append(args) or original(*args))
    _recover_in_new_process(monkeypatch)
    assert computed == []


def test_a_session_spanning_several_pages_is_prepared_once(live_session, monkeypatch):
    from twicc import timeline_decision_task as runtime
    from twicc.core.services.session_timeline import record_event_sync

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    f.append(f.message('old', 'Old source text.'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    for index in range(5):
        record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                          data={'message_refs': [NativeMessageRef(kind, f'never-{index}', native_turn)._asdict()]})
    monkeypatch.setattr(runtime, 'BATCH_SIZE', 2)
    prepared = []
    original = runtime._prepare_referenced_sources
    monkeypatch.setattr(runtime, '_prepare_referenced_sources',
                        lambda session_id, groups, *args: prepared.append(len(groups)) or original(session_id, groups, *args))
    _recover_in_new_process(monkeypatch)
    assert prepared == [5]


def test_a_reference_no_turn_names_is_searched_only_around_the_turn_that_noted_it(live_session, monkeypatch):
    """A day-old turn's missing reference reads that turn's lines (with a margin), not the whole session."""
    from datetime import timedelta

    from django.utils import timezone

    from twicc import timeline_decision_task as runtime
    from twicc.core.content_storage import readers
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    old = timezone.now() - timedelta(days=1)
    turn = '00000000-0000-4000-8000-0000000000aa'

    def at(record, moment):
        record['timestamp'] = moment.isoformat()
        return record

    f.append(*(at(f.message(f'before-{n}', f'Before {n}.'), old - timedelta(hours=2)) for n in range(3)),
             at(f.message('during', 'During the turn.'), old), capture=False)
    f.append(*(at(f.message(f'after-{n}', f'After {n}.'), old + timedelta(hours=3)) for n in range(3)), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    record_event_sync('turn.started', session_id=f.session.id, actor='agent', occurred_at=old - timedelta(minutes=1),
                      dedupe_key=f'turn:{turn}:turn.started', data={'message_refs': []})
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', occurred_at=old + timedelta(minutes=1),
                      dedupe_key=f'turn:{turn}:turn.ended',
                      data={'message_refs': [NativeMessageRef(kind, 'never', native_turn)._asdict()]})
    during = f.session.items.get(line_num=4).current_content_id
    decoded = []
    original_decode = readers.decode_content

    def decode(content):
        decoded.append(content.pk)
        return original_decode(content)

    monkeypatch.setattr(readers, 'decode_content', decode)

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
            assert f.session.id in worker.pending_sources
        finally:
            await worker.stop()

    asyncio.run(scenario())
    assert decoded == [during]  # Not the lines two hours before nor three hours after the turn.


def test_a_miss_is_persisted_even_when_the_found_references_must_wait(live_session, monkeypatch):
    """A failed publication of the found references does not lose the absence proof of the others."""
    from twicc import timeline_decision_task as runtime
    from twicc.core.models import TimelineSourceMiss
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer

    f = live_session
    _live_agents(monkeypatch, f.session.id)
    f.append(f.message('answer', 'An indexed answer.'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = None if f.provider == 'claude_code' else 'native-turn'
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': [
        NativeMessageRef(kind, 'answer', native_turn)._asdict(), NativeMessageRef(kind, 'never', native_turn)._asdict()]})
    monkeypatch.setattr(runtime, '_apply_referenced_sources', lambda *args, **kwargs: False)

    async def scenario():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        worker = runtime.DecisionRuntime()
        try:
            await worker.recover_sources()
        finally:
            await worker.stop()

    asyncio.run(scenario())
    assert list(TimelineSourceMiss.objects.values_list('ref', flat=True)) == [
        runtime._ref_key(NativeMessageRef(kind, 'never', native_turn))]
