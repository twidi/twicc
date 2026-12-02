"""A switch to hybrid CLI mode broadcasts the session row like every other mutation.

The row is read after the ``hybrid`` write, and a hidden session is never broadcast: a hidden
session must not reach any client through a ``session_updated`` frame.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from twicc import asgi
from twicc.agent import send_lanes
from twicc.core.services import session_update
from twicc.providers import db_writer

SESSION_ID = "7a1b2c3d-0000-4000-8000-0000000000bb"
PROJECT_ID = "hybrid-switch-hidden-project"


@pytest.fixture(autouse=True)
def _clean_lanes():
    send_lanes._reset_for_tests()
    yield
    send_lanes._reset_for_tests()


@pytest.fixture
def switch(transactional_db, tmp_path, monkeypatch):
    from twicc.core.models import Project, Session

    project = Project.objects.create(id=PROJECT_ID, directory=str(tmp_path))
    Session.objects.create(
        id=SESSION_ID, project=project, provider="claude_code", file_path=f"{SESSION_ID}.jsonl",
        created_at="2026-12-02T10:00:00Z", user_message_count=1,
    )
    manager = SimpleNamespace(kill_agent=AsyncMock(return_value=False))
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda provider: manager))
    layer = SimpleNamespace(group_send=AsyncMock())
    monkeypatch.setattr(session_update, "get_channel_layer", lambda: layer)
    consumer = asgi.WSConsumer()
    consumer.channel_layer = layer
    return SimpleNamespace(consumer=consumer, layer=layer)


def _session_frames(layer):
    return [
        call.args[1]["data"] for call in layer.group_send.await_args_list
        if call.args[1]["data"]["type"] == "session_updated"
    ]


@pytest.mark.asyncio
async def test_a_hidden_session_switched_to_hybrid_is_not_broadcast(switch):
    from twicc.core.models import Session

    await Session.objects.filter(id=SESSION_ID).aupdate(hidden=True)
    db_writer.start_db_writer()
    try:
        await switch.consumer._run_switch_hybrid(SESSION_ID)
    finally:
        await db_writer.stop_db_writer()
    assert await Session.objects.filter(id=SESSION_ID, hybrid=True).aexists()
    assert _session_frames(switch.layer) == []


@pytest.mark.asyncio
async def test_a_visible_session_switched_to_hybrid_is_broadcast_once_with_the_flag(switch):
    db_writer.start_db_writer()
    try:
        await switch.consumer._run_switch_hybrid(SESSION_ID)
    finally:
        await db_writer.stop_db_writer()
    frames = _session_frames(switch.layer)
    assert [(frame["session"]["id"], frame["session"]["hybrid"]) for frame in frames] == [(SESSION_ID, True)]
