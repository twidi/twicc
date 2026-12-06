"""Back orchestration for project trust: ``resolve`` (with seeding) and ``decide``.

Glues the pure resolver (:mod:`twicc.trust`) to the provider-config projection
(:mod:`twicc.providers.claude_code.trust`, :mod:`twicc.providers.codex.trust`)
and the DB. The DB is the source of truth; provider configs are a write-mostly
projection, read once per project at seeding (guarded by ``trust_imported``).
See docs/archives/plans/2026-06-09-project-trust-design.md §5–§6.

Both entry points are async (they do provider IO) and never raise on a provider
write failure — the DB decision stands regardless.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import AsyncExitStack
from weakref import WeakValueDictionary

from asgiref.sync import sync_to_async
from django.db import transaction

from twicc.projectless import PROJECTLESS_PROJECT_ID, is_projectless, projectless_root, session_folder_of
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.thread_lanes import thread_lane_task
from twicc.trust import TrustResolution, effective_trust, load_trust_rows

logger = logging.getLogger(__name__)

# Keeps strong references to in-flight background projection tasks so they
# are not garbage-collected mid-run (asyncio only holds weak refs).
_projection_tasks: set[asyncio.Task] = set()


def _schedule_projection(coro, label: str) -> None:
    """Run a provider-config projection in the background, never raising.

    Provider writes are best-effort (the DB is the source of truth) and can be
    slow — the Codex write spawns an app-server subprocess. Keeping them out of
    the request path makes ``resolve``/``decide`` respond as soon as the DB is
    settled, so a slow or failing projection can no longer stall or break the
    frontend trust gate (the root of the "session silently seeded untrusted"
    incident).
    """

    async def _run() -> None:
        try:
            await coro
        except Exception:
            logger.exception("Trust projection failed (%s)", label)

    # Outlives its caller (a request, the drop watcher, the backfill): its own lane.
    task = thread_lane_task("trust-projection", _run())
    _projection_tasks.add(task)
    task.add_done_callback(_projection_tasks.discard)


# --- key / git helpers (sync, filesystem) ---------------------------------


def _is_git(directory: str) -> bool:
    from twicc.git import resolve_git_from_path

    return resolve_git_from_path(directory, use_cache=False) is not None


def _codex_root_key(directory: str) -> str:
    """The canonical (realpath) Codex trust key for *directory*.

    = the git root when *directory* is in a repo (the worktree's own root for a
    worktree), else the directory itself.
    """
    from twicc.git import resolve_git_from_path

    resolved = resolve_git_from_path(directory, use_cache=False)
    root = resolved[0] if resolved else directory
    return os.path.realpath(root)


# --- provider IO wrappers -------------------------------------------------


def _is_projectless_root(path: str | None) -> bool:
    """True for the projectless root itself (after symlink resolution)."""
    return bool(path) and os.path.realpath(path) == projectless_root()


def _refuse_projectless_root(path: str) -> bool:
    """True, with a warning, when *path* is the projectless root.

    A trust entry for the root would cover every session folder in Claude
    Code: TwiCC never writes nor clears one, whatever the flow.
    """
    if not _is_projectless_root(path):
        return False
    logger.warning("Refusing to write a provider trust entry for the projectless root %s", path)
    return True


def _claude_write(directory: str, trusted: bool) -> None:
    from twicc.core.enums import Provider
    from twicc.logging_context import provider_log_context
    from twicc.providers.claude_code import trust as claude_trust

    if _refuse_projectless_root(directory):
        return
    with provider_log_context(Provider.CLAUDE_CODE):
        claude_trust.write_trust(directory, trusted)


async def _codex_write(root_key: str, trusted: bool) -> bool:
    """Write the Codex entry. True when the write succeeded."""
    from twicc.core.enums import Provider
    from twicc.logging_context import provider_log_context
    from twicc.providers.codex import trust as codex_trust

    if _refuse_projectless_root(root_key):
        return False
    with provider_log_context(Provider.CODEX):
        return await codex_trust.write_trust(root_key, trusted)


def _claude_clear(directory: str) -> None:
    from twicc.core.enums import Provider
    from twicc.logging_context import provider_log_context
    from twicc.providers.claude_code import trust as claude_trust

    if _refuse_projectless_root(directory):
        return
    with provider_log_context(Provider.CLAUDE_CODE):
        claude_trust.clear_trust(directory)


async def _codex_clear(root_key: str) -> bool:
    """Clear the Codex entry. True when the write succeeded."""
    from twicc.core.enums import Provider
    from twicc.logging_context import provider_log_context
    from twicc.providers.codex import trust as codex_trust

    if _refuse_projectless_root(root_key):
        return False
    with provider_log_context(Provider.CODEX):
        return await codex_trust.clear_trust(root_key)


def _seed_read(directory: str) -> bool | None:
    """Read the project's OWN trust from both providers and collapse it.

    Claude: the exact-path entry. Codex: only when the project is itself its own
    git root (otherwise the ``[projects."<root>"]`` entry belongs to an ancestor
    repo, not this project). No walk-up.

    Collapse: *trusted on either → True*. For untrusted we trust only Codex's
    explicit ``"untrusted"`` (a deliberate decline) — a Claude ``false`` is
    treated as noise (the CLI auto-creates ``false`` entries before any decision)
    and ignored, so we don't import bogus declines for projects the user trusts.
    """
    from twicc.core.enums import Provider
    from twicc.logging_context import provider_log_context
    from twicc.providers.claude_code import trust as claude_trust
    from twicc.providers.codex import trust as codex_trust

    with provider_log_context(Provider.CLAUDE_CODE):
        claude = claude_trust.read_trust(directory)
    codex: bool | None = None
    root_key = _codex_root_key(directory)
    if root_key == os.path.realpath(directory):  # P is its own root
        with provider_log_context(Provider.CODEX):
            codex = codex_trust.read_trust(root_key)

    if claude is True or codex is True:
        return True
    if codex is False:  # Codex only ever records a deliberate "untrusted"
        return False
    return None  # a Claude `false` is noise, not a decline


# --- projection / materialization -----------------------------------------


async def _project_decision(directory: str, trusted: bool, key: str) -> None:
    """Write an EXPLICIT decision onto the providers (the project's own keys).

    Codex is keyed by the git root, so we only write it when the project IS its
    own root — for a subdir of a repo the entry would belong to (and clobber) the
    repo, and Codex cannot represent a subdir's trust independently anyway (design
    §10). Claude is keyed per-directory, so it always records the decision.
    """
    if not directory:
        return
    await asyncio.to_thread(_claude_write, directory, trusted)
    if key == os.path.realpath(directory):
        await _codex_write(key, trusted)


async def _clear_project_entries(directory: str, key: str) -> None:
    """Remove the project's own provider entries (used when resetting to inherit).

    Same own-root guard as ``_project_decision`` for Codex so we never clear an
    ancestor repo's entry.
    """
    if not directory:
        return
    await asyncio.to_thread(_claude_clear, directory)
    if key == os.path.realpath(directory):
        await _codex_clear(key)


async def _materialize(target, source_directory: str | None, state: bool, project_key: str) -> None:
    """Write a project's own provider entries for an INHERITED resolution, only
    where the provider would not natively see it as trusted.

    - Claude: only **worktrees** (the walk-up covers ordinary subdirs via the
      explicit ancestor's entry; worktrees are not inherited — security patch).
    - Codex: only when the project's git-root key differs from the source's
      (i.e. a worktree, or a descendant whose trust source sits above its git
      root). An ordinary in-repo subdir shares the repo's git-root entry → skip.
    """
    directory = target.directory
    if not directory:
        return

    if target.worktree_of_id is not None:
        await asyncio.to_thread(_claude_write, directory, state)

    source_key = (
        await asyncio.to_thread(_codex_root_key, source_directory)
        if source_directory
        else None
    )
    if project_key and project_key != source_key:
        await _codex_write(project_key, state)


# --- broadcast ------------------------------------------------------------


async def _broadcast_project_updated(project_id: str) -> None:
    """Emit a ``project_updated`` WS event so all clients see the new trust."""
    from channels.layers import get_channel_layer

    from twicc.core.models import Project
    from twicc.core.serializers import serialize_project

    layer = get_channel_layer()
    if layer is None:
        return
    try:
        project = await Project.objects.filter(id=project_id).afirst()
        if project is not None:
            await layer.group_send(
                "updates",
                {
                    "type": "broadcast",
                    "data": {
                        "type": "project_updated",
                        "project": serialize_project(project),
                    },
                },
            )
    except Exception:
        logger.exception("Failed to broadcast project_updated for %s", project_id)


# --- DB load --------------------------------------------------------------


def _load_resolution(project_id: str):
    """Return ``(target_row, resolution, source_directory)`` (sync DB access)."""
    rows = load_trust_rows()
    by_id = {r.id: r for r in rows}
    target = by_id.get(project_id)
    if target is None:
        return None, None, None
    resolution = effective_trust(target, rows)
    source_directory = None
    if resolution.source_id and resolution.source_id in by_id:
        source_directory = by_id[resolution.source_id].directory
    return target, resolution, source_directory


# --- enforcement (Part 2) ---------------------------------------------------
#
# Sync helpers used by the agent build paths to clamp permission settings in
# untrusted projects. The clamp is the backend security floor: it never trusts
# the frontend (which filters choices for UX only). Unknown trust is treated as
# untrusted — the session-creation gate normally forces a decision first, so an
# unresolved state here means the gate was bypassed.
# See docs/archives/plans/2026-06-09-project-trust-design.md §13.


def project_is_untrusted(project_id: str, *, directory: str | None = None) -> bool:
    """True when the project's effective trust is NOT trusted (sync, DB reads).

    Pure resolution — no provider-config seeding (the gate already did it).
    For the projectless project, the answer is the decision of the session
    folder that contains *directory* (untrusted with no folder).
    """
    if is_projectless(project_id):
        from twicc.core.services.projectless_folders import folder_trusted

        return not folder_trusted(session_folder_of(directory))

    from twicc.trust import resolve_project

    return resolve_project(project_id).state is not True


def untrusted_permission_mode_default(provider) -> str:
    """The provider's configured default permission mode for untrusted projects.

    Reads the global synced setting; falls back to the provider's hard default.
    A configured value outside the provider's untrusted-allowed set (stale or
    hand-edited settings.json) is ignored in favor of the hard default.
    """
    from twicc.providers.helpers import get_provider_helpers
    from twicc.synced_settings import read_synced_settings

    helpers = get_provider_helpers(provider)
    key = helpers.UNTRUSTED_PERMISSION_MODE_SYNCED_KEY
    if key is None:
        raise ValueError(f"Provider {provider!r} has no untrusted permission mode")
    value = read_synced_settings().get(key)
    if value in helpers.UNTRUSTED_PERMISSION_MODES:
        return value
    return helpers.SYNCED_SETTINGS_DEFAULTS[key]


def clamp_permission_mode_for_untrusted(provider, permission_mode: str | None) -> str:
    """Clamp a permission mode to the provider's untrusted-allowed set.

    In-set values pass through; anything else (including ``None``) falls back to
    the global untrusted default. Callers apply this only when the project
    resolved untrusted (:func:`project_is_untrusted`).
    """
    from twicc.providers.helpers import get_provider_helpers

    helpers = get_provider_helpers(provider)
    if permission_mode in helpers.UNTRUSTED_PERMISSION_MODES:
        return permission_mode
    clamped = untrusted_permission_mode_default(provider)
    if permission_mode is not None:
        logger.warning(
            "Untrusted project: permission_mode %r clamped to %r (%s)",
            permission_mode, clamped, provider,
        )
    return clamped


# --- public entry points --------------------------------------------------


# Every provider projection for a directory, including an explicit Claude
# reapply, shares one lane. Idle directories retain no lock.
_projection_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


async def _project_current(project_id, directory, *, action, expected=None, exact_directory=None):
    if not directory:
        return False
    canonical = os.path.realpath(directory)
    codex_key = canonical if action == "reapply" else await asyncio.to_thread(_codex_root_key, directory)
    # A subdirectory can materialize inherited Codex trust at its Git root.
    # Serialize every actual native key, then reread the decision. A fixed
    # acquisition order permits overlapping directory/root projections.
    async with AsyncExitStack() as locks:
        for key in sorted({canonical, codex_key}):
            await locks.enter_async_context(_projection_locks.setdefault(key, asyncio.Lock()))
        target, resolution, source = await sync_to_async(_load_resolution)(project_id)
        if target is None or target.directory != directory:
            return False
        if action == "reapply":
            if (resolution.state is not True or (target, resolution) != expected
                    or os.path.realpath(directory) != exact_directory):
                return False
            await asyncio.to_thread(_claude_write, exact_directory, True)
            return True

        # A foreground edit can commit while an older background task is
        # waiting for this lock. Always project the current DB decision.
        if action == "materialize":
            if resolution.state is not None:
                await _materialize(target, source, resolution.state, codex_key)
        elif target.trust is not None:
            await _project_decision(directory, target.trust, codex_key)
        else:
            await _clear_project_entries(directory, codex_key)
            if resolution.state is not None:
                await _materialize(target, source, resolution.state, codex_key)
        return True


async def reapply_claude_trust(target, resolution, exact_directory):
    """Project the approved effective value only to the exact Claude key."""
    return await _project_current(target.id, target.directory, action="reapply", expected=(target, resolution),
                                  exact_directory=exact_directory)


@transaction.atomic
def _finish_import(project_id, directory, seed, propagation):
    from twicc.core.models import Project

    target, resolution, _ = _load_resolution(project_id)
    project = Project.objects.filter(pk=project_id)
    if target is None:
        return TrustResolution(None, None, "unresolved"), None
    if target.directory != directory or project.values_list("trust_imported", flat=True).get():
        return resolution, None
    if resolution.state is not None:
        project.update(trust_imported=True)
        return resolution, "materialize"
    if seed is not None:
        project.update(trust=seed, trust_imported=True, trust_propagation=propagation)
        return TrustResolution(seed, project_id, "seed"), "seed"
    return resolution, None


async def resolve_project_trust(project_id: str, *, directory: str | None = None) -> dict:
    """Import once. Recheck effective trust under the writer lease after provider I/O.

    For the projectless project, return the decision of the session folder
    that contains *directory*, as an own decision. No provider file is read:
    a session folder never imports trust.
    """
    from twicc.core.models import Project

    if is_projectless(project_id):
        from twicc.core.services.projectless_folders import folder_trusted

        state = await sync_to_async(folder_trusted)(session_folder_of(directory))
        return TrustResolution(state, PROJECTLESS_PROJECT_ID, "self")._asdict()

    target, resolution, _ = await sync_to_async(_load_resolution)(project_id)
    if target is None:
        return {"state": None, "via": "unresolved", "source_id": None}
    if await Project.objects.filter(pk=project_id, trust_imported=False).aexists():
        seed = propagation = None
        if resolution.state is None and target.directory:
            seed = await asyncio.to_thread(_seed_read, target.directory)
            if seed is not None:
                propagation = await asyncio.to_thread(_is_git, target.directory)
        resolution, action = await run_under_db_write_lock(
            lambda: sync_to_async(_finish_import)(project_id, target.directory, seed, propagation)
        )
        if action:
            _schedule_projection(_project_current(project_id, target.directory, action=action), f"{action} {project_id}")
        if action == "seed":
            await _broadcast_project_updated(project_id)
    else:
        # Another importer/editor may have won between the two initial reads.
        _, resolution, _ = await sync_to_async(_load_resolution)(project_id)
    return (resolution or TrustResolution(None, None, "unresolved"))._asdict()


def save_decision_sync(project_id, trusted, propagation):
    """Write an already validated decision within the caller's DB writer lease."""
    from twicc.core.models import Project

    fields = {"trust": trusted, "trust_imported": True}
    if trusted is not None:
        fields["trust_propagation"] = propagation
    return Project.objects.filter(pk=project_id).update(**fields)


