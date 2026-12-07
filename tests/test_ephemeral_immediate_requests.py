"""Requests of an agent-created ephemeral run resolve at once.

Design: ``docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md`` §4.4
"Permission requests" and §4.3; approval-timeout rule:
``docs/plans/2026-11-23-approval-timeout-setting-spec.md``. Nobody can answer a
request of an agent-created run: TwiCC approves only what the approval-timeout
rule would approve today, denies every other request, and declines questions.
No request is listed, no state change is broadcast. An ephemeral run without
the flag (the interface run) keeps the existing rules.
"""

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny, ToolPermissionContext
import pytest

from tests.virtual_clock import VirtualClock
from twicc import synced_settings
from twicc.agent import base_agent as base_agent_module
from twicc.agent.auto_deny import IMMEDIATE_DENY_MESSAGE
from twicc.agent.states import PendingRequest
from twicc.approval_timeout import ApprovalTimeout
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.providers.claude_code.agent import agent as claude_agent_module
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.claude_code.agent.elicitation import make_elicitation_pending_request
from twicc.providers.claude_code.pending_question import build_question_response
from twicc.providers.codex.agent import agent as codex_agent_module
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.codex.ws import CodexWSHandler
from twicc.providers.helpers import AgentSettings

DANGEROUS = {"command": "rm -rf /tmp/ephemeral-immediate-test"}
COMMAND = "item/commandExecution/requestApproval"
FILE_CHANGE = "item/fileChange/requestApproval"
PERMISSIONS = "item/permissions/requestApproval"
ELICITATION = "mcpServer/elicitation/request"
USER_INPUT = "item/tool/requestUserInput"
MAIN = "main-thread"
QUESTIONS = {"questions": [{"question": "Which one?", "header": "Pick", "options": [{"label": "A"}]}]}


def _set_timeout(monkeypatch, action, seconds=30):
    monkeypatch.setattr(base_agent_module, "read_approval_timeout", lambda: ApprovalTimeout(action, seconds))


# --- Claude ------------------------------------------------------------------


def _claude_agent(monkeypatch, mode="bypassPermissions", *, untrusted=False, agent_created=True,
                  cwd="/tmp", project_id="project-id", patch_trust=True) -> ClaudeCodeAgent:
    agent = ClaudeCodeAgent(
        "session-id", project_id, cwd,
        AgentSettings(selected_model="opus", permission_mode=mode),
        AsyncMock(return_value=None), AsyncMock(), AsyncMock(),
        ephemeral=True, agent_created=agent_created,
    )
    if patch_trust:
        monkeypatch.setattr(agent, "_resolve_untrusted_now", AsyncMock(return_value=untrusted))
    monkeypatch.setattr(agent, "get_permission_suggestions", lambda *args, **kwargs: None)
    agent._notify_state_change = AsyncMock()
    return agent


def _claude_ask(agent, tool_name, tool_input):
    """Run the can_use_tool callback: it must answer without any wait."""
    return asyncio.run(asyncio.wait_for(
        agent._handle_pending_request(tool_name, tool_input, ToolPermissionContext()), 1,
    ))


def _assert_nothing_shown(agent):
    assert agent.pending_requests == ()
    agent._notify_state_change.assert_not_awaited()


def test_claude_action_request_approved_by_the_rule(monkeypatch):
    _set_timeout(monkeypatch, "approve")
    agent = _claude_agent(monkeypatch)

    result = _claude_ask(agent, "Bash", DANGEROUS)

    assert isinstance(result, PermissionResultAllow)
    _assert_nothing_shown(agent)
    assert agent.auto_denied_request_ids == set()


@pytest.mark.parametrize("action,mode,tool_name,untrusted,interrupted", [
    pytest.param("deny", "bypassPermissions", "Bash", False, False, id="deny"),
    pytest.param("wait", "bypassPermissions", "Bash", False, False, id="wait"),
    pytest.param("approve", "bypassPermissions", "Bash", True, False, id="untrusted"),
    pytest.param("approve", "bypassPermissions", "WebFetch", False, False, id="not_action_tool"),
    pytest.param("approve", "dontAsk", "Bash", False, False, id="dont_ask"),
    pytest.param("approve", "bypassPermissions", "Bash", False, True, id="interrupt_requested"),
])
def test_claude_action_request_denied(monkeypatch, action, mode, tool_name, untrusted, interrupted):
    _set_timeout(monkeypatch, action)
    agent = _claude_agent(monkeypatch, mode, untrusted=untrusted)
    if interrupted:
        agent.mark_interrupt_requested(stop=False)

    result = _claude_ask(agent, tool_name, DANGEROUS)

    assert isinstance(result, PermissionResultDeny)
    assert result.message == IMMEDIATE_DENY_MESSAGE
    assert result.interrupt is False
    _assert_nothing_shown(agent)
    assert agent.auto_denied_request_ids == set()


