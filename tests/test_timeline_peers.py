"""Peer-messaging timeline kinds, payloads and origin (spec 2026-11-20-timeline-peer-events)."""

import pytest

from twicc.core.models import TimelineKind
from twicc.core.timeline import validate_data
from twicc.request_origin import VIA_PEER, VIA_VALUES

PEER_KINDS = [k for k in TimelineKind.values if k.startswith(("peer_request.", "peer.", "peer_message."))]


def test_the_eighteen_peer_kinds_exist():
    assert len(PEER_KINDS) == 18
    assert "peer_request.received" in PEER_KINDS and "peer_message.resolved" in PEER_KINDS


def test_peer_payloads_fill_their_defaults():
    assert validate_data("peer_request.received", {"peer_id": "p1", "base_url": "https://a.example"}) == {
        "peer_id": "p1", "base_url": "https://a.example", "label": None, "claimed": False,
        "direction": "received", "reconnect": False}
    assert validate_data(
        "peer_message.sent", {"peer_id": "p1", "message_pk": 3, "message_id": "m", "direction": "out"},
    )["title"] == ""
    with pytest.raises(ValueError):
        validate_data("peer.renamed", {"peer_id": "p1", "old": "a", "new": "b", "token": "x"})


def test_peer_via_is_a_known_via():
    assert VIA_PEER == "peer" and VIA_PEER in VIA_VALUES
