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
    assert not watcher._checked_sessions
