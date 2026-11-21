"""The web reader (frontend/src/utils/timeline/stopSpeech.js) describes stop rows like the native reader.

Timeline speech error stops spec, sections 6, 9.2 and 11: which ``turn.ended`` row is read, and with which sentence
key, is copied on both sides. This test runs both on one case table and pins that the copies agree, and that the
catalogs hold the sentences the backend falls back to.
"""

import subprocess
from pathlib import Path

import orjson
import pytest

from twicc.providers.stop_errors import STOP_ERROR_CATEGORIES
from twicc.tts.stop_speech import (
    DEFAULT_STOP_TEXTS,
    STOP_SPEECH_KEYS,
    STOP_WIRE_KEYS,
    is_stop_speech_row,
    stop_speech_key,
)

REPO = Path(__file__).resolve().parents[1]
LOCALES = REPO / "frontend" / "src" / "i18n" / "locales"
PREFIX = "session.timelineSpeech.stop."


def ended(data, kind="turn.ended"):
    return {"kind": kind, "session_id": "s", "data": data}


def stop(value):
    return ended({"stop_error": value})


def case(case_id, event):
    return {"id": case_id, "event": event}


CASES = [
    *[case(category, stop(category)) for category in STOP_ERROR_CATEGORIES],
    case("future", stop("future")),
    case("proto", stop("constructor")),
    case("empty", stop("")),
    case("none", stop(None)),
    case("number", stop(5)),
    case("list", stop(["limit"])),
    case("object", stop({"a": 1})),
    case("bool", stop(True)),
    case("no-field", ended({})),
    case("malformed-data", ended("oops")),
    case("started-kind", ended({"stop_error": "limit"}, kind="turn.started")),
    case("process-ended", {"kind": "process.ended", "session_id": "s", "reason": "error", "data": {"error": "x"}}),
]

JAVASCRIPT = """
import { readFileSync } from 'node:fs';
import { STOP_SPEECH_KEYS, isStopSpeechRow, stopSpeechKey, stopWireKey } from './frontend/src/utils/timeline/stopSpeech.js';
const input = JSON.parse(readFileSync(0, 'utf8'));
const rows = {};
const keys = {};
for (const item of input.cases) {
    rows[item.id] = isStopSpeechRow(item.event);
    keys[item.id] = stopSpeechKey(item.event);
}
console.log(JSON.stringify({ allKeys: STOP_SPEECH_KEYS, wireKeys: STOP_SPEECH_KEYS.map(stopWireKey), rows, keys }));
"""


def _run_node(script, stdin=b""):
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", script],
        cwd=REPO, input=stdin, capture_output=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr.decode()
    return orjson.loads(result.stdout)


@pytest.fixture(scope="module")
def js():
    return _run_node(JAVASCRIPT, orjson.dumps({"cases": CASES}))


def test_case_ids_are_unique():
    assert len({item["id"] for item in CASES}) == len(CASES)


def test_both_readers_choose_the_same_key_for_every_case(js):
    for item in CASES:
        read = is_stop_speech_row(item["event"])
        assert js["rows"][item["id"]] is read, item["id"]
        key = stop_speech_key(item["event"])
        assert (key is None) is not read, item["id"]
        assert js["keys"][item["id"]] == key, item["id"]


def test_the_keys_and_wire_keys_match(js):
    assert js["allKeys"] == list(STOP_SPEECH_KEYS)
    assert js["wireKeys"] == [STOP_WIRE_KEYS[key] for key in STOP_SPEECH_KEYS]


def _stop_block(locale):
    catalog = orjson.loads((LOCALES / f"{locale}.json").read_bytes())
    return {key[len(PREFIX):]: value for key, value in catalog.items() if key.startswith(PREFIX)}


def test_the_english_catalog_holds_the_backend_fallback_texts():
    block = _stop_block("en")
    assert block == DEFAULT_STOP_TEXTS
    assert list(block) == list(DEFAULT_STOP_TEXTS)


@pytest.mark.parametrize("locale", ["fr", "de", "es", "pt-BR"])
def test_every_catalog_holds_every_key_in_order(locale):
    block = _stop_block(locale)
    assert list(block) == list(STOP_SPEECH_KEYS)
    for key, text in block.items():
        assert text, (locale, key)
        assert "{" not in text, (locale, key)
