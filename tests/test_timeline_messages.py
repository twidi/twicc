"""Live message snapshots preserve source text and exact native identities."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import orjson
import pytest
from django.utils import timezone

from tests.timeline_decision_helpers import accept_legacy_message_decisions
from tests import content_storage_helpers
from tests.row_snapshots import built_once
from twicc.agent.completion_types import NativeMessageRef, VerifiedMessageRef
from twicc.core.models import AsyncQuestionState, LogicalTurn, Project, Session, TimelineEvent
from twicc.providers.live_sync import LiveSyncLimits

# Export imported fixtures for pytest discovery.
__all__ = ['accept_legacy_message_decisions']


content_row_factory = content_storage_helpers.content_row_factory

pytestmark = pytest.mark.django_db


def _field_values(row):
    return tuple(getattr(row, field.attname) for field in row._meta.concrete_fields)


def _loaded(model, values):
    """A model instance of saved field values, as a query gives it; the mutable values are the instance's own."""
    return model.from_db('default', [field.attname for field in model._meta.concrete_fields], deepcopy(values))


def snapshot_session(provider):
    """The project and the session of ``live_session``, saved.

    Every test starts from the same two rows: they are built for the first test and written back for the next
    ones (see ``tests/row_snapshots.py``). Each test gets its own instances.
    """
    def build():
        project = Project.objects.create(id='snapshot-project')
        session = Session.objects.create(id='snapshot-session', project=project, provider=provider,
                                         file_path='snapshot.jsonl')
        return _field_values(project), _field_values(session)

    project, session = built_once(f'timeline_messages.snapshot_session.{provider}', build)
    session = _loaded(Session, session)
    session.project = _loaded(Project, project)
    return session


@pytest.fixture(params=['claude_code', 'codex'])
def live_session(request, tmp_path):
    provider = request.param
    session = snapshot_session(provider)
    path = tmp_path / 'snapshot.jsonl'
    path.touch()
    if provider == 'claude_code':
        from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
        compute = ClaudeCodeSessionCompute()
    else:
        from twicc.providers.codex.compute import CodexSessionCompute
        compute = CodexSessionCompute()
    boundary = timezone.now() - timedelta(seconds=1)
    timestamp = timezone.now().isoformat()

    def message(identity, text, *, user=False, final=True, message_id=None, **extra):
        if provider == 'claude_code':
            result = {'type': 'user' if user else 'assistant', 'uuid': identity, 'timestamp': timestamp,
                      'message': {'id': message_id or identity, 'role': 'user' if user else 'assistant',
                                  'content': [{'type': 'text', 'text': text}],
                                  'stop_reason': None if final is None else ('end_turn' if final else 'tool_use')}}
            result.update(extra)
            return result
        return {'type': 'event_msg', 'timestamp': timestamp, 'payload': {
            'type': 'item_completed', 'thread_id': session.id, 'turn_id': 'native-turn',
            'item': {'id': identity, 'type': 'UserMessage' if user else 'AgentMessage',
                     'content': [{'type': 'text' if user else 'Text', 'text': text}],
                     'phase': None if final is None else ('final_answer' if final else 'commentary'), **extra}}}

    def append(*records, capture=True, limit=500, since=None, verified_final_refs=None, get_input_origins=None):
        with path.open('ab') as stream:
            for record in records:
                stream.write(orjson.dumps(record) + b'\n')
        while True:
            kwargs = {'timeline_since': boundary if since is None else since} if capture else {}
            result = compute.sync_session_slice(session.id, path, limits=LiveSyncLimits(limit),
                verified_final_refs=verified_final_refs, get_input_origins=get_input_origins, **kwargs)
            if not result.has_more:
                break

    def events():
        return list(TimelineEvent.objects.filter(session_id=session.id, kind__in=[
            'user_message.sent', 'assistant_message.sent']).order_by('id'))

    return SimpleNamespace(session=session, path=path, compute=compute, provider=provider, boundary=boundary,
                           message=message, append=append, events=events,
                           texts=lambda: [event.data['text'] for event in events()])


def verified(fixture, *refs):
    session = fixture.session
    return [VerifiedMessageRef(ref, session.provider, 0, session.storage_incarnation, session.history_epoch)
            for ref in refs]


def test_records_all_users_and_finals_in_source_order(live_session):
    f = live_session
    f.append(f.message('u1', 'A', user=True), f.message('u2', 'B', user=True),
             f.message('a1', 'reply B'), f.message('a2', 'reply A'))
    assert f.texts() == ['A', 'B', 'reply B', 'reply A']
    assert [event.kind for event in f.events()] == [
        'user_message.sent', 'user_message.sent', 'assistant_message.sent', 'assistant_message.sent']
    assert all('role' not in event.data for event in f.events())
    assert [event.data['source_line'] for event in f.events()] == [1, 2, 3, 4]
    assert all(event.actor == 'agent' for event in f.events()[2:])
    assert all(event.via is None for event in f.events()[:2])


def test_replay_and_old_first_discovery_do_not_capture(live_session):
    f = live_session
    f.append(f.message('import', 'imported'), capture=False)
    old = f.message('old', 'historical')
    old['timestamp'] = (f.boundary - timedelta(days=1)).isoformat()
    f.append(old, f.message('new', 'new'))
    f.append(f.message('new', 'new'), f.message('other', 'new'))
    assert f.texts() == ['new', 'new']
    assert all(len(event.dedupe_key) < 100 for event in f.events())


def test_markdown_is_verbatim_and_empty_content_is_absent(live_session):
    f = live_session
    text = '    indented code\ntrailing spaces  \n**Markdown**'
    f.append(f.message('u', text, user=True), f.message('a', text), f.message('blank', '  '))
    assert f.texts() == [text, text]


def test_new_snapshots_preserve_source_incarnation(live_session):
    f = live_session
    f.append(f.message('answer', 'answer'))
    f.session.refresh_from_db()
    assert f.events()[0].data['storage_incarnation'] == f.session.storage_incarnation
    assert f.events()[0].data['history_epoch'] == f.session.history_epoch


def test_nonfinal_and_unknown_assistants_are_not_selected(live_session):
    f = live_session
    f.append(f.message('commentary', 'working', final=False), f.message('unknown', 'unknown', final=None))
    assert f.texts() == []


def test_claude_group_waits_for_terminal_block_and_joins_verbatim(live_session):
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude group protocol')
    f.append(f.message('block-1', '**First**  ', message_id='api-message', final=None))
    assert f.texts() == []
    f.append(f.message('block-2', '    Second', message_id='api-message'))
    assert f.texts() == ['**First**  \n    Second']
    refs = f.events()[0].data['source_refs']
    assert {ref['native_id'] for ref in refs} == {'api-message', 'block-1', 'block-2'}


def test_claude_closing_nontext_block_completes_text(live_session):
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude group protocol')
    first = f.message('text', 'answer', message_id='api-message', final=None)
    last = f.message('closing', '', message_id='api-message')
    last['message']['content'] = [{'type': 'thinking', 'thinking': 'private'}]
    f.append(first, last, limit=1)
    assert f.texts() == ['answer']


def test_verified_uuid_waits_until_exact_terminal_is_indexed(live_session):
    from twicc.core.services.timeline_messages import record_verified_messages
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude group protocol')
    f.append(f.message('prefix', 'first', message_id='api-message', final=None))
    record_verified_messages(f.session.id, refs=verified(f, NativeMessageRef('claude_message', 'api-message')),
                             timeline_since=f.boundary)
    record_verified_messages(f.session.id, refs=verified(f, NativeMessageRef('claude_uuid', 'terminal')),
                             timeline_since=f.boundary)
    assert f.texts() == []
    f.append(f.message('terminal', 'last', message_id='api-message', final=None))
    record_verified_messages(f.session.id, refs=verified(f, NativeMessageRef('claude_uuid', 'terminal')),
                             timeline_since=f.boundary)
    assert f.texts() == ['first\nlast']


