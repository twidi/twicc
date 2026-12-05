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
from twicc.core.models import ArtifactBookmark, Project, Session, SessionType, TimelineActor, TimelineEvent, TimelineKind
from twicc.core.services.session_timeline import record_event_sync, set_session_project_override
from twicc.paths import cwd_encodes_to_project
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


@transaction.atomic
def rehome_session_sync(session_id: str, new_project_id: str, *,
                        new_file_path: str | None = None, directory: str | None = None) -> RehomeOutcome | None:
    from twicc.providers.compute_base import BaseSessionCompute

    root = Session.objects.select_related("project__worktree_of").filter(pk=session_id, type=SessionType.SESSION).first()
    if root is None or root.project_id == new_project_id:
        return None

    old_project_id = root.project_id
    children = list(Session.objects.filter(parent_session_id=session_id)) if root.provider == Provider.CLAUDE_CODE else []
    before = [session_contribution(row) for row in (root, *children)]
    old_roots = BaseSessionCompute._plan_doc_roots(root)
    directory = directory or root.stated_cwd
    if directory and not cwd_encodes_to_project(directory, new_project_id):
        directory = None
    destination, _, _ = register_project_db_only(new_project_id, directory=directory)

    if directory and destination.directory != directory:
        ensure_project_directory(new_project_id, directory, current_project=destination)
        destination.directory = directory

    fields = {"project_id": new_project_id, "search_version": None}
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
    child_ids = tuple(child.pk for child in children)
    if children:
        Session.objects.filter(parent_session_id=session_id).update(project_id=new_project_id)
        if new_file_path is not None:
            _update_sidecar_paths(children, new_file_path, session_id)

    after = [item._replace(project_id=new_project_id) for item in before]
    apply_contribution_changes([], [], before_sessions=before, after_sessions=after)
    ids = (session_id, *child_ids)
    TimelineEvent.objects.filter(session_id__in=ids, project_id=old_project_id).update(project_id=new_project_id)
    ArtifactBookmark.objects.filter(session_id=session_id).update(project_id=new_project_id)
    update_project_metadata(old_project_id)
    update_project_metadata(new_project_id)
    set_session_project_override(ids, new_project_id)
    record_event_sync(TimelineKind.SESSION_PROJECT_CHANGED, session_id=session_id, project_id=new_project_id,
                      provider=root.provider, actor=TimelineActor.SYSTEM,
                      data={"old_project_id": old_project_id, "new_project_id": new_project_id})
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


async def _run_rehome_effects(outcome: RehomeOutcome) -> None:
    from twicc.agent.registry import get_agent_manager_registry
    from twicc.core.services.artifact_bookmark_mutation import broadcast_artifact_bookmark_updated
    from twicc.core.services.session_update import broadcast_session_row
    from twicc.core.services.session_visibility import _broadcast_live_process_state, _broadcast_project_updated
    from twicc.projects import ensure_project_color, ensure_worktree_link
    from twicc.providers.subagents_signal import note_subagent_changed
    from twicc.search import areindex_session
    from twicc.workspaces import auto_add_project_to_workspaces

    sid = outcome.session_id
    new_id = outcome.new_project_id
    directory = result = None
    with _effect(sid, "read destination directory"):
        directory = await Project.objects.filter(pk=new_id).values_list("directory", flat=True).afirst()
    mover = None
    registry = get_agent_manager_registry()
    if outcome.mover_witness is not None:
        with _effect(sid, "identify mover"):
            from twicc.core.services.session_move import observe_rehome
            manager = registry.find_manager_for_session(sid)
            agent = manager.get_live_agent(sid) if manager else None
            mover = await observe_rehome(outcome, agent)
    with _effect(sid, "update agent"):
        if mover is None:
            result = registry.update_rehomed_agent(sid, new_id, directory)
        else:
            result = registry.update_rehomed_agent(sid, new_id, directory, mover=mover)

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
    if result == "updated":
        with _effect(sid, "broadcast process state"):
            await _broadcast_live_process_state(sid)
    if result == "idle":
        with _effect(sid, "stop idle agent"):
            result = await registry.stop_rehomed_agent(sid, new_id, directory, outcome.provider)
        if result == "updated":
            with _effect(sid, "broadcast process state"):
                await _broadcast_live_process_state(sid)
    if directory:
        for operation in (auto_add_project_to_workspaces, ensure_worktree_link, ensure_project_color):
            with _effect(sid, "update destination project"):
                await operation(new_id, directory)
    with _effect(sid, "reindex session"):
        await areindex_session(sid)
