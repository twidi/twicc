"""Move a session's relational data in the caller's DB writer lease."""

import asyncio
import logging
import os
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from channels.layers import get_channel_layer
from django.db import transaction

from twicc.core.enums import Provider
from twicc.core.models import ArtifactBookmark, Project, Session, SessionType, TimelineEvent
from twicc.core.services.session_timeline import set_session_project_override
from twicc.paths import cwd_encodes_to_project
from twicc.projectless import PROJECTLESS_PROJECT_ID, folder_outside_root, is_projectless
from twicc.projects import ensure_project_directory, register_project_db_only, update_project_metadata
from twicc.provider_homes import claude_projects_dir
from twicc.providers.live_aggregates import apply_contribution_changes, session_contribution
from twicc.providers.plan_docs import normalize_stored_path, resolve_stored_path
from twicc.thread_lanes import thread_lane_task

logger = logging.getLogger(__name__)


class RehomeOutcome(NamedTuple):
    session_id: str
    provider: str
    old_project_id: str
    new_project_id: str
    subagent_ids: tuple[str, ...]
    hidden: bool
    mover_witness: object = None


_pending_rehomes: deque[RehomeOutcome] = deque()


class OutOfRootRow(NamedTuple):
    """A root row of the projectless project whose session folder is outside the current root."""

    session_id: str
    file_path: str
    cwd: str | None  # the last cwd of the transcript
    projectless_folder: str


def out_of_root_projectless_rows(provider: str) -> list[OutOfRootRow]:
    """Return the root rows of the projectless project whose session folder is outside the current root.

    They come from another data directory: the data directory moved, or a
    development worktree copied the main database (spec §6.1, §6.2). Their
    folder no longer matches the membership rule, so the boot sync gives each
    one back to an ordinary project. One query on the projectless project.
    """
    rows = Session.objects.filter(project_id=PROJECTLESS_PROJECT_ID, provider=provider, type=SessionType.SESSION)
    return [
        OutOfRootRow(*row)
        for row in rows.values_list("id", "file_path", "cwd", "projectless_folder")
        if folder_outside_root(row[3])
    ]


def has_pending_rehome() -> bool:
    return bool(_pending_rehomes)


def take_pending_rehomes() -> list[RehomeOutcome]:
    outcomes = []
    while True:
        try:
            outcomes.append(_pending_rehomes.popleft())
        except IndexError:
            return outcomes


def update_subagent_path_sync(session_id: str, file_path: str) -> bool:
    rows = Session.objects.filter(pk=session_id, type=SessionType.SUBAGENT).exclude(file_path=file_path)
    return bool(rows.update(file_path=file_path, stale=False))


def _sidecar_files(sidecar):
    return {
        (Path(parent) / filename).relative_to(sidecar)
        for parent, _, names in os.walk(sidecar)
        for filename in names
    }


def recorded_sidecar_exists(projects_dir, recorded_path, session_id, listings):
    """Check each source sidecar once, even when hundreds of children move together."""
    parts = Path(recorded_path).parts
    if len(parts) < 3 or parts[1] != session_id:
        return (projects_dir / recorded_path).exists()
    source = projects_dir / parts[0] / session_id
    if source not in listings:
        listings[source] = _sidecar_files(source)
    return Path(*parts[2:]) in listings[source]


def _update_sidecar_paths(children, new_file_path, session_id):
    projects_dir = claude_projects_dir()
    folder = Path(new_file_path).parent
    destination_files = _sidecar_files(projects_dir / folder / session_id)
    originals = {}
    changed = []
    for child in children:
        # A missing sidecar can leave a child's path several moves behind its project.
        parts = Path(child.file_path).parts
        if len(parts) < 3 or parts[1] != session_id:
            continue
        relative = Path(*parts[2:])
        if relative not in destination_files:
            continue
        if folder != Path(parts[0]) and recorded_sidecar_exists(projects_dir, child.file_path, session_id, originals):
            continue
        child.file_path = str(folder.joinpath(*parts[1:]))
        child.stale = False
        changed.append(child)
    Session.objects.bulk_update(changed, ["file_path", "stale"])


