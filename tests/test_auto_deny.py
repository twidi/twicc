"""Automatic answer to armed approval requests: the base timer, the answer at once and the wire field.

Design: ``docs/plans/2026-10-08-bypass-approval-auto-deny-spec.md`` (§4) and
``docs/plans/2026-11-23-approval-timeout-setting-spec.md`` (§4, §5.1).
"""

import asyncio
from dataclasses import replace
import time

import pytest

from tests.virtual_clock import VirtualClock
from twicc.agent import base_agent as base_agent_module
from twicc.agent.auto_deny import (
    AUTO_DENY_DELAY_SECONDS,
    AUTO_DENY_MESSAGE,
    AUTO_DENY_TOOLS,
    IMMEDIATE_DENY_MESSAGE,
    ArmableValues,
    AutoResolution,
    auto_deny_remaining,
)
from twicc.approval_timeout import ApprovalTimeout
from twicc.agent.base_agent import BaseAgent
from twicc.agent.states import AgentInfo, AgentState, PendingRequest, serialize_agent_info
from twicc.core.enums import Provider
from twicc.providers.helpers import AgentSettings

# Stand for the provider's deny and approve values: the base class never looks inside them.
DENY = object()
APPROVE = object()
IMMEDIATE_DENY = object()


class _Agent(BaseAgent):
    """Minimal concrete agent — the timer lives on the base class."""

    provider = Provider.CLAUDE_CODE

    async def start(self, *args, **kwargs):  # pragma: no cover - unused
        raise NotImplementedError

    async def send_message(self, *args, **kwargs):  # pragma: no cover - unused
        raise NotImplementedError

    async def stop(self, *args, **kwargs):  # pragma: no cover - unused
        raise NotImplementedError


@pytest.fixture
def clock(monkeypatch):
    """The clock the base agent reads, and the loop of the scenario follows: a deadline takes no real time."""
    clock = VirtualClock()
    monkeypatch.setattr(base_agent_module, "time", clock)
    return clock


def _now() -> float:
    """The wall clock as the base agent reads it."""
    return base_agent_module.time.time()


def _make_agent():
    return _Agent(session_id="s-1", project_id="-p", cwd="/tmp", agent_settings=AgentSettings())


def _request(request_id="r-1", *, created_at=None):
    return PendingRequest(
        request_id=request_id,
        request_type="tool_approval",
        tool_name="Bash",
        tool_input={"command": "rm -rf /tmp/x"},
        created_at=_now() if created_at is None else created_at,
    )


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------


def test_the_message_names_no_delay():
    assert AUTO_DENY_DELAY_SECONDS == 120
    assert "in time" in AUTO_DENY_MESSAGE
    assert "minute" not in AUTO_DENY_MESSAGE and "second" not in AUTO_DENY_MESSAGE
    assert "find another way" in AUTO_DENY_MESSAGE


def test_the_immediate_message_does_not_say_that_nobody_answered():
    assert "in time" not in IMMEDIATE_DENY_MESSAGE and "did not answer" not in IMMEDIATE_DENY_MESSAGE
    assert "without asking the user" in IMMEDIATE_DENY_MESSAGE
    assert "find another way" in IMMEDIATE_DENY_MESSAGE


def test_the_allow_list_holds_only_action_tools():
    assert AUTO_DENY_TOOLS == {"Bash", "PowerShell", "Monitor", "Write", "Edit", "MultiEdit", "NotebookEdit"}


def test_remaining_is_none_when_unarmed_and_floored_at_zero():
    assert auto_deny_remaining(_request(), _now()) is None
    armed = replace(_request(), auto_deny_at=1000.0)
    assert auto_deny_remaining(armed, 940.04) == 60.0
    assert auto_deny_remaining(armed, 1005.0) == 0.0


# ---------------------------------------------------------------------------
# The base timer
# ---------------------------------------------------------------------------


def test_an_unanswered_armed_request_resolves_with_the_deny_value(timeout, clock):
    timeout("deny")
    agent = _make_agent()

    outcome = clock.run(agent._await_armable_request(_request(), _values()))

    assert outcome.response is DENY
    assert agent.pending_requests == ()
    assert agent.last_pending_resolved_at > 0
    assert agent._auto_deny_timers == {}


