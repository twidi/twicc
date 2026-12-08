"""Claude root ingress, native finals, and logical completion boundaries."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from claude_agent_sdk import (
    AssistantMessage, ClaudeSDKError, CLIConnectionError, ProcessError, ResultMessage, StreamEvent, SystemMessage,
    TextBlock, UserMessage,
)
from claude_agent_sdk.types import ToolResultBlock, ToolUseBlock

from tests.virtual_clock import VirtualClock
from twicc.agent.completion_types import NativeMessageRef
from twicc.agent.states import AgentState
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.helpers import AgentSettings


def make_agent():
    agent = ClaudeCodeAgent("completion-claude", "project", "/tmp", AgentSettings(),
                            AsyncMock(), AsyncMock(), AsyncMock())
    agent._broadcast_stream_event = AsyncMock()
    agent._broadcast_process_label = AsyncMock()
    agent._broadcast_process_tools = AsyncMock()
    return agent


def answer(identity="final", *, parent=None, message_id=None):
    return AssistantMessage(content=[TextBlock(text="answer")], model="claude-opus-5",
                            uuid=identity, message_id=message_id, stop_reason="end_turn",
                            parent_tool_use_id=parent)


def failed(identity, error, *, parent=None):
    message = answer(identity, parent=parent)
    message.error = error
    return message


def result(*, error=False, status=None):
    return ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1,
                         is_error=error, num_turns=1, session_id="completion-claude", api_error_status=status)


async def feed(agent, messages):
    class Client:
        async def receive_messages(self):
            for message in messages:
                yield message

    agent._client = Client()
    await agent._run_message_loop()


def finish(agent, now):
    ticket = agent.completion_controller.candidate()
    assert ticket is not None
    closed = agent.completion_controller.claim_due(ticket, now)
    assert closed is not None
    agent._set_state(AgentState.USER_TURN)
    return closed


def test_requesting_bridges_late_first_tokens(monkeypatch):
    async def scenario():
        agent = make_agent()
        transitions = []
        async def changed(_):
            state = agent.state.value
            if not transitions or transitions[-1] != state:
                transitions.append(state)
        agent._state_change_callback = changed
        clock = [0.0]
        loop = asyncio.get_running_loop()
        original = loop.time
        monkeypatch.setattr(loop, "time", lambda: clock[0])
        try:
            await feed(agent, [answer("intermediate"), result()])
            ticket = agent.completion_controller.candidate()
            assert agent.state == AgentState.ASSISTANT_TURN
            assert not agent._first_turn_done_event.is_set()
            assert not agent._first_user_turn_reached
            clock[0] = 0.02
            await feed(agent, [SystemMessage(subtype="status", data={"status": "requesting"})])
            assert agent.completion_controller.candidate() is None
            assert agent.completion_controller.claim_due(ticket, 2.0) is None
            clock[0] = 3.0
            await feed(agent, [StreamEvent(uuid="stream", session_id=agent.session_id,
                                          event={"type": "message_start"})])
            clock[0] = 4.0
            await feed(agent, [answer("conclusion"), result()])
            assert agent.completion_controller.candidate().deadline == 5.0
            closed = finish(agent, 5.0)
            await agent._notify_state_change()
            assert agent._first_turn_done_event.is_set()
            assert agent._first_user_turn_reached
            assert closed.final_refs == (NativeMessageRef("claude_uuid", "intermediate"),
                                         NativeMessageRef("claude_uuid", "conclusion"))
            assert transitions == ["assistant_turn", "user_turn"]
        finally:
            agent._cancel_completion_timer()
            monkeypatch.setattr(loop, "time", original)
    asyncio.run(scenario())


def test_root_ingress_invalidates_before_stream_broadcast_await():
    async def scenario():
        agent = make_agent()
        await feed(agent, [answer(), result()])
        before = agent.completion_controller.candidate()
        assert before is not None
        async def broadcast(_):
            assert agent.completion_controller.candidate() is None
        agent._broadcast_stream_event = broadcast
        await feed(agent, [StreamEvent(uuid="stream", session_id=agent.session_id, event={
            "type": "message_start", "message": {"type": "message", "role": "assistant", "id": "api"}}),
            StreamEvent(uuid="stream2", session_id=agent.session_id, event={
                "type": "content_block_start", "index": 0,
                "content_block": {"type": "text", "text": ""}})])
        assert agent.completion_controller.candidate() is None
        agent._cancel_completion_timer()
    asyncio.run(scenario())


@pytest.mark.parametrize("parent_first", [True, False])
def test_last_child_release_needs_no_second_parent_result(parent_first):
    async def scenario():
        agent = make_agent()
        started = SystemMessage(subtype="task_started", data={
            "task_id": "child", "task_type": "local_agent"})
        ended = SystemMessage(subtype="task_notification", data={
            "task_id": "child", "status": "completed"})
        await feed(agent, [answer(), started])
        if parent_first:
            await feed(agent, [result()])
            assert agent.completion_controller.candidate() is None
            await feed(agent, [ended])
        else:
            await feed(agent, [ended, result()])
        assert agent.state == AgentState.ASSISTANT_TURN
        assert agent.completion_controller.candidate() is not None
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_stream_consumed_assistant_still_captures_api_identity():
    async def scenario():
        agent = make_agent()
        await feed(agent, [StreamEvent(uuid="stream", session_id=agent.session_id, event={
            "type": "message_start", "message": {"type": "message", "role": "assistant", "id": "api"}}),
            StreamEvent(uuid="stream2", session_id=agent.session_id, event={
                "type": "content_block_start", "index": 0, "content_block": {"type": "text"}}),
            answer(None, message_id="api"), result()])
        assert agent.completion_controller.snapshot().final_refs == (NativeMessageRef("claude_message", "api"),)
        agent._cancel_completion_timer()
    asyncio.run(scenario())


@pytest.mark.parametrize("message", [
    SystemMessage(subtype="commands_changed", data={}),
    SystemMessage(subtype="hook_started", data={}),
    SystemMessage(subtype="status", data={"status": None, "permissionMode": "acceptEdits"}),
    UserMessage(content="<local-command-stdout>Set model to opus</local-command-stdout>"),
    answer("child-output", parent="tool-child"),
    StreamEvent(uuid="child-stream", session_id="completion-claude", event={"type": "message_start"},
                parent_tool_use_id="tool-child"),
])
def test_non_root_noise_does_not_open_interval(message):
    async def scenario():
        agent = make_agent()
        agent._set_state(AgentState.USER_TURN)
        await feed(agent, [message])
        assert agent.state == AgentState.USER_TURN
        assert agent.completion_controller.snapshot().ordinal == 0
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_send_blocks_candidate_before_prompt_build_await():
    async def scenario():
        agent = make_agent()
        await feed(agent, [answer(), result()])
        stale = agent.completion_controller.candidate()
        entered, release = asyncio.Event(), asyncio.Event()
        async def prompt(*args, **kwargs):
            entered.set()
            await release.wait()
            return "input"
        agent._build_query_prompt = prompt
        agent._client.query = AsyncMock()
        delivery = asyncio.create_task(agent.send("continue", completion_token="token", completion_cursor=41))
        await asyncio.wait_for(entered.wait(), 2)
        assert agent.completion_controller.candidate() is None
        assert agent.completion_controller.claim_due(stale, stale.deadline + 2) is None
        release.set()
        assert await delivery is True
        assert agent.completion_controller._inputs["token"] == "accepted"
        assert agent._completion_source_floor == 41
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_monitor_release_and_wakeup_expiry_restart_confirmation(monkeypatch):
    async def scenario():
        agent = make_agent()
        await feed(agent, [SystemMessage(subtype="task_started", data={
                               "task_id": "monitor", "task_type": "local_bash", "is_backgrounded": True}),
                           UserMessage(content="Monitor started (task monitor, timeout 600000ms).",
                                       tool_use_result={"taskId": "monitor"}), answer(), result()])
        assert agent.completion_controller.candidate() is None
        await feed(agent, [SystemMessage(subtype="task_notification", data={"task_id": "monitor"})])
        assert agent.completion_controller.candidate() is not None
        await feed(agent, [UserMessage(content="wakeup", tool_use_result={"scheduledFor": 2000000000000}), result()])
        assert agent.completion_controller.candidate() is None
        monkeypatch.setattr("twicc.providers.claude_code.agent.agent.time.time", lambda: 2000000001)
        agent._completion_wakeup_due()
        assert agent.completion_controller.candidate() is not None
        agent._cancel_completion_timer()
        if agent._wakeup_refresh_handle:
            agent._wakeup_refresh_handle.cancel()
    asyncio.run(scenario())


@pytest.mark.parametrize('parent', [None, 'tool-child'])
@pytest.mark.parametrize('structured_result', [None, {}, {'taskId': 'monitor'}])
def test_monitor_acknowledgement_keeps_two_shells_and_holds_completion(parent, structured_result):
    async def scenario():
        agent = make_agent()
        try:
            await feed(agent, [
                AssistantMessage(content=[
                    ToolUseBlock(id='tests-tool', name='Bash', input={'command': 'uv run pytest'}),
                    ToolUseBlock(id='wait-tool', name='Bash', input={'command': 'wait-for-tests'}),
                    ToolUseBlock(id='monitor-tool', name='Monitor', input={'command': 'watch-test-log'}),
                ], model='claude-opus-5', parent_tool_use_id=parent),
                *[SystemMessage(subtype='task_started', data={
                    'task_id': task_id, 'task_type': 'local_bash', 'tool_use_id': tool_id,
                    'is_backgrounded': True, 'owned_by_subagent': parent is not None,
                }) for task_id, tool_id in [('tests', 'tests-tool'), ('wait', 'wait-tool'), ('monitor', 'monitor-tool')]],
                UserMessage(content=[ToolResultBlock(tool_use_id='monitor-tool', content=(
                    'Monitor started (task monitor, expires in 30m unless the source ends first; '
                    'you get one notice at expiry). You will be notified on each event.'
                ))], parent_tool_use_id=parent, tool_use_result=structured_result),
                answer(), result(),
            ])
            assert agent._live_monitor_tasks == {'monitor'}
            assert {item['key']: item['command'] for item in agent.completion_shell_snapshot()} == {
                'tests': 'uv run pytest', 'wait': 'wait-for-tests'}
            work = agent.current_background_work()
            assert (work['shells'], work['monitors']) == (2, 1)
            notice = agent._shell_notice_snapshot()
            assert {shell.key for shell in notice.shells} == {'tests', 'wait'}
            assert not notice.idle
            assert agent.state == AgentState.ASSISTANT_TURN
            assert agent.completion_controller.candidate() is None

            await feed(agent, [SystemMessage(subtype='task_notification', data={
                'task_id': 'monitor', 'status': 'completed'})])
            assert agent._live_monitor_tasks == set()
            assert agent.completion_controller.candidate() is not None
            assert agent.current_background_work()['shells'] == 2
            assert agent._shell_notice_snapshot().idle
        finally:
            agent._cancel_completion_timer()
    asyncio.run(scenario())


@pytest.mark.parametrize('case', ['user-text', 'other-tool', 'other-task', 'error', 'quoted-output'])
def test_monitor_text_without_matching_successful_tool_result_keeps_shell(case):
    async def scenario():
        agent = make_agent()
        content = 'Monitor started (task shell, expires in 30m unless the source ends first).'
        tool_id = 'other-tool' if case == 'other-tool' else 'bash-tool'
        if case == 'other-task':
            content = content.replace('task shell,', 'task other,')
        elif case == 'quoted-output':
            content = 'Saved log:\n' + content
        acknowledgement = UserMessage(content=content if case == 'user-text' else [
            ToolResultBlock(tool_use_id=tool_id, content=content, is_error=case == 'error')])
        try:
            await feed(agent, [AssistantMessage(content=[
                ToolUseBlock(id='bash-tool', name='Bash', input={'command': 'uv run pytest'})
            ], model='claude-opus-5'), SystemMessage(subtype='task_started', data={
                'task_id': 'shell', 'task_type': 'local_bash', 'tool_use_id': 'bash-tool',
                'is_backgrounded': True,
            }), acknowledgement])
            assert agent._live_monitor_tasks == set()
            assert {item['key']: item['command'] for item in agent.completion_shell_snapshot()} == {
                'shell': 'uv run pytest'}
        finally:
            agent._cancel_completion_timer()
    asyncio.run(scenario())


@pytest.mark.parametrize("requesting", [False, True])
def test_stop_interrupts_only_an_open_sdk_turn_after_background_shell_started(requesting):
    async def scenario():
        agent = make_agent()
        messages = [
            answer(),
            SystemMessage(subtype="task_started", data={
                "task_id": "shell", "task_type": "local_bash", "is_backgrounded": True,
            }),
            result(),
        ]
        if requesting:
            messages.append(SystemMessage(subtype="status", data={"status": "requesting"}))

        calls = []

        class Client:
            async def receive_messages(self):
                for message in messages:
                    yield message

            async def interrupt(self):
                calls.append("interrupt")
                if requesting:
                    messages[:] = [result(error=True)]
                    await agent._run_message_loop()

            async def disconnect(self):
                calls.append("disconnect")

        agent._client = Client()
        try:
            await agent._run_message_loop()
            assert agent.state == AgentState.ASSISTANT_TURN
            assert agent.current_background_work()["shells"] == 1
            agent.mark_stopping()
            await asyncio.wait_for(agent.interrupt_or_kill("manual"), timeout=1)
            assert calls == (["interrupt", "disconnect"] if requesting else ["disconnect"])
            assert agent.state == AgentState.DEAD
            assert agent.kill_reason == "manual"
            assert agent.error is None
        finally:
            agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_soft_interrupt_records_ended_without_confirmation():
    async def scenario():
        agent = make_agent()
        await feed(agent, [answer()])
        agent._soft_interrupting = True
        await feed(agent, [result(error=True)])
        assert agent.state == AgentState.USER_TURN
        assert agent.completion_controller.snapshot().outcome == "ended"
        assert agent.completion_controller.candidate() is None
    asyncio.run(scenario())


@pytest.mark.parametrize("replacement", [False, True])
def test_manager_does_not_apply_stale_settings_after_base_publication(monkeypatch, replacement):
    from twicc.agent.base_manager import BaseAgentManager
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
    async def scenario():
        manager, agent = ClaudeCodeAgentManager(), make_agent()
        agent._completion_activity()
        agent._set_state(AgentState.USER_TURN)
        agent._old_runs_purged = True
        manager._agents[agent.session_id] = agent
        applied = []
        async def apply(_):
            applied.append("obsolete")
        manager._apply_pending_settings = apply
        async def publication(_, current):
            if replacement:
                manager._agents[current.session_id] = make_agent()
            else:
                current._completion_activity()
        monkeypatch.setattr(BaseAgentManager, "_on_state_change", publication)
        await manager._on_state_change(agent)
        assert applied == []
    asyncio.run(scenario())


def test_manager_admits_input_before_live_settings_await():
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
    async def scenario():
        manager, agent = ClaudeCodeAgentManager(), make_agent()
        agent._state_change_callback = AsyncMock()
        await feed(agent, [answer(), result()])
        stale = agent.completion_controller.candidate()
        entered, release = asyncio.Event(), asyncio.Event()
        async def permission(_):
            entered.set()
            await release.wait()
        agent.set_permission_mode = permission
        agent._build_query_prompt = AsyncMock(return_value="continue")
        agent._client.query = AsyncMock()
        manager._agents[agent.session_id] = agent
        task = asyncio.create_task(manager.send_to_session(
            agent.session_id, agent.project_id, agent.cwd, "continue",
            agent.agent_settings._replace(permission_mode="acceptEdits"),
            completion_token="manager-input", completion_cursor=62))
        await asyncio.wait_for(entered.wait(), 2)
        assert agent.completion_controller.candidate() is None
        assert agent.completion_controller.claim_due(stale, stale.deadline + 2) is None
        release.set()
        assert await task is True
        assert agent.completion_controller._inputs["manager-input"] == "accepted"
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_result_without_output_confirms_a_known_empty_answer():
    async def scenario():
        agent = make_agent()
        agent._open_main_turn()
        await feed(agent, [result()])
        ticket = agent.completion_controller.candidate()
        assert ticket is not None
        assert agent.completion_controller.claim_due(ticket, ticket.deadline).final_refs == ()
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_authentication_error_bypasses_a_matching_stream_branch(monkeypatch):
    from twicc.providers.claude_code import auth
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        monkeypatch.setattr(auth, "mark_unauthenticated_and_broadcast", AsyncMock())
        denied = answer("auth-error", message_id="api")
        denied.error = "authentication_failed"
        await feed(agent, [StreamEvent(uuid="stream", session_id=agent.session_id, event={
            "type": "message_start", "message": {"type": "message", "role": "assistant", "id": "api"}}),
            StreamEvent(uuid="stream2", session_id=agent.session_id, event={
                "type": "content_block_start", "index": 0, "content_block": {"type": "text"}}), denied])
        assert agent.state == AgentState.DEAD
        assert agent.completion_controller.snapshot().outcome == "provider_error"
        assert agent.completion_controller.candidate() is None
    asyncio.run(scenario())


def test_deferred_settings_restart_keeps_the_admission_token(monkeypatch):
    from twicc.providers.claude_code import cron_restart
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
    from twicc.request_origin import RequestOrigin, origin_scope
    async def scenario():
        manager, original = ClaudeCodeAgentManager(), make_agent()
        original._set_state(AgentState.USER_TURN)
        original._state_change_callback = AsyncMock()
        manager._agents[original.session_id] = original
        manager._session_has_crons = AsyncMock(return_value=True)
        manager._check_session_writable = AsyncMock(return_value=(original.project_id, original.cwd))
        manager._broadcast_agent_state = AsyncMock()
        original.interrupt_or_kill = AsyncMock()
        origin = RequestOrigin("agent", "cli", "sending-session")
        with origin_scope(origin):
            accepted = await manager.send_to_session(original.session_id, original.project_id, original.cwd, "continue",
                original.agent_settings._replace(effort="max"), completion_token="deferred", completion_cursor=81)
        assert accepted is False
        assert manager._pending_after_restart[original.session_id]["completion_token"] == "deferred"
        replacement = make_agent()
        replacement._set_state(AgentState.USER_TURN)
        replacement._build_query_prompt = AsyncMock(return_value="continue")
        replacement._state_change_callback = AsyncMock()
        replacement._client = type("Client", (), {"query": AsyncMock()})()
        manager._agents[original.session_id] = replacement
        monkeypatch.setattr(cron_restart, "restart_session_crons", AsyncMock())
        await manager._restart_crons_for_session(original.session_id)
        assert replacement.completion_controller._inputs["deferred"] == "accepted"
        assert replacement._completion_source_floor == 81
        assert replacement._timeline_input_origins["deferred"] == origin
    asyncio.run(scenario())


def test_held_result_does_not_signal_first_user_turn_but_death_unblocks():
    async def scenario():
        agent = make_agent()
        await feed(agent, [answer(), SystemMessage(subtype="task_started", data={
            "task_id": "child", "task_type": "local_agent"}), result()])
        assert not agent._first_turn_done_event.is_set()
        assert not agent._first_user_turn_reached
        await agent._transition_to_dead()
        assert agent._first_turn_done_event.is_set()
        assert not agent._first_user_turn_reached
    asyncio.run(scenario())


def test_reserved_sdk_uuids_link_inputs_without_user_echoes():
    from types import SimpleNamespace
    async def scenario():
        agent = make_agent()
        agent._set_state(AgentState.USER_TURN)
        agent._notify_state_change = AsyncMock()
        agent._reconcile_context = AsyncMock()
        sent = []
        async def query(stream):
            sent.extend([message async for message in stream])
        agent._client = SimpleNamespace(query=query)
        assert await agent.send("A", completion_token="exact-A")
        assert agent._timeline_process_refs(AgentState.ASSISTANT_TURN) == [NativeMessageRef("claude_uuid", "exact-A")._asdict()]
        agent._completion_observe_message(answer("answer-A"))
        assert await agent.send("B", completion_token="exact-B")
        agent._completion_observe_message(result())
        snapshot = agent.completion_controller.snapshot()
        assert [message["uuid"] for message in sent] == ["exact-A", "exact-B"]
        assert agent._timeline_refs_for_turn(snapshot, start=True) == [NativeMessageRef("claude_uuid", "exact-A")._asdict()]
        assert agent._timeline_refs_for_turn(snapshot) == [NativeMessageRef("claude_uuid", identity)._asdict()
                                                        for identity in ("exact-A", "answer-A", "exact-B")]
        agent._cancel_completion_timer()
    asyncio.run(scenario())


async def _blocked_sendable_agent():
    """A Claude agent ready to send, with the approve block (spec 2026-11-23, rule 1b) set."""
    from types import SimpleNamespace
    agent = make_agent()
    agent._set_state(AgentState.USER_TURN)
    agent._notify_state_change = AsyncMock()
    agent._reconcile_context = AsyncMock()

    async def query(stream):
        _ = [message async for message in stream]
    agent._client = SimpleNamespace(query=query)
    agent._approve_blocked = True
    return agent


def test_send_lifts_the_approve_block():
    async def scenario():
        agent = await _blocked_sendable_agent()
        assert await agent.send("A", completion_token="exact-A")
        assert agent._approve_blocked is False
        agent._cancel_completion_timer()
    asyncio.run(scenario())


@pytest.mark.parametrize("flag", ["shell_notice", "keep_approve_block"])
def test_an_internal_send_keeps_the_approve_block(flag):
    async def scenario():
        agent = await _blocked_sendable_agent()
        await agent.send("A", completion_token="exact-A", **{flag: True})
        assert agent._approve_blocked is True
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_internal_sdk_user_messages_do_not_become_turn_message_refs():
    from claude_agent_sdk import ToolResultBlock
    async def scenario():
        agent = make_agent()
        agent._completion_observe_message(UserMessage(uuid="tool-result", content=[
            ToolResultBlock(tool_use_id="tool", content="result"), TextBlock(text="loaded")]))
        agent._completion_observe_message(UserMessage(uuid="notification", content="wake up",
            origin={"kind": "task-notification"}))
        agent._completion_observe_message(UserMessage(uuid="child", content="child", parent_tool_use_id="tool"))
        assert agent._timeline_refs_for_turn(agent.completion_controller.snapshot()) == []
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_sdk_shell_notice_has_no_user_reference():
    from twicc.cli._drop_request.sender_header import SHELL_NOTICE_HEADER
    async def scenario():
        agent = make_agent()
        agent._completion_observe_message(UserMessage(uuid="notice", content=SHELL_NOTICE_HEADER + ': still running'))
        assert agent._timeline_refs_for_turn(agent.completion_controller.snapshot()) == []
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_explicit_sdk_final_is_retained_before_result_or_stop():
    async def scenario():
        agent = make_agent()
        agent._completion_observe_message(answer("explicit"))
        closed = agent.completion_controller.terminate("ended", asyncio.get_running_loop().time())
        assert agent._timeline_refs_for_turn(closed) == [NativeMessageRef("claude_uuid", "explicit")._asdict()]
        agent._cancel_completion_timer()
    asyncio.run(scenario())


# --- Stop categories (spec 2026-11-21 timeline speech error stops) -------------------------------


async def crash(agent, exc, *, returncode=None):
    class Crashing:
        async def receive_messages(self):
            yield answer()
            raise exc

    agent._client = Crashing()
    if returncode is not None:
        agent._client._transport = SimpleNamespace(_process=SimpleNamespace(returncode=returncode))
    await agent._run_message_loop()


def closed_stop_error(agent):
    snapshot = agent.completion_controller.snapshot()
    assert agent.state == AgentState.DEAD
    assert snapshot.outcome == "provider_error"
    return snapshot.stop_error


def test_an_api_error_result_records_the_category_of_the_last_root_assistant_error():
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        await feed(agent, [answer("a"), failed("e", "rate_limit"), result(error=True, status=429)])
        assert closed_stop_error(agent) == "limit"
    asyncio.run(scenario())


def test_the_status_rule_covers_an_unknown_error():
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        await feed(agent, [failed("e", "unknown"), result(error=True, status=529)])
        assert closed_stop_error(agent) == "unavailable"
    asyncio.run(scenario())


@pytest.mark.parametrize(("messages", "expected"), [
    ([failed("sub", "rate_limit", parent="tool-1"), answer("root"), result(error=True, status=None)], "provider"),
    ([failed("e", "billing_error"), answer("recovered"), result(error=True, status=401)], "auth"),
], ids=["sub-agent", "recovered"])
def test_a_sub_agent_or_recovered_error_never_supplies_the_category(messages, expected):
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        await feed(agent, messages)
        assert closed_stop_error(agent) == expected
    asyncio.run(scenario())


def test_an_authentication_failure_records_auth(monkeypatch):
    from twicc.providers.claude_code import auth
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        monkeypatch.setattr(auth, "mark_unauthenticated_and_broadcast", AsyncMock())
        await feed(agent, [answer("a"), failed("auth-error", "authentication_failed")])
        assert closed_stop_error(agent) == "auth"
    asyncio.run(scenario())


def _stopping(agent, stop):
    """A stop that owns the agent's death is in flight: a final reason, or a stop request."""
    if stop == "reason":
        agent.kill_reason = "manual"
    else:
        assert agent.mark_stopping()


