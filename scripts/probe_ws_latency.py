#!/usr/bin/env python3
"""End-to-end WebSocket latency probe of a running TwiCC backend.

Opens several UI sockets (``/ws/``) and one native speech socket
(``/ws/tts/``) on a backend, sends small requests at a fixed pace, and
measures every round trip. Made for the thread-lanes A/B (lanes on / off) on
a worktree backend during its startup load.

Usage:
    uv run python scripts/probe_ws_latency.py --url ws://127.0.0.1:3501 \
        --seconds 600 --json /tmp/probe-lanes-on.json

What each socket sends, and what each measure covers:

- ``/ws/`` (``--ui-connections``, default 3). The connect time runs from the
  connection attempt to the first ``active_processes`` frame (the consumer
  reads the hidden sessions and the active processes on its way there).
  ``{"type": "ping"}`` every second: the heartbeat transport answers it in its
  reader, before the consumer (event loop only). ``validate_usage_dump_path``
  every 2 seconds: the consumer answers it after one ``sync_to_async`` call
  (event loop, consumer and the thread that runs sync code: a lane, or the
  shared thread with lanes off).
- ``/ws/tts/`` (one connection). ``open``, then ``ping`` every second with an
  increasing ``seq``; the reply is the ``pong`` frame with that ``ack_seq``.
  The probe sends no session cookie, so ``authorize_scope`` loads no Django
  session: this round trip measures the event loop and the consumer only.

The probe authenticates nothing: the backend must accept a direct loopback
connection without a password (a worktree backend started by ``devctl.py``,
or an instance without a password).

Replies of one kind come back in order on one socket, so each kind is matched
first in, first out. A request that gets no reply before the end of the run
is counted in ``unanswered``. A refused or dropped socket is retried after
one second; each failure goes to ``disconnects`` (so a probe started before
the backend listens records its refused attempts there), and each successful
reconnection is a new connect sample.

The JSON output holds, per measure: count, p50, p95, p99 and max in
milliseconds, plus the same figures per minute of the run.
"""

import argparse
import asyncio
import sys
import uuid
from collections import deque
from pathlib import Path
from time import monotonic, time

import orjson
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

PING_INTERVAL = 1.0
VALIDATE_INTERVAL = 2.0
NATIVE_PING_INTERVAL = 1.0
RECONNECT_DELAY = 1.0
# After the deadline, the probe stops sending and waits this long for the replies in flight.
DRAIN_SECONDS = 10.0
NATIVE_PROTOCOL = 1


