"""Claude arming rule for the automatic answer (after a delay or at once) and the setMode mirror.

Design: ``docs/plans/2026-10-08-bypass-approval-auto-deny-spec.md`` (§2.4, §4.4, §4.5).
"""

import asyncio
from unittest.mock import AsyncMock, Mock

from claude_agent_sdk import (
    PermissionResultAllow,
    PermissionResultDeny,
    PermissionUpdate,
    ToolPermissionContext,
)
import pytest

from tests.virtual_clock import VirtualClock
from twicc.agent import base_agent as base_agent_module
from twicc.agent.auto_deny import AUTO_DENY_MESSAGE, IMMEDIATE_DENY_MESSAGE
from twicc.approval_timeout import ApprovalTimeout
from twicc.providers.claude_code.agent import agent as claude_agent_module
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.helpers import AgentSettings

DANGEROUS = {"command": "rm -rf /tmp/auto-deny-test"}


@pytest.fixture(autouse=True)
def timeout(monkeypatch):
    """Set the approval timeout setting the base agent reads (``deny`` in 0.1 s unless a test changes it)."""

    def set_(action, seconds=0.1):
        monkeypatch.setattr(base_agent_module, "read_approval_timeout", lambda: ApprovalTimeout(action, seconds))
        monkeypatch.setattr(base_agent_module, "AUTO_DENY_CHECK_INTERVAL_SECONDS", 0.02)

    set_("deny")
    return set_


@pytest.fixture
def clock(monkeypatch):
    """The clock both agent layers read, and the loop of the scenario follows: a deadline takes no real time."""
    clock = VirtualClock()
    monkeypatch.setattr(base_agent_module, "time", clock)
    monkeypatch.setattr(claude_agent_module, "time", clock)
    return clock


def _make_agent(monkeypatch, mode="bypassPermissions", *, untrusted=False) -> ClaudeCodeAgent:
    agent = ClaudeCodeAgent(
        "session-id",
        "project-id",
        "/tmp",
        AgentSettings(selected_model="opus", permission_mode=mode),
        AsyncMock(return_value=None),
        AsyncMock(),
        AsyncMock(),
    )
    monkeypatch.setattr(agent, "_resolve_untrusted_now", AsyncMock(return_value=untrusted))
    monkeypatch.setattr(agent, "get_permission_suggestions", lambda *args, **kwargs: None)
    return agent


async def _ask(agent, tool_name, tool_input):
    """Start the can_use_tool callback and return it with its registered request."""
    task = asyncio.create_task(agent._handle_pending_request(tool_name, tool_input, ToolPermissionContext()))
    for _ in range(50):
        if agent.pending_requests:
            break
        await asyncio.sleep(0)
    (pending,) = agent.pending_requests
    return task, pending


@pytest.mark.parametrize("tool_name,tool_input", [
    ("Bash", DANGEROUS),
    ("Monitor", DANGEROUS),
    ("Write", {"file_path": "/etc/auto-deny-test", "content": "x"}),
    ("Edit", {"file_path": "/etc/auto-deny-test", "old_string": "a", "new_string": "b"}),
])
def test_an_action_tool_is_armed_in_bypass(monkeypatch, tool_name, tool_input):
    agent = _make_agent(monkeypatch)

    async def run():
        task, pending = await _ask(agent, tool_name, tool_input)
        assert pending.auto_deny_at is not None
        agent.resolve_pending_request(pending.request_id, PermissionResultAllow())
        await task

    asyncio.run(run())


@pytest.mark.parametrize("mode,tool_name,tool_input,untrusted", [
    ("bypassPermissions", "AskUserQuestion", {"questions": []}, False),
    ("bypassPermissions", "ExitPlanMode", {"plan": "the plan"}, False),
    ("bypassPermissions", "mcp__other__tool", {}, False),
    ("bypassPermissions", "WebFetch", {"url": "https://example.com"}, False),
    ("bypassPermissions", "Bash", DANGEROUS, True),
    ("default", "Bash", DANGEROUS, False),
    ("acceptEdits", "Write", {"file_path": "/etc/auto-deny-test", "content": "x"}, False),
    ("plan", "Bash", DANGEROUS, False),
])
def test_everything_else_is_never_armed(monkeypatch, mode, tool_name, tool_input, untrusted):
    agent = _make_agent(monkeypatch, mode, untrusted=untrusted)

    async def run():
        task, pending = await _ask(agent, tool_name, tool_input)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, PermissionResultDeny(message="no"))
        await task

    asyncio.run(run())


