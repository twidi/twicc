import asyncio
from types import SimpleNamespace

import pytest

from twicc.agent import session_move_gate as gate
from twicc.agent.send_lanes import send_lane, wait_for_send_barrier
from twicc.agent.states import AgentState


@pytest.fixture(autouse=True)
def isolated_native_journal(tmp_path, monkeypatch):
    from twicc.providers.claude_code.agent import move_recovery
    monkeypatch.setattr(move_recovery, "get_db_dir", lambda: tmp_path / "db")


@pytest.fixture
def live(monkeypatch):
    agent = SimpleNamespace(state=AgentState.USER_TURN)
    slot = [agent]
    monkeypatch.setattr(gate, "_live_agent", lambda _: slot[0])
    return slot


async def deliver(seen, project, name, **kwargs):
    async with gate.send_admission("s", origin=name, request_id=name, **kwargs):
        seen.append((name, project[0]))


@pytest.mark.asyncio
async def test_move_beats_queued_send(live):
    seen, project = [], ["source"]
    async with send_lane("s"):
        first = asyncio.create_task(deliver(seen, project, "ws1"))
        await asyncio.sleep(0)
        move = gate.reserve("s", "move")
        second = asyncio.create_task(deliver(seen, project, "ws2"))
        third = asyncio.create_task(deliver(seen, project, "drop"))
    assert await gate.wait_until_movable(move) is live[0]
    await asyncio.wait_for(wait_for_send_barrier("s"), 1)
    assert seen == []
    project[0] = "destination"
    await gate.finish(move, "success")
    await asyncio.gather(first, second, third)
    assert seen == [(name, "destination") for name in ("ws1", "ws2", "drop")]


@pytest.mark.asyncio
async def test_cancel_releases_fifo_in_source(live):
    seen, project = [], ["source"]
    move = gate.reserve("s", "move")
    tasks = [asyncio.create_task(deliver(seen, project, i)) for i in ("ws1", "drop")]
    await asyncio.sleep(0)
    assert gate.cancel_wait(move)
    await gate.finish(move, "cancelled")
    await asyncio.gather(*tasks)
    assert seen == [("ws1", "source"), ("drop", "source")]


@pytest.mark.asyncio
async def test_failure_is_recoverable_without_automatic_send(live, monkeypatch):
    seen, project = [], ["source"]
    move = gate.reserve("s", "move", destination_project_id="destination")
    task = asyncio.create_task(deliver(seen, project, "ws"))
    await asyncio.sleep(0)
    await gate.finish(move, "failed")
    await wait_for_send_barrier("s")
    ticket, = gate.held_sends("s")
    assert ticket["request_id"] == "ws"
    with pytest.raises(gate.GateError, match="move_send_retained"):
        await deliver(seen, project, "ws")
    assert seen == []
    retry = gate.reserve("s", "retry", destination_project_id="destination")
    assert await gate.wait_until_movable(retry) is live[0]
    project[0] = "destination"
    await gate.finish(retry, "success")
    await task
    assert seen == [("ws", "destination")]


@pytest.mark.asyncio
async def test_question_does_not_deadlock_move_cancel(live):
    live[0].state = AgentState.ASSISTANT_TURN
    move = gate.reserve("s", "move")
    waiting = asyncio.create_task(gate.wait_until_movable(move))
    await asyncio.sleep(0)
    await asyncio.wait_for(wait_for_send_barrier("s"), 1)
    assert gate.cancel_wait(move)
    with pytest.raises(gate.GateError, match="move_cancelled"):
        await asyncio.wait_for(waiting, 1)
    await gate.finish(move, "cancelled")


@pytest.mark.asyncio
@pytest.mark.parametrize("final", [None, SimpleNamespace(state=AgentState.USER_TURN)])
async def test_process_change_needs_confirmation(live, final):
    live[0].state = AgentState.STARTING
    move = gate.reserve("s", "move")
    waiting = asyncio.create_task(gate.wait_until_movable(move))
    await asyncio.sleep(0)
    live[0] = final
    gate.state_changed("s")
    with pytest.raises(gate.GateError, match="move_changed"):
        await asyncio.wait_for(waiting, 1)
    await gate.finish(move, "failed")


