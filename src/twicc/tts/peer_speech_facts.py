"""The current state behind the peer rows timeline speech reads, read when their sentence is built.

Timeline speech peer events spec (``docs/plans/2026-11-20-timeline-speech-peer-events-spec.md``), sections 4 and 5.
:mod:`twicc.tts.peer_speech` builds the sentence from a row and these facts: the peer's current local name, whether
a "needs you" row is settled, which reconnection request a withdrawal closes, whether the row's session is hidden.

The native reader calls :func:`peer_speech_facts` directly; the web reader calls ``GET /api/tts/peer-speech/``
(:func:`twicc.tts.views.tts_peer_speech`). A batch costs at most five queries, whatever its size: the events, the
peers, the inbound messages, the request rows of the cited peers, the hidden sessions.
"""

from collections.abc import Mapping, Sequence
from typing import NamedTuple

from twicc.core.models import (
    Peer,
    PeerMessage,
    PeerMessageDirection,
    PeerMessageStatus,
    PeerReconnectDirection,
    PeerState,
    Session,
    TimelineEvent,
    TimelineKind,
)
from twicc.core.services.timeline_feed import MAX_EVENT_ID, FeedError, _integer, _items
from twicc.core.services.timeline_filters import kind_in
from twicc.core.ui_messages import ui_message_text
from twicc.tts.peer_speech import NEEDS_YOU_KINDS, PEER_SPEECH_KINDS

#: The most event ids one request may cite.
MAX_EVENT_IDS = 100

_RANGE_ERROR = ("event_ids must contain positive IDs up to 2**63 - 1.", "backend.tts.eventIdsRange")
_LIMIT_ERROR = ("event_ids must contain at most 100 distinct IDs.", "backend.tts.eventIdsLimit")

#: The "needs you" rows of a pairing or reconnection request; the third "needs you" kind is a received message.
_REQUEST_KINDS = NEEDS_YOU_KINDS - {TimelineKind.PEER_MESSAGE_RECEIVED}
#: The peer states of a reconnection request still waiting for the listener (with ``reconnect_direction`` received).
_RECONNECT_STATES = frozenset({PeerState.BROKEN, PeerState.REVOKED})


class PeerSpeechFacts(NamedTuple):
    event_id: int
    peer_name: str  # the peer's current local name; "" when the peer is gone or has none
    settled: bool  # a "needs you" row that no longer needs the listener; always False for the other kinds
    request_event_id: int | None  # peer_request.cancelled: the reconnection request row it closes
    session_hidden: bool  # the row's session is hidden now; False without a session


class _Row(NamedTuple):
    id: int
    kind: str
    session_id: str | None
    peer_id: str | None
    message_pk: int | None
    reconnect: bool


class _PeerState(NamedTuple):
    name: str
    state: str
    reconnect_direction: str


def parse_request(params: Mapping[str, str]) -> tuple[int, ...]:
    """The ``event_ids`` comma list: distinct, in request order. Raises :class:`FeedError` (HTTP 400)."""
    ids = []
    for item in _items(params, "event_ids"):
        try:
            value = _integer("event_ids", item)
        except FeedError:
            raise FeedError(ui_message_text(*_RANGE_ERROR)) from None
        if not 1 <= value <= MAX_EVENT_ID:
            raise FeedError(ui_message_text(*_RANGE_ERROR))
        ids.append(value)
    distinct = tuple(dict.fromkeys(ids))
    if len(distinct) > MAX_EVENT_IDS:
        raise FeedError(ui_message_text(*_LIMIT_ERROR))
    return distinct


def _row(event_id: int, kind: str, session_id: str | None, data) -> _Row:
    data = data if isinstance(data, dict) else {}
    peer_id = data.get("peer_id")
    message_pk = data.get("message_pk")
    return _Row(
        event_id, kind, session_id or None,
        peer_id if isinstance(peer_id, str) and peer_id else None,
        message_pk if type(message_pk) is int else None,
        data.get("reconnect") is True,
    )