def test_an_unanswered_prompt_is_denied_with_the_message(monkeypatch, timeout, clock):
    timeout("deny", 0.1)
    agent = _make_agent(monkeypatch)

    # wait_for: without the arming, nothing ever answers and the test must
    # fail on a timeout instead of hanging.
    result = clock.run(asyncio.wait_for(
        agent._handle_pending_request("Bash", DANGEROUS, ToolPermissionContext()), 2,
    ))

    assert isinstance(result, PermissionResultDeny)
    assert result.message == AUTO_DENY_MESSAGE
    assert result.interrupt is False
    assert agent.pending_requests == ()


def test_an_unanswered_action_tool_is_approved_with_approve(monkeypatch, timeout, clock):
    timeout("approve", 0.1)
    agent = _make_agent(monkeypatch)
    result = clock.run(asyncio.wait_for(
        agent._handle_pending_request("Bash", DANGEROUS, ToolPermissionContext()), 2,
    ))
    assert isinstance(result, PermissionResultAllow)
    assert agent.pending_requests == ()


def test_approve_after_an_interrupt_is_a_deny(monkeypatch, timeout, clock):
    timeout("approve", 0.2)
    agent = _make_agent(monkeypatch)

    async def run():
        task, _ = await _ask(agent, "Bash", DANGEROUS)
        await agent.note_interrupt_requested(stop=False)
        return await asyncio.wait_for(task, 2)

    result = clock.run(run())
    assert isinstance(result, PermissionResultDeny) and result.message == AUTO_DENY_MESSAGE


def test_no_delay_denies_at_once_with_its_own_message(monkeypatch, timeout, clock):
    timeout("deny", 0)
    agent = _make_agent(monkeypatch)
    agent._notify_state_change = AsyncMock()

    result = clock.run(asyncio.wait_for(
        agent._handle_pending_request("Bash", DANGEROUS, ToolPermissionContext()), 2,
    ))

    assert isinstance(result, PermissionResultDeny)
    assert result.message == IMMEDIATE_DENY_MESSAGE and result.interrupt is False
    agent._notify_state_change.assert_not_awaited()


def test_no_delay_logs_the_tool_use_of_the_conversation(monkeypatch, timeout, clock, caplog):
    monkeypatch.setattr(base_agent_module.logger, "disabled", False)
    timeout("approve", 0)
    agent = _make_agent(monkeypatch)

    with caplog.at_level("INFO", logger=base_agent_module.logger.name):
        clock.run(asyncio.wait_for(
            agent._handle_pending_request("Bash", DANGEROUS, ToolPermissionContext(tool_use_id="toolu_42")), 2,
        ))

    assert any("(toolu_42) at once" in record.getMessage() for record in caplog.records)


def test_no_delay_approves_at_once(monkeypatch, timeout, clock):
    timeout("approve", 0)
    agent = _make_agent(monkeypatch)
    agent._notify_state_change = AsyncMock()

    result = clock.run(asyncio.wait_for(
        agent._handle_pending_request("Write", {"file_path": "/etc/auto-deny-test", "content": "x"},
                                      ToolPermissionContext()), 2,
    ))

    assert isinstance(result, PermissionResultAllow)
    agent._notify_state_change.assert_not_awaited()


def test_no_delay_builds_no_suggestions_for_a_form_nobody_sees(monkeypatch, timeout, clock):
    timeout("approve", 0)
    agent = _make_agent(monkeypatch)
    suggestions = Mock(return_value=None)
    monkeypatch.setattr(agent, "get_permission_suggestions", suggestions)

    clock.run(asyncio.wait_for(agent._handle_pending_request("Bash", DANGEROUS, ToolPermissionContext()), 2))

    suggestions.assert_not_called()


@pytest.mark.parametrize("action,mode", [("deny", "bypassPermissions"), ("wait", "bypassPermissions"), ("deny", "default")])
def test_a_shown_request_carries_its_suggestions(monkeypatch, timeout, action, mode):
    timeout(action, 100)
    agent = _make_agent(monkeypatch, mode)
    shown = [{"type": "addRules"}]
    monkeypatch.setattr(agent, "get_permission_suggestions", Mock(return_value=shown))

    async def run():
        task, pending = await _ask(agent, "Bash", DANGEROUS)
        assert pending.permission_suggestions is shown
        agent.get_permission_suggestions.assert_called_once()
        agent.resolve_pending_request(pending.request_id, PermissionResultDeny(message="no"))
        await task

    asyncio.run(run())


