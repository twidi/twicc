"""Shared watch: one Rust watcher for every declared directory, awatch semantics per subscriber."""

import asyncio
import threading

import pytest
from watchfiles import Change

from twicc import shared_file_watch as module
from twicc.shared_file_watch import start_shared_watch, stop_shared_watch, watch_directory

TIMEOUT = 5


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 30))


async def next_batch(changes):
    return await asyncio.wait_for(anext(changes), TIMEOUT)


async def settled():
    """Let every started task run up to its real wait: a change, a stop, the Rust thread.

    A watcher subscribes to the shared watch, or creates its own Rust watcher, in its first step,
    before any wait; the helper tasks it starts reach their own wait one loop turn later. A Rust
    watcher records changes from its creation. So a few loop turns give the state a delay gives.
    """
    for _ in range(5):
        await asyncio.sleep(0)


async def until(condition):
    async with asyncio.timeout(TIMEOUT):
        while not condition():
            await asyncio.sleep(0.001)


def pending_paths(subscriber):
    return {path for _, path in subscriber.pending}


@pytest.fixture(autouse=True)
def short_watch_step(monkeypatch):
    """A batch closes after one quiet step and a stop is seen at the next step: 10 ms instead of 100.

    No test relies on the length of a step. A test that needs several changes in one batch must not
    rely on it either: a step this short can end between two writes.
    """
    monkeypatch.setattr(module, 'WATCH_STEP_MS', 10)


@pytest.fixture(autouse=True)
def no_shared_watch_left():
    yield
    assert module._shared is None, 'a test left the shared watch running'


def dirs(tmp_path, *names):
    out = []
    for name in names:
        path = tmp_path / name
        path.mkdir()
        out.append(path)
    return out


def test_a_declared_directory_gets_only_its_own_changes(tmp_path):
    # ``ab`` starts with ``a``: a path prefix is not a directory boundary.
    a, ab = dirs(tmp_path, 'a', 'ab')

    async def scenario():
        shared = await start_shared_watch([a, ab])
        try:
            changes = watch_directory(a)
            waiting = asyncio.ensure_future(next_batch(changes))
            await settled()
            (ab / 'other.txt').write_text('x')
            (a / 'mine.txt').write_text('x')
            batch = await waiting
            assert {path for _, path in batch} == {str(a / 'mine.txt')}
            assert shared.covers(str(a)) and len(shared.roots) == 2
            await changes.aclose()
        finally:
            await stop_shared_watch()

    run(scenario())


def test_one_rust_watcher_thread_serves_every_declared_directory(tmp_path):
    roots = dirs(tmp_path, 'a', 'b', 'c', 'd')

    async def scenario():
        before = {thread.ident for thread in threading.enumerate()}
        await start_shared_watch(roots)
        try:
            streams = [watch_directory(root) for root in roots]
            waiting = [asyncio.ensure_future(next_batch(stream)) for stream in streams]
            await settled()
            for root in roots:
                (root / 'f.txt').write_text('x')
            for root, task in zip(roots, waiting):
                assert {path for _, path in await task} == {str(root / 'f.txt')}
            new = [thread.name for thread in threading.enumerate() if thread.ident not in before]
            assert new.count('AnyIO worker thread') == 1
            for stream in streams:
                await stream.aclose()
        finally:
            await stop_shared_watch()

    run(scenario())


def test_an_undeclared_directory_gets_its_own_awatch(tmp_path, monkeypatch):
    declared, other = dirs(tmp_path, 'declared', 'other')
    own = []
    original = module.awatch

    def spy(*paths, **kwargs):
        own.append(paths)
        return original(*paths, **kwargs)

    async def scenario():
        await start_shared_watch([declared])
        monkeypatch.setattr(module, 'awatch', spy)
        try:
            changes = watch_directory(other)
            waiting = asyncio.ensure_future(next_batch(changes))
            await settled()
            (other / 'f.txt').write_text('x')
            assert {path for _, path in await waiting} == {str(other / 'f.txt')}
            assert own == [(other,)]
            await changes.aclose()
        finally:
            await stop_shared_watch()

    run(scenario())


def test_without_a_shared_watch_every_directory_gets_its_own_awatch(tmp_path):
    root, = dirs(tmp_path, 'a')

    async def scenario():
        changes = watch_directory(root)
        waiting = asyncio.ensure_future(next_batch(changes))
        await settled()
        (root / 'f.txt').write_text('x')
        assert {path for _, path in await waiting} == {str(root / 'f.txt')}
        await changes.aclose()

    run(scenario())