def test_codex_async_question_and_client_alias(live_session):
    f = live_session
    if f.provider != 'codex':
        pytest.skip('Codex protocol')
    f.append(f.message('question', 'question?', delivery='async'), f.message('u', 'input', user=True, clientId='client'))
    assert f.texts() == ['input']
    assert {'kind': 'codex_client', 'native_id': 'client', 'turn_id': None} in f.events()[0].data['source_refs']


RECORD = {'request_id': 'batch-1', 'tool_name': 'request_user_input_async', 'outcome': 'answered',
          'answered_at': '2026-11-18T12:00:00Z', 'answerer': {'source': 'widget', 'session_id': None},
          'message': None, 'questions': [{'id': '1', 'header': '', 'question': 'Which one?', 'description': None,
                                          'status': 'answered', 'options': ['A'], 'text': None, 'value': None}]}


def _send_state(session, *, records):
    """A stored structured send with the client id ``client``; without records it is published at once."""
    from tests.async_question_helpers import put_state, send, state_with
    entry = send('client', status='accepted', client_message_id='client', published=records is None)
    if records is not None:
        entry.update(answer_records=records, typed_text='and also this')
    state = state_with(entry)
    AsyncQuestionState.objects.create(session=session, state=state)
    put_state(session.id, state)


def test_codex_async_answers_attach_to_their_message(live_session):
    f = live_session
    if f.provider != 'codex':
        pytest.skip('Codex protocol')
    _send_state(f.session, records=[RECORD])
    f.append(f.message('u', 'formatted answers\n\nand also this', user=True, clientId='client'))
    data = f.events()[0].data
    assert data['answers'] == [RECORD] and data['answers_typed_text'] == 'and also this'
    assert data['text'] == 'formatted answers\n\nand also this'
    # Its publication was its last fact: the same write removed it (design §5.9).
    assert 'client' not in AsyncQuestionState.objects.get(session_id=f.session.id).state['sends']


def test_a_prepared_structured_send_attaches_its_answers(live_session):
    f = live_session
    if f.provider != 'codex':
        pytest.skip('Codex protocol')
    from tests.async_question_helpers import answer, cid, open_question, prepare_structured
    from twicc.core.models import AsyncQuestionState
    open_question(f.session.id, 'q1', line=1)
    prepared = prepare_structured(f.session.id, 'client', batch_ids=['q1'], answers=[answer('q1', 'No')])
    f.append(f.message('u', prepared.text, user=True, clientId=cid('client')))
    data = f.events()[0].data
    entry = data['answers'][0]['questions'][0]
    assert (entry['question'], entry['status'], entry['options']) == ('Keep the menu?', 'answered', ['No'])
    assert data['answers_typed_text'] == 'Hello'
    assert data['text'] == prepared.text
    # The line linked the send (q1 resolved by it) and its publication consumed it: the slice's one write
    # removed it (design §5.9).
    state = AsyncQuestionState.objects.get(session_id=f.session.id).state
    assert state['batches']['q1']['request_id'] == 'client' and 'client' not in state['sends']


def test_a_message_without_an_exact_send_has_no_answers(live_session):
    f = live_session
    if f.provider != 'codex':
        pytest.skip('Codex protocol')
    _send_state(f.session, records=[RECORD])
    f.append(f.message('u', 'formatted answers', user=True, clientId='someone-else'))
    data = f.events()[0].data
    assert 'answers' not in data and 'answers_typed_text' not in data


def test_a_plain_send_has_no_answers(live_session):
    f = live_session
    if f.provider != 'codex':
        pytest.skip('Codex protocol')
    _send_state(f.session, records=None)
    f.append(f.message('u', 'plain text', user=True, clientId='client'))
    data = f.events()[0].data
    assert 'answers' not in data and 'answers_typed_text' not in data


def test_recovery_reads_only_saved_live_references(live_session):
    from twicc.core.services.timeline_messages import recover_referenced_messages
    f = live_session
    f.append(f.message('old', 'unreferenced'), f.message('saved', 'retained'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider, run_id=uuid4(),
        ordinal=1, position=1, source_floor=1, first_ref=None,
        final_refs=[NativeMessageRef(kind, 'saved', 'native-turn' if f.provider == 'codex' else None)._asdict()],
        opened_at=f.boundary)
    from twicc.core.services.session_timeline import record_event_sync
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={
        'message_refs': [NativeMessageRef(kind, 'saved', 'native-turn' if f.provider == 'codex' else None)._asdict()]})
    recover_referenced_messages(f.session.id)
    recover_referenced_messages(f.session.id)
    assert f.texts() == ['retained']


def test_claude_no_usage_prefix_does_not_suppress_later_cost(live_session):
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude billing groups')
    prefix = f.message('prefix', 'first', message_id='api-message', final=None)
    terminal = f.message('terminal', 'last', message_id='api-message')
    terminal['message'].update(model='claude-sonnet-4-5-20250929', usage={'input_tokens': 100, 'output_tokens': 100})
    f.append(prefix)
    f.append(terminal)
    costs = list(f.session.items.order_by('line_num').values_list('cost', flat=True))
    assert costs[0] is None
    assert costs[1] is not None and costs[1] > 0
    duplicate = f.message('duplicate', 'last', message_id='api-message')
    duplicate['message'].update(terminal['message'])
    f.append(duplicate)
    assert f.session.items.get(line_num=3).cost is None
    from queue import Queue
    queue = Queue()
    f.compute.compute_session_metadata(f.session.id, queue, 1)
    messages = [orjson.loads(queue.get()) for _ in range(queue.qsize())]
    complete = next(message for message in messages if message['type'] == 'session_complete')
    assert f.compute.apply_session_complete(complete).outcome == 'applied'
    assert list(f.session.items.order_by('line_num').values_list('cost', flat=True)) == [*costs, None]
    assert f.texts() == ['first\nlast']


def test_malformed_source_does_not_hide_following_message(live_session):
    f = live_session
    malformed = {'type': 'assistant', 'uuid': 'broken', 'message': ['invalid']} if f.provider == 'claude_code' else {
        'type': 'event_msg', 'payload': ['invalid']}
    f.append(malformed, f.message('good', 'retained'))
    assert f.texts() == ['retained']


