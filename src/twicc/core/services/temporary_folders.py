"""Temporary projectless folders: the folders that ephemeral runs create.

A temporary folder is a session folder that an ephemeral run creates and that
TwiCC may delete after the run. It has no :class:`~twicc.core.models.ProjectlessFolder`
row and no provider trust entry. It stays in the list until one of these
happens: TwiCC deletes it, a recorded session uses it (it becomes a normal
folder, :func:`note_used`), or its creation fails.

The list lives in memory, guarded by a thread lock (callers run on the event
loop and in DB worker threads), and is written whole to
:func:`twicc.paths.get_projectless_temporary_path` at each change, inside the
lock. The write has no ``fsync``: after a power loss the file can miss an
entry, and that folder is then never deleted (the safe direction). Every
function here blocks on the file write: an async caller goes through
``asyncio.to_thread``.

At startup, :func:`load_previous` reads the file: its entries are the
"previous" folders, the only ones the startup pass decides on.

Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.2.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from typing import NamedTuple

import orjson

from twicc.atomic_json import atomic_write_json
from twicc.paths import get_projectless_temporary_path
from twicc.projectless import projectless_root, require_session_folder, session_folder_of

logger = logging.getLogger(__name__)


class TemporaryFolder(NamedTuple):
    """One listed temporary folder.

    ``path``, ``listed_at`` and ``run_id`` are in the list file.
    ``scanned_from`` and ``retry_after`` are in memory only: a reloaded entry
    starts at its ``listed_at`` and ``0.0``.
    """

    path: str
    listed_at: float
    run_id: str | None
    previous: bool  # listed before this startup (read by load_previous)
    live: bool  # its run did not end yet
    scanned_from: float
    retry_after: float


_lock = threading.Lock()
_folders: dict[str, TemporaryFolder] = {}

# Set by the startup pass once it has decided on every previous folder.
# Rebound by assignment: read it as ``temporary_folders.startup_pass_done``,
# never import the name (an imported copy keeps its old value).
startup_pass_done: bool = False


# --- persistence (caller holds _lock) -----------------------------------------


def _write_locked() -> None:
    atomic_write_json(get_projectless_temporary_path(), {
        "folders": [
            {"path": entry.path, "listed_at": entry.listed_at, "run_id": entry.run_id}
            for entry in _folders.values()
        ],
    })


def _write_or_log_locked() -> None:
    """Write the list; a failure is logged, the in-memory state stays.

    The next successful write persists the whole state again.
    """
    try:
        _write_locked()
    except OSError:
        logger.exception("Failed to write the temporary folder list")


def _read_file() -> list[TemporaryFolder]:
    path = get_projectless_temporary_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    except OSError:
        logger.warning("Cannot read %s: the temporary folder list is empty", path, exc_info=True)
        return []
    try:
        data = orjson.loads(raw)
        stored = data["folders"]
        if not isinstance(stored, list):
            raise TypeError("folders is not a list")
    except (orjson.JSONDecodeError, TypeError, KeyError) as exc:
        logger.warning("Corrupt %s (%s): the temporary folder list is empty", path, exc)
        return []

    result = []
    for item in stored:
        folder = item.get("path") if isinstance(item, dict) else None
        listed_at = item.get("listed_at") if isinstance(item, dict) else None
        run_id = item.get("run_id") if isinstance(item, dict) else None
        if (not isinstance(folder, str) or not folder
                or isinstance(listed_at, bool) or not isinstance(listed_at, (int, float))
                or (run_id is not None and not isinstance(run_id, str))):
            logger.warning("Ignored invalid entry in %s: %r", path, item)
            continue
        result.append(TemporaryFolder(
            path=folder, listed_at=float(listed_at), run_id=run_id or None,
            previous=True, live=False, scanned_from=float(listed_at), retry_after=0.0,
        ))
    return result


# --- list ----------------------------------------------------------------------


def load_previous() -> None:
    """Read the list file at startup: every entry becomes a previous, ended folder.

    A missing or corrupt file reads as an empty list (a corrupt one is logged).
    An entry already in memory is kept as it is.
    """
    stored = _read_file()
    with _lock:
        for entry in stored:
            _folders.setdefault(entry.path, entry)


def list_folder(folder: str, *, run_id: str) -> bool:
    """Add a live folder to the list and write it. False when already listed.

    The test and the add are atomic. When the write fails, the entry is
    removed and the error is raised.
    """
    with _lock:
        if folder in _folders:
            return False
        listed_at = time.time()
        _folders[folder] = TemporaryFolder(
            path=folder, listed_at=listed_at, run_id=run_id,
            previous=False, live=True, scanned_from=listed_at, retry_after=0.0,
        )
        try:
            _write_locked()
        except BaseException:
            del _folders[folder]
            raise
    return True


def drop(folder: str) -> None:
    """Remove a folder from the list and write the list (nothing when not listed)."""
    with _lock:
        if _folders.pop(folder, None) is not None:
            _write_or_log_locked()


def _drop_own(folder: str, run_id: str) -> None:
    """Remove the entry of ``folder`` only when it is the live entry of ``run_id``."""
    with _lock:
        entry = _folders.get(folder)
        if entry is not None and not entry.previous and entry.run_id == run_id:
            del _folders[folder]
            _write_or_log_locked()


def note_used(folder: str) -> None:
    """A recorded session uses ``folder``: it becomes a normal folder and leaves the list.

    Never awaits and never touches the DB. Costs one dict lookup, without
    the lock, when the folder is not listed (the normal path: every
    projectless row the watcher and the initial sync create).
    """
    if folder not in _folders:
        return
    drop(folder)


def is_temporary(path: str | None) -> bool:
    """Return whether ``path`` is a listed folder or a path inside one."""
    folder = session_folder_of(path)
    return folder is not None and folder in _folders


def entries() -> list[TemporaryFolder]:
    """Return a snapshot of the listed folders."""
    with _lock:
        return list(_folders.values())


def get_by_run(run_id: str | None) -> TemporaryFolder | None:
    """Return the entry listed by the run ``run_id`` in this process, or None.

    No ``run_id`` never matches, and a previous entry is never returned.
    """
    if not run_id:
        return None
    with _lock:
        return _find_run_locked(run_id)


def _find_run_locked(run_id: str) -> TemporaryFolder | None:
    for entry in _folders.values():
        if not entry.previous and entry.run_id == run_id:
            return entry
    return None


def mark_ended(run_id: str | None) -> TemporaryFolder | None:
    """Mark the folder of the run ``run_id`` as ended and return its entry.

    None when no entry of this process has this run id, or when it is already
    ended: two hooks that see the same end schedule one decision.
    """
    if not run_id:
        return None
    with _lock:
        entry = _find_run_locked(run_id)
        if entry is None or not entry.live:
            return None
        ended = entry._replace(live=False)
        _folders[entry.path] = ended
        return ended


def _set_field(folder: str, **values: float) -> None:
    with _lock:
        entry = _folders.get(folder)
        if entry is not None:
            _folders[folder] = entry._replace(**values)


def set_scanned_from(folder: str, value: float) -> None:
    """Set the in-memory scan start of a listed folder (not written to the file)."""
    _set_field(folder, scanned_from=value)


def set_retry_after(folder: str, value: float) -> None:
    """Set the in-memory retry time of a listed folder (not written to the file)."""
    _set_field(folder, retry_after=value)


# --- creation --------------------------------------------------------------------


def _create_sync(folder: str, run_id: str) -> None:
    if not list_folder(folder, run_id=run_id):
        # The entry belongs to another creation: touch nothing.
        raise FileExistsError(f"Temporary folder already listed: {folder!r}")
    try:
        os.makedirs(projectless_root(), exist_ok=True)
        os.mkdir(folder)
    except OSError:
        # An existing folder is not temporary: drop the entry, delete nothing.
        _drop_own(folder, run_id)
        raise


async def create_temporary_folder(folder: str, *, run_id: str) -> None:
    """List a session folder as temporary, then create it on disk.

    Writes no ``ProjectlessFolder`` row and no provider trust entry. Raises
    ``FileExistsError`` when the folder is already listed or already exists
    (an existing folder leaves no entry), ``ValueError`` for a path that is
    not a session folder, and any other ``OSError`` of the creation (its
    entry dropped).
    """
    require_session_folder(folder)
    await asyncio.to_thread(_create_sync, folder, run_id)


# --- tests -----------------------------------------------------------------------


def _reset_for_tests() -> None:
    """Empty the in-memory list and clear the startup flag."""
    global startup_pass_done
    with _lock:
        _folders.clear()
    startup_pass_done = False


__all__ = [
    "TemporaryFolder",
    "create_temporary_folder",
    "drop",
    "entries",
    "get_by_run",
    "is_temporary",
    "list_folder",
    "load_previous",
    "mark_ended",
    "note_used",
    "set_retry_after",
    "set_scanned_from",
]
