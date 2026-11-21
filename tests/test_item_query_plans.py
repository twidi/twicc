"""Item lookups by group head and by message id stay on one session's rows.

TwiCC runs no ``ANALYZE``: without statistics, SQLite can pick the global
``group_head`` index (every session's rows of that head) or read a whole session
prefix through ``(session_id, line_num)``. These tests run the real statements
through ``EXPLAIN QUERY PLAN``.
"""

import pytest
from django.db import connection

from twicc.core.enums import ItemDisplayLevel
from twicc.core.models import Project, Session, SessionItem
from twicc.core.session_queries import message_items
from twicc.providers.compute_base import BaseSessionCompute

pytestmark = pytest.mark.django_db

GROUP_HEAD_INDEX = 'core_sessionitem_group_head'
MESSAGE_ID_INDEX = 'core_sessionitem_message_id'


def _session(session_id, items):
    project, _ = Project.objects.get_or_create(id='plan-project')
    session = Session.objects.create(id=session_id, project=project, provider='claude_code', file_path=f'/plans/{session_id}')
    SessionItem.objects.bulk_create([SessionItem(session=session, content='', **fields) for fields in items])
    return session


def _plans(run, marker):
    """Run ``run`` and return the query plan of each statement whose SQL contains ``marker``."""
    statements = []

    def capture(execute, sql, params, many, context):
        if marker in sql:
            statements.append((sql, params))
        return execute(sql, params, many, context)

    with connection.execute_wrapper(capture):
        result = run()
    plans = []
    for sql, params in statements:
        with connection.cursor() as cursor:
            cursor.execute('EXPLAIN QUERY PLAN ' + sql, params)
            plans.append([row[3] for row in cursor.fetchall()])
    return result, plans


def test_extending_a_group_reads_only_its_session_rows():
    always, collapsible = ItemDisplayLevel.ALWAYS, ItemDisplayLevel.COLLAPSIBLE
    # The ALWAYS item whose suffix opened the group is not a member: it carries no group head.
    session = _session('plan-group', [
        {'line_num': 5, 'display_level': always},
        {'line_num': 6, 'display_level': collapsible, 'group_head': 5, 'group_tail': 6},
        {'line_num': 7, 'display_level': collapsible, 'group_head': 5, 'group_tail': 6},
    ])
    # Another session with the same head must stay untouched.
    other = _session('plan-group-other', [{'line_num': 6, 'display_level': collapsible, 'group_head': 5}])

    modified, plans = _plans(lambda: BaseSessionCompute._extend_open_group(session.id, 5, 8), 'group_head')

    assert modified == {5, 6, 7}
    assert set(SessionItem.objects.filter(session=session).values_list('line_num', 'group_tail')) == {
        (5, 8), (6, 8), (7, 8),
    }
    assert SessionItem.objects.get(session=other).group_tail is None
    assert len(plans) == 2  # the member read and the member update
    for plan in plans:
        assert not any(GROUP_HEAD_INDEX in step for step in plan), plan
        assert any('session_id=? AND line_num>?' in step for step in plan), plan


def test_extending_a_group_without_an_always_starter_leaves_the_head_out():
    collapsible = ItemDisplayLevel.COLLAPSIBLE
    session = _session('plan-group-plain', [
        {'line_num': 5, 'display_level': collapsible, 'group_head': 5, 'group_tail': 5},
        {'line_num': 6, 'display_level': collapsible, 'group_head': 5, 'group_tail': 5},
    ])
    assert BaseSessionCompute._extend_open_group(session.id, 5, 7) == {5, 6}
    assert BaseSessionCompute._extend_open_group(session.id, 9, 10) == set()


def test_message_items_read_only_the_message_rows():
    session = _session('plan-message', [
        {'line_num': 1, 'message_id': 'msg-a'},
        {'line_num': 2, 'message_id': 'msg-b'},
        {'line_num': 3, 'message_id': 'msg-a'},
        {'line_num': 4, 'message_id': 'msg-a'},
    ])
    _session('plan-message-other', [{'line_num': 3, 'message_id': 'msg-a'}])

    def lines(query, order='line_num'):
        return list(query.order_by(order).values_list('line_num', flat=True))

    assert lines(message_items(session.id, 'msg-a')) == [1, 3, 4]
    assert lines(message_items(session.id, 'msg-a', below=4)) == [1, 3]
    assert lines(message_items(session.id, 'msg-a', through=3)) == [1, 3]
    assert lines(message_items(session.id, 'msg-missing')) == []
    assert not message_items(session.id, 'msg-a', below=1).exists()

    for run in (
        lambda: lines(message_items(session.id, 'msg-a', below=4)),
        lambda: lines(message_items(session.id, 'msg-a', through=3), order='pk'),
        lambda: message_items(session.id, 'msg-a', below=4).filter(context_usage__isnull=False).exists(),
    ):
        _, plans = _plans(run, 'core_sessionitem')
        assert len(plans) == 1, plans  # one bounded statement
        assert any(MESSAGE_ID_INDEX in step for step in plans[0]), plans
        assert not any('SCAN' in step for step in plans[0]), plans


def test_saved_input_origins_read_only_the_session_turn_boundaries():
    from twicc.core.models import TimelineEvent
    from twicc.core.services.session_timeline import record_event_sync
    from twicc.core.services.timeline_messages import _saved_input_origins

    session = _session('plan-origins', [])
    other = _session('plan-origins-other', [])
    for owner, number in ((session, 1), (other, 2), (session, 3)):
        record_event_sync('turn.started', session_id=owner.id, actor='agent', provider='claude_code',
                          data={'message_refs': [], 'input_origins': [{'number': number}]})
    record_event_sync('turn.started', session_id=session.id, actor='agent', provider='codex',
                      data={'message_refs': [], 'input_origins': [{'number': 4}]})
    assert TimelineEvent.objects.filter(provider='claude_code').count() == 3
    origins, plans = _plans(lambda: _saved_input_origins(session), 'input_origins')
    # The session's own boundaries, of its own provider, in recording order.
    assert origins == [{'number': 1}, {'number': 3}]
    # Never the provider index: it walks every session's events of that provider.
    assert plans and all('idx_timeline_provider' not in step for plan in plans for step in plan), plans
    assert any('idx_timeline_session' in step for plan in plans for step in plan), plans
