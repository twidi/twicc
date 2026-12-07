"""
Base agent manager for TwiCC.

Owns the registry of running agents, the timeout monitor, and the database
lifecycle bookkeeping (``ProcessRun`` rows, ``Session`` start/stop timestamps).
Provider-specific managers subclass this and plug in their factory and
optional hooks (state-change extras, timeout policy, extra monitors).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
import weakref
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, ClassVar, Literal

from asgiref.sync import sync_to_async

from twicc.core.services import temporary_folders
from twicc.core.session_availability import writable_session_location
from twicc.core.ui_messages import ui_message
from twicc.logging_context import provider_log_context
from twicc.projectless import is_projectless, session_folder_of
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.request_origin import system_marker
from twicc.thread_lanes import await_like_direct, register_test_reset, thread_lane_task

from .base_agent import BaseAgent
from .exceptions import AgentStartError, SendDeliveryError
from .completion_types import CompletionCandidate, CompletionInput, CompletionSnapshot, NativeMessageRef, VerifiedMessageRef
from .semantic_types import EndingContext, EndingResolution, Classification
from . import ephemeral as ephemeral_runs
from . import ephemeral_results
from .shell_notice import (
    SHELL_NOTICE_DELAY_SECONDS,
    SHELL_NOTICE_REMINDER_DELAY_SECONDS,
    SHELL_NOTICE_STALE_SECONDS,
    build_shell_notice,
    earliest_delay_start,
    resolve_shell_owners,
    select_concerned_shells,
)
from .start_failure import classify_start_failure, launch_directory_failure, log_start_failure
from .states import AGENT_START_FAILED_KILL_REASON, AgentInfo, AgentState

if TYPE_CHECKING:
    from twicc.core.enums import Provider
    from twicc.core.services.attachments.types import AttachmentContent, AttachmentPlan, PreparedAttachments
    from twicc.title_ownership import TitleCheckRun
    from twicc.providers.helpers import AgentSettings

logger = logging.getLogger(__name__)


# A completion that waits longer than this for its Session row logs one warning per turn.
SESSION_ROW_WARNING_SECONDS = 60.0


class SessionNotIndexedYet(Exception):
    """The watcher has not created the Session row yet: an ending decision cannot be admitted.

    ``TimelineDecision.session`` is a foreign key. A deferral, never a failure: the caller keeps
    its retry, logs no error and admits the decision once the row exists.
    ``turn_id`` names the deferred turn: an earlier publication can defer a later one's write.
    """

    def __init__(self, session_id: str, turn_id: str):
        super().__init__(session_id, turn_id)
        self.session_id = session_id
        self.turn_id = turn_id

# Async callback used to push agent state to clients (typically over WebSocket).
BroadcastCallback = Callable[[AgentInfo], Coroutine[Any, Any, None]]

# The managers that started their monitors, for the ``lane_db`` test teardown
# (``_reset_monitors_for_tests``). Weak: a manager a test drops leaves the set.
_managers_with_monitors: weakref.WeakSet[BaseAgentManager] = weakref.WeakSet()


@register_test_reset
def _reset_monitors_for_tests() -> None:
    """Cancel every started monitor: each one runs in its own lane, which the ``lane_db`` teardown checks."""
    for manager in list(_managers_with_monitors):
        manager._cancel_monitors_for_tests()
    _managers_with_monitors.clear()


def _cancel_auto_resume_on_stop(session_id: str, reason: str) -> None:
    """A user stop (manual, force, archived) ends any auto-resume series, even of a dead agent.

    Called before the early returns of :meth:`BaseAgentManager.kill_agent` and
    :meth:`BaseAgentManager.hard_kill_agent` (design 2026-12-02 §4.7).
    """
    from .states import DELIBERATE_STOP_REASONS

    if reason in DELIBERATE_STOP_REASONS:
        from twicc.agent import auto_resume

        auto_resume.cancel(session_id)


class BaseAgentManager:
    """Provider-agnostic manager for a fleet of agents.

    Subclasses must override ``_create_agent`` to build their provider's
    agent type and typically wrap it in a higher-level method
    (``send_to_session``, ``create_session``, ...) whose signature depends on
    the provider's settings shape.

    Subclasses must also set the ``provider`` class attribute to the matching
    :class:`twicc.core.enums.Provider` enum member — the manager's external
    entry points and background task bodies use it via
    :func:`provider_log_context` to tag every log record with the owning
    provider.
    """

    # Provider key (e.g. ``Provider.CLAUDE_CODE``). Subclasses must override.
    provider: ClassVar[Provider]

    # Interval (seconds) of the timeout monitor loop. Frequent enough to
    # catch short startup timeouts accurately without excessive churn.
    TIMEOUT_MONITOR_INTERVAL = 30

    def __init__(self) -> None:
        self._agents: dict[str, BaseAgent] = {}
        self._completion_input_receipts: dict[str, asyncio.Future] = {}
        # ``(session_id, turn_id)`` -> (first monotonic wait time, warned) while its Session row is missing.
        self._session_row_waits: dict[tuple[str, str], tuple[float, bool]] = {}
        # session_id -> id of the shell ending whose decision waits for the Session row.
        self._unadmitted_endings: dict[str, str] = {}
        self._final_title_checks: dict[str, TitleCheckRun] = {}
        self._ephemeral_cleanup_tasks: set[asyncio.Task] = set()
        self._lock = asyncio.Lock()
        self._idle_rehome_stops: dict[str, asyncio.Event] = {}
        self._broadcast_callback: BroadcastCallback | None = None
        self._timeout_monitor_task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None
        # Background retry tasks for pending title flushes (one per session).
        # Each task keeps re-trying both steps of :meth:`_try_flush_pending_title`
        # (DB mirror + provider rename_session) until the session row exists
        # in our DB *and* the provider has accepted the rename. See
        # :meth:`_flush_pending_title`.
        self._pending_title_retry_tasks: dict[str, asyncio.Task[None]] = {}
        # One-shot post-flush verify tasks (one per session). After a
        # successful flush, a delayed task re-reads the title from the
        # provider's store and re-sets it if a background overwrite has
        # happened in the meantime (Codex's app-server can re-flush the
        # threads row from a derived name). Default no-op for providers
        # whose helper :meth:`BaseProviderHelpers.verify_session_title`
        # is not overridden — Claude Code is already covered by its
        # decision publication worker.
        self._pending_title_verify_tasks: dict[str, asyncio.Task[None]] = {}

    # ------------------------------------------------------------------
    # Public API — generic for every provider
    # ------------------------------------------------------------------

    def is_ephemeral_id(self, session_id: str) -> bool:
        return ephemeral_runs.is_known(session_id)

    def _check_ephemeral_readonly(self, session_id: str, ephemeral_admission=None) -> None:
        ephemeral_runs.check_readonly(session_id, ephemeral_admission)

    async def _check_session_writable(self, session_id: str) -> tuple[str, str | None] | None:
        """Refuse unavailable history and return the stored launch project of an existing row."""
        return await sync_to_async(writable_session_location)(session_id)

    def set_broadcast_callback(self, callback: BroadcastCallback) -> None:
        """Register the callback used to broadcast agent state changes."""
        self._broadcast_callback = callback

    def get_active_agents(self) -> list[AgentInfo]:
        """Return snapshots of all non-dead agents."""
        return [
            agent.get_info()
            for agent in self._agents.values()
            if agent.state != AgentState.DEAD
        ]

    def active_session_ids(self) -> frozenset[str]:
        """Return the session ids of all non-dead agents, without building ``AgentInfo``."""
        return frozenset(
            agent.session_id
            for agent in tuple(self._agents.values())
            if agent.state != AgentState.DEAD
        )

    def timeline_verified_message_refs(self, session_id: str) -> tuple[VerifiedMessageRef, ...] | None:
        """Copy verified interval identities before a live slice enters its worker."""
        agent = self._agents.get(session_id)
        if agent is None or agent.ephemeral:
            return None
        return tuple(
            VerifiedMessageRef(ref, agent.provider.value, opening[1], opening[2], opening[3])
            for turn_id, refs in tuple(agent._timeline_message_refs.items())
            if (opening := agent._completion_openings.get(turn_id)) is not None
            for ref in tuple(refs)
        )

    def timeline_input_origins(self, session_id: str) -> list:
        """Copy exact sending origins on the live ingestion worker after source reading."""
        agent = self._agents.get(session_id)
        if agent is None or agent.ephemeral:
            return []
        return [*agent._timeline_origins_for_refs(list(agent._timeline_input_refs.values())),
                *agent._timeline_context_inputs()]

    def get_agent_info(self, session_id: str) -> AgentInfo | None:
        """Return a snapshot for a single agent, or ``None`` if unknown."""
        agent = self._agents.get(session_id)
        if agent is None:
            return None
        return agent.get_info()

    def get_live_agent(self, session_id: str) -> BaseAgent | None:
        """The agent that would receive a message to *session_id* now, or ``None`` (absent or DEAD).

        Read-only lookup, without ``_lock``: used to shape a composer attachment
        plan (spec §6.2), which the manager then re-checks under its own rules.
        """
        agent = self._agents.get(session_id)
        if agent is None or agent.state == AgentState.DEAD:
            return None
        return agent

    def touch_agent_activity(self, session_id: str) -> bool:
        """Refresh ``last_activity`` so the idle-timeout countdown resets.

        Useful when the user is preparing the next message (typing, attaching
        files): we don't want to auto-stop the agent during that pause.

        Returns ``True`` if the agent was found and updated.
        """
        with provider_log_context(self.provider):
            agent = self._agents.get(session_id)
            if agent is None:
                return False
            if agent.state not in (AgentState.USER_TURN, AgentState.ASSISTANT_TURN):
                return False
            agent.last_activity = time.time()
            logger.debug(
                "Touched last_activity for session %s (state=%s)",
                session_id, agent.state.value,
            )
            return True

    def set_session_hidden(self, session_id: str, hidden: bool) -> bool:
        """Push a ``Session.hidden`` flip into the live agent, if there is one.

        Keeps the agent's broadcast gate exact without making it poll the DB
        (see ``BaseAgent._is_session_hidden``). Returns ``True`` if an agent
        owned the id. No state filter: a hidden session must go quiet in every
        state, including mid-ASSISTANT_TURN, which is precisely when it is
        loudest.
        """
        with provider_log_context(self.provider):
            agent = self._agents.get(session_id)
            if agent is None:
                return False
            agent.set_hidden(hidden)
            logger.debug(
                "Pushed hidden=%s to the live agent for session %s",
                hidden, session_id,
            )
            return True

    def update_rehomed_agent(
        self, session_id: str, project_id: str, cwd: str | None, *, mover=None,
    ) -> Literal["updated", "idle"] | None:
        agent = self.get_live_agent(session_id)
        if agent is None:
            return None
        if agent is not mover and agent.state == AgentState.USER_TURN and not getattr(agent, "is_hybrid", False):
            self._idle_rehome_stops.setdefault(session_id, asyncio.Event())
            return "idle"
        agent.set_project(project_id, cwd)
        return "updated"

    async def stop_rehomed_agent(
        self, session_id: str, project_id: str, cwd: str | None,
    ) -> Literal["stopped", "updated"] | None:
        try:
            with system_marker():
                stopped = await self.kill_agent(session_id, reason="manual", only_if_state=AgentState.USER_TURN)
        finally:
            pending = self._idle_rehome_stops.pop(session_id, None)
            if pending is not None:
                pending.set()
        if stopped:
            return "stopped"
        agent = self.get_live_agent(session_id)
        if agent is None:
            return None
        agent.set_project(project_id, cwd)
        return "updated"

    async def _wait_for_rehome_stop(self, session_id: str) -> None:
        if pending := self._idle_rehome_stops.get(session_id):
            await pending.wait()

    @contextlib.asynccontextmanager
    async def _send_lock(self, session_id: str, lock: asyncio.Lock):
        # Stop callbacks can drain the watcher. Wait outside every provider gate
        # and recheck on admission if a move arrived while this sender was queued.
        while True:
            async with lock:
                pending = self._idle_rehome_stops.get(session_id)
                if pending is None:
                    yield
                    return
            await pending.wait()

    def set_project_directory(self, project_id: str, directory: str) -> None:
        for agent in self._agents.values():
            if agent.state != AgentState.DEAD and agent.project_id == project_id:
                agent.set_project(project_id, directory)

    async def kill_agent(
        self, session_id: str, reason: str = "manual", *, only_if_state: AgentState | None = None,
    ) -> bool:
        """Stop one agent. Returns ``True`` if a kill was actually issued."""
        if only_if_state is None:
            _cancel_auto_resume_on_stop(session_id, reason)
        with provider_log_context(self.provider):
            async with self._lock:
                agent = self._agents.get(session_id)
                if only_if_state is not None:
                    if agent is None or agent.state != only_if_state:
                        return False
                    _cancel_auto_resume_on_stop(session_id, reason)
                if agent is None:
                    logger.debug("kill_agent: session %s not found", session_id)
                    return False
                if agent.state == AgentState.DEAD:
                    logger.debug("kill_agent: session %s already dead", session_id)
                    return False
                logger.info(
                    "Stopping agent for session %s (reason: %s)", session_id, reason,
                )
                # Surface the in-flight stop before the (possibly long) kill:
                # ``interrupt_or_kill`` can block for up to ~30s (Claude Code
                # normal), so push the flag now for live clients, and keep it in
                # the agent's snapshot for any client that (re)connects meanwhile.
                # Safe under ``_lock``: ``_broadcast_info`` / ``_on_state_change``
                # never reacquire it.
                # Set the reason (and its origin) before the stopping mark, as
                # ``hard_kill_agent`` does: an error that lands in the yield
                # below makes the agent DEAD quietly, and ``interrupt_or_kill``
                # then returns on DEAD without setting it.
                agent.kill_reason = reason
                # The stop counts for the pending approvals from now, before
                # anything reaches the provider (spec 2026-11-23, section 4.1).
                await agent.note_interrupt_requested(stop=True)
                if agent.mark_stopping():
                    await self._broadcast_info(agent.get_info())
                await agent.interrupt_or_kill(reason=reason)
                return True

    async def hard_kill_agent(self, session_id: str, reason: str = "force") -> bool:
        """Hard-kill one agent: SIGKILL the OS process tree NOW, then finalize.

        A soft stop holds ``self._lock`` for up to ~30s (its grace window), so a
        hard kill must NOT wait on the lock. We read the pid (an atomic dict
        read), latch the force flag, and SIGKILL the process tree *out-of-lock*.
        That kills the process immediately AND unblocks any in-flight soft stop:
        its graceful wait races ``_force_kill`` and bails to its forced teardown.
        We then call :meth:`kill_agent` to finalize — it either no-ops (the soft
        stop already reached DEAD and freed the lock) or takes the now-free lock
        and runs the forced teardown (``interrupt_or_kill`` sees ``_force_kill``
        set and skips the grace window).
        """
        _cancel_auto_resume_on_stop(session_id, reason)
        with provider_log_context(self.provider):
            agent = self._agents.get(session_id)
            if agent is None or agent.state == AgentState.DEAD:
                return False
            logger.info(
                "Hard-killing agent for session %s (reason: %s)", session_id, reason,
            )
            agent.kill_reason = reason
            # Sync on purpose: a hard kill must not wait on a broadcast. The
            # broadcast after ``mark_stopping`` carries the downgraded entries.
            agent.mark_interrupt_requested(stop=True)
            agent.request_force_kill()
            if agent.mark_stopping():
                await self._broadcast_info(agent.get_info())
            pid = agent.get_pid()
            if pid is not None:
                await agent._kill_system_process(pid)
        # Finalize via the normal path (lock now free / freeing). No-ops if the
        # soft stop already transitioned the agent to DEAD.
        return await self.kill_agent(session_id, reason=reason)

    async def stop_subagent(self, session_id: str, subagent_id: str) -> bool:
        """Stop a running subagent (Task) within ``session_id``.

        Subagents are a provider-specific concept (e.g. Claude Code's
        Task tool spawns a subagent within a parent session). The base
        implementation is a no-op returning ``False`` so generic
        consumers (e.g. the WS handler) can call this without
        provider-specific dispatch. Providers that support subagents
        override.
        """
        return False

    async def interrupt_agent(self, session_id: str) -> bool:
        """Interrupt an agent's current turn WITHOUT killing the session.

        Sends the polite interrupt (see :meth:`BaseAgent.soft_interrupt`):
        aborts the in-flight turn and drops the agent back to ``USER_TURN``
        with its process kept alive, ready for the next message. Only
        meaningful while the agent is actually working (``ASSISTANT_TURN``) —
        a no-op in any other state. Generic across providers: agent runtimes
        that can't interrupt a turn in place inherit ``BaseAgent``'s ``False``
        no-op (Codex, hybrid Claude), so the request is silently dropped.

        Unlike :meth:`kill_agent` this deliberately does NOT take ``self._lock``:
        the soft interrupt is a fast, non-mutating control request, while a
        concurrent soft stop holds that lock for up to ~30s. Blocking an
        interrupt behind a teardown would be pointless — the kill wins anyway
        (the message loop checks its ``_interrupting`` flag before the
        soft-interrupt one).

        Returns ``True`` if an interrupt was issued, ``False`` if the session
        is unknown, not in ``ASSISTANT_TURN``, or its runtime can't interrupt.
        """
        with provider_log_context(self.provider):
            agent = self._agents.get(session_id)
            if agent is None:
                logger.debug("interrupt_agent: session %s not found", session_id)
                return False
            if agent.state != AgentState.ASSISTANT_TURN:
                logger.debug(
                    "interrupt_agent: session %s not in ASSISTANT_TURN (state=%s)",
                    session_id, agent.state.value,
                )
                return False
            # Counts even when ``soft_interrupt`` then sends nothing (spec
            # 2026-11-23, section 4.1).
            await agent.note_interrupt_requested(stop=False)
            return await agent.soft_interrupt()

    async def resolve_pending_request(
        self,
        session_id: str,
        request_id: str,
        response: Any,
        *,
        answer_record: dict | None = None,
    ) -> bool:
        """Resolve a specific pending request on an agent.

        Routes the user's response to the correct agent (by ``session_id``)
        and the correct in-flight Future on that agent (by ``request_id``).
        ``response`` is provider-specific; the caller (typically the WS
        handler) is responsible for shaping it correctly for the SDK that
        will receive it. ``answer_record`` is the answer record of a question
        widget, kept by the agent for the timeline (``None``: no record).

        Returns ``True`` if the request was resolved, ``False`` if no agent
        or no matching pending request was found.
        """
        agent = self._agents.get(session_id)
        if agent is None:
            return False
        return agent.resolve_pending_request(request_id, response, answer_record=answer_record)

    async def shutdown(self, timeout: float = 5.0) -> None:
        """Stop all agents and cancel monitors. Best-effort, time-bounded.

        After this call returns, the manager is reset to a state equivalent
        to a freshly constructed one (modulo provider-specific extras): the
        timeout monitor and stop event are cleared, and the agent registry
        is emptied. A subsequent ``_register_and_start`` would lazily restart
        the timeout monitor.
        """
        with provider_log_context(self.provider):
            if self._stop_event is not None:
                self._stop_event.set()

            if self._timeout_monitor_task is not None:
                self._timeout_monitor_task.cancel()
                try:
                    await self._timeout_monitor_task
                except asyncio.CancelledError:
                    pass
                self._timeout_monitor_task = None

            # Drop any background pending-title work — fire-and-forget cancel,
            # we don't await them. The DB row already holds the user's title,
            # so the worst case is a missing custom-title entry in the provider's
            # own store (the watcher's next resync may or may not recover it,
            # but the user-visible title is preserved).
            self._cancel_all_pending_title_retries()
            self._cancel_all_pending_title_verifies()

            await self._stop_extra_monitors()
            await self._pre_shutdown_extra()

            async with self._lock:
                if self._agents:
                    logger.info("Shutting down %d active agent(s)", len(self._agents))

                    agents_snapshot = list(self._agents.values())

                    async def stop_for_shutdown(agent: BaseAgent) -> None:
                        await agent.note_interrupt_requested(stop=True)
                        await agent.interrupt_or_kill(reason="shutdown")

                    shutdown_tasks = [
                        asyncio.create_task(
                            stop_for_shutdown(agent),
                            name=f"shutdown-{agent.session_id}",
                        )
                        for agent in agents_snapshot
                    ]
                    if shutdown_tasks:
                        _, pending = await asyncio.wait(shutdown_tasks, timeout=timeout)
                        for task in pending:
                            task.cancel()

                    # Belt-and-suspenders: an ``interrupt_or_kill`` override is
                    # free to return as soon as the agent has reached the DEAD
                    # state, but the DEAD state-change callback may still be in
                    # flight afterwards — and that callback is where the
                    # lifecycle DB writes happen, under ``run_under_db_write_lock``.
                    # ``wait_for_dead`` blocks on both ``_dead_event`` and
                    # ``_dead_callback_done_event``, so this gather guarantees
                    # every callback's lock-protected writes have committed
                    # before we let the caller proceed to ``stop_db_writer()``.
                    wait_results = await asyncio.gather(
                        *[agent.wait_for_dead(timeout=timeout) for agent in agents_snapshot],
                        return_exceptions=True,
                    )
                    # Surface anything that timed out or raised — the caller
                    # (``run_server``) is about to call ``stop_db_writer()``,
                    # and a False/exception here means a DEAD callback's
                    # lock-protected writes may not have committed. We can't
                    # block forever (the user pressed Ctrl-C), but a log line
                    # is what makes the silent drop debuggable after the fact.
                    for agent, result in zip(agents_snapshot, wait_results):
                        if isinstance(result, BaseException):
                            logger.error(
                                "Waiting for DEAD callback of session %s raised during shutdown: %s",
                                agent.session_id, result, exc_info=result,
                            )
                        elif result is False:
                            logger.warning(
                                "DEAD callback for session %s did not finish within %.1fs "
                                "during shutdown — its lifecycle DB writes may have been dropped",
                                agent.session_id, timeout,
                            )

                    # An agent still registered had no DEAD callback, so no run
                    # end: its temporary folder must not stay ``live`` until a
                    # restart. A hot-disable counts as a shutdown: the entry is
                    # only marked ended, the next run end or startup decides.
                    for agent in self._agents.values():
                        if getattr(agent, "ephemeral", False):
                            from twicc.core.services import temporary_folder_cleanup

                            temporary_folder_cleanup.schedule_run_ended(agent.ephemeral_draft_id, shutdown=True)
                    self._agents.clear()
                    logger.info("All agents shut down")

            # Kill tasks acquire the manager lock: drain only after releasing it.
            tasks = list(self._ephemeral_cleanup_tasks)
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            ephemeral_runs.clear(self.provider.value)
            # A DEAD callback that did not come (a timed-out wait) recorded nothing:
            # a wait must not report such a run live until the retention ends.
            ephemeral_results.forget_provider(self.provider.value)

            # Clear the stop event last so a future `_ensure_timeout_monitor_running`
            # creates a fresh one tied to the new lifecycle.
            self._stop_event = None

    # ------------------------------------------------------------------
    # Composer attachments (called by subclasses, never under ``_lock``)
    # ------------------------------------------------------------------

    @staticmethod
    async def _prepare_attachment_plan(
        plan: AttachmentPlan, *, session_id: str | None,
    ) -> PreparedAttachments:
        """Run the slow prepare step off the event loop (spec §7.1).

        Must be awaited before any manager lock. A cancellation does not stop
        the worker thread: its pre-copies are discarded once it ends, so they
        never wait for the retention reaper.
        """
        from twicc.core.services.attachments import committer

        task = asyncio.ensure_future(
            asyncio.to_thread(committer.prepare_attachments, plan, session_id=session_id)
        )
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            def _discard_late(done: asyncio.Future) -> None:
                if not done.cancelled() and done.exception() is None:
                    committer.discard_prepared(done.result())

            task.add_done_callback(_discard_late)
            raise

    async def _commit_attachment_plan(
        self, plan: AttachmentPlan, *, session_id: str, text: str,
    ) -> AttachmentContent:
        """Prepare then finish *plan* for a known *session_id*, back to back (spec §7.1).

        For the paths whose session id is known at entry. Must be awaited
        before any manager lock. Finish runs on the loop with no await between
        it and the end of prepare, so a cancellation can never leave it half
        done in a thread while the pre-copies are removed. Owns the pre-copies:
        they are discarded whatever happens. Raises ``SendDeliveryError``
        (``attachment_missing`` / ``attachment_commit_failed``), which callers
        propagate as is: it is never swallowed by an agent's error handling.
        """
        from twicc.core.services.attachments import committer

        prepared = await self._prepare_attachment_plan(plan, session_id=session_id)
        try:
            return committer.finish_attachments(prepared, session_id=session_id, text=text)
        finally:
            committer.discard_prepared(prepared)

    # ------------------------------------------------------------------
    # Lifecycle helpers (called by subclasses)
    # ------------------------------------------------------------------

    async def _start_agent(
        self, session_id: str, project_id: str, cwd: str, text: str, resume: bool,
        *, settings: AgentSettings, ephemeral: bool = False, ephemeral_admission=None,
        report_start_failure: bool = True, use_cron_cwd: bool = False, agent_created: bool = False,
        **start_kwargs: Any,
    ) -> str:
        """Launch an agent. ``report_start_failure=False`` means that no caller waits for the launch.

        ``agent_created`` marks an ephemeral run created by an agent (CLI or MCP).
        """
        self._check_ephemeral_readonly(session_id, ephemeral_admission)
        if resume:
            # Last guard of every resume (sends, parked restarts, commands): the
            # entry points refuse first; this catches the internal restarts.
            location = await self._check_session_writable(session_id)
            if location is not None:
                project_id, directory = location
                if not use_cron_cwd:
                    cwd = directory or ""
        if not resume and ephemeral_admission is None:
            ephemeral_admission = ephemeral_runs.reserve(
                session_id, self.provider.value, project_id, ephemeral=ephemeral, agent_created=agent_created,
            )
        ids = [session_id]
        succeeded = False
        try:
            if is_projectless(project_id) and (folder := session_folder_of(cwd)) is not None:
                await self._prepare_session_folder(folder)
            await self._check_launch_directory(session_id, cwd, ephemeral=ephemeral)
            canonical_id = await self._start_agent_with_admission(
                session_id, project_id, cwd, text, resume, settings=settings,
                ephemeral=ephemeral, ephemeral_admission=ephemeral_admission,
                ephemeral_ids=ids, report_start_failure=report_start_failure, agent_created=agent_created,
                **start_kwargs,
            )
            succeeded = True
            return canonical_id
        finally:
            if ephemeral:
                ephemeral_runs.drain_buffers(*ids)
            await ephemeral_runs.finish(ephemeral_admission, failed=not succeeded)

    async def _prepare_session_folder(self, folder: str) -> None:
        """Create a missing projectless session folder and project its trust for this provider.

        Only the session folder is created, never the subdirectory a cron
        restart can use as cwd: :meth:`_check_launch_directory` refuses that
        one. A creation failure is left to that check, which reports the
        usual start error. After the first projection, the cost is one row
        read (see :func:`ensure_folder_projected`, which never raises).

        A listed temporary folder is skipped: a projection would make it a
        normal folder, and TwiCC never re-creates one it may be deleting.

        The caller must not hold the DB write lock. ``set_folder_trust`` holds
        the folder's projection lock and then waits for the DB write lock, so a
        start that held the DB write lock while it waits for the projection
        lock would deadlock with it.
        """
        from twicc.core.services.projectless_folders import ensure_folder_projected

        if temporary_folders.is_temporary(folder):
            return
        try:
            await asyncio.to_thread(os.makedirs, folder, exist_ok=True)
        except OSError:
            logger.warning("Cannot create the session folder %s", folder, exc_info=True)
            return
        await ensure_folder_projected(folder, self.provider)

    async def _restore_session_folder(self, project_id: str, cwd: str) -> None:
        """Re-create a projectless session folder deleted by hand, before a send.

        A launch prepares the folder itself (:meth:`_start_agent`). A live
        process keeps working on the folder path: without this, the tools of
        the next turn fail on a missing directory. The cost is one ``stat``
        when the folder exists. Same lock rule as :meth:`_prepare_session_folder`.
        """
        if not is_projectless(project_id):
            return
        folder = session_folder_of(cwd)
        if folder is None or os.path.isdir(folder):
            return
        await self._prepare_session_folder(folder)

    async def _check_launch_directory(self, session_id: str, directory: str, *, ephemeral: bool) -> None:
        """Refuse a launch whose directory is unusable, before any provider work."""
        failure = await asyncio.to_thread(
            launch_directory_failure, directory, provider=self.provider, ephemeral=ephemeral,
        )
        if failure is not None:
            logger.error("Agent launch refused for session %s: launch directory %s is unavailable", session_id, directory)
            raise failure

    def _classified_start_failure(
        self, exc: Exception, *, session_id: str, directory: str, ephemeral: bool, report: bool,
    ) -> SendDeliveryError | None:
        """Log and classify a launch failure, or return ``None`` to let ``exc`` propagate unchanged."""
        if not report or isinstance(exc, SendDeliveryError):
            return None
        log_start_failure(exc, session_id=session_id, ephemeral=ephemeral)
        return classify_start_failure(exc, directory=directory, provider=self.provider, ephemeral=ephemeral)

    async def _start_agent_with_admission(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        text: str,
        resume: bool,
        *,
        settings: AgentSettings,
        ephemeral: bool = False,
        ephemeral_admission=None,
        ephemeral_ids: list[str],
        prepared_attachments: PreparedAttachments | None = None,
        report_start_failure: bool = True,
        agent_created: bool = False,
        **start_kwargs: Any,
    ) -> str:
        """Build a provider agent, bind it to its canonical id, register and start.

        Common entry point for both new sessions (``resume=False``, the
        ``session_id`` argument is the frontend-side draft) and resumes
        (``resume=True``, ``session_id`` is the canonical id already known
        to the frontend).

        For brand-new sessions, the provider's ``_create_agent`` is expected
        to return an agent whose ``session_id`` is the canonical id. If the
        provider accepts a client-supplied id (Claude Code) the two are
        equal; if it mints its own (Codex) they differ — in either case,
        ``notify_session_bound`` tells the frontend which canonical id was
        bound to its local draft so it can reconcile its state.

        Provider-specific factory kwargs go through ``settings`` (universal)
        and ``_create_agent`` overrides. Provider-specific start kwargs
        (e.g. ``images``/``documents`` for Claude Code, or the committed
        composer attachment ``content``) are forwarded through
        ``start_kwargs`` to ``_register_and_start`` and ultimately to
        ``agent.start``. Callers pass ``content`` only when they have one, so
        default calls keep their exact legacy kwargs.

        ``prepared_attachments`` (composer attachments prepared before the
        lock for a session whose canonical id is not known yet: a Codex new
        session) is a factory kwarg, not a start kwarg: it goes to
        ``_create_agent`` with ``initial_text=text``, which finishes it for the
        canonical id before the binding below. Forwarded only when present, so
        default calls keep their exact legacy factory kwargs.

        Must be called while holding ``self._lock``.
        """
        with provider_log_context(self.provider):
            label = "session" if resume else "draft session"
            logger.debug(
                "Creating agent for %s %s, project %s",
                label, session_id, project_id,
            )
            factory_kwargs: dict[str, Any] = {"ephemeral": True} if ephemeral else {}
            if ephemeral and agent_created:
                factory_kwargs["agent_created"] = True
            if prepared_attachments is not None:
                factory_kwargs["prepared_attachments"] = prepared_attachments
                factory_kwargs["initial_text"] = text
            try:
                agent = await self._create_agent(
                    session_id, project_id, cwd, resume=resume, settings=settings,
                    **factory_kwargs,
                )
            except Exception as exc:
                failure = self._classified_start_failure(
                    exc, session_id=session_id, directory=cwd, ephemeral=ephemeral, report=report_start_failure,
                )
                if failure is not None:
                    raise failure from exc
                raise

            # Once ``_create_agent`` returns, the agent owns external resources
            # (SDK client / subprocess). If any of the post-creation steps below
            # raise — pending re-keying, WS broadcast, DB writes in
            # ``_register_and_start``, ``agent.start`` itself — nothing else will
            # release them: the agent is at most in ``_agents`` but its state is
            # still ``STARTING``, so the DEAD-driven ``_cleanup_dead`` path never
            # fires. Tear it down explicitly via the provider's own
            # ``interrupt_or_kill`` (which is required to be safe on a not-yet-
            # started agent — see the docstring of ``_create_agent``).
            try:
                agent.report_start_failure = report_start_failure
                if ephemeral_admission is not None:
                    ephemeral_ids.append(agent.session_id)
                    ephemeral_runs.bind(ephemeral_admission, agent.session_id)
                if ephemeral:
                    agent.ephemeral_draft_id = session_id
                    from twicc.pending_titles import pop_pending_title
                    pop_pending_title(session_id)
                    pop_pending_title(agent.session_id)
                # Brand-new sessions: tell the frontend which canonical id is bound
                # to its local draft, so it can reconcile (redirect or discard).
                # On resume the frontend already knows the canonical id — skip it.
                if not resume:
                    # When the provider mints its own canonical id (Codex), the WS
                    # handler stored the pending agent settings under the draft id we
                    # received. Re-key them under the canonical id so the watcher
                    # pops them when it creates the Session row from the JSONL —
                    # otherwise selected_model / effort / ... stay NULL until the
                    # next user-initiated settings update. No-op when ids match
                    # (Claude Code): the existing pending entry is already under the
                    # canonical key.
                    if session_id != agent.session_id:
                        from twicc.pending_agent_settings import (
                            pop_pending_agent_settings,
                            set_pending_agent_settings,
                        )

                        pending = pop_pending_agent_settings(session_id)
                        if pending is not None:
                            set_pending_agent_settings(agent.session_id, pending)

                        # Same rationale for pending_titles: the creation service stored the title
                        # (with the origin of the creating request) under the draft id. Move the
                        # whole entry under the canonical id so the Codex manager's ASSISTANT_TURN
                        # flush finds it. No-op for Claude Code where draft id == canonical id.
                        from twicc.pending_titles import rekey_pending_title

                        rekey_pending_title(session_id, agent.session_id)

                        # Same rationale for pending_session_attributes (hidden, mute-on-user-turn,
                        # spawned links, system-prompt addendum, hybrid, dockable layout, creating
                        # origin): stashed under the draft id, popped by the watcher under the
                        # canonical id Codex writes into the JSONL. The whole entry moves, so a
                        # field added later cannot silently revert to its default here.
                        from twicc.pending_session_attributes import rekey_pending_session_attributes

                        rekey_pending_session_attributes(session_id, agent.session_id)

                    # An agent-created run is not shown: the interface has no draft to bind.
                    if not getattr(agent, "agent_created", False):
                        await self.notify_session_bound(
                            draft_session_id=session_id,
                            session_id=agent.session_id,
                        )

                await self._register_and_start(agent, text, resume=resume, **start_kwargs)
            except BaseException as exc:
                failure = None
                if isinstance(exc, Exception) and not getattr(agent, "handoff_attempted", False):
                    failure = self._classified_start_failure(
                        exc, session_id=agent.session_id, directory=cwd, ephemeral=ephemeral,
                        report=report_start_failure,
                    )
                completion_token = start_kwargs.get("completion_token")
                if failure is not None and completion_token:
                    agent._completion_input_settled(completion_token, "rejected")
                kill_reason = AGENT_START_FAILED_KILL_REASON if isinstance(failure, AgentStartError) else "startup-failed"
                try:
                    await agent.note_interrupt_requested(stop=True)
                    await agent.interrupt_or_kill(reason=kill_reason)
                except Exception as cleanup_error:
                    if ephemeral:
                        logger.error("Ephemeral startup cleanup failed (%s)", type(cleanup_error).__name__)
                    else:
                        logger.exception(
                            "Cleanup interrupt_or_kill failed for session %s after start-up error",
                            agent.session_id,
                        )
                finally:
                    # The agent never runs: its lane closes once the cleanup's tasks end.
                    # ``getattr``, as for ``handoff_attempted``: agent test doubles have no lane.
                    request_lane_close = getattr(agent, "_request_lane_close", None)
                    if request_lane_close is not None:
                        request_lane_close()
                if self._agents.get(agent.session_id) is agent:
                    self._agents.pop(agent.session_id, None)
                    ephemeral_runs.agent_ended(agent.session_id)
                    self._ephemeral_agent_gone(agent)
                if failure is not None:
                    raise failure from exc
                raise

            # Outside the ``try``: the agent that recorded this failure is already DEAD.
            failure = getattr(agent, "start_failure", None)
            if failure is not None:
                raise failure
            return agent.session_id

    async def _register_and_start(
        self,
        agent: BaseAgent,
        text: str,
        resume: bool,
        **start_kwargs: Any,
    ) -> None:
        """Register an agent, persist its ``ProcessRun``, broadcast STARTING, start.

        Must be called while holding ``self._lock``. Failures inside
        ``agent.start`` should be reported via the DEAD state, not raised.

        By the time this method runs, ``agent.session_id`` is the canonical
        provider-side id (the draft → canonical resolution, if any, happens
        earlier in ``_start_agent``). Everything below operates on that id.
        """
        from django.utils import timezone

        from twicc.agent.timeline_hooks import record_process_started
        from twicc.core.models import ProcessRun, Session
        from twicc.core.content_storage.lifecycle import update_lifecycle
        from twicc.providers.db_writer import storage_admission

        completion_origin = start_kwargs.pop("completion_origin", None)
        if completion_origin is not None and start_kwargs.get("completion_token") is not None:
            agent._timeline_input_origins.setdefault(start_kwargs["completion_token"], completion_origin)
        session_id = agent.session_id
        now = timezone.now()

        # Persist both DB writes (ProcessRun create + Session start-timestamps
        # update) under a single DB write lock acquire. The broadcasts that
        # follow stay outside the lock — they target the in-process Channels
        # layer and have no DB dependency. ``session_id`` is a plain
        # CharField on ProcessRun, so the create works even when no Session
        # row exists yet (the watcher creates the Session when the JSONL
        # file appears). The row is created with the model's default
        # ``state=STARTING`` and ``last_state_change_at=now``;
        # :meth:`_on_state_change` keeps both columns in sync from there.
        # ``twicc_pid`` always carries our own PID (stable for the lifetime
        # of this TwiCC process); ``agent_pid`` is whatever the provider can
        # surface right now via :meth:`BaseAgent.get_pid` — typically
        # ``None`` because ``agent.start()`` (the call that actually spawns
        # the subprocess) runs after this block.
        twicc_pid = os.getpid()
        agent_pid = agent.get_pid()

        async def _persist_run_and_start_timestamps() -> None:
            def persist():
                from django.db import transaction

                with transaction.atomic():
                    observed = Session.objects.filter(id=session_id).values(
                        "last_line", "storage_incarnation", "history_epoch",
                    ).first()
                    if observed is not None:
                        agent._completion_source_floor = observed["last_line"] or 0
                        agent._completion_storage_incarnation = observed["storage_incarnation"]
                        agent._completion_history_epoch = observed["history_epoch"]
                    pr = ProcessRun.objects.create(
                        provider=agent.provider.value,
                        session_id=session_id,
                        started_at=now,
                        last_state_change_at=now,
                        twicc_pid=twicc_pid,
                        agent_pid=agent_pid,
                    )
                    update_lifecycle(Session.objects.filter(id=session_id),
                                     last_started_at=now, last_updated_at=now)
                    return pr

            agent.process_run = await asyncio.to_thread(persist)
            await asyncio.to_thread(record_process_started, agent, resume=resume)

        admission = contextlib.nullcontext() if getattr(agent, "ephemeral", False) else storage_admission()
        async with admission:
            previous_agent = self._agents.get(session_id)
            if previous_agent is not None and previous_agent is not agent:
                previous_agent._completion_terminate("ended")
            self._agents[session_id] = agent
            self._bind_completion_callbacks(agent)
            self._final_title_checks.pop(session_id, None)
            agent._background_work_callback = self._persist_background_work
            ephemeral_runs.mark_registered(session_id)
            try:
                if not getattr(agent, "ephemeral", False):
                    await run_under_db_write_lock(_persist_run_and_start_timestamps, content_activity=True)
            except BaseException:
                if self._agents.get(session_id) is agent:
                    self._agents.pop(session_id, None)
                    ephemeral_runs.agent_ended(session_id)
                    self._ephemeral_agent_gone(agent)
                raise
        if not getattr(agent, "ephemeral", False):
            await self._broadcast_session_updated(session_id)

        # Initial STARTING broadcast (state was set to STARTING in __init__).
        await self._on_state_change(agent)

        # The start runs as an agent task, in the agent's lane: the tasks the
        # provider SDK creates while it connects inherit that lane. No close
        # request here on failure: the caller's cleanup still spawns agent tasks.
        if getattr(agent, "_thread_lane", None) is None:
            await agent.start(text, self._on_state_change, resume=resume, **start_kwargs)
        else:
            await await_like_direct(agent._spawn(
                agent.start(text, self._on_state_change, resume=resume, **start_kwargs),
                name=f"agent-start-{agent.session_id}",
            ))

        self._ensure_timeout_monitor_running()

    # ------------------------------------------------------------------
    # State-change skeleton
    # ------------------------------------------------------------------

    async def wait_for_completion_input(self, token: str) -> CompletionInput | None:
        """Observe the exact delivery receipt even after its agent is replaced."""
        receipt = self._completion_input_receipts.get(token)
        if receipt is None:
            return None
        accepted = await asyncio.shield(receipt)
        if not accepted:
            raise SendDeliveryError("Message delivery remains unresolved; do not retry", code="send_uncertain",
                                    ui_message=ui_message("backend.agent.deliveryUnresolved"))
        return accepted

    async def _completion_admission_cursor(self, session_id: str) -> int:
        from twicc.core.models import Session

        return await sync_to_async(lambda: Session.objects.filter(pk=session_id)
                                   .values_list("last_line", flat=True).first())() or 0

    def completion_input_is_deferred(self, token: str) -> bool:
        return False

    def _register_completion_input_receipt(self, token: str, receipt: asyncio.Future) -> None:
        self._completion_input_receipts[token] = receipt

    def _bind_completion_callbacks(self, agent: BaseAgent) -> None:
        agent._completion_input_callback = self._register_completion_input_receipt
        for token, receipt in agent._completion_input_receipts.items():
            self._register_completion_input_receipt(token, receipt)
        agent._completion_persist_callback = self._persist_completion
        agent._completion_confirm_callback = self._confirm_completion
        agent._completion_end_callback = self._end_completion
        agent._completion_retry_callback = self._retry_completion
        agent._completion_cancel_callback = self._cancel_ending
        agent._state_change_callback = self._on_state_change

    def _completion_lifecycle_guard(self, agent: BaseAgent) -> tuple[int, CompletionSnapshot]:
        """Capture before awaits; provider overrides recheck before each lifecycle hook."""
        return agent._state_revision, agent.completion_controller.snapshot()

    def _completion_lifecycle_is_current(self, agent: BaseAgent, guard: tuple[int, CompletionSnapshot]) -> bool:
        """Guard provider hooks after super(), without holding publication locks.

        DEAD cleanup intentionally removes the agent. A replacement still makes
        the old callback obsolete; absent registry entries are valid for DEAD.
        Legacy providers retain their pre-controller lifecycle behavior.
        """
        if not agent._completion_enabled:
            return True
        current = self._agents.get(agent.session_id)
        return (
            (current is agent or (current is None and agent.state == AgentState.DEAD))
            and self._completion_lifecycle_guard(agent) == guard
        )

    async def _completion_write(self, agent: BaseAgent, callback):
        """Read exact current-turn sources before taking writer admission."""
        from twicc.core.services.timeline_source_reads import prepare_source_reads, prepared_source_reads

        snapshots = [agent.completion_controller.snapshot(), *agent._completion_pending_publications.values()]
        openings = dict(agent._completion_openings)
        endings = {turn_id: dict(context.payload) for turn_id, context in agent._completion_endings.items()}
        requests = []
        request_turns = set()
        for snapshot in snapshots:
            opening = openings.get(snapshot.turn_id)
            floor = opening[1] if opening else agent._completion_source_floor
            refs = list(dict.fromkeys((*snapshot.final_refs,
                *(NativeMessageRef(**ref) for ref in agent._timeline_refs_for_turn(snapshot)))))
            if refs:
                requests.append((refs, floor, None))
                request_turns.add(snapshot.turn_id)
        for turn_id, payload in endings.items():
            refs = [NativeMessageRef(**ref) for ref in payload.get('message_refs', [])]
            if refs:
                requests.append((refs, payload['source_floor'], payload.get('source_ceiling')))
                request_turns.add(turn_id)
        # Every requested reference names a message of one of these turns: a decision or a published
        # message that owns it was created after that turn opened (TurnWindow). An unknown opening
        # reads the whole history.
        request_openings = [openings.get(turn_id) for turn_id in request_turns]
        handled_since = (min(opening[0] for opening in request_openings)
                         if request_openings and None not in request_openings else None)
        if not requests:
            # Ordinary fact/input persistence has no source text to prepare.
            return await run_under_db_write_lock(callback)
        def prepare():
            from twicc.core.models import Session
            from twicc.core.services.timeline_messages import (
                _captured_message_refs, _eligible_group, _published_message_refs,
            )

            session = Session.objects.filter(pk=agent.session_id).first()
            handled = _captured_message_refs(session, since=handled_since) if session is not None else set()
            handled.update(_published_message_refs(agent.session_id, since=handled_since))
            needed = [([ref for ref in refs if ref not in handled], floor, ceiling)
                      for refs, floor, ceiling in requests]
            for snapshot in snapshots:
                opening = openings.get(snapshot.turn_id)
                if opening is not None and (opening[2] is None or opening[3] is None):
                    proof = snapshot.first_ref or (snapshot.final_refs[-1] if snapshot.final_refs else None)
                    if proof is not None:
                        needed.append(([proof], opening[1], None))
            # A final obligation can override a prior NO. Prepare backwards
            # only until the exact last eligible message is proven.
            for payload in endings.values():
                for raw in reversed(payload.get('snapshot', {}).get('final_refs', [])):
                    ref = NativeMessageRef(**raw)
                    request = ([ref], payload['source_floor'], payload.get('source_ceiling'))
                    needed.append(request)
                    partial = prepare_source_reads(agent.session_id, [request])
                    groups = partial.resolve(*request[:1], floor=request[1], ceiling=request[2])
                    if groups and session is None:
                        # The watcher created the row and indexed sources during this preparation.
                        # Keep the request: a proof without it would stay current under the row.
                        session = Session.objects.filter(pk=agent.session_id).first()
                    if not groups or session is None or any(
                            _eligible_group(session, group, [ref]) for group in groups):
                        break
            return prepare_source_reads(agent.session_id, needed)

        while True:
            prepared = await asyncio.to_thread(prepare)
            stale = False

            async def admitted(prepared=prepared):
                nonlocal stale
                if not await asyncio.to_thread(prepared.is_current):
                    stale = True
                    return False
                with prepared_source_reads(prepared):
                    return await callback()

            result = await run_under_db_write_lock(admitted)
            if not stale:
                return result
            # Keep the original model result/receipt time while rebuilding a
            # proof invalidated by concurrent indexing. Never turn it into YES.

    async def _persist_completion(self, agent: BaseAgent, snapshot: CompletionSnapshot) -> bool:
        """Store a fact snapshot through writer admission, without public completion."""
        if snapshot.turn_id in agent._completion_pending_publications:
            # Claimed closures can only use the transactional publication path.
            return False
        if agent.ephemeral:
            return True
        input_context = self.timeline_input_origins(agent.session_id)

        async def admitted():
            return await self._persist_completion_admitted(agent, snapshot, input_context=input_context)
        try:
            return await self._completion_write(agent, admitted)
        except SessionNotIndexedYet as deferred:
            self._session_row_missing(agent, deferred.turn_id)
            return False
        except Exception:
            logger.exception("Error persisting logical completion for %s", agent.session_id)
            return False

    async def _persist_completion_admitted(
        self, agent: BaseAgent, snapshot: CompletionSnapshot, *, state: AgentState | None = None,
        input_context: list | None = None,
    ) -> bool:
        """Commit the journal and optional ProcessRun transition in one transaction."""
        if agent.ephemeral:
            return True
        if state is None:
            if snapshot.turn_id in agent._completion_pending_publications:
                return False
            for earlier in tuple(agent._completion_pending_publications.values()):
                if earlier.ordinal < snapshot.ordinal:
                    if not await self._persist_completion_admitted(agent, earlier, state=agent.state):
                        return False
                    self._release_completion_publication(agent, earlier.turn_id)
        try:
            ending = agent._completion_endings.get(snapshot.turn_id) if snapshot.outcome == "normal" else None
            message_refs = ending.payload["boundary_refs"] if ending else agent._timeline_refs_for_turn(snapshot)
            start_refs = agent._timeline_refs_for_turn(snapshot, start=True)
            current_start_refs = agent._timeline_process_refs(AgentState.ASSISTANT_TURN)
            input_context = (ending.payload["input_context"] if ending else self.timeline_input_origins(agent.session_id)
                             ) if input_context is None else input_context
            stored = await asyncio.to_thread(self._store_completion_snapshot_admitted, agent, snapshot,
                                            state=state, message_refs=message_refs, start_refs=start_refs,
                                            current_start_refs=current_start_refs,
                                            input_context=input_context)
        except SessionNotIndexedYet:
            # A deferral keeps the receipts pending: the retry commits them once the row exists.
            raise
        except Exception:
            for token, item in agent._completion_inputs.items():
                receipt = agent._completion_input_receipts.get(token)
                if item.turn_id == snapshot.turn_id and receipt is not None and not receipt.done():
                    receipt.set_result(False)
            raise
        agent._completion_inputs_committed()
        return stored

    @contextlib.contextmanager
    def _completion_transaction(self, agent: BaseAgent):
        """Restore the ProcessRun mirror and opening cache when SQL rolls back."""
        from django.db import transaction

        process_run = agent.process_run
        values = process_run.__dict__.copy() if process_run is not None else None
        opened_ids = agent._completion_opened_ids.copy()
        published_ids = agent._completion_published_ids.copy()
        durable_inputs = agent._completion_durable_inputs.copy()
        try:
            with transaction.atomic():
                yield
                if transaction.get_rollback():
                    raise RuntimeError("Completion transaction marked for rollback")
        except BaseException:
            agent.process_run = process_run
            if process_run is not None:
                process_run.__dict__.clear()
                process_run.__dict__.update(values)
            agent._completion_opened_ids = opened_ids
            agent._completion_published_ids = published_ids
            agent._completion_durable_inputs = durable_inputs
            raise

    def _store_completion_snapshot_admitted(
        self, agent: BaseAgent, snapshot: CompletionSnapshot, *, state: AgentState | None = None,
        message_refs: list | None = None, start_refs: list | None = None,
        current_start_refs: list | None = None, input_context: list | None = None, admit_ending: bool = True,
    ) -> bool:
        """Compose journal writes on the admitted worker thread, including DEAD.

        ``admit_ending=False`` closes a claimed turn with its ending time but without its decision:
        a dying agent whose Session row does not exist yet (``TimelineDecision.session`` is a foreign key).
        """
        from django.utils import timezone

        from twicc.core.models import LogicalTurn
        from twicc.core.services.logical_turns import bind_turn_input, open_logical_turn, store_turn_snapshot
        from twicc.agent.timeline_hooks import record_logical_turn_boundary
        from twicc.core.models import TimelineKind

        message_refs = agent._timeline_refs_for_turn(snapshot) if message_refs is None else message_refs
        start_refs = agent._timeline_refs_for_turn(snapshot, start=True) if start_refs is None else start_refs
        current_start_refs = (agent._timeline_process_refs(AgentState.ASSISTANT_TURN)
                              if current_start_refs is None else current_start_refs)
        input_context = self.timeline_input_origins(agent.session_id) if input_context is None else input_context
        opening = agent._completion_openings.get(snapshot.turn_id)
        if opening is None:
            # Direct controller consumers may open before a provider adapter
            # captures timing. Scope still comes only from the pre-work cache.
            opening = (timezone.now(), agent._completion_source_floor,
                       agent._completion_storage_incarnation, agent._completion_history_epoch)
            agent._completion_openings[snapshot.turn_id] = opening
        opened_at, source_floor, incarnation, epoch = opening
        needs_open = snapshot.turn_id not in agent._completion_opened_ids

        inputs = [(token, cursor, status) for token, (turn_id, cursor, status)
                  in tuple(agent._completion_inputs.items()) if turn_id == snapshot.turn_id]
        ending = agent._completion_endings.get(snapshot.turn_id) if snapshot.outcome == "normal" else None
        decided = ending is not None and admit_ending
        with self._completion_transaction(agent):
            if decided:
                self._admit_ending_admitted(agent, ending, apply_claim=False)
                # Admission can create and source-bind the captured open turn.
                # Reuse that journal instead of reopening its old nullable scope.
                needs_open = snapshot.turn_id not in agent._completion_opened_ids
                opened_at, source_floor, incarnation, epoch = agent._completion_openings[snapshot.turn_id]
                from twicc.core.services.timeline_decisions import invalidate_semantic_decisions
                from twicc.core.models import TimelineDecision

                invalidate_semantic_decisions(session_id=agent.session_id)
                decision = TimelineDecision.objects.get(pk=ending.id)
                if decision.status == "invalidated" and decision.reason == "source_changed":
                    self._settle_invalidated_completion_admitted(agent, snapshot, ending, decision, inputs)
                    return True
            if needs_open:
                open_logical_turn(
                    turn_id=snapshot.turn_id, session_id=agent.session_id, provider=agent.provider.value,
                    run_id=snapshot.run_id, process_run_id=agent.process_run.pk if agent.process_run else None,
                    ordinal=snapshot.ordinal, source_floor=source_floor,
                    storage_incarnation=incarnation, history_epoch=epoch, opened_at=opened_at,
                )
            journal_exists = needs_open or LogicalTurn.objects.filter(pk=snapshot.turn_id).exists()
            if journal_exists:
                for token, cursor, status in inputs:
                    bind_turn_input(token=token, turn_id=snapshot.turn_id, admission_cursor=cursor, status=status,
                                    withdrawn=token in agent._withdrawn_receipts)
            closed_at = None
            if snapshot.outcome is not None:
                closed_at = (ending.occurred_at if ending else
                    agent._completion_boundary_times.setdefault(snapshot.turn_id, timezone.now()))
            stored = store_turn_snapshot(snapshot, closed_at=closed_at)
            if needs_open:
                event_id = record_logical_turn_boundary(agent=agent, snapshot=snapshot, kind=TimelineKind.TURN_STARTED,
                    occurred_at=opened_at, background_work=None, opening_scope=(incarnation, epoch))
                if event_id is None:
                    raise RuntimeError("Logical turn opening event was not persisted")
            if not journal_exists and snapshot.outcome is not None and state is not None:
                stored = True
            if stored and snapshot.outcome is not None:
                # Without its decision, nothing would ever resolve a final message obligation: write none.
                event_id = record_logical_turn_boundary(agent=agent, snapshot=snapshot, kind=TimelineKind.TURN_ENDED,
                    occurred_at=closed_at, background_work=ending.payload.get("background_work") if ending else agent.background_work_snapshot(),
                    with_ending=admit_ending)
                if event_id is None:
                    raise RuntimeError("Logical turn ending event was not persisted")
            if decided:
                from twicc.core.services.timeline_decisions import accept_fallback, resolve_decision, fulfill_final_message_obligation
                from twicc.core.models import TimelineDecision

                result = agent._completion_ending_results.get(ending.id, EndingResolution("accepted", "normal"))
                if result.classification is not None:
                    resolve_decision(decision_id=ending.id, classification=result.classification, effective_route=result.effective_route, now=result.resolved_at)
                else:
                    accept_fallback(decision_id=ending.id, reason=result.reason, now=timezone.now())
                row = TimelineDecision.objects.get(pk=ending.id)
                if row.status != "accepted":
                    raise RuntimeError("Ending claim has no accepted decision")
                fulfill_final_message_obligation(ending_id=ending.id)
                TimelineDecision.objects.filter(pk=ending.id, applied_at__isnull=True).update(applied_at=timezone.now())
            verified_refs = [ref for ref in snapshot.final_refs if ref._asdict() in message_refs]
            if verified_refs:
                from twicc.core.services.timeline_messages import TurnWindow, record_verified_messages

                if agent.provider.value == "codex":
                    from twicc.providers.codex.sessions_watcher import get_watcher
                else:
                    from twicc.providers.claude_code.sessions_watcher import get_watcher
                record_verified_messages(
                    agent.session_id,
                    refs=[VerifiedMessageRef(ref, agent.provider.value, source_floor, incarnation, epoch)
                          for ref in verified_refs],
                    timeline_since=get_watcher().timeline_since, input_origins=input_context,
                    # Its final refs name messages of this turn only, opened at ``opened_at``.
                    window=TurnWindow(frozenset({str(snapshot.turn_id)}), opened_at),
                )
            if stored and state is not None and snapshot.turn_id not in agent._completion_published_ids:
                # Journal events already record historical boundaries. Only the
                # current controller owns the live ProcessRun transition.
                if state == AgentState.USER_TURN and agent.completion_controller.snapshot() != snapshot:
                    state = AgentState.ASSISTANT_TURN if agent.state == AgentState.DEAD else agent.state
                if self._completion_process_is_current(agent, snapshot):
                    self._persist_process_run_transition_admitted(agent, state,
                        message_refs=message_refs if state == AgentState.USER_TURN else current_start_refs)
                from django.db import transaction

                transaction.on_commit(lambda: agent._timeline_forget_turn(snapshot.turn_id))
                agent._completion_published_ids.add(snapshot.turn_id)
            elif (state is not None and snapshot.outcome is not None
                  and snapshot.turn_id in agent._completion_pending_publications):
                # A cancellation-safe writer can commit before its caller sees
                # CancelledError. Match the exact immutable terminal facts; do
                # not replay their already-committed end/start transitions.
                terminal = LogicalTurn.objects.filter(
                    pk=snapshot.turn_id, run_id=snapshot.run_id, ordinal=snapshot.ordinal,
                    revision=snapshot.revision, outcome=snapshot.outcome, closed_at__isnull=False,
                ).values("first_ref", "final_refs").first()
                stored = snapshot.turn_id in agent._completion_published_ids or terminal == {
                    "first_ref": snapshot.first_ref._asdict() if snapshot.first_ref else None,
                    "final_refs": [ref._asdict() for ref in snapshot.final_refs],
                }
                if stored and self._completion_process_is_current(agent, snapshot):
                    self._persist_process_run_transition_admitted(agent, state)
        agent._completion_opened_ids.add(snapshot.turn_id)
        agent._completion_durable_inputs.update(
            (token, CompletionInput(snapshot.turn_id, cursor, status)) for token, cursor, status in inputs
        )
        return stored

    def _settle_invalidated_completion_admitted(self, agent, snapshot, ending, decision, inputs):
        """Release an obsolete local claim through the existing exceptional journal path."""
        from twicc.agent.timeline_hooks import record_logical_turn_boundary
        from twicc.core.models import TimelineEvent, TimelineKind
        from twicc.core.services.logical_turns import bind_turn_input, store_turn_snapshot
        from twicc.core.services.timeline_decisions import _matching_open_turn

        # Never overwrite a newer/terminal journal or an already published
        # boundary. The old source scope and input ownership remain immutable.
        turn = _matching_open_turn(decision)
        key = f"turn:{snapshot.turn_id}:{TimelineKind.TURN_ENDED}"
        if turn is not None and not TimelineEvent.objects.filter(session_id=agent.session_id, dedupe_key=key).exists():
            for token, cursor, status in inputs:
                bind_turn_input(token=token, turn_id=snapshot.turn_id, admission_cursor=cursor, status=status)
            exceptional = snapshot._replace(outcome="ended")
            if store_turn_snapshot(exceptional, closed_at=ending.occurred_at):
                event = record_logical_turn_boundary(agent=agent, snapshot=exceptional, kind=TimelineKind.TURN_ENDED,
                    occurred_at=ending.occurred_at, background_work=ending.payload.get("background_work"))
                if event is None:
                    raise RuntimeError("Invalidated logical turn ending was not persisted")
            agent._completion_durable_inputs.update(
                (token, CompletionInput(snapshot.turn_id, cursor, status)) for token, cursor, status in inputs)
        # This is a successful terminal settlement, never a normal completion.
        # The caller removes queue ownership after the transaction commits.
        agent._completion_ending_results[ending.id] = EndingResolution("invalidated", "source_changed")

    def _completion_process_is_current(self, agent: BaseAgent, snapshot: CompletionSnapshot) -> bool:
        """Recheck live ownership immediately before a completion ProcessRun write."""
        controller = agent.completion_controller
        return (self._agents.get(agent.session_id) is agent and not agent._stop_requested
                and controller.run_id == snapshot.run_id
                and controller.snapshot().run_id == snapshot.run_id)

    async def _confirm_completion(self, agent: BaseAgent, candidate: CompletionCandidate) -> None:
        """Freeze eligibility before admission; shells keep the general turn open."""
        if self._agents.get(agent.session_id) is not agent or agent._stop_requested:
            return
        if agent.ephemeral:
            await self._commit_completion(agent, lambda: agent.completion_controller.claim_due(candidate, asyncio.get_running_loop().time()))
            return
        context = agent._completion_capture_ending(candidate, self.timeline_input_origins(agent.session_id))
        if context is None:
            return
        if context.payload.get("target", {}).get("shells"):
            not_indexed = False
            async with agent._completion_publication_lock:
                task = asyncio.current_task()
                agent._completion_publication_task = task
                try:
                    status = await self._completion_write(agent,
                        lambda: asyncio.to_thread(self._admit_ending_admitted, agent, context))
                except SessionNotIndexedYet as deferred:
                    self._session_row_missing(agent, deferred.turn_id)
                    self._unadmitted_endings[agent.session_id] = context.id
                    not_indexed = True
                else:
                    self._session_row_found(agent, context.snapshot.turn_id)
                    if self._unadmitted_endings.get(agent.session_id) == context.id:
                        del self._unadmitted_endings[agent.session_id]
                    pending = agent._completion_pending_ending
                    if status == "canceled" and pending is not None and pending.id == context.id:
                        agent._completion_cancel_pending_ending("stale_snapshot")
                        agent.completion_controller.defer_due(candidate, asyncio.get_running_loop().time())
                finally:
                    if agent._completion_publication_task is task:
                        agent._completion_publication_task = None
            if not_indexed:
                self._confirm_completion_later(agent, candidate)
            agent._completion_refresh()
            return
        await self._commit_completion(
            agent, lambda: agent._completion_claim_ending(context, reason="no_shells"),
        )

    def _session_row_missing(self, agent: BaseAgent, turn_id: str) -> None:
        """Log a deferral for a missing Session row: debug, and one warning per turn after a while."""
        key = agent.session_id, turn_id
        now = time.monotonic()
        since, warned = self._session_row_waits.get(key, (now, False))
        if not warned and now - since >= SESSION_ROW_WARNING_SECONDS:
            logger.warning("Session row still missing for %s after %d s; completion waits",
                           agent.session_id, int(now - since))
            warned = True
        else:
            logger.debug("Completion for %s waits for its Session row", agent.session_id)
        self._session_row_waits[key] = since, warned

    def _session_row_found(self, agent: BaseAgent, turn_id: str) -> None:
        if self._session_row_waits:
            self._session_row_waits.pop((agent.session_id, turn_id), None)

    def _forget_session_row_waits(self, session_id: str) -> None:
        """A dead or stopped agent retries nothing: drop every wait of its session."""
        # Managers built without ``__init__`` (tests) have neither map: nothing to forget.
        getattr(self, "_unadmitted_endings", {}).pop(session_id, None)
        waits = getattr(self, "_session_row_waits", {})
        for key in [key for key in waits if key[0] == session_id]:
            del waits[key]

    def _resume_unadmitted_ending(self, agent: BaseAgent) -> None:
        """Re-confirm a shell ending whose decision waits for the Session row, once no claim owns the timer.

        A claim retry replaces the re-confirm timer, and the refresh after it never re-arms a
        candidate whose ending is still pending: the decision worker owns those, but none exists yet.
        """
        ending_id = self._unadmitted_endings.get(agent.session_id)
        context = agent._completion_pending_ending
        if ending_id is None or agent._completion_pending_publications:
            return
        if context is None or context.id != ending_id:
            del self._unadmitted_endings[agent.session_id]
            return
        agent._completion_refresh()
        self._confirm_completion_later(agent, context.candidate)

    def _confirm_completion_later(self, agent: BaseAgent, candidate: CompletionCandidate, delay: float = 1.0) -> None:
        """Confirm the same candidate again after a deferral that decided nothing (no Session row yet)."""
        timer = agent._completion_timer_task
        if (agent.state == AgentState.DEAD or agent._stop_requested
                or agent.completion_controller.candidate() != candidate
                or (timer is not None and timer is not asyncio.current_task())):
            # Another timer confirms this candidate, or a newer fact replaced it.
            return

        async def wait():
            await asyncio.sleep(delay)
            await agent._completion_wait(candidate)

        agent._completion_timer_candidate = candidate
        agent._completion_timer_task = agent._spawn(wait(), name=f"completion-timer-{agent.session_id}")

    def _admit_ending_admitted(self, agent: BaseAgent, context: EndingContext, *, apply_claim: bool = True) -> str:
        """Persist frozen facts and an earlier local race winner in one admission."""
        from datetime import timedelta
        from twicc.agent.semantic_types import DecisionRequest
        from twicc.core.models import TimelineDecision, LogicalTurn, Session
        from twicc.core.services.timeline_decisions import admit_decision, cancel_decision

        with self._completion_transaction(agent):
            if TimelineDecision.objects.filter(pk=context.id).exists():
                context = self._bind_ending_source_admitted(agent, context)
                from twicc.core.services.timeline_messages import _ensure_decision_source

                row = TimelineDecision.objects.get(pk=context.id)
                if row.status in ("pending", "running", "accepted"):
                    _ensure_decision_source(row)
                result = agent._completion_ending_results.get(context.id)
                if result and result.status == "canceled":
                    cancel_decision(decision_id=context.id, reason=result.reason)
                return TimelineDecision.objects.get(pk=context.id).status
            if not Session.objects.filter(pk=agent.session_id).exists():
                # A fast first turn can end before the watcher creates the row.
                raise SessionNotIndexedYet(agent.session_id, context.snapshot.turn_id)
            # Context belongs to the read phase. Explicit local endings need
            # no classifier evidence and retain their exact final obligation.
            live = agent.completion_controller.snapshot()
            allow_missing = (
                self._agents.get(agent.session_id) is agent
                and live.run_id == context.snapshot.run_id and live.turn_id == context.snapshot.turn_id
                and context.snapshot.turn_id in agent._completion_opened_ids
                and not LogicalTurn.objects.filter(pk=context.snapshot.turn_id).exists())
            self._store_completion_snapshot_admitted(agent, context.snapshot,
                input_context=context.payload["input_context"])
            context = self._bind_ending_source_admitted(agent, context)
            request = DecisionRequest(context.id, "ending", agent.session_id, context.scope, context.payload,
                context.occurred_at + timedelta(seconds=45), "provider")
            decision_id = admit_decision(request,
                identity_key=f"ending:{context.snapshot.run_id}:{context.snapshot.turn_id}:{context.candidate.revision}",
                occurred_at=context.occurred_at, not_before=context.occurred_at, allow_missing_turn=allow_missing)
            if decision_id != context.id:
                raise RuntimeError("Ending identity already belongs to another context")
            result = agent._completion_ending_results.get(context.id)
            if result and result.status == "canceled":
                cancel_decision(decision_id=context.id, reason=result.reason)
            elif result and result.status == "accepted" and apply_claim:
                closed = agent._completion_pending_publications.get(context.snapshot.turn_id)
                if closed is not None:
                    self._store_completion_snapshot_admitted(agent, closed,
                        state=AgentState.USER_TURN if live == closed else AgentState.ASSISTANT_TURN)
            return TimelineDecision.objects.get(pk=context.id).status

    def _bind_ending_source_admitted(self, agent: BaseAgent, context: EndingContext) -> EndingContext:
        """Bind unknown live scope only through exact native proof and its journal."""
        from twicc.agent.completion_types import NativeMessageRef
        from twicc.agent.semantic_types import SourceScope
        from twicc.core.models import Session
        from twicc.core.services.logical_turns import bind_turn_source
        from twicc.core.services.timeline_messages import _resolve_groups

        if context.scope.storage_incarnation is not None and context.scope.history_epoch is not None:
            return context
        session = Session.objects.filter(pk=agent.session_id, provider=context.scope.provider, stale=False).first()
        if (session is None or not session.storage_incarnation or session.history_epoch is None
                or context.scope.storage_incarnation not in (None, session.storage_incarnation)
                or context.scope.history_epoch not in (None, session.history_epoch)):
            return context
        refs = [NativeMessageRef(**ref) for ref in context.payload["message_refs"]]
        groups = _resolve_groups(session, refs, floor=context.payload["source_floor"],
            ceiling=context.payload.get("source_ceiling")) if refs else []
        observed = next((ref for group in groups for _, _, aliases in group for ref in aliases if ref in refs), None)
        if observed is None or not bind_turn_source(
            turn_id=context.snapshot.turn_id, session_id=agent.session_id, provider=session.provider,
            storage_incarnation=session.storage_incarnation, history_epoch=session.history_epoch, observed_ref=observed,
        ):
            return context
        bound = context._replace(scope=SourceScope(session.provider, session.storage_incarnation, session.history_epoch))
        if agent._completion_pending_ending is context:
            agent._completion_pending_ending = bound
        if agent._completion_endings.get(context.snapshot.turn_id) is context:
            agent._completion_endings[context.snapshot.turn_id] = bound
        opening = agent._completion_openings.get(context.snapshot.turn_id)
        if opening is not None:
            agent._completion_openings[context.snapshot.turn_id] = (*opening[:2], *bound.scope[1:])
        if (agent._completion_storage_incarnation in (None, session.storage_incarnation)
                and agent._completion_history_epoch in (None, session.history_epoch)):
            agent._completion_storage_incarnation, agent._completion_history_epoch = bound.scope[1:]
        return bound

    async def _cancel_ending(self, agent: BaseAgent, context: EndingContext, reason: str) -> None:
        if agent.ephemeral:
            return

        def cancel():
            from twicc.core.services.timeline_decisions import cancel_decision

            try:
                with self._completion_transaction(agent):
                    self._admit_ending_admitted(agent, context, apply_claim=False)
                    cancel_decision(decision_id=context.id, reason=reason)
            except SessionNotIndexedYet:
                # Never admitted: no decision to cancel.
                pass

        if self._unadmitted_endings.get(agent.session_id) == context.id:
            del self._unadmitted_endings[agent.session_id]
        self._session_row_found(agent, context.snapshot.turn_id)

        await run_under_db_write_lock(lambda: asyncio.to_thread(cancel))
        ending = agent._completion_endings.get(context.snapshot.turn_id)
        if (ending is not None and ending.id == context.id
                and agent._completion_ending_results.get(context.id, EndingResolution("", "")).status == "canceled"):
            agent._completion_endings.pop(context.snapshot.turn_id, None)
            agent._completion_ending_results.pop(context.id, None)

    async def apply_ending_decision(self, agent: BaseAgent, decision_id: str, *, classification: Classification | None = None,
                                  effective_route: str | None = None, fallback_reason: str | None = None) -> bool:
        """Task 6 applies an unresolved result; workers must not pre-resolve it."""
        from django.utils import timezone
        from twicc.core.services.timeline_decisions import resolve_decision

        # Judge model latency when its answer arrives, before writer admission.
        # A timely NO must not become a timeout while its DB write is queued.
        classified_at = timezone.now() if classification is not None else None

        def current():
            context = agent._completion_pending_ending
            if context is None or context.id != decision_id:
                return None
            if (self._agents.get(agent.session_id) is not agent or agent._stop_requested
                    or agent.completion_controller.run_id != context.snapshot.run_id
                    or agent.completion_controller.candidate() != context.candidate
                    or agent.completion_controller.snapshot() != context.snapshot
                    or agent.state != AgentState.ASSISTANT_TURN):
                agent._completion_cancel_pending_ending("stale_candidate")
                return None
            if not agent._completion_shells_are_current(context):
                agent._completion_cancel_pending_ending("shells_changed")
                agent.completion_controller.defer_due(context.candidate, asyncio.get_running_loop().time())
                agent._completion_reconsider_if_settled()
                return None
            return context

        snapshot = None
        async with agent._completion_publication_lock:
            async def admitted():
                nonlocal snapshot
                context = current()
                if context is None:
                    return
                row = await asyncio.to_thread(self._ending_source_current_admitted, agent, context)
                if row is None:
                    if agent._completion_pending_ending is context:
                        agent._completion_cancel_pending_ending("source_changed")
                        agent.completion_controller.defer_due(context.candidate, asyncio.get_running_loop().time())
                    return
                # Recheck every local fact after source proof. No await separates
                # this check, the deadline decision, and the controller claim.
                context = current()
                if context is None or row.status not in ("pending", "running", "accepted"):
                    return
                now = classified_at if classified_at is not None else timezone.now()
                reason = "timeout" if now >= row.expires_at else fallback_reason
                accepted = reason is not None or row.status == "accepted" or (
                    classification is not None and classification.verdict == "YES")
                if accepted:
                    snapshot = agent._completion_claim_ending(context, reason=reason or "model")
                    agent._completion_ending_results[context.id] = EndingResolution(
                        "accepted", reason or "model", classification if reason is None else None, effective_route, now)
                    await self._persist_completion_admitted(agent, snapshot,
                        state=AgentState.USER_TURN if agent.completion_controller.snapshot() == snapshot else agent.state)
                elif classification is not None:
                    agent._completion_ending_rejected(context)
                    await asyncio.to_thread(resolve_decision, decision_id=decision_id, classification=classification,
                        effective_route=effective_route, now=now)
            try:
                if classification is not None and classification.verdict == "NO":
                    # A claimed classifier request already binds its source.
                    # NO publishes no text. Queue its guarded resolution now,
                    # before an independent deadline can accept a timeout.
                    await run_under_db_write_lock(admitted)
                else:
                    await self._completion_write(agent, admitted)
            finally:
                if snapshot is not None:
                    agent._completion_schedule_retry()
        if snapshot is None:
            agent._completion_refresh()
            return False
        return await self._retry_completion(agent, snapshot)

    def _ending_source_current_admitted(self, agent, context):
        from twicc.core.services.timeline_messages import _ensure_decision_source, _resolve_groups
        from twicc.core.models import TimelineDecision, Session
        from twicc.agent.completion_types import NativeMessageRef

        self._admit_ending_admitted(agent, context)
        row = TimelineDecision.objects.get(pk=context.id)
        # A matching nullable scope is not proof of native identity.
        if row.storage_incarnation is None or row.history_epoch is None:
            session = Session.objects.filter(pk=agent.session_id, provider=row.provider).first()
            refs = [NativeMessageRef(**ref) for ref in row.payload.get("message_refs", [])]
            groups = _resolve_groups(session, refs, floor=row.payload["source_floor"],
                ceiling=row.payload.get("source_ceiling")) if session is not None and refs else []
            if not any(ref in refs for group in groups for _, _, aliases in group for ref in aliases):
                return None
        return row if _ensure_decision_source(row) else None

    async def _end_completion(self, agent: BaseAgent, snapshot: CompletionSnapshot) -> bool:
        # Candidate-only interruption claims synchronously before it can wait
        # behind an older publication. Keep that closure out of the fact drain.
        agent._completion_pending_publications[snapshot.turn_id] = snapshot
        return await self._commit_completion(
            agent, lambda: snapshot if agent.completion_controller.snapshot() == snapshot else None,
        )

    async def _retry_completion(self, agent: BaseAgent, snapshot: CompletionSnapshot) -> bool:
        committed = await self._commit_completion(
            agent, lambda: agent._completion_pending_publications.get(snapshot.turn_id),
        )
        self._resume_unadmitted_ending(agent)
        return committed

    def _release_completion_publication(self, agent: BaseAgent, turn_id: str) -> EndingResolution | None:
        """Release all local publication ownership after its admitted effects settle."""
        agent._completion_pending_publications.pop(turn_id, None)
        agent._completion_published_ids.discard(turn_id)
        agent._completion_pending_snapshots.pop(turn_id, None)
        ending = agent._completion_endings.pop(turn_id, None)
        return agent._completion_ending_results.pop(ending.id, None) if ending is not None else None

    async def _commit_completion(
        self, agent: BaseAgent, decide: Callable[[], CompletionSnapshot | None],
    ) -> bool:
        snapshot = None
        async with agent._completion_publication_lock:
            publication_task = asyncio.current_task()
            agent._completion_publication_task = publication_task

            async def admitted():
                nonlocal snapshot
                if self._agents.get(agent.session_id) is not agent or agent._stop_requested:
                    return False
                snapshot = decide()
                if snapshot is None:
                    return False
                agent._completion_pending_publications[snapshot.turn_id] = snapshot
                if agent._completion_timer_candidate is not None:
                    # Once claimed, root ingress must not cancel the task that
                    # owns the admitted transaction. It can retry after failure.
                    agent._completion_retry_deadline = asyncio.get_running_loop().time()
                # Direct exceptional completion of a later interval cannot
                # overtake an older retained claim after another rejected retry.
                for earlier in tuple(agent._completion_pending_publications.values()):
                    if earlier.ordinal >= snapshot.ordinal:
                        continue
                    if not await self._persist_completion_admitted(agent, earlier, state=AgentState.ASSISTANT_TURN):
                        return False
                    self._release_completion_publication(agent, earlier.turn_id)
                state = (AgentState.USER_TURN if agent.completion_controller.snapshot() == snapshot
                         else agent.state)
                return await self._persist_completion_admitted(agent, snapshot, state=state)

            try:
                committed = await admitted() if agent.ephemeral else await self._completion_write(agent, admitted)
            except asyncio.CancelledError:
                # The writer has drained, but its result can be hidden by outer
                # cancellation. Retain the claim and reconcile it idempotently.
                if agent._completion_timer_task is publication_task:
                    agent._completion_timer_task = None
                    agent._completion_timer_candidate = None
                    agent._completion_retry_deadline = None
                agent._completion_schedule_retry()
                raise
            except SessionNotIndexedYet as deferred:
                # The claim stays owned: the retry below admits it once the row exists.
                self._session_row_missing(agent, deferred.turn_id)
                committed = False
            except Exception:
                logger.exception("Error confirming logical completion for %s", agent.session_id)
                committed = False
            finally:
                if agent._completion_publication_task is publication_task:
                    agent._completion_publication_task = None
            if not committed:
                agent._completion_schedule_retry()
                return False
            self._session_row_found(agent, snapshot.turn_id)
            result = self._release_completion_publication(agent, snapshot.turn_id)
            if result is not None and result.status == "invalidated":
                if agent.completion_controller.snapshot() == snapshot:
                    agent._completion_last_queued = snapshot
                agent._completion_refresh()
                return False
            if agent.completion_controller.snapshot() != snapshot:
                agent._completion_refresh()
                return False
            if not self._completion_process_is_current(agent, snapshot):
                return False
            agent._completion_last_queued = snapshot
            agent._completion_committed_snapshot = snapshot
            agent._set_state(AgentState.USER_TURN)
            # A lifecycle hook can await nested DEAD. It must not cancel the
            # timer task that is currently waiting for that hook to drain.
            if agent._completion_timer_task is asyncio.current_task():
                agent._completion_timer_task = None
                agent._completion_timer_candidate = None
                agent._completion_retry_deadline = None
        await agent._notify_state_change()
        agent._completion_refresh()
        return True

    async def _on_state_change(self, agent: BaseAgent) -> None:
        """Default skeleton: persist ProcessRun state → broadcast → DB lifecycle → registry cleanup.

        Subclasses typically override this to insert provider-specific work
        before/after broadcast (titles, settings hot-reload, ...) while still
        delegating the generic bits to the helpers below.

        The ProcessRun transition is persisted **before** the broadcast: clients
        that consult the DB right after receiving a state-change message
        observe a row already in the new state. On ``DEAD``, the row is
        either UPDATEd (when the provider helper says to keep it — Claude
        Code with crons attached) or DELETEd (default for every other case);
        ``agent.process_run`` is cleared on delete so override post-DEAD
        logic can detect "row was kept" via ``agent.process_run is not None``.

        On ``ASSISTANT_TURN``, :meth:`_flush_pending_title` runs to push any
        title the CLI / WS stored for a draft session into the DB and the
        provider's own store. Provider-agnostic — both Claude Code and Codex
        share the same draft-title bridge (:mod:`twicc.pending_titles`).
        """
        from .session_move_gate import state_changed

        state_changed(agent.session_id)
        info = agent.get_info()
        final_title_run = None
        if (info.state == AgentState.DEAD and not getattr(agent, "ephemeral", False)
                and agent.kill_reason in {"manual", "force", "archived"}):
            from twicc.title_ownership import authorize_final_title_check

            # Reserve before the first await. A newer registration revokes it.
            final_title_run = authorize_final_title_check(self, agent)
        if info.state == AgentState.DEAD and getattr(agent, "agent_created", False):
            # Before any early return below: a dead agent-created run always records its end.
            self._record_agent_created_result(agent, AgentState.DEAD)
        guard = self._completion_lifecycle_guard(agent)
        async with agent._completion_publication_lock:
            if not self._completion_lifecycle_is_current(agent, guard):
                return
            already_committed = (
                agent._completion_enabled and info.state == AgentState.USER_TURN
                and agent._completion_committed_snapshot == agent.completion_controller.snapshot()
            )
            if not getattr(agent, "ephemeral", False) and not already_committed:
                await self._persist_process_run_transition(agent, info.state)
            if not self._completion_lifecycle_is_current(agent, guard):
                return
            await self._broadcast_info(info)
        if not self._completion_lifecycle_is_current(agent, guard):
            return
        # The broadcast carried this snapshot. If the work changed while the
        # persist was awaited (a refresh may even have published the newer
        # value, which the broadcast just overwrote on the front), publish
        # the current one again.
        agent.note_background_work_published(info.background_work_in_progress)
        if agent.background_work_snapshot() != info.background_work_in_progress:
            agent._schedule_background_work_refresh()
        if info.state == AgentState.DEAD:
            # Cancel any background pending-title work, if any: once the
            # agent is gone there's nothing left to converge on the provider
            # side; ``Session.title`` already holds the value (or never will
            # if the flush never succeeded — in which case the title was
            # already lost regardless of the verify).
            self._cancel_pending_title_retry(agent.session_id)
            self._cancel_pending_title_verify(agent.session_id)
            if not getattr(agent, "ephemeral", False):
                await self._update_session_stopped_at(agent)
            if not self._completion_lifecycle_is_current(agent, guard):
                return
            self._cleanup_dead(agent)
            if final_title_run is not None:
                from twicc.title_auto_task import request_title_check
                from twicc.title_ownership import release_final_title_check, title_run_is_current

                if title_run_is_current(final_title_run):
                    request_title_check(agent.session_id, closing=True, run=final_title_run)
                else:
                    release_final_title_check(final_title_run)
        elif info.state == AgentState.ASSISTANT_TURN:
            # Wake the paused usage sync loops: an agent starting real work may
            # want fresh quota data (e.g. an orchestrator checking usage) even
            # with no human present. No-op when the loops aren't paused.
            from twicc.usage_task import note_activity
            note_activity()
            if not getattr(agent, "ephemeral", False):
                await self._flush_pending_title(agent)
        if (getattr(agent, "ephemeral", False)
                and self._completion_lifecycle_is_current(agent, guard)):
            await self._complete_ephemeral(agent, info.state)

    @staticmethod
    def _ephemeral_end_status(agent: BaseAgent, state: AgentState) -> tuple[str, str, str | None]:
        """Return ``(status, text, error)`` of an ephemeral run that ends in ``state``.

        ``USER_TURN``: ``stopped`` after a soft interrupt, else ``done``. ``DEAD``:
        ``stopped`` for a deliberate stop, else ``error``. The error message is
        set only for ``error``.
        """
        from .states import DELIBERATE_STOP_REASONS

        if state == AgentState.USER_TURN:
            status = "stopped" if agent.ephemeral_soft_interrupted else "done"
        else:
            status = "stopped" if agent.kill_reason in DELIBERATE_STOP_REASONS else "error"
        error = (agent.error or agent.kill_reason) if status == "error" else None
        return status, agent.ephemeral_final_text or "", error

    @staticmethod
    def _record_agent_created_result(agent: BaseAgent, state: AgentState) -> None:
        """Keep the end of an agent-created run, once (the first call wins). Never awaits.

        Called by the DEAD state change, by :meth:`_complete_ephemeral` and by
        :meth:`_ephemeral_agent_gone` (the start-failure sites). A backend stop
        loses the result (spec §4.4).
        """
        if agent.ephemeral_result_emitted:
            return
        agent.ephemeral_result_emitted = True
        if state == AgentState.DEAD and agent.kill_reason == "shutdown":
            ephemeral_results.forget(agent.ephemeral_draft_id)
        else:
            ephemeral_results.record(agent.ephemeral_draft_id, *BaseAgentManager._ephemeral_end_status(agent, state))

    async def _complete_ephemeral(self, agent: BaseAgent, state: AgentState) -> None:
        if agent.ephemeral_result_emitted or state not in (AgentState.USER_TURN, AgentState.DEAD):
            return
        if getattr(agent, "agent_created", False):
            # No frame: the interface does not show the run. The result waits in memory.
            self._record_agent_created_result(agent, state)
            if state == AgentState.USER_TURN:
                self._spawn_ephemeral_done_kill(agent)
            return
        if state == AgentState.DEAD and agent.kill_reason == "shutdown":
            return
        from datetime import datetime, UTC
        from channels.layers import get_channel_layer

        agent.ephemeral_result_emitted = True
        status, text, error = self._ephemeral_end_status(agent, state)
        duration_ms = agent.ephemeral_usage.get("duration_ms")
        if duration_ms is None:
            duration_ms = round((time.monotonic() - agent.ephemeral_started_monotonic) * 1000)
        frame = {
            "type": "ephemeral_result", "session_id": agent.session_id,
            "project_id": agent.project_id, "provider": agent.provider.value,
            "status": status, "text": text,
            "error": error,
            "cost_usd": agent.ephemeral_usage.get("cost_usd"),
            "duration_ms": duration_ms,
            "finished_at": datetime.now(UTC).isoformat(),
        }
        if status == "error" and getattr(agent, "error_ui_message", None) is not None:
            frame["error_ui_message"] = agent.error_ui_message
        try:
            layer = get_channel_layer()
            if layer is not None:
                await layer.group_send("updates", {"type": "broadcast", "data": frame})
        finally:
            if state == AgentState.USER_TURN:
                self._spawn_ephemeral_done_kill(agent)

    def _spawn_ephemeral_done_kill(self, agent: BaseAgent) -> None:
        """Stop an ephemeral run whose single turn ended: it accepts no other message."""
        task = agent._spawn(self.kill_agent(agent.session_id, reason="ephemeral-done"))
        self._ephemeral_cleanup_tasks.add(task)
        task.add_done_callback(self._ephemeral_cleanup_done)

    def _ephemeral_cleanup_done(self, task: asyncio.Task) -> None:
        self._ephemeral_cleanup_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Ephemeral agent cleanup failed (%s)", type(task.exception()).__name__)

    async def _flush_pending_title(self, agent: BaseAgent) -> None:
        """Persist any pending session title once the agent reaches ASSISTANT_TURN.

        Draft sessions (CLI ``--title`` or WS ``send_message`` with a custom
        title) stash the chosen title in :mod:`twicc.pending_titles` because
        the provider's backing store does not exist yet at draft time. The
        first ``ASSISTANT_TURN`` is the contractual moment to drain it: the
        agent has signalled first activity, the WS clients have already seen
        ``serialize_session`` resolve the pending title for the frontend, and
        we now want the title to live in two stores at rest.

        The actual two-step flush is :meth:`_try_flush_pending_title` — see
        its docstring for what each step does and why both can fail. This
        method only orchestrates: inline attempt, then a background retry
        loop on failure, then a one-shot post-success verify task.

        Idempotency: if a background retry is already in flight for this
        session, the method is a no-op (the running loop owns the pop).
        """
        from twicc.pending_titles import get_pending_title

        pending = get_pending_title(agent.session_id)
        if not pending:
            return

        session_id = agent.session_id

        # A background loop is already converging both stores — don't fire
        # a parallel attempt.
        if session_id in self._pending_title_retry_tasks:
            return

        if await self._try_flush_pending_title(agent, pending):
            await self._on_flush_success(agent, pending)
            return

        # Inline attempt failed — schedule background retry.
        task = agent._spawn(
            self._retry_flush_pending_title(agent, pending),
            name=f"pending-title-retry-{session_id}",
        )
        self._pending_title_retry_tasks[session_id] = task

    async def _try_flush_pending_title(self, agent: BaseAgent, pending: str) -> bool:
        """Accept a pending title once its session row exists.

        Claude accepts a transactional decision and queues provider publication.
        Publication failures never reaccept an old draft string. Codex retains
        its two-step DB/provider retry and delayed verification behavior.
        """
        from twicc.core.models import Session
        from twicc.core.services.session_timeline import record_title_change
        from twicc.providers.helpers import get_provider_helpers

        session_id = agent.session_id
        if agent.provider == "claude_code":
            from twicc.core.services.session_titles import accept_title_locked, with_title_boundary
            from twicc.pending_titles import get_pending_title, get_pending_title_origin, pop_pending_title
            from twicc.providers.claude_code.title_publication import get_title_coordinator
            from twicc.request_origin import DEFAULT_ORIGIN

            # Claude retries publication by decision identity. Never reaccept
            # an obsolete draft string after any newer accepted decision.
            if get_pending_title(session_id) != pending:
                return True
            existing = get_title_coordinator().current_decision(session_id)
            row = await Session.objects.filter(pk=session_id).afirst()
            if row is None:
                return False
            if ((existing is not None and existing.title != pending)
                    or (existing is None and row.title_origin == "user")):
                pop_pending_title(session_id)
                return True
            origin = get_pending_title_origin(session_id) or DEFAULT_ORIGIN
            async def accept_pending():
                if get_pending_title(session_id) != pending:
                    return
                await accept_title_locked(session_id, pending, source="user", origin=origin)
            await with_title_boundary(session_id, lambda: run_under_db_write_lock(accept_pending))
            await self._broadcast_session_updated(session_id)
            return True
        # A deferred writer never reads the carrier: it runs inside the state-change funnel (system
        # marker) or in a retry task with a stale context. Use the origin captured when the title was
        # stored, else the explicit default (design 2026-10-14, section 6.5).
        from twicc.pending_titles import get_pending_title_origin
        from twicc.request_origin import DEFAULT_ORIGIN

        origin = get_pending_title_origin(session_id) or DEFAULT_ORIGIN

        try:
            async def _persist_session_title() -> int:
                old_title, old_origin = await sync_to_async(
                    lambda: Session.objects.filter(id=session_id).values_list("title", "title_origin").first()
                    or (None, None)
                )()
                updated = await sync_to_async(
                    Session.objects.filter(id=session_id).update
                )(title=pending, title_origin="user")
                # Retries of a failed provider rename re-run this update: only a real change is an event.
                if updated and old_title != pending:
                    await asyncio.to_thread(
                        record_title_change, session_id, pending, source="user", old=old_title, old_origin=old_origin,
                        origin=origin,
                    )
                return updated
            rows_updated = await run_under_db_write_lock(_persist_session_title)
        except Exception as e:
            logger.warning(
                "Pending title flush — DB update raised for session %s: %s",
                session_id, e,
            )
            return False

        if rows_updated == 0:
            logger.debug(
                "Pending title flush — DB UPDATE matched 0 rows for session %s "
                "(row not yet created — retrying)",
                session_id,
            )
            return False

        # Publish the persisted choice even if provider writeback needs a retry.
        await self._broadcast_session_updated(session_id)

        try:
            helpers = get_provider_helpers(agent.provider)
            await helpers.rename_session(session_id, pending)
        except Exception as e:
            logger.warning(
                "Pending title flush — provider rename_session failed for session %s: %s",
                session_id, e,
            )
            return False

        return True

    async def _on_flush_success(self, agent: BaseAgent, pending: str) -> None:
        """Common post-success hook: pop the pending entry and schedule a verify task.

        Pops the in-memory pending bridge so subsequent ``serialize_session``
        calls fall through to the DB row (now correct). Then schedules a
        delayed :meth:`_verify_pending_title_after_delay` task to guard
        against silent background overwrites — useful for providers whose
        process can re-flush its own row after our explicit set (Codex).
        Claude returns after the pop because its decision worker owns provider
        confirmation. Codex retains the delayed verification task.
        """
        from twicc.pending_titles import pop_pending_title

        session_id = agent.session_id
        pop_pending_title(session_id)
        if agent.provider == "claude_code":
            return

        # Replace any in-flight verify task so the new delay window starts
        # from this success (in particular when a retry succeeded after an
        # earlier inline-success verify was scheduled).
        self._cancel_pending_title_verify(session_id)
        task = agent._spawn(
            self._verify_pending_title_after_delay(agent.provider, session_id, pending),
            name=f"pending-title-verify-{session_id}",
        )
        self._pending_title_verify_tasks[session_id] = task

    async def _retry_flush_pending_title(self, agent: BaseAgent, pending: str) -> None:
        """Background retry of :meth:`_try_flush_pending_title` with backoff.

        Sleeps ``backoff`` seconds, attempts the full flush, repeats on
        failure with ``backoff = min(backoff * 2, 30)``. Calls
        :meth:`_on_flush_success` on success and exits. On cancellation
        (DEAD / shutdown), exits without popping — by then the agent is
        gone and there is nothing left to converge to.

        Retry attempts are logged at DEBUG to avoid spamming a long-running
        loop; success is logged at INFO so it shows up in normal logs.

        Self-clean-up: removes itself from ``_pending_title_retry_tasks`` on
        every exit path via a ``finally``. The :meth:`_cancel_pending_title_retry`
        helper also pops eagerly so the dict never references a cancelled task.
        """
        with provider_log_context(self.provider):
            backoff = 1.0
            max_backoff = 30.0
            # The inline attempt in _flush_pending_title was attempt #1.
            attempt = 1

            try:
                while True:
                    await asyncio.sleep(backoff)
                    attempt += 1
                    if await self._try_flush_pending_title(agent, pending):
                        await self._on_flush_success(agent, pending)
                        logger.info(
                            "Pending title flush retry succeeded for session %s on attempt %d",
                            agent.session_id, attempt,
                        )
                        return
                    backoff = min(backoff * 2, max_backoff)
            finally:
                self._pending_title_retry_tasks.pop(agent.session_id, None)

    async def _verify_pending_title_after_delay(
        self, provider: Provider, session_id: str, expected_title: str,
    ) -> None:
        """Sleep, then verify the title is still the user's value on the provider side.

        One-shot, fire-and-forget. After the delay, delegates to
        :meth:`BaseProviderHelpers.verify_session_title`, which reads back
        and re-sets the title if a background overwrite has occurred.

        The delay (5 seconds) gives the provider's binary time to finish any
        flush of its own state that runs in parallel with our explicit
        rename — most notably Codex, whose app-server can re-flush the
        ``threads.title`` column from an in-memory value derived from
        ``first_user_message`` shortly after our ``thread/name/set``.
        """
        from twicc.providers.helpers import get_provider_helpers

        with provider_log_context(self.provider):
            delay = 5.0
            try:
                await asyncio.sleep(delay)
                helpers = get_provider_helpers(provider)
                await helpers.verify_session_title(session_id, expected_title)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(
                    "Pending title verify failed for session %s: %s",
                    session_id, e,
                )
            finally:
                self._pending_title_verify_tasks.pop(session_id, None)

    def _cancel_pending_title_retry(self, session_id: str) -> None:
        """Cancel a single session's background pending-title retry, if any."""
        task = self._pending_title_retry_tasks.pop(session_id, None)
        if task is not None and not task.done():
            task.cancel()

    def _cancel_all_pending_title_retries(self) -> None:
        """Cancel every running pending-title retry. Used on manager shutdown."""
        if not self._pending_title_retry_tasks:
            return
        logger.info(
            "Cancelling %d pending-title retry task(s)",
            len(self._pending_title_retry_tasks),
        )
        for session_id in list(self._pending_title_retry_tasks):
            self._cancel_pending_title_retry(session_id)

    def _cancel_pending_title_verify(self, session_id: str) -> None:
        """Cancel a single session's delayed pending-title verify, if any."""
        task = self._pending_title_verify_tasks.pop(session_id, None)
        if task is not None and not task.done():
            task.cancel()

    def _cancel_all_pending_title_verifies(self) -> None:
        """Cancel every running pending-title verify. Used on manager shutdown."""
        if not self._pending_title_verify_tasks:
            return
        logger.info(
            "Cancelling %d pending-title verify task(s)",
            len(self._pending_title_verify_tasks),
        )
        for session_id in list(self._pending_title_verify_tasks):
            self._cancel_pending_title_verify(session_id)

    async def _broadcast_info(self, info: AgentInfo) -> None:
        """Push an ``AgentInfo`` snapshot through the broadcast callback."""
        if self._broadcast_callback is None:
            return
        try:
            await self._broadcast_callback(info)
        except Exception as e:
            logger.error("Error broadcasting state change: %s", type(e).__name__ if info.extra and info.extra.get("ephemeral") else e)

    async def _persist_background_work(
        self, agent: BaseAgent, snapshot: dict | None,
    ) -> None:
        """Mirror a background-work change onto the agent's ProcessRun row.

        The agent's refresh path (:meth:`BaseAgent._publish_background_work`)
        calls this between state transitions — a shell ending in ``USER_TURN``
        changes nothing else. Only ``background_work_in_progress`` is written:
        a full :meth:`_persist_process_run_transition` would bump
        ``last_state_change_at`` for a state that did not change. The value
        written is the agent's snapshot read once the lock is held, not
        ``snapshot``: writes queue behind the lock, and a queued older value
        must not land after a newer one. No-op without a row (ephemeral run,
        or a DEAD row already deleted).
        """
        if agent.process_run is None or getattr(agent, "ephemeral", False):
            return

        from twicc.agent.timeline_hooks import record_process_changes, snapshot_of
        from twicc.core.models import ProcessRun
        from twicc.logging_context import provider_log_context

        pr_pk = agent.process_run.pk

        async def _persist() -> None:
            current = agent.background_work_snapshot()
            prev = snapshot_of(agent.process_run) if agent.process_run is not None else None
            await asyncio.to_thread(
                lambda: ProcessRun.objects.filter(pk=pr_pk).update(
                    background_work_in_progress=current,
                )
            )
            if agent.process_run is not None:
                if prev is not None:
                    await asyncio.to_thread(
                        lambda: record_process_changes(
                            agent, prev, new_state=prev.state, new_awaiting=prev.awaiting, new_work=current,
                        )
                    )
                agent.process_run.background_work_in_progress = current

        with provider_log_context(agent.provider):
            try:
                await run_under_db_write_lock(_persist)
            except Exception as e:
                logger.error(
                    "Error persisting background work on process run %s for session %s: %s",
                    pr_pk, agent.session_id, e,
                )
            await self._after_background_work_change(agent)

    async def _after_background_work_change(self, agent: BaseAgent) -> None:
        """Hook run after a background-work change was persisted between transitions.

        Default: nothing. Claude Code applies the startup settings a
        background shell held back once the last one ends.
        """
        return

    async def _persist_process_run_transition(
        self, agent: BaseAgent, state: AgentState,
    ) -> None:
        """Admit a ProcessRun write; completion reuses the admitted implementation."""
        if state == AgentState.DEAD and getattr(self, "_agents", {}).get(agent.session_id) in (agent, None):
            # On the loop, never in the admitted thread. A replacement agent keeps its own waits.
            self._forget_session_row_waits(agent.session_id)
        if agent.process_run is None:
            return
        write = (self._reconcile_dead_completion_admitted
                 if state == AgentState.DEAD and agent._completion_pending_publications
                 else self._persist_process_run_transition_admitted)
        message_refs = agent._timeline_process_refs(state) if hasattr(agent, "_timeline_process_refs") else None
        try:
            if write == self._reconcile_dead_completion_admitted:
                await run_under_db_write_lock(lambda: asyncio.to_thread(write, agent, state))
            else:
                await run_under_db_write_lock(lambda: asyncio.to_thread(write, agent, state, message_refs=message_refs))
        except Exception:
            logger.exception("Error persisting process state %s for %s", state.value, agent.session_id)

    def _reconcile_dead_completion_admitted(self, agent: BaseAgent, state: AgentState) -> None:
        """Keep valid claimed outcomes and interrupted later work before deleting the run."""
        from twicc.core.models import Session

        pending = tuple(agent._completion_pending_publications.values())
        latest = agent.completion_controller.snapshot()
        # A claim deferred for a missing Session row closes its turn without its decision: no
        # retry runs once the agent is dead.
        admit_ending = Session.objects.filter(pk=agent.session_id).exists()
        if not admit_ending:
            logger.debug("Dead agent %s closes its claimed turns before its Session row", agent.session_id)
        with self._completion_transaction(agent):
            for snapshot in pending:
                next_state = (AgentState.ASSISTANT_TURN if latest.ordinal > snapshot.ordinal
                              else AgentState.USER_TURN)
                self._store_completion_snapshot_admitted(agent, snapshot, state=next_state,
                                                         admit_ending=admit_ending)
            if latest.ordinal and latest.outcome is not None and latest not in pending:
                self._store_completion_snapshot_admitted(agent, latest, admit_ending=admit_ending)
            self._persist_process_run_transition_admitted(
                agent, state, message_refs=agent._timeline_refs_for_turn(latest),
            )
        for snapshot in (*pending, latest):
            self._release_completion_publication(agent, snapshot.turn_id)
        agent._completion_last_queued = latest

    def _persist_process_run_transition_admitted(
        self, agent: BaseAgent, state: AgentState, *, message_refs: list | None = None,
    ) -> None:
        """Write on the admitted worker thread, including the existing timeline hook.

        This implementation never reacquires writer admission. A caller can wrap
        it and the logical journal snapshot in one transaction.
        """
        if agent.process_run is None:
            return
        from django.utils import timezone

        from twicc.agent.timeline_hooks import record_process_changes, record_process_ended, snapshot_of
        from twicc.core.models import ProcessRun
        from twicc.providers.helpers import get_provider_helpers

        with provider_log_context(agent.provider):
            process_run = agent.process_run
            previous = snapshot_of(process_run)
            now = timezone.now()
            awaiting = state != AgentState.DEAD and bool(agent.pending_requests)
            work = None if state == AgentState.DEAD else agent.background_work_snapshot()
            if state == AgentState.DEAD:
                record_process_ended(agent, previous, message_refs=message_refs)
                if not get_provider_helpers(agent.provider).should_keep_dead_process_run(process_run, agent=agent):
                    process_run.delete()
                    agent.process_run = None
                    return
            ProcessRun.objects.filter(pk=process_run.pk).update(
                state=state.value, last_state_change_at=now, agent_pid=agent.get_pid(),
                awaiting_user_input=awaiting, background_work_in_progress=work,
            )
            if state != AgentState.DEAD and previous is not None:
                record_process_changes(agent, previous, new_state=state.value, new_awaiting=awaiting, new_work=work,
                                       message_refs=message_refs)
            process_run.state = state.value
            process_run.last_state_change_at = now
            process_run.agent_pid = agent.get_pid()
            process_run.awaiting_user_input = awaiting
            process_run.background_work_in_progress = work

    async def _update_session_stopped_at(self, agent: BaseAgent) -> None:
        """Update ``Session.last_stopped_at`` and broadcast ``session_updated``."""
        from django.utils import timezone

        from twicc.core.models import Session
        from twicc.core.content_storage.lifecycle import update_lifecycle

        try:
            now = timezone.now()

            async def _persist_stopped() -> None:
                await asyncio.to_thread(
                    lambda: update_lifecycle(Session.objects.filter(id=agent.session_id),
                        last_stopped_at=now, last_updated_at=now,
                    )
                )

            await run_under_db_write_lock(_persist_stopped, content_activity=True)
            await self._broadcast_session_updated(agent.session_id)
        except Exception as e:
            logger.error(
                "Error updating last_stopped_at for session %s: %s",
                agent.session_id, e,
            )

    def _cleanup_dead(self, agent: BaseAgent) -> None:
        """Remove a dead agent from the registry (identity-checked)."""
        if (
            agent.session_id in self._agents
            and self._agents[agent.session_id] is agent
        ):
            logger.debug(
                "Cleaning up dead agent for session %s", agent.session_id,
            )
            del self._agents[agent.session_id]
            self._forget_session_row_waits(agent.session_id)
            ephemeral_runs.agent_ended(agent.session_id)
            self._ephemeral_agent_gone(agent)

    @staticmethod
    def _ephemeral_agent_gone(agent: BaseAgent) -> None:
        """Schedule the run end of an ephemeral agent that left the registry.

        Never awaits: safe under the manager lock and inside the DEAD callback.
        The folder decision runs in its own task. A run that owns no temporary
        folder costs a dict read. During a backend stop (a ``shutdown`` kill
        reason, or a stop requested before the reason is set), the folder is
        only marked ended: :func:`schedule_run_ended` starts no decision.
        """
        if not getattr(agent, "ephemeral", False):
            return
        if getattr(agent, "agent_created", False):
            # A start failure removes the agent with no DEAD state change: record its end here.
            BaseAgentManager._record_agent_created_result(agent, AgentState.DEAD)
        from twicc.core.services import temporary_folder_cleanup

        temporary_folder_cleanup.schedule_run_ended(
            agent.ephemeral_draft_id, shutdown=agent.kill_reason == "shutdown",
        )

    async def _broadcast_session_updated(self, session_id: str) -> None:
        """Push a ``session_updated`` message via WebSocket.

        No-op when the ``Session`` row does not exist yet. That's the
        expected state for brand-new sessions between ``_register_and_start``
        and the moment the watcher inserts the row from the first JSONL
        line — the watcher then broadcasts its own ``session_updated`` so
        nothing is lost. Resume / DEAD call sites observe an existing
        row and broadcast normally.
        """
        from channels.layers import get_channel_layer

        from twicc.core.models import Session
        from twicc.core.serializers import serialize_session

        try:
            session = await asyncio.to_thread(
                lambda: Session.objects.filter(id=session_id).first()
            )
            if session is None:
                return
            if session.hidden:
                return
            channel_layer = get_channel_layer()
            await channel_layer.group_send(
                "updates",
                {
                    "type": "broadcast",
                    "data": {
                        "type": "session_updated",
                        "session": serialize_session(session),
                    },
                },
            )
        except Exception as e:
            logger.error(
                "Error broadcasting session_updated for %s: %s", session_id, e,
            )

    async def notify_session_bound(
        self, draft_session_id: str, session_id: str,
    ) -> None:
        """Broadcast the canonical session id bound to a local draft.

        The frontend mints a ``draft_session_id`` (UUID) when the user starts a
        new conversation and uses it locally — store key, URL, IndexedDB draft.
        Providers that accept a client-supplied id (Claude Code) reuse it as
        the canonical id; providers that mint their own (Codex) return a
        different id. This broadcast tells the frontend which canonical id is
        now bound to the draft so it can reconcile its local state: redirect
        ``/sessions/{draft_session_id}`` to ``/sessions/{session_id}`` if the
        user is still on the draft, or just discard the local draft otherwise.

        Called once per new session, as early as the provider can confirm the
        canonical id. Not called on resume (the frontend already knows the id).
        When ``draft_session_id == session_id`` the frontend treats it as a
        no-op (the existing ``session_updated`` path upgrades the draft in
        place).
        """
        from channels.layers import get_channel_layer

        with provider_log_context(self.provider):
            channel_layer = get_channel_layer()
            try:
                await channel_layer.group_send(
                    "updates",
                    {
                        "type": "broadcast",
                        "data": {
                            "type": "session_bound",
                            "draft_session_id": draft_session_id,
                            "session_id": session_id,
                        },
                    },
                )
            except Exception as e:
                logger.error(
                    "Error broadcasting session_bound for draft=%s, session=%s: %s",
                    draft_session_id, session_id, e,
                )

    # ------------------------------------------------------------------
    # Timeout monitor
    # ------------------------------------------------------------------

    def _ensure_timeout_monitor_running(self) -> None:
        """Start the timeout monitor (and provider-extra monitors) if idle."""
        if self._timeout_monitor_task is not None and not self._timeout_monitor_task.done():
            return
        self._stop_event = asyncio.Event()
        # Its own lane: started lazily by the first starter, it must not run on that caller's lane.
        self._timeout_monitor_task = thread_lane_task(
            "agent-timeout-monitor",
            self._run_timeout_monitor(),
            task_name="agent-timeout-monitor",
        )
        _managers_with_monitors.add(self)
        logger.debug("Started agent timeout monitor")

        self._start_extra_monitors()

    async def _run_timeout_monitor(self) -> None:
        """Periodically check every active agent against its timeout policy.

        Wrapped in :func:`provider_log_context` so every log emitted by the
        monitor (and by the kill paths it triggers via
        :meth:`check_and_stop_timed_out_agents`) carries the provider tag —
        the task may be created from a caller whose context already taps it,
        but the wrap makes the attribution self-contained regardless.
        """
        with provider_log_context(self.provider):
            logger.info("Agent timeout monitor started")
            while self._stop_event is not None and not self._stop_event.is_set():
                try:
                    killed = await self.check_and_stop_timed_out_agents()
                    if killed:
                        logger.info(
                            "Auto-stopped %d timed out agent(s): %s",
                            len(killed), ", ".join(killed),
                        )
                except Exception as e:
                    logger.error(
                        "Error in agent timeout monitor: %s", e, exc_info=True,
                    )
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(),
                        timeout=self.TIMEOUT_MONITOR_INTERVAL,
                    )
                except TimeoutError:
                    pass
            logger.info("Agent timeout monitor stopped")

    async def check_and_stop_timed_out_agents(self) -> list[str]:
        """Kill every agent whose ``_check_agent_timeout`` returns a decision."""
        current_time = time.time()
        killed: list[str] = []

        # Snapshot to avoid mutation during iteration (kill_agent acquires the lock).
        for session_id, agent in list(self._agents.items()):
            decision = await self._check_agent_timeout(agent, current_time)
            if decision is None:
                try:
                    await self._shell_notice_step(agent)
                except Exception:
                    logger.warning(
                        "Background shell notice step failed for session %s",
                        session_id, exc_info=True,
                    )
                continue
            reason, elapsed, timeout = decision

            logger.info(
                "Auto-stopping agent %s: state=%s, elapsed=%.1fs, timeout=%ds",
                session_id, agent.state.value, elapsed, timeout,
            )
            if await self.kill_agent(session_id, reason=reason):
                killed.append(session_id)

        return killed

    def _send_gate(self, session_id: str) -> contextlib.AbstractAsyncContextManager:
        """Per-session gate taken before ``self._lock`` by a send (spec §7 step 1).

        A no-op by default; the Codex manager returns its migration gate, in
        the same order as ``send_to_session``.
        """
        return contextlib.nullcontext()

    async def _shell_notice_step(self, agent: BaseAgent) -> None:
        """One tick of the background shell notice for ``agent`` (spec §4)."""
        state = agent.shell_notice_state()
        if state is None:
            return
        now = time.time()
        if not state.idle:
            agent._shell_notice_idle_since = None
            return
        if agent._shell_notice_idle_since is None:
            agent._shell_notice_idle_since = now
        task = agent._shell_notice_task
        if task is not None and not task.done():
            return
        idle_since = agent._shell_notice_idle_since
        # Stage 1: the 5-minute notice. Stage 2: the 30-minute reminder, same rules.
        stages = (
            (False, SHELL_NOTICE_DELAY_SECONDS, agent._shell_notice_notified),
            (True, SHELL_NOTICE_REMINDER_DELAY_SECONDS, agent._shell_notice_notified_reminder),
        )
        candidates = {
            shell.key
            for _, delay, notified in stages
            for shell in state.shells
            if shell.key not in notified
            and earliest_delay_start(shell, idle_since) <= now - delay
        }
        if not candidates:
            return
        lookups = agent.shell_notice_lookups(candidates, now)
        if lookups:
            facts = await sync_to_async(resolve_shell_owners)(agent.session_id, lookups)
            agent.store_shell_resolutions(facts, now)
            state = agent.shell_notice_state()
            now = time.time()
            if state is None or not state.idle:
                return
        for reminder, delay, notified in stages:
            if not select_concerned_shells(
                state, idle_since=idle_since, notified=notified, now=now, delay=delay,
            ):
                continue
            agent._shell_notice_task = agent._spawn(
                self.send_shell_notice(agent, now, reminder=reminder),
                name=f"shell-notice-{agent.session_id}",
            )
            return

    async def send_shell_notice(self, agent: BaseAgent, now: float, *, reminder: bool = False) -> None:
        """Send the notice to ``agent`` if it still applies (spec §7).

        Never ``send_to_session``: no agent start, no settings, no steer.
        """
        from .session_move_gate import send_admission

        async with (
            send_admission(agent.session_id, origin="shell_notice"),
            self._send_gate(agent.session_id), self._lock,
        ):
            try:
                await self._send_shell_notice_locked(agent, now, reminder=reminder)
            except Exception:
                logger.warning("Background shell notice failed for session %s", agent.session_id, exc_info=True)

    async def _send_shell_notice_locked(self, agent: BaseAgent, now: float, *, reminder: bool = False) -> None:
        """Body of ``send_shell_notice``, run under the send gate and the lock."""
        if self._agents.get(agent.session_id) is not agent:
            return
        if time.time() - now > SHELL_NOTICE_STALE_SECONDS:
            return
        state = agent.shell_notice_state()
        idle_since = agent._shell_notice_idle_since
        if state is None or not state.idle or idle_since is None:
            return
        current = time.time()
        if reminder:
            notified, delay = agent._shell_notice_notified_reminder, SHELL_NOTICE_REMINDER_DELAY_SECONDS
        else:
            notified, delay = agent._shell_notice_notified, SHELL_NOTICE_DELAY_SECONDS
        shells = select_concerned_shells(
            state, idle_since=idle_since, notified=notified, now=current, delay=delay,
        )
        if not shells:
            return
        text = build_shell_notice(shells, now=current, reminder=reminder)
        keys = [shell.key for shell in shells]
        try:
            result = await agent.send(text, shell_notice=True)
        except Exception:
            logger.warning(
                "Background shell notice failed for session %s (%s)",
                agent.session_id, ", ".join(keys), exc_info=True,
            )
            return
        if result is False:
            logger.warning(
                "Background shell notice not delivered for session %s (%s)",
                agent.session_id, ", ".join(keys),
            )
            return
        if reminder:
            agent.mark_shells_noticed(keys, reminder=True)
        else:
            agent.mark_shells_noticed(keys)
        logger.info(
            "Background shell notice sent to session %s (%s)",
            agent.session_id, ", ".join(keys),
        )

    def _state_based_timeout(
        self, agent: BaseAgent, current_time: float,
    ) -> tuple[str, float, int] | None:
        """Shared per-state timeout policy reused by every provider.

        Returns ``(reason, elapsed_seconds, timeout_seconds)`` if ``agent``
        has exceeded the timeout for its current state, ``None`` otherwise.
        Providers call this from their own ``_check_agent_timeout`` after
        applying provider-specific skips (e.g. Claude Code's active cron
        checks). The ``pending_requests`` skip is built in here so every
        provider gets it for free. Reason strings are part of the wire
        contract with the frontend — see ``useWebSocket.js``
        ``kill_reason`` toasts.

        Per-state policy:

        - ``STARTING``: ``PROCESS_TIMEOUT_STARTING`` (default 60s) — stuck startup.
        - ``USER_TURN``: ``PROCESS_TIMEOUT_USER_TURN`` (default 30min) — idle.
          Never while a background shell still runs: stopping the agent kills
          its process tree, shell included — whatever the
          agent left running on purpose. The countdown restarts from the last
          activity once the last shell ends.
        - ``ASSISTANT_TURN``: ``PROCESS_TIMEOUT_ASSISTANT_TURN`` (default 3h)
          of inactivity. There is deliberately NO cap on a turn's total
          duration: a turn that keeps producing SDK events is working, and
          nothing here can tell a legitimate long run (an orchestrator
          waiting on its children, a long review loop) from a runaway one.
          Only the user ends a working turn.
        """
        from django.conf import settings

        # Never time out an agent waiting on a user click. The countdown
        # resumes once the pending request resolves and last_activity is
        # touched again.
        if agent.pending_requests:
            return None

        if agent.state == AgentState.STARTING:
            timeout = getattr(settings, "PROCESS_TIMEOUT_STARTING", 60)
            elapsed = current_time - agent.state_changed_at
            if elapsed > timeout:
                return ("timeout_starting", elapsed, timeout)
            return None

        if agent.state == AgentState.USER_TURN:
            if agent.background_shell_count():
                return None
            timeout = getattr(settings, "PROCESS_TIMEOUT_USER_TURN", 30 * 60)
            elapsed = current_time - agent.last_activity
            if elapsed > timeout:
                return ("timeout_user_turn", elapsed, timeout)
            return None

        if agent.state == AgentState.ASSISTANT_TURN:
            inactivity_timeout = getattr(
                settings, "PROCESS_TIMEOUT_ASSISTANT_TURN", 3 * 60 * 60,
            )

            # Floor the baseline on ``last_pending_resolved_at`` so the time
            # the agent spent blocked on a user-facing pending request is
            # excluded from the budget: it restarts from the moment the agent
            # actually resumed work. The ``pending_requests`` skip above covers
            # the in-progress wait; this covers the moment right after
            # resolution, where ``last_activity`` still dates the SDK event
            # that raised the request — a request validated after a long
            # absence would otherwise be over budget on the very next monitor
            # tick, before the resumed agent emits anything.
            inactivity_elapsed = current_time - max(agent.last_activity, agent.last_pending_resolved_at)

            if inactivity_elapsed > inactivity_timeout:
                return ("timeout_assistant_turn", inactivity_elapsed, inactivity_timeout)
            return None

        return None

    # ------------------------------------------------------------------
    # Hooks — override in subclasses
    # ------------------------------------------------------------------

    async def _create_agent(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        *,
        resume: bool,
        settings: AgentSettings,
        ephemeral: bool = False,
        **kwargs: Any,
    ) -> BaseAgent:
        """Factory hook: build a provider-specific agent instance.

        For providers that accept a client-supplied id (Claude Code), build
        the agent with ``session_id`` as-is — that becomes the canonical id.
        For providers that mint their own id (Codex), ignore ``session_id``
        when ``resume`` is ``False`` and obtain the canonical id from the
        provider (e.g. via ``thread/start``) before constructing the agent.
        When ``resume`` is ``True``, ``session_id`` is the canonical id
        already known to the frontend in every case.

        The returned agent must carry the canonical id in ``agent.session_id``.

        Cleanup invariant: the returned agent must accept
        ``interrupt_or_kill`` immediately, even before ``start`` has been
        called. ``_start_agent`` calls it as the cleanup mechanism when the
        post-creation startup sequence (re-keying, broadcast, DB writes,
        ``agent.start``) raises — the agent owns external resources by then
        and nothing else will release them. Implementations that allocate
        resources inside ``__init__`` (or between ``__init__`` and the
        return statement) must also clean them up locally if the
        construction itself raises, since ``_start_agent`` only sees the
        agent once it has been returned.
        """
        raise NotImplementedError

    async def _check_agent_timeout(
        self, agent: BaseAgent, current_time: float,
    ) -> tuple[str, float, int] | None:
        """Decide whether ``agent`` has exceeded a state-specific timeout.

        Returns ``(reason, elapsed_seconds, timeout_seconds)`` if the agent
        should be killed, ``None`` otherwise. The default returns ``None`` —
        no timeouts are enforced unless the subclass opts in. Most providers
        will apply their own skips first and then delegate to
        ``_state_based_timeout`` for the shared per-state policy.
        """
        return None

    def _start_extra_monitors(self) -> None:
        """Override to launch extra background monitors."""
        return

    def _cancel_monitors_for_tests(self) -> None:
        """Cancel the monitors without awaiting them, for the ``lane_db`` teardown. Extended by providers."""
        self._cancel_task_for_tests(self._timeout_monitor_task)
        self._timeout_monitor_task = None

    @staticmethod
    def _cancel_task_for_tests(task: asyncio.Task | None) -> None:
        """Cancel ``task`` if it still runs; nothing when its loop is already closed."""
        if task is None or task.done():
            return
        with contextlib.suppress(RuntimeError):  # "Event loop is closed"
            task.cancel()

    async def _stop_extra_monitors(self) -> None:
        """Override to cancel extra background monitors."""
        return

    async def _pre_shutdown_extra(self) -> None:
        """Override to perform cleanup before agents are interrupted."""
        return
