"""Private move protocol on the same accepted socket used by the browser."""

import asyncio
import os
import secrets
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from asgiref.sync import sync_to_async

from tests import test_session_move_service
from tests.test_session_move_targets import init_repo, project
from twicc import asgi
from twicc.agent import session_move_gate as gate
from twicc.agent.states import AgentState
from twicc.core.models import Project, Session
from twicc.core.services import session_move as moves, session_rehome
from twicc.providers.session_move import ProviderMoveResult

setup = test_session_move_service.setup
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


class Browser:
    def __init__(self):
        self.ws = asgi.WSConsumer()
        self.frames = asyncio.Queue()
        self.drop = False
        self.ws.send_json = self.receive
        self.ws.accept = AsyncMock()
        self.ws.close = AsyncMock()
        self.ws.channel_layer = AsyncMock()
        self.ws.channel_name = secrets.token_hex(16)
        self.ws.scope = {"query_string": b"", "client": ("127.0.0.1", 1234), "headers": [(b"host", b"localhost")]}
        self.ws._heartbeat_transport = Mock()
        self.ws._should_send = lambda _: False
        self.ws._provider_handlers.clear()

    async def receive(self, frame):
        if not self.drop:
            self.frames.put_nowait(frame)

    async def send(self, action, request, session="saved", **fields):
        await self.ws.receive_json(dict(type="session_move_" + action, session_id=session, request_id=request, **fields))

    async def result(self, phase=None):
        async with asyncio.timeout(2):
            while True:
                frame = await self.frames.get()
                assert frame["type"] == "session_move_result"
                if phase is None or frame["phase"] == phase:
                    return frame

    async def preview(self, destination):
        await self.send("preview", "lookup", destination_id=destination)
        return (await self.result("preview"))["preview_id"]


@pytest_asyncio.fixture
async def tabs(setup, monkeypatch):
    from twicc.core.services import session_move_socket

    monkeypatch.setattr(session_move_socket, "get_db_dir", lambda: setup.journals)
    browsers = [Browser(), Browser()]
    for tab in browsers:
        await tab.ws.connect()
    yield browsers
    for tab in browsers:
        await tab.ws.disconnect(1000)
    await asyncio.gather(*(op.task for op in list(moves._operations.values())))


async def test_preview_owner_and_validation(setup, tabs):
    s = setup
    a, b = tabs
    await asyncio.to_thread(init_repo, s.src.directory)
    await a.send("targets", "targets")
    targets = await a.result()
    assert (targets["phase"], targets["source_id"], targets["target_ids"]) == ("targets", s.src.pk, [s.dst.pk])
    assert targets["worktree_parent_ids"] == [s.src.pk]
    await a.send("preview", "bad", destination_id=s.dst.directory)
    assert (await a.result())["code"] == "invalid_target"
    token = await a.preview(s.dst.pk)
    start = {"preview_id": token, "receipt": secrets.token_hex(32), "after_turn": False}
    for tab, override in [(b, {}), (a, {"edit": {"trusted": False}}), (a, {"after_turn": 1}),
                          (a, {"directory": s.dst.directory}), (a, {"receipt": "x"})]:
        await tab.send("start", "op", **(start | override))
        failure = await tab.result()
        assert failure["phase"] == "failed"
        assert failure["ui_message"]["key"].startswith("backend.")
    s.adapter.move_session.assert_not_awaited()