def test_an_armed_request_carries_its_deadline_and_an_answer_wins(timeout, clock):
    timeout("deny")
    agent = _make_agent()
    request = _request()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(request, _values()))
        await asyncio.sleep(0)
        (pending,) = agent.pending_requests
        assert pending.auto_deny_at == pytest.approx(request.created_at + 0.2, abs=1e-3)
        assert request.request_id in agent._auto_deny_timers
        assert agent.resolve_pending_request(request.request_id, "allow")
        return await task

    assert clock.run(run()) == ("allow", AutoResolution.ANSWERED)
    assert agent._auto_deny_timers == {}


def test_an_unarmed_request_has_no_deadline_and_no_timer(clock):
    agent = _make_agent()
    request = _request()

    async def run():
        task = asyncio.create_task(agent._await_pending_request(request))
        await asyncio.sleep(0)
        (pending,) = agent.pending_requests
        assert pending.auto_deny_at is None
        assert agent._auto_deny_timers == {}
        agent.resolve_pending_request(request.request_id, "allow")
        return await task

    assert clock.run(run()) == "allow"


def test_a_deadline_already_passed_denies_at_once(timeout, clock):
    timeout("deny", seconds=AUTO_DENY_DELAY_SECONDS)
    agent = _make_agent()
    request = _request(created_at=_now() - AUTO_DENY_DELAY_SECONDS - 1)
    started = clock.monotonic()

    assert clock.run(agent._await_armable_request(request, _values())).response is DENY
    assert clock.monotonic() - started < 1  # at once: no check waits for a later deadline


def test_the_check_reschedules_until_the_deadline(timeout, clock):
    timeout("deny")
    agent = _make_agent()
    request = _request()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(request, _values()))
        await asyncio.sleep(0.05)
        assert not task.done()
        assert request.request_id in agent._auto_deny_timers
        return await asyncio.wait_for(task, 2)

    assert clock.run(run()).response is DENY


class _TimeWithWallClock:
    """The real ``time`` module, except ``time()`` returns a fixed wall clock."""

    def __init__(self, now):
        self._now = now

    def time(self):
        return self._now

    def __getattr__(self, name):
        return getattr(time, name)


def test_a_wall_clock_jump_denies_at_the_next_check(monkeypatch, timeout, clock):
    # A machine suspend does not advance the event-loop clock: only the
    # wall-clock re-check can see that the deadline has passed.
    timeout("deny", seconds=100)
    agent = _make_agent()
    request = _request()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(request, _values()))
        await asyncio.sleep(0.05)
        assert not task.done()
        jumped = _now() + 200
        # Only ``time.time`` moves, and only as seen by base_agent: every other
        # ``time.*`` falls through to the real module.
        monkeypatch.setattr(base_agent_module, "time", _TimeWithWallClock(jumped))
        return await asyncio.wait_for(task, 1)

    assert clock.run(run()).response is DENY


def test_a_cancelled_wait_leaves_no_timer(timeout, clock):
    timeout("deny")
    agent = _make_agent()
    request = _request()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(request, _values()))
        await asyncio.sleep(0)
        agent._cancel_all_pending_futures()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert agent._auto_deny_timers == {}

    clock.run(run())
    assert agent.pending_requests == ()


def test_a_check_after_an_answer_is_a_no_op(clock):
    agent = _make_agent()

    async def run():
        future = asyncio.get_running_loop().create_future()
        future.set_result("allow")
        armed = replace(_request(), auto_deny_at=_now() - 1)
        agent._check_auto_deny(armed, future, _values())
        assert future.result() == "allow"
        assert agent._auto_deny_timers == {}

    clock.run(run())


def test_a_check_without_the_live_entry_denies_never_approves(clock):
    # The request as first registered can say approve; without the live entry,
    # nothing proves that no interrupt downgraded it, so the timer denies.
    agent = _make_agent()

    async def run():
        future = asyncio.get_running_loop().create_future()
        armed = replace(_request(), auto_deny_at=_now() - 1, auto_action="approve", auto_deny_delay=30)
        assert agent._pending_requests == {}
        agent._check_auto_deny(armed, future, _values())
        assert future.result() is DENY
        assert agent._pending_resolutions == {"r-1": AutoResolution.TIMER_DENY}
        assert agent.auto_denied_request_ids == {"r-1"} and agent.last_auto_deny_delay == 30

    clock.run(run())


