"""File copy engine of a projectless session move.

When a projectless session moves into a project, the user can copy the files of
its session folder into the destination directory, or into a folder inside it
(the **target**). This module computes the preview of that copy and runs it.
It is pure file system logic: no Django model access.

Rules:

- The walk uses :func:`os.scandir` and never follows a link. These entries are
  excluded, and never descended into (an excluded directory is one entry):

  - a symbolic link, on the source side or at the same path under the target
    (``symlink``): a link at the target would send the write elsewhere;
  - an entry whose name is in :data:`~twicc.projectless.VCS_DIRECTORY_NAMES`
    (``vcs``): a version-control directory, or the ``.git`` file of a git
    worktree, which would point the destination to another repository;
  - an entry whose type differs on the two sides (``type_clash``): a file on
    one side and a directory on the other, or a special file at the target.

- A source entry that is neither a regular file, nor a directory, nor a link
  (a FIFO, a socket, a device) is ignored: never listed, never copied.
- A file is a ``conflict`` when a file exists at the same path under the
  target. A directory is never a conflict.
- :func:`execute_copy` recomputes every status at run time, so a file that
  becomes a conflict after the preview is skipped unless it is selected. There
  is no rollback and no size limit. The source is never modified.

Design: docs/plans/2026-12-05-projectless-sessions-design.md §4.5.
"""

from __future__ import annotations

import os
import shutil
import stat
import threading
from typing import NamedTuple

from twicc.projectless import VCS_DIRECTORY_NAMES

# Maximum number of "new" files listed by a preview. Conflicts and excluded
# entries are always listed. A session folder can hold a dependency tree of
# tens of thousands of files.
NEW_ENTRY_LIMIT = 2000

COPY_ERROR_CODES = frozenset({"copy_target_outside", "copy_target_invalid", "copy_failed", "copy_not_available"})

KIND_FILE = "file"
KIND_DIRECTORY = "directory"
STATUS_NEW = "new"
STATUS_CONFLICT = "conflict"
STATUS_EXCLUDED = "excluded"
REASON_SYMLINK = "symlink"
REASON_VCS = "vcs"
REASON_TYPE_CLASH = "type_clash"
# Value of CopyReport.error when the copy stops on the `cancelled` event.
ERROR_CANCELLED = "cancelled"


class CopyEntry(NamedTuple):
    """One line of a copy preview."""

    path: str  # relative to the session folder, "/" separators
    kind: str  # "file" | "directory"
    status: str  # "new" | "conflict" | "excluded"
    reason: str | None  # for "excluded": "symlink" | "vcs" | "type_clash"


class CopyPreview(NamedTuple):
    """What a copy would do, computed without writing anything."""

    target: str  # resolved absolute target directory
    entries: tuple[CopyEntry, ...]  # depth-first, directories before their children, sorted by name
    new_count: int  # total number of "new" files
    truncated: bool  # some "new" entries are not in `entries`
    empty: bool  # the session folder has no entry at all


class CopyReport(NamedTuple):
    """What a copy did. Every value is a path relative to the session folder."""

    copied: tuple[str, ...]
    overwritten: tuple[str, ...]
    skipped: tuple[str, ...]  # conflicts not selected
    excluded: tuple[str, ...]
    error: str | None  # set when the copy stopped early


class CopyError(Exception):
    """A copy that cannot start, or that stopped on a file system error.

    ``code`` is one of :data:`COPY_ERROR_CODES`. ``report`` is the partial
    report of a ``copy_failed`` error, else ``None``.
    """

    def __init__(self, code: str, report: CopyReport | None = None):
        super().__init__(code)
        self.code = code
        self.report = report


class _Status(NamedTuple):
    """Status of one source entry against the target."""

    kind: str
    status: str
    reason: str | None
    target_exists: bool  # for a directory: the directory exists under the target


def folder_has_entries(source: str) -> bool:
    """Return True when the folder holds at least one entry (False when missing)."""
    try:
        with os.scandir(source) as iterator:
            return next(iterator, None) is not None
    except (FileNotFoundError, NotADirectoryError):
        return False


