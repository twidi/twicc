"""Change sidebar placement without changing the session's spawn links."""

from collections.abc import Iterable

from asgiref.sync import sync_to_async
from django.db import transaction

from twicc.core.models import Session, SessionType, TimelineKind
from twicc.core.services.session_timeline import record_event_sync
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.request_origin import capture_origin


class SidebarPlacementError(ValueError):
    """A placement request that cannot be applied."""

    def __init__(self, code: str):
        self.code = code
        super().__init__({
            "sidebar_placement_bad_request": "Invalid sidebar placement request.",
            "sidebar_placement_unavailable": "A session in this sidebar placement is unavailable.",
            "sidebar_placement_cycle": "This sidebar placement would create a cycle.",
        }[code])


def configured_parent_id(session: Session) -> str | None:
    """Return the direct sidebar parent regardless of filters or visibility."""
    if session.sidebar_parent_id is not None:
        return session.sidebar_parent_id
    if session.sidebar_tree_root or session.tree_detached:
        return None
    return session.spawned_by_id


def _creates_cycle(
    session_id: str, parent_id: str | None, *, known_parents: dict[str, str | None] | None = None,
) -> bool:
    seen = {session_id}
    ancestors = Session.objects.only("sidebar_parent", "sidebar_tree_root", "tree_detached", "spawned_by")
    while parent_id is not None:
        if parent_id in seen:
            return True
        seen.add(parent_id)
        if known_parents is not None and parent_id in known_parents:
            parent_id = known_parents[parent_id]
            continue
        parent = ancestors.filter(pk=parent_id).first()
        next_id = configured_parent_id(parent) if parent is not None else None
        if known_parents is not None:
            known_parents[parent_id] = next_id
        parent_id = next_id
    return False


def recover_deleted_sidebar_parents(session_ids: Iterable[str]) -> list[str]:
    """Repair the surviving children of deleted manual parents in the delete transaction."""
    sessions = list(
        Session.objects.filter(id__in=session_ids)
        .only("sidebar_parent", "sidebar_tree_root", "tree_detached", "spawned_by", "tree_placement_revision")
        .order_by("id")
    )
    # Start with every affected row at the root. Each accepted edge becomes
    # part of the graph for the next row's cycle check. Cache other ancestors
    # in the same map for the duration of this repair.
    parents: dict[str, str | None] = dict.fromkeys(session.id for session in sessions)
    for session in sessions:
        session.sidebar_tree_root = False
        parent_id = configured_parent_id(session)
        if _creates_cycle(session.id, parent_id, known_parents=parents):
            session.sidebar_tree_root = True
        else:
            parents[session.id] = parent_id
        session.tree_placement_revision += 1

    Session.objects.bulk_update(sessions, ["sidebar_tree_root", "tree_placement_revision"])
    return [session.id for session in sessions]


@transaction.atomic
def _apply_change(
    session_id: str,
    parent_id: str | None,
    *,
    tree_detached: bool | None = None,
    allow_hidden: bool = False,
) -> bool:
    sessions = Session.objects.filter(type=SessionType.SESSION, parent_session__isnull=True)
    visible = sessions.filter(hidden=False)
    source = (sessions if allow_hidden else visible).filter(pk=session_id).first()
    if source is None or (parent_id is not None and not visible.filter(pk=parent_id).exists()):
        raise SidebarPlacementError("sidebar_placement_unavailable")

    old_placement = (source.sidebar_parent_id, source.sidebar_tree_root, source.tree_detached)
    if parent_id is not None and parent_id == source.spawned_by_id:
        parent_id = None
        tree_detached = False
    source.sidebar_parent_id = parent_id
    source.sidebar_tree_root = False
    if tree_detached is not None:
        source.tree_detached = tree_detached

    if _creates_cycle(source.id, configured_parent_id(source)):
        raise SidebarPlacementError("sidebar_placement_cycle")
    if old_placement == (source.sidebar_parent_id, source.sidebar_tree_root, source.tree_detached):
        return False

    source.tree_placement_revision += 1
    source.save(update_fields=["sidebar_parent", "sidebar_tree_root", "tree_detached", "tree_placement_revision"])
    if source.tree_detached != old_placement[2]:
        record_event_sync(
            TimelineKind.TREE_DETACHED_STARTED if source.tree_detached else TimelineKind.TREE_DETACHED_ENDED,
            session_id=source.id, project_id=source.project_id, provider=source.provider, origin=capture_origin(),
        )
    return True


async def apply_sidebar_parent_change(session_id: str, parent_id: str | None) -> bool:
    """Set a manual parent or clear the current manual placement."""
    if parent_id is not None and (
        not isinstance(parent_id, str) or not parent_id.strip() or len(parent_id) > Session._meta.pk.max_length
    ):
        raise SidebarPlacementError("sidebar_placement_bad_request")
    return await run_under_db_write_lock(lambda: sync_to_async(_apply_change)(session_id, parent_id))


async def apply_session_tree_detached_change(
    session: Session, tree_detached: bool, *, allow_hidden: bool = True,
) -> bool:
    """Explicitly detach from or reattach to the spawner and clear any manual placement."""
    return await run_under_db_write_lock(
        lambda: sync_to_async(_apply_change)(session.id, None, tree_detached=tree_detached, allow_hidden=allow_hidden),
    )