def test_old_logical_turn_without_timeline_refs_never_backfills(live_session):
    from twicc.core.services.timeline_messages import recover_referenced_messages
    f = live_session
    f.append(f.message('first', 'old final'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider, run_id=uuid4(),
        ordinal=1, position=1, source_floor=0,
        first_ref=NativeMessageRef(kind, 'first', 'native-turn' if f.provider == 'codex' else None)._asdict(),
        final_refs=[], opened_at=f.boundary)
    recover_referenced_messages(f.session.id)
    assert f.texts() == []


def test_current_compressed_content_is_used(live_session, content_row_factory):
    from twicc.core.services.timeline_messages import record_indexed_messages
    from twicc.core.enums import ItemKind
    from twicc.core.models import SessionItem
    f = live_session
    record = f.message('compressed', '    code  ')
    content = content_row_factory(orjson.dumps(record).decode(), True, f.provider)
    SessionItem.objects.create(session=f.session, line_num=1, kind=ItemKind.ASSISTANT_MESSAGE,
        timestamp=timezone.now(), message_id='compressed' if f.provider == 'claude_code' else None,
        content='stale', current_content=content)
    record_indexed_messages(f.session.id, new_line_nums=[1], timeline_since=f.boundary)
    assert f.texts() == ['    code  ']


def test_claude_excluded_material_and_slash_arguments(live_session):
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude source shapes')
    command = '<command-name>/custom</command-name>\n<command-args>  **bold**  </command-args>'
    compaction = f.message('compact', 'summary', user=True, isCompactSummary=True)
    tool = f.message('tool', '', final=False)
    tool['message']['content'] = [{'type': 'tool_use', 'id': 'call', 'name': 'Read', 'input': {}}]
    thinking = f.message('thinking', '', final=None)
    thinking['message']['content'] = [{'type': 'thinking', 'thinking': 'private'}]
    pause = f.message('pause', 'pause')
    pause['message']['stop_reason'] = 'pause_turn'
    result = f.message('result', '', user=True)
    result['message']['content'] = [{'type': 'tool_result', 'tool_use_id': 'call', 'content': 'private'}]
    local = {'type': 'system', 'subtype': 'local_command', 'timestamp': timezone.now().isoformat(),
             'content': '<local-command-stdout>local output</local-command-stdout>'}
    f.append(compaction, tool, thinking, pause, result, local, f.message('command', command, user=True))
    # The command is written as the user typed it: its XML is unwrapped, the Markdown of its arguments stays.
    assert f.texts() == ['/custom **bold**']


def test_multiple_text_blocks_preserve_spaces(live_session):
    f = live_session
    record = f.message('blocks', 'first  ')
    if f.provider == 'claude_code':
        record['message']['content'].append({'type': 'text', 'text': '    second'})
        expected = 'first  \n    second'
    else:
        record['payload']['item']['content'].append({'type': 'Text', 'text': '    second'})
        expected = 'first      second'
    f.append(record)
    assert f.texts() == [expected]


def test_durable_turn_refs_recover_after_journal_expires(live_session):
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.core.services.timeline_messages import recover_referenced_messages
    f = live_session
    f.append(f.message('durable', 'late text'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    ref = NativeMessageRef(kind, 'durable', 'native-turn' if f.provider == 'codex' else None)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': [ref._asdict()]})
    recover_referenced_messages(f.session.id)
    assert f.texts() == ['late text']


def test_verified_nonfinal_verdict_always_wins(live_session):
    from twicc.core.services.timeline_messages import record_verified_messages
    f = live_session
    f.append(f.message('nonfinal', 'working', final=False))
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    record_verified_messages(f.session.id,
        refs=verified(f, NativeMessageRef(kind, 'nonfinal', 'native-turn' if f.provider == 'codex' else None)),
        timeline_since=f.boundary)
    assert f.texts() == []


def test_saved_reference_keeps_verified_capture_eligible_after_restart(live_session, content_row_factory):
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.core.services.timeline_messages import record_verified_messages
    f = live_session
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    ref = NativeMessageRef(kind, 'late', 'native-turn' if f.provider == 'codex' else None)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': [ref._asdict()]})
    # Index directly, without the publication recovery hook, to test the admitted
    # proof writer when the source predates its new watcher's capture boundary.
    from twicc.core.enums import ItemKind
    from twicc.core.models import SessionItem
    content = content_row_factory(orjson.dumps(f.message('late', 'delayed')).decode(), True, f.provider)
    SessionItem.objects.create(session=f.session, line_num=1, kind=ItemKind.ASSISTANT_MESSAGE,
        timestamp=timezone.now(), message_id='late' if f.provider == 'claude_code' else None,
        content='', current_content=content)
    record_verified_messages(f.session.id, refs=verified(f, ref), timeline_since=timezone.now() + timedelta(days=1))
    assert f.texts() == ['delayed']


def test_claude_image_blocks_do_not_add_blank_text(live_session):
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude split image block')
    text = f.message('text', 'answer', message_id='api', final=None)
    image = f.message('image', '', message_id='api')
    image['message']['content'] = [{'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': 'AA=='}}]
    f.append(text, image)
    assert f.texts() == ['answer']


def test_recovery_does_not_read_source_without_pending_timeline_refs(live_session):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from twicc.core.services.timeline_messages import recover_referenced_messages
    from twicc.core.services.session_timeline import record_event_sync
    f = live_session
    with CaptureQueriesContext(connection) as queries:
        recover_referenced_messages(f.session.id)
    assert not any('core_sessionitem' in query['sql'].lower() for query in queries)
    f.append(f.message('saved', 'complete'))
    refs = f.events()[0].data['source_refs']
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': refs})
    with CaptureQueriesContext(connection) as queries:
        recover_referenced_messages(f.session.id)
    assert not any('core_sessionitem' in query['sql'].lower() for query in queries)


def test_recovery_rejects_replaced_logical_turn_scope(live_session):
    from twicc.core.services.timeline_messages import recover_referenced_messages
    from twicc.core.services.session_timeline import record_event_sync
    f = live_session
    f.append(f.message('saved', 'old source'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    ref = NativeMessageRef(kind, 'saved', 'native-turn' if f.provider == 'codex' else None)._asdict()
    LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider, run_id=uuid4(),
        ordinal=1, position=1, source_floor=0, first_ref=None, final_refs=[ref],
        storage_incarnation='old-incarnation', opened_at=f.boundary)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': [ref]})
    recover_referenced_messages(f.session.id)
    assert f.texts() == []


def test_duplicate_native_records_in_one_slice_do_not_repeat_text(live_session):
    f = live_session
    user = f.message('u', 'input', user=True)
    assistant = f.message('a', 'answer')
    f.append(user, user, assistant, assistant)
    assert f.texts() == ['input', 'answer']


def test_live_slice_does_not_scan_history_for_a_missing_durable_reference(live_session):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from twicc.core.services.session_timeline import record_event_sync
    f = live_session
    f.append(f.message('history', 'old content'), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    ref = NativeMessageRef(kind, 'missing', 'native-turn' if f.provider == 'codex' else None)._asdict()
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': [ref]})
    with CaptureQueriesContext(connection) as queries:
        f.append(f.message('new', 'new content'))
    assert f.texts() == ['new content']
    assert not any('"core_sessionitem"."line_num" > 0' in query['sql'] for query in queries)


def test_native_subagent_transcripts_do_not_create_timeline_messages(live_session):
    f = live_session
    Session.objects.filter(pk=f.session.id).update(type='subagent')
    f.append(f.message('user', 'agent prompt', user=True), f.message('assistant', 'agent reply'))
    assert f.texts() == []


def test_saved_uuid_recovers_a_new_live_group_after_restart(live_session):
    from twicc.core.services.session_timeline import record_event_sync
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude split completion proof')
    refs = [NativeMessageRef('claude_message', 'api')._asdict(), NativeMessageRef('claude_uuid', 'terminal')._asdict()]
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': refs})
    restarted_boundary = timezone.now() + timedelta(days=1)
    f.append(f.message('prefix', 'first', message_id='api', final=None), since=restarted_boundary)
    assert f.texts() == []
    f.append(f.message('terminal', 'last', message_id='api', final=None), since=restarted_boundary)
    assert f.texts() == ['first\nlast']


def test_saved_refs_cannot_admit_live_text_from_a_replaced_source(live_session):
    from twicc.core.services.session_timeline import record_event_sync
    f = live_session
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    ref = NativeMessageRef(kind, 'old', 'native-turn' if f.provider == 'codex' else None)._asdict()
    LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider, run_id=uuid4(),
        ordinal=1, position=1, source_floor=0, first_ref=None, final_refs=[ref],
        storage_incarnation='replaced', opened_at=f.boundary)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': [ref]})
    f.append(f.message('old', 'replaced text'), since=timezone.now() + timedelta(days=1))
    assert f.texts() == []


def test_user_origin_requires_explicit_source_evidence(live_session):
    f = live_session
    record = f.message('agent-input', 'submitted by agent', user=True)
    record['_origin'] = {'actor': 'agent', 'via': 'cli', 'actor_ref': 'sender', 'actor_name': None}
    f.append(record, f.message('unknown-input', 'unknown sender', user=True))
    explicit, unknown = f.events()
    assert (explicit.actor, explicit.via, explicit.actor_ref) == ('agent', 'cli', 'sender')
    assert (unknown.actor, unknown.via) == ('external', None)


def test_live_input_origins_are_read_after_source_indexing(live_session):
    from twicc.core.models import SessionItem
    from twicc.request_origin import UI_ORIGIN

    f = live_session
    ref = NativeMessageRef('claude_uuid' if f.provider == 'claude_code' else 'codex_client', 'live-request')
    observed = []

    def get_input_origins():
        # A request can arrive after the watcher schedules its worker. Read its
        # origin only after the worker reads and indexes the native message.
        observed.append(SessionItem.objects.filter(session_id=f.session.id, kind='user_message').exists())
        return [{'ref': ref._asdict(), 'origin': UI_ORIGIN._asdict(), 'source_floor': 0,
                 'storage_incarnation': None, 'history_epoch': None}]

    f.append(f.message('live-request', 'From the UI', user=True, clientId='live-request'),
             get_input_origins=get_input_origins)
    assert observed == [True]
    event, = f.events()
    assert (event.actor, event.via) == ('user', 'ui')


def test_attachment_images_do_not_enter_saved_text(live_session):
    f = live_session
    record = f.message('with-image', 'caption', user=True)
    if f.provider == 'claude_code':
        record['message']['content'].append({'type': 'image', 'source': {
            'type': 'base64', 'media_type': 'image/png', 'data': 'AA=='}})
    else:
        record['payload']['item']['content'].append({'type': 'image', 'url': 'data:image/png;base64,AA=='})
    f.append(record)
    assert f.texts() == ['caption']


@pytest.mark.parametrize('publication', ['live', 'recovery'])
def test_additional_user_ref_rejects_the_full_invalid_source_group(live_session, publication):
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.core.services.timeline_messages import recover_referenced_messages
    f = live_session
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    native_turn = 'native-turn' if f.provider == 'codex' else None
    first = NativeMessageRef(kind, 'first-user', native_turn)._asdict()
    extra = NativeMessageRef(kind, 'extra-user', native_turn)._asdict()
    expired = NativeMessageRef(kind, 'expired-user', native_turn)._asdict()
    LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider, run_id=uuid4(),
        ordinal=1, position=1, source_floor=0, first_ref=first, final_refs=[],
        storage_incarnation='replaced', opened_at=f.boundary)
    records = [f.message('extra-user', 'replaced text', user=True),
               f.message('expired-user', 'expired journal text', user=True)]
    if publication == 'recovery':
        f.append(*records, capture=False)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': [first, extra]})
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': [expired]})
    if publication == 'live':
        f.append(*records, since=timezone.now() + timedelta(days=1))
    else:
        recover_referenced_messages(f.session.id)
    assert f.texts() == ['expired journal text']


def test_delayed_claude_groups_keep_first_source_order(live_session):
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude split groups')
    f.append(f.message('a-prefix', 'A1', message_id='a', final=None),
             f.message('b-prefix', 'B1', message_id='b', final=None))
    assert f.texts() == []
    f.append(f.message('b-final', 'B2', message_id='b'),
             f.message('a-final', 'A2', message_id='a'))
    events = f.events()
    assert len({event.occurred_at for event in events}) == 1
    assert [event.data['source_line'] for event in events] == [1, 2]
    assert f.texts() == ['A1\nA2', 'B1\nB2']


def test_markerless_live_group_uses_open_journal_final_proof(live_session):
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude terminal UUID proof')
    ref = NativeMessageRef('claude_uuid', 'terminal')
    LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider,
        run_id=uuid4(), ordinal=1, position=1, source_floor=0, opened_at=f.boundary,
        final_refs=[ref._asdict()])
    f.append(f.message('first', 'first', message_id='api', final=None))
    assert f.texts() == []
    f.append(f.message('terminal', 'last', message_id='api', final=None))
    assert f.texts() == ['first\nlast']
    assert not TimelineEvent.objects.filter(kind='turn.ended').exists()


@pytest.mark.django_db(transaction=True)
def test_startup_metadata_publication_recovers_only_saved_refs(live_session, monkeypatch):
    import asyncio
    from queue import Queue
    from twicc import timeline_decision_task
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer
    f = live_session
    f.append(f.message('history', 'unreferenced'), f.message('late', 'delayed', final=None), capture=False)
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    ref = NativeMessageRef(kind, 'late', 'native-turn' if f.provider == 'codex' else None)
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent', data={'message_refs': [ref._asdict()]})
    # Startup has no live agent or retained journal. Metadata publication makes
    # the existing exact sources readable and resolves only durable references.
    queue = Queue()
    f.compute.compute_session_metadata(f.session.id, queue, 1)
    messages = [orjson.loads(queue.get()) for _ in range(queue.qsize())]
    complete = next(message for message in messages if message['type'] == 'session_complete')
    assert f.compute.apply_session_complete(complete).outcome == 'applied'
    assert f.texts() == []  # Compute writes do not search source history.

    async def recover():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        runtime = timeline_decision_task.DecisionRuntime()
        try:
            await runtime.recover_sources()
            assert runtime.pending_sources == {}
        finally:
            await runtime.stop()

    asyncio.run(recover())
    assert f.texts() == ['delayed']
    f.compute.compute_session_metadata(f.session.id, queue, 2)
    messages = [orjson.loads(queue.get()) for _ in range(queue.qsize())]
    complete = next(message for message in messages if message['type'] == 'session_complete')
    assert f.compute.apply_session_complete(complete).outcome == 'applied'
    assert f.texts() == ['delayed']


def test_persisted_shell_notice_does_not_create_user_snapshot(live_session):
    from twicc.cli._drop_request.sender_header import SHELL_NOTICE_HEADER
    f = live_session
    f.append(f.message('shell-notice', SHELL_NOTICE_HEADER + ': background shell(s) still running', user=True))
    assert f.texts() == []


def test_separate_slice_equal_timestamps_keep_immediate_capture_arrival_order(live_session):
    from twicc.core.services.timeline_feed import fetch_feed, parse_request
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude split groups')
    f.append(f.message('a-prefix', 'A1', message_id='a', final=None),
             f.message('b-prefix', 'B1', message_id='b', final=None))
    f.append(f.message('b-final', 'B2', message_id='b'))
    assert f.texts() == ['B1\nB2']
    immediate = fetch_feed(parse_request({'session': f.session.id}))
    assert [event['data']['text'] for event in immediate['events']] == ['B1\nB2']
    f.append(f.message('a-final', 'A2', message_id='a'))
    # Separate batches preserve the existing native-time/event-ID feed key.
    events = list(TimelineEvent.objects.filter(session_id=f.session.id).order_by('occurred_at', 'id'))
    assert [event.data['text'] for event in events] == ['B1\nB2', 'A1\nA2']
    assert [event.data['source_line'] for event in events] == [2, 1]
    assert events[0].occurred_at == events[1].occurred_at
    from django.utils.dateparse import parse_datetime
    assert events[0].occurred_at == parse_datetime(f.message('unused', '')['timestamp'])
    newest = fetch_feed(parse_request({'session': f.session.id, 'limit': '1'}))
    assert newest['has_more']
    last = newest['events'][-1]
    older = fetch_feed(parse_request({'session': f.session.id, 'limit': '1',
                                     'before': f"{last['occurred_at']},{last['id']}"}))
    assert [event['data']['text'] for event in newest['events']] == ['A1\nA2']
    assert [event['data']['text'] for event in older['events']] == ['B1\nB2']
    assert not older['has_more']


def test_live_slice_uses_scoped_runtime_proof_without_journal(live_session):
    f = live_session
    f.append(f.message('unrelated', 'working', final=None))
    f.session.refresh_from_db()
    ref = NativeMessageRef('claude_uuid' if f.provider == 'claude_code' else 'codex_item',
                           'runtime-terminal', 'native-turn' if f.provider == 'codex' else None)
    proof = VerifiedMessageRef(ref, f.provider, 1, f.session.storage_incarnation, f.session.history_epoch)
    f.append(f.message('runtime-terminal', 'complete runtime final', final=None), verified_final_refs=(proof,))
    assert f.texts() == ['complete runtime final']
    assert not LogicalTurn.objects.filter(session_id=f.session.id).exists()


def test_verified_publication_batch_keeps_first_source_order(live_session):
    from twicc.core.services.timeline_messages import record_verified_messages
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude split groups')
    f.append(f.message('a-prefix', 'A1', message_id='a', final=None),
             f.message('b-prefix', 'B1', message_id='b', final=None),
             f.message('b-final', 'B2', message_id='b', final=None),
             f.message('a-final', 'A2', message_id='a', final=None))
    record_verified_messages(f.session.id,
        refs=verified(f, NativeMessageRef('claude_uuid', 'b-final'), NativeMessageRef('claude_uuid', 'a-final')),
        timeline_since=f.boundary)
    assert f.texts() == ['A1\nA2', 'B1\nB2']


@pytest.fixture(autouse=True)
def legacy_semantic_acceptance(accept_legacy_message_decisions):
    """Source regressions explicitly approve every eligible Claude candidate."""


def _turn_boundary(f, kind, refs=(), *, origins=None):
    from twicc.core.services.session_timeline import record_event_sync
    data = {'message_refs': [ref._asdict() for ref in refs]}
    if origins is not None:
        data['input_origins'] = origins
    record_event_sync(kind, session_id=f.session.id, actor='agent', data=data)


def _late_ref(f):
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    return NativeMessageRef(kind, 'late', 'native-turn' if f.provider == 'codex' else None)


def test_a_live_slice_finds_saved_refs_one_turn_back(live_session):
    # The watcher lags: a new turn started before the previous final message was indexed.
    f = live_session
    _turn_boundary(f, 'turn.started')
    _turn_boundary(f, 'turn.ended', [_late_ref(f)])
    _turn_boundary(f, 'turn.started')
    f.append(f.message('late', 'delayed'), since=timezone.now() + timedelta(days=1))
    assert f.texts() == ['delayed']


def test_a_live_slice_leaves_older_saved_refs_to_the_startup_recovery(live_session):
    f = live_session
    _turn_boundary(f, 'turn.started')
    _turn_boundary(f, 'turn.ended', [_late_ref(f)])
    _turn_boundary(f, 'turn.started')
    _turn_boundary(f, 'turn.started')
    f.append(f.message('late', 'delayed'), since=timezone.now() + timedelta(days=1))
    assert f.texts() == []


def test_the_live_read_of_turn_boundaries_does_not_grow_with_the_history(live_session):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from twicc.core.services.timeline_messages import RECENT_TURNS, _recent_turn_sources

    f = live_session
    kind = _late_ref(f).kind
    for number in range(30):
        ref = NativeMessageRef(kind, f'old-{number}', 'native-turn' if f.provider == 'codex' else None)
        _turn_boundary(f, 'turn.started', [ref], origins=[{'ref': ref._asdict(), 'old': number}])
        _turn_boundary(f, 'turn.ended', [ref])
        LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider, run_id=uuid4(),
            ordinal=number + 1, position=number + 1, source_floor=0, opened_at=f.boundary)
    groups, origins, ceiling = _recent_turn_sources(f.session.id)
    assert ceiling == TimelineEvent.objects.filter(kind='turn.ended').latest('id').id
    # Each turn has a start and an end citing its message; only the last two turns are read.
    assert sorted(ref.native_id for group in groups for ref in group) == ['old-28', 'old-28', 'old-29', 'old-29']
    assert sorted((provider, entry['old']) for provider, entry in origins) == [(f.provider, 28), (f.provider, 29)]
    assert RECENT_TURNS == 2

    with CaptureQueriesContext(connection) as queries:
        f.append(f.message('late', 'delayed'), since=timezone.now() + timedelta(days=1))
    turn_sql = [query['sql'] for query in queries if query['sql'].startswith('SELECT') and 'FROM "core_logicalturn"' in query['sql']]
    # The recent window, never the whole journal (the unbound-turn binding reads only unbound rows).
    assert any(sql.endswith('LIMIT 2') for sql in turn_sql), turn_sql
    assert not [sql for sql in turn_sql if 'LIMIT' not in sql and 'IS NULL' not in sql], turn_sql