@pytest.mark.parametrize("kind", ["AskUserQuestion", "elicitationForm", "elicitationUrl"])
def test_claude_question_and_elicitation_declined(monkeypatch, kind):
    _set_timeout(monkeypatch, "approve")
    agent = _claude_agent(monkeypatch)

    if kind == "AskUserQuestion":
        result = _claude_ask(agent, "AskUserQuestion", QUESTIONS)
        request = PendingRequest(
            request_id="x", request_type="ask_user_question", tool_name="AskUserQuestion",
            tool_input=QUESTIONS, created_at=0.0,
        )
        expected = build_question_response(request, action="cancel", answers={})
        assert isinstance(result, PermissionResultDeny)
        assert result == expected
    else:
        mode = "url" if kind == "elicitationUrl" else "form"
        params = {"mcp_server_name": "server", "message": "Give data", "mode": mode,
                  "requested_schema": {"type": "object", "properties": {}}, "url": "https://example.com"}
        assert make_elicitation_pending_request(params).tool_name == kind
        result = asyncio.run(asyncio.wait_for(agent._handle_elicitation_request(params), 1))
        assert result == {"action": "decline"}
    _assert_nothing_shown(agent)
    assert agent._open_questions == {}


# --- Codex -------------------------------------------------------------------


def _codex_agent(monkeypatch, mode="yolo", *, untrusted=False, agent_created=True,
                 cwd="/tmp", project_id="project", patch_trust=True) -> CodexAgent:
    agent = CodexAgent(
        MAIN, project_id, cwd, AgentSettings(permission_mode=mode),
        AsyncMock(), SimpleNamespace(id=MAIN, inject_message=AsyncMock()), work_dirs=[],
        ephemeral=True, agent_created=agent_created,
    )
    agent._notify_state_change = AsyncMock()
    if patch_trust:
        monkeypatch.setattr(agent, "_project_untrusted_now", AsyncMock(return_value=untrusted))
    monkeypatch.setattr(agent, "_should_auto_approve_work_dir", AsyncMock(return_value=False))
    return agent


def _command_params(item_id="exec-1"):
    return {"threadId": MAIN, "turnId": "turn-1", "itemId": item_id,
            "command": "/bin/bash -lc 'rm -f /tmp/ephemeral-immediate-test'"}


def _codex_ask(agent, method, params):
    return asyncio.run(asyncio.wait_for(agent._async_approval_handler(method, params), 1))


@pytest.mark.parametrize("action,expected", [
    ("approve", {"decision": "accept"}),
    ("deny", {"decision": "decline"}),
    ("wait", {"decision": "decline"}),
])
def test_codex_command_request(monkeypatch, action, expected):
    _set_timeout(monkeypatch, action)
    agent = _codex_agent(monkeypatch)

    assert _codex_ask(agent, COMMAND, _command_params()) == expected

    _assert_nothing_shown(agent)
    assert agent._user_terminated_tool_ids == {}
    assert agent.auto_denied_request_ids == set()


def test_codex_untrusted_command_request_declined(monkeypatch):
    _set_timeout(monkeypatch, "approve")
    agent = _codex_agent(monkeypatch, untrusted=True)

    assert _codex_ask(agent, COMMAND, _command_params()) == {"decision": "decline"}

    _assert_nothing_shown(agent)
    # Nobody answered: no "User denied this action" label.
    assert agent._user_terminated_tool_ids == {}


@pytest.mark.parametrize("action,expected", [
    ("approve", {"decision": "accept"}),
    ("deny", {"decision": "decline"}),
    ("wait", {"decision": "decline"}),
])
def test_codex_file_change_request(monkeypatch, action, expected):
    _set_timeout(monkeypatch, action)
    agent = _codex_agent(monkeypatch)
    params = {"threadId": MAIN, "turnId": "turn-1", "itemId": "patch-1"}

    assert _codex_ask(agent, FILE_CHANGE, params) == expected

    _assert_nothing_shown(agent)
    assert agent._user_terminated_tool_ids == {}


