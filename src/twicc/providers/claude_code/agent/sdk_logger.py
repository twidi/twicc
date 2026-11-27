"""
Raw SDK stream reader and message logger.

Always reads the raw stream received from the Claude CLI subprocess, so the
``command_lifecycle`` events the SDK parser drops reach the agent (see
``raw_stream.py``). In debug mode, also writes all messages sent to and
received from the CLI as raw JSON lines to a log file in
<data_dir>/logs/sdk/claude_code/.

Each session gets its own log file:
``<data_dir>/logs/sdk/claude_code/{session_id}.jsonl``
Each line is a JSON object with:
  - "direction": "sent" or "received"
  - "timestamp": ISO 8601 timestamp
  - "data": the raw message dict (exactly as the SDK sends/receives it)
"""

import json
import logging
import os
from collections.abc import AsyncIterable, AsyncIterator
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

from claude_agent_sdk import ClaudeSDKClient, CLIConnectionError
from claude_agent_sdk.types import Message

from twicc.core.enums import Provider
from twicc.paths import get_sdk_logs_dir

from .raw_stream import CommandLifecycle, parse_stream_message

logger = logging.getLogger(__name__)

# Resolve once at import time. The per-provider subdir keeps Claude Code
# and Codex SDK logs side by side under <data_dir>/logs/sdk/.
LOGS_DIR = get_sdk_logs_dir(Provider.CLAUDE_CODE.value)

# SDK message logging is only active in debug mode (TWICC_DEBUG set by devctl)
SDK_LOGGING_ENABLED = os.environ.get("TWICC_DEBUG", "").strip().lower() in ("1", "true", "yes")


def _get_log_path(session_id: str) -> Path:
    """Return the log file path for a given session."""
    return LOGS_DIR / f"{session_id}.jsonl"


def _write_log_line(log_path: Path, direction: str, data: Any) -> None:
    """Append a single JSON line to the log file.

    This is intentionally synchronous and simple: the SDK message loop is
    already async, and we want to minimize overhead. File I/O for a single
    short line is fast enough to not warrant async file writes.
    """
    line = {
        "direction": direction,
        "timestamp": datetime.now(UTC).isoformat(),
        "data": data,
    }
    try:
        with open(log_path, "a") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
    except Exception:
        logger.exception("Failed to write SDK log line to %s", log_path)


def patch_client(client: ClaudeSDKClient, session_id: str) -> None:
    """Monkeypatch a ClaudeSDKClient instance: raw stream parsing, and logging in debug mode.

    ``receive_messages()`` is always replaced on the *instance* (not the class): it reads the raw dicts in
    order and yields ``parse_stream_message(data)``, which keeps the ``command_lifecycle`` events the SDK
    parser drops (turn triggers, spec 2026-11-27-timeline-turn-triggers §6). Each raw dict is logged first
    when TWICC_DEBUG is set (by devctl); ``query()`` is patched for logging only then.

    Args:
        client: The SDK client instance to patch.
        session_id: The session ID (used for the log filename).
    """
    log_path: Path | None = None
    if SDK_LOGGING_ENABLED:
        log_path = _get_log_path(session_id)
        # Ensure the directory exists (should already, but be safe)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        logger.debug("SDK logger attached for session %s -> %s", session_id, log_path)
    else:
        logger.debug("SDK logging disabled (TWICC_DEBUG not set)")

    # --- Patch receive_messages ---
    # Original: iterates over self._query.receive_messages() and calls parse_message().
    # We intercept the raw dict before it is parsed.

    async def patched_receive_messages() -> AsyncIterator[Message | CommandLifecycle]:
        if not client._query:
            raise CLIConnectionError("Not connected. Call connect() first.")
        async for data in client._query.receive_messages():
            if log_path is not None:
                _write_log_line(log_path, "received", data)
            # Like the unpatched SDK, drop what parses to None (unknown / forward-compat types): yielding
            # None would inject a bogus "message" that the agent loop misreads as activity.
            message = parse_stream_message(data)
            if message is not None:
                yield message

    client.receive_messages = patched_receive_messages  # type: ignore[assignment]

    if log_path is None:
        return

    # --- Patch query ---
    # Original: serializes to JSON and writes to transport.
    # We intercept the dict/string before it's written.

    original_query = client.query

    async def patched_query(
        prompt: str | AsyncIterable[dict[str, Any]], session_id: str = "default"
    ) -> None:
        if isinstance(prompt, str):
            # SDK wraps strings into a message dict
            message = {
                "type": "user",
                "message": {"role": "user", "content": prompt},
                "parent_tool_use_id": None,
                "session_id": session_id,
            }
            _write_log_line(log_path, "sent", message)
            await original_query(prompt, session_id)
        else:
            # AsyncIterable[dict] — wrap it to log each message

            async def _logging_stream() -> AsyncIterator[dict[str, Any]]:
                async for msg in prompt:
                    _write_log_line(log_path, "sent", msg)
                    yield msg

            await original_query(_logging_stream(), session_id)

    client.query = patched_query  # type: ignore[assignment]
