"""The SDK debug logs keep each session file open between lines (one line per SDK message, deltas included)."""

import asyncio
import builtins
import resource
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest

from twicc.agent import sdk_debug_log
from twicc.providers.claude_code.agent import sdk_logger as claude_sdk_logger
from twicc.providers.codex.agent import sdk_logger as codex_sdk_logger


def _close_every_file():
    for path in tuple(sdk_debug_log._open_files):
        sdk_debug_log.close(path)
    sdk_debug_log._torn.clear()


@pytest.fixture(autouse=True)
def closed_files():
    _close_every_file()
    yield
    _close_every_file()


@pytest.fixture
def opens(monkeypatch):
    """Paths opened by the debug log module."""
    opened = []

    def counting_open(path, *args, **kwargs):
        opened.append(path)
        return builtins.open(path, *args, **kwargs)

    monkeypatch.setattr(sdk_debug_log, "open", counting_open, raising=False)
    return opened


def read_lines(path):
    return [orjson.loads(line) for line in path.read_bytes().splitlines()]


def test_lines_of_one_file_share_one_open_and_reach_the_disk_at_once(tmp_path, opens):
    path = tmp_path / "sub" / "session.jsonl"
    for index in range(5):
        sdk_debug_log.append_line(path, "received", {"index": index, "text": "é"})
        # Each line is on disk before the next one (tail -f, crash), without a close.
        assert [line["data"]["index"] for line in read_lines(path)] == list(range(index + 1))
    assert opens == [path]
    lines = read_lines(path)
    assert {line["direction"] for line in lines} == {"received"}
    assert all(line["timestamp"].endswith("+00:00") for line in lines)
    assert lines[0]["data"] == {"index": 0, "text": "é"}


def test_values_json_cannot_encode_are_written_as_strings(tmp_path):
    path = tmp_path / "session.jsonl"
    sdk_debug_log.append_line(path, "sent", {"path": tmp_path})
    assert read_lines(path)[0]["data"] == {"path": str(tmp_path)}


def test_the_least_recently_written_file_closes_past_the_bound_and_reopens_in_append(
    tmp_path, opens, monkeypatch,
):
    monkeypatch.setattr(sdk_debug_log, "MAX_OPEN_FILES", 2)
    first, second, third = (tmp_path / f"{name}.jsonl" for name in ("first", "second", "third"))
    sdk_debug_log.append_line(first, "received", 1)
    sdk_debug_log.append_line(second, "received", 2)
    sdk_debug_log.append_line(first, "received", 3)  # ``second`` is now the least recent
    sdk_debug_log.append_line(third, "received", 4)
    assert set(sdk_debug_log._open_files) == {first, third}
    sdk_debug_log.append_line(second, "received", 5)
    assert opens == [first, second, third, second]
    assert [line["data"] for line in read_lines(second)] == [2, 5]
    assert [line["data"] for line in read_lines(first)] == [1, 3]


def test_a_failed_write_drops_the_handle_and_the_next_line_reopens(tmp_path, opens):
    path = tmp_path / "session.jsonl"
    sdk_debug_log.append_line(path, "received", 1)
    sdk_debug_log._open_files[path].close()  # the next write raises
    sdk_debug_log.append_line(path, "received", 2)  # lost, logged, never raised
    sdk_debug_log.append_line(path, "received", 3)
    assert opens == [path, path]
    assert [line["data"] for line in read_lines(path)] == [1, 3]


def test_the_claude_stream_opens_its_log_once(tmp_path, opens, monkeypatch):
    monkeypatch.setattr(claude_sdk_logger, "SDK_LOGGING_ENABLED", True)
    monkeypatch.setattr(claude_sdk_logger, "LOGS_DIR", tmp_path)
    deltas = [{"type": "stream_event", "uuid": f"u{index}", "session_id": "s", "parent_tool_use_id": None,
               "event": {"type": "content_block_delta", "index": 0,
                         "delta": {"type": "text_delta", "text": f"word {index} "}}} for index in range(20)]

    class Query:
        async def receive_messages(self):
            for delta in deltas:
                yield delta

    client = SimpleNamespace(_query=Query(), query=AsyncMock())
    claude_sdk_logger.patch_client(client, "session-1")

    async def consume():
        return [message async for message in client.receive_messages()]

    assert len(asyncio.run(consume())) == 20
    path = tmp_path / "session-1.jsonl"
    assert opens == [path]
    assert [line["data"] for line in read_lines(path)] == deltas


def test_the_codex_stream_opens_its_log_once(tmp_path, opens, monkeypatch):
    monkeypatch.setattr(codex_sdk_logger, "SDK_LOGGING_ENABLED", True)
    monkeypatch.setattr(codex_sdk_logger, "LOGS_DIR", tmp_path)
    for index in range(20):
        event = SimpleNamespace(method="item/agentMessage/delta", payload={"delta": f"word {index} "})
        codex_sdk_logger.log_stream_event("thread-1", event)
    path = tmp_path / "thread-1.jsonl"
    assert opens == [path]
    lines = read_lines(path)
    assert [line["data"]["payload"]["delta"] for line in lines] == [f"word {index} " for index in range(20)]
    assert {line["data"]["method"] for line in lines} == {"item/agentMessage/delta"}


