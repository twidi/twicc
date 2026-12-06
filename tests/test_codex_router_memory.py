"""Codex SDK clients keep no consumed turn event and no closed client in memory.

Every test drives the REAL vendored SDK client (router, reader thread, request
path, turn handles) through TwiCC's wrappers. Only the app-server process is
fake: its stdout is an OS pipe that the test writes JSON-RPC lines into, and its
stdin answers the client's requests. Closing the client closes that pipe, so the
SDK reader thread meets end-of-file and calls ``fail_all`` exactly as when a real
app-server exits.

Memory is checked by counting live objects of one type after ``gc.collect()``,
never by comparing object graphs.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import os
import threading
import weakref
from collections import deque
from collections.abc import Iterator
from contextlib import aclosing, contextmanager
from types import SimpleNamespace
from typing import Any

import orjson
import pytest
from openai_codex import AsyncTurnHandle, CodexConfig, TextInput
from openai_codex._goal import _GoalOperationState
from openai_codex.async_client import AsyncCodexClient
from openai_codex.errors import InvalidRequestError, TransportClosedError
from openai_codex.models import Notification

from twicc.providers.codex import sdk_wrappers
from twicc.providers.codex.sdk_wrappers import (
    GLOBAL_NOTIFICATION_BACKLOG,
    TwiccAsyncCodex,
    TwiccAsyncThread,
    install_router_hygiene,
)


THREAD_ID = "thread-memory"
STEP_TIMEOUT = 10.0


# ---------------------------------------------------------------------------
# Fake app-server process
# ---------------------------------------------------------------------------


class _Stdin:
    """The app-server's stdin: every line the client writes goes to ``server.receive``."""

    def __init__(self, server: FakeAppServer) -> None:
        self._server = server

    def write(self, line: str) -> int:
        self._server.receive(orjson.loads(line))
        return len(line)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass


class FakeAppServer:
    """Plays a ``subprocess.Popen`` of ``codex app-server`` for ``CodexClient``."""

    def __init__(self) -> None:
        read_fd, write_fd = os.pipe()
        self.stdout = os.fdopen(read_fd, "r", encoding="utf-8")
        self._out = os.fdopen(write_fd, "w", encoding="utf-8")
        self._out_lock = threading.Lock()
        self.stdin = _Stdin(self)
        self.stderr = None
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.replies: list[dict[str, Any]] = []
        self.turn_ids: deque[str] = deque()
        # Notifications written before the ``turn/start`` response, built from the new turn id.
        self.before_turn_response: list = []
        self.turn_start_error: dict[str, Any] | None = None
        # Raised when the client writes the answer to a server request (its stdin is gone).
        self.reply_error: BaseException | None = None

    # -- client -> app-server ------------------------------------------------

    def receive(self, message: dict[str, Any]) -> None:
        if "method" not in message:
            if self.reply_error is not None:
                raise self.reply_error
            self.replies.append(message)   # the answer to a server request (approval)
            return
        method = message["method"]
        self.requests.append((method, message.get("params") or {}))
        if method == "turn/start":
            if self.turn_start_error is not None:
                self.emit({"id": message["id"], "error": self.turn_start_error})
                return
            turn_id = self.turn_ids.popleft()
            for build in self.before_turn_response:
                self.emit(build(turn_id))
            self.emit({"id": message["id"], "result": {"turn": {"id": turn_id, "items": [], "status": "inProgress"}}})
        elif method == "turn/interrupt":
            self.emit({"id": message["id"], "result": {}})
        else:
            raise AssertionError(f"unexpected request {method}")

    # -- app-server -> client ------------------------------------------------

    def emit(self, message: dict[str, Any]) -> None:
        with self._out_lock:
            if self._out.closed:
                return
            self._out.write(orjson.dumps(message).decode() + "\n")
            self._out.flush()

    # -- process API used by ``CodexClient.close`` ---------------------------

    def terminate(self) -> None:
        with self._out_lock:
            if not self._out.closed:
                self._out.close()   # end-of-file for the SDK reader thread

    def kill(self) -> None:
        self.terminate()

    def wait(self, timeout: float | None = None) -> int:
        return 0


