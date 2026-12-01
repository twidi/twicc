"""The point reads of every watcher event run prepared statements: the same rows, no QuerySet compiled again.

Each file change reads its session (up to three times), its project and, for a subagent, its root
on the session-change consumer lane. Django builds and compiles each of these QuerySets again at
every call: about 0.5 to 0.9 ms of Python per read, for a statement SQLite runs in a few tens of µs.
"""

import asyncio
from datetime import timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

import orjson
import pytest
from django.db import connection
from django.db.models.sql.query import Query
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from twicc.core.models import Project, Session, SessionType
from twicc.projects import register_project_db_only
from twicc.providers import sessions_watcher as base
from twicc.providers.subagent_roots import resolve_flat_parent_id

NOW = timezone.now().replace(microsecond=123456)


def make_session(session_id, project_id='point-project', **fields):
    project, _ = Project.objects.get_or_create(id=project_id)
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


def assert_same_instance(found, expected):
    assert type(found) is type(expected)
    for field in type(expected)._meta.concrete_fields:
        value = getattr(found, field.attname)
        assert value == getattr(expected, field.attname), field.name
        assert type(value) is type(getattr(expected, field.attname)), field.name
    assert (found._state.db, found._state.adding) == (expected._state.db, expected._state.adding)
    assert found.get_deferred_fields() == set()


def statements(call):
    with CaptureQueriesContext(connection) as captured:
        result = call()
    return result, [query['sql'] for query in captured.captured_queries]


def compiles(monkeypatch):
    compiled = []
    get_compiler = Query.get_compiler

    def counted(query, *args, **kwargs):
        compiled.append(query.model.__name__ if query.model else None)
        return get_compiler(query, *args, **kwargs)

    monkeypatch.setattr(Query, 'get_compiler', counted)
    return compiled


@pytest.mark.django_db
def test_the_watcher_session_read_is_the_orm_get():
    make_session('s1', **varied_fields())
    found, sql = statements(lambda: base.get_session_by_id.func('s1'))
    expected, expected_sql = statements(lambda: Session.objects.get(id='s1'))
    assert_same_instance(found, expected)
    assert sql == expected_sql
    assert base.get_session_by_id.func('gone') is None
    # A key of another type is left to Django, which converts it (or finds nothing for ``None``).
    make_session('123')
    assert base.get_session_by_id.func(123).id == '123'
    assert base.get_session_by_id.func(None) is None


@pytest.mark.django_db
def test_the_watcher_project_reads_are_the_orm_ones():
    Project.objects.create(id='p1', directory='/tmp/p1', name='Name', sessions_count=3, mtime=12.5)
    found, sql = statements(lambda: base.get_project_by_id.func('p1'))
    expected, expected_sql = statements(lambda: Project.objects.get(id='p1'))
    assert_same_instance(found, expected)
    assert sql == expected_sql
    assert base.get_project_by_id.func('gone') is None

    Project.objects.filter(id='p1').update(name='Renamed', sessions_count=4)
    refreshed = base.refresh_project.func(found)
    assert refreshed is found
    assert_same_instance(found, Project.objects.get(id='p1'))


@pytest.mark.django_db
def test_registering_a_known_project_is_the_orm_get_or_create():
    Project.objects.create(id='known', directory='/tmp/known', name='Known', mtime=3.5)
    (project, created, adopted), sql = statements(lambda: register_project_db_only('known'))
    (expected, expected_created), expected_sql = statements(
        lambda: Project.objects.get_or_create(id='known', defaults={}))
    assert (created, adopted) == (expected_created, False) == (False, False)
    assert_same_instance(project, expected)
    assert sql == expected_sql

    # An unknown project is still created, with its defaults.
    project, created, adopted = register_project_db_only('fresh', name='Fresh')
    assert (created, adopted) == (True, False)
    assert Project.objects.get(id='fresh').name == 'Fresh'
    # A known project without a directory still adopts the given one.
    Project.objects.create(id='bare')
    project, created, adopted = register_project_db_only('bare', directory='/tmp/bare')
    assert (created, adopted, project.directory) == (False, True, '/tmp/bare')


@pytest.mark.django_db
def test_the_flat_root_read_is_the_orm_one():
    make_session('root')
    make_session('child', type=SessionType.SUBAGENT, parent_session_id='root')
    make_session('orphan', type=SessionType.SUBAGENT)
    found, sql = statements(lambda: resolve_flat_parent_id('child'))
    expected, expected_sql = statements(
        lambda: Session.objects.filter(id='child').values('parent_session_id', 'type').first())
    assert found == 'root'
    assert sql[0] == expected_sql[0]
    assert resolve_flat_parent_id('root') == 'root'
    assert resolve_flat_parent_id('orphan') is None
    assert resolve_flat_parent_id('gone') is None
    assert resolve_flat_parent_id(None) is None
    assert resolve_flat_parent_id('x', parent_of={'x': None}) == 'x'