def test_no_delay_approve_after_an_interrupt_is_a_deny(monkeypatch, timeout, clock):
    timeout("approve", 0)
    agent = _make_agent(monkeypatch)

    async def run():
        await agent.note_interrupt_requested(stop=False)
        return await asyncio.wait_for(agent._handle_pending_request("Bash", DANGEROUS, ToolPermissionContext()), 2)

    result = clock.run(run())
    assert isinstance(result, PermissionResultDeny) and result.message == IMMEDIATE_DENY_MESSAGE


@pytest.mark.parametrize("mode,tool_name,tool_input,untrusted", [
    ("bypassPermissions", "AskUserQuestion", {"questions": []}, False),
    ("bypassPermissions", "ExitPlanMode", {"plan": "the plan"}, False),
    ("bypassPermissions", "Bash", DANGEROUS, True),
    ("default", "Bash", DANGEROUS, False),
])
def test_no_delay_leaves_everything_else_waiting(monkeypatch, timeout, mode, tool_name, tool_input, untrusted):
    timeout("approve", 0)
    agent = _make_agent(monkeypatch, mode, untrusted=untrusted)

    async def run():
        task, pending = await _ask(agent, tool_name, tool_input)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, PermissionResultDeny(message="no"))
        await task

    asyncio.run(run())


def test_wait_leaves_an_action_tool_unarmed(monkeypatch, timeout):
    timeout("wait")
    agent = _make_agent(monkeypatch)

    async def run():
        task, pending = await _ask(agent, "Bash", DANGEROUS)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, PermissionResultAllow())
        await task

    asyncio.run(run())


def _allow_with_mode(mode, destination="session"):
    return PermissionResultAllow(
        updated_permissions=[PermissionUpdate(type="setMode", mode=mode, destination=destination)],
    )


@pytest.mark.parametrize("destination", ["session", None])
def test_an_allow_that_leaves_bypass_disarms_the_next_prompts(monkeypatch, destination):
    agent = _make_agent(monkeypatch)

    async def run():
        task, pending = await _ask(agent, "Bash", DANGEROUS)
        agent.resolve_pending_request(pending.request_id, _allow_with_mode("default", destination))
        await task
        assert agent.agent_settings.permission_mode == "default"

        task, pending = await _ask(agent, "Bash", DANGEROUS)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, PermissionResultDeny(message="no"))
        await task

    asyncio.run(run())


def test_an_allow_that_enters_bypass_arms_the_next_prompts(monkeypatch):
    agent = _make_agent(monkeypatch, "default")

    async def run():
        task, pending = await _ask(agent, "Bash", DANGEROUS)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, _allow_with_mode("bypassPermissions"))
        await task
        assert agent.agent_settings.permission_mode == "bypassPermissions"

        task, pending = await _ask(agent, "Bash", DANGEROUS)
        assert pending.auto_deny_at is not None
        agent.resolve_pending_request(pending.request_id, PermissionResultDeny(message="no"))
        await task

    asyncio.run(run())


def test_the_last_session_set_mode_of_an_allow_wins(monkeypatch):
    agent = _make_agent(monkeypatch)

    async def run():
        task, pending = await _ask(agent, "Bash", DANGEROUS)
        agent.resolve_pending_request(
            pending.request_id,
            PermissionResultAllow(
                updated_permissions=[
                    PermissionUpdate(type="setMode", mode="default", destination="session"),
                    PermissionUpdate(type="setMode", mode="acceptEdits", destination="session"),
                ],
            ),
        )
        await task
        assert agent.agent_settings.permission_mode == "acceptEdits"

    asyncio.run(run())


@pytest.mark.parametrize("destination", ["userSettings", "projectSettings", "localSettings"])
def test_a_set_mode_for_another_destination_is_not_mirrored(monkeypatch, destination):
    agent = _make_agent(monkeypatch)

    async def run():
        task, pending = await _ask(agent, "Bash", DANGEROUS)
        agent.resolve_pending_request(pending.request_id, _allow_with_mode("default", destination))
        await task

    asyncio.run(run())
    assert agent.agent_settings.permission_mode == "bypassPermissions"