def _assert_the_stop_owns_the_death(agent, stop):
    snapshot = agent.completion_controller.snapshot()
    assert agent.state == AgentState.DEAD
    assert agent.error is None
    assert agent.kill_reason == ("manual" if stop == "reason" else None)
    assert snapshot.outcome != "provider_error"
    assert snapshot.stop_error is None


@pytest.mark.parametrize("stop", ["reason", "request"])
def test_an_authentication_failure_during_a_stop_keeps_the_stop(monkeypatch, stop):
    """The stop owns the death: no ``auth_required`` reason, no auth stop note, no provider error."""
    from twicc.providers.claude_code import auth
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        monkeypatch.setattr(auth, "mark_unauthenticated_and_broadcast", AsyncMock())
        _stopping(agent, stop)
        await feed(agent, [answer("a"), failed("auth-error", "authentication_failed")])
        _assert_the_stop_owns_the_death(agent, stop)
    asyncio.run(scenario())


@pytest.mark.parametrize("stop", ["reason", "request"])
def test_an_api_error_result_during_a_stop_keeps_the_stop(stop):
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        _stopping(agent, stop)
        await feed(agent, [answer("a"), failed("e", "rate_limit"), result(error=True, status=429)])
        _assert_the_stop_owns_the_death(agent, stop)
    asyncio.run(scenario())