def _is_current_request(row: _Row, peer: _PeerState | None, newest_request_id: int | None) -> bool:
    """A request row is current when its peer still waits on that request and no newer request row exists."""
    if peer is None or (newest_request_id is not None and newest_request_id > row.id):
        return False
    if row.reconnect:
        return peer.state in _RECONNECT_STATES and peer.reconnect_direction == PeerReconnectDirection.RECEIVED
    return peer.state == PeerState.PENDING_RECEIVED


def peer_speech_facts(event_ids: Sequence[int]) -> dict[int, PeerSpeechFacts]:
    """The facts of the cited rows, by event id. Only the rows of ``PEER_SPEECH_KINDS`` appear. Sync, read-only."""
    if not event_ids:
        return {}
    # ``+kind``: a plain ``kind IN (...)`` makes SQLite (no ANALYZE) walk ``idx_timeline_kind`` over every peer row of
    # the history from about 30 ids; the unindexed term keeps the primary-key search of the cited ids.
    rows = [
        _row(*values) for values in TimelineEvent.objects.filter(kind_in(*sorted(PEER_SPEECH_KINDS)), pk__in=event_ids)
        .values_list("id", "kind", "session_id", "data")
    ]
    if not rows:
        return {}

    peer_ids = {row.peer_id for row in rows if row.peer_id}
    peers = {
        peer_id: _PeerState(name, state, reconnect_direction)
        for peer_id, name, state, reconnect_direction in Peer.objects.filter(pk__in=peer_ids)
        .values_list("id", "name", "state", "reconnect_direction")
    } if peer_ids else {}

    message_pks = {row.message_pk for row in rows
                   if row.kind == TimelineKind.PEER_MESSAGE_RECEIVED and row.message_pk is not None}
    pending_messages = set(
        PeerMessage.objects.filter(
            pk__in=message_pks, direction=PeerMessageDirection.IN, status=PeerMessageStatus.PENDING,
        ).values_list("pk", flat=True)
    ) if message_pks else set()

    # The request rows of the peers a request or a withdrawal cites: the newest one settles the older rows, and a
    # withdrawal closes the latest reconnection request before it. Plain ``kind =`` keeps ``idx_timeline_kind``.
    request_peer_ids = {row.peer_id for row in rows if row.peer_id and (
        row.kind in _REQUEST_KINDS or row.kind == TimelineKind.PEER_REQUEST_CANCELLED)}
    requests_by_peer: dict[str, list[tuple[int, bool]]] = {}
    if request_peer_ids:
        for request_id, peer_id, reconnect in TimelineEvent.objects.filter(
            kind=TimelineKind.PEER_REQUEST_RECEIVED, data__peer_id__in=request_peer_ids,
        ).values_list("id", "data__peer_id", "data__reconnect"):
            requests_by_peer.setdefault(peer_id, []).append((request_id, reconnect is True))

    session_ids = {row.session_id for row in rows if row.session_id}
    hidden_sessions = set(
        Session.objects.filter(pk__in=session_ids, hidden=True).values_list("id", flat=True)
    ) if session_ids else set()

    facts = {}
    for row in rows:
        peer = peers.get(row.peer_id) if row.peer_id else None
        requests = requests_by_peer.get(row.peer_id, ()) if row.peer_id else ()
        settled = False
        if row.kind == TimelineKind.PEER_MESSAGE_RECEIVED:
            settled = row.message_pk not in pending_messages
        elif row.kind in _REQUEST_KINDS:
            newest = max((request_id for request_id, _ in requests), default=None)
            settled = not _is_current_request(row, peer, newest)
        request_event_id = None
        if row.kind == TimelineKind.PEER_REQUEST_CANCELLED:
            request_event_id = max(
                (request_id for request_id, reconnect in requests if reconnect and request_id < row.id), default=None,
            )
        facts[row.id] = PeerSpeechFacts(
            event_id=row.id,
            peer_name=peer.name if peer else "",
            settled=settled,
            request_event_id=request_event_id,
            session_hidden=row.session_id in hidden_sessions,
        )
    return facts