def resolve_copy_target(destination_directory: str, target: str | None) -> str:
    """Return the realpath of the copy target.

    An empty ``target`` is the destination directory. A relative ``target`` is
    joined to it. The result must be the destination directory or inside it
    (``copy_target_outside``). An existing non-directory, or a missing path
    under an existing non-directory, is ``copy_target_invalid``. A missing
    target is valid: :func:`execute_copy` creates it.
    """
    destination = os.path.realpath(destination_directory)
    if not os.path.isdir(destination):
        raise CopyError("copy_target_invalid")
    resolved = os.path.realpath(os.path.join(destination, target)) if target else destination
    if not _is_within(resolved, destination):
        raise CopyError("copy_target_outside")
    existing = resolved
    while not os.path.lexists(existing):
        existing = os.path.dirname(existing)
    if not os.path.isdir(existing):
        raise CopyError("copy_target_invalid")
    return resolved


def preview_copy(source: str, destination_directory: str, target: str | None) -> CopyPreview:
    """Compute what :func:`execute_copy` would do, without writing anything.

    The walk is always complete. ``entries`` holds every conflict and every
    excluded entry, with their parent directories, and the first
    :data:`NEW_ENTRY_LIMIT` new files. A missing source folder is empty.
    """
    resolved = _checked_target(source, destination_directory, target)
    walk = _PreviewWalk()
    try:
        try:
            top_entries = _scan(source)
        except FileNotFoundError:
            top_entries = []
        entries = _preview_entries(top_entries, resolved, "", os.path.isdir(resolved), walk)
    except OSError as error:
        raise CopyError("copy_failed") from error
    return CopyPreview(
        target=resolved,
        entries=tuple(entries),
        new_count=walk.new_count,
        truncated=walk.truncated,
        empty=not top_entries,
    )


def execute_copy(
    source: str,
    destination_directory: str,
    target: str | None,
    *,
    overwrite: frozenset[str] = frozenset(),
    overwrite_all: bool = False,
    cancelled: threading.Event | None = None,
) -> CopyReport:
    """Copy the session folder ``source`` into the target.

    New files are copied with :func:`shutil.copy2`; directories are created as
    the walk reaches them. A conflict is overwritten only when ``overwrite_all``
    is set or its path is in ``overwrite``, else it is skipped. Before each
    entry, a set ``cancelled`` event stops the copy: the partial report comes
    back with ``error`` set to :data:`ERROR_CANCELLED`. An :class:`OSError`
    raises ``CopyError("copy_failed")`` with the partial report. A missing
    source folder copies nothing.
    """
    resolved = _checked_target(source, destination_directory, target)
    run = _CopyRun(overwrite, overwrite_all, cancelled)
    try:
        try:
            top_entries = _scan(source)
        except FileNotFoundError:
            return run.report(None)
        os.makedirs(resolved, exist_ok=True)
        completed = _copy_entries(top_entries, resolved, "", run)
    except OSError as error:
        raise CopyError("copy_failed", run.report(str(error))) from error
    return run.report(None if completed else ERROR_CANCELLED)


def _is_within(path: str, directory: str) -> bool:
    """Return True when ``path`` is ``directory`` or inside it (both realpaths)."""
    return os.path.commonpath((path, directory)) == directory


def _checked_target(source: str, destination_directory: str, target: str | None) -> str:
    """Resolve the target and refuse a target that is the source or inside it."""
    resolved = resolve_copy_target(destination_directory, target)
    if _is_within(resolved, os.path.realpath(source)):
        # The copy would write into the folder it walks.
        raise CopyError("copy_target_invalid")
    return resolved


def _scan(directory: str) -> list[os.DirEntry]:
    """Return the entries of ``directory``, sorted by name."""
    with os.scandir(directory) as iterator:
        return sorted(iterator, key=lambda entry: entry.name)


def _link_kind(entry: os.DirEntry) -> str:
    """Kind shown for a link: the kind of what it points to (never walked)."""
    try:
        return KIND_DIRECTORY if entry.is_dir() else KIND_FILE
    except OSError:
        return KIND_FILE


