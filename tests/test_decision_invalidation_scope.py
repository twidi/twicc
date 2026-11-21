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
    rows = []
    for number, (provider, incarnation, epoch, status) in enumerate(itertools.product(
            ('claude_code', 'codex'), INCARNATIONS, EPOCHS, ('pending', 'rejected', 'accepted'))):
        rows.append(TimelineDecision.objects.create(
            id=uuid4(), session=session, provider=provider, kind='message', identity_key=f'key-{number}',
            storage_incarnation=incarnation, history_epoch=epoch, occurred_at=now, not_before=now, expires_at=now,
            status=status, payload={}))
    return rows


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
