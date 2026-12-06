"""Prepared queries return exactly what their QuerySet returns, and refuse a changing shape."""

import threading
from datetime import UTC, date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from twicc.core.models import DailyActivity, Project, Session, SessionHistoryFact, SessionItem, SessionItemContent
from twicc.core.prepared_queries import PreparedList, PreparedModels, PreparedUpdate, PreparedValues

pytestmark = pytest.mark.django_db

NOW = timezone.now().replace(microsecond=123456)


@pytest.fixture
def sessions():
    # Two inserts for the twelve rows: most tests of two modules start from them.
    project = Project.objects.create(id='prepared', directory='/prepared')
    made = Session.objects.bulk_create(
        Session(id=name, project=project, provider='codex', file_path=name) for name in ('prepared-a', 'prepared-b'))
    SessionItem.objects.bulk_create(
        SessionItem(
            session=session, line_num=line, content=f'line {line}', display_level=line % 3 + 1,
            group_head=line - 1 or None, message_id=f'msg-{line}' if line % 2 else None,
            cost=Decimal('0.001234') * line if line != 3 else None, context_usage=line * 100,
            timestamp=NOW + timedelta(seconds=line) if line != 4 else None, kind='assistant_message')
        for session in made for line in range(1, 6))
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



FILE_PATH = PreparedUpdate(lambda session_id: Session.objects.filter(pk=session_id), ('file_path',), session_id='\0s')


def test_a_failed_update_marks_its_atomic_block_for_rollback_as_the_queryset_does(sessions):
    taken, renamed = sessions
    updates = {
        'queryset': lambda: Session.objects.filter(pk=renamed.id).update(file_path=taken.file_path),
        'prepared': lambda: FILE_PATH({'file_path': taken.file_path}, session_id=renamed.id),
    }
    for update in updates.values():
        with transaction.atomic():
            with pytest.raises(IntegrityError):
                update()
            # The block lost the write: its next query raises until the block ends.
            with pytest.raises(transaction.TransactionManagementError):
                Session.objects.count()
    assert Session.objects.get(pk=renamed.id).file_path == renamed.file_path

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
    # A naive datetime (Django would guess its zone), or a datetime compared on a date field (sent as a date).
    (PreparedValues(lambda when: SessionItem.objects.filter(timestamp=when).values_list('line_num'),
                    when=NOW.replace(tzinfo=None)), TypeError),
    (PreparedValues(lambda when: DailyActivity.objects.filter(date=when).values_list('id'), when=NOW), ValueError),
    # A value derived from a sample would be a constant of the shape: the sample's value sent at every call.
    (PreparedValues(lambda line: SessionItem.objects.filter(line_num__gte=line, group_head__lt=line + 1)
                    .values_list('line_num'), line=987654321), ValueError),
    (PreparedValues(lambda start: SessionItem.objects.filter(timestamp__gte=start, timestamp__lt=start + timedelta(days=1))
                    .values_list('line_num'), start=NOW), ValueError),
    (PreparedValues(lambda ids: SessionItem.objects.filter(line_num__in=ids, group_head__in=[ids[0] + 10**7])
                    .values_list('line_num'), ids=PreparedList(int)), ValueError),
    (PreparedUpdate(lambda kind: SessionItem.objects.filter(kind=kind, message_id=f'{kind}-id'), ('cost',),
                    kind='\0k'), ValueError),
    # Not the prepared model, or not its own fields.
    (PreparedModels(Session, lambda line: SessionItem.objects.filter(line_num=line), line=987654321), ValueError),
    (PreparedModels(SessionItem, lambda line: SessionItem.objects.filter(line_num=line).values_list('kind', 'line_num'),
                    line=987654321), ValueError),
    (PreparedUpdate(lambda line: SessionItem.objects.filter(line_num=line).order_by('-line_num'), ('kind',),
                    line=987654321), ValueError),
])
def test_a_shape_that_cannot_be_prepared_is_refused(sessions, prepared, error):
    with pytest.raises(error):
        prepared._compiled((2,) if prepared._lists else ())


WINDOW = PreparedValues(
    lambda session_id, start, end: SessionItem.objects.filter(
        session_id=session_id, timestamp__gte=start, timestamp__lt=end).order_by('line_num').values_list('line_num'),
    session_id='\0s', start=datetime(2000, 1, 1, tzinfo=UTC), end=datetime(2000, 1, 2, tzinfo=UTC),
)
DAYS = PreparedValues(
    lambda provider, first, last: DailyActivity.objects.filter(
        provider=provider, date__gte=first, date__lt=last).order_by('date').values_list('date', 'cost'),
    provider='\0p', first=date(2000, 1, 1), last=date(2000, 1, 2),
)


