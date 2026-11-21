"""Which ``turn.ended`` rows timeline speech reads, and with which sentence key (pure description).

Timeline speech error stops spec, sections 6, 9.2 and 11.
"""

import pytest

from twicc.providers.stop_errors import STOP_ERROR_CATEGORIES
from twicc.tts.stop_speech import (
    DEFAULT_STOP_TEXTS,
    STOP_KEY_BY_WIRE,
    STOP_SPEECH_KEYS,
    STOP_WIRE_KEYS,
    is_stop_speech_row,
    stop_speech_key,
)


def stop(value, kind="turn.ended"):
    return {"kind": kind, "session_id": "s", "data": {"stop_error": value}}


@pytest.mark.parametrize("category", STOP_ERROR_CATEGORIES)
def test_every_category_reads_its_own_sentence(category):
    assert stop_speech_key(stop(category)) == category


def test_unknown_values_read_the_provider_sentence_and_others_are_not_read():
    assert stop_speech_key(stop("future")) == "provider"
    assert stop_speech_key(stop("constructor")) == "provider"
    for value in ("", None, 5, ["limit"], {"a": 1}, True):
        assert stop_speech_key(stop(value)) is None
    assert stop_speech_key({"kind": "turn.ended", "data": {}}) is None
    assert stop_speech_key({"kind": "turn.ended", "data": "oops"}) is None
    assert stop_speech_key(stop("limit", kind="turn.started")) is None
    assert stop_speech_key({"kind": "process.ended", "reason": "error", "data": {"error": "x"}}) is None
    assert is_stop_speech_row(stop("limit"))


def test_keys_texts_and_wire_keys():
    assert STOP_SPEECH_KEYS == STOP_ERROR_CATEGORIES
    assert list(STOP_WIRE_KEYS.values()) == [
        "stopAuth", "stopLimit", "stopUnavailable", "stopContext", "stopRefused", "stopProvider", "stopCrash",
    ]
    assert {STOP_KEY_BY_WIRE[wire] for wire in STOP_WIRE_KEYS.values()} == set(STOP_SPEECH_KEYS)
    assert DEFAULT_STOP_TEXTS["limit"] == "The session stopped: a usage limit is reached."
    assert all("{" not in text for text in DEFAULT_STOP_TEXTS.values())
