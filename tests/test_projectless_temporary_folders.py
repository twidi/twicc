"""Temporary folders: the list of folders that ephemeral runs create.

Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.2.
"""

import asyncio
import os
import shutil
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import orjson
import pytest
from asgiref.sync import sync_to_async

from twicc import projectless
from twicc.core.enums import Provider
from twicc.core.models import ProjectlessFolder, Session
from twicc.core.services import projectless_folders as folders, temporary_folder_cleanup as cleanup, temporary_folders
from twicc.paths import CLAUDE_FOLDER_NAME_MAX, claude_folder_stem, get_projectless_temporary_path, project_id_for_move
from twicc.projectless import projectless_root
from twicc.projects import ensure_projectless_project_sync
from twicc.provider_homes import claude_global_config_path
from twicc.providers.codex.rollout_sources import RolloutSourceError
from twicc.providers.db_writer import run_under_db_write_lock

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("fresh_data_dir", "provider_home")]


@pytest.fixture(autouse=True)
def db_writer_lock(monkeypatch):
    """Let ``run_under_db_write_lock`` run without the DB writer task."""
    monkeypatch.setattr("twicc.providers.db_writer._db_write_lock", asyncio.Lock())
    monkeypatch.setattr("twicc.providers.db_writer._db_writer_stop_event", asyncio.Event())


@pytest.fixture(autouse=True)
def no_broadcast(monkeypatch):
    monkeypatch.setattr(folders, "get_channel_layer", lambda: None)


def draw_names(monkeypatch, *names):
    """Make the random folder names come out in the given order."""
    characters = iter("".join(names))
    monkeypatch.setattr(projectless.secrets, "choice", lambda alphabet: next(characters))


def folder_path(name="abc123"):
    return f"{projectless_root()}/{name}"


def listed_paths_in_file():
    path = get_projectless_temporary_path()
    if not path.exists():
        return []
    return [entry["path"] for entry in orjson.loads(path.read_bytes())["folders"]]


def test_list_folder_persists_and_reloads():
    folder = folder_path()
    assert temporary_folders.list_folder(folder, run_id="r") is True
    (listed,) = temporary_folders.entries()
    assert (listed.live, listed.previous, listed.run_id) == (True, False, "r")
    assert (listed.scanned_from, listed.retry_after) == (listed.listed_at, 0.0)

    temporary_folders._reset_for_tests()
    assert temporary_folders.entries() == []
    temporary_folders.load_previous()

    (reloaded,) = temporary_folders.entries()
    assert reloaded.path == folder
    assert (reloaded.previous, reloaded.live) == (True, False)
    assert reloaded.listed_at == listed.listed_at
    assert reloaded.run_id == "r"
    assert (reloaded.scanned_from, reloaded.retry_after) == (reloaded.listed_at, 0.0)
    assert temporary_folders.get_by_run("r") is None
    assert temporary_folders.mark_ended("r") is None

    # An entry written without a run id loads with ``run_id`` None.
    other = folder_path("zzz999")
    get_projectless_temporary_path().write_bytes(
        orjson.dumps({"folders": [{"path": other, "listed_at": 12.5}]})
    )
    temporary_folders._reset_for_tests()
    temporary_folders.load_previous()
    (no_run,) = temporary_folders.entries()
    assert (no_run.path, no_run.listed_at, no_run.run_id) == (other, 12.5, None)


def test_load_previous_reads_a_missing_or_corrupt_file_as_empty(monkeypatch):
    logger = Mock()
    monkeypatch.setattr(temporary_folders, "logger", logger)
    temporary_folders.load_previous()
    assert temporary_folders.entries() == []
    logger.warning.assert_not_called()

    get_projectless_temporary_path().write_bytes(b"{not json")
    temporary_folders.load_previous()
    assert temporary_folders.entries() == []
    logger.warning.assert_called_once()


def test_list_folder_is_test_and_set():
    folder = folder_path()
    assert temporary_folders.list_folder(folder, run_id="r") is True
    assert temporary_folders.list_folder(folder, run_id="s") is False
    (listed,) = temporary_folders.entries()
    assert listed.run_id == "r"


def test_is_temporary_covers_paths_inside():
    folder = folder_path()
    temporary_folders.list_folder(folder, run_id="r")

    assert temporary_folders.is_temporary(folder) is True
    assert temporary_folders.is_temporary(folder + "/sub/x") is True
    assert temporary_folders.is_temporary(folder_path("other")) is False
    assert temporary_folders.is_temporary(projectless_root()) is False
    assert temporary_folders.is_temporary(None) is False


def test_run_lookup_and_end():
    folder = folder_path()
    temporary_folders.list_folder(folder, run_id="r")

    assert temporary_folders.get_by_run("r").path == folder
    assert temporary_folders.get_by_run("") is None
    assert temporary_folders.get_by_run(None) is None
    ended = temporary_folders.mark_ended("r")
    assert (ended.path, ended.live) == (folder, False)
    # A second end of the same run schedules nothing.
    assert temporary_folders.mark_ended("r") is None
    assert temporary_folders.mark_ended("unknown") is None


def test_scan_state_is_memory_only():
    folder = folder_path()
    temporary_folders.list_folder(folder, run_id="r")
    temporary_folders.set_scanned_from(folder, 42.0)
    temporary_folders.set_retry_after(folder, 99.0)
    (listed,) = temporary_folders.entries()
    assert (listed.scanned_from, listed.retry_after) == (42.0, 99.0)

    (stored,) = orjson.loads(get_projectless_temporary_path().read_bytes())["folders"]
    assert set(stored) == {"path", "listed_at", "run_id"}


def test_drop_and_note_used():
    folder = folder_path()
    temporary_folders.list_folder(folder, run_id="r")

    temporary_folders.note_used(folder_path("other"))
    assert temporary_folders.is_temporary(folder) is True

    temporary_folders.note_used(folder)
    assert temporary_folders.is_temporary(folder) is False
    assert listed_paths_in_file() == []

    temporary_folders.list_folder(folder, run_id="s")
    temporary_folders.drop(folder)
    assert temporary_folders.entries() == []
    assert listed_paths_in_file() == []


@pytest.mark.asyncio
async def test_create_temporary_folder():
    folder = folder_path()
    await temporary_folders.create_temporary_folder(folder, run_id="r")

    assert os.path.isdir(folder)
    assert temporary_folders.is_temporary(folder) is True
    assert listed_paths_in_file() == [folder]


@pytest.mark.asyncio
async def test_create_temporary_folder_conflict_drops_entry():
    folder = folder_path()
    os.makedirs(folder)
    Path(folder, "keep").touch()

    with pytest.raises(FileExistsError):
        await temporary_folders.create_temporary_folder(folder, run_id="r")

    assert temporary_folders.is_temporary(folder) is False
    assert listed_paths_in_file() == []
    assert os.listdir(folder) == ["keep"]