def start_client(server: FakeAppServer, *, approval_handler=None, client_class=TwiccAsyncCodex):
    """A real SDK client wired to ``server`` (no process, no ``initialize`` round trip)."""
    codex = client_class(config=CodexConfig(codex_bin="/nonexistent/codex"))
    sync = codex._client._sync if client_class is TwiccAsyncCodex else codex._sync
    if approval_handler is not None:
        # As ``CodexAgent.__init__`` does: the handler is a bound method of the agent.
        sync._approval_handler = approval_handler
    sync._proc = server
    sync._start_reader_thread()
    if client_class is TwiccAsyncCodex:
        codex._initialized = True
    return codex


# ---------------------------------------------------------------------------
# Notification builders (shapes of real app-server 0.170 payloads)
# ---------------------------------------------------------------------------


def _turn(turn_id: str, status: str) -> dict[str, Any]:
    return {"completedAt": None, "durationMs": None, "error": None, "id": turn_id, "items": [],
            "itemsView": "notLoaded", "rootTurnId": turn_id, "startedAt": 1, "status": status}


def turn_started(turn_id: str) -> dict[str, Any]:
    return {"method": "turn/started", "params": {"threadId": THREAD_ID, "turn": _turn(turn_id, "inProgress")}}


def turn_completed(turn_id: str, status: str = "completed") -> dict[str, Any]:
    return {"method": "turn/completed", "params": {"threadId": THREAD_ID, "turn": _turn(turn_id, status)}}


def delta(turn_id: str, text: str) -> dict[str, Any]:
    return {"method": "item/agentMessage/delta",
            "params": {"delta": text, "itemId": "msg-1", "threadId": THREAD_ID, "turnId": turn_id}}


def item_completed(turn_id: str, text: str) -> dict[str, Any]:
    return {"method": "item/completed",
            "params": {"completedAtMs": 1, "item": {"id": "msg-1", "text": text, "type": "agentMessage"},
                       "threadId": THREAD_ID, "turnId": turn_id}}


def error_notification(turn_id: str, message: str) -> dict[str, Any]:
    return {"method": "error",
            "params": {"error": {"message": message}, "threadId": THREAD_ID, "turnId": turn_id, "willRetry": False}}


def rate_limits(limit_id: str) -> dict[str, Any]:
    return {"method": "account/rateLimits/updated", "params": {"rateLimits": {"limitId": limit_id, "planType": "pro"}}}


@contextmanager
def module_log() -> Iterator[list[logging.LogRecord]]:
    """Records of the ``sdk_wrappers`` logger, from DEBUG up.

    A handler on the logger itself: other tests can reconfigure logging (propagation,
    levels), which would hide the records from ``caplog``.
    """
    records: list[logging.LogRecord] = []
    handler = logging.Handler(logging.DEBUG)
    handler.emit = records.append
    module_logger = logging.getLogger("twicc.providers.codex.sdk_wrappers")
    previous_level, previous_disabled = module_logger.level, module_logger.disabled
    module_logger.addHandler(handler)
    module_logger.setLevel(logging.DEBUG)
    module_logger.disabled = False
    try:
        yield records
    finally:
        module_logger.removeHandler(handler)
        module_logger.setLevel(previous_level)
        module_logger.disabled = previous_disabled


def live_count(object_type: type) -> int:
    gc.collect()
    return sum(1 for obj in gc.get_objects() if type(obj) is object_type)


async def consume(handle: AsyncTurnHandle) -> list[Notification]:
    """Read a turn stream the way ``CodexAgent`` and the hermetic calls do."""
    async def read() -> list[Notification]:
        received = []
        async with aclosing(handle.stream()) as stream:
            async for event in stream:
                received.append(event)
        return received
    received = await asyncio.wait_for(read(), STEP_TIMEOUT)
    # The event loop still holds the last ``to_thread`` future (and its event) in a
    # scheduled callback until the next iterations: let it run before any census.
    for _ in range(3):
        await asyncio.sleep(0)
    return received


