"""Auto-resume after a provider error.

Design: ``docs/plans/2026-12-02-provider-error-auto-resume-design.md``. A turn that ends on a
rate limit, a quota or a provider outage is resumed by TwiCC on its own, at the quota reset or
after a backoff; a spend limit, a user stop or a backend stop never is.
"""

import asyncio
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from django.utils import timezone

from openai_codex.generated.v2_all import CodexErrorInfo
from tests.db_write_helpers import run_with_direct_writes
from twicc import backend_stop
from twicc.agent import auto_resume
from twicc.agent.auto_resume import (
    IN_FLIGHT, SCHEDULED, UNCHANGED, TurnEnd, backoff_seconds, mutes_user_turn, schedule, transition,
)
from twicc.agent.completion_types import CompletionSnapshot
from twicc.core.enums import Provider
from twicc.core.models import (
    Project, Session, SessionType, TimelineActor, TimelineEvent, TimelineKind, UsageSnapshot,
)
from twicc.core.services.send_message import SendMessageError, SendMessageResult
from twicc.providers.stop_errors import (
    LIMIT, UNAVAILABLE, claude_resume_blocked, codex_resume_blocked,
)

NOW = 1_800_000_000.0


def _iso(epoch):
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat()


def _end(outcome="provider_error", category=LIMIT, **overrides):
    values = dict(outcome=outcome, category=category, resume_blocked=False, kill_reason="error",
                  stopping=False, provider="codex", event_id=10, occurred_at=NOW, hint=None)
    values.update(overrides)
    return TurnEnd(**values)


def _series(phase=SCHEDULED, attempt=1, due=NOW + 300, anchor=5, category=UNAVAILABLE, **extra):
    return {"phase": phase, "due_at": _iso(due), "attempt": attempt, "first_failure_at": _iso(NOW - 60),
            "category": category, "reason": "backoff", "anchor_event_id": anchor, **extra}


# ---------------------------------------------------------------------------
# Money limits are never resumed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["sessionBudgetExceeded", "apiKeySpendLimitExceeded",
                                   "projectSpendLimitExceeded", "organizationSpendLimitExceeded"])
def test_codex_spend_limits_block_the_resume(value):
    assert codex_resume_blocked(value)
    assert codex_resume_blocked(CodexErrorInfo.model_validate(value))


@pytest.mark.parametrize("value", ["usageLimitExceeded", "rateLimitExceeded", "serverOverloaded", None,
                                   {"responseStreamDisconnected": {"httpStatusCode": 429}}])
def test_codex_rate_quota_and_outages_do_not_block(value):
    assert not codex_resume_blocked(value)


def test_claude_billing_blocks_rate_limit_does_not():
    assert claude_resume_blocked("billing_error")
    assert not claude_resume_blocked("rate_limit")
    assert not claude_resume_blocked("overloaded")
    assert not claude_resume_blocked(None)


def test_the_snapshot_carries_the_block_only_for_a_provider_error():
    from twicc.agent.completion import CompletionController

    controller = CompletionController(run_id="run")
    controller.activity(0.0)
    snapshot = controller.terminate("provider_error", 1.0, stop_error=LIMIT, resume_blocked=True)
    assert snapshot.resume_blocked is True

    controller = CompletionController(run_id="run")
    controller.activity(0.0)
    assert controller.terminate("ended", 1.0, resume_blocked=True).resume_blocked is False


# ---------------------------------------------------------------------------
# When to resume
# ---------------------------------------------------------------------------


