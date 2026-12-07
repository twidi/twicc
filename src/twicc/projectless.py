"""Membership rule of projectless sessions.

A projectless session runs in a **session folder**: a direct child of the
projectless root (``<data_dir>/projectless/``). Every such session belongs to
one special project, :data:`PROJECTLESS_PROJECT_ID`. The root itself is not a
session folder, and a path that only looks like the root
(``<data_dir>/projectless-old/``) is an ordinary path.

Pure module: no Django import. Path checks are string operations on the root,
resolved once per data dir, so a session outside the root costs no file
system call. Design: docs/plans/2026-12-05-projectless-sessions-design.md.
"""

import os
import secrets
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import orjson

from twicc import paths
from twicc.paths import (
    CLAUDE_FOLDER_NAME_MAX,
    TWICC_DATA_DIR_ENV,
    claude_folder_stem,
    get_projectless_root,
    path_to_project_id,
)

PROJECTLESS_PROJECT_ID = "projectless"
# English name for logs, CLI and non-localized notifications. The interface
# takes the name from the localization catalogs. For the user, this project is
# the group of the sessions without a project: it is named as that group.
PROJECTLESS_DISPLAY_NAME = "Projectless sessions"
FOLDER_NAME_LENGTH = 6
# Lowercase only: some file systems ignore case.
FOLDER_NAME_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
VCS_DIRECTORY_NAMES = frozenset({".git", ".hg", ".svn", ".jj"})


class TranscriptMembership(NamedTuple):
    """What a Claude Code transcript says about its projectless membership."""

    known: bool  # False: the transcript states no cwd yet
    folder: str | None  # the session folder when the transcript is projectless


@lru_cache(maxsize=8)
def _resolve_root(
    data_dir_env: str,  # cache key only
    get_data_dir: Callable[[], Path],  # cache key only
) -> str:
    """Resolve the root for one data dir (see :func:`projectless_root` for the key)."""
    return os.path.realpath(get_projectless_root())


def projectless_root() -> str:
    """Return the realpath of the projectless root, cached per data dir.

    The cache key is the stripped ``TWICC_DATA_DIR`` value plus the current
    :func:`twicc.paths.get_data_dir` function object, looked up at call time.
    Together they decide the data dir: a hit costs no file system call, and a
    test that changes the variable or patches the function gets a new root.
    """
    return _resolve_root(os.environ.get(TWICC_DATA_DIR_ENV, "").strip(), paths.get_data_dir)


@lru_cache(maxsize=8)
def _claude_folder_prefix(root: str) -> str:
    """Prefix shared by every Claude Code folder name of a path inside ``root``.

    Claude Code cuts a long name at :data:`CLAUDE_FOLDER_NAME_MAX` characters
    and adds a hash, so the prefix is cut the same way.
    """
    return (claude_folder_stem(root) + "-")[:CLAUDE_FOLDER_NAME_MAX]


def is_projectless(project_id: str | None) -> bool:
    """Return whether ``project_id`` is the projectless project."""
    return project_id == PROJECTLESS_PROJECT_ID


def is_at_or_inside_root(path: str | None) -> bool:
    """Return whether ``path`` is the projectless root or a path inside it."""
    if not path:
        return False
    root = projectless_root()
    normalized = os.path.normpath(path)
    return normalized == root or normalized.startswith(root + os.sep)


def is_projectless_root(path: str | None) -> bool:
    """Return whether ``path`` is the projectless root itself (no file system call).

    A project at this path is read-only: it can receive no message and no new
    session, and it is never a move destination.
    """
    return bool(path) and os.path.normpath(path) == projectless_root()


def session_folder_of(path: str | None) -> str | None:
    """Return the session folder that contains ``path``, as ``<root>/<first segment>``.

    None for the root itself and for any path outside it. Any direct child of
    the root is a session folder, whatever its name. No file system call.
    """
    if not path:
        return None
    root = projectless_root()
    normalized = os.path.normpath(path)
    prefix = root + os.sep
    if not normalized.startswith(prefix) or len(normalized) == len(prefix):
        return None
    first_segment = normalized[len(prefix):].split(os.sep, 1)[0]
    return prefix + first_segment


def require_session_folder(path: str) -> None:
    """Raise ``ValueError`` when ``path`` is not a session folder (the root, a subdirectory, a path outside)."""
    if not path or session_folder_of(path) != path:
        raise ValueError(f"Not a projectless session folder: {path!r}")


def folder_outside_root(folder: str | None) -> bool:
    """Return whether a recorded session folder is no longer under the current root.

    True for the folder of a row written with another data dir: the data dir
    moved, or a development worktree copied the main database (spec §6.1,
    §6.2). False for no folder. No file system call.
    """
    return folder is not None and session_folder_of(folder) is None


def project_id_for_cwd(cwd: str) -> str:
    """Return the project id of a working directory, projectless included."""
    if session_folder_of(cwd) is not None:
        return PROJECTLESS_PROJECT_ID
    return path_to_project_id(cwd)


def claude_folder_may_be_projectless(folder_name: str) -> bool:
    """Return whether a Claude Code folder name can hold projectless transcripts.

    True for the folder of every path inside the root, and also for lookalikes
    (``<data_dir>/projectless-old``) that give the same folder name prefix: the
    transcript's stated cwd decides (:func:`claude_transcript_membership`).
    """
    return folder_name.startswith(_claude_folder_prefix(projectless_root()))


def claude_stated_cwd(transcript: Path) -> str | None:
    """Return the cwd a Claude Code transcript states, or None when it states none.

    The ``relocatedCwd`` of the last ``relocated`` line wins (the rule of
    ``ClaudeCodeSessionCompute.fold_cwd``), else the first top-level string
    ``cwd``. Reads the whole file: a first cwd can follow a large line, and a
    ``relocated`` line can be anywhere. A cheap bytes test skips most lines
    before any JSON parse. A missing file states nothing.
    """
    first_cwd: str | None = None
    last_relocated: str | None = None
    try:
        with open(transcript, "rb") as file:
            for line in file:
                has_relocated = b'"relocatedCwd"' in line
                if not has_relocated and (first_cwd is not None or b'"cwd"' not in line):
                    continue
                try:
                    parsed = orjson.loads(line)
                except orjson.JSONDecodeError:
                    continue
                if not isinstance(parsed, dict):
                    continue
                if has_relocated and parsed.get("type") == "relocated":
                    value = parsed.get("relocatedCwd")
                    if isinstance(value, str) and value:
                        last_relocated = value
                    continue
                if first_cwd is None:
                    value = parsed.get("cwd")
                    if isinstance(value, str) and value:
                        first_cwd = value
    except FileNotFoundError:
        return None
    return last_relocated or first_cwd


def claude_transcript_membership(transcript: Path) -> TranscriptMembership:
    """Return the projectless membership of a Claude Code transcript.

    ``known`` is False while the transcript states no cwd (header lines only)
    or is missing. Run it once per transcript path, never per event.
    """
    cwd = claude_stated_cwd(transcript)
    if cwd is None:
        return TranscriptMembership(known=False, folder=None)
    return TranscriptMembership(known=True, folder=session_folder_of(cwd))


def new_folder_name(is_taken: Callable[[str], bool]) -> str:
    """Return a random session folder name for which ``is_taken`` is False."""
    while True:
        name = "".join(secrets.choice(FOLDER_NAME_ALPHABET) for _ in range(FOLDER_NAME_LENGTH))
        if not is_taken(name):
            return name