@pytest.mark.parametrize("exc", [
    ProcessError("Command failed", exit_code=-9), ProcessError("x", exit_code=-11), ProcessError("x", exit_code=-6),
    ProcessError("x", exit_code=1), RuntimeError("bug"), ClaudeSDKError("sdk"),
], ids=["sigkill", "sigsegv", "sigabrt", "exit-1", "bug", "sdk-error"])
def test_a_cli_crash_records_crash(exc):
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        await crash(agent, exc)
        assert closed_stop_error(agent) == "crash"
    asyncio.run(scenario())


@pytest.mark.parametrize("exit_code", [-15, -2, -1, 143, 130, 129, 0])
def test_a_cli_ended_by_a_stop_signal_records_no_stop_error(exit_code):
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        await crash(agent, ProcessError("x", exit_code=exit_code), returncode=exit_code)
        assert closed_stop_error(agent) is None
        assert agent.error is not None
    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["returncode-none", "no-returncode", "no-process"])
def test_an_exit_code_minus_one_without_a_sighup_returncode_is_a_crash(transport):
    """The SDK writes ``-1`` itself when ``process.wait()`` raises: only a ``-1`` returncode is a SIGHUP."""
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        agent._cli_process = {
            "returncode-none": lambda: SimpleNamespace(returncode=None),
            "no-returncode": lambda: SimpleNamespace(),
            "no-process": lambda: None,
        }[transport]
        await crash(agent, ProcessError("Command failed with exit code -1", exit_code=-1))
        assert closed_stop_error(agent) == "crash"
    asyncio.run(scenario())