def test_codex_permissions_request_declined(monkeypatch):
    _set_timeout(monkeypatch, "approve")
    agent = _codex_agent(monkeypatch)
    params = {"threadId": MAIN, "turnId": "turn-1", "itemId": "perm-1", "permissions": {}}

    assert _codex_ask(agent, PERMISSIONS, params) == {"permissions": {}, "scope": "turn"}

    _assert_nothing_shown(agent)
    # Nobody answered: no "User refused permissions" label.
    assert agent._user_terminated_tool_ids == {}


@pytest.mark.parametrize("before_interrupt,expected", [
    (True, {"decision": "decline"}),
    (False, {"decision": "accept"}),
])
def test_codex_request_covered_by_an_interrupt_is_declined(monkeypatch, before_interrupt, expected):
    """Rule 1 alone (the approve block cleared): a request Codex created before the interrupt is never approved.

    A sub-agent thread: the queued-request release (rule 2) concerns the main thread only.
    """
    _set_timeout(monkeypatch, "approve")
    agent = _codex_agent(monkeypatch)
    agent.mark_interrupt_requested(stop=False)
    agent.clear_approve_block()
    offset_ms = -1000 if before_interrupt else 1000
    params = {**_command_params(), "threadId": "sub-thread",
              "startedAtMs": int(agent._interrupt_requested_at * 1000) + offset_ms}

    assert _codex_ask(agent, COMMAND, params) == expected

    _assert_nothing_shown(agent)
    assert agent._user_terminated_tool_ids == {}


def test_codex_plan_implementation_prompt_stays_in_plan_mode(monkeypatch):
    """The real caller: the plan prompt resolves at once to ``stay``, no implement turn."""
    _set_timeout(monkeypatch, "approve")
    agent = _codex_agent(monkeypatch)
    agent._thread = AsyncMock()
    agent._run_turn = AsyncMock()
    agent._broadcast_stream_event = AsyncMock()

    asyncio.run(asyncio.wait_for(agent._prompt_plan_implementation(), 1))

    assert agent.pending_requests == ()
    agent._run_turn.assert_not_awaited()
    agent._thread.update_settings_with_policy.assert_not_awaited()


def test_codex_auto_review_denial_is_kept(monkeypatch):
    """The real caller: an Auto-review denial is kept, no native override, no retry."""
    from openai_codex.generated.v2_all import ItemGuardianApprovalReviewCompletedNotification

    _set_timeout(monkeypatch, "approve")
    agent = _codex_agent(monkeypatch)
    agent._thread = SimpleNamespace(id=MAIN, approve_guardian_denied_action=AsyncMock())
    agent._current_turn = SimpleNamespace(steer=AsyncMock())
    payload = ItemGuardianApprovalReviewCompletedNotification.model_validate({
        "threadId": MAIN, "turnId": "turn-1", "targetItemId": None, "reviewId": "review-1",
        "startedAtMs": 10, "completedAtMs": 20, "decisionSource": "agent",
        "review": {"status": "denied", "riskLevel": "medium", "userAuthorization": "low",
                   "rationale": "Not authorized."},
        "action": {"type": "networkAccess", "target": "https://example.com", "host": "example.com",
                   "protocol": "https", "port": 443},
    })

    real_await = agent._await_pending_request
    answers = []

    async def recording(request):
        answer = await real_await(request)
        answers.append((request.request_id, request.tool_name, answer))
        return answer

    monkeypatch.setattr(agent, "_await_pending_request", recording)

    asyncio.run(asyncio.wait_for(agent._handle_auto_review_completed(payload), 1))

    # The denial request was answered at once with a decline: the denial stands.
    assert answers == [("auto-review:review-1", "autoReviewDenial", {"decision": "decline"})]
    _assert_nothing_shown(agent)
    agent._thread.approve_guardian_denied_action.assert_not_awaited()
    agent._current_turn.steer.assert_not_awaited()
    # No continuation armed: nothing retries the denied action after the turn.
    assert (agent._auto_review_retry_after_turn, agent._auto_review_retry_action) == (False, None)


