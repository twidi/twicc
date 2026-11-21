"""Timeline rows of the peer relation write sites (spec 2026-11-20-timeline-peer-events, §4.1, §6.1, §10)."""

import orjson
import pytest
from django.test import AsyncClient
from django.utils import timezone

from tests.db_write_helpers import run_with_direct_writes
from twicc.core.models import Peer, PeerReconnectDirection, PeerState, TimelineEvent, TimelineKind
from twicc.core.services import peer_mutation
from twicc.core.services.peer_tokens import mint_token
from twicc.core.services.session_timeline import record_event_sync
from twicc.peer import inbound_views, outbound
from twicc.request_origin import RequestOrigin

pytestmark = pytest.mark.django_db(transaction=True)

ME = "https://me.example.com"


# ── Fixtures (pattern of tests/test_peer_handshake.py) ──────────────────────

@pytest.fixture
def client(settings):
    settings.TWICC_PASSWORD_HASH = ""
    return AsyncClient()


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    inbound_views._handshake_attempts.clear()
    inbound_views._verify_attempts.clear()
    yield
    inbound_views._handshake_attempts.clear()
    inbound_views._verify_attempts.clear()


@pytest.fixture
def peer_host(monkeypatch):
    monkeypatch.setattr("twicc.synced_settings.read_synced_settings", lambda: {"peerBaseUrl": ME})


@pytest.fixture
def broadcasts(monkeypatch):
    events = []

    async def _record(data):
        events.append(data)

    monkeypatch.setattr("twicc.core.services.peer_mutation._broadcast", _record)
    monkeypatch.setattr("twicc.core.services.peer_messages._broadcast", _record)
    return events


def _run(factory):
    """Run ``await factory()`` with lock-guarded writes run directly (the recording helpers included)."""
    return run_with_direct_writes(factory)


def _post(client, path, body, *, bearer=None):
    headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
    return _run(lambda: client.post(
        path, data=orjson.dumps(body), content_type="application/json", headers=headers,
    ))


def _request_body(**overrides):
    body = {"display_name": "alice", "base_url": "https://alice.example.com", "token": "tok-" + "a" * 40}
    body.update(overrides)
    return body


def _make_pending_received(**kw):
    defaults = {
        "name": "", "remote_display_name": "alice", "base_url": "https://alice.example.com",
        "state": PeerState.PENDING_RECEIVED, "token_theirs": "tok-" + "a" * 40,
        "verification_code": "123456", "paired_local_base_url": ME,
    }
    defaults.update(kw)
    return Peer.objects.create(**defaults)


def _make_pending_sent(**kw):
    defaults = {
        "name": "bob", "base_url": "https://bob.example.com",
        "state": PeerState.PENDING_SENT, "token_ours": mint_token(), "paired_local_base_url": ME,
    }
    defaults.update(kw)
    return Peer.objects.create(**defaults)


def _patch_request_response(monkeypatch, status=200, *, body=None, network_error=False):
    async def _fake(base_url, *, display_name, own_base_url, token):
        if network_error:
            raise outbound.PeerOutboundError("ConnectTimeout")
        return status, body or {}
    monkeypatch.setattr("twicc.peer.outbound.post_handshake_request", _fake)


def _patch_verify_response(monkeypatch, status, body=None):
    async def _fake(base_url, *, bearer, code):
        return status, body or {}
    monkeypatch.setattr("twicc.peer.outbound.post_handshake_verify", _fake)


def _patch_accept_response(monkeypatch, status=200):
    async def _fake(base_url, *, bearer, token, display_name):
        return status, {}
    monkeypatch.setattr("twicc.peer.outbound.post_handshake_accept", _fake)


def _patch_cancel_response(monkeypatch, status=200, *, body=None):
    async def _fake(base_url, *, bearer):
        return status, {} if body is None else body
    monkeypatch.setattr("twicc.peer.outbound.post_handshake_cancel", _fake, raising=False)


def _rows(kind=None):
    rows = TimelineEvent.objects.order_by("id")
    if kind is not None:
        rows = rows.filter(kind=kind)
    return list(rows)


def _seed_budget(count=20):
    origin = RequestOrigin("external", "peer", "seed", "seed")
    for _ in range(count):
        assert record_event_sync(
            TimelineKind.PEER_REQUEST_RECEIVED, origin=origin,
            data={"peer_id": "seed", "base_url": "https://seed.example"},
        ) is not None