def test_parallel_requests_keep_their_own_timers(timeout, clock):
    timeout("deny")
    agent = _make_agent()
    first, second = _request("r-1"), _request("r-2")

    async def run():
        first_task = asyncio.create_task(agent._await_armable_request(first, _values()))
        second_task = asyncio.create_task(agent._await_armable_request(second, _values()))
        await asyncio.sleep(0)
        assert set(agent._auto_deny_timers) == {"r-1", "r-2"}
        agent.resolve_pending_request("r-1", "allow")
        assert (await first_task).response == "allow"
        assert set(agent._auto_deny_timers) == {"r-2"}
        return await asyncio.wait_for(second_task, 2)

    assert clock.run(run()).response is DENY
    assert agent._auto_deny_timers == {}


# ---------------------------------------------------------------------------
# The process-state payload
# ---------------------------------------------------------------------------


def _info(*pending):
    now = _now()
    return AgentInfo(
        session_id="s-1", project_id="-p", provider=Provider.CLAUDE_CODE,
        state=AgentState.ASSISTANT_TURN, previous_state=None,
        started_at=now, state_changed_at=now, last_activity=now,
        pending_requests=pending,
    )


def test_the_payload_carries_the_remaining_seconds_only_when_armed():
    armed = replace(_request("armed"), auto_deny_at=_now() + 60)
    plain = _request("plain")

    entries = {e["request_id"]: e for e in serialize_agent_info(_info(armed, plain))["pending_requests"]}

    assert 59 <= entries["armed"]["auto_deny_in_seconds"] <= 60
    assert "auto_deny_in_seconds" not in entries["plain"]


def test_a_passed_deadline_is_sent_as_zero():
    late = replace(_request(), auto_deny_at=_now() - 5)

    (entry,) = serialize_agent_info(_info(late))["pending_requests"]

    assert entry["auto_deny_in_seconds"] == 0.0


# ---------------------------------------------------------------------------
# The armable wait (approval timeout setting)
# ---------------------------------------------------------------------------


def _values(origin_at=None):
    return ArmableValues(DENY, APPROVE, _now() if origin_at is None else origin_at, IMMEDIATE_DENY, None)


@pytest.fixture
def timeout(monkeypatch):
    """Set the approval timeout setting the base agent reads."""

    def set_(action, seconds=0.2):
        monkeypatch.setattr(base_agent_module, "read_approval_timeout", lambda: ApprovalTimeout(action, seconds))
        monkeypatch.setattr(base_agent_module, "AUTO_DENY_CHECK_INTERVAL_SECONDS", 0.02)

    return set_


async def _registered(agent, task):
    for _ in range(50):
        if agent.pending_requests:
            return agent.pending_requests[0]
        await asyncio.sleep(0)
    raise AssertionError("request never registered")


def test_deny_action_resolves_with_deny_and_marks_auto_denied(timeout, clock):
    timeout("deny")
    agent = _make_agent()
    outcome = clock.run(agent._await_armable_request(_request(), _values()))
    assert outcome.response is DENY and outcome.resolution is AutoResolution.TIMER_DENY
    assert agent.auto_denied_request_ids == {"r-1"} and agent.last_auto_deny_delay == 0.2
    assert agent._pending_resolutions == {} and agent._auto_deny_timers == {}


def test_approve_action_resolves_with_approve_and_no_auto_denied_mark(timeout, clock):
    timeout("approve")
    agent = _make_agent()
    outcome = clock.run(agent._await_armable_request(_request(), _values()))
    assert outcome.response is APPROVE and outcome.resolution is AutoResolution.TIMER_APPROVE
    assert agent.auto_denied_request_ids == set()
    assert agent._pending_resolutions == {}


