"""Prepared ``__in`` lists and fixed update expressions give what their QuerySet gives."""

import threading

import pytest
from django.db import connection
from django.db.models import F
from django.db.models.functions import Coalesce
from django.test.utils import CaptureQueriesContext

from tests.test_prepared_queries import _state, sessions
from twicc.core import prepared_queries
from twicc.core.models import Session, SessionItem, SessionItemContent
from twicc.core.prepared_queries import PreparedList, PreparedModels, PreparedUpdate, PreparedValues

__all__ = ['sessions']
pytestmark = pytest.mark.django_db

LINES = PreparedValues(
    lambda session_id, lines: SessionItem.objects.filter(session_id=session_id, line_num__in=lines)
    .order_by('line_num').values_list('line_num', 'cost', 'timestamp', 'kind'),
    session_id='\0s', lines=PreparedList(int),
)
SESSIONS = PreparedValues(
    lambda ids: Session.objects.filter(pk__in=ids).order_by('id').values_list('id', 'provider'),
    ids=PreparedList(str),
)
DIGESTS = PreparedValues(
    lambda digests: SessionItemContent.objects.filter(sha256__in=digests).values_list('sha256', 'id'),
    digests=PreparedList(bytes),
)
ITEMS = PreparedModels(
    SessionItem,
    lambda session_id, lines: SessionItem.objects.filter(session_id=session_id, line_num__in=lines)
    .only('id', 'session_id', 'line_num', 'current_content_id', 'original_content_id'),
    session_id='\0s', lines=PreparedList(int),
)
BUMP = PreparedUpdate(
    lambda ids: Session.objects.filter(pk__in=ids), (),
    expressions={'content_state_epoch': lambda: Coalesce(F('content_state_epoch'), 0) + 1},
    ids=PreparedList(str),
)
BUMP_AND_WRITE = PreparedUpdate(
    lambda ids: Session.objects.filter(pk__in=ids), ('cwd',),
    expressions={'content_state_epoch': lambda: Coalesce(F('content_state_epoch'), 0) + 1},
    ids=PreparedList(str),
)


def sql_of(run):
    with CaptureQueriesContext(connection) as captured:
        result = run()
    return result, [query['sql'] for query in captured.captured_queries]


LISTS = [[2], [3, 1], [1, 1, None, 4], (5, 4, 3, 2, 1, 99), {2, 4}, [99]]


@pytest.mark.parametrize('lines', LISTS)
def test_an_int_list_selects_what_the_queryset_selects(sessions, lines):
    session = sessions[0]
    expected, expected_sql = sql_of(lambda: list(SessionItem.objects.filter(session_id=session.id, line_num__in=lines)
                                                 .order_by('line_num').values_list('line_num', 'cost', 'timestamp', 'kind')))
    prepared, prepared_sql = sql_of(lambda: LINES(session_id=session.id, lines=lines))
    assert prepared == expected
    assert prepared_sql == expected_sql


def test_a_generator_and_a_dict_are_lists_like_for_the_queryset(sessions):
    ids = {session.id: True for session in sessions}
    assert SESSIONS(ids=ids) == list(Session.objects.filter(pk__in=ids).order_by('id').values_list('id', 'provider'))
    assert SESSIONS(ids=(session.id for session in sessions)) == SESSIONS(ids=list(ids))


@pytest.mark.parametrize('lines', [[], [None], (None, None), set()])
def test_an_empty_list_runs_no_statement_like_the_queryset(sessions, lines, django_assert_num_queries):
    session = sessions[0]
    with django_assert_num_queries(0):
        assert list(SessionItem.objects.filter(session_id=session.id, line_num__in=lines).values_list('line_num')) == []
        assert LINES(session_id=session.id, lines=lines) == []
        assert ITEMS(session_id=session.id, lines=lines) == []
        assert BUMP({}, ids=lines) == 0
        assert Session.objects.filter(pk__in=lines).update(cwd='x') == 0


