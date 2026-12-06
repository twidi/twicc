"""The "compacting" status line of a Claude session ends with the compaction, not with the turn.

The CLI announces a compaction with ``status: "compacting"``, repeats it every
30 seconds while it runs, and closes it with ``status: null``. An
auto-compaction runs inside a turn: no state transition comes to drop the
label, so the closing status must do it. The repeats must cost no broadcast.
"""

import asyncio
from unittest.mock import AsyncMock

from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, TextBlock

from twicc.agent.states import AgentState
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.helpers import AgentSettings

COMPACTING_KEY = "backend.claude.compacting"


def make_agent():
    agent = ClaudeCodeAgent("compacting-claude", "project", "/tmp", AgentSettings(),
                            AsyncMock(), AsyncMock(), AsyncMock(), ephemeral=True)
    agent._broadcast_stream_event = AsyncMock()
    agent._broadcast_process_label = AsyncMock()
    agent._broadcast_process_tools = AsyncMock()
    # An auto-compaction runs inside a turn: no state transition around it.
    agent._set_state(AgentState.ASSISTANT_TURN)
    return agent


def status(value, **extra):
    return SystemMessage(subtype="status", data={"type": "system", "subtype": "status", "status": value, **extra})


def answer():
    return AssistantMessage(content=[TextBlock(text="answer")], model="claude-opus-5",
                            uuid="final", stop_reason="end_turn")


def result():
    return ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1,
                         is_error=False, num_turns=1, session_id="compacting-claude")


async def feed(agent, messages):
    class Client:
        async def receive_messages(self):
            for message in messages:
                yield message

    agent._client = Client()
    await agent._run_message_loop()


def labels(agent):
    return [entry.args[0] for entry in agent._broadcast_process_label.await_args_list]


def test_the_closing_status_clears_the_label_and_the_repeats_cost_nothing():
    async def scenario():
        agent = make_agent()
        await feed(agent, [status("compacting"), status("compacting"), status("compacting")])
        assert agent.current_status_label() == "compacting"
        assert agent.current_status_label_ui_message()["key"] == COMPACTING_KEY
        await feed(agent, [status(None, compact_result="success")])
        return agent

    agent = asyncio.run(scenario())
    assert labels(agent) == ["compacting", ""]
    assert agent._broadcast_process_label.await_args_list[0].args[1]["key"] == COMPACTING_KEY
    assert agent.current_status_label() is None
    assert agent.current_status_label_ui_message() is None


def test_a_failed_compaction_clears_the_label_too():
    async def scenario():
        agent = make_agent()
        await feed(agent, [status("compacting"), status(None, compact_result="failed", compact_error="boom")])
        return agent

    agent = asyncio.run(scenario())
    assert labels(agent) == ["compacting", ""]


def test_a_status_that_is_not_compacting_costs_nothing_outside_a_compaction():
    async def scenario():
        agent = make_agent()
        await feed(agent, [status(None, permissionMode="acceptEdits"), status("requesting")])
        return agent

    agent = asyncio.run(scenario())
    assert labels(agent) == []


def test_the_next_request_ends_the_compaction_when_its_closing_status_is_missing():
    async def scenario():
        agent = make_agent()
        await feed(agent, [status("compacting"), status("requesting")])
        return agent

    agent = asyncio.run(scenario())
    assert labels(agent) == ["compacting", ""]
    assert agent.current_status_label() is None


def test_a_compaction_replaces_the_waiting_label():
    """The agent works again: the snapshot must not go back to "waiting" after the compaction."""
    async def scenario():
        agent = make_agent()
        agent._live_background_tasks = {"task-1": "Inventory"}
        agent._waiting_label_active = True
        await feed(agent, [status("compacting")])
        assert agent.current_status_label() == "compacting"
        await feed(agent, [status(None)])
        return agent

    agent = asyncio.run(scenario())
    assert agent._waiting_label_active is False
    assert agent.current_status_label() is None


def test_the_turn_end_clears_a_compaction_left_open():
    async def scenario():
        agent = make_agent()
        await feed(agent, [status("compacting"), answer(), result()])
        return agent

    agent = asyncio.run(scenario())
    assert labels(agent)[:2] == ["compacting", ""]
    assert agent._compacting_label_active is False


def test_a_state_transition_drops_the_flag_like_the_frontend_drops_the_label():
    async def scenario():
        agent = make_agent()
        await feed(agent, [status("compacting")])
        agent._set_state(AgentState.USER_TURN)
        return agent

    agent = asyncio.run(scenario())
    assert agent.current_status_label() is None
    assert labels(agent) == ["compacting"]
