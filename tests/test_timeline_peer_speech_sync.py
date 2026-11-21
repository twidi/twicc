"""The web reader (frontend/src/utils/timeline/peerSpeech.js) describes peer rows like the native reader.

Timeline speech peer events spec, sections 4 to 6: which peer row is read, with which sentence and slots, and which
context parts announce it are copied on both sides. This test runs both on one case table and pins that the copies
agree, and that the catalogs hold the sentences the backend falls back to.
"""

import subprocess
from pathlib import Path

import orjson
import pytest

from twicc.tts.peer_speech import (
    DEFAULT_PEER_TEXTS,
    INTRO_CONTEXT,
    JS_TRIM_END,
    PEER_SLOT_BASES,
    PEER_SPEECH_KEYS,
    PEER_SPEECH_TEXT_MAX,
    announcement_parts,
    context_session,
    is_peer_speech_row,
    peer_speech_sentence,
)

REPO = Path(__file__).resolve().parents[1]
LOCALES = REPO / "frontend" / "src" / "i18n" / "locales"
PREFIX = "session.timelineSpeech.peer."


def row(kind, *, actor="external", via="peer", reason="", session_id=None, project_id=None, **data):
    return {
        "kind": kind, "actor": actor, "via": via, "reason": reason,
        "session_id": session_id, "project_id": project_id, "data": data,
    }


def facts(name="Alice", settled=False, heard=False):
    return {"peer_name": name, "settled": settled, "request_heard": heard}


def case(case_id, event, fact=None):
    return {"id": case_id, "event": event, "facts": fact if fact is not None else facts()}


def _with_data(event, data):
    return {**event, "data": data}


# Characters JS ``trimEnd()`` strips, and four it keeps (U+0085, U+001F, U+180E, U+200B), at the cut of a name.
_TRIM_PROBES = JS_TRIM_END + chr(0x0085) + chr(0x001F) + chr(0x180E) + chr(0x200B)

_HEARD = facts(name="Alice", settled=False, heard=True)

