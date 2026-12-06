"""Claude follows a transcript when its recorded file disappears."""
import asyncio
import shutil
from unittest.mock import AsyncMock, Mock

import orjson
import pytest
import pytest_asyncio
from watchfiles import Change

from tests.statistics_threads import keep_writer_threads
from twicc.core.models import Session
from twicc.core.services import session_rehome
from twicc.providers import db_writer
from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher

pytestmark = [pytest.mark.asyncio, pytest.mark.django_db(transaction=True)]
SIDE = 's/subagents/agent-abc.jsonl'


def append(path, cwd='/srv/a'):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('ab') as stream:
        stream.write(orjson.dumps({'type': 'user', 'cwd': cwd, 'uuid': str(stream.tell()),
                                   'message': {'role': 'user', 'content': 'hello'}}) + b'\n')


@pytest_asyncio.fixture
async def watcher(provider_home, monkeypatch):
    # Every test starts a DB writer: its workers keep their connection and compiled queries.
    keep_writer_threads(monkeypatch)
    instance = ClaudeCodeSessionsWatcher()
    source = instance.projects_dir / 'a/s.jsonl'
    append(source)
    (instance.projects_dir / 'b').mkdir(exist_ok=True)
    db_writer.start_db_writer()
    try:
        await instance.process_path(source)
        assert (await Session.objects.aget(pk='s')).last_line == 1
        yield instance
    finally:
        await session_rehome.wait_rehome_effects()
        instance.stop_watcher()
        await instance._drain_changes()
        await db_writer.stop_db_writer()


async def event(watcher, relative, change=Change.modified):
    watcher._enqueue(watcher.projects_dir / relative, change)
    await watcher._consumer_task


async def assert_root(project, lines=1):
    row = await Session.objects.aget(pk='s')
    assert (row.project_id, row.file_path, row.stale, row.last_line) == (
        project, f'{project}/s.jsonl', False, lines)


def move(watcher, src='a', dst='b'):
    (watcher.projects_dir / src / 's.jsonl').rename(watcher.projects_dir / dst / 's.jsonl')


@pytest.mark.parametrize('order', ['create', 'delete-create', 'create-delete', 'coalesced'])
async def test_moved_transcript(watcher, order):
    move(watcher)
    if order == 'delete-create':
        await event(watcher, 'a/s.jsonl', Change.deleted)
    elif order == 'coalesced':
        watcher._enqueue(watcher.projects_dir / 'a/s.jsonl', Change.deleted)
        watcher._enqueue(watcher.projects_dir / 'a/s.jsonl', Change.modified)
    await event(watcher, 'b/s.jsonl', Change.added)
    if order == 'create-delete':
        await event(watcher, 'a/s.jsonl', Change.deleted)
    await assert_root('b')


async def test_append_after_move(watcher):
    move(watcher)
    await event(watcher, 'b/s.jsonl')
    append(watcher.projects_dir / 'b/s.jsonl')
    await event(watcher, 'b/s.jsonl')
    await event(watcher, 'b/s.jsonl')
    await assert_root('b', 2)


async def test_move_back(watcher):
    move(watcher)
    await event(watcher, 'a/s.jsonl', Change.deleted)
    await event(watcher, 'b/s.jsonl')
    move(watcher, 'b', 'a')
    await event(watcher, 'a/s.jsonl')
    await assert_root('a')


async def test_copy(watcher):
    destination = watcher.projects_dir / 'b/s.jsonl'
    shutil.copyfile(watcher.projects_dir / 'a/s.jsonl', destination)
    append(destination)
    await event(watcher, 'b/s.jsonl')
    await assert_root('a')


async def test_partial_then_grown_copy_drains_without_prefetch(watcher, monkeypatch):
    destination = watcher.projects_dir / 'b/s.jsonl'
    source = (watcher.projects_dir / 'a/s.jsonl').read_bytes()
    destination.write_bytes(source[:10])
    prefetch = AsyncMock()
    monkeypatch.setattr(watcher, '_prefetch_slice_contents', prefetch)

    for size in ('partial', 'grown'):
        if size == 'grown':
            destination.write_bytes(source)
            append(destination)
        result = await watcher._process_change(Change.modified, str(destination), None)
        assert result.disposition == 'drained'
        assert destination not in watcher._replaced_paths
        await assert_root('a')
    await asyncio.wait_for(watcher.process_path(destination), 5)
    prefetch.assert_not_awaited()


async def test_different_line_cwd(watcher):
    append(watcher.projects_dir / 'a/s.jsonl', '/srv/b')
    await event(watcher, 'a/s.jsonl')
    await assert_root('a', 2)


@pytest.mark.parametrize('when', ['together', 'sidecar-first', 'late', 'alone', 'new'])
async def test_sidecar(watcher, when):
    src = watcher.projects_dir / 'a' / SIDE
    dst = watcher.projects_dir / 'b' / SIDE
    append(src)
    if when != 'new':
        await event(watcher, f'a/{SIDE}')
    if when in ('late', 'together', 'sidecar-first'):
        move(watcher)
        if when == 'late':
            await event(watcher, 'b/s.jsonl')
    dst.parent.mkdir(parents=True)
    src.rename(dst)
    if when == 'together':
        await event(watcher, 'b/s.jsonl')
    await event(watcher, f'b/{SIDE}')
    if when == 'sidecar-first':
        await assert_root('a')
        sub = await Session.objects.aget(pk='abc')
        assert (sub.project_id, sub.file_path) == ('a', f'b/{SIDE}')
        await event(watcher, 'b/s.jsonl')
    project = 'b' if when in ('late', 'together', 'sidecar-first') else 'a'
    await assert_root(project)
    sub = await Session.objects.aget(pk='abc')
    assert sub.project_id == project
    assert sub.file_path == f'{"a" if when == "alone" else "b"}/{SIDE}'