def test_the_subscriber_filter_applies_as_with_awatch(tmp_path):
    root, = dirs(tmp_path, 'a')

    async def scenario():
        await start_shared_watch([root])
        try:
            default = watch_directory(root)
            raw = watch_directory(root, watch_filter=None)
            waiting = [asyncio.ensure_future(next_batch(stream)) for stream in (default, raw)]
            await settled()
            (root / 'x.pyc').write_text('x')  # DefaultFilter ignores compiled Python files
            (root / 'kept.txt').write_text('x')
            default_batch, raw_batch = [await task for task in waiting]
            assert {path for _, path in default_batch} == {str(root / 'kept.txt')}
            raw_paths = {path for _, path in raw_batch}
            while str(root / 'kept.txt') not in raw_paths:  # a step ended between the two writes
                raw_paths |= {path for _, path in await next_batch(raw)}
            assert raw_paths == {str(root / 'kept.txt'), str(root / 'x.pyc')}
            await default.aclose()
            await raw.aclose()
        finally:
            await stop_shared_watch()

    run(scenario())


def test_batches_that_arrive_while_the_watcher_is_busy_are_merged(tmp_path):
    root, = dirs(tmp_path, 'a')

    async def scenario():
        shared = await start_shared_watch([root])
        try:
            changes = watch_directory(root)
            waiting = asyncio.ensure_future(next_batch(changes))
            await settled()
            (root / 'first.txt').write_text('x')
            await waiting
            subscriber, = shared._subscribers
            assert not subscriber.ready.is_set()  # else the watcher would spin on an empty batch
            # The watcher is "busy": it does not ask for the next batch during two batches.
            (root / 'second.txt').write_text('x')
            await until(lambda: str(root / 'second.txt') in pending_paths(subscriber))
            (root / 'third.txt').unlink(missing_ok=True)
            (root / 'third.txt').write_text('x')
            await until(lambda: str(root / 'third.txt') in pending_paths(subscriber))
            subscriber, = shared._subscribers
            assert pending_paths(subscriber) >= {str(root / 'second.txt'), str(root / 'third.txt')}
            batch = await next_batch(changes)
            assert {path for _, path in batch} >= {str(root / 'second.txt'), str(root / 'third.txt')}
            await changes.aclose()
        finally:
            await stop_shared_watch()

    run(scenario())


def test_a_change_made_right_after_the_start_reaches_a_later_subscriber(tmp_path):
    root, = dirs(tmp_path, 'a')

    async def scenario():
        await start_shared_watch([root])
        try:
            (root / 'early.txt').write_text('x')  # the Rust watcher already records changes
            changes = watch_directory(root)
            batch = await next_batch(changes)
            assert (Change.added, str(root / 'early.txt')) in batch
            await changes.aclose()
        finally:
            await stop_shared_watch()

    run(scenario())


def test_the_stop_event_ends_the_iteration(tmp_path):
    root, = dirs(tmp_path, 'a')

    async def scenario():
        await start_shared_watch([root])
        try:
            stop = asyncio.Event()
            seen = []

            async def consume():
                async for batch in watch_directory(root, stop_event=stop):
                    seen.append(batch)

            consumer = asyncio.ensure_future(consume())
            await settled()
            stop.set()
            await asyncio.wait_for(consumer, TIMEOUT)
            assert seen == [] and module._shared._subscribers == set()
        finally:
            await stop_shared_watch()

    run(scenario())


def test_a_cancelled_watcher_sets_its_stop_event_and_leaves(tmp_path):
    root, = dirs(tmp_path, 'a')

    async def scenario():
        await start_shared_watch([root])
        try:
            stop = asyncio.Event()

            async def consume():
                async for _ in watch_directory(root, stop_event=stop):
                    pass

            consumer = asyncio.ensure_future(consume())
            await settled()
            consumer.cancel()
            with pytest.raises(asyncio.CancelledError):
                await consumer
            assert stop.is_set() and module._shared._subscribers == set()
        finally:
            await stop_shared_watch()

    run(scenario())