CASES = [
    # Every row of the sentence table, with its no-name and no-title variants.
    case("received", row("peer_message.received", direction="in", title="Their subject")),
    case("received-no-name", row("peer_message.received", direction="in"), facts(name="")),
    case("reply", row("peer_message.received", direction="in", reply_to_ours=True, reply_to_title="Question")),
    case("reply-no-name", row("peer_message.received", reply_to_ours=True, reply_to_title="Question"), facts(name="")),
    case("reply-no-title", row("peer_message.received", reply_to_ours=True, reply_to_title="")),
    case("reply-no-name-no-title", row("peer_message.received", reply_to_ours=True, reply_to_title=""), facts(name="")),
    case("request", row("peer_request.received")),
    case("reconnect-request", row("peer_request.received", reconnect=True)),
    case("verified", row("peer_request.verified")),
    case("accepted", row("peer.accepted")),
    case("accepted-no-name", row("peer.accepted"), facts(name="")),
    case("reconnect-accepted", row("peer.accepted", reconnect=True)),
    case("reconnect-accepted-no-name", row("peer.accepted", reconnect=True), facts(name="")),
    *[
        variant
        for status in ("delivered", "done", "refused")
        for variant in (
            case(f"resolved-{status}", row("peer_message.resolved", status=status, direction="out", title="Q")),
            case(f"resolved-{status}-no-name",
                 row("peer_message.resolved", status=status, direction="out", title="Q"), facts(name="")),
            case(f"resolved-{status}-no-title", row("peer_message.resolved", status=status, direction="out", title="")),
            case(f"resolved-{status}-no-name-no-title",
                 row("peer_message.resolved", status=status, direction="out", title=""), facts(name="")),
        )
    ],
    case("broken", row("peer.broken", reason="remote_credential_rejected")),
    case("broken-by-user", row("peer.broken", actor="user", via="ui", reason="remote_credential_rejected")),
    case("broken-no-name", row("peer.broken", reason="remote_credential_rejected"), facts(name="")),
    case("failed", row("peer_message.failed", actor="agent", via="cli", direction="out", title="Q")),
    case("failed-by-system", row("peer_message.failed", actor="system", via=None, direction="out", title="Q")),
    case("failed-no-name", row("peer_message.failed", actor="agent", via="cli", direction="out", title="Q"),
         facts(name="")),
    case("failed-no-title", row("peer_message.failed", actor="agent", via="cli", direction="out", title="")),
    case("failed-no-name-no-title", row("peer_message.failed", actor="agent", via="cli", direction="out", title=""),
         facts(name="")),
    case("sent-by-agent", row("peer_message.sent", actor="agent", via=None, direction="out", title="Q")),
    case("sent-by-agent-no-name", row("peer_message.sent", actor="agent", via=None, direction="out", title="Q"),
         facts(name="")),
    case("sent-by-agent-no-title", row("peer_message.sent", actor="agent", via=None, direction="out", title="")),
    case("sent-by-agent-no-name-no-title",
         row("peer_message.sent", actor="agent", via=None, direction="out", title=""), facts(name="")),
    case("sent-by-external",
         row("peer_message.sent", actor="external", via="mcp_external", direction="out", title="Q")),
    case("sent-by-external-no-name",
         row("peer_message.sent", actor="external", via="mcp_external", direction="out", title="Q"), facts(name="")),
    case("sent-by-external-no-title",
         row("peer_message.sent", actor="external", via="mcp_external", direction="out", title="")),
    case("sent-by-external-no-name-no-title",
         row("peer_message.sent", actor="external", via="mcp_external", direction="out", title=""), facts(name="")),
    case("withdrawal-heard", row("peer_request.cancelled", reason="withdrawn", reconnect=True), _HEARD),
    # Bases without a peer slot ignore an empty local name.
    case("request-no-name", row("peer_request.received"), facts(name="")),
    case("reconnect-request-no-name", row("peer_request.received", reconnect=True), facts(name="")),
    case("verified-no-name", row("peer_request.verified"), facts(name="")),
    case("withdrawal-heard-no-name", row("peer_request.cancelled", reason="withdrawn", reconnect=True),
         facts(name="", heard=True)),
    # Rows that are not read.
    case("received-settled", row("peer_message.received"), facts(settled=True)),
    case("request-settled", row("peer_request.received"), facts(settled=True)),
    case("verified-settled", row("peer_request.verified"), facts(settled=True)),
    case("withdrawal-unheard", row("peer_request.cancelled", reason="withdrawn", reconnect=True), facts(heard=False)),
    case("resolved-pending", row("peer_message.resolved", status="pending", direction="out")),
    # Rows the author or reason rule excludes, with facts that would let any other row through.
    case("accepted-by-user", row("peer.accepted", actor="user", via="ui"), _HEARD),
    case("broken-local-address", row("peer.broken", actor="user", via="ui", reason="local_address_changed"), _HEARD),
    case("failed-by-user", row("peer_message.failed", actor="user", via="ui", direction="out", title="Q"), _HEARD),
    case("sent-by-user", row("peer_message.sent", actor="user", via="cli", direction="out", title="Q"), _HEARD),
    case("sent-by-system", row("peer_message.sent", actor="system", via=None, direction="out", title="Q"), _HEARD),
    case("cancelled-by-user", row("peer_request.cancelled", actor="user", via="ui", reason="reconnect_cancelled"),
         _HEARD),
    case("request-sent", row("peer_request.sent", actor="user", via="ui"), _HEARD),
    case("request-refused", row("peer_request.refused", actor="user", via="ui"), _HEARD),
    case("renamed", row("peer.renamed", actor="user", via="ui"), _HEARD),
    case("delivered", row("peer_message.delivered", actor="user", via="ui"), _HEARD),
    case("assistant-message", row("assistant_message.sent", actor="agent", via=None), _HEARD),
    # Slot values and malformed rows.
    case("name-with-template", row("peer_message.received"), facts(name="{title}")),
    case("long-name", row("peer_message.received"), facts(name="x" * 300)),
    case("emoji-at-cut", row("peer_message.received"), facts(name="a" * 78 + "😀😀😀")),
    case("hyphen-at-cut", row("peer_message.received"), facts(name="a" * 78 + "-" + "b" * 10)),
    case("space-at-cut", row("peer_message.received"), facts(name="a" * 78 + chr(0x2005) + "b" * 10)),
    case("malformed-data", _with_data(row("peer_message.received"), "oops")),
    case("malformed-title", row("peer_message.sent", actor="agent", via=None, direction="out", title=5)),
    case("resolved-unknown-status", row("peer_message.resolved", status="lost", direction="out", title="Q")),
    case("sent-not-out", row("peer_message.sent", actor="agent", via=None, direction="in", title="Remote")),
    case("claimed-only", row("peer_message.received", peer_label="Mallory", peer_claimed=True), facts(name="")),
    case("flag-not-true-reply", row("peer_message.received", reply_to_ours=1, reply_to_title="Question")),
    case("flag-not-true-request", row("peer_request.received", reconnect="true")),
    case("flag-not-true-accepted", row("peer.accepted", reconnect="true")),
    case("long-title", row("peer_message.sent", actor="agent", via=None, direction="out", title="t" * 300)),
    case("long-reply-title", row("peer_message.received", reply_to_ours=True, reply_to_title="t" * 300)),
    *[
        case(f"trim-{ord(ch):04x}", row("peer_message.received"), facts(name="a" * 78 + ch + "b" * 10))
        for ch in _TRIM_PROBES
    ],
]

