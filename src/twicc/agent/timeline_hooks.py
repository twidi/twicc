# src/twicc/agent/timeline_hooks.py
"""Timeline recording for the agent manager (design §6, §7).

Sync helpers, called from worker threads inside the manager's
``run_under_db_write_lock`` callbacks. They never raise.
"""

from __future__ import annotations

import functools
import logging
from typing import NamedTuple
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from twicc.agent.auto_deny import AUTO_DENY_DELAY_SECONDS
from twicc.agent.states import DELIBERATE_STOP_REASONS, AgentState
from twicc.core.models import TimelineActor, TimelineKind, TimelineEvent
from twicc.agent.completion_types import CompletionSnapshot
from twicc.agent.turn_triggers import TriggerSource
from twicc.core.services.session_timeline import latest_event_id, record_event_sync
from twicc.core.services.timeline_triggers import LINE_EXPECTATIONS, TriggerWrite, record_turn_trigger
from twicc.core.timeline import process_transition_events
from twicc.request_origin import DEFAULT_ORIGIN, SYSTEM_ORIGIN, RequestOrigin

logger = logging.getLogger(__name__)

_ERROR_TEXT_LIMIT = 500


def _never_raises(function):
    """Make a hook harmless: a failure is logged and never reaches the manager.

    ``record_event_sync`` already swallows write errors, but the hooks also read
    the agent (``project_id``, ``pending_requests``, ``process_run``). An error
    there must not skip the ``ProcessRun`` update or delete that follows.
    """

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception:
            logger.exception("Timeline hook %s failed", function.__name__)

    return wrapper


class ProcessSnapshot(NamedTuple):
    """The three ProcessRun values the timeline diffs between transitions."""

    state: str
    awaiting: bool
    work: dict | None


def snapshot_of(process_run) -> ProcessSnapshot | None:
    """The diffed values of a ``ProcessRun`` row, or ``None`` when the agent has no row."""
    if process_run is None:
        return None
    return ProcessSnapshot(
        process_run.state, bool(process_run.awaiting_user_input), process_run.background_work_in_progress,
    )


def _enabled(agent) -> bool:
    return not getattr(agent, "ephemeral", False)


def _provider_of(agent) -> str | None:
    """The agent's provider as the ``provider`` hint of the recording service (a free source)."""
    provider = getattr(agent, "provider", None)
    return getattr(provider, "value", provider)


def record_logical_turn_boundary(*, agent, snapshot: CompletionSnapshot, kind: str,
                                 occurred_at: datetime, background_work: dict | None,
                                 opening_scope: tuple[str | None, int | None] | None = None,
                                 with_ending: bool = True) -> int | None:
    """Record a journal-owned boundary under the caller's writer admission.

    ``opening_scope``: for ``turn.started``, the ``(storage_incarnation, history_epoch)`` the caller gave to
    ``open_logical_turn``. The opening trigger is written with it (turn triggers spec §5).
    ``with_ending=False``: the turn closes without its ending decision (a dead agent before its Session
    row), so the boundary ignores the ending and writes no ``final_message`` obligation.
    """
    if not _enabled(agent):
        return None
    key = f"turn:{snapshot.turn_id}:{kind}"
    refs = agent._timeline_refs_for_turn(snapshot, start=kind == TimelineKind.TURN_STARTED)
    ending = getattr(agent, "_completion_endings", {}).get(snapshot.turn_id) if with_ending else None
    if kind == TimelineKind.TURN_ENDED and ending is not None and snapshot.outcome == "normal":
        refs = ending.payload["boundary_refs"]
    data = {"message_refs": refs, "input_origins": agent._timeline_origins_for_refs(refs) or None}
    if kind == TimelineKind.TURN_ENDED:
        data["background_work"] = background_work
        if snapshot.outcome == "provider_error" and snapshot.stop_error:
            data["stop_error"] = snapshot.stop_error
        if ending is not None and snapshot.outcome == "normal":
            data["final_message"] = {"state": "pending",
                "storage_incarnation": ending.scope.storage_incarnation, "history_epoch": ending.scope.history_epoch}
    reason = ((getattr(agent, "kill_reason", None) or "error")
              if kind == TimelineKind.TURN_ENDED and snapshot.outcome in ("ended", "provider_error") else "")
    origin = _end_origin(agent, reason) if reason else None
    event = record_event_sync(kind, session_id=agent.session_id, project_id=agent.project_id,
        occurred_at=occurred_at, actor=TimelineActor.AGENT, origin=origin, provider=_provider_of(agent),
        data=data, reason=reason, dedupe_key=key)
    from twicc.core.services.timeline_decisions import _wake_after_commit
    _wake_after_commit()
    if event is not None and kind == TimelineKind.TURN_ENDED:
        _auto_resume_after_turn_end(agent, snapshot, event.pk, occurred_at)
    if event is not None:
        if kind == TimelineKind.TURN_STARTED and opening_scope is not None:
            # Only the publication that creates the row writes its trigger (turn triggers spec §5).
            write_opening_trigger(agent, snapshot.turn_id, occurred_at, opening_scope)
        return event.pk
    found = TimelineEvent.objects.filter(
        session_id=agent.session_id, dedupe_key=key, kind=kind, occurred_at=occurred_at).values_list("id", flat=True).first()
    if found is not None and kind == TimelineKind.TURN_STARTED:
        # The publication that created the row handled the trigger: never write a second one.
        _pop_chosen_on_commit(agent, snapshot.turn_id)
    return found