class ShortWriteFile:
    """A file whose writes stop at ``room`` bytes, like a disk that fills up (``os.write`` returns less)."""

    def __init__(self, real, room):
        self.real, self.room = real, room

    def write(self, data):
        count = min(len(data), self.room)
        self.room -= count
        return self.real.write(bytes(data[:count])) if count else 0

    def close(self):
        self.real.close()


@pytest.fixture
def logged(monkeypatch):
    """Messages of the module's ``logger.exception`` calls (independent of the global logging state)."""
    messages = []
    monkeypatch.setattr(sdk_debug_log.logger, "exception", lambda message, *args: messages.append(message % args))
    return messages


def test_a_short_write_is_logged_closes_the_file_and_the_next_line_starts_on_a_new_line(tmp_path, logged):
    path = tmp_path / "session.jsonl"
    sdk_debug_log.append_line(path, "received", 1)
    real = sdk_debug_log._open_files[path]
    sdk_debug_log._open_files[path] = ShortWriteFile(real, room=10)
    sdk_debug_log.append_line(path, "received", 2)  # 10 bytes reach the disk, then nothing
    assert logged == [f"Failed to write SDK log line to {path}"]
    assert path not in sdk_debug_log._open_files
    sdk_debug_log.append_line(path, "received", 3)
    lines = path.read_bytes().splitlines()
    assert len(lines) == 3
    assert orjson.loads(lines[0])["data"] == 1
    assert len(lines[1]) == 10  # the torn line, alone on its line
    assert orjson.loads(lines[2])["data"] == 3


def test_a_file_size_limit_is_a_logged_failure_not_a_silent_truncation(tmp_path, logged):
    """The reviewer's case: RLIMIT_FSIZE makes ``os.write`` write a part, then fail."""
    path = tmp_path / "session.jsonl"
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (300, hard))
    try:
        sdk_debug_log.append_line(path, "received", {"t": "a" * 50})
        sdk_debug_log.append_line(path, "received", {"t": "b" * 400})
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
    assert logged == [f"Failed to write SDK log line to {path}"]
    assert path in sdk_debug_log._torn
    sdk_debug_log.append_line(path, "received", {"t": "c"})
    lines = path.read_bytes().splitlines()
    assert orjson.loads(lines[0])["data"] == {"t": "a" * 50}
    assert orjson.loads(lines[-1])["data"] == {"t": "c"}


def test_integers_beyond_64_bits_keep_their_exact_digits(tmp_path):
    path = tmp_path / "session.jsonl"
    big, negative = 123456789012345678901, -(2**70)
    sdk_debug_log.append_line(path, "received", {"usage": {"tokens": big, "list": [negative, 1]}, "ok": 2**64 - 1})
    raw = path.read_bytes()
    assert b'"tokens":123456789012345678901' in raw
    assert b'"list":[-1180591620717411303424,1]' in raw
    assert orjson.loads(raw)["data"]["ok"] == 2**64 - 1
    # The stdlib reads the exact value back, as it wrote it before.
    import json  # noqa: PLC0415 - reading only, to check the digits survive exactly
    assert json.loads(raw)["data"]["usage"]["tokens"] == big
    assert json.loads(raw)["data"]["usage"]["list"] == [negative, 1]


def test_non_string_keys_are_written_as_strings(tmp_path):
    path = tmp_path / "session.jsonl"
    sdk_debug_log.append_line(path, "sent", {1: "one", 2**70: "big", "k": "v"})
    assert read_lines(path)[0]["data"] == {"1": "one", str(2**70): "big", "k": "v"}


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_the_agent_closes_its_log_file_when_it_dies(provider, tmp_path, monkeypatch):
    from unittest.mock import AsyncMock as Async

    from twicc.providers.helpers import AgentSettings

    if provider == "claude":
        from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent as Agent
        module = claude_sdk_logger
    else:
        from twicc.providers.codex.agent.agent import CodexAgent as Agent
        module = codex_sdk_logger
    monkeypatch.setattr(module, "SDK_LOGGING_ENABLED", True)
    monkeypatch.setattr(module, "LOGS_DIR", tmp_path)
    if provider == "claude":
        agent = Agent("session-1", "project", str(tmp_path), AgentSettings(), Async(), Async(), Async())
    else:
        agent = Agent("session-1", "project", str(tmp_path), AgentSettings(), Async(), None)
    path = tmp_path / "session-1.jsonl"
    other = tmp_path / "session-2.jsonl"
    sdk_debug_log.append_line(path, "received", 1)
    sdk_debug_log.append_line(other, "received", 1)

    asyncio.run(agent._transition_to_dead())

    assert path not in sdk_debug_log._open_files
    assert other in sdk_debug_log._open_files  # another session's file stays open