def test_a_journal_proof_older_than_the_recent_turns_is_not_read_live(live_session):
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude terminal UUID proof')
    ref = NativeMessageRef('claude_uuid', 'terminal')
    LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider,
        run_id=uuid4(), ordinal=1, position=1, source_floor=0, opened_at=f.boundary,
        final_refs=[ref._asdict()])
    for position in (2, 3):
        LogicalTurn.objects.create(id=uuid4(), session_id=f.session.id, provider=f.provider,
            run_id=uuid4(), ordinal=position, position=position, source_floor=0, opened_at=f.boundary)
    f.append(f.message('first', 'first', message_id='api', final=None))
    f.append(f.message('terminal', 'last', message_id='api', final=None))
    assert f.texts() == []


@pytest.mark.parametrize('same_provider', [True, False])
def test_saved_input_origins_only_count_for_the_session_provider(live_session, same_provider):
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.request_origin import UI_ORIGIN

    f = live_session
    ref = NativeMessageRef('claude_uuid' if f.provider == 'claude_code' else 'codex_client', 'saved-request')
    provider = f.provider if same_provider else ('codex' if f.provider == 'claude_code' else 'claude_code')
    record_event_sync('turn.started', session_id=f.session.id, actor='agent', provider=provider, data={
        'message_refs': [ref._asdict()], 'input_origins': [{'ref': ref._asdict(), 'origin': UI_ORIGIN._asdict(),
            'source_floor': 0, 'storage_incarnation': None, 'history_epoch': None}]})
    assert TimelineEvent.objects.get(kind='turn.started').provider == provider
    f.append(f.message('saved-request', 'From the UI', user=True, clientId='saved-request'))
    event, = f.events()
    assert (event.actor, event.via) == (('user', 'ui') if same_provider else ('external', None))



