"""
Codex agent manager: tracks active Codex agents and creates new ones.

Codex settings are applied as per-turn overrides; Fast mode additionally uses
``thread/settings/update`` so Codex-owned continuations inherit its service tier.
The same RPC attaches canonical scratch/artifact roots after ``thread/start``.
Images are forwarded to the Codex SDK as ``ImageInput`` data URLs; documents
(PDF / TXT) have no Codex protocol equivalent and are silently dropped with a
warning. Approvals are routed through ``CodexAgent``'s sync ↔ async bridge
to the shared ``PendingRequest`` plumbing; the sandbox + approval policy come
from the user's ``permission_mode`` preset via :func:`resolve_codex_policy`
(see ``permission_modes.py``).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from typing import TYPE_CHECKING, Any, ClassVar
from uuid import uuid4

from asgiref.sync import sync_to_async
from openai_codex.generated.v2_all import ApprovalsReviewer, ConfigReadResponse, SandboxMode

from twicc.agent import AgentState, BaseAgent, BaseAgentManager, SendDeliveryError
from twicc.agent.semantic_types import ShellExitEvidence
from twicc.agent.work_dirs import resolve_and_create_work_dirs
from twicc.context_injection import inject_context
from twicc.core.enums import Provider
from twicc.core.ui_messages import ui_message
from twicc.logging_context import provider_log_context
from twicc.paths import EPHEMERAL_RUN_ENV, EPHEMERAL_RUN_VALUE
from twicc.pending_session_attributes import get_pending_session_attributes
from twicc.providers.helpers import AgentSettings, get_provider_helpers

from ..bin import make_codex_config
from ..client_ids import ORIGIN_CODES, admission_instant, build_client_id, client_boundary, parse_client_id
from ..migration_gate import gate_for, wake_migration_scheduler
from ..permission_modes import resolve_codex_policy, resolve_codex_turn_overrides
from ..provider_errors import CodexUiRuntimeError
from ..sdk_wrappers import TwiccAsyncCodex, service_tier_from_fast_mode
from .agent import CodexAgent, command_processes_may_run
from .hardcoded_commands import HardcodedCommand, parse_hardcoded_command
from .sdk_logger import attach_stderr_logging

if TYPE_CHECKING:
    from twicc.core.services.attachments.types import AttachmentContent, AttachmentPlan, PreparedAttachments

logger = logging.getLogger(__name__)

# Delay before re-pushing a resumed session's title to Codex, giving the first
# turn's append (which re-derives ``threads.title`` from the first user message)
# time to land — pushing earlier would be overwritten. Matches the rename
# verify's delay.
_RESUME_TITLE_REPUSH_DELAY = 5.0

# Codex multi-agent v2 caps the agent tree at 4 threads by default — the root
# counts, so only 3 subagents — and a finished subagent with queued mail is not
# evicted to make room. 9 allows 8 subagents. Override with the environment
# variable below (same unit: root included).
_CODEX_MAX_AGENT_THREADS_ENV = "TWICC_CODEX_MAX_AGENT_THREADS"
_CODEX_MAX_AGENT_THREADS_DEFAULT = 9


def _content_kwargs(content: AttachmentContent | None) -> dict[str, AttachmentContent]:
    """The ``content`` kwarg of a send, or nothing: legacy sends keep their exact calls."""
    return {"content": content} if content is not None else {}


def _selects_batches(async_questions: object) -> bool:
    """``async_questions`` selects at least one batch (a non-empty ``batch_ids`` list)."""
    if not isinstance(async_questions, dict):
        return False
    batch_ids = async_questions.get("batch_ids")
    return isinstance(batch_ids, list) and bool(batch_ids)


def _finish_initial_attachments(
    prepared: PreparedAttachments | None, canonical_id: str, text: str,
) -> AttachmentContent | None:
    """Finish the prepared composer attachments for the canonical thread id, or ``None``.

    Runs on the loop: the finish step only does same-filesystem claims and
    small marker writes (spec §7.1). Raises ``SendDeliveryError``.
    """
    if prepared is None:
        return None
    from twicc.core.services.attachments import committer

    return committer.finish_attachments(prepared, session_id=canonical_id, text=text)


def _input_entered(completion_admission: dict | None, submission: dict | None) -> None:
    """The input is about to reach the agent (``agent.send`` or ``_start_agent``): it may leave from now on.

    Before this point a failure or a cancellation proves that the input never left.
    """
    if completion_admission is not None:
        completion_admission["entered"] = True
    if submission is not None:
        submission["input_entered"] = True


class CodexAgentManager(BaseAgentManager):
    """Manages all active Codex agents.

    Mirrors the public surface of :class:`ClaudeCodeAgentManager` (the
    methods ``asgi._handle_send_message`` calls into), applying supported
    live settings to the next turn and persisting Fast mode on the thread for
    Codex-owned continuations.

    Typical usage::

        manager = CodexAgentManager()

        # Send a message to an existing session
        await manager.send_to_session(session_id, project_id, cwd, "Hi", settings=...)

        # Create a new session (Codex mints its own canonical id)
        await manager.create_session(draft_id, project_id, cwd, "Hi", settings=...)
    """

    provider: ClassVar[Provider] = Provider.CODEX

    # ------------------------------------------------------------------
    # State-change hook — post-resume title re-assert (Codex-only)
    # ------------------------------------------------------------------

    async def _on_state_change(self, agent: BaseAgent) -> None:
        """Base lifecycle, plus a Codex-only post-resume title re-assert.

        The base skeleton handles every generic transition and the draft
        pending-title flush on ``ASSISTANT_TURN``. On top of that, a *resumed*
        Codex thread needs :meth:`_reassert_codex_title_after_resume` to defend
        its title against the app-server re-deriving ``threads.title`` from the
        first user message on the first turn (see that method and
        :mod:`twicc.providers.codex.titles`).
        """
        guard = self._completion_lifecycle_guard(agent)
        if getattr(agent, "ephemeral", False):
            await super()._on_state_change(agent)
            return
        await super()._on_state_change(agent)
        if not self._completion_lifecycle_is_current(agent, guard):
            return
        state = agent.get_info().state
        if state == AgentState.DEAD:
            wake_migration_scheduler()
            return
        if state != AgentState.ASSISTANT_TURN:
            return
        # Only a (cold) resume can be clobbered: a brand-new session derives its
        # title from the first message for the first time, which is correct.
        if not getattr(agent, "_resumed", False):
            return
        # One-shot per agent run — only the first turn re-derives the title; a
        # later cold resume gets a fresh agent instance, re-arming this flag.
        if getattr(agent, "_codex_title_reasserted", False):
            return
        agent._codex_title_reasserted = True
        await self._reassert_codex_title_after_resume(agent)

    async def _reassert_codex_title_after_resume(self, agent: BaseAgent) -> None:
        """Schedule a post-delay re-push of ``Session.title`` to Codex.

        Codex (0.136 → main) re-derives ``threads.title`` from the first user
        message on every cold resume: ``ThreadMetadataSync`` resets its
        in-memory ``title_seen`` per process and carries no "custom title"
        flag, so a curated name set via ``thread/name/set`` is silently
        reverted on the first turn's append. TwiCC keeps its own
        ``Session.title`` during live sync, but the Codex side — and any
        other client or future recovery — would lose the name. So once the
        first turn has run, we push our title back.

        Skipped when a draft-title flush or another title task is already
        converging on this session (the rename path covers those).
        """
        from twicc.core.models import Session
        from twicc.pending_titles import get_pending_title

        guard = self._completion_lifecycle_guard(agent)
        session_id = agent.session_id
        if (
            get_pending_title(session_id)
            or session_id in self._pending_title_retry_tasks
            or session_id in self._pending_title_verify_tasks
        ):
            return

        title = await sync_to_async(
            lambda: Session.objects.filter(id=session_id)
            .values_list("title", flat=True)
            .first()
        )()
        if not title or not self._completion_lifecycle_is_current(agent, guard):
            return

        task = agent._spawn(
            self._repush_codex_title_after_delay(session_id),
            name=f"codex-resume-title-reassert-{session_id}",
        )
        self._pending_title_verify_tasks[session_id] = task

    async def _repush_codex_title_after_delay(self, session_id: str) -> None:
        """Sleep, then publish the current session title as the Codex thread name.

        The first turn after a cold resume re-derives ``threads.title``
        deterministically, so we skip the read-back verify and push our title
        directly — one ``thread/name/set`` round-trip instead of the verify's
        read-then-maybe-write two. The delay lets that re-derivation land first;
        pushing earlier would be overwritten (``title_seen`` only latches once
        the first append has been observed).

        Read after the delay so an automatic or manual rename during the wait
        wins. If a newer title arrives during the SDK write, publish it too.

        One-shot: self-cleans from ``_pending_title_verify_tasks`` and is
        cancelled if the agent dies before the delay elapses
        (:meth:`BaseAgentManager._cancel_pending_title_verify`).
        """
        from twicc.core.models import Session

        with provider_log_context(self.provider):
            try:
                await asyncio.sleep(_RESUME_TITLE_REPUSH_DELAY)
                titles = Session.objects.filter(id=session_id).values_list("title", flat=True)
                title = await titles.afirst()
                while title:
                    await get_provider_helpers(self.provider).rename_session(session_id, title)
                    logger.info(
                        "Codex post-resume title re-push for session %s: %r",
                        session_id, title,
                    )
                    current_title = await titles.afirst()
                    if current_title == title:
                        break
                    title = current_title
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(
                    "Codex post-resume title re-push failed for session %s: %s",
                    session_id, e,
                )
            finally:
                self._pending_title_verify_tasks.pop(session_id, None)

    # ------------------------------------------------------------------
    # Public API (Codex-specific signatures)
    # ------------------------------------------------------------------

    @staticmethod
    def _warn_about_documents(session_id: str, documents: list[dict] | None) -> None:
        """Defensive log when the frontend ships ``documents`` to a Codex session.

        The web composer sends staged attachment refs, never legacy
        ``documents`` (spec 2026-10-03 §8), so reaching this point means a
        legacy snapshot retried on Codex or a custom WebSocket client.
        Either way, Codex has no protocol for legacy PDF / TXT blocks, so we
        drop them and surface the discrepancy to the logs rather than
        failing the whole turn.
        """
        if documents:
            logger.warning(
                "Codex session %s received %d document attachment(s); "
                "Codex has no protocol for documents — dropping them silently.",
                session_id, len(documents),
            )

    @staticmethod
    def _refuse_attachments_with_command(text: str) -> None:
        """Composer attachments never ride a hardcoded command (spec §6.6).

        The planner refuses this already; repeated here, before anything is
        promoted, because the command path has no content to carry them.
        """
        if parse_hardcoded_command(text) is not None:
            from twicc.core.services.attachments.planner import ERROR_WITH_COMMAND

            raise SendDeliveryError("Attachments cannot be sent with a command", code=ERROR_WITH_COMMAND,
                                    ui_message=ui_message("backend.codex.attachmentsWithCommand"))

    def _send_gate(self, session_id: str) -> contextlib.AbstractAsyncContextManager:
        """Same order as ``send_to_session``: the migration gate, then the lock."""
        return gate_for(session_id)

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
        attachment_plan: AttachmentPlan | None = None,
        async_questions: dict | None = None,
        request_id: str | None = None,
        send_origin: str = "internal",
        completion_token: str | None = None,
        completion_cursor: int | None = None,
        completion_admission: dict | None = None,
        keep_auto_resume: bool = False,
    ) -> bool:
        """Serialize admission, delivery and acceptance with rollout migration.

        ``completion_admission`` receives a command cursor inside the gate and
        manager lock, before dispatch. It creates no human-input association.

        ``attachment_plan`` (composer attachments) is committed here, at entry:
        before the rollout-migration gate, the manager ``_lock`` and the
        hardcoded-command dispatch (spec §7.1). A hardcoded command never
        carries attachments (``attachments_with_command``, refused before
        anything is promoted). A commit error propagates as
        ``SendDeliveryError`` and nothing is sent.
        """

        from twicc.agent.session_move_gate import before_provider_admission, current_ticket

        ticket = current_ticket(session_id)
        if ticket and ticket.moved and ticket.permission_mode is not None:
            # The incoming settings snapshot predates the move. Keep the
            # effective source/destination floor negotiated on this thread.
            settings = settings._replace(permission_mode=ticket.permission_mode)

        # A send with content means someone took over: drop any auto-resume
        # series (design 2026-12-02 §4.6). A settings-only send (empty text)
        # keeps it; the fire passes ``keep_auto_resume``.
        if not keep_auto_resume and (text or images or documents or (attachment_plan and attachment_plan.entries)):
            from twicc.agent import auto_resume
            auto_resume.cancel_for_send(session_id)

        completion_kwargs = {}
        input_admission = {"entered": False}
        await self._wait_for_rehome_stop(session_id)
        await self._restore_session_folder(project_id, cwd)
        before_provider_admission(session_id)
        staged_agent = self._agents.get(session_id)
        has_input = (parse_hardcoded_command(text) is None and (
            bool(text) or bool(images) or bool(isinstance(async_questions, dict) and async_questions.get("answers"))
            or bool(attachment_plan and attachment_plan.entries)))
        if has_input and (completion_token is not None or completion_cursor is not None
                          or isinstance(staged_agent, BaseAgent)):
            completion_token = completion_token or str(uuid4())
            completion_kwargs = {"completion_token": completion_token, "completion_cursor": completion_cursor,
                                 "_completion_admission": input_admission}
            if staged_agent is not None and staged_agent.state != AgentState.DEAD:
                self._check_ephemeral_readonly(session_id)
                if completion_cursor is not None:
                    staged_agent._completion_source_floor = completion_cursor
                staged_agent._completion_input_pending(completion_token, staged=True)
        if completion_admission is not None and parse_hardcoded_command(text) is not None:
            completion_kwargs["_completion_admission"] = completion_admission
        try:
            self._check_ephemeral_readonly(session_id)
            content = None
            if attachment_plan is not None and attachment_plan.entries:
                self._refuse_attachments_with_command(text)
                content = await self._commit_attachment_plan(attachment_plan, session_id=session_id, text=text)
            async with self._send_lock(session_id, gate_for(session_id)):
                if content is None:
                    before_provider_admission(session_id)
                delivered = await self._send_to_session_under_gate(
                    session_id,
                    project_id,
                    cwd,
                    text,
                    settings,
                    images=images,
                    documents=documents,
                    async_questions=async_questions,
                    request_id=request_id,
                    send_origin=send_origin,
                    **_content_kwargs(content), **completion_kwargs,
                )
                if (staged_agent is not None and completion_token is not None and has_input
                        and not input_admission["entered"]):
                    staged_agent._completion_input_settled(completion_token, "rejected")
                return delivered
        except BaseException as exc:
            if staged_agent is not None and completion_token is not None and has_input:
                from .agent import question_send_failure_status

                status = question_send_failure_status(exc) if input_admission["entered"] else "rejected"
                staged_agent._completion_input_settled(completion_token, status)
            raise

    async def reconcile_question_sends(self, session_id: str, request_ids: list[str]) -> dict:
        """The delivery status of UI sends, from memory: no read, no writer lock, no provider call.

        Under the session gate: a send is prepared under the same gate and the live set changes at its
        commit, so an id absent from memory is final (it is fenced, ``not_admitted``). Only the source
        line settles a ``prepared``/``uncertain`` send (design §5.10, D21).
        """
        from twicc.core.services.async_questions import reconcile_from_memory

        async with gate_for(session_id):
            return reconcile_from_memory(session_id, request_ids)

    async def dismiss_async_question(self, session_id: str, item_id: str, *, request_id: str) -> dict:
        """Dismiss under the same gate as send admission and SDK delivery."""
        from twicc.core.services.async_questions import dismiss_question_batch
        from twicc.providers.db_writer import run_under_db_write_lock

        async with gate_for(session_id):
            try:
                return await run_under_db_write_lock(lambda: sync_to_async(dismiss_question_batch)(
                    session_id, item_id, request_id=request_id,
                ))
            except ValueError as exc:
                raise SendDeliveryError(str(exc), code=str(exc), ui_message=getattr(exc, "ui_message", None)) from exc

    @staticmethod
    async def _reject_cancelled_prepare(session_id: str, request_id: str) -> None:
        """A send cancelled while its prepare ran: its input never left, so a stored prepare is rejected.

        The prepare may have committed before the cancellation reached the send path (the writer lock
        waits for it), and no delivery started. The ``rejected`` outcome removes the stored send at once
        (design §5.9); a prepare that never committed stored nothing, and the memory gate skips the write.
        """
        from twicc.core.services.async_questions import record_send_outcome, send_outcome_needs_write
        from twicc.providers.db_writer import run_under_db_write_lock

        submission = {"request_id": request_id, "recorded": True}
        try:
            if send_outcome_needs_write(session_id, submission, "rejected"):
                await run_under_db_write_lock(lambda: sync_to_async(record_send_outcome)(
                    session_id, submission, "rejected",
                ))
        except Exception:
            logger.exception("Cannot reject the cancelled Codex structured send of %s", session_id)

    async def _send_to_session_under_gate(
        self, session_id: str, project_id: str, cwd: str, text: str, settings: AgentSettings,
        *, images: list[dict] | None = None, documents: list[dict] | None = None,
        async_questions: dict | None = None, request_id: str | None = None, send_origin: str = "internal",
        content: AttachmentContent | None = None,
        completion_token: str | None = None,
        completion_cursor: int | None = None,
        _completion_admission: dict | None = None,
    ) -> bool:
        """Admit a send under the session gate, then call the ordinary send implementation.

        Every send with input gets its TwiCC client id here, at its admission (design §5.3). Only a
        structured send (``async_questions`` with selected batches, or with ready batches) is stored
        before its delivery; a plain send builds its ``submission`` in memory and reads nothing (§5.5).
        Fences and repeated request ids are decided from the live set. A structured send is marked in
        flight from just before its prepare until this path ends, on every route, still under the session
        gate; the end of the mark runs its end check (design §5.5). Its outcome writes are decided in
        memory first (``send_outcome_needs_write``).

        ``content`` (committed composer attachments) carries the raw user text;
        once the question answers are folded into the final text, the content's
        ``user_text`` is replaced by that final text, so the turn input stays
        ``native parts, manifest, folded user text`` with the answers inside the
        user text (never a second copy).
        """
        from twicc.core.services import question_live_set
        from twicc.core.services.async_questions import (
            prepare_question_send,
            record_send_outcome,
            send_outcome_needs_write,
        )
        from twicc.providers.db_writer import run_under_db_write_lock

        from ..async_questions import validate_question_answers

        completion_kwargs = {}
        if completion_token is not None or completion_cursor is not None:
            completion_kwargs = {"completion_token": completion_token, "completion_cursor": completion_cursor}
        if _completion_admission is not None:
            completion_kwargs["_completion_admission"] = _completion_admission
        command = parse_hardcoded_command(text)
        if command is not None:
            if async_questions is not None and (
                not isinstance(async_questions, dict) or async_questions.get("answers")
            ):
                raise SendDeliveryError("Question answers cannot accompany a command", code="async_questions_command",
                                        ui_message=ui_message("backend.codex.questionAnswersWithCommand"))
            return await self._deliver_to_session_under_gate(
                session_id, project_id, cwd, text, settings, images=images, documents=documents,
                **_content_kwargs(content), **completion_kwargs,
            )
        has_answers = isinstance(async_questions, dict) and bool(async_questions.get("answers"))
        if not text and not images and not documents and not has_answers and content is None:
            if async_questions is not None:
                # Validate structured empty submissions from memory, without recording a boundary.
                try:
                    validate_question_answers(question_live_set.memory_snapshot(session_id), async_questions)
                except ValueError as exc:
                    raise SendDeliveryError(str(exc), code=str(exc), ui_message=getattr(exc, "ui_message", None)) from exc
            return await self._deliver_to_session_under_gate(
                session_id, project_id, cwd, text, settings, images=images, documents=documents,
                **_content_kwargs(content), **completion_kwargs,
            )
        request_id = request_id or str(uuid4())
        if not isinstance(request_id, str) or not request_id.strip() or send_origin not in ORIGIN_CODES:
            raise SendDeliveryError("async_questions_invalid", code="async_questions_invalid",
                                    ui_message=ui_message("backend.questions.invalid"))
        admitted = admission_instant()
        client_id = build_client_id(send_origin, admitted, request_id)
        # Decided in memory (the live set): a fenced id, then a stored structured send with this id.
        if question_live_set.is_fenced(session_id, request_id):
            raise SendDeliveryError("async_questions_not_admitted", code="async_questions_not_admitted",
                                    ui_message=ui_message("backend.questions.not_admitted"))
        stored_status = question_live_set.send_status(session_id, request_id)
        if stored_status == "accepted":
            return True
        if stored_status is None and send_origin == "human" and _selects_batches(async_questions) and (
            question_live_set.request_proved_accepted(session_id, request_id)
        ):
            # A duplicate frame of a removed accepted structured send: its tombstone proves it, so no read
            # and no ``async_questions_stale``. A plain send, or one with an empty ``batch_ids``, resolved no
            # batch by its selection and is delivered again (design §5.5, D3).
            return True
        if stored_status in {"prepared", "uncertain"}:
            # Its input can have reached Codex: only its source line settles it.
            raise SendDeliveryError("Delivery remains unresolved", code="send_uncertain",
                                    ui_message=ui_message("backend.codex.deliveryUnresolved"))
        submission = None
        in_flight = False
        try:
            if async_questions is not None:
                if send_origin != "human":
                    raise SendDeliveryError("async_questions_invalid", code="async_questions_invalid",
                                            ui_message=ui_message("backend.questions.invalid"))
                try:
                    snapshot = question_live_set.memory_snapshot(session_id)
                    validate_question_answers(snapshot, async_questions)
                    # An empty selection excludes every ready batch: structured only when one is ready.
                    if async_questions["batch_ids"] or snapshot["batches"]:
                        # Marked before the prepare: a cancellation after the prepare committed still
                        # ends the mark and runs the end check (a send that was never stored is a no-op).
                        question_live_set.mark_in_flight(session_id, request_id)
                        in_flight = True
                        try:
                            prepared = await run_under_db_write_lock(lambda: sync_to_async(prepare_question_send)(
                                session_id, text, async_questions, request_id=request_id, client_id=client_id,
                                at=admitted.isoformat(),
                            ))
                        except asyncio.CancelledError:
                            await self._reject_cancelled_prepare(session_id, request_id)
                            raise
                        text = prepared.text
                        submission = {**prepared.submission, "recorded": True, "origin": "human"}
                        if content is not None:
                            content = content._replace(user_text=text)
                except ValueError as exc:
                    raise SendDeliveryError(str(exc), code=str(exc), ui_message=getattr(exc, "ui_message", None)) from exc
            if submission is None:
                # A plain send: nothing stored, its line carries its origin and admission (§5.3).
                submission = {
                    "request_id": request_id,
                    "client_message_id": client_id,
                    "origin": send_origin,
                    "boundary": client_boundary(parse_client_id(client_id)),
                    "recorded": False,
                }

            async def record_outcome(status: str) -> None:
                # Decided in memory first; ``submission`` is the original dict (``outcome_applied`` lands on it).
                if send_outcome_needs_write(session_id, submission, status):
                    await run_under_db_write_lock(lambda: sync_to_async(record_send_outcome)(
                        session_id, submission, status,
                    ))

            try:
                delivered = await self._deliver_to_session_under_gate(
                    session_id, project_id, cwd, text, settings,
                    images=images, documents=documents, submission=submission, **_content_kwargs(content), **completion_kwargs,
                )
                if submission.get("_delivery_future") is not None:
                    delivered = await submission["_delivery_future"]
                # A scheduled delivery writes its outcome from the agent's turn task only.
                if not submission.get("scheduled"):
                    await record_outcome("accepted" if delivered else "rejected")
                return delivered
            except BaseException as exc:
                from .agent import question_send_failure_status

                if isinstance(exc, asyncio.CancelledError) and submission.get("_delivery_task") is not None:
                    submission["_delivery_task"].cancel()
                    await asyncio.gather(submission["_delivery_task"], return_exceptions=True)
                # Ruling B2-1: a structured send that failed or was cancelled before its submission reached
                # the agent never left: ``rejected`` removes it, instead of a ``prepared`` send kept forever.
                failed_before_entry = submission.get("recorded") and not submission.get("input_entered")
                status = ("rejected" if (_completion_admission is not None and not _completion_admission["entered"])
                          or failed_before_entry
                          else "uncertain" if submission.get("provider_delivered") else question_send_failure_status(exc))
                try:
                    await record_outcome(status)
                except Exception:
                    logger.exception("Cannot persist Codex delivery outcome for %s", session_id)
                    status = "uncertain"
                if status == "uncertain" and not isinstance(exc, asyncio.CancelledError):
                    raise SendDeliveryError("Message delivery remains unresolved; do not retry", code="send_uncertain",
                                            ui_message=ui_message("backend.codex.deliveryUncertain")) from exc
                raise
        finally:
            if in_flight:
                # Still under the session gate, after the last outcome write of the send path.
                question_live_set.end_in_flight(session_id, request_id)

    async def _deliver_to_session_under_gate(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        text: str,
        settings: AgentSettings,
        *,
        images: list[dict] | None = None,
        documents: list[dict] | None = None,
        content: AttachmentContent | None = None,
        submission: dict | None = None,
        completion_token: str | None = None,
        completion_cursor: int | None = None,
        _completion_admission: dict | None = None,
    ) -> bool:
        """Send a message to an existing session.

        Routes based on the live agent's state:

        - No agent (or DEAD agent): resume the canonical thread.
        - ``USER_TURN``: schedule a new turn via ``agent.send``.
        - ``ASSISTANT_TURN``: steer the active turn — refresh the agent
          settings bundle for the next ``_run_turn`` and forward to
          ``agent.send``, which routes to ``turn_handle.steer`` (or, when
          the agent is parked in the subagent hold with no active turn,
          breaks the hold and opens a real turn).
        - ``STARTING``: refuse — safety net only; in practice the state has
          flipped to ``ASSISTANT_TURN`` by the time ``_start_agent`` returns.

        ``images`` are forwarded to the SDK as ``ImageInput`` data URLs;
        ``documents`` are dropped with a warning (Codex protocol has no
        equivalent input block). ``content`` is the committed composer
        attachments (already finished by ``send_to_session``): it counts as
        content at every gate and goes to ``agent.send`` or the resume start.

        Returns ``True`` when a message (or hardcoded command) was accepted
        for delivery, so the WS layer can emit a delivery ack; ``False`` for
        a settings-only update with nothing to send.
        """
        completion_kwargs = {}
        if completion_token is not None or completion_cursor is not None:
            completion_kwargs = {"completion_token": completion_token, "completion_cursor": completion_cursor}
        self._warn_about_documents(session_id, documents)

        # Hardcoded slash commands (e.g. ``/compact``) are captured here — the
        # single convergence point every send path funnels through (WS, CLI
        # ``send-message`` drop-file, …) — and routed to a direct SDK action
        # instead of becoming a turn. The App Server gives ``/`` no meaning
        # (slash commands live in the interactive TUI, which never runs here),
        # so this is collision-free; parsing is a cheap pure check run before
        # the lock.
        command = parse_hardcoded_command(text)

        async with self._lock:
            self._check_ephemeral_readonly(session_id)
            if command is None and completion_cursor is None and completion_kwargs:
                completion_cursor = await self._completion_admission_cursor(session_id)
                completion_kwargs["completion_cursor"] = completion_cursor
            if command is not None:
                if _completion_admission is not None:
                    _completion_admission["cursor"] = await self._completion_admission_cursor(session_id)
                await self._dispatch_hardcoded_command(
                    session_id, project_id, cwd, command, settings,
                )
                # Command was dispatched (it may produce no user_message line);
                # ack it so its in-flight snapshot is dropped rather than later
                # mis-audited as undelivered.
                return True

            if session_id in self._agents:
                agent = self._agents[session_id]

                if agent.state == AgentState.DEAD:
                    logger.debug(
                        "Removing dead agent for session %s before resume",
                        session_id,
                    )
                    del self._agents[session_id]

                elif agent.state == AgentState.USER_TURN:
                    if not text and not images and content is None:
                        # Settings-only update with no turn to open. Refresh the
                        # bundle now; ``apply_agent_settings`` also persists a
                        # changed Fast tier for Codex-owned continuations.
                        await agent.apply_agent_settings(settings)
                        return False
                    # Refresh the bundle on the live agent so the upcoming turn picks
                    # up any field changed since creation. ``CodexAgent._run_turn``
                    # reads ``effort``, ``permission_mode``, ``selected_model`` and
                    # ``fast_mode`` off
                    # ``agent_settings`` on every ``thread.turn`` call, so changing
                    # the picker mid-session takes effect on the NEXT turn (this one).
                    old_settings = agent.agent_settings
                    logger.debug(
                        "Codex live settings update: session=%s "
                        "permission_mode=%r->%r effort=%r->%r "
                        "selected_model=%r->%r fast_mode=%r->%r",
                        session_id,
                        old_settings.permission_mode, settings.permission_mode,
                        old_settings.effort, settings.effort,
                        old_settings.selected_model, settings.selected_model,
                        old_settings.fast_mode, settings.fast_mode,
                    )
                    await agent.apply_agent_settings(settings)
                    _input_entered(_completion_admission, submission)
                    return await agent.send(
                        text, images=images, **({"submission": submission} if submission else {}),
                        **_content_kwargs(content), **completion_kwargs,
                    )

                elif agent.state == AgentState.ASSISTANT_TURN:
                    if not text and not images and content is None:
                        # Settings-only update during an active turn. Refresh
                        # the bundle so the NEXT turn picks up the new picker
                        # values; nothing to steer.
                        await agent.apply_agent_settings(settings)
                        return False
                    # Steer: refresh the bundle (the active turn keeps the
                    # policy it was started with — ``turn/steer`` has no
                    # override knobs, the new values land on the next
                    # ``_run_turn``), then forward to ``agent.send`` which
                    # detects ``ASSISTANT_TURN`` and routes to
                    # ``turn_handle.steer`` instead of scheduling a new turn.
                    old_settings = agent.agent_settings
                    logger.debug(
                        "Codex live settings update during active turn (steer): "
                        "session=%s permission_mode=%r->%r effort=%r->%r "
                        "selected_model=%r->%r fast_mode=%r->%r",
                        session_id,
                        old_settings.permission_mode, settings.permission_mode,
                        old_settings.effort, settings.effort,
                        old_settings.selected_model, settings.selected_model,
                        old_settings.fast_mode, settings.fast_mode,
                    )
                    await agent.apply_agent_settings(settings)
                    _input_entered(_completion_admission, submission)
                    return await agent.send(
                        text, images=images, **({"submission": submission} if submission else {}),
                        **_content_kwargs(content), **completion_kwargs,
                    )

                else:
                    raise SendDeliveryError(
                        f"Cannot send message: agent is in state {agent.state}",
                        code="agent_starting",
                        ui_message=ui_message("backend.codex.agentStateCannotSend", {"state": str(agent.state)}),
                    )

            # No live agent — text, at least one image, or composer attachment
            # content is required to spin one up.
            if not text and not images and content is None:
                raise CodexUiRuntimeError("Cannot start a new agent without a message", "backend.codex.messageRequired")

            _input_entered(_completion_admission, submission)
            await self._start_agent(
                session_id, project_id, cwd, text, resume=True,
                settings=settings, images=images, **({"submission": submission} if submission else {}),
                **_content_kwargs(content), **completion_kwargs,
            )
            return True

    async def _dispatch_hardcoded_command(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        command: HardcodedCommand,
        settings: AgentSettings,
    ) -> None:
        """Route a captured hardcoded command to its SDK action.

        Must be called while holding ``self._lock``.

        - Live, idle agent (``USER_TURN``): run the command on it directly.
        - Live in a ``/goal`` continuation (synthetic ``ASSISTANT_TURN``, see
          ``CodexAgent._goal_continuation_active``): let a ``/goal`` through —
          TwiCC isn't driving that turn and the goal RPCs work mid-continuation
          (set steers it in place per ``_set_goal``, clear stops it). ``/compact``
          there, and anything during a real working turn, stays refused.
        - Live but otherwise busy (real ``ASSISTANT_TURN`` / ``STARTING``):
          refuse — the ``RuntimeError`` surfaces to the caller (the WS handler
          turns it into an ``error`` frame).
        - No agent (or ``DEAD``): resume the thread WITHOUT scheduling a turn
          (``_start_agent`` with empty text + ``command=…``), then run it.
          Mirrors Claude Code, where ``/compact`` on a cold session wakes it.
        """
        logger.info(
            "Codex hardcoded command /%s for session %s (args=%r)",
            command.name, session_id, command.args,
        )
        agent = self._agents.get(session_id)

        if agent is not None and agent.state != AgentState.DEAD:
            # A ``/goal`` continuation parks the agent in a synthetic
            # ASSISTANT_TURN that TwiCC does NOT drive; the goal RPCs still work
            # there (set steers the running turn in place, clear stops it), so a
            # ``/goal`` is allowed. The subagent hold parks the agent the same
            # way with NO turn at all — the thread is as idle as in USER_TURN,
            # so every hardcoded command works there (a ``/compact`` during a
            # long verification must not be refused; its settle re-arms the
            # hold). Everything else while busy — a real working turn, or
            # ``/compact`` mid-goal-continuation — is still refused.
            busy = agent.state != AgentState.USER_TURN
            allowed_while_busy = (
                (command.name == "goal" and agent.in_goal_continuation())
                or agent.provider_idle()
            )
            if busy and not allowed_while_busy:
                raise CodexUiRuntimeError(
                    f"Cannot run /{command.name} while the assistant is working",
                    "backend.codex.commandWhileWorking", {"command": command.name},
                )
            await agent.apply_agent_settings(settings)
            await agent.run_hardcoded_command(command)
            return

        # No live agent (or a dead one to replace): wake the thread in resume
        # mode with no initial turn and let ``agent.start`` run the command
        # once the (already-resumed) thread is live.
        if agent is not None:
            del self._agents[session_id]

        await self._start_agent(
            session_id, project_id, cwd, "", resume=True,
            settings=settings, command=command,
        )

    async def notify_compacted(self, session_id: str) -> None:
        """Relay a "session compacted" signal from the watcher to a live agent.

        Neutral relay: the watcher detected a ``COMPACT_SUMMARY`` line and
        tells us, without knowing whether the compaction was manual or
        automatic. We forward to the agent if one is live; the agent alone
        decides — via its ``_manual_compaction`` flag — whether to act (end a
        manual ``/compact``'s ``ASSISTANT_TURN``) or ignore it (an
        auto-compaction it did not trigger). No live agent → no-op.
        """
        agent = self._agents.get(session_id)
        if agent is None:
            return
        await agent.notify_compacted()

    async def notify_subagents_stopped(
        self, session_id: str, agent_ids: list[str],
    ) -> None:
        """Relay a "these subagents finished" signal from the watcher.

        Fired when a live batch's stop step closed a run of subagents of the
        tree rooted at ``session_id`` and they no longer run. The root's SDK
        stream carries a ``completed`` item for most run ends, but not for
        every one (a ``FINAL_ANSWER`` only, a child's own turn end, an owner
        abort), so this relay is the reliable end-of-child signal. The agent
        drops the children that are no longer running from its live set
        and, when parked in the subagent hold with nothing left running,
        settles back to USER_TURN. No live agent → no-op.
        """
        agent = self._agents.get(session_id)
        if agent is None:
            return
        await agent.notify_subagents_stopped(agent_ids)

    async def notify_subagents_resumed(
        self, session_id: str, agents: list[tuple[str, str]],
    ) -> None:
        """Relay a "these subagents run again" signal from the watcher.

        Fired when a live batch created a run-opening interaction (a
        ``followup_task`` on an idle child) in the tree rooted at
        ``session_id``. ``agents`` are ``(agent_id, agent_path)`` pairs. The
        agent puts back in its live set the first-level children that still
        run. No live agent → no-op.
        """
        agent = self._agents.get(session_id)
        if agent is None:
            return
        await agent.notify_subagents_resumed(agents)

    def has_live_shells(self) -> bool:
        """Whether any live agent still tracks a running unified-exec process.

        Cheap gate for the watcher: it only scans fresh lines for ended
        ``CommandExecution`` items when this returns ``True``.
        """
        return any(agent.has_live_shells() for agent in self._agents.values())

    def has_agent(self, session_id: str) -> bool:
        """Whether a live agent runs ``session_id``."""
        return session_id in self._agents

    async def notify_shells_started(
        self, session_id: str, thread_id: str, processes: dict[str, float],
    ) -> None:
        """Relay "a subagent's outputs announced these running processes".

        ``session_id`` is the live parent agent: the subagent runs in its
        app-server, and its shell items never reach the parent's stream, so
        its rollout is the only source. No live agent → no-op.
        """
        agent = self._agents.get(session_id)
        if agent is None:
            return
        await agent.notify_shells_started(thread_id, processes)

    async def notify_shells_exited(
        self, thread_id: str, process_ids: list[str], *, completed_refs: tuple[ShellExitEvidence, ...] = (),
    ) -> None:
        """Relay "these processes of ``thread_id`` exited" from the watcher.

        ``thread_id`` is the session whose rollout carried the lines: the
        agent's own, or one of its subagents' (their processes run in the
        parent's app-server). Every live agent gets the relay and drops only
        the ``(thread_id, process_id)`` pairs it tracks — cheaper than
        resolving the subagent's parent, and exact. Even an agent tracking
        nothing gets it: it remembers the end, so a subagent's announcement
        written just after (in a later watcher batch) does not revive the
        process.
        Only the same root agent receives completed result references.
        """
        for agent in list(self._agents.values()):
            own_refs = completed_refs if agent.session_id == thread_id else ()
            await agent.notify_shells_exited(thread_id, process_ids, **({"completed_refs": own_refs} if own_refs else {}))

    def has_goal_continuation(self, session_id: str) -> bool:
        """Whether a live agent for ``session_id`` is parked in a ``/goal``
        continuation ASSISTANT_TURN.

        Cheap gate for the watcher: it only reads goal-status lines from the DB
        when this returns ``True`` (see ``CodexSessionsWatcher``).
        """
        agent = self._agents.get(session_id)
        return agent is not None and agent.in_goal_continuation()

    async def notify_goal_continuation_stopped(self, session_id: str) -> None:
        """Relay "the goal continuation ended" from the watcher to a live agent.

        Fired when persisted goal evidence with a non-``active`` status lands.
        Neutral relay — the agent decides, via its ``_goal_continuation_active``
        flag, whether this concludes a ``/goal`` it armed (act: end the
        synthetic ASSISTANT_TURN) or is unrelated (ignore). No live agent →
        no-op.
        """
        agent = self._agents.get(session_id)
        if agent is None:
            return
        await agent.notify_goal_continuation_stopped()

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
        """Create a brand-new Codex thread for the draft ``session_id``.

        Codex mints its own canonical thread id, so ``session_id`` here is
        the frontend-side draft. ``_create_agent`` builds the agent with the
        canonical id returned by ``thread_start``, and the base
        ``_start_agent`` broadcasts a ``session_bound`` event so the
        frontend can reconcile its local draft state.

        Returns the canonical session id minted by ``thread_start`` — this
        differs from the draft ``session_id`` parameter.

        Same image / document policy as ``send_to_session``: images go
        through; documents are warned-and-dropped.

        ``attachment_plan`` (composer attachments) is prepared here, before
        the lock and off the event loop, for a not-yet-known session (spec
        §7.1): the canonical id only exists after ``thread_start``. The
        preparation goes down to ``_create_agent``, which finishes it for the
        canonical id before ``session_bound`` and stores the content on the
        new agent. This method owns the pre-copies: they are discarded
        whatever happens, including a startup failure before the finish.
        """
        completion_kwargs = {}
        if completion_token is not None or completion_cursor is not None:
            completion_kwargs = {"completion_token": completion_token, "completion_cursor": completion_cursor}
        self._warn_about_documents(session_id, documents)

        # A hardcoded command (e.g. ``/goal …``) as the FIRST message must be
        # captured here too: ``create_session`` is the new-session entry point
        # and never funnels through ``send_to_session`` (where existing-session
        # capture lives), so without this a ``/goal`` first message would reach
        # the model as ordinary turn text. Parsed before the lock (cheap pure
        # check), same as ``send_to_session``.
        command = parse_hardcoded_command(text)
        if ephemeral and command is not None:
            raise SendDeliveryError("Commands are unavailable for ephemeral runs", code="ephemeral_command_unsupported",
                                    ui_message=ui_message("backend.codex.ephemeralCommandUnsupported"))

        if attachment_plan is None or not attachment_plan.entries:
            return await self._create_session_locked(
                session_id, project_id, cwd, text, settings, command,
                images=images, ephemeral=ephemeral, ephemeral_admission=ephemeral_admission,
                agent_created=agent_created, **completion_kwargs,
            )

        self._refuse_attachments_with_command(text)
        # Refuse a read-only ephemeral target before preparing anything.
        self._check_ephemeral_readonly(session_id, ephemeral_admission)
        from twicc.core.services.attachments import committer

        prepared = await self._prepare_attachment_plan(attachment_plan, session_id=None)
        try:
            return await self._create_session_locked(
                session_id, project_id, cwd, text, settings, command,
                images=images, ephemeral=ephemeral, ephemeral_admission=ephemeral_admission,
                agent_created=agent_created, **completion_kwargs,
                prepared_attachments=prepared,
            )
        finally:
            committer.discard_prepared(prepared)

    async def _create_session_locked(
        self,
        session_id: str,
        project_id: str,
        cwd: str,
        text: str,
        settings: AgentSettings,
        command: HardcodedCommand | None,
        *,
        images: list[dict] | None,
        ephemeral: bool,
        ephemeral_admission,
        prepared_attachments: PreparedAttachments | None = None,
        completion_token: str | None = None,
        completion_cursor: int | None = None,
        agent_created: bool = False,
    ) -> str:
        """The locked part of :meth:`create_session`."""
        completion_kwargs = {}
        if completion_token is not None or completion_cursor is not None:
            completion_kwargs = {"completion_token": completion_token, "completion_cursor": completion_cursor}
        attachment_kwargs = {} if prepared_attachments is None else {"prepared_attachments": prepared_attachments}
        async with self._lock:
            self._check_ephemeral_readonly(session_id, ephemeral_admission)
            # No "session already exists" guard: by construction the draft id
            # is fresh per attempt; even if the frontend reuses one, Codex
            # mints a new canonical id and the (now-orphan) draft-keyed entry
            # is harmless — it will be GCed by its own DEAD transition.
            if command is not None:
                # Mint the thread but run the command on it instead of opening
                # a turn (empty text + ``command=…``), so the ``/command`` text
                # never becomes a real ``user_message`` turn. Mirrors the
                # cold-wake branch of ``_dispatch_hardcoded_command`` — only the
                # resume flag differs (``False`` here: a brand-new thread).
                return await self._start_agent(
                    session_id, project_id, cwd, "", resume=False,
                    settings=settings, command=command, ephemeral_admission=ephemeral_admission,
                )
            return await self._start_agent(
                session_id, project_id, cwd, text, resume=False,
                settings=settings, images=images,
                ephemeral=ephemeral, ephemeral_admission=ephemeral_admission, agent_created=agent_created,
                **attachment_kwargs, **completion_kwargs,
            )

    def get_user_terminated_tool_reason(
        self, session_id: str, item_id: str,
    ) -> str | None:
        """Return the recorded user-termination reason for ``(session_id, item_id)``.

        Called by :class:`twicc.providers.codex.compute.CodexSessionCompute`
        to surface tools the user ended out of band — an approval refusal
        (Deny / Cancel turn / empty permissions) or a turn interruption
        (:meth:`CodexAgent.soft_interrupt`) — as ``ToolResultLink.error``
        when the matching ``function_call_output`` arrives in the JSONL.

        Returns ``None`` if there is no live agent for the session (e.g.
        the agent died and was GC'd, or this is a background re-compute
        on a session from a previous backend run) or if the item_id was
        never user-terminated.
        """
        agent = self._agents.get(session_id)
        if agent is None:
            return None
        # ``CodexAgent`` owns ``_user_terminated_tool_ids`` — see the comment
        # on the map in ``CodexAgent.__init__``.
        reason = agent._user_terminated_tool_ids.get(item_id)
        if reason is not None:
            # Hit-only logging: a miss is the common case (every
            # function_call_output triggers a lookup, almost none are
            # user-terminated), so logging both branches would drown out the signal.
            logger.debug(
                "Codex user-terminated-tool lookup hit: session=%s itemId=%s reason=%r",
                session_id, item_id, reason,
            )
        return reason

    # ------------------------------------------------------------------
    # Factory hook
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
        prepared_attachments: PreparedAttachments | None = None,
        initial_text: str = "",
        agent_created: bool = False,
        **kwargs: Any,
    ) -> CodexAgent:
        """Spin up the AsyncCodex client + thread, wrap them in a CodexAgent.

        ``prepared_attachments`` (composer attachments prepared before the
        lock, forwarded with the first message's ``initial_text`` by
        ``_start_agent_with_admission``) are finished here, inside the
        cleanup ``try``, right after the thread exists and its work dirs are
        created, for the canonical id (spec §7.1). The content is stored on
        the agent as ``_initial_content``, consumed by its ``start``. A finish
        error closes the client and re-raises: no ``session_bound`` is ever
        broadcast for it, so the browser draft stays a draft.

        For ``resume=True`` the input ``session_id`` is the canonical thread
        id (the frontend already knows it). For ``resume=False`` it's the
        frontend-side draft id — Codex doesn't accept it, so we let
        ``thread_start`` mint a fresh canonical id and use that.

        Sandbox, approval policy, and reviewer come from the user's preset (the
        ``permission_mode`` field on the bundle), translated by
        :func:`resolve_codex_policy`. The default preset is ``"auto"``
        (``workspace-write`` + ``on-request``) so a session without an
        explicit mode emits approvals on shell/network/filesystem
        operations that step outside the workspace; users opt into
        ``"yolo"`` to recover the pre-existing unrestricted bypass.

        The agent settings seed the thread and stay on the agent so each turn
        can apply the latest model, effort, permission mode, and service tier.
        Fast mode is also persisted through ``thread/settings/update`` for
        Codex-owned continuations that do not pass through TwiCC's turn path.

        A resume never receives ``prepared_attachments``: its canonical id is
        known before the lock, so its attachments are finished there and travel
        as the start ``content``. Passing them here is a programming error.
        """
        if resume and prepared_attachments is not None:
            raise ValueError("prepared_attachments are only finished by a new session, never by a resume")
        # Keep synchronous question widgets, but remove async questions from
        # every model exposed to this agent and its native subagents.
        config = await make_codex_config(cwd=cwd, disable_async_questions=True, use_agent_launcher=True)
        if ephemeral:
            # The marker of an ephemeral run (design 2026-12-06 §4.4): on the
            # app-server process (so any process it starts inherits it), and set
            # by the shell environment policy, which a user ``config.toml`` can
            # narrow (``inherit = "none"``). The TwiCC CLI refuses its commands.
            config.env = {**(config.env or {}), EPHEMERAL_RUN_ENV: EPHEMERAL_RUN_VALUE}
            config.config_overrides = (
                *config.config_overrides,
                "features.plugins=false",
                f'shell_environment_policy.set.{EPHEMERAL_RUN_ENV}="{EPHEMERAL_RUN_VALUE}"',
            )
        codex = TwiccAsyncCodex(config=config)
        # Debug-only: persist the app-server's stderr (RUST_LOG tracing) per
        # session. Must be attached before the first RPC lazily spawns the
        # subprocess and its drain thread — so it only knows the draft id here.
        # The returned callback re-homes the log onto the canonical thread id
        # once thread_start mints it (see below); None in production.
        rebind_stderr_log = None if ephemeral else attach_stderr_logging(session_id, codex)

        # ``thread_start`` / ``thread_resume`` lazy-init the transport via
        # ``_ensure_initialized`` on first call — no need to start it
        # explicitly. If anything between here and a successful return
        # raises, we close the transport so we don't leak the codex
        # subprocess. This includes the ``CodexAgent`` constructor below:
        # it monkey-patches the private SDK path
        # ``_codex._client._sync._approval_handler`` (see
        # ``CodexAgent.__init__``), so a future SDK rename would surface as
        # ``AttributeError`` here and must NOT leak the already-spawned
        # subprocess. Once the agent is returned, ownership transfers to
        # the caller (``BaseAgentManager._start_agent`` covers the rest of
        # the startup sequence via its own cleanup wrapper).
        initial_content: AttachmentContent | None = None
        agent: CodexAgent | None = None
        try:
            # Trust clamp (security floor, trust design §13.4): in an untrusted
            # (or unknown-trust) project the thread never binds a no-guardrail
            # policy (``yolo``), whatever mode the bundle carries. The stored
            # Session value is left untouched — the frontend derives the forced
            # display itself.
            def _resolve_trust_clamp() -> tuple[bool, str | None]:
                from twicc.core.services.trust import (
                    clamp_permission_mode_for_untrusted,
                    project_is_untrusted,
                )

                untrusted = project_is_untrusted(project_id, directory=cwd)
                mode = settings.permission_mode
                if untrusted:
                    mode = clamp_permission_mode_for_untrusted(Provider.CODEX, mode)
                return untrusted, mode

            untrusted, clamped_mode = await sync_to_async(_resolve_trust_clamp)()
            if clamped_mode != settings.permission_mode:
                settings = settings._replace(permission_mode=clamped_mode)
            service_tier = service_tier_from_fast_mode(settings.fast_mode)

            # Translate the user's preset (Session.permission_mode) into
            # the SDK policy. Unset / unknown modes fall on
            # ``permission_modes.DEFAULT_MODE`` (currently ``"auto"`` =
            # ``workspace-write`` + ``on-request``).
            sandbox, approval_policy, approvals_reviewer = resolve_codex_policy(
                settings.permission_mode,
            )
            thread_config = await build_codex_thread_config(
                codex, session_id, cwd, settings, approvals_reviewer, ephemeral=ephemeral,
            )
            if resume:
                # The canonical id is already known, so establish the extra
                # workspace-write roots in the first resume request. This is
                # the thread-level counterpart to the per-turn sandbox policy:
                # Codex-owned continuations (notably /goal) do not pass through
                # TwiCC's turn/start path and therefore need the roots here.
                work_dirs = await resolve_and_create_work_dirs(session_id)
                _apply_codex_work_dirs(thread_config, work_dirs)
                # Model is sticky to the existing thread server-side — leave it
                # unset so the resumed thread keeps whatever model it was started
                # with. Sandbox / approval are re-asserted because the SDK
                # contract requires resume to be self-contained.
                thread = await codex.thread_resume_with_policy(
                    session_id,
                    sandbox=sandbox,
                    approval_policy=approval_policy,
                    approvals_reviewer=approvals_reviewer,
                    config=thread_config,
                    service_tier=service_tier,
                )
            else:
                # Resolve the user's selected_model alias (e.g. "gpt",
                # "gpt-5.4", "gpt-mini") to the SDK full name the Codex CLI
                # expects (e.g. "gpt-5.5", "gpt-5.4", "gpt-5.4-mini").
                # Falls back to ``None`` for an empty input — Codex CLI then
                # picks its own default.
                helpers = get_provider_helpers(Provider.CODEX)
                sdk_model = helpers.resolve_sdk_model(settings.selected_model)

                # TwiCC's addendum, passed as ``developer_instructions`` so
                # Codex injects it as a ``developer``-role message at the
                # head of the rollout. Read the frozen value composed by
                # ``core.services.session_creation`` and stashed in the
                # pending buffer keyed by the draft id. On resume we never
                # repass it — the original block already lives in the
                # rollout and would be replayed on every turn anyway.
                def _read_pending_addendum() -> str | None:
                    pending = get_pending_session_attributes(session_id)
                    return pending.system_prompt_addendum if pending else None

                developer_instructions = await sync_to_async(_read_pending_addendum)()

                thread = await codex.thread_start_with_policy(
                    model=sdk_model,
                    sandbox=sandbox,
                    approval_policy=approval_policy,
                    approvals_reviewer=approvals_reviewer,
                    config=thread_config,
                    developer_instructions=developer_instructions,
                    service_tier=service_tier,
                    **({"ephemeral": True} if ephemeral else {}),
                )

                # The canonical id only exists after thread/start, while the
                # work directories are deliberately scoped to that id. Create
                # them now. ``pending_id`` preserves access to the draft-keyed
                # orchestration metadata until the watcher creates the row.
                work_dirs = [] if ephemeral else await resolve_and_create_work_dirs(
                    thread.id,
                    pending_id=session_id,
                )

                # Composer attachments: promoted into the canonical session's
                # attachments folder now that its id exists, before anything
                # binds the draft to it. Only same-filesystem claims and marker
                # writes (the copies were made by the prepare step).
                initial_content = _finish_initial_attachments(prepared_attachments, thread.id, initial_text)

                # A workspace-write thread needs the canonical scratch and
                # artifact paths in its persistent next-turn settings too:
                # Codex-owned continuations (notably /goal) do not pass through
                # TwiCC's turn/start override. Update the already-loaded thread
                # in place. An immediate thread/resume is invalid here because
                # Codex has not indexed the brand-new rollout yet ("no rollout
                # found"). Other sandbox modes do not carry writable roots.
                if not ephemeral and sandbox is SandboxMode.workspace_write:
                    sandbox_policy, _, _ = resolve_codex_turn_overrides(
                        settings.permission_mode,
                        writable_roots=work_dirs,
                    )
                    await thread.update_settings_with_policy(
                        sandbox_policy=sandbox_policy,
                    )

                # Codex just minted the canonical thread id — the one piece of
                # context that could not go into the (already-frozen)
                # developer_instructions. Queue it so the first user message
                # carries a ``<twicc:context>`` block announcing the session's
                # own id; it is consumed once at the first turn and scrubbed
                # from the stored copy by ``compute_base``. Never on resume:
                # the original block already lives in the replayed rollout.
                if not ephemeral:
                    inject_context(thread.id, session_id=thread.id)

                # The MCP token in thread_config was minted against the DRAFT
                # session_id; map it to the canonical id Codex just minted so
                # /mcp resolves the caller correctly (harmless no-op if equal).
                from twicc.mcp.identity import register_draft_alias

                if not ephemeral:
                    register_draft_alias(session_id, thread.id)

            # Re-home the debug stderr log from the draft id (all we had before
            # thread_start) onto the canonical id, so it matches the JSONL
            # request log and everything else keyed by the real session id.
            # No-op on resume (ids already equal) and in production.
            if rebind_stderr_log is not None:
                rebind_stderr_log(thread.id)

            # On resume ``thread.id == session_id``; on new sessions Codex
            # picked its own canonical id and ``_start_agent`` will broadcast
            # the ``session_bound`` mapping (draft → canonical) for the
            # frontend.
            agent = CodexAgent(
                session_id=thread.id,
                project_id=project_id,
                cwd=cwd,
                settings=settings,
                codex=codex,
                thread=thread,
                untrusted=untrusted,
                work_dirs=work_dirs,
                ephemeral=ephemeral,
                agent_created=agent_created,
            )
            agent._initial_content = initial_content

            # Prime the environment-reconciliation baseline (best-effort; the
            # agent methods log-and-swallow on failure). On a fresh start, seed
            # it from the same primitives that built the addendum so the first
            # turn re-states nothing — and read the pending attributes from the
            # DRAFT ``session_id``, which differs from the canonical ``thread.id``
            # the agent now carries. On resume, reset it so the first turn
            # re-states the whole mutable Context block (the frozen
            # ``developer_instructions`` reflect launch-time state and are never
            # re-sent). See :mod:`twicc.context_injection`.
            if resume:
                agent._reset_context_baseline()
            else:
                await agent._seed_context_baseline(pending_id=session_id)
            return agent
        except BaseException:
            if agent is not None:
                # The agent never reaches the caller: close its lane here.
                agent._request_lane_close()
            try:
                await codex.close()
            except Exception:
                logger.debug(
                    "codex.close() failed while unwinding _create_agent",
                    exc_info=not ephemeral,
                )
            raise

    # ------------------------------------------------------------------
    # Timeout policy
    # ------------------------------------------------------------------

    async def _check_agent_timeout(
        self, agent: BaseAgent, current_time: float,
    ) -> tuple[str, float, int] | None:
        """Delegate to the shared per-state policy — no Codex-specific skips.

        The ``pending_requests`` skip (load-bearing whenever an approval is
        routed through the sync ↔ async user bridge in :class:`CodexAgent`)
        lives in
        :meth:`BaseAgentManager._state_based_timeout` and is shared with
        every provider that calls into it. No equivalent of Claude's
        ``SessionCron`` check because :class:`SessionCron` is Claude
        Code-specific.

        One Codex-specific step first: an idle agent — ``USER_TURN``, the
        subagent hold, or a logical turn held open after the SDK turn ended
        (:meth:`CodexAgent.provider_idle`) — still counting background shells gets them reconciled
        against its real process table (see :func:`command_processes_may_run`
        — probed in a thread, applied here on the loop), so a process killed
        without an end event cannot shield the session from the idle auto-stop
        forever. The tracked keys are snapshotted before the probe, so a shell
        tracked while it ran is kept.
        """
        if agent.provider_idle() and agent.has_live_shells():
            try:
                probe = agent.shell_probe()
                if probe is not None:
                    keys = agent.live_shell_keys()
                    probed_at = time.time()
                    may_run = await asyncio.to_thread(command_processes_may_run, *probe)
                    if may_run is False and agent.drop_gone_shells(probed_at, keys=keys):
                        agent._schedule_background_work_refresh()
            except Exception:
                logger.warning(
                    "Codex: shell reconciliation failed for session %s",
                    agent.session_id, exc_info=True,
                )
        return self._state_based_timeout(agent, current_time)


async def build_codex_thread_config(
    codex: TwiccAsyncCodex, session_id: str, cwd: str, settings: AgentSettings,
    approvals_reviewer: ApprovalsReviewer, *, ephemeral: bool = False,
) -> dict:
    """Build the same thread settings for agent startup and a control-only resume."""
    # Per-thread config overrides. ``config`` on thread_start /
    # thread_resume reaches the server as a fresh ``ConfigToml`` patch
    # scoped to this thread, which is more reliable than ``-c`` CLI
    # overrides (those bind at app-server boot and can be ignored by
    # the per-thread request layer). We force ``detailed`` reasoning
    # summaries so the JSONL captures the model's thinking text —
    # needed for the TwiCC "thinking" stream support we're wiring
    # next. Every model in the catalog already has
    # ``supports_reasoning_summaries=true``; the only knob that
    # actually moves the needle is the summary verbosity itself.
    thread_config: dict[str, Any] = {
        "model_reasoning_summary": "detailed",
    }
    # TwiCC's own MCP server (/mcp). All tools available in every mode,
    # auto-approved (``default_tools_approval_mode="approve"`` short-
    # circuits the approval_policy) — it is a control plane, orthogonal
    # to the project's permission mode (MCP plan D9). The token is minted
    # against ``session_id`` (the draft id for a brand-new session); the
    # draft→canonical alias registered after thread_start makes it
    # resolve correctly. Gated on the TWICC_NO_MCP kill switch.
    from twicc.mcp import mcp_enabled

    if ephemeral:
        await codex._ensure_initialized()
        inherited = await codex._client.request(
            "config/read", {"includeLayers": False, "cwd": cwd}, response_model=ConfigReadResponse,
        )
        # RPC override keys do not parse TOML quoting. A nested table
        # preserves literal server names and merges their transport settings.
        inherited_config = inherited.config.model_dump()
        thread_config["mcp_servers"] = {
            name: {"enabled": False}
            for name in inherited_config.get("mcp_servers", {})
        }
        if (policy := _ephemeral_shell_policy(inherited_config.get("shell_environment_policy"))) is not None:
            thread_config["shell_environment_policy"] = policy
    elif mcp_enabled():
        thread_config["mcp_servers"] = {"twicc": _twicc_mcp_server_config(session_id)}
        _apply_codex_mcp_context_mode(thread_config)
    # Offer request_user_input (the AskUserQuestion-equivalent) in every
    # collaboration mode, not just Plan — unless the session opted out
    # via ``question_widget=False``. Applied on both start and resume.
    _apply_request_user_input(
        thread_config, enabled=settings.question_widget is not False,
    )
    _apply_update_plan(thread_config)
    _apply_multi_agent_thread_limit(thread_config)
    if approvals_reviewer is ApprovalsReviewer.auto_review:
        # Give the workspace sandbox direct network access. Do not turn
        # on Codex's managed network proxy here: without an administrator
        # requirements layer its allowlist misses are hard HTTP 403s, not
        # Guardian decisions. Guardian still reviews real sandbox
        # escalations, and TwiCC forwards its denials to the user.
        # Per-turn policy independently reasserts network_access.
        _apply_auto_review_network(thread_config)
    return thread_config


def _ephemeral_shell_policy(inherited: dict | None) -> dict | None:
    """The ``shell_environment_policy`` thread entry that keeps the ephemeral run marker, if one is needed.

    Codex builds a shell environment in this order: ``inherit``, excludes, ``set``, then the
    include list (``include_only``, or the ``include`` entries of ``filters``). The ``set``
    override (``_create_agent``) survives every step but the last: a non-empty user include list
    drops the marker. So the marker joins that list, in the representation the user config uses.
    A legacy ``include_only`` array replaces wholesale on merge: send the whole list. ``filters``
    entries merge by pattern: send the marker entry only. Mixing the two forms in one layer is a
    Codex error, and a layer with the other form displaces the lower one: never mix them.

    Limit (accepted, design 2026-12-06 §6): a legacy managed config (``managed_config.toml``, or
    macOS MDM) ranks above the thread config, so its own ``include_only`` array replaces this one
    and drops the marker; a managed ``filters`` or ``set`` merges and keeps it.

    ``inherited`` is the effective ``shell_environment_policy`` that ``config/read`` returns.
    """
    if not isinstance(inherited, dict):
        return None
    filters = inherited.get("filters")
    if isinstance(filters, dict):
        if any(action == "include" for action in filters.values()):
            return {"filters": {EPHEMERAL_RUN_ENV: "include"}}
        return None
    include_only = inherited.get("include_only")
    if include_only:
        return {"include_only": [*include_only, EPHEMERAL_RUN_ENV]}
    return None


def _twicc_mcp_server_config(session_id: str) -> dict:
    """Per-thread TwiCC MCP server entry (TOML-shaped, json_to_toml-merged).

    Every tool is exposed in every mode; ``default_tools_approval_mode="approve"``
    makes them auto-approve without a per-call prompt, independent of the
    session's approval_policy (Codex's ``AppToolApproval::Approve`` short-circuits
    the whole approval check). TwiCC MCP is a control plane, orthogonal to the
    project's permission mode (MCP plan D9).
    """
    from twicc.mcp import mcp_base_url
    from twicc.mcp.identity import mint_session_token

    return {
        "url": mcp_base_url(),
        "http_headers": {"Authorization": f"Bearer {mint_session_token(session_id)}"},
        "default_tools_approval_mode": "approve",
        "tool_timeout_sec": 600,
        "startup_timeout_sec": 30,
    }


def _codex_max_agent_threads() -> int:
    """Agent-tree size limit (root included): the env override, else the default."""
    raw = os.environ.get(_CODEX_MAX_AGENT_THREADS_ENV, "").strip()
    if not raw:
        return _CODEX_MAX_AGENT_THREADS_DEFAULT
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        logger.warning(
            "Ignoring %s=%r (expected an integer >= 1); using %d",
            _CODEX_MAX_AGENT_THREADS_ENV, raw, _CODEX_MAX_AGENT_THREADS_DEFAULT,
        )
        return _CODEX_MAX_AGENT_THREADS_DEFAULT
    return value


def _apply_multi_agent_thread_limit(thread_config: dict) -> None:
    """Raise Codex's per-session agent-thread limit for this thread (multi-agent v2)."""
    features = thread_config.setdefault("features", {})
    features["multi_agent_v2"] = {"max_concurrent_threads_per_session": _codex_max_agent_threads()}


