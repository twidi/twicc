"""A Codex ``compacted`` record is stored without its history copies on every ingestion path.

Codex copies the whole kept context (every image of the conversation) and the safety reviewer's history
there at each compaction and in each forked subagent; TwiCC never reads them. The stored original content
then differs from the native line (``BaseProviderHelpers.drop_unread_source_parts``).
"""

import orjson
import pytest
from django.utils import timezone

from tests.test_timeline_messages import live_session  # noqa: F401 (fixture)
from twicc.core.content_storage.codec import decode_content
from twicc.core.enums import ItemKind
from twicc.core.models import Project, Session, SessionItem, TimelineEvent
from twicc.providers.helpers import get_provider_helpers

IMAGE = 'data:image/jpeg;base64,' + 'A' * 4000


def compacted(**payload):
    return {'timestamp': timezone.now().isoformat(), 'ordinal': 2, 'type': 'compacted', 'payload': {
        'message': '', 'replacement_history': [
            {'type': 'message', 'role': 'user', 'content': [{'type': 'input_image', 'image_url': IMAGE}]},
            {'type': 'compaction', 'encrypted_content': 'opaque'},
        ], 'replacement_history_metadata': [{'history_sequence': 1}, {'history_sequence': 2}],
        'guardian_history': [{'type': 'message', 'role': 'user', 'content': [{'type': 'input_image', 'image_url': IMAGE}]}],
        'window_number': 3, 'window_id': 'w3', **payload}}

UNREAD = ('replacement_history', 'replacement_history_metadata', 'guardian_history')


def kept(record):
    """The record as stored: everything but the history copies, in the same key order."""
    return {**record, 'payload': {k: v for k, v in record['payload'].items() if k not in UNREAD}}


def test_codex_source_line_drops_only_the_history_copies():
    helpers = get_provider_helpers('codex')
    record = compacted()
    stored = helpers.source_line(orjson.dumps(record).decode())
    assert orjson.loads(stored) == kept(record)
    assert IMAGE not in stored and 'window_id' in stored


@pytest.mark.parametrize('key', UNREAD)
def test_codex_source_line_drops_each_history_copy_alone(key):
    record = {'type': 'compacted', 'payload': {'message': '', key: [IMAGE]}}
    assert orjson.loads(get_provider_helpers('codex').source_line(orjson.dumps(record).decode())) == {
        'type': 'compacted', 'payload': {'message': ''}}


@pytest.mark.parametrize('line', [
    orjson.dumps({'type': 'event_msg', 'payload': {'type': 'agent_message', 'message': 'compacted'}}).decode(),
    orjson.dumps({'type': 'compacted', 'payload': {'message': ''}}).decode(),  # nothing to drop
    # The marker is present (a key), the type is not ``compacted``: parsed, kept.
    orjson.dumps({'type': 'response_item', 'compacted': 1, 'payload': {'replacement_history': [1]}}).decode(),
    '{"type":"compacted", broken',
])
def test_codex_source_line_keeps_any_other_line_byte_for_byte(line):
    assert get_provider_helpers('codex').source_line(line) is line


def test_codex_source_line_never_parses_a_line_without_the_marker_at_its_start(monkeypatch):
    from twicc.providers.codex import helpers as codex_helpers

    def refuse(_):
        raise AssertionError('parsed')

    monkeypatch.setattr(codex_helpers.orjson, 'loads', refuse)
    line = orjson.dumps({'type': 'event_msg', 'payload': {'text': 'x' * 600 + '"compacted"'}}).decode()
    assert get_provider_helpers('codex').source_line(line) is line


def test_claude_source_line_never_changes_a_line():
    line = orjson.dumps(compacted()).decode()
    assert get_provider_helpers('claude_code').source_line(line) is line


@pytest.mark.django_db
def test_live_ingestion_stores_both_contents_without_the_history(live_session):  # noqa: F811
    f = live_session
    if f.provider != 'codex':
        pytest.skip('Codex compaction records')
    record = compacted()
    f.append(record)
    item = SessionItem.objects.select_related('current_content', 'original_content').get(session=f.session)
    assert item.kind == ItemKind.COMPACT_SUMMARY
    assert item.current_content_id == item.original_content_id
    assert orjson.loads(decode_content(item.original_content)) == kept(record)
    assert TimelineEvent.objects.filter(session_id=f.session.id, kind='compaction.completed').count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize('provider', ['codex', 'claude_code'])
def test_initial_sync_reads_the_codex_record_without_the_history(tmp_path, provider):
    from twicc.sync_helpers import read_session_items_from_file
    session = Session.objects.create(id=f'sync-{provider}', project=Project.objects.create(id=f'sync-{provider}'),
                                     provider=provider, file_path='rollout.jsonl')
    record = compacted()
    path = tmp_path / 'rollout.jsonl'
    path.write_bytes(b'{"type":"session_meta","payload":{}}\n' + orjson.dumps(record) + b'\n')
    items = read_session_items_from_file(session, path).items
    assert items[0] == (1, '{"type":"session_meta","payload":{}}')
    expected = kept(record) if provider == 'codex' else record
    assert items[1][0] == 2 and orjson.loads(items[1][1]) == expected


def test_full_history_replacement_reads_the_record_without_the_history(tmp_path):
    from twicc.providers.codex.rollout_migration import prepare_full_history
    first = orjson.dumps({'type': 'session_meta', 'payload': {'id': 'thread-1', 'cwd': '/repo', 'history_mode': 'paginated'}})
    record = compacted()
    rollout = tmp_path / 'rollout.jsonl'
    rollout.write_bytes(first + b'\n' + orjson.dumps(record) + b'\n')
    prepared = prepare_full_history(rollout)
    assert prepared.items[0] == (1, first.decode())
    assert orjson.loads(prepared.items[1][1]) == kept(record)
