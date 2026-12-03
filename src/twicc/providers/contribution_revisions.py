"""Shared native-root and activity contribution keys."""
from datetime import date
from typing import NamedTuple


class DailyKey(NamedTuple):
    project_id: str | None
    provider: str
    day: date


class SourceKey(NamedTuple):
    session_id: str
    incarnation: str


# The parent columns :func:`~twicc.providers.live_aggregates.session_contribution` reads.
_PARENT_FIELDS = (
    'id', 'storage_incarnation', 'project_id', 'provider', 'parent_session_id',
    'type', 'hidden', 'created_at', 'user_message_count',
)


def _native_root(state, states):
    from twicc.core.models import Session, SessionType
    from twicc.core.prepared_models import prepared_first_only
    from twicc.providers.live_aggregates import session_contribution

    visited = set()
    while state is not None and state.session_id not in visited:
        visited.add(state.session_id)
        if state.type != SessionType.SUBAGENT or not state.parent_session_id:
            return SourceKey(state.session_id, state.storage_incarnation)
        parent = states.get(state.parent_session_id)
        if parent is None:
            # One prepared statement (``twicc.core.prepared_models``): the row ``.only(...).first()`` loads.
            row = prepared_first_only(Session, state.parent_session_id, _PARENT_FIELDS)
            parent = session_contribution(row) if row is not None else None
        state = parent
    return None
