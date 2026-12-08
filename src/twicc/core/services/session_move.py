"""Coordinate requested provider moves with the authoritative watcher.

The socket owns authentication and its opaque preview/recovery credentials.
Operations belong to their initiating connection or command. The control task and committed
watcher witness have independent lifetimes.
"""

import asyncio
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import NamedTuple
from weakref import WeakValueDictionary

from asgiref.sync import sync_to_async
from django.db import transaction

from twicc.agent import session_move_gate as gate
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.core.models import Session, SessionType, TimelineEvent, TimelineKind
from twicc.core.session_availability import session_unavailable_reason
from twicc.core.services import trust
from twicc.core.services.projectless_copy import COPY_ERROR_CODES, CopyError, CopyReport, execute_copy
from twicc.core.services.session_move_attribution import note_move_dispatch, settle_move_request
from twicc.core.services.session_move_targets import (
    MoveTarget, MoveTargetError, _candidate_projects, recorded_move_target, require_move_target,
    require_recovery_target,
)
from twicc.projectless import is_projectless
from twicc.provider_homes import claude_projects_dir, codex_sessions_dir
from twicc.providers import state
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.providers.session_move import ProviderMoveResult
from twicc.request_origin import RequestOrigin, capture_origin
from twicc.thread_lanes import thread_lane_task
from twicc.trust import ProjectTrustRow, TrustResolution, effective_trust, load_trust_rows, resolve_project

logger = logging.getLogger(__name__)
OBSERVATION_SECONDS = 10
# The part of the observation window that waits for the watcher's own event; the move processes the
# destination file itself within the rest.
WATCHER_SHARE = 0.5
CONTROL_SECONDS = 45
RESULT_SECONDS = 600


class TrustEdit(NamedTuple):
    trusted: bool | None
    propagation: bool | None = None


class MovePreview(NamedTuple):
    target: MoveTarget
    source: ProjectTrustRow
    destination: ProjectTrustRow
    source_trust: TrustResolution
    destination_trust: TrustResolution
    inherited_trust: TrustResolution

    @property
    def allows_edit(self):
        return self.destination_trust.state is not True and (
            self.target.provider == Provider.CLAUDE_CODE or self.source_trust.state is True
        )


class CopyRequest(NamedTuple):
    """Copy the session folder of a projectless source when the move takes effect (spec §4.5).

    ``target`` is relative to the destination directory (``None``: its root). A
    conflicting file is overwritten when its path is in ``overwrite``, or for
    every conflict with ``overwrite_all``; else it is skipped.
    """

    target: str | None
    overwrite: frozenset[str] = frozenset()
    overwrite_all: bool = False


def _validate_copy(copy):
    if copy is None:
        return
    if (not isinstance(copy, CopyRequest) or (copy.target is not None and type(copy.target) is not str)
            or type(copy.overwrite) is not frozenset or any(type(path) is not str for path in copy.overwrite)
            or type(copy.overwrite_all) is not bool):
        raise MoveError("invalid_move")


class MoveError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def session_is_busy(session_id):
    agent = gate._live_agent(session_id)
    return bool(agent and agent.state != AgentState.USER_TURN)


def _check_runtime(provider):
    if not state.is_provider_running(provider):
        raise MoveError("provider_disabled")


def _adapter(provider):
    if provider == Provider.CLAUDE_CODE:
        from twicc.providers.claude_code import session_move
    elif provider == Provider.CODEX:
        from twicc.providers.codex import session_move
    else:
        raise MoveError("provider_unsupported")
    return session_move


def _source_trusted(target):
    """Return the effective trust of the move source (sync, DB reads).

    For a projectless source, the decision of its session folder.
    """
    return not trust.project_is_untrusted(target.source_id, directory=target.source_directory)


def _snapshot(target, rows=None):
    rows = load_trust_rows() if rows is None else rows
    by_id = {r.id: r for r in rows}
    try:
        source, destination = by_id[target.source_id], by_id[target.destination_id]
    except KeyError:
        raise MoveError("move_changed") from None
    if is_projectless(target.source_id):
        # The folder decision is the source's own explicit decision. It never propagates.
        source = ProjectTrustRow(source.id, target.source_directory, None, _source_trusted(target), False)
    inherit = destination._replace(trust=None)
    inherited_rows = [inherit if row.id == inherit.id else row for row in rows]
    return MovePreview(target, source, destination, effective_trust(source, rows),
                       effective_trust(destination, rows), effective_trust(inherit, inherited_rows))


