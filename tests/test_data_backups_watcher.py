"""The data dir root watcher of the data dir backups (``twicc.data_backups_watcher``).

Every scenario runs the real ``watchfiles`` watcher on the test's own data dir.
Except for the catch-up test, each one first waits for the version of a
sentinel file, taken by the catch-up scan: that scan is then over and cannot
overlap the writes the test makes.
"""

import asyncio
import os
import tempfile
import time

import orjson
import pytest

from twicc import data_backups, paths
from twicc.data_backups_watcher import run_data_backups_watcher

pytestmark = pytest.mark.usefixtures("fresh_data_dir")

FAST = {"step_ms": 10, "debounce_ms": 100}


def _root():
    return paths.get_data_dir()


def _versions(name: str) -> list:
    return data_backups.list_versions(name)


async def _wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


async def _start_synced(**options) -> asyncio.Task:
    """Start the watcher and return once its catch-up scan is over."""
    (_root() / "seen-help.json").write_bytes(b'{"seen": []}')
    task = asyncio.create_task(run_data_backups_watcher(**{**FAST, **options}))
    await _wait_for(lambda: len(_versions("seen-help.json")) == 1)
    return task


async def _stop(task: asyncio.Task) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def _atomic_write(name: str, content: bytes) -> None:
    """Write like the backend does: a unique temp file renamed over the target."""
    fd, tmp = tempfile.mkstemp(dir=_root(), prefix=name + ".", suffix=".tmp")
    with os.fdopen(fd, "wb") as handle:
        handle.write(content)
    os.replace(tmp, _root() / name)


def test_a_change_takes_one_version():
    async def scenario():
        task = await _start_synced()
        (_root() / "settings.json").write_bytes(b'{"publicBaseUrl": "https://x"}')
        await _wait_for(lambda: len(_versions("settings.json")) == 1)
        await asyncio.sleep(0.1)
        assert len(_versions("settings.json")) == 1
        await _stop(task)

    asyncio.run(scenario())


def test_a_burst_takes_one_version():
    async def scenario():
        task = await _start_synced(step_ms=40, debounce_ms=100)
        for i in range(4):  # one write every 20 ms: longer than a quiet window
            _atomic_write("settings.json", orjson.dumps({"n": i}))
            await asyncio.sleep(0.02)
        await _wait_for(lambda: len(_versions("settings.json")) >= 1)
        await asyncio.sleep(0.15)
        [version] = _versions("settings.json")
        assert orjson.loads(version.read_bytes()) == {"n": 3}
        await _stop(task)

    asyncio.run(scenario())


def test_uncovered_files_and_temp_files_are_ignored():
    async def scenario():
        task = await _start_synced()
        for name in ("telemetry.json", "twicc.heartbeat", "settings.json.ab12.tmp"):
            (_root() / name).write_bytes(b"{}")
        (_root() / "sub").mkdir()
        (_root() / "sub" / "settings.json").write_bytes(b"{}")
        (_root() / "workspaces.json").write_bytes(b'{"workspaces": []}')
        await _wait_for(lambda: len(_versions("workspaces.json")) == 1)
        assert sorted(path.name for path in (_root() / "backups").iterdir()) == ["seen-help.json", "workspaces.json"]
        await _stop(task)

    asyncio.run(scenario())


def test_catch_up_scan_covers_writes_before_the_watch_started():
    async def scenario():
        (_root() / "workspaces.json").write_bytes(b'{"workspaces": []}')
        task = asyncio.create_task(run_data_backups_watcher(**FAST))
        await _wait_for(lambda: len(_versions("workspaces.json")) == 1)
        await _stop(task)

    asyncio.run(scenario())


def test_cancel_compares_a_pending_change():
    async def scenario():
        task = await _start_synced()
        (_root() / "layouts.json").write_bytes(b'{"layouts": []}')
        task.cancel()  # no await in between: the loop cannot see the change
        started = time.monotonic()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert time.monotonic() - started < 2
        assert len(_versions("layouts.json")) == 1

    asyncio.run(scenario())


def test_events_reported_under_the_canonical_path_are_watched(tmp_path):
    """The default data dir (``~/.twicc``) is not resolved, and a platform may
    report events under the canonical path (macOS FSEvents): a symlinked data
    dir must still match."""
    from twicc.data_backups_watcher import is_watched

    real = tmp_path / "real-data"
    real.mkdir()
    link = tmp_path / "linked-data"
    link.symlink_to(real)
    assert is_watched(str(real / "settings.json"), link)
    assert is_watched(str(link / "settings.json"), link)
    assert not is_watched(str(real / "sub" / "settings.json"), link)
    assert not is_watched(str(real / "telemetry.json"), link)