@pytest.mark.asyncio
async def test_create_temporary_folder_keeps_another_creation_entry():
    folder = folder_path()
    temporary_folders.list_folder(folder, run_id="r1")

    with pytest.raises(FileExistsError):
        await temporary_folders.create_temporary_folder(folder, run_id="r2")

    (listed,) = temporary_folders.entries()
    assert (listed.path, listed.run_id) == (folder, "r1")
    assert not os.path.exists(folder)


@pytest.mark.asyncio
async def test_create_temporary_folder_refuses_a_non_session_folder():
    with pytest.raises(ValueError):
        await temporary_folders.create_temporary_folder(projectless_root(), run_id="r")
    with pytest.raises(ValueError):
        await temporary_folders.create_temporary_folder(folder_path() + "/sub", run_id="r")
    assert temporary_folders.entries() == []


@pytest.mark.asyncio
async def test_create_temporary_folder_writes_no_row():
    folder = folder_path()
    await temporary_folders.create_temporary_folder(folder, run_id="r")

    assert not await ProjectlessFolder.objects.filter(path=folder).aexists()
    config = claude_global_config_path()
    projects = orjson.loads(config.read_bytes()).get("projects", {}) if config.exists() else {}
    assert folder not in projects


@pytest.mark.asyncio
async def test_ensure_folder_sync_drops_a_listed_folder():
    folder = folder_path()
    temporary_folders.list_folder(folder, run_id="r")

    await run_under_db_write_lock(lambda: sync_to_async(folders.ensure_folder_sync)(folder))

    assert temporary_folders.is_temporary(folder) is False
    assert listed_paths_in_file() == []
    assert await ProjectlessFolder.objects.filter(path=folder).aexists()


def test_reserve_skips_rows_sessions_and_listed_names(monkeypatch):
    draw_names(monkeypatch, "aaaaaa", "bbbbbb", "cccccc", "dddddd")
    project = ensure_projectless_project_sync()
    ProjectlessFolder.objects.create(path=folder_path("aaaaaa"), trusted=False)
    Session.objects.create(id="s1", project=project, provider=Provider.CODEX, file_path="1.jsonl",
                           projectless_folder=folder_path("bbbbbb"))
    temporary_folders.list_folder(folder_path("cccccc"), run_id="r")

    assert not os.path.exists(folder_path("aaaaaa"))
    assert folders.reserve_session_folder() == folder_path("dddddd")


def test_note_used_skips_the_lock_for_an_unlisted_folder(monkeypatch):
    """The normal path (every projectless row created) costs one dict lookup, no lock."""

    class NoLock:
        def __enter__(self):
            raise AssertionError("the lock was taken")

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(temporary_folders, "_lock", NoLock())
    temporary_folders.note_used(folder_path())


# --- cleanup: "used" check, deletion, run end, startup pass (task 3) ---------------


def claude_projects(provider_home):
    return provider_home.claude / "projects"


def exact_name(folder):
    return project_id_for_move(Provider.CLAUDE_CODE, folder)


def prefix_name(folder):
    return (claude_folder_stem(folder) + "-")[:CLAUDE_FOLDER_NAME_MAX]


def listed(folder, run_id="r", *, create=True, ended=False):
    """List ``folder`` for ``run_id`` (created on disk by default) and return its entry."""
    if create:
        os.makedirs(folder)
        Path(folder, "notes.txt").write_text("run output")
    temporary_folders.list_folder(folder, run_id=run_id)
    if ended:
        temporary_folders.mark_ended(run_id)
    return temporary_folders.get_by_run(run_id)


async def end_run(run_id):
    """Schedule the run end and wait for its decision, in one coroutine (one event loop)."""
    cleanup.schedule_run_ended(run_id)
    await cleanup.drain()


def listed_folders():
    return [entry.path for entry in temporary_folders.entries()]


def iso(moment):
    return datetime.fromtimestamp(moment, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def rollout_line(moment, line_type, payload):
    return orjson.dumps({"timestamp": iso(moment), "type": line_type, "payload": payload})


def write_rollout(provider_home, lines, *, day="2026/12/07", name="rollout-2026-12-07T10-00-00-x.jsonl", mtime=None):
    path = provider_home.codex / "sessions" / day / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(line + b"\n" for line in lines))
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def write_transcript(directory, lines, name="0b7e7c34-6f8a-4a43-9a4f-2d1b2f1e0c11.jsonl"):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"".join(orjson.dumps(line) + b"\n" for line in lines))
    return path


def scan(folder, scanned_from=0.0, candidates=(), deadline=None):
    return cleanup.folder_used(
        folder, scanned_from,
        deadline=time.monotonic() + 30 if deadline is None else deadline,
        codex_candidates=list(candidates), stop=threading.Event(),
    )


async def row_exists(folder):
    return await ProjectlessFolder.objects.filter(path=folder).aexists()


@pytest.mark.asyncio
async def test_unused_folder_is_deleted_at_run_end():
    folder = folder_path()
    listed(folder)
    os.makedirs(f"{folder}/sub/deeper")
    Path(folder, "sub", "deeper", "file").write_text("x")
    config = claude_global_config_path()
    config.write_bytes(orjson.dumps({
        "hasCompletedOnboarding": True,
        "projects": {folder: {"hasTrustDialogAccepted": False}, "/other": {"allowedTools": []}},
    }))

    await end_run("r")

    assert not os.path.lexists(folder)
    assert temporary_folders.entries() == []
    assert listed_paths_in_file() == []
    stored = orjson.loads(config.read_bytes())
    assert stored["projects"] == {"/other": {"allowedTools": []}}
    assert stored["hasCompletedOnboarding"] is True
    assert not await row_exists(folder)


@pytest.mark.asyncio
async def test_schedule_run_ended_never_awaits(monkeypatch):
    folder = folder_path()
    listed(folder)
    gate = threading.Event()
    real = cleanup.folder_used

    def blocking(*args, **kwargs):
        gate.wait(30)
        return real(*args, **kwargs)

    monkeypatch.setattr(cleanup, "folder_used", blocking)
    try:
        assert cleanup.schedule_run_ended("r") is None
        assert len(cleanup._tasks) == 1
        await asyncio.sleep(0.05)
        assert os.path.isdir(folder)
    finally:
        gate.set()
    await cleanup.drain()
    assert not os.path.lexists(folder)


@pytest.mark.asyncio
async def test_run_without_entry_retries_failed_entries(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cleanup, "_monotonic", lambda: now[0])
    folder = folder_path()
    listed(folder, "r1")
    with monkeypatch.context() as patch:
        patch.setattr(cleanup, "remove_folder_tree", lambda path: False)
        await end_run("r1")
    assert listed_folders() == [folder]
    assert os.path.isdir(folder)
    now[0] += cleanup.DECISION_RETRY_BACKOFF_SECONDS

    cleanup.schedule_run_ended("other")
    assert len(cleanup._tasks) == 1
    await cleanup.drain()

    assert not os.path.lexists(folder)
    assert temporary_folders.entries() == []


