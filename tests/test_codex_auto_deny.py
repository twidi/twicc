"""Codex ``yolo``: automatic answer to dangerous approvals (after a delay or at once), then the reason to the model after a deny.

Design: ``docs/plans/2026-11-23-codex-yolo-approval-auto-deny-spec.md``.
"""

import asyncio
import logging
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from openai_codex.errors import InvalidRequestError

from twicc.agent import AgentState
from twicc.agent import base_agent as base_agent_module
from twicc.agent.auto_deny import AUTO_DENY_MESSAGE, IMMEDIATE_DENY_MESSAGE
from twicc.approval_timeout import ApprovalTimeout
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.helpers import AgentSettings

MAIN = "main-thread"
COMMAND = "item/commandExecution/requestApproval"
FILE = "item/fileChange/requestApproval"
# The approval delay of the setting, in seconds. No test waits it out: a slow
# run cannot reach the deadline before the test is ready for it.
DELAY = 100


def _params(method=COMMAND, *, thread_id=MAIN, item_id="exec-1", started_at_ms=None):
    params = {"threadId": thread_id, "turnId": "turn-1", "itemId": item_id}
    if started_at_ms is not None:
        params["startedAtMs"] = started_at_ms
    if method == COMMAND:
        params["command"] = "/bin/bash -lc 'rm -f /tmp/auto-deny-test/STOP'"
    return params


def _agent(monkeypatch, mode="yolo", *, untrusted=False, delay=DELAY, action="deny") -> CodexAgent:
    monkeypatch.setattr(base_agent_module, "read_approval_timeout", lambda: ApprovalTimeout(action, delay))
    # The timer of an armed request checks the wall-clock deadline this often:
    # ``_after_deadline`` ends the wait at the next check.
    monkeypatch.setattr(base_agent_module, "AUTO_DENY_CHECK_INTERVAL_SECONDS", 0.001)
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


class _ClockPastDeadline:
    """The ``time`` module with a wall clock ``DELAY`` seconds ahead."""

    def __getattr__(self, name):
        return getattr(time, name)

    @staticmethod
    def time():
        return time.time() + DELAY


async def _after_deadline(task):
    """Await the handler of an armed request once its deadline has passed.

    The deadline is a wall-clock instant that the base agent's timer checks
    (``_check_auto_deny``). The base agent reads a clock set past it, like after
    a machine suspend, so the next check resolves the request.
    """
    with patch.object(base_agent_module, "time", _ClockPastDeadline()):
        return await asyncio.wait_for(task, 5)


# --- Arming rule (spec §3) ---------------------------------------------------


@pytest.mark.parametrize("method", [COMMAND, FILE])
def test_action_request_in_yolo_is_armed_and_declined(monkeypatch, method):
    agent = _agent(monkeypatch)

    async def run():
        task, pending = await _ask(agent, method)
        assert pending.auto_deny_at is not None
        assert await _after_deadline(task) == {"decision": "decline"}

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
    agent._untrusted = False

    asyncio.run(agent._open_turn([]))

    assert agent._codex_policy_mode == "yolo"


def test_rejected_turn_start_keeps_the_previous_mode(monkeypatch):
    agent = _agent(monkeypatch, "auto")
    agent.agent_settings = agent.agent_settings._replace(permission_mode="yolo")
    agent._thread = SimpleNamespace(id=MAIN, inject_message=AsyncMock(),
                                    turn_with_policy=AsyncMock(side_effect=RuntimeError("rejected")))
    agent._untrusted = False

    with pytest.raises(RuntimeError):
        asyncio.run(agent._open_turn([]))

    assert agent._codex_policy_mode == "auto"


# --- Follow-up: label, inject, interrupt rule (spec §4 step 5, §5.3, §6) -----

def _label_key(agent, item_id="exec-1"):
    return agent._user_terminated_tool_ids[item_id].ui_message["key"]


def _auto_deny(agent, params, method=COMMAND):
    """Run one request to its auto-deny, then let every inject task finish."""
    async def run():
        task, _ = await _ask(agent, method, params)
        assert await _after_deadline(task) == {"decision": "decline"}
        await asyncio.gather(*agent._auto_deny_inject_tasks)

    asyncio.run(run())


AGENT_LOGGER = "twicc.providers.codex.agent.agent"


def _agent_records(caplog, level, text):
    return [r for r in caplog.records
            if r.name == AGENT_LOGGER and r.levelname == level and text in r.getMessage()]


