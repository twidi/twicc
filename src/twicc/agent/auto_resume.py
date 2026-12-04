"""Auto-resume a session after a provider error (rate limit, quota, outage).

When a turn ends on a provider error that heals with time, TwiCC sends the
hidden ``<twicc-resume>`` instruction on its own when the provider can answer
again: at the quota reset, or after a backoff. Design and every rule:
``docs/plans/2026-12-02-provider-error-auto-resume-design.md``.

Three parts:

- **Pure rules** (eligibility, due time, transitions): no I/O but the
  ``UsageSnapshot`` read of :func:`quota_reset`.
- **The ``turn.ended`` hook** (:func:`on_turn_ended`): writes the
  ``Session.auto_resume`` column in the writer transaction of the
  ``turn.ended`` row, then hands the new value to the service after commit.
- **The service** (main event loop): one timer per session with a series,
  the fire, the in-flight watchdog, cancellation and the startup recovery.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, NamedTuple

from django.conf import settings
from django.db import transaction

from twicc.providers.stop_errors import LIMIT, UNAVAILABLE

logger = logging.getLogger(__name__)

# Keep identical to ``RESUME_SYSTEM_MESSAGE`` in
# ``frontend/src/components/session/detail/items/ApiError.vue`` (a test checks).
RESUME_SYSTEM_MESSAGE = (
    "<twicc-resume>You were interrupted by a transient server error before you "
    "could finish your turn. Continue from exactly where you left off — pick "
    "the work back up; do not start over.</twicc-resume>"
)

SCHEDULED = "scheduled"
IN_FLIGHT = "in_flight"
REASON_QUOTA = "quota"
REASON_BACKOFF = "backoff"

# Backoff steps in minutes by attempt (the last step repeats), design §4.5.
_BACKOFF_MINUTES: dict[str, tuple[int, ...]] = {
    UNAVAILABLE: (2, 5, 10, 20, 30),
    LIMIT: (5, 15, 30, 60, 60),
}
# A backoff series ends this long after its first failure. A quota reset does not.
SERIES_SECONDS = 24 * 3600
# Margin after a quota reset before the resume.
QUOTA_MARGIN_SECONDS = 60
# A UsageSnapshot older than this does not decide a quota block.
SNAPSHOT_FRESH_SECONDS = 600
# The fire skips its usage fetch when the latest snapshot is younger than this.
FETCH_FRESH_SECONDS = 120
# An in-flight resume that started no turn after this long is retried.
WATCHDOG_SECONDS = 600
# A session busy at fire time (a cron-restart turn runs) is tried again after this.
BUSY_RETRY_SECONDS = 60
# Random spread of the startup fires that are already due.
STARTUP_JITTER_SECONDS = 30.0
# Startup waits this long after the initial syncs, so the watchers are up.
STARTUP_SETTLE_SECONDS = 5.0

# Send refusals that time will not heal: the series ends (design §4.8 step 6).
_FINAL_REFUSALS = frozenset({
    "session_not_found", "is_subagent", "session_stale", "session_unavailable",
    "project_no_directory", "provider_disabled", "unknown_provider",
})
# A delivery that may have happened: keep ``in_flight``, the turn end decides.
_UNCERTAIN_REFUSAL = "send_uncertain"
# Triggers of turns that do not mean "the session moved on" (design §4.8 step 2).
_SYSTEM_TRIGGER_SOURCES = ("cron_restore", "cron_renewal", "error_resume")
# Kill reasons of a stop that was asked for.
_SHUTDOWN_REASON = "shutdown"


# ---------------------------------------------------------------------------
# Pure rules
# ---------------------------------------------------------------------------


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat()


def _epoch(value: str | None) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def is_eligible(category: str | None, resume_blocked: bool) -> bool:
    """A stop that heals with time and costs no money (design §4.4)."""
    return category in (UNAVAILABLE, LIMIT) and not resume_blocked


def is_deliberate_stop(kill_reason: str | None) -> bool:
    from twicc.agent.states import DELIBERATE_STOP_REASONS

    return kill_reason in DELIBERATE_STOP_REASONS or kill_reason == _SHUTDOWN_REASON


def backoff_seconds(category: str, attempt: int) -> int:
    steps = _BACKOFF_MINUTES.get(category, _BACKOFF_MINUTES[UNAVAILABLE])
    return steps[min(max(attempt, 1), len(steps)) - 1] * 60


def quota_reset(provider: str, now: float, hint: float | None = None) -> float | None:
    """The time a full quota of ``provider`` resets, or ``None`` when no known quota blocks.

    First the agent hint (Claude SDK ``RateLimitEvent`` rejected), then the
    latest ``UsageSnapshot`` when fresh and without extra usage (design §4.5).
    Sync: reads the DB.
    """
    if hint is not None and hint > now:
        return hint
    from twicc.core.models import UsageSnapshot

    snapshot = UsageSnapshot.objects.filter(provider=provider).order_by("-fetched_at").first()
    if snapshot is None or snapshot.extra_usage_is_enabled:
        return None
    if now - snapshot.fetched_at.timestamp() > SNAPSHOT_FRESH_SECONDS:
        return None
    resets = [
        resets_at.timestamp()
        for utilization, resets_at in (
            (snapshot.five_hour_utilization, snapshot.five_hour_resets_at),
            (snapshot.seven_day_utilization, snapshot.seven_day_resets_at),
        )
        if utilization is not None and utilization >= 100 and resets_at is not None
        and resets_at.timestamp() > now
    ]
    return max(resets) if resets else None


def latest_snapshot_age(provider: str, now: float) -> float | None:
    """Seconds since the provider's latest ``UsageSnapshot`` (sync), ``None`` without one."""
    from twicc.core.models import UsageSnapshot

    fetched_at = (UsageSnapshot.objects.filter(provider=provider).order_by("-fetched_at")
                  .values_list("fetched_at", flat=True).first())
    return None if fetched_at is None else now - fetched_at.timestamp()