def test_a_crash_after_the_backend_stop_flag_records_no_stop_error():
    from twicc.backend_stop import mark_backend_stop_requested
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        mark_backend_stop_requested()
        await crash(agent, RuntimeError("bug"))
        assert closed_stop_error(agent) is None
    asyncio.run(scenario())


class _Process:
    """A CLI process whose ``returncode`` becomes ``status`` on read number ``known_at``."""

    def __init__(self, status, known_at=1):
        self.status = status
        self.known_at = known_at
        self.reads = 0

    @property
    def returncode(self):
        self.reads += 1
        return self.status if self.reads >= self.known_at else None


def test_the_cli_exit_status_comes_from_the_error_or_the_process(monkeypatch):
    from twicc import backend_stop
    monkeypatch.setattr(backend_stop, "EXIT_STATUS_WAIT_SECONDS", 0.2)

    async def status_of(exc, process):
        agent = make_agent()
        agent._cli_process = process if callable(process) else (lambda: process)
        return await agent._cli_exit_status(exc)

    async def scenario():
        assert await status_of(ProcessError("x", exit_code=-15), Mock(side_effect=AssertionError)) == -15

        # ``-1`` is a SIGHUP only when the process says so; else the SDK wrote it after a failed ``wait()``.
        assert await status_of(ProcessError("x", exit_code=-1), SimpleNamespace(returncode=-1)) == -1
        assert await status_of(ProcessError("x", exit_code=-1), SimpleNamespace(returncode=None)) is None
        assert await status_of(ProcessError("x", exit_code=-1), None) is None

        process = _Process(-15, known_at=3)
        assert await status_of(CLIConnectionError("Failed to write to process stdin: broken pipe"), process) == -15
        assert process.reads == 3

        process = _Process(-15, known_at=3)
        assert await status_of(CLIConnectionError("Cannot write to terminated process (exit code: -15)"),
                               process) == -15
        assert process.reads == 3

        process = _Process(-15, known_at=3)
        assert await status_of(CLIConnectionError("Cannot write to process that exited with error: boom"),
                               process) == -15
        assert process.reads == 3

        # The patched timeout (0.2 s, polls every 0.05 s) ends the wait before the status arrives;
        # the 1 s default would have reached it.
        process = _Process(-15, known_at=15)
        assert await status_of(CLIConnectionError("Failed to write to process stdin: broken pipe"), process) is None
        assert 1 < process.reads < 15

        for exc in (CLIConnectionError("Failed to start Claude Code: boom"),
                    CLIConnectionError("Not connected. Call connect() first."), RuntimeError("bug")):
            process = _Process(None)
            assert await status_of(exc, process) is None
            assert process.reads == 1

        assert await status_of(RuntimeError("bug"), None) is None
    # Each poll and the timeout take their exact time on the virtual clock, and no real time.
    VirtualClock().run(scenario())