_FORM_PARAMS = {"threadId": MAIN, "turnId": "turn-1", "itemId": "elicit-1", "mode": "form",
                "message": "Pick one", "requestedSchema": {"type": "object", "properties": {}}}
_DECLINE_ELICITATION = {"action": "decline", "content": None, "_meta": None}


@pytest.mark.parametrize("kind,mode,expected", [
    ("toolRequestUserInput", "yolo", {"answers": {}}),
    ("elicitationForm", "yolo", _DECLINE_ELICITATION),
    ("elicitationUrl", "yolo", _DECLINE_ELICITATION),
    # In yolo TwiCC approves an MCP tool call before any request exists.
    ("mcpToolCall", "auto", _DECLINE_ELICITATION),
    ("planImplementation", "yolo", {"decision": "stay"}),
    ("autoReviewDenial", "yolo", {"decision": "decline"}),
])
def test_codex_user_input_and_plan_requests_declined(monkeypatch, kind, mode, expected):
    _set_timeout(monkeypatch, "approve")
    agent = _codex_agent(monkeypatch, mode)

    if kind == "toolRequestUserInput":
        result = _codex_ask(agent, USER_INPUT, {"threadId": MAIN, "turnId": "turn-1", "itemId": "input-1",
                                                "questions": []})
    elif kind in ("elicitationForm", "elicitationUrl", "mcpToolCall"):
        params = dict(_FORM_PARAMS)
        if kind == "elicitationUrl":
            params["mode"] = "url"
            params["url"] = "https://example.com"
        if kind == "mcpToolCall":
            params["_meta"] = {"codex_approval_kind": "mcp_tool_call"}
        result = _codex_ask(agent, ELICITATION, params)
    else:
        request_type = "ask_user_question" if kind == "planImplementation" else "tool_approval"
        request = PendingRequest(request_id=f"{kind}-1", request_type=request_type, tool_name=kind,
                                 tool_input={}, created_at=0.0)
        result = asyncio.run(asyncio.wait_for(agent._await_pending_request(request), 1))

    assert result == expected
    _assert_nothing_shown(agent)


def test_ws_safe_default_keeps_cancel():
    handler = CodexWSHandler.__new__(CodexWSHandler)
    assert handler._safe_default_for("elicitationForm") == {"action": "cancel", "content": None, "_meta": None}
    assert handler._safe_default_for("mcpToolCall") == {"action": "cancel", "content": None, "_meta": None}
    assert handler._safe_default_for("permissions") == {"permissions": {}, "scope": "turn"}
    assert handler._safe_default_for("toolRequestUserInput") == {"answers": {}}
    assert handler._safe_default_for("planImplementation") == {"decision": "stay"}
    assert handler._safe_default_for("commandExecution") == {"decision": "decline"}


def test_codex_immediate_deny_sends_no_reason(monkeypatch):
    _set_timeout(monkeypatch, "deny")
    agent = _codex_agent(monkeypatch)

    with (
        patch.object(CodexAgent, "_handle_auto_deny") as auto_deny,
        patch.object(CodexAgent, "_label_interrupted") as label_interrupted,
        patch.object(CodexAgent, "_record_decision_outcome") as record,
    ):
        assert _codex_ask(agent, COMMAND, _command_params()) == {"decision": "decline"}

    auto_deny.assert_not_called()
    label_interrupted.assert_not_called()
    record.assert_not_called()
    agent._thread.inject_message.assert_not_awaited()
    assert agent._user_terminated_tool_ids == {}


# --- Trust changes during a run (spec §4.3, §6) --------------------------------


@pytest.fixture
def temporary_folder(fresh_data_dir, provider_home):
    """A session folder with no row: its trust is the global setting, read at each check."""
    path = os.path.join(projectless_root(), "ephemeral-run-1")
    os.makedirs(path)
    return path