@pytest.mark.asyncio
async def test_schedule_without_entry_and_empty_list_is_a_noop():
    cleanup.schedule_run_ended("other")
    assert not cleanup._tasks

    # A live entry and a previous one before the startup pass are not retryable.
    listed(folder_path("aaaaaa"), "live")
    get_projectless_temporary_path().write_bytes(orjson.dumps({
        "folders": [{"path": folder_path("bbbbbb"), "listed_at": time.time() - 100, "run_id": "old"}],
    }))
    temporary_folders.load_previous()
    cleanup.schedule_run_ended("other")
    assert not cleanup._tasks


@pytest.mark.asyncio
async def test_run_end_during_a_decision_requests_a_rerun(monkeypatch):
    first = folder_path("aaaaaa")
    listed(first, "r1")
    gate = asyncio.Event()
    real_run_ended = cleanup.run_ended

    async def blocked_after_the_retry_pass(run_id):
        await real_run_ended(run_id)
        await gate.wait()

    monkeypatch.setattr(cleanup, "run_ended", blocked_after_the_retry_pass)
    cleanup.schedule_run_ended("r1")

    async def first_deleted():
        while os.path.lexists(first):
            await asyncio.sleep(0.01)

    await asyncio.wait_for(first_deleted(), 10)
    second = folder_path("bbbbbb")
    listed(second, "r2", ended=True)  # ended, not decided: a retryable entry
    scanned = []
    real_folder_used = cleanup.folder_used
    monkeypatch.setattr(cleanup, "folder_used", lambda folder, *args, **kwargs: (
        scanned.append(folder), real_folder_used(folder, *args, **kwargs))[1])

    cleanup.schedule_run_ended("other")
    assert len(cleanup._tasks) == 1
    assert cleanup._rerun_requested is True

    gate.set()
    await cleanup.drain()
    assert scanned == [second]
    assert not os.path.lexists(second)
    assert temporary_folders.entries() == []
    assert cleanup._rerun_requested is False


@pytest.mark.asyncio
async def test_run_end_keeps_a_folder_that_became_normal():
    folder = folder_path()
    listed(folder, ended=True)
    await run_under_db_write_lock(lambda: sync_to_async(folders.ensure_folder_sync)(folder))

    await cleanup.run_ended("r")

    assert os.path.isdir(folder)
    assert await row_exists(folder)
    assert temporary_folders.entries() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["exact", "subdir", "moved_out_of_subdir"])
async def test_claude_transcript_makes_the_folder_used(case, provider_home):
    folder = folder_path()
    listed(folder)
    projects = claude_projects(provider_home)
    if case == "exact":
        write_transcript(projects / exact_name(folder), [{"type": "summary", "summary": "x"}])
    else:
        lines = [{"type": "user", "cwd": folder + "/sub", "sessionId": "s"}]
        if case == "moved_out_of_subdir":
            lines.append({"type": "relocated", "relocatedCwd": "/elsewhere"})
            lines.append({"type": "user", "cwd": "/elsewhere"})
        write_transcript(projects / (prefix_name(folder) + "sub"), lines)

    await end_run("r")

    assert os.path.isdir(folder)
    assert await row_exists(folder)
    assert temporary_folders.entries() == []


def test_claude_transcript_elsewhere_is_not_scanned(monkeypatch, provider_home):
    folder = folder_path()
    listed(folder)
    write_transcript(claude_projects(provider_home) / "-other-project", [{"type": "user", "cwd": folder}])
    opened = []
    real_open = open

    def recording_open(path, *args, **kwargs):
        opened.append(str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(cleanup, "open", recording_open, raising=False)
    assert scan(folder) is False
    assert not [path for path in opened if "-other-project" in path]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["vanished", "unreadable"])
async def test_read_errors(case, monkeypatch, provider_home):
    folder = folder_path()
    entry = listed(folder)
    if case == "vanished":
        rollout = write_rollout(provider_home, [rollout_line(entry.listed_at + 1, "session_meta", {"cwd": folder})],
                                mtime=entry.listed_at + 5)
        candidates = cleanup.list_codex_candidates(entry.listed_at, deadline=time.monotonic() + 30,
                                                   stop=threading.Event())
        assert candidates == [(str(rollout), rollout.stat().st_mtime)]
        rollout.unlink()
        assert scan(folder, entry.listed_at, candidates) is False
        return

    rollout = write_rollout(provider_home, [], name="rollout-2026-12-07T10-00-00-x.jsonl.zst",
                            mtime=entry.listed_at + 5)

    def failing(path, **kwargs):
        raise RolloutSourceError("Invalid compressed rollout")

    monkeypatch.setattr(cleanup, "prepare_rollout", failing)
    candidates = [(str(rollout), rollout.stat().st_mtime)]
    assert scan(folder, entry.listed_at, candidates) is None

    await end_run("r")
    assert os.path.isdir(folder)
    (kept,) = temporary_folders.entries()
    assert kept.path == folder
    assert kept.retry_after > time.monotonic()


@pytest.mark.parametrize("proof", [False, True])
@pytest.mark.parametrize("case", ["prefix", "exact"])
def test_claude_sibling_leftover_is_kept(case, proof, provider_home):
    folder = folder_path()
    projects = claude_projects(provider_home)
    if case == "prefix":
        # The name of ``<folder>/x``, but also of ``<folder>-x`` and ``<folder>.x``.
        directory = projects / (prefix_name(folder) + "x")
        lookalike = folder + "-x"
    else:
        # The name of ``<folder>``, but also of ``<root>-<name>``.
        directory = projects / exact_name(folder)
        lookalike = projectless_root() + "-" + os.path.basename(folder)
    (directory / "memory").mkdir(parents=True)
    (directory / "memory" / "MEMORY.md").write_text(f"Notes about {lookalike}\n")
    if proof:
        (directory / "agent.meta.json").write_bytes(orjson.dumps({"cwd": folder + "/x"}))

    cleanup.remove_provider_leftovers(folder, None)

    assert directory.exists() is (not proof)


def test_claude_run_directory_is_removed(provider_home):
    folder = folder_path()
    projects = claude_projects(provider_home)
    run_id = str(uuid.uuid4())
    other_id = str(uuid.uuid4())
    exact_dir = projects / exact_name(folder)

    def layout():
        shutil.rmtree(projects, ignore_errors=True)
        (exact_dir / run_id / "subagents").mkdir(parents=True)
        (exact_dir / run_id / "subagents" / "agent-x.meta.json").write_bytes(b'{"agentType":"general-purpose"}')
        (exact_dir / "memory").mkdir()

    layout()
    cleanup.remove_provider_leftovers(folder, run_id)
    assert not exact_dir.exists()
    assert projects.is_dir()

    layout()
    cleanup.remove_provider_leftovers(folder, None)
    assert (exact_dir / run_id).is_dir()
    assert not (exact_dir / "memory").exists()

    for bad in (".", "..", "../another", run_id.upper(), "{" + run_id + "}", run_id.replace("-", "")):
        layout()
        another = projects / "another"
        (another / "memory").mkdir(parents=True)
        (another / "memory" / "MEMORY.md").write_text("keep")
        cleanup.remove_provider_leftovers(folder, bad)
        assert (exact_dir / run_id / "subagents" / "agent-x.meta.json").is_file(), bad
        assert not (exact_dir / "memory").exists(), bad
        assert (another / "memory" / "MEMORY.md").is_file(), bad

    layout()
    (exact_dir / other_id).mkdir()
    cleanup.remove_provider_leftovers(folder, run_id)
    assert not (exact_dir / run_id).exists()
    assert (exact_dir / other_id).is_dir()

    layout()
    (exact_dir / "memory" / "x").write_text("kept")
    cleanup.remove_provider_leftovers(folder, run_id)
    assert (exact_dir / "memory" / "x").is_file()
    assert not (exact_dir / run_id).exists()