def _assert_by_peer(row, peer_id, name):
    assert (row.actor, row.via, row.actor_ref, row.actor_name) == ("external", "peer", peer_id, name)


def _assert_by_user(row):
    assert (row.actor, row.via) == ("user", "ui")


def _assert_relation_row(row):
    # Relation rows never take a session or a project (spec §5.1).
    assert row.session_id is None and row.project_id is None


# ── peer_request.received ───────────────────────────────────────────────────

def test_incoming_request_writes_a_claimed_row(client, peer_host, broadcasts):
    assert _post(client, "/peer/handshake/request/", _request_body()).status_code == 201
    peer = Peer.objects.get()
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_REQUEST_RECEIVED
    _assert_relation_row(row)
    _assert_by_peer(row, peer.id, "alice")
    assert row.data == {
        "peer_id": peer.id, "base_url": "https://alice.example.com", "label": "alice", "claimed": True,
        "direction": "received", "reconnect": False,
    }


@pytest.mark.parametrize("state", [PeerState.BROKEN, PeerState.REVOKED])
def test_reconnect_request_row_uses_the_claimed_name(client, peer_host, broadcasts, state):
    peer = Peer.objects.create(name="Alice", base_url="https://alice.example.com", state=state)
    assert _post(client, "/peer/handshake/request/", _request_body(display_name="mallory")).status_code == 200
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_REQUEST_RECEIVED
    _assert_by_peer(row, peer.id, "mallory")
    assert row.data["label"] == "mallory" and row.data["claimed"] is True
    assert row.data["reconnect"] is True and row.data["direction"] == "received"


def test_crossed_request_row_uses_the_claimed_name(client, peer_host, broadcasts):
    peer = _make_pending_sent(name="Alice", base_url="https://alice.example.com")
    assert _post(client, "/peer/handshake/request/", _request_body(display_name="claimed")).status_code == 200
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_REQUEST_RECEIVED
    _assert_by_peer(row, peer.id, "claimed")
    assert row.data["label"] == "claimed" and row.data["claimed"] is True and row.data["reconnect"] is False


def test_repeated_request_on_a_pending_request_writes_no_row(client, peer_host, broadcasts):
    _post(client, "/peer/handshake/request/", _request_body())
    assert _post(client, "/peer/handshake/request/", _request_body(token="tok-" + "b" * 40)).status_code == 200
    assert len(_rows()) == 1
    # Same rule on a pending reconnection: a replay writes no second row.
    Peer.objects.create(name="Carol", base_url="https://carol.example.com", state=PeerState.REVOKED)
    body = _request_body(base_url="https://carol.example.com", token="tok-" + "c" * 40)
    _post(client, "/peer/handshake/request/", body)
    _post(client, "/peer/handshake/request/", body)
    assert len(_rows(TimelineKind.PEER_REQUEST_RECEIVED)) == 2


def test_request_beyond_budget_still_registers_the_peer(client, peer_host, broadcasts):
    _seed_budget()
    assert _post(client, "/peer/handshake/request/", _request_body()).status_code == 201
    assert Peer.objects.filter(base_url="https://alice.example.com").exists()
    assert [e["type"] for e in broadcasts] == ["peer_request_received"]
    assert TimelineEvent.objects.count() == 20


# ── peer_request.sent ───────────────────────────────────────────────────────

