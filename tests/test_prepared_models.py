"""Prepared refreshes, saves and post-slice reads give what their Django calls give."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from twicc import projects
from twicc.core.models import Project, Session, SessionItem
from twicc.core.prepared_models import prepared_refresh, prepared_save
from twicc.core.serializers import serialize_session_items_metadata, session_items_metadata

pytestmark = pytest.mark.django_db

NOW = timezone.now().replace(microsecond=654321)


def make_project(project_id='prepared-models'):
    return Project.objects.create(id=project_id, directory=f'/{project_id}')


def make_session(session_id, project, **fields):
    return Session.objects.create(id=session_id, project=project, provider='claude_code',
                                  file_path=f'/tmp/{session_id}.jsonl', **fields)


def concrete(instance):
    return {field.attname: getattr(instance, field.attname) for field in type(instance)._meta.concrete_fields}


def test_a_refresh_reloads_every_field_like_django():
    project = make_project()
    prepared, expected = make_session('a', project), make_session('b', project)
    changes = {'title': 'T "x"', 'mtime': 1764100000.5, 'last_line': 7, 'self_cost': Decimal('0.123456'),
               'annotations': {'k': [1, None]}, 'last_new_content_at': NOW, 'hidden': True, 'cwd': None}
    for session_id in ('a', 'b'):
        Session.objects.filter(pk=session_id).update(**changes)
    with CaptureQueriesContext(connection) as prepared_sql:
        prepared_refresh(prepared)
    with CaptureQueriesContext(connection) as expected_sql:
        expected.refresh_from_db()
    left, right = concrete(prepared), concrete(expected)
    left.pop('id'), right.pop('id'), left.pop('file_path'), right.pop('file_path')
    assert left == right
    assert all(type(left[name]) is type(right[name]) for name in left)
    assert [query['sql'].replace("'a'", "'b'") for query in prepared_sql.captured_queries] == [
        query['sql'] for query in expected_sql.captured_queries]
    assert (prepared._state.db, prepared._state.adding) == (expected._state.db, expected._state.adding)


def test_a_refresh_clears_the_relation_caches_like_django():
    project = make_project()
    prepared, expected = make_session('a', project), make_session('b', project)
    for session in (prepared, expected):
        assert session.project.id == project.id  # cached
        session._prefetched_objects_cache = {'x': []}
    prepared_refresh(prepared)
    expected.refresh_from_db()
    for session in (prepared, expected):
        assert not Session._meta.get_field('project').is_cached(session)
        assert session._prefetched_objects_cache == {}


def test_a_refresh_of_a_project_is_django_s():
    project, twin = make_project('p1'), make_project('p2')
    for project_id in ('p1', 'p2'):
        Project.objects.filter(pk=project_id).update(sessions_count=4, mtime=12.5, name=f'Name {project_id}')
    prepared_refresh(project)
    twin.refresh_from_db()
    assert (project.name, twin.name) == ('Name p1', 'Name p2')
    unique = {'id': None, 'name': None, 'directory': None}
    assert concrete(project) | unique == concrete(twin) | unique


def test_a_gone_row_raises_like_refresh_from_db():
    make_session('gone', make_project())
    session = Session.objects.get(pk='gone')
    twin = Session.objects.get(pk='gone')
    Session.objects.filter(pk='gone').delete()
    with pytest.raises(Session.DoesNotExist) as caught:
        prepared_refresh(session)
    with pytest.raises(Session.DoesNotExist) as expected:
        twin.refresh_from_db()
    assert str(caught.value) == str(expected.value)


def test_deferred_fields_and_an_own_refresh_are_left_to_django(monkeypatch):
    project = make_project()
    make_session('deferred', project, title='before')
    deferred = Session.objects.only('id', 'title').get(pk='deferred')
    Session.objects.filter(pk='deferred').update(title='after', cwd='/x')
    prepared_refresh(deferred)
    assert deferred.title == 'after' and deferred.get_deferred_fields() == Session.objects.only(
        'id', 'title').get(pk='deferred').get_deferred_fields()
    calls = []
    original = Session.refresh_from_db

    def own(instance, *args, **kwargs):
        calls.append(instance.pk)
        return original(instance, *args, **kwargs)

    monkeypatch.setattr(Session, 'refresh_from_db', own)
    complete = Session.objects.get(pk='deferred')  # no deferred field: only the own refresh sends it to Django
    prepared_refresh(complete)
    assert calls == ['deferred']


def test_a_project_save_is_django_s():
    project, twin = make_project('p1'), make_project('p2')
    for instance in (project, twin):
        instance.mtime, instance.sessions_count = 99.25, 3
    with CaptureQueriesContext(connection) as prepared_sql:
        assert prepared_save(project, ['mtime', 'sessions_count'])
    with CaptureQueriesContext(connection) as expected_sql:
        twin.save(update_fields=['mtime', 'sessions_count'])
    assert [query['sql'].replace("'p1'", "'p2'") for query in prepared_sql.captured_queries] == [
        query['sql'] for query in expected_sql.captured_queries]
    assert Project.objects.values_list('mtime', 'sessions_count').get(pk='p1') == (99.25, 3)


@pytest.mark.parametrize('lines', [[1], [3, 1, 3], [2, 9], [None, 4]])
def test_line_metadata_are_the_serialized_metadata(lines):
    session = make_session('meta', make_project())
    for line in range(1, 5):
        SessionItem.objects.create(session=session, line_num=line, content='x', display_level=line % 3 + 1,
                                   group_head=line - 1 or None, kind='assistant_message',
                                   timestamp=NOW + timedelta(seconds=line) if line != 2 else None)
    expected = serialize_session_items_metadata(SessionItem.objects.filter(session=session, line_num__in=lines))
    assert session_items_metadata(session.id, lines) == expected


def test_the_latest_session_date_is_the_orm_read():
    project = make_project()
    assert projects._latest_session_mtime(project.id) == 0
    for index, (mtime, stale, hidden, messages) in enumerate(
            [(5.0, False, False, 1), (9.0, True, False, 1), (7.0, False, True, 1), (8.0, False, False, 0), (6.5, False, False, 2)]):
        make_session(f's{index}', project, mtime=mtime, stale=stale, hidden=hidden, user_message_count=messages,
                     created_at=NOW)
    expected = projects._counted_sessions(project.id).filter(stale=False).order_by('-mtime').values_list(
        'mtime', flat=True).first() or 0
    assert projects._latest_session_mtime(project.id) == expected == 6.5