async def run_turn(
    thread: TwiccAsyncThread, server: FakeAppServer, turn_id: str, deltas: int, *, turnless_every: int | None = 10,
) -> list[Notification]:
    """One turn: ``deltas`` deltas, a turn-less notification every ``turnless_every`` deltas."""
    server.turn_ids.append(turn_id)
    handle = await asyncio.wait_for(thread.turn_with_policy(TextInput("go")), STEP_TIMEOUT)
    server.emit(turn_started(turn_id))
    for index in range(deltas):
        server.emit(delta(turn_id, f"d{index}"))
        if turnless_every is not None and index % turnless_every == 0:
            server.emit(rate_limits("codex"))
    server.emit(item_completed(turn_id, "done"))
    server.emit(turn_completed(turn_id))
    return await consume(handle)


class _Agent:
    """Stands for ``CodexAgent``: reachable from its client through the approval handler."""

    def __init__(self) -> None:
        self.codex = None
        self.current_turn = None
        self.server_requests: list[tuple[str, dict | None]] = []

    def on_server_request(self, method: str, params: dict | None) -> dict:
        self.server_requests.append((method, params))
        return {"decision": "accept"}


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------


def test_consumed_turn_events_and_closed_clients_are_released() -> None:
    """N turns on K successive agents: no consumed event stays, no closed client survives."""
    agents, turns, deltas = 3, 4, 40

    async def scenario() -> None:
        baseline = live_count(Notification)
        clients: list[weakref.ref] = []
        for agent_index in range(agents):
            server = FakeAppServer()
            agent = _Agent()
            codex = start_client(server, approval_handler=agent.on_server_request)
            agent.codex = codex
            thread = TwiccAsyncThread(codex, THREAD_ID)
            for turn_index in range(turns):
                # Not kept in a local: the census below counts live notifications.
                assert len(await run_turn(thread, server, f"turn-{agent_index}-{turn_index}", deltas)) == deltas + 3

            router = codex._client._sync._router
            # While the client lives: nothing of the finished turns, only the turn-less backlog.
            assert router._turn_states == {}
            assert router._turn_notifications == {}
            assert live_count(Notification) - baseline == router._global_notifications.qsize()
            assert router._global_notifications.qsize() <= GLOBAL_NOTIFICATION_BACKLOG

            # A handle built but never streamed, as ``CodexAgent`` keeps for a goal turn: its
            # subscription is alive when the transport closes.
            agent.current_turn = AsyncTurnHandle(codex, THREAD_ID, f"goal-turn-{agent_index}")
            await asyncio.wait_for(codex.close(), STEP_TIMEOUT)
            reader = codex._client._sync._reader_thread
            reader.join(STEP_TIMEOUT)
            assert not reader.is_alive()
            clients.append(weakref.ref(codex._client._sync))
            server.stdout.close()
            del codex, thread, agent, router, server, reader

        # Let the event loop run the callbacks of the last ``close()`` worker future.
        for _ in range(3):
            await asyncio.sleep(0)
        gc.collect()
        assert [ref() is None for ref in clients] == [True] * agents
        assert live_count(Notification) == baseline

    asyncio.run(scenario())


def test_close_drops_router_state_of_unread_turn_consumers() -> None:
    """A closed client that is still referenced keeps no turn event nor turn-less notification.

    The low-level ``turn_start()`` registers a turn consumer that nobody reads here.
    """
    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        server.turn_ids.append("low-level-turn")
        await asyncio.wait_for(codex._client.turn_start(THREAD_ID, "go"), STEP_TIMEOUT)
        server.emit(turn_started("low-level-turn"))
        for index in range(20):
            server.emit(delta("low-level-turn", f"d{index}"))
            server.emit(rate_limits(f"limit-{index}"))
        server.emit(turn_completed("low-level-turn"))
        router = codex._client._sync._router
        await _wait_until(lambda: router._turn_states.get("low-level-turn") is not None
                          and router._turn_states["low-level-turn"].completed)

        await asyncio.wait_for(codex.close(), STEP_TIMEOUT)

        assert router._turn_notifications == {}
        assert router._turn_states == {}
        assert router._global_notifications.qsize() == 0
        server.stdout.close()

    asyncio.run(scenario())


