"""An unknown WebSocket message type gets no reply: the consumer logs it and does nothing."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from twicc import asgi


def test_an_unknown_message_type_gets_no_reply_and_runs_nothing(monkeypatch):
    manager = SimpleNamespace(kill_agent=AsyncMock())
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda provider: manager))
    consumer = asgi.WSConsumer()
    frames: list = []

    async def send_json(frame, close=False):
        frames.append(frame)

    consumer.send_json = send_json

    async def scenario():
        await consumer.receive_json({"type": "no_such_message", "session_id": "s1", "request_id": "r1"})
        while asgi._DETACHED_TASKS:
            await asyncio.gather(*list(asgi._DETACHED_TASKS), return_exceptions=True)

    with patch.object(asgi, "logger") as logger:
        asyncio.run(scenario())

    assert frames == []
    logger.warning.assert_called_once_with("Unknown WebSocket message type: %r", "no_such_message")
    manager.kill_agent.assert_not_called()
