"""An unknown WebSocket message type gets no reply: the consumer logs it."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

from twicc import asgi


def test_an_unknown_message_type_gets_no_reply():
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