def test_turnless_notifications_keep_only_the_newest_without_blocking_the_reader() -> None:
    extra = 30

    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        for index in range(GLOBAL_NOTIFICATION_BACKLOG + extra):
            server.emit(rate_limits(f"limit-{index}"))
        # Written after them on the same pipe: their delivery proves the reader routed every
        # turn-less notification and never blocked.
        events = await run_turn(TwiccAsyncThread(codex, THREAD_ID), server, "turn-after", deltas=1, turnless_every=None)
        assert events[-1].method == "turn/completed"

        sync = codex._client._sync
        assert sync._router._global_notifications.qsize() == GLOBAL_NOTIFICATION_BACKLOG
        oldest_kept = await asyncio.wait_for(asyncio.to_thread(sync.next_notification), STEP_TIMEOUT)
        assert oldest_kept.payload.rate_limits.limit_id == f"limit-{extra}"
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_request_only_sdk_clients_are_freed_after_close() -> None:
    """Short-lived clients that never start a turn (titles, trust, commands, plugin install,
    rollout registration) use the SDK classes as they are: once closed, nothing holds them."""
    async def scenario() -> None:
        server = FakeAppServer()
        client = start_client(server, client_class=AsyncCodexClient)
        turnless = client._sync._router._global_notifications
        server.emit(delta("someone-elses-turn", "x"))
        server.emit(turn_completed("someone-elses-turn"))
        server.emit(rate_limits("codex"))   # last on the pipe: once queued, all lines were routed
        await _wait_until(lambda queue=turnless: queue.qsize() == 1)
        await asyncio.wait_for(client.close(), STEP_TIMEOUT)
        client._sync._reader_thread.join(STEP_TIMEOUT)
        ref = weakref.ref(client._sync)
        server.stdout.close()
        del client, server, turnless
        gc.collect()
        assert ref() is None

    asyncio.run(scenario())


async def _wait_until(predicate, timeout: float = STEP_TIMEOUT) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.001)


# ---------------------------------------------------------------------------
# Behaviour of the turn stream
# ---------------------------------------------------------------------------


