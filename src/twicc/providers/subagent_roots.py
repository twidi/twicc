"""Resolve flat tree anchors without imposing a valid-tree depth limit."""

from collections.abc import Mapping

from twicc.core.models import Session, SessionType
from twicc.core.prepared_queries import PreparedValues

# One read per ancestor, for every watcher event of a subagent: compiled once
# (``twicc.core.prepared_queries``), the statement ``.values(...).first()`` runs.
_PARENT_AND_TYPE = PreparedValues(
    lambda session_id: Session.objects.filter(id=session_id).values_list("parent_session_id", "type")[:1],
    session_id="\0prepared-session",
)


def resolve_flat_parent_id(
    parent_session_id: str | None,
    *,
    parent_of: Mapping[str, str | None] | None = None,
) -> str | None:
    """Return a proven root, or None for missing ancestry or a cycle.

    ``parent_of`` contains producer entries already known to be queued,
    including roots mapped to None. These rows need not exist in the DB.
    """
    current = parent_session_id
    seen = set()
    while current is not None and current not in seen:
        seen.add(current)
        if parent_of is not None and current in parent_of:
            parent = parent_of[current]
            if parent is None:
                return current
        else:
            rows = (_PARENT_AND_TYPE(session_id=current) if isinstance(current, str)
                    else Session.objects.filter(id=current).values_list("parent_session_id", "type")[:1])
            if not rows:
                return None
            parent, session_type = rows[0]
            if parent is None:
                return current if session_type == SessionType.SESSION else None
        current = parent
    return None
