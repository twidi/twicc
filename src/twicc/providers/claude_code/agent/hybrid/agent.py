"""Hybrid Claude Code agent: drives the interactive CLI (TUI) in tmux.

Implements the :class:`BaseAgent` contract without an SDK message loop.
State transitions are pushed from the outside:

- the sessions watcher's JSONL bridge calls :meth:`on_jsonl_user_message` /
  :meth:`on_jsonl_progress` / :meth:`on_jsonl_turn_end` as lines land;
- the hybrid hooks watcher delivers the single injected ``PermissionRequest``
  hook via :meth:`on_permission_request`;
- a light liveness monitor polls the tmux pane and transitions to DEAD when
  claude exits.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import mimetypes
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime, UTC
from pathlib import Path
from typing import Any
from uuid import uuid4

from asgiref.sync import sync_to_async
from claude_agent_sdk import PermissionResultAllow

from twicc.agent.base_agent import BaseAgent, StateChangeCallback
from twicc.agent.completion_types import CompletionSnapshot, NativeMessageRef
from twicc.agent.exceptions import SendDeliveryError
from twicc.agent.start_failure import classify_start_failure
from twicc.agent.states import AGENT_START_FAILED_KILL_REASON, AgentInfo, AgentState, PendingRequest
from twicc.core.enums import Provider
from twicc.core.ui_messages import ui_message, ui_message_text
from twicc.core.services.attachments.manifest import build_manifest
from twicc.core.services.attachments.planner import ERROR_WITH_COMMAND, is_hybrid_command
from twicc.core.services.attachments.staging import ERROR_COMMIT_FAILED
from twicc.core.services.attachments.types import AttachmentContent
from twicc.paths import get_session_hybrid_dir
from twicc.providers.claude_code.title_control import TitleControlError, canonicalize_claude_title
from twicc.providers.live_sync import CompletionObservation
from twicc.providers.stop_errors import PROVIDER
from twicc.providers.claude_code.agent.permissions import (
    extract_claude_tool_paths,
    maybe_update_plan_file,
    order_suggestion_fields,
    permission_update_to_dict,
    serialize_and_filter_suggestions,
)

from . import tmux as hybrid_tmux
from .signals import HybridRenameEvidence
from .launch import HYBRID_HOOK_TIMEOUT_SECONDS, build_argv, chrome_onboarding_completed, write_addendum_file
from .responses import (
    DUMMY_REAP_STATUS,
    drop_path_for,
    status_path_for,
    to_hook_output,
    write_status,
)

logger = logging.getLogger(__name__)

# The trust dialog swallows pasted text entirely (verified empirically:
# pasting while it is up leaves the composer empty after the dialog is
# answered). The first paste therefore waits until no trust dialog is on
# screen. The pattern matches both the question and the confirm option of
# the current dialog wording, with older variants covered by "do you trust".
_TRUST_DIALOG_RE = re.compile(r"trust this folder|do you trust", re.IGNORECASE)


class HybridClaudeAgent(BaseAgent):
    """Claude Code session driven by the interactive CLI in tmux."""

    provider = Provider.CLAUDE_CODE
    # Discriminator used by the manager / WS layer to branch hybrid-specific
    # behavior without isinstance checks across modules.
    is_hybrid = True

    # First-paste readiness: poll until the TUI shows its empty composer
    # (tmux.composer_ready). Covers the warm-up (nothing drawn yet) and the
    # trust dialog (which swallows pastes — verified; it should not appear
    # in real TwiCC flows, where project trust is settled in the CLI's global
    # config file (~/.claude.json or its configured-home equivalent)
    # before launch). The bounded wait can be long: the user answers the
    # dialog inside the embedded terminal.
    READY_POLL_INTERVAL = 1.0
    READY_TIMEOUT = 600.0
    LIVENESS_INTERVAL = 5.0
    # While the terminal is flagged blocked, poll the composer at this cadence
    # to clear the flag as soon as it frees up (the user resolved the dialog /
    # cleared their TUI draft) without waiting for the next paste attempt.
    BLOCK_POLL_INTERVAL = 2.5

    def __init__(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        agent_settings: Any,
    ) -> None:
        super().__init__(session_id, project_id, cwd, agent_settings)
        self.agent_pid: int | None = None
        self._untrusted = False
        self._first_paste_task: asyncio.Task[None] | None = None
        # The first message's paste: started (it may have reached the CLI,
        # its send can only be "uncertain"), then landed. A death before the
        # start never received it: the send is rejected, the user can retry.
        self._first_paste_started = False
        self._first_paste_landed = False
        # Called once the first paste landed (composer attachments: the
        # release of the delivered staging entries), never otherwise.
        self._on_delivered: Callable[[], Any] | None = None
        # True from the moment ``start`` launches (or adopts) a CLI. A start
        # refused before that has no CLI to ask for a graceful ``/exit``.
        self._cli_launched = False
        self._liveness_task: asyncio.Task[None] | None = None
        # Background retry tasks for settings. Title publication has its own
        # single worker and never uses these independent auto-paste tasks.
        self._auto_paste_tasks: dict[str, asyncio.Task[None]] = {}
        # Serializes ready-check + paste pairs: two concurrent pastes would
        # race on the shared tmux buffer and on the composer-free check.
        self._paste_lock = asyncio.Lock()
        self._title_rename_future: asyncio.Future | None = None
        self._title_rename_title: str | None = None
        self._title_rename_armed = False
        self._title_rename_commands: list[str] = []
        # GUI-answer expiry timers, one per registered pending request
        # (keyed by hook nonce): when the CLI-side hook timeout reaps the
        # polling hook, the widget degrades to the badge-only marker.
        self._gui_expiry_tasks: dict[str, asyncio.Task[None]] = {}
        # Read by ClaudeCodeAgentManager._on_state_change for every Claude
        # Code agent (old-ProcessRun purge at first USER_TURN).
        self._old_runs_purged = False
        self._first_user_turn_reached = False
        self._first_turn_done_event = asyncio.Event()
        # True while the current ASSISTANT_TURN was started by a local
        # slash-command echo (not a real prompt): only then does the
        # command's <local-command-stdout> ack end the turn. Mid-real-turn
        # acks (e.g. the auto /rename's) are ignored — one once reaped a
        # live permission prompt, denying it behind the user's back.
        self._local_cmd_turn = False
        self._completion_final_ref: NativeMessageRef | None = None
        self._completion_start_token: str | None = None
        self._completion_hook_checks: set[str] = set()
        # True when TwiCC tried to paste (a user send or an auto command) and
        # the composer wasn't free — a TUI dialog is open or the user has text
        # typed in the terminal. Surfaced verbatim in get_info().extra so any
        # client (live, late-opened, reloaded) can steer the user to the
        # terminal. A poll clears it as soon as the composer frees up.
        self._terminal_blocked = False
        self._block_poll_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------
    # Manager-contract shims (SDK-agent methods reached on every Claude
    # Code agent regardless of flavor)
    # ------------------------------------------------------------------

    def _set_state(self, new_state: AgentState) -> None:
        super()._set_state(new_state)
        if new_state == AgentState.USER_TURN:
            self._first_user_turn_reached = True
            self._first_turn_done_event.set()
        elif new_state == AgentState.DEAD:
            self._first_turn_done_event.set()

    def get_pid(self) -> int | None:
        return self.agent_pid

    def get_info(self) -> AgentInfo:
        # Attach the hybrid-specific live state bag (broadcast verbatim to the
        # front, live and in the initial snapshot). The flag is raw — the
        # front decides whether/when to surface it.
        return super().get_info()._replace(
            extra={"mode": "hybrid", "terminal_blocked": self._terminal_blocked},
        )

    def get_expired_recurring_crons(self) -> list:
        # Crons on hybrid sessions are out of scope (V1): the manager's cron
        # expiry monitor polls every USER_TURN agent, so answer "none".
        return []

    async def discard_active_tool(self, tool_use_id: str) -> bool:
        # No live active-tools feed in hybrid mode (no PreToolUse hook in V1).
        return False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(
        self,
        text: str,
        on_state_change: StateChangeCallback,
        resume: bool = True,
        *,
        images: list[dict] | None = None,
        documents: list[dict] | None = None,
        adopt: bool = False,
        content: AttachmentContent | None = None,
        on_delivered: Callable[[], Any] | None = None,
        completion_token: str | None = None,
        completion_cursor: int | None = None,
    ) -> None:
        """Create the tmux session and schedule the first paste.

        IMPORTANT: this is awaited under the MANAGER-WIDE lock
        (``_register_and_start``) — it must return fast. Only the tmux
        creation happens inline; the first paste (with its TUI warm-up
        delay and possible trust-dialog wait) runs in a background task.

        ``adopt=True`` attaches to an ALREADY-RUNNING tmux session that
        survived a TwiCC restart: nothing is created and nothing is pasted —
        the agent simply binds to the live pane, reports USER_TURN (the
        JSONL bridge corrects it on the next ingested lines) and starts the
        liveness monitor. ``text`` is ignored in that case.

        ``content`` (committed composer attachments) replaces ``text`` /
        ``images`` / ``documents`` in the first paste (see
        :meth:`_materialize_content`). A content that cannot be pasted (a
        command, or ``@`` references the CLI could not resolve) raises
        ``SendDeliveryError`` here, before anything is launched or scheduled:
        the first paste swallows its own errors. ``on_delivered`` is called
        once the first paste landed, never on a timeout, a paste failure, a
        cancellation or an adoption.
        """
        self._title_launch_entered = True
        self._state_change_callback = on_state_change

        if adopt:
            self._cli_launched = True
            self.agent_pid, _ = await asyncio.to_thread(
                hybrid_tmux.pane_status, self.session_id,
            )
            logger.info(
                "Adopted surviving hybrid CLI for session %s (pid=%s)",
                self.session_id, self.agent_pid,
            )
            # The CLI keeps its launch-time provider homes until it exits; a
            # .env change since then would make it write elsewhere. Warn.
            if self.agent_pid is not None:
                from twicc.provider_homes import provider_env_overlay, provider_home_mismatches

                env = await asyncio.to_thread(hybrid_tmux.read_process_environ, self.agent_pid)
                if env is not None:
                    overlay = provider_env_overlay()
                    for key in provider_home_mismatches(env):
                        logger.warning(
                            "Adopted hybrid CLI for session %s (pid=%s) runs with %s=%r, "
                            "this instance is configured with %r — it keeps its launch-time "
                            "home until it exits",
                            self.session_id, self.agent_pid, key, env.get(key), overlay.get(key),
                        )
            callback = getattr(self, '_on_title_ready', None)
            if callback is not None:
                await callback(self)
            self._set_state(AgentState.USER_TURN)
            await self._notify_state_change()
            self._start_liveness_monitor()
            return

        completion_token = completion_token or str(uuid4())
        self._completion_start_token = completion_token
        # Before any await. No stream, no ``source_ref`` (turn triggers spec §6, hybrid mode).
        delivered_text, attachment_count = self._turn_trigger_delivery_text_and_count(text, content, images, documents)
        self._turn_trigger_note_delivery(completion_token, delivered_text, attachment_count=attachment_count)
        if completion_cursor is not None:
            self._completion_source_floor = completion_cursor
        if not is_hybrid_command(text):
            self._timeline_capture_input(completion_token, content.user_text if content is not None else text)
            self._completion_input_pending(completion_token)

        if content is not None:
            # Synchronous refusals, before any launch or scheduling.
            try:
                self._refuse_command_with_content(content)
                await self._check_reference_dir(content)
            except SendDeliveryError:
                # Refused before any paste: not a turn cause (the manager does not settle it as rejected).
                self._turn_trigger_forget_delivery(completion_token)
                raise

        # The JSONL appears only when the first message is submitted; make
        # sure the watcher picks it up quickly (same as the SDK agent).
        from twicc.providers.claude_code.sessions_watcher import get_watcher
        get_watcher().request_fast_poll()

        # Trust clamp (security floor, trust design §13.4) — identical to the
        # SDK agent: resolve the project's effective trust and clamp the
        # permission mode before it reaches the CLI flags.
        def _resolve_trust_clamp() -> tuple[bool, str]:
            from twicc.core.services.trust import (
                clamp_permission_mode_for_untrusted,
                project_is_untrusted,
            )

            untrusted = project_is_untrusted(self.project_id, directory=self.cwd)
            mode = self.agent_settings.permission_mode
            if untrusted:
                mode = clamp_permission_mode_for_untrusted(Provider.CLAUDE_CODE, mode)
            return untrusted, mode

        self._untrusted, clamped_mode = await sync_to_async(_resolve_trust_clamp)()
        if clamped_mode != self.agent_settings.permission_mode:
            self.agent_settings = self.agent_settings._replace(permission_mode=clamped_mode)

        if self.agent_settings.claude_in_chrome and not await asyncio.to_thread(chrome_onboarding_completed):
            await self._withhold_chrome()

        addendum = await sync_to_async(self._read_system_prompt_addendum)()
        addendum_path = await asyncio.to_thread(
            write_addendum_file, self.session_id, addendum,
        )
        temp_title = await self._resolve_temp_title(text)
        # Same work dirs as the SDK agent (artifacts/scratch, shared
        # orchestration scratch) + the hybrid dir (attachments) — all granted
        # prompt-free via --add-dir.
        work_dirs = await self._resolve_and_create_work_dirs()
        hybrid_dir = await asyncio.to_thread(get_session_hybrid_dir, self.session_id)
        # The interactive CLI asks to trust each --add-dir that no trusted entry
        # covers, and nobody answers in tmux: trust their roots (TwiCC's own
        # artifacts/, scratch/ and hybrid/ dirs), once for every session.
        await self._trust_own_dirs()
        code_mode = await self._start_needs_code_mode(resume)
        argv = build_argv(
            session_id=self.session_id,
            settings=self.agent_settings,
            resume=resume,
            temp_title=temp_title,
            addendum_path=addendum_path,
            add_dirs=[*work_dirs, str(hybrid_dir)],
            untrusted=self._untrusted,
            code_mode=code_mode,
        )

        def _create() -> tuple[int | None, bool]:
            # A leftover tmux session here can only hold a DEAD pane (live
            # ones are adopted at boot, not restarted): clear it so
            # new-session does not fail on the name collision.
            if hybrid_tmux.session_exists(self.session_id):
                hybrid_tmux.kill_session(self.session_id)
            hybrid_tmux.create_session(self.session_id, self.cwd, argv)
            return hybrid_tmux.pane_status(self.session_id)

        self.agent_pid, _ = await asyncio.to_thread(_create)
        self._cli_launched = True
        # The tmux session exists: the launch is over, later failures are not start failures.
        self.handoff_attempted = True
        logger.info(
            "Hybrid CLI launched for session %s (pid=%s, resume=%s)",
            self.session_id, self.agent_pid, resume,
        )
        callback = getattr(self, '_on_title_ready', None)
        if callback is not None:
            # rename() owns the guarded paste and preserves onboarding waits.
            await callback(self)
        self._on_delivered = on_delivered
        self._first_paste_task = self._spawn(
            self._first_paste(text, images, documents, content),
            name=f"hybrid-first-paste-{self.session_id}",
        )
        self._start_liveness_monitor()

    async def _first_paste(
        self,
        text: str,
        images: list[dict] | None,
        documents: list[dict] | None,
        content: AttachmentContent | None = None,
    ) -> None:
        """Background task: wait for the TUI (and any trust dialog), then paste."""
        pasted = False
        try:
            if content is not None:
                full_text = await self._materialize_content(content)
            else:
                full_text = await self._materialize_attachments(text, images, documents)
            ready = await self._wait_until_composer_ready()
            if self.state == AgentState.DEAD:
                return
            self._first_paste_started = True
            await asyncio.to_thread(hybrid_tmux.paste_text, self.session_id, full_text)
            pasted = True
            self._first_paste_landed = True
            if self.state == AgentState.DEAD:
                return
            if self._completion_start_token is not None:
                self._completion_input_settled(self._completion_start_token, "accepted" if ready else "uncertain")
            if ready:
                # A paste made after the readiness timeout may have been
                # swallowed: only a paste onto a ready composer is delivered.
                await self._notify_delivered()
            # Native ingress can already complete while delivery callbacks wait.
            if self.state == AgentState.STARTING and not self._completion_enabled:
                self._set_state(AgentState.ASSISTANT_TURN)
                self.last_activity = time.time()
                await self._notify_state_change()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception(
                "First paste failed for hybrid session %s", self.session_id,
            )
            if self.state != AgentState.DEAD:
                self.error = f"First paste failed: {e}"
                self.error_ui_message = (
                    getattr(e, "ui_message", None)
                    or (getattr(e.args[0], "ui_message", None) if e.args else None)
                    or ui_message("backend.claude.first_paste_failed", {"diagnostic": str(e)})
                )
            if not pasted and self._completion_start_token is not None:
                # Not a turn cause. Never pasted: a rejected send the user can
                # retry, with this failure as its report. A paste that started
                # (then failed, e.g. on Enter) may have reached the CLI: uncertain.
                self._turn_trigger_forget_delivery(self._completion_start_token)
                if self._first_paste_started:
                    self._completion_input_settled(self._completion_start_token, "uncertain")
                else:
                    self._completion_input_settled(
                        self._completion_start_token, "rejected",
                        failure=e if isinstance(e, SendDeliveryError) else SendDeliveryError(
                            f"First paste failed: {e}", ui_message=self.error_ui_message
                            or ui_message("backend.claude.first_paste_failed", {"diagnostic": str(e)}),
                        ),
                    )
            if self.state != AgentState.DEAD:
                self.kill_reason = "startup-failed"
                await asyncio.to_thread(hybrid_tmux.kill_session, self.session_id)
                await self._transition_to_dead()

    async def _trust_own_dirs(self) -> None:
        """Trust the roots of TwiCC's own ``--add-dir`` dirs in the CLI; a failure only logs (the dialog shows).

        The roots come from :mod:`twicc.paths`, never from the add-dirs: a user
        directory added later must not make its parent trusted.
        """
        from twicc.paths import get_artifacts_dir, get_hybrid_dir, get_scratch_dir
        from twicc.providers.claude_code.trust import ensure_own_dirs_trusted

        roots = [str(get_artifacts_dir()), str(get_scratch_dir()), str(get_hybrid_dir())]
        try:
            written = await asyncio.to_thread(ensure_own_dirs_trusted, roots)
        except Exception:
            logger.exception("Could not trust TwiCC's own dirs for hybrid session %s", self.session_id)
            return
        if written:
            logger.info("Hybrid session %s: trusted TwiCC's own dirs %s in the CLI", self.session_id, written)

    async def _withhold_chrome(self) -> None:
        """Launch without Chrome and record it: the session's ``claude_in_chrome`` becomes False in the DB.

        The CLI's one-time Chrome intro dialog is not completed in its global config, and nobody answers
        it in a tmux session (the launch would stay in "starting" until the starting timeout).
        """
        logger.info(
            "Claude in Chrome onboarding not completed in the CLI: hybrid session %s launches without Chrome",
            self.session_id,
        )
        self.agent_settings = self.agent_settings._replace(claude_in_chrome=False)

        from twicc.pending_agent_settings import replace_pending_agent_settings

        # A new session has no row yet: the watcher creates it from the pending
        # bundle, which must not bring Chrome back (the next send would then
        # restart the CLI to "apply" it, and drop it again).
        replace_pending_agent_settings(self.session_id, claude_in_chrome=False)

        from channels.layers import get_channel_layer

        from twicc.core.models import Session, TimelineActor
        from twicc.core.serializers import serialize_session
        from twicc.core.services.session_update import persist_session_settings
        from twicc.providers.db_writer import run_under_db_write_lock

        await run_under_db_write_lock(
            lambda: sync_to_async(persist_session_settings)(
                self.session_id, {"claude_in_chrome": False},
                actor=TimelineActor.SYSTEM, reason="switch-hybrid",
            )
        )
        session = await sync_to_async(Session.objects.select_related("project").filter(id=self.session_id).first)()
        channel_layer = get_channel_layer()
        if session is not None and channel_layer is not None and not session.hidden:
            await channel_layer.group_send(
                "updates",
                {"type": "broadcast", "data": {"type": "session_updated", "session": serialize_session(session)}},
            )

    async def _notify_delivered(self) -> None:
        """Call the one-shot ``on_delivered`` callback; its failure is only logged."""
        callback, self._on_delivered = self._on_delivered, None
        if callback is None:
            return
        try:
            result = callback()
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.exception(
                "Delivery callback failed for hybrid session %s", self.session_id,
            )

    async def _wait_until_composer_ready(self) -> bool:
        """Block until the TUI shows its empty composer (bounded wait).

        ``composer_ready`` is the single readiness signal: it stays False
        through the warm-up render, the trust dialog (which swallows pasted
        text — verified) and any other blocking first screen, and flips
        True exactly when a paste can land. On timeout we paste anyway
        (worst case the paste is lost and the user re-sends — better than
        text silently never arriving while the agent looks alive forever).

        Returns ``True`` when the composer is ready, ``False`` on a timeout
        or once the agent is DEAD.
        """
        deadline = time.monotonic() + self.READY_TIMEOUT
        trust_logged = False
        while time.monotonic() < deadline:
            if self.state == AgentState.DEAD:
                return False
            if await asyncio.to_thread(hybrid_tmux.composer_ready, self.session_id):
                return True
            if not trust_logged:
                screen = await asyncio.to_thread(
                    hybrid_tmux.capture_pane, self.session_id,
                )
                if screen and _TRUST_DIALOG_RE.search(screen):
                    trust_logged = True
                    logger.info(
                        "Trust dialog detected for hybrid session %s — waiting "
                        "for the user to answer it in the terminal",
                        self.session_id,
                    )
            await asyncio.sleep(self.READY_POLL_INTERVAL)
        logger.warning(
            "TUI composer still not ready after %.0fs for hybrid session %s — "
            "pasting anyway",
            self.READY_TIMEOUT, self.session_id,
        )
        return False

    async def send(
        self,
        text: str,
        *,
        images: list[dict] | None = None,
        documents: list[dict] | None = None,
        content: AttachmentContent | None = None,
        completion_token: str | None = None,
        completion_cursor: int | None = None,
        keep_approve_block: bool = False,
    ) -> bool:
        """Paste a follow-up message into the TUI composer.

        ``content`` (committed composer attachments) replaces ``text`` /
        ``images`` / ``documents`` (see :meth:`_materialize_content`). A
        command with content is refused before anything is written or pasted.

        ``keep_approve_block`` mirrors the SDK agent's ``send`` for the cron
        renewal, and is ignored: a hybrid session never arms an approval
        timeout (spec 2026-11-23, rule 1b).
        """
        completion_token = completion_token or str(uuid4())
        # Before any await. No stream, no ``source_ref`` (turn triggers spec §6, hybrid mode).
        delivered_text, attachment_count = self._turn_trigger_delivery_text_and_count(text, content, images, documents)
        self._turn_trigger_note_delivery(completion_token, delivered_text, attachment_count=attachment_count)
        if completion_cursor is not None:
            self._completion_source_floor = completion_cursor
        if not is_hybrid_command(text):
            self._timeline_capture_input(completion_token, content.user_text if content is not None else text)
            self._completion_input_pending(completion_token)
        try:
            if content is not None:
                self._refuse_command_with_content(content)
                full_text = await self._materialize_content(content)
            else:
                full_text = await self._materialize_attachments(text, images, documents)
            # Pre-paste guard: with a TUI dialog open the paste is swallowed and
            # its trailing Enter would VALIDATE the highlighted option (verified
            # empirically); with text already typed in the TUI composer it would
            # append to and submit the user's draft. Fail fast instead — the
            # frontend restores the message into the TwiCC composer.
            if not await self._checked_paste(full_text):
                self._completion_input_settled(completion_token, "rejected")
                raise SendDeliveryError(
                    "The Claude CLI is showing a dialog or has text typed in its "
                    "composer — resolve it in the Claude CLI terminal, then "
                    "send again.",
                    code="hybrid_composer_busy",
                    ui_message=ui_message("backend.claude.hybrid_composer_busy"),
                )
            self._completion_input_settled(completion_token, "accepted")
            self.last_activity = time.time()
            return True
        except SendDeliveryError:
            self._completion_input_settled(completion_token, "rejected")
            raise
        except BaseException:
            self._completion_input_settled(completion_token, "uncertain")
            raise

    async def _checked_paste(
        self, text: str, *, before_paste: Callable[[], Awaitable[bool]] | None = None,
    ) -> bool:
        """Atomically verify the composer is free, then paste.

        The lock serializes user sends and auto-pasted commands, so two
        pastes never race on the shared tmux paste buffer and the
        composer-free check is still valid when the paste lands.
        """
        async with self._paste_lock:
            ready = await asyncio.to_thread(
                hybrid_tmux.composer_ready, self.session_id,
            )
            if ready:
                if before_paste is not None and not await before_paste():
                    raise TitleControlError("rejected", "Claude title decision is obsolete")
                await asyncio.to_thread(
                    hybrid_tmux.paste_text, self.session_id, text,
                )
        # Update + broadcast the blocked flag OUTSIDE the lock (broadcasts are
        # never held under a lock): not-ready means the composer was busy.
        await self._set_terminal_blocked(not ready)
        return ready

    # ── Terminal-blocked live state ──────────────────────────────────────────
    async def _set_terminal_blocked(self, blocked: bool) -> None:
        """Update the blocked flag, manage the unblock poll, and broadcast.

        No-op when unchanged. Going blocked starts a poll that clears the flag
        as soon as the composer frees up; going free cancels it. Broadcasts the
        fresh ``get_info().extra`` so every client (live or late) sees it.
        """
        if self._terminal_blocked == blocked:
            return
        self._terminal_blocked = blocked
        if blocked:
            self._start_block_poll()
        else:
            self._cancel_block_poll()
        await self._notify_state_change()

    def _start_block_poll(self) -> None:
        if self._block_poll_task and not self._block_poll_task.done():
            return
        self._block_poll_task = self._spawn(
            self._poll_until_unblocked(), name=f"hybrid-block-poll-{self.session_id}",
        )

    def _cancel_block_poll(self) -> None:
        task = self._block_poll_task
        self._block_poll_task = None
        # Never cancel from inside the poll task itself (it returns on its own).
        if task and task is not asyncio.current_task():
            task.cancel()

    async def _poll_until_unblocked(self) -> None:
        """While blocked, watch the composer and clear the flag when it frees."""
        try:
            while self._terminal_blocked and self.state != AgentState.DEAD:
                await asyncio.sleep(self.BLOCK_POLL_INTERVAL)
                if self.state == AgentState.DEAD:
                    return
                if await asyncio.to_thread(hybrid_tmux.composer_ready, self.session_id):
                    self._terminal_blocked = False
                    self._block_poll_task = None
                    await self._notify_state_change()
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "Terminal-blocked poll failed for hybrid session %s", self.session_id,
            )

    async def _materialize_attachments(
        self,
        text: str,
        images: list[dict] | None,
        documents: list[dict] | None,
    ) -> str:
        """Save attachments to the hybrid dir and prepend ``@path`` mentions."""
        if not images and not documents:
            return text

        import mimetypes
        import secrets

        def _write_all() -> list[str]:
            hybrid_dir = get_session_hybrid_dir(self.session_id)
            paths: list[str] = []
            for block in [*(images or []), *(documents or [])]:
                source = block.get("source") or {}
                if source.get("type") != "base64" or not source.get("data"):
                    logger.warning(
                        "Skipping non-base64 attachment for hybrid session %s",
                        self.session_id,
                    )
                    continue
                import base64

                media_type = source.get("media_type") or "application/octet-stream"
                ext = mimetypes.guess_extension(media_type) or ".bin"
                # Randomized name on purpose (verified pitfall: the model can
                # answer from a meaningful filename without reading the file).
                path = hybrid_dir / f"att_{secrets.token_hex(6)}{ext}"
                path.write_bytes(base64.b64decode(source["data"]))
                paths.append(str(path))
            return paths

        paths = await asyncio.to_thread(_write_all)
        if not paths:
            return text
        mentions = "\n".join(f"@{p}" for p in paths)
        return f"{mentions}\n{text}"

    # ------------------------------------------------------------------
    # Composer attachments (spec §7.4, §7.5)
    # ------------------------------------------------------------------

    @staticmethod
    def _refuse_command_with_content(content: AttachmentContent) -> None:
        """Refuse composer attachments with a TUI command (spec §6.6).

        A leading ``/`` makes the paste a slash command whose arguments would
        swallow the manifest; a leading ``!`` switches the TUI to bash mode.
        The planner refuses this already; repeated here, synchronously, for a
        plan made for the SDK target before a switch to hybrid (spec §6.2).
        """
        if is_hybrid_command(content.user_text):
            raise SendDeliveryError(
                "Attachments cannot be sent with a command", code=ERROR_WITH_COMMAND,
                ui_message=ui_message("backend.claude.attachments_with_command"),
            )

    async def _check_reference_dir(self, content: AttachmentContent) -> Path | None:
        """The hybrid dir the inline files go to, or ``None`` without inline entry.

        The manifest grammar ends an inline line with ``@<path>`` where the
        path has no whitespace (spec §7.4), and the CLI's own mention pattern
        stops at whitespace too: from a data dir whose path contains
        whitespace, no reference could resolve. Refused before anything is
        written or pasted rather than pasting a mention the CLI cannot read.
        """
        if not any(entry.mode == "inline" for entry in content.manifest.entries):
            return None
        hybrid_dir = await asyncio.to_thread(get_session_hybrid_dir, self.session_id)
        if re.search(r"\s", str(hybrid_dir)):
            raise SendDeliveryError(
                f"Attachments cannot be referenced in hybrid mode from {hybrid_dir}: the "
                "TwiCC data directory path contains whitespace, which the Claude CLI file "
                "references do not support. Send the files from a non-hybrid session, or "
                "use a data directory without whitespace.",
                code=ERROR_COMMIT_FAILED,
                ui_message=ui_message("backend.claude.attachment_path_whitespace", {"path": str(hybrid_dir)}),
            )
        return hybrid_dir

    async def _materialize_content(self, content: AttachmentContent) -> str:
        """Write the inline parts to the hybrid dir and render the pasted text.

        Each native part becomes an ``att_<12 hex><ext>`` file (a random name,
        like the legacy path: the model must read the file, not guess from
        its name), whatever its kind — a text or PDF part only comes from a
        plan made for the SDK target (spec §6.2) and is written the same way.
        The manifest is then rendered in its hybrid variant, each inline line
        ending with the ``@<path>`` of its file. The pasted text is the raw
        user text, a blank line, then the block — or the block alone without
        user text. No ``<twicc:context>`` fold: hybrid never folds.
        """
        entries = content.manifest.entries
        inline_indexes = [index for index, entry in enumerate(entries) if entry.mode == "inline"]
        if len(inline_indexes) != len(content.native_parts):
            raise ValueError(ui_message_text(
                "The native parts do not match the inline manifest entries", "backend.claude.native_manifest_mismatch",
            ))
        hybrid_dir = await self._check_reference_dir(content)

        def _write_all() -> tuple[str | None, ...]:
            paths: list[str | None] = [None] * len(entries)
            for index, part in zip(inline_indexes, content.native_parts):
                ext = mimetypes.guess_extension(part.media_type) or ".bin"
                path = hybrid_dir / f"att_{secrets.token_hex(6)}{ext}"
                data = part.data.encode("utf-8") if isinstance(part.data, str) else part.data
                with open(path, "xb") as file:
                    file.write(data)
                paths[index] = str(path)
            return tuple(paths)

        hybrid_paths = await asyncio.to_thread(_write_all) if inline_indexes else (None,) * len(entries)
        block = build_manifest(content.manifest, hybrid_paths=hybrid_paths)
        return f"{content.user_text}\n\n{block}" if content.user_text else block

    # ------------------------------------------------------------------
    # Signal-driven transitions (hooks watcher + JSONL bridge, via manager)
    # ------------------------------------------------------------------

    async def on_permission_request(self, payload: dict, nonce: str) -> bool:
        """Reserve pending action before the hook's first asynchronous check."""
        if nonce in self._pending_requests:
            return True
        self._completion_hook_checks.add(nonce)
        self._completion_awaiting_changed(True)
        try:
            return await self._register_permission_request(payload, nonce)
        finally:
            self._completion_hook_checks.discard(nonce)
            self._completion_awaiting_changed(bool(self._pending_requests or self._completion_hook_checks))

    async def _register_permission_request(self, payload: dict, nonce: str) -> bool:
        """The injected hook fired: a TUI prompt is up — register a real,
        GUI-answerable pending request keyed on the hook's nonce.

        Returns ``True`` when registered (the hooks watcher leaves the drop
        file to this agent — deleted at resolution/clear/death), ``False``
        when declined (a stale drop re-fed after a TwiCC restart whose prompt
        was already answered — the watcher deletes it).
        """
        if nonce in self._pending_requests:
            # Idempotent boot re-feed: already registered, drop stays owned.
            return True
        if await self._is_stale_drop(nonce):
            logger.info(
                "Stale PermissionRequest drop for hybrid session %s "
                "(transcript moved after the hook fired) — not registered",
                self.session_id,
            )
            return False
        tool_name = payload.get("tool_name") or ""

        # TwiCC MCP tools are a control plane (drive sessions, not the project's
        # code); auto-approve them silently in every mode, matching the SDK path's
        # can_use_tool short-circuit so D9 (auto-approve on both providers) holds
        # for hybrid too. Fires only if the CLI actually prompts for the tool.
        if tool_name.startswith("mcp__twicc__"):
            await self._write_allow_status(nonce)
            return False

        # System work-dir auto-approval: answer silently (no GUI card) when the
        # request targets ONLY this session's own artifacts/scratch dirs (and the
        # orchestration root's shared scratch). Disabled in untrusted projects
        # (trust stays human-only); never for AskUserQuestion. Containment is
        # checked first so the trust DB read only happens for an in-scope request.
        if tool_name != "AskUserQuestion":
            paths, fully_known = extract_claude_tool_paths(
                tool_name, payload.get("tool_input") or {}, payload.get("blocked_path"),
            )
            if self._targets_only_work_dirs(paths, fully_known):
                from twicc.core.services.trust import project_is_untrusted

                if not await sync_to_async(project_is_untrusted)(self.project_id, directory=self.cwd):
                    logger.info(
                        "Auto-approving hybrid %s for session %s — targets only "
                        "system work dirs", tool_name, self.session_id,
                    )
                    await self._write_allow_status(nonce)
                    # HANDLED: the status file drives the CLI hook and the watcher
                    # deletes the drop; no pending is registered (no GUI card).
                    return False

        self._pending_requests[nonce] = PendingRequest(
            request_id=nonce,
            request_type="ask_user_question" if tool_name == "AskUserQuestion" else "tool_approval",
            tool_name=tool_name,
            # A dict whatever the hook wrote: every reader indexes it, and
            # ``or {}`` only rescues a falsy value — a JSON string or a
            # non-empty list would have been stored as is.
            tool_input=tool_input if isinstance(tool_input := payload.get("tool_input"), dict) else {},
            created_at=time.time(),
            # Hook-native suggestions only, through the shared filter (NO
            # SDK-style setMode mode-picker injection, NO synthesized
            # suggestions — design doc 2026-06-12 §3).
            permission_suggestions=order_suggestion_fields(
                serialize_and_filter_suggestions(payload.get("permission_suggestions"), self.cwd)
            ),
        )
        self._schedule_gui_expiry(nonce)
        self.last_activity = time.time()
        await self._notify_state_change()
        return True

    async def _write_allow_status(self, nonce: str) -> None:
        """Write an ``allow`` status for a silent auto-approval (work dirs, MCP).

        No pending is registered and no GUI card is shown: the CLI's still-polling
        hook reads this ``.status.json`` and proceeds, exactly as it would for a
        human GUI answer (mirrors ``_finalize_gui_answer`` minus the pending
        bookkeeping). The caller returns ``False`` (HANDLED) so the hooks watcher
        deletes the drop file.
        """
        status = status_path_for(self.session_id, nonce)
        await asyncio.to_thread(
            write_status, status, to_hook_output(PermissionResultAllow()),
        )
        self.last_activity = time.time()

    async def _is_stale_drop(self, nonce: str) -> bool:
        """A re-fed drop is stale when the transcript moved after the fire.

        While a permission prompt is pending the CLI writes nothing to the
        JSONL (verified — that is why the hook exists), so ANY item whose
        embedded message timestamp postdates the hook fire proves the prompt
        was resolved. The nonce embeds the fire wall-clock
        (``<pid>-<nanoseconds>``, same machine as the CLI's timestamps).
        """
        try:
            fired_ns = int(nonce.rsplit("-", 1)[-1])
            fired_at = datetime.fromtimestamp(fired_ns / 1e9, tz=UTC)
        except (ValueError, OverflowError, OSError):
            # Unparseable nonce: register rather than silently drop.
            return False

        @sync_to_async
        def _transcript_moved() -> bool:
            from twicc.core.models import SessionItem

            return SessionItem.objects.filter(
                session_id=self.session_id, timestamp__gt=fired_at,
            ).exists()

        return await _transcript_moved()

    def observe_jsonl_observations(
        self, observations: tuple[CompletionObservation, ...],
    ) -> tuple[CompletionSnapshot, ...]:
        """Apply ordered facts without yielding to publication or manager locks."""
        terminal = []
        for event in observations:
            if self.state == AgentState.DEAD:
                break
            ref = NativeMessageRef(event.ref_kind, event.native_id) if event.ref_kind else None
            kind = event.kind
            if kind in ("user_message", "internal_user_message", "activity", "final", "candidate_final", "continuing", "progress"):
                self._completion_activity(first_ref=ref if event.native_id else None)
                if ref is not None and event.native_id and kind in ("user_message", "final"):
                    self._timeline_observe_message(ref, role="user" if kind == "user_message" else "assistant")
                if kind in ("user_message", "internal_user_message") and self._completion_start_token is not None:
                    self._completion_input_settled(self._completion_start_token, "accepted")
                    self._completion_start_token = None
                self._local_cmd_turn = False
                if kind in ("user_message", "internal_user_message", "progress"):
                    self._clear_all_pendings("reap")
                if kind in ("final", "candidate_final"):
                    self._completion_final_ref = ref or NativeMessageRef("unresolved", "")
                elif kind == "continuing":
                    self._completion_final_ref = None
            elif kind == "tool_progress":
                # Code Mode: a nested call or a script outcome proves the prompts
                # of these tools answered. No turn activity: synthetic lines can
                # land after an interrupt (design doc §5.6).
                self._clear_pendings_for_tools(event.tool_names)
            elif kind == "command":
                if self.state != AgentState.ASSISTANT_TURN:
                    self._local_cmd_turn = True
                    self._set_state(AgentState.ASSISTANT_TURN)
            elif kind in ("command_ack", "compaction"):
                if self._local_cmd_turn:
                    self._local_cmd_turn = False
                    self._set_state(AgentState.USER_TURN)
            elif kind in ("end", "interrupted", "provider_error"):
                self._local_cmd_turn = False
                self._clear_all_pendings("reap")
                self._completion_provider_ended(final_ref=self._completion_final_ref, timeline_verified=kind == "end")
                self._completion_final_ref = None
                if kind != "end":
                    outcome = "ended" if kind == "interrupted" else "provider_error"
                    snapshot = self.completion_controller.terminate(
                        outcome, asyncio.get_running_loop().time(),
                        stop_error=(event.stop_error or PROVIDER) if outcome == "provider_error" else None,
                        resume_blocked=getattr(event, "resume_blocked", False),
                    )
                    self._cancel_completion_timer()
                    if snapshot is not None and self._completion_end_callback is not None:
                        # Reserve paired publication before an earlier fact drain runs.
                        self._completion_pending_publications[snapshot.turn_id] = snapshot
                        terminal.append(snapshot)
                    else:
                        self._set_state(AgentState.USER_TURN)
            self.last_activity = time.time()
        return tuple(terminal)

    async def on_jsonl_user_message(self) -> None:
        """A real user prompt landed in the JSONL → a turn is running."""
        self._local_cmd_turn = False
        self._clear_all_pendings("reap")
        if self.state != AgentState.ASSISTANT_TURN:
            self._set_state(AgentState.ASSISTANT_TURN)
        self.last_activity = time.time()
        await self._notify_state_change()

    async def on_jsonl_command_message(self) -> None:
        """A local slash-command echo landed (its stdout ack will follow).

        Outside a turn, show the command as activity (spinner) and remember
        that the ack — not a turn_duration — will end it. During a real
        assistant turn the command executed inline: state, pendings and the
        ack-tracking flag are all left untouched.
        """
        self.last_activity = time.time()
        if self.state == AgentState.ASSISTANT_TURN:
            return
        self._local_cmd_turn = True
        self._set_state(AgentState.ASSISTANT_TURN)
        await self._notify_state_change()

    async def on_jsonl_local_command_ack(self) -> None:
        """A ``<local-command-stdout>`` ack landed.

        Ends the command-started "turn" it belongs to. Any other ack —
        typically one landing mid real turn (auto-pasted /rename, a command
        typed in the TUI while Claude works) — is plain noise: ending the
        turn there once reaped a live permission prompt (the dummy reap
        status denied the approval behind the user's back).
        """
        self.last_activity = time.time()
        if not self._local_cmd_turn:
            return
        self._local_cmd_turn = False
        if self.state != AgentState.USER_TURN:
            self._set_state(AgentState.USER_TURN)
        await self._notify_state_change()

    async def on_jsonl_progress(self) -> None:
        """New tool_result lines landed.

        The PermissionRequest payload carries no tool_use_id (verified), so
        clearing is unconditional: any tool_result written AFTER a pending
        was registered proves the prompt was answered (approve → result,
        deny → error result).
        """
        self.last_activity = time.time()
        if self._pending_requests:
            self._clear_all_pendings("reap")
            await self._notify_state_change()

    async def on_jsonl_turn_end(self) -> None:
        """A turn ended: ``turn_duration`` line, interruption marker, or
        compaction."""
        self._local_cmd_turn = False
        self._clear_all_pendings("reap")
        if self.state != AgentState.USER_TURN:
            self._set_state(AgentState.USER_TURN)
        self.last_activity = time.time()
        await self._notify_state_change()

    # ------------------------------------------------------------------
    # GUI answer delivery (manager → resolve_pending_request → status file)
    # ------------------------------------------------------------------

    def resolve_pending_request(
        self, request_id: str, response: Any, *, answer_record: dict | None = None,
    ) -> bool:
        """Deliver a GUI answer by writing the hook's ``.status.json``.

        Overrides the Future-based SDK contract: hybrid pendings have no
        awaiter — the polling hook is the consumer. The base contract is
        sync, so the file I/O finishes in a task; the pending is popped
        immediately (the next ``process_state`` broadcast clears the widget,
        same as the SDK path). ``answer_record`` is kept for the timeline,
        as on the SDK path.
        """
        if request_id not in self._pending_requests:
            logger.warning(
                "[session %s] resolve_pending_request: no hybrid pending for "
                "request_id=%s (already cleared?)",
                self.session_id, request_id,
            )
            return False
        # Captured before the pop, as on the SDK path: a worker-thread drain
        # never sees the request gone without its record.
        self._capture_question_answer(request_id, answer_record)
        pending = self._pending_requests.pop(request_id)
        self._completion_awaiting_changed(bool(self._pending_requests or self._completion_hook_checks))
        self._cancel_gui_expiry(request_id)
        if not self._pending_requests:
            # Same stamp as the SDK path: the time spent waiting on the user
            # must not count against the turn timeouts.
            self.last_pending_resolved_at = time.time()
        # A session-destination setMode rides back to the CLI, which applies
        # it itself ("Allowed by PermissionRequest hook" + mode switch) while
        # ws.py persists it on the Session row. Mirror it into the in-memory
        # snapshot too: permission_mode is a STARTUP setting for hybrid, so a
        # stale snapshot would make the settings monitor read the DB change
        # as pending and kill the CLI right after the answer (observed in the
        # E2E sweep).
        if isinstance(response, PermissionResultAllow):
            for perm in response.updated_permissions or ():
                p = permission_update_to_dict(perm)
                if p is not None and p.get("type") == "setMode" and p.get("mode") and p.get("destination") in (None, "session"):
                    self.agent_settings = self.agent_settings._replace(permission_mode=p["mode"])
        self._spawn(
            self._finalize_gui_answer(pending, response),
            name=f"hybrid-gui-answer-{self.session_id}",
        )
        return True

    async def _finalize_gui_answer(self, pending: PendingRequest, response: Any) -> None:
        try:
            if pending.tool_name == "ExitPlanMode" and isinstance(response, PermissionResultAllow):
                # Shared brick: persist a user-edited plan BEFORE the CLI
                # proceeds (``planFilePath`` rides in the hook payload's
                # tool_input; no slug fallback needed in hybrid).
                await maybe_update_plan_file(pending.tool_input, response.updated_input)
            status = status_path_for(self.session_id, pending.request_id)
            await asyncio.to_thread(write_status, status, to_hook_output(response))
            await asyncio.to_thread(
                drop_path_for(self.session_id, pending.request_id).unlink, missing_ok=True,
            )
        except Exception:
            # The pending is already popped: the widget is gone but the TUI
            # dialog is still up and answerable — log loudly and move on.
            logger.exception(
                "[session %s] failed to deliver the GUI answer for request %s",
                self.session_id, pending.request_id,
            )
        self.last_activity = time.time()
        await self._notify_state_change()

    # ------------------------------------------------------------------
    # Pending clearing janitor + GUI-channel expiry
    # ------------------------------------------------------------------

    async def _start_needs_code_mode(self, resume: bool) -> bool:
        """Whether this launch turns Code Mode on (see ``start_needs_code_mode``)."""
        from twicc.providers.claude_code.code_mode import start_needs_code_mode

        return await start_needs_code_mode(self.session_id, resume=resume)

    # Under ``start_failure.DIAGNOSTIC_MAX_CHARS``, which would cut the end.
    _START_EXIT_DIAGNOSTIC_MAX = 480

    async def _record_start_exit(self) -> None:
        """Report a CLI that exited while starting, before it got the first message.

        Its last screen lines (e.g. a Code Mode session resumed with Code Mode
        off, a refused flag) become the start failure: the agent error, and
        the report of the first send, rejected since never delivered (the
        user can retry it).
        """
        if self._first_paste_landed:
            return
        try:
            screen = await asyncio.to_thread(hybrid_tmux.capture_pane, self.session_id)
        except Exception:
            logger.exception("Capture of the exited CLI failed for hybrid session %s", self.session_id)
            screen = ""
        if self._first_paste_landed or self.state == AgentState.DEAD:
            # The paste landed, or another path reached DEAD, during the capture.
            return
        lines = [
            line.strip() for line in (screen or "").splitlines()
            if line.strip() and not line.startswith("Pane is dead")
        ]
        diagnostic = "\n".join(lines[-6:]) or "the CLI exited without output"
        if len(diagnostic) > self._START_EXIT_DIAGNOSTIC_MAX:
            # Keep the end: the remedy line (e.g. "To resume it, run: …") comes last.
            diagnostic = "…" + diagnostic[-(self._START_EXIT_DIAGNOSTIC_MAX - 1):]
        failure = classify_start_failure(RuntimeError(diagnostic), directory=self.cwd, provider=self.provider)
        logger.warning("Hybrid CLI exited while starting for session %s: %s", self.session_id, diagnostic)
        self.error = str(failure)
        self.error_ui_message = failure.ui_message
        self.kill_reason = AGENT_START_FAILED_KILL_REASON
        if self._completion_start_token is not None:
            if self._first_paste_started:
                # The paste was in flight when the CLI died: it may have got it.
                self._completion_input_settled(self._completion_start_token, "uncertain")
            else:
                self._completion_input_settled(self._completion_start_token, "rejected", failure=failure)

    def _clear_pendings_for_tools(self, tool_names: tuple[str, ...]) -> None:
        """Reap only the pendings of ``tool_names`` (prompts answered in the TUI)."""
        if not tool_names or not self._pending_requests:
            return
        cleared_ids = [
            request_id for request_id, pending in self._pending_requests.items()
            if pending.tool_name in tool_names
        ]
        if not cleared_ids:
            return
        cleared = [self._pending_requests.pop(request_id) for request_id in cleared_ids]
        self._completion_awaiting_changed(bool(self._pending_requests or self._completion_hook_checks))
        for request_id in cleared_ids:
            self._cancel_gui_expiry(request_id)
        if not self._pending_requests:
            self.last_pending_resolved_at = time.time()
        self._spawn(self._janitor_files(cleared, reap=True))

    def _clear_all_pendings(self, mode: str) -> None:
        """Clear every registered pending and clean its files.

        ``mode`` picks the file janitor:
        - ``"reap"`` — the prompt was resolved inside the TUI: write a dummy
          status so the still-polling hook consumes it and exits (the CLI
          provably ignores late hook output), delete the drop, then
          delayed-delete the dummy for the hook-already-dead case (TUI Esc
          kills the hook before it can consume anything).
        - ``"delete"`` — the CLI (and its hooks) are dead: delete both files.
        - ``"detach"`` — TwiCC shutdown: the tmux kill is best-effort, so the
          CLI MAY survive with a still-pending prompt; keep the drop on disk
          (boot re-feeds a survivor) and the hook polling (GUI answering
          resumes after restart). A killed session's leftover files are swept
          as orphans at the next boot.
        """
        if not self._pending_requests:
            return
        cleared = list(self._pending_requests.values())
        self._pending_requests.clear()
        self._completion_awaiting_changed(bool(self._completion_hook_checks))
        for task in self._gui_expiry_tasks.values():
            task.cancel()
        self._gui_expiry_tasks.clear()
        # Same stamp as _await_pending_request's finally: the time spent
        # waiting on the user must not count against the turn timeouts.
        self.last_pending_resolved_at = time.time()
        if mode != "detach":
            self._spawn(self._janitor_files(cleared, reap=(mode == "reap")))

    async def _janitor_files(self, cleared: list[PendingRequest], *, reap: bool) -> None:
        for pending in cleared:
            drop = drop_path_for(self.session_id, pending.request_id)
            status = status_path_for(self.session_id, pending.request_id)
            try:
                if reap:
                    await asyncio.to_thread(write_status, status, DUMMY_REAP_STATUS)
                    await asyncio.to_thread(drop.unlink, missing_ok=True)
                    await asyncio.sleep(5)
                    await asyncio.to_thread(status.unlink, missing_ok=True)
                else:
                    await asyncio.to_thread(drop.unlink, missing_ok=True)
                    await asyncio.to_thread(status.unlink, missing_ok=True)
            except Exception:
                logger.exception(
                    "[session %s] pending-files janitor failed for %s",
                    self.session_id, pending.request_id,
                )

    def _schedule_gui_expiry(self, nonce: str) -> None:
        async def _expire() -> None:
            await asyncio.sleep(HYBRID_HOOK_TIMEOUT_SECONDS)
            self._gui_expiry_tasks.pop(nonce, None)
            pending = self._pending_requests.get(nonce)
            if pending is None:
                return
            # The CLI reaped the polling hook at its timeout: the GUI channel
            # for this prompt is gone. Keep the pending but degrade it to the
            # V1 badge-only marker — the TUI dialog is still answerable.
            self._pending_requests[nonce] = replace(pending, request_type="hybrid_terminal")
            await self._notify_state_change()

        self._gui_expiry_tasks[nonce] = self._spawn(
            _expire(), name=f"hybrid-gui-expiry-{self.session_id}",
        )

    def _cancel_gui_expiry(self, nonce: str) -> None:
        task = self._gui_expiry_tasks.pop(nonce, None)
        if task is not None:
            task.cancel()

    # ------------------------------------------------------------------
    # Liveness
    # ------------------------------------------------------------------

    def _start_liveness_monitor(self) -> None:
        if self._liveness_task is not None and not self._liveness_task.done():
            return
        self._liveness_task = self._spawn(
            self._liveness_loop(),
            name=f"hybrid-liveness-{self.session_id}",
        )

    async def _liveness_loop(self) -> None:
        """Poll the tmux pane; transition to DEAD when claude exits.

        This is the ONLY death-detection path (no SessionEnd hook in V1's
        minimal hook set).
        """
        while True:
            await asyncio.sleep(self.LIVENESS_INTERVAL)
            if self.state == AgentState.DEAD:
                return
            try:
                pid, dead = await asyncio.to_thread(
                    hybrid_tmux.pane_status, self.session_id,
                )
            except Exception:
                logger.exception(
                    "Liveness check failed for hybrid session %s", self.session_id,
                )
                continue
            if pid is not None:
                self.agent_pid = pid
            if dead or pid is None:
                if self.state == AgentState.DEAD:
                    return
                logger.info(
                    "Hybrid CLI exited for session %s (pane_dead=%s)",
                    self.session_id, dead,
                )
                if self.kill_reason is None:
                    # Never re-assign a reason already set: this runs in the agent's own task, and the
                    # setter would capture the stale context of the request that started it as the stopper.
                    self.kill_reason = "cli-exit"
                if self.state == AgentState.STARTING and self.kill_reason == "cli-exit":
                    # A CLI that exits while starting printed why: keep it before the pane goes.
                    await self._record_start_exit()
                    if self.state == AgentState.DEAD:
                        return
                self._clear_all_pendings("delete")
                if self._first_paste_task is not None:
                    self._first_paste_task.cancel()
                # Remove the dead-pane tmux session so the next send can
                # recreate one under the same name.
                await asyncio.to_thread(hybrid_tmux.kill_session, self.session_id)
                await self._transition_to_dead()
                return

    # ------------------------------------------------------------------
    # Kill / interrupt
    # ------------------------------------------------------------------

    async def _graceful_cli_exit(self) -> bool:
        """Best-effort clean shutdown of the embedded CLI via ``/exit``.

        Mirrors the SDK agents' graceful interrupt: free the composer (Escape
        stops any in-flight turn so it returns to an empty composer), submit
        ``/exit`` so the CLI finalizes its transcript and quits on its own, then
        wait (bounded) for the process to go. Returns ``True`` if it exited,
        ``False`` to fall through to the forced teardown. Never raises.
        """
        deadline = time.monotonic() + self.HYBRID_GRACEFUL_EXIT_TIMEOUT
        # Stop any running turn so the composer is free to accept /exit.
        try:
            await asyncio.to_thread(hybrid_tmux.interrupt_turn, self.session_id)
        except Exception:
            logger.debug("Escape send failed for hybrid %s", self.session_id, exc_info=True)
        # Submit /exit once the composer is free. ``_checked_paste`` only pastes
        # onto an empty composer, so it never clobbers user-typed text — it just
        # keeps returning False until the turn is interrupted, then we fall
        # through to the forced kill if that never happens within the budget.
        submitted = False
        while time.monotonic() < deadline and not self._force_kill.is_set():
            try:
                if await self._checked_paste("/exit"):
                    submitted = True
                    break
            except Exception:
                logger.debug("/exit paste failed for hybrid %s", self.session_id, exc_info=True)
                break
            await asyncio.sleep(0.25)
        if not submitted:
            return False
        # Wait for the CLI to actually quit (pane gone or marked dead).
        while time.monotonic() < deadline and not self._force_kill.is_set():
            try:
                pane_pid, pane_dead = await asyncio.to_thread(
                    hybrid_tmux.pane_status, self.session_id,
                )
            except Exception:
                return False
            if pane_pid is None or pane_dead:
                return True
            await asyncio.sleep(0.2)
        return False

    async def kill(self, reason: str = "manual") -> None:
        if self.state == AgentState.DEAD:
            return
        self.kill_reason = reason
        if (
            self.state == AgentState.STARTING
            and not self._first_paste_started
            and self._completion_start_token is not None
        ):
            # Stopped (start timeout, user stop, shutdown…) before the first
            # message was pasted: never delivered, the user can retry it.
            self._completion_input_settled(
                self._completion_start_token, "rejected",
                failure=SendDeliveryError(
                    "The message was not delivered: Claude Code stopped before it was ready",
                    ui_message=ui_message("backend.claude.hybrid_stopped_before_delivery"),
                ),
            )
        if self._first_paste_task is not None:
            self._first_paste_task.cancel()
        if self._liveness_task is not None:
            self._liveness_task.cancel()
        self._cancel_block_poll()
        # Pending files on shutdown: KEEP them ("detach"). The tmux kill below
        # is best-effort, so if it doesn't land (or TwiCC was hard-killed before
        # reaching here) the CLI survives — boot adoption + the hooks-watcher
        # scan then restore its GUI-answerable pendings. If the kill DID land,
        # the leftover files are swept as orphans at the next boot. Every other
        # reason kills the tmux synchronously, taking the hooks with it — delete.
        self._clear_all_pendings("detach" if reason == "shutdown" else "delete")
        # Graceful → forced, the same intent as the SDK agents. First let the
        # CLI quit cleanly via ``/exit`` so it finalizes its transcript and
        # shuts down on its own. Skipped on shutdown (we want speed there, and a
        # survivor is re-adopted at the next boot). If it doesn't land in time,
        # SIGTERM → (2s) → SIGKILL the claude process tree via the LIVE pane pid
        # (claude runs as its child, so a stale stored pid can't make us miss).
        # A start refused before the launch has no CLI to ask for ``/exit``:
        # the graceful attempt would only wait out its whole budget.
        exited = False
        if reason != "shutdown" and self._cli_launched and not self._force_kill.is_set():
            exited = await self._graceful_cli_exit()
        # The forced teardown is best-effort: tmux can be absent or hang, and the
        # agent must reach DEAD anyway.
        if not exited:
            try:
                pane_pid, _ = await asyncio.to_thread(hybrid_tmux.pane_status, self.session_id)
                if pane_pid is not None:
                    await self._kill_system_process(pane_pid)
            except Exception as exc:
                logger.warning("Forced kill failed for hybrid session %s (%s)", self.session_id, type(exc).__name__)
        # Drop the tmux session itself either way (best-effort cleanup).
        try:
            await asyncio.to_thread(hybrid_tmux.kill_session, self.session_id)
        except Exception as exc:
            logger.warning("tmux kill-session failed for hybrid session %s (%s)", self.session_id, type(exc).__name__)
        await self._transition_to_dead()

    async def interrupt_or_kill(self, reason: str) -> None:
        # Timeouts, manual stops and TwiCC shutdown all kill: the tmux session
        # must go away to free claude's memory (shutdown best-effort, see
        # ``kill``). A non-destructive mid-turn interrupt (keep the session
        # alive) is a separate affordance — see :meth:`soft_interrupt`.
        await self.kill(reason)

    # Soft-interrupt key cadence: when a TUI dialog blocks the composer, press
    # Escape, wait, and re-check on this interval until it frees up, bounded by
    # the timeout so a wedged dialog can't spin forever.
    HYBRID_INTERRUPT_POLL_INTERVAL = 1.0
    HYBRID_INTERRUPT_TIMEOUT = 15.0

    async def soft_interrupt(self) -> bool:
        """Interrupt the current turn but keep the session alive (→ USER_TURN).

        Presses Escape in the TUI — the Claude CLI treats it as "stop the
        current turn" and returns to an empty composer, then writes the
        "[Request interrupted by user…]" marker. The watcher surfaces that as a
        ``turn_end`` signal which flips the agent back to USER_TURN, so this
        method only ever sends keys; it never touches state itself.

        Two cases (see :func:`tmux.composer_ready`):
        - Composer active — the normal in-turn state (spinner + empty composer):
          a single Escape interrupts the turn.
        - Composer blocked — a TUI dialog is up (permission prompt, plan
          approval, a bare ``/effort``/``/fast`` picker…): Escape to dismiss it,
          then poll until the composer frees up and send a final Escape to
          interrupt the turn. Bounded by ``HYBRID_INTERRUPT_TIMEOUT``.

        Returns ``True`` once an interrupt Escape reached an active composer,
        ``False`` if the agent is dead or the composer never freed up in time.
        """
        if self.state == AgentState.DEAD:
            return False

        if await self._completion_interrupt_candidate():
            return True

        sid = self.session_id

        # Fast path: composer already active → one Escape stops the turn.
        if await asyncio.to_thread(hybrid_tmux.composer_ready, sid):
            await asyncio.to_thread(hybrid_tmux.interrupt_turn, sid)
            logger.info("Soft-interrupting hybrid session %s (composer active)", sid)
            return True

        # A dialog is blocking the composer: Escape to dismiss, poll until it
        # frees up, then a final Escape interrupts the turn.
        logger.info(
            "Soft-interrupting hybrid session %s: composer busy, escaping until free", sid,
        )
        deadline = time.monotonic() + self.HYBRID_INTERRUPT_TIMEOUT
        while time.monotonic() < deadline and self.state != AgentState.DEAD:
            await asyncio.to_thread(hybrid_tmux.interrupt_turn, sid)
            await asyncio.sleep(self.HYBRID_INTERRUPT_POLL_INTERVAL)
            if await asyncio.to_thread(hybrid_tmux.composer_ready, sid):
                await asyncio.to_thread(hybrid_tmux.interrupt_turn, sid)
                logger.info("Hybrid session %s composer freed — interrupt sent", sid)
                return True

        logger.warning(
            "Hybrid soft interrupt gave up for session %s: composer never freed within %.0fs",
            sid, self.HYBRID_INTERRUPT_TIMEOUT,
        )
        return False

    # ------------------------------------------------------------------
    # Settings / title application
    # ------------------------------------------------------------------

    AUTO_PASTE_RETRY_INTERVAL = 3.0
    AUTO_PASTE_RETRY_TIMEOUT = 300.0

    # Total budget for the graceful ``/exit`` shutdown attempt on stop (freeing
    # the composer, submitting /exit, and waiting for the CLI to quit) before
    # falling through to the forced process-tree kill. Mirrors Claude Code SDK's
    # ``wait_for_dead`` window so every mode gives the CLI the same grace to
    # finalize on a stop. See ``_graceful_cli_exit``.
    HYBRID_GRACEFUL_EXIT_TIMEOUT = 30.0

    def _spawn_auto_paste(self, purpose: str, commands: list[str]) -> None:
        """Run ``commands`` in a background retry task (latest-wins per purpose).

        Auto-pasted slash commands are system-initiated and idempotent:
        nobody is waiting on them, so instead of failing fast like user
        sends they poll until the TUI composer is free. The task must NOT
        be awaited by callers — rename/settings application sit on the WS
        handler and state-transition paths, which a minutes-long retry
        loop would stall.
        """
        previous = self._auto_paste_tasks.get(purpose)
        if previous is not None and not previous.done():
            previous.cancel()
        self._auto_paste_tasks[purpose] = self._spawn(
            self._run_auto_paste(commands),
            name=f"hybrid-auto-paste-{purpose}-{self.session_id}",
        )

    async def _run_auto_paste(self, commands: list[str]) -> None:
        try:
            for index, command in enumerate(commands):
                if index:
                    # Let the TUI finish processing the previous local
                    # command before the next paste lands in its composer.
                    await asyncio.sleep(0.5)
                if not await self._paste_command_when_ready(command):
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "Auto paste failed for hybrid session %s", self.session_id,
            )

    async def _paste_command_when_ready(self, command: str) -> bool:
        """Paste ``command`` once the empty-composer pattern shows up.

        Gives up (with a warning) after AUTO_PASTE_RETRY_TIMEOUT or when
        the agent dies — the worst case is CLI-side drift (TwiCC's stored
        value stays authoritative and is re-passed at the next launch).
        """
        deadline = time.monotonic() + self.AUTO_PASTE_RETRY_TIMEOUT
        while self.state != AgentState.DEAD:
            if await self._checked_paste(command):
                logger.info(
                    "Applied %s to hybrid session %s", command, self.session_id,
                )
                return True
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(self.AUTO_PASTE_RETRY_INTERVAL)
        logger.warning(
            "Gave up pasting %r to hybrid session %s (TUI composer never free)",
            command, self.session_id,
        )
        return False

    TITLE_CONFIRMATION_TIMEOUT = 10.0

    def on_title_evidence(self, records: tuple[HybridRenameEvidence, ...]) -> None:
        """Receive committed, ancestry-validated command evidence from Task4.

        This channel never changes turn or permission-prompt state. A success
        proves effective command convergence only. It cannot attribute input
        to our paste token or release the coordinator's delivery hazard.
        ``command_success.title`` must contain the CLI's validated effective
        title, not title text inferred from an arbitrary screen acknowledgement.
        """
        future = self._title_rename_future
        if future is None or future.done() or not self._title_rename_armed:
            return
        for record in records:
            if record.target_session_id != self.session_id or record.cursor.source_session_id != self.session_id:
                continue
            if record.kind == "rename_command" and record.message_id:
                self._title_rename_commands.append(record.message_id)
                del self._title_rename_commands[:-128]
            elif record.kind == "command_success" and record.parent_message_id and record.title is not None:
                if record.title == self._title_rename_title:
                    future.set_result(None)
                else:
                    future.set_result(TitleControlError("rejected", "Claude rename returned a different effective title"))
                return
            elif record.kind == "command_error" and record.parent_message_id in self._title_rename_commands:
                future.set_result(TitleControlError("rejected", "Claude rename command failed"))
                return

    async def rename(
        self, title: str, *, token: str,
        before_paste: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        """Paste once and await explicit command convergence, never ownership.

        The worker owns this coroutine. It revalidates the token and captures
        the transcript boundary through ``before_paste`` immediately before
        delivery, while the existing paste lock excludes other TwiCC pastes.
        Raw terminal input remains outside that lock. A potentially delivered
        command therefore keeps its coordinator hazard until process death.
        """
        validation = canonicalize_claude_title(title)
        if validation.error or not validation.title:
            raise TitleControlError("rejected", validation.error or "Empty Claude title")
        if self._title_rename_future is not None:
            raise TitleControlError("rejected", "Another Claude rename is outstanding")
        future = asyncio.get_running_loop().create_future()
        self._title_rename_future = future
        self._title_rename_title = validation.title
        self._title_rename_commands = []

        async def prepare():
            if before_paste is not None and not await before_paste():
                return False
            self._title_rename_armed = True
            return True

        try:
            deadline = time.monotonic() + self.AUTO_PASTE_RETRY_TIMEOUT
            while self.state != AgentState.DEAD:
                if await self._checked_paste(f"/rename {validation.title}", before_paste=prepare):
                    result = await asyncio.wait_for(future, timeout=self.TITLE_CONFIRMATION_TIMEOUT)
                    if isinstance(result, TitleControlError):
                        raise result
                    return
                if time.monotonic() >= deadline:
                    break
                await asyncio.sleep(self.AUTO_PASTE_RETRY_INTERVAL)
            raise TitleControlError("unavailable", "Claude rename composer is unavailable")
        finally:
            if not future.done():
                future.cancel()
            self._title_rename_future = None
            self._title_rename_title = None
            self._title_rename_armed = False
            self._title_rename_commands = []

    async def apply_live_settings(self, settings: Any) -> None:
        """IDLE application via pasted slash commands.

        Model/context map to ``/model <name>``, effort to
        ``/effort <level>`` and fast mode to ``/fast on|off`` — all three
        apply instantly in their ARGUMENT form (verified on 2.1.172); the
        bare forms open interactive dialogs and must never be pasted.
        ``/model`` and ``/effort`` also save the value as the user's
        global default for new CLI sessions — accepted: TwiCC re-passes
        both at every launch (``/fast`` has no such side effect).
        Everything else stays STARTUP (the manager kills and relaunches).
        """
        from twicc.providers.helpers import get_provider_helpers

        helpers = get_provider_helpers(Provider.CLAUDE_CODE)
        old_model = helpers.resolve_sdk_model(
            self.agent_settings.selected_model, self.agent_settings.context_max,
        )
        new_model = helpers.resolve_sdk_model(
            settings.selected_model, settings.context_max,
        )
        commands: list[str] = []
        if new_model and new_model != old_model:
            commands.append(f"/model {new_model}")
        if settings.effort and settings.effort != self.agent_settings.effort:
            commands.append(f"/effort {settings.effort}")
        if settings.fast_mode is not None and bool(settings.fast_mode) != bool(self.agent_settings.fast_mode):
            commands.append("/fast on" if settings.fast_mode else "/fast off")
        if commands:
            # Fast path: apply inline while the composer is free, so settings
            # land BEFORE a message sent in the same action (the manager
            # awaits this method right before agent.send, and a /model pasted
            # mid-turn has no guaranteed semantics). Fall back to the
            # background retry task only for the commands the busy TUI
            # refused — re-applying from there is idempotent.
            for index, command in enumerate(commands):
                if index:
                    # Let the TUI finish processing the previous local
                    # command before the next paste lands in its composer.
                    await asyncio.sleep(0.5)
                if not await self._checked_paste(command):
                    self._spawn_auto_paste("settings", commands[index:])
                    break
                logger.info(
                    "Applied %s to hybrid session %s", command, self.session_id,
                )
        self.agent_settings = settings

    # ------------------------------------------------------------------
    # Launch-time reads
    # ------------------------------------------------------------------

    def _read_system_prompt_addendum(self) -> str | None:
        """Same read as the SDK agent: Session row, else pending buffer, else the row again."""
        from twicc.pending_session_attributes import read_system_prompt_addendum

        return read_system_prompt_addendum(self.session_id)

    async def _resolve_temp_title(self, text: str) -> str:
        """Title for ``-n``: pending/stored title, else the prompt prefix.

        Passing ``-n`` at every launch permanently suppresses the CLI's own
        ai-title generation (verified), so TwiCC's title pipeline stays
        authoritative.
        """
        from twicc.pending_titles import get_pending_title

        title = get_pending_title(self.session_id)
        if not title:
            from twicc.core.models import Session

            title = await sync_to_async(
                lambda: Session.objects.filter(id=self.session_id)
                .values_list("title", flat=True).first()
            )()
        if not title:
            title = " ".join(text.split())
        validation = canonicalize_claude_title(title[:200])
        return validation.title or "Session"