def test_turn_stream_delivers_every_event_in_order() -> None:
    """Events sent before the ``turn/start`` response included, server requests answered on the way."""
    async def scenario() -> None:
        server = FakeAppServer()
        agent = _Agent()
        codex = start_client(server, approval_handler=agent.on_server_request)
        thread = TwiccAsyncThread(codex, THREAD_ID)
        server.turn_ids.append("turn-1")
        server.before_turn_response = [turn_started]

        handle = await asyncio.wait_for(thread.turn_with_policy(TextInput("go")), STEP_TIMEOUT)
        assert handle.id == "turn-1"
        server.emit(delta("turn-1", "Hel"))
        server.emit(rate_limits("codex"))
        server.emit({"id": "approval-1", "method": "item/commandExecution/requestApproval",
                     "params": {"threadId": THREAD_ID, "turnId": "turn-1", "itemId": "cmd-1", "command": "ls"}})
        server.emit(delta("other-turn", "not mine"))
        server.emit(delta("turn-1", "lo"))
        server.emit(error_notification("turn-1", "Selected model is at capacity."))
        server.emit(item_completed("turn-1", "Hello"))
        server.emit(turn_completed("turn-1"))
        server.emit(delta("turn-1", "after the end"))

        events = await consume(handle)

        assert [event.method for event in events] == [
            "turn/started", "item/agentMessage/delta", "item/agentMessage/delta",
            "error", "item/completed", "turn/completed",
        ]
        assert [event.payload.delta for event in events if event.method == "item/agentMessage/delta"] == ["Hel", "lo"]
        assert events[3].payload.error.message == "Selected model is at capacity."
        assert events[4].payload.item.root.text == "Hello"
        assert agent.server_requests == [("item/commandExecution/requestApproval",
                                          {"threadId": THREAD_ID, "turnId": "turn-1", "itemId": "cmd-1",
                                           "command": "ls"})]
        assert server.replies == [{"id": "approval-1", "result": {"decision": "accept"}}]
        turn_start = [params for method, params in server.requests if method == "turn/start"]
        assert turn_start == [{"threadId": THREAD_ID, "input": [{"type": "text", "text": "go"}]}]
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_interrupt_reaches_the_app_server_and_ends_the_stream() -> None:
    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        server.turn_ids.append("turn-1")
        handle = await TwiccAsyncThread(codex, THREAD_ID).turn_with_policy(TextInput("go"))
        server.emit(turn_started("turn-1"))
        server.emit(delta("turn-1", "partial"))

        await asyncio.wait_for(handle.interrupt(), STEP_TIMEOUT)
        server.emit(turn_completed("turn-1", status="interrupted"))
        events = await consume(handle)

        assert ("turn/interrupt", {"threadId": THREAD_ID, "turnId": "turn-1"}) in server.requests
        assert [event.method for event in events] == ["turn/started", "item/agentMessage/delta", "turn/completed"]
        assert events[-1].payload.turn.status.value == "interrupted"
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_transport_close_mid_turn_raises_transport_closed_error() -> None:
    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        server.turn_ids.append("turn-1")
        handle = await TwiccAsyncThread(codex, THREAD_ID).turn_with_policy(TextInput("go"))
        server.emit(turn_started("turn-1"))
        server.emit(delta("turn-1", "partial"))
        received = []

        async def read() -> None:
            async with aclosing(handle.stream()) as stream:
                async for event in stream:
                    received.append(event.method)
                    if event.method == "item/agentMessage/delta":
                        server.terminate()   # the app-server dies mid-turn

        with pytest.raises(TransportClosedError, match="Codex process closed stdout"):
            await asyncio.wait_for(read(), STEP_TIMEOUT)
        assert received == ["turn/started", "item/agentMessage/delta"]
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_turn_start_error_surfaces_and_leaves_no_router_state() -> None:
    async def scenario() -> None:
        server = FakeAppServer()
        codex = start_client(server)
        server.turn_start_error = {"code": -32600, "message": "thread not found"}

        with pytest.raises(InvalidRequestError, match="thread not found"):
            await asyncio.wait_for(TwiccAsyncThread(codex, THREAD_ID).turn_with_policy(TextInput("go")), STEP_TIMEOUT)

        router = codex._client._sync._router
        assert router._turn_states == {}
        assert router._turn_notifications == {}
        await codex.close()
        server.stdout.close()

    asyncio.run(scenario())


def test_approval_handler_failure_surfaces_logs_its_frames_and_frees_the_client() -> None:
    """The reader thread dies on an error that is not a transport close: the turn stream raises it, the log
    keeps its traceback, and the client is still freed."""
    class FailingAgent(_Agent):
        def on_server_request(self, method: str, params: dict | None) -> dict:
            raise RuntimeError("approval handler bug")

    async def scenario() -> weakref.ref:
        server = FakeAppServer()
        agent = FailingAgent()
        codex = start_client(server, approval_handler=agent.on_server_request)
        agent.codex = codex
        server.turn_ids.append("turn-1")
        handle = await TwiccAsyncThread(codex, THREAD_ID).turn_with_policy(TextInput("go"))
        server.emit(turn_started("turn-1"))
        server.emit({"id": "approval-1", "method": "item/commandExecution/requestApproval",
                     "params": {"threadId": THREAD_ID, "turnId": "turn-1", "itemId": "cmd-1"}})
        with pytest.raises(RuntimeError, match="approval handler bug"):
            await consume(handle)
        await codex.close()
        ref = weakref.ref(codex._client._sync)
        server.stdout.close()
        del codex, agent, handle, server
        for _ in range(3):
            await asyncio.sleep(0)
        return ref

    with module_log() as records:
        ref = asyncio.run(scenario())
    gc.collect()
    assert ref() is None
    reports = [record for record in records if "reader thread stopped" in record.getMessage()]
    assert [record.levelno for record in reports] == [logging.WARNING]
    assert "on_server_request" in reports[0].getMessage()
    assert "approval handler bug" in reports[0].getMessage()