def test_the_exit_status_is_read_before_the_cli_is_shut_down():
    async def scenario():
        agent = make_agent()
        await feed(agent, [answer()])
        order = []
        agent._cli_exit_status = AsyncMock(side_effect=lambda exc: order.append("status") or None)
        agent._shutdown_sdk_client = AsyncMock(side_effect=lambda: order.append("shutdown"))
        await agent._handle_error("x", exc=RuntimeError())
        assert order == ["status", "shutdown"]
        assert closed_stop_error(agent) == "crash"
    asyncio.run(scenario())


def test_a_stop_requested_during_the_status_wait_keeps_its_kill_reason(caplog):
    async def scenario():
        agent = make_agent()
        await feed(agent, [answer("a")])
        agent._shutdown_sdk_client = AsyncMock()
        original = agent._transition_to_dead
        deaths = []

        async def counted():
            deaths.append(1)
            await original()

        agent._transition_to_dead = counted

        async def status(exc):
            agent.kill_reason = "manual"
            agent._stop_requested = True
            return -9

        agent._cli_exit_status = status
        await agent._handle_error("SDK error: x", exc=ProcessError("x", exit_code=-9))
        # One quiet death: the stop keeps its kill_reason, no error, no stop category.
        assert agent.state == AgentState.DEAD
        assert len(deaths) == 1
        assert agent.kill_reason == "manual"
        assert agent.error is None
        assert agent.completion_controller.snapshot().stop_error is None
        assert agent._completion_stop_error_note is None
        assert agent._first_turn_done_event.is_set()
        agent._shutdown_sdk_client.assert_awaited_once()
        assert not [record for record in caplog.records if record.levelname == "ERROR"]
    asyncio.run(scenario())


