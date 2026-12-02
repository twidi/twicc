"""A send to a client that already left is a normal end of connection, not an error."""

from __future__ import annotations

import asyncio
import logging

import pytest
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from uvicorn.protocols.utils import ClientDisconnected

from twicc import asgi
from twicc.websocket_transport import TransportClosedError


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.levels = []

    def emit(self, record):
        self.levels.append(record.levelname)


@pytest.fixture
def asgi_log(monkeypatch):
    """The levels ``twicc.asgi`` logs (the ``twicc`` logger does not propagate to caplog)."""
    logger = logging.getLogger("twicc.asgi")
    handler = _Records()
    monkeypatch.setattr(logger, "disabled", False)
    monkeypatch.setattr(logger, "level", logging.DEBUG)
    logger.addHandler(handler)
    yield handler.levels
    logger.removeHandler(handler)


def _send_raising(monkeypatch, error):
    async def send_json(self, content, close=False):
        raise error

    monkeypatch.setattr(AsyncJsonWebsocketConsumer, "send_json", send_json)


@pytest.mark.parametrize("error", [ClientDisconnected(), TransportClosedError("WebSocket transport is closed")])
def test_a_send_to_a_client_that_left_logs_no_error(monkeypatch, asgi_log, error):
    _send_raising(monkeypatch, error)
    asyncio.run(asgi.WSConsumer().send_json({"type": "ping"}))
    assert asgi_log == ["DEBUG"]


def test_any_other_send_failure_is_still_logged_as_an_error(monkeypatch, asgi_log):
    _send_raising(monkeypatch, RuntimeError("boom"))
    asyncio.run(asgi.WSConsumer().send_json({"type": "ping"}))
    assert asgi_log == ["ERROR"]


def test_the_closed_transport_error_is_still_an_os_error():
    assert issubclass(TransportClosedError, OSError)