def test_after_a_shared_watch_error_every_watcher_goes_on_with_its_own_awatch(tmp_path, monkeypatch):
    """One directory that cannot be watched (OS watch limit) must not stop the other watchers.

    They rebuild in the declared order (small directories first), whatever their subscription order.
    """
    roots = dirs(tmp_path, 'a', 'b', 'c', 'd', 'e', 'f')
    original = module.awatch
    own = []
    fail = asyncio.Event()

    async def failing_shared_then_real(*paths, **kwargs):
        if len(paths) > 1:  # the shared watch
            await fail.wait()
            raise OSError('OS file watch limit reached')
        own.append(paths)
        async for changes in original(*paths, **kwargs):
            yield changes

    monkeypatch.setattr(module, 'awatch', failing_shared_then_real)

    async def scenario():
        shared = await start_shared_watch(roots)
        try:
            streams = {root: watch_directory(root) for root in reversed(roots)}
            waiting = {root: asyncio.ensure_future(next_batch(stream)) for root, stream in streams.items()}
            await settled()  # every watcher subscribed to the shared watch
            assert len(shared._subscribers) == len(roots)
            fail.set()
            # Each watcher creates its own Rust watcher in the step that records it in ``own``.
            await until(lambda: len(own) == len(roots))
            assert not shared.running and own == [(root,) for root in roots]
            for root in roots:
                (root / 'f.txt').write_text('x')
            for root, task in waiting.items():
                assert {path for _, path in await task} == {str(root / 'f.txt')}
            assert not shared.covers(str(roots[0]))  # a later watcher goes straight to its own awatch
            for stream in streams.values():
                await stream.aclose()
        finally:
            await stop_shared_watch()

    run(scenario())


def test_a_start_error_leaves_every_watcher_its_own_awatch(tmp_path, monkeypatch):
    root, = dirs(tmp_path, 'a')
    original = module.awatch

    async def broken(*paths, **kwargs):
        raise OSError('cannot watch')
        yield  # makes this function an async generator

    async def scenario():
        monkeypatch.setattr(module, 'awatch', broken)
        assert await start_shared_watch([root]) is None
        monkeypatch.setattr(module, 'awatch', original)
        changes = watch_directory(root)
        waiting = asyncio.ensure_future(next_batch(changes))
        await settled()
        (root / 'f.txt').write_text('x')
        assert {path for _, path in await waiting} == {str(root / 'f.txt')}
        await changes.aclose()

    run(scenario())


def test_missing_directories_are_not_declared(tmp_path):
    root, = dirs(tmp_path, 'a')

    async def scenario():
        shared = await start_shared_watch([root, tmp_path / 'absent'])
        try:
            assert shared.roots == (str(root),)
        finally:
            await stop_shared_watch()

    run(scenario())


def test_stopping_the_shared_watch_ends_its_subscribers(tmp_path):
    root, = dirs(tmp_path, 'a')

    async def scenario():
        await start_shared_watch([root])
        changes = watch_directory(root)
        waiting = asyncio.ensure_future(next_batch(changes))
        await settled()
        await stop_shared_watch()
        with pytest.raises(StopAsyncIteration):
            await waiting

    run(scenario())


def test_a_symlinked_directory_matches_changes_under_its_link_or_its_target(tmp_path):
    # inotify reports the link path, FSEvents (macOS) the resolved one: both must reach the watcher.
    target, other = dirs(tmp_path, 'target', 'other')
    link = tmp_path / 'link'
    link.symlink_to(target)

    async def scenario():
        subscriber = module._Subscriber(str(link), None)
        subscriber.offer({
            (Change.added, str(link / 'a.txt')),
            (Change.added, str(target / 'b.txt')),
            (Change.added, str(other / 'c.txt')),
            (Change.added, str(tmp_path / 'targetx' / 'd.txt')),
        })
        assert {path for _, path in subscriber.pending} == {str(link / 'a.txt'), str(target / 'b.txt')}

    run(scenario())


def test_startup_declares_the_directory_of_every_permanent_watcher(settings, monkeypatch):
    """A watcher whose directory string differs from the declared one silently gets its own awatch."""
    from twicc.artifacts_watcher import ArtifactsWatcher
    from twicc.cli.run import _shared_watch_directories
    from twicc.core.enums import Provider
    from twicc.drop_requests_watcher import DropRequestsWatcher
    from twicc.providers import state
    from twicc.providers.claude_code.agent.hybrid.hooks_watcher import HybridHooksWatcher
    from twicc.providers.claude_code.plans_watcher import ClaudeCodePlansWatcher
    from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
    from twicc.providers.codex.sessions_watcher import CodexSessionsWatcher

    settings.CLAUDE_HYBRID_ENABLED = True
    monkeypatch.setattr(state, 'get_enabled_providers', lambda: {Provider.CLAUDE_CODE, Provider.CODEX})
    declared = {str(directory) for directory in _shared_watch_directories()}
    watched = {
        str(ArtifactsWatcher().directory), str(DropRequestsWatcher().directory),
        str(HybridHooksWatcher().directory), str(ClaudeCodePlansWatcher().directory),
        str(ClaudeCodeSessionsWatcher().projects_dir), str(CodexSessionsWatcher().projects_dir),
    }
    assert declared == watched