def _auto_resume_after_turn_end(agent, snapshot: CompletionSnapshot, event_id: int, occurred_at: datetime) -> None:
    """Write the auto-resume transition with the new ``turn.ended`` row (design 2026-12-02 §4.3).

    A savepoint isolates it: a failure here is logged and never undoes the turn end.
    """
    from twicc.agent.auto_resume import on_turn_ended

    try:
        with transaction.atomic():
            on_turn_ended(agent, snapshot, event_id, occurred_at)
    except Exception:
        logger.exception("Auto-resume transition failed for session %s", agent.session_id)


def _pop_chosen_on_commit(agent, turn_id: str) -> None:
    chosen = getattr(agent, "_turn_trigger_chosen", None)
    if chosen is not None:
        transaction.on_commit(lambda: chosen.pop(turn_id, None))


def write_opening_trigger(agent, turn_id: str, occurred_at: datetime, scope: tuple[str | None, int | None]) -> None:
    """Write the trigger chosen at ``turn_id``'s opening, in the transaction that creates its ``turn.started``.

    Turn triggers spec §5 ("Time and order") and §6 ("Writing"). Runs on the worker thread under the writer
    admission. Every in-memory effect waits for the commit: a rollback keeps the chosen cause and its expectation
    for the retry. A ``cron`` / ``wakeup`` whose prompt line the slice has not met yet is armed for the slice.
    Never raises: a trigger failure must not roll back the ``turn.started`` publication.
    """
    try:
        cause = getattr(agent, "_turn_trigger_chosen", {}).get(turn_id)
        if cause is None:
            return
        _pop_chosen_on_commit(agent, turn_id)
        write = TriggerWrite(
            session_id=agent.session_id, project_id=agent.project_id, provider=_provider_of(agent),
            occurred_at=occurred_at, cause=cause, storage_incarnation=scope[0], history_epoch=scope[1],
        )
        if cause.source in (TriggerSource.CRON, TriggerSource.WAKEUP) and cause.line_uuid:
            session_id, line_uuid = agent.session_id, cause.line_uuid
            text = LINE_EXPECTATIONS.text_for(session_id, line_uuid)
            if text is None:
                # The expectation stays until the slice writes it or the next opening discards it.
                transaction.on_commit(lambda: LINE_EXPECTATIONS.arm(session_id, line_uuid, write))
                return

            def end_expectation():
                LINE_EXPECTATIONS.discard(session_id, line_uuid)
                getattr(agent, "_turn_trigger_expected", set()).discard(line_uuid)

            transaction.on_commit(end_expectation)
            record_turn_trigger(write, text=text)
            return
        record_turn_trigger(write, text=cause.text)
    except Exception:
        logger.exception("Opening turn trigger failed for session %s", getattr(agent, "session_id", None))


def _managed_specs(agent, specs):
    # Ownership starts at manager registration, before the first provider fact.
    # Send-time state changes must not create a second, legacy turn boundary.
    if (getattr(agent, "_completion_enabled", False)
            or getattr(agent, "_completion_persist_callback", None) is not None):
        return [spec for spec in specs if spec.kind not in (TimelineKind.TURN_STARTED, TimelineKind.TURN_ENDED)]
    return specs


def _first_pending(agent):
    pending = tuple(getattr(agent, "pending_requests", None) or ())
    return pending[0] if pending else None