def _capture_agent_warnings(monkeypatch):
    """Re-enable the agent logger: a logging reconfiguration in an earlier test
    (``disable_existing_loggers`` in ``settings_test``) can leave it disabled."""
    monkeypatch.setattr(logging.getLogger(AGENT_LOGGER), "disabled", False)


async def _never_returns(*args, **kwargs):
    await asyncio.Event().wait()


def test_auto_deny_labels_and_injects_on_request_thread(monkeypatch):
    agent = _agent(monkeypatch)
    _auto_deny(agent, _params(thread_id="child-thread"))
    agent._thread.inject_message.assert_awaited_once_with(
        AUTO_DENY_MESSAGE, role="developer", thread_id="child-thread")
    assert _label_key(agent) == "backend.codex.actionAutoDenied"


def test_handler_returns_without_waiting_for_inject(monkeypatch):
    agent = _agent(monkeypatch)
    agent._thread.inject_message = AsyncMock(side_effect=_never_returns)

    async def run():
        task, _ = await _ask(agent)
        assert await _after_deadline(task) == {"decision": "decline"}
        assert len(agent._auto_deny_inject_tasks) == 1
        for pending_task in agent._auto_deny_inject_tasks:
            pending_task.cancel()

    asyncio.run(run())


def test_user_decline_is_not_an_auto_deny(monkeypatch):
    agent = _agent(monkeypatch, delay=100)

    async def run():
        task, pending = await _ask(agent)
        agent.resolve_pending_request(pending.request_id, {"decision": "decline"})
        assert await task == {"decision": "decline"}

    asyncio.run(run())
    agent._thread.inject_message.assert_not_awaited()
    assert _label_key(agent) == "backend.codex.actionDenied"


def _released_on_arrival(agent, params):
    """Run one request that rule 2 releases on arrival: it never registers."""
    result = asyncio.run(asyncio.wait_for(agent._async_approval_handler(COMMAND, params), 1))
    assert result == {"decision": "decline"}
    assert agent.pending_requests == ()
    # A registration broadcasts the process state: none happened.
    agent._notify_state_change.assert_not_awaited()
    assert agent._auto_deny_inject_tasks == set()


def test_main_thread_interrupt_skips_inject_and_keeps_label(monkeypatch):
    agent = _agent(monkeypatch)
    agent._user_terminated_tool_ids["exec-1"] = "existing interrupt label"
    agent._soft_interrupt_requested_at_ms = 2_000
    _released_on_arrival(agent, _params(started_at_ms=1_000))
    agent._thread.inject_message.assert_not_awaited()
    assert agent._user_terminated_tool_ids["exec-1"] == "existing interrupt label"


