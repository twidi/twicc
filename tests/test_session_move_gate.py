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
async def test_settings_recheck_waits_for_confirmed_location_without_a_send(live, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    move = gate.reserve("s", "move", destination_project_id="destination")
    recheck = Mock()
    with gate.maintenance_admission("s", when_ready=recheck) as admitted:
        assert not admitted
    await gate.finish(move, "failed", location_known=False)
    assert gate.held_sends("s") == []
    recheck.assert_not_called()

    # A later idle notification reads the same live settings when the location is confirmed.
    latest = Mock()
    with gate.maintenance_admission("s", when_ready=latest) as admitted:
        assert not admitted
    retry = gate.reserve("s", "retry", destination_project_id="destination")
    monkeypatch.setattr(gate, "_project", AsyncMock(return_value="destination"))
    assert await gate.confirm_location(retry, "destination", policy_confirmed=True)
    latest.assert_not_called()
    await gate.finish(retry, "success")
    latest.assert_called_once()
    shutdown, = latest.call_args.args
    assert not shutdown.is_set()
    recheck.assert_not_called()


@pytest.mark.asyncio
async def test_shutdown_discards_deferred_settings_recheck(live):
    from unittest.mock import Mock

    move = gate.reserve("s", "move")
    recheck = Mock()
    with gate.maintenance_admission("s", when_ready=recheck) as admitted:
        assert not admitted
    gate.shutdown()
    await gate.finish(move, "cancelled")
    recheck.assert_not_called()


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
    await browser._run_send_message("s", {"request_id": "later"}, ())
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
    await browser._run_send_message("s", {"request_id": "later"}, ())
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
    ws._send_message_in_lane.assert_awaited_once_with("s", body, ())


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


@pytest.mark.asyncio
@pytest.mark.parametrize("timing", ["before_reserve", "during_goal_read"])
async def test_goal_clear_fences_native_reactivation_at_command_admission(live, timing):
    from unittest.mock import AsyncMock, Mock
    from twicc.asgi import WSConsumer
    from twicc.providers.codex.agent.agent import CodexAgent, ThreadGoalStatus

    goal = SimpleNamespace(status=ThreadGoalStatus.paused, created_at=1, objective="old", token_budget=42)
    reading, release_read = asyncio.Event(), asyncio.Event()
    async def read_goal():
        reading.set()
        await release_read.wait()
        return goal

    class GoalAgent:
        resume_move_goal = CodexAgent.resume_move_goal

    agent = live[0] = GoalAgent()
    agent._goal_change_lock = asyncio.Lock()
    agent._goal_revision = 0
    agent._thread = SimpleNamespace(goal_get=read_goal, set_automatic_goal_status=AsyncMock())
    agent._goal_monitor = SimpleNamespace(command_done=asyncio.Event())
    agent._turn_task = SimpleNamespace(done=lambda: False)
    agent._set_state = Mock()
    agent._notify_state_change = AsyncMock()
    ws = WSConsumer()
    body = {"session_id": "s", "project_id": "source", "text": "/goal clear", "request_id": "clear"}
    ws._send_message_in_lane = AsyncMock()
    async with send_lane("s"):
        if timing == "before_reserve":
            await ws._handle_send_message(body)
            await asyncio.sleep(0)
        move = gate.reserve("s", "move")
        move.paused_goal = (0, goal)
        finish = asyncio.create_task(gate.finish(move, "success"))
        if timing == "during_goal_read":
            await asyncio.wait_for(reading.wait(), 1)
            await ws._handle_send_message(body)
        release_read.set()
        await finish
    await wait_for_send_barrier("s")
    agent._thread.set_automatic_goal_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_fence_write_failure_releases_reservation_and_allows_reconciliation(live, monkeypatch):
    import sqlite3
    from unittest.mock import AsyncMock
    from twicc.providers.claude_code.agent import move_recovery

    move = gate.reserve("s", "move", destination_project_id="destination")
    retained = asyncio.create_task(deliver([], ["destination"], "first"))
    await asyncio.sleep(0)
    with monkeypatch.context() as failing:
        failing.setattr(move_recovery, "save_location_fence",
                        AsyncMock(side_effect=sqlite3.OperationalError("disk full")))
        with pytest.raises(gate.GateError, match="move_recovery_unavailable"):
            await gate.finish(move, "failed", location_known=False)
    assert gate.unconfirmed_destination("s") == "destination"
    assert len(gate.held_sends("s")) == 1
    with pytest.raises(gate.GateError, match="move_location_unconfirmed"):
        gate.new_ticket("s", "browser")
    retry = gate.reserve("s", "retry", destination_project_id="destination")
    monkeypatch.setattr(gate, "_project", AsyncMock(return_value="destination"))
    assert retry.reconciliation_required
    assert await gate.confirm_location(retry, "destination", policy_confirmed=True)
    await gate.finish(retry, "success")
    await asyncio.wait_for(retained, 1)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("exact_turn", [False, True])
@pytest.mark.parametrize("recovery_path", ["restart", "explicit", "ack_before_bind"])
def test_restart_after_native_receipt_before_logical_bind(live, tmp_path, monkeypatch, exact_turn, recovery_path):
    import time
    from uuid import uuid4
    from unittest.mock import AsyncMock, Mock
    import orjson
    from django.utils import timezone
    from twicc.cli import _wait_reply
    from twicc.core.models import LogicalTurn, LogicalTurnInput, Project, Session
    from twicc.providers.claude_code.agent import move_recovery
    from twicc.providers.claude_code.agent.manager import get_claude_code_agent_manager
    from twicc.providers.claude_code.agent.move_boundary import Delivery
    from twicc.request_origin import UI_ORIGIN

    source = Project.objects.create(id="source", directory=str(tmp_path))
    sid, token = str(uuid4()), str(uuid4())
    session = Session.objects.create(id=sid, project=source, provider="claude_code", storage_incarnation=str(uuid4()))
    def turn(position, ref):
        return LogicalTurn.objects.create(id=uuid4(), run_id=uuid4(), ordinal=1, session_id=sid, position=position,
            provider="claude_code", first_ref=ref, source_floor=0, storage_incarnation=session.storage_incarnation,
            history_epoch=session.history_epoch, opened_at=timezone.now(), closed_at=timezone.now(), outcome="ended")
    original = turn(1, None)
    destination = turn(2, {"kind": "claude_uuid", "native_id": "replacement", "turn_id": None} if exact_turn else None)
    row = LogicalTurnInput.objects.create(id=token, turn=original, admission_cursor=17, status="pending")
    transcript = tmp_path / "source" / (sid + ".jsonl")
    transcript.parent.mkdir()
    transcript.write_bytes(orjson.dumps({"type": "user", "uuid": "replacement", "sessionId": sid}) + b"\n")
    monkeypatch.setattr(move_recovery, "claude_projects_dir", lambda: tmp_path)
    manager = get_claude_code_agent_manager()
    send = AsyncMock(return_value=True)
    monkeypatch.setattr(manager, "_send_saved_content", send)
    async def crash():
        monkeypatch.setattr("twicc.providers.db_writer._db_write_lock", asyncio.Lock())
        monkeypatch.setattr("twicc.providers.db_writer._db_writer_stop_event", asyncio.Event())
        reservation = gate.reserve(sid, "move", destination_project_id="destination")
        agent = SimpleNamespace(project_id="source", _completion_persist_callback=Mock(),
                                _completion_inputs={token: SimpleNamespace(turn_id=original.id, admission_cursor=17)})
        delivery = Delivery("original", token, 0, {"text": "once"}, UI_ORIGIN, "request", "drop")
        record = await move_recovery.prepare(agent, reservation, delivery)
        if recovery_path == "ack_before_bind":
            async def accept(*_):
                await record.set_phase("sending", "replacement")
                return True
            send.side_effect = accept
            waiting = asyncio.Event()
            async def wait_receipt(_):
                waiting.set()
                await asyncio.Future()
            monkeypatch.setattr(manager, "wait_for_completion_input", wait_receipt)
            await record.set_phase("held")
            gate.retain_native(sid, record.request, record.origin, record.send, recovery=record)
            await gate.finish(reservation, "success")
            await asyncio.wait_for(waiting.wait(), 1)
            await asyncio.wait_for(wait_for_send_barrier(sid), 1)
            tasks = list(gate._native_tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            send.assert_awaited_once()
            send.reset_mock()
        else:
            await record.set_phase("sending", "replacement")
        gate._sessions.clear()
        if recovery_path == "explicit":
            await record.send()
        else:
            await move_recovery.restore()
    asyncio.run(crash())
    row.refresh_from_db()
    send.assert_not_awaited()
    assert not gate.held_sends(sid)
    assert row.admission_cursor == 17
    if exact_turn:
        assert row.status == "accepted" and row.turn_id == destination.id
    else:
        wait = _wait_reply._SessionWait(sid, 17, started=time.monotonic(), twicc_pid=None,
                                        want_text=True, wait_token=token)
        assert wait.step()["outcome"] == "wait_failed"


@pytest.mark.asyncio
async def test_goal_replacement_already_in_provider_admission_can_resume(live):
    from unittest.mock import AsyncMock

    class GoalAgent:
        resume_move_goal = AsyncMock()
    agent = live[0] = GoalAgent()
    entered, finish_command = asyncio.Event(), asyncio.Event()
    async def replace_goal():
        entered.set()
        await finish_command.wait()
    sent = asyncio.create_task(gate.dispatch("s", replace_goal, origin="browser", text="/goal replacement"))
    await entered.wait()
    move = gate.reserve("s", "move")
    finish_command.set()
    await sent
    move.paused_goal = ("replacement",)
    await gate.finish(move, "success")
    agent.resume_move_goal.assert_awaited_once()


@pytest.mark.asyncio
async def test_retained_browser_sends_notify_only_the_sender_before_chat(live, monkeypatch):
    from unittest.mock import AsyncMock
    from channels.generic.websocket import AsyncJsonWebsocketConsumer
    from twicc.asgi import WSConsumer
    from twicc.core.services import session_move_socket

    session = "two-tabs"
    owner, sender = WSConsumer(), WSConsumer()
    owner._move_socket = session_move_socket.MoveSocket(owner.send_json)
    monkeypatch.setattr(session_move_socket, "_visible", lambda _: SimpleNamespace(aexists=AsyncMock(return_value=True)))
    frames = {owner: [], sender: []}
    unblock_sender = asyncio.Event()

    async def write(socket, frame, close=False):
        if socket is sender and frame["type"] == "session_move_send_status":
            await unblock_sender.wait()
        frames[socket].append(frame)

    monkeypatch.setattr(AsyncJsonWebsocketConsumer, "send_json", write)
    monkeypatch.setattr(gate, "_project", AsyncMock(return_value="source"))
    delivered = []

    async def deliver_message(_, content, attachment_refs):
        delivered.append(content["request_id"])
        assert gate.browser_send_state(session, content["request_id"]) == "delivering"
        await sender.send_json({"type": "send_ack", "request_id": content["request_id"]})

    sender._send_message_in_lane = deliver_message

    def submit(request):
        body = {"session_id": session, "request_id": request, "text": "identical"}
        return asyncio.create_task(sender._run_send_message(session, body, ()))

    await submit("ordinary")
    assert frames[sender] == [{"type": "send_ack", "request_id": "ordinary"}]
    frames[sender].clear()
    move = gate.reserve(session, "move", destination_project_id="destination")
    tasks = [submit("one"), submit("two")]
    try:
        await gate.finish(move, "failed")
        # A third send arrives at the failed gate before the first release.
        tasks.append(submit("three"))
        held = gate.held_sends(session)
        await owner.receive_json({"type": "session_move_release_send", "session_id": session, "request_id": "release",
                                  "ticket_id": held[0]["ticket_id"], "project_id": "source"})
        assert frames[owner][0]["phase"] == "released"
        assert [t["request_id"] for t in frames[owner][0]["held_sends"]] == ["two", "three"]
        chat = {"type": "session_items_added", "session_id": session, "text": "identical"}
        await owner.send_json(chat)
        tasks.append(asyncio.create_task(sender.send_json(chat)))
        await asyncio.sleep(0)
        assert frames[sender] == [], "a slow sender must receive the guards before its chat and ACK"
        assert [f["type"] for f in frames[owner]] == ["session_move_result", "session_items_added"]
        unblock_sender.set()
        await asyncio.wait_for(asyncio.gather(tasks[0], tasks[-1]), 1)
        assert frames[sender][:3] == [
            {"type": "session_move_send_status", "session_id": session, "request_id": request,
             "code": "move_send_retained"} for request in ("one", "two", "three")
        ]
        assert chat in frames[sender][3:]
        assert delivered == ["ordinary", "one"]
        assert [t["request_id"] for t in gate.held_sends(session)] == ["two", "three"]
    finally:
        owner._move_socket.close()
        unblock_sender.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("reconnect", ["before_failure", "before_release", "after_release"])
async def test_sender_resumes_held_requests_and_exact_ack(live, monkeypatch, reconnect):
    from unittest.mock import AsyncMock
    from uuid import uuid4
    from channels.generic.websocket import AsyncJsonWebsocketConsumer
    from twicc.asgi import WSConsumer
    from twicc.core.services.session_move_socket import MoveSocket

    original, replacement, other = WSConsumer(), WSConsumer(), WSConsumer()
    for ws in (original, replacement, other):
        ws._move_socket = MoveSocket(ws.send_json)
    session, sender = str(uuid4()), uuid4().hex
    frames = {ws: [] for ws in (original, replacement, other)}
    closed = set()
    delivered = []

    async def write(ws, frame, close=False):
        if ws not in closed:
            frames[ws].append(frame)

    async def resume(ws, key):
        await ws.receive_json({"type": "resume_browser_sends", "sender": key})
        return frames[ws][-1]

    async def admit(_, content, attachment_refs):
        request = content["request_id"]
        delivered.append(request)
        gate.remember_browser_ack(session, request)
        await original.send_json({"type": "send_ack", "request_id": request, "session_id": session})

    monkeypatch.setattr(AsyncJsonWebsocketConsumer, "send_json", write)
    monkeypatch.setattr(gate, "_project", AsyncMock(return_value="source"))
    original._send_message_in_lane = admit
    assert (await resume(original, sender))["sends"] == []
    move = gate.reserve(session, "move", destination_project_id="destination")
    tasks = [asyncio.create_task(original._run_send_message(session, {"request_id": i, "text": "same"}, ()))
             for i in ("one", "two")]
    closed.add(original)
    try:
        if reconnect == "before_failure":
            before = await resume(replacement, sender)
            assert [(s["request_id"], s["state"]) for s in before["sends"]] == [("one", "pending"), ("two", "pending")]
        await gate.finish(move, "failed")
        first, second = gate.held_sends(session)
        assert (await resume(other, uuid4().hex))["sends"] == []
        if reconnect == "after_release":
            await gate.send_here(session, first["ticket_id"], "source")
            await tasks[0]
        if reconnect != "before_failure":
            result = await resume(replacement, sender)
            states = {s["request_id"]: s["state"] for s in result["sends"]}
            assert states == {"one": "accepted" if reconnect == "after_release" else "held", "two": "held"}
        if reconnect != "after_release":
            await gate.send_here(session, first["ticket_id"], "source")
            await tasks[0]
            assert frames[replacement][-1] == {"type": "send_ack", "session_id": session, "request_id": "one"}
        if reconnect == "before_failure":
            assert [f["request_id"] for f in frames[replacement] if f["type"] == "session_move_send_status"] == ["one", "two"]
        assert gate.held_sends(session) == [second]
        assert delivered == ["one"]
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_repeated_cancellation_joins_location_write_before_cleanup(live, monkeypatch):
    from threading import Event
    from twicc.providers.claude_code.agent import move_recovery

    reservation = gate.reserve("s", "move", destination_project_id="destination")
    loop = asyncio.get_running_loop()
    started, committed = asyncio.Event(), asyncio.Event()
    release = Event()
    order = []

    def worker():
        loop.call_soon_threadsafe(started.set)
        assert release.wait(timeout=3)
        order.append("commit")
        loop.call_soon_threadsafe(committed.set)

    async def write(target):
        await asyncio.to_thread(worker)

    async def move():
        try:
            await gate.arm_location_change(reservation, None)
        finally:
            order.append("cleanup")
            await gate.finish(reservation, "cancelled")

    monkeypatch.setattr(move_recovery, "begin_location_change", write)
    task = asyncio.create_task(move())
    try:
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(committed.wait(), 2)
    assert order == ["commit", "cleanup"]


@pytest.mark.asyncio
@pytest.mark.parametrize("applied", [True, False])
async def test_lost_goal_pause_reply_restores_only_an_applied_pause(live, applied):
    from unittest.mock import AsyncMock, Mock
    from twicc.providers.codex.agent.agent import CodexAgent, ThreadGoalStatus

    goal = SimpleNamespace(status=ThreadGoalStatus.active, created_at=1, objective="original", token_budget=42)
    requests = []

    async def set_status(status):
        requests.append(status)
        if status == "paused":
            if applied:
                goal.status = ThreadGoalStatus.paused
            raise TimeoutError
        goal.status = ThreadGoalStatus.active

    class GoalAgent:
        prepare_move_boundary = CodexAgent.prepare_move_boundary
        resume_move_goal = CodexAgent.resume_move_goal

    agent = live[0] = GoalAgent()
    agent.state = AgentState.ASSISTANT_TURN
    agent._goal_change_lock = asyncio.Lock()
    agent._goal_revision = 0
    agent._thread = SimpleNamespace(goal_get=AsyncMock(return_value=goal), set_automatic_goal_status=set_status)
    agent._goal_monitor = SimpleNamespace(command_done=asyncio.Event())
    agent._turn_task = SimpleNamespace(done=lambda: False)
    agent._set_state = Mock()
    agent._notify_state_change = AsyncMock()
    move = gate.reserve("s", "move")
    with pytest.raises(TimeoutError):
        await gate.wait_until_movable(move)
    await gate.finish(move, "failed")
    assert goal.status == ThreadGoalStatus.active
    assert requests == (["paused", "active"] if applied else ["paused"])
