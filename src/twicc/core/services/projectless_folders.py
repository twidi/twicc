"""Session folders of projectless sessions: creation and trust decision.

A session folder is a direct child of the projectless root
(:func:`twicc.projectless.projectless_root`). Each folder has one
:class:`~twicc.core.models.ProjectlessFolder` row: its trust decision, and the
provider trust entries TwiCC wrote for it. The global setting
``projectlessTrustByDefault`` gives the initial decision, once, when TwiCC
creates or first sees the folder. TwiCC never imports a decision from the
provider files and never writes a trust entry for the root itself.

Projection to the provider files is lazy and per provider: a Codex write starts
a short-lived app-server process, so a creation writes no provider entry. The
agent start calls :func:`ensure_folder_projected` for its provider. A human
decision (:func:`set_folder_trust`) writes both. Every projection of a folder
runs under the projection lock of :mod:`twicc.core.services.trust` and reads
the row inside it, so a start that waits behind a trust change writes the
current decision.

Design: docs/plans/2026-12-05-projectless-sessions-design.md §4.2–§4.3.
"""

from __future__ import annotations

import asyncio
import logging
import os

from asgiref.sync import async_to_sync, sync_to_async
from channels.layers import get_channel_layer
from django.db import transaction

from twicc.core.enums import Provider
from twicc.core.models import ProjectlessFolder, Session, SessionType
from twicc.core.services import temporary_folders, trust
from twicc.core.ui_messages import ui_message_text
from twicc.paths import project_id_for_move
from twicc.projectless import (
    PROJECTLESS_PROJECT_ID,
    is_projectless,
    new_folder_name,
    projectless_root,
    session_folder_of,
)
from twicc.provider_homes import claude_projects_dir
from twicc.providers.db_writer import run_under_db_write_lock

logger = logging.getLogger(__name__)

TRUST_BY_DEFAULT_SETTING = "projectlessTrustByDefault"

_PROJECTION_FLAGS = {
    Provider.CLAUDE_CODE: "projected_claude",
    Provider.CODEX: "projected_codex",
}


# --- trust decision (sync, DB reads) -----------------------------------------


def default_folder_trust() -> bool:
    """Return the global initial decision of a new session folder (False when unset)."""
    from twicc.synced_settings import read_synced_settings

    return read_synced_settings().get(TRUST_BY_DEFAULT_SETTING) is True


def _get_or_create_folder(path: str) -> tuple[ProjectlessFolder, bool]:
    return ProjectlessFolder.objects.get_or_create(path=path, defaults={"trusted": default_folder_trust()})


def ensure_folder_sync(path: str) -> ProjectlessFolder:
    """Return the row of a session folder, created with the global setting when absent.

    The caller holds the DB write lock. A created row is broadcast after the
    commit, so every interface learns the decision of a folder it can show.

    A listed temporary folder that gets a row becomes a normal folder: it
    leaves the list first. A rollback of the caller's transaction then leaves
    the folder unlisted with no row: it is never deleted (the safe direction).
    """
    temporary_folders.note_used(path)
    folder, created = _get_or_create_folder(path)
    if created:
        trusted = folder.trusted

        def publish() -> None:
            layer = get_channel_layer()
            if layer is not None:
                async_to_sync(layer.group_send)("updates", _folder_frame(path, trusted))

        transaction.on_commit(publish, robust=True)
    return folder


def folder_trusted(path: str | None) -> bool:
    """Return the trust decision of a session folder.

    The row value; the global setting for a folder with no row yet; False for
    no folder.
    """
    if path is None:
        return False
    trusted = ProjectlessFolder.objects.filter(path=path).values_list("trusted", flat=True).first()
    return default_folder_trust() if trusted is None else trusted


def folder_session_count(path: str) -> int:
    """Return the number of root sessions (no subagents) that run in a session folder."""
    # The project filter lets the query use the project index: the folder column has none.
    return Session.objects.filter(
        project_id=PROJECTLESS_PROJECT_ID, projectless_folder=path,
        type=SessionType.SESSION, parent_session__isnull=True,
    ).count()


def session_directory(session: Session) -> str | None:
    """Return where a session runs: its session folder when projectless, else its project directory."""
    if is_projectless(session.project_id):
        return session.projectless_folder
    return session.project.directory


# --- refusal messages ----------------------------------------------------------


def projectless_directory_message() -> str:
    """Message of a refused project at or inside the projectless root."""
    return ui_message_text(
        "A project cannot be at or inside the projectless sessions folder.",
        'backend.projects.projectless_directory',
    )


def project_read_only_message() -> str:
    """Message of a refused message or session in a project at the projectless root itself."""
    return ui_message_text(
        "This project is read-only: its directory is the projectless sessions folder.",
        'backend.sessions.project_read_only',
    )


# --- folder creation ---------------------------------------------------------


def reserve_session_folder() -> str:
    """Choose a free session folder path. Writes nothing on disk or in the DB.

    A name is taken when the path is a listed temporary folder, when the
    folder exists, when Claude Code already has a project folder for that path
    (a transcript left by an older folder), when TwiCC has a folder row for it,
    or when a session row names it. Cheapest checks first. Runs off the event
    loop (it reads the disk and the DB).
    """
    root = projectless_root()
    projects_dir = claude_projects_dir()

    def is_taken(name: str) -> bool:
        path = f"{root}/{name}"
        return (
            temporary_folders.is_temporary(path)
            or os.path.lexists(path)
            or os.path.lexists(projects_dir / project_id_for_move(Provider.CLAUDE_CODE, path))
            or ProjectlessFolder.objects.filter(path=path).exists()
            # The project filter lets the query use the project index: the
            # folder column has none, and only projectless rows have a folder.
            or Session.objects.filter(project_id=PROJECTLESS_PROJECT_ID, projectless_folder=path).exists()
        )

    return f"{root}/{new_folder_name(is_taken)}"