def test_an_armed_request_carries_its_action_and_delay(timeout, clock):
    timeout("approve", seconds=30)
    agent = _make_agent()
    request = _request()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(request, _values()))
        pending = await _registered(agent, task)
        assert pending.auto_deny_at == pytest.approx(request.created_at + 30)
        assert pending.auto_action == "approve" and pending.auto_deny_delay == 30
        agent.resolve_pending_request(pending.request_id, "user")
        return await task

    assert clock.run(run()) == ("user", AutoResolution.ANSWERED)


def test_wait_action_arms_nothing(timeout, clock):
    timeout("wait")
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(_request(), _values()))
        pending = await _registered(agent, task)
        assert pending.auto_deny_at is None and pending.auto_action is None
        assert agent._auto_deny_timers == {}
        agent.resolve_pending_request(pending.request_id, "user")
        return await task

    outcome = clock.run(run())
    assert outcome == ("user", AutoResolution.ANSWERED)


def test_setting_is_read_once_at_arrival(timeout, clock):
    timeout("approve", seconds=100)
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(_request(), _values()))
        await _registered(agent, task)
        timeout("deny", seconds=0.01)  # the user changes the setting meanwhile
        await asyncio.sleep(0.1)
        assert agent.pending_requests[0].auto_action == "approve"
        assert agent.pending_requests[0].auto_deny_delay == 100
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    clock.run(run())
    assert agent._pending_resolutions == {}


@pytest.mark.parametrize("stop", [False, True])
def test_interrupt_downgrades_pending_approve_and_broadcasts(timeout, stop, clock):
    timeout("approve")
    agent = _make_agent()
    notified = []

    async def notify():
        notified.append(agent.pending_requests[0].auto_action if agent.pending_requests else None)

    agent._notify_state_change = notify

    async def run():
        task = asyncio.create_task(agent._await_armable_request(_request(), _values()))
        await _registered(agent, task)
        await agent.note_interrupt_requested(stop=stop)
        assert notified[-1] == "deny"
        return await task

    outcome = clock.run(run())
    assert outcome.response is DENY and outcome.resolution is AutoResolution.TIMER_DENY
    assert agent.auto_denied_request_ids == {"r-1"}


def test_an_interrupt_that_changes_nothing_does_not_broadcast(timeout, clock):
    timeout("deny", seconds=100)
    agent = _make_agent()
    notified = []

    async def notify():
        notified.append(True)

    agent._notify_state_change = notify

    async def run():
        task = asyncio.create_task(agent._await_armable_request(_request(), _values()))
        await _registered(agent, task)
        count = len(notified)
        assert agent.mark_interrupt_requested(stop=False) is False
        await agent.note_interrupt_requested(stop=False)
        assert len(notified) == count
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    clock.run(run())


def test_request_created_before_an_interrupt_is_armed_deny(timeout, clock):
    timeout("approve")
    agent = _make_agent()
    clock.run(agent.note_interrupt_requested(stop=False))
    # Lift the approve block (rule 1b): only the "covered" rule (rule 1) can deny now.
    agent._note_external_send()
    assert agent._approve_blocked is False
    outcome = clock.run(agent._await_armable_request(_request(), _values(origin_at=_now() - 60)))
    assert outcome.response is DENY
    assert outcome.resolution is AutoResolution.TIMER_DENY


def test_request_created_after_an_interrupt_is_blocked_until_the_next_message(timeout, clock):
    timeout("approve")
    agent = _make_agent()
    clock.run(agent.note_interrupt_requested(stop=False))
    later = _values(origin_at=_now() + 1)
    assert clock.run(agent._await_armable_request(_request("r-1"), later)).response is DENY
    agent._note_external_send()
    assert clock.run(agent._await_armable_request(_request("r-2"), _values(origin_at=_now() + 1))).response is APPROVE


def test_an_internal_send_keeps_the_block(timeout, clock):
    timeout("approve")
    agent = _make_agent()
    clock.run(agent.note_interrupt_requested(stop=False))
    agent._note_external_send(lift_approve_block=False)
    assert clock.run(agent._await_armable_request(_request(), _values(origin_at=_now() + 1))).response is DENY