@pytest.mark.django_db
def test_repeated_watcher_point_reads_compile_no_query(monkeypatch):
    """The second event of a session reads it again: Django must not build and compile the reads again."""
    make_session('root', project_id='known')
    make_session('child', project_id='known', type=SessionType.SUBAGENT, parent_session_id='root')

    def reads():
        assert base.get_session_by_id.func('child').id == 'child'
        assert base.get_session_by_id.func('gone') is None
        project = base.get_project_by_id.func('known')
        base.refresh_project.func(project)
        assert register_project_db_only('known')[1:] == (False, False)
        assert resolve_flat_parent_id('child') == 'root'

    reads()
    compiled = compiles(monkeypatch)
    reads()
    assert compiled == []


SID = '00000000-0000-4000-8000-000000000051'


def records(count):
    return b''.join(orjson.dumps(value) + b'\n' for value in [
        {'type': 'session_meta', 'payload': {'id': SID, 'cwd': '/tmp/p', 'history_mode': 'paginated'}},
        *[{'type': 'event_msg', 'payload': {'type': 'user_message', 'message': f'message {n}'}} for n in range(count)],
    ])


async def settle(watcher):
    for _ in range(1000):
        task = watcher._consumer_task
        if task:
            await asyncio.wait_for(asyncio.shield(task), 5)
        if not getattr(watcher, '_preparations', {}) and watcher._queue.idle:
            return
        await asyncio.sleep(.001)
    raise AssertionError('watcher did not settle')


@pytest.mark.django_db(transaction=True)
def test_a_codex_append_compiles_no_point_read(provider_home, monkeypatch):
    """A watcher append reads its session three times and its project once: none of them compiles again."""
    import sys

    from twicc.providers import db_writer
    from twicc.providers.codex import sessions_watcher as module
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

    watcher = CodexSessionsWatcher()
    path = watcher.projects_dir / '2026/rollout-point-reads.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(records(1))
    Session.objects.create(
        id=SID, project=Project.objects.create(id='p'), provider='codex',
        file_path=str(path.relative_to(watcher.projects_dir)),
        compute_version=watcher.get_compute().compute_version,
    )
    monkeypatch.setattr(base, 'broadcast_message', AsyncMock())
    monkeypatch.setattr(module, 'request_rebuild', lambda sid: pytest.fail('unexpected rebuild'))
    point_reads = {'get_session_by_id', 'get_project_by_id', 'refresh_project', 'register_project_db_only',
                   'resolve_flat_parent_id'}
    compiled = []
    get_compiler = Query.get_compiler

    def counted(query, *args, **kwargs):
        frame = sys._getframe(1)
        while frame is not None:
            if frame.f_code.co_name in point_reads:
                compiled.append(frame.f_code.co_name)
                break
            frame = frame.f_back
        return get_compiler(query, *args, **kwargs)

    async def run():
        db_writer.start_db_writer()
        try:
            await asyncio.wait_for(watcher.process_path(path), 5)
            await settle(watcher)
            path.write_bytes(records(2))
            await asyncio.wait_for(watcher.process_path(path), 5)
            await settle(watcher)
            monkeypatch.setattr(Query, 'get_compiler', counted)
            path.write_bytes(records(3))
            await asyncio.wait_for(watcher.process_path(path), 5)
            await settle(watcher)
        finally:
            monkeypatch.setattr(Query, 'get_compiler', get_compiler)
            watcher.stop_watcher()
            await watcher._drain_changes()
            await db_writer.stop_db_writer()
    asyncio.run(run())

    assert Session.objects.get(id=SID).last_line == 4
    assert compiled == []


@pytest.mark.django_db(transaction=True)
def test_the_broadcast_payload_reads_compile_no_query_and_send_the_same_frames(monkeypatch):
    """Each compute result and statistics batch broadcasts its sessions and projects after a point read."""
    from twicc.core.serializers import serialize_project, serialize_session
    from twicc.providers import db_writer

    sent = []

    class Layer:
        async def group_send(self, group, message):
            sent.append(message['data'])

    monkeypatch.setattr(db_writer, 'get_channel_layer', Layer)
    make_session('shown', project_id='shown-project', user_message_count=2)
    make_session('hidden', project_id='shown-project', user_message_count=2, hidden=True)

    async def broadcasts():
        for session_id in ('shown', 'hidden', 'gone'):
            await db_writer.broadcast_session_updated(session_id)
        for project_id in ('shown-project', 'gone'):
            await db_writer._broadcast_project_updated(project_id)

    asyncio.run(broadcasts())
    assert sent == [
        {'type': 'session_updated', 'session': serialize_session(Session.objects.get(id='shown'))},
        {'type': 'project_updated', 'project': serialize_project(Project.objects.get(id='shown-project'))},
    ]
    compiled = compiles(monkeypatch)
    sent.clear()
    asyncio.run(broadcasts())
    assert [frame['type'] for frame in sent] == ['session_updated', 'project_updated']
    assert [model for model in compiled if model in ('Session', 'Project')] == []
