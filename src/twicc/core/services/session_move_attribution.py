"""Join a native move request and the first observed project change, in either order."""

import asyncio

from asgiref.sync import sync_to_async
from django.db import transaction
from django.utils import timezone

from twicc.core.models import Session, SessionMoveIntent, TimelineKind
from twicc.core.services.session_move_targets import MoveTargetError
from twicc.core.services.session_timeline import record_event_sync
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.request_origin import SYSTEM_ORIGIN, UI_ORIGIN, RequestOrigin, origin_from_payload, origin_to_payload


async def note_move_dispatch(target, *, origin: RequestOrigin):
    """Called after native preflight, immediately before the SDK command that changes cwd."""

    @transaction.atomic
    def write():
        if not Session.objects.filter(pk=target.session_id, project_id=target.source_id).exists():
            raise MoveTargetError("source_changed")
        SessionMoveIntent.objects.create(session_id=target.session_id, source_id=target.source_id,
                                         destination_id=target.destination_id, origin=origin_to_payload(origin))

    try:
        await run_under_db_write_lock(sync_to_async(write))
    except asyncio.CancelledError:
        # The writer settles before cancellation propagates. The adapter has not sent the command yet.
        await settle_move_request(target, attribute_to_caller=False)
        raise


def _record(session, source, destination, origin, occurred_at):
    return record_event_sync(
        TimelineKind.SESSION_PROJECT_CHANGED, session_id=session.pk, project_id=session.project_id,
        provider=session.provider, origin=origin, occurred_at=occurred_at,
        data={"old_project_id": source, "new_project_id": destination},
    )


def record_observed_move(session, source, destination):
    """Run in the re-home transaction. Only its first transition can consume the request."""
    now = timezone.now()
    intent = SessionMoveIntent.objects.filter(pk=session.pk, observed_at__isnull=True).first()
    origin = SYSTEM_ORIGIN
    if intent:
        if (intent.source_id, intent.destination_id) == (source, destination):
            if intent.awaiting_reply:
                # The provider can still refuse while an independent move reaches the watcher.
                intent.observed_at = now
                intent.save(update_fields=["observed_at"])
                return
            origin = origin_from_payload(intent.origin) or UI_ORIGIN
        intent.delete()
    _record(session, source, destination, origin, now)


@transaction.atomic
def _settle(intent, attribute_to_caller):
    if intent.observed_at is not None:
        origin = (origin_from_payload(intent.origin) or UI_ORIGIN) if attribute_to_caller else SYSTEM_ORIGIN
        if _record(intent.session, intent.source_id, intent.destination_id, origin, intent.observed_at) is None:
            raise RuntimeError("Could not publish the observed session move")
    elif attribute_to_caller:
        intent.awaiting_reply = False
        intent.save(update_fields=["awaiting_reply"])
        return
    intent.delete()


async def settle_move_request(target, *, attribute_to_caller):
    def write():
        intent = SessionMoveIntent.objects.select_related("session").filter(
            pk=target.session_id, source_id=target.source_id, destination_id=target.destination_id,
        ).first()
        if intent:
            _settle(intent, attribute_to_caller)

    await run_under_db_write_lock(sync_to_async(write))


async def recover_dispatched_moves():
    """At startup the old control cannot reply. Retain its exact request for the watcher."""
    def recover():
        for intent in SessionMoveIntent.objects.select_related("session").filter(awaiting_reply=True):
            _settle(intent, True)

    await run_under_db_write_lock(sync_to_async(recover))