def test_without_a_covered_change_nothing_reaches_the_event_loop(monkeypatch):
    """No timeout round trip: it once woke the loop every second. (A write to an uncovered file, the
    heartbeat, still does: watchfiles filters in Python, after the round trip.)"""
    import anyio.to_thread

    original = anyio.to_thread.run_sync
    watch_calls = []

    async def counted(function, *args, **kwargs):
        if getattr(function, "__name__", "") == "watch":
            watch_calls.append(args)
        return await original(function, *args, **kwargs)

    monkeypatch.setattr(anyio.to_thread, "run_sync", counted)

    async def quiet_count(quiet: float = 0.3, timeout: float = 5.0) -> int:
        """The watch round trips once none came for ``quiet`` seconds."""
        deadline = asyncio.get_running_loop().time() + timeout
        count = len(watch_calls)
        while True:
            await asyncio.sleep(quiet)
            if len(watch_calls) == count:
                return count
            assert asyncio.get_running_loop().time() < deadline, "the watch never settled"
            count = len(watch_calls)

    async def scenario():
        task = await _start_synced()
        # The sentinel's backup (its folder in the root) is a change too: wait
        # until its round trip is over, however late it runs.
        calls = await quiet_count()
        await asyncio.sleep(0.5)  # 50 steps of 10 ms without any change
        assert len(watch_calls) == calls  # the Rust watch never came back to the loop
        (_root() / "settings.json").write_bytes(b'{"publicBaseUrl": "https://x"}')
        await _wait_for(lambda: len(_versions("settings.json")) == 1)
        # Two round trips, once settled: the covered change, then its own backup
        # (written in a folder of the root). The loop backs the file up before
        # it starts the next watch, so the count lags the version: wait for it.
        await _wait_for(lambda: len(watch_calls) > calls)
        assert await quiet_count() == calls + 2
        await _stop(task)

    asyncio.run(scenario())


@pytest.fixture
def stop_logs(monkeypatch):
    """The watcher's "stopped" records, from its own logger. An earlier test can re-apply the test
    LOGGING (``disable_existing_loggers``), which disables it and stops caplog from seeing it."""
    import logging

    records = []

    class Collect(logging.Handler):
        def emit(self, record):
            if record.getMessage() == "Data backups watcher stopped":
                records.append(record.exc_info[1].args)

    handler = Collect(level=logging.ERROR)
    logger = logging.getLogger("twicc.data_backups_watcher")
    monkeypatch.setattr(logger, "disabled", False)
    logger.addHandler(handler)
    yield records
    logger.removeHandler(handler)


def test_a_watch_that_cannot_start_is_logged_once(monkeypatch, stop_logs):
    from twicc import data_backups_watcher

    async def unwatchable(*args, **kwargs):
        raise OSError("OS file watch limit reached")
        yield  # makes this function an async generator

    monkeypatch.setattr(data_backups_watcher, "awatch", unwatchable)
    asyncio.run(run_data_backups_watcher(**FAST))  # logged, never raised
    assert stop_logs == [("OS file watch limit reached",)]


def test_a_watch_that_failed_during_a_cancelled_catch_up_scan_is_still_logged(monkeypatch, stop_logs):
    import threading

    from twicc import data_backups_watcher

    async def unwatchable(*args, **kwargs):
        raise OSError("OS file watch limit reached")
        yield  # makes this function an async generator

    scanning, release = threading.Event(), threading.Event()
    original = data_backups_watcher.scan_all

    def slow_scan(*, reason):
        if reason == "watch start":
            scanning.set()
            release.wait(5)
        original(reason=reason)

    monkeypatch.setattr(data_backups_watcher, "awatch", unwatchable)
    monkeypatch.setattr(data_backups_watcher, "scan_all", slow_scan)

    async def scenario():
        task = asyncio.create_task(run_data_backups_watcher(**FAST))
        await asyncio.to_thread(scanning.wait, 5)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)

    asyncio.run(scenario())
    assert stop_logs == [("OS file watch limit reached",)]


def test_a_write_made_during_the_catch_up_scan_is_backed_up_by_the_watch(monkeypatch):
    """The watch is armed before the catch-up scan: a write right after the scan is seen."""
    from twicc import data_backups_watcher

    original = data_backups_watcher.scan_all

    def scan_then_write(*, reason):
        original(reason=reason)
        if reason == "watch start":
            (_root() / "workspaces.json").write_bytes(b'{"workspaces": ["after the scan"]}')

    monkeypatch.setattr(data_backups_watcher, "scan_all", scan_then_write)

    async def scenario():
        task = asyncio.create_task(run_data_backups_watcher(**FAST))
        await _wait_for(lambda: len(_versions("workspaces.json")) == 1)
        [version] = _versions("workspaces.json")
        assert orjson.loads(version.read_bytes()) == {"workspaces": ["after the scan"]}
        await _stop(task)

    asyncio.run(scenario())


def test_a_cancel_during_the_catch_up_scan_stops_cleanly(monkeypatch):
    import threading

    from twicc import data_backups_watcher

    original = data_backups_watcher.scan_all
    scanning, release, reasons = threading.Event(), threading.Event(), []

    def slow_scan(*, reason):
        reasons.append(reason)
        if reason == "watch start":
            scanning.set()
            release.wait(5)
        original(reason=reason)

    monkeypatch.setattr(data_backups_watcher, "scan_all", slow_scan)

    async def scenario():
        task = asyncio.create_task(run_data_backups_watcher(**FAST))
        await asyncio.to_thread(scanning.wait, 5)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        assert reasons == ["watch start", "shutdown"]

    asyncio.run(scenario())
