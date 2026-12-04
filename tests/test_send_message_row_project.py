"""Existing sessions use their stored project when they start a process."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from twicc import asgi
from twicc.agent import AgentState
from twicc.asgi import WSConsumer
from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
from twicc.providers.helpers import AgentSettings, get_provider_helpers

pytestmark = pytest.mark.django_db(transaction=True)


class FakeManager:
    def __init__(self):
        self.sent = []

    def get_agent_info(self, session_id):
        return None

    async def send_to_session(self, session_id, project_id, cwd, *args, **kwargs):
        self.sent.append((session_id, project_id, cwd))
        return True


@pytest.fixture
def manager():
    return FakeManager()


@pytest.fixture
def created(monkeypatch):
    create = AsyncMock(return_value=SimpleNamespace(success=True))
    monkeypatch.setattr(asgi, "create_session_from_payload", create)
    return create


@pytest.fixture
def consumer(monkeypatch, manager, created):
    helpers = SimpleNamespace(
        resolve_agent_settings=lambda settings: settings,
        enforce_agent_settings_consistency=lambda settings: settings,
    )

    async def run_directly(fn):
        return await fn()

    monkeypatch.setattr(asgi, "ensure_provider_running", lambda provider: None)
    monkeypatch.setattr(asgi, "get_provider_helpers", lambda provider: helpers)
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda provider: manager))
    monkeypatch.setattr(asgi, "run_under_db_write_lock", run_directly)

    instance = WSConsumer()
    instance.send_json = AsyncMock()
    instance.channel_layer = SimpleNamespace(group_send=AsyncMock())
    return instance


async def _send(consumer, *, session_id, project_id):
    await consumer._handle_send_message({
        "type": "send_message", "session_id": session_id, "project_id": project_id,
        "provider": "claude_code", "text": "hi", "request_id": "req-1",
    })
    while asgi._DETACHED_TASKS:
        await asyncio.gather(*list(asgi._DETACHED_TASKS), return_exceptions=True)


def test_an_existing_session_is_sent_with_the_project_of_its_row(consumer, manager):
    Project.objects.create(id="a", directory="/srv/a")
    project = Project.objects.create(id="b", directory="/srv/b")
    Session.objects.create(id="s", project=project, provider=Provider.CLAUDE_CODE, file_path="s.jsonl")

    asyncio.run(_send(consumer, session_id="s", project_id="a"))

    assert manager.sent == [("s", "b", "/srv/b")]


def test_a_new_session_keeps_the_project_of_the_client(consumer, created):
    Project.objects.create(id="a", directory="/srv/a")

    asyncio.run(_send(consumer, session_id="new", project_id="a"))

    created.assert_awaited_once()
    assert created.await_args.args[0]["project_id"] == "a"


@pytest.mark.parametrize("directory", ["/srv/b", None])
def test_the_pending_settings_restart_uses_the_row(monkeypatch, directory):
    project = Project.objects.create(id="b", directory=directory)
    Session.objects.create(
        id="s", project=project, provider=Provider.CLAUDE_CODE, file_path="s.jsonl", effort="max",
    )
    agent = SimpleNamespace(
        session_id="s", project_id="a", cwd="/srv/a",
        state=AgentState.USER_TURN, is_hybrid=False, agent_settings=AgentSettings(),
        background_shell_count=lambda: 0,
        note_interrupt_requested=AsyncMock(), interrupt_or_kill=AsyncMock(),
    )
    manager = ClaudeCodeAgentManager()
    manager._pending_after_restart["s"] = {"text": "hi"}
    helpers = get_provider_helpers(Provider.CLAUDE_CODE)
    monkeypatch.setattr(helpers, "resolve_agent_settings", lambda settings: settings)
    monkeypatch.setattr(helpers, "enforce_agent_settings_consistency", lambda settings: settings)
    monkeypatch.setattr(manager, "_session_has_crons", AsyncMock(return_value=False))
    broadcast = AsyncMock()
    restart = AsyncMock(wraps=manager._restart_after_kill) if directory is None else AsyncMock()
    monkeypatch.setattr(manager, "_broadcast_agent_state", broadcast)
    monkeypatch.setattr(manager, "_restart_after_kill", restart)

    asyncio.run(manager._apply_pending_settings(agent))

    restart.assert_awaited_once()
    assert restart.await_args.args[:3] == ("s", "b", directory or "")
    if directory:
        broadcast.assert_awaited_once_with("s", "b", AgentState.STARTING)
    else:
        assert broadcast.await_args.args == ("s", "b", AgentState.DEAD)
        assert broadcast.await_args.kwargs["error_ui_message"]
        assert "s" not in manager._pending_after_restart
