"""List and revalidate the destinations for a saved provider session."""

import asyncio
import os
from collections import defaultdict
from pathlib import Path
from typing import Literal, NamedTuple

from django.db.models import Q

from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.core.session_availability import SESSION_UNAVAILABLE, asession_unavailable_reason
from twicc.git import resolve_git_from_path
from twicc.paths import claude_transcript_folder, path_to_project_id, project_id_for_move
from twicc.projectless import PROJECTLESS_PROJECT_ID, is_at_or_inside_root, is_projectless, projectless_root
from twicc.providers.state import is_provider_enabled

type MoveTargetErrorCode = Literal[
    "session_not_found",
    "session_subagent",
    "session_unavailable",
    "session_stale",
    "session_hybrid",  # Legacy of the removed hybrid CLI mode (spec D1).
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
    # The session folder for a projectless source, else the source project directory.
    source_directory: str | None
    destination_id: str
    destination_directory: str
    # Claude Code transcript folder of a projectless source: it differs from the project id.
    # Last field, with a default: the recovery journal stores older six-field targets.
    source_slot: str | None = None


class MoveProjectRegistrations:
    """Resolve both provider IDs and directory aliases from one project snapshot.

    Existing destinations are permitted only when their provider IDs are in
    the caller's eligible set. New project creation leaves that set empty.
    """

    def __init__(self, source_id: str, provider: Provider, *, eligible: tuple[str, ...] = ()):
        self.source_id = source_id
        self.provider = provider
        self.eligible = set(eligible)
        self.by_id = {}
        self.by_directory = defaultdict(list)
        for project in Project.objects.only("id", "directory", "sessions_count", "archived"):
            self.by_id[project.id] = project
            if project.directory:
                self.by_directory[os.path.realpath(project.directory)].append(project)

    def destination(self, directory: str) -> tuple[str, Project | None]:
        # Never a project at or inside the projectless root (spec §4.2, §4.4).
        if is_at_or_inside_root(directory):
            raise MoveTargetError("invalid_target")
        provider_id = project_id_for_move(self.provider, directory)
        projects = self.by_directory.get(directory, [])
        ids = {provider_id, path_to_project_id(directory)}
        if self.source_id in ids or any(p.id == self.source_id for p in projects):
            raise MoveTargetError("invalid_target")
        if any(pid in self.by_id and self.by_id[pid] not in projects for pid in ids):
            raise MoveTargetError("invalid_target")
        if not projects:
            return provider_id, None
        project = self.by_id.get(provider_id)
        if project not in projects or provider_id not in self.eligible:
            raise MoveTargetError("invalid_target")
        return provider_id, project


async def _saved_root(session_id: object, *, allow_stale=False, require_visible=False) -> tuple[Session, Provider]:
    if not isinstance(session_id, str):
        raise MoveTargetError("session_not_found")
    sessions = Session.objects.filter(pk=session_id)
    if require_visible:
        sessions = sessions.filter(hidden=False, parent_session_id__isnull=True)
    session = await sessions.select_related("project").only(
        "project__directory", "provider", "file_path", "type", "parent_session_id",
        "unavailable_reason", "stale", "hybrid", "projectless_folder",
    ).afirst()
    if session is None or not session.file_path:
        raise MoveTargetError("session_not_found")
    if session.type != SessionType.SESSION or session.parent_session_id is not None:
        raise MoveTargetError("session_subagent")
    if await asession_unavailable_reason(session) is not None:
        raise MoveTargetError(SESSION_UNAVAILABLE)
    if session.stale and not allow_stale:
        raise MoveTargetError("session_stale")
    # Legacy of the removed hybrid CLI mode (spec D1): such a row never moves.
    if session.hybrid:
        raise MoveTargetError("session_hybrid")
    try:
        provider = Provider(session.provider)
    except ValueError:
        raise MoveTargetError("provider_unsupported") from None
    if not is_provider_enabled(provider):
        raise MoveTargetError("provider_disabled")
    return session, provider


async def visible_move_source(session_id: object) -> tuple[str, Provider]:
    """Return the provider and project of a visible, eligible move source."""
    session, provider = await _saved_root(session_id, require_visible=True)
    return session.project_id, provider


def _picker_projects():
    # Match the picker scope: top-level projects and their direct worktrees.
    # A stale or missing directory on a parent still permits grouping valid
    # worktrees. An archived parent keeps its whole group out of the picker.
    # The projectless project and the project at its root are never
    # destinations. A project inside the root, or at an alias of it, is caught
    # by ``_selectable_projects`` and ``_destination_directory`` (SQLite LIKE
    # ignores case, so no prefix filter here).
    return Project.objects.filter(archived=False, stale=False).filter(
        Q(worktree_of__isnull=True)
        | Q(worktree_of__worktree_of__isnull=True, worktree_of__archived=False)
    ).exclude(Q(pk=PROJECTLESS_PROJECT_ID) | Q(directory=projectless_root()))


def _candidate_projects(source_id: str):
    return _picker_projects().exclude(pk=source_id)


def _destination_directory(provider: Provider, project_id: str, directory: str | None) -> str | None:
    if not directory:
        return None
    try:
        resolved = Path(directory).resolve(strict=True)
        if is_at_or_inside_root(str(resolved)):
            return None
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
        if is_at_or_inside_root(directory):
            continue
        if project_id != source_id and _destination_directory(provider, project_id, directory) is not None:
            target_ids.append(project_id)
        if parent_id is None and _can_host_worktrees(directory, git_root):
            worktree_parent_ids.append(project_id)
    return MoveTargets(source_id, provider, tuple(target_ids), tuple(worktree_parent_ids))


async def move_targets(session_id: object, *, require_visible=False) -> MoveTargets:
    """Return eligible IDs. The picker uses its own ordering and grouping."""
    session, provider = await _saved_root(session_id, require_visible=require_visible)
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

    source_directory, source_slot = await _source_location(session, provider)
    return MoveTarget(session.pk, provider, session.project_id, source_directory, target_id, destination_directory,
                      source_slot)


async def _source_location(session: Session, provider: Provider) -> tuple[str | None, str | None]:
    """Return the source directory and, for a projectless Claude Code source, its transcript folder."""
    if not is_projectless(session.project_id):
        directory = session.project.directory
        return (await asyncio.to_thread(os.path.realpath, directory) if directory else None), None
    if not session.projectless_folder:
        raise MoveTargetError(SESSION_UNAVAILABLE)
    directory = await asyncio.to_thread(os.path.realpath, session.projectless_folder)
    slot = claude_transcript_folder(session.file_path) if provider == Provider.CLAUDE_CODE else None
    return directory, slot


async def recorded_move_target(session_id: str, provider: Provider, source_id: str, destination_id: str) -> MoveTarget:
    """Rebuild the target of a move that left only its two project ids.

    The directories come from the project rows. ``destination_directory`` is
    None when the destination has no directory: the caller checks it. A
    projectless source takes its session folder and transcript folder from the
    session row while the row is still in projectless. After the re-home they
    stay None: the destination checks still work, a source check answers
    ``other``.
    """
    directories = {pk: directory async for pk, directory in Project.objects.filter(
        pk__in=[source_id, destination_id]).values_list("pk", "directory")}
    source_directory, source_slot = directories.get(source_id), None
    if is_projectless(source_id):
        session = await Session.objects.filter(pk=session_id, project_id=source_id).only(
            "project_id", "file_path", "projectless_folder",
        ).afirst()
        if session is not None and session.projectless_folder:
            source_directory, source_slot = await _source_location(session, provider)
    return MoveTarget(session_id, provider, source_id, source_directory, destination_id,
                      directories.get(destination_id), source_slot)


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
