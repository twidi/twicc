"""Which peer rows timeline speech reads, with which sentence, and how their context is announced.

Timeline speech peer events spec (``docs/plans/2026-11-20-timeline-speech-peer-events-spec.md``), sections 4 to 6.
Pure: it reads a serialized timeline event (``timeline_feed.serialize_event``) and the facts the caller read when
the sentence is built (the peer's current local name, whether a "needs you" row is settled, whether the request a
withdrawal closes was heard). No Django import.

The web reader holds a copy in ``frontend/src/utils/timeline/peerSpeech.js``;
``tests/test_timeline_peer_speech_sync.py`` runs both on one case table. The English texts are the fallback of the
native reader; the same test pins them to ``en.json``.
"""

import re
from collections.abc import Mapping
from typing import NamedTuple

#: The kinds of spec section 4. A row of these kinds is read only when its author and reason allow it.
PEER_SPEECH_KINDS = frozenset({
    "peer_message.received", "peer_request.received", "peer_request.verified", "peer.accepted",
    "peer_message.resolved", "peer.broken", "peer_message.failed", "peer_message.sent", "peer_request.cancelled",
})

#: Rows that wait for the listener: dropped when they are settled at the time their sentence is built.
NEEDS_YOU_KINDS = frozenset({"peer_request.received", "peer_request.verified", "peer_message.received"})

#: The English catalog block ``session.timelineSpeech.peer.*``, in catalog order.
DEFAULT_PEER_TEXTS: dict[str, str] = {
    "intro": "Peer messaging.",
    "received": "{peer} sent you a message.",
    "receivedNoPeer": "A peer sent you a message.",
    "reply": "{peer} replied to your message: {title}.",
    "replyNoPeer": "A peer replied to your message: {title}.",
    "replyNoTitle": "{peer} replied to your message.",
    "replyNoPeerNoTitle": "A peer replied to your message.",
    "requestReceived": "A new pairing request has arrived.",
    "reconnectReceived": "A reconnection request has arrived.",
    "requestVerified": "The verification code was entered: you can accept the request.",
    "acceptedByPeer": "{peer} accepted your pairing request.",
    "acceptedByPeerNoPeer": "A peer accepted your pairing request.",
    "reconnectAccepted": "{peer} accepted the reconnection.",
    "reconnectAcceptedNoPeer": "A peer accepted the reconnection.",
    "resolvedDelivered": "{peer} passed your message to an agent: {title}.",
    "resolvedDeliveredNoPeer": "A peer passed your message to an agent: {title}.",
    "resolvedDeliveredNoTitle": "{peer} passed your message to an agent.",
    "resolvedDeliveredNoPeerNoTitle": "A peer passed your message to an agent.",
    "resolvedDone": "{peer} handled your message: {title}.",
    "resolvedDoneNoPeer": "A peer handled your message: {title}.",
    "resolvedDoneNoTitle": "{peer} handled your message.",
    "resolvedDoneNoPeerNoTitle": "A peer handled your message.",
    "resolvedRefused": "{peer} refused your message: {title}.",
    "resolvedRefusedNoPeer": "A peer refused your message: {title}.",
    "resolvedRefusedNoTitle": "{peer} refused your message.",
    "resolvedRefusedNoPeerNoTitle": "A peer refused your message.",
    "broken": "{peer} no longer accepts your messages: the relationship is broken.",
    "brokenNoPeer": "A peer no longer accepts your messages: the relationship is broken.",
    "failed": "A message to {peer} could not be sent: {title}.",
    "failedNoPeer": "A message to a peer could not be sent: {title}.",
    "failedNoTitle": "A message to {peer} could not be sent.",
    "failedNoPeerNoTitle": "A message to a peer could not be sent.",
    "sentByAgent": "The agent sent a message to {peer}: {title}.",
    "sentByAgentNoPeer": "The agent sent a message to a peer: {title}.",
    "sentByAgentNoTitle": "The agent sent a message to {peer}.",
    "sentByAgentNoPeerNoTitle": "The agent sent a message to a peer.",
    "sentByExternal": "An external client sent a message to {peer}: {title}.",
    "sentByExternalNoPeer": "An external client sent a message to a peer: {title}.",
    "sentByExternalNoTitle": "An external client sent a message to {peer}.",
    "sentByExternalNoPeerNoTitle": "An external client sent a message to a peer.",
    "reconnectWithdrawn": "The reconnection request was withdrawn.",
}