async def preview_move(session_id: str, destination_id: str) -> MovePreview:
    source = await _row_project(session_id)
    target = await require_move_target(session_id, source, destination_id)
    return await preview_target(target)


async def preview_target(target: MoveTarget) -> MovePreview:
    _check_runtime(target.provider)
    await trust.resolve_project_trust(target.source_id, directory=target.source_directory)
    await trust.resolve_project_trust(target.destination_id)
    return await sync_to_async(_snapshot)(target)


def _validate_edit(preview, edit):
    if edit is None:
        return
    if not isinstance(edit, TrustEdit) or not preview.allows_edit:
        raise MoveError("invalid_edit")
    if any(value is not None and type(value) is not bool for value in edit):
        raise MoveError("invalid_edit")


@transaction.atomic
def _apply_edit(preview, edit):
    target = preview.target
    _check_runtime(target.provider)
    rows = load_trust_rows()
    # ``hybrid=False``: legacy of the removed hybrid CLI mode (spec D1), such a row never moves.
    session = Session.objects.filter(pk=target.session_id, project_id=target.source_id, provider=target.provider,
                                     stale=False, hidden=False, hybrid=False, type=SessionType.SESSION,
                                     parent_session_id__isnull=True).only("file_path", "unavailable_reason",
                                                                         "parent_session_id").first()
    if not session or not session.file_path or session_unavailable_reason(session) is not None:
        raise MoveError("move_changed")
    if _snapshot(target, rows) != preview or not _candidate_projects(target.source_id).filter(
        pk=target.destination_id,
    ).exists():
        raise MoveError("move_changed")
    if edit is None:
        return preview
    destination = preview.destination._replace(trust=edit.trusted)
    if edit.trusted is not None:
        destination = destination._replace(trust_propagation=edit.propagation)
    updated = _snapshot(target, [destination if r.id == destination.id else r for r in rows])
    if target.provider == Provider.CLAUDE_CODE and updated.destination_trust.state is not True:
        raise MoveError("invalid_edit")
    trust.save_decision_sync(target.destination_id, edit.trusted, edit.propagation)
    return updated


@dataclass(eq=False)
class _Witness:
    target: MoveTarget
    agent: object
    observed: asyncio.Event = field(default_factory=asyncio.Event)
    evidence: asyncio.Event = field(default_factory=asyncio.Event)
    moved: bool = False
    uncertain: bool = False
    acknowledged: bool = False
    effective: bool = False
    suppressed_claude_mode: str | None = None


# The exact live agent owns its pending witness. Its death releases the cycle
# even when the watcher can never find the file. A committed outcome keeps
# its own reference until the deferred effect runs.
_witnesses: WeakValueDictionary[str, _Witness] = WeakValueDictionary()
_observation_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def _forget_witness(agent, target):
    witness = getattr(agent, "_session_move_witness", None)
    if witness and witness.target == target:
        if _witnesses.get(target.session_id) is witness:
            del _witnesses[target.session_id]
        del agent._session_move_witness


def capture_witness(session_id, old_project_id, new_project_id):
    """Called in the watcher's transaction. Carry this exact witness into its post-commit effect."""
    witness = _witnesses.get(session_id)
    if witness and (witness.target.source_id, witness.target.destination_id) == (old_project_id, new_project_id):
        return witness
    return None


async def observe_rehome(outcome, agent):
    """Wake the observer; an idle process survives only with evidence from that instance."""
    witness = outcome.mover_witness
    if witness is None:
        return None
    witness.observed.set()
    if agent is None or agent is not witness.agent:
        return None
    try:
        async with asyncio.timeout(CONTROL_SECONDS + OBSERVATION_SECONDS + 1):
            await witness.evidence.wait()
    except TimeoutError:
        return None
    if witness.moved or (witness.uncertain and await _locate(witness.target, agent) == "destination"):
        return agent
    return None