_AGENT_ORIGIN = {'actor': 'agent', 'via': 'mcp', 'actor_ref': None, 'actor_name': None}


def _saved_turn(f, refs=(), *, origins=None, ended_at=None, turn_id=None):
    """One saved turn whose start and end cite ``refs``; ``ended_at`` dates both boundaries."""
    from twicc.core.services.session_timeline import record_event_sync
    data = {'message_refs': [ref._asdict() for ref in refs], 'input_origins': origins}
    for kind in ('turn.started', 'turn.ended'):
        record_event_sync(kind, session_id=f.session.id, actor='agent', provider=f.provider, data=data,
                          occurred_at=ended_at, dedupe_key=f'turn:{turn_id}:{kind}' if turn_id else None)


def _agent_request_turn(f, *, ended_at=None):
    """A saved turn whose input was sent by another agent: its message never counts as the user's."""
    ref = NativeMessageRef('claude_uuid', 'agent-request')
    _saved_turn(f, [ref], ended_at=ended_at, origins=[{'ref': ref._asdict(), 'origin': _AGENT_ORIGIN,
        'source_floor': 0, 'storage_incarnation': None, 'history_epoch': None}])


def _conversation(f):
    return (f.message('agent-request', 'Sent by an agent', user=True),
            f.message('ui-request', 'Typed in the UI', user=True), f.message('answer', 'The answer.'))


