"""Hybrid live tracking of Claude Code "Code Mode" sessions (design doc §5.6).

Synthetic nested lines must not reopen a turn, and a script outcome must only
reap the pending prompts of the tools it names.
"""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import orjson

from twicc.agent.states import AgentState
from twicc.providers.claude_code.agent.hybrid.agent import HybridClaudeAgent
from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
from twicc.providers.helpers import AgentSettings
from twicc.providers.live_sync import CompletionObservation

FIXTURES = Path(__file__).parent / "fixtures" / "claude_code_mode"


def records_by_line(name: str) -> dict[int, dict]:
    lines = (FIXTURES / name).read_text().splitlines()
    return {record["_srcLine"]: record for record in map(orjson.loads, lines)}


def observations(record: dict, line: int = 1) -> tuple[CompletionObservation, ...]:
    return ClaudeCodeSessionCompute().extract_completion_observations(record, line)


def make_agent() -> HybridClaudeAgent:
    agent = HybridClaudeAgent("s-hybrid", "project", "/tmp", AgentSettings())
    agent._is_stale_drop = AsyncMock(return_value=False)
    agent._schedule_gui_expiry = lambda nonce: None
    agent._notify_state_change = AsyncMock()
    agent._janitor_files = AsyncMock()
    agent.last_activity = 0.0
    return agent


def test_observations_for_code_mode_lines():
    bypass = records_by_line("bypass_files_shell.jsonl")
    sync = records_by_line("default_sync.jsonl")

    synthetic_call = observations(bypass[60])
    assert [(obs.kind, obs.tool_names) for obs in synthetic_call] == [("tool_progress", ("Bash",))]
    assert observations(bypass[61]) == ()  # synthetic result
    assert [(obs.kind, obs.tool_names) for obs in observations(bypass[56])] == [("tool_progress", ("REPL",))]
    assert [(obs.kind, obs.tool_names) for obs in observations(bypass[59])] == [("tool_progress", ("Bash",))]
    assert [(obs.kind, obs.tool_names) for obs in observations(sync[37])] == [("tool_progress", ("REPL", "Bash"))]


def test_regular_tool_result_still_progress():
    record = {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_x", "content": "ok"}]},
        "toolUseResult": {"stdout": "ok", "stderr": "", "interrupted": False}}
    assert [obs.kind for obs in observations(record)] == ["progress"]


def test_observation_shapes_are_raw():
    """Recognised on a fresh compute instance: no map, no earlier line needed."""
    poll = records_by_line("parallel_timeout_interrupt.jsonl")[63]
    assert [(obs.kind, obs.tool_names) for obs in observations(poll)] == [("tool_progress", ())]


def test_synthetic_lines_after_interrupt_do_not_reopen_turn():
    lines = records_by_line("parallel_timeout_interrupt.jsonl")

    async def scenario():
        agent = make_agent()
        agent.observe_jsonl_observations((CompletionObservation("user_message", "claude_uuid", "u", 1),))
        assert agent.state == AgentState.ASSISTANT_TURN
        for line in (76, 77, 80):
            agent.observe_jsonl_observations(observations(lines[line], line))
        assert agent.state == AgentState.USER_TURN
        for line in (89, 90, 91, 92):
            agent.observe_jsonl_observations(observations(lines[line], line))
            assert agent.state == AgentState.USER_TURN, line
        agent._cancel_completion_timer()

    asyncio.run(scenario())


def test_poll_result_reaps_only_named_tools():
    async def scenario():
        agent = make_agent()
        await agent.on_permission_request({"tool_name": "AskUserQuestion", "tool_input": {"questions": []}}, "ask")
        await agent.on_permission_request({"tool_name": "Bash", "tool_input": {"command": "ls"}}, "bash")
        assert set(agent._pending_requests) == {"ask", "bash"}
        agent.observe_jsonl_observations((CompletionObservation("tool_progress", tool_names=("Bash",)),))
        assert set(agent._pending_requests) == {"ask"}
        agent.observe_jsonl_observations((CompletionObservation("tool_progress", tool_names=()),))
        assert set(agent._pending_requests) == {"ask"}
        agent._cancel_completion_timer()

    asyncio.run(scenario())
