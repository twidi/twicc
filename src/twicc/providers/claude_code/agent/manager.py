"""
Claude Code agent manager: tracks and manages all active Claude Code agents.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, ClassVar

from asgiref.sync import sync_to_async
from django.conf import settings

from twicc.agent import (
    DELIBERATE_STOP_REASONS,
    AgentInfo,
    AgentState,
    BaseAgent,
    BaseAgentManager,
    SendDeliveryError,
)
from twicc.agent import session_move_gate
from twicc.agent.send_lanes import send_lane
from twicc.agent.exceptions import AgentStartError, SessionUnavailableError
from twicc.agent.completion_types import CompletionInput, CompletionSnapshot
from twicc.core.enums import Provider
from twicc.blocking_waits import EXTERNAL_WAITS
from twicc.core.ui_messages import ui_message_text
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.request_origin import capture_origin, system_marker
from twicc.thread_lanes import thread_lane_task

from .agent import ClaudeCodeAgent

if TYPE_CHECKING:
    from datetime import datetime

    from twicc.core.services.attachments.types import AttachmentPlan
    from twicc.providers.claude_code.agent.hybrid.signals import HybridHookOutcome, HybridJsonlSignals
    from twicc.providers.helpers import AgentSettings

logger = logging.getLogger(__name__)


def read_hybrid_flag(session_id: str) -> bool:
    """Hybrid flag of a session: its row, else its pending entry (sync, any thread)."""
    from twicc.pending_session_attributes import read_creation_attributes

    found = read_creation_attributes(session_id, ("hybrid",))
    return bool(found.values["hybrid"]) if found is not None else False


# Deaths that must NOT trigger the runtime cron restart: every deliberate stop
# (a human asked for it — see :data:`DELIBERATE_STOP_REASONS`) plus ``shutdown``
# (TwiCC is going down; the boot-time restart takes over on the next start).
#
# Redundant with :meth:`ClaudeCodeHelpers.should_keep_dead_process_run`, which
# already drops the ProcessRun row for the deliberate reasons and so leaves
# ``agent.process_run`` at ``None`` here. Kept explicit anyway: the two rules
# answer the same question ("may this session come back?") and must stay
# aligned, whichever one is read first.
_NO_CRON_RESTART_REASONS = DELIBERATE_STOP_REASONS | {"shutdown"}


def _parked_content_kwargs(pending: dict) -> dict:
    """The ``content`` kwarg of a parked send, or nothing for the legacy shape.

    ``_pending_after_restart`` entries are either the legacy
    ``{text, images, documents}`` or that plus the committed composer
    ``content``, its ``refs`` and their ``on_delivered`` release; a legacy
    entry keeps its exact legacy call.
    """
    content = pending.get("content")
    kwargs = {"content": content} if content is not None else {}
    for key in ("completion_token", "completion_cursor", "move_delivery"):
        if pending.get(key) is not None:
            kwargs[key] = pending[key]
    return kwargs


def _parked_start_kwargs(pending: dict) -> dict:
    """The start kwargs of a parked send delivered by ``_start_agent``.

    Adds ``on_delivered`` when the entry has one: a hybrid agent calls it after
    its first paste succeeds; an SDK agent accepts it and never calls it (the
    manager releases once ``_start_agent`` returns, see
    ``_parked_release_after_start``).
    """
    kwargs = _parked_content_kwargs(pending)
    if pending.get("completion_origin") is not None:
        kwargs["completion_origin"] = pending["completion_origin"]
    on_delivered = pending.get("on_delivered")
    if on_delivered is not None:
        kwargs["on_delivered"] = on_delivered
    return kwargs


def _get_session_slug_sync(session_id: str) -> str | None:
    """Retrieve the slug stored on the Session model (synchronous).

    Args:
        session_id: The session identifier to look up

    Returns:
        The slug string, or None if not set
    """
    from twicc.core.models import Session

    try:
        return Session.objects.values_list('slug', flat=True).get(id=session_id)
    except Session.DoesNotExist:
        return None


async def get_session_slug(session_id: str) -> str | None:
    """Async wrapper around _get_session_slug_sync.

    Runs the DB query in a thread to avoid blocking the event loop.
    """
    return await asyncio.to_thread(_get_session_slug_sync, session_id)


class ClaudeCodeAgentManager(BaseAgentManager):
    """Manages all active Claude Code agents.

    Inherits the registry, lifecycle and timeout monitor from BaseAgentManager
    and adds Claude Code–specific behavior: settings hot-reload, cron lifecycle,
    title flushing, subagent propagation, and a separate cron-expiry monitor
    that runs alongside the timeout monitor.

    Typical usage:
        manager = ClaudeCodeAgentManager()

        # Send a message to an existing session
        await manager.send_to_session(session_id, project_id, cwd, "Hello")

        # Create a new session
        await manager.create_session(session_id, project_id, cwd, "Hello")

        # Get active agents
        agents = manager.get_active_agents()

        # Shutdown all
        await manager.shutdown()
    """

    provider: ClassVar[Provider] = Provider.CLAUDE_CODE

    # Cron expiry check cadence (seconds). Detects recurring crons auto-deleted
    # by the CLI at the end of their lifetime without forcing a tighter timeout loop.
    CRON_EXPIRY_MONITOR_INTERVAL = 60

    def __init__(self) -> None:
        super().__init__()
        self._cron_expiry_monitor_task: asyncio.Task[None] | None = None
        self._cron_renewal_tasks: dict[str, asyncio.Task] = {}
        self._cron_restart_tasks: dict[str, asyncio.Task[None]] = {}  # session_id -> restart task
        # Pending content to send after a settings-triggered restart completes.
        # Stored when the user sends text + startup settings changes during USER_TURN:
        # the agent must be killed and restarted, and this content is sent after
        # cron restart (if any) or directly with the new agent.
        # session_id -> {text, images, documents} (legacy) or that plus the
        # committed composer attachment ``content``, its ``refs`` and their
        # ``on_delivered`` release (called only once the send is delivered).
        self._pending_after_restart: dict[str, dict] = {}
        # The service can wait after the old agent dies and before its replacement
        # exists. Resolve this handoff with the replacement's exact delivery Future.
        self._deferred_completion_receipts: dict[str, asyncio.Future] = {}
        # Settings a background shell held back, applied once the last one
        # ends (see ``_after_background_work_change``); cancelled at shutdown.
        self._deferred_settings_tasks: dict[str, asyncio.Task[None]] = {}
        self._hybrid_signal_tasks: set[asyncio.Task] = set()

    def completion_input_is_deferred(self, token: str) -> bool:
        return token in self._deferred_completion_receipts

    def _register_completion_input_receipt(self, token: str, receipt: asyncio.Future) -> None:
        super()._register_completion_input_receipt(token, receipt)
        handoff = self._deferred_completion_receipts.get(token)
        if handoff is not None and not handoff.done():
            handoff.set_result(receipt)

    def _finish_deferred_completion_handoff(self, token: str | None) -> None:
        handoff = self._deferred_completion_receipts.get(token)
        if handoff is not None and not handoff.done():
            handoff.set_result(None)

    async def wait_for_completion_input(self, token: str) -> CompletionInput | None:
        handoff = self._deferred_completion_receipts.get(token)
        if handoff is None:
            return await super().wait_for_completion_input(token)
        receipt = await asyncio.shield(handoff)
        accepted = await asyncio.shield(receipt) if receipt is not None else None
        if not accepted:
            raise SendDeliveryError(ui_message_text(
                "Message delivery remains unresolved; do not retry", "backend.claude.delivery_unresolved",
            ), code="send_uncertain")
        return accepted

    def _ensure_title_publications(self):
        """Configure the shared worker on the manager event loop."""
        from twicc.providers.claude_code import title_publication
        worker = title_publication._worker
        if worker is not None and not worker._closed:
            return worker
        return title_publication.configure_publications(
            title_publication.get_title_coordinator(), title_publication.PublicationHooks(
                self._resolve_title_process, self._prepare_title_dispatch, self._ingest_title_available,
                self._acknowledge_title, self._cancel_title_dispatch,
                self._finish_title_process, self._reconcile_inactive_title,
            ),
        )

    def _resolve_title_process(self, session_id):
        from twicc.providers.claude_code.title_publication import ActiveTitleProcess
        agent = getattr(self, '_title_processes', {}).get(session_id)
        if agent is None:
            return None
        return ActiveTitleProcess(agent._title_process_token, agent, agent._title_ready,
                                  getattr(agent, 'is_hybrid', False))

    async def _title_lane(self, operation):
        from twicc.providers.claude_code.title_publication import title_state_transaction
        def mutate():
            with title_state_transaction():
                return operation()
        return await run_under_db_write_lock(lambda: sync_to_async(mutate)())

    async def _ingest_title_available(self, session_id):
        from twicc.core.models import Session
        from twicc.core.services.session_titles import capture_title_boundary
        from twicc.provider_homes import claude_projects_dir
        from twicc.providers.claude_code.sessions_watcher import get_watcher
        row = await self._title_lane(lambda: Session.objects.filter(pk=session_id).values('file_path', 'stale').first())
        if row is None or row['stale']:
            return None
        path = claude_projects_dir() / row['file_path']
        if not await asyncio.to_thread(path.is_file):
            return None
        # Capture a finite obligation before watcher admission. Later appends
        # belong to the next drain, not to this one's completion check.
        boundary = await capture_title_boundary(session_id)
        # The watcher's finite drain waits outside the DB lane and applies
        # through the same ordered live path as ordinary file notifications.
        await get_watcher().process_path(path)
        if boundary is not None:
            current = await self._title_lane(lambda: Session.objects.filter(pk=session_id).values(
                'last_line', 'storage_incarnation', 'history_epoch',
            ).get())
            if (current['storage_incarnation'], current['history_epoch']) != boundary[1:3]:
                raise RuntimeError(ui_message_text(
                    'Claude source changes during title drain', 'backend.claude.title_source_changed',
                ))
            if current['last_line'] < boundary.line_num:
                raise RuntimeError(ui_message_text(
                    'Claude title drain is incomplete', 'backend.claude.title_drain_incomplete',
                ))
        return boundary

    async def _prepare_title_dispatch(self, decision, process):
        from twicc.core.models import Session
        from twicc.core.services.session_titles import capture_title_boundary
        from twicc.providers.claude_code.title_publication import get_title_coordinator
        await self._ingest_title_available(decision.session_id)
        # Dispatch fences all records present immediately before transport,
        # including suffixes newer than the successfully drained target.
        boundary = await capture_title_boundary(decision.session_id)
        def prepare():
            current = self._resolve_title_process(decision.session_id)
            if (current is None or current.process_token != process.process_token
                    or current.agent is not process.agent or not current.ready):
                return False
            if boundary is not None and not Session.objects.filter(
                pk=decision.session_id, storage_incarnation=boundary.storage_incarnation,
                history_epoch=boundary.history_epoch,
            ).exists():
                return False
            return get_title_coordinator().start_dispatch(decision, boundary)
        return await self._title_lane(prepare)

    async def _acknowledge_title(self, decision, success, boundary):
        from twicc.providers.claude_code.title_publication import acknowledge_claude_title_locked
        changed = await self._title_lane(lambda: acknowledge_claude_title_locked(decision, success, boundary))
        for session_id in changed:
            await self._broadcast_session_updated(session_id)

    async def _cancel_title_dispatch(self, decision):
        from twicc.providers.claude_code.title_publication import cancel_claude_dispatch_locked
        changed = await self._title_lane(lambda: cancel_claude_dispatch_locked(decision))
        for session_id in changed:
            await self._broadcast_session_updated(session_id)

    async def _attach_title_process(self, agent):
        from twicc.core.models import Session
        from twicc.providers.claude_code.title_publication import (
            attach_claude_process_locked, read_claude_title_baseline,
        )

        while True:
            # The finite drain target proves ingestion succeeded. Attachment
            # separately selects all history committed by the completed drain.
            boundary = await self._ingest_title_available(agent.session_id)
            baseline = None
            if boundary is not None:
                # One read snapshot keeps metadata and baseline together, outside
                # the write lane: a read never makes the writers wait. ``attach``
                # checks the cursor again inside the lane, and retries if it moved.
                boundary, baseline = await sync_to_async(read_claude_title_baseline)(agent.session_id)

            def attach(boundary=boundary, baseline=baseline):
                # Do not seed the admitted snapshot at a newer or
                # incomparable attachment floor after releasing its lane.
                if boundary is not None and not Session.objects.filter(
                    pk=agent.session_id, storage_incarnation=boundary.storage_incarnation,
                    history_epoch=boundary.history_epoch, last_line=boundary.line_num,
                ).exists():
                    return False
                attach_claude_process_locked(
                    agent.session_id, agent._title_process_token, hybrid=getattr(agent, 'is_hybrid', False),
                    baseline=baseline, initial_transcript_absent=boundary is None,
                )
                return True

            if await self._title_lane(attach):
                break
        if not hasattr(self, '_title_processes'):
            self._title_processes = {}
        self._title_processes[agent.session_id] = agent

    async def _title_process_ready(self, agent):
        from twicc.providers.claude_code.title_publication import get_title_coordinator
        from twicc.core.models import Session
        from twicc.core.services.session_titles import accept_explicit_title
        from twicc.pending_titles import get_pending_title, get_pending_title_origin, pop_pending_title
        worker = self._ensure_title_publications()
        current = self._resolve_title_process(agent.session_id)
        if current is None or current.agent is not agent:
            return
        agent._title_ready = True
        decision = get_title_coordinator().current_decision(agent.session_id)
        pending = get_pending_title(agent.session_id)
        if decision is None or decision.process_token != agent._title_process_token:
            row = await Session.objects.filter(pk=agent.session_id).afirst()
            title = pending or (row.title if row is not None else None)
            if title:
                if row is not None:
                    # Draft choices are new decisions; stored titles only need publication.
                    if pending:
                        await accept_explicit_title(agent.session_id, title, origin=get_pending_title_origin(agent.session_id))
                        pop_pending_title(agent.session_id)
                    else:
                        from twicc.core.services.session_titles import publish_existing_title_locked, with_title_boundary
                        await with_title_boundary(agent.session_id, lambda: run_under_db_write_lock(
                            lambda: publish_existing_title_locked(agent.session_id)))
                else:
                    # Initial storage does not exist. Publish the draft choice
                    # now; the pending bridge persists it after row creation.
                    decision = await self._title_lane(lambda: get_title_coordinator().accept_decision(agent.session_id, title))
                    worker.request_publication(decision)
        worker.notify_process_ready(agent.session_id, agent._title_process_token)
        # ACK waits only for transport, never for a future transcript record.
        await worker.flush_publications(agent.session_id, timeout=worker.SDK_TOTAL_BUDGET if not current.hybrid else 0)

    async def _register_and_start(self, agent, text, resume, **start_kwargs):
        if getattr(agent, 'ephemeral', False):
            return await super()._register_and_start(agent, text, resume, **start_kwargs)
        from uuid import uuid4
        worker = self._ensure_title_publications()
        # A confirmed dead process can retain its route after failed ingestion.
        # Offer one fresh final drain on normal launch, outside its reservation.
        prior = self._resolve_title_process(agent.session_id)
        if prior is not None and agent.session_id in worker._retiring:
            await worker.finish_process(agent.session_id, prior.process_token)
        # Launch and adoption cannot overtake an inactive transcript write.
        async with worker.process_publication_reservation(agent.session_id):
            if self._resolve_title_process(agent.session_id) is not None:
                raise RuntimeError(ui_message_text(
                    'Prior Claude process final drain is incomplete', 'backend.claude.prior_process_drain_incomplete',
                ))
            agent._title_process_token = str(uuid4())
            agent._title_ready = False
            agent._title_launch_entered = False
            agent._on_title_ready = self._title_process_ready
            await self._attach_title_process(agent)
        try:
            await super()._register_and_start(agent, text, resume, **start_kwargs)
        except BaseException:
            # Adoption already owns a live process. Once provider start enters,
            # only confirmed death and the final drain may release ownership.
            if not start_kwargs.get('adopt', False) and not agent._title_launch_entered:
                from twicc.providers.claude_code.title_publication import get_title_coordinator
                async with worker.process_publication_reservation(agent.session_id):
                    def unwind():
                        coordinator = get_title_coordinator()
                        if coordinator.process_token(agent.session_id) != agent._title_process_token:
                            return
                        coordinator.retire_process(agent.session_id, agent._title_process_token)
                    await self._title_lane(unwind)
                    if self._resolve_title_process(agent.session_id) is not None:
                        current = self._resolve_title_process(agent.session_id)
                        if current.agent is agent:
                            self._title_processes.pop(agent.session_id, None)
            raise

    async def _finish_title_process(self, session_id, process_token):
        from twicc.core.models import Session
        from twicc.providers.claude_code.title_publication import get_title_coordinator
        from twicc.providers.claude_code.title_publication import get_publications
        worker = get_publications()
        async with worker.process_publication_reservation(session_id):
            try:
                boundary = await self._ingest_title_available(session_id)
                def retire():
                    coordinator = get_title_coordinator()
                    if coordinator.process_token(session_id) != process_token:
                        return False
                    if boundary is not None:
                        row = Session.objects.filter(pk=session_id).first()
                        if (row is None or (row.storage_incarnation, row.history_epoch) != boundary[1:3]
                                or row.last_line < boundary.line_num):
                            raise RuntimeError(ui_message_text(
                                'Final Claude title drain is incomplete', 'backend.claude.final_title_drain_incomplete',
                            ))
                    coordinator.retire_process(session_id, process_token)
                    return True
                if await self._title_lane(retire):
                    agent = getattr(self, '_title_processes', {}).get(session_id)
                    if agent is not None and agent._title_process_token == process_token:
                        self._title_processes.pop(session_id, None)
            except Exception:
                # Keep the retiring route. A failed final drain cannot append
                # an old decision or permit a successor publication.
                logger.exception('Final Claude title drain failed for %s', session_id)
                raise

    async def _reconcile_inactive_title(self, session_id):
        from twicc.providers.claude_code.title_publication import get_title_coordinator
        from twicc.providers.claude_code.titles import rename_session_in_jsonl
        coordinator = get_title_coordinator()
        decision = coordinator.current_decision(session_id)
        if decision is None or coordinator.manages(session_id):
            return
        # Reservation is held by the worker. Drain before selecting the exact
        # decision so a final external command can supersede pending work.
        try:
            await self._ingest_title_available(session_id)
            if coordinator.current_decision(session_id) != decision or self._resolve_title_process(session_id) is not None:
                return
            write = asyncio.create_task(EXTERNAL_WAITS.run(rename_session_in_jsonl, session_id, decision.title))
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError:
                # Cancellation cannot stop a running executor/subprocess.
                # Retain the reservation until bounded file I/O terminates.
                while not write.done():
                    try:
                        await asyncio.shield(write)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if write.done() and not write.cancelled():
                    write.exception()
                await self._title_lane(lambda: coordinator.complete_inactive(decision, None))
                raise
            boundary = await self._ingest_title_available(session_id)
        except Exception:
            await self._title_lane(lambda: coordinator.complete_inactive(decision, None))
            raise
        await self._title_lane(lambda: coordinator.complete_inactive(decision, boundary))

    # ------------------------------------------------------------------
    # Public API (Claude Code–specific signatures)
    # ------------------------------------------------------------------

    def adopt_parked_for_move(self, session_id):
        """Transfer a deferred settings send before its cron task can deliver it."""
        pending = self._pending_after_restart.get(session_id)
        if not pending or pending.get("inline_restart"):
            return
        self._pending_after_restart.pop(session_id)
        pending["move_owns_handoff"] = True
        token = pending.get("completion_token")
        async def deliver():
            from twicc.request_origin import origin_scope

            try:
                with origin_scope(pending.get("completion_origin")):
                    accepted = await self._send_saved_content(session_id, pending, token)
                if accepted and (release := pending.get("on_delivered")):
                    release()
            finally:
                self._finish_deferred_completion_handoff(token)

        session_move_gate.retain_native(
            session_id, pending.get("move_request_id") or token, pending.get("move_origin", "settings_restart"),
            deliver, refs=pending.get("refs", ()),
        )

    async def _send_saved_content(self, session_id, kwargs, token):
        """Resolve the current project, directory and settings for already committed content."""
        from twicc.core.models import Session
        from twicc.core.services.projectless_folders import session_directory
        from twicc.providers.helpers import AgentSettings, get_provider_helpers

        session = await Session.objects.select_related("project").aget(pk=session_id)
        helpers = get_provider_helpers(Provider.CLAUDE_CODE)
        settings = helpers.enforce_agent_settings_consistency(
            helpers.resolve_agent_settings(AgentSettings.from_session(session)),
        )
        ticket = session_move_gate.current_ticket(session_id)
        if ticket and ticket.recovery:
            if session.hybrid:
                raise session_move_gate.GateError("move_changed")
            # This input already applied its settings at its original SDK admission.
            # Replay on the live policy. New saved startup settings have their usual idle hook.
            live = self.get_live_agent(session_id)
            if live is not None:
                settings = live.agent_settings
        return await self.send_to_session(
            session_id, session.project_id, session_directory(session), kwargs["text"], settings=settings,
            images=kwargs.get("images"), documents=kwargs.get("documents"), saved_content=kwargs.get("content"),
            completion_token=token, completion_cursor=kwargs.get("completion_cursor"), cancel_cron_restart=False,
        )

    async def send_to_session(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        text: str,
        settings: AgentSettings,
        *,
        images: list[dict] | None = None,
        documents: list[dict] | None = None,
        cancel_cron_restart: bool = True,
        saved_content=None,
        attachment_plan: AttachmentPlan | None = None,
        completion_token: str | None = None,
        completion_cursor: int | None = None,
        completion_admission: dict | None = None,
        keep_auto_resume: bool = False,
    ) -> bool:
        """Send a message to an existing session, applying settings changes as needed.

        If no active agent exists for this session, a new one is created with
        the resume option to continue the existing conversation.

        Messages can be sent during USER_TURN (normal) or ASSISTANT_TURN
        (Claude Code reads them inline during work).

        Settings are classified into categories:
        - live (permission_mode): applied immediately in any state
        - idle (selected_model, context_max): applied during USER_TURN via set_model()
        - startup (effort, thinking_enabled, claude_in_chrome, fast_mode): require agent stop

        When startup settings change during USER_TURN, the agent is killed
        (reason="apply-settings") and restarted — unless background shells
        still run: a restart would kill them, so the change waits like during
        ASSISTANT_TURN, applied once the last shell ends
        (``_after_background_work_change``) or the process is stopped. During
        ASSISTANT_TURN, the changes are saved to DB and applied on the next
        USER_TURN transition.

        ``completion_admission`` receives a command cursor before delivery under
        the manager lock. It creates no human-input receipt or journal row.

        Returns:
            ``True`` when a message was synchronously accepted for delivery
            (so the WS layer can emit a delivery ack); ``False`` when no
            message was delivered now — settings-only update, or a
            restart-deferred send whose user_message line will confirm it.

        ``attachment_plan`` (composer attachments) is committed at entry,
        before ``_lock`` (spec §7.1); the resulting structured content then
        goes to ``agent.send``, to the resume start, or into
        ``_pending_after_restart``. A commit error propagates as
        ``SendDeliveryError`` and nothing is sent.

        Raises:
            RuntimeError: If the agent cannot be started or message cannot be sent
            SendDeliveryError: If the attachments cannot be committed
        """
        from twicc.providers.helpers import AgentSettingCategory, get_provider_helpers

        provider_helpers = get_provider_helpers(Provider.CLAUDE_CODE)

        # A send with content means someone took over: drop any auto-resume
        # series (design 2026-12-02 §4.6). A settings-only send (empty text)
        # keeps it; the fire and the cron restart pass ``keep_auto_resume``.
        if not keep_auto_resume and (text or images or documents or (attachment_plan and attachment_plan.entries)):
            from twicc.agent import auto_resume
            auto_resume.cancel_for_send(session_id)

        await self._wait_for_rehome_stop(session_id)
        await self._restore_session_folder(project_id, cwd)
        session_move_gate.before_provider_admission(session_id)
        staged_agent = self._agents.get(session_id)
        ticket = session_move_gate.current_ticket(session_id)
        if (ticket and ticket.moved and ticket.permission_mode is not None
                and settings.permission_mode not in provider_helpers.UNTRUSTED_PERMISSION_MODES):
            if staged_agent:
                staged_agent._move_suppressed_mode = settings.permission_mode
            settings = settings._replace(permission_mode=ticket.permission_mode)
        elif not (ticket and ticket.recovery):
            # A native replay already uses the live bundle, irrespective of the saved preference.
            settings = self._settings_after_move(staged_agent, settings)
        is_command = text.lstrip().startswith("/") or (
            getattr(staged_agent, "is_hybrid", False) and text.lstrip().startswith("!"))
        has_input = (not is_command and (
            bool(text) or bool(images) or bool(documents) or saved_content is not None
            or bool(attachment_plan and attachment_plan.entries)))
        completion_kwargs = {}
        provider_admission = False
        if has_input and (
            completion_token is not None or completion_cursor is not None
            or isinstance(staged_agent, BaseAgent)
        ):
            from uuid import uuid4

            completion_token = completion_token or str(uuid4())
            completion_kwargs = {"completion_token": completion_token, "completion_cursor": completion_cursor}
            if staged_agent is not None and staged_agent.state != AgentState.DEAD:
                self._check_ephemeral_readonly(session_id)
                if completion_cursor is not None:
                    staged_agent._completion_source_floor = completion_cursor
                staged_agent._completion_input_pending(completion_token, staged=True)

        content = saved_content
        parked_attachments: dict = {}
        if attachment_plan is not None and attachment_plan.entries:
            # Refuse a read-only ephemeral target before promoting anything.
            self._check_ephemeral_readonly(session_id)
            try:
                content = await self._commit_attachment_plan(attachment_plan, session_id=session_id, text=text)
            except BaseException:
                if staged_agent is not None and completion_token is not None:
                    staged_agent._completion_input_settled(completion_token, "rejected")
                raise
            # A parked send is not delivered yet: it carries its refs and their
            # release, called by whichever place delivers it (spec §6.1.4).
            refs = tuple(entry.ref for entry in attachment_plan.entries)
            parked_attachments = {"refs": refs, "on_delivered": self._delivery_release(refs)}
        # Only when there is content: legacy calls keep their exact kwargs.
        content_kwargs = {"content": content} if content is not None else {}
        content_kwargs.update(completion_kwargs)
        if ticket and ticket.recovery:
            content_kwargs["move_delivery"] = ticket

        # The release of a parked send this call delivers itself: called once
        # ``_lock`` is released (the release itself never takes ``_lock``).
        release_after_lock: Callable[[], None] | None = None
        try:
            async with self._send_lock(session_id, self._lock):
                if content is None:
                    session_move_gate.before_provider_admission(session_id)
                self._check_ephemeral_readonly(session_id)
                if is_command and completion_admission is not None:
                    completion_admission["cursor"] = await self._completion_admission_cursor(session_id)
                if has_input and completion_cursor is None and completion_kwargs:
                    completion_cursor = await self._completion_admission_cursor(session_id)
                    content_kwargs["completion_cursor"] = completion_cursor
                # Cancel any running cron restart task — user is taking over this session.
                # Callers that ARE the cron restart task pass cancel_cron_restart=False
                # to avoid cancelling themselves.
                if cancel_cron_restart:
                    self._cancel_cron_restart_task(session_id)

                has_content = bool(text) or bool(images) or bool(documents) or content is not None

                if session_id in self._agents:
                    agent = self._agents[session_id]

                    if agent.state == AgentState.DEAD:
                        # Dead agent, clean it up and create a new one
                        logger.debug("Removing dead agent for session %s", session_id)
                        del self._agents[session_id]

                    elif agent.state == AgentState.USER_TURN:
                        # What applies to the running process: the clamped mode
                        # (a restart keeps ``settings``, the new start clamps).
                        applied = await self._hybrid_trust_clamped(agent, settings)
                        changes = provider_helpers.classify_agent_settings_changes(
                            agent.agent_settings, applied,
                            categories=self._settings_categories_for(agent),
                        )
                        has_startup_changes = bool(changes[AgentSettingCategory.STARTUP])

                        if has_startup_changes and agent.background_shell_count():
                            # A restart would kill the background shells (a dev
                            # server…): defer it like during ASSISTANT_TURN. The
                            # caller already saved the settings; they apply once
                            # the last shell ends (``_after_background_work_change``)
                            # or when the process is stopped. What applies without
                            # a restart (permission, model, context) applies now —
                            # the agent is idle — and the message goes through.
                            logger.info(
                                "Startup settings changed for session %s (%s) while %d "
                                "background shell(s) run — deferring the restart",
                                session_id, changes[AgentSettingCategory.STARTUP],
                                agent.background_shell_count(),
                            )
                            await agent.apply_live_settings(applied)
                            delivered = False
                            if has_content:
                                provider_admission = True
                                delivered = await agent.send(
                                    text, images=images, documents=documents, **content_kwargs,
                                )
                            return delivered

                        if has_startup_changes:
                            # Startup settings changed → must kill and restart
                            logger.info(
                                "Startup settings changed for session %s (%s), killing agent",
                                session_id, changes[AgentSettingCategory.STARTUP],
                            )
                            has_crons = await self._session_has_crons(agent)
                            will_restart = has_content or has_crons
                            if will_restart:
                                # Before the kill and the STARTING broadcast: a
                                # restart that would be refused changes nothing.
                                await self._check_session_writable(session_id)
                            if has_content:
                                # A newer parked send overwrites an older one, whose
                                # entries are not released (the reaper removes them).
                                self._pending_after_restart[session_id] = {
                                    "text": text, "images": images, "documents": documents,
                                    "completion_origin": capture_origin(),
                                    **({"inline_restart": True} if not has_crons else {}),
                                    **content_kwargs, **parked_attachments,
                                }
                                if ticket := session_move_gate.current_ticket(session_id):
                                    self._pending_after_restart[session_id].update(
                                        move_request_id=ticket.request_id, move_origin=ticket.origin,
                                    )
                                token = content_kwargs.get("completion_token")
                                if token is not None:
                                    self._deferred_completion_receipts[token] = asyncio.get_running_loop().create_future()
                            # _on_state_change(DEAD) fires once DEAD is reached:
                            # - if has_crons: launches cron restart task (which will
                            #   also send pending text after success)
                            # - cleans up agent from _agents
                            provider_admission = has_content
                            # A stop for the pending approvals (spec 2026-11-23, section 4.1).
                            await agent.note_interrupt_requested(stop=True)
                            await agent.interrupt_or_kill(reason="apply-settings")
                            if will_restart:
                                # Broadcast "starting" so the frontend blocks interaction
                                await self._broadcast_agent_state(
                                    session_id, project_id, AgentState.STARTING,
                                )
                            # If no crons and has content → start directly
                            if not has_crons and has_content:
                                pending = self._pending_after_restart.pop(session_id, None)
                                # The restart performed by the same operation as the apply-settings kill
                                # is automatic, even inline in a user's send (design 2026-10-14, 5 and 7):
                                # the marker covers this start only and is restored on return or raise.
                                try:
                                    with system_marker():
                                        await self._restart_after_kill(
                                            session_id, project_id, cwd, pending["text"],
                                            settings=settings,
                                            images=pending.get("images"),
                                            documents=pending.get("documents"),
                                            report_start_failure=cancel_cron_restart,
                                            **({"use_cron_cwd": True} if not cancel_cron_restart else {}),
                                            **_parked_start_kwargs(pending),
                                        )
                                except AgentStartError:
                                    # No process took this input, and the ``finally`` of this method
                                    # skips it: provider admission is already set.
                                    if staged_agent is not None and completion_token is not None and has_input:
                                        staged_agent._completion_input_settled(completion_token, "rejected")
                                    raise
                                finally:
                                    self._finish_deferred_completion_handoff(pending.get("completion_token"))
                                release_after_lock = self._parked_release_after_start(session_id, pending)
                            # If has_crons → cron restart task handles it.
                            # Delivery is deferred to after the restart, so this is
                            # not a synchronous ack — the message's user_message
                            # line (a fresh USER_TURN send) confirms it instead.
                            return False
                        else:
                            # Only live/idle changes → apply on the live agent
                            await agent.apply_live_settings(applied)
                            delivered = False
                            if has_content:
                                provider_admission = True
                                delivered = await agent.send(
                                    text, images=images, documents=documents, **content_kwargs,
                                )
                            return delivered

                    elif agent.state == AgentState.ASSISTANT_TURN:
                        # During assistant_turn: apply live (permission) immediately,
                        # send text if any. Idle/startup changes are saved to DB by
                        # the caller and will be checked on next USER_TURN transition.
                        # Hybrid agents have no set_permission_mode (the mode is
                        # STARTUP there) — the change is picked up by
                        # _apply_pending_settings on the next USER_TURN.
                        if (
                            not getattr(agent, "is_hybrid", False)
                            and settings.permission_mode != agent.agent_settings.permission_mode
                        ):
                            await agent.set_permission_mode(settings.permission_mode)
                        delivered = False
                        if has_content:
                            provider_admission = True
                            delivered = await agent.send(
                                text, images=images, documents=documents, **content_kwargs,
                            )
                        return delivered

                    else:
                        # Agent starting - cannot send yet
                        raise SendDeliveryError(
                            ui_message_text(
                                f"Cannot send message: agent is in state {agent.state}",
                                "backend.claude.agent_cannot_send_state", {"state": agent.state},
                            ),
                            code="agent_starting",
                        )

                # No live agent — a message is required to start one. Attachments
                # alone qualify: Claude Code accepts a user message made only of
                # image / document blocks (or of composer attachment content).
                if not has_content:
                    raise RuntimeError(
                        ui_message_text(
                            "Cannot start a new agent without a message", "backend.claude.message_required",
                        )
                    )

                # Create and start new agent with resume
                provider_admission = True
                try:
                    await self._start_agent(
                        session_id, project_id, cwd, text, resume=True,
                        settings=settings,
                        images=images, documents=documents,
                        report_start_failure=cancel_cron_restart,
                        **({"use_cron_cwd": True} if not cancel_cron_restart else {}),
                        **content_kwargs,
                    )
                except AgentStartError as failure:
                    if not cancel_cron_restart:
                        await self._notify_automatic_start_failure(session_id, project_id, failure)
                    raise
                return True
        finally:
            if staged_agent is not None and completion_token is not None and not provider_admission and has_input:
                staged_agent._completion_input_settled(completion_token, "rejected")
            if release_after_lock is not None:
                release_after_lock()

    async def create_session(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        text: str,
        settings: AgentSettings,
        *,
        images: list[dict] | None = None,
        documents: list[dict] | None = None,
        ephemeral: bool = False,
        ephemeral_admission=None,
        attachment_plan: AttachmentPlan | None = None,
        completion_token: str | None = None,
        completion_cursor: int | None = None,
        agent_created: bool = False,
    ) -> str:
        """Create a new session with a client-provided session ID.

        Unlike send_to_session which handles existing sessions, this creates
        a brand new session. The session_id is passed to the Claude CLI via
        the --session-id flag.

        Returns the canonical session id. For Claude Code this is equal to
        the input ``session_id`` (the CLI accepts the client-supplied UUID
        via ``--session-id``).

        ``attachment_plan`` is committed at entry, before ``_lock``, for the
        draft id (which is the canonical id here); the content then goes to
        the new agent's ``start``.

        Raises:
            RuntimeError: If an agent already exists for this session_id
            SendDeliveryError: If the attachments cannot be committed
        """
        content_kwargs = {}
        if completion_token is not None:
            content_kwargs["completion_token"] = completion_token
        if completion_cursor is not None:
            content_kwargs["completion_cursor"] = completion_cursor
        if attachment_plan is not None and attachment_plan.entries:
            self._check_ephemeral_readonly(session_id, ephemeral_admission)
            content_kwargs["content"] = await self._commit_attachment_plan(
                attachment_plan, session_id=session_id, text=text,
            )

        async with self._lock:
            self._check_ephemeral_readonly(session_id, ephemeral_admission)
            if session_id in self._agents:
                agent = self._agents[session_id]
                if agent.state != AgentState.DEAD:
                    raise RuntimeError(
                        ui_message_text(
                            f"Session {session_id} already exists and is active",
                            "backend.claude.session_already_active", {"session_id": session_id},
                        )
                    )
                # Dead agent, clean it up
                logger.debug(
                    "Removing dead agent for session %s before creating new",
                    session_id,
                )
                del self._agents[session_id]

            # Create and start new agent without resume
            return await self._start_agent(
                session_id, project_id, cwd, text, resume=False,
                settings=settings,
                images=images, documents=documents,
                ephemeral=ephemeral, ephemeral_admission=ephemeral_admission,
                report_start_failure=not ephemeral, agent_created=agent_created,
                **content_kwargs,
            )

    @staticmethod
    def _delivery_release(refs: tuple) -> Callable[[], None]:
        """The release of delivered composer *refs* (a detached, best-effort task)."""
        from twicc.core.services.attachments.lifecycle import delivery_release

        return delivery_release(refs)

    def _parked_release_after_start(self, session_id: str, pending: dict) -> Callable[[], None] | None:
        """The release to call once ``_start_agent`` delivered the parked *pending* send, or ``None``.

        Reads the NEW agent from ``_agents`` (a local variable may still hold
        the killed one). Absent or DEAD: the start failed (a start error
        removes the agent before ``_start_agent`` returns), the entries stay
        for the browser's Retry. Hybrid: its first paste calls the callback
        itself, after the message is really pasted (spec §6.1.4).
        """
        on_delivered = pending.get("on_delivered")
        if on_delivered is None:
            return None
        agent = self._agents.get(session_id)
        if agent is None or agent.state == AgentState.DEAD or getattr(agent, "is_hybrid", False):
            return None
        return on_delivered

    async def discard_active_tool(self, session_id: str, tool_use_id: str) -> bool:
        """Discard an active-tool entry on the matching agent. Returns True
        when an entry was actually removed. Used by the JSONL watcher to clean
        up tools that never produced a PostToolUse/PostToolUseFailure (CLI-side
        validation rejections).
        """
        agent = self._agents.get(session_id)
        if agent is None:
            return False
        return await agent.discard_active_tool(tool_use_id)

    async def stop_subagent(self, session_id: str, subagent_id: str) -> bool:
        """Stop a running subagent (Task) by its subagent ID.

        Verifies that the subagent belongs to the given session, then
        delegates to the running parent agent's ``stop_subagent``.

        Args:
            session_id: The parent session that spawned this subagent
            subagent_id: The subagent identifier (same as the SDK's task_id;
                this is the subagent ``Session`` row's primary key ``id``)

        Returns:
            True if the SDK stop call was issued, False if the subagent
            was not found or the parent agent is not active.
        """
        from twicc.core.models import Session

        # Verify the subagent exists and belongs to the given session
        exists = await asyncio.to_thread(
            lambda: Session.objects.filter(
                id=subagent_id, parent_session_id=session_id
            ).exists()
        )
        if not exists:
            logger.debug(
                "stop_subagent: no subagent %s found for session %s", subagent_id, session_id,
            )
            return False

        agent = self._agents.get(session_id)
        if not agent or agent.state == AgentState.DEAD:
            logger.debug("stop_subagent: no running agent for session %s", session_id)
            return False

        try:
            await agent.stop_subagent(subagent_id)
            return True
        except Exception as e:
            logger.warning(
                "stop_subagent: failed to stop subagent %s in session %s: %s",
                subagent_id, session_id, e,
            )
            return False

    # ------------------------------------------------------------------
    # Hybrid boot adoption
    # ------------------------------------------------------------------

    async def adopt_running_hybrid_sessions(self) -> None:
        """Adopt hybrid tmux sessions that survived a TwiCC restart.

        A clean shutdown now kills each hybrid tmux (best-effort, see
        ``HybridClaudeAgent.kill``), so a survivor here means the kill didn't
        land or TwiCC was hard-killed (SIGKILL/OOM) before reaching it. The
        dedicated hybrid socket (``HYBRID_TMUX_SOCKET_NAME``, per data dir —
        so this scan never sees, nor kills, another instance's hybrid CLIs)
        keeps such a claude running across the restart; we re-bind to it
        instead of losing the session. Called
        once at boot, after the stale-ProcessRun cleanup and BEFORE the
        hybrid-hooks watcher's boot scan, so a leftover PermissionRequest event
        of a still-pending prompt reaches its adopted agent.

        For each surviving tmux session: live pane + a ``hybrid=True``
        Session row with a session directory (its session folder when
        projectless, else its project directory) → adopt (register + attach,
        no relaunch, no paste). A dead pane or a row that is missing /
        not hybrid → the orphan tmux session is killed. A live claude
        whose session lost its directory is left untouched (never kill a
        live claude we merely cannot adopt).
        """
        from twicc.core.models import Session
        from twicc.core.services.projectless_folders import session_directory
        from twicc.providers.claude_code.agent.hybrid import tmux as hybrid_tmux
        from twicc.providers.claude_code.agent.hybrid.agent import HybridClaudeAgent
        from twicc.providers.helpers import AgentSettings, get_provider_helpers

        try:
            names = await asyncio.to_thread(hybrid_tmux.list_hybrid_sessions)
        except Exception:
            logger.exception("Hybrid boot adoption: tmux scan failed")
            return
        if not names:
            return

        provider_helpers = get_provider_helpers(Provider.CLAUDE_CODE)
        for name in names:
            # Session ids are UUIDs (no '.'/':' to sanitize), so the raw
            # suffix is the id itself.
            session_id = name[len(hybrid_tmux.HYBRID_SESSION_PREFIX):]
            # Reset per iteration: a step can fail before this iteration's
            # agent exists, and the previous iteration's agent is live.
            agent = None
            try:
                pid, dead = await asyncio.to_thread(hybrid_tmux.pane_status, session_id)

                def _load(sid: str = session_id):
                    session = (
                        Session.objects.select_related("project")
                        .filter(id=sid)
                        .first()
                    )
                    if session is None or not session.hybrid:
                        return None
                    return (
                        session.project_id,
                        session_directory(session),
                        AgentSettings.from_session(session),
                    )

                row = await asyncio.to_thread(_load)
                if dead or pid is None or row is None:
                    logger.info(
                        "Killing orphan hybrid tmux session %s (pane_dead=%s, "
                        "known_hybrid_session=%s)", name, dead, row is not None,
                    )
                    await asyncio.to_thread(hybrid_tmux.kill_session, session_id)
                    continue
                project_id, directory, raw_settings = row
                if not directory:
                    logger.warning(
                        "Hybrid session %s survived but its project %s has no "
                        "directory — leaving the tmux session unadopted",
                        session_id, project_id,
                    )
                    continue
                settings = provider_helpers.enforce_agent_settings_consistency(
                    provider_helpers.resolve_agent_settings(raw_settings)
                )
                async with self._lock:
                    if session_id in self._agents:
                        continue
                    agent = HybridClaudeAgent(
                        session_id=session_id,
                        project_id=project_id,
                        cwd=directory,
                        agent_settings=settings,
                    )
                    # Boot adoption has no request at all: an automatic start (design 2026-10-14, section 5).
                    with system_marker():
                        await self._register_and_start(agent, "", resume=True, adopt=True)
                logger.info("Adopted surviving hybrid session %s", session_id)
            except Exception:
                logger.exception("Failed to adopt hybrid tmux session %s", name)
                if agent is not None:
                    # The adoption failed: this agent never runs, close its lane.
                    agent._request_lane_close()
            except BaseException:
                # Cancelled (shutdown during the boot adoption): same close, then propagate.
                if agent is not None:
                    agent._request_lane_close()
                raise

    # ------------------------------------------------------------------
    # Hybrid title application
    # ------------------------------------------------------------------

    async def handle_hybrid_hook(
        self, session_id: str, event: str, payload: dict, nonce: str,
    ) -> HybridHookOutcome:
        """Route a hybrid hook event file to its live hybrid agent.

        Returns the file-ownership verdict for the hooks watcher:
        ``UNHANDLED`` for stale events (no live hybrid agent) and event
        names V1 does not inject (deleted, never retried); ``OWNED`` when
        the agent registered a pending request keyed on ``nonce`` (the drop
        file stays on disk until the pending resolves); ``HANDLED`` when
        the agent declined the registration (e.g. a stale drop re-fed after
        a restart, already answered in the TUI — deleted).
        """
        from twicc.providers.claude_code.agent.hybrid.signals import HybridHookOutcome

        agent = self._agents.get(session_id)
        if agent is None or not getattr(agent, "is_hybrid", False):
            return HybridHookOutcome.UNHANDLED
        if event == "PermissionRequest":
            registered = await agent.on_permission_request(payload, nonce)
            return HybridHookOutcome.OWNED if registered else HybridHookOutcome.HANDLED
        return HybridHookOutcome.UNHANDLED

    async def handle_hybrid_jsonl_signals(
        self, session_id: str, signals: HybridJsonlSignals,
    ) -> None:
        """Apply JSONL-derived state signals to a live hybrid agent.

        Nonempty observations preserve native order and replace boolean replay.
        Legacy boolean callers retain their previous routing order.
        """
        agent = self._agents.get(session_id)
        if agent is None or not getattr(agent, "is_hybrid", False):
            return
        if signals.observations:
            terminal = agent.observe_jsonl_observations(signals.observations)
            guard = self._completion_lifecycle_guard(agent)
            await self._publish_hybrid_observations(agent, guard, terminal)
            return
        if signals.user_message:
            await agent.on_jsonl_user_message()
        if signals.command_message:
            await agent.on_jsonl_command_message()
        if signals.tool_results:
            await agent.on_jsonl_progress()
        if signals.local_command_ack:
            await agent.on_jsonl_local_command_ack()
        if signals.turn_end:
            await agent.on_jsonl_turn_end()

    def observe_hybrid_jsonl_signals(self, session_id: str, signals: HybridJsonlSignals) -> None:
        """Accept committed facts synchronously; only publication may wait."""
        agent = self._agents.get(session_id)
        if agent is None or not getattr(agent, "is_hybrid", False) or not signals.observations:
            return
        terminal = agent.observe_jsonl_observations(signals.observations)
        guard = self._completion_lifecycle_guard(agent)
        # Lifecycle callbacks can await nested death. DEAD drains journal tasks,
        # so this publication task must remain outside that journal task set.
        task = agent._spawn(
            self._publish_hybrid_observations(agent, guard, terminal),
            name=f"hybrid-observations-{session_id}",
        )
        self._hybrid_signal_tasks.add(task)
        task.add_done_callback(self._hybrid_signal_finished)

    def _hybrid_signal_finished(self, task: asyncio.Task) -> None:
        self._hybrid_signal_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Hybrid observation publication failed", exc_info=task.exception())

    async def _publish_hybrid_observations(
        self, agent: BaseAgent, guard: tuple[int, CompletionSnapshot],
        terminal: tuple[CompletionSnapshot, ...],
    ) -> None:
        for snapshot in terminal:
            await agent._completion_end_callback(agent, snapshot)
        if self._completion_lifecycle_is_current(agent, guard):
            await agent._notify_state_change()

    # ------------------------------------------------------------------
    # Factory hook (Claude Code agent construction)
    # ------------------------------------------------------------------

    @staticmethod
    def _settings_after_move(agent, settings):
        """Keep the live floor while the saved mode still matches its pre-move value."""
        suppressed = getattr(agent, "_move_suppressed_mode", None)
        if isinstance(suppressed, str):
            if settings.permission_mode == suppressed:
                return settings._replace(permission_mode=agent.agent_settings.permission_mode)
            agent._move_suppressed_mode = None
        return settings

    @staticmethod
    async def _hybrid_trust_clamped(agent: BaseAgent, settings: AgentSettings) -> AgentSettings:
        """``settings`` with the permission mode a hybrid start would really use.

        The hybrid agent clamps the permission mode of an untrusted project at
        start, in memory only (trust is never a session field), and the mode is
        a startup setting there: compared unclamped, every send would restart
        the CLI to "apply" a mode it clamps again. Trust is read live (it can
        change mid-run, both ways), and only when the modes differ: the only
        case where the clamp can change the decision.
        """
        if not getattr(agent, "is_hybrid", False) or settings.permission_mode == agent.agent_settings.permission_mode:
            return settings

        def _clamp() -> str | None:
            from twicc.core.services.trust import clamp_permission_mode_for_untrusted, project_is_untrusted

            if not project_is_untrusted(agent.project_id, directory=agent.cwd):
                return settings.permission_mode
            return clamp_permission_mode_for_untrusted(Provider.CLAUDE_CODE, settings.permission_mode)

        # Off the shared asgiref thread: the trust lookup reads every project row.
        mode = await asyncio.to_thread(_clamp)
        return settings if mode == settings.permission_mode else settings._replace(permission_mode=mode)

    @staticmethod
    def _settings_categories_for(agent: BaseAgent) -> dict | None:
        """Classification table override for hybrid agents (None = SDK default)."""
        if getattr(agent, "is_hybrid", False):
            from twicc.providers.claude_code.constants import HYBRID_AGENT_SETTINGS_CATEGORIES
            return HYBRID_AGENT_SETTINGS_CATEGORIES
        return None

    @staticmethod
    async def _session_is_hybrid(session_id: str) -> bool:
        """Hybrid flag for a session: DB row, else the pending-attributes buffer.

        Same dual lookup as the system-prompt addendum — a brand-new session
        has no row until the watcher ingests its first JSONL line.
        """
        return await asyncio.to_thread(read_hybrid_flag, session_id)

    async def _create_agent(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        *,
        resume: bool,
        settings: AgentSettings,
        ephemeral: bool = False,
        agent_created: bool = False,
        **kwargs: Any,
    ) -> BaseAgent:
        """Build the right agent flavor for the session (SDK or hybrid CLI).

        Claude Code's SDK accepts a client-supplied session id, so ``session_id``
        is the canonical id in both ``resume=True`` and ``resume=False`` cases.
        ``resume`` is therefore unused here (the resume vs new-session decision
        is handled by ``agent.start(..., resume=resume, ...)`` downstream).

        Every agent-construction path funnels through this factory
        (``_start_agent`` for sends/creates AND the cron restart flow), so the
        hybrid check covers them all. A hybrid session must NEVER be resumed
        through the SDK: the CLI-era messages would be invisible to it
        (one-way switch, see ``Session.hybrid``).
        """
        if not ephemeral and await self._session_is_hybrid(session_id):
            # ``settings`` is the AgentSettings parameter here; reach Django
            # settings under an alias to honor the hybrid feature flag.
            from django.conf import settings as django_settings

            if not django_settings.CLAUDE_HYBRID_ENABLED:
                raise RuntimeError(ui_message_text(
                    "Hybrid mode is disabled on this server", "backend.claude.hybrid_disabled",
                ))
            from twicc.providers.claude_code.agent.hybrid.agent import HybridClaudeAgent

            return HybridClaudeAgent(
                session_id=session_id,
                project_id=project_id,
                cwd=cwd,
                agent_settings=settings,
            )
        return ClaudeCodeAgent(
            session_id=session_id,
            project_id=project_id,
            cwd=cwd,
            settings=settings,
            get_session_slug=get_session_slug,
            on_cron_created=self._on_cron_created,
            on_cron_deleted=self._on_cron_deleted,
            ephemeral=ephemeral,
            agent_created=agent_created,
        )

    # ------------------------------------------------------------------
    # Hooks (overrides of BaseAgentManager)
    # ------------------------------------------------------------------

    def _start_extra_monitors(self) -> None:
        """Launch the cron expiry monitor alongside the base timeout monitor."""
        if not settings.CRON_AUTO_RESTART:
            logger.debug("Cron expiry monitor skipped (TWICC_NO_CRON_RESTART is set)")
            return
        if self._cron_expiry_monitor_task is not None and not self._cron_expiry_monitor_task.done():
            return
        # Its own lane, like the timeout monitor that starts it.
        self._cron_expiry_monitor_task = thread_lane_task(
            "cron-expiry-monitor",
            self._run_cron_expiry_monitor(),
            task_name="cron-expiry-monitor",
        )
        logger.debug("Started cron expiry monitor task")

    def _cancel_monitors_for_tests(self) -> None:
        super()._cancel_monitors_for_tests()
        for task in (self._cron_expiry_monitor_task, *self._cron_renewal_tasks.values(), *self._cron_restart_tasks.values()):
            self._cancel_task_for_tests(task)
        self._cron_expiry_monitor_task = None
        self._cron_restart_tasks.clear()
        self._cron_renewal_tasks.clear()

    async def _stop_extra_monitors(self) -> None:
        """Cancel the cron expiry monitor."""
        if self._cron_expiry_monitor_task is not None:
            self._cron_expiry_monitor_task.cancel()
            try:
                await self._cron_expiry_monitor_task
            except asyncio.CancelledError:
                pass
            self._cron_expiry_monitor_task = None
        tasks = list(self._cron_renewal_tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def shutdown(self, timeout: float = 5.0) -> None:
        """Drain DEAD callbacks and inactive title writes before closing publication.

        The orchestrator keeps watcher ingestion available throughout this call.
        A single bounded deadline covers final callback and publication draining.
        """
        from twicc.providers.claude_code import title_publication
        agents = tuple(self._agents.values())
        await super().shutdown(timeout=timeout)
        worker = title_publication._worker
        if worker is None or worker._closed:
            return
        deadline = asyncio.get_running_loop().time() + worker.SDK_TOTAL_BUDGET
        try:
            async with asyncio.timeout_at(deadline):
                results = await asyncio.gather(*(agent.wait_for_dead(
                    timeout=max(0, deadline - asyncio.get_running_loop().time())) for agent in agents),
                    return_exceptions=True)
                for agent, result in zip(agents, results):
                    if result is not True:
                        logger.error('Claude title shutdown callback incomplete session=%s state=pending', agent.session_id)
                # Include inactive work accepted before shutdown, even when no
                # managed agent existed. Callback retirement enqueues its write.
                await worker._ingress_barrier()
                sessions = tuple(worker._tasks)
                for session_id in sessions:
                    if not await worker.flush_publications(session_id,
                            timeout=max(0, deadline - asyncio.get_running_loop().time())):
                        raise TimeoutError
        except TimeoutError:
            logger.error('Claude title shutdown reconciliation deadline reached state=pending')
        finally:
            await worker.close_publications()

    async def _pre_shutdown_extra(self) -> None:
        """Cancel runtime cron restart tasks before agents are interrupted.

        ProcessRuns stay in the DB so ``restart_all_session_crons`` can pick
        them up on the next TwiCC startup.
        """
        from twicc.providers.claude_code import title_publication
        worker = title_publication._worker
        if worker is not None and not worker._closed:
            await worker.quiesce_active_publications()
        if self._cron_restart_tasks:
            logger.info("Cancelling %d cron restart task(s)", len(self._cron_restart_tasks))
            for session_id in list(self._cron_restart_tasks):
                self._cancel_cron_restart_task(session_id)
        for task in list(self._deferred_settings_tasks.values()):
            task.cancel()

    async def _check_agent_timeout(
        self, agent: BaseAgent, current_time: float,
    ) -> tuple[str, float, int] | None:
        """Apply Claude Code-specific skips, then the shared per-state policy.

        Skips agents that have active crons (the CLI has scheduled work that
        would be lost if we kill the agent). The ``pending_requests`` skip
        lives in :meth:`BaseAgentManager._state_based_timeout` and is shared
        with every provider that calls into it.
        """
        if getattr(agent, "ephemeral", False):
            return self._state_based_timeout(agent, current_time)
        # Don't timeout agents with active cron jobs.
        try:
            from twicc.core.models import SessionCron
            has_crons = await asyncio.to_thread(
                lambda sid=agent.session_id: SessionCron.has_active_for_session(sid, Provider.CLAUDE_CODE)
            )
            if has_crons:
                return None
        except Exception as e:
            logger.error(
                "Error checking active crons for session %s: %s",
                agent.session_id, e,
            )

        return self._state_based_timeout(agent, current_time)

    async def _update_session_stopped_at(self, agent: BaseAgent) -> None:
        """Override: also propagate ``last_stopped_at`` to subagents from this run.

        Replaces the base's plain ``Session.objects.update`` with a closure
        that, under a single DB write lock acquire, updates the agent's own
        ``last_stopped_at`` and then mirrors it onto every subagent that was
        started within the current run window (``last_started_at >=
        previous_cutoff``) and is still working (``last_stopped_at`` null:
        the live sync sets it at each turn end of the subagent's file and
        clears it when the subagent works again). A subagent that already
        stopped keeps its own stop time and its own last update: this
        process's death is not its end. The broadcasts run after the lock, one per
        updated session id. Every log emission goes through
        :func:`provider_log_context` so records carry the Claude Code
        provider tag (agent message loops do not set it themselves).
        """
        if getattr(agent, "ephemeral", False):
            return
        from django.utils import timezone

        from twicc.core.content_storage.lifecycle import update_lifecycle
        from twicc.core.models import Session
        from twicc.logging_context import provider_log_context

        with provider_log_context(agent.provider):
            try:
                now = timezone.now()

                async def _persist_session_stopped_and_propagate() -> list[str]:
                    # Snapshot cutoff BEFORE updating so we can find subagents started in this run.
                    session = await asyncio.to_thread(Session.objects.filter(id=agent.session_id).first)
                    previous_cutoff = session.cutoff if session else None

                    await asyncio.to_thread(
                        lambda: update_lifecycle(Session.objects.filter(id=agent.session_id),
                            last_stopped_at=now, last_updated_at=now,
                        )
                    )

                    if session is None:
                        return []

                    subagent_filter = Session.objects.filter(
                        parent_session_id=agent.session_id, last_stopped_at__isnull=True,
                    )
                    if previous_cutoff is not None:
                        subagent_filter = subagent_filter.filter(last_started_at__gte=previous_cutoff)
                    subagent_ids = await asyncio.to_thread(
                        lambda: list(subagent_filter.values_list('id', flat=True))
                    )
                    if subagent_ids:
                        await asyncio.to_thread(
                            lambda: update_lifecycle(Session.objects.filter(id__in=subagent_ids),
                                last_stopped_at=now, last_updated_at=now,
                            )
                        )
                    return subagent_ids

                subagent_ids = await run_under_db_write_lock(_persist_session_stopped_and_propagate, content_activity=True)
                await self._broadcast_session_updated(agent.session_id)
                for subagent_id in subagent_ids:
                    await self._broadcast_session_updated(subagent_id)
            except Exception as e:
                logger.error(
                    "Error updating last_stopped_at for session %s: %s",
                    agent.session_id, e,
                )

    async def _on_state_change(self, agent: BaseAgent) -> None:
        """Handle state changes: titles, settings hot-reload, cron lifecycle.

        Concurrency model:
        This callback is invoked in two contexts:
        1. Synchronously from send_message() when start()/send() fails - the lock is
           already held by send_message(), so we must not try to acquire it again.
        2. Asynchronously from the message loop background task when Claude Code finishes
           or an error occurs - the lock is NOT held.

        For dead agent cleanup, we do NOT acquire the lock because:
        - In context 1, we'd deadlock (the lock is already held)
        - In context 2, the cleanup is effectively atomic in asyncio (no await between
          the check and delete operations, so no preemption)
        - The identity check (is agent) ensures we only delete the exact instance

        Flow: this override sandwiches :meth:`BaseAgentManager._on_state_change`
        between pre-broadcast cron-specific work (old run dedup) and
        post-broadcast / post-DEAD provider hooks (settings hot-reload, title
        flush, final title draining, cron auto-restart). The base call
        handles persisting ``state`` + ``last_state_change_at`` on the
        :class:`ProcessRun` row, broadcasting the state change, running
        :meth:`_update_session_stopped_at` on DEAD (overridden above to
        propagate to subagents), invoking the helper's
        ``should_keep_dead_process_run`` to keep-or-delete the row, and
        cleaning up the agent from the registry. The auto-restart branch
        below reads ``agent.process_run is not None`` as the canonical
        "helper kept the row" signal — equivalent to "agent died with crons
        attached and is eligible for cron restart".
        """
        guard = self._completion_lifecycle_guard(agent)
        if getattr(agent, "ephemeral", False):
            await super()._on_state_change(agent)
            return
        # Snapshot the state at entry. This is critical because _apply_pending_settings
        # may kill() the agent (changing agent.state to DEAD) while we're handling
        # a USER_TURN callback. Using the snapshot ensures each callback invocation only
        # runs the logic for the state it was called with.
        info = agent.get_info()
        state = info.state

        logger.debug(
            "State change callback triggered for session %s: state=%s",
            info.session_id, state.value,
        )

        # First USER_TURN: consolidate this session's ProcessRuns onto the current one.
        # Deleting a run cascades onto its crons, so the crons the resumed CLI re-armed
        # by itself are re-parented first — see reattach_crons_and_purge_old_runs.
        # Done BEFORE broadcasting so that _enrich_with_active_crons sees the correct cron count
        # (without this, crons from the old run + new run would both appear in the broadcast).
        # Uses _old_runs_purged flag because _first_user_turn_reached is already True at this point
        # (set in _run_message_loop before _notify_state_change is called).
        # Systematic for all agents — no-op when the session has no old process run.
        # Specific to Claude Code: ghost ProcessRuns only exist when a previous TwiCC instance
        # kept a row alive past death because it had crons attached, and the boot-time cron
        # restart then created a new ProcessRun for the relaunched session. The other provider
        # (Codex) has no cron concept and so can never accumulate ghost rows for the same id.
        if (
            state == AgentState.USER_TURN
            and not agent._old_runs_purged
            and agent.process_run is not None
        ):
            agent._old_runs_purged = True
            current_run_id = agent.process_run.pk
            try:
                from twicc.providers.claude_code.cron_restart import (
                    reattach_crons_and_purge_old_runs,
                )
                reattached, deleted_count = await run_under_db_write_lock(
                    lambda: asyncio.to_thread(
                        reattach_crons_and_purge_old_runs,
                        agent.session_id,
                        current_run_id,
                    )
                )
                if deleted_count:
                    logger.info(
                        "Purged %d old process run(s) for session %s (current: %s), "
                        "re-attached %d restored cron(s)",
                        deleted_count, agent.session_id, current_run_id, reattached,
                    )
            except Exception as e:
                logger.error("Error purging old process runs for session %s: %s", agent.session_id, e)

        if not self._completion_lifecycle_is_current(agent, guard):
            return
        if state == AgentState.DEAD and getattr(agent, '_title_process_token', None):
            agent._title_ready = False
            if not getattr(agent, 'is_hybrid', False):
                # Some SDK error paths report DEAD before transport cleanup.
                # Confirm process shutdown before taking the final boundary.
                await agent._shutdown_sdk_client()
                if not self._completion_lifecycle_is_current(agent, guard):
                    return
            from twicc.providers.claude_code.title_publication import get_publications
            worker = get_publications()
            try:
                await worker.finish_process(agent.session_id, agent._title_process_token)
            except Exception:
                # Retiring ownership remains until a valid final drain exists.
                pass

        # Base: persist ProcessRun state → broadcast → on DEAD: update_session_stopped_at
        # (overridden above) + helper-driven keep-or-delete + _cleanup_dead.
        if not self._completion_lifecycle_is_current(agent, guard):
            return
        await super()._on_state_change(agent)
        if not self._completion_lifecycle_is_current(agent, guard):
            return

        # --- Check for pending settings changes on USER_TURN transition ---
        # When settings are changed during ASSISTANT_TURN, they are saved to DB
        # but not applied to the agent. On each USER_TURN transition, we compare
        # DB settings with agent settings and apply/restart as needed.
        if state == AgentState.USER_TURN:
            try:
                await self._apply_pending_settings(agent)
            except Exception as e:
                logger.error("Error applying pending settings for session %s: %s", agent.session_id, e)

        # The base class flushes pending choices through atomic acceptance.
        # Final title draining completes above, before registry removal.
        # Post-DEAD provider hook: cron auto-restart.
        if not self._completion_lifecycle_is_current(agent, guard):
            return
        if state == AgentState.DEAD:
            # Auto-restart crons for deaths nobody asked for.
            # ``agent.process_run is not None`` ⟹ the helper kept the row,
            # which for Claude Code means "this run still has active crons
            # to honour". Anything else (kept-then-deleted, deliberate stop,
            # early death before USER_TURN) clears the attribute via the
            # base's :meth:`_persist_process_run_transition`.
            if (
                agent.process_run is not None
                and agent.kill_reason not in _NO_CRON_RESTART_REASONS
                and settings.CRON_AUTO_RESTART
                and agent.session_id not in self._cron_restart_tasks
                and self._stop_event is not None
                and not self._stop_event.is_set()
            ):
                # Work that starts after a death is a new root: its own lane,
                # not the dead agent's (closed) one nor the caller's.
                task = thread_lane_task(
                    f"cron-restart:{agent.session_id[:8]}",
                    self._restart_crons_for_session(agent.session_id),
                    task_name=f"cron-restart-{agent.session_id}",
                )
                self._cron_restart_tasks[agent.session_id] = task
                logger.info(
                    "Launched runtime cron restart task for session %s (kill_reason=%s)",
                    agent.session_id, agent.kill_reason,
                )

    # ------------------------------------------------------------------
    # Cron expiry monitor
    # ------------------------------------------------------------------

    async def _run_cron_expiry_monitor(self) -> None:
        """Background task that detects recurring crons auto-deleted by the CLI at the end of their lifetime.

        Runs every 60 seconds. For each active agent, checks if any recurring crons
        have passed their computed expiry time (last_fire + jitter + margin).
        """
        logger.info("Cron expiry monitor started")

        while self._stop_event is not None and not self._stop_event.is_set():
            try:
                await self._check_expired_crons()
            except Exception as e:
                logger.error("Error in cron expiry monitor: %s", e, exc_info=True)

            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=self.CRON_EXPIRY_MONITOR_INTERVAL,
                )
            except TimeoutError:
                pass

        logger.info("Cron expiry monitor stopped")

    async def _check_expired_crons(self) -> None:
        """Give each eligible session one independently owned renewal."""
        for agent in tuple(self._agents.values()):
            if agent.state == AgentState.USER_TURN and agent.session_id not in self._cron_renewal_tasks:
                self._cron_renewal_tasks[agent.session_id] = thread_lane_task(
                    f"cron-renewal:{agent.session_id}", self._renew_expired_crons(agent),
                )

    async def _renew_expired_crons(self, agent) -> None:
        from twicc.core.models import SessionCron
        from twicc.providers.claude_code.cron_restart import _build_renewal_message

        sid = agent.session_id
        try:
            expired = await asyncio.to_thread(agent.get_expired_recurring_crons)
            if not expired:
                return
            async with session_move_gate.send_admission(sid, origin="cron_renewal") as ticket:
                if ticket.intercepted:
                    expired = await asyncio.to_thread(agent.get_expired_recurring_crons)
                if not expired or self.get_live_agent(sid) is not agent or agent.state != AgentState.USER_TURN:
                    return
                crons = [
                    {"cron_id": c.cron_id, "cron_expr": c.cron_expr, "recurring": c.recurring, "prompt": c.prompt}
                    for c in expired
                ]
                if await agent.send(_build_renewal_message(crons), keep_approve_block=True):
                    await run_under_db_write_lock(lambda: SessionCron.objects.filter(
                        pk__in=[c.pk for c in expired]).adelete())
        except Exception:
            logger.exception("Cron renewal failed for session %s", sid)
        finally:
            self._cron_renewal_tasks.pop(sid, None)

    # ------------------------------------------------------------------
    # Cron restart helpers
    # ------------------------------------------------------------------

    def _cancel_cron_restart_task(self, session_id: str) -> bool:
        """Cancel a running cron restart task for a session.

        Returns True if a task was cancelled, False if none existed.
        """
        task = self._cron_restart_tasks.pop(session_id, None)
        if task is not None and not task.done():
            # A task cancelled before its first step never runs its finally block.
            pending = self._pending_after_restart.get(session_id, {})
            self._finish_deferred_completion_handoff(pending.get("completion_token"))
            task.cancel()
            logger.info("Cancelled cron restart task for session %s", session_id)
            return True
        return False

    async def _restart_crons_for_session(self, session_id: str) -> None:
        """Launch infinite cron restart loop for a session that died at runtime.

        Thin wrapper around restart_session_crons() that handles task lifecycle
        (CancelledError, cleanup from _cron_restart_tasks dict).

        After successful cron restart, sends any pending content that was queued
        during a settings-triggered restart (user sent text + startup settings changes).
        """
        from twicc.providers.claude_code.cron_restart import restart_session_crons

        RUNTIME_INITIAL_DELAY = 10  # seconds before first attempt (let API recover)
        original = self._pending_after_restart.get(session_id, {})
        completion_token = original.get("completion_token")

        try:
            await restart_session_crons(
                session_id,
                stop_event=self._stop_event,
                initial_delay=RUNTIME_INITIAL_DELAY,
            )
            async with session_move_gate.send_admission(session_id, origin="settings_restart"):
                # After successful cron restart, send pending content if any
                pending = self._pending_after_restart.pop(session_id, None)
                # Attachments alone are a message too — never gate on text only.
                if pending and (
                    pending.get("text") or pending.get("images") or pending.get("documents")
                    or pending.get("content") is not None
                ):
                    agent = self._agents.get(session_id)
                    if agent and agent.state == AgentState.USER_TURN:
                        if pending.get("completion_origin") is not None and pending.get("completion_token") is not None:
                            agent._timeline_input_origins.setdefault(pending["completion_token"], pending["completion_origin"])
                        logger.info("Sending pending message after cron restart for session %s", session_id)
                        delivered = await agent.send(
                            pending["text"],
                            images=pending.get("images"),
                            documents=pending.get("documents"),
                            **_parked_content_kwargs(pending),
                        )
                        # Delivered now (this task never holds ``_lock``): release
                        # the parked composer refs (spec §6.1.4).
                        on_delivered = pending.get("on_delivered")
                        if delivered and on_delivered is not None:
                            on_delivered()
        except asyncio.CancelledError:
            logger.info("Cron restart task cancelled for session %s", session_id)
            raise
        except Exception as e:
            logger.error("Cron restart task failed for session %s: %s", session_id, e, exc_info=True)
        finally:
            if not original.get("move_owns_handoff"):
                self._finish_deferred_completion_handoff(completion_token)
            self._cron_restart_tasks.pop(session_id, None)
            # Drop any queued pending content too: if we got here without
            # successfully sending it (cancel/error/no-USER_TURN), we cannot
            # send it later — keeping the entry around would just leak and
            # potentially overwrite a future legitimate queue.
            self._pending_after_restart.pop(session_id, None)

    # ------------------------------------------------------------------
    # Cron persistence callbacks (passed to ClaudeCodeAgent)
    # ------------------------------------------------------------------

    async def _on_cron_created(
        self,
        session_id: str,
        cron_id: str,
        cron_expr: str,
        recurring: bool,
        prompt: str,
        created_at: datetime,
        next_fire: datetime,
        expires_at: datetime | None,
    ) -> None:
        """Persist a newly created cron job to the database and broadcast the update."""
        from twicc.core.enums import Provider
        from twicc.core.models import SessionCron

        # Associate cron with the current process run (if any)
        agent = self._agents.get(session_id)
        if agent is not None and agent.ephemeral:
            return
        process_run = agent.process_run if agent else None

        await run_under_db_write_lock(
            lambda: asyncio.to_thread(
                lambda: SessionCron.objects.create(
                    provider=Provider.CLAUDE_CODE.value,
                    cron_id=cron_id,
                    session_id=session_id,
                    process_run=process_run,
                    cron_expr=cron_expr,
                    recurring=recurring,
                    prompt=prompt,
                    created_at=created_at,
                    next_fire=next_fire,
                    expires_at=expires_at,
                )
            )
        )
        logger.info(
            "Persisted cron %s for session %s (process run: %s)",
            cron_id, session_id, process_run.pk if process_run else None,
        )
        await self._broadcast_agent_state(session_id)

    async def _on_cron_deleted(self, session_id: str, cron_id: str) -> None:
        """Delete a cron job from the database and broadcast the update."""
        from twicc.core.models import SessionCron

        agent = self._agents.get(session_id)
        if agent is not None and agent.ephemeral:
            return
        deleted, _ = await run_under_db_write_lock(
            lambda: asyncio.to_thread(
                lambda: SessionCron.objects.filter(cron_id=cron_id).delete()
            )
        )
        if deleted:
            logger.info("Deleted cron %s for session %s", cron_id, session_id)
        else:
            logger.debug("Cron %s not found in DB for session %s (may already be deleted)", cron_id, session_id)
        await self._broadcast_agent_state(session_id)

    @staticmethod
    async def _session_has_crons(agent: ClaudeCodeAgent) -> bool:
        """Check if an agent has active crons (via its ProcessRun)."""
        if agent.process_run is None:
            return False
        return await asyncio.to_thread(lambda: agent.process_run.crons.exists())

    # ------------------------------------------------------------------
    # Synthetic state broadcast (for restart "starting" notifications)
    # ------------------------------------------------------------------

    async def _restart_after_kill(self, session_id: str, project_id: str, cwd: str, text: str, **start) -> str:
        """Resume a session killed to apply startup settings, its STARTING already broadcast.

        The availability check runs before the kill; the one inside
        ``_start_agent`` is defence in depth. Should it ever refuse here, DEAD
        is broadcast so the UI does not stay on STARTING with no process.

        A start failure also clears STARTING. A waiting caller reports the
        failure; without one, the failure is notified here.
        """
        try:
            return await self._start_agent(session_id, project_id, cwd, text, resume=True, **start)
        except SessionUnavailableError:
            await self._broadcast_agent_state(session_id, project_id, AgentState.DEAD)
            raise
        except AgentStartError as failure:
            if start.get("report_start_failure", True):
                await self._broadcast_agent_state(session_id, project_id, AgentState.DEAD)
            else:
                await self._notify_automatic_start_failure(session_id, project_id, failure)
            raise

    async def _notify_automatic_start_failure(
        self, session_id: str, project_id: str, failure: SendDeliveryError,
    ) -> None:
        """Broadcast the DEAD state of an automatic launch that no caller waits for."""
        await self._broadcast_agent_state(
            session_id, project_id, AgentState.DEAD,
            error=str(failure), error_ui_message=failure.ui_message, kill_reason="error",
        )

    async def _broadcast_agent_state(
        self,
        session_id: str,
        project_id: str | None = None,
        override_state: AgentState | None = None,
        *,
        error: str | None = None,
        error_ui_message: dict | None = None,
        kill_reason: str | None = None,
    ) -> None:
        """Trigger an agent state broadcast for a session.

        When override_state is provided, broadcasts a synthetic AgentInfo with
        that state (useful for broadcasting "starting" after a kill) and the
        given error fields. Otherwise broadcasts the current agent state (used
        after cron changes).
        """
        if self._broadcast_callback is None:
            return
        try:
            if override_state is not None and project_id is not None:
                now = time.time()
                info = AgentInfo(
                    session_id=session_id,
                    project_id=project_id,
                    provider=ClaudeCodeAgent.provider,
                    state=override_state,
                    previous_state=None,
                    started_at=now,
                    state_changed_at=now,
                    last_activity=now,
                    error=error,
                    error_ui_message=error_ui_message,
                    kill_reason=kill_reason,
                )
                await self._broadcast_callback(info)
            else:
                agent = self._agents.get(session_id)
                if agent:
                    await self._broadcast_callback(agent.get_info())
        except Exception as e:
            logger.error("Error broadcasting agent state for session %s: %s", session_id, e)

    # ------------------------------------------------------------------
    # Settings hot-reload
    # ------------------------------------------------------------------

    # Delay before applying settings a background shell held back: the end of
    # a shell wakes the CLI up (a task notification), and the turn it may
    # start must win over a restart.
    DEFERRED_SETTINGS_GRACE_SECONDS: ClassVar[float] = 3.0

    async def _after_background_work_change(self, agent: BaseAgent) -> None:
        """Apply settings a background shell held back, once the last one ends.

        A startup-settings change made while shells run is deferred (a
        restart would kill them). When an idle agent's last shell ends, apply
        what is still pending — in its own task (the restart it may trigger
        must not run inside the agent's own publication task), after a grace
        delay, under the manager lock like any send, and only if the agent is
        still the live, idle, shell-less one.
        """
        if agent.state != AgentState.USER_TURN or agent.background_shell_count():
            return
        running = self._deferred_settings_tasks.get(agent.session_id)
        if running is not None and not running.done():
            if running.get_name() == self._deferred_settings_task_name(agent):
                return
            # A previous agent's task, still in its grace delay: it would find
            # the agent replaced and apply nothing. This agent's own check wins.
            running.cancel()

        async def _apply() -> None:
            try:
                await asyncio.sleep(self.DEFERRED_SETTINGS_GRACE_SECONDS)
                async with self._lock:
                    if (
                        self._agents.get(agent.session_id) is not agent
                        or agent.state != AgentState.USER_TURN
                        or agent.background_shell_count()
                    ):
                        return
                    await self._apply_pending_settings(agent)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(
                    "Error applying pending settings for session %s: %s", agent.session_id, e,
                )
            finally:
                current = self._deferred_settings_tasks.get(agent.session_id)
                if current is asyncio.current_task():
                    del self._deferred_settings_tasks[agent.session_id]

        self._deferred_settings_tasks[agent.session_id] = agent._spawn(
            _apply(), name=self._deferred_settings_task_name(agent),
        )

    @staticmethod
    def _deferred_settings_task_name(agent: BaseAgent) -> str:
        """Per-agent task name: a new agent on the same session is a new check."""
        return f"deferred-settings-{agent.session_id}-{id(agent)}"

    async def _apply_pending_settings(self, agent: ClaudeCodeAgent) -> None:
        async def recheck(shutdown):
            async with send_lane(agent.session_id), self._lock:
                if (not shutdown.is_set() and self.get_live_agent(agent.session_id) is agent
                        and agent.state == AgentState.USER_TURN):
                    # Re-enter admission in case a new move won the lane.
                    await self._apply_pending_settings(agent)

        def schedule_recheck(shutdown):
            if self.get_live_agent(agent.session_id) is agent:
                agent._spawn(recheck(shutdown), name=f"move-pending-settings-{agent.session_id}")

        with session_move_gate.maintenance_admission(agent.session_id, when_ready=schedule_recheck) as admitted:
            if admitted:
                await self._apply_pending_settings_now(agent)

    async def _apply_pending_settings_now(self, agent: ClaudeCodeAgent) -> None:
        """Check DB settings vs agent settings and apply/restart on USER_TURN.

        Called from _on_state_change when an agent transitions to USER_TURN.
        Compares the session's stored settings (potentially updated during
        ASSISTANT_TURN) with the agent's current settings.

        - Idle changes (model, context) → apply live via set_model()
        - Startup changes (effort, thinking, chrome) → kill + restart/cron restart
        - No changes → no-op
        """
        from twicc.core.models import Session
        from twicc.providers.helpers import AgentSettingCategory, AgentSettings, get_provider_helpers

        session = await asyncio.to_thread(
            Session.objects.filter(id=agent.session_id).first
        )
        if session is None:
            return

        provider_helpers = get_provider_helpers(Provider.CLAUDE_CODE)
        # Resolve effective settings (null → global synced default), then
        # enforce provider-specific capability rules
        requested_settings = provider_helpers.enforce_agent_settings_consistency(
            provider_helpers.resolve_agent_settings(
                AgentSettings.from_session(session),
            ),
        )

        requested_settings = self._settings_after_move(agent, requested_settings)
        applied = await self._hybrid_trust_clamped(agent, requested_settings)
        changes = provider_helpers.classify_agent_settings_changes(
            agent.agent_settings, applied,
            categories=self._settings_categories_for(agent),
        )
        if not any(changes.values()):
            return

        if agent.state != AgentState.USER_TURN:
            # The DB read above yielded: a turn may have started meanwhile
            # (a shell's end notification wakes the CLI up). It owns the
            # agent now; the next USER_TURN transition re-runs this.
            return

        if changes[AgentSettingCategory.STARTUP] and agent.background_shell_count():
            # A restart would kill the background shells: keep the startup
            # settings pending until the last one ends
            # (``_after_background_work_change`` re-runs this) or the process
            # is stopped. What needs no restart applies now.
            logger.info(
                "Pending startup settings for session %s (%s) wait for %d background shell(s)",
                agent.session_id, changes[AgentSettingCategory.STARTUP],
                agent.background_shell_count(),
            )
            if changes[AgentSettingCategory.LIVE] or changes[AgentSettingCategory.IDLE]:
                await agent.apply_live_settings(applied)
            return

        if changes[AgentSettingCategory.STARTUP]:
            # Startup settings changed → kill and let cron restart / pending handle it
            logger.info(
                "Pending startup settings for session %s (%s), killing agent on USER_TURN",
                agent.session_id, changes[AgentSettingCategory.STARTUP],
            )
            has_crons = await self._session_has_crons(agent)
            has_pending = agent.session_id in self._pending_after_restart
            will_restart = has_crons or has_pending
            project_id, cwd = agent.project_id, agent.cwd
            if will_restart:
                # Before the kill and the STARTING broadcast: the session's history
                # became unavailable, so the agent keeps running as it is and the
                # parked send (its refs go to the reaper) is dropped.
                try:
                    location = await self._check_session_writable(agent.session_id)
                except SessionUnavailableError as error:
                    self._pending_after_restart.pop(agent.session_id, None)
                    logger.info("Pending startup settings for session %s not applied: %s", agent.session_id, error)
                    return
                if location is not None:
                    project_id, directory = location
                    # An unconfigured destination follows the normal missing-directory refusal.
                    cwd = directory or ""
            # A stop for the pending approvals (spec 2026-11-23, section 4.1).
            await agent.note_interrupt_requested(stop=True)
            await agent.interrupt_or_kill(reason="apply-settings")
            if will_restart:
                await self._broadcast_agent_state(
                    agent.session_id, project_id, AgentState.STARTING,
                )
            # If no crons but has pending text → start directly
            if not has_crons and has_pending:
                pending = self._pending_after_restart.pop(agent.session_id)
                # Automatic even when it re-sends a parked user text; this path is also reached from
                # tasks with a stale context (a shell ending), so the marker is explicit here too.
                try:
                    with system_marker():
                        await self._restart_after_kill(
                            agent.session_id, project_id, cwd,
                            pending["text"], settings=requested_settings,
                            images=pending.get("images"), documents=pending.get("documents"),
                            report_start_failure=False,
                            **_parked_start_kwargs(pending),
                        )
                except AgentStartError:
                    # Already notified by _restart_after_kill. The parked refs go to the reaper.
                    return
                finally:
                    self._finish_deferred_completion_handoff(pending.get("completion_token"))
                # The callback only schedules a detached task, which never
                # takes ``_lock`` (held here by some callers).
                release = self._parked_release_after_start(agent.session_id, pending)
                if release is not None:
                    release()
        else:
            # Only live/idle changes → apply via SDK methods
            logger.info(
                "Applying live/idle settings for session %s (live=%s, idle=%s) on USER_TURN",
                agent.session_id,
                changes[AgentSettingCategory.LIVE],
                changes[AgentSettingCategory.IDLE],
            )
            await agent.apply_live_settings(applied)


def get_claude_code_agent_manager() -> ClaudeCodeAgentManager:
    """Return the Claude Code agent manager singleton from the registry.

    Thin convenience wrapper for Claude Code–specific call sites. The actual
    instance is owned by the global ``AgentManagerRegistry`` and shared with
    every provider-agnostic consumer.
    """
    # Lazy import to avoid an import cycle: the registry imports this module.
    from twicc.agent.registry import get_agent_manager_registry

    manager = get_agent_manager_registry().get(Provider.CLAUDE_CODE)
    return manager  # type: ignore[return-value]
