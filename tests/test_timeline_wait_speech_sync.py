"""The web reader (frontend/src/utils/timeline/waitSpeech.js) describes wait rows like the native reader.

Timeline speech waits spec, sections 4 and 5.2: which ``awaiting_input.started`` row is read, and with which sentence
key, is copied on both sides. This test runs both on one case table and pins that the copies agree, and that the
catalogs hold the sentences the backend falls back to.
"""

import subprocess
from pathlib import Path

import orjson
import pytest

from twicc.tts.wait_speech import DEFAULT_WAIT_TEXTS, WAIT_SPEECH_KEYS, is_wait_speech_row, wait_speech_key

REPO = Path(__file__).resolve().parents[1]
LOCALES = REPO / "frontend" / "src" / "i18n" / "locales"
PREFIX = "session.timelineSpeech.wait."


def started(data):
    return {"kind": "awaiting_input.started", "session_id": "s", "data": data}


def wait(request_type, tool_name, **data):
    return started({"request_type": request_type, "tool_name": tool_name, **data})


def case(case_id, event):
    return {"id": case_id, "event": event}


# One case per line of the case table (spec section 5.2).
_TABLE = [
    ("ask_user_question", "AskUserQuestion"), ("ask_user_question", "toolRequestUserInput"),
    ("ask_user_question", "planImplementation"), ("ask_user_question", "elicitationForm"),
    ("ask_user_question", "elicitationUrl"), ("ask_user_question", None),
    ("tool_approval", "ExitPlanMode"), ("tool_approval", "autoReviewDenial"),
    ("tool_approval", "Bash"), ("tool_approval", "PowerShell"), ("tool_approval", "Monitor"),
    ("tool_approval", "commandExecution"),
    ("tool_approval", "Edit"), ("tool_approval", "Write"), ("tool_approval", "MultiEdit"),
    ("tool_approval", "NotebookEdit"), ("tool_approval", "fileChange"),
    ("tool_approval", "WebFetch"), ("tool_approval", "WebSearch"),
    ("tool_approval", "permissions"), ("tool_approval", "mcpToolCall"), ("tool_approval", "mcp__github__create_issue"),
    ("tool_approval", "Read"), ("tool_approval", "bash"), ("tool_approval", None),
    (None, None), ("future_type", "Bash"),
]

CASES = [
    *[case(f"{request_type}/{tool_name}", wait(request_type, tool_name)) for request_type, tool_name in _TABLE],
    case("armed", wait("tool_approval", "Bash", auto_deny_armed=True)),
    case("armed-false", wait("tool_approval", "Bash", auto_deny_armed=False)),
    case("hybrid", wait("hybrid_terminal", "Bash")),
    case("ended-kind", {"kind": "awaiting_input.ended", "session_id": "s", "data": {"request_type": "tool_approval"}}),
    case("malformed-data", {"kind": "awaiting_input.started", "session_id": "s", "data": "oops"}),
    case("tool-not-string", wait("tool_approval", 5)),
    case("tool-list", wait("tool_approval", ["Bash"])),
    case("tool-proto", wait("ask_user_question", "constructor")),
    case("request-type-not-string", wait(["x"], "Bash")),
    case("request-type-proto", wait("constructor", "Bash")),
    case("no-request-type", started({})),
    case("older-row", started({"request_type": "tool_approval", "tool_name": "Bash"})),
    case("armed-not-true", wait("tool_approval", "Bash", auto_deny_armed=1)),
]

JAVASCRIPT = """
import { readFileSync } from 'node:fs';
import { WAIT_SPEECH_KEYS, isWaitSpeechRow, waitSpeechKey } from './frontend/src/utils/timeline/waitSpeech.js';
const input = JSON.parse(readFileSync(0, 'utf8'));
const rows = {};
const keys = {};
for (const item of input.cases) {
    rows[item.id] = isWaitSpeechRow(item.event);
    keys[item.id] = waitSpeechKey(item.event);
}
console.log(JSON.stringify({ allKeys: WAIT_SPEECH_KEYS, rows, keys }));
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


def test_the_edge_cases_choose_the_expected_key():
    keys = {item["id"]: wait_speech_key(item["event"]) for item in CASES}
    assert keys["armed"] is None
    assert keys["armed-false"] == "command"
    assert keys["hybrid"] is None
    assert keys["ended-kind"] is None
    assert keys["malformed-data"] == "request"
    assert keys["tool-not-string"] == "approval"
    assert keys["tool-list"] == "approval"
    assert keys["tool-proto"] == "question"
    assert keys["request-type-not-string"] == "request"
    assert keys["request-type-proto"] == "request"
    assert keys["no-request-type"] == "request"
    assert keys["older-row"] == "command"
    assert keys["armed-not-true"] == "command"


def test_both_readers_choose_the_same_key_for_every_case(js):
    for item in CASES:
        read = is_wait_speech_row(item["event"])
        assert js["rows"][item["id"]] is read, item["id"]
        key = wait_speech_key(item["event"])
        assert (key is None) is not read, item["id"]
        assert js["keys"][item["id"]] == key, item["id"]


def test_the_keys_match(js):
    assert js["allKeys"] == list(WAIT_SPEECH_KEYS)


def _wait_block(locale):
    catalog = orjson.loads((LOCALES / f"{locale}.json").read_bytes())
    return {key[len(PREFIX):]: value for key, value in catalog.items() if key.startswith(PREFIX)}


def test_the_english_catalog_holds_the_backend_fallback_texts():
    block = _wait_block("en")
    assert block == DEFAULT_WAIT_TEXTS
    assert list(block) == list(DEFAULT_WAIT_TEXTS)


@pytest.mark.parametrize("locale", ["fr", "de", "es", "pt-BR"])
def test_every_catalog_holds_every_key_in_order(locale):
    block = _wait_block(locale)
    assert list(block) == list(WAIT_SPEECH_KEYS)
    for key, text in block.items():
        assert text, (locale, key)
        assert "{" not in text, (locale, key)