def _write(agent, specs, *, occurred_at, actor=TimelineActor.AGENT, origin=None, reasons=None) -> None:
    """Write ``specs``; ``reasons`` maps a kind to the ``reason`` of its row.

    A turn boundary carries message references the decision runtime recovers: it wakes the runtime
    after the commit, as the journal's boundaries do (``record_logical_turn_boundary``).
    """
    boundary = False
    for spec in specs:
        data = spec.data
        if spec.kind in (TimelineKind.TURN_STARTED, TimelineKind.TURN_ENDED):
            origins_for = getattr(agent, "_timeline_origins_for_refs", None)
            if origins_for is not None:
                data = {**data, "input_origins": origins_for(data.get("message_refs") or []) or None}
        record_event_sync(
            spec.kind, session_id=agent.session_id, project_id=getattr(agent, "project_id", None),
            occurred_at=occurred_at, actor=actor, origin=origin, provider=_provider_of(agent), data=data,
            reason=(reasons or {}).get(spec.kind, ""),
        )
        boundary = boundary or spec.kind in (TimelineKind.TURN_STARTED, TimelineKind.TURN_ENDED)
    if boundary:
        from twicc.core.services.timeline_decisions import _wake_after_commit
        _wake_after_commit()


@_never_raises
def record_process_started(agent, *, resume: bool) -> None:
    """Write ``process.started``. Request-caused: the carrier of the awaited request chain, else the default.

    An automatic start (cron restart, boot adoption, pending-settings restart) runs under the system
    marker, so it is recorded as ``system`` with NULL origin fields (design 2026-10-14, section 7).
    """
    if not _enabled(agent):
        return
    run = agent.process_run
    record_event_sync(
        TimelineKind.PROCESS_STARTED, session_id=agent.session_id, project_id=getattr(agent, "project_id", None),
        provider=_provider_of(agent),
        data={"provider": agent.provider.value, "cause": "resume" if resume else "new",
              "twicc_pid": run.twicc_pid if run is not None else None,
              # ``HybridClaudeAgent.is_hybrid`` is a class attribute; other agents lack it.
              "hybrid": bool(getattr(agent, "is_hybrid", False))},
    )


def _drain_answers(agent, *, at: datetime, final: bool = False) -> list | None:
    """The answer records the agent kept for the end of its wait (``BaseAgent.drain_question_answer_records``).

    ``None`` when the agent has no drain (a stand-in agent) or nothing to drain.
    """
    drain = getattr(agent, "drain_question_answer_records", None)
    if not callable(drain):
        return None
    return drain(at=at.isoformat(), final=final)


def _with_answers(specs, answers: list | None):
    """``specs`` with ``answers`` on the ``awaiting_input.ended`` spec; the records are dropped without one."""
    if not answers:
        return specs
    return [spec._replace(data={**spec.data, "answers": answers})
            if spec.kind == TimelineKind.AWAITING_INPUT_ENDED else spec
            for spec in specs]


def _end_origin(agent, reason: str) -> RequestOrigin:
    """Origin of ``process.ended`` and of the rows closed with it (design 2026-10-14, section 7).

    A deliberate stop: the origin captured on the agent when the stop was requested, else the default;
    NEVER the carrier (this runs in the agent's own task with the starter's stale context). Anything
    else is automatic: ``system`` with NULL fields.
    """
    if reason in DELIBERATE_STOP_REASONS:
        return getattr(agent, "stop_origin", None) or DEFAULT_ORIGIN
    return SYSTEM_ORIGIN


