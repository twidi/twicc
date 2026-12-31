"""
Base class for a running agent instance.

A ``BaseAgent`` represents one live instance of a coding-agent runtime
(Claude Code SDK, Codex, ...) for a single TwiCC session. Subclasses provide
the runtime-specific lifecycle (``start``/``send``/``interrupt_or_kill``); the
base owns the state machine, lifecycle timestamps, and process introspection
shared by every provider.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from collections import deque
from datetime import UTC, datetime, timedelta
import logging
import orjson
import time
from uuid import uuid4
from collections.abc import Callable, Collection, Coroutine, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, NamedTuple

from asgiref.sync import sync_to_async
from channels.layers import get_channel_layer

from twicc.agent import sdk_debug_log
from twicc.agent.completion import CompletionController
from twicc.agent.completion_types import CompletionCandidate, CompletionInput, CompletionSnapshot, NativeMessageRef
from twicc.agent.semantic_types import EndingContext, EndingResolution, SourceScope
from twicc.agent.auto_deny import (
    AUTO_DENY_CHECK_INTERVAL_SECONDS,
    ArmableValues,
    ArmedOutcome,
    AutoResolution,
)
from twicc.agent.shell_notice import OwnerFacts, ShellLookup, ShellNoticeState, ShellResolution
from twicc.agent.stop_origin import StopOriginMixin
from twicc.agent.turn_triggers import (
    TriggerCause,
    TriggerSource,
    TurnTriggerTracker,
    classify_delivery,
    delivered_trigger_text,
)
from twicc.agent.work_dir_autoapprove import all_targets_within_work_dirs
from twicc.agent.work_dirs import resolve_and_create_work_dirs
from twicc.approval_timeout import read_approval_timeout
from twicc.backend_stop import backend_stop_requested, is_external_exit_status
from twicc.context_injection import clear_context, reconcile, reset_baseline
from twicc.blocking_waits import EXTERNAL_WAITS
from twicc.core.enums import Provider
from twicc.logging_context import provider_log_context
from twicc.providers.stop_errors import CRASH
from twicc.request_origin import RequestOrigin, capture_origin, system_marker
from twicc.thread_lanes import close_thread_lane, open_thread_lane, spawn_in_thread_lane

from .states import (
    AGENT_START_FAILED_KILL_REASON, FINAL_STOP_REASONS, AgentInfo, AgentState, PendingRequest, get_process_memory,
)

if TYPE_CHECKING:
    from twicc.agent.exceptions import SendDeliveryError
    from twicc.core.services.attachments.types import AttachmentContent
    from twicc.providers.helpers import AgentSettings

logger = logging.getLogger(__name__)

# Async callback invoked when the agent transitions between states.
StateChangeCallback = Callable[["BaseAgent"], Coroutine[Any, Any, None]]
BackgroundWorkCallback = Callable[["BaseAgent", "dict | None"], Coroutine[Any, Any, None]]

# The ``kill_reason`` values of a failure: a death with one of them can still be a crash.
# Any other set reason (``shutdown``, a deliberate stop, ``apply-settings``) is a requested stop.
_CRASH_KILL_REASONS = frozenset({"error", "auth_required", "startup-failed", AGENT_START_FAILED_KILL_REASON})


def read_baseline_attributes(session_id: str, pending_id: str | None) -> tuple[bool, dict]:
    """``hidden`` and ``annotations`` that went into a fresh start's addendum (sync, any thread).

    The addendum was composed from the pending entry (keyed by ``pending_id``
    for a Codex draft), so the entry answers first. The watcher drops the entry
    only after it commits the row, so a missing entry means the row is
    readable, or that the session never had an entry.
    """
    from twicc.core.models import Session
    from twicc.pending_session_attributes import get_pending_session_attributes

    pending = get_pending_session_attributes(pending_id or session_id)
    if pending is not None:
        return bool(pending.hidden), pending.annotations or {}
    row = Session.objects.filter(pk=session_id).values_list("hidden", "annotations").first()
    if row is None:
        return False, {}
    return bool(row[0]), row[1] or {}


class TimelineInputSnapshot(NamedTuple):
    token: str
    ref: NativeMessageRef | None
    text: str
    origin: RequestOrigin
    captured_at: datetime
    source_floor: int
    storage_incarnation: str | None
    history_epoch: int | None


class BaseAgent(StopOriginMixin):
    """Skeleton for a single agent instance.

    Subclasses must implement ``start``, ``send`` and ``interrupt_or_kill``.
    They typically also override ``get_info`` to add provider-specific fields
    on top of the base snapshot (via ``AgentInfo._replace``).

    Subclasses must also set the ``provider`` class attribute to the
    provider key registered in ``AgentManagerRegistry.PROVIDER_MANAGERS``.
    """

    # Provider key (e.g. ``Provider.CLAUDE_CODE``). Subclasses must override.
    provider: ClassVar[Provider]

    def __init__(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        agent_settings: AgentSettings,
    ) -> None:
        # Fail fast if the subclass forgot to set its provider key. Without
        # this guard, the missing attribute would only surface deep inside
        # the first ``get_info()`` call as an opaque ``AttributeError``.
        if not getattr(type(self), "provider", None):
            raise TypeError(
                f"{type(self).__name__}.provider must be set to a "
                "Provider enum class attribute (e.g. Provider.CLAUDE_CODE)."
            )

        self.session_id = session_id
        self.project_id = project_id
        self.cwd = cwd

        # The agent's thread lane (``None`` when lanes are off): the sync parts
        # of every agent task run on its thread, in order (design 2026-11-27,
        # section 4.2). No thread exists before the first call. Agent tasks go
        # through ``_spawn``, which keeps them in ``_lane_tasks``; the lane
        # closes once, when the close is requested (``_request_lane_close``:
        # the death, a failed start) and no agent task is left.
        self._thread_lane = open_thread_lane(f"agent:{self.provider.value}:{self.session_id[:8]}")
        self._lane_tasks: set[asyncio.Task] = set()
        self._lane_close_requested = False

        # Per-session agent settings as a single typed bundle. Mutate via
        # ``_replace`` so the assignment site is the only place a setting
        # changes (no scattered ``self.permission_mode = ...`` writes).
        self.agent_settings = agent_settings

        self.state: AgentState = AgentState.STARTING
        self.previous_state: AgentState | None = None
        self.started_at = time.time()
        self.state_changed_at = self.started_at
        self.last_activity = self.started_at
        # Epoch time the agent last stopped being blocked on a user-facing
        # pending request — i.e. when the last pending request cleared (0.0
        # until one ever resolves). The ASSISTANT_TURN timeout policy floors
        # both its inactivity and absolute baselines on this so the time the
        # user spent before validating a tool approval / question does not
        # count against the caps. Stamped in ``_wait_for_pending_request``'s
        # ``finally`` when ``_pending_requests`` empties; consumed by
        # ``BaseAgentManager._state_based_timeout``.
        self.last_pending_resolved_at: float = 0.0
        self.error: str | None = None
        self.error_ui_message: dict | None = None
        # Property from StopOriginMixin: the reason and the origin of the request that asked for the stop
        # are assigned together (design 2026-10-14, section 7).
        self.kill_reason = None
        # The launch failure recorded during ``start()``. The base manager raises it once
        # ``start()`` has returned, so that the caller that waits for the launch receives it.
        self.start_failure: SendDeliveryError | None = None
        # True once the provider may have received the message. A later failure
        # cannot prove that the agent did not start.
        self.handoff_attempted = False
        # Set by the base manager before the start: True when a caller waits for the launch.
        self.report_start_failure = False

        # Cached ``Session.hidden`` for this agent, gating every live-update
        # broadcast (see ``_is_session_hidden``). ``None`` = not resolved yet.
        # Filled from the DB on first use and overwritten by ``set_hidden``
        # when the flag flips, so the streaming path never touches the DB.
        self._hidden: bool | None = None

        self._dead_event = asyncio.Event()
        # Set by ``_transition_to_dead`` after the DEAD state-change callback
        # finishes (success or exception). ``wait_for_dead`` blocks on this
        # event in addition to ``_dead_event`` so callers that need a
        # fully-stopped agent — most importantly ``BaseAgentManager.shutdown``,
        # which runs immediately before ``stop_db_writer()`` in the server
        # shutdown sequence — only proceed once any DB writes performed in
        # the DEAD callback under ``run_under_db_write_lock`` have committed.
        self._dead_callback_done_event = asyncio.Event()
        # An agent dies once. The first ``_transition_to_dead`` owns the death
        # and runs the DEAD callback in its notify task. A later call (a stop
        # that passed its DEAD check before an await) waits for that callback
        # and runs nothing. See :meth:`_transition_to_dead`.
        self._dead_transition_started = False
        self._dead_notify_task: asyncio.Task | None = None
        self._dead_notified = False
        self._state_change_callback: StateChangeCallback | None = None

        # Background-work publication (see ``_schedule_background_work_refresh``).
        # The callback is the manager's persistence hook, attached at
        # registration. ``_published_background_work`` is the last snapshot
        # the front and the ``ProcessRun`` row were given, so a refresh that
        # changes nothing costs nothing.
        self._background_work_callback: BackgroundWorkCallback | None = None
        self._published_background_work: dict | None = None
        self._background_work_refresh_task: asyncio.Task[None] | None = None
        self._background_work_dirty = False
        self._background_work_broadcast_failures = 0

        # Set once a stop (``kill_agent``) has been requested, surfaced via
        # ``get_info().stopping`` so the front's "stopping" spinner survives a
        # WS reconnect / page refresh until the process actually dies. Never
        # reset: the agent only proceeds from here to DEAD. See ``mark_stopping``.
        self._stop_requested = False

        # Latched by ``request_force_kill`` when the user escalates a stop to a
        # hard kill. The graceful waits in every ``interrupt_or_kill`` race this
        # event and bail out immediately, going straight to the forced teardown
        # instead of waiting out the grace window. See ``_race_force``.
        self._force_kill: asyncio.Event = asyncio.Event()

        # Pending requests waiting on a user click (tool approval, ask user
        # question, …). Keyed by request_id (UUID). Provider subclasses populate
        # these via ``_await_pending_request`` / ``_await_armable_request``; the WS layer consumes them via
        # ``resolve_pending_request`` and the manager-level
        # ``BaseAgentManager.resolve_pending_request``.
        # ``_pending_futures`` is typed ``Any`` because each provider's SDK
        # returns its own decision type (Claude: PermissionResult{Allow,Deny};
        # Codex: raw dict). The caller is responsible for the cast.
        self._pending_requests: dict[str, PendingRequest] = {}
        self._pending_futures: dict[str, asyncio.Future[Any]] = {}
        # Auto-deny checks of armed pending requests, keyed by request_id: the
        # next scheduled wall-clock check (see ``_check_auto_deny``). Empty when
        # nothing is armed. Cancelled in ``_wait_for_pending_request``'s finally.
        self._auto_deny_timers: dict[str, asyncio.TimerHandle] = {}
        # Ids of the requests TwiCC auto-denied, until the timeline records the end of the wait
        # (``timeline_hooks.record_process_changes``). Lets the ``awaiting_input.ended`` event say why.
        self.auto_denied_request_ids: set[str] = set()
        # The delay of the last request the timer auto-denied: the timeline stores it
        # as ``auto_deny_after``. ``None`` until a first auto-deny.
        self.last_auto_deny_delay: float | None = None
        # How the wait of a request ended when TwiCC (not a human) resolved it, keyed by
        # request_id, until its awaiter reads it. A missing entry means "answered".
        self._pending_resolutions: dict[str, AutoResolution] = {}
        # Interrupt and stop rules of the approval timeout (spec 2026-11-23, section 4.1).
        # ``_interrupt_requested_at``: wall-clock instant of the last interrupt or stop
        # request; a request created before it is "covered" and never auto-approved.
        # ``_approvals_stop_requested``: a stop runs; an armable request that arrives now
        # is denied at once. Never reset: the agent only proceeds from here to DEAD.
        # ``_approve_blocked``: no auto-approve until the next external input (rule 1b).
        self._interrupt_requested_at: float | None = None
        self._approvals_stop_requested = False
        self._approve_blocked = False
        # Answer records of the question widgets (``twicc.providers.question_answers``), until the
        # timeline writes them on the ``awaiting_input.ended`` row (``drain_question_answer_records``).
        # ``_open_questions``: the recorded questions not answered yet, keyed by request_id; one still
        # open once it left ``_pending_requests`` ended with no decision (``interrupted``).
        # ``_question_answer_records``: the records captured on a successful resolution.
        self._open_questions: dict[str, PendingRequest] = {}
        self._question_answer_records: list[dict] = []

        # ProcessRun model row, populated by the manager once the agent is registered.
        self.process_run: Any = None

        # This session's system work dirs (its own artifacts/<id> + scratch/<id>,
        # plus the orchestration root's shared scratch when spawned), cached by
        # ``_resolve_and_create_work_dirs``. Used both to grant prompt-free
        # access at agent build and to auto-approve tool approvals that target
        # only these dirs (``_targets_only_work_dirs``). Empty until resolved
        # (Codex may narrow it to ``None`` only on direct construction paths —
        # its manager normally resolves the list before agent startup).
        self._work_dirs: list[str] = []
        self._init_shell_notice_state()

        # Providers opt in by recording completion facts. Until then, existing
        # state transitions remain unchanged.
        self.completion_controller = CompletionController(run_id=str(uuid4()))
        self._completion_enabled = False
        self._completion_publication_lock = asyncio.Lock()
        self._completion_publication_task: asyncio.Task | None = None
        self._completion_timer_task: asyncio.Task | None = None
        self._completion_timer_candidate: CompletionCandidate | None = None
        self._completion_tasks: set[asyncio.Task] = set()
        self._completion_persist_task: asyncio.Task | None = None
        self._completion_pending_snapshots: dict[str, CompletionSnapshot] = {}
        self._completion_last_queued: CompletionSnapshot | None = None
        self._completion_persist_callback: Callable | None = None
        self._completion_confirm_callback: Callable | None = None
        # One warning per agent when a persistent ending has no confirmation callback.
        self._completion_unconfirmed_warned = False
        self._completion_end_callback: Callable | None = None
        self._completion_retry_callback: Callable | None = None
        self._completion_pending_publications: dict[str, CompletionSnapshot] = {}
        self._completion_retry_deadline: float | None = None
        self._completion_openings: dict[str, Any] = {}
        self._completion_opened_ids: set[str] = set()
        # Keep committed boundaries only until their pending publication drains.
        self._completion_published_ids: set[str] = set()
        self._completion_inputs: dict[str, CompletionInput] = {}
        # Delivery times for inputs waiting for their first provider activity.
        self._completion_input_times: dict[str, datetime] = {}
        self._completion_input_callback: Callable | None = None
        self._completion_input_receipts: dict[str, asyncio.Future] = {}
        self._withdrawn_receipts: set[str] = set()
        self._completion_durable_inputs: dict[str, CompletionInput] = {}
        self._completion_source_floor = 0
        self._completion_storage_incarnation: str | None = None
        self._completion_history_epoch: int | None = None
        self._completion_committed_snapshot: CompletionSnapshot | None = None
        self._completion_pending_ending: EndingContext | None = None
        self._completion_candidate_time: tuple[CompletionCandidate, datetime] | None = None
        self._completion_endings: dict[str, EndingContext] = {}
        # The stop category noted for the open turn: (turn id, category). Read once, when the turn closes.
        self._completion_stop_error_note: tuple[str, str | None] | None = None
        self._completion_resume_blocked_note: tuple[str, bool] | None = None
        self._completion_boundary_times: dict[str, datetime] = {}
        self._completion_ending_results: dict[str, EndingResolution] = {}
        self._completion_cancel_callback: Callable | None = None
        self._completion_cancel_inference: Callable | None = None
        self._completion_shell_serial = 0
        self._completion_tool_refs: dict[NativeMessageRef, None] = {}
        self._completion_tool_context_incomplete = False
        self._completion_blocking_shells: tuple[dict, ...] = ()
        # True while the "waiting for N background shells" label is shown.
        self._completion_shell_hold_shown = False
        self._completion_delivery_waits: dict[tuple[str, int], float] = {}
        self._completion_delivery_seen: set[tuple[str, int]] = set()
        self._completion_delivery_deadline: float | None = None
        self._completion_delivery_timer: asyncio.TimerHandle | None = None
        # Exact identities only. Text remains in source storage and timeline snapshots.
        self._timeline_message_refs: dict[str, list[NativeMessageRef]] = {}
        self._timeline_start_refs: dict[str, NativeMessageRef | None] = {}
        self._timeline_input_refs: dict[str, NativeMessageRef] = {}
        self._timeline_input_origins: dict[str, RequestOrigin] = {}
        self._timeline_outgoing_inputs: deque[TimelineInputSnapshot] = deque(maxlen=12)
        self._state_revision = 0
        # Turn triggers (spec 2026-11-27-timeline-turn-triggers §6). The SDK Claude agent tracks lifecycles.
        self._turn_triggers = TurnTriggerTracker(track_lifecycle=False)
        # turn_id → the cause chosen at its opening, until the opening transaction commits. Popped in
        # ``transaction.on_commit`` on the worker thread: the event loop reads single keys only.
        self._turn_trigger_chosen: dict[str, TriggerCause] = {}
        # The expected prompt line uuids this agent registered in ``LINE_EXPECTATIONS``.
        self._turn_trigger_expected: set[str] = set()
        # line_uuid → the turn it was armed in, for the ``cron`` / ``wakeup`` fires that opened no turn, armed as
        # standalone entries (a subset of ``_turn_trigger_expected``). The first opening of a later turn ends them.
        self._turn_trigger_standalone: dict[str, str] = {}

    # ------------------------------------------------------------------
    # State machine
    # ------------------------------------------------------------------

    def _timeline_capture_input(self, token: str, text: str) -> None:
        """Freeze actual ordinary human input before provider delivery can yield."""
        from django.utils import timezone
        from twicc.cli._drop_request.sender_header import SHELL_NOTICE_HEADER

        origin = self._timeline_input_origins.get(token) or capture_origin()
        if (origin.actor != "user" or text.lstrip().startswith(("/", SHELL_NOTICE_HEADER))
                or any(item.token == token for item in self._timeline_outgoing_inputs)):
            return
        self._timeline_outgoing_inputs.append(TimelineInputSnapshot(
            token, self._timeline_input_refs.get(token), text, origin, timezone.now(), self._completion_source_floor,
            self._completion_storage_incarnation, self._completion_history_epoch,
        ))

    def _timeline_context_inputs(self) -> list:
        """Copy the bounded live buffer; callers still apply their native cutoff."""
        return [{"input_snapshot": {
            "token": item.token, "text": item.text, "origin": item.origin._asdict(),
            "captured_at": item.captured_at.isoformat(), "source_floor": item.source_floor,
            "storage_incarnation": item.storage_incarnation, "history_epoch": item.history_epoch,
            "ref": item.ref._asdict() if item.ref is not None else None,
        }} for item in tuple(self._timeline_outgoing_inputs)]

    def _timeline_observe_message(self, ref: NativeMessageRef, *, role: str) -> None:
        """Retain one confirmed root identity on its actual logical interval."""
        if not ref.native_id or ref.kind == "unresolved" or not self.completion_controller.is_open:
            return
        turn_id = self.completion_controller.snapshot().turn_id
        refs = self._timeline_message_refs.setdefault(turn_id, [])
        if ref not in refs:
            refs.append(ref)
        if role == "user" and self.completion_controller.snapshot().first_ref == ref:
            if self._timeline_start_refs.get(turn_id) is None:
                self._timeline_start_refs[turn_id] = ref

    def _timeline_reserve_input(self, token: str, ref: NativeMessageRef) -> None:
        """Reserve the exact outgoing identity; source indexing alone confirms its text."""
        self._timeline_input_refs[token] = ref
        self._timeline_outgoing_inputs = deque(
            (item._replace(ref=ref) if item.token == token else item for item in self._timeline_outgoing_inputs),
            maxlen=12,
        )
        self._timeline_bind_inputs()

    def _timeline_bind_inputs(self) -> None:
        for token, ref in tuple(self._timeline_input_refs.items()):
            item = self._completion_inputs.get(token)
            if item is None or item.turn_id is None or item.status == "rejected":
                continue
            refs = self._timeline_message_refs.setdefault(item.turn_id, [])
            if ref not in refs:
                refs.append(ref)
            self._timeline_start_refs.setdefault(item.turn_id, ref)

    def _timeline_origins_for_refs(self, refs: list) -> list:
        """Copy sending origins for exact input identities, never for adjacent messages."""
        wanted = [ref._asdict() if isinstance(ref, NativeMessageRef) else ref for ref in refs]
        result = []
        for token, ref in tuple(self._timeline_input_refs.items()):
            origin = self._timeline_input_origins.get(token)
            item = self._completion_inputs.get(token)
            if origin is None or item is None or item.status == "rejected" or ref._asdict() not in wanted:
                continue
            opening = self._completion_openings.get(item.turn_id)
            result.append({"ref": ref._asdict(), "origin": origin._asdict(),
                           "source_floor": item.admission_cursor,
                           "storage_incarnation": opening[2] if opening else self._completion_storage_incarnation,
                           "history_epoch": opening[3] if opening else self._completion_history_epoch})
        return result

    def _timeline_refs_for_turn(self, snapshot: CompletionSnapshot, *, start: bool = False) -> list:
        """Copy the selected interval before writer admission can yield."""
        if start:
            ref = self._timeline_start_refs.get(snapshot.turn_id)
            return [ref._asdict()] if ref else []
        refs = dict.fromkeys(self._timeline_message_refs.get(snapshot.turn_id, ()))
        return [ref._asdict() for ref in refs if ref.native_id and ref.kind != "unresolved"]

    def _timeline_process_refs(self, state: AgentState) -> list:
        snapshot = self.completion_controller.snapshot()
        if snapshot.ordinal and (self.completion_controller.is_open or state != AgentState.ASSISTANT_TURN):
            return self._timeline_refs_for_turn(snapshot, start=state == AgentState.ASSISTANT_TURN)
        if state == AgentState.ASSISTANT_TURN:
            for token, ref in tuple(self._timeline_input_refs.items()):
                item = self._completion_inputs.get(token)
                if item is not None and item.turn_id is None and item.status != "rejected":
                    return [ref._asdict()]
        return []

    def _timeline_forget_turn(self, turn_id: str) -> None:
        self._timeline_message_refs.pop(turn_id, None)
        self._timeline_start_refs.pop(turn_id, None)
        for token in tuple(self._timeline_input_refs):
            item = self._completion_inputs.get(token)
            if item is not None and item.turn_id == turn_id:
                self._timeline_input_refs.pop(token, None)
                self._timeline_input_origins.pop(token, None)

    def _turn_trigger_note_delivery(
        self, token: str, text: str, *, shell_notice: bool = False, attachment_count: int = 0,
        source_ref: dict | None = None,
    ) -> None:
        """Note a TwiCC delivery as a pending turn cause (spec 2026-11-27-timeline-turn-triggers §6, class A).

        Sync: providers call it right after the token is set, before any await. An ordinary delivery is a
        cause without a source: it stands for the user message and blocks any trigger of its turn.
        """
        source = classify_delivery(text, shell_notice=shell_notice, attachment_count=attachment_count)
        if source is None:
            cause = TriggerCause(None, key=token)
        else:
            attachments_only = source == TriggerSource.ATTACHMENTS_ONLY
            origin = None
            if source in (TriggerSource.ATTACHMENTS_ONLY, TriggerSource.ERROR_RESUME):
                origin = (self._timeline_input_origins.get(token) or capture_origin())._asdict()
            cause = TriggerCause(
                source, text=None if attachments_only else delivered_trigger_text(text),
                attachment_count=attachment_count if attachments_only else None,
                source_ref=source_ref, origin=origin, key=token,
            )
        self._turn_triggers.note_delivery(token, cause)

    @staticmethod
    def _turn_trigger_delivery_text_and_count(
        text: str, content: AttachmentContent | None, images: list[dict] | None, documents: list[dict] | None,
    ) -> tuple[str, int]:
        """The text and attachment count of a delivery, as ``_turn_trigger_note_delivery`` takes them."""
        if content is not None:
            return content.user_text, len(content.manifest.entries)
        return text, len(images or ()) + len(documents or ())

    def _turn_trigger_forget_delivery(self, token: str) -> None:
        """Drop a rejected delivery from the pending turn causes (spec §6, class A)."""
        self._turn_triggers.forget_delivery(token)

    def _turn_trigger_register(self, cause: TriggerCause | None) -> None:
        """Expect the prompt line of a new pending ``cron`` / ``wakeup`` announcement (spec §6, "Writing").

        A repeated ``started`` of a fire already decided (a standalone entry, a chosen trigger, an armed line) is
        ignored and leaves no pending cause: one fire, one entry.
        """
        if cause is None or not cause.line_uuid:
            return
        from twicc.core.services.timeline_triggers import LINE_EXPECTATIONS

        line_uuid = cause.line_uuid
        if (line_uuid in self._turn_trigger_standalone
                or any(chosen.line_uuid == line_uuid for chosen in tuple(self._turn_trigger_chosen.values()))
                or LINE_EXPECTATIONS.is_armed(self.session_id, line_uuid)):
            self._turn_triggers.forget_pending(cause.key)
            return
        LINE_EXPECTATIONS.expect(self.session_id, cause.line_uuid)
        self._turn_trigger_expected.add(cause.line_uuid)

    def _turn_trigger_discard(self, line_uuids: Iterable[str | None]) -> None:
        """End the given expectations of this agent (a uuid the slice already ended is a no-op)."""
        uuids = [line_uuid for line_uuid in line_uuids if line_uuid]
        if not uuids:
            return
        from twicc.core.services.timeline_triggers import LINE_EXPECTATIONS

        LINE_EXPECTATIONS.discard_many(self.session_id, uuids)
        self._turn_trigger_expected.difference_update(uuids)
        for line_uuid in uuids:
            self._turn_trigger_standalone.pop(line_uuid, None)

    def _turn_trigger_arm_standalone(self, cause: TriggerCause, turn_id: str) -> None:
        """Arm a ``cron`` / ``wakeup`` fire that opened no turn as its own entry in ``turn_id`` (spec §6).

        Sync, on the event loop, at the root activity that decided it. The entry is dated now, strictly after
        the ``turn.started`` of the current turn, with that turn's opening scope. The slice writes it once it
        holds the line's text.
        """
        from django.utils import timezone

        from twicc.core.services.timeline_triggers import LINE_EXPECTATIONS, TriggerWrite

        occurred_at = timezone.now()
        opening = self._completion_openings.get(turn_id)
        if opening is not None:
            # Never at or before the turn's ``turn.started``: the slice can commit the entry first.
            occurred_at = max(occurred_at, opening[0] + timedelta(microseconds=1))
            incarnation, epoch = opening[2], opening[3]
        else:
            incarnation, epoch = self._completion_storage_incarnation, self._completion_history_epoch
        write = TriggerWrite(
            session_id=self.session_id, project_id=self.project_id, provider=self.provider.value,
            occurred_at=occurred_at, cause=cause, storage_incarnation=incarnation, history_epoch=epoch,
        )
        if LINE_EXPECTATIONS.arm(self.session_id, cause.line_uuid, write):
            self._turn_trigger_standalone[cause.line_uuid] = turn_id
            self._turn_trigger_expected.add(cause.line_uuid)

    def _turn_trigger_root_activity(self, previous: CompletionSnapshot, snapshot: CompletionSnapshot) -> None:
        """Choose the trigger of an opened turn and drop the other pending causes (spec §6, "Pending causes").

        A dropped ``cron`` / ``wakeup`` fire (merged into the open turn, or losing at the opening) becomes a
        standalone entry of the current turn. Sync, before any await: the choice must be stored before the
        opening snapshot is queued.
        """
        opened = snapshot.turn_id != previous.turn_id
        outcome = self._turn_triggers.on_root_activity(opened=opened)
        standalone = [cause for cause in outcome.dropped
                      if cause.source in (TriggerSource.CRON, TriggerSource.WAKEUP) and cause.line_uuid]
        self._turn_trigger_discard(cause.line_uuid for cause in outcome.dropped if cause not in standalone)
        for cause in standalone:
            self._turn_trigger_arm_standalone(cause, snapshot.turn_id)
        if not opened:
            return
        # An opening ends every expectation of an earlier turn, armed or not. Kept: the new trigger's line, the
        # line of a chosen cause whose opening has not committed yet (its publication still needs the text;
        # its on-commit cleanup, the slice or a later opening ends it), the standalone lines armed in this new
        # turn, and every line both armed and met (its text is in memory: the next slice of the session writes
        # it and ends it at its commit). An unmet line of an earlier turn ends here, standalone or trigger: its
        # line was written long before, so the slices of the session stop paying for it.
        keep = {cause.line_uuid for cause in tuple(self._turn_trigger_chosen.values())}
        keep.update(line_uuid for line_uuid, turn_id in self._turn_trigger_standalone.items()
                    if turn_id == snapshot.turn_id)
        if self._turn_trigger_expected:
            from twicc.core.services.timeline_triggers import LINE_EXPECTATIONS

            keep.update(line_uuid for line_uuid, _meeting in LINE_EXPECTATIONS.ready(self.session_id))
        if outcome.trigger is not None:
            keep.add(outcome.trigger.line_uuid)
        self._turn_trigger_discard(uuid for uuid in tuple(self._turn_trigger_expected) if uuid not in keep)
        if outcome.trigger is not None:
            self._turn_trigger_chosen[snapshot.turn_id] = outcome.trigger

    def _completion_activity(self, *, first_ref: NativeMessageRef | None = None) -> None:
        """Record actual root work before the provider yields control."""
        from django.utils import timezone

        if self.state == AgentState.DEAD or self._stop_requested:
            return
        self._completion_clear_shell_delivery()
        self._completion_cancel_pending_ending("root_activity")
        self._completion_enabled = True
        previous = self.completion_controller.snapshot()
        self.completion_controller.activity(asyncio.get_running_loop().time(), first_ref=first_ref)
        snapshot = self.completion_controller.snapshot()
        if snapshot.turn_id != previous.turn_id:
            self._completion_clear_tool_refs()
            # Publish only after root activity, but retain the triggering send's
            # time so the opening precedes its provider-written user message.
            opened_at = min((timezone.now(), *self._completion_input_times.values()))
            # Capture only observations made before work. Never infer the floor
            # from indexing that may have advanced during an awaited DB write.
            self._completion_openings[snapshot.turn_id] = (
                opened_at, self._completion_source_floor,
                self._completion_storage_incarnation, self._completion_history_epoch,
            )
        self._turn_trigger_root_activity(previous, snapshot)
        for token, (turn_id, cursor, status) in tuple(self._completion_inputs.items()):
            if turn_id is None and status != "rejected":
                self._completion_inputs[token] = CompletionInput(snapshot.turn_id, cursor, status)
                self._completion_input_times.pop(token, None)
        self._timeline_bind_inputs()
        self._timeline_start_refs.setdefault(snapshot.turn_id, None)
        if self.state != AgentState.ASSISTANT_TURN:
            self._set_state(AgentState.ASSISTANT_TURN)
        self._completion_refresh()

    def _completion_provider_ended(
        self, *, final_ref: NativeMessageRef | None = None, timeline_verified: bool = True,
    ) -> None:
        if final_ref is not None and timeline_verified:
            self._timeline_observe_message(final_ref, role="assistant")
        self.completion_controller.provider_ended(asyncio.get_running_loop().time(), final_ref=final_ref)
        self._completion_refresh()

    def _completion_holds_changed(self, holds: frozenset[str]) -> None:
        if holds:
            self._completion_cancel_pending_ending("holds")
        self.completion_controller.set_holds(holds, asyncio.get_running_loop().time())
        self._completion_refresh()

    def _completion_awaiting_changed(self, awaiting: bool) -> None:
        if awaiting:
            self._completion_cancel_pending_ending("awaiting_input")
        self.completion_controller.set_awaiting(awaiting, asyncio.get_running_loop().time())
        self._completion_refresh()

    def _completion_input_pending(self, token: str, *, staged: bool = False) -> None:
        from django.utils import timezone

        self._timeline_input_origins.setdefault(token, capture_origin())
        self._completion_before_input(token, self._timeline_input_origins[token])
        # Manager staging blocks confirmation before setup. Only actual provider
        # delivery associates the receipt with this agent's interval.
        if token not in self._completion_input_receipts:
            self._completion_input_receipts[token] = asyncio.get_running_loop().create_future()
        if self._completion_input_callback is not None:
            self._completion_input_callback(token, self._completion_input_receipts[token])
        if not staged and token not in self._completion_inputs:
            snapshot = self.completion_controller.snapshot()
            turn_id = snapshot.turn_id if self.completion_controller.is_open else None
            self._completion_inputs[token] = CompletionInput(turn_id, self._completion_source_floor, "pending")
            if turn_id is None:
                self._completion_input_times[token] = timezone.now()
        self.completion_controller.input_pending(token, asyncio.get_running_loop().time())
        self._completion_refresh()

    def _completion_input_settled(
        self, token: str, status: str, *, failure: SendDeliveryError | None = None,
    ) -> None:
        item = self._completion_inputs.get(token)
        if item is not None and item.status in ("accepted", "rejected") and status != item.status:
            return
        if status == "rejected":
            self._turn_trigger_forget_delivery(token)
            self._completion_input_times.pop(token, None)
            self._timeline_input_origins.pop(token, None)
            self._timeline_outgoing_inputs = deque(
                (item for item in self._timeline_outgoing_inputs if item.token != token), maxlen=12)
        receipt = self._completion_input_receipts.get(token)
        if status in ("rejected", "uncertain") and receipt is not None and not receipt.done():
            if failure is None:
                receipt.set_result(False)
            else:
                receipt.set_exception(failure)
                # Mark the exception as read: a receipt that nobody awaits must not log a warning.
                receipt.exception()
        if token in self._completion_inputs:
            turn_id, cursor, _ = self._completion_inputs[token]
            self._completion_inputs[token] = CompletionInput(turn_id, cursor, status)
            # A status change must persist even when root facts are unchanged.
            self._completion_last_queued = None
        self.completion_controller.input_settled(token, status, asyncio.get_running_loop().time())
        self._completion_refresh()

    async def wait_for_completion_input(self, token: str) -> CompletionInput | None:
        """Observe native acceptance only after its durable association commits."""
        receipt = self._completion_input_receipts.get(token)
        if receipt is None:
            return None
        return await asyncio.shield(receipt) or None

    def _completion_inputs_committed(self) -> None:
        for token, item in self._completion_durable_inputs.items():
            if item.status == "accepted":
                self._withdrawn_receipts.discard(token)
            receipt = self._completion_input_receipts.get(token)
            if receipt is not None and not receipt.done() and item.status == "accepted":
                receipt.set_result(item)

    def _completion_terminate(self, outcome: str) -> CompletionSnapshot | None:
        from django.utils import timezone

        self._completion_clear_shell_delivery()
        self._completion_clear_tool_refs()
        self._completion_cancel_pending_ending(outcome)
        # Take the category while the turn is still open: the note names the open turn.
        resume_blocked = self._completion_take_resume_blocked(outcome)
        stop_error = self._completion_take_stop_error(outcome)
        snapshot = self.completion_controller.terminate(outcome, asyncio.get_running_loop().time(),
                                                        stop_error=stop_error, resume_blocked=resume_blocked)
        self._cancel_completion_timer()
        if snapshot is not None:
            self._completion_boundary_times.setdefault(snapshot.turn_id, timezone.now())
            self._completion_refresh()
        return snapshot

    def _completion_open_turn_id(self) -> str | None:
        controller = getattr(self, "completion_controller", None)
        if controller is None or not controller.is_open:
            return None
        return controller.snapshot().turn_id

    def _completion_note_stop_error(self, category: str | None, *, replace: bool = True,
                                    resume_blocked: bool = False) -> None:
        """Bind a stop category to the open turn (spec 2026-11-21 error stops §5.3).

        The note names the turn: a later turn never reads it. No open turn: nothing to bind.
        ``replace=False`` keeps a note already bound to the same turn (the first, more precise cause wins).
        ``resume_blocked`` marks a spend or billing limit that only the user may resume (auto-resume
        design 2026-12-02 §4.4); it travels with the category.
        """
        turn_id = self._completion_open_turn_id()
        if turn_id is None:
            return
        note = getattr(self, "_completion_stop_error_note", None)
        if not replace and note is not None and note[0] == turn_id:
            return
        self._completion_stop_error_note = (turn_id, category)
        self._completion_resume_blocked_note = (turn_id, bool(resume_blocked))

    def _completion_take_resume_blocked(self, outcome: str) -> bool:
        """Clear the resume-block note and return it for a ``provider_error`` close of its own turn."""
        note = getattr(self, "_completion_resume_blocked_note", None)
        self._completion_resume_blocked_note = None
        if outcome != "provider_error" or note is None:
            return False
        return note[0] == self._completion_open_turn_id() and note[1]

    def _crash_stop_error(self, exit_status: int | None = None) -> str | None:
        """``crash`` for a death nobody asked for, else ``None`` (spec 2026-11-21 error stops §5.5).

        An external stop (backend stop flag, stop-signal or clean exit status, ``shutdown``) or a requested
        stop (stopping mark, deliberate or settings ``kill_reason``) is no crash. Callers that set their own
        failure ``kill_reason`` call this first.
        """
        if (backend_stop_requested() or is_external_exit_status(exit_status)
                or getattr(self, "_stop_requested", False)):
            return None
        kill_reason = getattr(self, "kill_reason", None)
        if kill_reason is not None and kill_reason not in _CRASH_KILL_REASONS:
            return None
        return CRASH

    def _completion_take_stop_error(self, outcome: str) -> str | None:
        """Clear the note and return the category of the closing turn (spec 2026-11-21 error stops §5.3, §5.5).

        Only a ``provider_error`` close of an open turn has one: the category noted for that turn, else the
        default crash classification. No open turn: nothing to close, so no classification.
        """
        note = getattr(self, "_completion_stop_error_note", None)
        self._completion_stop_error_note = None
        if outcome != "provider_error":
            return None
        turn_id = self._completion_open_turn_id()
        if turn_id is None:
            return None
        if note is not None and note[0] == turn_id:
            return note[1]
        return self._crash_stop_error()

    def _completion_before_input(self, token: str, origin: RequestOrigin) -> None:
        """Claim the old eligible turn before staging or assigning input ownership."""
        if token in self._completion_input_receipts:
            return
        context = self._completion_pending_ending
        if origin.actor == "user" and context is not None:
            self._completion_claim_ending(context, reason="user_input")
        elif context is not None:
            self._completion_cancel_pending_ending("input_pending")

    def _completion_claim_ending(self, context: EndingContext, *, reason: str) -> CompletionSnapshot | None:
        if self._completion_pending_ending is not context:
            return None
        if not self._completion_shells_are_current(context):
            self._completion_cancel_pending_ending("shells_changed")
            self.completion_controller.defer_due(context.candidate, asyncio.get_running_loop().time())
            self._completion_reconsider_if_settled()
            return None
        snapshot = self.completion_controller.claim_due(context.candidate, asyncio.get_running_loop().time())
        if snapshot is None:
            return None
        self._completion_ending_results[context.id] = EndingResolution("accepted", reason)
        self._completion_pending_publications[snapshot.turn_id] = snapshot
        self._completion_pending_ending = None
        self._completion_clear_shell_delivery()
        self._completion_clear_tool_refs()
        if self._completion_cancel_inference is not None:
            self._completion_cancel_inference(context.id)
        return snapshot

    def _completion_cancel_pending_ending(self, reason: str) -> None:
        context = self._completion_pending_ending
        if context is None:
            return
        self._completion_pending_ending = None
        self._completion_ending_results[context.id] = EndingResolution("canceled", reason)
        if self._completion_cancel_inference is not None:
            self._completion_cancel_inference(context.id)
        if self._completion_cancel_callback is not None:
            self._completion_own_task(self._completion_cancel_callback(self, context, reason))

    def _completion_next_shell_generation(self) -> int:
        self._completion_shell_serial += 1
        return self._completion_shell_serial

    def _completion_clear_tool_refs(self) -> None:
        self._completion_tool_refs.clear()
        self._completion_tool_context_incomplete = False

    def completion_shell_snapshot(self) -> tuple[dict, ...]:
        """Return complete live shell facts without notice eligibility filters."""
        state = self.shell_notice_state()
        shells = state.shells if state is not None else []
        return tuple({"key": shell.key, "owner": "root" if shell.owner == "main" else "subagent",
            "command": shell.command, "description": shell.description,
            "started_at": datetime.fromtimestamp(shell.started_at, tz=UTC).isoformat(), "start_line": None,
            "owner_ref": shell.owner_ref, "generation": shell.started_at, "output_path": shell.output_path,
            "tool_id": shell.tool_use_id} for shell in shells)

    def _completion_capture_ending_evidence(self, snapshot, occurred_at, input_context) -> dict:
        shells = self.completion_shell_snapshot()
        normative = ("key", "owner", "command", "description", "started_at", "start_line")
        return {
            "target": {"shells": [{key: shell[key] for key in normative} for shell in shells]},
            "shell_refs": [{key: shell[key] for key in ("key", "owner_ref", "started_at", "generation")}
                           for shell in shells],
            "shell_sources": list(shells),
            "captured_tool_refs": [ref._asdict() for ref in self._completion_tool_refs],
            "tool_context_incomplete": self._completion_tool_context_incomplete,
            "previous_messages": [], "tool_evidence": [],
        }

    def _completion_shells_are_current(self, context: EndingContext) -> bool:
        if not self.completion_delivery_settled():
            return False
        evidence = self._completion_capture_ending_evidence(context.snapshot, context.occurred_at, ())
        return (evidence.get("shell_refs", []) == context.payload["shell_refs"]
                and evidence["target"] == context.payload["target"])

    def _completion_enrich_ending_evidence_admitted(self, context: EndingContext) -> EndingContext:
        """Enrich once on the admitted thread, using only frozen exact references."""
        if context.payload.get("evidence_captured"):
            return context
        if context.payload.get("tool_context_incomplete"):
            context.payload["evidence_captured"] = True
            return context
        from twicc.core.models import Session
        from twicc.core.content_storage.codec import ContentIntegrityError
        from twicc.core.services.timeline_messages import capture_ending_context

        session = Session.objects.filter(pk=self.session_id, provider=context.scope.provider).first()
        if (session is not None
                and context.scope.storage_incarnation in (None, session.storage_incarnation)
                and context.scope.history_epoch in (None, session.history_epoch)):
            try:
                evidence = capture_ending_context(session,
                    refs=[NativeMessageRef(**ref) for ref in context.payload["message_refs"]],
                    floor=context.payload["source_floor"], occurred_at=context.occurred_at,
                    input_origins=context.payload["input_context"],
                    tool_refs=[NativeMessageRef(**ref) for ref in context.payload.get("captured_tool_refs", [])])
            except ContentIntegrityError:
                logger.warning("Completion context unavailable for session %s", self.session_id, exc_info=True)
            else:
                if evidence is None:
                    return context
                context.payload.update(evidence)
        context.payload["evidence_captured"] = True
        return context

    def _completion_delivery_now(self) -> float:
        return asyncio.get_running_loop().time()

    def _completion_root_delivery_idle(self) -> bool:
        return True

    def completion_delivery_settled(self) -> bool:
        now = self._completion_delivery_now()
        self._completion_delivery_waits = {key: deadline for key, deadline in self._completion_delivery_waits.items()
                                           if deadline > now}
        self._completion_delivery_deadline = min(self._completion_delivery_waits.values(), default=None)
        return not self._completion_delivery_waits and self._completion_root_delivery_idle()

    def _completion_clear_shell_delivery(self) -> None:
        self._completion_blocking_shells = ()
        if self._completion_shell_hold_shown:
            # Root activity, a claim or the turn end: the hold is over. One
            # place for every provider path that reopens or closes the turn.
            self._completion_shell_hold_shown = False
            self._spawn(self._withdraw_shell_hold_label(), name=f"shell-hold-label-{self.session_id}")
        self._completion_delivery_waits.clear()
        self._completion_delivery_seen.clear()
        self._completion_delivery_deadline = None
        if self._completion_delivery_timer is not None:
            self._completion_delivery_timer.cancel()
            self._completion_delivery_timer = None

    def _completion_ending_rejected(self, context: EndingContext) -> None:
        """Retain only shell generations, never the rejected ending's boundary."""
        self._completion_blocking_shells = tuple(dict(ref) for ref in context.payload["shell_refs"])
        self.completion_controller.defer_due(context.candidate, self._completion_delivery_now())
        if self._completion_pending_ending is context:
            self._completion_pending_ending = None

    def _completion_shell_hold_count(self) -> int:
        """Shells a rejected ending waits for while its turn stays open, else 0.

        Root activity, the turn end and a claimed ending empty the retained
        shells, so the count never outlives the hold it explains.
        """
        return len(self._completion_blocking_shells) if self.completion_controller.is_open else 0

    async def _completion_announce_shell_hold(self) -> None:
        """Show why a rejected ending keeps the turn open, instead of a bare "thinking".

        Called by the manager after a NO verdict, outside the DB write lock.
        A no-op when root activity already took the hold back.
        """
        if self._completion_shell_hold_count() == 0:
            return
        self._completion_shell_hold_shown = True
        await self._show_shell_hold_label()

    async def _show_shell_hold_label(self) -> None:
        """Broadcast the status label of a shell hold. Providers override it."""

    async def _withdraw_shell_hold_label(self) -> None:
        """Replace the shell hold label with the current status. Providers override it."""

    def _completion_note_shell_delivery(self, key: str, phase: str) -> None:
        """Consume provider delivery evidence before forgetting a shell identity."""
        if not self.completion_controller.is_open:
            return
        context = self._completion_pending_ending
        refs = context.payload["shell_refs"] if context is not None else self._completion_blocking_shells
        ref = next((ref for ref in refs if ref["key"] == key), None)
        if ref is None:
            return
        identity = (key, ref["generation"])
        if phase == "terminal":
            live = next((shell for shell in self.completion_shell_snapshot() if shell["key"] == key), None)
            if live is not None and live["generation"] != ref["generation"]:
                return
            if identity in self._completion_delivery_seen:
                return
            self._completion_delivery_seen.add(identity)
            self._completion_delivery_waits.setdefault(identity, self._completion_delivery_now() + 45)
            if context is not None:
                self._completion_blocking_shells = tuple(dict(ref) for ref in refs)
                self._completion_cancel_pending_ending("shells_changed")
                self.completion_controller.defer_due(context.candidate, self._completion_delivery_now())
            self._completion_schedule_delivery_wait()
        elif phase == "settled":
            self._completion_delivery_waits.pop(identity, None)
            self._completion_reconsider_if_settled()

    def _completion_schedule_delivery_wait(self) -> None:
        if self._completion_delivery_timer is not None:
            self._completion_delivery_timer.cancel()
        self._completion_delivery_deadline = min(self._completion_delivery_waits.values(), default=None)
        if self._completion_delivery_deadline is not None:
            self._completion_delivery_timer = asyncio.get_running_loop().call_later(
                max(0, self._completion_delivery_deadline - self._completion_delivery_now()),
                self._completion_reconsider_if_settled)

    def _completion_reconsider_if_settled(self) -> None:
        """Providers opt in after proving that root delivery is idle."""

    def _completion_reconsider_after_delivery(self) -> None:
        if self.completion_delivery_settled():
            self.completion_controller.reconsider(asyncio.get_running_loop().time())
            self._completion_refresh()
        if self._completion_delivery_waits:
            self._completion_schedule_delivery_wait()

    def _completion_capture_ending(self, candidate: CompletionCandidate, input_context) -> EndingContext | None:
        from django.utils import timezone

        existing = self._completion_pending_ending
        if existing is not None and existing.candidate == candidate:
            return existing
        if (self.completion_controller.candidate() != candidate
                or asyncio.get_running_loop().time() < candidate.deadline):
            return None
        if not self.completion_delivery_settled():
            self.completion_controller.defer_due(candidate, asyncio.get_running_loop().time())
            return None
        snapshot = self.completion_controller.snapshot()
        observed = self._completion_candidate_time
        occurred_at = observed[1] if observed is not None and observed[0] == candidate else timezone.now()
        opening = self._completion_openings.get(snapshot.turn_id)
        floor, incarnation, epoch = opening[1:] if opening else (
            self._completion_source_floor, self._completion_storage_incarnation, self._completion_history_epoch)
        evidence = self._completion_capture_ending_evidence(snapshot, occurred_at, input_context)
        payload = {**evidence, "background_work": self.background_work_snapshot(), "candidate": candidate._asdict(),
            "awaiting_inference": True,
            "input_context": input_context, "boundary_refs": self._timeline_refs_for_turn(snapshot),
            "snapshot": {**{key: value for key, value in snapshot._asdict().items()
                            if key not in ("stop_error", "resume_blocked")},
                         "first_ref": snapshot.first_ref._asdict() if snapshot.first_ref else None,
                         "final_refs": [ref._asdict() for ref in snapshot.final_refs]},
            "run_id": snapshot.run_id, "turn_id": snapshot.turn_id, "source_floor": floor,
            "message_refs": [ref._asdict() for ref in snapshot.final_refs]}
        context = EndingContext(str(uuid4()), candidate, snapshot, occurred_at,
            SourceScope(self.provider.value, incarnation, epoch), orjson.loads(orjson.dumps(payload)))
        self._completion_pending_ending = context
        self._completion_endings[snapshot.turn_id] = context
        return context

    def _completion_own_task(self, coroutine: Coroutine) -> asyncio.Task:
        task = self._spawn(coroutine, name=f"completion-{self.session_id}")
        self._completion_tasks.add(task)

        def done(finished):
            self._completion_tasks.discard(finished)
            if not finished.cancelled() and finished.exception() is not None:
                logger.error("Completion publication failed for %s", self.session_id,
                                   exc_info=finished.exception())

        task.add_done_callback(done)
        return task

    def _cancel_completion_timer(self, *, preserve_admitted: bool = False) -> None:
        timer = self._completion_timer_task
        if (preserve_admitted and timer is not None and timer is self._completion_publication_task
                and timer is not asyncio.current_task()):
            # An admitted transaction owns this task until its writer drains.
            # A later candidate interrupt must not cancel an older publication.
            return
        self._completion_timer_task = None
        self._completion_timer_candidate = None
        self._completion_retry_deadline = None
        if timer is not None and timer is not asyncio.current_task():
            timer.cancel()

    def _completion_refresh(self) -> None:
        from django.utils import timezone

        snapshot = self.completion_controller.snapshot()
        candidate = self.completion_controller.candidate()
        # Observe the ending before an older publication can delay its timer.
        if candidate is None:
            self._completion_candidate_time = None
        elif self._completion_candidate_time is None or self._completion_candidate_time[0] != candidate:
            remaining = max(0.0, candidate.deadline - asyncio.get_running_loop().time())
            self._completion_candidate_time = (candidate, timezone.now() + timedelta(seconds=remaining))
        if (snapshot.ordinal and self._completion_persist_callback is not None
                and snapshot.turn_id not in self._completion_pending_publications
                and snapshot != self._completion_last_queued):
            self._completion_pending_snapshots[snapshot.turn_id] = snapshot
            self._completion_last_queued = snapshot
        if self._completion_pending_publications:
            self._completion_schedule_retry(0.0)
            return
        if self._completion_pending_snapshots and self._completion_persist_task is None:
            self._completion_persist_task = self._completion_own_task(self._completion_drain_snapshots())
        if candidate == self._completion_timer_candidate:
            return
        self._cancel_completion_timer(preserve_admitted=True)
        if candidate is not None:
            if self._completion_pending_ending is not None and self._completion_pending_ending.candidate == candidate:
                return
            self._completion_timer_candidate = candidate
            self._completion_timer_task = self._spawn(
                self._completion_wait(candidate), name=f"completion-timer-{self.session_id}",
            )

    def _completion_schedule_retry(self, delay: float = 1.0) -> None:
        """Keep a claimed closure owned until its transactional publication succeeds."""
        if (not self._completion_pending_publications or self._completion_retry_callback is None
                or self.state == AgentState.DEAD or self._stop_requested):
            return
        deadline = asyncio.get_running_loop().time() + delay
        if (self._completion_timer_task is not None and self._completion_retry_deadline is not None
                and self._completion_retry_deadline <= deadline):
            return
        self._cancel_completion_timer()
        self._completion_retry_deadline = deadline
        snapshot = next(iter(self._completion_pending_publications.values()))
        self._completion_timer_task = self._spawn(
            self._completion_retry_wait(snapshot, delay), name=f"completion-retry-{self.session_id}",
        )

    async def _completion_retry_wait(self, snapshot: CompletionSnapshot, delay: float) -> None:
        cancelled = False
        try:
            await asyncio.sleep(delay)
            await self._completion_retry_callback(self, snapshot)
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            if self._completion_timer_task is asyncio.current_task():
                self._completion_timer_task = None
                self._completion_retry_deadline = None
                if not cancelled:
                    if self._completion_pending_publications:
                        self._completion_schedule_retry()
                    else:
                        self._completion_refresh()

    async def _completion_drain_snapshots(self) -> None:
        """Keep one writer admission in flight and the latest snapshot per interval.

        Dict insertion order preserves closed intervals before later openings.
        Streaming bursts update facts immediately without queuing per-token tasks.
        """
        try:
            while self._completion_pending_snapshots:
                if self._completion_pending_publications:
                    break
                turn_id = next(iter(self._completion_pending_snapshots))
                snapshot = self._completion_pending_snapshots.pop(turn_id)
                await self._completion_persist_callback(self, snapshot)
        finally:
            self._completion_persist_task = None

    async def _completion_wait(self, candidate: CompletionCandidate) -> None:
        cancelled = False
        try:
            await asyncio.sleep(max(0.0, candidate.deadline - asyncio.get_running_loop().time()))
            if self._completion_confirm_callback is not None:
                await self._completion_confirm_callback(self, candidate)
            elif not self._completion_unconfirmed_warned:
                # Only the manager confirms a persistent ending (it publishes the journal).
                # Without its callback, the agent keeps ASSISTANT_TURN forever.
                self._completion_unconfirmed_warned = True
                logger.warning(
                    "Completion for %s cannot be confirmed: no confirmation callback is bound; "
                    "the agent stays in assistant_turn", self.session_id,
                )
        except asyncio.CancelledError:
            cancelled = True
            raise
        except Exception:
            logger.exception("Completion confirmation failed for %s", self.session_id)
        finally:
            if self._completion_timer_task is asyncio.current_task():
                self._completion_timer_task = None
                self._completion_timer_candidate = None
                self._completion_retry_deadline = None
                if not cancelled and self._completion_pending_publications:
                    self._completion_schedule_retry()

    async def _completion_interrupt_candidate(self) -> bool:
        """End a quiet candidate immediately, without an SDK control request."""
        if self.completion_controller.candidate() is None:
            return False
        self._completion_cancel_pending_ending("ended")
        snapshot = self.completion_controller.terminate("ended", asyncio.get_running_loop().time())
        self._cancel_completion_timer(preserve_admitted=True)
        if snapshot is None:
            return False
        if self._completion_end_callback is not None:
            return await self._completion_end_callback(self, snapshot)
        self._set_state(AgentState.USER_TURN)
        await self._notify_state_change()
        return True

    def _set_state(self, new_state: AgentState) -> bool:
        """Transition into ``new_state`` and trigger the DEAD-event side-effect.

        DEAD is terminal: once the agent is DEAD, any transition is refused and
        returns ``False``. A path that awaited across the death (a completion
        commit, a late stream event) would otherwise bring a dead agent back to
        USER_TURN or ASSISTANT_TURN, and its notification would run lifecycle
        writes after ``wait_for_dead`` returned.
        """
        if getattr(self, "state", None) == AgentState.DEAD:
            logger.debug(
                "State transition for session %s refused: dead -> %s",
                self.session_id, new_state.value,
            )
            return False
        if new_state == AgentState.DEAD:
            # Completion bookkeeping must not keep the agent alive: a failure
            # here is logged and the agent still reaches DEAD. Each step has its
            # own guard: a receipt failure does not skip the terminate.
            try:
                for token, receipt in self._completion_input_receipts.items():
                    item = self._completion_inputs.get(token)
                    if not receipt.done() and (item is None or item[0] is None or item[2] != "accepted"):
                        receipt.set_result(False)
            except Exception:
                logger.exception("Completion receipts cleanup failed at the death of session %s", self.session_id)
            if self._completion_enabled:
                try:
                    self._completion_terminate("provider_error" if self.error else "ended")
                except Exception:
                    logger.exception("Completion terminate failed at the death of session %s", self.session_id)
        self._state_revision += 1
        old_state = self.state
        self.previous_state = old_state
        self.state = new_state
        self.state_changed_at = time.time()
        if new_state == AgentState.DEAD:
            self._dead_event.set()
        with provider_log_context(self.provider):
            logger.debug(
                "State transition for session %s: %s -> %s",
                self.session_id, old_state.value, new_state.value,
            )
        return True

    async def _notify_state_change(self) -> None:
        """Dispatch the registered state-change callback, swallowing failures.

        Wrapped in :func:`provider_log_context` so every log emitted by the
        callback chain (typically ``BaseAgentManager._on_state_change`` and
        its descendants) carries the provider tag — agent message loops may
        run in tasks that were not created via the orchestrator's
        ``_create_task`` helper (e.g. tasks reached from a WS consumer),
        so the tag must be (re-)posted here to cover the whole notify path.

        The DEAD callback runs once, from the notify task of the transition
        that owns the death (:meth:`_transition_to_dead`): ``wait_for_dead``
        covers that one only. Any other notification of a DEAD agent (a late
        stop, a pending request's cleanup, a completion commit) runs nothing.
        """
        if self._state_change_callback is None:
            return
        if getattr(self, "state", None) == AgentState.DEAD:
            if asyncio.current_task() is not self._dead_notify_task or self._dead_notified:
                return
            self._dead_notified = True
        with provider_log_context(self.provider):
            try:
                # Everything this callback chain starts or stops (cron restart, pending-settings
                # restart) is automatic: it runs under the system marker, so it neither reads the
                # origin of whoever triggered this transition (often a stale context) nor falls to the
                # default. Deferred writers inside the chain use an origin captured earlier.
                with system_marker():
                    if self.state == AgentState.DEAD and self._completion_tasks:
                        # _transition_to_dead shields this notify task. Drain
                        # journal work here, after DEAD is already observable.
                        await asyncio.gather(*tuple(self._completion_tasks))
                    await self._state_change_callback(self)
            except Exception as e:
                logger.error(
                    "Error in state change callback for session %s: %s",
                    self.session_id, e, exc_info=True,
                )

    # ------------------------------------------------------------------
    # Thread lane (docs/plans/2026-11-27-shared-thread-lanes-design.md, §4.2)
    # ------------------------------------------------------------------
    # Agents built with ``__new__`` (test stubs) have none of the lane
    # attributes: every method below reads them with a default, and such an
    # agent spawns plain tasks.

    def _spawn(self, coroutine: Coroutine[Any, Any, Any], *, name: str | None = None) -> asyncio.Task:
        """Run ``coroutine`` as an agent task, in the agent's lane.

        The task is kept in ``_lane_tasks`` until it ends: the lane never
        closes under a running agent task. After the close, the task runs in a
        new lane of the same name (``spawn_in_thread_lane``).
        """
        task = spawn_in_thread_lane(getattr(self, "_thread_lane", None), coroutine, name=name)
        lane_tasks = getattr(self, "_lane_tasks", None)
        if lane_tasks is not None:
            lane_tasks.add(task)
            task.add_done_callback(self._on_lane_task_done)
        return task

    def _on_lane_task_done(self, task: asyncio.Task) -> None:
        self._lane_tasks.discard(task)
        self._maybe_close_lane()

    def _request_lane_close(self) -> None:
        """Ask for the lane's close: it happens now, or when the last agent task ends. Idempotent."""
        self._lane_close_requested = True
        self._maybe_close_lane()

    def _maybe_close_lane(self) -> None:
        """Close the lane when its close was requested and no agent task is left. On the loop, no await."""
        lane = getattr(self, "_thread_lane", None)
        if lane is None or lane.closed:
            return
        if not getattr(self, "_lane_close_requested", False) or getattr(self, "_lane_tasks", None):
            return
        close_thread_lane(lane)

    def _sdk_debug_log_path(self) -> Path | None:
        """Provider hook: the session's SDK debug log file, if the provider writes one."""
        return None

    def _close_sdk_debug_log(self) -> None:
        log_path = self._sdk_debug_log_path()
        if log_path is not None:
            sdk_debug_log.close(log_path)

    async def _transition_to_dead(self) -> None:
        """Atomically transition into DEAD: set state, notify, then signal done.

        Callers must set the agent-side attributes that reflect the final
        state (``kill_reason``, ``error``, ``last_activity``, provider-specific
        events like ``_first_turn_done_event``) BEFORE invoking this helper —
        those must be visible to the state-change callback. The helper owns
        the three steps that must not be split: ``_set_state(DEAD)``, the
        awaited ``_notify_state_change``, and the
        ``_dead_callback_done_event`` signal that releases ``wait_for_dead``.

        Keeping these three steps in one helper is what closes the shutdown
        race exposed by the agent-lifecycle wiring: ``BaseAgentManager.shutdown``
        gathers ``wait_for_dead`` on every agent before returning, so
        ``stop_db_writer`` cannot fire while a DEAD callback's
        ``run_under_db_write_lock`` acquire is still queued. The same
        guarantee protects every non-shutdown caller that polls
        ``wait_for_dead`` (cron restart, settings-triggered restart).

        Cancellation safety: the notify runs on a separate task we
        shield-loop on. Without the shield, an outer cancel (e.g.
        ``BaseAgentManager.shutdown`` cancelling a pending
        ``interrupt_or_kill`` Task on timeout, or ``kill()`` cancelling the
        message loop that is mid-``_transition_to_dead``) would propagate
        through ``await self._notify_state_change()`` BEFORE the callback's
        ``run_under_db_write_lock`` acquire actually applies its DB writes —
        and the ``finally`` would still fire the done event, unblocking
        ``wait_for_dead`` while the writes were never queued. The shield-loop
        holds the done-event signal back until the notify task is genuinely
        finished; any outer cancellation we caught is re-raised once the
        callback has run to completion.

        An agent dies once. Several paths can reach the death at the same
        time (a manual stop, a settings-restart kill from a USER_TURN
        callback, a provider error): each checks DEAD, then awaits, then calls
        this helper. The first call owns the death. A later call does not set
        DEAD again and runs no second DEAD callback: that callback would start
        its lifecycle writes (``last_stopped_at``, the final title drain) after
        ``wait_for_dead`` returned, so after the DB writer could stop. It
        waits for the owner's callback instead (:meth:`_join_dead_transition`).
        """
        if self._dead_transition_started:
            await self._join_dead_transition()
            return
        # Drop any per-session context state this agent accumulated: the queued
        # injection it never consumed (died before composing its first user
        # message) and the reconciliation baseline. Generic across providers;
        # pure dict pops with no await, safe to run before the state-transition
        # dance below. See :mod:`twicc.context_injection`.
        # Then release the session's SDK debug log file (kept open while the
        # agent lives). Each step is best effort: its failure is logged and
        # the death goes on.
        for step in (lambda: clear_context(self.session_id), lambda: reset_baseline(self.session_id),
                     self._close_sdk_debug_log):
            try:
                step()
            except Exception:
                logger.exception("Death cleanup failed for session %s", self.session_id)
        # A failure that leaves the agent alive propagates: no owner exists
        # yet, so a later call retries the whole death.
        try:
            self._set_state(AgentState.DEAD)
        except Exception:
            if self.state != AgentState.DEAD:
                raise
            logger.exception("State transition to DEAD of session %s raised after the state changed",
                             self.session_id)
        captured_outer_cancel: asyncio.CancelledError | None = None
        current = asyncio.current_task()
        # Watermark of pending outer cancellations observed so far.
        # ``Task.cancelling()`` is sticky (only ``uncancel()`` decrements
        # it), so a level check ``cancelling() > 0`` would keep matching
        # forever once any outer cancel arrived — including for a later
        # inner self-cancel propagating through the shield. The
        # watermark lets us identify a NEW outer cancel (count went up)
        # vs the same one we already saw (count unchanged).
        cancelling_watermark = current.cancelling() if current is not None else 0
        # The point of no return: this call owns the death. No await separates
        # the claim from the ``try`` below, whose ``finally`` always sets the
        # done event, so a joiner can never wait for an owner that gave up.
        self._dead_transition_started = True
        try:
            notify_task = asyncio.create_task(
                self._notify_dead(),
                name=f"dead-notify-{self.session_id}",
            )
        except BaseException:
            # No await since the claim: no joiner exists yet. Give the death back.
            self._dead_transition_started = False
            raise
        try:
            while not notify_task.done():
                try:
                    await asyncio.shield(notify_task)
                except asyncio.CancelledError as exc:
                    # ``asyncio.shield`` raises ``CancelledError`` for two
                    # distinct sources:
                    #   * OUR task was cancelled (outer cancel).
                    #   * ``notify_task`` itself was cancelled (inner
                    #     self-cancel — e.g. someone called
                    #     ``notify_task.cancel()`` directly, or the
                    #     callback awaited an already-cancelled future).
                    # Discriminate via two complementary signals:
                    #   (a) ``cancelling()`` advanced past the watermark —
                    #       a new outer cancel was injected at this await.
                    #   (b) ``notify_task`` is still NOT done — the shield
                    #       only raises ``CancelledError`` while the inner
                    #       is alive when the source is an outer cancel.
                    #       Catches the pre-entry-pending edge: caller had
                    #       ``cancel()`` requested but no await had
                    #       consumed it yet, so ``cancelling()`` started
                    #       above zero and didn't move when the delivery
                    #       finally happened at our first shield await.
                    # Either signal classifies the catch as outer; we keep
                    # the FIRST outer cancel so multi-outer-cancel doesn't
                    # overwrite the original message/cause/traceback.
                    # Inner cancellations surface via the drain below as
                    # the authoritative ones.
                    is_outer = False
                    if current is not None:
                        latest = current.cancelling()
                        if latest > cancelling_watermark:
                            cancelling_watermark = latest
                            is_outer = True
                    if not is_outer and not notify_task.done():
                        is_outer = True
                    if is_outer and captured_outer_cancel is None:
                        captured_outer_cancel = exc
                    continue
                except Exception:
                    # Inner raised — ``notify_task.done()`` is True so the
                    # next iteration exits the loop. The drain block below
                    # surfaces the exception under the precedence rule.
                    pass
        finally:
            # ``notify_task.done()`` is now True — either via the while
            # loop or because an eager task factory (Python 3.12+) ran
            # the coro synchronously at ``create_task`` and the very
            # first check saw the task already done. Signal
            # ``wait_for_dead()`` only after the inner is genuinely
            # terminal.
            # The DEAD notification drained the completion tasks: end this
            # agent's expected trigger lines before a successor of the same
            # session can start (turn triggers spec §6, "Restart and loss").
            try:
                self._turn_trigger_discard(tuple(self._turn_trigger_expected))
            except Exception:
                logger.exception("Turn trigger cleanup failed for session %s", self.session_id)
            self._dead_callback_done_event.set()
            # The agent's real end: its lane closes once its last agent task ends.
            self._request_lane_close()
        # If we entered the helper with an outer cancel already pending
        # (``cancelling() > 0`` at entry) AND the eager task factory
        # short-circuited the shield-loop (``notify_task`` was done
        # before the first ``done()`` check), the pending outer cancel
        # was never delivered to an await — so neither the watermark
        # nor the ``notify_task.done()`` discriminator above could
        # capture it. Force a delivery via a zero-delay yield: asyncio
        # injects the pending ``CancelledError`` on the next await,
        # which is our ``sleep(0)``. Without this, the drain below
        # would propagate the inner cancellation (or return normally),
        # silently losing the outer cancel that should take precedence.
        if (
            captured_outer_cancel is None
            and current is not None
            and current.cancelling() > 0
        ):
            try:
                await asyncio.sleep(0)
            except asyncio.CancelledError as exc:
                captured_outer_cancel = exc
        # Drain ``notify_task``'s outcome. The shield-loop above exits as
        # soon as ``notify_task.done()`` is True, but two edge cases let
        # it exit without anyone reading the inner outcome:
        #   * Eager task factory (Python 3.12+): the coro may run to
        #     completion synchronously at ``create_task``, so the very
        #     first ``done()`` check passes and the loop body never
        #     awaits. Without this drain, both a synchronous exception
        #     AND a synchronous ``CancelledError`` from the inner would
        #     be silently swallowed.
        #   * Same-tick race: an outer cancel arriving on the same tick
        #     as inner completion exits the loop via ``done()`` without
        #     re-awaiting, missing the inner exception.
        # ``task.result()`` raises whatever the inner produced
        # (``CancelledError`` for a cancelled task, the actual exception
        # for a failed one) and returns the value otherwise; that's the
        # cleanest way to consume both kinds of outcome.
        # Precedence rule:
        #   * Outer cancellation always wins (the caller's tear-down
        #     contract is "this is being torn down"). Inner exceptions
        #     are logged for observability; an inner cancellation is
        #     suppressed silently (no signal in a redundant cancel).
        #   * Without an outer cancel, the inner result is propagated
        #     verbatim — including a synchronous ``CancelledError`` from
        #     the eager-task-factory path, which would otherwise be
        #     lost.
        try:
            notify_task.result()
        except asyncio.CancelledError:
            if captured_outer_cancel is None:
                # Inner cancelled with no outer cancel — propagate the
                # inner cancellation, preserving its message/cause via a
                # bare ``raise``.
                raise
            # Outer cancel takes precedence; inner cancel is redundant.
        except Exception as inner_exc:
            if captured_outer_cancel is not None:
                with provider_log_context(self.provider):
                    logger.error(
                        "DEAD callback for session %s raised while the "
                        "transition was being cancelled; suppressing inner: %s",
                        self.session_id, inner_exc, exc_info=inner_exc,
                    )
            else:
                raise
        if captured_outer_cancel is not None:
            raise captured_outer_cancel

    def _stop_owns_the_death(self) -> bool:
        """Whether a stop already owns this agent's death.

        The agent is DEAD, a stop request is in flight (``_stop_requested``),
        or a final reason is recorded (:data:`FINAL_STOP_REASONS`). A provider
        error that arrives then is no crash: its path stays quiet. It records
        no ``error`` and no stop-error note, so the DEAD broadcast and the
        completion outcome show the stop.
        """
        return self.state == AgentState.DEAD or self._stop_requested or self.kill_reason in FINAL_STOP_REASONS

    def _note_kill_reason(self, reason: str) -> None:
        """Record why the agent stops, unless a final stop already owns the death.

        Every stop path and error path of the agent records its reason through
        here. Several of them can overlap (a manual stop, a settings-restart
        kill, a shutdown, an error). The first final reason (a deliberate stop
        or ``shutdown``, :data:`FINAL_STOP_REASONS`) wins: the DEAD callback
        reads ``kill_reason`` late, and a later ``apply-settings`` or
        ``error`` would let the session restart after a user's stop.
        """
        if self.kill_reason in FINAL_STOP_REASONS:
            return
        self.kill_reason = reason

    async def _notify_dead(self) -> None:
        """The DEAD notification of the death's owner: the only one that runs the DEAD callback.

        The task marks itself before it notifies, so the mark holds even when an
        eager task factory runs this coroutine inside ``create_task``.
        """
        self._dead_notify_task = asyncio.current_task()
        await self._notify_state_change()
        # The callback can start journal work (a publication that held the
        # publication lock refreshes the completion facts): drain it too, so
        # no persist task of this agent outlives ``wait_for_dead``.
        while pending := [task for task in self._completion_tasks if not task.done()]:
            await asyncio.gather(*pending, return_exceptions=True)

    async def _join_dead_transition(self) -> None:
        """Wait for the DEAD callback of the transition that owns the death.

        A call from inside that callback (a stop that the callback itself
        triggers) returns at once: waiting there would deadlock. The wait is
        not shielded: a cancelled caller stops waiting, the owner goes on.
        """
        if asyncio.current_task() is self._dead_notify_task:
            return
        await self._dead_callback_done_event.wait()

    async def wait_for_dead(self, timeout: float = 30.0) -> bool:
        """Wait until the agent is fully torn down: DEAD state AND callback done.

        Returns ``True`` when both events fire within ``timeout``, ``False``
        on timeout. ``timeout`` covers the whole wait, not each stage. The
        two-stage wait is what makes the manager shutdown safe against the
        DB writer being stopped before a DEAD callback's lock-protected
        writes commit; see :meth:`_transition_to_dead` for the rationale.
        """
        deadline = asyncio.get_event_loop().time() + timeout
        try:
            await asyncio.wait_for(self._dead_event.wait(), timeout)
        except TimeoutError:
            return False
        remaining = max(0.0, deadline - asyncio.get_event_loop().time())
        try:
            await asyncio.wait_for(
                self._dead_callback_done_event.wait(), remaining,
            )
            return True
        except TimeoutError:
            return False

    # ------------------------------------------------------------------
    # Pending requests (shared by every provider)
    # ------------------------------------------------------------------

    @property
    def pending_requests(self) -> tuple[PendingRequest, ...]:
        """Active pending requests waiting for user response, oldest first."""
        return tuple(
            sorted(self._pending_requests.values(), key=lambda r: r.created_at)
        )

    async def _await_pending_request(self, request: PendingRequest) -> Any:
        """Register an unarmed pending request, broadcast, wait for resolution, return raw response.

        Provider subclasses construct the ``PendingRequest`` (which knows the
        provider-specific ``tool_name`` / ``tool_input`` / suggestions) and
        delegate the bookkeeping here. The Future's ``set_result`` is invoked
        by ``resolve_pending_request`` when the WS layer routes a user decision
        back, or via ``_cancel_all_pending_futures`` on kill.

        The request waits for the human with no deadline. An armable request,
        whose action and delay follow the user's setting, goes through
        ``_await_armable_request`` instead.

        The return type is ``Any`` because each provider's wire decision is its
        own type — the caller in the subclass casts.
        """
        try:
            return await self._wait_for_pending_request(request, None)
        finally:
            # This path does not report how the wait ended: drop the record, if any.
            self._pending_resolutions.pop(request.request_id, None)

    async def _await_armable_request(
        self,
        request: PendingRequest,
        values: ArmableValues,
        *,
        for_display: Callable[[PendingRequest], PendingRequest] | None = None,
    ) -> ArmedOutcome:
        """Wait for an armable request with the action and the delay of the user's setting.

        Design: ``docs/plans/2026-11-23-approval-timeout-setting-spec.md`` (§4, §4.1, §5.1).
        The setting is read once, at arrival: a later change leaves this request as armed.

        - A stop runs (rule 3): resolve at once with ``values.deny``, nothing registered.
        - ``wait``: register unarmed, no deadline.
        - ``deny`` / ``approve``: the action is ``deny`` when an interrupt covers the
          request (rule 1) or the approve block holds (rule 1b), whatever the setting.
          - Delay ``0`` (added after that spec, described here): resolve at once with
            that action, nothing registered. So no pending request, no state
            broadcast, no notification and no timeline event ever shows the request.
          - Else: arm with ``created_at + seconds``.

        ``for_display`` completes the request with what only a shown request needs
        (Claude's permission suggestions). It runs only before a registration, so an
        answer at once pays nothing for it. It must not await.

        Everything up to the registration runs without an ``await``, so a caller that
        checks a condition right before this call cannot race an interrupt.

        Returns the response and how the wait ended (``AutoResolution``).
        """
        timeout = read_approval_timeout()
        if self._approvals_stop_requested:
            with provider_log_context(self.provider):
                logger.info(
                    "[session %s] Denying %s request %s at once: the session is stopping",
                    self.session_id, request.tool_name, request.request_id,
                )
            return ArmedOutcome(values.deny, AutoResolution.RELEASED)
        armed_values: ArmableValues | None = None
        if timeout.action != "wait":
            covered = self._interrupt_requested_at is not None and values.origin_at <= self._interrupt_requested_at
            action = "deny" if covered or self._approve_blocked or timeout.action == "deny" else "approve"
            if timeout.immediate:
                # The only trace of this decision outside the conversation: it names
                # the interrupt rule that turned the setting's approve into a deny.
                if action == "approve":
                    decision = "Approving"
                elif timeout.action == "deny":
                    decision = "Denying"
                elif covered:
                    decision = "Denying (an interrupt came after the creation of the request)"
                else:
                    decision = "Denying (an interrupt forbids the approval until the next message)"
                with provider_log_context(self.provider):
                    logger.info(
                        "[session %s] %s %s request %s%s at once: the approval delay is 0",
                        self.session_id, decision, request.tool_name, request.request_id,
                        f" ({values.action_ref})" if values.action_ref else "",
                    )
                if action == "approve":
                    return ArmedOutcome(values.approve, AutoResolution.IMMEDIATE_APPROVE)
                return ArmedOutcome(values.immediate_deny, AutoResolution.IMMEDIATE_DENY)
            request = replace(
                request,
                auto_deny_at=request.created_at + timeout.seconds,
                auto_action=action,
                auto_deny_delay=timeout.seconds,
            )
            armed_values = values
        if for_display is not None:
            request = for_display(request)
        try:
            response = await self._wait_for_pending_request(request, armed_values)
            # Read after the Future resolved: the timer or a release recorded it first.
            resolution = self._pending_resolutions.pop(request.request_id, AutoResolution.ANSWERED)
            return ArmedOutcome(response, resolution)
        finally:
            # Also on a cancellation (kill / interrupt), so no entry leaks.
            self._pending_resolutions.pop(request.request_id, None)

    async def _wait_for_pending_request(self, request: PendingRequest, values: ArmableValues | None) -> Any:
        """Shared body: register ``request``, broadcast, wait for its Future, clean up.

        ``values`` starts the timer of an armed request (``request.auto_deny_at`` set);
        ``None`` leaves it unarmed. Never touches ``_pending_resolutions``: each caller
        reads or drops it in its own ``finally``.
        """
        from twicc.providers.question_answers import is_recorded_question

        self._pending_requests[request.request_id] = request
        # A question stays open until a resolution captures its record (``_capture_question_answer``)
        # or a drain turns it into ``interrupted``. The ``finally`` below leaves it to them.
        if is_recorded_question(request):
            self._open_questions[request.request_id] = request
        self._completion_awaiting_changed(True)
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending_futures[request.request_id] = future

        # Tell the frontend a new pending request is in flight.
        await self._notify_state_change()

        try:
            # Started inside the ``try`` so that its ``finally`` always cancels
            # the scheduled check, whatever ends the wait.
            if values is not None:
                self._check_auto_deny(request, future, values)
            return await future
        finally:
            # Stop the auto-deny checks whatever ended the wait: an answer,
            # the auto-deny itself, or a cancellation (kill / interrupt).
            timer = self._auto_deny_timers.pop(request.request_id, None)
            if timer is not None:
                timer.cancel()
            # Drop the entry whether we resolved or were cancelled.
            self._pending_requests.pop(request.request_id, None)
            self._completion_awaiting_changed(bool(self._pending_requests))
            self._pending_futures.pop(request.request_id, None)
            # The agent stops being blocked on the user the instant the LAST
            # pending request clears (parallel approvals resolve independently,
            # so only the final one marks "work resumes"). Stamp that instant
            # so the ASSISTANT_TURN inactivity baseline can exclude the
            # user-wait — without it, a request validated after a long absence
            # is already over budget on the very next monitor tick, before the
            # resumed agent emits anything. See
            # ``BaseAgentManager._state_based_timeout``.
            if not self._pending_requests:
                self.last_pending_resolved_at = time.time()
            # On a DEAD agent (``interrupt_or_kill`` cancelled this future),
            # ``_notify_state_change`` runs nothing: the DEAD broadcast already
            # announced the final state.
            await self._notify_state_change()

    def _check_auto_deny(
        self, request: PendingRequest, future: asyncio.Future[Any], values: ArmableValues,
    ) -> None:
        """Resolve ``request`` once its wall-clock deadline has passed, else check again later.

        The deadline is wall-clock (``time.time()``), the value the frontend
        counts down. ``loop.call_later`` runs on the monotonic clock, which does
        not advance during a machine suspend, so one long delay could fire long
        after the deadline: the check re-runs at most
        ``AUTO_DENY_CHECK_INTERVAL_SECONDS`` apart instead. A Future already
        done (answered, cancelled, released) ends the checks without touching it.

        At the deadline the action is the one of the CURRENT entry: an interrupt
        can have downgraded ``approve`` to ``deny`` (``mark_interrupt_requested``).
        Without a current entry, nothing proves that no interrupt downgraded the
        action: the check falls back to ``deny``, never to the action of the
        request as first registered. Only a deny marks the request as
        auto-denied for the timeline.
        """
        self._auto_deny_timers.pop(request.request_id, None)
        if future.done():
            return
        live_entry = self._pending_requests.get(request.request_id)
        entry = live_entry if live_entry is not None else replace(request, auto_action="deny")
        remaining = entry.auto_deny_at - time.time()
        if remaining <= 0:
            if entry.auto_action == "approve":
                with provider_log_context(self.provider):
                    logger.info(
                        "[session %s] Auto-approving unanswered %s request %s",
                        self.session_id, entry.tool_name, entry.request_id,
                    )
                self._pending_resolutions[entry.request_id] = AutoResolution.TIMER_APPROVE
                future.set_result(values.approve)
                return
            with provider_log_context(self.provider):
                logger.info(
                    "[session %s] Auto-denying unanswered %s request %s",
                    self.session_id, entry.tool_name, entry.request_id,
                )
            self._pending_resolutions[entry.request_id] = AutoResolution.TIMER_DENY
            self.auto_denied_request_ids.add(entry.request_id)
            self.last_auto_deny_delay = entry.auto_deny_delay
            future.set_result(values.deny)
            return
        self._auto_deny_timers[request.request_id] = asyncio.get_running_loop().call_later(
            min(AUTO_DENY_CHECK_INTERVAL_SECONDS, remaining),
            self._check_auto_deny, request, future, values,
        )

    def _release_pending_request(self, request_id: str, response: Any) -> bool:
        """Resolve the pending request ``request_id`` now, as TwiCC, with ``response``.

        For the interrupt and stop rules (spec 2026-11-23, section 4.1): the wait
        ends like an interrupt or a kill ends it, so the request is not marked
        as auto-denied. Returns ``False`` when the request is unknown or already done.
        """
        future = self._pending_futures.get(request_id)
        if future is None or future.done():
            return False
        self._pending_resolutions[request_id] = AutoResolution.RELEASED
        future.set_result(response)
        return True

    def mark_interrupt_requested(self, *, stop: bool) -> bool:
        """Record that an interrupt (or, with ``stop``, a stop) of the session is requested.

        Spec 2026-11-23, section 4.1. Sync, so a caller that must not wait (hard
        kill) can use it and broadcast later. It counts even when the interrupt
        then fails: denying is the safe side.

        - Every request created before now is covered: never auto-approved (rule 1).
        - Every request armed later gets ``deny`` until the next external input (rule 1b).
        - ``stop``: every armable request that arrives later is denied at once (rule 3).

        Downgrades each pending ``approve`` entry to ``deny``. Returns ``True``
        when an entry changed, so the caller knows the process state must be broadcast.
        """
        self._interrupt_requested_at = time.time()
        self._approve_blocked = True
        if stop:
            self._approvals_stop_requested = True
        changed = False
        for request_id, pending in list(self._pending_requests.items()):
            if pending.auto_action == "approve":
                self._pending_requests[request_id] = replace(pending, auto_action="deny")
                changed = True
        return changed

    async def note_interrupt_requested(self, *, stop: bool) -> None:
        """``mark_interrupt_requested``, then broadcast when a pending request changed its action."""
        if self.mark_interrupt_requested(stop=stop):
            # On a DEAD agent, ``_notify_state_change`` runs nothing.
            await self._notify_state_change()

    def clear_approve_block(self) -> None:
        """Allow auto-approve again for the requests armed from now on (rule 1b)."""
        self._approve_blocked = False

    def _cancel_all_pending_futures(self) -> None:
        """Cancel every in-flight pending Future.

        Used by provider ``interrupt_or_kill`` paths to unwind awaiters cleanly.
        The awaiter's ``finally`` clause does the dict cleanup; we just signal
        the cancellation here. Safe to call multiple times.
        """
        for future in self._pending_futures.values():
            if not future.done():
                future.cancel()

    def resolve_pending_request(
        self, request_id: str, response: Any, *, answer_record: dict | None = None,
    ) -> bool:
        """Resolve a specific pending request with the user's response.

        Called by the manager when a WebSocket response arrives from the
        frontend. ``request_id`` disambiguates between concurrent pending
        requests on the same session (e.g. Claude's parallel Read + Glob).

        ``answer_record`` is the answer record of a question widget
        (``twicc.providers.question_answers``), kept for the timeline's
        ``awaiting_input.ended`` row; ``None`` writes no record.

        Returns ``True`` if the request was resolved, ``False`` if there was no
        matching in-flight Future (typically meaning the request was already
        resolved or the agent died in the meantime).
        """
        future = self._pending_futures.get(request_id)
        if future is None or future.done():
            with provider_log_context(self.provider):
                logger.warning(
                    "[session %s] resolve_pending_request: no in-flight Future "
                    "for request_id=%s (known=%s)",
                    self.session_id,
                    request_id,
                    list(self._pending_requests.keys()),
                )
            return False
        # Captured while the request is still in ``_pending_requests`` (the awaiter's ``finally``
        # pops it later): a worker-thread drain never sees it gone without its record.
        self._capture_question_answer(request_id, answer_record)
        future.set_result(response)
        return True

    def _capture_question_answer(self, request_id: str, answer_record: dict | None) -> None:
        """Close the question ``request_id`` and keep its record, if any, for the timeline.

        Called on a successful resolution only. A question resolved without a
        record (no exact data) is closed too: it is answered, not ``interrupted``.
        """
        self._open_questions.pop(request_id, None)
        if answer_record is not None:
            self._question_answer_records.append(answer_record)

    def drain_question_answer_records(self, *, at: str, final: bool = False) -> list[dict] | None:
        """Take the captured records, plus an ``interrupted`` record per question that ended unanswered.

        Called by the timeline hooks on a worker thread while the event loop can
        open or resolve questions, so it never iterates a live container: the
        records list is swapped, and the open questions are iterated over a copy.
        A question still in ``_pending_requests`` is still waiting and stays
        open, unless ``final`` (the process is dead: the awaiter's ``finally``
        may not have run yet). ``at`` is the ISO time of the ``interrupted``
        records. Returns ``None`` when there is nothing.
        """
        from twicc.providers.question_answers import interrupted_record

        records, self._question_answer_records = self._question_answer_records, []
        interrupted = []
        for request_id in list(self._open_questions):
            if not final and request_id in self._pending_requests:
                continue
            pending = self._open_questions.pop(request_id, None)
            if pending is not None:
                interrupted.append(interrupted_record(pending, at=at))
        return (records + interrupted) or None

    # ------------------------------------------------------------------
    # Process introspection
    # ------------------------------------------------------------------

    def get_pid(self) -> int | None:
        """Return the underlying subprocess PID if applicable.

        Subclasses backed by a subprocess override this. The default returns
        ``None`` so providers that don't run a subprocess (in-process SDKs)
        can leave it untouched.
        """
        return None

    def get_memory_rss(self) -> int | None:
        """Return RSS memory of the underlying subprocess if known."""
        try:
            pid = self.get_pid()
            if pid is None:
                return None
            return get_process_memory(pid)
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Snapshot
    # ------------------------------------------------------------------

    def get_info(self) -> AgentInfo:
        """Build an immutable snapshot of the current agent state.

        Subclasses can override this to populate ``active_tools`` and
        ``last_started_tool_id`` by calling ``super()`` and ``_replace``-ing
        the result. ``pending_requests`` is always populated here.
        """
        # The subprocess no longer exists past DEAD — skip the memory lookup.
        memory_rss = None if self.state == AgentState.DEAD else self.get_memory_rss()
        return AgentInfo(
            session_id=self.session_id,
            project_id=self.project_id,
            provider=self.provider,
            state=self.state,
            previous_state=self.previous_state,
            started_at=self.started_at,
            state_changed_at=self.state_changed_at,
            last_activity=self.last_activity,
            error=self.error,
            error_ui_message=getattr(self, "error_ui_message", None),
            memory_rss=memory_rss,
            kill_reason=self.kill_reason,
            pending_requests=self.pending_requests,
            stopping=self._stop_requested,
            label=self.current_status_label(),
            label_ui_message=self.current_status_label_ui_message(),
            background_work_in_progress=self.background_work_snapshot(),
        )

    def current_status_label(self) -> str | None:
        """Return the status-line override a fresh client must show, or ``None``.

        Recomputed on every call from whatever the agent is waiting on right
        now, so a snapshot never announces a stale count — two subagents may
        have become one while the user was talking to the agent. Returns
        ``None`` whenever the agent's own live activity is the truth (it is
        working, or nothing holds it), which is the arbitration rule: the
        background reason only surfaces when there is nothing else to show.

        Default: no override. Providers with holdable turns override it, and
        broadcast the same value through :meth:`_broadcast_process_label` when
        it changes — one source, computed the same way on both paths.
        """
        return None

    def current_status_label_ui_message(self) -> dict | None:
        """Return browser presentation metadata for the current status label."""
        return None

    # ------------------------------------------------------------------
    # Background work
    # ------------------------------------------------------------------

    # Delay between a background-work change and its publication. Codex
    # announces every shell command — a one-second ``ls`` included — with a
    # start/end pair a few milliseconds apart; coalescing them keeps those
    # from costing a broadcast and a DB write each.
    BACKGROUND_WORK_DEBOUNCE_SECONDS: ClassVar[float] = 0.5
    # Retries of a failed ``process_background_work`` broadcast, one per
    # debounce period.
    BACKGROUND_WORK_BROADCAST_RETRIES: ClassVar[int] = 3

    def ended_workflow_task_ids(self) -> frozenset[str]:
        """Provider hook: the task ids of the workflow runs this agent saw end.

        The timeline reads it when the process ends: every open run dies with the
        process except these, whose own notification is still on its way through the
        watcher (``timeline_workflows.close_open_workflows``). Default: none seen
        (Codex has no workflows).
        """
        return frozenset()

    def current_background_work(self) -> dict | None:
        """Provider hook: what still runs behind this agent right now.

        Return :func:`~twicc.agent.states.build_background_work`'s snapshot,
        recomputed from the provider's live bookkeeping on every call (never a
        stored copy, same rule as :meth:`current_status_label`). Default:
        nothing.

        Providers call :meth:`_schedule_background_work_refresh` whenever that
        bookkeeping changes, so the front and the ``ProcessRun`` row follow.
        """
        return None

    def background_work_snapshot(self) -> dict | None:
        """The background work to report, or ``None``.

        :meth:`current_background_work`, filtered: a DEAD agent runs nothing
        (its children died with its process).
        """
        if self.state == AgentState.DEAD:
            return None
        return self.current_background_work()

    def background_shell_count(self) -> int:
        """Number of background shells still running (``0`` when none)."""
        snapshot = self.background_work_snapshot()
        return snapshot["shells"] if snapshot else 0

    def note_background_work_published(self, snapshot: dict | None) -> None:
        """Record that ``snapshot`` reached the front and the ``ProcessRun`` row.

        Called by the manager after a state transition persisted and broadcast
        the snapshot through the regular path, so the next refresh compares
        against what consumers actually hold.
        """
        self._published_background_work = snapshot

    def _schedule_background_work_refresh(self) -> None:
        """Publish the background-work snapshot soon, if it changed.

        Sync on purpose, so bookkeeping sites (often sync helpers) can call it
        freely. Changes landing while a refresh is pending or in flight are
        folded into it: the refresh loops until no change arrived during its
        own publication.
        """
        self._background_work_dirty = True
        task = self._background_work_refresh_task
        if task is not None and not task.done():
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            # No running loop (sync unit tests driving bookkeeping directly).
            # Nothing can be published without one; the next state change
            # carries the snapshot anyway.
            return
        self._background_work_refresh_task = self._spawn(
            self._run_background_work_refresh(),
            name=f"background-work-refresh-{self.session_id}",
        )

    async def _run_background_work_refresh(self) -> None:
        while self._background_work_dirty:
            await asyncio.sleep(self.BACKGROUND_WORK_DEBOUNCE_SECONDS)
            self._background_work_dirty = False
            await self._publish_background_work()

    async def _publish_background_work(self) -> None:
        """Push the current snapshot to the front and the ``ProcessRun`` row.

        A dedicated ``process_background_work`` message rather than a
        ``process_state`` re-broadcast: the front rebuilds its whole process
        object on ``process_state`` (dropping the live tool list), which a
        shell starting mid-turn must not do. Snapshots (``process_state``,
        ``active_processes``) still carry the value through ``get_info``.
        """
        snapshot = self.background_work_snapshot()
        previous = self._published_background_work
        if snapshot == previous:
            return
        self._published_background_work = snapshot
        try:
            await self._broadcast_stream_event({
                "type": "process_background_work",
                "session_id": self.session_id,
                "background_work_in_progress": snapshot,
            })
        except Exception as e:
            # Forget the publication and retry it a few times (the row is
            # still written below). Past the limit, the next change or state
            # transition carries the value anyway.
            self._published_background_work = previous
            self._background_work_broadcast_failures += 1
            logger.error(
                "Error broadcasting background work for session %s (attempt %d): %s",
                self.session_id, self._background_work_broadcast_failures, e, exc_info=True,
            )
            if self._background_work_broadcast_failures <= self.BACKGROUND_WORK_BROADCAST_RETRIES:
                self._schedule_background_work_refresh()
        else:
            self._background_work_broadcast_failures = 0
        if self._background_work_callback is None:
            return
        try:
            await self._background_work_callback(self, snapshot)
        except Exception as e:
            logger.error(
                "Error persisting background work for session %s: %s",
                self.session_id, e, exc_info=True,
            )

    def mark_stopping(self) -> bool:
        """Flag that a stop has been requested so ``get_info`` reports it.

        Returns ``True`` when newly set, so the caller (``kill_agent``) knows to
        broadcast the snapshot now — live clients update immediately, and the
        in-memory flag feeds the ``active_processes`` snapshot for any client
        that (re)connects while the kill is still in flight. Idempotent; a no-op
        once already set or once DEAD.
        """
        if self._stop_requested or self.state == AgentState.DEAD:
            return False
        self._completion_terminate("ended")
        self._stop_requested = True
        return True

    def request_force_kill(self) -> None:
        """Escalate a stop to a hard kill.

        Latches the force flag so the graceful waits in ``interrupt_or_kill``
        race it and bail straight to the forced process-tree teardown. The
        manager pairs this with an out-of-lock SIGKILL of the OS process, which
        is what lets a hard kill bypass the manager lock a soft stop may hold.
        Idempotent — a hard kill never de-escalates.
        """
        self._force_kill.set()

    async def _race_force(self, coro: Any, timeout: float) -> bool:
        """Await ``coro`` until it finishes, the timeout fires, or a force-kill
        is requested.

        Returns ``True`` iff ``coro`` finished first with a truthy result. On
        force-kill or timeout, ``coro``'s task is cancelled — so use this only
        for side-effect-free waits (e.g. :meth:`wait_for_dead`); a wait that
        owns external state (a turn task) must race the
        ``_force_kill`` event itself and keep ownership of its own cleanup.
        """
        task = asyncio.ensure_future(coro)
        force = asyncio.ensure_future(self._force_kill.wait())
        try:
            done, _ = await asyncio.wait(
                {task, force}, timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if task in done and not task.cancelled() and task.exception() is None:
                return bool(task.result())
            return False
        finally:
            for fut in (task, force):
                if not fut.done():
                    fut.cancel()
                    try:
                        await fut
                    except BaseException:
                        pass

    # ------------------------------------------------------------------
    # Background shell notice (docs/plans/2026-09-27-background-shell-notice-design.md)
    # ------------------------------------------------------------------

    def _init_shell_notice_state(self) -> None:
        """Episode state of the notice (spec §5.3). Separate so test stubs built
        with ``__new__`` can call it."""
        self._shell_notice_idle_since: float | None = None
        self._shell_notice_notified: set[str] = set()
        # Same, for the 30-minute reminder stage.
        self._shell_notice_notified_reminder: set[str] = set()
        self._shell_notice_resolutions: dict[str, ShellResolution] = {}
        self._shell_notice_task: asyncio.Task[None] | None = None

    def shell_notice_state(self) -> ShellNoticeState | None:
        """Provider hook: idle flag and backgrounded shells, owners merged.

        ``None`` skips the agent (no shell tracking, DEAD).
        """
        return None

    def shell_notice_lookups(self, keys: Collection[str], now: float) -> list[ShellLookup]:
        """Provider hook: the shells among ``keys`` that need the database part."""
        return []

    def _shell_notice_live_keys(self) -> set[str]:
        """Provider hook: keys of the live shell records."""
        return set()

    def _note_main_turn_opening(self) -> None:
        """A main turn opens, whatever its source (spec §3.1): restart the delay."""
        self._shell_notice_idle_since = None

    def _note_external_send(self, *, lift_approve_block: bool = True) -> None:
        """An external send reached the agent (spec §3.2): new notice episode.

        It also lifts the approve block of the approval timeout (spec 2026-11-23,
        rule 1b), unless ``lift_approve_block`` is false. This is the only place
        that lifts it.
        """
        self._shell_notice_notified.clear()
        self._shell_notice_notified_reminder.clear()
        if lift_approve_block:
            self.clear_approve_block()

    def _drop_shell_notice_key(self, key: str) -> None:
        """Forget a shell that ended (spec §5.3)."""
        self._shell_notice_notified.discard(key)
        self._shell_notice_notified_reminder.discard(key)
        self._shell_notice_resolutions.pop(key, None)

    def mark_shells_noticed(self, keys: Iterable[str], *, reminder: bool = False) -> None:
        """Record a sent notice, only for shells still alive (spec §7 step 5)."""
        live = self._shell_notice_live_keys()
        target = self._shell_notice_notified_reminder if reminder else self._shell_notice_notified
        target.update(key for key in keys if key in live)

    def store_shell_resolutions(self, facts: Sequence[OwnerFacts], now: float) -> None:
        """Store the database part's facts, only for shells still alive (spec §5.5)."""
        live = self._shell_notice_live_keys()
        for fact in facts:
            if fact.key not in live:
                continue
            previous = self._shell_notice_resolutions.get(fact.key)
            self._shell_notice_resolutions[fact.key] = ShellResolution(
                owner_id=fact.owner_id,
                tool_name=fact.tool_name,
                spawner_id=fact.spawner_id,
                title=fact.title,
                known=fact.known,
                running=fact.running,
                stopped_at=fact.stopped_at,
                first_attempt_at=previous.first_attempt_at if previous else now,
            )

    # ------------------------------------------------------------------
    # Environment context reconciliation (shared by every provider)
    # ------------------------------------------------------------------

    async def _reconcile_context(self) -> None:
        """Fold any drift in the dynamic Context block into the next user message.

        Recomputes the mutable Context snapshot (agent settings, workspaces,
        project name, interaction mode, hidden, annotations) from the DB and
        queues only what changed since the agent last saw it. A no-op until the
        session row exists. Providers call this at the single chokepoint every
        outgoing user message passes through (``_build_turn_input`` /
        ``_build_query_prompt``), right where the ``<twicc:context>`` fold runs.
        See :mod:`twicc.context_injection`.

        Best-effort: this runs in the hot path of composing every user message,
        so a failure is logged and swallowed rather than allowed to block the
        message — the worst case is the agent misses one environment update.
        """
        from twicc.agent.system_prompt import mutable_context_fields_for_session

        try:
            current = await mutable_context_fields_for_session(self.session_id)
            if current is None:
                return
            reconcile(self.session_id, current)
        except Exception:
            with provider_log_context(self.provider):
                logger.warning(
                    "Context reconciliation failed for session %s; "
                    "skipping this turn.",
                    self.session_id, exc_info=True,
                )

    async def _seed_context_baseline(self, *, pending_id: str | None = None) -> None:
        """Seed the reconciliation baseline at a FRESH start — no injection follows.

        Records the mutable Context snapshot that went into the addendum, built
        from the same primitives (the resolved agent settings, plus the pending
        ``hidden`` / ``annotations``), so the first :meth:`_reconcile_context`
        finds no delta. ``pending_id`` is where to read the pending attributes
        when it differs from this agent's canonical id — Codex mints its id
        inside ``thread_start`` while the pending attributes stay keyed by the
        draft id; it defaults to ``self.session_id`` (Claude Code, where the two
        coincide). A resume calls :meth:`_reset_context_baseline` instead.

        Best-effort: a failure only means the first reconcile re-states the whole
        (correct) snapshot instead of nothing, so it is logged and swallowed
        rather than allowed to abort agent startup.
        """
        from twicc.agent.system_prompt import seed_environment_baseline
        from twicc.projectless import is_projectless, session_folder_of

        def seed() -> None:
            hidden, annotations = read_baseline_attributes(self.session_id, pending_id)
            seed_environment_baseline(
                baseline_session_id=self.session_id,
                provider=self.provider,
                project_id=self.project_id,
                agent_settings=self.agent_settings,
                hidden=hidden,
                annotations=annotations,
                projectless_folder=session_folder_of(self.cwd) if is_projectless(self.project_id) else None,
            )

        try:
            await sync_to_async(seed)()
        except Exception:
            with provider_log_context(self.provider):
                logger.warning(
                    "Failed to seed context baseline for session %s; the first "
                    "turn will re-state the full Context block instead.",
                    self.session_id, exc_info=True,
                )

    def _reset_context_baseline(self) -> None:
        """Forget the reconciliation baseline (resume) → next reconcile re-injects all."""
        reset_baseline(self.session_id)

    async def _resolve_and_create_work_dirs(
        self,
        *,
        pending_id: str | None = None,
    ) -> list[str]:
        """Pre-create this session's work dirs and return them as absolute paths.

        Always covers the session's own ``artifacts/<id>`` and ``scratch/<id>``.
        For a session inside an orchestration tree (``Session.spawn_root`` set),
        the root session's ``scratch/<root_id>`` is added too, so the whole
        subtree shares one scratch folder.

        These paths are granted to the agent for prompt-free access — via
        ``ClaudeAgentOptions.add_dirs`` (Claude Code) or the workspace-write
        sandbox ``writable_roots`` (Codex). Both need the directory to exist up
        front: Claude silently ignores a missing ``--add-dir`` target, and the
        Codex sandbox can write *under* a root but cannot create the root dir
        itself. Creation is ``mkdir -p`` (idempotent): a background cleanup may
        prune empty dirs later, and we recreate them here on the next
        start/resume.

        ``pending_id`` is forwarded for providers whose canonical id differs
        from the pending-session buffer key during startup (Codex draft ids).
        Resolution and validation live in
        :func:`twicc.agent.work_dirs.resolve_and_create_work_dirs` so a provider
        manager can establish the same grants before constructing an agent.
        """
        work_dirs = await resolve_and_create_work_dirs(
            self.session_id,
            pending_id=pending_id,
        )
        # Cache for the auto-approval path (``_targets_only_work_dirs``); the
        # caller also passes these to the provider's directory-scope grant.
        self._work_dirs = work_dirs
        return work_dirs

    def _targets_only_work_dirs(
        self, candidate_paths: list[str], fully_known: bool,
    ) -> bool:
        """True if an approval touching ``candidate_paths`` may be silently
        auto-approved because it targets only this session's system work dirs.

        ``fully_known`` is set by the provider's path extractor — ``False`` means
        the request's full footprint could not be enumerated, so we never
        auto-approve. Containment is checked against ``self._work_dirs`` (this
        session's own dirs), so another session's dirs are never in scope.

        Trust is NOT checked here: callers gate on a live untrusted read first
        (auto-approval is disabled in untrusted projects). See
        ``twicc.agent.work_dir_autoapprove`` for the containment rule.
        """
        if not fully_known:
            return False
        return all_targets_within_work_dirs(candidate_paths, self._work_dirs)

    def set_project(self, project_id: str, cwd: str | None) -> None:
        self.project_id = project_id
        if cwd is not None:
            self.cwd = cwd

    def set_hidden(self, hidden: bool) -> None:
        """Record a ``Session.hidden`` flip pushed by the visibility service.

        ``hide_session`` / ``unhide_session`` are the only writers of the
        column on an existing row, and they call this through the manager
        registry the moment they flip it — before the ``session_removed``
        broadcast. So the cached value below is exact without the broadcast
        path ever reading the DB.
        """
        self._hidden = hidden

    async def _is_session_hidden(self) -> bool:
        """Whether this agent's session is hidden. Gates every live broadcast.

        Resolved once from the DB, then kept fresh by :meth:`set_hidden`. The
        cache is what makes this usable on the streaming path: a session emits
        one ``stream_block_delta`` per token, and a DB round-trip per token
        (through ``sync_to_async``) would be far too expensive.

        The row does not exist until the provider's watcher ingests the first
        JSONL line. Until then the creation-time flag comes from the pending
        session attributes (a session created hidden is hidden from its first
        frame), and the answer is NOT cached — otherwise a session would latch
        that transient read forever, since no flip (and therefore no
        ``set_hidden``) ever follows a creation.
        Provider-agnostic — ``hidden`` is a cross-provider ``Session`` column —
        so it lives here and every provider's agent inherits it.
        """
        if self._hidden is not None:
            return self._hidden

        from twicc.pending_session_attributes import read_session_visibility_flags
        flags = await sync_to_async(read_session_visibility_flags)(self.session_id)
        if not flags.from_row:
            return flags.hidden  # no row yet — stay uncached and ask again next time

        # Re-check after the await: a ``set_hidden`` push may have landed while
        # the read was in flight, and a push is authoritative over a snapshot
        # taken before it.
        if self._hidden is None:
            self._hidden = flags.hidden
        return self._hidden

    # ------------------------------------------------------------------
    # Live-update broadcasts (WebSocket "updates" group)
    # ------------------------------------------------------------------

    async def _broadcast_stream_event(self, data: dict[str, Any]) -> None:
        """Broadcast a live-update event to all connected WebSocket clients.

        Pushes ``data`` through the ``"updates"`` channel group; the
        consumer's ``broadcast`` handler forwards it verbatim as a WS
        message. Provider-agnostic — every agent's live-update emitters
        (streaming blocks, process labels, …) funnel through here, so the
        WS envelope shape lives in exactly one place.

        Gated by :meth:`_is_session_hidden`, which makes the whole funnel obey
        the rule every other emitter already follows: a hidden session pushes
        nothing to the UI. Streaming is the reason the gate sits here rather
        than on each caller — it is by far the loudest emitter (one frame per
        token, from every live agent at once), and those frames share the one
        bounded per-client queue that also carries ``session_removed``. Left
        ungated, a session went on streaming after being hidden, competing for
        that queue with the very message announcing its removal.
        """
        if await self._is_session_hidden():
            return
        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            "updates",
            {"type": "broadcast", "data": data},
        )

    async def _broadcast_process_label(self, label: str, ui_message: dict | None = None) -> None:
        """Broadcast a transient label override for the process status display.

        Consumed by the frontend ``process_label`` handler: it overrides the
        working-status line (e.g. ``"compacting"``) until the next
        ``process_state`` transition recreates the process-state object and
        drops the override. The hidden-session guard lives in
        :meth:`_broadcast_stream_event` below, which every emitter funnels
        through.
        """
        await self._broadcast_stream_event({
            "type": "process_label",
            "session_id": self.session_id,
            "label": label,
            **({"label_ui_message": ui_message} if ui_message is not None else {}),
        })

    # ------------------------------------------------------------------
    # Lifecycle (abstract)
    # ------------------------------------------------------------------

    async def start(
        self,
        text: str,
        on_state_change: StateChangeCallback,
        resume: bool,
        **kwargs: Any,
    ) -> None:
        """Start the agent and process the first message.

        Implementations must:

        - Register ``on_state_change`` so ``_notify_state_change`` dispatches to it.
        - Drive the state machine through STARTING → ASSISTANT_TURN → USER_TURN
          (or → DEAD on failure).
        - Never raise: errors are reported via the DEAD state and ``error``.

        Providers that deliver composer attachments accept an optional
        keyword ``content: AttachmentContent | None``: the ordered native
        parts, the structured manifest and the raw user text, already
        committed by the manager. ``content.user_text`` is the only part the
        context fold may touch.
        """
        raise NotImplementedError

    async def send(self, text: str, **kwargs: Any) -> bool:
        """Send a follow-up message to the running agent.

        Returns ``True`` when the message was accepted for delivery to the
        agent, ``False`` when a synchronous delivery error was swallowed and
        surfaced via the DEAD-state broadcast instead. Callers use the result
        to emit a positive delivery acknowledgement to the frontend.

        Accepts the same optional ``content`` keyword as :meth:`start`.
        """
        raise NotImplementedError

    async def interrupt_or_kill(self, reason: str) -> None:
        """Stop the agent: try a graceful teardown, then force-kill.

        Every provider/mode honours the same shape — attempt a clean stop
        (interrupt / transport close), bounded by a timeout, then
        guarantee the OS process tree is gone via :meth:`_kill_system_process`
        (SIGTERM → wait → SIGKILL). The graceful timeout and what counts as
        "graceful" are provider-specific; the forced backstop is shared so a
        wedged CLI can never keep running after a stop.
        """
        raise NotImplementedError

    async def soft_interrupt(self) -> bool:
        """Interrupt the current turn WITHOUT killing the session.

        Aborts whatever the agent is doing right now (generation, a tool run)
        and drops back to ``USER_TURN`` with the process kept alive, ready for
        the next message — the polite counterpart to :meth:`interrupt_or_kill`,
        which tears the session down to DEAD.

        The base implementation is a no-op returning ``False`` so generic
        callers (the WS handler, :meth:`BaseAgentManager.interrupt_agent`) can
        invoke it without provider/mode-specific dispatch. Agent runtimes that
        can interrupt a turn in place override and return ``True``.
        """
        return False

    async def _kill_system_process(self, pid: int) -> None:
        """Force-kill an OS process and all its children (SIGTERM → SIGKILL).

        Shared forced-teardown backstop for every provider/mode: uses psutil to
        SIGTERM the whole tree (children first), waits up to 2s for a graceful
        exit, then SIGKILLs any survivor. No-op if ``pid`` is already gone.
        Runs in a thread executor to avoid any async context pollution that
        could cause cancel-scope leaks.

        Args:
            pid: Process ID to kill (the root of the tree to take down).
        """
        import psutil

        def _do_kill() -> None:
            """Synchronous kill logic, runs in a separate thread."""
            try:
                parent = psutil.Process(pid)
            except psutil.NoSuchProcess:
                logger.debug("Process %d already dead", pid)
                return

            # Get all children recursively BEFORE killing parent
            # (once parent is dead, children become orphans and harder to find)
            try:
                children = parent.children(recursive=True)
            except psutil.NoSuchProcess:
                children = []

            all_procs = children + [parent]  # Kill children first, then parent
            logger.debug("Killing process %d and %d children", pid, len(children))

            # SIGTERM to all processes
            for proc in all_procs:
                try:
                    proc.terminate()  # SIGTERM
                    logger.debug("Sent SIGTERM to process %d", proc.pid)
                except psutil.NoSuchProcess:
                    pass

            # Wait for graceful termination (up to 2 seconds)
            gone, alive = psutil.wait_procs(all_procs, timeout=2)

            if gone:
                logger.debug("%d process(es) terminated gracefully", len(gone))

            # SIGKILL any survivors
            for proc in alive:
                try:
                    logger.warning(
                        "Process %d did not terminate after SIGTERM, sending SIGKILL",
                        proc.pid,
                    )
                    proc.kill()  # SIGKILL
                except psutil.NoSuchProcess:
                    pass

        # Off the event loop, and off the default executor: ``wait_procs`` can wait 2 s.
        await EXTERNAL_WAITS.run(_do_kill)