class _LateExitAppServer(FakeAppServer):
    """An app-server whose process exits after ``close()`` returns (end-of-file comes later)."""

    def terminate(self) -> None:
        pass

    def kill(self) -> None:
        pass

    def exit_now(self) -> None:
        FakeAppServer.terminate(self)


def test_a_turn_still_streaming_at_close_ends_when_the_transport_fails_later() -> None:
    """``close()`` returns before the reader thread fails the turn: the streaming consumer must still
    get ``TransportClosedError`` instead of waiting forever."""
    async def scenario() -> None:
        server = _LateExitAppServer()
        codex = start_client(server)
        # ``close()`` gives the reader thread 0.5 s to end. Here it cannot end before
        # ``exit_now``: the wait always elapses, so a short one changes nothing.
        reader_thread = codex._client._sync._reader_thread
        wait_for_reader = reader_thread.join
        reader_thread.join = lambda timeout=None: wait_for_reader(timeout and 0.01)
        server.turn_ids.append("turn-1")
        handle = await TwiccAsyncThread(codex, THREAD_ID).turn_with_policy(TextInput("go"))
        server.emit(turn_started("turn-1"))
        seen: list[str] = []

        async def read() -> None:
            async with aclosing(handle.stream()) as stream:
                async for event in stream:
                    seen.append(event.method)

        reader = asyncio.create_task(read())
        await _wait_until(lambda: seen == ["turn/started"])
        await asyncio.wait_for(codex.close(), STEP_TIMEOUT)   # the turn is still streaming here
        server.exit_now()                                     # end-of-file: ``fail_all`` runs now
        with pytest.raises(TransportClosedError, match="Codex process closed stdout"):
            await asyncio.wait_for(reader, STEP_TIMEOUT)
        server.stdout.close()

    asyncio.run(scenario())


def test_a_reraised_transport_failure_does_not_keep_a_closed_client_alive() -> None:
    """One consumer raises the transport failure (its frames attach to the exception) while a handle that is
    never streamed is still alive: the closed client must still be freed."""
    async def scenario() -> weakref.ref:
        server = FakeAppServer()
        agent = _Agent()
        codex = start_client(server, approval_handler=agent.on_server_request)
        agent.codex = codex
        thread = TwiccAsyncThread(codex, THREAD_ID)
        agent.current_turn = AsyncTurnHandle(codex, THREAD_ID, "goal-turn")   # never streamed
        server.turn_ids.append("turn-1")
        handle = await thread.turn_with_policy(TextInput("go"))
        server.emit(turn_started("turn-1"))

        async def read(handle: AsyncTurnHandle, server: FakeAppServer) -> None:
            async with aclosing(handle.stream()) as stream:
                async for event in stream:
                    if event.method == "turn/started":
                        server.terminate()   # the app-server dies mid-turn

        with pytest.raises(TransportClosedError):
            await asyncio.wait_for(read(handle, server), STEP_TIMEOUT)
        await asyncio.wait_for(codex.close(), STEP_TIMEOUT)
        codex._client._sync._reader_thread.join(STEP_TIMEOUT)
        ref = weakref.ref(codex._client._sync)
        server.stdout.close()
        del codex, thread, agent, handle, server
        for _ in range(3):
            await asyncio.sleep(0)
        return ref

    ref = asyncio.run(scenario())
    gc.collect()
    assert ref() is None


@pytest.mark.parametrize("write_error", [BrokenPipeError(32, "Broken pipe"), ValueError("I/O operation on closed file.")])
def test_an_answer_that_cannot_be_written_at_close_is_logged_at_debug_level(write_error) -> None:
    async def scenario() -> None:
        server = FakeAppServer()
        agent = _Agent()
        codex = start_client(server, approval_handler=agent.on_server_request)
        server.turn_ids.append("turn-1")
        handle = await TwiccAsyncThread(codex, THREAD_ID).turn_with_policy(TextInput("go"))
        server.emit(turn_started("turn-1"))
        server.reply_error = write_error   # ``close()`` shut the app-server's stdin
        server.emit({"id": "approval-1", "method": "item/commandExecution/requestApproval",
                     "params": {"threadId": THREAD_ID, "turnId": "turn-1", "itemId": "cmd-1"}})
        with pytest.raises(type(write_error)):
            await consume(handle)
        await codex.close()
        server.stdout.close()

    with module_log() as records:
        asyncio.run(scenario())
    reports = [record for record in records if "reader thread stopped" in record.getMessage()]
    assert [record.levelno for record in reports] == [logging.DEBUG]