def _move_between_folders(root: Session, new_file_path: str | None, projectless_folder: str | None) -> None:
    """Follow a projectless session into another session folder. The project does not change.

    Records no move event and touches no counter. Queues an outcome whose two
    project ids are equal, so the effects update the live agent's cwd.
    """
    fields = {}
    if new_file_path is not None and new_file_path != root.file_path:
        fields.update(file_path=new_file_path, stale=False)
    if projectless_folder is not None and projectless_folder != root.projectless_folder:
        fields["projectless_folder"] = projectless_folder
    if not fields:
        return

    session_id = root.pk
    children = list(Session.objects.filter(parent_session_id=session_id)) if root.provider == Provider.CLAUDE_CODE else []
    Session.objects.filter(pk=session_id).update(**fields)
    if children:
        if projectless_folder is not None:
            Session.objects.filter(parent_session_id=session_id).update(projectless_folder=projectless_folder)
        if "file_path" in fields:
            _update_sidecar_paths(children, new_file_path, session_id)
    if projectless_folder is not None:
        from twicc.core.services.projectless_folders import ensure_folder_sync
        ensure_folder_sync(projectless_folder)

    child_ids = tuple(child.pk for child in children)
    outcome = RehomeOutcome(session_id, root.provider, root.project_id, root.project_id, child_ids, root.hidden)
    transaction.on_commit(lambda: _pending_rehomes.append(outcome))


@transaction.atomic
def rehome_session_sync(session_id: str, new_project_id: str, *, new_file_path: str | None = None,
                        directory: str | None = None, projectless_folder: str | None = None) -> RehomeOutcome | None:
    """Move a session and its Claude Code subagents to ``new_project_id``.

    For the projectless destination the caller passes the session folder in
    ``projectless_folder`` (the row's stated cwd is not updated yet) and
    ``directory`` is ignored. Any other destination clears the folder. A
    projectless session that changes session folder stays in its project:
    see :func:`_move_between_folders`; it returns None like every other
    same-project call. A projectless destination with no session folder is
    refused (logged, returns None).
    """
    from twicc.providers.compute_base import BaseSessionCompute

    root = Session.objects.select_related("project__worktree_of").filter(pk=session_id, type=SessionType.SESSION).first()
    if root is None:
        return None
    if root.project_id == new_project_id:
        if is_projectless(new_project_id):
            _move_between_folders(root, new_file_path, projectless_folder)
        return None

    into_projectless = is_projectless(new_project_id)
    if into_projectless and projectless_folder is None:
        # No path heals a projectless row with no session folder, and it cannot receive a message.
        logger.error("Refusing to re-home session %s into the projectless project with no session folder", session_id)
        return None
    if not into_projectless:
        projectless_folder = None
    old_project_id = root.project_id
    children = list(Session.objects.filter(parent_session_id=session_id)) if root.provider == Provider.CLAUDE_CODE else []
    before = [session_contribution(row) for row in (root, *children)]
    old_roots = BaseSessionCompute._plan_doc_roots(root)
    # No session cwd ever sets the directory of the projectless project.
    directory = None if into_projectless else directory or root.stated_cwd
    if directory and not cwd_encodes_to_project(directory, new_project_id):
        directory = None
    destination, _, _ = register_project_db_only(new_project_id, directory=directory)

    if directory and destination.directory != directory:
        ensure_project_directory(new_project_id, directory, current_project=destination)
        destination.directory = directory

    fields = {"project_id": new_project_id, "search_version": None, "projectless_folder": projectless_folder}
    if new_file_path is not None:
        fields.update(file_path=new_file_path, stale=False)
    for entry in root.plan_paths:
        path = entry["path"]
        if not os.path.isabs(path):
            absolute = resolve_stored_path(path, old_roots)
            if absolute:
                entry["path"] = normalize_stored_path(absolute, destination.directory)
                fields["plan_paths"] = root.plan_paths
    Session.objects.filter(pk=session_id).update(**fields)
    root.project_id = new_project_id
    child_ids = tuple(child.pk for child in children)
    if children:
        Session.objects.filter(parent_session_id=session_id).update(
            project_id=new_project_id, projectless_folder=projectless_folder,
        )
        if new_file_path is not None:
            _update_sidecar_paths(children, new_file_path, session_id)
    if projectless_folder is not None:
        from twicc.core.services.projectless_folders import ensure_folder_sync
        ensure_folder_sync(projectless_folder)

    after = [item._replace(project_id=new_project_id) for item in before]
    apply_contribution_changes([], [], before_sessions=before, after_sessions=after)
    ids = (session_id, *child_ids)
    TimelineEvent.objects.filter(session_id__in=ids, project_id=old_project_id).update(project_id=new_project_id)
    ArtifactBookmark.objects.filter(session_id=session_id).update(project_id=new_project_id)
    update_project_metadata(old_project_id)
    update_project_metadata(new_project_id)
    set_session_project_override(ids, new_project_id)
    from twicc.core.services.session_move_attribution import record_observed_move
    record_observed_move(root, old_project_id, new_project_id)
    from twicc.core.services.session_move import capture_witness
    witness = capture_witness(session_id, old_project_id, new_project_id)
    outcome = RehomeOutcome(session_id, root.provider, old_project_id, new_project_id, child_ids, root.hidden, witness)

    transaction.on_commit(lambda: _pending_rehomes.append(outcome))
    return outcome


