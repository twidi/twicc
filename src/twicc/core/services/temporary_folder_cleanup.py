"""Decide, after an ephemeral run, whether its temporary folder goes or stays.

A temporary folder (:mod:`twicc.core.services.temporary_folders`) is "used"
when a recorded session ran in it, or in a path inside it, at any time. A
used folder becomes a normal projectless folder (it gets its
``ProjectlessFolder`` row). An unused one is deleted, with the provider
leftovers that can be proved to belong to it.

The decision runs:

- at the end of an ephemeral run (:func:`schedule_run_ended`), in a tracked
  background task: for the run's own folder, then as a retry for every other
  folder that is still listed and ended;
- once at startup (:func:`startup_pass`), for the folders listed before this
  startup, after the initial sync of the providers.

One ``asyncio.Lock`` serializes every decision. Each file access runs in a
worker thread, each DB read through ``sync_to_async``: nothing blocks the
event loop. The decision never runs inside a manager lock, a DEAD callback or
a creation request.

Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.2.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import stat
import threading
import time
import tomllib
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

import orjson
from asgiref.sync import sync_to_async

from twicc import backend_stop
from twicc.core.enums import Provider
from twicc.core.models import ProjectlessFolder
from twicc.core.services import temporary_folders
from twicc.core.services.projectless_folders import ensure_folder_sync
from twicc.paths import CLAUDE_FOLDER_NAME_MAX, claude_folder_stem, project_id_for_move
from twicc.projectless import projectless_root, session_folder_of
from twicc.provider_homes import claude_projects_dir, codex_sessions_dir
from twicc.providers.codex.rollout_sources import RolloutSourceError, is_rollout_path, prepare_rollout
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.thread_lanes import thread_lane_task

logger = logging.getLogger(__name__)

# Bound of the file scans of one decision task (the Codex listing included).
DECISION_SCAN_SECONDS = 30.0
# A decision that could not conclude in time is not retried at run ends before this delay.
DECISION_RETRY_BACKOFF_SECONDS = 600.0
# Margin for clock skew on the Codex rollout times: the line timestamps, and the
# file mtimes (a coarse kernel clock, or a network file system server clock).
_TIMESTAMP_MARGIN_SECONDS = 60.0
# Deepest directory level the deletion enters (one open fd per level): deeper
# content stays and the folder is kept.
_MAX_TREE_DEPTH = 128
# The mount table of this process (Linux), read once per deletion: a bind mount
# of a directory of the same file system has the folder's ``st_dev``.
_MOUNTINFO_PATH = "/proc/self/mountinfo"
# An escaped byte of a mount table path (``\040`` for a space).
_MOUNTINFO_ESCAPE = re.compile(rb"\\([0-7]{3})")
# Bytes read between two checks of the scan bound in a forward read (a line
# can be several MiB: the read goes by chunks, not by lines).
_FORWARD_CHUNK_SIZE = 1024 * 1024
# Backward read size of a Codex rollout.
_TAIL_CHUNK_SIZE = 64 * 1024
# A leftover file larger than this is not read for a proof (leftovers are small).
_PROOF_READ_MAX = 16 * 1024 * 1024
_TIMESTAMP_PREFIX = b'{"timestamp":"'
# Bytes that can continue a path segment: a folder path followed by one of
# them names another path (``<folder>-x``, ``<folder>.x``, ``<folder>x``).
_PATH_NAME_BYTES = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-") | frozenset(range(0x80, 0x100))

# Monotonic clock of the decisions and of the scan deadlines (patched by tests).
_monotonic = time.monotonic

_tasks: set[asyncio.Task] = set()
_closed = False
_rerun_requested = False
# Set by :func:`cancel_all`: a scan running in a worker thread stops at its next check.
_stop_scans = threading.Event()
_decision_lock = asyncio.Lock()


# --- "used" check ------------------------------------------------------------------


class _ScanStop:
    """``is_set()`` is True once ``stop`` is set or the monotonic ``deadline`` passed.

    Has the interface of ``threading.Event.is_set`` that ``prepare_rollout`` checks.
    """

    def __init__(self, stop: threading.Event, deadline: float) -> None:
        self._stop = stop
        self._deadline = deadline

    def is_set(self) -> bool:
        return self._stop.is_set() or _monotonic() > self._deadline


def _check_scan(scan_stop: _ScanStop) -> None:
    if scan_stop.is_set():
        raise InterruptedError("Temporary folder scan stopped")


def _claude_names(folder: str) -> tuple[str, str]:
    """Return the exact Claude Code folder name of ``folder`` and the prefix of the paths inside it."""
    exact = project_id_for_move(Provider.CLAUDE_CODE, folder)
    prefix = (claude_folder_stem(folder) + "-")[:CLAUDE_FOLDER_NAME_MAX]
    return exact, prefix


def _claude_directories(folder: str, *, follow_links: bool) -> tuple[str, list[tuple[str, str]]]:
    """Return the exact name and the ``(name, path)`` of the Claude Code directories keyed on ``folder``.

    A directory matches when its name is the exact name or starts with the
    prefix. A link to a directory matches only with ``follow_links`` (the
    "used" check reads through it; the removal never follows one). Raises
    ``OSError`` except when the projects directory does not exist.
    """
    exact, prefix = _claude_names(folder)
    try:
        with os.scandir(claude_projects_dir()) as entries:
            matches = [
                (entry.name, entry.path) for entry in entries
                if (entry.name == exact or entry.name.startswith(prefix)) and entry.is_dir(follow_symlinks=follow_links)
            ]
    except FileNotFoundError:
        return exact, []
    return exact, matches


def _raise(error: OSError) -> None:
    raise error


def _transcripts(directory: str) -> Iterator[str]:
    """Yield the ``*.jsonl`` files under ``directory``, at any depth (links not followed)."""
    for current, _dirs, files in os.walk(directory, onerror=_raise):
        for name in files:
            if name.endswith(".jsonl"):
                yield os.path.join(current, name)


def _has_transcript(directory: str) -> bool:
    return next(_transcripts(directory), None) is not None


def _in_folder(value: object, folder: str) -> bool:
    return isinstance(value, str) and session_folder_of(value) == folder


def _lines_forward(file: BinaryIO, scan_stop: _ScanStop) -> Iterator[bytes]:
    """Yield the lines of ``file`` in order, read by chunks; checks ``scan_stop`` before each chunk.

    The check interval is bounded in bytes, whatever the line lengths
    (``InterruptedError`` when the bound passes).
    """
    # Pieces of the line being completed, in order.
    pieces: list[bytes] = []
    while True:
        _check_scan(scan_stop)
        chunk = file.read(_FORWARD_CHUNK_SIZE)
        if not chunk:
            break
        cut = chunk.find(b"\n")
        if cut < 0:
            pieces.append(chunk)
            continue
        pieces.append(chunk[:cut])
        yield b"".join(pieces)
        segments = chunk[cut + 1:].split(b"\n")
        yield from segments[:-1]
        pieces = [segments[-1]]
    # A last line without a newline; nothing after a final newline.
    last = b"".join(pieces)
    if last:
        yield last


def _claude_transcript_in_folder(path: str, folder: str, needle: bytes, scan_stop: _ScanStop) -> bool:
    """Return whether one line of a Claude Code transcript states a cwd in ``folder``.

    Any line counts: the top-level ``cwd``, or the ``relocatedCwd`` of a
    ``relocated`` line, so a session that moved out still counts. Raises
    ``InterruptedError`` when the scan bound passes during the read.
    """
    with open(path, "rb") as file:
        for line in _lines_forward(file, scan_stop):
            if needle not in line:
                continue
            try:
                parsed = orjson.loads(line)
            except orjson.JSONDecodeError:
                continue
            if not isinstance(parsed, dict):
                continue
            if _in_folder(parsed.get("cwd"), folder):
                return True
            if parsed.get("type") == "relocated" and _in_folder(parsed.get("relocatedCwd"), folder):
                return True
    return False


def _codex_line_in_folder(line: bytes, folder: str, needle: bytes) -> bool:
    """Return whether a Codex rollout line states a cwd in ``folder``."""
    if needle not in line:
        return False
    try:
        parsed = orjson.loads(line)
    except orjson.JSONDecodeError:
        return False
    if not isinstance(parsed, dict):
        return False
    payload = parsed.get("payload")
    if not isinstance(payload, dict):
        return False
    line_type = parsed.get("type")
    if line_type in ("session_meta", "turn_context"):
        return _in_folder(payload.get("cwd"), folder)
    if line_type == "event_msg" and payload.get("type") == "thread_settings_applied":
        settings = payload.get("thread_settings")
        return isinstance(settings, dict) and _in_folder(settings.get("cwd"), folder)
    return False


def _leading_timestamp(line: bytes) -> float | None:
    """Return the epoch of the leading ``{"timestamp":"<ISO 8601>"`` of a rollout line, or None."""
    if not line.startswith(_TIMESTAMP_PREFIX):
        return None
    start = len(_TIMESTAMP_PREFIX)
    end = line.find(b'"', start, start + 64)
    if end < 0:
        return None
    try:
        moment = datetime.fromisoformat(line[start:end].decode("ascii"))
    except (ValueError, UnicodeDecodeError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def _read_chunk(file: BinaryIO, position: int, size: int) -> bytes:
    file.seek(position)
    return file.read(size)


def _lines_backward(file: BinaryIO, scan_stop: _ScanStop | None = None) -> Iterator[bytes]:
    """Yield the lines of ``file`` from the last one to the first, read in chunks from the end.

    Checks ``scan_stop`` before each chunk (``InterruptedError``).
    """
    position = file.seek(0, os.SEEK_END)
    # Pieces of the line being completed, latest piece first.
    pieces: list[bytes] = []
    while position > 0:
        if scan_stop is not None:
            _check_scan(scan_stop)
        size = min(_TAIL_CHUNK_SIZE, position)
        position -= size
        chunk = _read_chunk(file, position, size)
        cut = chunk.rfind(b"\n")
        if cut < 0:
            pieces.append(chunk)
            continue
        pieces.append(chunk[cut + 1:])
        yield b"".join(reversed(pieces))
        segments = chunk[:cut].split(b"\n")
        yield from reversed(segments[1:])
        pieces = [segments[0]]
    yield b"".join(reversed(pieces))


def _codex_rollout_in_folder(
    path: str, folder: str, needle: bytes, scanned_from: float, scan_stop: _ScanStop,
) -> bool:
    """Return whether a Codex rollout states a cwd in ``folder``, in the lines written since ``scanned_from``.

    A plain rollout is read backward and the read stops at the first line
    older than ``scanned_from`` (less a margin). A compressed one is read
    whole. Raises ``InterruptedError`` when the scan bound passes.
    """
    if path.endswith(".zst"):
        # ``prepare_rollout`` checks ``scan_stop`` during the decode.
        with prepare_rollout(Path(path), stop=scan_stop) as source, open(source.read_path, "rb") as file:
            return any(_codex_line_in_folder(line, folder, needle) for line in _lines_forward(file, scan_stop))
    cutoff = scanned_from - _TIMESTAMP_MARGIN_SECONDS
    with open(path, "rb") as file:
        for line in _lines_backward(file, scan_stop):
            if _codex_line_in_folder(line, folder, needle):
                return True
            moment = _leading_timestamp(line)
            if moment is not None and moment < cutoff:
                return False
    return False


def list_codex_candidates(since: float, *, deadline: float, stop: threading.Event) -> list[tuple[str, float]] | None:
    """Return ``(path, st_mtime)`` of the Codex rollouts changed since ``since``.

    One walk of every day directory of ``codex_sessions_dir()`` (Codex appends
    to a rollout in the day directory of its creation). Links are followed;
    only the directories reached through a link (and the root) cost a
    ``stat``, to walk each of them once: this breaks the cycles that go
    through a link. A cycle through a bind mount has no link: ``deadline``
    bounds it. The caller passes ``since`` with its clock margin. None when
    ``deadline`` (monotonic) passes, when ``stop`` is set (both checked
    between directories), or when a directory cannot be read. A missing
    sessions directory lists nothing.
    """
    candidates: list[tuple[str, float]] = []
    root = str(codex_sessions_dir())
    # (path, reached through a link)
    pending = [(root, True)]
    visited: set[tuple[int, int]] = set()
    while pending:
        if stop.is_set() or _monotonic() > deadline:
            return None
        directory, through_link = pending.pop()
        try:
            if through_link:
                directory_stat = os.stat(directory)
                identity = (directory_stat.st_dev, directory_stat.st_ino)
                if identity in visited:
                    continue
                visited.add(identity)
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.is_dir():
                        pending.append((entry.path, entry.is_symlink()))
                    elif is_rollout_path(Path(entry.name)):
                        try:
                            mtime = entry.stat().st_mtime
                        except FileNotFoundError:
                            continue
                        if mtime >= since:
                            candidates.append((entry.path, mtime))
        except FileNotFoundError:
            continue
        except OSError:
            logger.debug("Cannot list %s", directory, exc_info=True)
            return None
    return candidates


def folder_used(
    folder: str,
    scanned_from: float,
    *,
    deadline: float,
    codex_candidates: list[tuple[str, float]],
    stop: threading.Event,
) -> bool | None:
    """Return whether a recorded session used ``folder``, from the provider files.

    Sync: run it off the event loop. Reads the provider files whatever the
    provider state. Claude Code: the directories keyed on the folder (a
    transcript in the exact one, or a transcript line with a cwd in the
    folder). Codex: the lines written since ``scanned_from`` in
    ``codex_candidates``. None when ``deadline`` (monotonic) passes or
    ``stop`` is set (both checked between files), and on a read error other
    than a file that vanished.
    """
    needle = orjson.dumps(os.path.basename(folder))[1:-1]
    scan_stop = _ScanStop(stop, deadline)

    if scan_stop.is_set():
        return None
    try:
        exact, directories = _claude_directories(folder, follow_links=True)
        for name, directory in directories:
            for transcript in _transcripts(directory):
                if scan_stop.is_set():
                    return None
                if name == exact:
                    return True
                try:
                    if _claude_transcript_in_folder(transcript, folder, needle, scan_stop):
                        return True
                except FileNotFoundError:
                    continue
    except OSError:  # InterruptedError (the scan bound) included
        logger.debug("Cannot read the Claude Code directories of %s", folder, exc_info=True)
        return None

    # The same clock margin as the listing: a file system clock can lag.
    oldest_mtime = scanned_from - _TIMESTAMP_MARGIN_SECONDS
    for path, mtime in codex_candidates:
        if mtime < oldest_mtime:
            continue
        if scan_stop.is_set():
            return None
        try:
            if _codex_rollout_in_folder(path, folder, needle, scanned_from, scan_stop):
                return True
        except FileNotFoundError:
            continue
        except (RolloutSourceError, OSError):  # InterruptedError (the scan bound) included
            logger.debug("Cannot read the Codex rollout %s", path, exc_info=True)
            return None
    return False


# --- deletion ------------------------------------------------------------------------


def _same_device(st: os.stat_result, device: int) -> bool:
    return st.st_dev == device


def _remove_entry(remove: Callable[[], None], dir_fd: int, made_writable: list[bool]) -> None:
    """Run ``remove``; on a ``PermissionError``, make the containing directory writable once and retry."""
    try:
        remove()
    except PermissionError:
        if made_writable[0]:
            raise
        made_writable[0] = True
        os.chmod(dir_fd, os.fstat(dir_fd).st_mode | 0o300)
        remove()


def _mount_points_under(real_folder: str) -> frozenset[str] | None:
    """Return the mount points at or under ``real_folder`` (a real path), from the mount table.

    Empty without a mount table (not Linux): the device check alone applies.
    None when the table exists but cannot be read.
    """
    try:
        with open(_MOUNTINFO_PATH, "rb") as file:
            table = file.read()
    except FileNotFoundError:
        return frozenset()
    except OSError:
        logger.warning("Cannot read the mount table %s", _MOUNTINFO_PATH, exc_info=True)
        return None
    inside = real_folder + "/"
    points = set()
    for line in table.splitlines():
        fields = line.split(b" ", 5)
        if len(fields) < 5:
            continue
        raw = fields[4]
        if b"\\" in raw:
            raw = _MOUNTINFO_ESCAPE.sub(lambda match: bytes((int(match.group(1), 8),)), raw)
        point = os.fsdecode(raw)
        if point == real_folder or point.startswith(inside):
            points.add(point)
    return frozenset(points)


def _clear_dir(
    dir_fd: int, device: int, depth: int = 0, *, path: str = "", mount_points: frozenset[str] = frozenset(),
) -> bool:
    """Remove everything in the open directory ``dir_fd``; True when it is empty.

    Links are removed, never followed. A directory on another device, a mount
    point (one of ``mount_points``, real paths; ``path`` is the real path of
    ``dir_fd``), one replaced between its ``stat`` and its ``open``, or one
    deeper than :data:`_MAX_TREE_DEPTH` (bounds the recursion and the open
    fds) is left in place. An error on one entry is logged and the walk goes on.
    """
    cleared = True
    made_writable = [False]
    with os.scandir(dir_fd) as entries:
        names = [entry.name for entry in entries]
    for name in names:
        # Built only when a mount point is under the folder (the rare case).
        entry_path = f"{path}/{name}" if mount_points else ""
        try:
            if entry_path in mount_points:
                logger.debug("Not entering the mount point %s", entry_path)
                cleared = False
                continue
            st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            if not stat.S_ISDIR(st.st_mode):
                _remove_entry(lambda name=name: os.unlink(name, dir_fd=dir_fd), dir_fd, made_writable)
                continue
            if not _same_device(st, device):
                logger.debug("Not crossing into another file system: %s", name)
                cleared = False
                continue
            if depth >= _MAX_TREE_DEPTH:
                logger.warning("Not entering %s: deeper than %d levels", name, _MAX_TREE_DEPTH)
                cleared = False
                continue
            sub_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            try:
                opened = os.fstat(sub_fd)
                if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino):
                    logger.debug("Not entering %s: replaced during the walk", name)
                    cleared = False
                    continue
                sub_cleared = _clear_dir(sub_fd, device, depth + 1, path=entry_path, mount_points=mount_points)
            finally:
                os.close(sub_fd)
            if sub_cleared:
                _remove_entry(lambda name=name: os.rmdir(name, dir_fd=dir_fd), dir_fd, made_writable)
            else:
                cleared = False
        except OSError:
            logger.debug("Cannot remove %s", name, exc_info=True)
            cleared = False
    return cleared


def remove_folder_tree(folder: str) -> bool:
    """Delete ``folder`` and its content; True when the folder no longer exists.

    Never follows a symbolic link and never crosses into another file system:
    a link is removed, a directory on another device or a mount point (a
    same-device bind mount included, from the mount table) is kept, and the
    result is False. A folder that is a mount point, or that is replaced
    between its ``lstat`` and its ``open``, is not touched.
    """
    try:
        st = os.lstat(folder)
    except FileNotFoundError:
        return True
    try:
        if not stat.S_ISDIR(st.st_mode):
            # A link (never followed) or a file in place of the folder.
            os.unlink(folder)
            return True
        if not _same_device(st, os.stat(projectless_root()).st_dev):
            logger.warning("Not deleting the temporary folder %s: it is on another file system", folder)
            return False
        real_folder = os.path.realpath(folder)
        mount_points = _mount_points_under(real_folder)
        if mount_points is None:
            logger.warning("Not deleting the temporary folder %s: the mount table cannot be read", folder)
            return False
        if real_folder in mount_points:
            logger.warning("Not deleting the temporary folder %s: it is a mount point", folder)
            return False
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            opened = os.fstat(fd)
            if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino):
                logger.warning("Not deleting the temporary folder %s: it was replaced during the deletion", folder)
                return False
            cleared = _clear_dir(fd, st.st_dev, path=real_folder, mount_points=mount_points)
        finally:
            os.close(fd)
        if cleared:
            os.rmdir(folder)
    except OSError:
        logger.debug("Cannot delete %s", folder, exc_info=True)
    return not os.path.lexists(folder)


def _names_path(data: bytes, path: bytes) -> bool:
    """Return whether ``data`` names ``path`` or a path inside it (not a path that only starts like it)."""
    start = data.find(path)
    while start >= 0:
        end = start + len(path)
        before_ok = start == 0 or data[start - 1] not in _PATH_NAME_BYTES
        after_ok = end == len(data) or data[end] not in _PATH_NAME_BYTES
        if before_ok and after_ok:
            return True
        start = data.find(path, start + 1)
    return False


def _content_names_folder(directory: str, folder: str) -> bool:
    """Return whether one regular file under ``directory`` names ``folder`` (links not followed)."""
    needles = {os.fsencode(folder), orjson.dumps(folder)[1:-1]}
    for current, _dirs, files in os.walk(directory):
        for name in files:
            path = os.path.join(current, name)
            try:
                st = os.lstat(path)
                if not stat.S_ISREG(st.st_mode) or st.st_size > _PROOF_READ_MAX:
                    continue
                with open(path, "rb") as file:
                    data = file.read()
            except OSError:
                continue
            if any(_names_path(data, needle) for needle in needles):
                return True
    return False


def _canonical_uuid(value: str | None) -> bool:
    if not value:
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _rmtree_without_transcript(path: str) -> None:
    """Remove the real directory ``path`` when it holds no ``*.jsonl`` at any depth."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(st.st_mode) or _has_transcript(path):
        return
    shutil.rmtree(path)
    logger.info("Removed the provider leftover %s", path)


def remove_provider_leftovers(folder: str, run_id: str | None) -> None:
    """Remove the Claude Code directories and config entries left for a deleted temporary folder.

    A directory is removed only when it holds no transcript and its content
    proves it belongs to the folder: a file that names the folder (a name can
    also belong to a sibling path), or for the run directory, its name, the
    run's session id when it is a canonical UUID. Then the empty ``memory/``
    and the empty exact directory are removed (no proof needed). The CLI's own
    temp root is never touched. Last, the ``projects`` entries of the folder
    and of the paths inside it leave the Claude global config.
    """
    from twicc.providers.claude_code import trust as claude_trust

    try:
        exact, directories = _claude_directories(folder, follow_links=False)
    except OSError:
        logger.warning("Cannot list the Claude Code directories of %s", folder, exc_info=True)
        exact, directories = _claude_names(folder)[0], []
    for _name, directory in directories:
        try:
            if not _has_transcript(directory) and _content_names_folder(directory, folder):
                shutil.rmtree(directory)
                logger.info("Removed the provider leftover %s", directory)
        except OSError:
            logger.warning("Cannot remove the provider leftover %s", directory, exc_info=True)
    exact_dir = os.path.join(claude_projects_dir(), exact)
    try:
        exact_is_directory = stat.S_ISDIR(os.lstat(exact_dir).st_mode)
    except OSError:
        exact_is_directory = False
    # A link in place of the exact directory is never followed: the paths below
    # would resolve through it.
    if exact_is_directory:
        if _canonical_uuid(run_id):
            try:
                _rmtree_without_transcript(os.path.join(exact_dir, run_id))
            except OSError:
                logger.warning("Cannot remove the run directory %s of %s", run_id, folder, exc_info=True)
        # Removes only empty directories: no proof needed.
        for empty in (os.path.join(exact_dir, "memory"), exact_dir):
            try:
                os.rmdir(empty)
            except OSError:
                pass
    try:
        claude_trust.remove_project_entries_under(folder)
    except OSError:
        logger.warning("Cannot remove the Claude Code config entries of %s", folder, exc_info=True)


def _codex_trust_keys_under(folder: str) -> list[str]:
    from twicc.providers.codex import trust as codex_trust

    path = codex_trust._config_path()
    try:
        data = tomllib.loads(path.read_text())
    except FileNotFoundError:
        return []
    except (tomllib.TOMLDecodeError, OSError):
        logger.warning("Could not read %s to remove the entries of %s", path, folder, exc_info=True)
        return []
    projects = data.get("projects")
    if not isinstance(projects, dict):
        return []
    real = os.path.realpath(folder)
    inside = real + "/"
    return [
        key for key, entry in projects.items()
        if isinstance(entry, dict) and "trust_level" in entry and (key == real or key.startswith(inside))
    ]


async def remove_codex_entries_under(folder: str) -> None:
    """Remove the Codex ``trust_level`` of the folder and of every path inside it.

    An empty ``[projects."<key>"]`` table holds no setting: it stays.
    """
    from twicc.core.services import trust

    for key in await asyncio.to_thread(_codex_trust_keys_under, folder):
        if not await trust._codex_clear(key):
            logger.warning("Cannot remove the Codex trust entry %s of a deleted temporary folder", key)


# --- decision --------------------------------------------------------------------------


def _row_exists(folder: str) -> bool:
    return ProjectlessFolder.objects.filter(path=folder).exists()


def _still_temporary_sync(folder: str) -> bool:
    """Return whether ``folder`` is still listed and has no row. The caller holds the DB write lock."""
    return temporary_folders.is_temporary(folder) and not _row_exists(folder)


def _retryable(entry: temporary_folders.TemporaryFolder, now: float) -> bool:
    return (
        not entry.live
        and entry.retry_after <= now
        and (not entry.previous or temporary_folders.startup_pass_done)
    )


async def _make_normal(folder: str) -> None:
    try:
        await run_under_db_write_lock(lambda: sync_to_async(ensure_folder_sync)(folder))
    except Exception:
        # The entry may be gone already (``note_used`` runs first): never deleted.
        logger.exception("Cannot make the temporary folder %s a normal folder", folder)
        return
    logger.info("Temporary folder %s is used: it is a normal folder now", folder)


async def _delete(entry: temporary_folders.TemporaryFolder, scan_started_at: float) -> None:
    folder = entry.path
    # Under the DB write lock: a watcher transaction that creates the folder's
    # row is either committed (visible here) or not started.
    still_temporary = await run_under_db_write_lock(lambda: sync_to_async(_still_temporary_sync)(folder))
    if not still_temporary:
        logger.info("Temporary folder %s became normal during the scan: kept", folder)
        return
    if not await asyncio.to_thread(remove_folder_tree, folder):
        # The next retry only reads what changed since this scan, and not before
        # the back-off: an undeletable folder does not walk the Codex sessions
        # at every run end (the startup pass ignores the back-off).
        temporary_folders.set_scanned_from(folder, scan_started_at)
        temporary_folders.set_retry_after(folder, _monotonic() + DECISION_RETRY_BACKOFF_SECONDS)
        logger.warning("Cannot delete the temporary folder %s: kept in the list, retried later", folder)
        return
    if not temporary_folders.is_temporary(folder):
        # A watcher row landed after the re-check (``note_used`` dropped the
        # entry): the folder is normal now, its provider entries are a session's.
        logger.warning("Temporary folder %s became normal during its deletion: its provider entries are kept", folder)
        return
    await asyncio.to_thread(remove_provider_leftovers, folder, entry.run_id)
    await remove_codex_entries_under(folder)
    await asyncio.to_thread(temporary_folders.drop, folder)
    logger.info("Deleted the unused temporary folder %s", folder)


async def _keep_for_scan(entry: temporary_folders.TemporaryFolder) -> bool:
    """Apply the checks that need no scan; True when the entry still needs one."""
    if entry.live:
        return False
    if session_folder_of(entry.path) != entry.path:
        logger.warning("Temporary folder %s is outside the projectless root: dropped, not deleted", entry.path)
        await asyncio.to_thread(temporary_folders.drop, entry.path)
        return False
    if await sync_to_async(_row_exists)(entry.path):
        await asyncio.to_thread(temporary_folders.drop, entry.path)
        return False
    return True


async def _decide_scanned(
    entry: temporary_folders.TemporaryFolder,
    deadline: float,
    candidates: list[tuple[str, float]] | None,
    scan_started_at: float,
) -> None:
    if candidates is None:
        used = None
    else:
        used = await asyncio.to_thread(
            folder_used, entry.path, entry.scanned_from,
            deadline=deadline, codex_candidates=candidates, stop=_stop_scans,
        )
    if used is None:
        temporary_folders.set_retry_after(entry.path, _monotonic() + DECISION_RETRY_BACKOFF_SECONDS)
        logger.warning("Cannot confirm in time whether the temporary folder %s is used: kept, decided later", entry.path)
    elif used:
        await _make_normal(entry.path)
    else:
        await _delete(entry, scan_started_at)


async def _decide(entries: list[temporary_folders.TemporaryFolder]) -> None:
    """Decide on each entry; a failure on one is logged and the others go on. The caller holds the decision lock."""
    remaining = []
    for entry in entries:
        try:
            if await _keep_for_scan(entry):
                remaining.append(entry)
        except Exception:
            logger.exception("Cannot decide on the temporary folder %s: kept", entry.path)
    if not remaining:
        return

    # One bound for the whole task, the Codex listing included. The wall clock
    # is taken before the listing: a rollout changed after it is newer.
    deadline = _monotonic() + DECISION_SCAN_SECONDS
    scan_started_at = time.time()
    candidates = await asyncio.to_thread(
        list_codex_candidates,
        min(entry.scanned_from for entry in remaining) - _TIMESTAMP_MARGIN_SECONDS,
        deadline=deadline, stop=_stop_scans,
    )
    for entry in remaining:
        try:
            await _decide_scanned(entry, deadline, candidates, scan_started_at)
        except Exception:
            logger.exception("Cannot decide on the temporary folder %s: kept", entry.path)


async def _retry_pass(own: temporary_folders.TemporaryFolder | None) -> None:
    """Decide on ``own`` (when given) and on every other retryable entry. The caller holds the decision lock."""
    now = _monotonic()
    targets = [own] if own is not None else []
    targets += [
        entry for entry in temporary_folders.entries()
        if (own is None or entry.path != own.path) and _retryable(entry, now)
    ]
    if targets:
        await _decide(targets)


async def run_ended(run_id: str) -> None:
    """Decide on the folder of the run ``run_id``, then retry the other ended folders. Idempotent."""
    async with _decision_lock:
        await _retry_pass(temporary_folders.get_by_run(run_id))


async def _decision_task(run_id: str) -> None:
    """Body of a tracked task: the run end, then one retry pass per run end seen meanwhile."""
    global _rerun_requested
    task = asyncio.current_task()
    try:
        try:
            await run_ended(run_id)
        except Exception:
            logger.exception("Temporary folder decision failed after the end of run %s", run_id)
        while True:
            # The check and the removal from the tracked set happen with no
            # await between them: a run end either sees this task tracked
            # (and requests a pass) or starts a new task. A failed pass does
            # not end the loop, so no request is lost.
            if not _rerun_requested:
                _tasks.discard(task)
                return
            _rerun_requested = False
            try:
                async with _decision_lock:
                    await _retry_pass(None)
            except Exception:
                logger.exception("Temporary folder retry pass failed")
    finally:
        _tasks.discard(task)


def _start_task(run_id: str) -> None:
    task = thread_lane_task("temporary-folder-decision", _decision_task(run_id), fresh=True)
    _tasks.add(task)


def schedule_run_ended(run_id: str, *, shutdown: bool = False) -> None:
    """Record the end of an ephemeral run and start the decision in the background.

    Sync, never awaits; call it on the event loop. The single entry point of
    the run-end hooks. ``shutdown`` (a backend stop or a provider hot-disable)
    only marks the entry ended: the next run end or startup decides. So does
    any run end once a backend stop is requested: the stop can kill a
    provider process before TwiCC sets its ``kill_reason="shutdown"``, and
    a decision started during the stop could not be cancelled while its
    deletion runs. A run with no entry still starts a task when a retryable
    entry is listed.
    """
    global _rerun_requested
    entry = temporary_folders.mark_ended(run_id)
    if shutdown or _closed or backend_stop.backend_stop_requested():
        return
    if entry is None:
        if temporary_folders.get_by_run(run_id) is not None:
            return  # this run's end was already scheduled (two hooks saw it)
        if _tasks:
            _rerun_requested = True
            return
        now = _monotonic()
        if not any(_retryable(listed, now) for listed in temporary_folders.entries()):
            return
    _start_task(run_id)


async def startup_pass() -> None:
    """Decide on every folder listed before this startup, then allow run ends to retry them."""
    try:
        async with _decision_lock:
            previous = [entry for entry in temporary_folders.entries() if entry.previous]
            if previous:
                await _decide(previous)
    finally:
        temporary_folders.startup_pass_done = True


async def temporary_folders_startup_pass(orchestrators, shutdown_event: asyncio.Event) -> None:
    """Run :func:`startup_pass` once the providers' initial sync is done."""
    await orchestrators.wait_initial_sync_done()
    if shutdown_event.is_set():
        return
    try:
        await startup_pass()
    except Exception:
        logger.exception("Temporary folder startup pass failed")


async def drain() -> None:
    """Wait until no decision task is tracked (tests)."""
    while _tasks:
        await asyncio.gather(*list(_tasks))


async def cancel_all() -> None:
    """Stop every decision at backend shutdown; the entries stay listed for the next startup."""
    global _closed
    _closed = True
    _stop_scans.set()
    tasks = list(_tasks)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _reset_for_tests() -> None:
    global _closed, _rerun_requested, _decision_lock
    _tasks.clear()
    _closed = False
    _rerun_requested = False
    _stop_scans.clear()
    _decision_lock = asyncio.Lock()


__all__ = [
    "DECISION_RETRY_BACKOFF_SECONDS",
    "DECISION_SCAN_SECONDS",
    "cancel_all",
    "drain",
    "folder_used",
    "list_codex_candidates",
    "remove_codex_entries_under",
    "remove_folder_tree",
    "remove_provider_leftovers",
    "run_ended",
    "schedule_run_ended",
    "startup_pass",
    "temporary_folders_startup_pass",
]