def test_sent_request_writes_once_per_attempt(peer_host, broadcasts, monkeypatch):
    _patch_request_response(monkeypatch)
    result = _run(lambda: peer_mutation.create_peer_and_request(name="bob", base_url="https://bob.example.com"))
    assert result.success
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_REQUEST_SENT
    _assert_relation_row(row)
    _assert_by_user(row)
    assert row.data == {
        "peer_id": result.peer_id, "base_url": "https://bob.example.com", "label": "bob", "claimed": False,
        "direction": "sent", "reconnect": False,
    }

    # A failed send writes no row.
    _patch_request_response(monkeypatch, network_error=True)
    failed = _run(lambda: peer_mutation.create_peer_and_request(name="dan", base_url="https://dan.example.com"))
    assert not failed.success
    assert len(_rows()) == 1

    # A reconnection: the failed attempt writes nothing, the first success writes the row, a retry with
    # the same token writes no second row.
    peer = Peer.objects.create(name="Alice", base_url="https://alice.example.com", state=PeerState.REVOKED)
    assert not _run(lambda: peer_mutation.reconnect_peer(peer)).success
    assert len(_rows()) == 1
    _patch_request_response(monkeypatch)
    assert _run(lambda: peer_mutation.reconnect_peer(peer)).success
    assert _run(lambda: peer_mutation.reconnect_peer(peer)).success
    rows = _rows(TimelineKind.PEER_REQUEST_SENT)
    assert len(rows) == 2
    assert rows[1].data["peer_id"] == peer.id and rows[1].data["reconnect"] is True
    assert rows[1].data["label"] == "Alice" and rows[1].data["direction"] == "sent"
    assert rows[1].dedupe_key.startswith(f"peer-sent:{peer.id}:")

    # A new attempt (cancelled, then restarted) mints a new token: one more row.
    _patch_cancel_response(monkeypatch)
    assert _run(lambda: peer_mutation.cancel_reconnect(peer)).success
    assert _run(lambda: peer_mutation.reconnect_peer(peer)).success
    assert len(_rows(TimelineKind.PEER_REQUEST_SENT)) == 3


# ── peer_request.verified ───────────────────────────────────────────────────

def test_verified_once(client, peer_host, broadcasts):
    peer = _make_pending_received()
    for _ in range(2):
        res = _post(client, "/peer/handshake/verify/", {"code": "123456"}, bearer=peer.token_theirs)
        assert res.status_code == 200
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_REQUEST_VERIFIED
    _assert_relation_row(row)
    _assert_by_peer(row, peer.id, "alice")
    assert row.data["claimed"] is True and row.data["direction"] == "received" and row.data["reconnect"] is False


def test_verified_reconnect_uses_the_claimed_name(client, peer_host, broadcasts):
    peer = Peer.objects.create(
        name="Alice", remote_display_name="mallory", base_url="https://alice.example.com",
        state=PeerState.BROKEN, reconnect_direction="received", token_theirs=mint_token(),
        verification_code="123456",
    )
    assert _post(client, "/peer/handshake/verify/", {"code": "123456"}, bearer=peer.token_theirs).status_code == 200
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_REQUEST_VERIFIED
    _assert_by_peer(row, peer.id, "mallory")
    assert row.data["label"] == "mallory" and row.data["reconnect"] is True


# ── peer.accepted ───────────────────────────────────────────────────────────

def test_accept_by_us_and_by_them(client, peer_host, broadcasts, monkeypatch):
    # By us: accept_peer.
    received = _make_pending_received(verified_at=timezone.now())
    _patch_accept_response(monkeypatch)
    assert _run(lambda: peer_mutation.accept_peer(received, name="Alice")).success
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_ACCEPTED
    _assert_relation_row(row)
    _assert_by_user(row)
    assert row.data == {"peer_id": received.id, "label": "Alice", "claimed": False, "reconnect": False}
    # The early no-op on an active row writes nothing.
    received.refresh_from_db()
    assert _run(lambda: peer_mutation.accept_peer(received, name="x")).success
    assert len(_rows()) == 1

    # By them: the accept callback of the honest flow.
    sent = _make_pending_sent(code_confirmed_at=timezone.now())
    res = _post(client, "/peer/handshake/accept/", {"token": "their-token", "display_name": "bob-remote"},
                bearer=sent.token_ours)
    assert res.status_code == 200
    row = _rows()[-1]
    assert row.kind == TimelineKind.PEER_ACCEPTED
    _assert_by_peer(row, sent.id, "bob")
    assert row.data == {"peer_id": sent.id, "label": "bob", "claimed": False, "reconnect": False}

    # By them: a held accept, activated by our code submission.
    held = _make_pending_sent(name="", base_url="https://carol.example.com")
    res = _post(client, "/peer/handshake/accept/", {"token": "carol-token", "display_name": "carol"},
                bearer=held.token_ours)
    assert res.status_code == 200
    assert len(_rows()) == 2  # held: not active yet
    _patch_verify_response(monkeypatch, 200)
    held.refresh_from_db()
    assert _run(lambda: peer_mutation.submit_verification_code(held, "654321")).success
    row = _rows()[-1]
    assert row.kind == TimelineKind.PEER_ACCEPTED
    _assert_by_peer(row, held.id, "carol")
    assert row.data == {"peer_id": held.id, "label": "carol", "claimed": True, "reconnect": False}