def _require_session_folder(path: str) -> None:
    if not path or session_folder_of(path) != path:
        raise ValueError(f"Not a projectless session folder: {path!r}")


def _make_folder(path: str) -> None:
    os.makedirs(projectless_root(), exist_ok=True)
    os.mkdir(path)


async def create_session_folder(path: str) -> None:
    """Create a session folder on disk and its row, then broadcast the decision.

    Writes no provider trust entry (see :func:`ensure_folder_projected`).
    Raises ``FileExistsError`` when the folder exists, ``ValueError`` for a
    path that is not a session folder.
    """
    _require_session_folder(path)
    await asyncio.to_thread(_make_folder, path)
    folder, _ = await run_under_db_write_lock(lambda: sync_to_async(_get_or_create_folder)(path))
    await _broadcast(path, folder.trusted)


# --- projection ----------------------------------------------------------------


def _projection_lock(path: str) -> asyncio.Lock:
    return trust._projection_locks.setdefault(os.path.realpath(path), asyncio.Lock())


async def _project(path: str, provider: Provider, trusted: bool) -> bool:
    """Write one provider's entry for a session folder. True when the write succeeded.

    Codex keys trust by git root: a folder inside a git repository has no own
    Codex key, so there is nothing to write and the projection is done.
    """
    try:
        if provider == Provider.CLAUDE_CODE:
            await asyncio.to_thread(trust._claude_write, path, trusted)
            return True
        key = os.path.realpath(path)
        if await asyncio.to_thread(trust._codex_root_key, path) != key:
            return True
        return bool(await trust._codex_write(key, trusted))
    except Exception:
        logger.exception("Projectless folder trust projection failed (%s, %s)", provider, path)
        return False


def _set_flags(path: str, flags: dict[str, bool], *, trusted: bool | None = None) -> None:
    rows = ProjectlessFolder.objects.filter(path=path)
    if trusted is not None:
        # Only when the decision still is the one written.
        rows = rows.filter(trusted=trusted)
    rows.update(**flags)


async def ensure_folder_projected(path: str, provider: Provider) -> None:
    """Write the trust entry of one provider for a session folder, once.

    Called at each agent start. After the first successful write, the cost is
    one row read. Never raises: a failed write is logged and leaves the flag
    false, so the next start tries again.
    """
    try:
        _require_session_folder(path)
        flag = _PROJECTION_FLAGS[Provider(provider)]
        if await ProjectlessFolder.objects.filter(path=path, **{flag: True}).aexists():
            return
        async with _projection_lock(path):
            # A joined folder can have no row yet: create it with the setting.
            folder = await run_under_db_write_lock(lambda: sync_to_async(ensure_folder_sync)(path))
            if getattr(folder, flag):
                return
            if await _project(path, provider, folder.trusted):
                await run_under_db_write_lock(
                    lambda: sync_to_async(_set_flags)(path, {flag: True}, trusted=folder.trusted)
                )
    except Exception:
        logger.exception("Projectless folder projection failed (%s, %s)", provider, path)


def _save_decision(path: str, trusted: bool) -> None:
    ProjectlessFolder.objects.update_or_create(
        path=path, defaults={"trusted": trusted, "projected_claude": False, "projected_codex": False},
    )


def _current_decision(path: str) -> bool | None:
    return ProjectlessFolder.objects.filter(path=path).values_list("trusted", flat=True).first()


async def set_folder_trust(path: str, trusted: bool, *, background: bool = False) -> None:
    """Save a human trust decision for one session folder and project it to both providers.

    The row is saved and broadcast first, so the interface answers at once.
    A provider write that fails leaves its flag false: the next start of that
    provider writes the entry. With ``background``, the projection runs as a
    background task (a Codex write starts a process): the call returns after
    the save and the broadcast. Raises ``ValueError`` for a path that is not a
    session folder (the root, a subdirectory).
    """
    _require_session_folder(path)
    await run_under_db_write_lock(lambda: sync_to_async(_save_decision)(path, trusted))
    await _broadcast(path, trusted)
    if background:
        trust._schedule_projection(_project_decision(path), f"projectless folder decision {path}")
        return
    await _project_decision(path)


async def _project_decision(path: str) -> None:
    """Project the current decision of a session folder to both providers."""
    async with _projection_lock(path):
        current = await sync_to_async(_current_decision)(path)
        if current is None:
            return
        flags = {}
        for provider, flag in _PROJECTION_FLAGS.items():
            flags[flag] = await _project(path, provider, current)
        await run_under_db_write_lock(lambda: sync_to_async(_set_flags)(path, flags, trusted=current))


# --- broadcast -----------------------------------------------------------------


def _folder_frame(path: str, trusted: bool) -> dict:
    return {
        "type": "broadcast",
        "data": {"type": "projectless_folder_updated", "path": path, "trusted": trusted},
    }


async def _broadcast(path: str, trusted: bool) -> None:
    layer = get_channel_layer()
    if layer is None:
        return
    try:
        await layer.group_send("updates", _folder_frame(path, trusted))
    except Exception:
        logger.exception("Failed to broadcast projectless_folder_updated for %s", path)


__all__ = [
    "create_session_folder",
    "default_folder_trust",
    "ensure_folder_projected",
    "ensure_folder_sync",
    "folder_session_count",
    "folder_trusted",
    "project_read_only_message",
    "projectless_directory_message",
    "reserve_session_folder",
    "session_directory",
    "set_folder_trust",
]
