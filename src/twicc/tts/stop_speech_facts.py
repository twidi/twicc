"""Whether the error stops timeline speech reads are still unhandled, read just before their sentence is spoken.

Timeline speech error stops spec (``docs/plans/2026-11-21-timeline-speech-stop-errors-spec.md``), section 7. A stop
is still unhandled when no ``turn.started`` row of the same session has a higher id than its ``turn.ended`` row.
The id is the timeline's order rule. A stop found handled leaves the reader's queue without a sentence, like a wait
found over.

The native reader calls :func:`unhandled_stops` directly; the web reader calls ``GET /api/tts/stop-speech/``
(:func:`twicc.tts.views.tts_stop_speech`). The rule is
:func:`twicc.tts.wait_speech_facts.without_later_row`, shared with the open-wait check: a batch costs at most two
queries, whatever its size: the cited ``turn.ended`` rows, then the newest ``turn.started`` row of each of their
sessions.
"""

from collections.abc import Sequence

from twicc.core.models import TimelineKind
from twicc.tts.wait_speech_facts import without_later_row


def unhandled_stops(event_ids: Sequence[int]) -> dict[int, bool]:
    """Whether each cited stop is still unhandled, by event id. Sync, read-only.

    Only the cited ``turn.ended`` rows with a session appear: other kinds, unknown ids and rows without a session
    are absent. A caller reads a stop only when ``result.get(event_id) is True``.
    """
    return without_later_row(TimelineKind.TURN_ENDED, TimelineKind.TURN_STARTED, event_ids)