@pytest.mark.parametrize("state", [PeerState.BROKEN, PeerState.REVOKED])
def test_an_accepted_reconnection_says_so(client, peer_host, broadcasts, monkeypatch, state):
    # By them, honest flow: a sent reconnection with our code already confirmed.
    peer = _make_pending_sent(state=state, reconnect_direction=PeerReconnectDirection.SENT,
                              code_confirmed_at=timezone.now())
    res = _post(client, "/peer/handshake/accept/", {"token": "their-token", "display_name": "bob-remote"},
                bearer=peer.token_ours)
    assert res.status_code == 200
    row = _rows()[-1]
    assert row.kind == TimelineKind.PEER_ACCEPTED and row.data["reconnect"] is True


def test_a_held_reconnection_accept_activated_by_our_code_says_so(client, peer_host, broadcasts, monkeypatch):
    held = _make_pending_sent(state=PeerState.BROKEN, reconnect_direction=PeerReconnectDirection.SENT)
    res = _post(client, "/peer/handshake/accept/", {"token": "bob-token", "display_name": "bob-remote"},
                bearer=held.token_ours)
    assert res.status_code == 200
    assert _rows(TimelineKind.PEER_ACCEPTED) == []  # held: not active yet
    _patch_verify_response(monkeypatch, 200)
    held.refresh_from_db()
    assert _run(lambda: peer_mutation.submit_verification_code(held, "654321")).success
    [row] = _rows(TimelineKind.PEER_ACCEPTED)
    _assert_by_peer(row, held.id, "bob")
    assert row.data["reconnect"] is True


def test_accepting_a_received_reconnection_says_so(peer_host, broadcasts, monkeypatch):
    _patch_accept_response(monkeypatch)
    reconnection = _make_pending_received(
        name="Alice", state=PeerState.BROKEN, reconnect_direction=PeerReconnectDirection.RECEIVED,
        verified_at=timezone.now(),
    )
    assert _run(lambda: peer_mutation.accept_peer(reconnection, name="")).success
    # A first pairing is no reconnection.
    first = _make_pending_received(
        remote_display_name="carol", base_url="https://carol.example.com", token_theirs="tok-" + "c" * 40,
        verified_at=timezone.now(),
    )
    assert _run(lambda: peer_mutation.accept_peer(first, name="Carol")).success
    rows = _rows(TimelineKind.PEER_ACCEPTED)
    assert [(row.data["peer_id"], row.data["reconnect"]) for row in rows] == [
        (reconnection.id, True), (first.id, False),
    ]


# ── peer_request.refused ────────────────────────────────────────────────────

def test_refused_initial_request_keeps_its_label_after_delete(peer_host, broadcasts):
    peer = _make_pending_received()
    peer_id = peer.id
    assert _run(lambda: peer_mutation.refuse_peer(peer)).success
    assert not Peer.objects.filter(pk=peer_id).exists()
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_REQUEST_REFUSED
    _assert_relation_row(row)
    _assert_by_user(row)
    assert row.reason == ""
    assert row.data == {
        "peer_id": peer_id, "base_url": "https://alice.example.com", "label": "alice", "claimed": True,
        "direction": "received", "reconnect": False,
    }


def test_refused_reconnect_uses_the_claimed_name(peer_host, broadcasts):
    peer = Peer.objects.create(
        name="Alice", remote_display_name="mallory", base_url="https://alice.example.com",
        state=PeerState.BROKEN, reconnect_direction="received", token_theirs=mint_token(),
        verification_code="123456",
    )
    assert _run(lambda: peer_mutation.refuse_peer(peer)).success
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_REQUEST_REFUSED
    _assert_by_user(row)
    assert row.data["label"] == "mallory" and row.data["claimed"] is True and row.data["reconnect"] is True


# ── peer_request.cancelled ──────────────────────────────────────────────────

def _received_reconnect(**kw):
    defaults = {
        "name": "Alice", "remote_display_name": "mallory", "base_url": "https://alice.example.com",
        "state": PeerState.REVOKED, "reconnect_direction": "received", "token_theirs": mint_token(),
        "verification_code": "123456",
    }
    defaults.update(kw)
    return Peer.objects.create(**defaults)