def schedule(*, provider: str, category: str, attempt: int, first_failure_at: float,
             anchor_event_id: int, now: float, hint: float | None = None,
             previous_due: float | None = None) -> dict | None:
    """The ``scheduled`` value of attempt ``attempt``, or ``None`` when the series is over.

    ``previous_due``: the due time of a series still ``scheduled``; the earlier
    one wins, so a failing cron restart never pushes the resume back.
    """
    reset = quota_reset(provider, now, hint) if category == LIMIT else None
    if reset is not None:
        due, reason = reset + QUOTA_MARGIN_SECONDS, REASON_QUOTA
    else:
        if now - first_failure_at > SERIES_SECONDS:
            return None
        due, reason = now + backoff_seconds(category, attempt), REASON_BACKOFF
    if previous_due is not None and previous_due < due:
        due = previous_due
    return {
        "phase": SCHEDULED, "due_at": _iso(due), "attempt": attempt,
        "first_failure_at": _iso(first_failure_at), "category": category,
        "reason": reason, "anchor_event_id": anchor_event_id,
    }


class _Unchanged:
    pass


UNCHANGED = _Unchanged()


class TurnEnd(NamedTuple):
    """What the ``turn.ended`` hook knows about the closed turn."""

    outcome: str
    category: str | None
    resume_blocked: bool
    kill_reason: str | None
    stopping: bool
    provider: str
    event_id: int
    occurred_at: float
    hint: float | None


