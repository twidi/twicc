"""The prepared statements of a live slice give what the ORM calls they replace give."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.db.models import signals
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from twicc.agent.completion_types import NativeMessageRef
from twicc.core.content_storage import lifecycle
from twicc.core.content_storage.state import ensure_known_storage_incarnation
from twicc.core.models import Project, Session, TimelineEvent, TimelineKind
from twicc.core.services import timeline_messages
from twicc.core.services.session_timeline import record_event_sync
from twicc.providers import compute_base

pytestmark = pytest.mark.django_db

NOW = timezone.now().replace(microsecond=123456)


def make_session(session_id, **fields):
    project, _ = Project.objects.get_or_create(id='prepared-project')
    return Session.objects.create(id=session_id, project=project, provider='codex',
                                  file_path=f'/tmp/{session_id}.jsonl', **fields)


def varied_fields():
    return {
        'last_offset': 2 ** 40, 'last_line': 1234, 'mtime': 1764100000.25, 'context_usage': 98765,
        'cwd': '/tmp/é work', 'cwd_git_branch': 'feature/x', 'model': 'gpt-x', 'slug': None,
        'created_at': NOW - timedelta(days=3), 'last_new_content_at': NOW, 'stale': True, 'hidden': False,
        'self_cost': Decimal('1.234567'), 'annotations': {'a': [1, {'b': None}], 'ü': 'v'},
        'plan_paths': [{'path': 'docs/p.md', 'exists': True}], 'goals': [], 'inline_artifacts': {'x': 1},
        'thinking_enabled': None, 'title': 'Title with "quotes"',
    }


def row(session_id):
    names = [field.attname for field in Session._meta.local_concrete_fields if field.attname not in ('id', 'file_path')]
    return Session.objects.filter(pk=session_id).values(*names).get()


def test_the_slice_session_is_the_orm_get():
    make_session('s1', **varied_fields())
    prepared = compute_base._slice_session('s1')
    expected = Session.objects.get(id='s1')
    for field in Session._meta.concrete_fields:
        value = getattr(prepared, field.attname)
        assert value == getattr(expected, field.attname), field.name
        assert type(value) is type(getattr(expected, field.attname)), field.name
    assert (prepared._state.db, prepared._state.adding) == (expected._state.db, expected._state.adding)
    assert prepared.get_deferred_fields() == set()


def test_a_gone_slice_session_raises_like_get():
    with pytest.raises(Session.DoesNotExist) as caught:
        compute_base._slice_session('gone')
    with pytest.raises(Session.DoesNotExist) as expected:
        Session.objects.get(id='gone')
    assert str(caught.value) == str(expected.value)


def test_the_incarnation_claim_is_the_orm_update():
    make_session('bare')
    make_session('orm')
    with CaptureQueriesContext(connection) as prepared, transaction.atomic():
        claimed = ensure_known_storage_incarnation('bare', None)
    with CaptureQueriesContext(connection) as expected:
        Session.objects.filter(pk='orm', storage_incarnation__isnull=True).update(storage_incarnation='x')
    updates = [query['sql'] for query in prepared.captured_queries if query['sql'].startswith('UPDATE')]
    assert [sql.replace(claimed, 'x').replace("'bare'", "'orm'") for sql in updates] == [
        expected.captured_queries[0]['sql']]
    assert Session.objects.values_list('storage_incarnation', flat=True).get(pk='bare') == claimed
    with transaction.atomic():
        assert ensure_known_storage_incarnation('bare', claimed) == claimed
        assert ensure_known_storage_incarnation('bare', None) == claimed
    assert Session.objects.values_list('storage_incarnation', flat=True).get(pk='bare') == claimed


def orm_recent_turn_sources(session_id):
    """The ORM statements ``_recent_turn_sources`` ran before they were prepared."""
    starts = TimelineEvent.objects.filter(session_id=session_id, kind=TimelineKind.TURN_STARTED)
    floor = next(iter(starts.order_by('-id').values_list('id', flat=True)[1:2]), None)
    query = TimelineEvent.objects.filter(session_id=session_id, kind__in=timeline_messages._TURN_KINDS)
    if floor is not None:
        query = query.filter(id__gte=floor)
    groups, origins, ceiling = [], [], 0
    for event_id, refs, entries, provider in query.values_list(
            'id', 'data__message_refs', 'data__input_origins', 'provider'):
        ceiling = max(ceiling, event_id)
        if refs:
            groups.append({NativeMessageRef(**ref) for ref in refs})
        origins.extend((provider, entry) for entry in entries or [])
    return groups, origins, ceiling


@pytest.mark.parametrize('turns', [0, 1, 2, 3, 5])
def test_recent_turn_sources_are_the_orm_reads(turns):
    make_session('timeline')
    make_session('other')
    origin = {'ref': {'kind': 'codex_client', 'native_id': 'o', 'turn_id': None},
              'origin': {'actor': 'user', 'via': 'ui', 'actor_ref': None, 'actor_name': None}}
    for turn in range(turns):
        ref = NativeMessageRef('codex_client', f'm{turn}', None)._asdict()
        record_event_sync('turn.started', session_id='timeline', actor='agent', provider='codex',
                          data={'message_refs': [ref], 'input_origins': [origin] if turn % 2 else None},
                          dedupe_key=f'turn:{turn}:turn.started')
        # A boot-closed turn: no references at all.
        record_event_sync('turn.ended', session_id='timeline', actor='system', data={'background_work': None})
        record_event_sync('turn.started', session_id='other', actor='agent', data={'message_refs': [ref]},
                          dedupe_key=f'turn:other-{turn}:turn.started')
    assert timeline_messages._recent_turn_sources('timeline') == orm_recent_turn_sources('timeline')
    assert timeline_messages._recent_turn_sources('missing') == ([], [], 0)


SAVED_SETS = [
    ['last_offset', 'last_line', 'mtime', 'context_usage', 'cwd', 'cwd_git_branch', 'model', 'slug', 'created_at'],
    ['plan_paths', 'goals', 'annotations', 'inline_artifacts'],
    ['self_cost', 'stale', 'hidden', 'thinking_enabled', 'title', 'last_new_content_at'],
]


@pytest.mark.parametrize('update_fields', SAVED_SETS)
def test_a_prepared_session_save_is_the_orm_save(update_fields):
    make_session('prepared')
    make_session('orm')
    prepared, expected = Session.objects.get(pk='prepared'), Session.objects.get(pk='orm')
    for session in (prepared, expected):
        for name, value in varied_fields().items():
            setattr(session, name, value)
    with CaptureQueriesContext(connection) as prepared_sql:
        assert lifecycle._save_session_fields(prepared, list(reversed(update_fields)))
    with CaptureQueriesContext(connection) as expected_sql:
        expected.save(update_fields=list(reversed(update_fields)))
    assert row('prepared') == row('orm')
    assert [query['sql'].replace("'prepared'", "'orm'") for query in prepared_sql.captured_queries] == [
        query['sql'] for query in expected_sql.captured_queries]
    assert (prepared._state.db, prepared._state.adding) == (expected._state.db, expected._state.adding)


def test_a_prepared_save_of_a_gone_session_raises_like_save():
    session = make_session('gone')
    twin = Session.objects.get(pk='gone')
    Session.objects.filter(pk='gone').delete()
    with pytest.raises(Session.NotUpdated) as caught:
        lifecycle._save_session_fields(session, ['last_line'])
    with pytest.raises(Session.NotUpdated) as expected:
        twin.save(update_fields=['last_line'])
    assert str(caught.value) == str(expected.value)


@pytest.mark.parametrize('update_fields', [None, [], ['project'], ['project_id'], ['id'], ['nope'], ['cwd', 'nope']])
def test_other_saves_are_left_to_the_model(update_fields):
    session = make_session('plain')
    assert lifecycle._save_session_fields(session, update_fields) is False


def test_a_signal_listener_keeps_the_model_save():
    session = make_session('signals')
    seen = []

    def listener(sender, instance, **kwargs):
        seen.append(instance.pk)

    signals.post_save.connect(listener, sender=Session)
    try:
        assert lifecycle._save_session_fields(session, ['cwd']) is False
        session.cwd = '/elsewhere'
        with transaction.atomic():
            lifecycle.save_lifecycle(session, update_fields=['cwd'])
    finally:
        signals.post_save.disconnect(listener, sender=Session)
    assert seen == ['signals']
    assert Session.objects.values_list('cwd', flat=True).get(pk='signals') == '/elsewhere'


def test_a_save_of_its_own_keeps_the_model_save(monkeypatch):
    session = make_session('own-save')
    original = Session.save
    calls = []

    def save(instance, *args, **kwargs):
        calls.append(kwargs.get('update_fields'))
        return original(instance, *args, **kwargs)

    monkeypatch.setattr(Session, 'save', save)
    assert lifecycle._save_session_fields(session, ['cwd']) is False
    with transaction.atomic():
        lifecycle.save_lifecycle(session, update_fields=['cwd'])
    assert calls == [['cwd']]


def test_an_expression_value_keeps_the_model_save():
    from django.db.models import F

    session = make_session('expression', last_line=3)
    session.last_line = F('last_line') + 1
    assert lifecycle._save_session_fields(session, ['last_line']) is False
