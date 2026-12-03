"""A watcher event reads its session once before the DB write lock, then once under it."""

import asyncio
from unittest.mock import AsyncMock

import orjson
import pytest

from twicc.providers import sessions_watcher as base
from twicc.providers.codex import sessions_watcher as module
from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

SID = '00000000-0000-4000-8000-000000000041'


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
def test_a_codex_append_reads_its_session_once_before_the_lock(provider_home, monkeypatch):
    from twicc.core.models import Project, Session

    watcher = CodexSessionsWatcher()
    path = watcher.projects_dir / '2026/rollout-reads.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(records(1))
    Session.objects.create(
        id=SID, project=Project.objects.create(id='p'), provider='codex',
        file_path=str(path.relative_to(watcher.projects_dir)),
        compute_version=watcher.get_compute().compute_version,
    )
    monkeypatch.setattr(base, 'broadcast_message', AsyncMock())
    monkeypatch.setattr(module, 'request_rebuild', lambda sid: pytest.fail('unexpected rebuild'))
    reads = []
    original = base.get_session_by_id

    async def counted(session_id):
        reads.append(session_id)
        return await original(session_id)

    monkeypatch.setattr(base, 'get_session_by_id', counted)
    monkeypatch.setattr(module, 'get_session_by_id', counted)

    async def run():
        from twicc.providers import db_writer

        db_writer.start_db_writer()
        try:
            await asyncio.wait_for(watcher.process_path(path), 5)
            await settle(watcher)
            reads.clear()
            path.write_bytes(records(2))
            await asyncio.wait_for(watcher.process_path(path), 5)
            await settle(watcher)
        finally:
            watcher.stop_watcher()
            await watcher._drain_changes()
            await db_writer.stop_db_writer()
    asyncio.run(run())

    assert Session.objects.get(id=SID).last_line == 3
    # The rewrite check's read serves the checks before the lock. The slice reads it again under the
    # lock, inside its one hop to the writer's worker (``_locked_slice``), not through this helper.
    assert reads == [SID]


@pytest.mark.django_db(transaction=True)
def test_a_codex_source_repair_is_followed_by_a_fresh_session_read(provider_home, monkeypatch):
    """The association repair rewrites the session row: the checks before the lock never see the older read."""
    from pathlib import Path

    import zstandard

    from twicc.core.models import Project, Session
    from twicc.providers import db_writer

    watcher = CodexSessionsWatcher()
    path = watcher.projects_dir / '2026/rollout-repair.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(records(1))
    Session.objects.create(
        id=SID, project=Project.objects.create(id='p'), provider='codex',
        file_path=str(path.relative_to(watcher.projects_dir)),
        compute_version=watcher.get_compute().compute_version,
    )
    monkeypatch.setattr(base, 'broadcast_message', AsyncMock())
    monkeypatch.setattr(module, 'request_rebuild', lambda sid: pytest.fail('unexpected rebuild'))
    seen = []
    original = CodexSessionsWatcher._existing_session

    async def recorded(self, changed, parsed):
        session = await original(self, changed, parsed)
        seen.append(session.file_path if session is not None else None)
        return session

    monkeypatch.setattr(CodexSessionsWatcher, '_existing_session', recorded)

    async def run():
        db_writer.start_db_writer()
        try:
            await watcher.process_path(path)
            await settle(watcher)
            compressed = Path(str(path) + '.zst')
            compressed.write_bytes(zstandard.ZstdCompressor().compress(path.read_bytes()))
            path.unlink()
            seen.clear()
            await asyncio.wait_for(watcher.process_path(compressed), 5)
            await settle(watcher)
        finally:
            watcher.stop_watcher()
            await watcher._drain_changes()
            await db_writer.stop_db_writer()
    asyncio.run(run())

    repaired = Session.objects.get(id=SID).file_path
    assert repaired.endswith('.zst')
    assert seen and all(file_path == repaired for file_path in seen)
    assert not watcher._checked_sessions