@pytest.mark.parametrize("disconnect_during_io", [True, False])
async def test_double_start_and_disconnect(setup, tabs, monkeypatch, disconnect_during_io):
    s = setup
    a, b = tabs
    entered, finish = asyncio.Event(), asyncio.Event()

    async def control(*args, **kwargs):
        entered.set()
        await finish.wait()
        return ProviderMoveResult("applied")

    observing = asyncio.Event()
    observe = moves._observe

    async def observe_applied(*args):
        observing.set()
        return await observe(*args)

    monkeypatch.setattr(moves, "_observe", observe_applied)
    s.adapter.move_session.side_effect = control
    token = await a.preview(s.dst.pk)
    proof = secrets.token_hex(32)
    start = {"preview_id": token, "receipt": proof, "after_turn": False}
    a.drop = True
    await a.send("start", "op", **start)
    await asyncio.wait_for(entered.wait(), 2)
    await a.send("start", "op", **start)
    await b.send("cancel", "op")
    assert (await b.result())["phase"] == "failed"
    await b.send("status", "op", destination_id=s.dst.pk, receipt=secrets.token_hex(32))
    assert (await b.result())["phase"] == "failed"
    # Drop every start reply. Disconnect after the native control applied, before row observation.
    if disconnect_during_io:
        await a.ws.disconnect(1000)
    finish.set()
    await asyncio.wait_for(observing.wait(), 2)
    if not disconnect_during_io:
        await a.ws.disconnect(1000)
    assert a.frames.empty()
    await b.send("status", "op", destination_id=s.dst.pk, receipt=proof)
    assert (await b.result())["phase"] == "awaiting_observation"
    await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    await asyncio.gather(*(op.task for op in moves._operations.values()))
    s.adapter.locate_session.return_value = "destination"
    await b.result("succeeded")
    # Simulate lost in-memory results. Neither the ID nor an arbitrary receipt authorizes recovery.
    moves._operations.clear()
    await b.send("status", "op", destination_id=s.dst.pk)
    assert (await b.result())["phase"] == "failed"
    await b.send("status", "op", destination_id=s.dst.pk, receipt=secrets.token_hex(32))
    assert (await b.result())["phase"] == "failed"
    await b.send("status", "op", destination_id=s.dst.pk, receipt=proof)
    assert (await b.result())["phase"] == "succeeded"
    assert s.adapter.move_session.await_count == 1
    for tab in tabs:
        tab.ws.channel_layer.group_send.assert_not_awaited()


async def test_waiting_updates_and_disconnect(setup, tabs):
    s = setup
    a, b = tabs
    token = await a.preview(s.dst.pk)
    s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN, pending_requests=[])
    proof = secrets.token_hex(32)
    await a.send("start", "immediate", preview_id=token, receipt=proof, after_turn=False)
    changed = await a.result("changed")
    assert changed["preview"]["busy"]
    proof = secrets.token_hex(32)
    await a.send("start", "wait", preview_id=changed["preview"]["preview_id"], receipt=proof, after_turn=True)
    assert not (await a.result("waiting"))["requires_response"]
    s.live[0].pending_requests.append("approval")
    gate.state_changed(s.sid)
    assert (await a.result("waiting"))["requires_response"]
    await b.send("start", "steal", preview_id=await b.preview(s.dst.pk), receipt=secrets.token_hex(32), after_turn=True)
    assert (await b.result())["code"] == "move_busy"
    await a.ws.disconnect(1000)
    await asyncio.gather(*(op.task for op in moves._operations.values()))
    await b.send("status", "wait", destination_id=s.dst.pk, receipt=proof)
    assert (await b.result())["phase"] == "cancelled"
    s.adapter.move_session.assert_not_awaited()


async def test_hidden_session_cannot_disclose_progress_or_targets(setup, tabs):
    a, _ = tabs
    await a.preview(setup.dst.pk)
    await Session.objects.filter(pk=setup.sid).aupdate(hidden=True)
    for action, fields in [("targets", {}), ("release_send", {"ticket_id": "id", "project_id": setup.src.pk})]:
        await a.send(action, "hidden", **fields)
        result = await a.result()
        assert result["code"] == "session_not_found"
        assert "held_sends" not in result and "target_ids" not in result


@pytest.mark.parametrize("invalidate", ["selection", "trust", "cancel", None])
async def test_scoped_single_use_reapplication(setup, tabs, tmp_path, invalidate):
    s = setup
    a, _ = tabs
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=False)
    s.adapter.move_session.return_value = ProviderMoveResult("needs_trust", s.dst.directory, "/wider/root")
    await a.send("start", "first", preview_id=await a.preview(s.dst.pk), edit={"trusted": True, "propagation": False},
                 receipt=secrets.token_hex(32), after_turn=False)
    first = await a.result("needs_trust")
    assert first["edit_saved"] and first["trust_root"] == "/wider/root"
    if invalidate == "selection":
        third = await sync_to_async(project)(tmp_path / "third")
        await a.preview(third.pk)
    elif invalidate == "trust":
        await Project.objects.filter(pk=s.dst.pk).aupdate(trust_propagation=True)
    elif invalidate == "cancel":
        await a.send("cancel", "first")
        await a.result()
    retry = {"preview_id": await a.preview(s.dst.pk), "challenge_id": first["challenge_id"],
                 "after_turn": False, "receipt": secrets.token_hex(32)}
    await a.send("start", "retry", **retry)
    if invalidate:
        assert (await a.result())["code"] == "invalid_challenge"
        assert s.adapter.move_session.await_count == 1
    else:
        await a.result("needs_trust")
        await a.send("start", "retry", **retry)
        assert (await a.result())["phase"] == "needs_trust"
        await a.send("start", "third", **(retry | {"receipt": secrets.token_hex(32)}))
        assert (await a.result())["phase"] == "failed"
        assert s.adapter.move_session.await_count == 2


