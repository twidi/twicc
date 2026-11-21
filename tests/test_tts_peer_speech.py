"""Which peer rows timeline speech reads, and with which sentence (timeline speech peer events spec, sections 4 to 6)."""

import itertools

import pytest

from twicc.tts.peer_speech import (
    DEFAULT_PEER_TEXTS,
    INTRO_CONTEXT,
    PEER_SPEECH_KEYS,
    PeerSentence,
    announcement_parts,
    context_session,
    fill_peer_text,
    is_peer_speech_row,
    peer_speech_sentence,
    truncate_text,
)


def row(kind, *, actor="external", via="peer", reason="", session_id=None, project_id=None, **data):
    """A serialized timeline event (``timeline_feed.serialize_event`` shape, reduced to the fields read)."""
    return {
        "kind": kind, "actor": actor, "via": via, "reason": reason,
        "session_id": session_id, "project_id": project_id, "data": data,
    }


def facts(name="Alice", settled=False, heard=False):
    return {"peer_name": name, "settled": settled, "request_heard": heard}


@pytest.mark.parametrize("event, expected", [
    (row("peer_message.received"), True),
    (row("peer_request.received", actor="external", via="peer"), True),
    (row("peer_request.verified"), True),
    (row("peer.accepted"), True),
    (row("peer.accepted", actor="user", via="ui"), False),
    (row("peer_message.resolved", status="done", direction="out"), True),
    (row("peer.broken", actor="user", via="ui", reason="remote_credential_rejected"), True),
    (row("peer.broken", actor="user", via="ui", reason="local_address_changed"), False),
    (row("peer_message.failed", actor="agent", via="cli"), True),
    (row("peer_message.failed", actor="system", via=None), True),
    (row("peer_message.failed", actor="user", via="ui"), False),
    (row("peer_message.sent", actor="agent", via=None), True),
    (row("peer_message.sent", actor="external", via="mcp_external"), True),
    (row("peer_message.sent", actor="user", via="cli"), False),
    (row("peer_message.sent", actor="system", via=None), False),
    (row("peer_request.cancelled", reason="withdrawn", reconnect=True), True),
    (row("peer_request.cancelled", actor="user", via="ui", reason="reconnect_cancelled"), False),
    (row("peer_request.sent", actor="user", via="ui"), False),
    (row("peer_request.refused", actor="user", via="ui"), False),
    (row("peer.renamed", actor="user", via="ui"), False),
    (row("peer_message.delivered", actor="user", via="ui"), False),
    (row("assistant_message.sent", actor="agent", via=None), False),
])
def test_read_rows_follow_kind_and_author(event, expected):
    assert is_peer_speech_row(event) is expected


@pytest.mark.parametrize("event, fact, key, slots", [
    (row("peer_message.received", title="Their subject"), facts(), "received", {"peer": "Alice"}),
    (row("peer_message.received"), facts(name=""), "receivedNoPeer", {}),
    (row("peer_message.received", reply_to_ours=True, reply_to_title="Question"), facts(), "reply",
     {"peer": "Alice", "title": "Question"}),
    (row("peer_message.received", reply_to_ours=True, reply_to_title=""), facts(name=""), "replyNoPeerNoTitle", {}),
    (row("peer_request.received", reconnect=True), facts(), "reconnectReceived", {}),
    (row("peer_request.verified"), facts(), "requestVerified", {}),
    (row("peer.accepted", reconnect=True), facts(), "reconnectAccepted", {"peer": "Alice"}),
    (row("peer.accepted"), facts(), "acceptedByPeer", {"peer": "Alice"}),
    (row("peer_message.resolved", status="delivered", direction="out", title="Question"), facts(), "resolvedDelivered",
     {"peer": "Alice", "title": "Question"}),
    (row("peer.broken", reason="remote_credential_rejected"), facts(name=""), "brokenNoPeer", {}),
    (row("peer_message.failed", actor="agent", via="cli", direction="out", title="Q"), facts(), "failed",
     {"peer": "Alice", "title": "Q"}),
    (row("peer_message.sent", actor="external", via="mcp_external", direction="out", title="Q"), facts(name=""),
     "sentByExternalNoPeer", {"title": "Q"}),
    (row("peer_request.cancelled", reason="withdrawn", reconnect=True), facts(heard=True), "reconnectWithdrawn", {}),
    # Bases without a peer slot keep their key when the peer has no local name.
    (row("peer_request.received"), facts(name=""), "requestReceived", {}),
    (row("peer_request.received", reconnect=True), facts(name=""), "reconnectReceived", {}),
    (row("peer_request.verified"), facts(name=""), "requestVerified", {}),
    (row("peer_request.cancelled", reason="withdrawn", reconnect=True), facts(name="", heard=True),
     "reconnectWithdrawn", {}),
])
def test_sentence_key_and_slots(event, fact, key, slots):
    assert peer_speech_sentence(event, fact) == PeerSentence(key, slots)