@pytest.mark.asyncio
async def test_codex_entries_under_the_folder_are_removed(monkeypatch, provider_home):
    folder = folder_path()
    real = os.path.realpath(folder)
    config = provider_home.codex / "config.toml"
    config.write_text(
        f'model = "x"\n'
        f'[projects."{real}"]\ntrust_level = "trusted"\n'
        f'[projects."{real}/sub"]\ntrust_level = "untrusted"\n'
        f'[projects."{real}/empty"]\n'
        f'[projects."{real}x"]\ntrust_level = "trusted"\n'
        f'[projects."/other"]\ntrust_level = "trusted"\n'
    )
    cleared = []

    async def fake_clear(key):
        cleared.append(key)
        return True

    monkeypatch.setattr("twicc.core.services.trust._codex_clear", fake_clear)
    await cleanup.remove_codex_entries_under(folder)
    assert sorted(cleared) == [real, real + "/sub"]

    config.unlink()
    cleared.clear()
    await cleanup.remove_codex_entries_under(folder)
    assert cleared == []


@pytest.mark.asyncio
async def test_folder_made_normal_during_the_scan_is_kept(monkeypatch):
    folder = folder_path()
    listed(folder)
    loop = asyncio.get_running_loop()

    def making_normal(path, *args, **kwargs):
        asyncio.run_coroutine_threadsafe(
            run_under_db_write_lock(lambda: sync_to_async(folders.ensure_folder_sync)(path)), loop,
        ).result(10)
        return False

    removed = []
    monkeypatch.setattr(cleanup, "folder_used", making_normal)
    monkeypatch.setattr(cleanup, "remove_folder_tree", lambda path: removed.append(path) or True)

    await end_run("r")

    assert removed == []
    assert os.path.isdir(folder)
    assert await row_exists(folder)
    assert temporary_folders.entries() == []


@pytest.mark.asyncio
async def test_recheck_runs_under_the_db_write_lock(monkeypatch):
    from twicc.providers import db_writer

    folder = folder_path()
    listed(folder)
    held = []
    real = cleanup._still_temporary_sync

    def spy(path):
        held.append(db_writer._db_write_lock.locked())
        return real(path)

    monkeypatch.setattr(cleanup, "_still_temporary_sync", spy)
    await end_run("r")

    assert held == [True]
    assert not os.path.lexists(folder)


def test_remove_folder_tree_unlinks_directory_symlinks(tmp_path):
    folder = folder_path()
    os.makedirs(folder)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    os.symlink(outside, f"{folder}/link")

    assert cleanup.remove_folder_tree(folder) is True

    assert not os.path.lexists(folder)
    assert (outside / "keep.txt").read_text() == "x"


@pytest.mark.asyncio
async def test_remove_folder_tree_does_not_follow_symlinks(tmp_path):
    folder = folder_path()
    listed(folder)
    outside = tmp_path / "outside"
    (outside / "nested").mkdir(parents=True)
    (outside / "nested" / "file").write_text("x")
    (outside / "top").write_text("y")
    os.makedirs(f"{folder}/sub")
    os.symlink(outside, f"{folder}/sub/dir-link")
    os.symlink(outside / "top", f"{folder}/file-link")

    await end_run("r")

    assert not os.path.lexists(folder)
    assert (outside / "nested" / "file").read_text() == "x"
    assert (outside / "top").read_text() == "y"


def test_remove_folder_tree_refuses_a_mount_point_folder(monkeypatch):
    folder = folder_path()
    os.makedirs(folder)
    Path(folder, "file").write_text("x")
    monkeypatch.setattr(cleanup, "_same_device", lambda st, device: False)

    assert cleanup.remove_folder_tree(folder) is False
    assert Path(folder, "file").read_text() == "x"


def test_remove_folder_tree_handles_a_read_only_subdirectory():
    folder = folder_path()
    os.makedirs(f"{folder}/sub")
    Path(folder, "sub", "a").write_text("a")
    Path(folder, "sub", "b").write_text("b")
    os.chmod(f"{folder}/sub", 0o555)
    try:
        assert cleanup.remove_folder_tree(folder) is True
        assert not os.path.lexists(folder)
    finally:
        if os.path.lexists(f"{folder}/sub"):
            os.chmod(f"{folder}/sub", 0o755)


@pytest.mark.asyncio
async def test_remove_folder_tree_continues_after_an_error(monkeypatch):
    folder = folder_path()
    listed(folder)
    for name in ("a", "b", "c"):
        Path(folder, name).write_text(name)
    real_unlink = os.unlink

    def unlink(path, *args, **kwargs):
        if path == "b":
            raise PermissionError(13, "Permission denied", path)
        return real_unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "unlink", unlink)
        assert cleanup.remove_folder_tree(folder) is False
        assert sorted(os.listdir(folder)) == ["b"]
        await end_run("r")
    assert listed_folders() == [folder]
    assert sorted(os.listdir(folder)) == ["b"]


@pytest.mark.asyncio
async def test_remove_folder_tree_stops_at_another_device(monkeypatch):
    folder = folder_path()
    listed(folder)
    os.makedirs(f"{folder}/mnt/inner")
    Path(folder, "mnt", "inner", "file").write_text("x")
    os.makedirs(f"{folder}/plain")
    mount_inode = os.stat(f"{folder}/mnt").st_ino
    monkeypatch.setattr(cleanup, "_same_device", lambda st, device: st.st_ino != mount_inode)

    assert cleanup.remove_folder_tree(folder) is False
    assert sorted(os.listdir(folder)) == ["mnt"]
    assert Path(folder, "mnt", "inner", "file").read_text() == "x"

    await end_run("r")
    assert listed_folders() == [folder]
    assert Path(folder, "mnt", "inner", "file").read_text() == "x"