async def test_hidden_during_wait_discards_trust_edit(setup, tabs):
    s = setup
    a, _ = tabs
    await Project.objects.filter(pk=s.dst.pk).aupdate(trust=False)
    s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN)
    await a.send("start", "op", after_turn=True, preview_id=await a.preview(s.dst.pk),
                 edit={"trusted": True}, receipt=secrets.token_hex(32))
    await a.result("waiting")
    await Session.objects.filter(pk=s.sid).aupdate(hidden=True)
    s.live[0].state = AgentState.USER_TURN
    gate.state_changed(s.sid)
    await asyncio.gather(*(op.task for op in moves._operations.values()))
    await s.dst.arefresh_from_db()
    assert s.dst.trust is False
    s.adapter.move_session.assert_not_awaited()
    assert (await a.result())["code"] == "session_not_found"


async def test_rejected_competing_request_has_no_recovery_claim(setup, tabs):
    s = setup
    a, b = tabs
    s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN)
    await a.send("start", "owner", after_turn=True, preview_id=await a.preview(s.dst.pk), receipt=secrets.token_hex(32))
    await a.result("waiting")
    rejected = secrets.token_hex(32)
    await b.send("start", "other", after_turn=True, preview_id=await b.preview(s.dst.pk), receipt=rejected)
    assert (await b.result())["code"] == "move_busy"
    await b.send("status", "other", destination_id=s.dst.pk, receipt=rejected)
    assert (await b.result())["phase"] == "failed"


async def test_subscribed_and_rejected_sockets_have_no_move_protocol(setup, settings):
    sender = secrets.token_hex(16)
    full = Browser()
    await full.ws.connect()
    await full.ws.receive_json({"type": "resume_browser_sends", "sender": sender})
    assert (await full.frames.get())["type"] == "browser_sends_resumed"
    await full.ws.disconnect(1000)
    tab = Browser()
    tab.ws.scope["query_string"] = b"subscribe=session_move_result"
    await tab.ws.connect()
    await tab.send("targets", "op")
    await tab.ws.receive_json({"type": "resume_browser_sends", "sender": sender})
    assert tab.frames.empty()
    await tab.ws.disconnect(1000)
    tab = Browser()
    settings.TWICC_PASSWORD_HASH = "test-password-fingerprint"
    tab.ws.scope["client"] = ("198.51.100.10", 1234)
    await tab.ws.connect()
    assert (await tab.frames.get())["type"] == "auth_failure"
    await tab.send("targets", "op")
    await tab.ws.receive_json({"type": "resume_browser_sends", "sender": sender})
    assert tab.frames.empty()


async def test_shared_send_status_is_read_only_and_requires_a_visible_session(setup, tabs):
    a, b = tabs
    sid = setup.sid
    move = gate.reserve(sid, "move", destination_project_id=setup.dst.pk)
    ticket = gate.new_ticket(sid, "browser", "original-input")
    ticket.browser_sender = secrets.token_hex(16)
    reconnect = ticket.reconnected_reply = AsyncMock()
    async def lookup(request):
        await b.send("check_send", request, send_id="original-input")
        return await b.result()
    try:
        assert (await lookup("pending"))["send_state"] == "pending"
        await gate.finish(move, "failed")
        assert (await lookup("held"))["send_state"] == "held"
        assert ticket.reconnected_reply is reconnect and ticket.retained
        await b.send("check_send", "invalid-edit", send_id=ticket.request_id, edit={"trusted": True})
        assert (await b.result())["code"] == "invalid_move"
        gate.remember_recovered_ack(sid, ticket.request_id, "browser", sender=ticket.browser_sender)
        assert (await lookup("ack"))["send_state"] == "accepted"
        await Session.objects.filter(pk=sid).aupdate(hidden=True)
        assert "send_state" not in await lookup("hidden")
        assert a.frames.empty()
    finally:
        gate._sessions.pop(sid, None)
        gate._browser_acks.pop((sid, ticket.request_id), None)