# Each session drains its committed transitions in order. A slow provider
# reply or process stop cannot delay another session's send barrier.
_effect_queues: dict[str, deque[RehomeOutcome]] = {}
_effect_runners: dict[str, asyncio.Task] = {}


async def _drain_session_effects(session_id, queue):
    try:
        while queue:
            with _effect(session_id, "process committed transition"):
                await _run_rehome_effects(queue.popleft())
    finally:
        _effect_queues.pop(session_id, None)
        _effect_runners.pop(session_id, None)


def start_pending_rehome_effects() -> None:
    for outcome in take_pending_rehomes():
        sid = outcome.session_id
        queue = _effect_queues.setdefault(sid, deque())
        queue.append(outcome)
        if sid not in _effect_runners:
            _effect_runners[sid] = thread_lane_task("rehome-effects", _drain_session_effects(sid, queue), fresh=True)


async def wait_rehome_effects() -> None:
    while _effect_runners:
        await asyncio.gather(*tuple(_effect_runners.values()))


async def run_pending_rehome_effects() -> None:
    start_pending_rehome_effects()
    await wait_rehome_effects()


@contextmanager
def _effect(session_id, operation):
    try:
        yield
    except Exception:
        logger.exception("Re-home effect %s failed for session %s", operation, session_id)


async def _destination_paths(sid: str, new_id: str) -> tuple[str | None, str | None]:
    """Return the agent cwd and the project directory of a re-homed session.

    Both are ``Project.directory``, except for the projectless destination:
    the agent runs in the row's session folder and the project has no
    directory. The directory-keyed project hooks must never get the folder:
    ``ensure_worktree_link`` would link the projectless project to the git
    repository that holds the data directory.
    """
    if is_projectless(new_id):
        folder = None
        with _effect(sid, "read session folder"):
            folder = await Session.objects.filter(pk=sid).values_list("projectless_folder", flat=True).afirst()
        return folder, None
    directory = None
    with _effect(sid, "read destination directory"):
        directory = await Project.objects.filter(pk=new_id).values_list("directory", flat=True).afirst()
    return directory, directory