@pytest.mark.django_db(transaction=True)
def test_a_deferred_codex_event_keeps_no_session_read(provider_home, monkeypatch):
    """A rewrite defers the event before the shared checks: its read never serves a later event."""
    from twicc.core.models import Project, Session
    from twicc.providers import db_writer

    watcher = CodexSessionsWatcher()
    path = watcher.projects_dir / '2026/rollout-rewritten.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(records(1))
    Session.objects.create(
        id=SID, project=Project.objects.create(id='p'), provider='codex',
        file_path=str(path.relative_to(watcher.projects_dir)), last_offset=len(records(3)),
        compute_version=watcher.get_compute().compute_version,
    )
    rebuilds = []
    monkeypatch.setattr(module, 'request_rebuild', rebuilds.append)
    monkeypatch.setattr(module, 'submit_async_job', AsyncMock(return_value=True))
    parsed = asyncio.run(watcher.parse_session_file(path))

    async def run():
        db_writer.start_db_writer()
        try:
            return await watcher._process_parsed_session_change(path, parsed, base.Change.modified, None)
        finally:
            await db_writer.stop_db_writer()
    result = asyncio.run(run())

    assert result.disposition == 'deferred'
    assert rebuilds == [SID]
    assert not watcher._checked_sessions and not watcher._checked_sizes


class _PreLockSteps:
    """The steps of one change before its slice takes the DB write lock, in order.

    ``session`` is a session read, ``stat`` a ``stat()`` of the source on the change's own thread,
    ``stat@executor`` one in the default executor (a thread hop), ``prefetch`` the content prefetch.
    Recording stops when the slice asks for the lock.
    """

    def __init__(self, monkeypatch, source, *modules):
        import threading
        from pathlib import Path

        self.steps = []
        self.prefetch_sizes = []
        self.armed = False
        original_stat = Path.stat

        def stat(path, *args, **kwargs):
            if self.armed and path == source:
                executor = threading.current_thread().name.startswith('asyncio_')
                self.steps.append('stat@executor' if executor else 'stat')
            return original_stat(path, *args, **kwargs)

        monkeypatch.setattr(Path, 'stat', stat)
        original_read = base.get_session_by_id

        async def read(session_id):
            if self.armed:
                self.steps.append('session')
            return await original_read(session_id)

        for module_ in (base, *modules):
            monkeypatch.setattr(module_, 'get_session_by_id', read)
        original_prefetch = base.BaseSessionsWatcher._prefetch_slice_contents

        async def prefetch(watcher, session, path, read_path, size):
            if self.armed:
                self.steps.append('prefetch')
                self.prefetch_sizes.append(size)
            return await original_prefetch(watcher, session, path, read_path, size)

        monkeypatch.setattr(base.BaseSessionsWatcher, '_prefetch_slice_contents', prefetch)
        original_lock = base.run_under_db_write_lock

        async def lock(factory, **kwargs):
            if kwargs.get('content_activity'):
                self.armed = False
            return await original_lock(factory, **kwargs)

        monkeypatch.setattr(base, 'run_under_db_write_lock', lock)


def _append_through_the_watcher(watcher, path, steps, first, appended):
    """Sync ``first`` through the real watcher, then record the steps of the change of the append."""
    from twicc.providers import db_writer

    async def run():
        db_writer.start_db_writer()
        try:
            path.write_bytes(first)
            await asyncio.wait_for(watcher.process_path(path), 5)
            await settle(watcher)
            path.write_bytes(first + appended)
            steps.armed = True
            await asyncio.wait_for(watcher.process_path(path), 5)
            await settle(watcher)
        finally:
            steps.armed = False
            watcher.stop_watcher()
            await watcher._drain_changes()
            await db_writer.stop_db_writer()
    asyncio.run(run())


