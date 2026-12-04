"""Move a session's relational data in the caller's DB writer lease."""

import os
from collections import deque
from pathlib import Path
from typing import NamedTuple

from django.db import transaction

from twicc.core.enums import Provider
from twicc.core.models import ArtifactBookmark, Session, SessionType, TimelineActor, TimelineEvent, TimelineKind
from twicc.core.services.session_timeline import record_event_sync, set_session_project_override
from twicc.paths import cwd_encodes_to_project
from twicc.projects import register_project_db_only, update_project_metadata
from twicc.provider_homes import claude_projects_dir
from twicc.providers.live_aggregates import apply_contribution_changes, session_contribution
from twicc.providers.plan_docs import normalize_stored_path, resolve_stored_path


class RehomeOutcome(NamedTuple):
    session_id: str
    provider: str
    old_project_id: str
    new_project_id: str
    subagent_ids: tuple[str, ...]
    hidden: bool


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


def _update_sidecar_paths(children, new_file_path, session_id):
    projects_dir = claude_projects_dir()
    folder = Path(new_file_path).parent
    sidecar = projects_dir / folder / session_id
    files = {
        (Path(parent) / filename).relative_to(sidecar)
        for parent, _, names in os.walk(sidecar)
        for filename in names
    }
    changed = []
    for child in children:
        # A missing sidecar can leave a child's path several moves behind its project.
        parts = Path(child.file_path).parts
        if len(parts) >= 3 and parts[1] == session_id and Path(*parts[2:]) in files:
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
    directory = directory or getattr(root, "stated_cwd", None)
    if directory and not cwd_encodes_to_project(directory, new_project_id):
        directory = None
    destination, _, _ = register_project_db_only(new_project_id, directory=directory)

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
    record_event_sync(TimelineKind.SESSION_PROJECT_CHANGED, session_id=session_id, project_id=new_project_id,
                      provider=root.provider, actor=TimelineActor.SYSTEM,
                      data={"old_project_id": old_project_id, "new_project_id": new_project_id})
    outcome = RehomeOutcome(session_id, root.provider, old_project_id, new_project_id, child_ids, root.hidden)

    def committed():
        set_session_project_override(ids, new_project_id)
        _pending_rehomes.append(outcome)

    transaction.on_commit(committed)
    return outcome