@pytest.mark.asyncio
async def test_send_here_checks_project_and_ticket(live, monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(gate, "_project", AsyncMock(return_value="source"))
    move = gate.reserve("s", "move", destination_project_id="destination")
    seen = []
    sends = [asyncio.create_task(deliver(seen, ["source"], name)) for name in ("first", "second")]
    await asyncio.sleep(0)
    await gate.finish(move, "failed")
    first, second = gate.held_sends("s")
    with pytest.raises(gate.GateError, match="move_changed"):
        await gate.send_here("s", second["ticket_id"], "other")
    await gate.send_here("s", second["ticket_id"], "source")
    await sends[1]
    assert seen == [("second", "source")]
    assert gate.held_sends("s") == [first]
    await gate.send_here("s", first["ticket_id"], "source")
    await sends[0]


@pytest.mark.asyncio
async def test_ref_heartbeat_and_soft_stop_barrier(live, monkeypatch):
    from twicc.core.services.attachments import lifecycle
    from twicc.core.services.attachments.types import AttachmentRef

    live[0].state = AgentState.ASSISTANT_TURN
    move = gate.reserve("s", "move")
    ref = AttachmentRef("bucket", "id")
    touches = []
    monkeypatch.setattr(lifecycle, "touch_refs", lambda refs, *, holder: touches.append((refs, holder)))
    seen = []
    send = asyncio.create_task(deliver(seen, ["source"], "browser", refs=(ref,)))
    async with asyncio.timeout(2):
        while not touches:
            await asyncio.sleep(0)
        await wait_for_send_barrier("s")
    assert touches[0] == ((ref,), lifecycle.HOLDER_SNAPSHOT)
    assert not seen
    gate.cancel_wait(move)
    await gate.finish(move, "cancelled")
    await send


@pytest.mark.asyncio
async def test_stopped_session_adopts_settings_restart_with_its_receipt(live, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from twicc.providers.claude_code.agent.manager import get_claude_code_agent_manager

    manager = get_claude_code_agent_manager()
    live[0] = None
    release = Mock()
    pending = {"text": "settings message", "completion_token": "token", "on_delivered": release}
    manager._pending_after_restart["s"] = pending
    called = AsyncMock(return_value=True)
    monkeypatch.setattr(manager, "_send_saved_content", called)
    move = gate.reserve("s", "move", destination_project_id="dest")
    assert await gate.wait_until_movable(move) is None
    assert "s" not in manager._pending_after_restart
    await gate.finish(move, "failed")
    assert gate.held_sends("s")[0]["request_id"] == "token"
    release.assert_not_called()
    move = gate.reserve("s", "retry", destination_project_id="dest")
    await gate.finish(move, "success")
    await asyncio.gather(*gate._native_tasks)
    called.assert_awaited_once_with("s", pending, "token")
    release.assert_called_once_with()


@pytest.mark.asyncio
async def test_move_shutdown_wakes_drop_and_preserves_attachment_for_retry(live):
    from twicc.core.services.send_message import send_message_from_drop_payload

    move = gate.reserve("s", "move")
    drop = asyncio.create_task(send_message_from_drop_payload({"session_id": "s", "text": "pending"}))
    await asyncio.sleep(0)
    await gate.finish(move, "failed")
    gate.shutdown()
    result = await drop
    assert not result.success and result.errors[0].code == "move_send_shutdown"
    assert not gate.held_sends("s")


@pytest.mark.asyncio
@pytest.mark.parametrize("consumed,expect_changed", [(True, False), (False, True)])
async def test_native_result_ownership(live, monkeypatch, consumed, expect_changed):
    from unittest.mock import AsyncMock

    from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
    from twicc.providers.claude_code.agent.move_boundary import MoveBoundary

    boundary = MoveBoundary()
    send_control = AsyncMock(return_value={"cancelled": False, "message_uuid": "delivery"})
    class Agent:
        capture_move_boundary = ClaudeCodeAgent.capture_move_boundary
        prepare_move_boundary = ClaudeCodeAgent.prepare_move_boundary
        verify_move_boundary = ClaudeCodeAgent.verify_move_boundary
        project_id = "source"
        _move_boundary = boundary
        _client = SimpleNamespace(_query=SimpleNamespace(_send_control_request=send_control))
        state = AgentState.ASSISTANT_TURN
        session_id = "s"
    live[0] = Agent()
    boundary.note("s", "delivery", "logical", {})
    move = gate.reserve("s", "move")
    waiting = asyncio.create_task(gate.wait_until_movable(move))
    async with asyncio.timeout(2):
        while not send_control.await_count:
            await asyncio.sleep(.001)
    send_control.assert_awaited_once()
    boundary.result(SimpleNamespace(user_message_uuids=["first", "delivery"] if consumed else ["first"]))
    # The second result may already have arrived by the time the move wakes.
    if not consumed:
        boundary.result(SimpleNamespace(user_message_uuids=["delivery"]))
    live[0].state = AgentState.USER_TURN
    gate.state_changed("s")
    if expect_changed:
        with pytest.raises(gate.GateError, match="move_changed"):
            await waiting
    else:
        assert await waiting is live[0]
    await gate.finish(move, "failed" if expect_changed else "success")
    assert gate.held_sends("s") == []


@pytest.mark.asyncio
async def test_native_wrong_ack_never_replays(live):
    from unittest.mock import AsyncMock

    from twicc.providers.claude_code.agent.move_boundary import MoveBoundary

    boundary = MoveBoundary()
    boundary.note("s", "original", "logical", {})
    move = gate.reserve("s", "move")
    move.boundary = dict(boundary.pending)
    agent = SimpleNamespace(project_id="source", _client=SimpleNamespace(_query=SimpleNamespace(
        _send_control_request=AsyncMock(return_value={"cancelled": True, "message_uuid": "other"}))))
    with pytest.raises(gate.GateError, match="move_changed"):
        await boundary.withdraw(agent, move)
    assert list(boundary.pending) == ["original"]
    await gate.finish(move, "failed")
    assert gate.held_sends("s")[0]["delivery_state"] == "uncertain"
    gate.shutdown()
    await asyncio.gather(*gate._native_tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_reservation_overtakes_unfinished_location_lookup(live):
    seen = []
    project = ["source"]
    lookup = asyncio.Event()
    entered = asyncio.Event()
    async def send():
        location = project[0]
        entered.set()
        await lookup.wait()
        gate.before_provider_admission("s")
        seen.append(location)

    task = asyncio.create_task(gate.dispatch("s", send, origin="drop"))
    await entered.wait()
    move = gate.reserve("s", "move")
    lookup.set()
    assert await gate.wait_until_movable(move) is live[0]
    assert not seen
    project[0] = "destination"
    await gate.finish(move, "success")
    await task
    assert seen == ["destination"]


@pytest.mark.asyncio
async def test_uncertain_empty_session_rejects_later_sends_until_reconciled(live, monkeypatch):
    from unittest.mock import AsyncMock
    from twicc.asgi import WSConsumer
    from twicc.core.services.send_message import send_message_from_drop_payload

    move = gate.reserve("s", "first", destination_project_id="destination")
    await gate.finish(move, "failed", location_known=False)
    from twicc.providers.claude_code.agent import move_recovery
    gate._sessions.clear()
    await move_recovery.restore()
    assert gate.unconfirmed_destination("s") == "destination"
    browser = WSConsumer()
    browser.send_json = AsyncMock()
    browser._send_message_in_lane = AsyncMock()
    await browser._run_send_message("s", {"request_id": "later"})
    assert browser.send_json.await_args.args[0]["code"] == "move_location_unconfirmed"
    browser._send_message_in_lane.assert_not_awaited()
    result = await send_message_from_drop_payload({"session_id": "s", "text": "later"})
    assert not result.success and result.errors[0].code == "move_location_unconfirmed"
    retry = gate.reserve("s", "wrong-proof", destination_project_id="destination")
    assert retry.reconciliation_required
    await gate.finish(retry, "success")
    retry = gate.reserve("s", "retry", destination_project_id="destination")
    assert retry.reconciliation_required
    monkeypatch.setattr(gate, "_project", AsyncMock(return_value="destination"))
    assert not await gate.confirm_location(retry, "destination", policy_confirmed=False)
    assert not await gate.confirm_location(retry, "source", policy_confirmed=True)
    assert await gate.confirm_location(retry, "destination", policy_confirmed=True)
    await gate.finish(retry, "success")
    await browser._run_send_message("s", {"request_id": "later"})
    browser._send_message_in_lane.assert_awaited_once()


@pytest.mark.asyncio
async def test_send_here_cannot_finish_a_stale_project_check(live, monkeypatch):
    seen = []
    project = ["source"]
    first = gate.reserve("s", "move", destination_project_id="destination")
    sending = asyncio.create_task(deliver(seen, project, "held"))
    await asyncio.sleep(0)
    await gate.finish(first, "failed")
    ticket, = gate.held_sends("s")
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def lookup(_):
        nonlocal calls
        calls += 1
        if calls == 2:
            started.set()
            await release.wait()
        return project[0]

    monkeypatch.setattr(gate, "_project", lookup)
    selected = asyncio.create_task(gate.send_here("s", ticket["ticket_id"], "source"))
    await started.wait()
    retry = gate.reserve("s", "retry", destination_project_id="destination")
    assert await gate.wait_until_movable(retry) is live[0]
    project[0] = "destination"
    await gate.finish(retry, "success")
    release.set()
    with pytest.raises(gate.GateError, match="move_changed"):
        await selected
    await sending
    assert seen == [("held", "destination")]


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/goal clear", "/goal replacement"])
async def test_websocket_goal_command_supersedes_pause_before_finish(live, command):
    from unittest.mock import AsyncMock
    from twicc.asgi import WSConsumer

    class GoalAgent:
        state = AgentState.ASSISTANT_TURN
        resume_move_goal = AsyncMock()
    agent = live[0] = GoalAgent()
    move = gate.reserve("s", "move")
    move.paused_goal = ("old",)
    ws = WSConsumer()
    ws._send_message_in_lane = AsyncMock()
    body = {"session_id": "s", "project_id": "here", "text": command, "request_id": "clear"}
    await ws._handle_send_message(body)
    await gate.finish(move, "success")
    await asyncio.sleep(.01)
    agent.resume_move_goal.assert_not_awaited()
    ws._send_message_in_lane.assert_awaited_once_with("s", body)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [False, RuntimeError("no provider")])
async def test_failed_native_replay_restores_payload_without_browser_snapshot(live, monkeypatch, failure):
    from pathlib import Path
    from unittest.mock import AsyncMock

    from twicc.core.services.attachments.types import AttachmentContent, AttachmentManifest, ManifestEntry, NativePart
    from twicc.providers.claude_code.agent import move_recovery
    from twicc.providers.claude_code.agent.manager import get_claude_code_agent_manager
    from twicc.providers.claude_code.agent.move_boundary import Delivery
    from twicc.request_origin import UI_ORIGIN, capture_origin

    content = AttachmentContent((NativePart("image", "image/png", b"private bytes"),), AttachmentManifest(
        "s", Path("/session-artifacts"), (ManifestEntry(1, "proof.png", "image", 1, 1, "native", None),)), "text")
    delivery = Delivery("original-uuid", "logical-token", 0, {"text": "text", "content": content},
                        UI_ORIGIN, "browser-request", "browser")
    move = gate.reserve("s", "move", destination_project_id="destination")
    record = await move_recovery.prepare(SimpleNamespace(project_id="source"), move, delivery)
    await record.set_phase("held")
    attempts = []
    async def send(session_id, kwargs, token):
        attempts.append((session_id, kwargs, token, capture_origin()))
        if len(attempts) <= 2:
            if failure is False:
                return False
            raise failure
        return True
    monkeypatch.setattr(get_claude_code_agent_manager(), "_send_saved_content", send)
    gate.retain_native("s", record.request, record.origin, record.send, recovery=record)
    await gate.finish(move, "success")
    async with asyncio.timeout(3):
        while not gate.held_sends("s"):
            await asyncio.sleep(.002)
    held, = gate.held_sends("s")
    assert held["delivery_state"] == "held" and held["request_id"] == "browser-request"
    gate.shutdown()
    await asyncio.gather(*gate._native_tasks, return_exceptions=True)
    gate._sessions.clear()
    await move_recovery.restore()
    assert gate.held_sends("s") == [held]
    assert len(attempts) == 1
    monkeypatch.setattr(gate, "_project", AsyncMock(return_value="destination"))
    monkeypatch.setattr(move_recovery.Record, "confirmed_project", AsyncMock(return_value=True))
    with pytest.raises(gate.GateError, match="move_send_retained"):
        await gate.send_here("s", held["ticket_id"], "destination")
    assert gate.held_sends("s") == [held]
    await gate.send_here("s", held["ticket_id"], "destination")
    await asyncio.gather(*gate._native_tasks)
    assert attempts[1] == attempts[0]
    assert attempts[1][1]["content"] == content and attempts[1][2:] == ("logical-token", UI_ORIGIN)
    assert not gate.held_sends("s")
    await move_recovery.restore()
    assert not gate.held_sends("s")


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [False, RuntimeError("SDK disconnected")])
async def test_ambiguous_native_handoff_only_reconciles_exact_uuid(live, monkeypatch, tmp_path, failure):
    import orjson
    from unittest.mock import AsyncMock
    from twicc.providers.claude_code.agent import move_recovery
    from twicc.providers.claude_code.agent.move_boundary import Delivery
    from twicc.request_origin import UI_ORIGIN

    live[0] = None
    move = gate.reserve("s", "move", destination_project_id="destination")
    record = await move_recovery.prepare(SimpleNamespace(project_id="source"), move, Delivery(
        "old", "logical", 0, {"text": "text"}, UI_ORIGIN, "r", "browser"))
    from twicc.providers.claude_code.agent.manager import get_claude_code_agent_manager
    async def send(*args):
        await record.set_phase("sending", "replacement-uuid")
        if failure is False:
            return False
        raise failure
    provider_send = AsyncMock(side_effect=send)
    monkeypatch.setattr(get_claude_code_agent_manager(), "_send_saved_content", provider_send)
    await record.set_phase("held")
    gate.retain_native(record.session, record.request, record.origin, record.send, recovery=record)
    await gate.finish(move, "success")
    async with asyncio.timeout(3):
        while not gate.held_sends("s"):
            await asyncio.sleep(.002)
    assert gate.held_sends("s")[0]["delivery_state"] == "uncertain"
    gate.shutdown()
    await asyncio.gather(*gate._native_tasks, return_exceptions=True)
    gate._sessions.clear()
    await move_recovery.restore()
    monkeypatch.setattr(move_recovery, "claude_projects_dir", lambda: tmp_path)
    monkeypatch.setattr(gate, "_project", AsyncMock(return_value="destination"))
    monkeypatch.setattr(move_recovery.Record, "confirmed_project", AsyncMock(return_value=True))
    (tmp_path / "destination").mkdir()
    file = tmp_path / "destination/s.jsonl"
    file.write_bytes(orjson.dumps({"type": "user", "uuid": "old", "sessionId": "s"}) + b"\n")
    with pytest.raises(gate.GateError, match="move_send_uncertain"):
        await gate.send_here("s", record.ticket, "destination")
    with file.open("ab") as stream:
        stream.write(orjson.dumps({"type": "user", "uuid": "replacement-uuid", "sessionId": "s"}) + b"\n")
    await gate.send_here("s", record.ticket, "destination")
    await asyncio.gather(*gate._native_tasks)
    assert not gate.held_sends("s")
    assert gate.browser_acknowledged("s", "r")
    provider_send.assert_awaited_once()