async def test_policy_recovery_needs_new_explicit_confirmation(setup, tabs):
    s = setup
    a, b = tabs
    await Session.objects.filter(pk=s.sid).aupdate(provider="codex")
    s.live[0] = SimpleNamespace(state=AgentState.USER_TURN, project_id=s.src.pk, _untrusted=False)
    s.adapter.move_session.return_value = ProviderMoveResult("uncertain")
    proof = secrets.token_hex(32)
    await a.send("start", "op", preview_id=await a.preview(s.dst.pk), receipt=proof, after_turn=False)
    await asyncio.gather(*(op.task for op in moves._operations.values()))
    await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    s.adapter.locate_session.return_value = "destination"
    await b.send("status", "op", destination_id=s.dst.pk, receipt=proof)
    status = await b.result()
    assert status["can_reconcile"]
    s.adapter.reconcile_live_policy.assert_not_awaited()
    retry = {"destination_id": s.dst.pk, "after_turn": False, "receipt": secrets.token_hex(32)}
    await b.send("reconcile", "retry", **retry)
    assert (await b.result())["phase"] == "failed"
    await b.send("reconcile", "retry", **retry, confirm_policy=True, reconciliation_id="invalid")
    assert (await b.result())["phase"] == "failed"
    await b.send("reconcile", "retry", **retry, confirm_policy=True, reconciliation_id=status["reconciliation_id"])
    await b.result("succeeded")
    assert s.adapter.reconcile_live_policy.await_count == 1
    assert s.adapter.move_session.await_count == 1


async def test_selection_change_while_native_challenge_is_pending(setup, tabs, tmp_path):
    s = setup
    a, _ = tabs
    entered, finish = asyncio.Event(), asyncio.Event()

    async def control(*args, **kwargs):
        entered.set()
        await finish.wait()
        return ProviderMoveResult("needs_trust", s.dst.directory, "/wider/root")

    s.adapter.move_session.side_effect = control
    await a.send("start", "op", preview_id=await a.preview(s.dst.pk), receipt=secrets.token_hex(32), after_turn=False)
    await asyncio.wait_for(entered.wait(), 2)
    third = await sync_to_async(project)(tmp_path / "third")
    await a.preview(third.pk)
    await a.preview(s.dst.pk)
    finish.set()
    assert "challenge_id" not in await a.result("needs_trust")


async def test_release_held_ticket_at_confirmed_project(setup, tabs):
    s = setup
    a, b = tabs
    s.live[0] = SimpleNamespace(state=AgentState.ASSISTANT_TURN)
    s.adapter.move_session.return_value = ProviderMoveResult("failed")
    await a.send("start", "op", preview_id=await a.preview(s.dst.pk), receipt=secrets.token_hex(32), after_turn=True)
    await a.result("waiting")

    async def message():
        async with gate.send_admission(s.sid, request_id="msg", origin="browser"):
            return await moves._row_project(s.sid)

    delivery = asyncio.create_task(message())
    assert (await a.result("waiting"))["queued_count"] == 1
    s.live[0].state = AgentState.USER_TURN
    gate.state_changed(s.sid)
    held = (await a.result("failed"))["held_sends"]
    assert len(held) == 1 and held[0]["request_id"] == "msg"
    await b.send("targets", "lookup")
    assert (await b.result())["held_sends"] == held
    await b.send("release_send", "release", ticket_id=held[0]["ticket_id"], project_id=s.dst.pk)
    assert (await b.result())["code"] == "move_changed"
    assert not delivery.done()
    await b.send("release_send", "release", ticket_id=held[0]["ticket_id"], project_id=s.src.pk)
    assert (await b.result())["phase"] == "released"
    assert await delivery == s.src.pk