async def project_saved_decision(project_id, directory):
    _schedule_projection(_project_current(project_id, directory, action="decision"), f"decision {project_id}")
    await _broadcast_project_updated(project_id)


async def decide_project_trust(project_id: str, trusted: bool | None, propagation: bool | None = None) -> dict:
    """Persist a human decision or reset to inheritance. Project the latest decision asynchronously.

    Refused for the projectless project (its trust is per session folder) and
    for a project at the projectless root (its trust entry would cover every
    session folder).
    """
    from twicc.core.models import Project

    if is_projectless(project_id):
        return {"ok": False, "error": "projectless_project"}
    row = await Project.objects.filter(id=project_id).values_list("directory").afirst()
    if row is None:
        return {"ok": False, "error": "project_not_found"}
    directory, = row
    if _is_projectless_root(directory):
        return {"ok": False, "error": "projectless_project"}
    if trusted is not None and propagation is None:
        propagation = bool(directory) and await asyncio.to_thread(_is_git, directory)
    if not await run_under_db_write_lock(lambda: sync_to_async(save_decision_sync)(project_id, trusted, propagation)):
        return {"ok": False, "error": "project_not_found"}
    await project_saved_decision(project_id, directory)
    result = {"ok": True, "state": trusted}
    if trusted is not None:
        result["propagation"] = bool(propagation)
    return result


