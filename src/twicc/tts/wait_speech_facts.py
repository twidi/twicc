"""Whether the waits timeline speech reads are still open, read just before their sentence is spoken.

Timeline speech waits spec (``docs/plans/2026-11-21-timeline-speech-waits-spec.md``), section 7. A wait is still
open when no ``awaiting_input.ended`` row of the same session has a higher id than its ``awaiting_input.started``
row. The id is the timeline's order rule: the ``ended`` rows written at boot carry back-dated times. A wait found
over leaves the reader's queue without a sentence.

The native reader calls :func:`open_waits` directly; the web reader calls ``GET /api/tts/wait-speech/``
(:func:`twicc.tts.views.tts_wait_speech`). A batch costs at most two queries, whatever its size: the cited
``started`` rows, then the newest ``ended`` row of each of their sessions.

The rule itself ("no later row of a given kind in the same session") is :func:`without_later_row`. Its second
user is :func:`twicc.tts.stop_speech_facts.unhandled_stops`: a ``turn.ended`` row without a later ``turn.started``
row (timeline speech error stops spec, section 7).
"""

from collections.abc import Sequence

from django.db.models import Max

from twicc.core.models import TimelineEvent, TimelineKind
from twicc.core.services.timeline_filters import kind_in


def without_later_row(cited_kind: str, later_kind: str, event_ids: Sequence[int]) -> dict[int, bool]:
    """Whether each cited row has no later ``later_kind`` row of its session, by event id. Sync, read-only.

    Only the cited ``cited_kind`` rows with a session appear: other kinds, unknown ids and rows without a session
    are absent. ``True`` when no ``later_kind`` row of the same session has a higher id. Two queries at most.
    """
    if not event_ids:
        return {}
    # ``+kind`` (``kind_in``): a plain kind term can make SQLite (no ANALYZE) walk ``idx_timeline_kind`` over every
    # row of that kind in the history; the unindexed term keeps the primary-key search of the cited ids.
    cited = list(
        TimelineEvent.objects.filter(
            kind_in(cited_kind), pk__in=event_ids, session_id__isnull=False,
        ).values_list("id", "session_id")
    )
    if not cited:
        return {}
    # Plain ``kind =`` with the sessions: a covering search of ``idx_timeline_session_kind``. Only a later row
    # after the oldest cited row can count.
    last_later = dict(
        TimelineEvent.objects.filter(
            kind=later_kind,
            session_id__in={session_id for _, session_id in cited},
            id__gt=min(event_id for event_id, _ in cited),
        ).values("session_id").annotate(last=Max("id")).values_list("session_id", "last")
    )
    return {event_id: last_later.get(session_id, 0) < event_id for event_id, session_id in cited}


def open_waits(event_ids: Sequence[int]) -> dict[int, bool]:
    """Whether each cited wait is still open, by event id. Sync, read-only.

    Only the cited ``awaiting_input.started`` rows with a session appear: other kinds, unknown ids and rows
    without a session are absent. A caller treats an absent id as not open (``result.get(event_id) is True``).
    """
    return without_later_row(TimelineKind.AWAITING_INPUT_STARTED, TimelineKind.AWAITING_INPUT_ENDED, event_ids)
