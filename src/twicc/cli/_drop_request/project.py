"""Resolve a ``--project`` / project argument to a canonical project_id.

Every CLI command that accepts a project_id also accepts a directory path:
the caller can write ``twicc project /path/to/repo`` or ``twicc project
-path-to-repo`` interchangeably.

Heuristic:
- ``os.path.isdir(value)`` → path. Derive the canonical ``project_id`` via
  ``path_to_project_id(realpath(value))``. The directory is the realpath.
- otherwise → project id. Normalise (auto-prepend leading dash if missing);
  the DB-aware resolver also tries the value as-is, then with a leading
  dash, as a small ergonomic fallback for the common case where the dash
  was stripped by the shell.
- empty/None → fall back to ``os.getcwd()``.
- projectless (checked first): the exact value ``projectless``, or a
  directory at or inside the projectless root after the cwd default and
  ``realpath``, gives the projectless project id with no directory.

Two entry points:
- :func:`derive_project_id` is pure (no Django, no DB). Use it from Typer
  wrappers to keep ``--help`` cheap.
- :func:`resolve_project` does the DB lookup and pulls the registered
  directory when the input is a known id. Use it when you need the
  directory (e.g. ``create-session`` builds a drop-file payload with it).
"""

from __future__ import annotations

import os
from typing import NamedTuple

from twicc.cli._output import emit_error, in_api_mode
from twicc.paths import path_to_project_id
from twicc.projectless import (
    PROJECTLESS_PROJECT_ID,
    is_at_or_inside_root,
    is_projectless,
    is_projectless_root,
    session_folder_of,
)


class ResolvedProject(NamedTuple):
    project_id: str
    # None when the input was an id with no matching Project row and no
    # on-disk directory backing it. Callers that need the directory
    # (e.g. to create the project server-side) must reject in that case.
    directory: str | None
    # True iff a Project row exists in DB for ``project_id`` at resolution
    # time. False means either the path is a fresh directory not yet
    # registered, or the input was an id that doesn't match any row.
    exists: bool


class ProjectlessTarget(NamedTuple):
    """A projectless ``create-session`` target (design §4.4)."""

    folder: str | None  # the session folder to join; None = allocate a new folder


def _normalize_id(value: str) -> str:
    """Prepend a leading dash if missing — every project_id starts with one
    (path_to_project_id always replaces the leading ``/`` of an absolute
    path with ``-``)."""
    return value if value.startswith("-") else f"-{value}"


def _reject_relative_over_api(value: str | None) -> None:
    """In API mode, forbid the empty(->CWD) default and relative-path project inputs.

    A project id never contains a path separator (path_to_project_id turns
    every '/' into '-'), so a value with a separator — or one that resolves
    to an existing directory — is a filesystem path; if it is not absolute it
    would be realpath'd against the backend's CWD, which is meaningless to an
    API caller. Ids (with or without leading dash) pass through untouched.
    """
    if not in_api_mode():
        return
    if value is None or value == "":
        emit_error(
            "a project or directory is required over the API (no caller working "
            "directory); pass an absolute path or a project id",
            code=2,
        )
    sep_hit = os.sep in value or (os.altsep is not None and os.altsep in value)
    if not os.path.isabs(value) and (sep_hit or os.path.isdir(value)):
        emit_error(
            f"relative path {value!r} is not allowed over the API (no caller "
            "working directory); pass an absolute path or a project id "
            "(a leading-dash id like -home-foo-bar)",
            code=2,
        )


def derive_project_id(value: str | None) -> tuple[str, str | None]:
    """Pure: derive ``(project_id, directory_or_none)`` from a path-or-id input.

    No Django, no DB. ``directory`` is the realpath when ``value`` points
    to an existing directory, ``None`` otherwise (id input).
    """
    if is_projectless(value):
        return PROJECTLESS_PROJECT_ID, None
    _reject_relative_over_api(value)
    if value is None or value == "":
        value = os.getcwd()

    if os.path.isdir(value):
        resolved_dir = os.path.realpath(value)
        if is_at_or_inside_root(resolved_dir):
            return PROJECTLESS_PROJECT_ID, None
        return path_to_project_id(resolved_dir), resolved_dir

    return _normalize_id(value), None


def resolve_project(value: str | None) -> ResolvedProject:
    """DB-aware resolution to a full :class:`ResolvedProject` (never raises).

    For path inputs: ``project_id`` derived from the realpath, ``directory``
    is the realpath, ``exists`` reflects the DB state.

    For id inputs: tries ``value`` then ``"-" + value`` against the DB. When
    a matching row exists, returns the Project's stored ``directory`` (and
    ``exists=True``); otherwise returns the normalised id with
    ``directory=None`` and ``exists=False`` — the caller decides whether
    that's acceptable.

    The projectless project (the exact value ``projectless``, or a directory
    at or inside the projectless root) has no directory.
    """
    from twicc.core.models import Project

    if value is None or value == "":
        _reject_relative_over_api(value)
        value = os.getcwd()

    # Path inputs and the projectless project: derived without the DB.
    project_id, resolved_dir = derive_project_id(value)
    if resolved_dir is not None or is_projectless(project_id):
        return ResolvedProject(
            project_id=project_id,
            directory=resolved_dir,
            exists=Project.objects.filter(id=project_id).exists(),
        )

    for candidate in (value, "-" + value) if not value.startswith("-") else (value,):
        try:
            project = Project.objects.get(id=candidate)
        except Project.DoesNotExist:
            continue
        return ResolvedProject(
            project_id=project.id,
            directory=project.directory or None,
            exists=True,
        )

    return ResolvedProject(
        project_id=_normalize_id(value),
        directory=None,
        exists=False,
    )


def resolve_projectless(
    value: str | None, *, flag: bool, caller_folder: str | None,
) -> ProjectlessTarget | None:
    """Return the projectless target of a ``create-session`` call, or None.

    The table of the design (§4.4):

    - ``flag`` (``--projectless``): a new folder.
    - the value ``projectless``, or a path equal to the projectless root: the
      caller's folder (``caller_folder``, the session folder of a projectless
      calling session), else a new folder.
    - a path inside a session folder, given or the cwd default: that folder.
      The folder may not exist: the server refuses it then.
    - anything else: None (an ordinary project).

    No Django, no DB.
    """
    if flag:
        return ProjectlessTarget(None)
    if is_projectless(value):
        return ProjectlessTarget(caller_folder)
    _reject_relative_over_api(value)
    if value is None or value == "":
        value = os.getcwd()
    # An absolute path counts even when it does not exist: a missing session
    # folder gets the server's explicit refusal, not an "unknown project".
    if not (os.path.isabs(value) or os.path.isdir(value)):
        return None
    path = os.path.realpath(value)
    if is_projectless_root(path):
        return ProjectlessTarget(caller_folder)
    folder = session_folder_of(path)
    return ProjectlessTarget(folder) if folder is not None else None
