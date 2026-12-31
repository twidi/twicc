"""Thread lanes of the connection roots: WebSocket connections, ``/mcp`` requests, the OAuth app, detached operations.

Design: docs/plans/2026-11-27-shared-thread-lanes-design.md, section 4.2. Every
test uses the ``lane_db`` fixture (tests/thread_lanes_helpers.py): lanes on,
lane threads on a WAL file, and a leak check at teardown (no open lane, no
orphan).

Each root is run in its own task with an empty context, as uvicorn runs each
connection and each request: the root enters its lane in that task.
"""

import asyncio
import contextvars
import threading
from uuid import uuid4

import orjson
import pytest
from asgiref.sync import SyncToAsync, sync_to_async
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator

from twicc.thread_lanes import (
    THREAD_NAME_PREFIX,
    close_thread_lane,
    enter_thread_lane,
    open_thread_lane,
    run_in_thread_lane,
    thread_lane_report,
)

pytestmark = pytest.mark.asyncio

WAIT = 5
MCP_BASE = "https://mcp.example.com"


def _current_lane():
    return SyncToAsync.thread_sensitive_context.get(None)


def _thread_name() -> str:
    return threading.current_thread().name


def _lane_names() -> list[str]:
    return [lane["name"] for lane in thread_lane_report()["lanes"]]


def _ui_socket():
    from twicc.asgi import application

    comm = WebsocketCommunicator(application, "/ws/?subscribe=active_processes", headers=[(b"host", b"localhost")])
    comm.scope["client"] = ("127.0.0.1", 1)
    comm.scope["root_path"] = ""
    return comm


async def _connect_ui_socket(settings):
    settings.TWICC_PASSWORD_HASH = ""
    comm = _ui_socket()
    assert (await comm.connect(timeout=WAIT))[0]
    assert (await comm.receive_json_from(timeout=WAIT))["type"] == "active_processes"
    return comm


def _find_task(name: str) -> asyncio.Task:
    tasks = [task for task in asyncio.all_tasks() if task.get_name() == name and not task.done()]
    assert len(tasks) == 1, f"expected one pending task named {name}, got {tasks}"
    return tasks[0]


def _http_scope(path: str, headers: list[tuple[bytes, bytes]]) -> dict:
    return {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
        "root_path": "", "server": ("test", 80), "client": ("127.0.0.1", 9999), "headers": headers,
    }


async def _run_http_root(app, scope: dict, body: bytes = b"") -> list[dict]:
    """Run ``app`` for one request in its own task with an empty context, as uvicorn does."""
    inbound = asyncio.Queue()
    await inbound.put({"type": "http.request", "body": body, "more_body": False})
    messages = []

    async def send(message):
        messages.append(message)

    request = asyncio.create_task(app(scope, inbound.get, send), context=contextvars.Context())
    await asyncio.wait_for(request, WAIT)
    return messages


# WebSocket connection


async def test_ws_consumer_frames_run_on_the_ws_lane(lane_db, settings, monkeypatch):
    import twicc.usage

    called = threading.Event()
    seen = {}

    def validate(file_path):
        seen["thread"] = _thread_name()
        called.set()
        return True, "ok"

    monkeypatch.setattr(twicc.usage, "validate_usage_dump_path", validate)
    comm = await _connect_ui_socket(settings)
    try:
        await comm.send_json_to({"type": "validate_usage_dump_path", "file_path": "/tmp/dump.json"})
        reply = await comm.receive_json_from(timeout=WAIT)
        assert reply == {"type": "usage_dump_path_validated", "valid": True, "message": "ok"}
        assert called.is_set()
        assert seen["thread"].startswith(f"{THREAD_NAME_PREFIX}ws_")
    finally:
        await comm.disconnect()


async def test_ws_heartbeat_and_cleanup_tasks_carry_the_ws_lane(lane_db, settings, monkeypatch):
    layer = get_channel_layer()
    original_discard = layer.group_discard
    discarded_in = []

    async def recording_discard(group, channel):
        discarded_in.append(_current_lane())
        return await original_discard(group, channel)

    monkeypatch.setattr(layer, "group_discard", recording_discard)
    comm = await _connect_ui_socket(settings)
    try:
        reader = _find_task("websocket-transport-reader")
        lane = reader.get_context().get(SyncToAsync.thread_sensitive_context)
        assert lane is not None and lane.name == "ws"
        consumer = _find_task("websocket-consumer")
        assert consumer.get_context().get(SyncToAsync.thread_sensitive_context) is lane
    finally:
        await comm.disconnect()
    assert discarded_in == [lane]
    assert lane.closed


async def test_native_tts_ping_not_delayed_by_the_shared_thread(lane_db, settings):
    from tests.test_native_tts_transport import authenticated_cookie
    from twicc.asgi import application
    from twicc.tts import native_sessions

    settings.TWICC_PASSWORD_HASH = "password"
    # The session row exists in the lane file only: ``authorize_scope`` finds
    # it only when it reads through the ``ws`` lane.
    setup = open_thread_lane("setup")
    try:
        _, cookie = await run_in_thread_lane(setup, authenticated_cookie("password"))
    finally:
        close_thread_lane(setup)
    comm = WebsocketCommunicator(application, "/ws/tts/", headers=[(b"host", b"testserver"), *cookie])
    comm.scope["client"] = ("127.0.0.1", 1)
    comm.scope["root_path"] = ""
    started = threading.Event()
    release = threading.Event()
    blocker = None

    def block_shared_thread():
        started.set()
        release.wait(10)

    try:
        assert (await comm.connect(timeout=WAIT))[0]
        await comm.send_json_to({"protocol": 1, "type": "open", "seq": 1, "client_id": str(uuid4())})
        assert (await comm.receive_json_from(timeout=WAIT))["type"] == "opened_session"
        # No lane in an empty context: the sync call runs on asgiref's shared thread.
        blocker = asyncio.create_task(sync_to_async(block_shared_thread)(), context=contextvars.Context())
        assert await asyncio.to_thread(started.wait, WAIT), "the shared-thread blocker never started"
        await comm.send_json_to({"protocol": 1, "type": "ping", "seq": 2})
        while True:
            frame = await comm.receive_json_from(timeout=WAIT)
            if frame["type"] == "pong":
                break
        assert frame["ack_seq"] == 2
        assert not release.is_set() and not blocker.done()
    finally:
        release.set()
        if blocker is not None:
            await asyncio.wait_for(blocker, WAIT)
        await comm.disconnect()
        await native_sessions.registry.shutdown()