def test_temporal_values_select_what_the_queryset_selects(sessions):
    session = sessions[0]
    # Bounds in UTC and in another zone (Django sends them in UTC), on and between the item timestamps.
    paris = dt_timezone(timedelta(hours=1))
    for start, end in ((NOW, NOW + timedelta(seconds=3)), (NOW + timedelta(seconds=1, microseconds=1), NOW + timedelta(days=1)),
                       ((NOW + timedelta(seconds=2)).astimezone(paris), (NOW + timedelta(seconds=5)).astimezone(paris))):
        expected = list(SessionItem.objects.filter(session_id=session.id, timestamp__gte=start, timestamp__lt=end)
                        .order_by('line_num').values_list('line_num'))
        assert WINDOW(session_id=session.id, start=start, end=end) == expected
        assert expected
    project = session.project
    for day, cost in ((date(2026, 10, 14), '1.5'), (date(2026, 10, 15), '2'), (date(2026, 10, 16), '3')):
        DailyActivity.objects.create(project=project, provider='codex', date=day, cost=Decimal(cost))
    for first, last in ((date(2026, 10, 14), date(2026, 10, 16)), (date(2026, 10, 15), date(2026, 10, 17))):
        assert DAYS(provider='codex', first=first, last=last) == list(DailyActivity.objects.filter(
            provider='codex', date__gte=first, date__lt=last).order_by('date').values_list('date', 'cost'))


@pytest.mark.parametrize('call', [
    lambda session: WINDOW(session_id=session, start=NOW.replace(tzinfo=None), end=NOW),  # naive
    lambda session: WINDOW(session_id=session, start=NOW.date(), end=NOW),  # a date for a datetime
    lambda session: WINDOW(session_id=session, start=str(NOW), end=NOW),
    lambda session: DAYS(provider='codex', first=NOW, last=date(2026, 1, 1)),  # a datetime for a date
])
def test_temporal_values_of_another_kind_are_refused(sessions, call):
    with pytest.raises(TypeError):
        call(sessions[0].id)


SOURCES_BEFORE = PreparedValues(
    lambda provider, cutoff: Session.objects.filter(provider=provider, mtime__lte=cutoff)
    .order_by('-mtime').values_list('id', 'mtime'),
    provider='\0p', cutoff=1_234_567.5,
)


def test_float_values_select_what_the_queryset_selects(sessions):
    for session, mtime in zip(sessions, (100.25, 200.5)):
        Session.objects.filter(pk=session.id).update(mtime=mtime)
    # On a stored value, between them, past them, and an int (Django sends it as a float).
    for cutoff in (100.25, 150.0, 1e12, 0.0, 200, -1):
        expected = list(Session.objects.filter(provider='codex', mtime__lte=cutoff)
                        .order_by('-mtime').values_list('id', 'mtime'))
        assert SOURCES_BEFORE(provider='codex', cutoff=cutoff) == expected
    assert SOURCES_BEFORE(provider='codex', cutoff=150.0) == [('prepared-a', 100.25)]


@pytest.mark.parametrize('call', [
    lambda: SOURCES_BEFORE(provider='codex', cutoff=None),
    lambda: SOURCES_BEFORE(provider='codex', cutoff=True),
    lambda: SOURCES_BEFORE(provider='codex', cutoff='150'),
    lambda: SOURCES_BEFORE(provider='codex', cutoff=Decimal('1.5')),
])
def test_a_float_sample_refuses_other_kinds(sessions, call):
    with pytest.raises(TypeError):
        call()


@pytest.mark.parametrize('prepared', [
    # Django rounds a float compared on an integer field: the sample is not the compiled parameter.
    PreparedValues(lambda line: SessionItem.objects.filter(line_num__gte=line).values_list('line_num'), line=2.5),
    # A value derived from a float sample is a constant of the shape.
    PreparedValues(lambda cutoff: Session.objects.filter(mtime__gte=cutoff, mtime__lt=cutoff + 60)
                   .values_list('id'), cutoff=1_234_567.5),
])
def test_a_float_shape_that_cannot_be_prepared_is_refused(sessions, prepared):
    with pytest.raises(ValueError):
        prepared._compiled()