@pytest.mark.asyncio
async def test_failed_deletion_is_retried_at_a_later_run_end(monkeypatch, provider_home):
    now = [1000.0]
    monkeypatch.setattr(cleanup, "_monotonic", lambda: now[0])
    first = folder_path("aaaaaa")
    entry = listed(first, "r1")
    temporary_folders.set_scanned_from(first, entry.listed_at - 200)
    # Older than the first scan by more than the clock margin.
    old = write_rollout(provider_home, [rollout_line(entry.listed_at - 100, "session_meta", {"cwd": "/elsewhere"})],
                        mtime=entry.listed_at - 90)
    real_remove = cleanup.remove_folder_tree
    attempts = []

    def failing_once(path):
        attempts.append(path)
        return False if len(attempts) == 1 else real_remove(path)

    candidate_lists = []
    real_folder_used = cleanup.folder_used

    def recording(path, *args, codex_candidates, **kwargs):
        candidate_lists.append([candidate for candidate, _mtime in codex_candidates])
        return real_folder_used(path, *args, codex_candidates=codex_candidates, **kwargs)

    listed_at_times = []
    real_listing = cleanup.list_codex_candidates

    def timed_listing(*args, **kwargs):
        listed_at_times.append(time.time())
        return real_listing(*args, **kwargs)

    monkeypatch.setattr(cleanup, "remove_folder_tree", failing_once)
    monkeypatch.setattr(cleanup, "folder_used", recording)
    monkeypatch.setattr(cleanup, "list_codex_candidates", timed_listing)

    before_first_scan = time.time()
    await end_run("r1")
    assert listed_folders() == [first]
    assert candidate_lists == [[str(old)]]
    (kept,) = temporary_folders.entries()
    # The scan start is taken before the Codex listing: nothing changed after it is missed.
    assert before_first_scan <= kept.scanned_from <= listed_at_times[0]

    now[0] += cleanup.DECISION_RETRY_BACKOFF_SECONDS
    second = folder_path("bbbbbb")
    listed(second, "r2")
    await end_run("r2")

    assert not os.path.lexists(first)
    assert not os.path.lexists(second)
    assert temporary_folders.entries() == []
    assert candidate_lists[1:] == [[], []]


@pytest.mark.asyncio
async def test_outside_root_entry_is_dropped_not_deleted(tmp_path):
    other = tmp_path / "other-data" / "projectless" / "abc123"
    other.mkdir(parents=True)
    (other / "file").write_text("x")
    get_projectless_temporary_path().write_bytes(orjson.dumps({
        "folders": [{"path": str(other), "listed_at": time.time() - 100, "run_id": "old"}],
    }))
    temporary_folders.load_previous()

    await cleanup.startup_pass()

    assert (other / "file").read_text() == "x"
    assert temporary_folders.entries() == []


def write_previous(*folder_paths):
    get_projectless_temporary_path().write_bytes(orjson.dumps({
        "folders": [{"path": path, "listed_at": time.time() - 100, "run_id": "old"} for path in folder_paths],
    }))
    temporary_folders._reset_for_tests()
    temporary_folders.load_previous()


@pytest.mark.asyncio
async def test_startup_pass_ignores_folders_of_this_startup():
    previous = folder_path("aaaaaa")
    os.makedirs(previous)
    write_previous(previous)
    live = folder_path("bbbbbb")
    listed(live, "r2")
    ended = folder_path("cccccc")
    listed(ended, "r3", ended=True)

    await cleanup.startup_pass()

    assert not os.path.lexists(previous)
    assert os.path.isdir(live)
    assert os.path.isdir(ended)
    assert sorted(listed_folders()) == [live, ended]
    assert temporary_folders.startup_pass_done is True


@pytest.mark.asyncio
async def test_startup_pass_keeps_a_used_previous_folder(provider_home):
    folder = folder_path()
    os.makedirs(folder)
    write_previous(folder)
    write_transcript(claude_projects(provider_home) / exact_name(folder), [{"type": "user", "cwd": folder}])

    await cleanup.startup_pass()

    assert os.path.isdir(folder)
    assert await row_exists(folder)
    assert temporary_folders.entries() == []


@pytest.mark.asyncio
async def test_shutdown_end_defers_the_decision():
    folder = folder_path()
    listed(folder)

    cleanup.schedule_run_ended("r", shutdown=True)

    assert not cleanup._tasks
    (kept,) = temporary_folders.entries()
    assert (kept.path, kept.live) == (folder, False)
    assert os.path.isdir(folder)

    # The next startup decides.
    temporary_folders._reset_for_tests()
    temporary_folders.load_previous()
    await cleanup.startup_pass()
    assert not os.path.lexists(folder)
    assert temporary_folders.entries() == []


@pytest.mark.asyncio
async def test_cancel_all_keeps_the_entries(monkeypatch):
    folder = folder_path()
    listed(folder)
    started = threading.Event()

    def blocking(path, scanned_from, *, deadline, codex_candidates, stop):
        started.set()
        limit = time.monotonic() + 10
        while not stop.is_set() and time.monotonic() < limit:
            time.sleep(0.01)
        # Returns None: not confirmed.

    monkeypatch.setattr(cleanup, "folder_used", blocking)
    cleanup.schedule_run_ended("r")
    assert await asyncio.to_thread(started.wait, 10)

    await cleanup.cancel_all()

    assert not cleanup._tasks
    assert listed_folders() == [folder]
    assert os.path.isdir(folder)
    second = folder_path("bbbbbb")
    listed(second, "r2")
    cleanup.schedule_run_ended("r2")
    assert not cleanup._tasks


def test_remove_project_entries_under():
    from twicc.providers.claude_code import trust as claude_trust

    folder = folder_path()
    config = claude_global_config_path()
    config.write_bytes(orjson.dumps({
        "userID": "u",
        "projects": {folder: {"a": 1}, folder + "/sub": {"b": 2}, folder + "x": {"c": 3}, "/other": {"d": 4}},
    }))

    assert claude_trust.remove_project_entries_under(folder) == [folder, folder + "/sub"]

    stored = orjson.loads(config.read_bytes())
    assert stored == {"userID": "u", "projects": {folder + "x": {"c": 3}, "/other": {"d": 4}}}
    assert claude_trust.remove_project_entries_under(folder) == []


@pytest.mark.asyncio
async def test_decision_does_no_file_access_on_the_loop(monkeypatch):
    folder = folder_path()
    listed(folder)
    loop_thread = threading.current_thread()
    threads = []
    real_list = cleanup.list_codex_candidates
    real_used = cleanup.folder_used

    def listing(*args, **kwargs):
        threads.append(threading.current_thread())
        return real_list(*args, **kwargs)

    def used(*args, **kwargs):
        threads.append(threading.current_thread())
        return real_used(*args, **kwargs)

    monkeypatch.setattr(cleanup, "list_codex_candidates", listing)
    monkeypatch.setattr(cleanup, "folder_used", used)
    await end_run("r")

    assert len(threads) == 2
    assert loop_thread not in threads
    assert not os.path.lexists(folder)


@pytest.mark.asyncio
async def test_timed_out_scan_backs_off(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cleanup, "_monotonic", lambda: now[0])
    calls = {"used": 0, "listing": 0}

    def used(*args, **kwargs):
        calls["used"] += 1  # returns None: not confirmed in time

    def listing(*args, **kwargs):
        calls["listing"] += 1
        return []

    monkeypatch.setattr(cleanup, "folder_used", used)
    monkeypatch.setattr(cleanup, "list_codex_candidates", listing)
    folder = folder_path()
    listed(folder)

    await end_run("r")
    assert calls == {"used": 1, "listing": 1}
    (kept,) = temporary_folders.entries()
    assert kept.retry_after == 1000.0 + cleanup.DECISION_RETRY_BACKOFF_SECONDS == 1600.0

    for moment, run_id in ((1300.0, "o1"), (1599.0, "o2")):
        now[0] = moment
        cleanup.schedule_run_ended(run_id)
        assert not cleanup._tasks
        await cleanup.drain()
    assert calls == {"used": 1, "listing": 1}

    now[0] = 1600.0
    await end_run("o3")
    assert calls == {"used": 2, "listing": 2}
    assert os.path.isdir(folder)