def _set_synced(**values):
    synced_settings.write_synced_settings({**synced_settings.read_synced_settings(), **values})


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_trust_change_during_the_run_applies_agent_created(monkeypatch, temporary_folder, provider):
    _set_synced(projectlessTrustByDefault=True, approvalTimeoutAction="approve", approvalTimeoutSeconds=30)
    if provider == "claude":
        agent = _claude_agent(monkeypatch, cwd=temporary_folder, project_id=PROJECTLESS_PROJECT_ID, patch_trust=False)
        assert asyncio.run(agent._resolve_untrusted_now()) is False
    else:
        agent = _codex_agent(monkeypatch, cwd=temporary_folder, project_id=PROJECTLESS_PROJECT_ID, patch_trust=False)
        assert asyncio.run(agent._project_untrusted_now()) is False

    _set_synced(projectlessTrustByDefault=False)

    if provider == "claude":
        result = _claude_ask(agent, "Bash", DANGEROUS)
        assert isinstance(result, PermissionResultDeny)
        assert result.message == IMMEDIATE_DENY_MESSAGE
    else:
        assert _codex_ask(agent, COMMAND, _command_params()) == {"decision": "decline"}
    _assert_nothing_shown(agent)


@pytest.fixture
def clock(monkeypatch):
    clock = VirtualClock()
    monkeypatch.setattr(base_agent_module, "time", clock)
    monkeypatch.setattr(claude_agent_module, "time", clock)
    monkeypatch.setattr(codex_agent_module, "time", clock)
    return clock


@pytest.mark.django_db(transaction=True)
def test_trust_change_during_a_case_a_run_disarms_the_rule(monkeypatch, temporary_folder, clock):
    _set_synced(projectlessTrustByDefault=True, approvalTimeoutAction="approve", approvalTimeoutSeconds=30)
    agent = _claude_agent(monkeypatch, cwd=temporary_folder, project_id=PROJECTLESS_PROJECT_ID,
                          agent_created=False, patch_trust=False)
    assert agent.ephemeral and not agent.agent_created

    async def run():
        assert await agent._resolve_untrusted_now() is False
        _set_synced(projectlessTrustByDefault=False)
        task = asyncio.create_task(
            agent._handle_pending_request("Bash", DANGEROUS, ToolPermissionContext()),
        )
        for _ in range(200):
            if agent.pending_requests:
                break
            await asyncio.sleep(0.01)
        (pending,) = agent.pending_requests
        assert pending.auto_deny_at is None
        await asyncio.sleep(31)
        assert not task.done()
        assert agent.pending_requests == (pending,)
        agent.resolve_pending_request(pending.request_id, PermissionResultDeny(message="no"))
        return await task

    result = clock.run(run())
    assert isinstance(result, PermissionResultDeny)


# --- Interface ephemeral runs keep waiting (scenario 55) ------------------------


@pytest.mark.parametrize("kind", ["claudeBash", "AskUserQuestion", "elicitationForm", "codexCommand",
                                  "toolRequestUserInput"])
def test_ui_ephemeral_requests_still_wait(monkeypatch, kind):
    _set_timeout(monkeypatch, "approve", 30)

    async def run():
        if kind.startswith("claude") or kind in ("AskUserQuestion", "elicitationForm"):
            agent = _claude_agent(monkeypatch, agent_created=False)
            if kind == "claudeBash":
                coro = agent._handle_pending_request("Bash", DANGEROUS, ToolPermissionContext())
            elif kind == "AskUserQuestion":
                coro = agent._handle_pending_request("AskUserQuestion", QUESTIONS, ToolPermissionContext())
            else:
                coro = agent._handle_elicitation_request({"mcp_server_name": "s", "message": "m", "mode": "form"})
            answer = {"action": "decline"} if kind == "elicitationForm" else PermissionResultDeny(message="no")
        else:
            agent = _codex_agent(monkeypatch, agent_created=False)
            if kind == "codexCommand":
                coro = agent._async_approval_handler(COMMAND, _command_params())
            else:
                coro = agent._async_approval_handler(
                    USER_INPUT, {"threadId": MAIN, "turnId": "turn-1", "itemId": "input-1", "questions": []},
                )
            answer = {"answers": {}} if kind == "toolRequestUserInput" else {"decision": "decline"}
        assert agent.ephemeral and not agent.agent_created
        task = asyncio.create_task(coro)
        for _ in range(50):
            if agent.pending_requests:
                break
            await asyncio.sleep(0)
        (pending,) = agent.pending_requests
        assert not task.done()
        agent._notify_state_change.assert_awaited()
        # The action tools of the non-interactive modes are armed, as today.
        assert (pending.auto_deny_at is not None) == (kind in ("claudeBash", "codexCommand"))
        agent.resolve_pending_request(pending.request_id, answer)
        await asyncio.wait_for(task, 1)

    asyncio.run(run())
