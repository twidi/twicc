"""Non-interactive entry point to the same provider move used by the session dialog."""

import asyncio
import os
from uuid import uuid4

from asgiref.sync import sync_to_async

from twicc.agent import session_move_gate as gate
from twicc.core.enums import Provider
from twicc.core.session_availability import SESSION_UNAVAILABLE, aunavailable_reason_by_id, unavailable_message
from twicc.core.services import session_move as moves
from twicc.core.services.session_move_targets import MoveTargetError, require_move_target, visible_move_source
from twicc.core.services.session_update import UpdateSessionError, UpdateSessionResult
from twicc.paths import project_id_for_move
from twicc.projectless import is_at_or_inside_root, is_projectless
from twicc.request_origin import ACTOR_AGENT, current_origin
from twicc.trust import resolve_project


_MESSAGES = {
    "invalid_target": "Choose a different existing project or worktree with a valid directory.",
    "projectless_destination": "A session cannot move into the projectless sessions. Choose a project.",
    "session_not_found": "The saved session was not found or is hidden.",
    "session_stale": "The session's saved transcript is missing.",
    "session_unavailable": "This session's history is unavailable.",
    "session_hybrid": "A hybrid session cannot be moved.",
    "session_subagent": "A subagent cannot be moved independently.",
    "provider_disabled": "The session provider is not running.",
    "provider_unsupported": "The session provider does not support moves.",
    "move_busy": "The session is busy. Retry after the current turn or move finishes.",
    "move_changed": "The session, destination, or trust settings changed. Check them before retrying.",
    "source_changed": "The session changed projects. Check its current project before retrying.",
    "move_location_unconfirmed": "The session may already have moved. Check its location in the TwiCC move dialog.",
    "move_cancelled": "The move was cancelled.",
    "move_send_retained": "A previous move holds pending messages. Review them in the TwiCC move dialog.",
    "move_recovery_unavailable": "TwiCC could not verify the session location. Check the move dialog before retrying.",
}


def _reject(code, message=None, *, field="session_id"):
    error = UpdateSessionError(field, code, message or _MESSAGES.get(code, "TwiCC could not complete the session move."))
    return UpdateSessionResult(False, None, None, None, [error])


async def _move_error(session_id, code):
    if code == SESSION_UNAVAILABLE:
        reason = await aunavailable_reason_by_id(session_id)
        if reason is not None:
            return _reject(code, unavailable_message(session_id, reason))
    return _reject(code, field="project" if code == "invalid_target" else "session_id")


async def _is_projectless_destination(project):
    """The projectless id, or a path at or inside the projectless root (spec §4.5)."""
    if is_projectless(project):
        return True
    return os.path.isabs(project) and is_at_or_inside_root(await asyncio.to_thread(os.path.realpath, project))


def _trust_required(directory):
    return _reject("needs_trust", f"Claude Code requires a trusted destination. Review trust for {directory!r} "
                   "in the TwiCC move dialog before retrying.", field="project")


async def move_session_from_payload(payload: dict) -> UpdateSessionResult:
    session_id = payload.get("session_id")
    project = payload.get("project")
    after_turn = payload.get("after_turn", False)
    if not isinstance(project, str) or not project.strip():
        return _reject("invalid_target", field="project")
    if type(after_turn) is not bool or set(payload) - {"kind", "session_id", "project", "after_turn"}:
        return _reject("invalid_move", "Use a session ID, an existing destination, and an optional after_turn flag.")
    if await _is_projectless_destination(project):
        return _reject("projectless_destination", field="project")

    try:
        source_id, provider = await visible_move_source(session_id)
        # Directory keys differ between providers for long paths and some Unicode characters.
        is_path = os.path.isabs(project)
        destination_id = project_id_for_move(provider, project) if is_path else project
        target = await require_move_target(session_id, source_id, destination_id)
        if is_path and project != target.destination_directory:
            return _reject("invalid_target", field="project")
        preview = await moves.preview_target(target)
        if provider == Provider.CLAUDE_CODE and preview.destination_trust.state is not True:
            return _trust_required(target.destination_directory)
        if moves.session_is_busy(session_id):
            origin = current_origin()
            if after_turn and origin and origin.actor == ACTOR_AGENT and origin.actor_ref == session_id:
                return _reject("move_busy", "The calling session cannot wait for its own turn to finish.")
            if not after_turn:
                return _reject("move_busy")

        if gate.unconfirmed_destination(session_id) is not None:
            return _reject("move_location_unconfirmed")
        op = moves.start_move("command", str(uuid4()), preview, None, after_turn=after_turn)
        await asyncio.shield(op.task)
    except (MoveTargetError, moves.MoveError, gate.GateError) as exc:
        return await _move_error(session_id, exc.code)

    if op.phase == "succeeded":
        return UpdateSessionResult(True, session_id, provider.value, destination_id, None)
    if op.phase == "needs_trust":
        directory = op.directory or target.destination_directory
        message = f"TwiCC trusts this destination, but Claude Code still requires trust for {directory!r}."
        if op.trust_root and op.trust_root != op.directory:
            message += f" Claude Code also reported the trust root {op.trust_root!r}."
        return _reject("needs_trust", message + " Review trust in the TwiCC move dialog before retrying.", field="project")
    if op.error == "move_changed" and not op.control_started and provider == Provider.CLAUDE_CODE:
        # Trust can be revoked while the command waits for a turn. Explain that refusal too.
        if (await sync_to_async(resolve_project)(destination_id)).state is not True:
            return _trust_required(target.destination_directory)
    return await _move_error(session_id, op.error or "move_failed")