@pytest.mark.asyncio
async def test_codex_tail_read_stops_at_the_listing(monkeypatch, provider_home):
    folder = folder_path()
    scanned_from = time.time()
    old = scanned_from - 3600
    filler = [rollout_line(old, "response_item", {"type": "message", "text": "x" * 1000}) for _ in range(5000)]
    recent = [
        rollout_line(scanned_from + 1, "event_msg", {"type": "task_started"}),
        rollout_line(scanned_from + 2, "response_item", {"type": "message", "text": "hello"}),
    ]
    naming = rollout_line(scanned_from + 3, "turn_context", {"cwd": folder, "model": "m"})
    read = []
    real_read = cleanup._read_chunk

    def counting(file, position, size):
        data = real_read(file, position, size)
        read.append(len(data))
        return data

    monkeypatch.setattr(cleanup, "_read_chunk", counting)

    rollout = write_rollout(provider_home, filler + recent + [naming], mtime=scanned_from + 5)
    assert rollout.stat().st_size > 5_000_000
    assert scan(folder, scanned_from, [(str(rollout), scanned_from + 5)]) is True
    assert sum(read) < 128 * 1024

    read.clear()
    write_rollout(provider_home, filler + recent, mtime=scanned_from + 5)
    assert scan(folder, scanned_from, [(str(rollout), scanned_from + 5)]) is False
    assert 0 < sum(read) < 128 * 1024


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["meta", "turn_context", "settings", "moved_out", "old_day_dir"])
async def test_codex_rollout_makes_the_folder_used(case, provider_home):
    folder = folder_path()
    entry = listed(folder)
    after = entry.listed_at + 1
    day = "2026/12/07"
    if case == "meta":
        lines = [rollout_line(after, "session_meta", {"id": "t", "cwd": folder})]
    elif case == "turn_context":
        lines = [rollout_line(after, "session_meta", {"id": "t", "cwd": "/elsewhere"}),
                 rollout_line(after, "turn_context", {"cwd": folder + "/sub"})]
    elif case == "settings":
        lines = [rollout_line(after, "session_meta", {"id": "t", "cwd": "/elsewhere"}),
                 rollout_line(after, "event_msg", {"type": "thread_settings_applied",
                                                   "thread_settings": {"cwd": folder}})]
    elif case == "moved_out":
        lines = [rollout_line(after, "session_meta", {"id": "t", "cwd": folder}),
                 rollout_line(after, "turn_context", {"cwd": "/elsewhere"})]
    else:
        day = "2026/11/07"
        lines = [rollout_line(entry.listed_at - 30 * 86400, "session_meta", {"id": "t", "cwd": "/elsewhere"}),
                 rollout_line(after, "turn_context", {"cwd": folder})]
    write_rollout(provider_home, lines, day=day, mtime=entry.listed_at + 5)

    await end_run("r")

    assert os.path.isdir(folder)
    assert await row_exists(folder)
    assert temporary_folders.entries() == []


@pytest.mark.asyncio
async def test_rollout_older_than_the_listing_is_ignored(provider_home):
    folder = folder_path()
    entry = listed(folder)
    write_rollout(provider_home, [rollout_line(entry.listed_at + 1, "session_meta", {"cwd": folder})],
                  mtime=entry.listed_at - 100)

    await end_run("r")

    assert not os.path.lexists(folder)
    assert not await row_exists(folder)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["claude", "codex"])
async def test_disabled_provider_files_still_count(provider, monkeypatch, provider_home):
    from twicc.providers import state

    monkeypatch.setattr(state, "get_enabled_providers", lambda: set())
    monkeypatch.setattr(state, "get_disabled_providers", lambda: set(Provider))
    folder = folder_path()
    entry = listed(folder)
    if provider == "claude":
        write_transcript(claude_projects(provider_home) / exact_name(folder), [{"type": "user", "cwd": folder}])
    else:
        write_rollout(provider_home, [rollout_line(entry.listed_at + 1, "session_meta", {"cwd": folder})],
                      mtime=entry.listed_at + 5)

    await end_run("r")

    assert os.path.isdir(folder)
    assert await row_exists(folder)


@pytest.mark.asyncio
async def test_scan_past_deadline_keeps_the_entry(monkeypatch):
    folder = folder_path()
    listed(folder)
    assert scan(folder, deadline=time.monotonic() - 1) is None

    monkeypatch.setattr(cleanup, "DECISION_SCAN_SECONDS", -1.0)
    await end_run("r")

    assert os.path.isdir(folder)
    (kept,) = temporary_folders.entries()
    assert kept.path == folder
    assert kept.retry_after > time.monotonic()


@pytest.mark.asyncio
async def test_startup_pass_waits_for_the_initial_sync(monkeypatch):
    gate = asyncio.Event()

    class Registry:
        async def wait_initial_sync_done(self):
            await gate.wait()

    calls = []

    async def fake_pass():
        calls.append(True)

    monkeypatch.setattr(cleanup, "startup_pass", fake_pass)
    shutdown = asyncio.Event()
    task = asyncio.create_task(cleanup.temporary_folders_startup_pass(Registry(), shutdown))
    await asyncio.sleep(0.05)
    assert calls == []
    gate.set()
    await asyncio.wait_for(task, 10)
    assert calls == [True]

    calls.clear()
    shutdown.set()
    await asyncio.wait_for(cleanup.temporary_folders_startup_pass(Registry(), shutdown), 10)
    assert calls == []


@pytest.mark.asyncio
async def test_rollout_mtime_within_the_clock_margin_counts(provider_home):
    """A file system clock behind the backend clock: the mtime is before the listing."""
    folder = folder_path()
    entry = listed(folder)
    write_rollout(provider_home, [rollout_line(entry.listed_at + 1, "turn_context", {"cwd": folder})],
                  mtime=entry.listed_at - 1)

    await end_run("r")

    assert os.path.isdir(folder)
    assert await row_exists(folder)