def _message_decision():
    from twicc.core.models import TimelineDecision
    return TimelineDecision.objects.get(kind='message')


def _pending_message_decision():
    # Tests run without a classifier: the decision is settled at once. A real one waits for its worker.
    from twicc.core.models import TimelineDecision
    TimelineDecision.objects.filter(kind='message').update(status='pending', resolved_at=None)
    return _message_decision()


def _texts(messages):
    return [message['text'] for message in messages]


def test_a_decision_context_reads_saved_turns_beyond_the_first_page(live_session):
    from twicc.core.services.timeline_messages import CONTEXT_TURN_PAGE
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude assistant finals admit message decisions')
    _agent_request_turn(f)
    # Every later turn ended after the examined messages were written: none proves the read can stop.
    for _ in range(CONTEXT_TURN_PAGE + 1):
        _saved_turn(f)
    f.append(*_conversation(f))
    assert _texts(_message_decision().payload['previous_messages']) == ['Typed in the UI']


@pytest.mark.parametrize('ended_before', [True, False])
def test_the_decision_context_stops_at_a_turn_that_ended_before_the_examined_messages(live_session, ended_before):
    from django.utils.dateparse import parse_datetime

    from twicc.core.services.timeline_messages import CONTEXT_TURN_PAGE
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude assistant finals admit message decisions')
    written = parse_datetime(f.message('unused', '')['timestamp'])
    # An equal time cannot prove the order: the read goes on to the older turn.
    ended_at = written - timedelta(seconds=1) if ended_before else written
    _agent_request_turn(f, ended_at=ended_at)
    for _ in range(CONTEXT_TURN_PAGE):
        _saved_turn(f, ended_at=ended_at)
    f.append(*_conversation(f))
    expected = ['Sent by an agent', 'Typed in the UI'] if ended_before else ['Typed in the UI']
    assert _texts(_message_decision().payload['previous_messages']) == expected


def test_a_decision_context_keeps_the_runtime_proofs(live_session):
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude assistant finals admit message decisions')
    runtime = NativeMessageRef('claude_uuid', 'runtime-final')
    f.append(f.message('ui-request', 'Typed in the UI', user=True),
             f.message('runtime-final', 'Proven at runtime.', final=None), f.message('answer', 'The answer.'),
             verified_final_refs=verified(f, runtime))
    from twicc.core.models import TimelineDecision
    # The runtime-proven message admits its own decision; the answer's context includes it.
    answer = TimelineDecision.objects.get(kind='message', payload__target={'text': 'The answer.'})
    assert _texts(answer.payload['previous_messages']) == ['Typed in the UI', 'Proven at runtime.']


def _under_lease(monkeypatch, function, *args, **kwargs):
    import asyncio

    from twicc.providers import db_writer
    monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
    monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())

    async def run():
        await db_writer.run_under_db_write_lock(lambda: asyncio.to_thread(function, *args, **kwargs))

    asyncio.run(run())


@pytest.mark.django_db(transaction=True)
def test_a_decision_admitted_under_the_writer_lease_copies_no_saved_history(live_session, monkeypatch):
    from twicc import timeline_decision_task as runtime
    from twicc.core.services.timeline_messages import MESSAGE_CONTEXT_KEYS
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude assistant finals admit message decisions')
    _agent_request_turn(f)
    for _ in range(3):
        _saved_turn(f)
    # A live snapshot typed after the answer: kept for the worker, which drops it by time.
    live = [{'input_snapshot': {'token': 'later', 'text': 'Typed later', 'ref': None, 'source_floor': 0,
        'origin': {'actor': 'user', 'via': 'ui', 'actor_ref': None, 'actor_name': None},
        'captured_at': (timezone.now() + timedelta(days=1)).isoformat(),
        'storage_incarnation': None, 'history_epoch': None}}]
    _under_lease(monkeypatch, f.append, *_conversation(f), get_input_origins=lambda: live)
    row = _pending_message_decision()
    newest = TimelineEvent.objects.filter(kind__in=['turn.started', 'turn.ended']).latest('id').id
    assert {key: row.payload.get(key) for key in MESSAGE_CONTEXT_KEYS} == {
        'context_origins': live, 'context_refs': [], 'context_turn_ceiling': newest,
        'input_context': None, 'verified_refs': None}
    assert row.payload['context_pending'] is True
    # A boundary saved after the capture is not part of its context, even when it names a sender.
    ui = NativeMessageRef('claude_uuid', 'ui-request')
    _saved_turn(f, [ui], origins=[{'ref': ui._asdict(), 'origin': _AGENT_ORIGIN, 'source_floor': 0,
                                   'storage_incarnation': None, 'history_epoch': None}])
    prepared = runtime._prepare_decision_reads(row)
    assert _texts(prepared.evidence['previous_messages']) == ['Typed in the UI']
    claimed = runtime._claim_prepared(row, prepared)
    assert claimed is not None
    stored = _message_decision().payload
    assert not set(MESSAGE_CONTEXT_KEYS) & set(stored)
    assert (stored['context_pending'], _texts(stored['previous_messages'])) == (False, ['Typed in the UI'])


@pytest.mark.django_db(transaction=True)
def test_a_decision_captured_with_a_copied_history_still_reads_its_copy(live_session, monkeypatch):
    from twicc import timeline_decision_task as runtime
    from twicc.core.models import TimelineDecision
    from twicc.core.services.timeline_messages import MESSAGE_CONTEXT_KEYS
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude assistant finals admit message decisions')
    _under_lease(monkeypatch, f.append, *_conversation(f))
    row = _pending_message_decision()
    # The payload shape written before TurnHistory: no saved turn exists, only the copy proves the sender.
    ref = NativeMessageRef('claude_uuid', 'agent-request')
    legacy = {key: value for key, value in row.payload.items() if key not in MESSAGE_CONTEXT_KEYS}
    legacy.update(input_context=[{'ref': ref._asdict(), 'origin': _AGENT_ORIGIN, 'source_floor': 0,
                                  'storage_incarnation': None, 'history_epoch': None}], verified_refs=[])
    TimelineDecision.objects.filter(pk=row.pk).update(payload=legacy)
    row.refresh_from_db()
    prepared = runtime._prepare_decision_reads(row)
    assert _texts(prepared.evidence['previous_messages']) == ['Typed in the UI']
    assert runtime._claim_prepared(row, prepared) is not None
    assert not set(MESSAGE_CONTEXT_KEYS) & set(_message_decision().payload)


@pytest.mark.django_db(transaction=True)
def test_a_settled_decision_reads_no_context(live_session, monkeypatch):
    from twicc import timeline_decision_task as runtime
    from twicc.core.models import TimelineDecision
    from twicc.core.services import timeline_messages
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude assistant finals admit message decisions')
    _under_lease(monkeypatch, f.append, *_conversation(f))
    TimelineDecision.objects.filter(kind='message').update(status='accepted', forced=True)
    monkeypatch.setattr(timeline_messages, 'capture_message_context',
                        lambda *args, **kwargs: pytest.fail('a settled decision read its context'))
    assert runtime._prepare_decision_reads(_message_decision()).evidence == {}