@dataclass(eq=False)
class MoveOperation:
    owner: str
    request_id: str
    preview: MovePreview
    reservation: gate.Reservation | None
    origin: RequestOrigin = field(default_factory=capture_origin)
    phase: str = "waiting"
    error: str | None = None
    edit_saved: bool = False
    directory: str | None = None
    trust_root: str | None = None
    challenge: MovePreview | None = None
    settled: bool = False
    control_started: bool = False
    witness: _Witness | None = None
    queued_count: int = 0
    requires_response: bool = False
    task: asyncio.Task | None = None
    on_change: Callable | None = None
    copy: CopyRequest | None = None
    copy_report: CopyReport | None = None

    def waiting_changed(self, queued, needs_response):
        if self.phase == "waiting" and (queued, needs_response) != (self.queued_count, self.requires_response):
            self.queued_count, self.requires_response = queued, needs_response
            self.publish("waiting")

    def publish(self, phase):
        self.phase = phase
        if self.on_change:
            try:
                self.on_change(self)
            except Exception:
                logger.exception("Move status listener failed")


_operations: dict[tuple[str, str], MoveOperation] = {}


def get_move(owner, request_id):
    return _operations.get((owner, request_id))


def cancel_move(owner, request_id):
    op = get_move(owner, request_id)
    return bool(op and op.reservation and gate.cancel_wait(op.reservation))


def start_move(owner, request_id, preview, edit, *, reapply=False, after_turn=False, on_change=None, admit=None,
               copy: CopyRequest | None = None):
    """Reserve synchronously. The owner can detach the listener while the task continues.

    ``copy`` asks for the copy of a projectless source's session folder. A
    ``reapply`` run never copies: it answers a provider trust challenge given
    after the copy of the operation it answers, and inherits that copy report.
    """
    key = owner, request_id
    if existing := _operations.get(key):
        if preview.target != existing.preview.target:
            raise MoveError("move_changed")
        return existing
    if type(reapply) is not bool or type(after_turn) is not bool:
        raise MoveError("invalid_move")
    _validate_copy(copy)
    _validate_edit(preview, edit)
    target = preview.target
    _check_runtime(target.provider)
    challenges = [op for op in _operations.values()
                  if op.owner == owner and op.preview.target.session_id == target.session_id and op.challenge]
    answered = next((op for op in challenges if op.challenge == preview), None)
    if reapply and (edit is not None or answered is None):
        raise MoveError("invalid_challenge")
    copy_report = None
    if reapply:
        copy, copy_report = None, answered.copy_report
    elif copy is not None and not (is_projectless(target.source_id) and target.source_directory):
        raise MoveError("copy_not_available")
    op = _track(owner, request_id, preview, edit, reapply, after_turn, on_change, admit, reconciliation_only=False,
                copy=copy, copy_report=copy_report)
    for previous in challenges:
        previous.challenge = None
    return op


def _track(owner, request_id, preview, edit, reapply, after_turn, on_change, admit, *, reconciliation_only,
           copy=None, copy_report=None):
    target = preview.target
    reservation = gate.reserve(target.session_id, request_id, destination_project_id=target.destination_id)
    op = MoveOperation(owner, request_id, preview, reservation, on_change=on_change, copy=copy,
                       copy_report=copy_report)
    _operations[owner, request_id] = op
    reservation.on_wait_change = op.waiting_changed
    gate.state_changed(target.session_id)
    op.task = thread_lane_task("session-move", _run(op, edit, reapply, after_turn, reconciliation_only, admit), fresh=True)
    return op


async def retry_reconciliation(owner, request_id, session_id, destination_id, *, after_turn=False, on_change=None, admit=None):
    """Explicit policy-only recovery after the row already reached the destination."""
    from twicc.providers.claude_code.agent.move_recovery import read_move_target

    if existing := get_move(owner, request_id):
        if (existing.preview.target.session_id, existing.preview.target.destination_id) != (session_id, destination_id):
            raise MoveError("move_changed")
        return existing
    if type(after_turn) is not bool:
        raise MoveError("invalid_move")
    original = await read_move_target(session_id, destination_id)
    if not original:
        raise MoveError("move_changed")
    preview = await sync_to_async(_snapshot)(original)
    if gate.unconfirmed_destination(session_id) != destination_id:
        raise MoveError("move_changed")
    return _track(owner, request_id, preview, None, False, after_turn, on_change, admit, reconciliation_only=True)


async def _row_project(session_id):
    return await Session.objects.filter(pk=session_id).values_list("project_id", flat=True).afirst()