async def test_delete(watcher):
    (watcher.projects_dir / 'a/s.jsonl').unlink()
    await event(watcher, 'a/s.jsonl', Change.deleted)
    row = await Session.objects.aget(pk='s')
    assert row.stale and row.project_id == 'a'


async def test_delete_after_failed_move(watcher):
    move(watcher)
    dst = watcher.projects_dir / 'b/s.jsonl'
    dst.write_bytes(b'{}\n')
    await event(watcher, 'b/s.jsonl')
    dst.unlink()
    await event(watcher, 'b/s.jsonl', Change.deleted)
    await assert_root('a')


async def test_effects_after_event(watcher, monkeypatch):
    layer = Mock(group_send=AsyncMock())
    monkeypatch.setattr(session_rehome, 'get_channel_layer', lambda: layer)
    move(watcher)
    await event(watcher, 'b/s.jsonl')
    await session_rehome.wait_rehome_effects()
    assert any(call.args[1]['data']['type'] == 'session_rehomed'
               for call in layer.group_send.await_args_list)


async def test_idle_agent_stop_can_drain_another_path(watcher, monkeypatch):
    from tests.test_agent_hidden_broadcast_gate import _make_agent
    from twicc.agent.registry import get_agent_manager_registry
    from twicc.agent.states import AgentState
    from twicc.core.enums import Provider

    another = watcher.projects_dir / 'b/other.jsonl'
    append(another)

    async def stop(**kwargs):
        await watcher.process_path(another)

    manager = get_agent_manager_registry().get(Provider.CLAUDE_CODE)
    agent = _make_agent('s')
    agent.state = AgentState.USER_TURN
    agent.project_id = 'a'
    agent.is_hybrid = False
    monkeypatch.setitem(manager._agents, 's', agent)
    stop_mock = AsyncMock(side_effect=stop)
    monkeypatch.setattr(agent, 'interrupt_or_kill', stop_mock)
    monkeypatch.setattr(agent, 'note_interrupt_requested', AsyncMock())
    monkeypatch.setattr(manager, '_broadcast_info', AsyncMock())
    monkeypatch.setattr('twicc.agent.base_manager._cancel_auto_resume_on_stop', Mock())
    move(watcher)
    await event(watcher, 'b/s.jsonl')
    append(watcher.projects_dir / 'b/s.jsonl')
    await event(watcher, 'b/s.jsonl')
    await asyncio.wait_for(session_rehome.wait_rehome_effects(), 5)
    await assert_root('b', 2)
    stop_mock.assert_awaited_once()


@pytest.mark.parametrize('original_present', [True, False])
async def test_unproven_sidecar_does_not_append(watcher, original_present):
    original = watcher.projects_dir / 'a' / SIDE
    copy = watcher.projects_dir / 'b' / SIDE
    append(original)
    await event(watcher, f'a/{SIDE}')
    copy.parent.mkdir(parents=True)
    shutil.copyfile(original, copy)
    append(copy)
    if original_present:
        move(watcher)
    else:
        original.unlink()
    await event(watcher, f'b/{SIDE}')
    sub = await Session.objects.aget(pk='abc')
    assert (sub.file_path, sub.last_line) == (f'a/{SIDE}', 1)


@pytest.mark.parametrize("root_state", ["copy", "truncated"])
async def test_unproven_root_cannot_prove_a_child_move(watcher, root_state):
    original = watcher.projects_dir / 'a' / SIDE
    copy = watcher.projects_dir / 'b' / SIDE
    append(original)
    await event(watcher, f'a/{SIDE}')
    if root_state == "copy":
        shutil.copyfile(watcher.projects_dir / 'a/s.jsonl', watcher.projects_dir / 'b/s.jsonl')
    else:
        move(watcher)
        (watcher.projects_dir / 'b/s.jsonl').write_text('{}\n')
    copy.parent.mkdir(parents=True)
    original.rename(copy)
    append(copy)
    await event(watcher, f'b/{SIDE}')
    sub = await Session.objects.aget(pk='abc')
    assert (sub.file_path, sub.last_line) == (f'a/{SIDE}', 1)


@pytest.mark.parametrize("destination_root", ["copy", "moved", "absent", "truncated"])
async def test_new_child_under_foreign_folder_uses_root_proof(watcher, destination_root):
    root = watcher.projects_dir / "b/s.jsonl"
    if destination_root == "copy":
        shutil.copyfile(watcher.projects_dir / "a/s.jsonl", root)
    elif destination_root in ("moved", "truncated"):
        move(watcher)
        if destination_root == "truncated":
            root.write_text("{}\n")
    child = watcher.projects_dir / "b" / SIDE
    append(child)
    await asyncio.wait_for(watcher.process_path(child), 5)
    row = await Session.objects.filter(pk="abc").afirst()
    if destination_root in ("copy", "truncated"):
        assert row is None
    else:
        assert (row.parent_session_id, row.project_id, row.file_path, row.last_line) == ("s", "a", f"b/{SIDE}", 1)
    await assert_root("a")