def test_each_list_length_compiles_once_up_to_the_limit(sessions):
    session = sessions[0]
    LINES._local.__dict__.pop('by_lengths', None)
    LINES(session_id=session.id, lines=[1])
    LINES(session_id=session.id, lines=[2])
    LINES(session_id=session.id, lines=[1, 2, 2])
    assert set(LINES._local.by_lengths) == {(1,), (2,)}
    first = LINES._local.by_lengths[(1,)]
    LINES(session_id=session.id, lines=[5])
    assert LINES._local.by_lengths[(1,)] is first
    long = list(range(1, prepared_queries.LIST_LENGTH_LIMIT + 2))
    expected = list(SessionItem.objects.filter(session_id=session.id, line_num__in=long)
                    .order_by('line_num').values_list('line_num', 'cost', 'timestamp', 'kind'))
    assert LINES(session_id=session.id, lines=long) == expected
    assert (len(long),) not in LINES._local.by_lengths


@pytest.mark.parametrize('count', [prepared_queries.LIST_LENGTH_LIMIT + 1, 100, 128, 129, 266,
                                   prepared_queries.PADDED_LIST_LIMIT])
def test_a_long_list_shares_a_padded_shape_and_selects_what_the_queryset_selects(sessions, count):
    session = sessions[0]
    LINES._local.__dict__.pop('by_lengths', None)
    SESSIONS._local.__dict__.pop('by_lengths', None)
    # The existing lines last: the padding repeats a value that matches a row.
    lines = [*range(1000, 1000 + count - 3), 5, 2, 2, 1]
    expected = list(SessionItem.objects.filter(session_id=session.id, line_num__in=lines)
                    .order_by('line_num').values_list('line_num', 'cost', 'timestamp', 'kind'))
    assert [row[0] for row in expected] == [1, 2, 5]
    _, sql = sql_of(lambda: LINES(session_id=session.id, lines=lines))
    assert LINES(session_id=session.id, lines=lines) == expected
    limit = prepared_queries.LIST_LENGTH_LIMIT
    bucket = -(-count // limit) * limit
    assert set(LINES._local.by_lengths) == {(bucket,)}
    assert sql[0].count(', ') >= bucket - 1
    # Every length of the same multiple reuses the shape.
    shorter = lines[:-1] if count - 1 > bucket - limit else lines
    compiled = LINES._local.by_lengths[(bucket,)]
    LINES(session_id=session.id, lines=shorter)
    assert LINES._local.by_lengths == {(bucket,): compiled}
    # Strings too, and an update counts each row once.
    ids = [*(f'missing-{index}' for index in range(count - 2)), sessions[1].id, session.id]
    assert SESSIONS(ids=ids) == list(Session.objects.filter(pk__in=ids).order_by('id').values_list('id', 'provider'))
    assert set(SESSIONS._local.by_lengths) == {(bucket,)}
    assert BUMP({}, ids=ids) == 2


def test_a_list_beyond_the_padded_limit_is_compiled_for_its_call_only(sessions):
    session = sessions[0]
    LINES._local.__dict__.pop('by_lengths', None)
    lines = [*range(1000, 1000 + prepared_queries.PADDED_LIST_LIMIT), 3, 4]
    expected = list(SessionItem.objects.filter(session_id=session.id, line_num__in=lines)
                    .order_by('line_num').values_list('line_num', 'cost', 'timestamp', 'kind'))
    assert LINES(session_id=session.id, lines=lines) == expected
    assert [row[0] for row in expected] == [3, 4]
    assert LINES._local.__dict__.get('by_lengths', {}) == {}


def test_a_bytes_list_matches_binary_digests(content_row_factory):
    rows = [content_row_factory(f'digest {index}', False) for index in range(3)]
    digests = [bytes(row.sha256) for row in rows]
    wanted = [digests[2], memoryview(digests[0]), b'\x00' * 32, digests[2]]
    expected = {bytes(digest): row_id for digest, row_id in
                SessionItemContent.objects.filter(sha256__in=wanted).values_list('sha256', 'id')}
    assert {bytes(digest): row_id for digest, row_id in DIGESTS(digests=wanted)} == expected
    assert set(expected) == {digests[0], digests[2]}


@pytest.mark.parametrize('lines', [[1], [4, 2, 2, 9]])
def test_partial_models_of_a_list_are_the_queryset_models(sessions, lines):
    session = sessions[0]
    expected = sorted(SessionItem.objects.filter(session_id=session.id, line_num__in=lines)
                      .only('id', 'session_id', 'line_num', 'current_content_id', 'original_content_id'),
                      key=lambda item: item.line_num)
    prepared = sorted(ITEMS(session_id=session.id, lines=lines), key=lambda item: item.line_num)
    assert [(item.pk, item.line_num, item.get_deferred_fields()) for item in prepared] == [
        (item.pk, item.line_num, item.get_deferred_fields()) for item in expected]
    assert [_state(item) for item in prepared] == [_state(item) for item in expected]


def test_a_fixed_expression_update_writes_what_the_queryset_writes(sessions):
    plain, prepared = sessions
    Session.objects.filter(pk=plain.pk).update(content_state_epoch=None)
    Session.objects.filter(pk=prepared.pk).update(content_state_epoch=None)
    epochs = lambda session: Session.objects.values_list('content_state_epoch', 'cwd').get(pk=session.pk)
    for _ in range(2):
        count, expected_sql = sql_of(lambda: Session.objects.filter(pk__in=[plain.pk, 'missing', plain.pk]).update(
            content_state_epoch=Coalesce(F('content_state_epoch'), 0) + 1))
        prepared_count, prepared_sql = sql_of(lambda: BUMP({}, ids=[prepared.pk, 'missing', prepared.pk]))
        assert prepared_count == count == 1
        assert [sql.replace(f"'{prepared.pk}'", f"'{plain.pk}'") for sql in prepared_sql] == expected_sql
        assert epochs(prepared) == epochs(plain)
    assert epochs(prepared)[0] == 2
    Session.objects.filter(pk=plain.pk).update(cwd='/w', content_state_epoch=Coalesce(F('content_state_epoch'), 0) + 1)
    assert BUMP_AND_WRITE({'cwd': '/w'}, ids=[prepared.pk]) == 1
    assert epochs(prepared) == epochs(plain) == (3, '/w')


@pytest.mark.django_db(transaction=True)
def test_every_thread_compiles_its_own_list_shapes(sessions):
    session = sessions[0]
    LINES(session_id=session.id, lines=[1])
    main = LINES._local.by_lengths[(1,)]
    seen = []

    def other():
        seen.append((LINES(session_id=session.id, lines=[1]), LINES._local.by_lengths[(1,)]))

    thread = threading.Thread(target=other)
    thread.start()
    thread.join()
    (rows, compiled), = seen
    assert compiled is not main and compiled.sql == main.sql
    assert rows == LINES(session_id=session.id, lines=[1])


@pytest.mark.parametrize('call', [
    lambda session: LINES(session_id=session, lines='12'),  # a string is not a list
    lambda session: LINES(session_id=session, lines=5),
    lambda session: LINES(session_id=session, lines=[1.5]),
    lambda session: LINES(session_id=session, lines=[True]),
    lambda session: LINES(session_id=session, lines=[b'x']),
    lambda session: LINES(session_id=[session], lines=[1]),  # a scalar is not a list
    lambda session: DIGESTS(digests=['not bytes']),
    lambda session: BUMP({'cwd': 'x'}, ids=[session]),  # an expression field takes no value
])
def test_values_that_change_the_shape_are_refused(sessions, call):
    with pytest.raises(TypeError):
        call(sessions[0].id)


def test_a_field_cannot_be_both_written_and_an_expression():
    with pytest.raises(ValueError):
        PreparedUpdate(lambda ids: Session.objects.filter(pk__in=ids), ('content_state_epoch',),
                       expressions={'content_state_epoch': lambda: F('content_state_epoch') + 1}, ids=PreparedList(str))


def test_a_long_list_of_choice_values_is_sent_as_their_plain_values(sessions):
    """A list sent at once converts its values as one by one: text choices as their text."""
    from twicc.core.models import SessionType

    session = sessions[0]
    kinds = PreparedValues(
        lambda session_id, kinds: SessionItem.objects.filter(session_id=session_id, kind__in=kinds)
        .order_by('line_num').values_list('line_num'),
        session_id='\0s', kinds=PreparedList(str),
    )
    wanted = [SessionType.SESSION, *(f'kind-{index}' for index in range(80)), 'assistant_message']
    assert kinds(session_id=session.id, kinds=wanted) == list(
        SessionItem.objects.filter(session_id=session.id, kind__in=wanted).order_by('line_num').values_list('line_num'))
    compiled = kinds._local.by_lengths[(128,)]
    params = kinds._params(compiled, kinds._values({'session_id': session.id, 'kinds': wanted})[0])
    assert 'session' in params and 'kind-79' in params
    assert {type(param) for param in params} == {str}