async def _process_verified_file(target):
    # For live Codex, thread/read describes the process. Verify the saved file
    # separately before submitting the exact rollout to the ordinary watcher.
    if target.provider == Provider.CLAUDE_CODE:
        from twicc.providers.claude_code.sessions_watcher import get_watcher
        if await _adapter(target.provider).locate_session(target, None) != "destination":
            return
        # The destination is an ordinary project: its id is its transcript folder
        # (``_destination_directory`` checks it). Only a projectless id differs.
        path = claude_projects_dir() / target.destination_id / (target.session_id + ".jsonl")
        watcher = get_watcher()
        row = await Session.objects.filter(pk=target.session_id).values_list("project_id", "stale").afirst()
        if row is None:
            return
        project_id, stale = row
        held_at_source = project_id == target.source_id and gate.unconfirmed_destination(target.session_id) == target.destination_id
        if (stale or held_at_source) and not await watcher.verify_restored_move_source(path, target.session_id):
            return
    else:
        from twicc.providers.codex.sessions_watcher import get_watcher
        filename = await Session.objects.values_list("file_path", flat=True).aget(pk=target.session_id)
        path = codex_sessions_dir() / filename
        if await _adapter(target.provider).locate_saved_file(target, path) != "destination":
            return
        watcher = get_watcher()
    await watcher.process_path(path)


async def _observe(target, witness=None):
    destination = Session.objects.filter(pk=target.session_id, project_id=target.destination_id, stale=False)
    if await destination.aexists():
        return True
    if witness:
        try:
            async with asyncio.timeout(OBSERVATION_SECONDS * WATCHER_SHARE):
                await witness.observed.wait()
        except TimeoutError:
            pass
    if not await destination.aexists():
        try:
            async with asyncio.timeout(OBSERVATION_SECONDS * (1 - WATCHER_SHARE)):
                await _process_verified_file(target)
        except (TimeoutError, OSError):
            pass
    return await destination.aexists()


async def _locate(target, agent):
    if not state.is_provider_running(target.provider):
        return "unknown"
    try:
        async with asyncio.timeout(OBSERVATION_SECONDS):
            return await _adapter(target.provider).locate_session(target, agent)
    except TimeoutError:
        return "unknown"


def _suppressed_claude_mode(session_id):
    """Identify a saved preference the source trust floor could not apply."""
    from twicc.providers.helpers import AgentSettings, get_provider_helpers

    helpers = get_provider_helpers(Provider.CLAUDE_CODE)
    session = Session.objects.get(pk=session_id)
    raw = AgentSettings.from_session(session)
    settings = helpers.enforce_agent_settings_consistency(helpers.resolve_agent_settings(raw))
    return settings.permission_mode if settings.permission_mode not in helpers.UNTRUSTED_PERMISSION_MODES else None


async def _live_policy(target, agent, trusted, *, acknowledged, action):
    if agent is None:
        return True
    if target.provider == Provider.CLAUDE_CODE:
        if action == "status":
            witness = getattr(agent, "_session_move_witness", None)
            if not (witness and witness.target == target and (witness.moved or witness.uncertain)):
                return trusted and getattr(agent, "project_id", None) == target.destination_id and not agent._untrusted
            # Reconciliation verified this exact CLI and transcript. A lost cwd reply
            # leaves only the process metadata to adopt. Its native mode stays in place.
        if trusted:
            agent.set_project(target.destination_id, target.destination_directory)
            agent._untrusted = False
        return trusted
    if acknowledged:
        return True
    if action == "retry":
        return await _adapter(target.provider).reconcile_live_policy(target, agent, effective_trust=trusted)
    return False


class _Result(NamedTuple):
    phase: str
    known: bool
    error: str | None = None


_PENDING = _Result("awaiting_observation", False, "move_location_unconfirmed")


async def _confirm_destination(reservation, target, *, acknowledged_trust, action, witness=None):
    if not await _observe(target, witness):
        return _PENDING
    await require_recovery_target(target)
    if not await Session.objects.filter(pk=target.session_id, stale=False).aexists():
        return _PENDING
    if gate._live_agent(target.session_id) is not reservation.agent:
        return _PENDING
    current = (await sync_to_async(resolve_project)(target.destination_id)).state is True
    _check_runtime(target.provider)
    if not await _live_policy(target, reservation.agent, current,
                              acknowledged=acknowledged_trust is current, action=action):
        return _PENDING
    if ((await sync_to_async(resolve_project)(target.destination_id)).state is True) != current:
        return _PENDING
    live_witness = getattr(reservation.agent, "_session_move_witness", None)
    if live_witness and live_witness.target == target and live_witness.suppressed_claude_mode:
        reservation.agent._move_suppressed_mode = live_witness.suppressed_claude_mode
    if not await gate.confirm_location(reservation, target.destination_id, policy_confirmed=True):
        return _PENDING
    return _Result("succeeded", True)


