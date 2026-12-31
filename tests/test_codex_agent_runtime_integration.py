"""Real Codex app-server control paths of a normal agent, against a local model endpoint.

Opt-in: ``TWICC_CODEX_INTEGRATION=1`` and the downloaded Codex runtime. Codex runs in a
throwaway ``HOME`` / ``CODEX_HOME`` (the ``provider_home`` fixture) and talks to a local
HTTP model: no account, no remote call. The agent is a normal one, registered by the real
manager: a rollout, a ``ProcessRun`` and a completion journal. No ``Session`` row is seeded:
as in the backend, the agent creates it through the watcher before its first turn
(``CodexAgent._ensure_async_question_session``), and the watcher syncs the rollout into it.
The tests run that sync themselves (:func:`watch_rollouts`).
"""

import asyncio
import base64
import os
import struct
import threading
import zlib
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock

import orjson
import pytest
from openai_codex import CodexConfig

from tests.agent_helpers import assert_ending_confirmed_after_delay
from twicc.agent import AgentState
from twicc.core.enums import Provider
from twicc.core.models import LogicalTurn, Project, Session
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.codex.runtime import codex_binary_path, is_runtime_ready
from twicc.providers.codex.sdk_wrappers import TwiccAsyncCodex
from twicc.providers.helpers import AgentSettings

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.skipif(
    os.environ.get("TWICC_CODEX_INTEGRATION") != "1" or not is_runtime_ready(),
    reason="requires downloaded Codex runtime and explicit local integration opt-in",
)]