def _apply_codex_mcp_context_mode(thread_config: dict) -> None:
    """Force MCP tool-schema deferral on Codex unless the constant disables it."""
    from twicc.mcp import TWICC_MCP_CODEX_DEFER

    if not TWICC_MCP_CODEX_DEFER:
        return  # eager: Codex loads all schemas into context
    features = thread_config.setdefault("features", {})
    features["tool_search_always_defer_mcp_tools"] = True
    # Enabling an under-development feature otherwise prints an unstable-features
    # warning on every thread start.
    thread_config["suppress_unstable_features_warning"] = True


def _apply_request_user_input(thread_config: dict, *, enabled: bool) -> None:
    """Expose or remove Codex's ``request_user_input`` tool for this thread.

    The tool handler is added by default (``tools.experimental_request_user_input``
    resolves to on when unset), but in the Default (non-Plan) collaboration mode —
    which is where TwiCC's Codex sessions run — Codex only offers it when the
    ``default_mode_request_user_input`` feature is enabled. Force it so the
    AskUserQuestion-equivalent works in every mode, not just Plan.

    ``enabled=False`` is the ``question_widget=False`` path: the agent must ask
    its questions as plain text. Turning the feature off already hides the tool
    in the Default mode; we also drop the handler itself so no collaboration
    mode can bring it back. Without this the agent would call a widget nobody
    can answer — the reply travels on the WS approval channel
    (``toolRequestUserInput``), which a scripted or hidden session has no access
    to, and the turn would block forever.

    ``tools.experimental_request_user_input`` is a TABLE (``{enabled = bool}``),
    not a bool: unlike the neighbouring ``tools.web_search``, it has no untagged
    bool form, and a bare ``false`` makes Codex reject the whole config patch
    ("expected struct ExperimentalRequestUserInput"). Same shape for the sibling
    ``tools.update_plan``.

    Both keys live in the per-thread ``config`` patch, read at ``thread_start``
    and ``thread_resume`` only: ``thread/settings/update`` cannot carry them, so
    a change on a live session lands at the next process start. That is why
    ``question_widget`` is a STARTUP setting for Codex.

    The feature is stage ``UnderDevelopment``, so silence the per-start
    unstable-features warning (same knob ``_apply_codex_mcp_context_mode`` sets).
    """
    features = thread_config.setdefault("features", {})
    features["default_mode_request_user_input"] = enabled
    thread_config["suppress_unstable_features_warning"] = True
    if not enabled:
        tools = thread_config.setdefault("tools", {})
        tools["experimental_request_user_input"] = {"enabled": False}


