"""Temporary folders: the list of folders that ephemeral runs create.

Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.2.
"""

import asyncio
import os
from pathlib import Path
from unittest.mock import Mock

import orjson
import pytest
from asgiref.sync import sync_to_async

from twicc import projectless
from twicc.core.enums import Provider
from twicc.core.models import ProjectlessFolder, Session
from twicc.core.services import projectless_folders as folders, temporary_folders
from twicc.paths import get_projectless_temporary_path
from twicc.projectless import projectless_root
from twicc.projects import ensure_projectless_project_sync
from twicc.provider_homes import claude_global_config_path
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
