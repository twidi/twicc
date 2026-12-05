"""Create or adopt a git worktree of a project, registered as a linked Project.

Single orchestration point shared by:

- the HTTP endpoints ``POST /api/projects/<id>/worktrees/`` (create a new
  worktree) and ``POST /api/projects/<id>/worktrees/adopt`` (adopt an
  existing one) (:mod:`twicc.views`), and
- the CLI ``create-session`` flow — ``--worktree-branch`` (create) or
  ``--worktree-path`` alone (adopt) — where
  :func:`twicc.core.services.session_creation.create_session_from_payload`
  calls one of them before creating the session so it lands in the worktree.

Both entry points are transport-agnostic: they return a
:class:`twicc.projects.ProjectMutationResult` (``success`` flag, the new
worktree ``project_id`` + ``Project`` instance, or a list of structured
errors). Callers map the error ``code`` to their own surface — an HTTP
status for the view, a ``rejected`` drop-status for the watcher.

The actual ``git worktree add`` (:func:`twicc.git.create_worktree`) runs
OUTSIDE the DB write lock — the subprocess can take seconds; only the
get-or-create of the source project (when the caller knows it by path
only, e.g. the CLI) and of the new worktree project run under the lock,
mirroring the granularity the HTTP endpoint used before extraction.
Adoption runs no subprocess at all — the worktree already exists on disk.
"""

from __future__ import annotations

import asyncio
import os
from collections import defaultdict
from typing import NamedTuple

from asgiref.sync import async_to_sync, sync_to_async
from django.db import IntegrityError, transaction

from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.core.services.session_move_targets import MoveTargetError, MoveTargets, move_targets
from twicc.core.ui_messages import ui_message_text
from twicc.paths import path_to_project_id, project_id_for_move
from twicc.projects import (
    ProjectMutationError,
    ProjectMutationResult,
    announce_registered_project,
    register_project,
    register_project_db_only,
)
from twicc.providers.db_writer import run_under_db_write_lock


class MoveWorktreeContext(NamedTuple):
    session_id: str
    source_id: str
    provider: Provider


def _project_repo_root(project: Project, source_directory: str | None = None) -> str | None:
    from twicc.git import resolve_git_from_path

    if project.git_root:
        return project.git_root
    directory = project.directory or source_directory
    git = resolve_git_from_path(directory, use_cache=False) if directory else None
    return git[0] if git else None


def _error(field: str, code: str, message: str) -> ProjectMutationResult:
    return ProjectMutationResult(False, None, None, [ProjectMutationError(field, code, message)])


async def _resolve_source_repo_root(
    source_project_id: str, source_directory: str | None
) -> tuple[str | None, ProjectMutationResult | None]:
    """Resolve the git repo root of the source project.

    Returns ``(repo_root, None)`` on success, or ``(None, error_result)`` with
    a ``project_not_found`` / ``not_git_repo`` code. ``source_directory`` lets
    a caller that only knows the source by path (the CLI) have the source
    Project get-or-created here — so its ``worktree_of`` FK resolves and it
    auto-adds to workspaces from the main process where broadcasts reach
    connected clients. The HTTP caller omits it: the source row already exists
    and a missing one is a ``project_not_found``.
    """
    source = await Project.objects.filter(id=source_project_id).afirst()
    if source is None:
        if not source_directory:
            return None, _error("project", "project_not_found",
                                ui_message_text(f"Project {source_project_id!r} not found.", 'backend.worktrees.project_not_found', {"project_id": repr(source_project_id)}))
        source, _ = await run_under_db_write_lock(
            lambda: register_project(source_project_id, directory=source_directory)
        )

    repo_root = await sync_to_async(_project_repo_root)(source, source_directory)
    if not repo_root:
        return None, _error("project", "not_git_repo",
                            ui_message_text(f"Project {source_project_id!r} is not a Git repository.", 'backend.worktrees.not_git_repo', {"project_id": repr(source_project_id)}))
    return repo_root, None