@pytest.mark.parametrize("action", ["deny", "approve", "wait"])
def test_request_during_stop_is_denied_at_once(timeout, action, clock):
    timeout(action, seconds=100)
    agent = _make_agent()
    clock.run(agent.note_interrupt_requested(stop=True))
    outcome = clock.run(asyncio.wait_for(agent._await_armable_request(_request(), _values()), 1))
    assert outcome == (DENY, AutoResolution.RELEASED)
    assert agent.pending_requests == () and agent.auto_denied_request_ids == set()
    assert agent._pending_resolutions == {}


def test_release_resolves_at_once_without_auto_denied_mark(timeout, clock):
    timeout("wait")
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(_request(), _values()))
        pending = await _registered(agent, task)
        assert agent._release_pending_request(pending.request_id, "released") is True
        assert agent._release_pending_request(pending.request_id, "again") is False
        return await task

    assert clock.run(run()) == ("released", AutoResolution.RELEASED)
    assert agent.auto_denied_request_ids == set()
    assert agent._pending_resolutions == {}


def test_release_of_an_unknown_request_is_refused():
    assert _make_agent()._release_pending_request("nope", "released") is False


def test_a_release_on_the_old_path_leaves_no_resolution_behind(clock):
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_pending_request(_request()))
        await _registered(agent, task)
        assert agent._release_pending_request("r-1", "released") is True
        return await task

    assert clock.run(run()) == "released"
    assert agent._pending_resolutions == {}


def test_payload_carries_action_and_delay_when_armed():
    armed = replace(_request("armed"), auto_deny_at=_now() + 30, auto_action="approve", auto_deny_delay=30)
    plain = _request("plain")

    entries = {e["request_id"]: e for e in serialize_agent_info(_info(armed, plain))["pending_requests"]}

    assert entries["armed"]["auto_action"] == "approve" and entries["armed"]["auto_deny_delay_seconds"] == 30
    assert "auto_action" not in entries["plain"] and "auto_deny_delay_seconds" not in entries["plain"]


# ---------------------------------------------------------------------------
# No delay: the answer leaves before the request is shown anywhere
# ---------------------------------------------------------------------------


def _silent_agent():
    """An agent that records every signal a registered request would send."""
    agent = _make_agent()
    signals = []

    async def notify():
        signals.append("state")

    agent._notify_state_change = notify
    agent._completion_awaiting_changed = lambda awaiting: signals.append(("awaiting", awaiting))
    return agent, signals


@pytest.mark.parametrize("action,response,resolution", [
    ("deny", IMMEDIATE_DENY, AutoResolution.IMMEDIATE_DENY),
    ("approve", APPROVE, AutoResolution.IMMEDIATE_APPROVE),
])
def test_no_delay_answers_at_once_and_shows_nothing(timeout, clock, action, response, resolution):
    timeout(action, seconds=0)
    agent, signals = _silent_agent()
    resolved_at = agent.last_pending_resolved_at

    outcome = clock.run(asyncio.wait_for(agent._await_armable_request(_request(), _values()), 1))

    assert outcome == (response, resolution)
    assert signals == [] and agent.pending_requests == ()
    # No wait was open: nothing to close in the timeline, no user-wait to exclude.
    assert agent.auto_denied_request_ids == set() and agent.last_auto_deny_delay is None
    assert agent.last_pending_resolved_at == resolved_at
    assert agent._pending_resolutions == {} and agent._auto_deny_timers == {} and agent._pending_futures == {}


def test_wait_ignores_a_stored_zero_delay(timeout, clock):
    timeout("wait", seconds=0)
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(_request(), _values()))
        pending = await _registered(agent, task)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, "user")
        return await task

    assert clock.run(run()) == ("user", AutoResolution.ANSWERED)


def test_immediate_approve_is_a_deny_after_an_interrupt_until_the_next_message(timeout, clock):
    timeout("approve", seconds=0)
    agent, signals = _silent_agent()
    clock.run(agent.note_interrupt_requested(stop=False))
    del signals[:]

    blocked = clock.run(agent._await_armable_request(_request("r-1"), _values(origin_at=_now() + 1)))
    assert blocked == (IMMEDIATE_DENY, AutoResolution.IMMEDIATE_DENY)
    agent._note_external_send()
    allowed = clock.run(agent._await_armable_request(_request("r-2"), _values(origin_at=_now() + 1)))
    assert allowed == (APPROVE, AutoResolution.IMMEDIATE_APPROVE)
    assert signals == []


