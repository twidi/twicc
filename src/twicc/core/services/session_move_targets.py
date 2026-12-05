"""List and revalidate the destinations for a saved provider session."""

import asyncio
import os
from pathlib import Path
from typing import Literal, NamedTuple

from django.db.models import Q

from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.core.session_availability import SESSION_UNAVAILABLE, asession_unavailable_reason
from twicc.git import resolve_git_from_path
from twicc.paths import project_id_for_move
from twicc.providers.state import is_provider_enabled

type MoveTargetErrorCode = Literal[
    "session_not_found",
    "session_subagent",
    "session_unavailable",
    "session_stale",
    "session_hybrid",
    "provider_unsupported",
    "provider_disabled",
    "source_changed",
    "invalid_target",
]


class MoveTargetError(Exception):
    """An eligibility failure that the caller can report by code."""

    def __init__(self, code: MoveTargetErrorCode) -> None:
        self.code = code
        super().__init__(code)


class MoveTargets(NamedTuple):
    source_id: str
    provider: Provider
    target_ids: tuple[str, ...]
    worktree_parent_ids: tuple[str, ...]


class MoveTarget(NamedTuple):
    session_id: str
    provider: Provider
    source_id: str
    source_directory: str | None
    destination_id: str
    destination_directory: str


async def _saved_root(session_id: str, *, allow_stale=False) -> tuple[Session, Provider]:
    session = await Session.objects.select_related("project").only(
        "project__directory", "provider", "file_path", "type", "parent_session_id",
        "unavailable_reason", "stale", "hybrid",
    ).filter(pk=session_id).afirst()
    if session is None or not session.file_path:
        raise MoveTargetError("session_not_found")
    if session.type != SessionType.SESSION or session.parent_session_id is not None:
        raise MoveTargetError("session_subagent")
    if await asession_unavailable_reason(session) is not None:
        raise MoveTargetError(SESSION_UNAVAILABLE)
    if session.stale and not allow_stale:
        raise MoveTargetError("session_stale")
    if session.hybrid:
        raise MoveTargetError("session_hybrid")
    try:
        provider = Provider(session.provider)
    except ValueError:
        raise MoveTargetError("provider_unsupported") from None
    if not is_provider_enabled(provider):
        raise MoveTargetError("provider_disabled")
    return session, provider


def _picker_projects():
    # Match the picker scope: top-level projects and their direct worktrees.
    # A stale or missing directory on a parent still permits grouping valid
    # worktrees. An archived parent keeps its whole group out of the picker.
    return Project.objects.filter(archived=False, stale=False).filter(
        Q(worktree_of__isnull=True)
        | Q(worktree_of__worktree_of__isnull=True, worktree_of__archived=False)
    )


def _candidate_projects(source_id: str):
    return _picker_projects().exclude(pk=source_id)


def _destination_directory(provider: Provider, project_id: str, directory: str | None) -> str | None:
    if not directory:
        return None
    try:
        resolved = Path(directory).resolve(strict=True)
        if resolved.is_dir() and project_id_for_move(provider, str(resolved)) == project_id:
            return str(resolved)
    except (OSError, ValueError):
        pass
    return None


def _can_host_worktrees(directory: str | None, git_root: str | None) -> bool:
    if not directory:
        return False
    try:
        if not Path(directory).is_dir():
            return False
        git = resolve_git_from_path(directory, use_cache=False)
        if git is None:
            return False
        # The worktree endpoint uses the stored root when set.
        return not git_root or Path(git_root).resolve(strict=True) == Path(git[0]).resolve(strict=True)
    except (OSError, ValueError):
        return False


def _selectable_projects(
    source_id: str, provider: Provider, candidates: list[tuple[str, str | None, str | None, str | None]],
) -> MoveTargets:
    target_ids = []
    worktree_parent_ids = []
    for project_id, directory, parent_id, git_root in candidates:
        if project_id != source_id and _destination_directory(provider, project_id, directory) is not None:
            target_ids.append(project_id)
        if parent_id is None and _can_host_worktrees(directory, git_root):
            worktree_parent_ids.append(project_id)
    return MoveTargets(source_id, provider, tuple(target_ids), tuple(worktree_parent_ids))


async def move_targets(session_id: str) -> MoveTargets:
    """Return eligible IDs. The picker uses its own ordering and grouping."""
    session, provider = await _saved_root(session_id)
    candidates = [
        row async for row in _picker_projects().order_by("pk").values_list("pk", "directory", "worktree_of_id", "git_root")
    ]
    return await asyncio.to_thread(_selectable_projects, session.project_id, provider, candidates)


async def require_move_target(session_id: str, expected_source: str, target_id: str) -> MoveTarget:
    """Revalidate the selected destination immediately before use."""
    session, provider = await _saved_root(session_id)
    if session.project_id != expected_source:
        raise MoveTargetError("source_changed")

    destination = await _candidate_projects(session.project_id).filter(pk=target_id).values_list("directory").afirst()
    if destination is None:
        raise MoveTargetError("invalid_target")
    destination_directory = await asyncio.to_thread(_destination_directory, provider, target_id, destination[0])
    if destination_directory is None:
        raise MoveTargetError("invalid_target")

    source_directory = session.project.directory
    if source_directory:
        source_directory = await asyncio.to_thread(os.path.realpath, source_directory)
    return MoveTarget(session.pk, provider, session.project_id, source_directory, target_id, destination_directory)


async def require_recovery_target(target: MoveTarget) -> None:
    """Check a recorded move even when the authoritative row already reached its destination.

    A source-delete observation can temporarily mark the row stale. Allow the
    verified destination file to clear it through the normal watcher.
    """
    session, provider = await _saved_root(target.session_id, allow_stale=True)
    if provider != target.provider or session.project_id not in (target.source_id, target.destination_id):
        raise MoveTargetError("source_changed")
    # Archiving after a completed native move changes picker membership.
    # Recovery still needs to recognize the recorded directory.
    destination = await Project.objects.filter(pk=target.destination_id).values_list("directory", flat=True).afirst()
    canonical = await asyncio.to_thread(os.path.realpath, destination) if destination else None
    if canonical != target.destination_directory:
        raise MoveTargetError("invalid_target")
