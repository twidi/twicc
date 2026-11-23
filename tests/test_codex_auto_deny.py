"""Codex ``yolo``: auto-deny of dangerous approvals, then the reason to the model.

Design: ``docs/plans/2026-11-23-codex-yolo-approval-auto-deny-spec.md``.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from twicc.agent import base_agent as base_agent_module
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.helpers import AgentSettings

MAIN = "main-thread"
COMMAND = "item/commandExecution/requestApproval"
FILE = "item/fileChange/requestApproval"


def _params(method=COMMAND, *, thread_id=MAIN, item_id="exec-1", started_at_ms=None):
    params = {"threadId": thread_id, "turnId": "turn-1", "itemId": item_id}
    if started_at_ms is not None:
        params["startedAtMs"] = started_at_ms
    if method == COMMAND:
        params["command"] = "/bin/bash -lc 'rm -f /tmp/auto-deny-test/STOP'"
    return params


def _agent(monkeypatch, mode="yolo", *, untrusted=False, delay=0.2) -> CodexAgent:
    monkeypatch.setattr(base_agent_module, "AUTO_DENY_DELAY_SECONDS", delay)
    agent = CodexAgent(MAIN, "project", "/tmp", AgentSettings(permission_mode=mode),
                       AsyncMock(), SimpleNamespace(id=MAIN, inject_message=AsyncMock()), work_dirs=[])
    agent._notify_state_change = AsyncMock()
    monkeypatch.setattr(agent, "_project_untrusted_now", AsyncMock(return_value=untrusted))
    monkeypatch.setattr(agent, "_should_auto_approve_work_dir", AsyncMock(return_value=False))
    return agent


async def _ask(agent, method=COMMAND, params=None):
    """Start the approval handler and return it with its registered request."""
    task = asyncio.create_task(agent._async_approval_handler(method, params or _params(method)))
    for _ in range(50):
        if agent.pending_requests:
            break
        await asyncio.sleep(0)
    (pending,) = agent.pending_requests
    return task, pending


# --- Arming rule (spec §3) ---------------------------------------------------


@pytest.mark.parametrize("method", [COMMAND, FILE])
def test_action_request_in_yolo_is_armed_and_declined(monkeypatch, method):
    agent = _agent(monkeypatch)

    async def run():
        task, pending = await _ask(agent, method)
        assert pending.auto_deny_at is not None
        assert await asyncio.wait_for(task, 5) == {"decision": "decline"}

    asyncio.run(run())


@pytest.mark.parametrize("mode,method,untrusted", [
    ("auto", COMMAND, False),
    ("read_only", FILE, False),
    ("autonomous", COMMAND, False),
    ("auto_review", COMMAND, False),
    ("yolo", "item/permissions/requestApproval", False),
    ("yolo", "item/tool/requestUserInput", False),
    ("yolo", COMMAND, True),
])
def test_everything_else_is_never_armed(monkeypatch, mode, method, untrusted):
    agent = _agent(monkeypatch, mode, untrusted=untrusted)

    async def run():
        task, pending = await _ask(agent, method, _params(method))
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, {"decision": "accept"})
        await task

    asyncio.run(run())


def test_mcp_form_elicitation_in_yolo_is_never_armed(monkeypatch):
    agent = _agent(monkeypatch)
    method = "mcpServer/elicitation/request"
    params = {"threadId": MAIN, "turnId": "turn-1", "itemId": "elicit-1", "mode": "form",
              "message": "Pick one", "requestedSchema": {"type": "object", "properties": {}}}

    async def run():
        task, pending = await _ask(agent, method, params)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, {"action": "cancel"})
        await task

    asyncio.run(run())


def test_bundle_change_without_new_turn_does_not_arm(monkeypatch):
    agent = _agent(monkeypatch, "auto")
    agent.agent_settings = agent.agent_settings._replace(permission_mode="yolo")

    async def run():
        task, pending = await _ask(agent)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, {"decision": "accept"})
        await task

    asyncio.run(run())


def test_open_turn_records_the_mode_sent_to_codex(monkeypatch):
    agent = _agent(monkeypatch, "auto")
    agent.agent_settings = agent.agent_settings._replace(permission_mode="yolo")
    agent._thread = SimpleNamespace(id=MAIN, inject_message=AsyncMock(),
                                    turn_with_policy=AsyncMock(return_value=SimpleNamespace(id="turn-2")))
    agent._admit_async_question_owner = AsyncMock()
    agent._link_async_question_turn = AsyncMock()
    agent._untrusted = False

    asyncio.run(agent._open_turn([]))

    assert agent._codex_policy_mode == "yolo"


def test_rejected_turn_start_keeps_the_previous_mode(monkeypatch):
    agent = _agent(monkeypatch, "auto")
    agent.agent_settings = agent.agent_settings._replace(permission_mode="yolo")
    agent._thread = SimpleNamespace(id=MAIN, inject_message=AsyncMock(),
                                    turn_with_policy=AsyncMock(side_effect=RuntimeError("rejected")))
    agent._admit_async_question_owner = AsyncMock()
    agent._untrusted = False

    with pytest.raises(RuntimeError):
        asyncio.run(agent._open_turn([]))

    assert agent._codex_policy_mode == "auto"