def _apply_update_plan(thread_config: dict) -> None:
    """Register Codex's ``update_plan`` tool for this thread.

    Codex made the tool opt-in in 0.151 (commit ``a9519cbcdd``, "Make the
    update_plan tool opt-in"): ``tools.update_plan`` now resolves to *off*
    when unset, where it used to resolve to on. TwiCC's Tasks tab for Codex
    is fed by ``update_plan`` calls (``Session.tasks``), so force the tool on
    in the per-thread ``config`` patch — same ``{enabled = bool}`` table shape
    as ``tools.experimental_request_user_input``, read at ``thread_start`` /
    ``thread_resume`` only. This wins over a ``tools.update_plan`` entry in
    the user's ``config.toml``: a TwiCC session always has the tool.
    """
    tools = thread_config.setdefault("tools", {})
    tools["update_plan"] = {"enabled": True}


def _apply_codex_work_dirs(thread_config: dict, work_dirs: list[str]) -> None:
    """Bind TwiCC's pre-created work dirs to Codex workspace-write threads.

    The nested config is retained even when the current sandbox mode is
    read-only or danger-full-access. It is harmless there and ensures a later
    workspace-write continuation sees the same roots. Per-turn policy still
    reasserts the list independently.
    """
    workspace_write = thread_config.setdefault("sandbox_workspace_write", {})
    workspace_write["writable_roots"] = work_dirs


def _apply_auto_review_network(thread_config: dict) -> None:
    """Give ``auto_review`` workspace commands direct sandboxed network access.

    Workspace-write blocks network at the sandbox boundary by default, which
    appears to commands as an un-actionable DNS failure. The managed network
    proxy is deliberately not enabled: Codex only wires its allowlist misses
    into Guardian when an administrator-provided network requirements layer is
    active. In an ordinary local setup, enabling the feature alone converts
    every unknown host into an opaque HTTP 403 instead.
    """
    workspace_write = thread_config.setdefault("sandbox_workspace_write", {})
    workspace_write["network_access"] = True


def get_codex_agent_manager() -> CodexAgentManager:
    """Return the Codex agent manager singleton from the registry.

    Convenience wrapper for Codex-specific call sites (orchestrator
    shutdown). The actual instance is owned by the global
    :class:`AgentManagerRegistry`.
    """
    # Lazy import to avoid an import cycle: the registry imports this module.
    from twicc.agent.registry import get_agent_manager_registry

    manager = get_agent_manager_registry().get(Provider.CODEX)
    return manager  # type: ignore[return-value]