def percentile(ordered: list[float], fraction: float) -> float:
    """Nearest-rank percentile of an ascending list."""
    rank = max(1, -(-len(ordered) * fraction // 1))
    return ordered[int(rank) - 1]


def summary(samples: list[float]) -> dict:
    ordered = sorted(samples)
    if not ordered:
        return {"count": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None, "max_ms": None}
    return {
        "count": len(ordered),
        "p50_ms": round(percentile(ordered, 0.50), 2),
        "p95_ms": round(percentile(ordered, 0.95), 2),
        "p99_ms": round(percentile(ordered, 0.99), 2),
        "max_ms": round(ordered[-1], 2),
    }


class Measure:
    """Round trips of one kind, with the second of the run each one ended at."""

    def __init__(self, name: str, started: float):
        self.name = name
        self.started = started
        self.samples: list[tuple[float, float]] = []  # (elapsed seconds, latency ms)
        self.unanswered = 0

    def add(self, latency_ms: float) -> None:
        self.samples.append((monotonic() - self.started, latency_ms))

    def report(self) -> dict:
        per_minute: dict[int, list[float]] = {}
        for elapsed, latency in self.samples:
            per_minute.setdefault(int(elapsed // 60), []).append(latency)
        return {
            **summary([latency for _, latency in self.samples]),
            "unanswered": self.unanswered,
            "per_minute": [{"minute": minute, **summary(values)} for minute, values in sorted(per_minute.items())],
        }


class Probe:
    def __init__(self, base_url: str, seconds: float, ui_connections: int, dump_path: str):
        self.base_url = base_url.rstrip("/")
        self.seconds = seconds
        self.ui_connections = ui_connections
        self.dump_path = dump_path
        self.started = monotonic()
        self.started_at = time()
        self.deadline = self.started + seconds
        self.connect = Measure("ui_connect_to_active_processes", self.started)
        self.ping = Measure("ui_heartbeat_ping", self.started)
        self.validate = Measure("ui_validate_usage_dump_path", self.started)
        self.native_open = Measure("native_connect_to_opened_session", self.started)
        self.native_ping = Measure("native_ping", self.started)
        self.disconnects: list[dict] = []
        self.errors: list[dict] = []

    def remaining(self) -> float:
        return self.deadline - monotonic()

    def note_drop(self, socket_name: str, error: BaseException) -> None:
        self.disconnects.append({
            "socket": socket_name,
            "at_s": round(monotonic() - self.started, 2),
            "error": f"{type(error).__name__}: {error}",
        })

    async def run(self) -> None:
        tasks = [asyncio.create_task(self._ui_socket(index)) for index in range(self.ui_connections)]
        tasks.append(asyncio.create_task(self._native_socket()))
        await asyncio.gather(*tasks)

    # ── /ws/ ────────────────────────────────────────────────────────────────

    async def _ui_socket(self, index: int) -> None:
        name = f"ui-{index}"
        while self.remaining() > 0:
            attempt = monotonic()
            try:
                async with connect(f"{self.base_url}/ws/", max_size=None, ping_interval=None,
                                   open_timeout=max(1.0, self.remaining())) as websocket:
                    await self._ui_session(websocket, attempt)
                return
            except (OSError, ConnectionClosed, TimeoutError) as error:
                self.note_drop(name, error)
                await asyncio.sleep(min(RECONNECT_DELAY, max(0.0, self.remaining())))

    async def _ui_session(self, websocket, attempt: float) -> None:
        pings: deque[float] = deque()
        validations: deque[float] = deque()
        connected = asyncio.Event()

        async def reader() -> None:
            async for raw in websocket:
                message = orjson.loads(raw)
                kind = message.get("type") if isinstance(message, dict) else None
                now = monotonic()
                if kind == "active_processes" and not connected.is_set():
                    self.connect.add((now - attempt) * 1000)
                    connected.set()
                elif kind == "pong" and pings:
                    self.ping.add((now - pings.popleft()) * 1000)
                elif kind == "usage_dump_path_validated" and validations:
                    self.validate.add((now - validations.popleft()) * 1000)
                elif kind == "auth_failure":
                    raise RuntimeError("the backend refused the connection (auth_failure): it needs a password")

        async def every(interval: float, payload: bytes, pending: deque[float]) -> None:
            next_at = monotonic()
            while True:
                pending.append(monotonic())
                await websocket.send(payload.decode())
                next_at += interval
                await asyncio.sleep(max(0.0, next_at - monotonic()))

        reading = asyncio.create_task(reader())
        senders: list[asyncio.Task] = []
        try:
            await self._until(reading, connected.wait())
            if connected.is_set():
                senders = [
                    asyncio.create_task(every(PING_INTERVAL, orjson.dumps({"type": "ping"}), pings)),
                    asyncio.create_task(every(VALIDATE_INTERVAL, orjson.dumps(
                        {"type": "validate_usage_dump_path", "file_path": self.dump_path}), validations)),
                ]
                await self._until(reading, *senders)
                await self._stop(senders)
                await self._drain(reading, lambda: not pings and not validations)
        finally:
            await self._stop(senders)
            # Requests still in flight after the drain never got a reply.
            if not connected.is_set():
                self.connect.unanswered += 1
            self.ping.unanswered += len(pings)
            self.validate.unanswered += len(validations)
            reading.cancel()
            result = (await asyncio.gather(reading, return_exceptions=True))[0]
            if isinstance(result, RuntimeError):
                raise SystemExit(str(result))

    # ── /ws/tts/ ────────────────────────────────────────────────────────────

    async def _native_socket(self) -> None:
        name = "native"
        while self.remaining() > 0:
            attempt = monotonic()
            try:
                async with connect(f"{self.base_url}/ws/tts/", max_size=None, ping_interval=None,
                                   open_timeout=max(1.0, self.remaining())) as websocket:
                    await self._native_session(websocket, attempt)
                return
            except (OSError, ConnectionClosed, TimeoutError) as error:
                self.note_drop(name, error)
                await asyncio.sleep(min(RECONNECT_DELAY, max(0.0, self.remaining())))

    async def _native_session(self, websocket, attempt: float) -> None:
        pending: dict[int, float] = {}
        opened = asyncio.Event()
        seq = 1

        async def reader() -> None:
            async for raw in websocket:
                message = orjson.loads(raw)
                kind = message.get("type") if isinstance(message, dict) else None
                now = monotonic()
                if kind == "opened_session" and not opened.is_set():
                    self.native_open.add((now - attempt) * 1000)
                    opened.set()
                elif kind == "pong":
                    sent = pending.pop(message.get("ack_seq"), None)
                    if sent is not None:
                        self.native_ping.add((now - sent) * 1000)
                elif kind == "error":
                    self.errors.append({"socket": "native", "at_s": round(now - self.started, 2),
                                        "code": message.get("code"), "message": message.get("message")})
                    if message.get("code") == "unauthorized":
                        raise RuntimeError("the backend refused the native socket (unauthorized): it needs a password")

        async def pinger() -> None:
            nonlocal seq
            next_at = monotonic()
            while True:
                next_at += NATIVE_PING_INTERVAL
                await asyncio.sleep(max(0.0, next_at - monotonic()))
                seq += 1
                pending[seq] = monotonic()
                await websocket.send(orjson.dumps({"protocol": NATIVE_PROTOCOL, "type": "ping", "seq": seq}).decode())

        reading = asyncio.create_task(reader())
        sender: asyncio.Task | None = None
        try:
            await websocket.send(orjson.dumps({
                "protocol": NATIVE_PROTOCOL, "type": "open", "seq": seq, "client_id": str(uuid.uuid4()),
            }).decode())
            await self._until(reading, opened.wait())
            if opened.is_set():
                sender = asyncio.create_task(pinger())
                await self._until(reading, sender)
                await self._stop([sender])
                await self._drain(reading, lambda: not pending)
        finally:
            if sender is not None:
                await self._stop([sender])
            if not opened.is_set():
                self.native_open.unanswered += 1
            self.native_ping.unanswered += len(pending)
            reading.cancel()
            result = (await asyncio.gather(reading, return_exceptions=True))[0]
            if isinstance(result, RuntimeError):
                raise SystemExit(str(result))

    # ── shared ──────────────────────────────────────────────────────────────

    @staticmethod
    async def _stop(tasks: list[asyncio.Task]) -> None:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    @staticmethod
    async def _drain(reading: asyncio.Task, empty) -> None:
        """Let the reader collect the replies in flight, for at most ``DRAIN_SECONDS``."""
        end = monotonic() + DRAIN_SECONDS
        while not empty() and not reading.done() and monotonic() < end:
            await asyncio.sleep(0.05)

    async def _until(self, reading: asyncio.Task, *awaitables) -> None:
        """Wait for the awaitables, the deadline, or the reader's end (a dropped socket raises)."""
        waits = [asyncio.ensure_future(item) for item in awaitables]
        try:
            done, _ = await asyncio.wait([reading, *waits], timeout=max(0.0, self.remaining()),
                                         return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in waits:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)
        if reading in done:
            error = reading.exception()
            if isinstance(error, RuntimeError):
                raise SystemExit(str(error))
            raise error if error is not None else ConnectionClosed(None, None)
        for task in waits:
            if task in done and not task.cancelled() and task.exception() is not None:
                raise task.exception()

    def report(self) -> dict:
        return {
            "url": self.base_url,
            "seconds": self.seconds,
            "ui_connections": self.ui_connections,
            "started_at": self.started_at,
            "measures": {measure.name: measure.report() for measure in (
                self.connect, self.ping, self.validate, self.native_open, self.native_ping)},
            "disconnects": self.disconnects,
            "native_errors": self.errors,
        }


def print_table(report: dict) -> None:
    print(f"{'measure':36} {'count':>6} {'p50':>9} {'p95':>9} {'p99':>9} {'max':>9} {'unans.':>6}")
    for name, values in report["measures"].items():
        cells = [f"{values[key]:9.2f}" if values[key] is not None else f"{'-':>9}"
                 for key in ("p50_ms", "p95_ms", "p99_ms", "max_ms")]
        print(f"{name:36} {values['count']:6d} {' '.join(cells)} {values['unanswered']:6d}")
    print(f"disconnects: {len(report['disconnects'])}  native errors: {len(report['native_errors'])}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", required=True, help="backend base URL, e.g. ws://127.0.0.1:3501")
    parser.add_argument("--seconds", type=float, default=600.0, help="run duration (default 600)")
    parser.add_argument("--ui-connections", type=int, default=3, help="number of /ws/ sockets (default 3)")
    parser.add_argument("--dump-path", default=str(Path(__file__).resolve().parent / "probe-dump.json"),
                        help="file_path sent with validate_usage_dump_path (never written)")
    parser.add_argument("--json", type=Path, help="write the full report to this file")
    args = parser.parse_args()

    probe = Probe(args.url, args.seconds, args.ui_connections, args.dump_path)
    asyncio.run(probe.run())
    report = probe.report()
    print_table(report)
    if args.json:
        args.json.write_bytes(orjson.dumps(report, option=orjson.OPT_INDENT_2))
        print(f"report: {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
