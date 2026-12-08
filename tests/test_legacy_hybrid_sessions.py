"""Legacy rows of the removed hybrid CLI mode stay read-only; old hybrid frames do nothing.

Spec: docs/plans/2026-12-08-remove-hybrid-claude-cli-design.md D1 (a ``Session.hybrid=True`` row
refuses every agent start, with the new wording), D6 (old clients: hybrid fields are ignored, never
an error). An SDK row next to a legacy row keeps its normal behaviour.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import orjson
import pytest
from asgiref.sync import async_to_sync
from django.test import RequestFactory
from django.utils import timezone

from twicc import asgi, views
from twicc.agent import session_move_gate
from twicc.core.models import Project, Session
from twicc.providers.claude_code import cron_restart
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
from twicc.providers.helpers import AgentSettings

pytestmark = pytest.mark.django_db(transaction=True)

PROJECT_ID = "-tmp-legacy-hybrid"
LEGACY = "legacy-hybrid-session"
SDK = "sdk-session"
EN_CATALOG = Path(__file__).resolve().parents[1] / "frontend" / "src" / "i18n" / "locales" / "en.json"


@pytest.fixture
def rows(tmp_path):
    project = Project.objects.create(id=PROJECT_ID, directory=str(tmp_path))
    for session_id, hybrid in ((LEGACY, True), (SDK, False)):
        Session.objects.create(
            id=session_id, project=project, provider="claude_code", file_path=f"{session_id}.jsonl",
            created_at=timezone.now(), user_message_count=1, hybrid=hybrid,
        )
    return project


def _create_agent(session_id: str, directory: str):
    return asyncio.run(ClaudeCodeAgentManager()._create_agent(
        session_id, PROJECT_ID, directory, resume=True, settings=AgentSettings(),
    ))


# --- The D1 helper ----------------------------------------------------------------------------------


def test_is_legacy_hybrid_session_is_false_without_a_row(rows):
    from twicc.legacy_hybrid import is_legacy_hybrid_session

    assert is_legacy_hybrid_session("no-such-session") is False
    assert is_legacy_hybrid_session(SDK) is False
    assert is_legacy_hybrid_session(LEGACY) is True


# --- Send and resume ----------------------------------------------------------------------------------


def test_create_agent_refuses_a_legacy_hybrid_row_with_the_new_wording(rows):
    with pytest.raises(RuntimeError) as refusal:
        _create_agent(LEGACY, rows.directory)

    english = orjson.loads(EN_CATALOG.read_bytes())["backend.claude.hybrid_disabled"]
    assert english == "The hybrid Claude CLI mode was removed: this session can't be resumed."
    assert str(refusal.value) == english
    assert refusal.value.args[0].ui_message == {"key": "backend.claude.hybrid_disabled", "params": {}}


def test_an_sdk_row_builds_the_sdk_agent(rows):
    agent = _create_agent(SDK, rows.directory)

    assert type(agent) is ClaudeCodeAgent


# --- Cron restart (pin) ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("session_id", "restarted"), [(LEGACY, False), (SDK, True)])
def test_cron_restart_refuses_a_legacy_hybrid_row(rows, monkeypatch, session_id, restarted):
    manager = SimpleNamespace(
        _agents={},
        _session_is_hybrid=ClaudeCodeAgentManager._session_is_hybrid,
        send_to_session=AsyncMock(),
    )
    monkeypatch.setattr("twicc.providers.claude_code.agent.manager.get_claude_code_agent_manager", lambda: manager)
    monkeypatch.setattr(cron_restart, "_retry_delays", lambda initial_delay: iter([0, 0]))
    restart_data = {"session_id": session_id, "restored_crons": [], "crons_to_recreate": []}
    # The second attempt finds nothing left to restart, which ends the loop.
    collected = iter([restart_data, None])
    monkeypatch.setattr(cron_restart, "_collect_restart_data", lambda sid: next(collected))
    monkeypatch.setattr(cron_restart, "_build_restart_message", lambda restored, to_recreate: "restart")

    asyncio.run(cron_restart.restart_session_crons(session_id, stop_event=asyncio.Event()))

    assert manager.send_to_session.await_count == (1 if restarted else 0)


# --- Move recovery (pin) --------------------------------------------------------------------------------


@pytest.mark.parametrize(("session_id", "replayed"), [(LEGACY, False), (SDK, True)])
def test_a_held_move_recovery_record_of_a_legacy_hybrid_row_is_move_changed(rows, monkeypatch, session_id, replayed):
    manager = ClaudeCodeAgentManager()
    manager.send_to_session = AsyncMock(return_value=True)
    ticket = SimpleNamespace(recovery=SimpleNamespace(phase="held"))
    monkeypatch.setattr(session_move_gate, "current_ticket", lambda sid: ticket)

    async def replay():
        return await manager._send_saved_content(session_id, {"text": "held text"}, "token")

    if replayed:
        assert asyncio.run(replay()) is True
        manager.send_to_session.assert_awaited_once()
    else:
        with pytest.raises(session_move_gate.GateError) as refusal:
            asyncio.run(replay())
        assert refusal.value.code == "move_changed"
        manager.send_to_session.assert_not_called()


# --- Old clients (D6) ---------------------------------------------------------------------------------


def test_set_session_hybrid_gets_no_reply_and_changes_nothing(rows, monkeypatch):
    manager = SimpleNamespace(kill_agent=AsyncMock())
    monkeypatch.setattr(asgi, "get_agent_manager_registry", lambda: SimpleNamespace(get=lambda provider: manager))
    consumer = asgi.WSConsumer()
    frames: list = []

    async def send_json(frame, close=False):
        frames.append(frame)

    consumer.send_json = send_json

    async def scenario():
        await consumer.receive_json({"type": "set_session_hybrid", "session_id": SDK, "request_id": "switch"})
        while asgi._DETACHED_TASKS:
            await asyncio.gather(*list(asgi._DETACHED_TASKS), return_exceptions=True)

    with patch.object(asgi, "logger") as logger:
        asyncio.run(scenario())

    assert frames == []
    logger.warning.assert_called_once_with("Unknown WebSocket message type: %r", "set_session_hybrid")
    manager.kill_agent.assert_not_called()
    assert Session.objects.get(id=SDK).hybrid is False


def test_bootstrap_has_no_hybrid_key(fresh_data_dir, monkeypatch):
    monkeypatch.setattr("twicc.tts.config.get_env_secret", lambda key: None)

    response = async_to_sync(views.bootstrap)(RequestFactory().get("/api/bootstrap/"))

    assert response.status_code == 200
    payload = orjson.loads(response.content)
    assert [key for key in payload if "hybrid" in key.lower()] == []