async def _settle_rehomed_agent(registry, outcome: RehomeOutcome, result, agent_cwd: str | None) -> None:
    """Broadcast an updated agent, or stop an idle one (it clears the send barrier armed by the update)."""
    from twicc.core.services.session_visibility import _broadcast_live_process_state

    sid = outcome.session_id
    if result == "updated":
        with _effect(sid, "broadcast process state"):
            await _broadcast_live_process_state(sid)
    if result == "idle":
        with _effect(sid, "stop idle agent"):
            result = await registry.stop_rehomed_agent(sid, outcome.new_project_id, agent_cwd, outcome.provider)
        if result == "updated":
            with _effect(sid, "broadcast process state"):
                await _broadcast_live_process_state(sid)


async def _run_rehome_effects(outcome: RehomeOutcome) -> None:
    from twicc.agent.registry import get_agent_manager_registry
    from twicc.core.services.artifact_bookmark_mutation import broadcast_artifact_bookmark_updated
    from twicc.core.services.session_update import broadcast_session_row
    from twicc.core.services.session_visibility import _broadcast_project_updated
    from twicc.projects import ensure_project_color, ensure_worktree_link
    from twicc.providers.subagents_signal import note_subagent_changed
    from twicc.search import areindex_session
    from twicc.workspaces import auto_add_project_to_workspaces

    sid = outcome.session_id
    new_id = outcome.new_project_id
    result = None
    agent_cwd, directory = await _destination_paths(sid, new_id)
    registry = get_agent_manager_registry()
    if outcome.old_project_id == new_id:
        # A projectless session changed session folder: only its agent and its row change.
        with _effect(sid, "update agent"):
            result = registry.update_rehomed_agent(sid, new_id, agent_cwd)
        with _effect(sid, "broadcast session"):
            await broadcast_session_row(sid)
        for child in outcome.subagent_ids:
            with _effect(sid, "announce subagent"):
                note_subagent_changed(child)
        await _settle_rehomed_agent(registry, outcome, result, agent_cwd)
        return

    mover = None
    if outcome.mover_witness is not None:
        with _effect(sid, "identify mover"):
            from twicc.core.services.session_move import observe_rehome
            manager = registry.find_manager_for_session(sid)
            agent = manager.get_live_agent(sid) if manager else None
            mover = await observe_rehome(outcome, agent)
    with _effect(sid, "update agent"):
        if mover is None:
            result = registry.update_rehomed_agent(sid, new_id, agent_cwd)
        else:
            result = registry.update_rehomed_agent(sid, new_id, agent_cwd, mover=mover)

    with _effect(sid, "confirm late move observation"):
        from twicc.agent.session_move_gate import unconfirmed_destination
        from twicc.core.services.session_move import reconcile_move

        if unconfirmed_destination(sid) == new_id:
            await reconcile_move(sid, new_id, source_id=outcome.old_project_id, watcher=True)

    with _effect(sid, "broadcast session"):
        await broadcast_session_row(sid)
    for child in outcome.subagent_ids:
        with _effect(sid, "announce subagent"):
            note_subagent_changed(child)
    for project_id in (outcome.old_project_id, new_id):
        with _effect(sid, "broadcast project"):
            await _broadcast_project_updated(project_id)
    with _effect(sid, "read bookmarks"):
        async for bookmark in ArtifactBookmark.objects.filter(session_id=sid):
            with _effect(sid, "broadcast bookmark"):
                await broadcast_artifact_bookmark_updated(bookmark)
    if not outcome.hidden:
        with _effect(sid, "broadcast move"):
            layer = get_channel_layer()
            if layer is not None and await Session.objects.filter(pk=sid, hidden=False).aexists():
                await layer.group_send("updates", {"type": "broadcast", "data": {
                    "type": "session_rehomed", "session_id": sid,
                    "old_project_id": outcome.old_project_id, "new_project_id": new_id,
                }})
    await _settle_rehomed_agent(registry, outcome, result, agent_cwd)
    if directory:
        for operation in (auto_add_project_to_workspaces, ensure_worktree_link, ensure_project_color):
            with _effect(sid, "update destination project"):
                await operation(new_id, directory)
    with _effect(sid, "reindex session"):
        await areindex_session(sid)
