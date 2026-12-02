"""Before the DB write lock, a change of a known session looks up the digests its slice will store.

The slice's own digest lookup (``intern_contents``) then finds the index pages in the OS cache
instead of waiting for the storage under the lock. Pure performance: the lookup result is
discarded, and a failed prefetch changes nothing.
"""

import asyncio
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from asgiref.sync import sync_to_async
from watchfiles import Change

from twicc import search
from twicc.core.content_storage import references
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionItem, SessionItemContent, SessionType
from twicc.providers import db_writer
from twicc.providers.sessions_watcher import ParsedSessionFile
from tests.db_write_helpers import run_with_writer

pytestmark = pytest.mark.django_db(transaction=True)

CODEX_ID = "00000000-0000-4000-8000-000000000078"


def _digest(text):
    return hashlib.sha256(text.encode()).digest()


def _stored_original_digests(session_id, lines):
    ids = SessionItem.objects.filter(session_id=session_id, line_num__in=lines).values_list(
        "original_content_id", flat=True)
    return {bytes(digest) for digest in SessionItemContent.objects.filter(id__in=ids).values_list("sha256", flat=True)}


class Prefetches:
    """Records each prefetch (its texts, and whether the DB writer lock was held) and the lock grants."""

    def __init__(self, monkeypatch, *, fail=False):
        self.texts = []
        self.under_lock = []
        original = references.prefetch_content_ids

        def recorded(texts):
            texts = list(texts)
            self.texts.append(texts)
            if fail:
                raise RuntimeError("prefetch failed")
            original(texts)

        monkeypatch.setattr(references, "prefetch_content_ids", recorded)


def _channel():
    return SimpleNamespace(group_send=AsyncMock())


def _claude_case(provider_home):
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher

    path = provider_home.claude / "projects" / "-tmp-prefetch" / "prefetch.jsonl"
    path.parent.mkdir(parents=True)
    first = orjson.dumps({"type": "user", "uuid": "u1", "timestamp": "2026-10-04T12:00:00Z", "cwd": "/tmp/prefetch",
                          "message": {"role": "user", "content": "First"}})
    path.write_bytes(first + b"\n")
    watcher = ClaudeCodeSessionsWatcher()
    project = Project.objects.create(id="-tmp-prefetch", directory="/tmp/prefetch")
    Session.objects.create(id="prefetch", project=project, provider=Provider.CLAUDE_CODE,
                           compute_version=watcher.get_compute().compute_version, title="Known", title_origin="user")
    parsed = ParsedSessionFile(project.id, "prefetch", SessionType.SESSION, str(path))
    appended = [
        # Surrounding blanks: the stored text is stripped.
        b"   " + orjson.dumps({"type": "assistant", "uuid": "a1", "timestamp": "2026-10-04T12:00:01Z", "message": {
            "id": "m1", "role": "assistant", "model": "claude-sonnet-4-5",
            "content": [{"type": "text", "text": "Second"}]}}) + b"  \n",
        b"\n",  # a blank line stores nothing
        orjson.dumps({"type": "user", "uuid": "u2", "timestamp": "2026-10-04T12:00:02Z",
                      "message": {"role": "user", "content": "<twicc:context>\nk: v\n</twicc:context>\nThird"}}) + b"\n",
    ]
    return SimpleNamespace(watcher=watcher, path=path, parsed=parsed, session_id="prefetch", appended=appended)


def _codex_case(provider_home):
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

    path = provider_home.codex / "sessions" / "2026" / "10" / "04" / f"rollout-{CODEX_ID}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(orjson.dumps({"type": "session_meta", "payload": {
        "id": CODEX_ID, "cwd": "/tmp/codex-prefetch", "source": "cli"}}) + b"\n")
    watcher = CodexSessionsWatcher()
    parsed = asyncio.run(watcher.parse_session_file(path))
    Project.objects.create(id=parsed.project_id, directory="/tmp/codex-prefetch")
    appended = [
        orjson.dumps({"type": "event_msg", "timestamp": "2026-10-04T12:00:00Z", "payload": {
            "type": "item_completed", "thread_id": CODEX_ID, "turn_id": "t1",
            "item": {"id": "u1", "type": "UserMessage", "content": [{"type": "text", "text": "Work"}]}}}) + b"\n",
        # Stored without its history copy: the prefetch must look up the stored text, not the line.
        orjson.dumps({"timestamp": "2026-10-04T12:00:01Z", "type": "compacted", "payload": {
            "message": "", "replacement_history": [{"type": "message", "role": "user", "content": []}]}}) + b"\n",
    ]
    return SimpleNamespace(watcher=watcher, path=path, parsed=parsed, session_id=CODEX_ID, appended=appended)


def _first_then_append(case):
    """Sync the file as it is (the session row is then known), append the case's lines, sync again."""
    async def scenario():
        await case.watcher._process_parsed_session_change(case.path, case.parsed, Change.modified, _channel())
        with case.path.open("ab") as handle:
            handle.writelines(case.appended)
        case.before = (await sync_to_async(Session.objects.get)(id=case.session_id)).last_line
        await case.watcher._process_parsed_session_change(case.path, case.parsed, Change.modified, _channel())

    run_with_writer(scenario)
    case.after = Session.objects.get(id=case.session_id).last_line
    return case


