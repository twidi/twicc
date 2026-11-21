"""Read-time redaction of the peer rows on the CLI/MCP listing (peer events spec §9.3).

Agents and external MCP clients read ``twicc timeline``. Peer rows reach them in a redacted form that keeps the
agent surface of peer messaging (the ``twicc peers`` list): no address, no claimed name, no text the other instance
chose before the user routed its message to a session. The stored row keeps its full data for the browser.

What a redacted peer row keeps:

* never ``base_url``, ``label``, ``claimed``, ``peer_label``, ``peer_claimed``, nor the ``old`` / ``new`` names of
  ``peer.renamed``: every stored label can be a name the other instance claims, or a name since replaced;
* on a row about a received request not accepted yet (:data:`CLAIMED_ROW_KINDS`, and ``peer_request.cancelled`` for a
  received request): no peer id, and no author reference or name when the peer authored it;
* on every other row: the peer id and its CURRENT local name (``peer_name``, ``None`` without one) only when the peer
  is active or broken NOW, as in ``twicc peers``. A row the peer authored takes the same id and name as its author
  reference and name. Otherwise: no peer id, and no author reference or name when the peer authored it;
* an inbound message's title and message id (both chosen by the other instance) only when the message has a
  delivery target session NOW (``delivered_to_session_id``). An outbound message keeps both;
* an inbound message's ``reply_to_title`` and ``reply_to_ours``: the title of OUR message it answers (copied at write
  time), kept like an outbound title.

The author reference and name of a non-peer author (a session, an MCP client) stay as on every other row. Current
state is read in batches: one query for the cited peers, one for the cited inbound messages.
"""

from __future__ import annotations

from twicc.core.models import Peer, PeerMessage, PeerMessageDirection, PeerState, TimelineKind
from twicc.core.services.timeline_filters import FAMILIES
from twicc.request_origin import VIA_PEER

#: The rows about a received request or reconnection not accepted yet (spec §6.1): their label is a claimed name.
#: ``peer_request.cancelled`` joins them when its ``data.direction`` is ``"received"``.
CLAIMED_ROW_KINDS = frozenset({
    TimelineKind.PEER_REQUEST_RECEIVED, TimelineKind.PEER_REQUEST_VERIFIED, TimelineKind.PEER_REQUEST_REFUSED,
})

_PEER_KINDS = frozenset(FAMILIES["peers"])
_MESSAGE_KINDS = frozenset(kind for kind in _PEER_KINDS if kind.startswith("peer_message."))
#: Payload keys no redacted row keeps: an address, or a stored label (local, claimed or replaced).
_DROPPED_KEYS = frozenset({"base_url", "label", "claimed", "peer_label", "peer_claimed", "old", "new"})
#: Payload keys of an inbound message the other instance chose.
_INBOUND_KEYS = frozenset({"title", "message_id"})
_EXPOSED_STATES = (PeerState.ACTIVE, PeerState.BROKEN)


def _data(item: dict) -> dict:
    data = item.get("data")
    return data if isinstance(data, dict) else {}


def _is_claimed_row(item: dict) -> bool:
    if item["kind"] in CLAIMED_ROW_KINDS:
        return True
    return item["kind"] == TimelineKind.PEER_REQUEST_CANCELLED and _data(item).get("direction") == "received"


def _is_inbound(item: dict) -> bool:
    """A message row not explicitly outbound: an unknown direction fails closed."""
    return item["kind"] in _MESSAGE_KINDS and _data(item).get("direction") != PeerMessageDirection.OUT


def _message_pk(item: dict) -> int | None:
    pk = _data(item).get("message_pk")
    return pk if isinstance(pk, int) and not isinstance(pk, bool) else None


def _redact(item: dict, *, names: dict[str, str], routed: set[int]) -> dict:
    data = _data(item)
    dropped = set(_DROPPED_KEYS)
    peer_id = data.get("peer_id")
    exposed = not _is_claimed_row(item) and isinstance(peer_id, str) and peer_id in names
    if not exposed:
        dropped.add("peer_id")
    if _is_inbound(item) and _message_pk(item) not in routed:
        dropped |= _INBOUND_KEYS
    redacted_data = {key: value for key, value in data.items() if key not in dropped}
    result = dict(item, data=redacted_data)
    name = (names[peer_id] or None) if exposed else None
    if exposed:
        redacted_data["peer_name"] = name
    if item.get("via") == VIA_PEER:
        # Never the stored author reference and name: the stored name can be a claimed one.
        result["actor_ref"] = peer_id if exposed else None
        result["actor_name"] = name
    return result


def redact_peer_items(items: list[dict]) -> list[dict]:
    """Return the serialized events (``serialize_event`` output) with every peer row redacted.

    Peer rows become new dicts; other rows pass through unchanged. No query when the page has no peer row.
    """
    peer_items = [item for item in items if item["kind"] in _PEER_KINDS]
    if not peer_items:
        return list(items)
    peer_ids = {
        peer_id for item in peer_items
        if not _is_claimed_row(item) and isinstance(peer_id := _data(item).get("peer_id"), str)
    }
    names = dict(
        Peer.objects.filter(pk__in=peer_ids, state__in=_EXPOSED_STATES).order_by().values_list("id", "name")
    ) if peer_ids else {}
    message_pks = {pk for item in peer_items if _is_inbound(item) and (pk := _message_pk(item)) is not None}
    routed = set(
        PeerMessage.objects.filter(
            pk__in=message_pks, direction=PeerMessageDirection.IN, delivered_to_session_id__isnull=False,
        ).order_by().values_list("pk", flat=True)
    ) if message_pks else set()
    return [
        _redact(item, names=names, routed=routed) if item["kind"] in _PEER_KINDS else item
        for item in items
    ]