def test_the_journal_turn_of_a_saved_boundary_proves_its_final(live_session):
    from twicc.core.services.timeline_messages import TurnHistory
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude terminal UUID proof')
    final = NativeMessageRef('claude_uuid', 'journal-final')
    turn_id = uuid4()
    LogicalTurn.objects.create(id=turn_id, session_id=f.session.id, provider=f.provider, run_id=uuid4(), ordinal=1,
        position=1, source_floor=0, opened_at=f.boundary, outcome='normal', final_refs=[final._asdict()])
    _saved_turn(f, turn_id=turn_id)
    ceiling = TimelineEvent.objects.latest('id').id
    history = TurnHistory(f.session, ceiling=ceiling)
    history.cover(None)
    assert final in history.verified
    # A turn whose boundaries the ceiling excludes is never read.
    assert TurnHistory(f.session, ceiling=0).verified == set()


def test_the_migration_strips_only_settled_message_decision_copies(live_session):
    import importlib

    from django.db import connection

    from twicc.core.models import TimelineDecision
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude assistant finals admit message decisions')
    copy = {'input_context': [{'x': 1}], 'verified_refs': [{'y': 2}], 'message_refs': [{'z': 3}]}
    rows = {}
    for name, kind, status in [('settled', 'message', 'accepted'), ('rejected', 'message', 'rejected'),
                               ('pending', 'message', 'pending'), ('running', 'message', 'running'),
                               ('ending', 'ending', 'accepted')]:
        rows[name] = TimelineDecision.objects.create(id=uuid4(), session=f.session, provider=f.provider, kind=kind,
            identity_key=name, occurred_at=timezone.now(), not_before=timezone.now(), expires_at=timezone.now(),
            status=status, payload=copy)
    migration = importlib.import_module('twicc.core.migrations.0176_strip_message_decision_context_copies')
    with connection.cursor() as cursor:
        cursor.execute(migration.Migration.operations[0].sql)
    payloads = {name: TimelineDecision.objects.get(pk=row.pk).payload for name, row in rows.items()}
    assert payloads['settled'] == payloads['rejected'] == {'message_refs': [{'z': 3}]}
    assert payloads['pending'] == payloads['running'] == payloads['ending'] == copy


# -- Reads bounded to the turns of the references (TurnWindow). --------------------------------------


def _keyed_turn(f, refs=(), *, opened_at=None, logical=True, **journal):
    """A journal turn with its keyed boundaries; returns its id."""
    turn_id = uuid4()
    if logical:
        LogicalTurn.objects.create(id=turn_id, session_id=f.session.id, provider=f.provider, run_id=uuid4(),
            ordinal=LogicalTurn.objects.count() + 1, position=LogicalTurn.objects.count() + 1, source_floor=0,
            opened_at=opened_at or timezone.now(), **journal)
    _saved_turn(f, refs, ended_at=opened_at, turn_id=turn_id)
    return str(turn_id)


def _statements(run):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    with CaptureQueriesContext(connection) as captured:
        result = run()
    return result, [query['sql'] for query in captured.captured_queries]


def test_a_turn_window_opens_at_the_earliest_start_of_its_turns(live_session):
    from twicc.core.services.timeline_messages import turn_window
    f = live_session
    first, second = timezone.now() - timedelta(hours=2), timezone.now() - timedelta(hours=1)
    old, new = _keyed_turn(f, opened_at=first), _keyed_turn(f, opened_at=second)
    assert turn_window(f.session.id, {new}).since == second
    window = turn_window(f.session.id, {old, new})
    assert (window.turn_ids, window.since) == (frozenset({old, new}), first)
    # An unknown turn, a boundary without a turn key, or no turn at all: no window.
    assert turn_window(f.session.id, {new, str(uuid4())}) is None
    assert turn_window(f.session.id, {new, None}) is None
    assert turn_window(f.session.id, set()) is None


def test_a_boundary_key_names_its_journal_turn():
    from twicc.core.services.timeline_messages import turn_key_id
    assert turn_key_id('turn:abc-1:turn.ended') == 'abc-1'
    assert turn_key_id(None) is None and turn_key_id('msg:abc') is None


def test_windowed_recovery_reads_only_its_turns_and_what_they_created(live_session):
    from twicc.core.models import TimelineDecision
    from twicc.core.services.timeline_messages import pending_referenced_sources, turn_window
    f = live_session
    kind = _late_ref(f).kind
    ref = NativeMessageRef(kind, 'late', 'native-turn' if f.provider == 'codex' else None)
    older = _keyed_turn(f, [NativeMessageRef(kind, 'older')], opened_at=timezone.now() - timedelta(hours=3))
    # A turn whose source scope is still unknown: recovery always requests its refs.
    unbound = NativeMessageRef(kind, 'unbound')
    _keyed_turn(f, opened_at=timezone.now() - timedelta(hours=2), first_ref=unbound._asdict())
    turn = _keyed_turn(f, [ref], opened_at=timezone.now() - timedelta(hours=1), final_refs=[ref._asdict()],
                       storage_incarnation=f.session.storage_incarnation, history_epoch=f.session.history_epoch)
    window = turn_window(f.session.id, {turn})
    full = pending_referenced_sources(f.session.id, [{ref}])[1]
    (_, bounded), statements = _statements(lambda: pending_referenced_sources(f.session.id, [{ref}], window))
    assert sorted(map(str, bounded)) == sorted(map(str, full))
    assert ([unbound], 0, None) in [request[:3] for request in bounded]
    journal = [sql for sql in statements if 'FROM "core_logicalturn"' in sql]
    assert journal and all('"core_logicalturn"."id" IN' in sql for sql in journal), journal
    published = [sql for sql in statements if '"source_refs"' in sql]
    assert published and all('"recorded_at" >=' in sql for sql in published), published
    decisions = [sql for sql in statements if 'FROM "core_timelinedecision"' in sql]
    if f.session.storage_incarnation is not None and f.session.history_epoch is not None:
        assert decisions and all('"created_at" >=' in sql for sql in decisions), decisions
    assert older not in ''.join(statements)
    assert not TimelineDecision.objects.exists()


def test_a_published_message_of_the_turn_is_not_recovered_again(live_session):
    from twicc.core.services.timeline_messages import pending_referenced_sources, turn_window
    f = live_session
    kind = _late_ref(f).kind
    ref = NativeMessageRef(kind, 'late', 'native-turn' if f.provider == 'codex' else None)
    Session.objects.filter(pk=f.session.id).update(storage_incarnation=str(uuid4()), history_epoch=0)
    f.session.refresh_from_db()
    # A bound turn: an unbound one always requests its refs again.
    turn = _keyed_turn(f, [ref], opened_at=timezone.now() - timedelta(hours=1), final_refs=[ref._asdict()],
                       storage_incarnation=f.session.storage_incarnation, history_epoch=f.session.history_epoch)
    window = turn_window(f.session.id, {turn})
    assert pending_referenced_sources(f.session.id, [{ref}], window)[1] != []
    f.append(f.message('late', 'Already published.'))
    assert f.texts() == ['Already published.']
    assert pending_referenced_sources(f.session.id, [{ref}], window)[1] == []