async def move_worktree_targets(session_id: object, host_id: str) -> MoveTargets:
    """Apply the move socket's visibility gate and require a current host."""
    if not isinstance(session_id, str) or not await Session.objects.filter(
        pk=session_id, hidden=False, parent_session_id__isnull=True,
    ).aexists():
        raise MoveTargetError("session_not_found")
    targets = await move_targets(session_id)
    if host_id not in targets.worktree_parent_ids:
        raise MoveTargetError("invalid_target")
    return targets


class MoveWorktreeRegistrations:
    """Resolve both provider IDs and directory aliases from one project snapshot."""

    def __init__(self, targets: MoveTargets):
        self.targets = targets
        self.eligible = set(targets.target_ids)
        self.by_id = {}
        self.by_directory = defaultdict(list)
        for project in Project.objects.only("id", "directory", "sessions_count", "archived"):
            self.by_id[project.id] = project
            if project.directory:
                self.by_directory[os.path.realpath(project.directory)].append(project)

    def destination(self, directory: str) -> tuple[str, Project | None]:
        provider_id = project_id_for_move(self.targets.provider, directory)
        projects = self.by_directory.get(directory, [])
        ids = {provider_id, path_to_project_id(directory)}
        if self.targets.source_id in ids or any(p.id == self.targets.source_id for p in projects):
            raise MoveTargetError("invalid_target")
        if any(pid in self.by_id and self.by_id[pid] not in projects for pid in ids):
            raise MoveTargetError("invalid_target")
        if not projects:
            return provider_id, None
        project = self.by_id.get(provider_id)
        if project not in projects or provider_id not in self.eligible:
            raise MoveTargetError("invalid_target")
        return provider_id, project


@transaction.atomic
def _register_move_worktree(
    context: MoveWorktreeContext, resolved: str, host_id: str, repo_root: str,
) -> tuple[Project, bool, bool]:
    targets = async_to_sync(move_worktree_targets)(context.session_id, host_id)
    if targets.source_id != context.source_id or targets.provider != context.provider or not os.path.isdir(resolved):
        raise MoveTargetError("invalid_target")
    host = Project.objects.only("directory", "git_root").get(pk=host_id)
    current_root = _project_repo_root(host)
    if not current_root or os.path.realpath(current_root) != repo_root:
        raise MoveTargetError("invalid_target")
    project_id, existing = MoveWorktreeRegistrations(targets).destination(resolved)
    if existing is not None:
        return Project.objects.get(pk=existing.pk), False, False
    return register_project_db_only(project_id, directory=resolved, worktree_of_id=host_id)


async def _register_worktree_project(
    new_project_id: str,
    resolved: str,
    source_project_id: str,
    repo_root: str,
    move_context: MoveWorktreeContext | None = None,
    *,
    created_on_disk: bool = False,
) -> ProjectMutationResult:
    """Register ``resolved`` as a Project linked to ``source_project_id`` via
    ``worktree_of`` (under the DB write lock). Shared by create + adopt.

    The explicit ``worktree_of_id`` sets the link at row creation: the
    ``project_added`` broadcast and the result both carry it, and the
    filesystem detection (``ensure_worktree_link``) is skipped. ``created`` is
    deliberately not checked: ``register_project`` get-or-creates (and patches
    the link onto a pre-existing directory-less row), so adoption is naturally
    idempotent and a lost race is benign — failing here would orphan a
    worktree that exists on disk.
    """
    try:
        if move_context is not None:
            project, created, adopted = await run_under_db_write_lock(
                lambda: sync_to_async(_register_move_worktree)(move_context, resolved, source_project_id, repo_root)
            )
            await announce_registered_project(project, created, adopted, worktree_of_id=source_project_id)
            return ProjectMutationResult(True, project.id, project, None)
        new_project, _created = await run_under_db_write_lock(
            lambda: register_project(
                new_project_id, directory=resolved, worktree_of_id=source_project_id,
            )
        )
    except (MoveTargetError, IntegrityError):
        if move_context is not None:
            message = (
                ui_message_text("Git created the worktree on disk, but it cannot be selected as a destination.",
                                "backend.worktrees.move_created_conflict")
                if created_on_disk else
                ui_message_text("This worktree is no longer an available move destination.",
                                "backend.worktrees.move_conflict")
            )
            return _error("worktree_path", "project_already_exists", message)
        return ProjectMutationResult(False, new_project_id, None, [
            ProjectMutationError("worktree_path", "project_already_exists",
                                 ui_message_text("A project already exists for this directory.", 'backend.worktrees.project_exists')),
        ])
    return ProjectMutationResult(True, new_project_id, new_project, None)