#: The 41 keys, in catalog order (``session.timelineSpeech.peer.<key>``).
PEER_SPEECH_KEYS: tuple[str, ...] = tuple(DEFAULT_PEER_TEXTS)

#: Every read string (``{peer}``, ``{title}``) is cut like on screen (``TITLE_MAX`` in ``eventTime.js``).
PEER_SPEECH_TEXT_MAX = 80

#: The key bases that take the ``peer`` slot. Without a local name, they take the ``NoPeer`` variant. The other bases
#: never name the peer: a new pairing request has no local name yet.
PEER_SLOT_BASES = frozenset({
    "received", "reply", "acceptedByPeer", "reconnectAccepted", "resolvedDelivered", "resolvedDone",
    "resolvedRefused", "broken", "failed", "sentByAgent", "sentByExternal",
})

#: The key bases that take the ``title`` slot. Without a title, they take the ``NoTitle`` variant.
_TITLED_BASES = frozenset({
    "reply", "resolvedDelivered", "resolvedDone", "resolvedRefused", "failed", "sentByAgent", "sentByExternal",
})

_RESOLVED_BASES = {"delivered": "resolvedDelivered", "done": "resolvedDone", "refused": "resolvedRefused"}

#: The session part of the context of a row announced with the introduction (no session, or a hidden one).
INTRO_CONTEXT = "peer-messaging"

#: The characters JS ``String.prototype.trimEnd()`` strips: WhiteSpace and LineTerminator. A set of characters
#: for ``str.rstrip``, never a pattern.
JS_TRIM_END = "\t\n\v\f\r " + "".join(chr(code) for code in (
    0x00A0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F, 0x205F, 0x3000, 0xFEFF,
))

_PLACEHOLDER = re.compile(r"\{(peer|title)\}")


class PeerSentence(NamedTuple):
    key: str  # a key of PEER_SPEECH_KEYS
    slots: dict[str, str]  # "peer" and/or "title", already cut


def _data(event: Mapping) -> Mapping:
    data = event.get("data")
    return data if isinstance(data, Mapping) else {}


def _by_peer(event: Mapping) -> bool:
    """The other instance caused the row."""
    return event.get("actor") == "external" and event.get("via") == "peer"


def is_peer_speech_row(event: Mapping) -> bool:
    """Whether the row is read, from its kind, author and reason alone (spec section 4)."""
    kind = event.get("kind")
    if kind in NEEDS_YOU_KINDS or kind == "peer_message.resolved":
        return True
    if kind == "peer.accepted":
        return _by_peer(event)
    if kind == "peer.broken":
        return event.get("reason") == "remote_credential_rejected"
    if kind == "peer_message.failed":
        return event.get("actor") != "user"
    if kind == "peer_message.sent":
        actor = event.get("actor")
        return actor == "agent" or (actor == "external" and event.get("via") == "mcp_external")
    if kind == "peer_request.cancelled":
        return _by_peer(event) and event.get("reason") == "withdrawn"
    return False


def _base(event: Mapping, data: Mapping, facts: Mapping) -> str | None:
    kind = event["kind"]
    if kind == "peer_message.received":
        return "reply" if data.get("reply_to_ours") is True else "received"
    if kind == "peer_request.received":
        return "reconnectReceived" if data.get("reconnect") is True else "requestReceived"
    if kind == "peer_request.verified":
        return "requestVerified"
    if kind == "peer.accepted":
        return "reconnectAccepted" if data.get("reconnect") is True else "acceptedByPeer"
    if kind == "peer_message.resolved":
        status = data.get("status")
        return _RESOLVED_BASES.get(status) if isinstance(status, str) else None
    if kind == "peer.broken":
        return "broken"
    if kind == "peer_message.failed":
        return "failed"
    if kind == "peer_message.sent":
        return "sentByAgent" if event.get("actor") == "agent" else "sentByExternal"
    # peer_request.cancelled: only the withdrawal of a request the listener heard.
    return "reconnectWithdrawn" if facts.get("request_heard") is True else None