def test_backoff_steps_per_category():
    assert [backoff_seconds(UNAVAILABLE, n) // 60 for n in range(1, 8)] == [2, 5, 10, 20, 30, 30, 30]
    assert [backoff_seconds(LIMIT, n) // 60 for n in range(1, 8)] == [5, 15, 30, 60, 60, 60, 60]


@pytest.mark.django_db
def test_a_full_fresh_quota_resumes_at_its_reset():
    reset = datetime.fromtimestamp(NOW + 3 * 3600, tz=UTC)
    UsageSnapshot.objects.create(provider="codex", fetched_at=datetime.fromtimestamp(NOW - 60, tz=UTC),
                                 raw_response={}, five_hour_utilization=100.0, five_hour_resets_at=reset)

    value = schedule(provider="codex", category=LIMIT, attempt=1, first_failure_at=NOW,
                     anchor_event_id=1, now=NOW)

    assert value["reason"] == "quota"
    assert value["due_at"] == _iso(NOW + 3 * 3600 + 60)


@pytest.mark.django_db
@pytest.mark.parametrize("case", ["stale", "extra_usage", "not_full", "unavailable"])
def test_a_quota_decides_only_when_fresh_full_without_extra_usage_and_for_a_limit(case):
    reset = datetime.fromtimestamp(NOW + 3 * 3600, tz=UTC)
    UsageSnapshot.objects.create(
        provider="codex", raw_response={},
        fetched_at=datetime.fromtimestamp(NOW - (3600 if case == "stale" else 60), tz=UTC),
        five_hour_utilization=80.0 if case == "not_full" else 100.0, five_hour_resets_at=reset,
        extra_usage_is_enabled=case == "extra_usage")

    value = schedule(provider="codex", category=UNAVAILABLE if case == "unavailable" else LIMIT, attempt=1,
                     first_failure_at=NOW, anchor_event_id=1, now=NOW)

    assert value["reason"] == "backoff"


@pytest.mark.django_db
def test_the_claude_hint_wins_and_covers_per_model_windows():
    value = schedule(provider="claude_code", category=LIMIT, attempt=1, first_failure_at=NOW,
                     anchor_event_id=1, now=NOW, hint=NOW + 7200)

    assert (value["reason"], value["due_at"]) == ("quota", _iso(NOW + 7260))


@pytest.mark.django_db
def test_a_backoff_series_ends_after_a_day_but_a_quota_reset_days_away_is_kept():
    assert schedule(provider="codex", category=UNAVAILABLE, attempt=9, first_failure_at=NOW - 25 * 3600,
                    anchor_event_id=1, now=NOW) is None
    far = schedule(provider="codex", category=LIMIT, attempt=9, first_failure_at=NOW - 25 * 3600,
                   anchor_event_id=1, now=NOW, hint=NOW + 3 * 86400)
    assert far["due_at"] == _iso(NOW + 3 * 86400 + 60)


@pytest.mark.django_db
def test_a_failing_cron_restart_never_pushes_the_resume_back():
    value = schedule(provider="codex", category=LIMIT, attempt=3, first_failure_at=NOW,
                     anchor_event_id=1, now=NOW, previous_due=NOW + 60)

    assert value["due_at"] == _iso(NOW + 60)


# ---------------------------------------------------------------------------
# Transitions (design §4.3)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_first_eligible_failure_starts_a_series():
    value = transition(None, _end(category=UNAVAILABLE), NOW)

    assert value["phase"] == SCHEDULED and value["attempt"] == 1 and value["anchor_event_id"] == 10
    assert value["due_at"] == _iso(NOW + 120)


@pytest.mark.django_db
@pytest.mark.parametrize("phase", [SCHEDULED, IN_FLIGHT])
def test_a_new_failure_counts_the_next_attempt(phase):
    value = transition(_series(phase=phase, attempt=2), _end(category=UNAVAILABLE, event_id=11), NOW)

    assert value["attempt"] == 3 and value["anchor_event_id"] == 11 and value["phase"] == SCHEDULED
    assert value["first_failure_at"] == _iso(NOW - 60)


@pytest.mark.django_db
@pytest.mark.parametrize("end", [
    _end(category="auth"), _end(category="context"), _end(category="crash"), _end(category=None),
    _end(resume_blocked=True), _end(kill_reason="manual"), _end(kill_reason="archived"),
    _end(kill_reason="shutdown"),
])
def test_an_ineligible_failure_ends_the_series(end):
    assert transition(_series(), end, NOW) is None
    assert transition(None, end, NOW) is UNCHANGED


@pytest.mark.parametrize(("phase", "outcome", "expected"), [
    (IN_FLIGHT, "normal", None),
    (SCHEDULED, "normal", UNCHANGED),
    (IN_FLIGHT, "ended", None),
    (SCHEDULED, "ended", UNCHANGED),
])
def test_ends_without_error(phase, outcome, expected):
    assert transition(_series(phase=phase), _end(outcome=outcome, category=None), NOW) is expected


@pytest.mark.parametrize("outcome", ["ended", "provider_error"])
def test_a_backend_stop_keeps_the_series(outcome):
    assert transition(_series(phase=IN_FLIGHT), _end(outcome=outcome, stopping=True), NOW) is UNCHANGED


def test_work_done_during_a_backend_stop_is_not_resumed():
    assert transition(_series(phase=IN_FLIGHT), _end(outcome="normal", category=None, stopping=True), NOW) is None


def test_the_mute_rule():
    assert not mutes_user_turn(None)
    assert not mutes_user_turn(_series(attempt=1))
    assert mutes_user_turn(_series(attempt=2))
    assert mutes_user_turn(_series(phase=IN_FLIGHT, attempt=1))


# ---------------------------------------------------------------------------
# The turn.ended hook
# ---------------------------------------------------------------------------


def _session(session_id="ar-s", **fields):
    project, _ = Project.objects.get_or_create(id="ar-p", defaults={"directory": "/tmp/ar-p"})
    return Session.objects.create(id=session_id, project=project, provider="codex",
                                  file_path=f"/tmp/ar-p/{session_id}.jsonl", **fields)


def _agent(session, kill_reason="error", hint=None):
    return SimpleNamespace(session_id=session.pk, project_id=session.project_id, provider=Provider.CODEX,
                           kill_reason=kill_reason, _completion_endings={},
                           _timeline_refs_for_turn=lambda *a, **k: [],
                           _timeline_origins_for_refs=lambda refs: [],
                           auto_resume_quota_reset=lambda: hint)


def _publish(agent, outcome="provider_error", stop_error=UNAVAILABLE, resume_blocked=False, turn_id=None):
    from twicc.agent.timeline_hooks import record_logical_turn_boundary

    snapshot = CompletionSnapshot(turn_id or str(uuid4()), "run", 1, 2, None, (), outcome, stop_error,
                                  resume_blocked)
    return record_logical_turn_boundary(agent=agent, snapshot=snapshot, kind=TimelineKind.TURN_ENDED,
                                        occurred_at=timezone.now(), background_work=None)


@pytest.mark.django_db
def test_the_turn_end_writes_the_series_and_hands_it_over_after_commit(monkeypatch, django_capture_on_commit_callbacks):
    handed = []
    monkeypatch.setattr(auto_resume._service, "handoff", lambda session_id, value: handed.append((session_id, value)))
    session = _session()

    with django_capture_on_commit_callbacks(execute=True):
        event_id = _publish(_agent(session))

    value = Session.objects.get(pk=session.pk).auto_resume
    assert value["phase"] == SCHEDULED and value["anchor_event_id"] == event_id
    assert handed == [(session.pk, value)]


@pytest.mark.django_db
def test_a_dedupe_hit_changes_nothing(monkeypatch, django_capture_on_commit_callbacks):
    monkeypatch.setattr(auto_resume._service, "handoff", lambda *a: None)
    session = _session()
    turn_id = str(uuid4())
    _publish(_agent(session), turn_id=turn_id)
    first = Session.objects.get(pk=session.pk).auto_resume

    _publish(_agent(session), turn_id=turn_id)

    assert Session.objects.get(pk=session.pk).auto_resume == first


@pytest.mark.django_db
def test_a_successful_resume_clears_the_series(monkeypatch):
    monkeypatch.setattr(auto_resume._service, "handoff", lambda *a: None)
    session = _session(auto_resume=_series(phase=IN_FLIGHT))

    _publish(_agent(session), outcome="normal", stop_error=None)

    assert Session.objects.get(pk=session.pk).auto_resume is None


@pytest.mark.django_db
@pytest.mark.parametrize("case", ["subagent", "kill_switch", "spend"])
def test_no_series_for_subagents_the_kill_switch_or_spend_limits(case, monkeypatch, settings):
    monkeypatch.setattr(auto_resume._service, "handoff", lambda *a: None)
    settings.AUTO_RESUME = case != "kill_switch"
    session = _session(type=SessionType.SUBAGENT if case == "subagent" else SessionType.SESSION)

    _publish(_agent(session), stop_error=LIMIT, resume_blocked=case == "spend")

    assert Session.objects.get(pk=session.pk).auto_resume is None


@pytest.mark.django_db
def test_a_backend_stop_keeps_an_in_flight_series(monkeypatch):
    monkeypatch.setattr(auto_resume._service, "handoff", lambda *a: None)
    series = _series(phase=IN_FLIGHT)
    session = _session(auto_resume=series)
    backend_stop.mark_backend_stop_requested()

    _publish(_agent(session, kill_reason="shutdown"), outcome="ended", stop_error=None)

    assert Session.objects.get(pk=session.pk).auto_resume == series


@pytest.mark.django_db
def test_a_failing_hook_never_undoes_the_turn_end(monkeypatch):
    def boom(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(auto_resume, "on_turn_ended", boom)
    session = _session()

    event_id = _publish(_agent(session))

    assert TimelineEvent.objects.filter(pk=event_id).exists()


@pytest.mark.django_db
def test_the_visibility_flags_mute_a_series_past_its_first_failure():
    from twicc.pending_session_attributes import read_session_visibility_flags

    first = _session("ar-1", auto_resume=_series(attempt=1))
    later = _session("ar-2", auto_resume=_series(attempt=2))

    assert read_session_visibility_flags(first.pk).mute_on_user_turn is False
    assert read_session_visibility_flags(later.pk).mute_on_user_turn is True


# ---------------------------------------------------------------------------
# The fire
# ---------------------------------------------------------------------------


def _ok_result(session_id):
    return SendMessageResult(True, session_id, "codex", "ar-p", None)


def _refused(code):
    return SendMessageResult(False, None, None, None, [SendMessageError("session", code, code)])


def _run_fire(monkeypatch, value, *, result=None, agent=None, events=()):
    """Fire ``value`` for session ``ar-s`` and return (sent texts, final column)."""
    sends = []

    async def send(session_id):
        sends.append(session_id)
        return result or _ok_result(session_id)

    monkeypatch.setattr(auto_resume, "_send_resume", send)
    monkeypatch.setattr(auto_resume, "_broadcast", AsyncMock())
    monkeypatch.setattr(auto_resume, "_fresh_usage", AsyncMock())
    monkeypatch.setattr(auto_resume, "_find_live_agent", lambda session_id: agent)
    service = auto_resume._Service()
    stored = Session.objects.get(pk="ar-s").auto_resume

    async def scenario():
        service.bind(asyncio.get_running_loop())
        service.series["ar-s"] = stored
        try:
            await service.fire("ar-s", value["anchor_event_id"])
        finally:
            for session_id in list(service.timers) + list(service.watchdogs):
                service._drop_timers(session_id)
            await asyncio.gather(*service.tasks, return_exceptions=True)

    run_with_direct_writes(scenario)
    return sends, Session.objects.get(pk="ar-s").auto_resume


@pytest.mark.django_db(transaction=True)
def test_the_fire_sends_the_hidden_resume_and_marks_it_in_flight(monkeypatch):
    value = _series(due=time.time() - 1)
    _session(auto_resume=value)

    sends, column = _run_fire(monkeypatch, value)

    assert sends == ["ar-s"]
    assert column["phase"] == IN_FLIGHT and column["attempt"] == 1 and "sent_at" in column


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("newer", ["user_message", "user_trigger"])
def test_the_fire_ends_the_series_when_the_session_moved_on(monkeypatch, newer):
    session = _session()
    anchor = TimelineEvent.objects.create(session_id=session.pk, project_id=session.project_id,
                                          kind=TimelineKind.TURN_ENDED, occurred_at=timezone.now(), data={})
    value = _series(due=time.time() - 1, anchor=anchor.pk)
    Session.objects.filter(pk=session.pk).update(auto_resume=value)
    if newer == "user_message":
        TimelineEvent.objects.create(session_id=session.pk, project_id=session.project_id, actor=TimelineActor.USER,
                                     kind=TimelineKind.USER_MESSAGE_SENT, occurred_at=timezone.now(), data={})
    else:
        TimelineEvent.objects.create(session_id=session.pk, project_id=session.project_id,
                                     kind=TimelineKind.TURN_TRIGGER_RECEIVED, occurred_at=timezone.now(),
                                     data={"source": "shell_notice"})

    sends, column = _run_fire(monkeypatch, value)

    assert sends == [] and column is None


@pytest.mark.django_db(transaction=True)
def test_a_cron_restart_turn_does_not_end_the_series(monkeypatch):
    session = _session()
    anchor = TimelineEvent.objects.create(session_id=session.pk, project_id=session.project_id,
                                          kind=TimelineKind.TURN_ENDED, occurred_at=timezone.now(), data={})
    TimelineEvent.objects.create(session_id=session.pk, project_id=session.project_id, actor=TimelineActor.SYSTEM,
                                 kind=TimelineKind.USER_MESSAGE_SENT, occurred_at=timezone.now(), data={})
    TimelineEvent.objects.create(session_id=session.pk, project_id=session.project_id,
                                 kind=TimelineKind.TURN_TRIGGER_RECEIVED, occurred_at=timezone.now(),
                                 data={"source": "cron_restore"})
    value = _series(due=time.time() - 1, anchor=anchor.pk)
    Session.objects.filter(pk=session.pk).update(auto_resume=value)

    sends, column = _run_fire(monkeypatch, value)

    assert sends == ["ar-s"] and column["phase"] == IN_FLIGHT


@pytest.mark.django_db(transaction=True)
def test_a_busy_session_is_tried_again_in_a_minute(monkeypatch):
    from twicc.agent import AgentState

    value = _series(due=time.time() - 1)
    _session(auto_resume=value)

    sends, column = _run_fire(monkeypatch, value, agent=SimpleNamespace(state=AgentState.ASSISTANT_TURN))

    assert sends == []
    assert column["phase"] == SCHEDULED
    assert datetime.fromisoformat(column["due_at"]).timestamp() == pytest.approx(time.time() + 60, abs=5)


@pytest.mark.django_db(transaction=True)
def test_boot_recovered_series_of_a_legacy_hybrid_row_is_cleared(monkeypatch):
    """A series stored on a row of the removed hybrid CLI mode, found at startup (spec D1).

    No live agent exists: the first check clears the series, no send is tried, no refusal is logged.
    """
    value = _series(due=time.time() - 1)
    _session(auto_resume=value, hybrid=True)
    sends = []

    async def send(session_id):
        sends.append(session_id)
        return _ok_result(session_id)

    monkeypatch.setattr(auto_resume, "_send_resume", send)
    monkeypatch.setattr(auto_resume, "_broadcast", AsyncMock())
    monkeypatch.setattr(auto_resume, "_fresh_usage", AsyncMock())
    monkeypatch.setattr(auto_resume, "_find_live_agent", lambda session_id: None)
    service = auto_resume._Service()

    async def scenario():
        service.bind(asyncio.get_running_loop())
        try:
            await service.recover()
            assert service.series["ar-s"] == value
            await service.fire("ar-s", value["anchor_event_id"])
        finally:
            for session_id in list(service.timers) + list(service.watchdogs):
                service._drop_timers(session_id)
            await asyncio.gather(*service.tasks, return_exceptions=True)

    with patch.object(auto_resume, "logger") as logger:
        run_with_direct_writes(scenario)

    assert sends == []
    assert Session.objects.get(pk="ar-s").auto_resume is None
    assert "ar-s" not in service.series
    logger.warning.assert_not_called()
    logger.error.assert_not_called()
    logger.exception.assert_not_called()
    assert not any("refused" in str(call.args[0]) for call in logger.info.call_args_list)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("code", "expected"), [
    ("provider_disabled", "cleared"), ("session_stale", "cleared"),
    ("send_uncertain", "in_flight"), ("awaiting_user_input", "rescheduled"), ("manager_busy", "rescheduled"),
])
def test_send_refusals(monkeypatch, code, expected):
    value = _series(due=time.time() - 1, attempt=2)
    _session(auto_resume=value)

    _sends, column = _run_fire(monkeypatch, value, result=_refused(code))

    if expected == "cleared":
        assert column is None
    elif expected == "in_flight":
        assert column["phase"] == IN_FLIGHT
    else:
        assert column["phase"] == SCHEDULED and column["attempt"] == 3


@pytest.mark.django_db(transaction=True)
def test_a_still_full_quota_postpones_without_sending(monkeypatch):
    value = _series(due=time.time() - 1, category=LIMIT)
    _session(auto_resume=value)
    reset = time.time() + 3600
    monkeypatch.setattr(auto_resume, "quota_reset", lambda provider, now, hint=None: reset)

    sends, column = _run_fire(monkeypatch, value)

    assert sends == []
    assert column["phase"] == SCHEDULED and column["reason"] == "quota"
    assert column["due_at"] == _iso(reset + 60)


# ---------------------------------------------------------------------------
# Cancellation and the resume text
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_cancel_never_erases_a_newer_series(monkeypatch):
    monkeypatch.setattr(auto_resume, "_broadcast", AsyncMock())
    old = _series(anchor=5)
    newer = _series(anchor=6, attempt=2)
    _session(auto_resume=newer)

    run_with_direct_writes(lambda: auto_resume._clear_if("ar-s", old))

    assert Session.objects.get(pk="ar-s").auto_resume == newer


@pytest.mark.django_db(transaction=True)
def test_a_send_without_series_does_no_work(monkeypatch):
    service = auto_resume._Service()
    spawned = []
    monkeypatch.setattr(service, "_spawn", lambda *a: spawned.append(a))

    service.cancel("ar-none")

    assert spawned == []


def test_the_backend_resume_text_matches_the_error_card():
    from pathlib import Path

    source = (Path(__file__).parents[1] / "frontend/src/components/session/detail/items/ApiError.vue").read_text()
    start = source.index("const RESUME_SYSTEM_MESSAGE =")
    literal = source[start:source.index("\n\n", start)]
    pieces = [part.split("'")[1] for part in literal.split("\n")[1:]]

    assert "".join(pieces) == auto_resume.RESUME_SYSTEM_MESSAGE


def test_claude_keeps_the_reset_of_a_rejected_window_without_overage():
    from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent

    agent = ClaudeCodeAgent.__new__(ClaudeCodeAgent)
    agent._note_rate_limit(SimpleNamespace(status="rejected", resets_at=1234, overage_status="rejected"))
    assert agent.auto_resume_quota_reset() == 1234.0
    agent._note_rate_limit(SimpleNamespace(status="rejected", resets_at=999, overage_status="allowed"))
    assert agent.auto_resume_quota_reset() == 1234.0
    agent._note_rate_limit(SimpleNamespace(status="allowed", resets_at=None, overage_status=None))
    assert agent.auto_resume_quota_reset() is None


# ---------------------------------------------------------------------------
# Startup, watchdog, stops
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_startup_arms_scheduled_series_and_retries_in_flight_ones(monkeypatch):
    monkeypatch.setattr(auto_resume, "_broadcast", AsyncMock())
    scheduled = _series(due=time.time() - 10, anchor=1)
    in_flight = _series(phase=IN_FLIGHT, attempt=2, anchor=2, sent_at=_iso(time.time() - 30))
    _session("ar-a", auto_resume=scheduled)
    _session("ar-b", auto_resume=in_flight)
    service = auto_resume._Service()
    armed = {}

    async def scenario():
        service.bind(asyncio.get_running_loop())
        try:
            await service.recover()
            armed.update({key: handle.when() - asyncio.get_running_loop().time()
                          for key, handle in service.timers.items()})
        finally:
            for session_id in list(service.timers) + list(service.watchdogs):
                service._drop_timers(session_id)
            await asyncio.gather(*service.tasks, return_exceptions=True)

    run_with_direct_writes(scenario)

    # A past due time fires within the jitter window, not all at once.
    assert 0 <= armed["ar-a"] <= auto_resume.STARTUP_JITTER_SECONDS + 1
    # The backend stopped before the resumed turn ended: next attempt.
    column = Session.objects.get(pk="ar-b").auto_resume
    assert column["phase"] == SCHEDULED and column["attempt"] == 3


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("started", [False, True])
def test_the_watchdog_retries_a_resume_that_started_no_turn(monkeypatch, started):
    monkeypatch.setattr(auto_resume, "_broadcast", AsyncMock())
    monkeypatch.setattr(auto_resume, "_find_live_agent", lambda session_id: None)
    sent_at = time.time() - 700
    value = _series(phase=IN_FLIGHT, attempt=1, sent_at=_iso(sent_at))
    session = _session(auto_resume=value)
    if started:
        TimelineEvent.objects.create(session_id=session.pk, project_id=session.project_id,
                                     kind=TimelineKind.TURN_STARTED,
                                     occurred_at=datetime.fromtimestamp(sent_at + 5, tz=UTC), data={})
    service = auto_resume._Service()

    async def scenario():
        service.bind(asyncio.get_running_loop())
        service.series["ar-s"] = value
        try:
            await service.watchdog("ar-s", value["anchor_event_id"])
        finally:
            for session_id in list(service.timers) + list(service.watchdogs):
                service._drop_timers(session_id)
            await asyncio.gather(*service.tasks, return_exceptions=True)

    run_with_direct_writes(scenario)

    column = Session.objects.get(pk="ar-s").auto_resume
    if started:
        assert column == value
    else:
        assert column["phase"] == SCHEDULED and column["attempt"] == 2


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("reason", "cancelled"), [("manual", True), ("force", True), ("archived", True),
                                                   ("idle", False), ("apply-settings", False)])
def test_a_user_stop_of_a_session_without_agent_cancels(monkeypatch, reason, cancelled):
    from twicc.agent.registry import get_agent_manager_registry

    calls = []
    monkeypatch.setattr(auto_resume, "cancel", lambda session_id: calls.append(session_id))

    asyncio.run(get_agent_manager_registry().kill_agent("ar-nobody", reason=reason))

    assert calls == (["ar-nobody"] if cancelled else [])


def test_a_content_send_cancels_and_a_settings_only_send_does_not(monkeypatch):
    from twicc.providers.codex.agent.manager import CodexAgentManager

    calls = []
    monkeypatch.setattr(auto_resume, "cancel_for_send", lambda session_id: calls.append(session_id))
    manager = CodexAgentManager()

    class Stop(Exception):
        pass

    def stop(*args, **kwargs):
        raise Stop

    manager._check_creation_claim = stop

    for text, keep in (("hello", False), ("", False), ("hello", True)):
        with pytest.raises(Stop):
            asyncio.run(manager.send_to_session("ar-s", "ar-p", "/tmp", text, None, keep_auto_resume=keep))

    assert calls == ["ar-s"]