def transition(current: dict | None, end: TurnEnd, now: float) -> dict | None | _Unchanged:
    """The new column value after ``end``, or ``UNCHANGED`` (design §4.3 table)."""
    phase = current.get("phase") if isinstance(current, dict) else None
    if end.stopping and end.outcome in ("ended", "provider_error"):
        return UNCHANGED
    if end.outcome == "normal":
        return None if phase == IN_FLIGHT else UNCHANGED
    if end.outcome == "ended":
        return None if phase == IN_FLIGHT else UNCHANGED
    # provider_error
    if not is_eligible(end.category, end.resume_blocked) or is_deliberate_stop(end.kill_reason):
        return None if current is not None else UNCHANGED
    if current is None:
        return schedule(provider=end.provider, category=end.category, attempt=1,
                        first_failure_at=end.occurred_at, anchor_event_id=end.event_id, now=now, hint=end.hint)
    first_failure_at = _epoch(current.get("first_failure_at")) or end.occurred_at
    attempt = int(current.get("attempt") or 1) + 1
    previous_due = _epoch(current.get("due_at")) if phase == SCHEDULED else None
    return schedule(provider=end.provider, category=end.category, attempt=attempt,
                    first_failure_at=first_failure_at, anchor_event_id=end.event_id, now=now,
                    hint=end.hint, previous_due=previous_due)


def mutes_user_turn(value: Any) -> bool:
    """Whether a series silences the session's user-turn notifications (design §4.10)."""
    if not isinstance(value, dict):
        return False
    return value.get("phase") == IN_FLIGHT or int(value.get("attempt") or 0) >= 2


# ---------------------------------------------------------------------------
# The ``turn.ended`` hook (writer thread, inside the transaction)
# ---------------------------------------------------------------------------


def on_turn_ended(agent: Any, snapshot: Any, event_id: int, occurred_at: datetime) -> None:
    """Apply the §4.3 transition for a newly created ``turn.ended`` row.

    Runs inside the writer transaction of the row: the column changes with it,
    and the service hears of it only after the commit.
    """
    if not settings.AUTO_RESUME or snapshot.outcome is None:
        return
    from twicc.backend_stop import backend_stop_requested
    from twicc.core.models import Session, SessionType

    session_id = agent.session_id
    row = Session.objects.filter(id=session_id).values_list("auto_resume", "type").first()
    if row is None or row[1] != SessionType.SESSION:
        return
    current = row[0]
    provider = getattr(agent, "provider", None)
    provider = getattr(provider, "value", provider)
    hint_getter = getattr(agent, "auto_resume_quota_reset", None)
    end = TurnEnd(
        outcome=snapshot.outcome, category=snapshot.stop_error,
        resume_blocked=bool(getattr(snapshot, "resume_blocked", False)),
        kill_reason=getattr(agent, "kill_reason", None), stopping=backend_stop_requested(),
        provider=str(provider), event_id=event_id, occurred_at=occurred_at.timestamp(),
        hint=hint_getter() if callable(hint_getter) else None,
    )
    new = transition(current, end, time.time())
    if new is UNCHANGED or new == current:
        return
    Session.objects.filter(id=session_id).update(auto_resume=new)
    if new is None:
        logger.info("Auto-resume series of session %s ended (turn outcome %s)", session_id, end.outcome)
    else:
        logger.info("Auto-resume of session %s: attempt %s due at %s (%s, %s)", session_id,
                    new["attempt"], new["due_at"], new["category"], new["reason"])
    transaction.on_commit(lambda: _service.handoff(session_id, new), robust=True)


# ---------------------------------------------------------------------------
# The service (main event loop)
# ---------------------------------------------------------------------------


