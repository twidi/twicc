"""Real Claude SDK control paths of a normal agent, against an isolated, local Anthropic endpoint.

Opt-in: ``TWICC_CLAUDE_INTEGRATION=1``. The bundled CLI runs in a throwaway ``HOME`` /
``CLAUDE_CONFIG_DIR`` and talks to a local HTTP model: no account, no remote call. The
agent is a normal one: built by the real manager factory, registered by the real
manager, with a ``Session`` row, a transcript, a ``ProcessRun`` and a completion journal.
"""

import asyncio
import base64
import os
import struct
import threading
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import AsyncMock

import orjson
import pytest
from claude_agent_sdk import PermissionResultAllow

from tests.agent_helpers import assert_ending_confirmed_after_delay
from twicc.agent import AgentState
from twicc.core.enums import Provider
from twicc.core.models import LogicalTurn, Project, Session
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.helpers import AgentSettings

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("TWICC_CLAUDE_INTEGRATION") != "1", reason="requires local Claude runtime opt-in"
    ),
    pytest.mark.django_db(transaction=True),
]

PROJECT_ID = "claude-runtime-project"


def transcript_paths(config_dir, session_id):
    return list((config_dir / "projects").rglob(f"{session_id}.jsonl"))


async def watch_transcript(watcher, config_dir, session_id):
    """Sync the session transcript through the real Claude watcher."""
    from channels.layers import get_channel_layer
    from watchfiles import Change

    (path,) = transcript_paths(config_dir, session_id)
    parsed = await watcher.parse_session_file(path)
    assert parsed is not None and parsed.session_id == session_id, path
    await watcher.sync_and_broadcast(path, parsed, Change.modified, get_channel_layer())