@pytest.mark.parametrize("make_case", [_claude_case, _codex_case], ids=["claude", "codex"])
def test_the_prefetch_looks_up_the_source_texts_the_slice_stores(provider_home, monkeypatch, make_case):
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    case = make_case(provider_home)
    prefetches = Prefetches(monkeypatch)
    _first_then_append(case)
    assert case.after > case.before
    new_lines = range(case.before + 1, case.after + 1)
    # The last prefetch ran for the appended lines: exactly the digests of their stored originals.
    assert {_digest(text) for text in prefetches.texts[-1]} == _stored_original_digests(case.session_id, new_lines)


def test_the_prefetch_runs_outside_the_db_write_lock(provider_home, monkeypatch):
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    case = _claude_case(provider_home)
    held = []
    original = references.prefetch_content_ids

    def recorded(texts):
        held.append(db_writer._db_write_lock_lease.get() is not None)
        original(texts)

    monkeypatch.setattr(references, "prefetch_content_ids", recorded)
    _first_then_append(case)
    # The session row exists before both changes: each one prefetches.
    assert held == [False, False]


def test_a_failed_prefetch_changes_nothing(provider_home, monkeypatch):
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    case = _claude_case(provider_home)
    prefetches = Prefetches(monkeypatch, fail=True)
    _first_then_append(case)
    assert len(prefetches.texts) == 2
    assert case.after == case.before + 2
    assert list(SessionItem.objects.filter(session_id=case.session_id).values_list("line_num", flat=True)
                .order_by("line_num")) == [1, 2, 3]


def test_the_prefetch_reads_what_the_slice_will_read_and_writes_nothing(tmp_path):
    """Bounded like the slice, from the stored offset; stripped; blank lines skipped; nothing written."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from twicc.providers.sessions_watcher import _prefetch_new_line_digests

    path = tmp_path / "source.jsonl"
    head = b'{"old": 1}\n'
    path.write_bytes(head + b'  {"a": 1}  \n\n{"b": 2}\n{"c": 3}\n{"partial"')
    with CaptureQueriesContext(connection) as queries:
        assert _prefetch_new_line_digests(Provider.CLAUDE_CODE, path, len(head), None, 2) == 2
    assert len(queries.captured_queries) == 1
    statement = queries.captured_queries[0]["sql"]
    assert statement.startswith("SELECT") and "core_sessionitemcontent" in statement
    with CaptureQueriesContext(connection) as queries:
        assert _prefetch_new_line_digests(Provider.CLAUDE_CODE, path, path.stat().st_size, None, 2) == 0
    assert queries.captured_queries == []


def test_an_unchanged_source_prefetches_nothing(provider_home, monkeypatch):
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    case = _claude_case(provider_home)
    prefetches = Prefetches(monkeypatch)
    _first_then_append(case)
    before = len(prefetches.texts)

    async def again():
        await case.watcher._process_parsed_session_change(case.path, case.parsed, Change.modified, _channel())

    run_with_writer(again)
    assert len(prefetches.texts) == before


def test_a_backlog_above_the_limit_is_not_prefetched(tmp_path, monkeypatch):
    """Its cost grows with the bytes (read, decode, hash), its gain does not: a huge append is left to the slice."""
    from twicc.providers import sessions_watcher as module

    path = tmp_path / "source.jsonl"
    line = orjson.dumps({"text": "x" * (module.PREFETCH_MAX_BYTES - 20)}) + b"\n"
    path.write_bytes(line)
    assert len(line) <= module.PREFETCH_MAX_BYTES
    opened = []
    original = module.read_live_slice
    monkeypatch.setattr(module, "read_live_slice", lambda *args, **kwargs: opened.append(1) or original(*args, **kwargs))
    assert module._prefetch_new_line_digests(Provider.CLAUDE_CODE, path, 0, None, 500) == 1
    path.write_bytes(line + line)
    assert module._prefetch_new_line_digests(Provider.CLAUDE_CODE, path, 0, None, 500) == 0
    # The size the caller already read decides, without another stat.
    assert module._prefetch_new_line_digests(Provider.CLAUDE_CODE, path, len(line), len(line) * 2, 500) == 1
    assert module._prefetch_new_line_digests(Provider.CLAUDE_CODE, path, 0, len(line) * 2, 500) == 0
    assert opened == [1, 1]


def test_a_large_append_skips_the_prefetch_call(provider_home, monkeypatch):
    from twicc.providers import sessions_watcher as module

    monkeypatch.setattr(search, "is_initialized", lambda: False)
    monkeypatch.setattr(module, "PREFETCH_MAX_BYTES", 64)
    case = _claude_case(provider_home)
    calls = []
    original = module._prefetch_new_line_digests

    def recorded(provider, path, offset, size, line_limit):
        calls.append(size)
        return original(provider, path, offset, size, line_limit)

    monkeypatch.setattr(module, "_prefetch_new_line_digests", recorded)
    _first_then_append(case)
    # The first change (offset 0: no size read yet) calls it, and it skips the long first line itself.
    # The append (its size known, above the limit) does not even call it.
    assert calls == [None]
    assert case.after == case.before + 2
