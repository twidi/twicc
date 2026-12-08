"""Process-local creation claims, without run content.

All mutations run synchronously on the backend event loop. A claim lives
through the admission of a creation and the active agent it starts, then
disappears. Tokens are private Python identity capabilities.
"""

from __future__ import annotations

from typing import NamedTuple

from twicc.core.ui_messages import ui_message

from .exceptions import SendDeliveryError
from .send_lanes import bind_send_lane


class Admission(NamedTuple):
    draft_session_id: str
    provider: str
    project_id: str
    owner: object


_claims: dict[str, Admission] = {}
_pending: dict[str, Admission] = {}
_registered: set[Admission] = set()


def is_active(session_id: str) -> bool:
    """Return whether a registered agent owns the claim of this session id."""
    admission = _claims.get(session_id) if isinstance(session_id, str) else None
    return admission is not None and admission in _registered


def check_claim(session_id: str, admission: Admission | None = None, *, creation: bool = False) -> None:
    """Refuse a creation on a claimed id, and a send on an id whose admission is pending."""
    claimed = _claims.get(session_id) if isinstance(session_id, str) else None
    if claimed is None:
        return
    pending = _pending.get(claimed.draft_session_id) is claimed
    if claimed is admission and pending:
        return
    if not pending and not creation:
        return  # An ordinary send to a registered persistent agent remains valid.
    raise SendDeliveryError("A session already owns this creation id.", code="agent_starting",
                            ui_message=ui_message("backend.agent.creationIdOwned"))


def reserve(session_id: str, provider: str, project_id: str) -> Admission:
    check_claim(session_id, creation=True)
    admission = Admission(session_id, provider, project_id, object())
    _claims[session_id] = admission
    _pending[session_id] = admission
    return admission


def bind(admission: Admission, canonical_id: str) -> None:
    check_claim(canonical_id, admission, creation=True)
    # Alias the canonical id's send lane to the draft's before any later send
    # can see the canonical claim: such a send then queues behind the creation
    # instead of meeting its still-pending admission (``agent_starting``).
    bind_send_lane(admission.draft_session_id, canonical_id)
    _claims[canonical_id] = admission


def mark_registered(session_id: str) -> None:
    admission = _claims.get(session_id)
    if admission is not None:
        _registered.add(admission)


def agent_ended(session_id: str) -> None:
    admission = _claims.get(session_id)
    if admission is None:
        return
    _registered.discard(admission)
    if _pending.get(admission.draft_session_id) is not admission:
        release(admission)


def settle(admission: Admission) -> bool:
    """End admission once; the claim of a registered agent stays owned."""
    if _pending.get(admission.draft_session_id) is not admission:
        return False
    del _pending[admission.draft_session_id]
    if admission not in _registered:
        release(admission)
    return True


def release(admission: Admission) -> None:
    """Release a claim, or a proven persistent-row provisional collision."""
    if _pending.get(admission.draft_session_id) is admission:
        del _pending[admission.draft_session_id]
    _registered.discard(admission)
    for key, value in list(_claims.items()):
        if value is admission:
            del _claims[key]


def clear(provider: str | None = None) -> None:
    for admission in set(_claims.values()):
        if provider is None or admission.provider == provider:
            release(admission)