async def test_receipt_is_bound_after_reservation_before_provider_control(setup, tabs, monkeypatch):
    import threading
    from twicc.core.services import session_move_socket

    s = setup
    a, b = tabs
    registering, finish = threading.Event(), threading.Event()
    real = session_move_socket._receipt

    def blocked(request, binding=None, **options):
        if binding:
            registering.set()
            assert finish.wait(3)
        return real(request, binding, **options)

    monkeypatch.setattr(session_move_socket, "_receipt", blocked)
    s.adapter.move_session.return_value = ProviderMoveResult("failed")
    proof = secrets.token_hex(32)
    token = await a.preview(s.dst.pk)
    start = asyncio.create_task(a.send("start", "op", preview_id=token, after_turn=False, receipt=proof))
    try:
        assert await asyncio.to_thread(registering.wait, 2)
        assert gate.is_move_destination(s.sid, s.dst.pk)
        status = asyncio.create_task(b.send("status", "op", destination_id=s.dst.pk, receipt=proof))
        await asyncio.sleep(0.03)
        assert not status.done()
        s.adapter.move_session.assert_not_awaited()
    finally:
        finish.set()
        await start
    await status
    assert (await b.result())["phase"] in ("waiting", "moving", "failed")


async def test_cached_result_expiry_never_reuses_operation_id(setup, tabs):
    s = setup
    a, _ = tabs
    proof = secrets.token_hex(32)
    s.adapter.move_session.return_value = ProviderMoveResult("failed")
    await a.send("start", "op", preview_id=await a.preview(s.dst.pk), receipt=proof, after_turn=False)
    await a.result("failed")
    moves._operations.clear()
    await a.send("start", "op", preview_id=await a.preview(s.dst.pk), receipt=secrets.token_hex(32), after_turn=False)
    assert (await a.result())["code"] == "invalid_move"
    await a.send("status", "op", destination_id=s.dst.pk, receipt=proof)
    assert (await a.result())["phase"] == "changed"
    assert s.adapter.move_session.await_count == 1


@pytest.mark.parametrize("stop", ["cancel", "disconnect"])
async def test_duplicate_start_before_slow_receipt_write_finishes(setup, tabs, monkeypatch, stop):
    import threading
    from twicc.core.services import session_move_socket

    s = setup
    a, b = tabs
    registering, finish = threading.Event(), threading.Event()
    real = session_move_socket._receipt

    def blocked(request, binding=None):
        if binding:
            registering.set()
            assert finish.wait(3)
        return real(request, binding)

    monkeypatch.setattr(session_move_socket, "_receipt", blocked)
    token = await a.preview(s.dst.pk)
    proof = secrets.token_hex(32)
    fields = {"preview_id": token, "after_turn": False, "receipt": proof}
    start = asyncio.create_task(a.send("start", "op", **fields))
    try:
        assert await asyncio.to_thread(registering.wait, 2)
        await asyncio.wait_for(asyncio.shield(start), 0.5)
        await a.result("waiting")
        async with asyncio.timeout(0.5):
            await a.send("start", "op", **fields)
            assert (await a.result())["phase"] == "waiting"
            await a.send("start", "op", **(fields | {"receipt": secrets.token_hex(32)}))
            assert (await a.result())["code"] == "invalid_move"
            await a.send("status", "op", destination_id=s.dst.pk, receipt=proof)
            assert (await a.result())["phase"] == "waiting"
            if stop == "cancel":
                await a.send("cancel", "op")
            else:
                await a.ws.disconnect(1000)
    finally:
        finish.set()
        await start
    await asyncio.gather(*(op.task for op in moves._operations.values()))
    await b.send("status", "op", destination_id=s.dst.pk, receipt=proof)
    assert (await b.result())["phase"] == "cancelled"
    s.adapter.move_session.assert_not_awaited()


async def test_expired_preview_and_challenge_cannot_write(setup, tabs, monkeypatch):
    from twicc.core.services import session_move_socket

    s = setup
    a, _ = tabs
    # A credential takes the lifetime in force when it is issued. Only the two that
    # expire get a short one: no other step of the exchange races a deadline.
    lifetime = partial(monkeypatch.setattr, session_move_socket, "CREDENTIAL_SECONDS")
    lifetime(0.01)
    token = await a.preview(s.dst.pk)
    await asyncio.sleep(0.02)
    await a.send("start", "expired", preview_id=token, after_turn=False, receipt=secrets.token_hex(32))
    assert (await a.result())["code"] == "invalid_move"
    s.adapter.move_session.return_value = ProviderMoveResult("needs_trust", s.dst.directory, "/wider/root")
    lifetime(600)
    token = await a.preview(s.dst.pk)
    lifetime(0.01)
    await a.send("start", "op", preview_id=token, after_turn=False, receipt=secrets.token_hex(32))
    challenge = (await a.result("needs_trust"))["challenge_id"]
    lifetime(600)
    await asyncio.sleep(0.02)
    await a.send("start", "retry", preview_id=await a.preview(s.dst.pk), challenge_id=challenge,
                 after_turn=False, receipt=secrets.token_hex(32))
    assert (await a.result())["code"] == "invalid_challenge"
    assert s.adapter.move_session.await_count == 1


