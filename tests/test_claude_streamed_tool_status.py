"""The live tool status of a streamed tool_use block: cheap while it streams, exact when it ends."""
import asyncio
import time
from unittest.mock import AsyncMock

import orjson
from claude_agent_sdk import StreamEvent

from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.helpers import AgentSettings


def _agent():
    agent = ClaudeCodeAgent("streamed-tool", "project", "/tmp", AgentSettings(),
                            AsyncMock(), AsyncMock(), AsyncMock(), ephemeral=True)
    agent._broadcast_stream_event = AsyncMock()
    agent._broadcast_process_label = AsyncMock()
    agent._broadcast_process_tools = AsyncMock()
    return agent


def _tool_stream(agent, name: str, tool_input: dict, chunk_size: int = 40) -> list:
    text = orjson.dumps(tool_input).decode()
    events = [{"type": "content_block_start", "index": 1,
               "content_block": {"type": "tool_use", "id": "tool-1", "name": name, "input": {}}}]
    events += [{"type": "content_block_delta", "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": text[index:index + chunk_size]}}
               for index in range(0, len(text), chunk_size)]
    events.append({"type": "content_block_stop", "index": 1})
    return [StreamEvent(uuid=f"event-{index}", session_id=agent.session_id, event=event)
            for index, event in enumerate(events)]


async def _feed(agent, messages):
    class Client:
        async def receive_messages(self):
            for message in messages:
                yield message

    agent._client = Client()
    await agent._run_message_loop()


def test_a_long_bash_command_streams_cheaply_and_ends_with_its_exact_input():
    command = "cat > /tmp/script.py <<'EOF'\n" + 'print("é", r"\\n")\n' * 3000 + "EOF"  # 60 KB, escapes
    tool_input = {"command": command, "description": "Write the script"}

    async def scenario():
        agent = _agent()
        started = time.perf_counter()
        await _feed(agent, _tool_stream(agent, "Bash", tool_input))
        return agent, time.perf_counter() - started

    agent, spent = asyncio.run(scenario())
    entry = agent._active_tools["tool-1"]
    # The description comes after the command: the end of the block brings it, with the whole command.
    assert entry["input"] == tool_input
    assert entry["streaming"] is False
    # The old loop re-parsed the whole input at each of these 1,500 chunks: minutes on the event loop.
    assert spent < 1.0
    # start, the first parse, the complete prefix at most once more, the end of the block.
    assert agent._broadcast_process_tools.await_count <= 4


def test_a_write_keeps_its_content_out_of_the_status_feed():
    tool_input = {"file_path": "/tmp/notes.md", "content": "line\n" * 5000}

    async def scenario():
        agent = _agent()
        await _feed(agent, _tool_stream(agent, "Write", tool_input))
        return agent

    agent = asyncio.run(scenario())
    assert agent._active_tools["tool-1"]["input"] == {"file_path": "/tmp/notes.md"}
    assert agent._active_tools["tool-1"]["streaming"] is False
