"""Scope invalidation selects the incompatible decisions in SQL, as the row check did in Python."""

import itertools
from uuid import uuid4

import pytest
from django.utils import timezone

from twicc.core.models import Project, Session, TimelineDecision
from twicc.core.services.timeline_decisions import invalidate_semantic_decisions

pytestmark = pytest.mark.django_db

INCARNATIONS = (None, 'current', 'other')
EPOCHS = (None, 0, 1)


def _expected_incompatible(row, session):
    """The row check of the invalidation, as written before the SQL filter."""
    return (row.provider != session.provider
            or row.storage_incarnation is not None and row.storage_incarnation != session.storage_incarnation
            or row.history_epoch is not None and row.history_epoch != session.history_epoch)


def _decisions(session):
    now = timezone.now()
    # One insert for the 54 scope combinations.
    return TimelineDecision.objects.bulk_create(
        TimelineDecision(
            id=uuid4(), session=session, provider=provider, kind='message', identity_key=f'key-{number}',
            storage_incarnation=incarnation, history_epoch=epoch, occurred_at=now, not_before=now, expires_at=now,
            status=status, payload={})
        for number, (provider, incarnation, epoch, status) in enumerate(itertools.product(
            ('claude_code', 'codex'), INCARNATIONS, EPOCHS, ('pending', 'rejected', 'accepted'))))


# A session always has a history epoch; its storage incarnation may still be unknown.
@pytest.mark.parametrize(('incarnation', 'epoch'), [('current', 0), (None, 0), ('other', 1)])
def test_invalidation_retires_exactly_the_incompatible_scopes(incarnation, epoch):
    session = Session.objects.create(id='scope-session', project=Project.objects.create(id='scope-project'),
        provider='claude_code', file_path='scope.jsonl', storage_incarnation=incarnation, history_epoch=epoch)
    rows = _decisions(session)
    expected = {row.pk for row in rows if _expected_incompatible(row, session)}
    assert expected, 'the combinations cover incompatible rows'
    assert invalidate_semantic_decisions(session_id=session.id) == len(expected)
    invalidated = set(TimelineDecision.objects.filter(status='invalidated').values_list('pk', flat=True))
    assert invalidated == expected
    # An unapplied acceptance is retired too; an applied one never is (the query's status scope).
    assert all(row.status != 'accepted' or row.pk in invalidated or not _expected_incompatible(row, session)
               for row in rows)


def test_compatible_decisions_are_never_loaded(monkeypatch):
    session = Session.objects.create(id='loaded-session', project=Project.objects.create(id='loaded-project'),
        provider='claude_code', file_path='loaded.jsonl', storage_incarnation='current', history_epoch=0)
    now = timezone.now()
    # Compatible: the session's own scope, or a scope not known yet (None never conflicts).
    for number, (incarnation, epoch) in enumerate([('current', 0), (None, 0), ('current', None), (None, None)]):
        TimelineDecision.objects.create(id=uuid4(), session=session, provider='claude_code', kind='message',
            identity_key=f'same-{number}', storage_incarnation=incarnation, history_epoch=epoch, occurred_at=now,
            not_before=now, expires_at=now, status='rejected', payload={'big': 'x' * 1000})
    loaded = []
    original = TimelineDecision.from_db.__func__
    monkeypatch.setattr(TimelineDecision, 'from_db',
                        classmethod(lambda cls, *args, **kwargs: loaded.append(args) or original(cls, *args, **kwargs)))
    assert invalidate_semantic_decisions(session_id=session.id) == 0
    assert loaded == []


@pytest.mark.parametrize('reason', ['deleted', 'stale'])
def test_a_gone_session_retires_every_open_decision(reason):
    session = Session.objects.create(id='gone-session', project=Project.objects.create(id='gone-project'),
        provider='claude_code', file_path='gone.jsonl', storage_incarnation='current', history_epoch=0,
        stale=reason == 'stale')
    rows = _decisions(session)
    # Pending, rejected and unapplied accepted rows: every one of them, whatever its scope.
    assert invalidate_semantic_decisions(session_id=session.id, deleted=reason == 'deleted') == len(rows)
    assert set(TimelineDecision.objects.filter(status='invalidated').values_list('pk', flat=True)) == {
        row.pk for row in rows}


def _gone_sessions(count, *, decisions_every=None):
    project = Project.objects.create(id='batch-project')
    sessions = Session.objects.bulk_create(
        Session(id=f'batch-{number:03}', project=project, provider='claude_code', file_path=f'batch-{number}.jsonl',
                storage_incarnation='current', history_epoch=0) for number in range(count))
    with_rows = sessions[::decisions_every] if decisions_every else []
    return sessions, {session.id: _decisions(session) for session in with_rows}


def _settled(session, statuses=('invalidated', 'canceled')):
    """Rows no source change touches: already settled, or accepted and applied."""
    now = timezone.now()
    rows = [TimelineDecision.objects.create(id=uuid4(), session=session, provider='claude_code', kind='message',
        identity_key=f'settled-{status}', occurred_at=now, not_before=now, expires_at=now, status=status,
        payload={}) for status in statuses]
    rows.append(TimelineDecision.objects.create(id=uuid4(), session=session, provider='claude_code',
        kind='message', identity_key='applied', occurred_at=now, not_before=now, expires_at=now,
        status='accepted', applied_at=now, payload={}))
    return rows