async def _reconcile(reservation, target, *, repair):
    await require_recovery_target(target)
    _check_runtime(target.provider)
    agent = reservation.agent
    location = await _locate(target, agent)
    if location == "destination":
        await settle_move_request(target, attribute_to_caller=True)
        witness = getattr(agent, "_session_move_witness", None)
        acknowledged_trust = witness.effective if witness and witness.target == target and witness.acknowledged else None
        return await _confirm_destination(reservation, target, acknowledged_trust=acknowledged_trust,
                                          action="retry" if repair else "status")
    if location == "source":
        source_trusted = await sync_to_async(_source_trusted)(target)
        source_policy = agent is None or (
            getattr(agent, "project_id", None) == target.source_id and agent._untrusted == (not source_trusted)
        )
        if await gate.confirm_location(reservation, target.source_id, policy_confirmed=source_policy):
            await settle_move_request(target, attribute_to_caller=False)
            return _Result("changed", True, "move_changed")
    return _PENDING


async def _require_unchanged(target, current, agent):
    """The trust snapshot, the target and the live agent are still the ones this move checked."""
    if (await sync_to_async(_snapshot)(target) != current
            or await require_move_target(target.session_id, target.source_id, target.destination_id) != target
            or gate._live_agent(target.session_id) is not agent):
        raise MoveError("move_changed")
    _check_runtime(target.provider)


async def _copy_files(op, target):
    """Copy the session folder into the destination, in a worker thread.

    The walk is file I/O of any size: never on the event loop, never on the
    shared asgiref thread. A cancellation stops the copy before its next entry
    and waits for the thread, so the partial report is kept. A
    :class:`CopyError` keeps its report and becomes a ``MoveError`` with its code.
    """
    request = op.copy
    cancelled = threading.Event()
    work = asyncio.ensure_future(asyncio.to_thread(
        execute_copy, target.source_directory, target.destination_directory, request.target,
        overwrite=request.overwrite, overwrite_all=request.overwrite_all, cancelled=cancelled,
    ))
    cancellation = None
    while not work.done():
        try:
            await asyncio.wait((work,))
        except asyncio.CancelledError as exc:
            cancellation = exc
            cancelled.set()
    try:
        op.copy_report = work.result()
    except CopyError as error:
        op.copy_report = error.report
        if cancellation is None:
            raise MoveError(error.code) from error
    if cancellation is not None:
        raise cancellation