async def backfill_unimported_trust() -> None:
    """Startup backfill: settle the trust of every not-yet-imported project.

    Until v1.8.0 the provider-config seed only ran lazily, at the first
    session-creation gate of each project — so after the upgrade every
    pre-existing project sat in the "unknown" state (treated as untrusted:
    clamped session seeds, lock indicator) even when the user had long trusted
    it in the Claude/Codex CLIs. This one-shot pass runs the exact same
    resolve+seed path per project at boot, so the existing provider state is
    imported immediately. Idempotent: only ``trust_imported=False`` projects
    are considered; projects with nothing to import stay unresolved (the gate
    will ask) and are re-checked at next boot — the per-project cost is two
    local file reads.
    """
    from twicc.core.models import Project

    ids = await sync_to_async(list)(
        Project.objects.filter(
            trust_imported=False, stale=False, directory__isnull=False,
        ).values_list("id", flat=True)
    )
    if not ids:
        return
    settled = 0
    for project_id in ids:
        try:
            result = await resolve_project_trust(project_id)
            if result.get("state") is not None:
                settled += 1
        except Exception:
            logger.exception("Trust backfill failed for project %s", project_id)
    logger.info(
        "Trust backfill: %d unimported project(s) checked, %d settled",
        len(ids), settled,
    )


__all__ = [
    "TrustResolution",
    "backfill_unimported_trust",
    "clamp_permission_mode_for_untrusted",
    "decide_project_trust",
    "project_is_untrusted",
    "resolve_project_trust",
    "untrusted_permission_mode_default",
]
