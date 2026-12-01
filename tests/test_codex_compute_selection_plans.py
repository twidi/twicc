"""The Codex compute selection runs at each live Codex slice: its reads stay on their indexes.

Every committed Codex source change wakes the coordinator, and a selection that finds nothing
to compute still reads one page of unavailable sessions. Read through the provider index, that
page visits every Codex row of the session table at each slice.
"""

import asyncio

import pytest
from django.db import connection

from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.providers import background_compute_task as background
from twicc.providers.codex import background_compute
from twicc.providers.codex.background_compute import CodexComputeCoordinator

pytestmark = pytest.mark.django_db

COMPUTE_VERSION = 7


def _inline_sync_to_async(function, *args, **kwargs):
    """Run the selection's reads inline, on the test's connection (inside its transaction)."""
    async def call(*call_args, **call_kwargs):
        return function(*call_args, **call_kwargs)
    return call


def _run_inline(coroutine):
    """Drive a coroutine that never suspends, in the test's own context.

    An event loop would give the coroutine its own context, so its own database connection: a second
    connection to the in-memory test database, locked out by the test's transaction.
    """
    try:
        coroutine.send(None)
    except StopIteration as stop:
        return stop.value
    coroutine.close()
    raise AssertionError('the selection suspended')


def test_an_idle_selection_reads_the_unavailable_page_through_its_partial_index(monkeypatch):
    project = Project.objects.create(id='selection-plans')
    Session.objects.bulk_create([
        Session(id=f'{provider}-{index}', project=project, file_path=f'/test/{provider}-{index}',
                provider=provider, mtime=index, compute_version=COMPUTE_VERSION)
        for provider in (Provider.CODEX, Provider.CLAUDE_CODE) for index in range(20)
    ])
    # Another provider's flagged session is not Codex recovery work.
    Session.objects.filter(pk=f'{Provider.CLAUDE_CODE}-3').update(unavailable_reason='rollout_missing')
    monkeypatch.setattr(background_compute, 'sync_to_async', _inline_sync_to_async)
    statements = []

    def capture(execute, sql, params, many, context):
        statements.append((sql, params))
        return execute(sql, params, many, context)

    owner = CodexComputeCoordinator(
        background.ComputeContext(Provider.CODEX, COMPUTE_VERSION, 'unused:factory'), asyncio.Event(),
    )
    with connection.execute_wrapper(capture):
        candidate, recovery_ids, pending, deadline = _run_inline(owner._select_candidate())

    assert (candidate, recovery_ids, pending, deadline) == (None, set(), False, None)
    pages = [(sql, params) for sql, params in statements if '"unavailable_reason" IS NOT NULL' in sql]
    assert len(pages) == 1, statements
    sql, params = pages[0]
    with connection.cursor() as cursor:
        cursor.execute('EXPLAIN QUERY PLAN ' + sql, params)
        plan = ' '.join(str(row[-1]) for row in cursor.fetchall())
    assert 'idx_session_unavailable' in plan, plan


def test_a_repeated_idle_selection_compiles_no_query(monkeypatch):
    """Django rebuilds and compiles a QuerySet at each call: at each slice, that Python costs more than the SQL."""
    from django.db.models.sql.query import Query

    project = Project.objects.create(id='selection-compiles')
    Session.objects.bulk_create([
        Session(id=f'codex-{index}', project=project, file_path=f'/test/codex-{index}', provider=Provider.CODEX,
                mtime=index, compute_version=COMPUTE_VERSION)
        for index in range(5)
    ])
    monkeypatch.setattr(background_compute, 'sync_to_async', _inline_sync_to_async)
    owner = CodexComputeCoordinator(
        background.ComputeContext(Provider.CODEX, COMPUTE_VERSION, 'unused:factory'), asyncio.Event(),
    )
    first = _run_inline(owner._select_candidate())
    compiled = []
    get_compiler = Query.get_compiler

    def counted(query, *args, **kwargs):
        compiled.append(query.model)
        return get_compiler(query, *args, **kwargs)

    monkeypatch.setattr(Query, 'get_compiler', counted)
    statements = []

    def capture(execute, sql, params, many, context):
        statements.append(sql)
        return execute(sql, params, many, context)

    with connection.execute_wrapper(capture):
        again = _run_inline(owner._select_candidate())

    assert first == again == (None, set(), False, None)
    assert compiled == []
    # The same three reads: the unavailable page, the outdated root, the next root deadline.
    assert len(statements) == 3, statements