async def _execute(op, edit, reapply, after_turn, reconciliation_only):
    reservation = op.reservation
    target = op.preview.target
    _check_runtime(target.provider)
    agent = await gate.wait_until_movable(reservation, after_turn=after_turn)
    op.publish("moving")
    if reservation.reconciliation_required:
        if not await Session.objects.filter(pk=target.session_id, hidden=False).aexists():
            raise MoveError("session_not_found")
        from twicc.providers.claude_code.agent.move_recovery import read_move_target
        original = await read_move_target(target.session_id, target.destination_id)
        if not original:
            return _PENDING
        result = await _reconcile(reservation, original, repair=True)
        if reconciliation_only or result.phase != "changed" or not result.known:
            return result
    elif reconciliation_only:
        raise MoveError("move_changed")

    actual = await require_move_target(target.session_id, target.source_id, target.destination_id)
    if actual != target:
        raise MoveError("move_changed")
    if agent is not gate._live_agent(target.session_id) or (
        agent and getattr(agent, "provider", target.provider) != target.provider
    ):
        raise MoveError("move_changed")

    _check_runtime(target.provider)
    if edit and edit.trusted is not None and edit.propagation is None:
        edit = edit._replace(propagation=await sync_to_async(trust._is_git)(target.destination_directory))
    # Trusting a repository can also change the effective trust of the source worktree.
    # Capture the mode that the current turn actually used before saving the decision.
    suppressed_mode = None
    if (agent is not None and target.provider == Provider.CLAUDE_CODE
            and op.preview.source_trust.state is not True):
        reservation.permission_mode = agent.agent_settings.permission_mode
        suppressed_mode = await sync_to_async(_suppressed_claude_mode)(target.session_id)
    current = await run_under_db_write_lock(lambda: sync_to_async(_apply_edit)(op.preview, edit))
    if suppressed_mode and current.source_trust.state is True:
        # A native trust challenge can release the idle settings check in the source.
        agent._move_suppressed_mode = suppressed_mode
    if edit:
        op.edit_saved = True
        await trust.project_saved_decision(target.destination_id, current.destination.directory)
    trusted = current.destination_trust.state is True
    if target.provider == Provider.CLAUDE_CODE and not trusted:
        op.directory = target.destination_directory
        return _Result("needs_trust", True)
    if reapply and not await trust.reapply_claude_trust(
        current.destination, current.destination_trust, target.destination_directory,
    ):
        raise MoveError("move_changed")

    # A cold move has no live agent to retain the witness while finish persists its fence.
    witness = op.witness = _Witness(target, agent, suppressed_claude_mode=suppressed_mode)
    try:
        await gate.arm_location_change(reservation, target)
        await _require_unchanged(target, current, agent)
        if op.copy is not None:
            # The turn is over: files written during it are copied too.
            await _copy_files(op, target)
            # A copy can be long. The provider moves only the session this move checked.
            await _require_unchanged(target, current, agent)
        _witnesses[target.session_id] = witness
        if agent is not None:
            agent._session_move_witness = witness
        op.control_started = True
        try:
            async with asyncio.timeout(CONTROL_SECONDS):
                reply = await _adapter(target.provider).move_session(
                    target, agent, effective_trust=trusted, before_dispatch=partial(note_move_dispatch, origin=op.origin),
                )
        except Exception:
            logger.warning("Missing move control result for %s", target.session_id, exc_info=True)
            reply = ProviderMoveResult("uncertain")
        if reply.kind in ("applied", "uncertain"):
            op.publish("awaiting_observation")
            witness.uncertain = reply.kind == "uncertain"
            location = await _locate(target, agent) if witness.uncertain else "destination"
            # A confirmed source or third location cannot explain a later external move.
            await settle_move_request(target, attribute_to_caller=location in ("unknown", "destination"))
            if witness.uncertain and location != "destination":
                return _PENDING
            witness.acknowledged = reply.kind == "applied"
            witness.effective = trusted
            witness.moved = True
            witness.evidence.set()
            return await _confirm_destination(reservation, target, acknowledged_trust=trusted if witness.acknowledged else None,
                                              action="control", witness=witness)

        await settle_move_request(target, attribute_to_caller=False)
        if await _row_project(target.session_id) != target.source_id:
            return _PENDING
        if reply.kind == "needs_trust" and target.provider == Provider.CLAUDE_CODE:
            op.directory, op.trust_root = reply.directory, reply.trust_root
            if reply.directory == target.destination_directory:
                op.challenge = None if reapply else current
            return _Result("needs_trust", True)
        return _Result("changed" if reply.kind == "busy" else "failed", True,
                       "move_busy" if reply.kind == "busy" else "move_failed")
    except asyncio.CancelledError:
        if op.control_started:
            await settle_move_request(target, attribute_to_caller=True)
        raise
    finally:
        witness.evidence.set()
        if not (witness.moved or witness.uncertain) or witness.observed.is_set():
            if _witnesses.get(target.session_id) is witness:
                del _witnesses[target.session_id]