def test_withdrawal_writes_a_peer_row(client, peer_host, broadcasts):
    peer = _received_reconnect()
    assert _post(client, "/peer/handshake/cancel/", {}, bearer=peer.token_theirs).status_code == 200
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_REQUEST_CANCELLED
    _assert_relation_row(row)
    _assert_by_peer(row, peer.id, "mallory")
    assert row.reason == "withdrawn"
    assert row.data["label"] == "mallory" and row.data["claimed"] is True
    assert row.data["reconnect"] is True and row.data["direction"] == "received"


def test_withdrawal_is_budgeted(client, peer_host, broadcasts):
    _seed_budget()
    peer = _received_reconnect()
    assert _post(client, "/peer/handshake/cancel/", {}, bearer=peer.token_theirs).status_code == 200
    peer.refresh_from_db()
    assert peer.reconnect_direction == ""
    assert broadcasts[-1]["type"] == "peer_updated"
    assert TimelineEvent.objects.count() == 20


def test_delete_pending_sent_and_received(peer_host, broadcasts):
    sent = _make_pending_sent()
    sent_id = sent.id
    assert _run(lambda: peer_mutation.delete_peer(sent)).success
    received = _make_pending_received(name="Local")
    received_id = received.id
    assert _run(lambda: peer_mutation.delete_peer(received)).success
    assert not Peer.objects.exists()

    sent_row, received_row = _rows()
    for row in (sent_row, received_row):
        assert row.kind == TimelineKind.PEER_REQUEST_CANCELLED
        assert row.reason == "deleted"
        _assert_relation_row(row)
        _assert_by_user(row)
    assert sent_row.data == {
        "peer_id": sent_id, "base_url": "https://bob.example.com", "label": "bob", "claimed": False,
        "direction": "sent", "reconnect": False,
    }
    # A received request never uses the local name (spec §6.1).
    assert received_row.data == {
        "peer_id": received_id, "base_url": "https://alice.example.com", "label": "alice", "claimed": True,
        "direction": "received", "reconnect": False,
    }


def test_cancel_reconnect_writes_a_cancelled_row(peer_host, broadcasts, monkeypatch):
    peer = Peer.objects.create(
        name="Alice", base_url="https://alice.example.com", state=PeerState.REVOKED,
        reconnect_direction="sent", token_ours=mint_token(),
    )
    _patch_cancel_response(monkeypatch)
    assert _run(lambda: peer_mutation.cancel_reconnect(peer)).success
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_REQUEST_CANCELLED
    _assert_by_user(row)
    assert row.reason == "reconnect_cancelled"
    assert row.data["label"] == "Alice" and row.data["claimed"] is False
    assert row.data["direction"] == "sent" and row.data["reconnect"] is True
    # Nothing left to clear: no second row.
    peer.refresh_from_db()
    assert not _run(lambda: peer_mutation.cancel_reconnect(peer)).success
    assert len(_rows()) == 1


# ── peer.revoked ────────────────────────────────────────────────────────────