async def _unarchive_if_needed(project) -> None:
    """Opening a session in an adopted worktree should surface it: if its
    project row was archived (e.g. a worktree the user picks again after
    archiving it), unarchive it and broadcast ``project_updated`` so the new
    session isn't hidden behind the archived filter. No-op when already active.
    """
    if not project.archived:
        return
    project.archived = False
    await run_under_db_write_lock(
        lambda: project.asave(update_fields=["archived"])
    )
    from channels.layers import get_channel_layer
    from twicc.core.serializers import serialize_project
    # Serialize the row as the database holds it now: ``project`` was loaded before the write waited for
    # the lock, and a concurrent writer may have committed newer values (mtime, sessions_count, costs).
    fresh = await Project.objects.filter(id=project.id).afirst() or project
    channel_layer = get_channel_layer()
    await channel_layer.group_send("updates", {
        "type": "broadcast",
        "data": {"type": "project_updated", "project": serialize_project(fresh)},
    })


async def create_worktree_from_source(
    *,
    source_project_id: str,
    path: str,
    branch: str,
    start_from: str | None = None,
    source_directory: str | None = None,
    move_context: MoveWorktreeContext | None = None,
) -> ProjectMutationResult:
    """Create a git worktree of ``source_project_id`` at ``path`` on ``branch``.

    An existing local ``branch`` is checked out into the worktree
    (``start_from`` ignored); a new one is created with ``-b``, from
    ``start_from`` when given, else from the source repo's current HEAD.

    ``source_directory`` lets a caller that only knows the source by path
    (the CLI) have the source Project get-or-created here, so the
    worktree's ``worktree_of`` FK is valid. The HTTP caller omits it: the
    source row already exists and a missing one is a ``project_not_found``.

    Returns the registered worktree as a
    :class:`~twicc.projects.ProjectMutationResult`. Error codes:
    ``project_not_found``, ``not_git_repo``, ``invalid_path``,
    ``branch_required``, ``project_already_exists``, ``start_from_not_found``,
    ``git_error``.
    """
    from twicc.git import create_worktree, get_branches

    branch = (branch or "").strip()
    path = (path or "").strip()
    start_from = (start_from or "").strip() or None

    # --- resolve the source project + its repo root -------------------
    repo_root, error = await _resolve_source_repo_root(source_project_id, source_directory)
    if error is not None:
        return error
    if move_context is not None:
        repo_root = await asyncio.to_thread(os.path.realpath, repo_root)

    # --- validate the requested worktree ------------------------------
    if not path or not os.path.isabs(path):
        return _error("worktree_path", "invalid_path", ui_message_text("Path must be an absolute path.", 'backend.worktrees.absolute_path'))
    if not branch:
        return _error("worktree_branch", "branch_required", ui_message_text("Branch is required.", 'backend.worktrees.branch_required'))

    resolved = await asyncio.to_thread(os.path.realpath, path)
    new_project_id = path_to_project_id(resolved)
    registration_ids = {new_project_id}
    if move_context is not None:
        registration_ids.add(project_id_for_move(move_context.provider, resolved))
    if await Project.objects.filter(id__in=registration_ids).aexists():
        return ProjectMutationResult(False, new_project_id, None, [
            ProjectMutationError("worktree_path", "project_already_exists",
                                 ui_message_text("A project already exists for this directory.", 'backend.worktrees.project_exists')),
        ])

    local_branches = await sync_to_async(get_branches)(repo_root)
    if branch in local_branches:
        start_from = None  # meaningless for an existing-branch checkout
    elif start_from and start_from not in local_branches:
        return _error("worktree_start_from", "start_from_not_found",
                      ui_message_text("Start-from branch does not exist.", 'backend.worktrees.start_from_missing'))

    # Whether the target path exists / is an empty directory is left to git:
    # ``git worktree add`` rejects a non-empty target with a clear message.
    # Run it OUTSIDE the DB write lock — the subprocess can take seconds.
    ok, git_error = await sync_to_async(create_worktree)(repo_root, resolved, branch, start_from)
    if not ok:
        return _error("worktree", "git_error", git_error)

    return await _register_worktree_project(new_project_id, resolved, source_project_id, repo_root, move_context, created_on_disk=True)