ANNOUNCEMENTS = [
    {"context": None, "project": "p", "session": "s", "reset": False},
    {"context": ["p", "s"], "project": "p", "session": "s", "reset": False},
    {"context": ["p", "s"], "project": "p", "session": INTRO_CONTEXT, "reset": False},
    {"context": ["p", INTRO_CONTEXT], "project": None, "session": INTRO_CONTEXT, "reset": False},
    {"context": [None, INTRO_CONTEXT], "project": None, "session": INTRO_CONTEXT, "reset": False},
    {"context": [None, INTRO_CONTEXT], "project": "p", "session": INTRO_CONTEXT, "reset": False},
    {"context": ["p", INTRO_CONTEXT], "project": "p", "session": "s", "reset": False},
    {"context": [None, INTRO_CONTEXT], "project": None, "session": INTRO_CONTEXT, "reset": True},
    {"context": ["p", "s"], "project": "p", "session": "s", "reset": True},
]

CONTEXTS = [
    {"event": row("peer_message.received", session_id="s", project_id="p"), "session_hidden": False},
    {"event": row("peer_message.received", session_id="s", project_id="p"), "session_hidden": True},
    {"event": row("peer_message.received", project_id="p"), "session_hidden": False},
    {"event": row("peer.accepted"), "session_hidden": False},
    {"event": row("peer_message.received", session_id="hidden", project_id="p"), "session_hidden": True},
]

JAVASCRIPT = """
import { readFileSync } from 'node:fs';
import {
    INTRO_CONTEXT, PEER_SLOT_BASES, PEER_SPEECH_KEYS,
    announcementParts, contextSession, isPeerSpeechRow, peerSpeechSentence,
} from './frontend/src/utils/timeline/peerSpeech.js';
const input = JSON.parse(readFileSync(0, 'utf8'));
const rows = {};
const sentences = {};
for (const item of input.cases) {
    rows[item.id] = isPeerSpeechRow(item.event);
    sentences[item.id] = peerSpeechSentence(item.event, item.facts);
}
const announcements = input.announcements.map((item) => announcementParts(
    item.context === null ? null : { project: item.context[0], session: item.context[1] },
    { project: item.project, session: item.session, silenceReset: item.reset },
));
const contexts = input.contexts.map((item) => contextSession(item.event, { sessionHidden: item.session_hidden }));
console.log(JSON.stringify({
    keys: PEER_SPEECH_KEYS, intro: INTRO_CONTEXT, peerSlotBases: [...PEER_SLOT_BASES],
    rows, sentences, announcements, contexts,
}));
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
    payload = {"cases": CASES, "announcements": ANNOUNCEMENTS, "contexts": CONTEXTS}
    return _run_node(JAVASCRIPT, orjson.dumps(payload))


def test_case_ids_are_unique():
    assert len({item["id"] for item in CASES}) == len(CASES)


def test_both_readers_choose_the_same_sentence_for_every_case(js):
    for item in CASES:
        read = is_peer_speech_row(item["event"])
        assert js["rows"][item["id"]] is read, item["id"]
        sentence = peer_speech_sentence(item["event"], item["facts"])
        if not read:
            assert sentence is None, item["id"]
        expected = sentence._asdict() if sentence is not None else None
        assert js["sentences"][item["id"]] == expected, item["id"]


def test_both_readers_announce_the_same_parts(js):
    expected = [
        announcement_parts(
            tuple(item["context"]) if item["context"] is not None else None,
            item["project"], item["session"], silence_reset=item["reset"],
        )
        for item in ANNOUNCEMENTS
    ]
    assert js["announcements"] == expected


def test_both_readers_choose_the_same_context_session(js):
    assert js["contexts"] == [context_session(c["event"], session_hidden=c["session_hidden"]) for c in CONTEXTS]


def test_the_keys_and_the_intro_context_match(js):
    assert js["keys"] == list(PEER_SPEECH_KEYS)
    assert js["intro"] == INTRO_CONTEXT
    assert sorted(js["peerSlotBases"]) == sorted(PEER_SLOT_BASES)


def _peer_block(locale):
    catalog = orjson.loads((LOCALES / f"{locale}.json").read_bytes())
    return {key[len(PREFIX):]: value for key, value in catalog.items() if key.startswith(PREFIX)}


def test_the_english_catalog_holds_the_backend_fallback_texts():
    assert _peer_block("en") == DEFAULT_PEER_TEXTS


@pytest.mark.parametrize("locale", ["fr", "de", "es", "pt-BR"])
def test_every_catalog_holds_every_key_with_the_english_slots(locale):
    english = _peer_block("en")
    block = _peer_block(locale)
    assert list(block) == list(english)
    for key, text in english.items():
        for slot in ("{peer}", "{title}"):
            assert (slot in block[key]) is (slot in text), (locale, key, slot)


def test_the_spoken_limit_is_the_display_limit():
    script = (
        "import { TITLE_MAX } from './frontend/src/utils/timeline/eventTime.js';"
        "console.log(JSON.stringify(TITLE_MAX));"
    )
    assert _run_node(script) == PEER_SPEECH_TEXT_MAX