@pytest.mark.django_db(transaction=True)
def test_a_codex_append_reuses_the_size_its_rewrite_check_read(provider_home, monkeypatch):
    """No second stat (an executor hop) before the lock: the rewrite check's size, read after the
    same session read, serves the truncation check and the prefetch."""
    from twicc import search
    from twicc.core.models import Project, Session

    monkeypatch.setattr(search, 'is_initialized', lambda: False)
    watcher = CodexSessionsWatcher()
    path = watcher.projects_dir / '2026/rollout-size.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    Session.objects.create(
        id=SID, project=Project.objects.create(id='p'), provider='codex',
        file_path=str(path.relative_to(watcher.projects_dir)),
        compute_version=watcher.get_compute().compute_version,
    )
    monkeypatch.setattr(base, 'broadcast_message', AsyncMock())
    monkeypatch.setattr(module, 'request_rebuild', lambda sid: pytest.fail('unexpected rebuild'))
    steps = _PreLockSteps(monkeypatch, path, module)

    _append_through_the_watcher(watcher, path, steps, records(1), records(2)[len(records(1)):])

    assert Session.objects.get(id=SID).last_line == 3
    # The first stat is the identity read's ``exists()``, inside its own hop (``extract_session_meta``).
    # After the session read: the rewrite check's stat only, no second one in the executor.
    assert steps.steps == ['stat@executor', 'session', 'stat', 'prefetch']
    # The prefetch bound is the size of the source at the change: the whole file, as a new stat reads it.
    assert steps.prefetch_sizes == [len(records(2))]
    assert not watcher._checked_sessions and not watcher._checked_sizes


@pytest.mark.django_db(transaction=True)
def test_a_claude_append_keeps_its_own_size_read(provider_home, monkeypatch):
    """Claude has no earlier size read after its session read: its one stat hop stays."""
    from twicc import search
    from twicc.core.enums import Provider
    from twicc.core.models import Project, Session
    from twicc.providers.claude_code import sessions_watcher as claude_module
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher

    monkeypatch.setattr(search, 'is_initialized', lambda: False)
    watcher = ClaudeCodeSessionsWatcher()
    path = watcher.projects_dir / '-tmp-size' / 'size.jsonl'
    path.parent.mkdir(parents=True)
    Session.objects.create(
        id='size', project=Project.objects.create(id='-tmp-size', directory='/tmp/size'),
        provider=Provider.CLAUDE_CODE, compute_version=watcher.get_compute().compute_version,
        title='Known', title_origin='user',
    )
    monkeypatch.setattr(base, 'broadcast_message', AsyncMock())

    def line(uuid, text):
        return orjson.dumps({'type': 'user', 'uuid': uuid, 'timestamp': '2026-10-04T12:00:00Z', 'cwd': '/tmp/size',
                             'message': {'role': 'user', 'content': text}}) + b'\n'

    steps = _PreLockSteps(monkeypatch, path, claude_module)

    _append_through_the_watcher(watcher, path, steps, line('u1', 'First'), line('u2', 'Second'))

    assert Session.objects.get(id='size').last_line == 2
    assert steps.steps == ['session', 'stat@executor', 'prefetch']
    assert steps.prefetch_sizes == [len(line('u1', 'First') + line('u2', 'Second'))]


def test_a_codex_size_serves_only_its_own_session_read_and_file(tmp_path):
    """A fresh session read (after a repair) or another read path never takes the rewrite check's size."""
    from types import SimpleNamespace

    watcher = CodexSessionsWatcher()
    path, other = tmp_path / 'rollout.jsonl', tmp_path / 'prepared.jsonl'
    read, fresh = SimpleNamespace(), SimpleNamespace()
    for session, stat_path in ((fresh, path), (read, other)):
        watcher._checked_sizes[path] = module._CheckedSize(read, path, 42)
        assert watcher._source_size_read_with(path, session, stat_path) is None
        assert path not in watcher._checked_sizes
    watcher._checked_sizes[path] = module._CheckedSize(read, path, 42)
    assert watcher._source_size_read_with(path, read, path) == 42
    # Taken once: a later event of the same path reads its own size.
    assert watcher._source_size_read_with(path, read, path) is None