async def test_long_codex_project_id_round_trip(setup, tabs, tmp_path):
    s = setup
    a, b = tabs
    await Session.objects.filter(pk=s.sid).aupdate(provider="codex")
    parent = tmp_path / ("directory" * 16)
    parent.mkdir()
    target = await sync_to_async(project)(parent / ("subdirectory" * 12), trust=True, trust_imported=True)
    assert len(target.pk) > 255
    await a.send("targets", "targets")
    assert target.pk in (await a.result())["target_ids"]
    await a.send("preview", "lookup", destination_id=target.pk)
    preview = await a.result()
    assert preview["phase"] == "preview"
    proof = secrets.token_hex(32)

    async def apply(*args, **kwargs):
        await sync_to_async(session_rehome.rehome_session_sync)(s.sid, target.pk)
        return ProviderMoveResult("applied")

    s.adapter.move_session.side_effect = apply
    s.adapter.locate_session.return_value = "destination"
    await a.send("start", "op", preview_id=preview["preview_id"], receipt=proof, after_turn=False)
    assert (await a.result("succeeded"))["destination_id"] == target.pk
    moves._operations.clear()
    await b.send("status", "op", destination_id=target.pk, receipt=proof)
    assert (await b.result())["phase"] == "succeeded"
    assert s.adapter.move_session.await_count == 1


async def test_provider_busy_refreshes_preview_when_local_agent_is_idle(setup, tabs):
    s = setup
    a, _ = tabs
    s.live[0] = SimpleNamespace(state=AgentState.USER_TURN)
    s.adapter.move_session.return_value = ProviderMoveResult("busy")
    token = await a.preview(s.dst.pk)
    await a.send("start", "op", preview_id=token, receipt=secrets.token_hex(32), after_turn=False)
    changed = await a.result("changed")
    assert changed["code"] == "move_busy"
    assert changed["preview"]["preview_id"] != token
    assert changed["preview"]["busy"] is False


async def test_fresh_socket_can_confirm_only_current_codex_policy(setup, tabs):
    s = setup
    a, b = tabs
    await Session.objects.filter(pk=s.sid).aupdate(provider="codex")
    s.live[0] = SimpleNamespace(state=AgentState.USER_TURN, project_id=s.src.pk, _untrusted=False)
    s.adapter.move_session.return_value = ProviderMoveResult("uncertain")
    await a.send("start", "old", preview_id=await a.preview(s.dst.pk), receipt=secrets.token_hex(32), after_turn=False)
    await asyncio.gather(*(op.task for op in moves._operations.values()))
    await a.ws.disconnect(1000)
    await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    s.adapter.locate_session.return_value = "destination"
    await b.send("targets", "lookup")
    offer = await b.result()
    assert offer["phase"] == "awaiting_observation" and offer["can_reconcile"]
    assert offer["destination_id"] == s.dst.pk
    assert not ({"edit_saved", "source_id", "receipt", "challenge_id"} & offer.keys())
    s.adapter.reconcile_live_policy.assert_not_awaited()
    await b.send("cancel", "old")
    assert (await b.result())["phase"] == "failed"
    retry = {"reconciliation_id": offer["reconciliation_id"], "destination_id": s.dst.pk, "after_turn": False,
             "receipt": secrets.token_hex(32), "confirm_policy": True}
    await b.send("reconcile", "new", **retry, edit={"trusted": True})
    assert (await b.result())["phase"] == "failed"
    await b.send("reconcile", "new", **retry)
    await b.result("succeeded")
    assert s.adapter.reconcile_live_policy.await_count == 1
    assert s.adapter.move_session.await_count == 1


