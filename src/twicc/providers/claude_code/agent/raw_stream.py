"""Parse the raw Claude SDK stream, keeping the ``command_lifecycle`` events the SDK parser drops.

The SDK ``parse_message`` returns None for ``command_lifecycle``. The turn trigger tracker needs it, in stream
order with the parsed messages (spec ``docs/plans/2026-11-27-timeline-turn-triggers-design.md`` §6, class B).
"""

from __future__ import annotations

from typing import NamedTuple

from claude_agent_sdk._internal.message_parser import parse_message
from claude_agent_sdk.types import Message


class CommandLifecycle(NamedTuple):
    """A ``command_lifecycle`` stream event: a command (a prompt line) started, completed or was cancelled."""

    command_uuid: str
    state: str
    wakeup_source: str | None


def parse_stream_message(data: dict) -> Message | CommandLifecycle | None:
    """Return a ``CommandLifecycle`` for a well-formed ``command_lifecycle`` dict, else the SDK parse result."""
    if isinstance(data, dict) and data.get("type") == "command_lifecycle":
        command_uuid = data.get("command_uuid")
        state = data.get("state")
        if isinstance(command_uuid, str) and isinstance(state, str):
            wakeup_source = data.get("wakeup_source")
            return CommandLifecycle(command_uuid, state, wakeup_source if isinstance(wakeup_source, str) else None)
    return parse_message(data)