def _classify(entry: os.DirEntry, target_path: str, target_present: bool) -> _Status | None:
    """Return the status of a source entry, or None for an ignored special file.

    ``target_present`` is False when the parent directory does not exist under
    the target: then nothing exists at ``target_path`` and no call is made.
    """
    if entry.is_symlink():
        return _Status(_link_kind(entry), STATUS_EXCLUDED, REASON_SYMLINK, False)
    if entry.is_dir(follow_symlinks=False):
        kind = KIND_DIRECTORY
    elif entry.is_file(follow_symlinks=False):
        kind = KIND_FILE
    else:
        return None
    if entry.name in VCS_DIRECTORY_NAMES:
        return _Status(kind, STATUS_EXCLUDED, REASON_VCS, False)
    if not target_present:
        return _Status(kind, STATUS_NEW, None, False)
    try:
        mode = os.lstat(target_path).st_mode
    except FileNotFoundError:
        return _Status(kind, STATUS_NEW, None, False)
    if stat.S_ISLNK(mode):
        return _Status(kind, STATUS_EXCLUDED, REASON_SYMLINK, False)
    if kind == KIND_DIRECTORY:
        if stat.S_ISDIR(mode):
            return _Status(kind, STATUS_NEW, None, True)
    elif stat.S_ISREG(mode):
        return _Status(kind, STATUS_CONFLICT, None, True)
    return _Status(kind, STATUS_EXCLUDED, REASON_TYPE_CLASH, False)


class _PreviewWalk:
    """Counters of one preview walk."""

    __slots__ = ("listed_new", "new_count", "truncated")

    def __init__(self) -> None:
        self.new_count = 0
        self.listed_new = 0
        self.truncated = False


def _preview_entries(
    entries: list[os.DirEntry], target_dir: str, prefix: str, target_present: bool, walk: _PreviewWalk
) -> list[CopyEntry]:
    """Return the preview lines of one source directory and its subtree.

    A directory is listed when one of its descendants is listed, or when it is
    empty and no new file was left out yet.
    """
    shown: list[CopyEntry] = []
    for entry in entries:
        path = prefix + entry.name
        target_path = os.path.join(target_dir, entry.name)
        status = _classify(entry, target_path, target_present)
        if status is None:
            continue
        line = CopyEntry(path, status.kind, status.status, status.reason)
        if status.status != STATUS_NEW:
            shown.append(line)
        elif status.kind == KIND_FILE:
            walk.new_count += 1
            if walk.listed_new < NEW_ENTRY_LIMIT:
                walk.listed_new += 1
                shown.append(line)
            else:
                walk.truncated = True
        else:
            children = _preview_entries(_scan(entry.path), target_path, path + "/", status.target_exists, walk)
            if children or not walk.truncated:
                shown.append(line)
                shown.extend(children)
    return shown


class _CopyRun:
    """Options and partial results of one copy."""

    __slots__ = ("cancelled", "copied", "excluded", "overwrite", "overwrite_all", "overwritten", "skipped")

    def __init__(self, overwrite: frozenset[str], overwrite_all: bool, cancelled: threading.Event | None) -> None:
        self.overwrite = overwrite
        self.overwrite_all = overwrite_all
        self.cancelled = cancelled
        self.copied: list[str] = []
        self.overwritten: list[str] = []
        self.skipped: list[str] = []
        self.excluded: list[str] = []

    def report(self, error: str | None) -> CopyReport:
        return CopyReport(
            copied=tuple(self.copied),
            overwritten=tuple(self.overwritten),
            skipped=tuple(self.skipped),
            excluded=tuple(self.excluded),
            error=error,
        )


def _copy_entries(entries: list[os.DirEntry], target_dir: str, prefix: str, run: _CopyRun) -> bool:
    """Copy one source directory into ``target_dir``. Return False when cancelled."""
    for entry in entries:
        if run.cancelled is not None and run.cancelled.is_set():
            return False
        path = prefix + entry.name
        target_path = os.path.join(target_dir, entry.name)
        status = _classify(entry, target_path, True)
        if status is None:
            continue
        if status.status == STATUS_EXCLUDED:
            run.excluded.append(path)
        elif status.kind == KIND_DIRECTORY:
            if not status.target_exists:
                os.mkdir(target_path)
            if not _copy_entries(_scan(entry.path), target_path, path + "/", run):
                return False
        elif status.status == STATUS_CONFLICT:
            if run.overwrite_all or path in run.overwrite:
                shutil.copy2(entry.path, target_path, follow_symlinks=False)
                run.overwritten.append(path)
            else:
                run.skipped.append(path)
        else:
            shutil.copy2(entry.path, target_path, follow_symlinks=False)
            run.copied.append(path)
    return True