async def test_fresh_socket_checks_restored_cold_fence_without_old_operation(setup, tabs):
    from twicc.providers.claude_code.agent import move_recovery

    s = setup
    a, b = tabs
    s.adapter.move_session.return_value = ProviderMoveResult("applied")
    await a.send("start", "old", preview_id=await a.preview(s.dst.pk), receipt=secrets.token_hex(32), after_turn=False)
    await asyncio.gather(*(op.task for op in moves._operations.values()))
    await sync_to_async(session_rehome.rehome_session_sync)(s.sid, s.dst.pk)
    moves._operations.clear()
    gate._sessions.clear()
    await move_recovery.restore()
    assert gate.unconfirmed_destination(s.sid) == s.dst.pk
    s.adapter.locate_session.return_value = "destination"
    await b.send("targets", "lookup")
    targets = await b.result()
    assert targets["phase"] == "targets" and targets["source_id"] == s.dst.pk
    assert gate.unconfirmed_destination(s.sid) is None
    assert await move_recovery.read_move_target(s.sid, s.dst.pk) is None
    s.adapter.move_session.assert_awaited_once()


async def test_projectless_is_never_a_destination(setup, tabs):
    from twicc.projectless import PROJECTLESS_PROJECT_ID

    s = setup
    a, _ = tabs
    await a.send("targets", "targets")
    assert PROJECTLESS_PROJECT_ID not in (await a.result())["target_ids"]
    await a.send("preview", "lookup", destination_id=PROJECTLESS_PROJECT_ID)
    assert (await a.result())["code"] == "invalid_target"
    await a.send("reconcile", "retry", destination_id=PROJECTLESS_PROJECT_ID, after_turn=False,
                 receipt=secrets.token_hex(32), confirm_policy=True, reconciliation_id="any")
    assert (await a.result())["code"] == "invalid_target"
    assert not moves._operations
    s.adapter.move_session.assert_not_awaited()
    await a.send("copy_preview", "copy", destination_id=PROJECTLESS_PROJECT_ID, target=None)
    assert (await a.result())["code"] == "invalid_target"


# --- copy of the session folder (spec §4.5) ---

projectless = test_session_move_service.projectless
_write = test_session_move_service._write
_read = test_session_move_service._read


async def test_preview_reports_copy_available(setup, tabs, projectless):
    s = setup
    a, _ = tabs
    await a.send("preview", "lookup", destination_id=s.dst.pk)
    assert (await a.result("preview"))["copy"] == {"available": False}  # empty session folder
    _write(projectless.folder, "notes.md")
    await a.send("preview", "lookup", destination_id=s.dst.pk)
    assert (await a.result("preview"))["copy"] == {"available": True}
    # An ordinary source has no session folder.
    await Session.objects.filter(pk=s.sid).aupdate(project=s.src, projectless_folder=None, file_path="saved.jsonl")
    await a.send("preview", "lookup", destination_id=s.dst.pk)
    assert (await a.result("preview"))["copy"] == {"available": False}
    await a.send("copy_preview", "copy", destination_id=s.dst.pk, target=None)
    failure = await a.result()
    assert (failure["phase"], failure["code"]) == ("failed", "copy_not_available")
    assert failure["ui_message"]["key"] == "backend.sessionMove.nocopy"


async def test_copy_preview_frame(setup, tabs, projectless):
    s = setup
    a, _ = tabs
    _write(projectless.folder, "docs/new.md")
    _write(projectless.folder, "docs/both.md")
    _write(s.dst.directory, "sub/docs/both.md")
    token = await a.preview(s.dst.pk)

    await a.send("copy_preview", "copy", destination_id=s.dst.pk, target="sub")
    frame = await a.result()
    assert frame == {
        "type": "session_move_result", "request_id": "copy", "session_id": s.sid, "phase": "copy_preview",
        "destination_id": s.dst.pk, "target": "sub", "new_count": 1, "truncated": False,
        "entries": [{"path": "docs", "kind": "directory", "status": "new", "reason": None},
                    {"path": "docs/both.md", "kind": "file", "status": "conflict", "reason": None},
                    {"path": "docs/new.md", "kind": "file", "status": "new", "reason": None}],
    }
    await a.send("copy_preview", "copy", destination_id=s.dst.pk, target="../elsewhere")
    failure = await a.result()
    assert (failure["phase"], failure["code"]) == ("failed", "copy_target_outside")
    assert failure["ui_message"]["key"] == "backend.sessionMove.outside"
    for bad in ({"target": 3}, {"target": None, "extra": 1}, {}):
        await a.send("copy_preview", "copy", destination_id=s.dst.pk, **bad)
        if "target" in bad:
            assert (await a.result())["code"] == "invalid_move"
        else:
            # A missing target is the destination root.
            assert (await a.result())["phase"] == "copy_preview"
    # A copy preview never replaces the move selection.
    s.adapter.move_session.return_value = ProviderMoveResult("busy")
    await a.send("start", "op", preview_id=token, receipt=secrets.token_hex(32), after_turn=False)
    assert (await a.result("changed"))["code"] == "move_busy"