def test_revoke_cases(peer_host, broadcasts):
    active = Peer.objects.create(name="Alice", base_url="https://alice.example.com", state=PeerState.ACTIVE)
    broken = Peer.objects.create(
        name="Bob", base_url="https://bob.example.com", state=PeerState.BROKEN,
        broken_reason="remote_credential_rejected", reconnect_direction="received", token_theirs=mint_token(),
    )
    received = _received_reconnect(base_url="https://carol.example.com", name="Carol")
    sent = Peer.objects.create(
        name="Dan", base_url="https://dan.example.com", state=PeerState.REVOKED,
        reconnect_direction="sent", token_ours=mint_token(),
    )
    alone = Peer.objects.create(name="Eve", base_url="https://eve.example.com", state=PeerState.REVOKED)

    for peer in (active, broken, received, sent, alone):
        assert _run(lambda peer=peer: peer_mutation.revoke_peer(peer)).success

    rows = _rows()
    assert len(rows) == 4
    for row in rows:
        _assert_relation_row(row)
        _assert_by_user(row)
    active_row, broken_row, received_row, sent_row = rows
    assert active_row.kind == TimelineKind.PEER_REVOKED
    assert active_row.data == {"peer_id": active.id, "label": "Alice", "claimed": False, "reconnect": False}
    # Active or broken: peer.revoked only, even when a reconnection was cleared too.
    assert broken_row.kind == TimelineKind.PEER_REVOKED
    assert broken_row.data == {"peer_id": broken.id, "label": "Bob", "claimed": False, "reconnect": False}
    assert received_row.kind == TimelineKind.PEER_REQUEST_REFUSED
    assert received_row.reason == "revoked"
    assert received_row.data["peer_id"] == received.id
    assert received_row.data["label"] == "mallory" and received_row.data["claimed"] is True
    assert received_row.data["direction"] == "received" and received_row.data["reconnect"] is True
    assert sent_row.kind == TimelineKind.PEER_REQUEST_CANCELLED
    assert sent_row.reason == "revoked"
    assert sent_row.data["peer_id"] == sent.id
    assert sent_row.data["label"] == "Dan" and sent_row.data["claimed"] is False
    assert sent_row.data["direction"] == "sent" and sent_row.data["reconnect"] is True


# ── Local address change ────────────────────────────────────────────────────

@pytest.mark.parametrize("broadcast_changes", [True, False])
@pytest.mark.parametrize("current,reason", [
    ("https://new.example.com", "local_address_changed"),
    ("", "local_address_disabled"),
])
def test_local_address_change_writes_cancel_and_broken_rows(peer_host, broadcasts, current, reason,
                                                            broadcast_changes):
    sent = _make_pending_sent()
    received = _make_pending_received(name="Local")
    active = Peer.objects.create(
        name="Carol", base_url="https://carol.example.com", state=PeerState.ACTIVE, paired_local_base_url=ME,
    )
    reconnect_received = _received_reconnect(base_url="https://dan.example.com", name="Dan")
    reconnect_sent = Peer.objects.create(
        name="", remote_display_name="eve-claim", base_url="https://eve.example.com", state=PeerState.BROKEN,
        reconnect_direction="sent", token_ours=mint_token(),
    )
    Peer.objects.create(name="Idle", base_url="https://idle.example.com", state=PeerState.REVOKED)
    ids = {"sent": sent.id, "received": received.id}

    _run(lambda: peer_mutation.invalidate_peers_for_local_origin(ME, current, broadcast_changes=broadcast_changes))

    assert bool(broadcasts) is broadcast_changes
    rows = _rows()
    for row in rows:
        _assert_relation_row(row)
        _assert_by_user(row)
    by_peer = {row.data["peer_id"]: row for row in rows}
    assert len(rows) == len(by_peer) == 5

    row = by_peer[ids["sent"]]
    assert (row.kind, row.reason) == (TimelineKind.PEER_REQUEST_CANCELLED, reason)
    assert row.data == {
        "peer_id": ids["sent"], "base_url": "https://bob.example.com", "label": "bob", "claimed": False,
        "direction": "sent", "reconnect": False,
    }
    row = by_peer[ids["received"]]
    assert (row.kind, row.reason) == (TimelineKind.PEER_REQUEST_CANCELLED, reason)
    assert row.data["label"] == "alice" and row.data["claimed"] is True
    assert row.data["direction"] == "received" and row.data["reconnect"] is False

    row = by_peer[reconnect_received.id]
    assert (row.kind, row.reason) == (TimelineKind.PEER_REQUEST_CANCELLED, reason)
    assert row.data["label"] == "mallory" and row.data["claimed"] is True
    assert row.data["direction"] == "received" and row.data["reconnect"] is True
    row = by_peer[reconnect_sent.id]
    assert (row.kind, row.reason) == (TimelineKind.PEER_REQUEST_CANCELLED, reason)
    # No local name: the label falls back to the claimed name, flagged as claimed.
    assert row.data["label"] == "eve-claim" and row.data["claimed"] is True
    assert row.data["direction"] == "sent" and row.data["reconnect"] is True

    row = by_peer[active.id]
    assert (row.kind, row.reason) == (TimelineKind.PEER_BROKEN, reason)
    assert row.data == {"peer_id": active.id, "label": "Carol", "claimed": False, "reconnect": False}


