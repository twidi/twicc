"""Which ``turn.ended`` rows timeline speech reads, and with which sentence.

Timeline speech error stops spec (``docs/plans/2026-11-21-timeline-speech-stop-errors-spec.md``), sections 6, 9.2
and 11. Pure: it reads a serialized timeline event (``timeline_feed.serialize_event``) alone. Whether the stop is
already handled (a later ``turn.started`` of the same session, spec section 7) and whether its session is visible
(spec section 8) are the caller's checks. No Django import.

The web reader holds a copy in ``frontend/src/utils/timeline/stopSpeech.js``;
``tests/test_timeline_stop_speech_sync.py`` runs both on one case table. The English texts are the fallback of the
native reader; the same test pins them to ``en.json``. The sentences travel to the native reader in the ``listen``
field ``wait_texts``, under their wire keys (spec section 11).
"""

from collections.abc import Mapping

#: The only kind read: ``process.ended`` would announce the same stop twice (spec section 6).
STOP_SPEECH_KIND = "turn.ended"

#: The English catalog block ``session.timelineSpeech.stop.*``, in category order (``stop_errors``). No slot in any
#: sentence (spec section 9.1).
DEFAULT_STOP_TEXTS: dict[str, str] = {
    "auth": "The session stopped: you need to log in again.",
    "limit": "The session stopped: a usage limit is reached.",
    "unavailable": "The session stopped: the provider is unavailable for now.",
    "context": "The session stopped: the conversation is too long.",
    "refused": "The session stopped: the provider rejected the request.",
    "provider": "The session stopped on a provider error.",
    "crash": "The session stopped on an error.",
}

#: The 7 keys, in catalog order (``session.timelineSpeech.stop.<key>``): the stop categories.
STOP_SPEECH_KEYS: tuple[str, ...] = tuple(DEFAULT_STOP_TEXTS)

#: The key of each sentence in the ``wait_texts`` map of the ``listen`` frame (spec section 9.2).
STOP_WIRE_KEYS: dict[str, str] = {
    "auth": "stopAuth",
    "limit": "stopLimit",
    "unavailable": "stopUnavailable",
    "context": "stopContext",
    "refused": "stopRefused",
    "provider": "stopProvider",
    "crash": "stopCrash",
}

#: The inverse of ``STOP_WIRE_KEYS``: wire key -> sentence key.
STOP_KEY_BY_WIRE: dict[str, str] = {wire: key for key, wire in STOP_WIRE_KEYS.items()}

#: The key of a non-empty value that is not a known category, a future value (spec section 6).
_FALLBACK_KEY = "provider"


def _data(event: Mapping) -> Mapping:
    data = event.get("data")
    return data if isinstance(data, Mapping) else {}


def _stop_error(event: Mapping) -> str | None:
    """The ``stop_error`` of a stop row, or ``None`` when the row is not a stop row."""
    if event.get("kind") != STOP_SPEECH_KIND:
        return None
    value = _data(event).get("stop_error")
    return value if isinstance(value, str) and value else None


def is_stop_speech_row(event: Mapping) -> bool:
    """Whether the row is read, from the row alone (spec section 6).

    A ``turn.ended`` row whose ``data.stop_error`` is a non-empty string.
    """
    return _stop_error(event) is not None


def stop_speech_key(event: Mapping) -> str | None:
    """The sentence key of a stop row (spec sections 6 and 9.2), or ``None`` when the row is not read.

    A known category reads its own sentence; any other non-empty string reads the ``provider`` sentence.
    """
    value = _stop_error(event)
    if value is None:
        return None
    return value if value in STOP_WIRE_KEYS else _FALLBACK_KEY