class _Service:
    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        # session id → current column value (only sessions with a series).
        self.series: dict[str, dict] = {}
        self.timers: dict[str, asyncio.TimerHandle] = {}
        self.watchdogs: dict[str, asyncio.TimerHandle] = {}
        self.tasks: set[asyncio.Task] = set()

    # --- hand-off and state ------------------------------------------------

    def bind(self, loop: asyncio.AbstractEventLoop | None) -> None:
        self.loop = loop

    def handoff(self, session_id: str, value: dict | None) -> None:
        """Thread-safe: a committed transition reaches the loop."""
        loop = self.loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self.apply, session_id, value, True)

    def apply(self, session_id: str, value: dict | None, broadcast: bool) -> None:
        """Mirror ``value`` in memory and arm its timer (loop only)."""
        self._drop_timers(session_id)
        if value is None:
            self.series.pop(session_id, None)
        else:
            self.series[session_id] = value
            self._arm(session_id, value)
        if broadcast:
            self._spawn(f"auto-resume-broadcast:{session_id[:8]}", _broadcast(session_id))

    def _arm(self, session_id: str, value: dict, *, jitter: float = 0.0) -> None:
        loop = self.loop
        if loop is None:
            return
        anchor = value.get("anchor_event_id")
        if value.get("phase") == SCHEDULED:
            due = _epoch(value.get("due_at")) or time.time()
            delay = max(0.0, due - time.time()) + jitter
            self.timers[session_id] = loop.call_later(delay, self._start_fire, session_id, anchor)
        elif value.get("phase") == IN_FLIGHT:
            sent_at = _epoch(value.get("sent_at")) or time.time()
            delay = max(0.0, sent_at + WATCHDOG_SECONDS - time.time())
            self.watchdogs[session_id] = loop.call_later(delay, self._start_watchdog, session_id, anchor)

    def _drop_timers(self, session_id: str) -> None:
        for table in (self.timers, self.watchdogs):
            handle = table.pop(session_id, None)
            if handle is not None:
                handle.cancel()

    def _spawn(self, name: str, coroutine) -> None:
        from twicc.thread_lanes import thread_lane_task

        task = thread_lane_task(name, coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def _start_fire(self, session_id: str, anchor: Any) -> None:
        self.timers.pop(session_id, None)
        self._spawn(f"auto-resume:{session_id[:8]}", self.fire(session_id, anchor))

    def _start_watchdog(self, session_id: str, anchor: Any) -> None:
        self.watchdogs.pop(session_id, None)
        self._spawn(f"auto-resume-watchdog:{session_id[:8]}", self.watchdog(session_id, anchor))

    # --- cancellation --------------------------------------------------------

    def cancel(self, session_id: str) -> None:
        """Drop the series of ``session_id`` (loop only; no DB work without a series)."""
        value = self.series.pop(session_id, None)
        if value is None:
            return
        self._drop_timers(session_id)
        if self.loop is not None:
            self._spawn(f"auto-resume-cancel:{session_id[:8]}", _clear_if(session_id, value))

    # --- fire ------------------------------------------------------------------

    async def fire(self, session_id: str, anchor: Any) -> None:
        value = self.series.get(session_id)
        if value is None or value.get("anchor_event_id") != anchor or value.get("phase") != SCHEDULED:
            return
        try:
            await self._fire(session_id, value)
        except Exception:
            logger.exception("Auto-resume fire failed for session %s", session_id)
            await self._reschedule(session_id, value, next_attempt=True)

    async def _fire(self, session_id: str, value: dict) -> None:
        verdict = await self._checks(session_id, value)
        if verdict != "ok":
            return
        provider = await asyncio.to_thread(_session_provider, session_id)
        if value.get("category") == LIMIT and provider:
            await _fresh_usage(provider)

        from twicc.agent.session_move_gate import send_admission

        async with send_admission(session_id, origin="auto_resume"):
            if self.series.get(session_id) is not value:
                return
            if await self._checks(session_id, value) != "ok":
                return
            if value.get("category") == LIMIT and provider:
                reset = await asyncio.to_thread(quota_reset, provider, time.time())
                if reset is not None:
                    postponed = {**value, "due_at": _iso(reset + QUOTA_MARGIN_SECONDS), "reason": REASON_QUOTA}
                    await self._write(session_id, value, postponed)
                    return
            in_flight = {**value, "phase": IN_FLIGHT, "sent_at": _iso(time.time())}
            if not await self._write(session_id, value, in_flight):
                return
            logger.info("Auto-resume of session %s: sending attempt %s", session_id, value.get("attempt"))
            result = await _send_resume(session_id)
        if result.success:
            return
        code = result.errors[0].code if result.errors else ""
        if code == _UNCERTAIN_REFUSAL:
            logger.warning("Auto-resume of session %s: uncertain delivery, waiting for the turn end", session_id)
            return
        current = self.series.get(session_id)
        if current is None or current.get("anchor_event_id") != in_flight.get("anchor_event_id"):
            return
        if code in _FINAL_REFUSALS:
            logger.info("Auto-resume of session %s: send refused (%s), series ended", session_id, code)
            await self._write(session_id, current, None)
            return
        logger.warning("Auto-resume of session %s: send refused (%s), retrying later", session_id, code)
        await self._reschedule(session_id, current, next_attempt=True)

    async def _checks(self, session_id: str, value: dict) -> str:
        """``ok``, or the series was cleared/rescheduled/superseded (design §4.8 steps 1–3)."""
        db_verdict = await asyncio.to_thread(_db_checks, session_id, value)
        if self.series.get(session_id) is not value:
            return "stale"
        if db_verdict == "clear" or not settings.AUTO_RESUME:
            await self._write(session_id, value, None)
            return "clear"
        if db_verdict == "stale":
            return "stale"
        agent_verdict = _agent_verdict(session_id, db_verdict)
        if agent_verdict == "clear":
            await self._write(session_id, value, None)
            return "clear"
        if agent_verdict == "busy":
            retry = {**value, "due_at": _iso(time.time() + BUSY_RETRY_SECONDS)}
            await self._write(session_id, value, retry)
            return "busy"
        return "ok"

    async def _reschedule(self, session_id: str, value: dict, *, next_attempt: bool) -> None:
        provider = await asyncio.to_thread(_session_provider, session_id)
        first = _epoch(value.get("first_failure_at")) or time.time()
        attempt = int(value.get("attempt") or 1) + (1 if next_attempt else 0)
        new = await asyncio.to_thread(
            lambda: schedule(provider=provider or "", category=value.get("category") or UNAVAILABLE,
                             attempt=attempt, first_failure_at=first,
                             anchor_event_id=value.get("anchor_event_id"), now=time.time()))
        await self._write(session_id, value, new)

    async def _write(self, session_id: str, expected: dict, new: dict | None) -> bool:
        """Replace ``expected`` by ``new`` in the DB, only if unchanged meanwhile; mirror and broadcast."""
        from twicc.providers.db_writer import run_under_db_write_lock

        written = await run_under_db_write_lock(lambda: asyncio.to_thread(_conditional_update,
                                                                          session_id, expected, new))
        if written:
            self.apply(session_id, new, True)
        return written

    # --- watchdog --------------------------------------------------------------

    async def watchdog(self, session_id: str, anchor: Any) -> None:
        value = self.series.get(session_id)
        if value is None or value.get("anchor_event_id") != anchor or value.get("phase") != IN_FLIGHT:
            return
        sent_at = _epoch(value.get("sent_at")) or 0.0
        started = await asyncio.to_thread(_turn_started_since, session_id, sent_at)
        if started or _agent_verdict(session_id, "ok") == "busy":
            return
        logger.warning("Auto-resume of session %s: the resume started no turn, retrying later", session_id)
        await self._reschedule(session_id, value, next_attempt=True)

    # --- startup ---------------------------------------------------------------

    async def recover(self) -> None:
        """Arm every series found in the DB (design §4.9)."""
        rows = await asyncio.to_thread(_rows_with_series)
        for session_id, value in rows:
            if not isinstance(value, dict):
                continue
            if value.get("phase") == IN_FLIGHT:
                await self._reschedule(session_id, value, next_attempt=True)
                continue
            self.series[session_id] = value
            due = _epoch(value.get("due_at")) or 0.0
            jitter = random.uniform(0.0, STARTUP_JITTER_SECONDS) if due <= time.time() else 0.0
            self._arm(session_id, value, jitter=jitter)
        if rows:
            logger.info("Auto-resume: %d series recovered at startup", len(rows))


_service = _Service()


# ---------------------------------------------------------------------------
# Helpers (sync ones run off the loop)
# ---------------------------------------------------------------------------


def _session_provider(session_id: str) -> str | None:
    from twicc.core.models import Session

    return Session.objects.filter(id=session_id).values_list("provider", flat=True).first()


def _db_checks(session_id: str, value: dict) -> str:
    """Steps 1–2: ``ok`` / ``hybrid`` (ok, hybrid session) / ``clear`` / ``stale``."""
    from twicc.core.models import Session, SessionType, TimelineActor, TimelineEvent, TimelineKind

    row = (Session.objects.filter(id=session_id)
           .values_list("auto_resume", "archived", "type", "hybrid").first())
    if row is None:
        return "clear"
    column, archived, session_type, hybrid = row
    if column != value:
        return "stale"
    if archived or session_type != SessionType.SESSION:
        return "clear"
    anchor = value.get("anchor_event_id")
    if isinstance(anchor, int):
        newer = TimelineEvent.objects.filter(session_id=session_id, id__gt=anchor)
        if (newer.filter(kind=TimelineKind.USER_MESSAGE_SENT).exclude(actor=TimelineActor.SYSTEM).exists()
                or newer.filter(kind=TimelineKind.TURN_TRIGGER_RECEIVED)
                .exclude(data__source__in=_SYSTEM_TRIGGER_SOURCES).exists()):
            return "clear"
    return "hybrid" if hybrid else "ok"


def _agent_verdict(session_id: str, db_verdict: str) -> str:
    """Step 3, on the loop: ``ok``, ``busy`` (retry soon) or ``clear``."""
    from twicc.agent import AgentState

    agent = _find_live_agent(session_id)
    state = getattr(agent, "state", None)
    if agent is None or state == AgentState.DEAD:
        # A dead hybrid CLI is never relaunched on a timer.
        return "clear" if db_verdict == "hybrid" else "ok"
    if state == AgentState.USER_TURN and not getattr(agent, "pending_requests", None):
        return "ok"
    return "busy"


def _find_live_agent(session_id: str) -> Any:
    from twicc.agent.registry import get_agent_manager_registry

    # ``get_live_agent`` returns ``None`` for an absent or DEAD agent.
    managers = [pair[1] for pair in get_agent_manager_registry().items()]
    for manager in managers:
        agent = manager.get_live_agent(session_id)
        if agent is not None:
            return agent
    return None


def _conditional_update(session_id: str, expected: dict, new: dict | None) -> bool:
    from twicc.core.models import Session

    query = Session.objects.filter(id=session_id)
    if not isinstance(expected, dict):
        return False
    query = query.filter(auto_resume__phase=expected.get("phase"),
                         auto_resume__anchor_event_id=expected.get("anchor_event_id"),
                         auto_resume__due_at=expected.get("due_at"))
    return query.update(auto_resume=new) > 0


async def _clear_if(session_id: str, expected: dict) -> None:
    """Clear the column only if it still holds ``expected`` (no newer series is erased)."""
    from twicc.providers.db_writer import run_under_db_write_lock

    try:
        written = await run_under_db_write_lock(
            lambda: asyncio.to_thread(_conditional_update, session_id, expected, None))
        if written:
            logger.info("Auto-resume series of session %s cancelled", session_id)
            await _broadcast(session_id)
    except Exception:
        logger.exception("Auto-resume cancel failed for session %s", session_id)


def _turn_started_since(session_id: str, since: float) -> bool:
    from twicc.core.models import TimelineEvent, TimelineKind

    return TimelineEvent.objects.filter(
        session_id=session_id, kind=TimelineKind.TURN_STARTED,
        occurred_at__gte=datetime.fromtimestamp(since, tz=UTC),
    ).exists()


def _rows_with_series() -> list[tuple[str, Any]]:
    from twicc.core.models import Session

    return list(Session.objects.filter(auto_resume__isnull=False).values_list("id", "auto_resume"))


async def _broadcast(session_id: str) -> None:
    from twicc.providers.db_writer import broadcast_session_updated

    try:
        await broadcast_session_updated(session_id)
    except Exception:
        logger.exception("Auto-resume broadcast failed for session %s", session_id)


async def _fresh_usage(provider: str) -> None:
    """Fetch the provider usage unless a snapshot younger than 2 min exists (design §4.5)."""
    age = await asyncio.to_thread(latest_snapshot_age, provider, time.time())
    if age is not None and age < FETCH_FRESH_SECONDS:
        return
    from twicc.core.enums import Provider
    from twicc.usage_task import broadcast_usage_updated

    fetchers: dict[str, Callable[[], Any]] = {}
    if provider == Provider.CLAUDE_CODE.value:
        from twicc.providers.claude_code.usage import fetch_and_save_usage as claude_fetch
        from twicc.providers.claude_code.usage_task import background_allow_refresh as claude_refresh

        fetchers[provider] = lambda: claude_fetch(allow_refresh=claude_refresh())
    elif provider == Provider.CODEX.value:
        from twicc.providers.codex.usage import fetch_and_save_usage as codex_fetch
        from twicc.providers.codex.usage_task import background_allow_refresh as codex_refresh

        fetchers[provider] = lambda: codex_fetch(allow_refresh=codex_refresh())
    fetch = fetchers.get(provider)
    if fetch is None:
        return
    try:
        snapshot = await fetch()
        await broadcast_usage_updated(Provider(provider), snapshot is not None)
    except Exception:
        logger.warning("Auto-resume usage fetch failed for %s", provider, exc_info=True)


async def _send_resume(session_id: str):
    from twicc.core.services.send_message import send_message_to_session_from_payload
    from twicc.request_origin import system_marker

    with system_marker():
        return await send_message_to_session_from_payload(
            {"session_id": session_id, "text": RESUME_SYSTEM_MESSAGE}, keep_auto_resume=True)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def cancel_for_send(session_id: str) -> None:
    """A send with input reaches ``session_id``: the user (or an agent) took over (design §4.6)."""
    _service.cancel(session_id)


def cancel(session_id: str) -> None:
    """A deliberate stop or an archive (design §4.7)."""
    _service.cancel(session_id)


def forget_on_commit(session_ids) -> None:
    """Deleted rows (writer thread, in the delete transaction): drop their timers after commit."""
    # Only the sessions with a series matter: a bulk delete schedules nothing else.
    ids = tuple(session_id for session_id in session_ids if session_id in _service.series)

    def forget() -> None:
        loop = _service.loop
        if loop is None or loop.is_closed():
            return
        for session_id in ids:
            loop.call_soon_threadsafe(_service.apply, session_id, None, False)

    if ids:
        transaction.on_commit(forget, robust=True)


async def cancel_and_clear(session_id: str) -> bool:
    """Cancel action: clear the column even if this process holds no timer. Returns whether one was set."""
    from twicc.core.models import Session
    from twicc.providers.db_writer import run_under_db_write_lock

    _service.series.pop(session_id, None)
    _service._drop_timers(session_id)

    def clear() -> bool:
        return Session.objects.filter(id=session_id, auto_resume__isnull=False).update(auto_resume=None) > 0

    cleared = await run_under_db_write_lock(lambda: asyncio.to_thread(clear))
    if cleared:
        logger.info("Auto-resume series of session %s cancelled by the user", session_id)
        await _broadcast(session_id)
    return cleared


async def start_auto_resume_task(stop_event: asyncio.Event, ready: Callable[[], Any] | None = None) -> None:
    """Bind the loop, wait for the providers to be ready, recover the series, then idle until stop."""
    _service.bind(asyncio.get_running_loop())
    try:
        if ready is not None:
            await ready()
        await asyncio.sleep(STARTUP_SETTLE_SECONDS)
        if settings.AUTO_RESUME and not stop_event.is_set():
            await _service.recover()
        await stop_event.wait()
    finally:
        for session_id in list(_service.timers) + list(_service.watchdogs):
            _service._drop_timers(session_id)
        _service.bind(None)


