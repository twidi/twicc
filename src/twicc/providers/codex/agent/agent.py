"""
Codex agent: wraps a single AsyncCodex thread for one TwiCC session.

Minimal v1 implementation. Streaming partial output to the frontend is left
out: the watcher picks up the JSONL file the Codex CLI writes and pushes it
through the regular session_item path, so the UI catches up at end-of-turn
granularity. Approvals: the agent installs a sync ↔ async bridge on the SDK's private
``_client._sync._approval_handler`` slot and routes the 5 Codex approval
method families (commandExecution, fileChange, permissions, MCP
elicitations, requestUserInput) through the shared
``BaseAgent._await_pending_request`` plumbing. Whether approvals actually
reach that bridge depends on the resolved ``permission_mode`` for the session:
the default ``auto`` mode routes them to the user, ``auto_review`` routes them
to Codex's reviewer agent. Since Codex ``0.168.0``, ``yolo`` asks before
dangerous commands (``rm -f`` …); TwiCC denies such a request automatically
when nobody answers in time, and tells the model why
(``docs/plans/2026-11-23-codex-yolo-approval-auto-deny-spec.md``).
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import logging
import re
import subprocess
import time
import uuid
from collections.abc import Collection, Coroutine
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, NamedTuple

from openai_codex import (
    AsyncTurnHandle,
    ImageInput,
    InputItem,
    TextInput,
    TransportClosedError,
)
from openai_codex.errors import JsonRpcError
from openai_codex.generated.v2_all import (
    CodexErrorInfoValue,
    CollaborationMode,
    ErrorNotification,
    GuardianApprovalReviewStatus,
    HttpConnectionFailedCodexErrorInfo,
    ItemGuardianApprovalReviewCompletedNotification,
    ModeKind,
    ReasoningEffort,
    ResponseStreamConnectionFailedCodexErrorInfo,
    Settings as CollaborationModeSettings,  # the SDK name is too generic here
    ThreadGoalStatus,
    ThreadTokenUsageUpdatedNotification,
)

import psutil
from asgiref.sync import sync_to_async

from twicc import backend_stop
from twicc.agent import AgentInfo, AgentState, BaseAgent, PendingRequest, SendDeliveryError, StateChangeCallback
from twicc.agent.auto_deny import AUTO_DENY_MESSAGE, ArmableValues, AutoResolution
from twicc.agent.completion_types import NativeMessageRef
from twicc.agent.semantic_types import ShellExitEvidence
from twicc.agent.shell_notice import (
    ShellInfo,
    ShellLookup,
    ShellNoticeState,
    ShellOwner,
    merge_resolution,
    needs_lookup,
)
from twicc.agent.exceptions import AgentStartError
from twicc.agent.start_failure import classify_start_failure
from twicc.agent.states import AGENT_START_FAILED_KILL_REASON, build_background_work
from twicc.context_injection import apply_pending_context
from twicc.core.enums import Provider
from twicc.core.ui_messages import UiMessageError, ui_message, ui_message_text
from twicc.logging_context import provider_log_context
from twicc.core.services.attachments.manifest import build_manifest
from twicc.core.services.attachments.types import AttachmentContent
from twicc.providers.helpers import AgentSettings, get_provider_helpers
from twicc.providers.stop_errors import CRASH, codex_resume_blocked, codex_stop_error
from twicc.thread_lanes import await_like_direct

from ..permission_modes import resolve_codex_turn_overrides
from ..provider_errors import CodexUiRuntimeError
from ..sdk_wrappers import (
    TwiccAsyncCodex,
    TwiccAsyncThread,
    TwiccAsyncTurnHandle,
    service_tier_from_fast_mode,
    steer_with_message_id,
)
from .active_tools import active_tool_from_item
from .approvals import (
    ELICITATION_METHOD,
    REQUEST_USER_INPUT_METHOD,
    approve_mcp_tool_call_response,
    auto_approve_response_for,
    decline_response_for_tool,
    default_response_for,
    extract_codex_approval_paths,
    is_approval_method,
    is_mcp_tool_call_approval,
    make_pending_request,
)
from .goal_continuation import GoalContinuation
from .hardcoded_commands import HardcodedCommand, parse_hardcoded_command
from .original_files_cache import (
    MAX_FILE_SIZE as _ORIGINAL_FILE_MAX_SIZE,
    cache_original_files,
    clear_session as clear_original_files_for_session,
)
from . import sdk_logger
from .sdk_logger import log_approval_request, log_approval_response, log_stream_event
from ..sampling_retry import (
    MIN_SHOWN_DELAY_SECONDS,
    SamplingRetry,
    latest_logged_retry,
    retry_from_notification,
    retry_label,
)

logger = logging.getLogger(__name__)

# Pattern for HTTP 401/403 in a Codex terminal error message. Codex upstream
# does not map ``CodexErr::UnexpectedStatus(401)`` to ``CodexErrorInfo::Unauthorized``
# — it falls through to ``Other`` and the only auth signal left is the
# formatted message (``"unexpected status 401 Unauthorized: ..."``). Used by
# ``CodexAgent._is_unauthorized_error`` as the third detection path.
_AUTH_STATUS_IN_MESSAGE = re.compile(r"\bstatus\s+40[13]\b", re.IGNORECASE)

# Safety net for a manually-triggered ``/compact``: ``thread.compact()`` is
# fire-and-forget (it returns a start ack, not a completion) and the SDK
# completion notification is lost outside a turn. The compaction's synthetic
# ASSISTANT_TURN normally ends when the watcher ingests the ``compacted``
# JSONL line; if that line never lands (server-side failure), this timeout
# forces the agent back to USER_TURN so it can't stay stuck "compacting".
# Generous on purpose: overshooting only drops the label a little early — the
# compaction, if still running, finishes server-side and its summary appears.
COMPACTION_SAFETY_TIMEOUT_S = 300

# A manual approval only injects Codex's exact-action authorization marker; it
# does not itself start a model cycle. Steer the active turn with this truthful
# representation of the user's click, or open a continuation turn if the
# original turn finished while the approval card was waiting.
_AUTO_REVIEW_RETRY_PROMPT = "Retry the exact action I just approved."

# Fixed user message sent when the user accepts the post-plan "implement"
# prompt — the exact text the official Codex TUI submits for "Yes, implement
# this plan" (codex-rs/tui/src/chatwidget/plan_implementation.rs).
_PLAN_IMPLEMENTATION_MESSAGE = "Implement the plan."

# The Codex actions that ``decline`` refuses while the turn continues: the only
# requests auto-denied in ``yolo`` (spec 2026-11-23 codex-yolo auto-deny §3).
_AUTO_DENY_METHODS = frozenset({
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
})

# Codex refuses ``thread/inject_items`` on a multi-agent v2 sub-agent thread with
# this message (``DIRECT_INPUT_TO_MULTI_AGENT_V2_SUBAGENT_ERROR`` in
# ``codex-rs/app-server/src/request_processors/thread_input.rs``).
_V2_SUBAGENT_DIRECT_INPUT_ERROR = "direct app-server input is not allowed for multi-agent v2 sub-agents"


def _content_kwargs(content: AttachmentContent | None) -> dict[str, AttachmentContent]:
    """The ``content`` kwarg of a turn, or nothing: legacy turns keep their exact calls."""
    return {"content": content} if content is not None else {}


class _TrackedShell(NamedTuple):
    """One live unified-exec process (spec §5.4)."""

    started_at: float
    command: str | None
    generation: int = 0


_GUARDIAN_ACTION_TYPES_TO_CORE = {
    "command": "command",
    "execve": "execve",
    "applyPatch": "apply_patch",
    "networkAccess": "network_access",
    "mcpToolCall": "mcp_tool_call",
    "requestPermissions": "request_permissions",
}


def _guardian_action_to_core(
    payload: ItemGuardianApprovalReviewCompletedNotification,
) -> tuple[dict, dict] | None:
    """Return one Guardian action in core-RPC and browser-display shapes."""
    display_action = payload.action.model_dump(mode="json", by_alias=True)
    action = payload.action.model_dump(mode="json", by_alias=False)
    action_type = action.get("type")
    core_action_type = _GUARDIAN_ACTION_TYPES_TO_CORE.get(action_type)
    if core_action_type is None:
        logger.error(
            "Unsupported Codex Guardian action type %r for review %s",
            action_type, payload.review_id,
        )
        return None
    action["type"] = core_action_type
    if action.get("source") == "unifiedExec":
        action["source"] = "unified_exec"
    return action, display_action


def _guardian_denial_context(
    payload: ItemGuardianApprovalReviewCompletedNotification,
) -> tuple[dict, dict] | None:
    """Return the native approval event and browser-safe display details.

    The app-server notification uses its public camelCase action schema, while
    ``thread/approveGuardianDeniedAction`` accepts a serialized core
    ``GuardianAssessmentEvent`` with snake_case variants. Codex's own TUI makes
    the same conversion before implementing ``/approve``.
    """
    review = payload.review
    if review.status is not GuardianApprovalReviewStatus.denied:
        return None

    action_pair = _guardian_action_to_core(payload)
    if action_pair is None:
        return None
    action, display_action = action_pair

    event = {
        "id": payload.review_id,
        "turn_id": payload.turn_id,
        "started_at_ms": payload.started_at_ms,
        "completed_at_ms": payload.completed_at_ms,
        "status": "denied",
        "risk_level": review.risk_level.value if review.risk_level is not None else None,
        "user_authorization": (
            review.user_authorization.value
            if review.user_authorization is not None
            else None
        ),
        "rationale": review.rationale,
        "decision_source": payload.decision_source.root,
        "action": action,
    }
    if payload.target_item_id is not None:
        event["target_item_id"] = payload.target_item_id

    display = {
        "action": display_action,
        "rationale": review.rationale,
        "riskLevel": review.risk_level.value if review.risk_level is not None else None,
        "userAuthorization": (
            review.user_authorization.value
            if review.user_authorization is not None
            else None
        ),
    }
    return event, display


def _capture_original_files_for_apply_patch(inner: Any, session_id: str) -> None:
    """Read each file targeted by an ``apply_patch`` and store the contents.

    Called from ``CodexAgent._handle_stream_event`` when a
    ``FileChangeThreadItem`` is announced via ``item/started`` — that
    notification fires before the Codex CLI subprocess applies the patch,
    so the on-disk content here is the pre-patch original. Sync read (no
    ``await``) is intentional: in ``yolo`` mode (``approval_policy="never"``)
    the patch is applied a few ms later, and yielding to the event loop
    risks losing that window. See ``original_files_cache.py`` for the
    full rationale.

    Files that don't exist on disk (``add`` kind) are silently skipped —
    nothing to capture. Files larger than ``MAX_FILE_SIZE`` are skipped
    too, matching Claude's per-file limit.
    """
    item_id = getattr(inner, "id", None)
    if not isinstance(item_id, str) or not item_id:
        return

    changes = getattr(inner, "changes", None) or ()
    captured: dict[str, str] = {}
    for change in changes:
        path_str = getattr(change, "path", None)
        if not isinstance(path_str, str) or not path_str:
            continue
        try:
            path = Path(path_str)
            if not path.is_file():
                # New file (add), rename destination, or any other case
                # where there's no pre-patch content on disk.
                continue
            if path.stat().st_size > _ORIGINAL_FILE_MAX_SIZE:
                continue
            content = path.read_text(encoding="utf-8")
        except Exception:
            logger.debug(
                "Failed to capture original file %s for call %s",
                path_str, item_id, exc_info=True,
            )
            continue
        captured[path_str] = content

    cache_original_files(session_id, item_id, captured)


def _agent_message_item(payload: Any) -> Any | None:
    """Unwrap a ``ThreadItem`` payload to its ``AgentMessageThreadItem`` inner.

    ``ItemStarted`` / ``ItemCompleted`` notifications carry the freshly
    minted (or finalized) ``ThreadItem`` under ``payload.item``. That
    ``ThreadItem`` is a Pydantic ``RootModel`` whose actual variant lives
    on ``.root`` — ``item.type`` is *not* a passthrough, it returns
    ``None``. We need the real inner instance to read ``type``/``id``.

    Returns the unwrapped instance only when it's an ``agentMessage``;
    any other type (reasoning, command_execution, plan, …) flows through
    the JSONL → watcher path and isn't streamed live in this iteration.
    """
    item = getattr(payload, "item", None)
    if item is None:
        return None
    inner = getattr(item, "root", item)
    if getattr(inner, "type", None) != "agentMessage":
        return None
    return inner


# ``ThreadItem`` variants of the multi-agent v2 collaboration protocol
# that reach the *parent's* stream: ``subAgentActivity`` announces a
# spawn / interaction / interruption of one child, ``collabAgentToolCall``
# wraps the parent's own collaboration tool calls (only ``wait`` shows up
# in practice — ``spawn_agent`` surfaces as a ``subAgentActivity``).
_SUB_AGENT_ACTIVITY_ITEM_TYPE = "subAgentActivity"
_COLLAB_AGENT_TOOL_CALL_ITEM_TYPE = "collabAgentToolCall"
_COLLAB_WAIT_TOOL = "wait"
# How long a relayed process end keeps a late announcement of the same
# process from reviving it (see ``CodexAgent._recently_ended_shells``).
_RECENTLY_ENDED_SHELL_SECONDS = 60.0


# Long-lived app-server helpers that may start after the first command and
# never end with one (the code-mode host starts with the first ``exec``):
# never taken for a command's process.
_APP_SERVER_HELPER_MARKERS = ("codex-code-mode-host",)
# A tracked shell younger than this is never reconciled away: its process
# may not be spawned yet.
_SHELL_RECONCILE_MIN_AGE_SECONDS = 10.0
# Slack before the first shell's start when looking for command processes:
# psutil's creation times are rounded to the whole boot second, and Codex
# may stamp ``startedAtMs`` after the spawn.
_SHELL_PROBE_MARGIN_SECONDS = 5.0
# A relayed subagent start is only known from the output announcing it,
# written after the spawn plus the call's yield (up to ~30 s) plus the relay
# lag: its process is assumed to have started this long before.
_RELAYED_SHELL_START_MARGIN_SECONDS = 60.0


def command_processes_may_run(app_server_pid: int, since: float) -> bool | None:
    """Whether any process may still run a unified-exec command.

    Codex runs each command as a direct child of its app-server (``bash -lc
    <cmd>``, or ``<cmd>`` itself once bash exec'ed it), next to MCP servers
    started before any command and a few helpers. A candidate is a live,
    non-helper direct child created at or after ``since`` — the first
    tracked shell's start. ``False`` proves every tracked shell is gone;
    ``True`` proves nothing (the candidate may be one of them, or a
    subagent's late MCP server), so the caller keeps them all. ``None`` on a
    process-table error, and ``True`` on a child it may not inspect: a doubt
    keeps the shells. Blocking (``psutil``): run it in a thread.

    A command that backgrounds a process and exits (``bash -lc 'server &'``)
    leaves no direct child behind, but no tracked shell either: Codex writes
    its end the moment bash exits (observed: ~50 ms, exit code 0), and the
    backgrounded process does not survive its session (observed with and
    without output redirection). Known limit, on the safe side: any later
    non-helper child (a subagent's MCP server) keeps the probe at ``True``
    for the agent's lifetime, disabling this safety net.
    """
    try:
        children = psutil.Process(app_server_pid).children(recursive=False)
    except psutil.Error:
        return None
    for child in children:
        try:
            if child.create_time() < since or child.status() == psutil.STATUS_ZOMBIE:
                continue
            if any(marker in " ".join(child.cmdline()) for marker in _APP_SERVER_HELPER_MARKERS):
                continue
        except psutil.NoSuchProcess:
            continue
        except psutil.Error:
            return True
        return True
    return False


_SUB_AGENT_STARTED_KIND = "started"
_SUB_AGENT_INTERRUPTED_KIND = "interrupted"
_SUB_AGENT_COMPLETED_KIND = "completed"
_SUB_AGENT_INTERACTED_KIND = "interacted"
# Delay before the one retry of a stop relay whose run-model read failed.
_STOPPED_RELAY_RETRY_DELAY = 1.0


def _enum_value(value: Any) -> Any:
    """Return ``value.value`` for an SDK enum, ``value`` otherwise."""
    return getattr(value, "value", value)


def _is_user_message_item(payload: Any) -> bool:
    """Whether an ``item/*`` notification is about a user message (not model output)."""
    item = getattr(payload, "item", None)
    return getattr(getattr(item, "root", item), "type", None) == "userMessage"


def _http_status_of(info: Any) -> int | None:
    """The ``httpStatusCode`` of a ``codexErrorInfo`` variant, when it has one."""
    root = getattr(info, "root", None)
    if root is None or isinstance(root, str):
        return None
    variants = root.values() if isinstance(root, dict) else (
        getattr(root, name) for name in type(root).model_fields)
    for variant in variants:
        code = variant.get("httpStatusCode") if isinstance(variant, dict) else getattr(
            variant, "http_status_code", None)
        if isinstance(code, int):
            return code
    return None


def _is_collab_wait_call(inner: Any) -> bool:
    """Whether this thread item is the parent blocking on ``wait_agent``."""
    if getattr(inner, "type", None) != _COLLAB_AGENT_TOOL_CALL_ITEM_TYPE:
        return False
    return _enum_value(getattr(inner, "tool", None)) == _COLLAB_WAIT_TOOL


def _stopped_subagent_ids(root_id: str, session_ids: list[str]) -> list[str]:
    """Return, among ``session_ids``, the subagents of ``root_id`` that are known and not running.

    The root's SDK stream carries a ``completed`` item for most run ends,
    but not for every one (a run ending with a ``FINAL_ANSWER`` only, a
    child's own turn end, an owner abort), so the live view of "which
    children are still running" is checked against the run model
    (``agent_run_states``). A child with no run yet (its spawn link not
    written by the watcher) is not known, so it is kept. A subagent's
    ``last_stopped_at`` is a display value, never read here. A missing
    root row returns ``[]`` (keep everything). Blocking ORM call — wrap in
    ``sync_to_async``.
    """
    from twicc.core.agent_runs import agent_run_states
    from twicc.core.models import Session

    root = Session.objects.filter(id=root_id).first()
    if root is None:
        return []
    states = agent_run_states(root, session_ids)
    return [
        session_id for session_id in session_ids
        if states[session_id].known and not states[session_id].running
    ]


def _running_first_level_subagent_ids(root_id: str, session_ids: list[str]) -> list[str]:
    """Return, among ``session_ids``, the running subagents whose spawn link ``root_id`` owns.

    Only first-level children are tracked by the root's live set: the root's
    SDK stream carries no item for a nested agent (spawned by a subagent),
    so a nested agent was never in the set and is never added. A missing
    root row returns ``[]``. Blocking ORM call — wrap in ``sync_to_async``.
    """
    from twicc.core.agent_runs import agent_run_states
    from twicc.core.models import AgentLink, Session

    root = Session.objects.filter(id=root_id).first()
    if root is None:
        return []
    states = agent_run_states(root, session_ids)
    running = [session_id for session_id in session_ids if states[session_id].running]
    if not running:
        return []
    owned = set(
        AgentLink.objects.filter(session_id=root_id, agent_id__in=running).values_list("agent_id", flat=True)
    )
    return [session_id for session_id in running if session_id in owned]


def question_send_failure_status(exc: BaseException) -> str:
    """Only explicit rejection or a pre-delivery guard permits another send."""
    failure = exc
    while failure.__cause__ is not None:
        failure = failure.__cause__
    if isinstance(failure, JsonRpcError) and failure.code in {-32600, -32602}:
        return "rejected"
    if isinstance(exc, SendDeliveryError) and exc.code != "send_uncertain":
        return "rejected"
    if isinstance(failure, RuntimeError) and str(failure).startswith((
        "Cannot steer:", "Cannot start a new agent", "Cannot send message:",
    )):
        return "rejected"
    return "uncertain"


class CodexAgent(BaseAgent):
    """Codex SDK agent wrapping one ``AsyncCodex`` / ``AsyncThread`` pair.

    State machine:

    - ``STARTING`` → ``ASSISTANT_TURN``: ``start(text)`` flips the state and
      schedules a background task that runs the first turn. We don't await
      the turn inside ``start`` because ``_register_and_start`` calls it
      under the manager's lock, and a turn can run for minutes.
    - ``ASSISTANT_TURN`` → ``USER_TURN``: the turn task finishes its run.
    - ``USER_TURN`` → ``ASSISTANT_TURN``: ``send(text)`` schedules a new turn.
    - ``ASSISTANT_TURN`` → ``ASSISTANT_TURN``: ``send(text)`` steers the
      active turn — the input is injected via ``turn/steer`` and consumed
      by Codex at the next turn cycle. No state transition.
    - any → ``DEAD``: ``interrupt_or_kill`` first attempts a clean
      ``turn/interrupt`` via :class:`AsyncTurnHandle` (when a turn is in
      flight), then closes the transport. The in-flight turn task lands in
      ``DEAD`` via :class:`TransportClosedError` either way.
    """

    provider: ClassVar[Provider] = Provider.CODEX

    # The session's Codex mode: the last permission mode (after the trust clamp)
    # that TwiCC sent to Codex for the main thread — at thread/start or
    # thread/resume (``__init__``), then at each turn/start (``_open_turn``).
    # Codex keeps that policy for later turns, its own goal continuations
    # included, and the auto-deny arms on it. Never the settings bundle: a
    # settings change during a turn updates the bundle at once while Codex keeps
    # the running turn's policy.
    _codex_policy_mode: str | None = None

    # Model-request retry the turn waits on (``sampling_retry``): Codex retries
    # a failed request inside the turn, silently for the first attempt.
    # ``_sampling_turn_open`` is True between ``turn/started`` and
    # ``turn/completed``; ``_model_quiet_since`` is the last model output (or
    # the turn start): only a retry announced after it is still pending. The
    # watcher task reads Codex's log database while the model is quiet;
    # ``_sampling_retry_label`` is the label on screen, so a tick re-broadcasts
    # only on a change. Immutable defaults, replaced per instance.
    _sampling_retry: SamplingRetry | None = None
    _sampling_retry_label: str | None = None
    _sampling_turn_open: bool = False
    _model_quiet_since: float = 0.0
    _sampling_retry_task: asyncio.Task | None = None
    # Read schedule of the watcher: next read time, current wait between
    # fruitless reads, and the event that wakes it early.
    _retry_next_read: float = 0.0
    _retry_read_gap: float = 0.0
    _retry_wake: asyncio.Event | None = None
    _retry_read_requested: bool = False

    # Epoch milliseconds of the last soft interrupt TwiCC REQUESTED (set before
    # its ``turn/interrupt`` RPC, which cannot return while an approval waits).
    # The auto-deny compares it with a request's ``startedAtMs``.
    _soft_interrupt_requested_at_ms: float | None = None

    # The base ``_interrupt_requested_at`` (epoch seconds) of the last soft
    # interrupt that never reached Codex (no turn, or a failed RPC). That stamp
    # stays for the approval rules of the base agent, but the reason rule
    # ignores it, like the rollback of ``_soft_interrupt_requested_at_ms``.
    _unsent_interrupt_requested_at: float | None = None

    # Bounded patience for an interrupted turn to unwind on its own — the
    # app-server emits ``turn/completed`` and finalizes its rollout — before we
    # tear the transport down. Mirrors Claude Code's ``wait_for_dead`` window so
    # every provider gives a turn the same grace to finalize on a stop.
    GRACEFUL_TURN_END_TIMEOUT: ClassVar[float] = 30.0

    def __init__(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        settings: AgentSettings,
        codex: TwiccAsyncCodex,
        thread: TwiccAsyncThread | None,
        untrusted: bool = False,
        work_dirs: list[str] | None = None,
        *,
        ephemeral: bool = False,
        agent_created: bool = False,
    ) -> None:
        super().__init__(
            session_id, project_id, cwd, agent_settings=settings, ephemeral=ephemeral, agent_created=agent_created,
        )
        # ``BaseAgent.__init__`` opened the agent lane. A failure in the rest of
        # the construction leaves no agent to close it: close it here (it has
        # no thread yet, so the close is inline).
        try:
            self._ephemeral_has_final_answer = False
            self._ephemeral_usage_total = 0
            self._ephemeral_cost = Decimal(0)
            self._ephemeral_cost_unavailable = False
            self._codex = codex
            self._thread = thread
            # The manager passes the trust-clamped settings it also sent to
            # thread/start or thread/resume.
            self._codex_policy_mode = settings.permission_mode
            # Running sends of the auto-deny reason (``_handle_auto_deny``); each
            # task removes itself when done.
            self._auto_deny_inject_tasks: set[asyncio.Task] = set()
            # The committed composer attachments of a brand-new session's first
            # message: finished by the manager's ``_create_agent`` for the canonical
            # id, after the start kwargs were fixed. ``start`` consumes and clears
            # it once, so a later send or steer never replays it.
            self._initial_content: AttachmentContent | None = None
            # Effective trust of the project, resolved once by the manager at
            # thread start/resume (trust design §13.4). While True, the per-turn
            # policy overrides are clamped to the untrusted-allowed set — which
            # also catches live settings updates that would escalate the mode.
            self._untrusted = untrusted
            # Tracked so ``interrupt_or_kill`` can fire ``turn/interrupt`` on the
            # active turn instead of yanking the whole transport.
            self._actual_root_active = False
            self._completion_scheduled_tokens: set[str] = set()
            self._completion_finals: dict[str, NativeMessageRef] = {}
            self._completion_turn_outcomes: dict[str, str] = {}
            # Stop category of a ``failed`` physical turn (turn id → category), read
            # where its outcome is read (spec 2026-11-21 error stops §5.2).
            # turn id → (stop category, resume blocked) of a ``failed`` turn.
            self._completion_turn_stop_errors: dict[str, tuple[str, bool]] = {}
            self._current_turn: AsyncTurnHandle | None = None
            # Set in ``_run_turn`` once the ``thread.turn`` RPC roundtrip has
            # returned and ``_current_turn`` is published; cleared when the turn
            # unwinds. ``send()`` awaits this when steering so a fast second
            # message doesn't race the turn handshake and find ``_current_turn``
            # still ``None`` despite ``state == ASSISTANT_TURN``.
            self._current_turn_ready: asyncio.Event = asyncio.Event()
            self._turn_task: asyncio.Task[None] | None = None
            # Drain the preceding stream before consuming a replacement. Hold its
            # terminal state transition until a fallback's delivery is resolved.
            self._turn_stream_done = asyncio.Event()
            self._turn_stream_done.set()
            self._send_delivery_done = asyncio.Event()
            self._send_delivery_done.set()
            # Manual-compaction tracking. ``compact()`` flips the agent into a
            # synthetic ASSISTANT_TURN and sets this flag; when the ``compacted``
            # JSONL line lands, the watcher → manager → ``notify_compacted`` path
            # uses the flag to tell a manual ``/compact`` (act: end the turn) from
            # an auto-compaction (ignore). ``_compaction_timeout_task`` is the
            # safety net that ends the turn if that line never arrives.
            self._manual_compaction: bool = False
            self._compaction_timeout_task: asyncio.Task[None] | None = None
            # The goal route observes physical turns before goal/set returns. Its
            # consumer owns streaming and completion; the rollout watcher is only
            # a fallback for agents without an attached route.
            self._goal_continuation_active: bool = False
            self._goal_monitor: GoalContinuation | None = None
            self._goal_change_lock = asyncio.Lock()
            self._goal_revision = 0
            # Plan-item tracking. Codex delivers a Plan collaboration-mode final
            # answer as a ``plan`` turn item; seeing its ``item/completed`` on the
            # stream sets this flag, and ``_run_turn`` consumes it at turn end to
            # raise the "Implement this plan?" pending request (mirroring the
            # official TUI's ``saw_plan_item_this_turn`` trigger). Reset at every
            # turn start.
            self._plan_item_this_turn: bool = False
            # ``reasoning`` items can fan out into several summary parts (each
            # with its own ``summaryIndex``). The SDK fires one
            # ``summaryPartAdded`` per part but a single ``item/completed`` for
            # the whole item, so we remember which indices we already started
            # streaming and emit a matching ``stream_block_stop`` + ``end`` for
            # each at completion time. Keyed by Codex ``item_id``.
            self._reasoning_summary_indices: dict[str, set[int]] = {}
            # Side-table for ``item/started`` payloads, indexed by ``itemId``.
            # Used to inject the diff into ``fileChange`` PendingRequests (the
            # approval payload itself doesn't carry it — see spec §1.1.b).
            # Populated on ``item/started``, popped on ``item/completed``,
            # cleared on ``interrupt_or_kill``.
            self._items_by_id: dict[str, dict] = {}
            # Tools currently running (``item/started`` seen, ``item/completed``
            # not yet), keyed by item id — drives the "Codex is sleeping" status
            # line through ``process_tools``. Same entry shape as the Claude agent.
            self._active_tools: dict[str, dict[str, Any]] = {}
            self._last_started_tool_id: str | None = None
            # Map of itemId → human-readable reason for tools the user ended
            # out of band: an approval refusal (Deny, Cancel turn, empty
            # permissions grant) recorded by ``_record_decision_outcome``, or a
            # turn interruption recorded by ``soft_interrupt``. Codex's
            # ``function_call_output`` JSONL line has no ``is_error`` flag —
            # only an output string like "exec_command failed for ...
            # Rejected(...)" or "aborted by user after X.Xs" — and no
            # ``Process exited`` trailer, so the Codex compute path
            # (``CodexSessionCompute.extract_tool_result_info`` and
            # ``compute_link_extra``) consults this side-table both to mark the
            # resulting ``ToolResultLink`` as errored and to flag
            # ``extra.is_terminated`` so the spinner stops. See spec §1.1 +
            # PR2c plan. Lifetime: agent lifetime. Cleared by
            # ``interrupt_or_kill`` (with the rest of the side-tables) or by
            # re-creating the agent on a fresh session.
            self._user_terminated_tool_ids: dict[str, str] = {}
            # Subagents this run spawned through the multi-agent v2
            # collaboration tools, ``agent_thread_id -> agent_path``. Fed by
            # the ``subAgentActivity`` items Codex routes on the *parent's*
            # stream (``started`` adds, ``interrupted``/``completed`` remove)
            # and kept in step with the run model by the watcher relays: a
            # resumed child comes back (:meth:`notify_subagents_resumed` — the
            # stream cannot tell ``followup_task`` from ``send_message``), a
            # stopped one leaves (:meth:`notify_subagents_stopped`, and the
            # prune, see :func:`_stopped_subagent_ids`). The stream carries a
            # ``completed`` item for most run ends but not for every one (a
            # ``FINAL_ANSWER`` only, a child's own turn end, an owner abort), so
            # the watcher stays the reliable end-of-child source. An ephemeral
            # agent has no watcher rows: it reads its children's thread status
            # instead. Every change outside the stream goes through
            # ``_subagent_set_lock``.
            #
            # Two consumers:
            # - the "waiting for N subagents" label while the parent blocks
            #   inside a ``wait_agent`` call (the turn stays open on its own
            #   there, only the *why* is missing);
            # - the subagent hold: when a turn ends with entries still live
            #   (the model called ``spawn_agent`` without ``wait_agent``),
            #   ``_run_turn`` keeps ASSISTANT_TURN instead of settling idle —
            #   the Codex mirror of Claude Code's background-agents hold.
            self._live_subagents: dict[str, str] = {}
            self._init_codex_shell_notice_state()
            # Serializes the three changes to ``_live_subagents`` that read the
            # run state: the resume relay, the stop relay and the prune. The
            # relays are fire-and-forget tasks and may run out of order; each
            # reads the state inside the lock, so the last one applies the
            # latest committed state. Not re-entrant: none of the three calls
            # another.
            self._subagent_set_lock = asyncio.Lock()
            # The delayed retries of stop relays whose run-model read failed
            # (strong references, so a pending retry is never collected).
            self._subagent_stop_retry_tasks: set[asyncio.Task[None]] = set()
            # Unified-exec processes still running, ``(thread_id, process_id) ->
            # _TrackedShell`` (start time in epoch seconds, and the command).
            # Codex runs every shell command as a process the model may leave
            # behind — its ``exec_command`` call returns after a short yield, and
            # the process keeps running, across turn ends too. So this counts
            # every process in flight, including a command the agent is still
            # polling within its turn. Sources:
            #
            # - our own thread: the live ``commandExecution`` items
            #   (``item/started`` adds, ``item/completed`` removes);
            # - a subagent's thread (same app-server process, so its shells die
            #   with ours too — hence the thread id in the key): its items never
            #   reach our stream (the SDK routes them to the subagent's own turn),
            #   so the watcher relays the outputs of its rollout that announce a
            #   running process (:meth:`notify_shells_started`);
            # - any thread, a process that exits after its turn: only the rollout
            #   records it, the watcher relays its ``CommandExecution`` end
            #   (:meth:`notify_shells_exited`).
            #
            # A process killed without an end event (an interrupt, Codex's own
            # process cap) is dropped once the app-server runs no command process
            # at all any more (:meth:`drop_gone_shells`, from the manager's idle
            # check). Never holds
            # ASSISTANT_TURN; reported as background work and blocks the idle
            # auto-stop.
            self._live_shells: dict[tuple[str, str], _TrackedShell] = {}
            # Start of the first shell this agent ever tracked: app-server
            # children older than that (MCP servers) are never a command's
            # process (see :func:`command_processes_may_run`).
            self._first_shell_started_at: float | None = None
            # Keys whose end was relayed recently, ``key -> monotonic time``: a
            # subagent's announcement written just after its process's end (it
            # exited between yield and output write) must not revive it.
            self._recently_ended_shells: dict[tuple[str, str], float] = {}
            # True while the "waiting for N subagents" process label is the
            # one on screen. Set when a ``wait`` collaboration call starts,
            # cleared when it completes. A ``process_state`` broadcast (turn
            # end) rebuilds the frontend's process object and drops the label
            # on its own, so no extra clean-up is needed there.
            self._subagent_wait_label_active = False
            # True while a turn ended held in ASSISTANT_TURN because spawned
            # subagents are still running (see :meth:`_try_arm_subagent_hold`).
            # There is no active turn during the hold: a user message breaks it
            # by opening a real turn (see :meth:`send`), and the watcher's
            # end-of-child signal (:meth:`notify_subagents_stopped`) releases
            # it once the last child finishes. A new real turn always clears
            # the flag at its top and re-decides at its tail.
            self._subagent_hold_active = False
            self._ephemeral_subagent_task: asyncio.Task | None = None

            # Set when a user approves an Auto-review denial after Codex has already
            # closed the originating turn. ``_run_turn`` consumes it by immediately
            # opening a continuation whose only input asks Codex to retry the exact
            # action covered by the native approval marker.
            self._auto_review_retry_after_turn = False
            self._auto_review_retry_action: dict | None = None

            # This session's work dirs (own artifacts/scratch + the orchestration
            # root's shared scratch), normally resolved + pre-created by the manager
            # once the canonical thread id is final. Reused as workspace-write
            # ``writable_roots`` on every turn; ``None`` only for direct/test
            # construction paths that still resolve them lazily in ``start``.
            self._work_dirs: list[str] | None = work_dirs

            # Captured lazily in ``start()`` — that's the first place we're
            # guaranteed to be inside a running asyncio loop. The SDK's reader
            # thread dispatches approval callbacks back to this loop via
            # ``asyncio.run_coroutine_threadsafe``.
            self._loop: asyncio.AbstractEventLoop | None = None

            # Capture the SDK's *default* sync approval handler BEFORE we
            # monkey-patch our own in. The default auto-accepts the 2 methods
            # it recognises and returns ``{}`` for others (see vendored
            # ``openai_codex/client.py``). We delegate to it for
            # server requests we don't own (item/tool/call,
            # account/chatgptAuthTokens/refresh) — see spec §1.6, §7-Q9.
            # PRIVATE SDK API — see memory ``reference_codex_sdk_update_procedure.md``
            # for the upgrade checklist (this attribute path must hold).
            self._sdk_default_approval_handler = (
                self._codex._client._sync._approval_handler
            )
            # Replace the SDK's stub with our bridge. Must happen here, BEFORE
            # any ``thread_start`` / ``thread_resume`` runs (Codex could ship
            # the first approval immediately).
            self._codex._client._sync._approval_handler = self._sync_approval_handler
        except BaseException:
            self._request_lane_close()
            raise

    @staticmethod
    def _sdk_effort(effort: str | None) -> ReasoningEffort | None:
        """Map our wire effort string to the SDK enum, ``None`` for unset/unknown.

        Unknown values fall through to ``None`` so Codex CLI picks its own
        default rather than crashing the turn — the dropdown only ever
        produces validated values today, this is a defensive guard.

        It is logged at ``error`` level, not ``warning``: reaching it means our
        effort catalogue and the SDK enum have drifted apart, and the user
        silently gets the CLI's default instead of the level they picked. The
        running CLI is the source of truth — ``model/list`` reports each model's
        ``supportedReasoningEfforts``.
        """
        if not effort:
            return None
        try:
            return ReasoningEffort(effort)
        except ValueError:
            logger.error(
                "Unknown Codex effort %r: not in the SDK ReasoningEffort enum, so the CLI will "
                "silently apply its own default. The effort catalogue and the vendored SDK have "
                "drifted — reconcile against the CLI's model/list supportedReasoningEfforts.",
                effort,
            )
            return None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def _has_actual_turn_work(self) -> bool:
        """SDK ownership excludes the public completion confirmation interval."""
        return (self._actual_root_active or self._current_turn is not None
                or not self._send_delivery_done.is_set()
                or self._goal_monitor is not None or self._goal_continuation_active)

    def _completion_assistant_holds(self) -> frozenset[str]:
        """Read existing continuation facts without acquiring publication locks."""
        holds = {f"subagent:{identity}" for identity in self._live_subagents}
        if self._goal_monitor is not None or self._goal_continuation_active:
            holds.add("goal")
        if self._manual_compaction:
            holds.add("compaction")
        return frozenset(holds)

    async def _completion_finish_immediately(self, outcome: str) -> None:
        snapshot = self._completion_terminate(outcome)
        if snapshot is not None and self._completion_end_callback is not None:
            await self._completion_end_callback(self, snapshot)
        else:
            self._set_state(AgentState.USER_TURN)
            self.last_activity = time.time()
            await self._notify_state_change()

    def _completion_record_physical_end(self, turn_id: str, *, timeline_verified: bool = True) -> None:
        self._completion_holds_changed(self._completion_assistant_holds())
        self._completion_provider_ended(final_ref=self._completion_finals.pop(turn_id, None),
                                        timeline_verified=timeline_verified)
        if self._has_actual_turn_work():
            self._completion_activity()

    async def start(
        self,
        text: str,
        on_state_change: StateChangeCallback,
        resume: bool,
        *,
        images: list[dict] | None = None,
        command: HardcodedCommand | None = None,
        content: AttachmentContent | None = None,
        submission: dict | None = None,
        completion_token: str | None = None,
        completion_cursor: int | None = None,
        **kwargs: Any,
    ) -> None:
        """Wire the state-change callback and schedule the first turn.

        ``images`` is the WS attachment payload (Claude-shaped image blocks)
        forwarded by the manager. ``documents`` is intentionally absent —
        Codex has no protocol for them, the manager drops them upstream
        with a warning.

        ``content`` is the committed composer attachments of a resumed
        session's message. A brand-new session's first message carries them in
        ``_initial_content`` instead (finished by the manager's
        ``_create_agent`` once the canonical id was known): consumed and
        cleared here, once, ahead of the fixed legacy start kwargs.

        ``command`` is set on the "run a hardcoded command without opening a
        turn" paths: the manager passes empty text + ``command=…`` either to
        wake a cold EXISTING session (``resume=True``, the thread is resumed in
        ``_create_agent``) or to seed a BRAND-NEW session whose first message
        is a command (``resume=False``, the thread is freshly started) — e.g. a
        ``/goal`` typed as the very first message. Either way the thread is
        live by the time we get here; the agent comes up idle and runs the
        command instead of scheduling a turn. See :meth:`run_hardcoded_command`.
        """
        if completion_cursor is not None:
            self._completion_source_floor = completion_cursor
        token = completion_token or str(uuid.uuid4())
        if command is None:
            native_ref = NativeMessageRef("codex_client", submission["client_message_id"] if submission else token)
            captured_content = self._initial_content if self._initial_content is not None else content
            # Before the root activity of this start (turn triggers spec §6, class A). A command start is not
            # noted: like ``run_hardcoded_command``, it can open no turn and would leave a stale ordinary cause.
            delivered_text, attachment_count = self._turn_trigger_delivery_text_and_count(
                text, captured_content, images, None,
            )
            self._turn_trigger_note_delivery(
                token, delivered_text, attachment_count=attachment_count, source_ref=native_ref._asdict(),
            )
            self._timeline_capture_input(token, captured_content.user_text if captured_content is not None else text)
            self._completion_input_pending(token)
            self._timeline_reserve_input(token, native_ref)
        self._note_external_send()
        self._state_change_callback = on_state_change
        if self._initial_content is not None:
            content, self._initial_content = self._initial_content, None
            images = None
        # Whether this run is a (cold) resume of an existing thread rather than a
        # brand-new session. Read by ``CodexAgentManager._on_state_change`` to
        # decide whether to re-assert our title after the first turn — Codex
        # re-derives ``threads.title`` from the first user message on resume
        # (see that manager hook and :mod:`twicc.providers.codex.titles`).
        self._resumed = resume

        # First place we're guaranteed to be inside a running loop. Captured
        # so the SDK's reader thread can resume our coroutines back here
        # via ``asyncio.run_coroutine_threadsafe`` (see ``_sync_approval_handler``).
        self._loop = asyncio.get_running_loop()

        # The manager normally resolves these before binding the thread-level
        # workspace-write config. Keep a lazy fallback for direct construction
        # paths, but never redo the filesystem/DB work during ordinary startup.
        if self._work_dirs is None:
            self._work_dirs = await self._resolve_and_create_work_dirs()

        if not resume:
            await self._ensure_async_question_session()

        if command is not None:
            # Run a hardcoded command (e.g. ``/compact`` on a cold session, or
            # ``/goal`` as a brand-new session's first message) with no initial
            # turn to schedule: the thread is already live (resumed or freshly
            # started in ``_create_agent``). The command drives its own state
            # (``compact`` flips to a synthetic ASSISTANT_TURN then back to
            # USER_TURN; ``/goal <objective>`` settles to ASSISTANT_TURN for the
            # Codex goal continuation, ``/goal clear`` to USER_TURN; bare
            # ``/plan`` settles to USER_TURN while ``/plan <prompt>`` schedules
            # a real turn itself). The agent is still STARTING here; the
            # command's first ``_set_state`` moves it forward.
            self.handoff_attempted = True
            await self.run_hardcoded_command(command)
            return

        self._actual_root_active = True
        self._completion_activity()
        # Publish working before the SDK opening task runs.
        self._set_state(AgentState.ASSISTANT_TURN)
        self.last_activity = time.time()
        await self._notify_state_change()

        self._schedule_turn(
            text, images, completion_token=token, **({"submission": submission} if submission else {}), **_content_kwargs(content),
        )
        return True

    async def send(
        self, text: str, *, completion_token: str | None = None,
        completion_cursor: int | None = None, **kwargs: Any,
    ) -> bool:
        token = completion_token or str(uuid.uuid4())
        shell_notice = bool(kwargs.get("shell_notice"))
        content = kwargs.get("content")
        submission = kwargs.get("submission")
        native_ref = NativeMessageRef("codex_client", submission["client_message_id"] if submission else token)
        # Before ``_send_input`` runs the root activity (turn triggers spec §6, class A): noted later, the cause
        # would wait for the next root activity and be merged. A hardcoded command is an ordinary delivery.
        delivered_text, attachment_count = self._turn_trigger_delivery_text_and_count(
            text, content, kwargs.get("images"), None,
        )
        self._turn_trigger_note_delivery(
            token, delivered_text, shell_notice=shell_notice, attachment_count=attachment_count,
            source_ref=native_ref._asdict(),
        )
        if completion_cursor is not None:
            self._completion_source_floor = completion_cursor
        if shell_notice:
            self.completion_controller.note_shell_delivery()
        if not shell_notice and parse_hardcoded_command(text) is None:
            self._timeline_capture_input(token, content.user_text if content is not None else text)
            self._completion_input_pending(token)
            self._timeline_reserve_input(token, native_ref)
        try:
            accepted = await self._send_input(text, completion_token=token, **kwargs)
        except BaseException as exc:
            self._completion_input_settled(token, question_send_failure_status(exc))
            raise
        if token not in self._completion_scheduled_tokens:
            self._completion_input_settled(token, "accepted" if accepted else "rejected")
        return accepted

    async def _send_input(
        self,
        text: str,
        *,
        images: list[dict] | None = None,
        content: AttachmentContent | None = None,
        submission: dict | None = None,
        completion_token: str | None = None,
        **kwargs: Any,
    ) -> bool:
        """Schedule a new turn, or steer the active one.

        Returns ``True`` once the input is accepted (turn scheduled, or steer
        landed on the active turn); raises on failure. Codex never silently
        drops a send, so there is no ``False`` return.

        - No actual SDK work: schedule a fresh turn. This includes the
          public completion candidate and the native subagent hold.
        - An opening RPC or active SDK turn: steer — push the input into the active
          ``TurnHandle`` so Codex picks it up at the next turn cycle, without
          interrupting tool execution or reasoning. The SDK's ``turn_steer``
          serializes behind the async ``_transport_lock`` held by the
          concurrent ``stream()`` loop, so the steer lands at the next
          notification boundary (sub-second during streaming, seconds during
          a silent tool execution).
        - ``DEAD``: refuse.

        ``shell_notice=True`` marks TwiCC's own background shell notice: it
        opens a turn like any send, but is not an external send (spec §3.2).

        ``turn/steer`` carries only the input — model / effort / sandbox /
        approval overrides are NOT applied to the active turn. Settings
        changed during ``ASSISTANT_TURN`` are refreshed on the agent by the
        manager and pick up on the NEXT ``_run_turn``.
        """
        if self.state == AgentState.DEAD:
            raise SendDeliveryError("Cannot send message: agent is dead", code="agent_dead",
                                    ui_message=ui_message("backend.codex.agentDead"))

        if not kwargs.get("shell_notice"):
            self._note_external_send()
        self._note_main_turn_opening()

        if self.state == AgentState.ASSISTANT_TURN:
            monitor = getattr(self, "_goal_monitor", None)
            if monitor is not None:
                turn_input = await self._build_turn_input(text, images, content=content)
                try:
                    if submission:
                        await monitor.steer(turn_input, client_user_message_id=submission["client_message_id"])
                        await self._finish_question_submission(submission, "accepted")
                    else:
                        await monitor.steer(
                            turn_input, **({"client_user_message_id": completion_token} if completion_token else {}),
                        )
                except TransportClosedError:
                    raise
                except Exception as e:
                    raise CodexUiRuntimeError(f"Steer failed: {e}", "backend.codex.steerFailed", {"diagnostic": str(e)}, cause=e) from e
                self.last_activity = time.time()
                return True

            if not self._has_actual_turn_work():
                # The public completion candidate and native child hold have
                # no SDK turn. Reserve the fresh opening before any await.
                # Clear the label because the public state stays unchanged.
                self._subagent_hold_active = False
                self._actual_root_active = True
                self._completion_activity()
                await self._broadcast_process_label("")
                self.last_activity = time.time()
                self._schedule_turn(
                    text, images, completion_token=completion_token,
                    **({"submission": submission} if submission else {}), **_content_kwargs(content),
                )
                return True

            # ``_run_turn`` publishes ``_current_turn`` only after the
            # ``thread.turn`` RPC returns. A fast steer could race that
            # window; bound the wait so a broken handshake doesn't hang
            # the WS request.
            try:
                await asyncio.wait_for(
                    self._current_turn_ready.wait(),
                    timeout=5.0,
                )
            except TimeoutError as e:
                raise CodexUiRuntimeError(
                    "Cannot steer: turn handshake did not complete in time", "backend.codex.steerHandshakeTimeout",
                ) from e

            turn_handle = self._current_turn
            if turn_handle is None:
                # Ready was set then cleared between wait and read — turn
                # ended. Caller can retry on the next state-change event.
                raise CodexUiRuntimeError(
                    "Cannot steer: turn ended before steer could be issued", "backend.codex.steerTurnEnded",
                )

            turn_input = await self._build_turn_input(text, images, content=content)
            try:
                await self._steer_question_submission(turn_handle, turn_input, submission, completion_token=completion_token)
            except TransportClosedError:
                raise
            except Exception as e:
                self._logger.warning(
                    "Codex steer failed for session %s: %s",
                    self.session_id, e,
                )
                if (isinstance(e, JsonRpcError) and e.code in {-32600, -32602}
                    and not (submission and submission.get("provider_delivered"))):
                    return await self._send_after_rejected_steer(
                        turn_input, submission=submission, completion_token=completion_token,
                    )
                raise CodexUiRuntimeError(f"Steer failed: {e}", "backend.codex.steerFailed", {"diagnostic": str(e)}, cause=e) from e

            self.last_activity = time.time()
            return True

        self._actual_root_active = True
        self._completion_activity()
        self._set_state(AgentState.ASSISTANT_TURN)
        self.last_activity = time.time()
        await self._notify_state_change()

        self._schedule_turn(
            text, images, completion_token=completion_token, **({"submission": submission} if submission else {}), **_content_kwargs(content),
        )
        return True

    async def _send_after_rejected_steer(
        self, turn_input: list[InputItem], *, submission: dict | None = None, completion_token: str | None = None,
    ) -> bool:
        """Try a normal send, then one current-turn steer after explicit rejection.

        Reuse the prepared input: context injection consumes pending state.
        Timeouts, transport failures and internal errors do not prove rejection
        and must never cause replay of input that may already be accepted.
        """
        self._send_delivery_done.clear()
        try:
            return await self._deliver_after_rejected_steer(turn_input, submission=submission, completion_token=completion_token)
        finally:
            self._send_delivery_done.set()

    async def _deliver_after_rejected_steer(
        self, turn_input: list[InputItem], *, submission: dict | None = None, completion_token: str | None = None,
    ) -> bool:
        """Resolve delivery while the preceding turn's terminal state is gated."""
        try:
            turn_handle = await self._open_turn(
                turn_input, **({"submission": submission} if submission else {}),
                **({"completion_token": completion_token} if completion_token else {}),
            )
        except TransportClosedError:
            raise
        except Exception as exc:
            if (not isinstance(exc, JsonRpcError) or exc.code not in {-32600, -32602}
                or (submission and submission.get("provider_delivered"))):
                raise CodexUiRuntimeError(f"Normal send failed after rejected steer: {exc}",
                                        "backend.codex.sendAfterSteerFailed", {"diagnostic": str(exc)}, cause=exc) from exc
            self._logger.warning(
                "Codex normal send rejected after steer for session %s: %s",
                self.session_id, exc,
            )
            # The stream consumer may have published a different physical turn
            # while turn/start was pending. Read it again instead of replaying
            # the rejected handle's ID.
            current_turn = self._current_turn
            if current_turn is None:
                raise CodexUiRuntimeError(f"Cannot retry steer: no active turn after normal send failed: {exc}",
                                        "backend.codex.steerRetryUnavailable", {"diagnostic": str(exc)}, cause=exc) from exc
            try:
                await self._steer_question_submission(current_turn, turn_input, submission, completion_token=completion_token)
            except TransportClosedError:
                raise
            except Exception as final_exc:
                raise CodexUiRuntimeError(f"Steer failed after normal send failed: {final_exc}",
                                        "backend.codex.steerAfterSendFailed", {"diagnostic": str(final_exc)}, cause=final_exc) from final_exc
            self.last_activity = time.time()
            return True

        # Keep the preceding stream's queued item/completed events: they retire
        # placeholders, register stream UUIDs and clear active tools. Its final
        # state transition waits on _send_delivery_done, so it cannot announce
        # USER_TURN or open an automatic continuation over this replacement.
        previous_task = self._turn_task
        if previous_task is not None and not previous_task.done():
            await self._turn_stream_done.wait()
        if self.state == AgentState.DEAD:
            raise TransportClosedError("Agent stopped while the accepted replacement turn was waiting for stream cleanup")
        self._set_state(AgentState.ASSISTANT_TURN)
        self.last_activity = time.time()
        self._current_turn = turn_handle
        self._current_turn_ready.set()
        self._turn_task = self._spawn(
            self._run_turn("", None, turn_handle=turn_handle),
            name=f"codex-turn-{self.session_id}",
        )
        await self._notify_state_change()
        return True

    def _schedule_turn(
        self, text: str, images: list[dict] | None, *, content: AttachmentContent | None = None,
        submission: dict | None = None, completion_token: str | None = None,
    ) -> None:
        """Spawn the background task that drives one turn end-to-end."""
        self._actual_root_active = True
        self._completion_activity()
        if completion_token is not None:
            self._completion_scheduled_tokens.add(completion_token)
        if submission is not None:
            submission["scheduled"] = True
            submission["_delivery_future"] = asyncio.get_running_loop().create_future()
        self._turn_task = self._spawn(
            self._run_turn(
                text, images, **({"completion_token": completion_token} if completion_token is not None else {}),
                **({"submission": submission} if submission else {}), **_content_kwargs(content),
            ),
            name=f"codex-turn-{self.session_id}",
        )
        if submission is not None:
            submission["_delivery_task"] = self._turn_task

            def done(task):
                future = submission["_delivery_future"]
                if not future.done():
                    error = None if task.cancelled() else task.exception()
                    future.set_exception(error or SendDeliveryError(
                        "Message delivery remains unresolved; do not retry", code="send_uncertain",
                        ui_message=ui_message("backend.codex.deliveryUncertain"),
                    ))

            self._turn_task.add_done_callback(done)

    async def _finish_question_submission(self, submission: dict | None, status: str) -> None:
        """Record the provider outcome of ``submission`` (the manager's original dict).

        Decided in memory first (``send_outcome_needs_write``): most outcomes take no writer lock.
        """
        if submission is None:
            return
        # Imported at call time: tests patch the service functions.
        from twicc.core.services.async_questions import record_send_outcome, send_outcome_needs_write
        from twicc.providers.db_writer import run_under_db_write_lock

        if status == "accepted":
            # Set before persistence: a bookkeeping failure must not permit replay.
            submission["provider_delivered"] = True
        if submission.get("provider_delivered") and status != "accepted":
            status = "uncertain"
        if send_outcome_needs_write(self.session_id, submission, status):
            await run_under_db_write_lock(lambda: sync_to_async(record_send_outcome)(
                self.session_id, submission, status,
            ))

    async def _steer_question_submission(
        self, handle, turn_input, submission, *, completion_token: str | None = None,
    ) -> None:
        if submission is None:
            if completion_token is not None:
                await steer_with_message_id(handle, turn_input, client_user_message_id=completion_token)
            else:
                await handle.steer(turn_input)
            return
        await steer_with_message_id(handle, turn_input, client_user_message_id=submission["client_message_id"])
        await self._finish_question_submission(submission, "accepted")

    async def _build_turn_input(
        self,
        text: str,
        images: list[dict] | None,
        *,
        content: AttachmentContent | None = None,
    ) -> list[InputItem]:
        """Convert the WS attachment payload to a Codex SDK ``Input`` list.

        ``content`` (committed composer attachments, spec §7.5) replaces
        ``text`` and ``images``: see :meth:`_build_attachment_turn_input`.

        Each WS image block is the Claude-shaped::

            {"type": "image",
             "source": {"type": "base64", "media_type": "image/...", "data": "..."}}

        Codex CLI's Rust core accepts ``ImageInput.url`` as either an
        http(s) URL or a base64 data URL — and even converts
        ``LocalImageInput(path)`` to the latter internally at request
        serialization time. We therefore re-pack the base64 + media_type
        pair into a single ``data:`` URL and let the SDK forward it
        verbatim. Blocks whose ``source.type`` is not ``"base64"`` are
        skipped defensively (the WS contract guarantees base64 today).

        Order: images first, then the text — mirrors Claude Code's
        content-block ordering so the two providers feel consistent when
        the user attaches references before phrasing the prompt.

        Reconciles the dynamic Context block and folds any queued
        ``<twicc:context>`` block into ``text`` first: this is the single point
        every outgoing Codex user message passes through — a normal turn
        (``_run_turn``) and a steer (``send`` during an assistant turn) — so a
        pending injection, or a settings/environment change the reconcile picks
        up, lands on whichever message goes out next. One-shot and generic; a
        no-op when nothing changed. ``compute_base`` scrubs the block from the
        stored copy. See :mod:`twicc.context_injection`.
        """
        if content is not None:
            return await self._build_attachment_turn_input(content)
        await self._reconcile_context()
        text = apply_pending_context(self.session_id, text)
        items: list[InputItem] = []
        for block in images or ():
            source = block.get("source") or {}
            if source.get("type") != "base64":
                continue
            media_type = source.get("media_type") or "image/png"
            data = source.get("data") or ""
            if not data:
                continue
            items.append(ImageInput(url=f"data:{media_type};base64,{data}"))
        # Images alone are a valid turn input (the frontend allows sending
        # attachments with an empty composer on an existing session); an empty
        # ``TextInput`` would only add a blank item to the rollout. Keep it as
        # the fallback though: callers upstream refuse a message with neither
        # text nor attachments, so an empty list here would mean every image
        # block was skipped — send the (empty) text rather than nothing.
        if text or not items:
            items.append(TextInput(text))
        return items

    async def _ensure_async_question_session(self) -> None:
        """Create the session row of a new thread through the watcher, before its first turn."""
        if getattr(self, "ephemeral", False):
            return
        from django.db import transaction
        from twicc.core.models import Project, Session, SessionType
        from twicc.pending_agent_settings import pop_pending_agent_settings
        from twicc.provider_homes import codex_sessions_dir
        from twicc.providers.db_writer import run_under_db_write_lock
        from twicc.providers.sessions_watcher import ParsedSessionFile
        from ..sessions_watcher import get_watcher

        @transaction.atomic
        def ensure():
            if Session.objects.filter(id=self.session_id).exists():
                return
            started = self._thread.start_response
            path = Path(str(started.thread.path)).relative_to(codex_sessions_dir())
            parsed = ParsedSessionFile(self.project_id, self.session_id, SessionType.SESSION,
                                       file_path=str(path), compute_ready_on_create=True)
            project = Project.objects.get(id=self.project_id)
            settings = pop_pending_agent_settings(self.session_id) or self.agent_settings
            get_watcher().create_session_sync(parsed, project, agent_settings=settings)

        await run_under_db_write_lock(lambda: sync_to_async(ensure)())

    async def _open_turn(
        self, turn_input: list[InputItem], *, submission: dict | None = None, completion_token: str | None = None,
    ) -> AsyncTurnHandle:
        """Open a turn with current settings; leave delivery errors to the caller."""
        effort = self._sdk_effort(self.agent_settings.effort)
        turn_mode = self.agent_settings.permission_mode
        if self._untrusted:
            # Security floor (trust design §13.4): live settings updates refresh
            # the bundle between turns, so re-clamp at every turn — an untrusted
            # project never escalates past the untrusted-allowed set.
            from twicc.core.services.trust import clamp_permission_mode_for_untrusted

            turn_mode = await sync_to_async(clamp_permission_mode_for_untrusted)(
                Provider.CODEX, turn_mode,
            )
        # Grant the agent prompt-free writes to its own artifacts/scratch (and
        # the orchestration root's shared scratch) via the workspace-write
        # sandbox's writable_roots. The list is resolved + pre-created once in
        # ``start()`` (cached on ``self._work_dirs``) and re-sent on every turn:
        # each turn's sandbox_policy replaces the previous one, so omitting it
        # would wipe the roots. No-op for read-only/strict (no writes) and yolo
        # (writes everywhere) — those sandbox types don't carry the field.
        sandbox_policy, approval_policy, approvals_reviewer = resolve_codex_turn_overrides(
            turn_mode, writable_roots=self._work_dirs,
        )
        sdk_model = get_provider_helpers(Provider.CODEX).resolve_sdk_model(
            self.agent_settings.selected_model,
        )
        service_tier = service_tier_from_fast_mode(self.agent_settings.fast_mode)
        self.handoff_attempted = True
        handle = await self._thread.turn_with_policy(
            turn_input,
            model=sdk_model,
            effort=effort,
            service_tier=service_tier,
            approval_policy=approval_policy,
            approvals_reviewer=approvals_reviewer,
            sandbox_policy=sandbox_policy,
            **({"client_user_message_id": submission["client_message_id"]} if submission else (
                {"client_user_message_id": completion_token} if completion_token else {})),
        )
        # Only once Codex accepted it: a rejected turn/start leaves Codex on its
        # previous policy, and ``_deliver_after_rejected_steer`` then steers the
        # turn that still runs it.
        self._codex_policy_mode = turn_mode
        await self._finish_question_submission(submission, "accepted")
        return handle

    async def _build_attachment_turn_input(self, content: AttachmentContent) -> list[InputItem]:
        """The ordered input of a composer-attachments message (spec §7.5).

        The inline images as data-URL ``ImageInput`` items in manifest order
        (never ``LocalImageInput``, whose own ``[Image #N]`` tags would
        contradict the manifest numbering), then the manifest as its own
        ``TextInput``, then the folded ``content.user_text`` as the last
        ``TextInput``, omitted when the fold yields nothing. Same chokepoint
        and fold as the legacy path (``_reconcile_context`` →
        ``apply_pending_context``; Codex has no goal instruction), applied to
        the user-text part only.
        """
        # Built first: a malformed content fails before the one-shot pending
        # context is consumed.
        inline_entries = [entry for entry in content.manifest.entries if entry.mode == "inline"]
        if len(inline_entries) != len(content.native_parts):
            raise UiMessageError("The native parts do not match the inline manifest entries",
                                 "backend.codex.attachmentNativePartsMismatch")
        items: list[InputItem] = []
        for part in content.native_parts:
            if part.kind != "image":
                raise UiMessageError(f"Codex has no native input for a {part.kind} attachment",
                                     "backend.codex.attachmentNativeUnsupported", {"kind": part.kind})
            data = base64.b64encode(part.data).decode("ascii")
            items.append(ImageInput(url=f"data:{part.media_type};base64,{data}"))
        items.append(TextInput(build_manifest(content.manifest)))
        await self._reconcile_context()
        user_text = apply_pending_context(self.session_id, content.user_text)
        if user_text:
            items.append(TextInput(user_text))
        return items

    async def _run_turn(
        self, text: str, images: list[dict] | None, *,
        content: AttachmentContent | None = None, turn_handle: AsyncTurnHandle | None = None,
        submission: dict | None = None, completion_token: str | None = None,
    ) -> None:
        """Drain one physical turn and update logical completion eligibility.

        Errors raised by the SDK (RPC errors, ...) are funnelled through
        ``_handle_error`` and surface as a ``DEAD`` state with an ``error``
        message. A ``TransportClosedError`` goes to ``DEAD`` through
        ``_classify_transport_close`` (spec 2026-11-21 error stops §5.4): an
        app-server death without a requested stop (no ``kill_reason``, no
        stopping mark) and without an external stop (backend stop flag, clean
        or stop-signal exit status) is a crash, with an error and its UI
        message. A requested or external stop ends quietly, with no error.
        """
        self._note_main_turn_opening()
        self._actual_root_active = True
        self._completion_activity()
        # A real TwiCC-driven turn supersedes any parked ``/goal`` continuation
        # or subagent hold: from here ``_run_turn`` owns the state, so drop the
        # flags (the watcher signals must not flip us out of this turn). The
        # hold re-decides at this turn's own end.
        if self._goal_continuation_active:
            self._goal_continuation_active = False
            self._schedule_background_work_refresh()
        self._subagent_hold_active = False
        # Each turn decides anew whether it delivered a plan (see
        # ``_prompt_plan_implementation``).
        self._plan_item_this_turn = False
        # ``Thread.turn`` expects an ``Input`` (TextInput/ImageInput/...) — only
        # ``Thread.run`` accepts a bare str via internal normalization. We don't
        # use ``run`` because it consumes the turn stream and hides the
        # ``TurnHandle`` we need for clean ``interrupt`` later on.
        #
        # ``effort``, ``permission_mode``, ``selected_model`` and ``fast_mode`` are all
        # read off ``agent_settings`` per turn so live updates via
        # ``send_to_session`` (which refreshes the bundle just before
        # calling ``send``) take effect on the next turn. ``effort=None``
        # / ``model=None`` lets Codex CLI use its own default. The SDK
        # accepts ``approval_policy``, ``approvals_reviewer``, ``sandbox_policy``,
        # ``effort``, ``model`` and ``service_tier`` as per-turn overrides on
        # ``thread.turn`` — they're
        # forwarded as ``TurnStartParams`` on top of the values bound at
        # ``thread_start``, so the current turn keeps its policy but the
        # next one picks up the new picker value.
        if turn_handle is None:
            try:
                if self.state == AgentState.DEAD:
                    raise SendDeliveryError("Cannot send message: agent is dead", code="agent_dead",
                                    ui_message=ui_message("backend.codex.agentDead"))
                turn_input = await self._build_turn_input(text, images, content=content)
                turn_handle = await self._open_turn(
                turn_input, **({"submission": submission} if submission else {}),
                **({"completion_token": completion_token} if completion_token else {}),
            )
                if completion_token is not None:
                    self._completion_input_settled(completion_token, "accepted")
                    self._completion_scheduled_tokens.discard(completion_token)
                if submission is not None and not submission["_delivery_future"].done():
                    submission["_delivery_future"].set_result(True)
            except asyncio.CancelledError:
                if completion_token is not None:
                    self._completion_input_settled(completion_token, "uncertain")
                    self._completion_scheduled_tokens.discard(completion_token)
                if submission is not None:
                    await self._finish_question_submission(submission, "uncertain")
                raise
            except Exception as e:
                # Only a launch reports a start failure, and only while Codex cannot have received the message.
                start_failure = classify_start_failure(
                    e, directory=self.cwd, provider=self.provider, ephemeral=getattr(self, "ephemeral", False),
                ) if self.report_start_failure and not self.handoff_attempted else None
                if isinstance(start_failure, AgentStartError):
                    start_failure.__cause__ = e
                    cause = e
                    e = start_failure
                else:
                    start_failure = None
                status = question_send_failure_status(e)
                try:
                    await self._finish_question_submission(submission, status)
                except Exception:
                    logger.exception("Cannot persist failed Codex turn admission for %s", self.session_id)
                    status = "uncertain"
                if submission is not None and (status == "uncertain" or submission.get("provider_delivered")):
                    e = SendDeliveryError("Message delivery remains unresolved; do not retry", code="send_uncertain",
                                          ui_message=ui_message("backend.codex.deliveryUncertain"))
                if submission is not None and not submission["_delivery_future"].done():
                    submission["_delivery_future"].set_exception(e)
                if completion_token is not None:
                    self._completion_input_settled(completion_token, status, failure=start_failure)
                    self._completion_scheduled_tokens.discard(completion_token)
                if start_failure is not None:
                    await self._handle_error(f"Failed to open turn: {e}", exc=cause,
                                             error_ui_message=start_failure.ui_message,
                                             kill_reason=AGENT_START_FAILED_KILL_REASON)
                    return
                await self._handle_error(f"Failed to open turn: {e}", exc=e,
                                         error_ui_message=getattr(e, "ui_message", None) or ui_message(
                                             "backend.codex.openTurnFailed", {"diagnostic": str(e)}))
                return

        self._turn_outcome = "completed"
        self._current_turn = turn_handle
        self._current_turn_ready.set()
        self._turn_stream_done.clear()

        # Consume the turn's notification stream ourselves (instead of
        # ``turn_handle.run()``) to broadcast ``stream_block_*`` WS events
        # before the JSONL line lands. The frontend retires these blocks
        # using the native item identity in the persisted JSONL content.
        try:
            stream = turn_handle.stream()
            try:
                async for event in stream:
                    await self._handle_stream_event(event)
            finally:
                await stream.aclose()
        except TransportClosedError as exc:
            # The transport closed: the manager closed it (interrupt_or_kill,
            # shutdown), or the app-server died. _handle_error already ran (or
            # will run); avoid a second transition if we're already DEAD.
            if self.state != AgentState.DEAD:
                await self._classify_transport_close(exc)
                # The status wait can let another path finish the death.
                if self.state != AgentState.DEAD:
                    self.last_activity = time.time()
                    await self._transition_to_dead()
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await self._handle_error(f"Turn run failed: {e}", exc=e,
                                     error_ui_message=getattr(e, "ui_message", None) or ui_message(
                                         "backend.codex.turnRunFailed", {"diagnostic": str(e)}))
            return
        finally:
            self._current_turn = None
            self._current_turn_ready.clear()
            self._turn_stream_done.set()

        await self._send_delivery_done.wait()
        if self._turn_task is not None and self._turn_task is not asyncio.current_task():
            outcome = self._completion_turn_outcomes.pop(turn_handle.id, "completed")
            self._completion_turn_stop_errors.pop(turn_handle.id, None)
            self._completion_record_physical_end(turn_handle.id, timeline_verified=outcome == "completed")
            # A fallback owns the replacement. This stream has drained, but its
            # old completion must not settle or continue the replacement turn.
            return

        # Skip the USER_TURN transition if an in-stream branch already
        # moved us to DEAD (e.g. terminal ``error`` notification). The
        # stream loop above can exit cleanly after that — via a final
        # ``turn/completed`` arriving before ``self._codex.close()``
        # propagates — and we don't want to overwrite the terminal state.
        if self.state == AgentState.DEAD:
            self._completion_turn_outcomes.pop(turn_handle.id, None)
            self._completion_turn_stop_errors.pop(turn_handle.id, None)
            return

        outcome = self._completion_turn_outcomes.pop(turn_handle.id, "completed")
        stop_error, resume_blocked = self._completion_turn_stop_errors.pop(turn_handle.id, ("provider", False))
        if outcome in {"interrupted", "failed"}:
            self._actual_root_active = False
            self._completion_record_physical_end(turn_handle.id, timeline_verified=False)
            if outcome == "failed":
                self._completion_note_stop_error(stop_error, resume_blocked=resume_blocked)
            await self._completion_finish_immediately("ended" if outcome == "interrupted" else "provider_error")
            return

        if self._turn_outcome != "completed":
            self._auto_review_retry_after_turn = False
            self._plan_item_this_turn = False

        if self._auto_review_retry_after_turn:
            self._auto_review_retry_after_turn = False
            self._auto_review_retry_action = None
            self._logger.info(
                "Starting Codex continuation after manual Auto-review approval "
                "for session %s",
                self.session_id,
            )
            self._completion_record_physical_end(turn_handle.id)
            await self._run_turn(_AUTO_REVIEW_RETRY_PROMPT, None)
            return

        if getattr(self, "_goal_monitor", None) is not None:
            self._completion_record_physical_end(turn_handle.id)
            self._actual_root_active = False
            await self._run_goal_continuation(self._goal_monitor)
            return

        self._completion_record_physical_end(turn_handle.id)
        self._actual_root_active = False

        if self._plan_item_this_turn:
            # The turn delivered a Plan-mode final answer: ask what to do next
            # instead of settling idle. The prompt owns the state from here
            # (ASSISTANT_TURN while pending, then either the implement
            # continuation turn or USER_TURN).
            self._plan_item_this_turn = False
            self._actual_root_active = False
            self._completion_provider_ended()
            await self._prompt_plan_implementation()
            return

        # The turn is over, so any in-turn ``wait_agent`` is too — drop its
        # label flag locally (an interrupted wait may never see its
        # ``item/completed``); from here the hold owns the label if needed.
        self._subagent_wait_label_active = False

        # Turn completed normally. If subagents this session spawned are
        # still running (``spawn_agent`` without ``wait_agent`` — Codex ends
        # the turn as soon as the parent stops talking, children or not),
        # hold ASSISTANT_TURN instead of settling idle: this keeps every
        # USER_TURN consumer quiet — "finished working" notifications, the
        # green check, the idle auto-stop — until a turn ends with nothing
        # left running. The Codex mirror of Claude Code's background hold.
        await self._try_arm_subagent_hold()
        if self.state == AgentState.DEAD or (
            self._turn_task is not None and self._turn_task is not asyncio.current_task()
        ):
            return
        self._completion_holds_changed(self._completion_assistant_holds())
        self._completion_provider_ended()

    def adopt_move_policy(self, project_id: str, cwd: str, *, trusted: bool, mode: str | None) -> None:
        """Keep sends and approvals aligned with the policy applied to the loaded thread."""
        self.set_project(project_id, cwd)
        self._untrusted = not trusted
        self._codex_policy_mode = mode
        self.agent_settings = self.agent_settings._replace(permission_mode=mode)

    async def apply_agent_settings(self, settings: AgentSettings) -> None:
        """Refresh the bundle and persist a changed Fast tier for continuations.

        Ordinary turns receive every setting as a per-turn override. Codex-owned
        continuations such as goals do not pass through that path, so a Fast mode
        change is also written to the loaded thread without starting a turn.
        """
        previous_tier = service_tier_from_fast_mode(self.agent_settings.fast_mode)
        next_tier = service_tier_from_fast_mode(settings.fast_mode)
        if next_tier is not None and next_tier != previous_tier:
            await self._thread.update_settings_with_policy(service_tier=next_tier)
        self.agent_settings = settings

    # ------------------------------------------------------------------
    # Hardcoded slash commands (captured by the manager — see
    # ``hardcoded_commands.py``)
    # ------------------------------------------------------------------

    async def run_hardcoded_command(self, command: HardcodedCommand) -> None:
        """Execute a hardcoded slash command captured by the manager.

        Tiny dispatch table — adding a command is a branch here plus its
        action method. ``parse_hardcoded_command`` only ever yields a name in
        ``KNOWN_COMMANDS``, so the trailing ``else`` is a defensive guard
        against parser/dispatch drift, not a user-reachable path.
        """
        # Not a turn trigger delivery: no class A cause can be pending here, and a command that opens no turn
        # would leave a stale ordinary cause that drops the next real trigger (turn triggers spec §6).
        self._note_external_send()
        if command.name == "compact":
            await self.compact()
        elif command.name == "goal":
            await self.run_goal_command(command.args)
        elif command.name == "plan":
            await self.run_plan_command(command.args)
        else:
            raise RuntimeError(
                f"No handler for hardcoded command {command.name!r}",
            )

    def _init_codex_shell_notice_state(self) -> None:
        """Codex maps of the background shell notice (spec §5.4)."""
        self._subagent_paths: dict[str, str] = {}
        self._subagent_run_ended_at: dict[str, float] = {}

    def _note_subagent_run_end(self, thread_id: str) -> None:
        self._subagent_run_ended_at[thread_id] = time.time()

    def _note_sub_agent_activity(self, inner: Any) -> None:
        """Update the live-subagent set from one ``subAgentActivity`` item.

        ``started`` is the spawn (the only kind whose ``event_id`` is a
        ``spawn_agent`` call), ``interrupted``/``completed`` end the child
        (``completed`` reaches the parent's stream for most run ends, not
        for every one — the watcher's stop relay covers the rest), and
        ``interacted`` is a ``send_message`` or a ``followup_task``, which
        the stream cannot tell apart: for a watcher-backed agent it does not
        change the set (the watcher's resume relay re-adds a resumed child);
        an ephemeral agent has no watcher, so it re-adds the child, and its
        ``thread_read`` checks drop it again once idle. Idempotent: the SDK
        emits the same item on ``item/started`` and ``item/completed``.
        """
        thread_id = getattr(inner, "agent_thread_id", None)
        if not isinstance(thread_id, str) or not thread_id:
            return
        kind = _enum_value(getattr(inner, "kind", None))
        if kind == _SUB_AGENT_STARTED_KIND or (
            kind == _SUB_AGENT_INTERACTED_KIND and getattr(self, "ephemeral", False)
        ):
            agent_path = getattr(inner, "agent_path", None)
            self._live_subagents[thread_id] = agent_path if isinstance(agent_path, str) else ""
            self._subagent_paths[thread_id] = self._live_subagents[thread_id]
            self._schedule_background_work_refresh()
        elif kind in (_SUB_AGENT_INTERRUPTED_KIND, _SUB_AGENT_COMPLETED_KIND):
            if self._live_subagents.pop(thread_id, None) is not None:
                self._note_subagent_run_end(thread_id)
                self._schedule_background_work_refresh()

        if self._completion_enabled:
            self._completion_holds_changed(self._completion_assistant_holds())

    def _note_command_execution(self, method: str, payload: Any) -> None:
        """Update the live-shell set from one ``commandExecution`` item event.

        Our own thread's items only: a subagent's never reach this stream
        (see ``_live_shells``). Items without a ``processId`` never started a
        process and are ignored.
        """
        if method not in ("item/started", "item/completed"):
            return
        item = getattr(payload, "item", None)
        if item is None:
            return
        inner = getattr(item, "root", item)
        if getattr(inner, "type", None) != "commandExecution":
            return
        process_id = getattr(inner, "process_id", None)
        if process_id is None or process_id == "":
            return
        if getattr(payload, "thread_id", None) not in (None, self.session_id):
            return
        key = (self.session_id, str(process_id))
        if method == "item/started":
            started_at_ms = getattr(payload, "started_at_ms", None)
            started_at = started_at_ms / 1000 if isinstance(started_at_ms, (int, float)) else time.time()
            command = getattr(inner, "command", None)
            self._track_shell(key, started_at, command if isinstance(command, str) else None)
            self._schedule_background_work_refresh()
        elif self._forget_shell(key):
            self._schedule_background_work_refresh()

    def _forget_shell(self, key: tuple[str, str]) -> bool:
        self._completion_note_shell_delivery(f"{key[0]}:{key[1]}", "terminal")
        self._drop_shell_notice_key(f"{key[0]}:{key[1]}")
        removed = self._live_shells.pop(key, None) is not None
        self._completion_note_shell_delivery(f"{key[0]}:{key[1]}", "settled")
        return removed

    def _track_shell(self, key: tuple[str, str], started_at: float, command: str | None = None) -> None:
        current = self._live_shells.get(key)
        if current is not None and current.started_at == started_at:
            return
        self._live_shells[key] = _TrackedShell(started_at, command, self._completion_next_shell_generation())
        if self._first_shell_started_at is None or started_at < self._first_shell_started_at:
            self._first_shell_started_at = started_at

    def _prune_recently_ended_shells(self) -> None:
        cutoff = time.monotonic() - _RECENTLY_ENDED_SHELL_SECONDS
        for key, ended_at in list(self._recently_ended_shells.items()):
            if ended_at < cutoff:
                del self._recently_ended_shells[key]

    async def notify_shells_started(self, thread_id: str, processes: dict[str, float]) -> None:
        """Relay from the watcher: a subagent's outputs announced these processes.

        ``processes`` maps each process id to the epoch time of the output
        announcing it; the start is taken as
        ``_RELAYED_SHELL_START_MARGIN_SECONDS`` before, so the process-table
        probe never takes the real, earlier spawn for someone else's.
        Idempotent: a
        poll re-announcing a tracked process changes nothing, and a process
        whose end was relayed a moment ago stays gone.
        """
        self._prune_recently_ended_shells()
        added = []
        for process_id, announced_at in processes.items():
            key = (thread_id, process_id)
            if key in self._live_shells or key in self._recently_ended_shells:
                continue
            self._track_shell(key, announced_at - _RELAYED_SHELL_START_MARGIN_SECONDS)
            added.append(process_id)
        if added:
            self._logger.debug(
                "Codex session %s: background shell(s) %s of subagent %s started (%d live)",
                self.session_id, ", ".join(added), thread_id, len(self._live_shells),
            )
            self._schedule_background_work_refresh()

    async def notify_shells_exited(
        self, thread_id: str, process_ids: list[str], *, completed_refs: tuple[ShellExitEvidence, ...] = (),
    ) -> None:
        """Relay from the watcher: these processes of ``thread_id`` exited.

        The only end signal for a process that outlives its turn (Codex writes
        its completed ``CommandExecution`` item to the rollout, but no stream
        is listening any more), and for any subagent's process. Recorded even
        for a process not tracked (yet): its announcement may be written
        just after. Idempotent — the live ``item/completed`` of an in-turn
        exit already dropped the entry.
        Capture current root result identities before removal can reconsider.
        """
        self._prune_recently_ended_shells()
        now = time.monotonic()
        changed = False
        ignored: set[str] = set()
        if thread_id == self.session_id:
            for evidence in completed_refs:
                if (evidence.scope.provider != self.provider.value
                        or self._completion_storage_incarnation not in (None, evidence.scope.storage_incarnation)
                        or self._completion_history_epoch not in (None, evidence.scope.history_epoch)):
                    ignored.add(evidence.process_id)
                elif evidence.process_id in process_ids and self.completion_controller.is_open:
                    self._completion_tool_refs[evidence.ref] = None
        for process_id in process_ids:
            if process_id in ignored:
                continue
            key = (thread_id, process_id)
            self._recently_ended_shells[key] = now
            if self._forget_shell(key):
                changed = True
        if changed:
            self._logger.debug(
                "Codex session %s: background shell(s) %s of thread %s exited (%d live)",
                self.session_id, ", ".join(process_ids), thread_id, len(self._live_shells),
            )
            self._schedule_background_work_refresh()

    def has_live_shells(self) -> bool:
        """Whether any unified-exec process is still tracked as running."""
        return bool(self._live_shells)

    def shell_probe(self) -> tuple[int, float] | None:
        """``(app_server_pid, since)`` for :func:`command_processes_may_run`, or ``None``.

        Read on the loop; the probe itself runs in a thread.
        """
        pid = self.get_pid()
        if pid is None or not self._live_shells or self._first_shell_started_at is None:
            return None
        return pid, self._first_shell_started_at - _SHELL_PROBE_MARGIN_SECONDS

    def drop_gone_shells(self, probed_at: float, keys: Collection[tuple[str, str]] | None = None) -> bool:
        """Drop the shells a probe at ``probed_at`` proved gone; on the loop only.

        The safety net for a process killed without an end event (an
        interrupt, Codex's own cap on open processes): the probe found no
        candidate process at all, so none of the shells tracked by then can
        still run. A shell started less than
        ``_SHELL_RECONCILE_MIN_AGE_SECONDS`` before the probe is kept (its
        process may not be spawned yet), and so is one tracked after it.
        ``keys`` is the snapshot of the tracked keys taken before the probe
        (spec §5.4): a shell tracked while the probe ran is never dropped.
        Returns whether anything was dropped; the caller publishes.
        """
        cutoff = probed_at - _SHELL_RECONCILE_MIN_AGE_SECONDS
        dropped = [
            key for key, tracked in list(self._live_shells.items())
            if tracked.started_at <= cutoff and (keys is None or key in keys)
        ]
        for key in dropped:
            self._forget_shell(key)
        if dropped:
            self._logger.info(
                "Codex session %s: dropped %d tracked shell(s), no command process runs any more (%s)",
                self.session_id, len(dropped), ", ".join(f"{t}:{p}" for t, p in dropped),
            )
        return bool(dropped)

    def live_shell_keys(self) -> set[tuple[str, str]]:
        return set(self._live_shells)

    def _shell_notice_live_keys(self) -> set[str]:
        return {f"{thread_id}:{process_id}" for thread_id, process_id in self._live_shells}

    def completion_shell_snapshot(self) -> tuple[dict, ...]:
        from datetime import UTC, datetime

        facts = {shell.key: shell for shell in self._shell_notice_snapshot().shells}
        return tuple({"key": f"{thread_id}:{process_id}",
            "owner": "root" if thread_id == self.session_id else "subagent", "command": tracked.command,
            "description": facts[f"{thread_id}:{process_id}"].description,
            "started_at": datetime.fromtimestamp(tracked.started_at, tz=UTC).isoformat(),
            "start_line": None, "owner_ref": None if thread_id == self.session_id else thread_id,
            "generation": tracked.generation, "output_path": None, "tool_id": None}
            for (thread_id, process_id), tracked in self._live_shells.items() if f"{thread_id}:{process_id}" in facts)

    def _completion_root_delivery_idle(self) -> bool:
        return not self._has_actual_turn_work()

    def _completion_reconsider_if_settled(self) -> None:
        self._completion_reconsider_after_delivery()

    def provider_idle(self) -> bool:
        """Whether the Codex thread runs nothing, whatever state TwiCC displays.

        TwiCC can display ``ASSISTANT_TURN`` while the SDK has no turn: the
        subagent hold, or a logical turn that completion keeps open after the
        physical turn ended (an ending rejected for a live shell, a confirmation
        still pending). Read by the shell notice, the shell reconciliation and
        the hardcoded-command gate.
        """
        if self.state in (AgentState.STARTING, AgentState.DEAD):
            return False
        if self.state == AgentState.USER_TURN or self.in_subagent_hold():
            return True
        return self._completion_enabled and not self._has_actual_turn_work() and not self._manual_compaction

    def _shell_notice_idle(self) -> bool:
        """Spec §3.1, Codex predicate: the real state, not the displayed one."""
        return (
            self.provider_idle()
            and not self.in_goal_continuation()
            and not self._manual_compaction
            and not self.pending_requests
        )

    def shell_notice_state(self) -> ShellNoticeState | None:
        if self.state == AgentState.DEAD or getattr(self, "ephemeral", False):
            return None
        return self._shell_notice_snapshot()

    def _shell_notice_snapshot(self) -> ShellNoticeState:
        """Share owner facts without applying notice delivery eligibility."""
        now = time.time()
        shells: list[ShellInfo] = []
        for (thread_id, process_id), tracked in self._live_shells.items():
            key = f"{thread_id}:{process_id}"
            if thread_id == self.session_id:
                owner, owner_ref, running, ended = ShellOwner.MAIN, None, False, None
            elif thread_id in self._subagent_paths:
                owner = ShellOwner.SUBAGENT
                owner_ref = self._subagent_paths[thread_id] or thread_id
                running = thread_id in self._live_subagents
                ended = self._subagent_run_ended_at.get(thread_id)
            else:
                owner, owner_ref, running, ended = ShellOwner.UNRESOLVED, None, False, None
            raw = ShellInfo(
                key=key, shell_id=process_id, tool_use_id=None, owner=owner, owner_ref=owner_ref,
                owner_label=None, owner_spawner_ref=None, owner_run_ended_at=ended, owner_running=running,
                description=None, command=tracked.command, output_path=None, started_at=tracked.started_at,
            )
            merged = merge_resolution(raw, self._shell_notice_resolutions.get(key), now=now, claude_live=None)
            if merged is not None:
                shells.append(merged)
        return ShellNoticeState(
            idle=self._shell_notice_idle(),
            shells=shells,
            any_subagent_running=bool(self._live_subagents),
            last_subagent_run_end=max(self._subagent_run_ended_at.values(), default=0.0),
        )

    def shell_notice_lookups(self, keys: Collection[str], now: float) -> list[ShellLookup]:
        lookups = []
        for thread_id, process_id in self._live_shells:
            key = f"{thread_id}:{process_id}"
            if key not in keys or thread_id == self.session_id or thread_id in self._subagent_paths:
                continue
            if needs_lookup(self._shell_notice_resolutions.get(key), codex=True, now=now):
                lookups.append(ShellLookup(key=key, tool_use_id=None, owner_id=thread_id, codex=True))
        return lookups

    def current_background_work(self) -> dict | None:
        return build_background_work(
            subagents=len(self._live_subagents),
            shells=len(self._live_shells),
            goal=self._goal_continuation_active,
        )

    async def _refresh_subagent_wait_label(self) -> None:
        """Say the parent blocks on ``wait_agent``, with a count when there is one.

        Codex holds the turn open on its own here (the call blocks inside
        the turn), so the state is already ``ASSISTANT_TURN`` — what is
        missing is *why*, since Codex streams no tool activity and the
        frontend would otherwise show a bare "thinking" for the whole
        wait. Same channel and wording as Claude Code's
        ``_refresh_waiting_label``.

        The count is the tracked children minus the ones the run model
        already reads as finished, so a sequence of one-agent waits
        reads "1 subagent" each time instead of accumulating. With nothing
        live the label drops the count and reads a bare "waiting" — a
        stale count would be worse than none, and both ways to get there
        are honest as "waiting": every child already finished, or the wait
        was issued with no child at all (the model reaching for
        ``wait_agent`` as a sleep, which nothing can wake before its own
        ``timeout_ms``).
        """
        await self._prune_finished_subagents()
        self._subagent_wait_label_active = True
        # Same composition as the snapshot path — one source, one wording.
        label = self.current_status_label()
        if label is not None:
            await self._broadcast_process_label(label, self.current_status_label_ui_message())

    def current_status_label(self) -> str | None:
        # Recomputed, never stored: the count is read off the live set at the
        # moment a client asks. A manual /compact owns the line while it runs
        # (its own synthetic turn), otherwise the label only exists while the
        # agent blocks on ``wait_agent`` or is parked in the subagent hold —
        # any other moment, what Codex is doing speaks for itself. A pending
        # model-request retry wins over both: the wait is the news.
        if (retry := self._current_retry_label()) is not None:
            return retry[0]
        if self._manual_compaction:
            return "compacting"
        if not (self._subagent_wait_label_active or self._subagent_hold_active):
            return None
        count = len(self._live_subagents)
        if not count:
            return "waiting"
        return f"waiting for {count} subagent{'s' if count > 1 else ''}"

    def current_status_label_ui_message(self) -> dict | None:
        """Describe TwiCC's status from state, without parsing its English label."""
        if (retry := self._current_retry_label()) is not None:
            return retry[1]
        if self._manual_compaction:
            return ui_message("backend.codex.compacting")
        if not (self._subagent_wait_label_active or self._subagent_hold_active):
            return None
        count = len(self._live_subagents)
        if not count:
            return ui_message("backend.codex.waiting")
        return ui_message("backend.codex.waitingForSubagents", {"count": count}, count=count)

    async def _clear_subagent_wait_label(self) -> None:
        """Drop the waiting label if it is currently shown (no-op otherwise)."""
        if not self._subagent_wait_label_active:
            return
        self._subagent_wait_label_active = False
        await self._broadcast_process_label("")

    # ------------------------------------------------------------------
    # Model-request retries (see ``sampling_retry``)
    # ------------------------------------------------------------------

    # Read schedule of Codex's log database (``_watch_sampling_retries``). The
    # first read waits for this much model silence; each read that finds
    # nothing doubles the wait before the next one. A streaming turn, or one
    # that runs a tool, never reads.
    _RETRY_FIRST_READ_SILENCE: ClassVar[float] = 60.0
    # After a known retry time, one read this much later tells whether the
    # new attempt failed again.
    _RETRY_RECHECK_SECONDS: ClassVar[float] = 15.0
    # Clock gap between a stream announcement and its log row.
    _RETRY_SAME_ANNOUNCE_SECONDS: ClassVar[float] = 2.0
    # Follow-up read after an announcement whose log row was not written yet.
    _RETRY_ANNOUNCE_FOLLOWUP_SECONDS: ClassVar[float] = 3.0

    def _current_retry_label(self) -> tuple[str, dict] | None:
        """The retry label due now, or ``None`` (no retry, or its delay is over)."""
        retry = self._sampling_retry
        if retry is None or not self._sampling_turn_open:
            return None
        return retry_label(retry, time.time())

    async def _broadcast_process_label(self, label: str, ui_message: dict | None = None) -> None:
        """Broadcast a status label; a due retry label wins over any other.

        Compaction and subagent paths broadcast their own labels. Routing every
        broadcast through here keeps the retry on screen while it is due, and
        keeps ``_sampling_retry_label`` equal to the retry label on screen.
        """
        retry = self._current_retry_label()
        if retry is not None:
            label, ui_message = retry
        self._sampling_retry_label = retry[0] if retry is not None else None
        await super()._broadcast_process_label(label, ui_message)

    async def _publish_retry_label(self) -> None:
        """Broadcast the status label when the retry part of it changed.

        A retry label replaces the line. When it goes away, the line falls
        back to what remains (compaction, subagent wait), or to no override.
        """
        retry = self._current_retry_label()
        label = retry[0] if retry is not None else None
        if label == self._sampling_retry_label:
            return
        self._sampling_retry_label = label
        if retry is not None:
            await self._broadcast_process_label(*retry)
            return
        remaining = self.current_status_label()
        if remaining is not None:
            await self._broadcast_process_label(remaining, self.current_status_label_ui_message())
        else:
            await self._broadcast_process_label("")

    async def _note_sampling_retry(self, retry: SamplingRetry) -> None:
        """Record a retry newer than the known one, log it and show it.

        The log database also records the retries that the stream announces,
        with their delay, at about the same instant. A logged retry therefore
        also replaces a delay-less one announced up to
        ``_RETRY_SAME_ANNOUNCE_SECONDS`` later.
        """
        current = self._sampling_retry
        if current is not None and current.announced_at >= retry.announced_at and not (
            current.retry_at is None and retry.retry_at is not None
            and current.announced_at - retry.announced_at <= self._RETRY_SAME_ANNOUNCE_SECONDS
        ):
            return
        self._sampling_retry = retry
        delay = "" if retry.retry_at is None else f" in {retry.retry_at - retry.announced_at:.0f}s"
        self._logger.warning(
            "Codex session %s: model request failed (HTTP status %s), retry %s/%s%s",
            self.session_id, retry.status if retry.status is not None else "unknown",
            retry.attempt if retry.attempt is not None else "?",
            retry.max_attempts if retry.max_attempts is not None else "?", delay,
        )
        await self._publish_retry_label()

    def _reset_retry_reads(self, now: float) -> None:
        """Start a new silence: the first read waits ``_RETRY_FIRST_READ_SILENCE``."""
        self._model_quiet_since = now
        self._retry_read_gap = self._RETRY_FIRST_READ_SILENCE
        self._retry_next_read = now + self._RETRY_FIRST_READ_SILENCE

    def _request_retry_read(self) -> None:
        """Read the log database now (Codex announced a retry without its delay).

        A flag, not a time: a request made during a read must survive the
        schedule that read writes when it ends.
        """
        self._retry_read_requested = True
        if self._retry_wake is not None:
            self._retry_wake.set()

    async def _note_model_output(self) -> None:
        """The model spoke: any retry is over, and a new silence starts."""
        self._reset_retry_reads(time.time())
        if self._sampling_retry is not None:
            self._sampling_retry = None
            await self._publish_retry_label()

    def _open_sampling_turn(self) -> None:
        """A turn started: reset the retry state and start the watcher."""
        self._sampling_turn_open = True
        self._sampling_retry = None
        self._retry_read_requested = False
        self._reset_retry_reads(time.time())
        # An ephemeral run has no live status line.
        if getattr(self, "ephemeral", False):
            return
        task = self._sampling_retry_task
        if task is None or task.done():
            self._retry_wake = asyncio.Event()
            self._sampling_retry_task = self._spawn(
                self._watch_sampling_retries(), name=f"sampling-retry-{self.session_id}",
            )

    async def _close_sampling_turn(self) -> None:
        """The turn ended: drop the retry and its label, and let the watcher end."""
        self._sampling_turn_open = False
        self._sampling_retry = None
        if self._retry_wake is not None:
            self._retry_wake.set()
        await self._publish_retry_label()

    def _stop_sampling_retry_watch(self) -> None:
        """Forget the retry state and cancel the watcher (agent stop or death)."""
        self._sampling_turn_open = False
        self._sampling_retry = None
        self._sampling_retry_label = None
        self._retry_read_requested = False
        task = self._sampling_retry_task
        self._sampling_retry_task = None
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()

    async def _wait_retry_wake(self, timeout: float) -> None:
        """Sleep up to ``timeout``; a retry announcement or the turn end wakes it."""
        if self._retry_read_requested:
            return
        self._retry_wake.clear()
        try:
            await asyncio.wait_for(self._retry_wake.wait(), timeout=timeout)
        except TimeoutError:
            pass

    async def _watch_sampling_retries(self) -> None:
        """Read Codex's log database only when a retry is likely.

        Codex never announces the first retry of a model request on the
        stream, so the log database is the only way to see it. The task
        sleeps until ``_retry_next_read``, which every model output pushes
        back (no I/O while the model streams):

        - after ``_RETRY_FIRST_READ_SILENCE`` of silence, then after a doubled
          wait each time a read finds nothing;
        - at once when the stream announces a retry without its delay, and
          once more ``_RETRY_ANNOUNCE_FOLLOWUP_SECONDS`` later if Codex had not
          written its log row yet;
        - ``_RETRY_RECHECK_SECONDS`` after a known retry time. The label stays
          on screen until that read (up to 15 s after the retry time).

        No read while a tool runs: the model is not sampling.
        """
        try:
            while self._sampling_turn_open and self.state != AgentState.DEAD:
                wait = 0.0 if self._retry_read_requested else self._retry_next_read - time.time()
                if wait > 0:
                    await self._wait_retry_wake(wait)
                    continue
                requested = self._retry_read_requested
                self._retry_read_requested = False
                since = self._model_quiet_since
                logged = None
                if not self._active_tools:
                    logged = await asyncio.to_thread(latest_logged_retry, self.session_id, since)
                if not self._sampling_turn_open or since != self._model_quiet_since:
                    continue  # the model spoke during the read: a new silence started
                now = time.time()
                if (
                    logged is not None
                    and logged.retry_at is not None
                    and logged.retry_at - logged.announced_at >= MIN_SHOWN_DELAY_SECONDS
                ):
                    await self._note_sampling_retry(logged)
                retry = self._sampling_retry
                if retry is not None and retry.retry_at is not None and retry.retry_at > now:
                    self._retry_read_gap = self._RETRY_FIRST_READ_SILENCE
                    self._retry_next_read = retry.retry_at + self._RETRY_RECHECK_SECONDS
                elif requested and retry is not None and retry.retry_at is None:
                    # Announced without a logged delay yet: Codex may write the
                    # row just after the notification. One follow-up read.
                    self._retry_next_read = now + self._RETRY_ANNOUNCE_FOLLOWUP_SECONDS
                else:
                    if retry is not None and retry.retry_at is not None:
                        # Its time is over and no new failure was logged: the
                        # new attempt is in flight.
                        self._sampling_retry = None
                    self._retry_read_gap *= 2
                    self._retry_next_read = now + self._retry_read_gap
                await self._publish_retry_label()
        except asyncio.CancelledError:
            raise
        except Exception:
            self._logger.warning("Codex session %s: retry watcher failed", self.session_id, exc_info=True)

    async def _ephemeral_finished_subagents(self, child_ids: list[str] | None = None) -> list[str]:
        """Read child runtime state; ephemeral children have no watcher rows.

        Returns, among ``child_ids`` (default: every tracked child), the
        children whose thread is no longer active.
        """
        stopped = []
        for child_id in tuple(self._live_subagents if child_ids is None else child_ids):
            response = await self._codex._client.thread_read(child_id)
            status = _enum_value(response.thread.status.root.type)
            if status in {"idle", "systemError", "notLoaded"}:
                stopped.append(child_id)
        return stopped

    async def _watch_ephemeral_subagents(self) -> None:
        """Release a held ephemeral run after its in-memory children settle."""
        try:
            while self._live_subagents and self.state != AgentState.DEAD:
                await asyncio.sleep(0.25)
                stopped = await self._ephemeral_finished_subagents()
                await self.notify_subagents_stopped(stopped)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._handle_error("Could not observe ephemeral subagents", exc=exc,
                                     error_ui_message=ui_message("backend.codex.ephemeralSubagentsUnavailable"))

    async def _prune_finished_subagents(self) -> None:
        """Forget the children that no longer run.

        Called on each ``wait`` call and before each hold decision.
        Watcher-backed: drops the children the run model knows and reads
        as not running (:func:`_stopped_subagent_ids`), so a resumed child
        stays while its run is open and a child with no link yet stays too.
        Ephemeral: drops the children its ``thread_read`` reports idle, no
        DB read. Under ``_subagent_set_lock``, like both relays. Failures
        are swallowed: an over-count in a status label is not worth
        breaking a turn over.
        """
        async with self._subagent_set_lock:
            if not self._live_subagents:
                return
            if getattr(self, "ephemeral", False):
                stopped = await self._ephemeral_finished_subagents()
                for child_id in stopped:
                    if self._live_subagents.pop(child_id, None) is not None:
                        self._note_subagent_run_end(child_id)
                return
            try:
                stopped = await sync_to_async(_stopped_subagent_ids)(self.session_id, list(self._live_subagents))
            except Exception:
                self._logger.warning(
                    "Codex: failed to prune finished subagents for session %s",
                    self.session_id, exc_info=True,
                )
                return
            for session_id in stopped:
                if self._live_subagents.pop(session_id, None) is not None:
                    self._note_subagent_run_end(session_id)
            if stopped:
                self._schedule_background_work_refresh()

    async def _try_arm_subagent_hold(self) -> bool:
        """Hold ASSISTANT_TURN at an idle boundary when spawned subagents still run.

        Called wherever the agent would otherwise settle to USER_TURN (turn
        end, command settles, end-of-compaction). Prunes the live set against
        the watcher's view first, so a stale entry can never hold a turn open
        for a child that already finished. Returns ``True`` when the hold was
        armed (state + label broadcast done — the caller must NOT settle to
        USER_TURN), ``False`` when nothing is running (the flag is dropped and
        the caller settles normally).

        Order matters on arming: the ``process_state`` broadcast goes out
        first (the frontend rebuilds its process object on it, wiping any
        label), then the label overrides on top.
        """
        await self._prune_finished_subagents()
        self._completion_holds_changed(self._completion_assistant_holds())
        if self.state == AgentState.DEAD or self._has_actual_turn_work():
            return False
        if not self._live_subagents:
            self._subagent_hold_active = False
            return False
        self._subagent_hold_active = True
        if getattr(self, "ephemeral", False):
            task = self._ephemeral_subagent_task
            if task is None or task.done():
                self._ephemeral_subagent_task = self._spawn(
                    self._watch_ephemeral_subagents(), name=f"ephemeral-children-{self.session_id}",
                )
        self._logger.info(
            "Codex session %s: idle boundary with %d subagent(s) still running "
            "— holding ASSISTANT_TURN (%s)",
            self.session_id,
            len(self._live_subagents),
            ", ".join(
                f"{tid} ({path})" if path else tid
                for tid, path in self._live_subagents.items()
            ),
        )
        self._set_state(AgentState.ASSISTANT_TURN)
        self.last_activity = time.time()
        await self._notify_state_change()
        label = self.current_status_label()
        if label is not None:
            await self._broadcast_process_label(label, self.current_status_label_ui_message())
        return True

    def in_subagent_hold(self) -> bool:
        """Whether the agent is parked in the subagent hold (no active turn).

        Read by the manager to let hardcoded commands (``/compact``, …)
        through during the hold — from the SDK's perspective the thread is
        as idle as in USER_TURN, only TwiCC's state says otherwise.
        """
        return self._subagent_hold_active

    async def notify_subagents_stopped(self, agent_ids: list[str]) -> None:
        """Relay from the watcher: runs of these spawned subagents ended.

        The root's SDK stream carries a ``completed`` item for most run
        ends, but not for every one (a ``FINAL_ANSWER`` only, a child's own
        turn end, an owner abort), so the watcher forwards the batch's stop
        step here. Under ``_subagent_set_lock``, like the resume relay and
        the prune. Watcher-backed: the payload is re-checked against the run
        model read inside the lock, and only the tracked children that are
        known and not running leave (an older stop relay that runs after a
        newer resume keeps the resumed child). When that read fails, one
        delayed retry of the same relay is scheduled (the child is never
        dropped on an error: it may still run). Ephemeral (no watcher rows):
        the ids come from ``thread_read`` (:meth:`_watch_ephemeral_subagents`)
        and leave as given, no DB read — except an id whose thread reads
        active again under the lock (an ``interacted`` item re-added it
        between the poll and this relay). Then:

        - a real turn is running → it owns the state; just refresh the
          in-turn ``wait_agent`` label's count if one is shown;
        - parked in the hold with children left → refresh the label count;
        - parked in the hold with nothing left → release: settle USER_TURN.
        """
        await self._apply_subagents_stopped(agent_ids, retry_on_error=True)

    async def _retry_subagents_stopped(self, agent_ids: list[str]) -> None:
        """The one delayed retry of a stop relay whose run-model read failed."""
        await asyncio.sleep(_STOPPED_RELAY_RETRY_DELAY)
        await self._apply_subagents_stopped(agent_ids, retry_on_error=False)

    async def _apply_subagents_stopped(self, agent_ids: list[str], *, retry_on_error: bool) -> None:
        """Body of :meth:`notify_subagents_stopped`, under ``_subagent_set_lock``."""
        async with self._subagent_set_lock:
            tracked = [agent_id for agent_id in dict.fromkeys(agent_ids) if agent_id in self._live_subagents]
            if not tracked:
                return
            if getattr(self, "ephemeral", False):
                # Re-check under the lock: an ``interacted`` item may have
                # re-added a child the poll saw idle, and it now runs again.
                stopped = await self._ephemeral_finished_subagents(tracked)
            else:
                try:
                    stopped = await sync_to_async(_stopped_subagent_ids)(self.session_id, tracked)
                except Exception:
                    self._logger.warning(
                        "Codex: failed to check stopped subagents for session %s%s",
                        self.session_id, " — retrying once" if retry_on_error else "", exc_info=True,
                    )
                    if retry_on_error:
                        task = self._spawn(
                            self._retry_subagents_stopped(tracked),
                            name=f"subagents-stopped-retry-{self.session_id}",
                        )
                        self._subagent_stop_retry_tasks.add(task)
                        task.add_done_callback(self._subagent_stop_retry_tasks.discard)
                    return
            changed = False
            for agent_id in stopped:
                if self._live_subagents.pop(agent_id, None) is not None:
                    self._note_subagent_run_end(agent_id)
                    changed = True
            if not changed or self.state == AgentState.DEAD:
                return
            self._schedule_background_work_refresh()

            self._completion_holds_changed(self._completion_assistant_holds())
            if self._has_actual_turn_work():
                if self._subagent_wait_label_active:
                    label = self.current_status_label()
                    if label is not None:
                        await self._broadcast_process_label(label, self.current_status_label_ui_message())
                return

            if self._manual_compaction or self._goal_continuation_active:
                # A manual ``/compact`` or a ``/goal`` continuation owns the
                # state right now (both park ASSISTANT_TURN without a
                # ``_current_turn``). Its own settle — ``notify_compacted`` /
                # ``notify_goal_continuation_stopped`` — re-runs the hold
                # decision and will find the pruned set.
                return

            if not self._subagent_hold_active:
                return

            if self._live_subagents:
                label = self.current_status_label()
                if label is not None:
                    await self._broadcast_process_label(label, self.current_status_label_ui_message())
                return

            self._logger.info(
                "Codex session %s: last held subagent finished — back to USER_TURN",
                self.session_id,
            )
            self._subagent_hold_active = False
            self._completion_holds_changed(self._completion_assistant_holds())
            await self._broadcast_process_label("")

    async def notify_subagents_resumed(self, agents: list[tuple[str, str]]) -> None:
        """Relay from the watcher: run-opening interactions resumed these subagents.

        The stream's ``interacted`` item cannot tell a ``followup_task``
        from a ``send_message``, so only the watcher knows a child runs
        again. ``agents`` are ``(agent_id, agent_path)`` pairs. Under
        ``_subagent_set_lock``, the run model is read inside the lock and
        only the first-level children still running come back
        (:func:`_running_first_level_subagent_ids`): a nested agent never
        reaches the root's stream, and a child whose resumed run already
        ended is not added. On an add, the background work is refreshed and
        the status label too when one is shown (the in-turn ``wait_agent``
        label, or the hold label). The hold itself is never armed here: a
        child resumed after the turn ended counts in the background work
        only. Ephemeral: no-op (no watcher relay fires for it; its
        ``interacted`` items re-add the child).
        """
        if getattr(self, "ephemeral", False):
            return
        async with self._subagent_set_lock:
            if self.state == AgentState.DEAD:
                return
            paths: dict[str, str] = {}
            for agent_id, agent_path in agents:
                if agent_id not in self._live_subagents:
                    paths[agent_id] = agent_path if isinstance(agent_path, str) else ""
            if not paths:
                return
            try:
                running = await sync_to_async(_running_first_level_subagent_ids)(self.session_id, list(paths))
            except Exception:
                self._logger.warning(
                    "Codex: failed to check resumed subagents for session %s",
                    self.session_id, exc_info=True,
                )
                return
            if not running:
                return
            for agent_id in running:
                self._live_subagents[agent_id] = paths[agent_id]
                self._subagent_paths[agent_id] = paths[agent_id]
            self._schedule_background_work_refresh()
            if self.completion_controller.is_open:
                self._subagent_hold_active = not self._has_actual_turn_work()
                self._completion_holds_changed(self._completion_assistant_holds())
            if self._subagent_wait_label_active or self._subagent_hold_active:
                label = self.current_status_label()
                if label is not None:
                    await self._broadcast_process_label(label, self.current_status_label_ui_message())

    async def compact(self) -> None:
        """Kick off a server-side context compaction on the live thread.

        Fire-and-forget at the SDK layer: ``thread.compact()`` issues the
        ``thread/compact/start`` RPC and returns an empty start ack — never a
        completion. So we model the compaction as a synthetic turn: set the
        ``_manual_compaction`` flag, flip to ``ASSISTANT_TURN`` (the input
        gates), then fire the RPC. The synthetic turn ends in
        :meth:`notify_compacted` when the watcher ingests the ``compacted``
        JSONL line, or in :meth:`_compaction_safety_timeout` if it never lands.

        The ``"compacting"`` status label goes out via the shared
        ``_broadcast_process_label`` channel (same mechanism as Claude Code),
        right after the ``ASSISTANT_TURN`` ``process_state``. Order matters:
        the ``process_state`` is broadcast first (the frontend rebuilds its
        process-state object on it, which would wipe a label set earlier),
        then the label overrides on top — and a placeholder already on screen
        only re-renders the new label thanks to ``workingStatusKey`` (see
        ``recomputeVisualItems``), since the stabilizer ignores ``_parsedContent``.
        """
        self._note_main_turn_opening()
        self._logger.info(
            "Codex /compact: starting manual compaction for session %s", self.session_id,
        )
        self._manual_compaction = True
        # The summary is a model request too: watch its retries.
        self._open_sampling_turn()
        self._completion_holds_changed(self._completion_assistant_holds())
        self._set_state(AgentState.ASSISTANT_TURN)
        self.last_activity = time.time()
        await self._notify_state_change()
        await self._broadcast_process_label("compacting", ui_message("backend.codex.compacting"))
        # Give the manual /compact a persistent transcript line. The compaction
        # RPC writes only the ``compacted`` summary (the divider), never a "the
        # user asked to compact" line, so without this the command survives only
        # as the transient optimistic bubble (retired on completion). Inject it
        # BEFORE the RPC so it lands ahead of the summary on disk; best-effort —
        # a failed injection must never block the compaction itself. The compute
        # relabels the injected line into a real user_message (see the Codex
        # compute's ``_injected_command_text``).
        try:
            await self._thread.inject_user_message("/compact")
        except Exception:
            self._logger.warning(
                "Codex /compact: failed to inject the transcript line for session %s",
                self.session_id, exc_info=True,
            )
        try:
            await self._thread.compact()
        except Exception as e:
            # The RPC failed to even start — unwind the synthetic turn through
            # the same path as a normal completion (back to USER_TURN AND
            # retire the optimistic /compact bubble), then surface as
            # RuntimeError so the WS handler turns it into a clean ``error``
            # frame (its except clause only catches RuntimeError). Never
            # swallowed. The timeout task isn't armed yet, so there's nothing
            # to cancel.
            self._logger.warning(
                "Codex compact failed to start for session %s: %s",
                self.session_id, e,
            )
            await self.notify_compacted()
            raise CodexUiRuntimeError(f"Compaction failed: {e}", "backend.codex.compactionFailed",
                                    {"diagnostic": str(e)}, cause=e) from e
        # Arm the safety net: end the synthetic turn after a generous delay if
        # the ``compacted`` line never lands (server-side failure).
        self._compaction_timeout_task = self._spawn(
            self._compaction_safety_timeout(),
            name=f"codex-compact-timeout-{self.session_id}",
        )

    async def notify_compacted(self) -> None:
        """End a manual compaction's synthetic turn (called when ``compacted`` lands).

        Routed here from the watcher via the manager. Neutral entry point: it
        is the agent that knows, via ``_manual_compaction``, whether this
        ``compacted`` line concludes a ``/compact`` it triggered (→ leave
        ``ASSISTANT_TURN`` and tell the frontend to drop the optimistic
        ``/compact`` bubble) or an auto-compaction it never owned (→ no-op).
        Also a no-op once ``DEAD`` (a tear-down may race the watcher).
        """
        if not self._manual_compaction or self.state == AgentState.DEAD:
            return
        self._manual_compaction = False
        self._cancel_compaction_timeout()
        await self._close_sampling_turn()
        self._logger.info(
            "Codex /compact: compaction finished for session %s — back to USER_TURN",
            self.session_id,
        )
        # A ``/compact`` issued during the subagent hold settles back INTO the
        # hold, not to USER_TURN — the children it was waiting on are still
        # running.
        await self._settle_after_command(AgentState.USER_TURN, "manual_compaction_done")

    async def _compaction_safety_timeout(self) -> None:
        """Force-end a manual compaction if its ``compacted`` line never lands.

        See :data:`COMPACTION_SAFETY_TIMEOUT_S`. A clean conclusion via
        :meth:`notify_compacted` cancels this task; if it fires anyway, the
        flag is still set and we end the synthetic turn ourselves.
        """
        try:
            await asyncio.sleep(COMPACTION_SAFETY_TIMEOUT_S)
        except asyncio.CancelledError:
            return
        if self._manual_compaction:
            self._logger.warning(
                "Codex /compact: no 'compacted' line after %ds for session %s — "
                "forcing USER_TURN",
                COMPACTION_SAFETY_TIMEOUT_S, self.session_id,
            )
            await self.notify_compacted()

    def _cancel_compaction_timeout(self) -> None:
        """Cancel the pending compaction safety-timeout task, if any.

        No-op if the canceller is the timeout task itself (it just fired and
        is calling back into ``notify_compacted``) — cancelling our own task
        mid-run would raise ``CancelledError`` into this very coroutine.
        """
        task = self._compaction_timeout_task
        self._compaction_timeout_task = None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    # ------------------------------------------------------------------
    # ``/goal`` — set / clear the thread's Codex goal
    # ------------------------------------------------------------------

    def capture_move_boundary(self):
        return self._goal_monitor.state.current_turn() if self._goal_monitor else None

    async def prepare_move_boundary(self, reservation):
        """Pause native continuation before waiting for the current physical turn."""
        from twicc.agent.session_move_gate import GateError

        async with self._goal_change_lock:
            goal = await self._thread.goal_get()
            if goal is None or goal.status != ThreadGoalStatus.active:
                return
            # The server may apply a pause even if its reply never arrives.
            # Finish reads back the original goal before it attempts any resume.
            reservation.paused_goal = (self._goal_revision, goal)
            paused = await self._thread.set_automatic_goal_status("paused")
            if (paused is None or paused.status != ThreadGoalStatus.paused
                    or (paused.created_at, paused.objective, paused.token_budget)
                    != (goal.created_at, goal.objective, goal.token_budget)):
                raise GateError("move_changed")
            physical_turn = self.capture_move_boundary()
            if physical_turn and physical_turn != reservation.boundary:
                raise GateError("move_changed")

    async def resume_move_goal(self, reservation):
        """Restore the exact paused goal only while its native identity still matches."""
        revision, paused_goal = reservation.paused_goal
        async with self._goal_change_lock:
            goal = await self._thread.goal_get()
            if (reservation.superseded_goal or self._goal_revision != revision
                    or goal is None or goal.status != ThreadGoalStatus.paused
                    or (goal.created_at, goal.objective, goal.token_budget)
                    != (paused_goal.created_at, paused_goal.objective, paused_goal.token_budget)):
                return
            # Subscribe before the RPC. The SDK can emit turn/started before its ACK.
            new_monitor = self._goal_monitor is None
            if new_monitor:
                self._goal_monitor = GoalContinuation(self._codex, self._thread.id)
            monitor = self._goal_monitor
            monitor.command_done.clear()
            try:
                await self._thread.set_automatic_goal_status("active")
                self._goal_continuation_active = True
                self._set_state(AgentState.ASSISTANT_TURN)
                if self._turn_task is None or self._turn_task.done():
                    self._turn_task = self._spawn(self._run_goal_continuation(monitor))
                await self._notify_state_change()
            except BaseException:
                if new_monitor:
                    monitor.close()
                    self._goal_monitor = None
                raise
            finally:
                monitor.command_done.set()

    async def run_goal_command(self, args: str) -> None:
        async with self._goal_change_lock:
            self._goal_revision += 1
            await self._run_goal_command_locked(args)

    async def _run_goal_command_locked(self, args: str) -> None:
        """Keep goal completion from settling in the middle of a goal command."""
        monitor = self._goal_monitor
        if monitor is not None:
            monitor.command_done.clear()
        try:
            await self._apply_goal_command(args)
        finally:
            if monitor is not None:
                monitor.command_done.set()
            if self._goal_monitor is not None:
                self._goal_monitor.command_done.set()

    async def _apply_goal_command(self, args: str) -> None:
        """Apply a user ``/goal`` command captured by the manager.

        Two forms, mirroring the Codex CLI surface TwiCC ports:

        - ``/goal clear`` (exact, case-insensitive) — delete the thread's goal.
        - ``/goal <objective>`` — create or update the goal's objective.

        A bare ``/goal`` (no argument) is a usage error: TwiCC's goal surface
        is set/clear only — there is no status view to fall back on (a full
        view is deliberately out of scope here). The CLI's ``/goal clear the
        backlog`` ambiguity does not arise: only the exact token ``clear``
        clears; ``clear <more text>`` is an objective.

        The goal RPCs themselves are instant, but their *effect* on the session
        state differs:

        - ``/goal clear`` prevents future continuation turns. An existing
          turn keeps running until its completion notification arrives.
        - Failure leaves an existing continuation usable; otherwise idle.
        - ``/goal <objective>`` → ``ASSISTANT_TURN``: setting an active goal
          makes Codex autonomously run a "continuation" turn to pursue it (the
          app-server starts AND drives it; TwiCC does not). Marking the session
          ASSISTANT_TURN lets the frontend show it working and stream the
          continuation's messages live. The SDK goal route tracks its physical
          turns and settles after both the goal and the last turn have ended.

        Either way the optimistic ``/goal`` bubble is dropped (see
        :meth:`_settle_after_command`). On failure the agent is left usable and
        the error surfaces as a ``RuntimeError`` for a clean, retry-able frame.
        """
        try:
            objective = args.strip()
            if not objective:
                raise CodexUiRuntimeError("Usage: /goal <objective>  or  /goal clear", "backend.codex.goalUsage")
            if objective.lower() == "clear":
                await self._thread.goal_clear()
                # Clearing prevents future continuations but does not end the active turn.
                settle_state = (
                    AgentState.ASSISTANT_TURN if self._goal_monitor is not None else AgentState.USER_TURN
                )
                self._goal_continuation_active = self._goal_monitor is not None
                # ``/goal clear`` writes nothing to the rollout (the clear RPC
                # only emits a wire-only notification), so — unlike a set, whose
                # transcript line comes free from Codex's goal-context injection
                # — inject a synthetic ``/goal clear`` user message ourselves so
                # the command shows in the transcript. Best-effort: the clear
                # already succeeded; a failed injection just loses the line. The
                # compute relabels the injected line as a user_message.
                try:
                    await self._thread.inject_user_message("/goal clear")
                except Exception as e:
                    self._logger.warning(
                        "Codex /goal clear: failed to inject transcript line "
                        "for session %s: %s",
                        self.session_id, e,
                    )
            else:
                await self._set_goal(objective)
                # The monitor follows runtime-owned turns without starting
                # them. Keep the session working across continuation boundaries.
                self._goal_continuation_active = True
                settle_state = AgentState.ASSISTANT_TURN
        except Exception as e:
            self._logger.warning(
                "Codex /goal failed for session %s: %s", self.session_id, e,
            )
            self._goal_continuation_active = self._goal_monitor is not None
            await self._settle_after_command(
                AgentState.ASSISTANT_TURN if self._goal_monitor is not None else AgentState.USER_TURN,
                "goal_command_done",
            )
            if isinstance(e, RuntimeError):
                raise
            raise CodexUiRuntimeError(f"/goal failed: {e}", "backend.codex.goalFailed", {"diagnostic": str(e)}, cause=e) from e
        if self._goal_monitor is not None and (self._turn_task is None or self._turn_task.done()):
            self._turn_task = self._spawn(self._run_goal_continuation(self._goal_monitor))
        await self._settle_after_command(settle_state, "goal_command_done")

    async def _run_goal_continuation(self, monitor: GoalContinuation) -> None:
        """Stream physical goal turns without starting or interrupting them."""
        self._note_main_turn_opening()
        self._completion_activity()
        self._completion_holds_changed(self._completion_assistant_holds())
        stream = monitor.stream()
        terminal_outcome = "unknown"
        terminal_stop_error = "provider"
        terminal_resume_blocked = False
        try:
            async for event in stream:
                if event.method == "turn/started":
                    self._completion_activity()
                    self._current_turn = TwiccAsyncTurnHandle(self._codex, self._thread.id, event.payload.turn.id)
                    self._current_turn_ready.set()
                elif event.method == "turn/completed":
                    terminal_outcome = _enum_value(event.payload.turn.status)
                    if self._current_turn is not None and self._current_turn.id == event.payload.turn.id:
                        self._current_turn = None
                        self._current_turn_ready.clear()
                await self._handle_stream_event(event)
                if event.method == "turn/completed":
                    self._completion_record_physical_end(
                        event.payload.turn.id, timeline_verified=terminal_outcome == "completed",
                    )
                    self._completion_turn_outcomes.pop(event.payload.turn.id, None)
                    terminal_stop_error, terminal_resume_blocked = self._completion_turn_stop_errors.pop(
                        event.payload.turn.id, ("provider", False))
                if self.state == AgentState.DEAD:
                    return
        except TransportClosedError as exc:
            if self.state != AgentState.DEAD:
                await self._classify_transport_close(exc)
                # The status wait can let another path finish the death.
                if self.state != AgentState.DEAD:
                    self.last_activity = time.time()
                    await self._transition_to_dead()
            return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if self.state != AgentState.DEAD:
                await self._handle_error(f"Goal continuation failed: {e}", exc=e,
                                         error_ui_message=getattr(e, "ui_message", None) or ui_message(
                                             "backend.codex.goalContinuationFailed", {"diagnostic": str(e)}))
            return
        finally:
            await stream.aclose()
            monitor.close()
            owns_monitor = self._goal_monitor is monitor
            if owns_monitor:
                self._goal_monitor = None
                self._current_turn = None
                self._current_turn_ready.clear()
                self._goal_continuation_active = False
                self._completion_holds_changed(self._completion_assistant_holds())
        if not owns_monitor or self.state == AgentState.DEAD:
            return
        exceptional = terminal_outcome in {"interrupted", "failed"}
        if exceptional:
            if terminal_outcome == "failed":
                self._completion_note_stop_error(terminal_stop_error, resume_blocked=terminal_resume_blocked)
            # Close this goal interval at once: a later send opens its own interval.
            await self._completion_finish_immediately("ended" if terminal_outcome == "interrupted" else "provider_error")
        if exceptional or self.state == AgentState.DEAD or self._has_actual_turn_work() or (
            self._turn_task is not None and self._turn_task is not asyncio.current_task()
        ):
            return
        # Native ownership ended in the ``finally`` above; the provider end makes completion eligible.
        self._completion_holds_changed(self._completion_assistant_holds())
        self._completion_provider_ended()
        await self._try_arm_subagent_hold()

    async def _set_goal(self, objective: str) -> None:
        """Create or update the thread's goal from ``/goal <objective>``.

        Reproduces the Codex CLI's replacement semantics on top of the raw
        app-server ``set`` (which only ever edits in place): read the current
        goal; if one exists and is NOT ``active``, clear it first so a brand
        new goal is created; an ``active`` goal is edited in place (objective
        only — its status, budget and counters are preserved). No goal at all
        → ``set`` creates one (``active``, no budget).
        """
        existing = await self._thread.goal_get()
        if existing is not None and existing.status is not ThreadGoalStatus.active:
            await self._thread.goal_clear()
        new_monitor = self._goal_monitor is None
        if new_monitor:
            self._goal_monitor = GoalContinuation(self._codex, self._thread.id)
            self._goal_monitor.command_done.clear()
        self._completion_holds_changed(self._completion_assistant_holds())
        try:
            await self._thread.goal_set(objective)
        except BaseException:
            if new_monitor:
                self._goal_monitor.close()
                self._goal_monitor = None
            raise

    async def _settle_after_command(self, state: AgentState, done_event: str) -> None:
        """Move to ``state`` and tell the frontend a hardcoded command is done.

        Shared tail of the ``/goal`` and ``/plan`` actions. ``state`` is
        ``ASSISTANT_TURN`` when the command left something running (a Codex
        goal continuation) or ``USER_TURN`` when it settled idle (goal clear,
        bare ``/plan``, any failure). The transition also clears any optimistic
        STARTING placeholder from a cold-woken session. Then emit
        ``done_event`` (``goal_command_done`` / ``plan_command_done``) so the
        frontend retires the optimistic command bubble — the command opens no
        turn, so no ``user_message`` JSONL line is guaranteed to do it (the
        injected transcript markers are best-effort). No-op once ``DEAD`` (a
        teardown may race this). A USER_TURN settle lands back in the
        subagent hold instead when spawned children are still running (e.g.
        a ``/goal clear`` issued during the hold).
        """
        if self.state == AgentState.DEAD:
            return
        if self._has_actual_turn_work():
            self._completion_activity()
            self._completion_holds_changed(self._completion_assistant_holds())
            self._set_state(AgentState.ASSISTANT_TURN)
            await self._notify_state_change()
        elif self.completion_controller.is_open:
            await self._try_arm_subagent_hold()
            self._completion_holds_changed(self._completion_assistant_holds())
            if not self._has_actual_turn_work():
                self._completion_provider_ended()
        elif state != AgentState.USER_TURN or not await self._try_arm_subagent_hold():
            self._set_state(state)
            self.last_activity = time.time()
            await self._notify_state_change()
        await self._broadcast_stream_event({
            "type": done_event,
            "session_id": self.session_id,
        })

    def in_goal_continuation(self) -> bool:
        """Whether the agent is parked in a ``/goal`` continuation ASSISTANT_TURN.

        Read by the manager (``has_goal_continuation``) so the watcher only
        pays for a goal-status DB read when it could actually matter.
        """
        return self._goal_continuation_active

    async def notify_goal_continuation_stopped(self) -> None:
        """Settle a ``/goal`` continuation back to USER_TURN (goal left ``active``).

        Routed from the watcher via the manager when persisted goal evidence
        carries a non-``active`` status (a ``thread_goal_updated`` event or a
        successful Goal-tool result). Mirrors
        :meth:`notify_compacted`'s flag guard: act only on a continuation WE
        armed via ``/goal``, never once ``DEAD``, and never while we're driving
        a real turn ourselves (then ``_run_turn`` owns the state — its own
        ``thread_goal_updated`` lines, e.g. an agent ``update_goal`` mid-turn,
        must not yank us out).
        """
        if not self._goal_continuation_active or self.state == AgentState.DEAD:
            return
        if self._current_turn is not None or self._goal_monitor is not None:
            # The wire stream owns completion while a monitor is attached.
            return
        self._logger.info(
            "Codex /goal: continuation ended for session %s — back to USER_TURN",
            self.session_id,
        )
        self._goal_continuation_active = False
        # The continuation may have spawned subagents that outlive it: an
        # idle boundary like any other — hold instead of settling idle.
        self._completion_holds_changed(self._completion_assistant_holds())
        self._completion_provider_ended()
        await self._try_arm_subagent_hold()

    # ------------------------------------------------------------------
    # ``/plan`` — switch the thread into Plan collaboration mode
    # ------------------------------------------------------------------

    def _build_collaboration_mode(self, mode: ModeKind) -> CollaborationMode:
        """Build the wire collaboration-mode object for this session.

        ``settings.model`` is required by the wire shape — use the session's
        resolved SDK model, the same value every ``_run_turn`` re-passes as a
        per-turn override anyway. ``reasoning_effort`` deliberately stays
        ``null`` so Codex's own mode preset / config decides (the ordinary
        turn effort is NOT the Plan-mode effort), and
        ``developer_instructions: null`` means "use the built-in mode
        instructions".

        Raises ``RuntimeError`` when no model resolves: the bundle reaching a
        live agent is resolved to concrete defaults, so that is settings
        drift, not a user-reachable path — but the wire object cannot omit
        ``model``.
        """
        sdk_model = get_provider_helpers(Provider.CODEX).resolve_sdk_model(
            self.agent_settings.selected_model,
        )
        if not sdk_model:
            raise CodexUiRuntimeError("No model resolved for this session", "backend.codex.modelUnresolved")
        return CollaborationMode(
            mode=mode,
            settings=CollaborationModeSettings(
                model=sdk_model,
                reasoning_effort=None,
                developer_instructions=None,
            ),
        )

    async def run_plan_command(self, args: str) -> None:
        """Apply a user ``/plan`` command captured by the manager.

        Switches the thread into Codex's Plan *collaboration mode* — a sticky
        per-thread App Server setting applied to subsequent turns — via
        ``thread/settings/update``. Orthogonal to TwiCC's ``permission_mode``
        (the sandbox/approval axis, untouched here) and to the ``update_plan``
        task tool (plan *progress*, not a mode). Enter-only by design: a
        second bare ``/plan`` re-asserts Plan mode instead of toggling back to
        Default — toggle parity needs a reliable current-mode source first
        (cold resumes and backend restarts lose process-local state; another
        client may have switched the thread), a deliberate follow-up.

        Two forms, mirroring the official Codex clients:

        - ``/plan`` — enter Plan mode, run nothing. A durable ``/plan`` user
          line is injected (best-effort, same mechanism as ``/compact``) so
          the switch survives in the transcript, then the agent settles to
          ``USER_TURN``.
        - ``/plan <prompt>`` — enter Plan mode, then run ``<prompt>`` as a
          normal turn; the literal ``/plan`` prefix never reaches the model.
          The turn writes the real ``user_message`` line itself (which also
          retires the optimistic bubble), so no marker is injected.

        Payload choices (see the 2026-07-16 hand-off) live in
        :meth:`_build_collaboration_mode`.

        On failure the agent settles back to ``USER_TURN`` (never left stuck
        in STARTING/ASSISTANT_TURN from a cold wake) and the error surfaces as
        a ``RuntimeError`` for a clean, retry-able frame.
        """
        try:
            await self._thread.update_settings_with_policy(
                collaboration_mode=self._build_collaboration_mode(ModeKind.plan),
            )
        except Exception as e:
            self._logger.warning(
                "Codex /plan failed for session %s: %s", self.session_id, e,
            )
            await self._settle_after_command(AgentState.USER_TURN, "plan_command_done")
            if isinstance(e, RuntimeError):
                raise
            raise CodexUiRuntimeError(f"/plan failed: {e}", "backend.codex.planFailed", {"diagnostic": str(e)}, cause=e) from e

        self._logger.info(
            "Codex /plan: session %s switched to Plan collaboration mode",
            self.session_id,
        )

        if args:
            self._actual_root_active = True
            self._completion_activity()
            # Inline prompt: the sticky mode is set, now run the prompt as an
            # ordinary turn (same transition dance as ``send`` on an idle
            # agent — this also moves a cold-woken agent out of STARTING).
            self._set_state(AgentState.ASSISTANT_TURN)
            self.last_activity = time.time()
            await self._notify_state_change()
            self._schedule_turn(args, None)
            return

        # Bare ``/plan``: give the mode switch a persistent transcript line.
        # The settings RPC writes nothing to the rollout, so without this the
        # command survives only as the transient optimistic bubble. Best-effort
        # — the mode switch already succeeded; a failed injection just loses
        # the line. The compute relabels the injected line into a real
        # user_message (see the Codex compute's ``_injected_command_text``).
        try:
            await self._thread.inject_user_message("/plan")
        except Exception:
            self._logger.warning(
                "Codex /plan: failed to inject the transcript line for session %s",
                self.session_id, exc_info=True,
            )
        await self._settle_after_command(AgentState.USER_TURN, "plan_command_done")

    async def _run_plan_implementation_turn(self) -> None:
        """The plan prompt's "implement" answer: a human decision, so an external send (spec §3.2)."""
        self._note_external_send()
        await self._run_turn(_PLAN_IMPLEMENTATION_MESSAGE, None)

    async def _prompt_plan_implementation(self) -> None:
        """Post-plan prompt: ask whether to implement the plan just delivered.

        Mirrors the official TUI (``plan_implementation.rs`` +
        ``turn_runtime.rs`` ``maybe_prompt_plan_implementation``): when a turn
        produced a ``plan`` item, ask before settling idle. Runs through the
        standard :class:`PendingRequest` plumbing, so the surface behaves
        exactly like an approval — the agent stays in ASSISTANT_TURN, the
        composer is gated, the answering button shows the sending state, and
        Stop cancels the wait like any other pending request.

        Decisions (validated by the WS layer, ``_build_codex_response``):

        - ``implement`` → switch the thread's collaboration mode back to
          Default (the session's own settings stay untouched — model and
          permission mode remain whatever the user picked), then run the
          TUI's fixed "Implement the plan." message as a normal turn.
        - ``newSession`` → agent-side identical to ``stay``: the frontend
          creates the fresh session seeded with the plan itself (the TUI's
          "clear context and implement", reframed — this session keeps its
          Plan mode and full history).
        - ``stay`` (also the safe default) → settle to ``USER_TURN``; Plan
          mode stays active for further planning.
        """
        request = PendingRequest(
            request_id=f"planImplementation-{uuid.uuid4()}",
            request_type="ask_user_question",
            tool_name="planImplementation",
            tool_input={},
            created_at=time.time(),
        )
        self._logger.info(
            "Codex plan prompt: asking whether to implement the plan for session %s",
            self.session_id,
        )
        response = await self._await_pending_request(request)
        if self.state == AgentState.DEAD or (
            self._turn_task is not None and self._turn_task is not asyncio.current_task()
        ):
            return

        decision = response.get("decision") if isinstance(response, dict) else None
        if decision == "implement":
            self._actual_root_active = True
            self._completion_activity()
            try:
                await self._thread.update_settings_with_policy(
                    collaboration_mode=self._build_collaboration_mode(ModeKind.default),
                )
            except Exception:
                # Do NOT run the implement turn while still in Plan mode —
                # mutating actions are blocked there, the turn would just
                # produce another plan. Settle idle; the user can retry.
                self._logger.warning(
                    "Codex plan prompt: failed to switch session %s back to "
                    "Default mode — not starting the implement turn",
                    self.session_id, exc_info=True,
                )
                self._actual_root_active = False
                self._completion_provider_ended()
                if not await self._try_arm_subagent_hold() and not self._has_actual_turn_work():
                    await self._completion_finish_immediately("normal")
                return
            self._logger.info(
                "Codex plan prompt: session %s back to Default mode — "
                "starting the implement turn",
                self.session_id,
            )
            await self._run_plan_implementation_turn()
            return

        # ``stay`` / ``newSession`` (or a malformed response resolved to the
        # safe default): remain in Plan mode, hand control back to the user
        # — unless subagents spawned by earlier turns are still running, in
        # which case the hold takes over as at any idle boundary.
        if await self._try_arm_subagent_hold() or self._has_actual_turn_work():
            return
        await self._completion_finish_immediately("normal")

    async def soft_interrupt(self) -> bool:
        """Interrupt the current turn but keep the thread alive (→ USER_TURN).

        Fires ``turn/interrupt`` on the active turn WITHOUT closing the
        transport. The running ``_run_turn`` consumes the rest of the turn
        stream, which ends on an interrupted ``turn/completed`` (not an
        ``error``, not ``TransportClosedError``), so ``_run_turn`` falls
        through to its normal ``USER_TURN`` transition — thread alive, ready
        for the next message. Contrast with :meth:`interrupt_or_kill`, which
        fires the same interrupt then closes the transport (→ DEAD).

        Any tool in flight when we interrupt gets aborted by Codex with an
        "aborted by user after X.Xs" ``function_call_output`` that carries
        no ``is_error`` flag and no ``Process exited`` trailer — the same
        shape an approval Cancel produces. Unlike a full stop, a soft
        interrupt keeps the session alive, so the frontend's lifecycle
        ``isStaleToolUse`` gate never fires; without an explicit signal the
        tool's spinner would spin forever. So we mark every in-flight tool
        in :attr:`_user_terminated_tool_ids` (exactly like the cancel branch
        of :meth:`_record_decision_outcome`) for the Codex compute to turn
        into ``ToolResultLink.error`` + ``extra.is_terminated``.

        Returns ``True`` if an interrupt was issued, ``False`` if no turn is
        active (best-effort, e.g. the turn just ended).
        """
        if await self._completion_interrupt_candidate():
            return True
        turn_handle = self._current_turn
        if turn_handle is None:
            self._unsent_interrupt_requested_at = self._interrupt_requested_at
            return False
        # Mark in-flight tools BEFORE firing the interrupt: the "aborted by
        # user" outputs may be written and picked up by the watcher during
        # the interrupt round-trip's await, so the termination signal must
        # already be in place. Rolled back below if the interrupt fails.
        # Stamped before the RPC too: while an approval waits, the interrupt RPC
        # cannot return, and the auto-deny of that approval reads this stamp.
        previous_interrupt_ms = self._soft_interrupt_requested_at_ms
        self._soft_interrupt_requested_at_ms = time.time() * 1000
        self._release_main_thread_approvals()
        marked = self._mark_inflight_tools_user_terminated(
            ui_message_text("User interrupted the turn", "backend.codex.turnInterrupted"))
        try:
            await turn_handle.interrupt()
            if getattr(self, "ephemeral", False):
                self.ephemeral_soft_interrupted = True
        except Exception as e:
            # Interrupt failed → the turn keeps running and those tools may
            # still complete normally; undo the marks so a later genuine
            # completion isn't mislabelled as interrupted.
            self._soft_interrupt_requested_at_ms = previous_interrupt_ms
            self._unsent_interrupt_requested_at = self._interrupt_requested_at
            for item_id in marked:
                self._user_terminated_tool_ids.pop(item_id, None)
            self._logger.warning(
                "Codex soft interrupt failed for session %s: %s", self.session_id, e,
            )
            return False
        self._logger.info(
            "Soft-interrupting Codex session %s (marked %d in-flight tool(s))",
            self.session_id, len(marked),
        )
        return True

    def _release_main_thread_approvals(self) -> None:
        """Rule 2: decline at once the main-thread action approvals pending at a soft interrupt.

        Spec 2026-11-23 setting §4.1. Codex drops them with the aborted main
        turn, so a late answer runs nothing, but each open wait blocks the SDK
        reader thread: the interrupt and the turn end could not be read. Only in
        the session's Codex mode ``yolo``; sub-agent requests keep waiting
        (Codex does not cascade the interrupt). The handler labels each one.
        Requests still queued in the SDK pipe meet ``_is_released_on_arrival``.
        """
        if self._codex_policy_mode != "yolo" or self._thread is None:
            return
        main_thread_id = self._thread.id
        # The release changes ``_pending_requests``: iterate over a copy.
        for pending in list(self._pending_requests.values()):
            if (
                pending.tool_name in ("commandExecution", "fileChange")
                and pending.tool_input.get("threadId") == main_thread_id
            ):
                self._release_pending_request(pending.request_id, {"decision": "decline"})

    def _mark_inflight_tools_user_terminated(self, reason: str) -> list[str]:
        """Mark every in-flight cancellable tool as user-terminated.

        Records each in-flight item of a :attr:`_CANCELLABLE_ITEM_TYPES`
        type (held in ``_items_by_id`` between ``item/started`` and
        ``item/completed``) into :attr:`_user_terminated_tool_ids` with
        ``reason``. The Codex compute then surfaces it as the tool result's
        ``error`` + ``extra.is_terminated`` when the matching "aborted by
        user" ``function_call_output`` lands — stopping the orphaned spinner
        the same way an approval Cancel does. Returns the marked item ids
        (used by the caller to roll back on failure).
        """
        marked: list[str] = []
        for item_id, payload in self._items_by_id.items():
            if payload.get("type") in self._CANCELLABLE_ITEM_TYPES:
                self._user_terminated_tool_ids[item_id] = reason
                marked.append(item_id)
                self._logger.debug(
                    "Codex interrupt: marking in-flight tool session=%s "
                    "itemId=%r type=%r",
                    self.session_id, item_id, payload.get("type"),
                )
        return marked

    async def interrupt_or_kill(self, reason: str) -> None:
        """Stop the agent: interrupt the turn, let it unwind, then close.

        Fires ``turn/interrupt`` on the active turn, waits (bounded) for it to
        finalize on its own — the analog of Claude Code's ``wait_for_dead`` —
        then closes the transport and force-kills if needed. Always lands in
        ``DEAD``. Safe to call multiple times.
        """
        if self.state == AgentState.DEAD:
            return

        observer = getattr(self, "_ephemeral_subagent_task", None)
        if observer is not None and observer is not asyncio.current_task() and not observer.done():
            observer.cancel()
            await asyncio.gather(observer, return_exceptions=True)
        self._stop_sampling_retry_watch()
        self.kill_reason = reason
        # Capture the CLI subprocess pid up front: ``codex.close()`` clears the
        # SDK's ``_proc`` handle, so ``get_pid`` returns None afterwards.
        pid = self.get_pid()

        # A manual /compact may be mid-flight — drop its safety-timeout task
        # and flag so a late firing can't touch a dying agent. Same for the
        # subagent hold: a late watcher relay must find nothing to settle,
        # and no snapshot of the dying agent should carry a waiting label.
        self._manual_compaction = False
        self._cancel_compaction_timeout()
        self._subagent_hold_active = False

        # Cancel any in-flight approval BEFORE closing the transport.
        # Cascade per pending approval:
        #   future.cancel() → ``_await_pending_request`` raises CancelledError
        #                  → its ``finally`` clears the dict + broadcasts
        #                  → ``run_coroutine_threadsafe`` re-raises in the
        #                    SDK worker thread
        #                  → our ``_sync_approval_handler`` catches it and
        #                    returns ``default_response_for(method)``
        #                  → worker writes the wire response, releases
        #                    ``_transport_lock``
        # Now ``codex.close()`` can acquire the lock and tear down cleanly.
        # See spec §2.4 + §5.1.
        self._cancel_all_pending_futures()  # inherited from BaseAgent (PR1)

        # Clean turn cancellation when a turn is in flight. We don't gate this
        # on AgentState.ASSISTANT_TURN: depending on race timing, the turn
        # task may have just transitioned to USER_TURN but the next ``send``
        # could re-arm a turn before we observe DEAD. Issuing interrupt is a
        # best-effort no-op if no turn is active server-side.
        turn_handle = self._current_turn
        if turn_handle is not None and not self._force_kill.is_set():
            try:
                await turn_handle.interrupt()
            except Exception as e:
                self._logger.debug(
                    "turn_handle.interrupt() failed for session %s: %s — "
                    "falling back to transport close",
                    self.session_id, e,
                )

        # Let the interrupted turn unwind on its own so the app-server finalizes
        # its rollout before we tear the transport down: ``_turn_task`` consumes
        # the stream and ends on ``turn/completed`` (interrupted status), the
        # clean analog of Claude Code's post-interrupt ``wait_for_dead``. Bounded
        # and we race the force-kill event so a hard kill bails immediately. We
        # don't cancel ``_turn_task`` here (we close + cancel below if it
        # overruns). Skipped on shutdown and on a force-kill, where speed wins.
        if (
            reason != "shutdown"
            and not self._force_kill.is_set()
            and self._turn_task is not None
            and not self._turn_task.done()
        ):
            force_wait = asyncio.ensure_future(self._force_kill.wait())
            try:
                done, _ = await asyncio.wait(
                    {self._turn_task, force_wait},
                    timeout=self.GRACEFUL_TURN_END_TIMEOUT,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if self._turn_task not in done:
                    self._logger.debug(
                        "Turn didn't unwind (timeout/forced) for session %s — "
                        "closing transport",
                        self.session_id,
                    )
            finally:
                if not force_wait.done():
                    force_wait.cancel()
                    try:
                        await force_wait
                    except asyncio.CancelledError:
                        pass

        # Close the codex transport — the turn task lands in DEAD via
        # TransportClosedError. Idempotent on the SDK side. Bounded so a wedged
        # close can't hang the stop forever; the forced backstop below then
        # takes over. ``close_ok`` gates that backstop: we only touch the pid
        # when the clean teardown did NOT happen, since a cleanly-closed
        # transport may already have freed the pid (avoids PID reuse).
        close_ok = False
        try:
            await asyncio.wait_for(self._codex.close(), timeout=5.0)
            close_ok = True
        except TimeoutError:
            self._logger.warning(
                "codex.close() timed out for session %s — forcing process kill",
                self.session_id,
            )
        except Exception as e:
            self._logger.warning(
                "codex.close() failed for session %s: %s", self.session_id, e,
            )

        # Cancel the turn task if it hasn't unwound from
        # TransportClosedError yet (e.g. it was awaiting something other
        # than ``turn_handle.run``).
        if self._turn_task is not None and not self._turn_task.done():
            self._turn_task.cancel()
            try:
                await self._turn_task
            except asyncio.CancelledError:
                pass
            except Exception:
                self._logger.debug(
                    "Turn task raised on cancellation for session %s",
                    self.session_id, exc_info=True,
                )

        # A goal task cancelled before its first instruction has no finally
        # block to release its registered route.
        if getattr(self, "_goal_monitor", None) is not None:
            self._goal_monitor.close()
            self._goal_monitor = None
        self._goal_continuation_active = False

        # Drop the side-table — no more turns will read it on this agent.
        self._items_by_id.clear()
        self._user_terminated_tool_ids.clear()
        # Drop any captured pre-patch contents that won't be consumed
        # (the matching ``patch_apply_end`` won't be emitted on a torn-down
        # transport). The TTL would clean them up eventually; this just
        # makes the boundary explicit.
        clear_original_files_for_session(self.session_id)

        # Forced backstop: if the transport didn't tear down cleanly, the Rust
        # ``codex app-server`` subprocess may still be alive — SIGTERM → SIGKILL
        # its process tree so a stop always kills (uniform across providers).
        if not close_ok and pid is not None:
            await self._kill_system_process(pid)

        if self.state != AgentState.DEAD:
            self.last_activity = time.time()
            await self._transition_to_dead()

    def _sdk_debug_log_path(self) -> Path | None:
        """The debug log of ``sdk_logger`` (never written for an ephemeral agent)."""
        return None if getattr(self, "ephemeral", False) else sdk_logger.debug_log_path(self.session_id)

    async def _transition_to_dead(self) -> None:
        self._actual_root_active = False
        self._stop_sampling_retry_watch()
        await super()._transition_to_dead()

    async def _handle_error(
        self, error_message: str, exc: Exception | None = None, *, error_ui_message: dict | None = None,
        kill_reason: str = "error",
    ) -> None:
        """Surface a runtime error as a clean DEAD transition.

        The app-server exit status is read before TwiCC closes the transport
        and before ``kill_reason`` is overwritten: a stop signal or a clean
        exit is an external stop, not a crash (spec 2026-11-21 error stops
        §5.5). The read can wait; another path that owns the death meanwhile
        (or before) keeps its ``error`` and ``kill_reason``.
        """
        previous_kill_reason = getattr(self, "kill_reason", None)
        exit_status = await self._app_server_exit_status(process_ended=self._reports_process_end(exc))
        dead = getattr(self, "state", None) == AgentState.DEAD
        stop_requested = getattr(self, "_stop_requested", False)
        if dead or stop_requested or getattr(self, "kill_reason", None) != previous_kill_reason:
            # No error log: this is no crash.
            self._logger.debug(
                "Error for session %s owned by another stop path (kill_reason=%s): %s",
                self.session_id, getattr(self, "kill_reason", None), error_message,
            )
            if stop_requested and not dead:
                # A requested stop whose error arrived first: finish the death now, quietly,
                # so the stop does not wait for its own timeout.
                self._cancel_all_pending_futures()
                await self._close_codex_after_error()
                if self.state != AgentState.DEAD:
                    self.last_activity = time.time()
                    await self._transition_to_dead()
            return

        if getattr(self, "ephemeral", False):
            self._logger.error("Ephemeral agent for session %s failed", self.session_id)
        else:
            self._logger.error(
                "Codex agent for session %s died: %s",
                self.session_id, error_message,
                exc_info=exc,
            )
        self._completion_note_stop_error(self._crash_stop_error(exit_status), replace=False)
        self.error = error_message
        self.error_ui_message = error_ui_message or getattr(exc, "ui_message", None)
        self.kill_reason = kill_reason
        await self._close_codex_after_error()
        # Another task (the stream, an observer) can reach DEAD during the close.
        if getattr(self, "state", None) != AgentState.DEAD:
            self.last_activity = time.time()
            await self._transition_to_dead()

    async def _close_codex_after_error(self) -> None:
        """Close the Codex transport of an agent that is dying on an error."""
        try:
            await self._codex.close()
        except Exception:
            # Already broken — don't pile more errors on top.
            self._logger.debug(
                "codex.close() during error handling failed for session %s",
                self.session_id, exc_info=True,
            )

    @staticmethod
    def _reports_process_end(exc: BaseException | None) -> bool:
        """Tell whether ``exc`` says that the app-server process ended.

        Only the reader's end-of-stream error (``Codex process closed stdout``,
        ``openai_codex/client.py`` ``_read_message``) does: its exit status can
        still arrive, so it is worth a bounded wait. ``Turn subscription
        closed``, ``Turn is no longer streaming``, ``Codex process is not
        running`` and any other error do not.
        """
        return isinstance(exc, TransportClosedError) and str(exc).startswith("Codex process closed stdout")

    async def _app_server_exit_status(self, *, process_ended: bool) -> int | None:
        """Return the exit status of the app-server process, or ``None`` when unknown.

        Waits at most ``backend_stop.EXIT_STATUS_WAIT_SECONDS`` when
        ``process_ended`` (the error says the process ended), else reads it
        once. Never blocks the event loop.
        """
        process = self._app_server_process()
        if process is None:
            return None
        timeout = backend_stop.EXIT_STATUS_WAIT_SECONDS if process_ended else 0
        status = await backend_stop.wait_exit_status(process.poll, timeout=timeout)
        return status if isinstance(status, int) and not isinstance(status, bool) else None

    async def _classify_transport_close(self, exc: TransportClosedError) -> None:
        """Turn an app-server death nobody asked for into a crash (spec 2026-11-21 error stops §5.4).

        A requested stop (``kill_reason`` set, stopping mark) keeps the quiet
        end. Otherwise the exit status decides: an external stop (backend stop
        flag, clean or stop-signal exit) ends quietly too; any other end is a
        crash, with an error, its UI message and the ``crash`` category.
        """
        if getattr(self, "kill_reason", None) is not None or getattr(self, "_stop_requested", False):
            return
        status = await self._app_server_exit_status(process_ended=self._reports_process_end(exc))
        # A stop that arrived during the wait owns the death.
        if (self.state == AgentState.DEAD or getattr(self, "_stop_requested", False)
                or getattr(self, "kill_reason", None) is not None):
            return
        if self._crash_stop_error(status) is None:
            return
        self._logger.error(
            "Codex app-server for session %s stopped unexpectedly (exit status %s): %s",
            self.session_id, status, exc,
        )
        self._completion_note_stop_error(CRASH)
        self.kill_reason = "error"
        self.error = f"The Codex app-server stopped unexpectedly: {exc}"
        self.error_ui_message = ui_message("backend.codex.appServerClosed")

    # ------------------------------------------------------------------
    # Process introspection
    # ------------------------------------------------------------------

    def _sdk_process_handle(self) -> Any:
        """Return ``AsyncCodex._client._sync._proc`` as is, or ``None`` when a step is absent.

        PRIVATE SDK API — see memory ``reference_codex_sdk_update_procedure.md``
        for the upgrade checklist (this attribute path must hold).
        """
        client = getattr(self._codex, "_client", None)
        if client is None:
            return None
        sync_client = getattr(client, "_sync", None)
        if sync_client is None:
            return None
        return getattr(sync_client, "_proc", None)

    def get_pid(self) -> int | None:
        """Get the PID of the underlying Codex CLI subprocess.

        ``AsyncCodex._client._sync._proc`` is the :class:`subprocess.Popen`
        wrapping the bundled Rust ``codex app-server`` binary. ``None``
        before ``codex.start()`` runs and again once ``close()`` clears it.
        """
        try:
            proc = self._sdk_process_handle()
            if proc is None:
                return None
            return getattr(proc, "pid", None)
        except Exception:
            return None

    def _app_server_process(self) -> subprocess.Popen | None:
        """Return the app-server :class:`subprocess.Popen`, or ``None``.

        Same path as ``get_pid``, but only a real ``Popen`` counts: the
        ``poll()`` of a test double of ``_codex`` must never be called.
        """
        try:
            proc = self._sdk_process_handle()
        except Exception:
            return None
        return proc if isinstance(proc, subprocess.Popen) else None

    # ------------------------------------------------------------------
    # Stream event handling
    # ------------------------------------------------------------------

    @staticmethod
    def _is_unauthorized_error(payload: ErrorNotification) -> bool:
        """Return ``True`` when this terminal error looks like an auth failure.

        Three paths can surface an auth failure depending on where Codex
        catches the 401/403:

        1. ``CodexErrorInfoValue.unauthorized`` — Codex mapped
           ``CodexErr::RefreshTokenFailed`` (token refresh attempted and
           failed permanently). Only reachable when TwiCC handles the
           ``account/chatgptAuthTokens/refresh`` server request — not
           wired today, so this path doesn't fire in practice.
        2. ``HttpConnectionFailedCodexErrorInfo`` /
           ``ResponseStreamConnectionFailedCodexErrorInfo`` with
           ``http_status_code in {401, 403}`` — Codex classified the
           network error and exposes the status directly.
        3. ``"status 40[13]"`` in the message — covers the common
           ``CodexErr::UnexpectedStatus(401)`` case (e.g. session resume
           on an expired token). Codex upstream has no dedicated mapping
           for ``UnexpectedStatus`` in ``to_codex_protocol_error``, so it
           falls through to ``Other`` and the HTTP status is only visible
           in the formatted message (``"unexpected status {status}: ..."``).

        A false positive flips the topbar red briefly — the next
        ``codex login status`` poll (≤30s) rectifies it. A false negative
        means the user keeps seeing a green topbar while every request
        fails, which is worse, so we prefer being a touch aggressive.
        """
        info = payload.error.codex_error_info
        if info is not None:
            root = info.root
            if root is CodexErrorInfoValue.unauthorized:
                return True
            if isinstance(root, HttpConnectionFailedCodexErrorInfo):
                if root.http_connection_failed.http_status_code in (401, 403):
                    return True
            elif isinstance(root, ResponseStreamConnectionFailedCodexErrorInfo):
                if root.response_stream_connection_failed.http_status_code in (401, 403):
                    return True
        return bool(_AUTH_STATUS_IN_MESSAGE.search(payload.error.message))

    async def _record_ephemeral_cost(self, payload: ThreadTokenUsageUpdatedNotification) -> None:
        """Price each new parent-thread usage report using the normal Codex calculator."""
        total = payload.token_usage.total.total_tokens
        if total == self._ephemeral_usage_total:
            return
        self._ephemeral_usage_total = total
        if self._ephemeral_cost_unavailable:
            return
        from ..pricing import to_token_usage

        helpers = get_provider_helpers(Provider.CODEX)
        model = helpers.resolve_sdk_model(self.agent_settings.selected_model) or self._thread.initial_model
        if not model:
            self._ephemeral_cost_unavailable = True
            self.ephemeral_usage.pop("cost_usd", None)
            return
        usage = to_token_usage(payload.token_usage.last.model_dump())
        cost = await sync_to_async(helpers.calculate_line_cost)(
            usage, f"{helpers.OPENROUTER_MODEL_PREFIX}{model}", datetime.now(UTC).date(),
        )
        if cost is None:
            self._ephemeral_cost_unavailable = True
            self.ephemeral_usage.pop("cost_usd", None)
            return
        self._ephemeral_cost += cost
        self.ephemeral_usage["cost_usd"] = float(self._ephemeral_cost)

    def _serialize_active_tools(self) -> list[dict]:
        """Return ``_active_tools`` as a list of dicts ready for transport."""
        return [
            {"id": item_id, "name": entry["name"], "input": entry["input"], "streaming": False}
            for item_id, entry in self._active_tools.items()
        ]

    def get_info(self) -> AgentInfo:
        """Extend the base snapshot with the running tools (reconnect replay)."""
        return super().get_info()._replace(
            active_tools=tuple(self._serialize_active_tools()),
            last_started_tool_id=self._last_started_tool_id,
        )

    async def _broadcast_process_tools(self) -> None:
        """Broadcast the current list of running tools for the status line."""
        await self._broadcast_stream_event({
            "type": "process_tools",
            "session_id": self.session_id,
            "tools": self._serialize_active_tools(),
            "last_started_id": self._last_started_tool_id,
        })

    async def _clear_active_tools(self) -> None:
        if not self._active_tools:
            return
        self._active_tools.clear()
        await self._broadcast_process_tools()

    async def _handle_stream_event(self, event: Any) -> None:
        """Translate one Codex SDK stream notification into TwiCC's WS protocol.

        We handle two item kinds today; everything else flows through the
        JSONL → watcher path. The mapping to the Claude-shared
        ``stream_block_*`` wire format is:

        - ``item/started`` on an ``agentMessage``
            → ``stream_block_start`` (``block_type="text"``, ``block_index=0``,
              ``message_id`` = Codex ``item_id``).
        - ``item/agentMessage/delta`` → ``stream_block_delta``.
        - ``item/completed`` on an ``agentMessage``
            → ``stream_block_stop`` + ``stream_block_end`` (``uuid`` =
              ``item_id``). The persisted item carries the same identity.

        - ``item/reasoning/summaryPartAdded``
            → ``stream_block_start`` on the first summary part we see for
              this item (``block_type="thinking"``, ``block_index=0``).
              Subsequent summary parts emit a ``stream_block_delta`` with
              text ``"\\n\\n"`` instead, so the streaming view shows the
              same single concatenated reasoning card the JSONL line will
              render once flushed (the post-flush ``Reasoning.vue`` joins
              every ``summary_text`` with ``\\n\\n``). We deliberately
              ignore ``item/started`` on reasoning items because OpenAI
              sometimes returns an empty summary — we only want to paint
              a card when there's actual text to display, which is what
              ``summaryPartAdded`` signals.
        - ``item/reasoning/summaryTextDelta`` → ``stream_block_delta``
              (always on ``block_index=0`` — the summary_index of the
              specific part is hidden from the wire so the frontend sees
              one continuous block).
        - ``item/completed`` on a ``reasoning`` with non-empty summary
            → ``stream_block_stop`` + ``stream_block_end`` on
              ``block_index=0``. JSONL persists the whole reasoning as
              a single item with the same identity.
        """
        # Mirror the raw SDK notification into the per-session debug log
        # before any local processing. No-op when TWICC_DEBUG is unset.
        if not getattr(self, "ephemeral", False):
            log_stream_event(self.session_id, event)

        # Refresh last_activity on every stream event so the
        # ASSISTANT_TURN inactivity timeout only fires on a truly silent
        # SDK (mirrors ClaudeCodeAgent._run_message_loop, where each
        # message coming out of the SDK touches last_activity).
        self.last_activity = time.time()

        method = event.method
        payload = event.payload

        # Plans are wire-only snapshots. Route by the originating thread before
        # the parent streaming filter; never persist ephemeral helper plans.
        if method == "turn/plan/updated":
            if not getattr(self, "ephemeral", False):
                from ..plan_snapshots import persist_plan_notification

                try:
                    await persist_plan_notification(payload)
                except Exception:
                    logger.exception("Codex plan persistence failed for %s", payload.thread_id)
            return

        # Subagent traffic filter: Codex routes every notification from
        # a spawned subagent through the parent's SDK transport (single
        # Rust process, single notification stream). Each notification
        # carries its origin ``thread_id`` — for subagent items it
        # differs from ``self.session_id``. We must drop those events
        # here because ``stream_block_*`` broadcasts use ``self.session_id``.
        # The user sees subagent content in the spawn_agent tool card and
        # the dedicated subagent tab.
        #
        # Notifications without a ``thread_id`` (none today, but keep
        # the guard defensive against future SDK additions) flow
        # through unchanged.
        payload_thread_id = getattr(payload, "thread_id", None)
        if payload_thread_id is not None and payload_thread_id != self.session_id:
            return

        # Retry tracking: a turn opens and closes the watch, and any model
        # item (a user message is not one) ends a pending retry.
        if method == "turn/started":
            self._open_sampling_turn()
        elif method == "turn/completed":
            await self._close_sampling_turn()
        elif method.startswith("item/") and not _is_user_message_item(payload):
            await self._note_model_output()

        if method == "turn/completed":
            self._completion_turn_outcomes[payload.turn.id] = _enum_value(payload.turn.status)
            if _enum_value(payload.turn.status) == "failed":
                info = getattr(getattr(payload.turn, "error", None), "codex_error_info", None)
                self._completion_turn_stop_errors[payload.turn.id] = (
                    codex_stop_error(info), codex_resume_blocked(info))
        elif method == "turn/started":
            self._completion_activity()
        elif method in {"item/started", "item/completed"}:
            item = getattr(payload, "item", None)
            inner = getattr(item, "root", item)
            if inner is not None and _enum_value(getattr(inner, "delivery", None)) != "async":
                identity = getattr(inner, "id", None)
                turn_id = getattr(payload, "turn_id", None) or getattr(self._current_turn, "id", None)
                ref = NativeMessageRef("codex_item", identity, turn_id) if identity else None
                self._completion_activity(first_ref=ref)
                if (method == "item/completed"
                        and getattr(inner, "type", None) in {"commandExecution", "mcpToolCall", "dynamicToolCall", "fileChange"}):
                    if ref is not None:
                        self._completion_tool_refs[ref] = None
                    else:
                        self._completion_tool_context_incomplete = True
                if ref is not None and getattr(inner, "type", None) == "userMessage":
                    from twicc.cli._drop_request.sender_header import SHELL_NOTICE_HEADER
                    from twicc.context_injection import strip_context_blocks
                    from twicc.providers.codex.compute import _is_internal_resume_message

                    content = [{"type": "text", "text": getattr(block, "text", "")}
                               for block in getattr(inner, "content", ()) if getattr(block, "type", None) == "text"]
                    parsed = {"type": "event_msg", "payload": {"type": "item_completed", "item": {
                        "type": "UserMessage", "content": content,
                    }}}
                    text = strip_context_blocks("".join(block["text"] for block in content))
                    if not text.lstrip().startswith(SHELL_NOTICE_HEADER) and not _is_internal_resume_message(parsed):
                        client_id = getattr(inner, "client_id", None)
                        client_ref = NativeMessageRef("codex_client", client_id) if client_id else None
                        user_ref = client_ref if client_ref in self._timeline_input_refs.values() else ref
                        self._timeline_observe_message(user_ref, role="user")
                if (method == "item/completed" and getattr(inner, "type", None) == "agentMessage"
                        and _enum_value(getattr(inner, "phase", None)) in {None, "final_answer"}):
                    if getattr(inner, "text", ""):
                        if ref is not None and _enum_value(getattr(inner, "phase", None)) == "final_answer":
                            self._timeline_observe_message(ref, role="assistant")
                        self._completion_finals[turn_id] = ref or NativeMessageRef("unresolved", "", turn_id)
                        self._completion_clear_tool_refs()

        if method == "turn/completed":
            # Read by ``_run_turn``: a turn that did not complete cancels the auto-review retry and the plan prompt.
            self._turn_outcome = _enum_value(getattr(payload.turn, "status", "completed"))

        self._note_command_execution(method, payload)

        if method == "turn/completed":
            # Every tool of the turn is over: drop any entry whose
            # ``item/completed`` never arrived (interrupt, failure).
            await self._clear_active_tools()

        if method == "thread/tokenUsage/updated":
            if self.ephemeral and isinstance(payload, ThreadTokenUsageUpdatedNotification):
                await self._record_ephemeral_cost(payload)
            return

        if (
            method == "item/autoApprovalReview/completed"
            and isinstance(payload, ItemGuardianApprovalReviewCompletedNotification)
        ):
            if payload.review.status is GuardianApprovalReviewStatus.approved:
                action_pair = _guardian_action_to_core(payload)
                if (
                    action_pair is not None
                    and action_pair[0] == self._auto_review_retry_action
                ):
                    # The exact action approved by the user was retried before
                    # this turn ended. Do not launch the fallback continuation.
                    self._auto_review_retry_after_turn = False
                    self._auto_review_retry_action = None
            await self._handle_auto_review_completed(payload)
            return

        if method == "error" and isinstance(payload, ErrorNotification):
            # ``EventMsg::Error`` upstream → ``will_retry: false`` and a
            # ``turn/completed`` with ``status: failed`` follows on the same
            # stream. ``EventMsg::StreamError`` → ``will_retry: true`` and is
            # a transient SSE retry the SDK handles on its own — don't kill
            # the agent or flip auth state on those, only show the wait.
            if payload.will_retry:
                await self._note_sampling_retry(retry_from_notification(
                    payload.error.message, _http_status_of(payload.error.codex_error_info), time.time(),
                ))
                # The log database has the delay of this retry: read it now.
                self._request_retry_read()
                return

            is_auth_error = self._is_unauthorized_error(payload)
            if is_auth_error:
                self._logger.error(
                    "Codex auth error for session %s: %s",
                    self.session_id, payload.error.message,
                )
            else:
                self._logger.error(
                    "Codex terminal error for session %s: %s (codex_error_info=%r)",
                    self.session_id,
                    payload.error.message,
                    payload.error.codex_error_info,
                )

            # The rollout's task_complete.error carries the durable callout.
            # Do not inject a second error into the model-visible history:
            # Codex can acknowledge that RPC without persisting it on failure.

            # Mirror Claude's order of ops on ``authentication_failed``:
            # cancel pending futures → set DEAD → notify → (auth only:
            # flip global auth state) → close transport. The flip happens
            # after the DEAD broadcast so the frontend's topbar reflects
            # the new auth state without waiting for the next
            # ``codex login status`` poll (up to 30s away).
            self._cancel_all_pending_futures()
            self.error = payload.error.message
            self.error_ui_message = None
            self.kill_reason = "auth_required" if is_auth_error else "error"
            self.last_activity = time.time()
            self._completion_note_stop_error(
                codex_stop_error(payload.error.codex_error_info, unauthorized=is_auth_error),
                resume_blocked=codex_resume_blocked(payload.error.codex_error_info))
            await self._transition_to_dead()

            if is_auth_error:
                from twicc.providers.codex.auth import mark_unauthenticated_and_broadcast
                await mark_unauthenticated_and_broadcast()

            # Drop side-tables tied to this session so a future agent on
            # the same id starts clean (same cleanup as ``interrupt_or_kill``).
            self._items_by_id.clear()
            self._user_terminated_tool_ids.clear()
            clear_original_files_for_session(self.session_id)

            # Tear the transport down. The stream loop in ``_run_turn``
            # will observe ``TransportClosedError`` next and exit; the
            # DEAD guard there (and at the post-loop tail) prevents the
            # state from being overwritten by USER_TURN.
            try:
                await self._codex.close()
            except Exception:
                self._logger.debug(
                    "codex.close() after error notification failed for session %s",
                    self.session_id, exc_info=True,
                )
            return

        if method == "item/started":
            # Capture the raw inner payload first so any ``itemId`` is indexed,
            # regardless of item kind. ``fileChange`` approvals later in the
            # turn read this side-table to grab the diff.
            item = getattr(payload, "item", None)
            if item is not None:
                inner = getattr(item, "root", item)
                item_id = getattr(inner, "id", None)
                if item_id:
                    self._items_by_id[item_id] = inner.model_dump(
                        mode="json", by_alias=True,
                    )
                    # An ephemeral run has no live status line (the frontend ignores
                    # its ``process_tools``), so skip the bookkeeping and broadcast.
                    if (
                        not getattr(self, "ephemeral", False)
                        and (active := active_tool_from_item(inner)) is not None
                    ):
                        self._active_tools[item_id] = {"name": active[0], "input": active[1]}
                        self._last_started_tool_id = item_id
                        await self._broadcast_process_tools()
                # ``fileChange`` items announce an upcoming ``apply_patch``.
                # Read the pre-patch contents synchronously so the watcher
                # can splice them into the persisted ``patch_apply_end``
                # for full-file diffs on the frontend. See
                # :func:`_capture_original_files_for_apply_patch` for the
                # timing rationale.
                if getattr(inner, "type", None) == "fileChange" and not getattr(self, "ephemeral", False):
                    _capture_original_files_for_apply_patch(inner, self.session_id)
                # Multi-agent v2 bookkeeping: ``subAgentActivity`` tracks
                # which children are alive, a starting ``wait``
                # collaboration call turns that into the status label.
                if getattr(inner, "type", None) == _SUB_AGENT_ACTIVITY_ITEM_TYPE:
                    self._note_sub_agent_activity(inner)
                elif _is_collab_wait_call(inner):
                    await self._refresh_subagent_wait_label()

            # Existing agent-message streaming logic — only this kind paints
            # a live ``stream_block_start`` event today; other kinds flow
            # through the JSONL → watcher path.
            agent_msg = _agent_message_item(payload)
            if agent_msg is None:
                return
            await self._broadcast_stream_event({
                "type": "stream_block_start",
                "session_id": self.session_id,
                "message_id": agent_msg.id,
                "block_index": 0,
                "block_type": "text",
            })
            return

        if method == "item/agentMessage/delta":
            item_id = getattr(payload, "item_id", None)
            delta = getattr(payload, "delta", None)
            if not item_id or delta is None:
                return
            await self._broadcast_stream_event({
                "type": "stream_block_delta",
                "session_id": self.session_id,
                "message_id": item_id,
                "block_index": 0,
                "block_type": "text",
                "text": delta,
            })
            return

        if method == "item/reasoning/summaryPartAdded":
            item_id = getattr(payload, "item_id", None)
            summary_index = getattr(payload, "summary_index", None)
            if not item_id or summary_index is None:
                return
            indices = self._reasoning_summary_indices.setdefault(item_id, set())
            if summary_index in indices:
                # Already started; the SDK shouldn't fire ``summaryPartAdded``
                # twice for the same (item_id, summary_index), but the guard
                # keeps us idempotent if it ever did.
                return
            first_part = not indices
            indices.add(summary_index)
            if first_part:
                await self._broadcast_stream_event({
                    "type": "stream_block_start",
                    "session_id": self.session_id,
                    "message_id": item_id,
                    "block_index": 0,
                    "block_type": "thinking",
                })
            else:
                # Subsequent summary part — paint a paragraph separator into
                # the same block instead of opening a new one, so the user
                # sees the same single Reasoning card the JSONL will render.
                await self._broadcast_stream_event({
                    "type": "stream_block_delta",
                    "session_id": self.session_id,
                    "message_id": item_id,
                    "block_index": 0,
                    "block_type": "thinking",
                    "text": "\n\n",
                })
            return

        if method == "item/reasoning/summaryTextDelta":
            item_id = getattr(payload, "item_id", None)
            delta = getattr(payload, "delta", None)
            if not item_id or delta is None:
                return
            await self._broadcast_stream_event({
                "type": "stream_block_delta",
                "session_id": self.session_id,
                "message_id": item_id,
                "block_index": 0,
                "block_type": "thinking",
                "text": delta,
            })
            return

        if method == "item/completed":
            item = getattr(payload, "item", None)
            if item is None:
                return
            inner = getattr(item, "root", item)
            item_type = getattr(inner, "type", None)
            # The side-table entry is no longer needed once the item is
            # finalized (see ``_items_by_id`` in __init__). Pop is
            # idempotent — items we never saw started don't show up here.
            item_id_for_cleanup = getattr(inner, "id", None)
            if item_id_for_cleanup:
                self._items_by_id.pop(item_id_for_cleanup, None)
                if self._active_tools.pop(item_id_for_cleanup, None) is not None:
                    await self._broadcast_process_tools()

            # Multi-agent v2: the ``wait`` collaboration call returned, so
            # the parent is working again — drop the waiting label. The
            # matching ``subAgentActivity`` completion carries the same
            # payload as its ``item/started``, and the bookkeeping is
            # idempotent, so re-running it here is harmless.
            if item_type == _SUB_AGENT_ACTIVITY_ITEM_TYPE:
                self._note_sub_agent_activity(inner)
                return
            if _is_collab_wait_call(inner):
                await self._clear_subagent_wait_label()
                return

            if item_type == "plan":
                # A Plan collaboration-mode turn just delivered its final
                # answer (streamed via ``item/plan/delta``, persisted as the
                # ``<proposed_plan>`` response_item the compute relabels).
                # Arm the post-turn "Implement this plan?" prompt — consumed
                # by ``_run_turn`` once the turn completes.
                self._plan_item_this_turn = True
                return

            if item_type == "agentMessage":
                if getattr(self, "ephemeral", False):
                    if _enum_value(getattr(inner, "delivery", None)) == "async":
                        return
                    phase = getattr(inner, "phase", None)
                    phase = getattr(phase, "value", phase)
                    if phase == "final_answer":
                        self._ephemeral_has_final_answer = True
                        self.ephemeral_final_text = inner.text
                    elif phase is None and not self._ephemeral_has_final_answer:
                        self.ephemeral_final_text = inner.text
                    return
                item_id = inner.id
                await self._broadcast_stream_event({
                    "type": "stream_block_stop",
                    "session_id": self.session_id,
                    "message_id": item_id,
                    "block_index": 0,
                    "block_type": "text",
                })
                await self._broadcast_stream_event({
                    "type": "stream_block_end",
                    "session_id": self.session_id,
                    "message_id": item_id,
                    "block_index": 0,
                    "block_type": "text",
                    "uuid": item_id,
                })
                return

            if item_type == "reasoning":
                item_id = inner.id
                # If we never received a ``summaryPartAdded`` for this item
                # the set is empty (or absent) — typical when OpenAI didn't
                # produce a summary at all, in which case the JSONL line
                # carries ``summary: []`` and the watcher classifies it as
                # SYSTEM. No streaming block needs completion.
                indices = self._reasoning_summary_indices.pop(item_id, set())
                if not indices:
                    return
                # Single block per reasoning item (block_index=0) regardless
                # of how many summary parts we saw — see ``summaryPartAdded``
                # above for the rationale.
                await self._broadcast_stream_event({
                    "type": "stream_block_stop",
                    "session_id": self.session_id,
                    "message_id": item_id,
                    "block_index": 0,
                    "block_type": "thinking",
                })
                await self._broadcast_stream_event({
                    "type": "stream_block_end",
                    "session_id": self.session_id,
                    "message_id": item_id,
                    "block_index": 0,
                    "block_type": "thinking",
                    "uuid": item_id,
                })
                return

    async def _handle_auto_review_completed(
        self,
        payload: ItemGuardianApprovalReviewCompletedNotification,
    ) -> None:
        """Escalate a Guardian denial to TwiCC's ordinary approval UI.

        Approved and non-terminal reviews need no intervention. For a denial,
        hold the exact native event on this coroutine's stack while the client
        sees only display details. An approval invokes Codex's native override,
        then steers the still-active turn to retry. If the turn ended server-side
        while the user was deciding, ``_run_turn`` opens one continuation after
        it drains the queued completion event.
        """
        context = _guardian_denial_context(payload)
        if context is None:
            return
        event, display = context
        if event["action"] == self._auto_review_retry_action:
            # A retry did happen, but Guardian denied it again. The new card is
            # now authoritative; do not also launch the older fallback turn.
            self._auto_review_retry_after_turn = False
            self._auto_review_retry_action = None
        request = PendingRequest(
            request_id=f"auto-review:{payload.review_id}",
            request_type="tool_approval",
            tool_name="autoReviewDenial",
            tool_input=display,
            created_at=time.time(),
            permission_suggestions=None,
        )
        response = await self._await_pending_request(request)
        if response.get("decision") != "accept":
            self._logger.info(
                "User kept Codex Auto-review denial %s for session %s",
                payload.review_id, self.session_id,
            )
            return

        await self._thread.approve_guardian_denied_action(event)
        self._logger.info(
            "User manually approved Codex Auto-review denial %s for session %s",
            payload.review_id, self.session_id,
        )

        # Keep a one-shot continuation armed even when steering succeeds: the
        # app-server may accept a late steer just as the turn is closing. A
        # matching approved-review notification clears it; otherwise the turn
        # tail consumes it exactly once.
        self._auto_review_retry_after_turn = True
        self._auto_review_retry_action = event["action"]

        turn_handle = self._current_turn
        if turn_handle is not None:
            try:
                await turn_handle.steer([TextInput(_AUTO_REVIEW_RETRY_PROMPT)])
                return
            except Exception as exc:
                # The server keeps running while TwiCC waits for the click; in
                # the common slow-response case its turn is already complete,
                # even though our stream loop has not consumed that notification
                # yet. Continue below rather than treating this expected race as
                # a provider failure.
                self._logger.info(
                    "Could not steer completed Codex turn after Auto-review "
                    "approval for session %s (%s); scheduling a continuation",
                    self.session_id, exc,
                )

    # ------------------------------------------------------------------
    # Approval handlers (sync ↔ async bridge)
    # ------------------------------------------------------------------

    def _sync_approval_handler(self, method: str, params: dict | None) -> dict:
        """Logging wrapper around the actual approval bridge.

        Records the inbound SDK request + the response we hand back, then
        delegates to :meth:`_sync_approval_handler_impl` for the real
        bridge logic. Both ``log_*`` calls are no-ops when TWICC_DEBUG is
        unset, so production keeps the original code path overhead.

        Wrapping at this layer (rather than instrumenting each return
        inside the impl) guarantees we capture every response — including
        the safe defaults returned on cancellation, missing event loop,
        bridge crash, etc. Those failure-mode responses are exactly what
        debug logs need to surface.
        """
        if not getattr(self, "ephemeral", False):
            log_approval_request(self.session_id, method, params)
        response = self._sync_approval_handler_impl(method, params)
        if not getattr(self, "ephemeral", False):
            log_approval_response(self.session_id, method, response)
        return response

    def _sync_approval_handler_impl(self, method: str, params: dict | None) -> dict:
        """Called by the SDK from its reader thread (a plain ``threading.Thread``).

        Bridges the SDK's blocking expectation (``Callable -> dict``) to our
        async ``_await_pending_request``. Approvals we don't own (dynamic
        tool calls, OAuth refresh) delegate to the captured SDK default. Cancellation —
        typically from ``_cancel_all_pending_futures()`` on kill — is
        converted into a safe wire default so the SDK's read loop doesn't
        hang.

        See spec §2.4 + §5.1 for the full call chain.
        """
        if not is_approval_method(method):
            # Defensive fallback: log + delegate. The SDK default returns
            # ``{}`` for unknown methods which might break Codex; for the 2
            # approval methods it knows it returns ``{"decision": "accept"}``,
            # which is safer than crashing the read loop. PR2a does not
            # naturally exercise this path — the warning is here to flag
            # an unsupported server request the day it shows up.
            self._logger.warning(
                "Unhandled Codex server request method=%r (delegating to SDK default)",
                method,
            )
            return self._sdk_default_approval_handler(method, params)

        if self._loop is None or self._loop.is_closed():
            # Approval before ``start()`` ran, or after the loop was torn
            # down. Either way we can't bridge to async; return a safe
            # wire default so the SDK doesn't hang.
            self._logger.error(
                "Codex approval received before loop init or after close: method=%r",
                method,
            )
            return default_response_for(method)

        try:
            future = asyncio.run_coroutine_threadsafe(
                self._approval_on_agent_lane(self._async_approval_handler(method, params)),
                self._loop,
            )
            return future.result()
        except (asyncio.CancelledError, concurrent.futures.CancelledError):
            # Pending future was cancelled (kill, transport teardown). The
            # awaiter's ``finally`` already dropped the entry; we just have
            # to give the SDK something to send back to Codex so the JSON-RPC
            # response is well-formed and the read loop unblocks.
            #
            # We catch BOTH classes because the asyncio coroutine raises
            # ``asyncio.CancelledError`` (a BaseException subclass since
            # Python 3.8) but ``run_coroutine_threadsafe(...).result()``
            # repackages it as ``concurrent.futures.CancelledError`` (an
            # Exception subclass) on the worker-thread side.
            return default_response_for(method)
        except Exception as exc:
            # Any other failure of the bridge — log loudly and fall back to
            # a safe default. Re-raising would leak the exception into the
            # SDK's worker thread which would then crash the entire read
            # loop.
            self._logger.error(
                "Codex approval bridge failed for method=%r: %s",
                method, exc, exc_info=True,
            )
            return default_response_for(method)

    async def _approval_on_agent_lane(self, handler: Coroutine[Any, Any, dict]) -> dict:
        """Await the approval ``handler`` as an agent task, on the loop.

        The SDK reader thread has an empty context, so the task that
        ``run_coroutine_threadsafe`` creates has no lane. With a lane, the
        handler runs through ``_spawn``: on the agent lane, kept in
        ``_lane_tasks``, so the lane stays open while the approval waits.
        Without a lane (lanes off, agents built with ``__new__``), the handler
        is awaited directly, as before.
        """
        if getattr(self, "_thread_lane", None) is None:
            return await handler
        return await await_like_direct(self._spawn(handler, name=f"codex-approval-{self.session_id}"))

    async def _async_approval_handler(
        self, method: str, params: dict | None,
    ) -> dict:
        """Main-loop side of the bridge.

        Build a ``PendingRequest`` (enriched with the streamed item payload
        for ``fileChange``), broadcast it via ``_await_pending_request``,
        and return the dict the frontend sent back through
        ``manager.resolve_pending_request``.

        The WS layer is responsible for shape-validating the response into
        a Codex-compliant dict (``CodexWSHandler._build_codex_response``)
        — at this point we just pass it through.

        Runs in a context copied from the SDK reader thread, which carries no
        provider tag: set it here, so every log line of the bridge — and of
        the tasks it starts (the auto-deny reason) — reads ``codex``.
        """
        with provider_log_context(self.provider):
            return await self._async_approval_handler_impl(method, params)

    async def _async_approval_handler_impl(
        self, method: str, params: dict | None,
    ) -> dict:
        """Body of :meth:`_async_approval_handler`, inside the provider log context."""
        item_id_for_log = params.get("itemId") if params else None
        self._logger.debug(
            "Codex approval request: session=%s method=%s itemId=%s",
            self.session_id, method, item_id_for_log,
        )
        enriched_params = self._enrich_params_with_item_payload(method, params)
        # yolo auto-approves MCP tool CALLS client-side. yolo's Granular approval
        # policy forwards the tool-call approval to us so genuine elicitations
        # get through (a plain ``never`` auto-approved the call but auto-declined
        # elicitations — see permission_modes._YOLO_APPROVAL); yolo's contract is
        # still "no prompt to run a tool". Genuine elicitations
        # (elicitationForm/Url) are NOT caught here — they reach the user. Gated
        # on the trust-clamped mode so an untrusted project (yolo clamped away)
        # never silently auto-approves.
        if (
            is_mcp_tool_call_approval(method, enriched_params)
            and await self._effective_permission_mode() == "yolo"
        ):
            self._logger.info(
                "Auto-approving Codex MCP tool-call for session %s (yolo — no "
                "prompt for tool execution)", self.session_id,
            )
            return approve_mcp_tool_call_response()
        if await self._should_auto_approve_work_dir(method, enriched_params):
            self._logger.info(
                "Auto-approving Codex %s for session %s — targets only system "
                "work dirs", method, self.session_id,
            )
            return auto_approve_response_for(method)
        request = make_pending_request(method, enriched_params)
        # The trust read inside is the only ``await`` before the registration. It
        # runs first: a soft interrupt that lands during it is seen by the sync
        # check below, and nothing awaits between that check and the
        # registration in ``_await_armable_request`` (spec 2026-11-23 setting §4.1).
        values = await self._armable_values_for(method, params, request)
        if values is None:
            response = await self._await_pending_request(request)
            # Record refusals in _user_terminated_tool_ids so the Codex compute
            # can surface them as ToolResultLink.error when the matching
            # function_call_output lands in the JSONL. Not for an agent-created
            # run: TwiCC declined at once, no user refused (design 2026-12-06 §4.4).
            if not getattr(self, "agent_created", False):
                self._record_decision_outcome(method, params, response)
            return response
        if self._is_released_on_arrival(method, params, request):
            # Rule 2: Codex already dropped this approval with the aborted main
            # turn. Release it without registering it, so the reader thread
            # can read the interrupt and the turn end.
            self._label_interrupted(params)
            self._logger.info(
                "[session %s] Declining %s request %s at once: queued before a soft interrupt",
                self.session_id, request.tool_name, request.request_id,
            )
            return {"decision": "decline"}
        outcome = await self._await_armable_request(request, values)
        if outcome.resolution is AutoResolution.TIMER_DENY:
            self._handle_auto_deny(params, request)
        elif outcome.resolution is AutoResolution.RELEASED:
            # Rule 2 or rule 3: like an interrupt or a kill, no reason is sent.
            self._label_interrupted(params)
        elif outcome.resolution is AutoResolution.IMMEDIATE:
            # An agent-created ephemeral run (design 2026-12-06 §4.4): resolved at
            # arrival, nobody waited. No auto-deny label or reason, no interrupt
            # label, no decision record.
            pass
        else:
            # A human answer, or an automatic approve, which records nothing.
            self._record_decision_outcome(method, params, outcome.response)
        return outcome.response

    def _immediate_decline(self, request: PendingRequest) -> dict:
        """Refuse ``request`` at once, for an agent-created ephemeral run (design 2026-12-06 §4.4)."""
        return decline_response_for_tool(request.tool_name)

    def _handle_auto_deny(self, params: dict | None, request: PendingRequest) -> None:
        """Label the auto-denied item and start telling the model why (never awaits).

        Runs while the SDK reader thread still waits for this handler, so the
        reason is sent from a separate task: an RPC awaited here could never
        read its response (spec 2026-11-23 codex-yolo auto-deny §2.5, §4).

        After a soft interrupt of the main thread, requested after Codex created
        this request (``startedAtMs``; the request can reach TwiCC later, queued
        behind another one), the turn was aborted: no reason is sent (it would
        tell the model, at the next turn, that nobody answered), and the item
        keeps or gets the interrupt label. Sub-agent turns survive that
        interrupt (Codex does not cascade it), so their requests get the reason.
        """
        params = params or {}
        item_id = params.get("itemId")
        thread_id = params.get("threadId")
        if self._is_main_thread_request_before_soft_interrupt(params, request):
            self._label_interrupted(params)
            self._logger.info(
                "[session %s] Auto-denied %s after a soft interrupt: no reason sent",
                self.session_id, request.request_id,
            )
            return
        if isinstance(item_id, str) and item_id:
            self._user_terminated_tool_ids[item_id] = ui_message_text(
                "TwiCC denied this action automatically: nobody answered in time",
                "backend.codex.actionAutoDenied",
            )
        if not isinstance(thread_id, str) or not thread_id or self._thread is None:
            return
        task = self._spawn(self._send_auto_deny_reason(thread_id))
        self._auto_deny_inject_tasks.add(task)
        task.add_done_callback(self._auto_deny_inject_tasks.discard)

    def _is_main_thread_request_before_soft_interrupt(self, params: dict, request: PendingRequest) -> bool:
        """Whether ``params`` belong to the main thread and a soft interrupt came after Codex created them.

        Codex's ``startedAtMs`` dates the creation; without it, the arrival in
        TwiCC (``request.created_at``) stands for it. An interrupt at the same
        instant counts.

        The interrupt instant is the later of the Codex stamp and the base
        ``_interrupt_requested_at``: ``interrupt_agent`` sets the base one, then
        awaits a broadcast before ``soft_interrupt`` sets the Codex one, and a
        deadline in that window must not tell the model that nobody answered.
        A base stamp whose soft interrupt never reached Codex does not count.
        """
        if self._thread is None or params.get("threadId") != self._thread.id:
            return False
        interrupt_ms = self._soft_interrupt_requested_at_ms
        base_at = self._interrupt_requested_at
        if base_at is not None and base_at != self._unsent_interrupt_requested_at:
            base_ms = base_at * 1000
            interrupt_ms = base_ms if interrupt_ms is None else max(interrupt_ms, base_ms)
        if interrupt_ms is None:
            return False
        started_at = params.get("startedAtMs")
        started_ms = started_at if isinstance(started_at, int) else request.created_at * 1000
        return interrupt_ms >= started_ms

    def _is_released_on_arrival(self, method: str, params: dict | None, request: PendingRequest) -> bool:
        """Rule 2 for a queued request: a main-thread action request created before a soft interrupt.

        Spec 2026-11-23 setting §4.1. Codex dropped it with the aborted main
        turn, so it resolves at once with ``decline``, whatever the action
        setting. Only in the session's Codex mode ``yolo``: other modes are
        outside this feature. Sync, so no interrupt can land between this
        check and the registration that follows it.
        """
        if self._codex_policy_mode != "yolo" or method not in _AUTO_DENY_METHODS:
            return False
        return self._is_main_thread_request_before_soft_interrupt(params or {}, request)

    def _label_interrupted(self, params: dict | None) -> None:
        """Give the request's item the interrupt label, unless it has a label already."""
        item_id = (params or {}).get("itemId")
        if isinstance(item_id, str) and item_id:
            self._user_terminated_tool_ids.setdefault(
                item_id, ui_message_text("User interrupted the turn", "backend.codex.turnInterrupted"),
            )

    async def _send_auto_deny_reason(self, thread_id: str) -> None:
        """Tell the model on ``thread_id`` why its action was denied (spec §4.2).

        The ``decline`` alone already keeps the agent working, so a failure is
        only logged. A multi-agent v2 sub-agent refuses any direct input: that
        refusal is expected, not a warning. So is a failure once the agent is
        dead (killed while the send waited): the transport closed on purpose.
        A dead agent sends nothing: its closed client would start a new
        app-server on first use.
        """
        if self.state == AgentState.DEAD:
            return
        try:
            await self._thread.inject_message(AUTO_DENY_MESSAGE, role="developer", thread_id=thread_id)
        except Exception as exc:
            if isinstance(exc, JsonRpcError) and _V2_SUBAGENT_DIRECT_INPUT_ERROR in (exc.message or ""):
                self._logger.debug(
                    "[session %s] Auto-deny reason not sent to v2 sub-agent thread %s: %s",
                    self.session_id, thread_id, exc.message,
                )
                return
            if self.state == AgentState.DEAD:
                self._logger.debug(
                    "[session %s] Auto-deny reason not sent to thread %s: agent stopped (%s)",
                    self.session_id, thread_id, exc,
                )
                return
            self._logger.warning(
                "[session %s] Auto-deny reason not sent to thread %s: %s", self.session_id, thread_id, exc,
            )
        else:
            self._logger.info("[session %s] Auto-deny reason sent to thread %s", self.session_id, thread_id)

    def _enrich_params_with_item_payload(
        self, method: str, params: dict | None,
    ) -> dict | None:
        """For ``fileChange``, attach the streamed item payload (the diff).

        Other methods pass through unchanged. We do this BEFORE constructing
        the PendingRequest so ``tool_input`` carries the join data (under
        ``_item_payload``) and the frontend doesn't have to do a side fetch.

        The underscore prefix on ``_item_payload`` signals it's a synthetic
        side-band field, not from the Codex schema.
        """
        if method != "item/fileChange/requestApproval":
            return params
        if not params:
            return params
        item_id = params.get("itemId")
        if not item_id:
            return params
        payload = self._items_by_id.get(item_id)
        if payload is None:
            return params
        return {**params, "_item_payload": payload}

    async def _effective_permission_mode(self) -> str | None:
        """The session's permission mode after the untrusted trust clamp.

        Mirrors :meth:`_run_turn`: an untrusted project re-clamps to the
        untrusted-allowed set (``yolo`` stripped), so a caller
        gating on a permissive mode (e.g. auto-approving MCP tool calls in
        ``yolo``) sees the SAME mode the turn's Codex policy was built from —
        never the raw, pre-clamp bundle value that would bypass the trust floor.
        """
        mode = self.agent_settings.permission_mode
        if self._untrusted:
            from twicc.core.services.trust import clamp_permission_mode_for_untrusted

            mode = await sync_to_async(clamp_permission_mode_for_untrusted)(
                Provider.CODEX, mode,
            )
        return mode

    async def _should_auto_approve_work_dir(
        self, method: str, enriched_params: dict | None,
    ) -> bool:
        """True if this approval targets ONLY the session's system work dirs.

        Mirrors the Claude path: extract the request's full footprint, require
        it fully enumerable and entirely inside ``self._work_dirs``, then gate
        on a live untrusted read (auto-approval is off in untrusted projects).
        Containment is checked first so the trust DB read only happens for a
        request already proven in-scope.
        """
        paths, fully_known = extract_codex_approval_paths(method, enriched_params)
        if not self._targets_only_work_dirs(paths, fully_known):
            return False
        return not await self._project_untrusted_now()

    async def _project_untrusted_now(self) -> bool:
        """Live trust read of the project (the approval gates never trust a cached value)."""
        # Imported here: tests patch ``trust.project_is_untrusted``.
        from twicc.core.services.trust import project_is_untrusted

        return await sync_to_async(project_is_untrusted)(self.project_id, directory=self.cwd)

    async def _armable_values_for(
        self, method: str, params: dict | None, request: PendingRequest,
    ) -> ArmableValues | None:
        """The deny and approve values that make this request armable, else ``None``.

        Armable for the two action methods when the session's Codex mode is
        ``yolo`` in a trusted project (spec 2026-11-23 codex-yolo auto-deny §3).
        Read once, when the request reaches TwiCC. The trust read runs only for
        a candidate. The approve value accepts this request only, never "for
        session" (spec 2026-11-23 setting §4). ``origin_at`` is when Codex created
        the request (``startedAtMs``), else its arrival in TwiCC: an interrupt
        compares with it.
        """
        if method not in _AUTO_DENY_METHODS or self._codex_policy_mode != "yolo":
            return None
        if await self._project_untrusted_now():
            return None
        started_at = (params or {}).get("startedAtMs")
        origin_at = started_at / 1000 if isinstance(started_at, int) else request.created_at
        return ArmableValues({"decision": "decline"}, {"decision": "accept"}, origin_at)

    # Item types from ``_items_by_id`` that produce a ``function_call_output``
    # in the JSONL (and therefore can be matched by ``_user_terminated_tool_ids``).
    # We keep this set tight to avoid marking dead entries on cancel turn —
    # the lookup is harmless if we over-include, but the explicit list
    # documents which kinds we expect to surface as ``ToolResultLink``.
    # The SDK item-types stream as camelCase per ``model_dump(by_alias=True)``;
    # values here match what ``_items_by_id`` will hold.
    _CANCELLABLE_ITEM_TYPES: ClassVar[frozenset[str]] = frozenset({
        "commandExecution",
        "fileChange",
    })

    def _record_decision_outcome(
        self,
        method: str,
        params: dict | None,
        response: dict,
    ) -> None:
        """If the user refused the request, mark the matching itemId(s).

        Called from ``_async_approval_handler`` immediately after
        ``_await_pending_request`` or ``_await_armable_request`` returns (never
        after an automatic deny or a release). Three refusal shapes:

        - ``commandExecution`` / ``fileChange`` with ``decision == "decline"``:
          mark just the current itemId.
        - ``commandExecution`` / ``fileChange`` with ``decision == "cancel"``:
          mark the current itemId AND every in-flight item in
          ``_items_by_id`` whose type is in :attr:`_CANCELLABLE_ITEM_TYPES`
          (Codex will abort the whole turn — each in-flight tool gets
          an "aborted by user" output line).
        - ``permissions`` with empty granted profile:
          mark just the current itemId.

        ``ELICITATION_METHOD`` / ``REQUEST_USER_INPUT_METHOD`` are a no-op —
        see the early return below.

        ``response`` is the dict the frontend sent through
        ``resolve_pending_request``; ``params`` are the original Codex
        request params that contain ``itemId``. No-op if either is missing
        an itemId we can route from.
        """
        if method in (ELICITATION_METHOD, REQUEST_USER_INPUT_METHOD):
            # No side-table marking: an MCP tool call the user declines or
            # cancels surfaces in the JSONL as a ``mcp_tool_call_end`` with a
            # ``{"Err": …}`` result, which the compute already converts into
            # an errored ToolResultLink (``_mcp_tool_call_end_error``) — the
            # spinner stops on its own. Generic elicitations / user-input
            # forms have no tool item at all.
            return
        if not params:
            return
        item_id = params.get("itemId")
        if not isinstance(item_id, str) or not item_id:
            return

        if method == "item/permissions/requestApproval":
            granted = response.get("permissions")
            if not granted:
                # Empty granted profile = user refused permissions.
                self._user_terminated_tool_ids[item_id] = ui_message_text("User refused permissions", "backend.codex.permissionsRefused")
                self._logger.debug(
                    "Codex decision recorded: session=%s itemId=%s "
                    "outcome=permissions_denied reason=%r",
                    self.session_id, item_id, "User refused permissions",
                )
            else:
                self._logger.debug(
                    "Codex decision recorded: session=%s itemId=%s "
                    "outcome=permissions_granted (no marking)",
                    self.session_id, item_id,
                )
            return

        # command / file
        decision = response.get("decision")
        if decision == "decline":
            self._user_terminated_tool_ids[item_id] = ui_message_text("User denied this action", "backend.codex.actionDenied")
            self._logger.debug(
                "Codex decision recorded: session=%s itemId=%s "
                "outcome=decline reason=%r",
                self.session_id, item_id, "User denied this action",
            )
            return
        if decision == "cancel":
            self._user_terminated_tool_ids[item_id] = ui_message_text("User cancelled this turn", "backend.codex.turnCancelled")
            # Also mark every other in-flight function-call item. The user
            # asked for "tous les tools qui n'ont pas été terminés doivent
            # être marqués" — we iterate _items_by_id which holds every
            # item that emitted item/started but not item/completed yet.
            siblings_marked: list[str] = []
            for other_id, payload in self._items_by_id.items():
                if other_id == item_id:
                    continue
                if payload.get("type") in self._CANCELLABLE_ITEM_TYPES:
                    self._user_terminated_tool_ids[other_id] = ui_message_text("User cancelled this turn", "backend.codex.turnCancelled")
                    siblings_marked.append(other_id)
                    self._logger.debug(
                        "Codex cancel: marking sibling session=%s itemId=%r type=%r",
                        self.session_id, other_id, payload.get("type"),
                    )
            self._logger.debug(
                "Codex decision recorded: session=%s itemId=%s "
                "outcome=cancel reason=%r siblings_marked=%s",
                self.session_id, item_id,
                "User cancelled this turn", siblings_marked,
            )
            return
        # Anything else (notably "approve" on command/file) is a pass-through
        # with no map entry — trace it so the smoke-test grep shows the
        # full approve/deny picture for each itemId.
        self._logger.debug(
            "Codex decision recorded: session=%s itemId=%s "
            "outcome=%s (no marking)",
            self.session_id, item_id, decision,
        )
