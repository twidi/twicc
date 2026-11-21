"""The live slice's second pass writes only what a row does not hold yet."""

from datetime import timedelta

import orjson
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from twicc.core.models import Project, Session, SessionItem
from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
from twicc.providers.live_sync import LiveSyncLimits

pytestmark = pytest.mark.django_db

WRITTEN = '2026-11-21T10:00:00.000Z'


def _assistant(uuid, text, *, tool=False):
    content = ([{'type': 'tool_use', 'id': f'tool-{uuid}', 'name': 'Bash', 'input': {'command': 'ls'}}] if tool
               else [{'type': 'text', 'text': text}])
    return {'type': 'assistant', 'uuid': uuid, 'timestamp': WRITTEN, 'message': {
        'id': f'msg-{uuid}', 'role': 'assistant', 'model': 'claude-opus-4-5', 'content': content,
        'stop_reason': 'tool_use' if tool else 'end_turn',
        'usage': {'input_tokens': 10, 'output_tokens': 5}}}


def _tool_result(uuid, tool_uuid):
    return {'type': 'user', 'uuid': uuid, 'timestamp': WRITTEN, 'message': {'role': 'user', 'content': [
        {'type': 'tool_result', 'tool_use_id': f'tool-{tool_uuid}', 'content': 'file.txt'}]}}


@pytest.fixture
def slice_case(tmp_path):
    session = Session.objects.create(id='slice-updates', project=Project.objects.create(id='slice-updates'),
                                     provider='claude_code', file_path='slice.jsonl')
    path = tmp_path / 'slice.jsonl'
    compute = ClaudeCodeSessionCompute()

    def sync(*records):
        with path.open('ab') as stream:
            for record in records:
                stream.write(orjson.dumps(record) + b'\n')
        with CaptureQueriesContext(connection) as captured:
            while compute.sync_session_slice(session.id, path, limits=LiveSyncLimits(500),
                                             timeline_since=timezone.now() - timedelta(days=1)).has_more:
                pass
        return [query['sql'] for query in captured.captured_queries]

    return session, sync


def _rewrites(statements):
    return [sql for sql in statements if sql.startswith('UPDATE "core_sessionitem"') and '"timestamp"' in sql]


def test_new_lines_are_never_rewritten_with_the_values_they_were_inserted_with(slice_case):
    session, sync = slice_case
    statements = sync(_assistant('a1', '', tool=True), _tool_result('u1', 'a1'), _assistant('a2', 'Done.'))
    assert _rewrites(statements) == [], _rewrites(statements)
    rows = {row.line_num: row for row in SessionItem.objects.filter(session=session)}
    assert len(rows) == 3
    assert all(row.timestamp == parse_datetime(WRITTEN) for row in rows.values())
    assert rows[1].message_id == 'msg-a1' and rows[3].message_id == 'msg-a2'
    assert rows[3].cost is not None


def test_a_replayed_row_still_gets_the_values_its_insertion_ignored(slice_case):
    session, sync = slice_case
    # A row already there but without its first-pass values: the insertion ignores it.
    SessionItem.objects.create(session=session, line_num=1, content='{}', timestamp=None, message_id=None)
    statements = sync(_assistant('a1', 'Done.'))
    assert len(_rewrites(statements)) == 1
    row = SessionItem.objects.get(session=session, line_num=1)
    assert (row.timestamp, row.message_id) == (parse_datetime(WRITTEN), 'msg-a1')