def test_immediate_approve_is_a_deny_for_a_request_created_before_an_interrupt(timeout, clock):
    timeout("approve", seconds=0)
    agent = _make_agent()
    clock.run(agent.note_interrupt_requested(stop=False))
    # Lift the approve block (rule 1b): only the "covered" rule (rule 1) can deny now.
    agent._note_external_send()

    outcome = clock.run(agent._await_armable_request(_request(), _values(origin_at=_now() - 60)))

    assert outcome == (IMMEDIATE_DENY, AutoResolution.IMMEDIATE_DENY)


@pytest.mark.parametrize("action", ["deny", "approve"])
def test_a_stop_wins_over_no_delay(timeout, clock, action):
    timeout(action, seconds=0)
    agent = _make_agent()
    clock.run(agent.note_interrupt_requested(stop=True))

    outcome = clock.run(agent._await_armable_request(_request(), _values()))

    assert outcome == (DENY, AutoResolution.RELEASED)


@pytest.mark.parametrize("stop", [False, True])
def test_an_answer_at_once_never_completes_the_request_for_display(timeout, clock, stop):
    timeout("deny", seconds=0 if not stop else 100)
    agent = _make_agent()
    if stop:
        clock.run(agent.note_interrupt_requested(stop=True))
    completed = []

    clock.run(agent._await_armable_request(_request(), _values(), for_display=completed.append))

    assert completed == []


@pytest.mark.parametrize("action", ["deny", "wait"])
def test_a_registered_request_is_completed_for_display(timeout, clock, action):
    timeout(action, seconds=100)
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(
            _request(), _values(), for_display=lambda pending: replace(pending, permission_suggestions=["shown"])))
        pending = await _registered(agent, task)
        assert pending.permission_suggestions == ["shown"]
        assert (pending.auto_deny_at is not None) is (action == "deny")
        agent.resolve_pending_request(pending.request_id, "user")
        return await task

    assert clock.run(run()) == ("user", AutoResolution.ANSWERED)


@pytest.mark.parametrize("action,interrupt,expected", [
    ("approve", None, "Approving Bash request r-1 at once"),
    ("deny", None, "Denying Bash request r-1 at once"),
    ("approve", "blocked", "Denying (an interrupt forbids the approval until the next message) Bash request r-1 at once"),
    ("approve", "covered", "Denying (an interrupt came after the creation of the request) Bash request r-1 at once"),
])
def test_the_log_of_an_answer_at_once_names_its_cause(timeout, clock, monkeypatch, caplog, action, interrupt, expected):
    # A logging reconfiguration in an earlier test can leave the logger disabled.
    monkeypatch.setattr(base_agent_module.logger, "disabled", False)
    timeout(action, seconds=0)
    agent = _make_agent()
    origin_at = _now() + 1
    if interrupt:
        clock.run(agent.note_interrupt_requested(stop=False))
    if interrupt == "covered":
        # The next message lifted the block (rule 1b); the request is older than the interrupt (rule 1).
        agent._note_external_send()
        origin_at = _now() - 60

    with caplog.at_level("INFO", logger=base_agent_module.logger.name):
        clock.run(agent._await_armable_request(_request(), _values(origin_at=origin_at)))

    assert [r.getMessage() for r in caplog.records if "at once" in r.getMessage()] == [
        f"[session s-1] {expected}: the approval delay is 0",
    ]


def test_the_log_of_an_answer_at_once_names_the_action_of_the_conversation(timeout, clock, monkeypatch, caplog):
    monkeypatch.setattr(base_agent_module.logger, "disabled", False)
    timeout("approve", seconds=0)
    values = _values()._replace(action_ref="toolu_42")

    with caplog.at_level("INFO", logger=base_agent_module.logger.name):
        clock.run(_make_agent()._await_armable_request(_request(), values))

    assert [r.getMessage() for r in caplog.records if "at once" in r.getMessage()] == [
        "[session s-1] Approving Bash request r-1 (toolu_42) at once: the approval delay is 0",
    ]