@_never_raises
def record_process_changes(agent, prev: ProcessSnapshot | None, *, new_state: str, new_awaiting: bool,
                           new_work: dict | None, message_refs: list | None = None) -> None:
    """Events of a non-fatal transition (also used for background-work-only changes)."""
    now = timezone.now()
    # Drained on every call that leaves no wait open, before the early returns: a record left
    # behind (its wait was never persisted, or the agent is ephemeral) must never land on a later,
    # unrelated ``ended`` row. While a wait stays open (a question answered while a tool approval
    # is pending), the records wait for the one ``ended`` row of the shared interval. A live
    # pending request also keeps them: a background-work persist passes the persisted ``awaiting``,
    # which can still be ``False`` when a fast answer is captured before the ``awaiting=True``
    # persist ran. On the state path, ``new_awaiting`` already equals ``bool(pending_requests)``.
    pending = _first_pending(agent)
    answers = None if new_awaiting or pending is not None else _drain_answers(agent, at=now)
    if prev is None or not _enabled(agent):
        return
    specs = process_transition_events(
        prev_state=prev.state, prev_awaiting=prev.awaiting, prev_work=prev.work,
        new_state=new_state, new_awaiting=new_awaiting, new_work=new_work,
        request_type=getattr(pending, "request_type", None), tool_name=getattr(pending, "tool_name", None),
        auto_deny_armed=getattr(pending, "auto_deny_at", None) is not None,
    )
    specs = _managed_specs(agent, specs)
    specs = [spec._replace(data={**spec.data, "message_refs": message_refs})
             if spec.kind in (TimelineKind.TURN_STARTED, TimelineKind.TURN_ENDED) else spec
             for spec in specs]
    # The wait ended because TwiCC denied the request after its delay, not because someone answered.
    auto_denied = any(spec.kind == TimelineKind.AWAITING_INPUT_ENDED for spec in specs) and bool(
        getattr(agent, "auto_denied_request_ids", None),
    )
    if auto_denied:
        agent.auto_denied_request_ids.clear()
        # The request's real delay is stored with the event: a later change of the
        # setting leaves old rows right. Parallel requests: the last auto-denied one.
        auto_deny_after = getattr(agent, "last_auto_deny_delay", None) or AUTO_DENY_DELAY_SECONDS
        specs = [
            spec._replace(data={**spec.data, "auto_deny_after": auto_deny_after})
            if spec.kind == TimelineKind.AWAITING_INPUT_ENDED else spec
            for spec in specs
        ]
    specs = _with_answers(specs, answers)
    _write(
        agent, specs, occurred_at=now,
        origin=SYSTEM_ORIGIN if auto_denied else None,
        reasons={TimelineKind.AWAITING_INPUT_ENDED: "auto_denied"} if auto_denied else None,
    )


@_never_raises
def record_process_ended(agent, prev: ProcessSnapshot | None, *, message_refs: list | None = None) -> None:
    """Close the open turn and wait, then write ``process.ended`` (one ``occurred_at``).

    ``provider``, ``cause``, ``twicc_pid`` and ``hybrid`` of the row are inherited
    from ``process.started`` by the recording service.
    """
    if prev is None or prev.state == AgentState.DEAD.value or not _enabled(agent):
        return
    now = timezone.now()
    reason = getattr(agent, "kill_reason", None) or "error"
    ended_origin = _end_origin(agent, reason)
    specs = process_transition_events(
        prev_state=prev.state, prev_awaiting=prev.awaiting, prev_work=prev.work,
        new_state=AgentState.DEAD.value, new_awaiting=False, new_work=None,
    )
    specs = _managed_specs(agent, specs)
    specs = [spec._replace(data={**spec.data, "message_refs": message_refs})
             if spec.kind == TimelineKind.TURN_ENDED else spec for spec in specs]
    if prev.awaiting:
        # ``final``: on DEAD the awaiter's ``finally`` may not have cleared ``_pending_requests`` yet,
        # so every question still open ended without a decision.
        specs = _with_answers(specs, _drain_answers(agent, at=now, final=True))
    # The rows closed with the end take its origin: the stop caused them.
    _write(agent, specs, occurred_at=now, origin=ended_origin)
    # Its workflows die with the CLI process: their transcript will never end them. A run the
    # agent saw end keeps its open row: the watcher has not synced its notification yet.
    from twicc.core.services.timeline_workflows import close_open_workflows
    ended_ids = getattr(agent, "ended_workflow_task_ids", None)
    close_open_workflows(agent.session_id, occurred_at=now, reason=reason, origin=ended_origin,
                         exclude_task_ids=ended_ids() if callable(ended_ids) else frozenset())
    error = getattr(agent, "error", None)
    caused_by = latest_event_id(agent.session_id, TimelineKind.ARCHIVED_STARTED) if reason == "archived" else None
    error_data = {"error": str(error)[:_ERROR_TEXT_LIMIT]} if error else None
    if error_data is not None and getattr(agent, "error_ui_message", None) is not None:
        error_data["error_ui_message"] = agent.error_ui_message
    event = record_event_sync(
        TimelineKind.PROCESS_ENDED, session_id=agent.session_id, project_id=getattr(agent, "project_id", None),
        occurred_at=now, reason=reason, caused_by=caused_by, origin=ended_origin, provider=_provider_of(agent),
        data=error_data,
    )
    if event is not None:
        from django.db import transaction

        from twicc.mcp.events import get_runtime

        runtime = get_runtime()
        if runtime is not None:
            transaction.on_commit(lambda: runtime.process_ended(
                session_id=event.session_id, timeline_event_id=event.pk,
                occurred_at=event.occurred_at, reason=event.reason,
            ), robust=True)