def test_a_kill_reason_set_during_the_status_wait_changes_nothing():
    async def scenario():
        agent = make_agent()
        await feed(agent, [answer("a")])
        agent._transition_to_dead = AsyncMock()
        agent._shutdown_sdk_client = AsyncMock()

        async def status(exc):
            agent.kill_reason = "apply-settings"
            return -9

        agent._cli_exit_status = status
        await agent._handle_error("SDK error: x", exc=ProcessError("x", exit_code=-9))
        assert agent.kill_reason == "apply-settings"
        assert agent.error is None
        assert agent.state != AgentState.DEAD
        assert agent._completion_stop_error_note is None
        agent._transition_to_dead.assert_not_awaited()
        agent._shutdown_sdk_client.assert_not_awaited()
        assert not agent._first_turn_done_event.is_set()
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_a_second_error_during_the_status_wait_changes_nothing():
    async def scenario():
        agent = make_agent()
        agent._shutdown_sdk_client = AsyncMock()
        await feed(agent, [answer("a")])
        gate = asyncio.Event()

        async def status(exc):
            if isinstance(exc, CLIConnectionError):
                await gate.wait()
                return None
            return -9

        agent._cli_exit_status = status
        original = agent._transition_to_dead
        deaths = []

        async def counted():
            deaths.append(1)
            await original()

        agent._transition_to_dead = counted
        first = asyncio.create_task(agent._handle_error(
            "Failed to send message: x", exc=CLIConnectionError("Failed to write to process stdin")))
        await asyncio.sleep(0)
        await agent._handle_error("SDK error: y", exc=ProcessError("y", exit_code=-9))
        gate.set()
        await first
        assert agent.error == "SDK error: y"
        assert agent.state == AgentState.DEAD
        assert len(deaths) == 1
        assert closed_stop_error(agent) == "crash"
    asyncio.run(scenario())


def test_an_error_right_after_the_stopping_mark_keeps_the_manual_reason():
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
    from twicc.request_origin import RequestOrigin, origin_scope
    async def scenario():
        manager, agent = ClaudeCodeAgentManager(), make_agent()
        await feed(agent, [answer("a")])
        agent._shutdown_sdk_client = AsyncMock()
        manager._agents[agent.session_id] = agent

        # The message-loop error lands in the yield between ``mark_stopping`` and ``interrupt_or_kill``.
        async def broadcast(_info):
            await agent._handle_error("SDK error: x", exc=ProcessError("x", exit_code=1))

        manager._broadcast_info = broadcast
        origin = RequestOrigin("agent", "cli", "stopping-session")
        with origin_scope(origin):
            assert await manager.kill_agent(agent.session_id, reason="manual") is True
        assert agent.state == AgentState.DEAD
        assert agent.kill_reason == "manual"
        assert agent.stop_origin == origin
        assert agent.error is None
        assert agent.completion_controller.snapshot().stop_error is None
    asyncio.run(scenario())