def test_queued_request_created_before_interrupt_gets_interrupt_label(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = 2_000
    _released_on_arrival(agent, _params(started_at_ms=1_000))
    agent._thread.inject_message.assert_not_awaited()
    assert _label_key(agent) == "backend.codex.turnInterrupted"


def test_interrupt_before_request_creation_does_not_skip_inject(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = 1_000
    _auto_deny(agent, _params(started_at_ms=2_000))
    agent._thread.inject_message.assert_awaited_once()


def test_sub_agent_request_gets_inject_despite_main_interrupt(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = 2_000
    _auto_deny(agent, _params(thread_id="child-thread", started_at_ms=1_000))
    agent._thread.inject_message.assert_awaited_once()
    assert _label_key(agent) == "backend.codex.actionAutoDenied"


def test_missing_started_at_falls_back_to_arrival_time(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = float("inf")  # after any arrival
    _released_on_arrival(agent, _params())  # no startedAtMs
    agent._thread.inject_message.assert_not_awaited()


def test_missing_started_at_with_older_interrupt_still_injects(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = (time.time() - 60) * 1000  # before the arrival
    _auto_deny(agent, _params())  # no startedAtMs
    agent._thread.inject_message.assert_awaited_once()


def test_v2_sub_agent_refusal_is_not_a_warning(monkeypatch, caplog):
    _capture_agent_warnings(monkeypatch)
    caplog.set_level(logging.DEBUG, logger=AGENT_LOGGER)
    agent = _agent(monkeypatch)
    agent._thread.inject_message = AsyncMock(side_effect=InvalidRequestError(
        -32600, "direct app-server input is not allowed for multi-agent v2 sub-agents"))
    _auto_deny(agent, _params(thread_id="child-thread"))
    agent._thread.inject_message.assert_awaited_once()
    assert _agent_records(caplog, "DEBUG", "v2 sub-agent thread child-thread")
    assert not _agent_records(caplog, "WARNING", "Auto-deny reason not sent")


def test_other_inject_failure_is_a_warning(monkeypatch, caplog):
    _capture_agent_warnings(monkeypatch)
    agent = _agent(monkeypatch)
    agent._thread.inject_message = AsyncMock(side_effect=RuntimeError("transport closed"))
    _auto_deny(agent, _params())
    assert _agent_records(caplog, "WARNING", "Auto-deny reason not sent to thread main-thread")


def test_inject_failure_after_the_agent_died_is_not_a_warning(monkeypatch, caplog):
    _capture_agent_warnings(monkeypatch)
    agent = _agent(monkeypatch)

    async def die_then_fail(*args, **kwargs):
        agent.state = AgentState.DEAD  # killed while the inject waited
        raise RuntimeError("transport closed")

    agent._thread.inject_message = AsyncMock(side_effect=die_then_fail)
    _auto_deny(agent, _params())
    assert not _agent_records(caplog, "WARNING", "Auto-deny reason not sent")


def test_interrupt_at_the_request_creation_instant_skips_inject(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = 1_000
    _released_on_arrival(agent, _params(started_at_ms=1_000))
    agent._thread.inject_message.assert_not_awaited()


def test_kill_during_wait_sends_nothing(monkeypatch):
    agent = _agent(monkeypatch, delay=100)

    async def run():
        task, _ = await _ask(agent)
        agent._cancel_all_pending_futures()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    agent._thread.inject_message.assert_not_awaited()
    assert "exec-1" not in agent._user_terminated_tool_ids


def test_soft_interrupt_stamps_before_its_rpc_returns(monkeypatch):
    agent = _agent(monkeypatch)
    agent._completion_interrupt_candidate = AsyncMock(return_value=False)

    async def run():
        release = asyncio.Event()

        async def blocked_interrupt():
            await release.wait()

        agent._current_turn = SimpleNamespace(interrupt=AsyncMock(side_effect=blocked_interrupt))
        task = asyncio.create_task(agent.soft_interrupt())
        for _ in range(50):
            if agent._soft_interrupt_requested_at_ms is not None:
                break
            await asyncio.sleep(0)
        assert agent._soft_interrupt_requested_at_ms is not None
        assert not task.done()
        release.set()
        assert await task is True

    asyncio.run(run())


def test_failed_soft_interrupt_restores_the_previous_stamp(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = 5.0
    agent._completion_interrupt_candidate = AsyncMock(return_value=False)
    agent._current_turn = SimpleNamespace(interrupt=AsyncMock(side_effect=RuntimeError("boom")))
    assert asyncio.run(agent.soft_interrupt()) is False
    assert agent._soft_interrupt_requested_at_ms == 5.0


def test_dead_agent_sends_no_reason(monkeypatch):
    agent = _agent(monkeypatch)
    agent.state = AgentState.DEAD
    asyncio.run(agent._send_auto_deny_reason(MAIN, AUTO_DENY_MESSAGE))
    agent._thread.inject_message.assert_not_awaited()


def test_approval_bridge_logs_carry_the_codex_provider_tag(monkeypatch):
    # The bridge runs in a context copied from the SDK reader thread, which
    # carries no provider tag; the handler and the inject task it starts must
    # tag their log lines ``codex``, not ``global``.
    from twicc.logging_context import current_provider

    agent = _agent(monkeypatch)
    seen = []

    async def record_tag(*args, **kwargs):
        seen.append(current_provider.get())

    agent._thread.inject_message = AsyncMock(side_effect=record_tag)
    _auto_deny(agent, _params())
    assert seen == ["codex"]


# --- Approval timeout setting: approve, and rule 2 (spec 2026-11-23 setting §4, §4.1, §5.2)


def test_approve_accepts_without_label_or_inject(monkeypatch):
    agent = _agent(monkeypatch, action="approve")

    async def run():
        task, _ = await _ask(agent)
        return await _after_deadline(task)

    assert asyncio.run(run()) == {"decision": "accept"}
    agent._thread.inject_message.assert_not_awaited()
    assert "exec-1" not in agent._user_terminated_tool_ids


def test_sub_agent_approve_after_main_interrupt_is_denied_with_reason(monkeypatch):
    agent = _agent(monkeypatch, action="approve")

    async def run():
        task, _ = await _ask(agent, params=_params(thread_id="child-thread", started_at_ms=1_000))
        await agent.note_interrupt_requested(stop=False)
        agent._soft_interrupt_requested_at_ms = 2_000
        assert await _after_deadline(task) == {"decision": "decline"}
        await asyncio.gather(*agent._auto_deny_inject_tasks)

    asyncio.run(run())
    agent._thread.inject_message.assert_awaited_once()


@pytest.mark.parametrize("action", ["deny", "approve", "wait"])
def test_soft_interrupt_releases_main_thread_requests_at_once(monkeypatch, action):
    agent = _agent(monkeypatch, action=action, delay=100)
    agent._completion_interrupt_candidate = AsyncMock(return_value=False)
    agent._current_turn = SimpleNamespace(interrupt=AsyncMock())

    async def run():
        task, _ = await _ask(agent)
        await agent.soft_interrupt()
        return await asyncio.wait_for(task, 1)

    assert asyncio.run(run()) == {"decision": "decline"}
    agent._thread.inject_message.assert_not_awaited()
    assert _label_key(agent) == "backend.codex.turnInterrupted"


def test_soft_interrupt_keeps_sub_agent_requests_waiting(monkeypatch):
    agent = _agent(monkeypatch, action="wait")
    agent._completion_interrupt_candidate = AsyncMock(return_value=False)
    agent._current_turn = SimpleNamespace(interrupt=AsyncMock())

    async def run():
        task, pending = await _ask(agent, params=_params(thread_id="child-thread"))
        await agent.soft_interrupt()
        await asyncio.sleep(0.05)
        assert not task.done()
        agent.resolve_pending_request(pending.request_id, {"decision": "accept"})
        await task

    asyncio.run(run())


def test_sub_agent_request_after_interrupt_is_denied_until_next_message(monkeypatch):
    agent = _agent(monkeypatch, action="approve")

    async def run():
        await agent.note_interrupt_requested(stop=False)
        task, _ = await _ask(agent, params=_params(
            thread_id="child-thread", started_at_ms=int(time.time() * 1000) + 1_000))
        result = await _after_deadline(task)
        await asyncio.gather(*agent._auto_deny_inject_tasks)
        return result

    assert asyncio.run(run()) == {"decision": "decline"}


def test_queued_main_thread_request_after_interrupt_is_released(monkeypatch):
    agent = _agent(monkeypatch, action="wait")
    agent._soft_interrupt_requested_at_ms = 2_000
    result = asyncio.run(asyncio.wait_for(
        agent._async_approval_handler(COMMAND, _params(started_at_ms=1_000)), 1))
    assert result == {"decision": "decline"}
    assert agent.pending_requests == ()
    assert _label_key(agent) == "backend.codex.turnInterrupted"


def test_main_thread_deadline_before_the_codex_stamp_skips_inject(monkeypatch):
    # ``interrupt_agent`` stamps the base agent, then awaits a broadcast before
    # ``soft_interrupt`` stamps Codex: a deadline in that window is an interrupt.
    agent = _agent(monkeypatch)

    async def run():
        task, _ = await _ask(agent, params=_params(started_at_ms=int(time.time() * 1000) - 1_000))
        agent.mark_interrupt_requested(stop=False)
        assert agent._soft_interrupt_requested_at_ms is None
        assert await _after_deadline(task) == {"decision": "decline"}
        await asyncio.gather(*agent._auto_deny_inject_tasks)

    asyncio.run(run())
    agent._thread.inject_message.assert_not_awaited()
    assert _label_key(agent) == "backend.codex.turnInterrupted"


@pytest.mark.parametrize("turn", ["failing", "absent"])
def test_an_interrupt_that_never_reached_codex_does_not_count_as_one(monkeypatch, turn):
    # The base stamp stays (rule 1), but the turn was not interrupted: a main-thread
    # request created before it still gets the reason, like the Codex stamp rollback.
    agent = _agent(monkeypatch)
    agent._completion_interrupt_candidate = AsyncMock(return_value=False)
    agent._current_turn = (
        SimpleNamespace(interrupt=AsyncMock(side_effect=RuntimeError("boom"))) if turn == "failing" else None
    )

    async def run():
        await agent.note_interrupt_requested(stop=False)
        assert await agent.soft_interrupt() is False
        task, _ = await _ask(agent, params=_params(started_at_ms=1_000))
        assert await _after_deadline(task) == {"decision": "decline"}
        await asyncio.gather(*agent._auto_deny_inject_tasks)

    asyncio.run(run())
    agent._thread.inject_message.assert_awaited_once()
    assert _label_key(agent) == "backend.codex.actionAutoDenied"


# --- No delay: the answer leaves at once, and nothing shows the request ---------


def _answered_at_once(agent, method=COMMAND, params=None):
    """Run one request that the delay ``0`` answers at once: it never registers."""
    async def run():
        result = await asyncio.wait_for(agent._async_approval_handler(method, params or _params(method)), 1)
        await asyncio.gather(*agent._auto_deny_inject_tasks)
        return result

    result = asyncio.run(run())
    assert agent.pending_requests == ()
    # A registration broadcasts the process state: none happened.
    agent._notify_state_change.assert_not_awaited()
    return result


@pytest.mark.parametrize("method", [COMMAND, FILE])
def test_no_delay_approve_accepts_at_once_without_label_or_inject(monkeypatch, method):
    agent = _agent(monkeypatch, action="approve", delay=0)
    assert _answered_at_once(agent, method) == {"decision": "accept"}
    agent._thread.inject_message.assert_not_awaited()
    assert "exec-1" not in agent._user_terminated_tool_ids


def test_no_delay_deny_declines_at_once_with_its_own_label_and_reason(monkeypatch):
    agent = _agent(monkeypatch, delay=0)
    assert _answered_at_once(agent, params=_params(thread_id="child-thread")) == {"decision": "decline"}
    agent._thread.inject_message.assert_awaited_once_with(
        IMMEDIATE_DENY_MESSAGE, role="developer", thread_id="child-thread")
    assert _label_key(agent) == "backend.codex.actionDeniedWithoutAsking"
    assert agent.auto_denied_request_ids == set()


def test_no_delay_sub_agent_approve_after_an_interrupt_is_denied_with_the_reason(monkeypatch):
    agent = _agent(monkeypatch, action="approve", delay=0)
    asyncio.run(agent.note_interrupt_requested(stop=False))
    agent._notify_state_change.reset_mock()
    params = _params(thread_id="child-thread", started_at_ms=int(time.time() * 1000) + 1_000)
    assert _answered_at_once(agent, params=params) == {"decision": "decline"}
    agent._thread.inject_message.assert_awaited_once_with(
        IMMEDIATE_DENY_MESSAGE, role="developer", thread_id="child-thread")


def test_no_delay_main_thread_request_before_a_soft_interrupt_gets_the_interrupt_label(monkeypatch):
    agent = _agent(monkeypatch, action="approve", delay=0)
    agent._soft_interrupt_requested_at_ms = 2_000
    assert _answered_at_once(agent, params=_params(started_at_ms=1_000)) == {"decision": "decline"}
    agent._thread.inject_message.assert_not_awaited()
    assert _label_key(agent) == "backend.codex.turnInterrupted"


@pytest.mark.parametrize("action", ["deny", "approve"])
def test_no_delay_request_during_a_stop_is_released_like_an_interrupt(monkeypatch, action):
    agent = _agent(monkeypatch, action=action, delay=0)
    asyncio.run(agent.note_interrupt_requested(stop=True))
    agent._notify_state_change.reset_mock()
    # A sub-agent thread: rule 2 does not apply, only the stop rule can release it.
    params = _params(thread_id="child-thread", started_at_ms=int(time.time() * 1000) + 1_000)
    assert _answered_at_once(agent, params=params) == {"decision": "decline"}
    agent._thread.inject_message.assert_not_awaited()
    assert _label_key(agent) == "backend.codex.turnInterrupted"


@pytest.mark.parametrize("mode,method,untrusted", [
    ("auto", COMMAND, False),
    ("yolo", "item/permissions/requestApproval", False),
    ("yolo", "item/tool/requestUserInput", False),
    ("yolo", COMMAND, True),
])
def test_no_delay_leaves_everything_else_waiting(monkeypatch, mode, method, untrusted):
    agent = _agent(monkeypatch, mode, untrusted=untrusted, action="approve", delay=0)

    async def run():
        task, pending = await _ask(agent, method, _params(method))
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, {"decision": "accept"})
        await task

    asyncio.run(run())