def test_installing_the_router_hygiene_twice_changes_nothing() -> None:
    codex = TwiccAsyncCodex(config=CodexConfig(codex_bin="/nonexistent/codex"))   # installs it once
    router = codex._client._sync._router
    fail_all, turnless = router.fail_all, router._global_notifications

    install_router_hygiene(codex._client._sync)

    assert router.fail_all is fail_all
    assert router._global_notifications is turnless


def test_a_gc_pass_while_copying_the_failure_does_not_break_fail_all(monkeypatch) -> None:
    """Copying the failure allocates, so a GC pass can run a turn-subscription finalizer that prunes
    ``_turn_states`` in the middle of ``fail_all``. The reader thread must not die on it."""
    codex = TwiccAsyncCodex(config=CodexConfig(codex_bin="/nonexistent/codex"))
    router = codex._client._sync._router

    class Holder:
        pass

    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        streaming = router.subscribe_turn("turn-alive")
        # The only subscriber of "turn-garbage" is unreachable garbage in a cycle: the next GC pass
        # finalizes it, and the finalizer deletes the turn's state from ``_turn_states``.
        holder = Holder()
        holder.subscription = router.subscribe_turn("turn-garbage")
        holder.cycle = holder
        del holder
        real_copy = sdk_wrappers.copy.copy

        def copy_with_gc_pass(obj):
            gc.collect()
            return real_copy(obj)

        monkeypatch.setattr(sdk_wrappers, "copy", SimpleNamespace(copy=copy_with_gc_pass))
        failure = TransportClosedError("closed")

        router.fail_all(failure)   # must not raise "dictionary changed size during iteration"
    finally:
        if gc_was_enabled:
            gc.enable()

    assert "turn-garbage" not in router._turn_states
    alive_events = list(router._turn_states["turn-alive"].events.values())
    assert [type(event) for event in alive_events] == [TransportClosedError]
    assert alive_events[0] is not failure
    assert [item is failure for item in router._global_notifications.queue] == [False]
    streaming.close()


def test_fail_all_never_holds_the_router_lock_while_failing_a_goal_route() -> None:
    """A goal route can hold its own lock while a GC pass runs a finalizer that takes the router lock:
    failing the goal route under the router lock could deadlock the reader thread."""
    codex = TwiccAsyncCodex(config=CodexConfig(codex_bin="/nonexistent/codex"))
    router = codex._client._sync._router
    router_lock_held: list[bool] = []

    class RecordingGoalRoute(_GoalOperationState):
        def fail(self, exc: BaseException) -> None:
            router_lock_held.append(router._lock._is_owned())
            super().fail(exc)

    goal_route = RecordingGoalRoute(thread_id=THREAD_ID)
    router._register_goal(goal_route)
    failure = TransportClosedError("closed")

    router.fail_all(failure)

    assert router_lock_held == [False]
    assert isinstance(goal_route._failure, TransportClosedError)
    assert goal_route._failure is not failure
    assert [item is failure for item in goal_route._notifications.queue] == [False]


def test_tracebacks_are_cleared_inside_exception_groups() -> None:
    codex = TwiccAsyncCodex(config=CodexConfig(codex_bin="/nonexistent/codex"))
    router = codex._client._sync._router
    try:
        raise ValueError("inner")
    except ValueError as inner_error:
        inner = inner_error
    group = BaseExceptionGroup("reader failed", [inner])
    assert inner.__traceback__ is not None

    router.fail_all(group)

    assert inner.__traceback__ is None