async def test_ws_lane_closes_when_the_connection_ends(lane_db, settings):
    comm = await _connect_ui_socket(settings)
    try:
        assert _lane_names().count("ws") == 1
    finally:
        await comm.disconnect()
    assert "ws" not in _lane_names()


# Detached WebSocket operations


async def test_spawn_detached_runs_on_its_own_lane_and_survives_the_connection(lane_db):
    from twicc import asgi

    started = asyncio.Event()
    release = asyncio.Event()

    async def operation():
        started.set()
        await release.wait()
        return _current_lane(), await sync_to_async(_thread_name)()

    connection_lane = open_thread_lane("ws")

    async def connection():
        enter_thread_lane(connection_lane)
        assert (await sync_to_async(_thread_name)()).startswith(f"{THREAD_NAME_PREFIX}ws_")
        return asgi._spawn_detached(operation(), label="send")

    detached = await asyncio.create_task(connection(), context=contextvars.Context())
    try:
        await asyncio.wait_for(started.wait(), WAIT)
        assert detached in asgi._DETACHED_TASKS
        # The connection ends before the operation does.
        close_thread_lane(connection_lane)
        release.set()
        lane, thread_name = await asyncio.wait_for(detached, WAIT)
    finally:
        release.set()
        if not detached.done():
            detached.cancel()
        await asyncio.gather(detached, return_exceptions=True)
    assert lane is not connection_lane and lane.name == "ws-detached:send"
    assert thread_name.startswith(f"{THREAD_NAME_PREFIX}ws-detached:send_")
    await asyncio.sleep(0)
    assert detached not in asgi._DETACHED_TASKS
    assert lane.closed
    assert thread_lane_report()["orphans"] == []


# /mcp request


async def test_handle_mcp_runs_on_an_mcp_lane(lane_db, monkeypatch):
    from twicc.mcp import identity, server
    from twicc.mcp.endpoint import handle_mcp, mcp_lifespan

    monkeypatch.setattr("twicc.mcp.server._session_manager", None)
    monkeypatch.setattr("twicc.mcp.server._external_manager", None)
    seen = {}
    envelope = {"exit_code": 0, "result": None, "error": None}

    async def execute(prepared, *, session_id, **kwargs):
        seen["lane"] = _current_lane()
        seen["thread"] = await sync_to_async(_thread_name)()
        return envelope

    monkeypatch.setattr(server, "execute_prepared", execute)
    headers = [
        (b"host", b"localhost"),
        (b"content-type", b"application/json"),
        (b"accept", b"application/json, text/event-stream"),
        (b"authorization", f"Bearer {identity.mint_session_token('caller')}".encode()),
    ]
    body = orjson.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "workspaces"}})
    async with mcp_lifespan():
        messages = await _run_http_root(handle_mcp, _http_scope("/mcp", headers), body)
    assert messages[0]["status"] == 200
    assert seen["lane"] is not None and seen["lane"].name == "mcp"
    assert seen["thread"].startswith(f"{THREAD_NAME_PREFIX}mcp_")
    assert seen["lane"].closed
    assert "mcp" not in _lane_names()


# External-MCP OAuth app


async def test_oauth_app_runs_on_an_mcp_oauth_lane(lane_db, settings, monkeypatch):
    from starlette.responses import Response

    from twicc.mcp.oauth import config as oauth_config
    from twicc.origin_gate import PublicOriginGate
    from twicc.synced_settings import RoutingSettingsSnapshot

    settings.TWICC_PASSWORD_HASH = "configured-password"
    values = {"mcpBaseUrl": MCP_BASE, "externalMcpEnabled": True}
    monkeypatch.setattr("twicc.synced_settings.read_routing_settings", lambda: RoutingSettingsSnapshot(values, True))
    monkeypatch.setattr(oauth_config, "read_routing_settings", lambda: RoutingSettingsSnapshot(values, True))
    seen = {}

    async def oauth_app(scope, receive, send):
        seen["lane"] = _current_lane()
        seen["thread"] = await sync_to_async(_thread_name)()
        await Response(status_code=204)(scope, receive, send)

    monkeypatch.setattr("twicc.mcp.oauth.routes.application", oauth_app)

    async def private_app(scope, receive, send):  # pragma: no cover - must not be reached
        raise AssertionError("the MCP host reached the private application")

    gate = PublicOriginGate(private_app, private_app)
    messages = await _run_http_root(gate, _http_scope("/mcp/oauth/register", [(b"host", b"mcp.example.com")]))
    assert messages[0]["status"] == 204
    assert seen["lane"] is not None and seen["lane"].name == "mcp-oauth"
    assert seen["thread"].startswith(f"{THREAD_NAME_PREFIX}mcp-oauth_")
    assert seen["lane"].closed
    assert "mcp-oauth" not in _lane_names()