def test_startup_declares_only_the_enabled_providers_and_features(settings, monkeypatch):
    from twicc.cli.run import _shared_watch_directories
    from twicc.core.enums import Provider
    from twicc.paths import get_artifacts_dir, get_drop_requests_dir
    from twicc.provider_homes import codex_sessions_dir
    from twicc.providers import state

    settings.CLAUDE_HYBRID_ENABLED = False
    monkeypatch.setattr(state, 'get_enabled_providers', lambda: {Provider.CODEX})
    declared = {str(directory) for directory in _shared_watch_directories()}
    assert declared == {str(get_artifacts_dir()), str(get_drop_requests_dir()), str(codex_sessions_dir())}


def test_startup_creates_the_directories_their_watchers_create_on_a_first_run(tmp_path, settings, monkeypatch):
    """Otherwise a first run leaves them out of the shared watch (their watchers create them later)."""
    from twicc.cli.run import _shared_watch_directories
    from twicc.core.enums import Provider
    from twicc.providers import state

    settings.CLAUDE_HYBRID_ENABLED = False
    monkeypatch.setattr(state, 'get_enabled_providers', lambda: {Provider.CLAUDE_CODE})
    owned = {'get_artifacts_dir': tmp_path / 'data' / 'artifacts', 'get_drop_requests_dir': tmp_path / 'data' / 'drop'}
    for name, path in owned.items():
        monkeypatch.setattr(f'twicc.paths.{name}', lambda path=path: path)
    plans = tmp_path / 'claude' / 'plans'
    monkeypatch.setattr('twicc.provider_homes.claude_plans_dir', lambda: plans)
    monkeypatch.setattr('twicc.provider_homes.claude_projects_dir', lambda: tmp_path / 'claude' / 'projects')
    declared = _shared_watch_directories()
    for path in (*owned.values(), plans):
        assert path in declared and path.is_dir() and path.stat().st_mode & 0o777 == 0o700
    assert not (tmp_path / 'claude' / 'projects').exists()  # the provider's own directory: never created


def test_a_directory_that_cannot_be_created_never_stops_the_startup(tmp_path, settings, monkeypatch):
    """Before, only its own watcher failed (the Plan tab); the backend must still start."""
    from twicc.cli.run import _shared_watch_directories
    from twicc.core.enums import Provider
    from twicc.providers import state

    settings.CLAUDE_HYBRID_ENABLED = False
    monkeypatch.setattr(state, 'get_enabled_providers', lambda: {Provider.CLAUDE_CODE})
    home = tmp_path / 'claude'
    home.mkdir()
    home.chmod(0o500)  # created by another user, say
    monkeypatch.setattr('twicc.provider_homes.claude_plans_dir', lambda: home / 'plans')
    monkeypatch.setattr('twicc.provider_homes.claude_projects_dir', lambda: home / 'projects')
    try:
        declared = _shared_watch_directories()
    finally:
        home.chmod(0o700)
    assert home / 'plans' in declared and not (home / 'plans').exists()


def test_startup_declares_the_small_directories_before_the_trees(settings, monkeypatch):
    from twicc.cli.run import _shared_watch_directories
    from twicc.core.enums import Provider
    from twicc.paths import get_artifacts_dir, get_drop_requests_dir, get_hybrid_hooks_dir
    from twicc.provider_homes import claude_plans_dir, claude_projects_dir, codex_sessions_dir
    from twicc.providers import state

    settings.CLAUDE_HYBRID_ENABLED = True
    monkeypatch.setattr(state, 'get_enabled_providers', lambda: {Provider.CLAUDE_CODE, Provider.CODEX})
    assert [str(path) for path in _shared_watch_directories()] == [str(path) for path in (
        get_drop_requests_dir(), get_hybrid_hooks_dir(), claude_plans_dir(),
        claude_projects_dir(), codex_sessions_dir(), get_artifacts_dir(),
    )]


def test_the_shared_watch_never_comes_back_to_the_loop_without_a_change(tmp_path, monkeypatch):
    """watchfiles' default timeout (5 s) would wake the event loop 12 times a minute for nothing."""
    root, = dirs(tmp_path, 'a')
    original = module.awatch
    options = []

    def spy(*paths, **kwargs):
        options.append(kwargs)
        return original(*paths, **kwargs)

    monkeypatch.setattr(module, 'awatch', spy)

    async def scenario():
        await start_shared_watch([root])
        await stop_shared_watch()

    run(scenario())
    assert options[0]['rust_timeout'] == 0
