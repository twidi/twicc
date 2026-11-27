"""Summary sources accept turn trigger entries that carry a text."""

import pytest

from twicc.core.models import Project, Session, TimelineKind
from twicc.core.services.session_timeline import record_event_sync
from twicc.core.ui_messages import UiMessageError
from twicc.summaries.sources import (
    TimelineSummarySnapshot, _hash, read_timeline_snapshot, resolve_source, resolve_timeline_snapshot,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def session():
    return Session.objects.create(id='trigger-session', project=Project.objects.create(id='trigger-project'),
                                  provider='claude_code', file_path='trigger.jsonl')


def _trigger(session, data):
    event = record_event_sync(TimelineKind.TURN_TRIGGER_RECEIVED, session_id=session.id,
                              project_id=session.project_id, actor='system', provider=session.provider, data=data)
    assert event is not None
    return event


def test_trigger_event_with_text_is_a_summary_snapshot(session):
    text = 'Check the build status and report. ' * 20
    event = _trigger(session, {'source': 'cron', 'text': text})
    snapshot = read_timeline_snapshot(event.id)
    assert snapshot == TimelineSummarySnapshot(
        'snapshot:' + _hash([event.id, 'claude_code', session.id]), text, session.id, (), 'claude_code')
    assert snapshot.key.startswith('snapshot:')
    # The synchronous resolution and the browser/native path give the same identity.
    resolved = resolve_source({'event_id': event.id})
    assert resolved == resolve_timeline_snapshot(snapshot)
    assert resolved.source_key == snapshot.key and resolved.canonical_text == text
    assert resolved.session_id == session.id and resolved.text_lines == () and resolved.eligible


def test_trigger_event_scope_fields_give_no_message_key(session):
    # A trigger has no message identity: its scope fields and source refs never select a chat message key.
    event = _trigger(session, {
        'source': 'wakeup', 'text': 'wake up ' * 50, 'storage_incarnation': 1, 'history_epoch': 0,
        'source_refs': [{'kind': 'claude_message', 'native_id': 'msg_1'}],
    })
    assert read_timeline_snapshot(event.id).key == 'snapshot:' + _hash([event.id, 'claude_code', session.id])


@pytest.mark.parametrize('data', [{'source': 'cron_restore'}, {'source': 'cron', 'text': None},
                                  {'source': 'cron', 'text': ['not', 'a', 'string']}])
def test_trigger_event_without_text_is_refused(session, data):
    event = _trigger(session, data)
    with pytest.raises(UiMessageError) as error:
        read_timeline_snapshot(event.id)
    assert error.value.ui_message['key'] == 'backend.summaries.snapshotMessage'
    with pytest.raises(UiMessageError) as error:
        resolve_source({'event_id': event.id})
    assert error.value.ui_message['key'] == 'backend.summaries.snapshotMessage'