async def adopt_existing_worktree(
    *,
    source_project_id: str,
    path: str,
    source_directory: str | None = None,
    move_context: MoveWorktreeContext | None = None,
) -> ProjectMutationResult:
    """Register an EXISTING git worktree of the source repo as a linked Project.

    Unlike :func:`create_worktree_from_source` this runs no ``git worktree
    add`` — the worktree already exists on disk. ``path`` must resolve to a
    real linked worktree of the source repository (verified against ``git
    worktree list``), never an arbitrary directory; the main checkout itself
    is rejected (it is the source repo, not a worktree of it). Powers the UI
    "Existing worktree" tab and the CLI ``create-session --worktree-path``
    (without ``--worktree-branch``).

    Idempotent: if a Project already exists for the path it is returned (and
    its ``worktree_of`` link patched if missing), so the caller can open a
    session on it either way.

    Error codes: ``project_not_found``, ``not_git_repo``, ``invalid_path``,
    ``not_a_worktree``.
    """
    from twicc.git import list_worktrees, resolve_worktree_main_repo

    path = (path or "").strip()

    repo_root, error = await _resolve_source_repo_root(source_project_id, source_directory)
    if error is not None:
        return error
    if move_context is not None:
        repo_root = await asyncio.to_thread(os.path.realpath, repo_root)

    if not path or not os.path.isabs(path):
        return _error("worktree_path", "invalid_path", ui_message_text("Path must be an absolute path.", 'backend.worktrees.absolute_path'))

    resolved = await asyncio.to_thread(os.path.realpath, path)

    # The target must be a real linked worktree of the source repo — never an
    # arbitrary directory. Match by realpath against ``git worktree list``, and
    # reject the main checkout (the source repo itself). ``resolve_worktree_
    # main_repo`` yields the main root even when the source project is itself a
    # worktree, so the exclusion holds regardless of the entry point.
    worktrees = await sync_to_async(list_worktrees)(repo_root)
    main_root = await sync_to_async(resolve_worktree_main_repo)(repo_root) or repo_root
    main_root_real = await asyncio.to_thread(os.path.realpath, main_root)

    matched = None
    for wt in worktrees:
        wt_real = await asyncio.to_thread(os.path.realpath, wt.path)
        if wt_real == resolved:
            matched = wt
            break
    if matched is None or resolved == main_root_real:
        return _error("worktree_path", "not_a_worktree",
                      ui_message_text("Path is not a linked worktree of this repository.", 'backend.worktrees.not_linked'))
    if matched.is_prunable or (move_context is not None and matched.is_bare) or not await asyncio.to_thread(os.path.isdir, resolved):
        return _error("worktree_path", "not_a_worktree",
                      ui_message_text("Worktree directory does not exist on disk.", 'backend.worktrees.directory_missing'))

    new_project_id = path_to_project_id(resolved)
    result = await _register_worktree_project(new_project_id, resolved, source_project_id, repo_root, move_context)
    if move_context is None and result.success and result.project is not None:
        await _unarchive_if_needed(result.project)
    return result