async def _run(op, edit, reapply, after_turn, reconciliation_only, admit):
    result = _Result("failed", False, "move_failed")
    admitted = admit is None
    try:
        if admit is not None:
            await admit()
            admitted = True
        result = await _execute(op, edit, reapply, after_turn, reconciliation_only)
    except (MoveError, MoveTargetError, gate.GateError) as exc:
        known = not op.control_started and not op.reservation.reconciliation_required
        # A copy error is a failure of this move, not a change of its context.
        phase = ("cancelled" if exc.code == "move_cancelled"
                 else "failed" if exc.code in COPY_ERROR_CODES else "changed")
        result = _Result(phase if admitted else "failed", known, exc.code)
    except asyncio.CancelledError:
        if not op.control_started and not op.reservation.reconciliation_required:
            result = _Result("cancelled", True, "move_cancelled")
        else:
            result = _PENDING
        raise
    except Exception:
        logger.exception("Session move failed for %s", op.preview.target.session_id)
        if not op.control_started and not op.reservation.reconciliation_required:
            result = _Result("failed", True, "move_failed")
        else:
            result = _PENDING
    finally:
        op.reservation.on_wait_change = None
        outcome = {"succeeded": "success", "cancelled": "cancelled"}.get(result.phase, "failed")
        try:
            await gate.finish(op.reservation, outcome if admitted else "cancelled", location_known=result.known)
        except Exception:
            logger.exception("Could not finish move for %s", op.preview.target.session_id)
            result = _Result("failed", False, "move_recovery_unavailable")
        op.settled = True
        if result is _PENDING and op.witness is not None and op.witness.observed.is_set():
            # The watcher can commit after the last row read, while finish persists its fence.
            target = op.preview.target
            try:
                phase = await reconcile_move(target.session_id, target.destination_id, source_id=target.source_id,
                                             watcher=True)
                if phase == "succeeded":
                    result = _Result("succeeded", True)
            except Exception:
                logger.warning("Late observation remains pending for %s", target.session_id, exc_info=True)
        op.error = result.error
        op.publish(result.phase)
        op.on_change = None
        if result.known:
            _forget_witness(op.reservation.agent, op.preview.target)
        op.witness = None
        op.reservation = None
        asyncio.get_running_loop().call_later(RESULT_SECONDS, _operations.pop, (op.owner, op.request_id), None)


async def reconcile_move(session_id, destination_id, *, source_id=None, watcher=False):
    """Serialize status readers. A watcher need not join a reader draining that same watcher."""
    lock = _observation_locks.setdefault(session_id, asyncio.Lock())
    if watcher and lock.locked():
        return "awaiting_observation"
    async with lock:
        if watcher:
            committed = Session.objects.filter(pk=session_id, project_id=destination_id, stale=False)
            if gate.unconfirmed_destination(session_id) != destination_id or not await committed.aexists():
                return "awaiting_observation"
        return await _reconcile_move(session_id, destination_id, source_id=source_id)


async def _reconcile_move(session_id, destination_id, *, source_id):
    """Read-only recovery for a private status request, after socket authorization.

    A fenced live Codex whose policy ACK was lost needs an explicit recovery
    attempt. Status never writes native trust, cwd or policy.
    """
    from twicc.providers.claude_code.agent.move_recovery import read_move_target

    if any(not op.settled and op.preview.target.session_id == session_id for op in _operations.values()):
        return "awaiting_observation"
    fenced = gate.unconfirmed_destination(session_id)
    if fenced is not None and fenced != destination_id:
        return "changed"
    target = await read_move_target(session_id, destination_id)
    if not target:
        # A confirmed operation clears its crash fence. The latest committed
        # transition retains its original source, including for hidden sessions.
        event = await TimelineEvent.objects.filter(session_id=session_id, kind=TimelineKind.SESSION_PROJECT_CHANGED
                                                  ).order_by("-occurred_at", "-id").values_list("data", flat=True).afirst()
        if not event or event.get("new_project_id") != destination_id:
            return "changed" if await _row_project(session_id) != destination_id else "awaiting_observation"
        old_id = event.get("old_project_id")
        session = await Session.objects.filter(pk=session_id).values("provider").afirst()
        if not session:
            return "awaiting_observation"
        target = await recorded_move_target(session_id, Provider(session["provider"]), old_id, destination_id)
        if not target.destination_directory:
            return "awaiting_observation"
    if source_id is not None and source_id != target.source_id:
        return "changed"
    _check_runtime(target.provider)
    if not fenced:
        await require_recovery_target(target)
        location = await _locate(target, gate._live_agent(session_id))
        if location == "destination" and await _observe(target):
            return "succeeded"
        return "changed" if location == "source" else "awaiting_observation"
    try:
        reservation = gate.reserve(session_id, "status", destination_project_id=destination_id)
    except gate.GateError as exc:
        if exc.code == "move_busy":
            return "awaiting_observation"
        raise
    result = _PENDING
    try:
        result = await _reconcile(reservation, target, repair=False)
    finally:
        await gate.finish(reservation, "success" if result.phase == "succeeded" else "failed",
                          location_known=result.known)
        if result.known:
            _forget_witness(reservation.agent, target)
    return result.phase
