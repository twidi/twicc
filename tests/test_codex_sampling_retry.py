"""A Codex turn waiting on a model-request retry shows the wait.

Codex retries a failed model request inside the turn. It announces the second
attempt and later ones on the stream (``willRetry: true``), never the first;
the first one is only in Codex's log database. Real case: a ``429 Too Many
Requests`` with a server-given delay kept a turn silent for seven minutes.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from openai_codex.generated.v2_all import ErrorNotification
from twicc.agent import AgentState
from twicc.agent.completion import CompletionController
from twicc.providers.codex import sampling_retry
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.codex.sampling_retry import (
    SamplingRetry,
    latest_logged_retry,
    parse_retry_warning,
    retry_from_notification,
    retry_label,
)

THREAD = "01a23682-9a84-7da2-9b38-f85aac8dcf29"

# The body of the warning (Codex >= 0.177), after its tracing span prefix:
# the message, then the fields in declaration order (``responses_retry.rs``
# ``log_retry``).
def _warning(retries=1, max_retries=5, delay="449.999771347s", status="429", request="Sampling"):
    status_field = f" http_status_code={status}" if status else ""
    return (
        f"retrying response stream turn_id=01a2370b-1367-7ae2-b8e2-3a708ac91279 request={request}"
        f" retries={retries} max_retries={max_retries} delay={delay} error_kind=RetryLimit{status_field}"
    )


WARNING_429 = _warning()


# ---------------------------------------------------------------------------
# Parsing and labels
# ---------------------------------------------------------------------------


def test_warning_gives_attempt_delay_and_status():
    retry = parse_retry_warning(WARNING_429, 1000.0)

    assert retry == SamplingRetry(
        announced_at=1000.0, retry_at=pytest.approx(1449.999771347), status=429, attempt=1, max_attempts=5,
    )


def test_warning_without_status_keeps_the_delay():
    retry = parse_retry_warning(_warning(retries=2, delay="3.5s", status=None), 10.0)

    assert (retry.retry_at, retry.status, retry.attempt, retry.max_attempts) == (13.5, None, 2, 5)


@pytest.mark.parametrize(("delay", "seconds"), [("250ms", 0.25), ("1.5s", 1.5), ("500µs", 0.0005), ("40ns", 4e-8)])
def test_every_duration_unit_is_read(delay, seconds):
    assert parse_retry_warning(_warning(delay=delay), 10.0).retry_at == pytest.approx(10.0 + seconds)


def test_other_wording_is_ignored():
    assert parse_retry_warning("stream disconnected - something else", 10.0) is None
    # The network wait of the same target has no attempt and no ``delay`` field.
    assert parse_retry_warning("stream connection failed; waiting to retry turn_id=t retry_delay=2s", 10.0) is None
    # A warning without a readable delay cannot give the time of the next attempt.
    assert parse_retry_warning(_warning(delay="unknown"), 10.0) is None


def test_notification_gives_attempt_without_delay():
    assert retry_from_notification("Reconnecting... 2/5", None, 5.0) == SamplingRetry(5.0, None, None, 2, 5)
    assert retry_from_notification("Reconnecting... waiting for network", 503, 5.0) == SamplingRetry(
        5.0, None, 503, None, None)


def _clock(epoch):
    return datetime.fromtimestamp(epoch).strftime("%H:%M")


def test_label_gives_the_time_of_the_next_attempt():
    retry = parse_retry_warning(WARNING_429, 1000.0)

    label, message = retry_label(retry, 1000.0)
    assert label == f"waiting after reaching a request limit, retrying around {_clock(retry.retry_at)}"
    assert message == {"key": "backend.codex.retryAfterRequestLimit", "params": {
        "time": _clock(retry.retry_at), "retry_at_ms": 1450000}}
    # The time does not move while the wait goes on: nothing to refresh.
    assert retry_label(retry, 1440.0) == (label, message)


def test_label_disappears_once_the_delay_is_over():
    assert retry_label(parse_retry_warning(WARNING_429, 1000.0), 1450.0) is None


def test_other_http_errors_keep_the_status_code():
    assert retry_label(SamplingRetry(0.0, 120.0, 503, 1, 5), 0.0) == (
        f"waiting after an HTTP 503 error, retrying at about {_clock(120.0)}",
        {"key": "backend.codex.retryAfterHttpError", "params": {
            "status": 503, "time": _clock(120.0), "retry_at_ms": 120000}},
    )


def test_label_without_status_or_delay():
    delayed = SamplingRetry(0.0, 120.0, None, 1, 5)
    assert retry_label(delayed, 0.0) == (
        f"waiting, retrying at about {_clock(120.0)}",
        {"key": "backend.codex.retryAfterDelay", "params": {"time": _clock(120.0), "retry_at_ms": 120000}},
    )
    assert retry_label(SamplingRetry(0.0, None, None, 2, 5), 0.0) == (
        "reconnecting (attempt 2 of 5)",
        {"key": "backend.codex.reconnectingAttempt", "params": {"attempt": 2, "max": 5}},
    )
    assert retry_label(SamplingRetry(0.0, None, None, None, None), 0.0) == (
        "reconnecting", {"key": "backend.codex.reconnecting", "params": {}},
    )


# ---------------------------------------------------------------------------
# Log database
# ---------------------------------------------------------------------------


def _log_database(path, rows):
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE logs (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, ts_nanos INTEGER NOT NULL,"
        " level TEXT NOT NULL, target TEXT NOT NULL, feedback_log_body TEXT, thread_id TEXT)"
    )
    connection.executemany(
        "INSERT INTO logs (ts, ts_nanos, level, target, feedback_log_body, thread_id) VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    connection.commit()
    connection.close()


@pytest.fixture
def codex_home(tmp_path, monkeypatch):
    monkeypatch.setattr(sampling_retry.provider_homes, "codex_home", lambda: SimpleNamespace(path=tmp_path))
    return tmp_path


def _retry_row(ts, body=WARNING_429, thread=THREAD, nanos=0):
    return (ts, nanos, "WARN", sampling_retry.RETRY_LOG_TARGET, f"session_loop{{thread_id={thread}}}: {body}", thread)


def test_reads_the_newest_retry_of_the_thread_after_since(codex_home):
    _log_database(codex_home / "logs_2.sqlite", [
        _retry_row(100, _warning(delay="60s", status="503")),
        _retry_row(200),
        # The network wait logged after it, same target: not a retry.
        _retry_row(250, "stream connection failed; waiting to retry turn_id=t retry_delay=2s"),
        _retry_row(300, thread="other-thread"),
        (400, 0, "INFO", "codex_core::client", "unrelated", THREAD),
    ])

    retry = latest_logged_retry(THREAD, 150.0)

    assert (retry.announced_at, retry.status, retry.attempt) == (200.0, 429, 1)


def test_a_retry_before_the_last_model_output_is_over(codex_home):
    _log_database(codex_home / "logs_2.sqlite", [_retry_row(200, nanos=400_000_000)])

    assert latest_logged_retry(THREAD, 200.5) is None
    assert latest_logged_retry(THREAD, 200.2).announced_at == pytest.approx(200.4)


def test_uses_the_newest_database_generation(codex_home):
    _log_database(codex_home / "logs_1.sqlite", [_retry_row(200)])
    _log_database(codex_home / "logs_10.sqlite", [])

    assert latest_logged_retry(THREAD, 0.0) is None


@pytest.mark.parametrize("content", [None, b"not a database", "other schema"])
def test_missing_or_unreadable_database_reads_nothing(codex_home, content):
    path = codex_home / "logs_2.sqlite"
    if content == "other schema":
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE something (id INTEGER)")
        connection.commit()
        connection.close()
    elif content is not None:
        path.write_bytes(content)

    assert latest_logged_retry(THREAD, 0.0) is None


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


def _agent():
    agent = CodexAgent.__new__(CodexAgent)
    agent.session_id = THREAD
    agent.last_activity = 0
    agent.state = AgentState.ASSISTANT_TURN
    agent._manual_compaction = False
    agent._subagent_wait_label_active = False
    agent._subagent_hold_active = False
    agent._live_subagents = {}
    agent._active_tools = {}
    agent.completion_controller = CompletionController(run_id="run")
    agent._completion_blocking_shells = ()
    agent._broadcast_process_label = AsyncMock()
    agent._spawn = lambda coroutine, name=None: coroutine.close()
    return agent


def _event(method, **payload):
    return SimpleNamespace(method=method, payload=SimpleNamespace(thread_id=THREAD, **payload))


def _will_retry(message="Reconnecting... 2/5", info=None):
    return SimpleNamespace(method="error", payload=ErrorNotification.model_validate({
        "error": {"message": message, "codexErrorInfo": info, "additionalDetails": None},
        "threadId": THREAD, "turnId": "turn-1", "willRetry": True,
    }))


async def _handle(agent, event):
    # Only the retry bookkeeping is under test: stop before the rest of the handler.
    agent._completion_activity = lambda **kwargs: None
    agent._completion_turn_outcomes = {}
    agent._completion_turn_stop_errors = {}
    agent._note_command_execution = lambda method, payload: None
    agent._clear_active_tools = AsyncMock()
    agent._broadcast_stream_event = AsyncMock()
    await agent._handle_stream_event(event)


def test_stream_announced_retry_shows_then_model_output_clears_it(monkeypatch):
    async def scenario():
        agent = _agent()
        agent._open_sampling_turn()

        await _handle(agent, _will_retry(info={"responseStreamDisconnected": {"httpStatusCode": 429}}))

        assert agent._sampling_retry.status == 429
        agent._broadcast_process_label.assert_awaited_once_with(
            "reconnecting (attempt 2 of 5)",
            {"key": "backend.codex.reconnectingAttempt", "params": {"attempt": 2, "max": 5}},
        )
        assert agent.current_status_label() == "reconnecting (attempt 2 of 5)"

        # The user's own message (a steer) is no model output: the wait goes on.
        user_item = SimpleNamespace(root=SimpleNamespace(type="userMessage", id=None, delivery=None, content=()))
        await _handle(agent, _event("item/started", item=user_item, turn_id="turn-1"))
        assert agent._sampling_retry is not None

        agent._broadcast_process_label.reset_mock()
        await _handle(agent, _event("item/agentMessage/delta", delta="Hi", item_id="m1"))

        assert agent._sampling_retry is None
        agent._broadcast_process_label.assert_awaited_once_with("")
        assert agent.current_status_label() is None

    asyncio.run(scenario())


class _Clock:
    """Fake time for the watcher: each wait moves the clock by its timeout."""

    def __init__(self, agent, monkeypatch, *, start=1000.0, stop_after=3, on_wait=None, on_read=None):
        self.now = start
        self.waits = []
        self.reads = []
        self.logged = None
        self.on_read = on_read
        monkeypatch.setattr("twicc.providers.codex.agent.agent.time.time", lambda: self.now)
        monkeypatch.setattr("twicc.providers.codex.agent.agent.latest_logged_retry", self._read)

        async def wait(timeout):
            self.waits.append(timeout)
            if on_wait is not None:
                await on_wait(self, len(self.waits))
            self.now += timeout
            if len(self.waits) >= stop_after:
                agent._sampling_turn_open = False

        agent._wait_retry_wake = wait

    def _read(self, thread_id, since):
        assert thread_id == THREAD
        self.reads.append(since)
        if self.on_read is not None:
            self.on_read(self, len(self.reads))
        return self.logged


def test_silent_first_retry_is_read_after_a_minute_then_rechecked_at_its_time(monkeypatch):
    async def scenario():
        agent = _agent()
        clock = _Clock(agent, monkeypatch, stop_after=3)
        clock.logged = parse_retry_warning(WARNING_429, 1001.0)
        agent._open_sampling_turn()

        await agent._watch_sampling_retries()

        # Read after 60 s of silence, then only at the retry time + 15 s.
        assert clock.waits[:2] == [60.0, pytest.approx(405.999771347)]
        assert clock.reads == [1000.0, 1000.0]
        labels = [call.args[0] for call in agent._broadcast_process_label.await_args_list]
        assert labels == [f"waiting after reaching a request limit, retrying around {_clock(1450.0)}", ""]
        # No new failure at the retry time: the attempt is in flight.
        assert agent._sampling_retry is None

    asyncio.run(scenario())


def test_fruitless_reads_back_off_and_a_running_tool_skips_the_read(monkeypatch):
    async def scenario():
        agent = _agent()

        async def on_wait(clock, count):
            if count == 3:
                agent._active_tools = {"exec-1": {"name": "shell", "input": {}}}

        clock = _Clock(agent, monkeypatch, stop_after=4, on_wait=on_wait)
        # A short retry is a normal one: never shown.
        clock.logged = parse_retry_warning(_warning(delay="2s"), 1001.0)
        agent._open_sampling_turn()

        await agent._watch_sampling_retries()

        assert clock.waits == [60.0, 120.0, 240.0, 480.0]
        assert clock.reads == [1000.0, 1000.0]
        assert agent._sampling_retry is None
        agent._broadcast_process_label.assert_not_awaited()

    asyncio.run(scenario())


def test_model_output_pushes_the_read_back(monkeypatch):
    async def scenario():
        agent = _agent()

        async def on_wait(clock, count):
            if count == 1:
                clock.now = 1030.0
                await agent._note_model_output()
                clock.now = 1000.0  # the wait itself still ends at its timeout

        clock = _Clock(agent, monkeypatch, stop_after=3, on_wait=on_wait)
        agent._open_sampling_turn()

        await agent._watch_sampling_retries()

        assert clock.waits[:2] == [60.0, 30.0]
        assert clock.reads == [1030.0]

    asyncio.run(scenario())


def test_stream_announcement_reads_at_once(monkeypatch):
    async def scenario():
        agent = _agent()
        clock = _Clock(agent, monkeypatch, stop_after=1)
        clock.logged = parse_retry_warning(WARNING_429, 1000.5)
        agent._open_sampling_turn()

        await _handle(agent, _will_retry())
        await agent._watch_sampling_retries()

        assert clock.reads == [1000.0]
        # The logged delay completed the delay-less announcement.
        assert agent._sampling_retry.retry_at == pytest.approx(1450.499771347)
        assert clock.waits == [pytest.approx(465.499771347)]

    asyncio.run(scenario())


def test_announcement_during_a_read_is_not_lost_and_gets_a_follow_up(monkeypatch):
    async def scenario():
        agent = _agent()

        def on_read(clock, count):
            if count == 1:
                # The stream announces a retry while the first read runs.
                agent._sampling_retry = SamplingRetry(clock.now, None, None, 2, 5)
                agent._request_retry_read()

        clock = _Clock(agent, monkeypatch, stop_after=3, on_read=on_read)
        agent._open_sampling_turn()

        await agent._watch_sampling_retries()

        # Read 1 after 60 s; read 2 at once (the request survived read 1);
        # read 3 three seconds later (Codex may write its row late); then the
        # usual doubled wait.
        assert clock.waits == [60.0, 3.0, 240.0]
        assert clock.reads == [1000.0, 1000.0, 1000.0]

    asyncio.run(scenario())


def test_subagent_retry_is_ignored():
    async def scenario():
        agent = _agent()
        agent._open_sampling_turn()
        event = _will_retry()
        event.payload.thread_id = "child-thread"

        await _handle(agent, event)

        assert agent._sampling_retry is None
        agent._broadcast_process_label.assert_not_awaited()

    asyncio.run(scenario())


def test_retry_label_wins_over_other_labels_then_falls_back():
    async def scenario():
        agent = _agent()
        del agent._broadcast_process_label  # the real broadcast path
        agent._broadcast_stream_event = AsyncMock()
        agent._open_sampling_turn()
        agent._manual_compaction = True
        retry = SamplingRetry(time.time(), time.time() + 300, 429, 1, 5)
        await agent._note_sampling_retry(retry)
        expected = retry_label(retry, time.time())

        # A subagent or compaction path broadcasts its own label: the retry stays.
        await agent._broadcast_process_label("")

        labels = [call.args[0]["label"] for call in agent._broadcast_stream_event.await_args_list]
        assert labels == [expected[0], expected[0]]
        assert agent.current_status_label() == expected[0]

        # The model speaks: the line falls back to the compaction label.
        await agent._note_model_output()
        assert agent._broadcast_stream_event.await_args_list[-1].args[0]["label"] == "compacting"

    asyncio.run(scenario())


def test_logged_delay_completes_a_stream_announcement():
    async def scenario():
        agent = _agent()
        agent._open_sampling_turn()
        await agent._note_sampling_retry(SamplingRetry(2000.5, None, 429, 2, 5))
        await agent._note_sampling_retry(SamplingRetry(2000.0, 2000.0 + 300, 429, 2, 5))

        assert agent._sampling_retry.retry_at == 2300.0

        # An older logged retry never replaces a newer stream announcement.
        await agent._note_sampling_retry(SamplingRetry(2010.0, None, None, 3, 5))
        await agent._note_sampling_retry(SamplingRetry(2001.0, 2400.0, 429, 2, 5))
        assert agent._sampling_retry.attempt == 3

    asyncio.run(scenario())


def test_turn_end_and_stop_drop_the_retry():
    async def scenario():
        agent = _agent()
        agent._open_sampling_turn()
        await agent._note_sampling_retry(SamplingRetry(0.0, None, None, 2, 5))

        await _handle(agent, _event("turn/completed", turn=SimpleNamespace(id="turn-1", status="completed")))

        assert agent._sampling_retry is None and not agent._sampling_turn_open
        assert agent._broadcast_process_label.await_args_list[-1].args == ("",)

        agent._open_sampling_turn()
        await agent._note_sampling_retry(SamplingRetry(0.0, None, None, 2, 5))
        agent._stop_sampling_retry_watch()
        assert agent.current_status_label() is None

    asyncio.run(scenario())
