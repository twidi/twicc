"""Whether the waits timeline speech reads are still open, read just before their sentence is spoken.

Timeline speech waits spec (``docs/plans/2026-11-21-timeline-speech-waits-spec.md``), section 7. A wait is still
open when no ``awaiting_input.ended`` row of the same session has a higher id than its ``awaiting_input.started``
row. The id is the timeline's order rule: the ``ended`` rows written at boot carry back-dated times. A wait found
over leaves the reader's queue without a sentence.

The native reader calls :func:`open_waits` directly; the web reader calls ``GET /api/tts/wait-speech/``
(:func:`twicc.tts.views.tts_wait_speech`). A batch costs at most two queries, whatever its size: the cited
``started`` rows, then the newest ``ended`` row of each of their sessions.
"""

from collections.abc import Sequence

from django.db.models import Max

from twicc.core.models import TimelineEvent, TimelineKind
from twicc.core.services.timeline_filters import kind_in


def open_waits(event_ids: Sequence[int]) -> dict[int, bool]:
    """Whether each cited wait is still open, by event id. Sync, read-only.

    Only the cited ``awaiting_input.started`` rows with a session appear: other kinds, unknown ids and rows
    without a session are absent. A caller treats an absent id as not open (``result.get(event_id) is True``).
    """
    if not event_ids:
        return {}
    # ``+kind`` (``kind_in``): a plain kind term can make SQLite (no ANALYZE) walk ``idx_timeline_kind`` over every
    # wait row of the history; the unindexed term keeps the primary-key search of the cited ids.
    started = list(
        TimelineEvent.objects.filter(
            kind_in(TimelineKind.AWAITING_INPUT_STARTED), pk__in=event_ids, session_id__isnull=False,
        ).values_list("id", "session_id")
    )
    if not started:
        return {}
    # Plain ``kind =`` with the sessions: a covering search of ``idx_timeline_session_kind``. Only an ``ended`` row
    # after the oldest cited wait can close one.
    last_ended = dict(
        TimelineEvent.objects.filter(
            kind=TimelineKind.AWAITING_INPUT_ENDED,
            session_id__in={session_id for _, session_id in started},
            id__gt=min(event_id for event_id, _ in started),
        ).values("session_id").annotate(last=Max("id")).values_list("session_id", "last")
    )
    return {event_id: last_ended.get(session_id, 0) < event_id for event_id, session_id in started}