@pytest.mark.asyncio
async def test_failed_deletion_backs_off(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(cleanup, "_monotonic", lambda: now[0])
    calls = {"used": 0, "listing": 0}
    real_used = cleanup.folder_used
    real_listing = cleanup.list_codex_candidates

    def used(*args, **kwargs):
        calls["used"] += 1
        return real_used(*args, **kwargs)

    def listing(*args, **kwargs):
        calls["listing"] += 1
        return real_listing(*args, **kwargs)

    monkeypatch.setattr(cleanup, "folder_used", used)
    monkeypatch.setattr(cleanup, "list_codex_candidates", listing)
    monkeypatch.setattr(cleanup, "remove_folder_tree", lambda path: False)
    folder = folder_path()
    listed(folder)

    await end_run("r")
    assert calls == {"used": 1, "listing": 1}
    (kept,) = temporary_folders.entries()
    assert kept.retry_after == 1000.0 + cleanup.DECISION_RETRY_BACKOFF_SECONDS

    for moment, run_id in ((1300.0, "o1"), (1599.0, "o2")):
        now[0] = moment
        cleanup.schedule_run_ended(run_id)
        assert not cleanup._tasks
    assert calls == {"used": 1, "listing": 1}

    now[0] = 1600.0
    await end_run("o3")
    assert calls == {"used": 2, "listing": 2}
    assert listed_folders() == [folder]

    # The startup pass ignores the back-off.
    write_previous(folder)
    await cleanup.startup_pass()
    assert calls == {"used": 3, "listing": 3}


@pytest.mark.asyncio
async def test_rerun_request_survives_a_failed_decision(monkeypatch):
    gate = asyncio.Event()

    async def failing_run_ended(run_id):
        await gate.wait()
        raise RuntimeError("decision failed")

    monkeypatch.setattr(cleanup, "run_ended", failing_run_ended)
    listed(folder_path("aaaaaa"), "r1")
    cleanup.schedule_run_ended("r1")
    second = folder_path("bbbbbb")
    listed(second, "r2", ended=True)
    cleanup.schedule_run_ended("other")
    assert len(cleanup._tasks) == 1
    assert cleanup._rerun_requested is True

    gate.set()
    await cleanup.drain()

    assert not os.path.lexists(second)
    assert cleanup._rerun_requested is False


@pytest.mark.asyncio
async def test_remove_folder_tree_unlinks_a_symlinked_folder(tmp_path):
    folder = folder_path()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    os.makedirs(projectless_root(), exist_ok=True)
    os.symlink(outside, folder)
    temporary_folders.list_folder(folder, run_id="r")

    await end_run("r")

    assert not os.path.lexists(folder)
    assert (outside / "keep.txt").read_text() == "x"
    assert temporary_folders.entries() == []


def test_remove_folder_tree_skips_a_directory_replaced_during_the_walk(monkeypatch):
    folder = folder_path()
    os.makedirs(f"{folder}/sub")
    Path(folder, "sub", "file").write_text("x")
    Path(folder, "top").write_text("y")
    real_open = os.open
    swapped = []

    def swapping_open(path, flags, *args, dir_fd=None, **kwargs):
        if path == "sub" and dir_fd is not None and not swapped:
            swapped.append(True)
            os.rename("sub", "moved", src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            os.mkdir("sub", dir_fd=dir_fd)
        return real_open(path, flags, *args, dir_fd=dir_fd, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", swapping_open)
        assert cleanup.remove_folder_tree(folder) is False

    assert swapped == [True]
    assert Path(folder, "moved", "file").read_text() == "x"
    assert os.path.isdir(f"{folder}/sub")
    assert not os.path.lexists(f"{folder}/top")


def test_remove_folder_tree_stops_at_the_depth_limit():
    folder = folder_path()
    # Deeper than the recursion limit: nothing may raise out of the walk.
    os.makedirs(folder)
    deepest = folder
    for _ in range(1100):  # a loop: ``os.makedirs`` itself recurses per level
        deepest = os.path.join(deepest, "d")
        os.mkdir(deepest)
    Path(deepest, "file").write_text("x")
    try:
        assert cleanup.remove_folder_tree(folder) is False
        assert Path(deepest, "file").is_file()
        assert os.path.isdir(os.path.join(folder, *(["d"] * cleanup._MAX_TREE_DEPTH)))
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_zst_rollout_is_read_and_its_decode_can_be_stopped(monkeypatch, provider_home):
    import zstandard

    folder = folder_path()
    scanned_from = time.time()
    rollout = provider_home.codex / "sessions" / "2026" / "12" / "07" / "rollout-2026-12-07T10-00-00-x.jsonl.zst"
    rollout.parent.mkdir(parents=True)
    rollout.write_bytes(zstandard.ZstdCompressor().compress(
        rollout_line(scanned_from + 1, "session_meta", {"cwd": folder}) + b"\n"))
    candidates = [(str(rollout), scanned_from + 5)]
    assert scan(folder, scanned_from, candidates) is True

    stop = threading.Event()
    real_prepare = cleanup.prepare_rollout

    def stopping(path, *, stop=None):
        outer.set()  # cancel_all during the decode
        return real_prepare(path, stop=stop)

    outer = stop
    monkeypatch.setattr(cleanup, "prepare_rollout", stopping)
    assert cleanup.folder_used(folder, scanned_from, deadline=time.monotonic() + 30,
                               codex_candidates=candidates, stop=stop) is None


def test_codex_candidates_follow_directory_links(tmp_path, provider_home):
    folder = folder_path()
    sessions = provider_home.codex / "sessions"
    sessions.mkdir()
    elsewhere = tmp_path / "elsewhere-2026"
    (elsewhere / "12" / "07").mkdir(parents=True)
    rollout = elsewhere / "12" / "07" / "rollout-2026-12-07T10-00-00-x.jsonl"
    rollout.write_bytes(rollout_line(time.time(), "session_meta", {"cwd": folder}) + b"\n")
    os.symlink(elsewhere, sessions / "2026")
    os.symlink(sessions, elsewhere / "loop")  # a cycle is walked once

    candidates = cleanup.list_codex_candidates(0.0, deadline=time.monotonic() + 30, stop=threading.Event())

    assert [Path(path).name for path, _mtime in candidates] == [rollout.name]
    assert scan(folder, 0.0, candidates) is True


def test_claude_directory_link_is_read_not_removed(tmp_path, provider_home):
    folder = folder_path()
    target = tmp_path / "claude-target"
    write_transcript(target, [{"type": "summary"}])
    projects = claude_projects(provider_home)
    projects.mkdir(parents=True)
    os.symlink(target, projects / exact_name(folder))

    assert scan(folder) is True
    cleanup.remove_provider_leftovers(folder, None)
    assert (projects / exact_name(folder)).is_symlink()
    assert len(list(target.iterdir())) == 1


def test_codex_listing_stats_only_linked_directories(monkeypatch, provider_home):
    for day in ("2026/11/30", "2026/12/01", "2026/12/07"):
        write_rollout(provider_home, [rollout_line(time.time(), "session_meta", {"cwd": "/x"})], day=day)
    stats = []
    real_stat = os.stat

    def counting(path, *args, **kwargs):
        stats.append(str(path))
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", counting)
    candidates = cleanup.list_codex_candidates(0.0, deadline=time.monotonic() + 30, stop=threading.Event())

    assert len(candidates) == 3
    # The root only: no directory here is reached through a link.
    assert stats == [str(provider_home.codex / "sessions")]


def test_scan_checks_are_bounded_in_bytes(monkeypatch, provider_home):
    folder = folder_path()
    long_line = {"type": "user", "cwd": "/elsewhere", "text": "x" * (3 * 1024 * 1024)}
    write_transcript(claude_projects(provider_home) / (prefix_name(folder) + "sub"),
                     [long_line, {"type": "user", "cwd": folder + "/sub"}])
    checks = []
    real_check = cleanup._check_scan

    def counting(scan_stop):
        checks.append(True)
        real_check(scan_stop)

    monkeypatch.setattr(cleanup, "_check_scan", counting)
    assert scan(folder) is True
    # One 3 MiB line: checked at least once per MiB read.
    assert len(checks) >= 4

    # A bound that passes inside the long line stops the read.
    checks.clear()
    stop = threading.Event()

    def stopping(scan_stop):
        checks.append(True)
        if len(checks) == 2:
            stop.set()
        real_check(scan_stop)

    monkeypatch.setattr(cleanup, "_check_scan", stopping)
    assert cleanup.folder_used(folder, 0.0, deadline=time.monotonic() + 30, codex_candidates=[], stop=stop) is None
    assert len(checks) == 2


def test_forward_line_reader_matches_split(monkeypatch):
    import io
    import random

    for size in (1, 2, 3, 7, 64):
        monkeypatch.setattr(cleanup, "_FORWARD_CHUNK_SIZE", size)
        for _ in range(200):
            data = bytes(random.choice(b"ab\n") for _ in range(random.randint(0, 20)))
            expected = data.split(b"\n")
            if data.endswith(b"\n") or not data:
                expected = expected[:-1]
            stop = cleanup._ScanStop(threading.Event(), time.monotonic() + 30)
            assert list(cleanup._lines_forward(io.BytesIO(data), stop)) == expected, (size, data)


def test_leftovers_are_not_removed_through_a_linked_exact_directory(tmp_path, provider_home):
    folder = folder_path()
    run_id = str(uuid.uuid4())
    outside = tmp_path / "outside-exact"
    (outside / run_id / "subagents").mkdir(parents=True)
    (outside / run_id / "subagents" / "agent-x.meta.json").write_bytes(b"{}")
    (outside / "memory").mkdir()
    projects = claude_projects(provider_home)
    projects.mkdir(parents=True)
    os.symlink(outside, projects / exact_name(folder))

    cleanup.remove_provider_leftovers(folder, run_id)

    assert (projects / exact_name(folder)).is_symlink()
    assert (outside / run_id / "subagents" / "agent-x.meta.json").is_file()
    assert (outside / "memory").is_dir()


# --- final review fixes --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_folder_made_normal_during_the_deletion_keeps_its_provider_entries(monkeypatch, provider_home):
    """A watcher row that lands after the re-check: the folder is normal, its config entries stay."""
    folder = folder_path()
    listed(folder)
    config = claude_global_config_path()
    config.write_bytes(orjson.dumps({"projects": {folder: {"hasTrustDialogAccepted": True}}}))
    real_remove = cleanup.remove_folder_tree

    def made_normal_during_the_removal(path):
        # What the watcher does when it records a session of the folder.
        temporary_folders.note_used(path)
        return real_remove(path)

    codex_cleared = []

    async def codex_entries(path):
        codex_cleared.append(path)

    monkeypatch.setattr(cleanup, "remove_folder_tree", made_normal_during_the_removal)
    monkeypatch.setattr(cleanup, "remove_codex_entries_under", codex_entries)

    await end_run("r")

    assert codex_cleared == []
    assert orjson.loads(config.read_bytes())["projects"] == {folder: {"hasTrustDialogAccepted": True}}
    assert temporary_folders.entries() == []


def test_remove_folder_tree_skips_a_folder_replaced_before_its_open(monkeypatch):
    folder = folder_path()
    os.makedirs(folder)
    Path(folder, "file").write_text("x")
    moved = folder_path("moved1")
    real_open = os.open
    swapped = []

    def swapping_open(path, flags, *args, dir_fd=None, **kwargs):
        if path == folder and dir_fd is None and not swapped:
            swapped.append(True)
            os.rename(folder, moved)
            os.mkdir(folder)
            Path(folder, "new").write_text("y")
        return real_open(path, flags, *args, dir_fd=dir_fd, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", swapping_open)
        assert cleanup.remove_folder_tree(folder) is False

    assert swapped == [True]
    assert Path(folder, "new").read_text() == "y"
    assert Path(moved, "file").read_text() == "x"


def mountinfo_escape(path):
    return path.replace("\\", "\\134").replace(" ", "\\040").replace("\t", "\\011").replace("\n", "\\012")


def fake_mountinfo(monkeypatch, tmp_path, *mount_points):
    """Make the deletion read a mount table with ``mount_points`` (a same-device bind mount has no other sign)."""
    lines = ["22 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw"]
    lines += [
        f"{30 + index} 22 8:1 /source{index} {mountinfo_escape(point)} rw,relatime shared:1 - ext4 /dev/sda1 rw"
        for index, point in enumerate(mount_points)
    ]
    path = tmp_path / "mountinfo"
    path.write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(cleanup, "_MOUNTINFO_PATH", str(path))


@pytest.mark.asyncio
async def test_remove_folder_tree_never_enters_a_same_device_mount_point(monkeypatch, tmp_path):
    folder = folder_path()
    listed(folder)
    real = os.path.realpath(folder)
    for name in ("mnt", "with space"):
        os.makedirs(f"{folder}/deep/{name}/inner")
        Path(folder, "deep", name, "inner", "file").write_text(name)
    os.makedirs(f"{folder}/plain")
    Path(folder, "plain", "file").write_text("x")
    fake_mountinfo(monkeypatch, tmp_path, f"{real}/deep/mnt", f"{real}/deep/with space", "/elsewhere")

    assert cleanup.remove_folder_tree(folder) is False

    assert sorted(os.listdir(folder)) == ["deep"]
    assert sorted(os.listdir(f"{folder}/deep")) == ["mnt", "with space"]
    for name in ("mnt", "with space"):
        assert Path(folder, "deep", name, "inner", "file").read_text() == name

    # The "deletion failed" path: kept in the list, retried after the back-off.
    now = [1000.0]
    monkeypatch.setattr(cleanup, "_monotonic", lambda: now[0])
    await end_run("r")
    (kept,) = temporary_folders.entries()
    assert kept.path == folder
    assert kept.retry_after == 1000.0 + cleanup.DECISION_RETRY_BACKOFF_SECONDS
    assert Path(folder, "deep", "mnt", "inner", "file").read_text() == "mnt"


def test_remove_folder_tree_refuses_a_same_device_mount_point_folder(monkeypatch, tmp_path):
    folder = folder_path()
    os.makedirs(folder)
    Path(folder, "file").write_text("x")
    fake_mountinfo(monkeypatch, tmp_path, os.path.realpath(folder))

    assert cleanup.remove_folder_tree(folder) is False
    assert Path(folder, "file").read_text() == "x"


def test_remove_folder_tree_without_a_mount_table_deletes_as_before(monkeypatch, tmp_path):
    """No ``/proc`` (not Linux): the device check alone, as before."""
    folder = folder_path()
    os.makedirs(f"{folder}/sub")
    Path(folder, "sub", "file").write_text("x")
    monkeypatch.setattr(cleanup, "_MOUNTINFO_PATH", str(tmp_path / "missing"))

    assert cleanup.remove_folder_tree(folder) is True
    assert not os.path.lexists(folder)