def test_a_verified_final_reads_only_its_own_turn(live_session):
    from twicc.core.services.timeline_messages import TurnWindow, record_verified_messages
    f = live_session
    if f.provider != 'claude_code':
        pytest.skip('Claude assistant finals admit message decisions')
    from twicc.core.models import TimelineDecision
    # Indexed before its turn is saved: only the verified proof can capture this markerless final.
    f.append(f.message('answer', 'The answer.', final=None), capture=False)
    assert not TimelineDecision.objects.exists()
    for number in range(3):
        _keyed_turn(f, [NativeMessageRef('claude_uuid', f'old-{number}')], opened_at=timezone.now() - timedelta(hours=2))
    opened = timezone.now() - timedelta(minutes=1)
    final = NativeMessageRef('claude_uuid', 'answer')
    turn = _keyed_turn(f, [final], opened_at=opened, final_refs=[final._asdict()], outcome='normal')
    window = TurnWindow(frozenset({turn}), opened)
    _, statements = _statements(lambda: record_verified_messages(
        f.session.id, refs=verified(f, final), timeline_since=f.boundary, window=window))
    assert TimelineDecision.objects.get(kind='message').payload['target'] == {'text': 'The answer.'}
    journal = [sql for sql in statements if 'FROM "core_logicalturn"' in sql]
    assert journal and all('"core_logicalturn"."id" IN' in sql for sql in journal), journal
    boundaries = [sql for sql in statements if '"message_refs"' in sql and 'core_timelineevent' in sql]
    assert boundaries and all('"dedupe_key" IN' in sql for sql in boundaries), boundaries
    decisions = [sql for sql in statements if 'FROM "core_timelinedecision"' in sql and '"message_refs"' in sql]
    assert decisions and all('"created_at" >=' in sql for sql in decisions), decisions
    # An assistant final names no sender: the saved input origins are never read.
    assert not [sql for sql in statements if '"input_origins"' in sql]


def test_recovery_reads_the_saved_origin_of_a_user_message_in_its_window(live_session):
    from twicc.core.services.timeline_messages import recover_referenced_messages, turn_window
    from twicc.request_origin import UI_ORIGIN
    f = live_session
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_client'
    ref = NativeMessageRef(kind, 'saved-request')
    # Indexed before its turn is saved: the live slice has no saved reference to capture it with.
    f.append(f.message('saved-request', 'From the UI', user=True, clientId='saved-request'), capture=False)
    assert f.events() == []
    turn_id = uuid4()
    LogicalTurn.objects.create(id=turn_id, session_id=f.session.id, provider=f.provider, run_id=uuid4(), ordinal=1,
        position=1, source_floor=0, opened_at=timezone.now() - timedelta(hours=1), first_ref=ref._asdict())
    _saved_turn(f, [ref], turn_id=turn_id, ended_at=timezone.now() - timedelta(hours=1), origins=[{
        'ref': ref._asdict(), 'origin': UI_ORIGIN._asdict(), 'source_floor': 0,
        'storage_incarnation': None, 'history_epoch': None}])
    window = turn_window(f.session.id, {str(turn_id)})
    _, statements = _statements(lambda: recover_referenced_messages(f.session.id, groups=[{ref}], window=window))
    event, = f.events()
    assert (event.actor, event.via, event.data['text']) == ('user', 'ui', 'From the UI')
    # Its own turn's origins, never every boundary of the session.
    origins = [sql for sql in statements if '"input_origins"' in sql]
    assert origins and all('"dedupe_key" IN' in sql for sql in origins), origins


@pytest.mark.django_db(transaction=True)
def test_the_recovery_runtime_bounds_each_session_to_the_turns_of_its_groups(live_session, monkeypatch):
    import asyncio

    from twicc import timeline_decision_task
    from twicc.core.services import timeline_messages
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.providers import db_writer
    f = live_session
    kind = _late_ref(f).kind
    turn = _keyed_turn(f, [NativeMessageRef(kind, 'keyed')], logical=False)
    seen = []
    original = timeline_messages.turn_window
    monkeypatch.setattr(timeline_messages, 'turn_window', lambda session_id, ids: seen.append(set(ids)) or original(session_id, ids))

    async def recover():
        monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
        monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())
        runtime = timeline_decision_task.DecisionRuntime()
        try:
            await runtime.recover_sources()
        finally:
            await runtime.stop()

    asyncio.run(recover())
    assert seen == [{turn}]
    # A boundary without a turn key: the session's window becomes unknown.
    record_event_sync('turn.ended', session_id=f.session.id, actor='agent',
                      data={'message_refs': [NativeMessageRef(kind, 'legacy')._asdict()]})
    seen.clear()
    asyncio.run(recover())
    assert seen == [{turn, None}]


@pytest.mark.django_db(transaction=True)
def test_the_turn_end_preparation_reads_what_its_turns_created(live_session, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from twicc.agent.base_manager import BaseAgentManager
    from twicc.core.services import timeline_messages
    from twicc.providers import db_writer

    opened, ending_opened = timezone.now() - timedelta(minutes=5), timezone.now() - timedelta(minutes=9)
    ref = NativeMessageRef('claude_uuid', 'final')
    snapshot = SimpleNamespace(turn_id='current', final_refs=(ref,), first_ref=None)
    agent = SimpleNamespace(
        session_id=live_session.session.id, completion_controller=SimpleNamespace(snapshot=lambda: snapshot),
        _completion_pending_publications={}, _completion_source_floor=0, _timeline_refs_for_turn=lambda s: [],
        _completion_openings={'current': (opened, 0, 'inc', 0), 'ending': (ending_opened, 0, 'inc', 0)},
        _completion_endings={})
    calls = []
    monkeypatch.setattr(timeline_messages, '_captured_message_refs', lambda session, since=None: calls.append(since) or set())
    monkeypatch.setattr(timeline_messages, '_published_message_refs', lambda session_id, since=None: calls.append(since) or set())
    monkeypatch.setattr(db_writer, '_db_write_lock', asyncio.Lock())
    monkeypatch.setattr(db_writer, '_db_writer_stop_event', asyncio.Event())

    async def write():
        async def callback():
            return 'written'
        return await BaseAgentManager._completion_write(None, agent, callback)

    assert asyncio.run(write()) == 'written' and calls == [opened, opened]
    # An ending's turn counts too: the earliest opening bounds both reads.
    agent._completion_endings = {'ending': SimpleNamespace(payload={'message_refs': [ref._asdict()], 'source_floor': 0})}
    calls.clear()
    assert asyncio.run(write()) == 'written' and calls == [ending_opened, ending_opened]
    # One turn of the request without a known opening: the whole history.
    agent._completion_endings = {'unknown': SimpleNamespace(payload={'message_refs': [ref._asdict()], 'source_floor': 0})}
    calls.clear()
    assert asyncio.run(write()) == 'written' and calls == [None, None]
    agent._completion_openings = {}
    agent._completion_endings = {}
    calls.clear()
    assert asyncio.run(write()) == 'written' and calls == [None, None]


def test_verified_messages_before_the_session_row_are_recorded_by_the_watcher(live_session, monkeypatch, caplog):
    """The agent can verify a final before the watcher creates the row: the watcher records it on indexing."""
    import logging

    from twicc.core.services import timeline_messages

    monkeypatch.setattr(logging.getLogger(timeline_messages.__name__), 'disabled', False)
    caplog.set_level(logging.ERROR, logger=timeline_messages.__name__)
    f = live_session
    kind = 'claude_uuid' if f.provider == 'claude_code' else 'codex_item'
    ref = NativeMessageRef(kind, 'final', 'native-turn' if f.provider == 'codex' else None)
    Session.objects.filter(pk=f.session.id).delete()
    assert timeline_messages.record_verified_messages(
        f.session.id, refs=verified(f, ref), timeline_since=f.boundary) is None
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert not TimelineEvent.objects.filter(session_id=f.session.id).exists()
    # The watcher creates the row, then indexes the final with the runtime proof.
    f.session.save()
    f.append(f.message('final', 'Done'), verified_final_refs=verified(f, ref))
    assert f.texts() == ['Done']
    assert [event.kind for event in f.events()] == ['assistant_message.sent']
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