async def test_start_with_copy(setup, tabs, projectless):
    s = setup
    a, _ = tabs
    _write(projectless.folder, "docs/new.md", "new")
    _write(projectless.folder, "docs/both.md", "source")
    _write(projectless.folder, "docs/kept.md", "source")
    _write(s.dst.directory, "sub/docs/both.md", "destination")
    _write(s.dst.directory, "sub/docs/kept.md", "destination")
    s.adapter.move_session.return_value = ProviderMoveResult("busy")
    token = await a.preview(s.dst.pk)
    await a.send("start", "op", preview_id=token, receipt=secrets.token_hex(32), after_turn=False,
                 copy={"target": "sub", "overwrite": ["docs/both.md"]})
    frame = await a.result("changed")

    assert frame["copy_report"] == {
        "copied": ["docs/new.md"], "copied_count": 1, "overwritten": ["docs/both.md"], "overwritten_count": 1,
        "skipped": ["docs/kept.md"], "skipped_count": 1, "excluded": [], "excluded_count": 0,
    }
    assert _read(s.dst.directory, "sub/docs/both.md") == "source"
    assert _read(s.dst.directory, "sub/docs/kept.md") == "destination"
    s.adapter.move_session.assert_awaited_once()


@pytest.mark.parametrize("copy", [
    "sub", [], {"target": None}, {"overwrite": []}, {"target": 1, "overwrite": []},
    {"target": None, "overwrite": "docs/both.md"}, {"target": None, "overwrite": [1]},
    {"target": None, "overwrite": [], "all": True},
])
async def test_start_rejects_bad_copy_shape(setup, tabs, projectless, copy):
    s = setup
    a, _ = tabs
    _write(projectless.folder, "notes.md")
    token = await a.preview(s.dst.pk)
    await a.send("start", "op", preview_id=token, receipt=secrets.token_hex(32), after_turn=False, copy=copy)
    failure = await a.result()
    assert (failure["phase"], failure["code"]) == ("failed", "invalid_move")
    assert not moves._operations
    assert not os.path.exists(f"{s.dst.directory}/notes.md")
    s.adapter.move_session.assert_not_awaited()


async def test_snapshot_report_lists_and_counts(setup):
    from twicc.core.services.projectless_copy import CopyReport
    from twicc.core.services.session_move_socket import REPORT_LIST_LIMIT, MoveSocket

    s = setup
    copied = tuple(f"file-{index:03}.txt" for index in range(250))
    op = SimpleNamespace(phase="failed", settled=True, edit_saved=False, error="copy_failed",
                         preview=SimpleNamespace(target=SimpleNamespace(session_id=s.sid, destination_id=s.dst.pk)),
                         copy_report=CopyReport(copied, ("a",), (), ("link",), "[Errno 5] Input/output error"))
    body = MoveSocket(AsyncMock()).snapshot(op)

    assert REPORT_LIST_LIMIT == 200
    report = body["copy_report"]
    assert (report["copied"], report["copied_count"]) == (list(copied[:200]), 250)
    assert (report["overwritten"], report["overwritten_count"]) == (["a"], 1)
    assert (report["skipped"], report["skipped_count"], report["excluded"], report["excluded_count"]) == (
        [], 0, ["link"], 1)
    # The raw OS error text never reaches the frame: the message comes from the code.
    assert "Input/output" not in str(body)
    assert (body["code"], body["ui_message"]["key"]) == ("copy_failed", "backend.sessionMove.copy")