@pytest.mark.parametrize("mode", ["image", "approval", "stop", "error"])
def test_claude_agent_sdk_scenario(tmp_path, provider_home, monkeypatch, caplog, mode):
    home = tmp_path / "home"
    home.mkdir()
    cwd = home / "project"
    cwd.mkdir()
    output_path = home / "approved.txt"
    # The SDK copies os.environ for the CLI. An inherited CLAUDE_CODE_CHILD_SESSION alone stops
    # the CLI from writing transcripts, and the other inherited keys could reach a real account.
    # ``CLAUDE_CONFIG_DIR`` stays: ``provider_home`` points it at this test's own home.
    for key in list(os.environ):
        if key.startswith(("CLAUDE", "ANTHROPIC", "AI_AGENT")) and key != "CLAUDE_CONFIG_DIR":
            monkeypatch.delenv(key)
    requests = []
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = orjson.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if "count_tokens" in self.path:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"input_tokens":10}')
                return
            requests.append(body)
            if mode == "stop":
                release.wait(15)
            if mode == "error":
                error = {
                    "type": "error",
                    "error": {"type": "invalid_request_error", "message": "LOCAL_CLAUDE_FAILURE_MARKER"},
                }
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(orjson.dumps(error))
                return
            messages = body.get("messages", [])
            tool_done = any(
                isinstance(m.get("content"), list) and any(c.get("type") == "tool_result" for c in m["content"])
                for m in messages
            )
            if mode == "approval" and not tool_done:
                content = [
                    {
                        "type": "tool_use",
                        "id": "toolu_approval",
                        "name": "Write",
                        "input": {"file_path": str(output_path), "content": "APPROVED_FILE_MARKER"},
                    }
                ]
                stop = "tool_use"
            else:
                content = [{"type": "text", "text": "CLAUDE_CONTROL_FINAL"}]
                stop = "end_turn"
            result = {
                "id": "msg_" + uuid.uuid4().hex,
                "type": "message",
                "role": "assistant",
                "model": body.get("model", "claude-sonnet-4-6"),
                "content": content,
                "stop_reason": stop,
                "stop_sequence": None,
                "usage": {"input_tokens": 20, "output_tokens": 10},
            }
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream" if body.get("stream") else "application/json")
                self.end_headers()
                if not body.get("stream"):
                    self.wfile.write(orjson.dumps(result))
                    return

                def event(kind, data):
                    self.wfile.write(b"event: " + kind.encode() + b"\ndata: " + orjson.dumps(data) + b"\n\n")

                event("message_start", {"type": "message_start", "message": dict(result, content=[], stop_reason=None)})
                for index, item in enumerate(content):
                    block = dict(item, input={}) if item["type"] == "tool_use" else {"type": "text", "text": ""}
                    event(
                        "content_block_start", {"type": "content_block_start", "index": index, "content_block": block}
                    )
                    delta = (
                        {"type": "input_json_delta", "partial_json": orjson.dumps(item["input"]).decode()}
                        if item["type"] == "tool_use"
                        else {"type": "text_delta", "text": item["text"]}
                    )
                    event("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta})
                    event("content_block_stop", {"type": "content_block_stop", "index": index})
                event(
                    "message_delta",
                    {
                        "type": "message_delta",
                        "delta": {"stop_reason": stop, "stop_sequence": None},
                        "usage": {"output_tokens": 10},
                    },
                )
                event("message_stop", {"type": "message_stop"})
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    from twicc import mcp, provider_homes
    from twicc.core.services import trust
    from twicc.providers.claude_code import sessions_watcher, title_publication

    monkeypatch.setattr(
        provider_homes,
        "provider_env_overlay",
        lambda: {
            "HOME": str(home),
            "CLAUDE_CONFIG_DIR": str(provider_home.claude),
            "CLAUDE_SECURESTORAGE_CONFIG_DIR": str(home / "secure"),
            "ANTHROPIC_API_KEY": "local-test-key",
            "ANTHROPIC_AUTH_TOKEN": "",
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_TELEMETRY": "1",
            "CLAUDE_CODE_ENABLE_TELEMETRY": "0",
            "CLAUDECODE": "",
        },
    )
    monkeypatch.setattr(trust, "project_is_untrusted", lambda project_id, directory=None: False)
    # The backend's watcher, not started: the test syncs the transcript itself.
    watcher = sessions_watcher.ClaudeCodeSessionsWatcher()
    monkeypatch.setattr(sessions_watcher, "get_watcher", lambda: watcher)
    # No TwiCC backend serves the MCP endpoint here: the CLI would wait for it in vain.
    monkeypatch.setattr(mcp, "mcp_enabled", lambda: False)
    # The manager configures the title worker on this test's event loop, as the backend does at start.
    monkeypatch.setattr(title_publication, "_worker", None)
    session_id = str(uuid.uuid4())

    async def run():
        from twicc.providers import db_writer
        from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

        manager = ClaudeCodeAgentManager()
        project = await asyncio.to_thread(Project.objects.create, id=PROJECT_ID, directory=str(cwd))
        # Seeded the way the watcher creates it from the transcript: the completion journal needs it.
        await asyncio.to_thread(Session.objects.create, id=session_id, project=project, provider=Provider.CLAUDE_CODE)
        # The real factory of the manager builds the agent.
        agent = await manager._create_agent(
            session_id, PROJECT_ID, str(cwd), resume=False, settings=AgentSettings(permission_mode="default"),
        )
        assert isinstance(agent, ClaudeCodeAgent)
        agent._reconcile_context = AsyncMock()
        agent._seed_context_baseline = AsyncMock()
        agent._broadcast_stream_event = AsyncMock()
        agent._broadcast_process_tools = AsyncMock()
        loop = asyncio.get_running_loop()

        async def wait_for_turn_end(timeout=20.0):
            """Wait for the physical turn end: a completion candidate, or a dead agent."""
            deadline = loop.time() + timeout
            while agent.completion_controller.candidate() is None and agent.state != AgentState.DEAD:
                assert loop.time() < deadline, (agent.state, agent.error, requests)
                await asyncio.sleep(0.02)

        images = None
        if mode == "image":

            def chunk(kind, data):
                return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

            png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            png += chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b"")
            images = [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(png).decode()},
                }
            ]
        db_writer.start_db_writer()
        try:
            await manager._register_and_start(agent, "Run the controlled local scenario.", resume=False, images=images)
            # The normal start path persisted the process run.
            assert agent.process_run is not None
            if mode == "approval":
                while not agent._pending_requests:
                    assert agent.state != AgentState.DEAD, agent.error or requests
                    await asyncio.sleep(0.02)
                request_id = next(iter(agent._pending_requests))
                assert agent._pending_requests[request_id].tool_name == "Write"
                assert agent.resolve_pending_request(request_id, PermissionResultAllow())
            if mode == "stop":
                while not requests:
                    assert agent.state != AgentState.DEAD, agent.error
                    await asyncio.sleep(0.02)
                await agent.interrupt_or_kill("manual")
                release.set()
                assert agent.state == AgentState.DEAD
                assert agent.kill_reason == "manual"
            else:
                await wait_for_turn_end()
                if mode == "error":
                    assert agent.state == AgentState.DEAD
                    assert "LOCAL_CLAUDE_FAILURE_MARKER" in agent.error
                    # The agent logs the provider error.
                    assert "LOCAL_CLAUDE_FAILURE_MARKER" in caplog.text
                else:
                    assert agent.error is None
                    # A normal agent publishes its ending once the watcher has indexed the final
                    # message: sync the real transcript through the real watcher, as the backend does.
                    await watch_transcript(watcher, provider_home.claude, session_id)
                    await assert_ending_confirmed_after_delay(agent)
            if mode == "approval":
                assert output_path.read_text() == "APPROVED_FILE_MARKER"
            if mode == "image":
                assert any(
                    c.get("type") == "image"
                    for r in requests
                    for m in r.get("messages", [])
                    if isinstance(m.get("content"), list)
                    for c in m["content"]
                )
        finally:
            release.set()
            try:
                if agent.state != AgentState.DEAD:
                    await agent.interrupt_or_kill("manual")
                await agent._shutdown_sdk_client()
            finally:
                await title_publication.close_publications()
                await db_writer.stop_db_writer()

    try:
        asyncio.run(asyncio.wait_for(run(), 45))
    finally:
        release.set()
        server.shutdown()
        server.server_close()
        server_thread.join()

    # A normal agent writes its transcript.
    transcripts = transcript_paths(provider_home.claude, session_id)
    assert len(transcripts) == 1, list(tmp_path.rglob("*.jsonl"))
    if mode in ("image", "approval"):
        assert b"CLAUDE_CONTROL_FINAL" in transcripts[0].read_bytes()
    # The completion journal of a normal agent records how the turn closed.
    outcome = {"image": "normal", "approval": "normal", "stop": "ended", "error": "provider_error"}[mode]
    assert LogicalTurn.objects.get(session_id=session_id).outcome == outcome