def _stored_statuses(rows):
    """The stored status of each row, by key: one read for all of them."""
    return dict(TimelineDecision.objects.filter(pk__in=[row.pk for row in rows]).values_list('pk', 'status'))


def _decision_reads(queries):
    return [query['sql'] for query in queries
            if query['sql'].startswith('SELECT') and 'FROM "core_timelinedecision"' in query['sql']]


@pytest.mark.parametrize('path', ['stale', 'delete'])
def test_gone_sessions_retire_their_decisions_in_one_read(path, monkeypatch):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from twicc.core.enums import Provider
    from twicc.core.services import timeline_decisions
    from twicc.providers.db_writer import (
        DeleteSessionsPayload, MarkSessionsStalePayload, _apply_delete_sessions_payload,
        _apply_mark_sessions_stale_payload,
    )

    sessions, rows = _gone_sessions(40, decisions_every=13)
    settled = _settled(sessions[1])
    kept = Session.objects.create(id='kept-session', project=sessions[0].project, provider='claude_code',
                                  file_path='kept.jsonl', storage_incarnation='current', history_epoch=0)
    kept_rows = _decisions(kept)
    recorded, wakes = [], []
    monkeypatch.setattr(timeline_decisions, '_record_after_commit',
                        lambda row, *, event, **kwargs: recorded.append((row.session_id, row.pk, event)))
    monkeypatch.setattr(timeline_decisions, '_wake_after_commit', lambda: wakes.append(True))
    # Not in the database's order: the payload's order rules.
    ids = [session.id for session in reversed(sessions)]
    with CaptureQueriesContext(connection) as queries:
        if path == 'stale':
            _apply_mark_sessions_stale_payload(MarkSessionsStalePayload(Provider.CLAUDE_CODE, ids))
        else:
            _apply_delete_sessions_payload(DeleteSessionsPayload(Provider.CLAUDE_CODE, ids))
    # One read of the decisions for the whole batch, not one per session.
    assert len(_decision_reads(queries.captured_queries)) == 1
    expected = {row.pk for session_rows in rows.values() for row in session_rows}
    assert {pk for _, pk, _ in recorded} == expected and len(recorded) == len(expected)
    assert {event for _, _, event in recorded} == {'invalidated'}
    order = list(dict.fromkeys(session_id for session_id, _, _ in recorded))
    if path == 'stale':
        # Sessions in the payload's order (the deletion walks a set of sessions and descendants).
        assert order == [session_id for session_id in ids if session_id in rows]
    assert sorted(order) == sorted(rows)
    assert wakes == [True]
    if path == 'stale':
        assert set(TimelineDecision.objects.filter(status='invalidated', reason='source_changed').values_list(
            'pk', flat=True)) == expected
        assert _stored_statuses(settled) == {row.pk: row.status for row in settled}
    else:
        assert not TimelineDecision.objects.filter(session_id__in=ids).exists()
    assert _stored_statuses(kept_rows) == {row.pk: row.status for row in kept_rows}


def test_gone_sessions_without_decisions_change_nothing(monkeypatch):
    from twicc.core.services import timeline_decisions

    sessions, _ = _gone_sessions(5)
    wakes = []
    monkeypatch.setattr(timeline_decisions, '_wake_after_commit', lambda: wakes.append(True))
    assert timeline_decisions.invalidate_deleted_session_decisions([session.id for session in sessions]) == 0
    assert timeline_decisions.invalidate_deleted_session_decisions([]) == 0
    assert wakes == []


def test_a_repeated_gone_session_is_retired_once():
    from twicc.core.services.timeline_decisions import invalidate_deleted_session_decisions

    sessions, rows = _gone_sessions(1, decisions_every=1)
    session_id = sessions[0].id
    assert invalidate_deleted_session_decisions([session_id, session_id]) == len(rows[session_id])
    assert invalidate_deleted_session_decisions([session_id]) == 0


@pytest.mark.parametrize('call', ['scope', 'deleted', 'batch'])
def test_a_failed_invalidation_retires_nothing(call, monkeypatch):
    from twicc.core.services import timeline_decisions

    session = Session.objects.create(id='failed-session', project=Project.objects.create(id='failed-project'),
        provider='claude_code', file_path='failed.jsonl', storage_incarnation='current', history_epoch=0,
        stale=True)
    rows = _decisions(session)
    calls = []

    def record(row, *, event, **kwargs):
        calls.append(row.pk)
        if len(calls) == 2:
            raise RuntimeError('log failure')

    monkeypatch.setattr(timeline_decisions, '_record_after_commit', record)
    with pytest.raises(RuntimeError):
        if call == 'batch':
            timeline_decisions.invalidate_deleted_session_decisions([session.id])
        else:
            invalidate_semantic_decisions(session_id=session.id, deleted=call == 'deleted')
    # The first row's update is rolled back with the rest: all or nothing.
    assert len(calls) == 2
    assert not TimelineDecision.objects.filter(status='invalidated').exists()
    assert {row.status for row in rows} == set(TimelineDecision.objects.values_list('status', flat=True))