def test_unchanged_local_address_writes_no_row(peer_host, broadcasts):
    _make_pending_sent()
    Peer.objects.create(
        name="Carol", base_url="https://carol.example.com", state=PeerState.ACTIVE, paired_local_base_url=ME,
    )
    _run(lambda: peer_mutation.invalidate_peers_for_local_origin(ME, ME))
    assert _rows() == []


# ── peer.renamed ────────────────────────────────────────────────────────────

def test_rename_writes_old_and_new(peer_host, broadcasts):
    peer = Peer.objects.create(name="Alice", base_url="https://alice.example.com", state=PeerState.ACTIVE)
    assert _run(lambda: peer_mutation.rename_peer(peer, "  Alicia  ")).success
    [row] = _rows()
    assert row.kind == TimelineKind.PEER_RENAMED
    _assert_relation_row(row)
    _assert_by_user(row)
    assert row.data == {"peer_id": peer.id, "old": "Alice", "new": "Alicia"}
    # The same name writes no row.
    assert _run(lambda: peer_mutation.rename_peer(peer, "Alicia")).success
    assert len(_rows()) == 1


# ── Reliability and exclusions ──────────────────────────────────────────────

def test_a_timeline_failure_never_breaks_the_mutation(client, peer_host, broadcasts, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("twicc.core.services.timeline_peers.record_event_sync", boom)
    failures = []
    monkeypatch.setattr(
        "twicc.core.services.timeline_peers.logger.exception", lambda message, *args: failures.append(message % args),
    )

    # Budgeted path.
    assert _post(client, "/peer/handshake/request/", _request_body()).status_code == 201
    received = Peer.objects.get()
    # Plain path.
    active = Peer.objects.create(name="Bob", base_url="https://bob.example.com", state=PeerState.ACTIVE)
    result = _run(lambda: peer_mutation.rename_peer(active, "Robert"))
    assert result == peer_mutation.PeerMutationResult(True, active.id, None)
    # Delete path.
    received_id = received.id
    assert _run(lambda: peer_mutation.refuse_peer(received)) == peer_mutation.PeerMutationResult(
        True, received_id, None,
    )

    assert not Peer.objects.filter(pk=received_id).exists()
    assert Peer.objects.get(pk=active.id).name == "Robert"
    assert TimelineEvent.objects.count() == 0
    # Each of the three writes failed inside its helper, which logged it and returned.
    assert failures == [
        "Timeline peer request event peer_request.received could not be written",
        "Timeline peer event peer.renamed could not be written",
        "Timeline peer request event peer_request.refused could not be written",
    ]


def test_excluded_events_write_no_row(client, peer_host, broadcasts, monkeypatch):
    monkeypatch.setattr(inbound_views, "_VERIFY_MAX_ATTEMPTS", 1000)

    def _wrong_codes(peer, count):
        last = None
        for _ in range(count):
            fresh = Peer.objects.filter(pk=peer.pk).first()
            code = fresh.verification_code if fresh else ""
            wrong = "000000" if code != "000000" else "000001"
            last = _post(client, "/peer/handshake/verify/", {"code": wrong}, bearer=peer.token_theirs)
        return last

    # 5 wrong codes: the code is regenerated.
    regen = _make_pending_received()
    assert orjson.loads(_wrong_codes(regen, 5).content)["error"] == "too_many_attempts"
    regen.refresh_from_db()
    assert regen.verification_regens == 1
    # 15 wrong codes: the pending request is dropped.
    dropped = _make_pending_received(base_url="https://bob.example.com", token_theirs="tok-" + "b" * 40)
    _wrong_codes(dropped, 15)
    assert not Peer.objects.filter(pk=dropped.pk).exists()
    # 15 wrong codes on a received reconnection: it is cleared.
    reconnect = _received_reconnect(base_url="https://carol.example.com")
    _wrong_codes(reconnect, 15)
    reconnect.refresh_from_db()
    assert reconnect.reconnect_direction == ""
    # A code submission that does not activate (no held accept).
    sent = _make_pending_sent()
    _patch_verify_response(monkeypatch, 200)
    assert _run(lambda: peer_mutation.submit_verification_code(sent, "123456")).success
    sent.refresh_from_db()
    assert sent.code_confirmed_at is not None and sent.state == PeerState.PENDING_SENT

    assert TimelineEvent.objects.count() == 0
