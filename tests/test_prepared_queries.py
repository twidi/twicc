"""Prepared queries return exactly what their QuerySet returns, and refuse a changing shape."""

import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db.models import F
from django.utils import timezone

from twicc.core.models import Project, Session, SessionHistoryFact, SessionItem, SessionItemContent
from twicc.core.prepared_queries import PreparedModels, PreparedUpdate, PreparedValues

pytestmark = pytest.mark.django_db

NOW = timezone.now().replace(microsecond=123456)


@pytest.fixture
def sessions():
    project = Project.objects.create(id='prepared', directory='/prepared')
    made = []
    for name in ('prepared-a', 'prepared-b'):
        session = Session.objects.create(id=name, project=project, provider='codex', file_path=name)
        for line in range(1, 6):
            SessionItem.objects.create(
                session=session, line_num=line, content=f'line {line}', display_level=line % 3 + 1,
                group_head=line - 1 or None, message_id=f'msg-{line}' if line % 2 else None,
                cost=Decimal('0.001234') * line if line != 3 else None, context_usage=line * 100,
                timestamp=NOW + timedelta(seconds=line) if line != 4 else None, kind='assistant_message')
        made.append(session)
    return made


def _state(item):
    return {field.attname: getattr(item, field.attname) for field in SessionItem._meta.concrete_fields
            if field.attname not in ('id', 'session_id')}


FACTS = PreparedValues(
    lambda session_id, kind, key, before_line: SessionHistoryFact.objects.filter(
        session_id=session_id, kind=kind, key=key, line_num__lt=before_line,
    ).order_by('-line_num').values_list('line_num', 'kind', 'key', 'data')[:3],
    session_id='\0s', kind='\0k', key='\0key', before_line=987654321,
)


def test_values_match_the_queryset_with_their_json_conversion(sessions):
    session = sessions[0]
    for line, data in enumerate([{'name': 'a'}, ['list'], {}, 'text', {'nested': {'n': 1}}], start=1):
        SessionHistoryFact.objects.create(session=session, line_num=line, kind='tool_call', key='call-1', data=data)
    for before in (0, 1, 3, 6, 2**63 - 1):
        expected = list(SessionHistoryFact.objects.filter(
            session_id=session.id, kind='tool_call', key='call-1', line_num__lt=before,
        ).order_by('-line_num').values_list('line_num', 'kind', 'key', 'data')[:3])
        assert FACTS(session_id=session.id, kind='tool_call', key='call-1', before_line=before) == expected


ITEM = PreparedModels(
    SessionItem,
    lambda session_id, line_num: SessionItem.objects.filter(session_id=session_id, line_num=line_num)[:1],
    session_id='\0s', line_num=987654321,
)


def test_models_match_the_queryset_field_by_field(sessions):
    session = sessions[0]
    for line in (1, 3, 4, 9):
        expected = list(SessionItem.objects.filter(session_id=session.id, line_num=line)[:1])
        prepared = ITEM(session_id=session.id, line_num=line)
        assert [_state(item) for item in prepared] == [_state(item) for item in expected]
        assert all(item._state.adding is False and item._state.db == 'default' for item in prepared)


PARTIAL = PreparedModels(
    SessionItemContent,
    lambda pk: SessionItemContent.objects.filter(pk__in=[pk]).only('id', 'payload', 'codec', 'raw_size', 'sha256'),
    pk=987654321,
)


def test_partial_models_defer_the_same_fields(content_row_factory):
    row = content_row_factory('partial é', False)
    prepared, = PARTIAL(pk=row.pk)
    expected, = SessionItemContent.objects.filter(pk__in=[row.pk]).only('id', 'payload', 'codec', 'raw_size', 'sha256')
    assert prepared.get_deferred_fields() == expected.get_deferred_fields()
    assert (bytes(prepared.payload), prepared.codec, prepared.raw_size, prepared.sha256) == (
        bytes(expected.payload), expected.codec, expected.raw_size, expected.sha256)
    assert PARTIAL(pk=row.pk + 1000) == []


GROUP_TAIL = PreparedUpdate(
    lambda session_id, head_line, head_group: SessionItem.objects.filter(
        session_id=session_id, line_num__gte=head_line, group_head=head_group),
    ('group_tail',), session_id='\0s', head_line=987654321, head_group=987654320,
)
METADATA = PreparedUpdate(
    lambda session_id, line_num: SessionItem.objects.filter(session_id=session_id, line_num=line_num),
    ('message_id', 'cost', 'context_usage', 'timestamp', 'git_directory'), session_id='\0s', line_num=987654321,
)