class LocalModel:
    """A local Responses endpoint served on a thread; ``respond(body)`` answers each POST."""

    def __init__(self, respond):
        self.requests: list[dict] = []
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = orjson.loads(self.rfile.read(int(self.headers["Content-Length"])))
                model.requests.append(body)
                respond(self, body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return self.server.server_port

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def send_items(handler, items, response_id="r-test"):
    """Answer one model request with ``items`` as a completed SSE response."""
    events = [{"type": "response.created", "response": {"id": response_id}}]
    events.extend({"type": "response.output_item.done", "item": item} for item in items)
    events.append({
        "type": "response.completed",
        "response": {"id": response_id, "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}},
    })
    payload = b"".join(b"data: " + orjson.dumps(e) + b"\n\n" for e in events)
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    try:
        handler.wfile.write(payload)
    except (BrokenPipeError, ConnectionResetError):
        pass


def final_answer(text, item_id="answer"):
    return {
        "type": "message", "role": "assistant", "id": item_id, "phase": "final_answer",
        "content": [{"type": "output_text", "text": text}],
    }


def write_codex_config(codex_home: Path, port: int, *, multi_agent: bool = False) -> None:
    features = "plugins=false\n" + ("multi_agent=true\nmulti_agent_v2=true\n" if multi_agent else "")
    (codex_home / "config.toml").write_text(f"""model="gpt-5.4"
model_provider="localtest"
[features]
{features}[model_providers.localtest]
name="Local test"
base_url="http://127.0.0.1:{port}/v1"
wire_api="responses"
requires_openai_auth=false
supports_websockets=false
""")


def rollout_paths(codex_home: Path, thread_id: str) -> list[Path]:
    return list((codex_home / "sessions").rglob(f"rollout-*{thread_id}.jsonl"))


@asynccontextmanager
async def normal_agent(tmp_path, codex_home: Path, settings: AgentSettings, manager):
    """A real Codex thread and a normal agent registered by ``manager``.

    As for a new session in the backend, the project exists (a session is created
    inside a project) and the ``Session`` row does not: the agent creates it through
    the watcher before its first turn. ``start(text, images=…)`` registers and starts
    the agent through ``_register_and_start``.
    """
    from twicc.projectless import project_id_for_cwd
    from twicc.providers import db_writer

    home = codex_home.parent
    codex = TwiccAsyncCodex(
        CodexConfig(
            codex_bin=str(codex_binary_path()),
            cwd=str(tmp_path),
            env={"HOME": str(home), "CODEX_HOME": str(codex_home)},
        )
    )
    db_writer.start_db_writer()
    agent = None
    try:
        project_id = project_id_for_cwd(str(tmp_path))
        await asyncio.to_thread(Project.objects.create, id=project_id, directory=str(tmp_path))
        thread = await codex.thread_start_with_policy(cwd=str(tmp_path))
        agent = CodexAgent(thread.id, project_id, str(tmp_path), settings, codex, thread, work_dirs=[])
        agent._broadcast_stream_event = AsyncMock()
        agent._broadcast_process_label = AsyncMock()
        agent._reconcile_context = AsyncMock()

        async def start(text, images=None):
            assert not await asyncio.to_thread(Session.objects.filter(id=agent.session_id).exists)
            await manager._register_and_start(agent, text, resume=False, images=images)
            # The normal start path persisted the process run.
            assert agent.process_run is not None
            return agent

        yield start
    finally:
        try:
            if agent is not None:
                if agent.state != AgentState.DEAD:
                    await agent.interrupt_or_kill("manual")
                # As the backend stops: the agent's end completes, then the manager stops
                # its monitors, before the DB writer stops.
                assert await agent.wait_for_dead(), "the agent's DEAD callback never completed"
            await manager.shutdown()
        finally:
            await codex.close()
            if agent is not None and agent._turn_task and not agent._turn_task.done():
                agent._turn_task.cancel()
                await asyncio.gather(agent._turn_task, return_exceptions=True)
            await db_writer.stop_db_writer()


async def wait_threads_idle(codex, thread_ids, timeout=10.0):
    """Wait until Codex reports every thread idle (its turn ended and its rollout is written)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    for thread_id in thread_ids:
        while (await codex._client.thread_read(thread_id)).thread.status.root.type != "idle":
            assert loop.time() < deadline, f"thread {thread_id} never went idle"
            await asyncio.sleep(0.05)


async def watch_rollouts(codex_home: Path, thread_ids, timeout=5.0):
    """Sync these threads' rollouts through the real Codex watcher, then settle its relays.

    The first sync of a subagent thread creates its ``Session`` row, as the backend's watcher does.
    """
    from channels.layers import get_channel_layer
    from watchfiles import Change

    from twicc.providers.codex.sessions_watcher import get_watcher

    watcher = get_watcher()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    for thread_id in thread_ids:
        # Codex writes the rollout lazily: wait for a file whose first line names the thread.
        while True:
            paths = rollout_paths(codex_home, thread_id)
            parsed = await watcher.parse_session_file(paths[0]) if paths else None
            if parsed is not None:
                break
            assert loop.time() < deadline, f"no readable rollout for {thread_id}"
            await asyncio.sleep(0.02)
        await watcher.sync_and_broadcast(paths[0], parsed, Change.modified, get_channel_layer())
        synced = Session.objects.filter(id=thread_id, last_line__gt=0)
        assert await asyncio.to_thread(synced.exists), thread_id
    relays = [task for task in asyncio.all_tasks() if task.get_name().startswith("subagents-")]
    await asyncio.gather(*relays)


@pytest.fixture
def registered_manager(provider_home, monkeypatch):
    """Make the real Codex manager the registry's one, as the backend does, for the watcher.

    The watcher is the backend's one, not started: a test syncs the rollouts itself.
    The global registry is never built.
    """
    from twicc.agent import registry
    from twicc.providers.codex import sessions_watcher
    from twicc.providers.codex.agent.manager import CodexAgentManager

    watcher = sessions_watcher.CodexSessionsWatcher()
    monkeypatch.setattr(sessions_watcher, "get_watcher", lambda: watcher)
    manager = CodexAgentManager()
    # A local registry of real managers, as the backend's: the watcher reads both providers.
    managers = registry.AgentManagerRegistry()
    managers._managers[Provider.CODEX] = manager
    monkeypatch.setattr(registry, "_registry", None)
    monkeypatch.setattr(registry, "get_agent_manager_registry", lambda: managers)
    yield manager
    assert registry._registry is None, "a global agent manager registry was built"


@pytest.mark.parametrize("scenario", ["root", "subagent"])
def test_final_answer_and_delayed_ending_confirmation(tmp_path, provider_home, registered_manager, scenario):
    """The real agent loop drives the turn; its physical end feeds the completion controller.

    ``root``: the watcher syncs the rollout before the candidate deadline. ``subagent``: the
    turn ends while a native subagent runs; the hold keeps it open until the watcher relays
    the child's end.
    """
    spawn_child = scenario == "subagent"
    release_child = threading.Event()
    child_requested = threading.Event()
    root_thread_id: list[str] = []

    def respond(handler, body):
        requests = model.requests
        thread_id = body.get("client_metadata", {}).get("thread_id")
        if not root_thread_id:
            root_thread_id.append(thread_id)
        if thread_id != root_thread_id[0]:
            child_requested.set()
            if not release_child.wait(30):
                return
        elif spawn_child and len(requests) > 1:
            # A spawned thread can still be idle before its first request.
            # End the root turn only once its child is active.
            child_requested.wait(10)
        if spawn_child and len(requests) == 1:
            items = [{
                "type": "function_call", "id": "call-spawn", "call_id": "call-spawn",
                "name": "spawn_agent", "namespace": "collaboration",
                "arguments": orjson.dumps(
                    {"fork_turns": "none", "task_name": "check", "message": "Return child result."}
                ).decode(),
            }]
        else:
            items = [final_answer("Verified final answer.", f"m-{len(requests)}")]
        send_items(handler, items)

    with LocalModel(respond) as model:
        write_codex_config(provider_home.codex, model.port, multi_agent=spawn_child)

        async def run():
            async with normal_agent(tmp_path, provider_home.codex, AgentSettings(), registered_manager) as start:
                agent = await start("Return the final answer after your work.")
                await agent._turn_task
                if scenario == "root":
                    await watch_rollouts(provider_home.codex, [agent.session_id])
                    await assert_ending_confirmed_after_delay(agent)
                else:
                    assert agent._live_subagents, "No actual provider-created subagent"
                    assert child_requested.is_set(), "Child never requested the local model"
                    # The root turn ended while its child runs: the hold keeps the turn open, with no candidate.
                    assert agent._subagent_hold_active is True
                    assert agent.state == AgentState.ASSISTANT_TURN
                    assert agent.completion_controller.candidate() is None
                    child_ids = list(agent._live_subagents)
                    release_child.set()
                    await wait_threads_idle(agent._codex, child_ids)
                    # A normal agent learns the end of a child from the watcher, not from the stream:
                    # sync the real rollouts through the real watcher, which relays the stop.
                    assert agent._subagent_hold_active is True
                    await watch_rollouts(provider_home.codex, [agent.session_id, *child_ids])
                    assert agent._subagent_hold_active is False
                    assert not agent._live_subagents
                    await assert_ending_confirmed_after_delay(agent)
                    assert len(model.requests) >= 3
                return agent.session_id

        session_id = asyncio.run(asyncio.wait_for(run(), 40))

    (rollout,) = rollout_paths(provider_home.codex, session_id)
    assert b"Verified final answer." in rollout.read_bytes()
    turn = LogicalTurn.objects.get(session_id=session_id)
    assert turn.outcome == "normal"
    assert turn.closed_at is not None


@pytest.mark.parametrize("mode", ["attachment", "approval", "stop", "failure"])
def test_agent_runtime_controls(tmp_path, provider_home, registered_manager, mode, caplog):
    """Use the real agent loop, real approval bridge, and local-only inference."""
    release = threading.Event()

    def respond(handler, body):
        requests = model.requests
        if mode == "stop":
            release.wait(10)
        if mode == "failure":
            payload = orjson.dumps({"error": {"message": "LOCAL_FAILURE_MARKER", "type": "invalid_request_error"}})
            handler.send_response(400)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(payload)))
            handler.end_headers()
            handler.wfile.write(payload)
            return
        if mode == "approval" and len(requests) == 1:
            item = {
                "type": "function_call", "id": "call-approval", "call_id": "call-approval",
                "name": "exec_command",
                "arguments": orjson.dumps({
                    "cmd": "echo APPROVED_MARKER",
                    "sandbox_permissions": "require_escalated",
                    "justification": "Exercise the local approval bridge.",
                }).decode(),
            }
        else:
            item = final_answer("CONTROL_FINAL_MARKER")
        send_items(handler, [item], "r-control")

    with LocalModel(respond) as model:
        write_codex_config(provider_home.codex, model.port)

        async def run():
            async with normal_agent(
                tmp_path, provider_home.codex, AgentSettings(permission_mode="auto"), registered_manager,
            ) as start:
                images = None
                if mode == "attachment":
                    images = [{
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(png()).decode()},
                    }]
                agent = await start("Exercise the requested local control.", images=images)
                if mode == "approval":
                    while not agent._pending_requests:
                        assert not agent._turn_task.done(), agent.error or model.requests
                        await asyncio.sleep(0.02)
                    request_id = next(iter(agent._pending_requests))
                    assert agent.resolve_pending_request(request_id, {"decision": "accept"}) is True
                if mode == "stop":
                    while not model.requests:
                        await asyncio.sleep(0.02)
                    await agent.interrupt_or_kill("manual")
                    release.set()
                    assert agent.state == AgentState.DEAD
                    assert agent.kill_reason == "manual"
                else:
                    await agent._turn_task
                    if mode == "failure":
                        assert agent.state == AgentState.DEAD
                        assert "LOCAL_FAILURE_MARKER" in agent.error
                        # The agent logs the provider error.
                        assert "LOCAL_FAILURE_MARKER" in caplog.text
                    else:
                        await watch_rollouts(provider_home.codex, [agent.session_id])
                        await assert_ending_confirmed_after_delay(agent)
                if mode == "approval":
                    outputs = [
                        item.get("output", "")
                        for r in model.requests
                        for item in r.get("input", [])
                        if item.get("type") == "function_call_output"
                    ]
                    assert any("APPROVED_MARKER" in output for output in outputs)
                    assert not agent._pending_requests
                if mode == "attachment":
                    assert b"data:image/png;base64," in orjson.dumps(model.requests)
                return agent.session_id

        try:
            session_id = asyncio.run(asyncio.wait_for(run(), 30))
        finally:
            release.set()

    # The completion journal of a normal agent records how the turn closed.
    outcome = {"attachment": "normal", "approval": "normal", "stop": "ended", "failure": "provider_error"}[mode]
    assert LogicalTurn.objects.get(session_id=session_id).outcome == outcome
    if mode in ("attachment", "approval"):
        (rollout,) = rollout_paths(provider_home.codex, session_id)
        assert b"CONTROL_FINAL_MARKER" in rollout.read_bytes()


def png() -> bytes:
    """A valid 1x1 PNG."""

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    return data + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b"")


def test_an_idle_writer_blocks_a_second_manager_before_delivery(tmp_path, provider_home, registered_manager, monkeypatch):
    from twicc.agent.exceptions import AgentStartError
    from twicc.providers.codex.agent.manager import CodexAgentManager

    monkeypatch.setenv("TWICC_NO_MCP", "1")
    with LocalModel(lambda handler, body: send_items(handler, [final_answer("Done.")])) as model:
        write_codex_config(provider_home.codex, model.port)

        async def run():
            async with normal_agent(tmp_path, provider_home.codex, AgentSettings(), registered_manager) as start:
                agent = await start("Return the final answer.")
                await agent._turn_task
                await watch_rollouts(provider_home.codex, [agent.session_id])
                other = CodexAgentManager()
                try:
                    with pytest.raises(AgentStartError) as caught:
                        await other.send_to_session(
                            agent.session_id, agent.project_id, str(tmp_path), "Retry me", AgentSettings(),
                        )
                    assert caught.value.reason == "session_locked"
                    assert len(model.requests) == 1
                finally:
                    await other.shutdown()

        asyncio.run(asyncio.wait_for(run(), 30))
