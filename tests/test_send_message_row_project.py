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
        state=AgentState.USER_TURN, agent_settings=AgentSettings(),
        background_shell_count=lambda: 0,
        note_interrupt_requested=AsyncMock(), interrupt_or_kill=AsyncMock(),
        kill_reason=None, _stop_requested=False,
    )
    manager = ClaudeCodeAgentManager()
    manager._agents["s"] = agent  # the live agent of the session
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


@pytest.mark.parametrize("provider", [Provider.CLAUDE_CODE, Provider.CODEX])
@pytest.mark.parametrize("configured", [True, False])
def test_send_delayed_before_admission_uses_current_project(monkeypatch, provider, configured, tmp_path):
    from twicc.agent.exceptions import AgentStartError
    from twicc.providers.codex.agent.manager import CodexAgentManager

    destination = tmp_path / "b"
    destination.mkdir()
    Project.objects.create(id="a", directory=str(tmp_path))
    Project.objects.create(id="b", directory=str(destination) if configured else None)
    Session.objects.create(id="s", project_id="a", provider=provider, file_path="s.jsonl")
    manager = (ClaudeCodeAgentManager if provider == Provider.CLAUDE_CODE else CodexAgentManager)()
    launch = AsyncMock(return_value="s")
    monkeypatch.setattr(manager, "_start_agent_with_admission", launch)

    async def scenario():
        async with manager._lock:
            sending = asyncio.create_task(manager.send_to_session("s", "a", str(tmp_path), "hello", AgentSettings()))
            await asyncio.sleep(0)
            await Session.objects.filter(pk="s").aupdate(project_id="b")
        if configured:
            assert await sending
        else:
            with pytest.raises(AgentStartError, match="working directory"):
                await sending
    asyncio.run(scenario())
    if configured:
        assert launch.await_args.args[:3] == ("s", "b", str(destination))
    else:
        launch.assert_not_awaited()


def test_cron_resume_uses_the_session_cwd(monkeypatch, tmp_path):
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    Project.objects.create(id="b", directory=str(project_dir))
    Session.objects.create(id="s", project_id="b", provider=Provider.CLAUDE_CODE, file_path="s.jsonl", cwd=str(tmp_path))
    manager = ClaudeCodeAgentManager()
    launch = AsyncMock(return_value="s")
    monkeypatch.setattr(manager, "_start_agent_with_admission", launch)
    assert asyncio.run(manager.send_to_session(
        "s", "b", str(tmp_path), "restore crons", AgentSettings(), cancel_cron_restart=False,
    ))
    assert launch.await_args.args[:3] == ("s", "b", str(tmp_path))