def _our_title(base: str, data: Mapping) -> str:
    """Our title only: the outbound title of a send, failure or resolution, or the title a reply answers."""
    if base == "reply":
        title = data.get("reply_to_title")
    elif data.get("direction") == "out":
        title = data.get("title")
    else:
        title = None
    return title if isinstance(title, str) else ""


def peer_speech_sentence(event: Mapping, facts: Mapping) -> PeerSentence | None:
    """The sentence of a peer row, or ``None`` when it is not read.

    ``facts``: ``peer_name`` (the peer's current local name), ``settled`` (a "needs you" row no longer needs the
    listener), ``request_heard`` (the request a withdrawal closes was read). ``None``: not a read row, a settled
    "needs you" row, a withdrawal of a request never heard, an unknown resolution status.
    """
    if not is_peer_speech_row(event):
        return None
    if event["kind"] in NEEDS_YOU_KINDS and facts.get("settled") is True:
        return None
    data = _data(event)
    base = _base(event, data, facts)
    if base is None:
        return None
    key = base
    slots: dict[str, str] = {}
    if base in PEER_SLOT_BASES:
        name = facts.get("peer_name")
        if isinstance(name, str) and name:
            slots["peer"] = truncate_text(name, PEER_SPEECH_TEXT_MAX)
        else:
            key += "NoPeer"
    if base in _TITLED_BASES:
        title = _our_title(base, data)
        if title:
            slots["title"] = truncate_text(title, PEER_SPEECH_TEXT_MAX)
        else:
            key += "NoTitle"
    return PeerSentence(key, slots)


def fill_peer_text(template: str, slots: Mapping[str, str]) -> str:
    """Put the slots in a template, in a single pass: a slot value is never read as a placeholder.

    A ``{peer}`` or ``{title}`` without a slot becomes empty; any other brace stays.
    """
    return _PLACEHOLDER.sub(lambda match: slots.get(match.group(1), ""), template)


def truncate_text(text: str, max_length: int) -> str:
    """Cut ``text`` to ``max_length`` code points, ending with an ellipsis: ``truncateText`` of ``eventTime.js``."""
    if len(text) <= max_length:
        return text
    return text[:max_length - 1].rstrip(JS_TRIM_END) + "…"


def context_session(event: Mapping, *, session_hidden: bool) -> str:
    """The session part of the context of a peer speech row.

    ``INTRO_CONTEXT`` for a row without a session or with a session hidden when the sentence is built (the
    announcement does not name it); else the row's session id.
    """
    session_id = event.get("session_id")
    if session_hidden or not session_id:
        return INTRO_CONTEXT
    return session_id


def announcement_parts(
    context: tuple[str | None, str] | None, project: str | None, session: str, *, silence_reset: bool = False,
) -> list[str]:
    """What announces a row: ``"project"``, ``"session"``, ``"intro"``, in order (spec section 6).

    ``context``: the ``(project, session)`` of the previous spoken row, ``None`` at the start. ``project``: the
    spoken project of this row, ``None`` when it has none. ``session``: its session id, or ``INTRO_CONTEXT``.
    A change of either part is a context change; the long silence resets the context.
    """
    reset = silence_reset or context is None
    project_changed = reset or context[0] != project
    session_changed = reset or context[1] != session
    parts = ["project"] if project is not None and project_changed else []
    if session == INTRO_CONTEXT:
        if project_changed or session_changed:
            parts.append("intro")
    elif session_changed:
        parts.append("session")
    return parts