@pytest.mark.parametrize("event, fact", [
    (row("peer_message.received"), facts(settled=True)),
    (row("peer_request.received"), facts(settled=True)),
    (row("peer_request.verified"), facts(settled=True)),
    (row("peer_request.cancelled", reason="withdrawn", reconnect=True), facts(heard=False)),
    (row("peer_message.resolved", status="pending", direction="out"), facts()),
    (row("peer.renamed", actor="user", via="ui"), facts()),
])
def test_rows_that_are_not_read(event, fact):
    assert peer_speech_sentence(event, fact) is None


def _read_rows(title, status, reconnect):
    """One row of every read kind and author, with this title, resolution status and reconnection flag."""
    return [
        row("peer_message.received", title=title),
        row("peer_message.received", reply_to_ours=True, reply_to_title=title),
        row("peer_request.received", reconnect=reconnect),
        row("peer_request.verified", reconnect=reconnect),
        row("peer.accepted", reconnect=reconnect),
        row("peer_message.resolved", status=status, direction="out", title=title),
        row("peer.broken", reason="remote_credential_rejected"),
        row("peer.broken", actor="user", via="ui", reason="remote_credential_rejected"),
        row("peer_message.failed", actor="agent", via="cli", direction="out", title=title),
        row("peer_message.failed", actor="system", via=None, direction="out", title=title),
        row("peer_message.sent", actor="agent", via=None, direction="out", title=title),
        row("peer_message.sent", actor="external", via="mcp_external", direction="out", title=title),
        row("peer_request.cancelled", reason="withdrawn", reconnect=reconnect),
    ]


def test_every_built_key_exists():
    built = set()
    for name, title, status, reconnect in itertools.product(
        ("", "Alice"), ("", "Q"), ("delivered", "done", "refused"), (False, True),
    ):
        for event in _read_rows(title, status, reconnect):
            result = peer_speech_sentence(event, facts(name=name, heard=True))
            assert result is not None
            assert result.key in PEER_SPEECH_KEYS
            built.add(result.key)
    # Every key but the introduction is reachable.
    assert built == set(PEER_SPEECH_KEYS) - {"intro"}


def test_fill_is_single_pass_and_blanks_unknown_slots():
    assert fill_peer_text("{peer} x {title}.", {"peer": "{title}", "title": "T"}) == "{title} x T."
    assert fill_peer_text("{peer}: {title}.", {"peer": "A"}) == "A: ."
    assert fill_peer_text("{other} {peer}", {"peer": "@|{"}) == "{other} @|{"


def test_truncation_matches_the_display_rule():
    assert truncate_text("a" * 80, 80) == "a" * 80
    assert truncate_text("a" * 78 + " " + "b" * 10, 80) == "a" * 78 + "…"
    assert truncate_text("é" * 81, 80) == "é" * 79 + "…"
    assert truncate_text("a" * 78 + "😀😀", 80) == "a" * 78 + "😀😀"
    assert truncate_text("a" * 78 + "-" + "b" * 10, 80) == "a" * 78 + "-…"
    assert truncate_text("a" * 78 + chr(0x2005) + "b" * 10, 80) == "a" * 78 + "…"


def test_default_texts_fill_to_the_spec_sentences():
    assert fill_peer_text(DEFAULT_PEER_TEXTS["reply"], {"peer": "Alice", "title": "Question"}) == (
        "Alice replied to your message: Question."
    )
    assert DEFAULT_PEER_TEXTS["intro"] == "Peer messaging."
    assert tuple(DEFAULT_PEER_TEXTS) == PEER_SPEECH_KEYS


@pytest.mark.parametrize("context, project, session, reset, parts", [
    (None, "p", "s", False, ["project", "session"]),
    (("p", "s"), "p", "s", False, []),
    (("p", "s"), "p", INTRO_CONTEXT, False, ["intro"]),
    (("p", INTRO_CONTEXT), None, INTRO_CONTEXT, False, ["intro"]),
    ((None, INTRO_CONTEXT), None, INTRO_CONTEXT, False, []),
    ((None, INTRO_CONTEXT), "p", INTRO_CONTEXT, False, ["project", "intro"]),
    (("p", INTRO_CONTEXT), "p", "s", False, ["session"]),
    ((None, INTRO_CONTEXT), None, INTRO_CONTEXT, True, ["intro"]),
    (("p", "s"), "p", "s", True, ["project", "session"]),
])
def test_announcement_parts(context, project, session, reset, parts):
    assert announcement_parts(context, project, session, silence_reset=reset) == parts


def test_context_session():
    assert context_session(row("peer_message.received", session_id="s"), session_hidden=False) == "s"
    assert context_session(row("peer_message.received", session_id="s"), session_hidden=True) == INTRO_CONTEXT
    assert context_session(row("peer.accepted"), session_hidden=False) == INTRO_CONTEXT
