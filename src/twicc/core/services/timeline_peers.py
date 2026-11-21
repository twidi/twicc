"""Timeline rows of peer messaging (spec ``docs/plans/2026-11-20-timeline-peer-events-spec.md``).

One place for what every peer row needs: the peer's label (§6.1), the origin of a row the other
instance caused (§6.1), the place of a message row (§5.1), the budget of the rows an unauthenticated
request causes (§10) and the payloads (``twicc.core.timeline``: ``PeerRequestData``, ``PeerData``,
``PeerRenamedData``, ``PeerMessageData``).

The peer services (``peer_mutation``, ``peer_messages``) call the ``record_*`` helpers after each
committed change. A helper never raises: any failure is logged and returns ``None``, so a call site
needs no ``try``. Each helper reads the peer values it stores from the instance it receives, before
any ``await``: a caller can pass a copy taken before a delete.

``peer_messages`` imports ``peer_mutation``, and both import this module: import ``peer_messages``
lazily, inside the functions.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import NamedTuple

from asgiref.sync import sync_to_async
from django.utils import timezone

from twicc.core.models import PeerMessageDirection, TimelineEvent, TimelineKind
from twicc.core.services.session_timeline import project_id_of, record_event_sync
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.request_origin import ACTOR_EXTERNAL, VIA_PEER, RequestOrigin

logger = logging.getLogger(__name__)

#: Budget of the rows an unauthenticated request causes (spec §10): at most this many rows of
#: :data:`_BUDGET_KINDS`, authored by a peer, per rolling :data:`UNAUTHENTICATED_WINDOW`.
UNAUTHENTICATED_ROWS_PER_DAY = 20
UNAUTHENTICATED_WINDOW = timedelta(hours=24)

_BUDGET_KINDS = (TimelineKind.PEER_REQUEST_RECEIVED, TimelineKind.PEER_REQUEST_CANCELLED)


class PeerLabel(NamedTuple):
    """The peer name a row stores, and whether it is a name the other instance claims."""

    label: str | None
    claimed: bool


def peer_label(peer) -> PeerLabel:
    """The local name, else the claimed name (flagged as claimed), else no label (spec §6.1)."""
    if peer.name:
        return PeerLabel(peer.name, False)
    if peer.remote_display_name:
        return PeerLabel(peer.remote_display_name, True)
    return PeerLabel(None, False)


def claimed_label(peer) -> PeerLabel:
    """The claimed name only, never the local name: the label of a row about a received request or
    reconnection that is not accepted yet (spec §6.1)."""
    return PeerLabel(peer.remote_display_name or None, True)


def peer_origin(peer, label: PeerLabel) -> RequestOrigin:
    """Origin of a row the other instance caused (spec §6.1): ``external`` / ``peer``, its id and label."""
    return RequestOrigin(ACTOR_EXTERNAL, VIA_PEER, peer.id, label.label)


def message_place_sync(message) -> tuple[str | None, str | None]:
    """``(session_id, project_id)`` of a message row (spec §5.1). Sync: call from a worker thread.

    In order: the message's own session (the sending one out, the delivery target in), with that
    session's project; else its hand-attached project, with no session; else the context of its
    thread (``peer_message_projects_map``), with the thread's session when the context came from one;
    else nothing.
    """
    from twicc.core.models import PeerMessage
    from twicc.core.services.peer_messages import (
        PROJECT_SOURCE_ATTACHED, PROJECT_SOURCE_CONVERSATION, peer_message_projects_map,
    )

    own_session_id = (
        message.origin_session_id if message.direction == PeerMessageDirection.OUT
        else message.delivered_to_session_id
    )
    if own_session_id:
        return own_session_id, project_id_of(own_session_id)
    # A thread never leaves its peer and its thread id: these rows hold every row the walk needs.
    context = peer_message_projects_map(
        PeerMessage.objects.filter(peer_id=message.peer_id, thread_id=message.thread_id)
    ).get(message.pk)
    if context is None:
        return None, None
    if context.source == PROJECT_SOURCE_ATTACHED:
        return None, context.project_id
    if context.source == PROJECT_SOURCE_CONVERSATION:
        return (context.session["id"] if context.session else None), context.project_id
    return None, None


async def _write(kind: str, **kwargs) -> TimelineEvent | None:
    """Write one row under the DB write lock. Raises on a lock failure: the caller catches."""
    return await run_under_db_write_lock(lambda: asyncio.to_thread(lambda: record_event_sync(kind, **kwargs)))


def _request_data(peer, label: PeerLabel, direction: str, reconnect: bool) -> dict:
    return {
        "peer_id": peer.id, "base_url": peer.base_url, "label": label.label, "claimed": label.claimed,
        "direction": direction, "reconnect": reconnect,
    }


async def record_peer_request_event(
    kind: str, peer, *, label: PeerLabel, direction: str, reconnect: bool = False, reason: str = "",
    origin: RequestOrigin | None = None, dedupe_key: str | None = None,
) -> TimelineEvent | None:
    """A ``peer_request.*`` row, with no session and no project. ``origin=None``: request-caused."""
    try:
        data = _request_data(peer, label, direction, reconnect)
        return await _write(kind, origin=origin, reason=reason, data=data, dedupe_key=dedupe_key)
    except Exception:
        logger.exception("Timeline peer request event %s could not be written", kind)
        return None


def _budgeted_write_sync(kind: str, **kwargs) -> TimelineEvent | None:
    """Count the budget rows of the window, then write the row only when the budget allows it.

    Runs under the DB write lock, so two requests cannot both take the last slot.
    """
    since = timezone.now() - UNAUTHENTICATED_WINDOW
    used = TimelineEvent.objects.filter(kind__in=_BUDGET_KINDS, via=VIA_PEER, occurred_at__gte=since).count()
    if used >= UNAUTHENTICATED_ROWS_PER_DAY:
        logger.info("Timeline peer request event %s not written: budget of unauthenticated rows used", kind)
        return None
    return record_event_sync(kind, **kwargs)


async def record_unauthenticated_peer_request_event(
    kind: str, peer, *, label: PeerLabel, reconnect: bool, reason: str = "",
) -> TimelineEvent | None:
    """A ``peer_request.received`` / ``peer_request.cancelled`` row the other instance caused through an
    unauthenticated request, within the shared budget (spec §10). ``None`` beyond the budget."""
    try:
        data = _request_data(peer, label, "received", reconnect)
        origin = peer_origin(peer, label)
        return await run_under_db_write_lock(lambda: asyncio.to_thread(
            lambda: _budgeted_write_sync(kind, origin=origin, reason=reason, data=data)
        ))
    except Exception:
        logger.exception("Timeline peer request event %s could not be written", kind)
        return None


async def record_peer_event(
    kind: str, peer, *, label: PeerLabel, reason: str = "", origin: RequestOrigin | None = None,
    reconnect: bool = False,
) -> TimelineEvent | None:
    """A ``peer.accepted`` / ``peer.revoked`` / ``peer.broken`` row, with no session and no project.

    ``reconnect``: on ``peer.accepted``, the acceptance ends a reconnection."""
    try:
        data = {"peer_id": peer.id, "label": label.label, "claimed": label.claimed, "reconnect": reconnect}
        return await _write(kind, origin=origin, reason=reason, data=data)
    except Exception:
        logger.exception("Timeline peer event %s could not be written", kind)
        return None


async def record_peer_renamed(peer, old: str, new: str) -> TimelineEvent | None:
    """A request-caused ``peer.renamed`` row, with no session and no project."""
    try:
        data = {"peer_id": peer.id, "old": old, "new": new}
        return await _write(TimelineKind.PEER_RENAMED, data=data)
    except Exception:
        logger.exception("Timeline peer event %s could not be written", TimelineKind.PEER_RENAMED)
        return None


async def record_peer_message_event(
    kind: str, message, *, peer, origin: RequestOrigin | None = None,
    session_id: str | None = None, project_id: str | None = None,
    use_place: bool = True, without_session: bool = False, status: str | None = None, redelivery: bool = False,
    old_project_id: str | None = None, new_project_id: str | None = None,
    reply_to_ours: bool = False, reply_to_title: str = "",
) -> TimelineEvent | None:
    """A ``peer_message.*`` row.

    With ``use_place`` (the default) the row takes the place of the message (:func:`message_place_sync`);
    with ``without_session`` too, only its project (a delivery to a draft, spec §5.1). Without
    ``use_place`` it takes the explicit ``session_id`` / ``project_id``. The label comes from ``peer``,
    never from ``message.peer`` (a lazy load raises in async code). ``origin=None``: request-caused.
    ``reply_to_ours`` / ``reply_to_title``: on ``peer_message.received``, the message answers one of our
    outbound messages, and that message's title.
    """
    try:
        label = peer_label(peer)
        data = {
            "peer_id": peer.id, "message_pk": message.pk, "message_id": message.message_id,
            "direction": message.direction, "title": message.title,
            "peer_label": label.label, "peer_claimed": label.claimed,
            "status": status, "redelivery": redelivery,
            "old_project_id": old_project_id, "new_project_id": new_project_id,
            "reply_to_ours": reply_to_ours, "reply_to_title": reply_to_title,
        }
        if use_place:
            session_id, project_id = await sync_to_async(message_place_sync, thread_sensitive=False)(message)
            if without_session:
                session_id = None
        return await _write(kind, session_id=session_id, project_id=project_id, origin=origin, data=data)
    except Exception:
        logger.exception("Timeline peer message event %s could not be written", kind)
        return None