def test_updates_write_what_the_queryset_writes(sessions):
    plain, prepared = sessions
    later = NOW + timedelta(days=1, microseconds=7)
    cases = [
        (2, {'message_id': 'msg-new', 'cost': Decimal('1.234567'), 'context_usage': 7, 'timestamp': later,
             'git_directory': '/repo'}),
        (3, {'message_id': None, 'cost': None, 'context_usage': None, 'timestamp': None, 'git_directory': None}),
        (9, {'message_id': 'none', 'cost': Decimal('0'), 'context_usage': 0, 'timestamp': NOW, 'git_directory': ''}),
    ]
    for line, written in cases:
        expected = SessionItem.objects.filter(session_id=plain.id, line_num=line).update(**written)
        assert METADATA(written, session_id=prepared.id, line_num=line) == expected
    expected = SessionItem.objects.filter(session_id=plain.id, line_num__gte=2, group_head=2).update(group_tail=5)
    assert GROUP_TAIL({'group_tail': 5}, session_id=prepared.id, head_line=2, head_group=2) == expected
    rows = lambda session: [_state(item) for item in SessionItem.objects.filter(session=session).order_by('line_num')]
    assert rows(prepared) == rows(plain)
    # The stored text too: SQL compares dates and decimals as Django writes them.
    from django.db import connection
    with connection.cursor() as cursor:
        cursor.execute('SELECT session_id, line_num, timestamp, cost, message_id, context_usage, git_directory, group_tail '
                       'FROM core_sessionitem ORDER BY session_id, line_num')
        stored = cursor.fetchall()
    by_session = {}
    for session_id, *values in stored:
        by_session.setdefault(session_id, []).append(tuple(values))
    assert by_session[prepared.id] == by_session[plain.id]


@pytest.mark.django_db(transaction=True)
def test_a_compiled_query_serves_every_thread_with_its_own_compilation(sessions):
    session = sessions[0]
    assert ITEM(session_id=session.id, line_num=2)
    main = ITEM._local.compiled
    seen = []

    def other():
        seen.append(([_state(item) for item in ITEM(session_id=session.id, line_num=2)], ITEM._local.compiled))

    thread = threading.Thread(target=other)
    thread.start()
    thread.join()
    (state, compiled), = seen
    assert state == [_state(item) for item in SessionItem.objects.filter(session_id=session.id, line_num=2)]
    assert compiled is not main and compiled.sql == main.sql


@pytest.mark.parametrize('value', [None, True, 1.5, b'bytes'])
def test_a_compared_value_that_could_change_the_shape_is_refused(sessions, value):
    with pytest.raises(TypeError):
        ITEM(session_id=sessions[0].id, line_num=value)


def test_calls_must_name_exactly_their_values(sessions):
    with pytest.raises(TypeError):
        ITEM(session_id=sessions[0].id)
    with pytest.raises(TypeError):
        ITEM(session_id=sessions[0].id, line_num=1, extra=2)
    with pytest.raises(TypeError):
        METADATA({'message_id': 'x'}, session_id=sessions[0].id, line_num=1)
    with pytest.raises(TypeError):
        METADATA({'message_id': F('kind'), 'cost': None, 'context_usage': None, 'timestamp': None,
                  'git_directory': None}, session_id=sessions[0].id, line_num=1)


@pytest.mark.parametrize('prepared, error', [
    # Two samples with one value: the compiled parameters cannot tell them apart.
    (PreparedValues(lambda a, b: SessionItem.objects.filter(session_id=a, line_num=b).values_list('line_num'),
                    a='\0same', b='\0same'), ValueError),
    # A sample used twice must take two names.
    (PreparedValues(lambda line: SessionItem.objects.filter(line_num__gte=line, group_head=line).values_list('line_num'),
                    line=987654321), ValueError),
    # A sample Django never sends: the shape would ignore its value.
    (PreparedValues(lambda line: SessionItem.objects.filter(line_num__lt=line, pk__in=[]).values_list('line_num'),
                    line=987654321), Exception),
    (PreparedValues(lambda when: SessionItem.objects.filter(timestamp=when).values_list('line_num'), when=NOW), TypeError),
    # Not the prepared model, or not its own fields.
    (PreparedModels(Session, lambda line: SessionItem.objects.filter(line_num=line), line=987654321), ValueError),
    (PreparedModels(SessionItem, lambda line: SessionItem.objects.filter(line_num=line).values_list('kind', 'line_num'),
                    line=987654321), ValueError),
    (PreparedUpdate(lambda line: SessionItem.objects.filter(line_num=line).order_by('-line_num'), ('kind',),
                    line=987654321), ValueError),
])
def test_a_shape_that_cannot_be_prepared_is_refused(sessions, prepared, error):
    with pytest.raises(error):
        prepared._compiled()
