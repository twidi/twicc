"""Read the kept results of agent-created ephemeral runs (drop kind ``ephemeral:wait``).

The CLI and the MCP call it for an id they do not find as a recorded
session: ``session wait-reply``, ``sessions wait-reply`` and
``create-session --ephemeral --wait-reply``. One request waits at most
``WAIT_SLICE_SECONDS``; the caller sends another one to wait longer.
Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.4.
"""

from __future__ import annotations

import math
from typing import NamedTuple

from twicc.agent import ephemeral_results
from twicc.agent.ephemeral_results import MAX_SESSION_IDS
from twicc.core.services.session_update import UpdateSessionError


class EphemeralWaitResult(NamedTuple):
    success: bool
    errors: list[UpdateSessionError] | None
    status_extra: dict


def _invalid(field: str, message: str) -> EphemeralWaitResult:
    return EphemeralWaitResult(False, [UpdateSessionError(field, "invalid_payload", message)], {})


def _describe(session_id: str, state: str | None, want_text: bool) -> dict:
    if state is None:
        return {"state": "unknown"}
    if state == "live":
        return {"state": "live"}
    kept = ephemeral_results.result(session_id)
    if kept is None:  # Not reachable in the same tick as the wait; kept as a safe answer.
        return {"state": "unknown"}
    entry: dict = {"state": "ended", "outcome": kept.outcome}
    if want_text:
        entry["text"] = kept.text
    if kept.error is not None:
        entry["error"] = kept.error
    return entry


async def wait_ephemeral_results_from_payload(payload: dict) -> EphemeralWaitResult:
    """Return the state of each id once one of them is not live, or after ``max_wait`` seconds.

    Payload: ``{"session_ids": [str], "max_wait": float, "want_text": bool}``.
    ``max_wait`` is clamped to ``[0, WAIT_SLICE_SECONDS]``. Status extra:
    ``{"results": {id: {"state": "live" | "unknown"} | {"state": "ended", "outcome", "text"?, "error"?}}}``.
    """
    session_ids = payload.get("session_ids")
    if (not isinstance(session_ids, list) or not session_ids or len(session_ids) > MAX_SESSION_IDS
            or not all(isinstance(session_id, str) for session_id in session_ids)):
        return _invalid("session_ids", f"session_ids must be a non-empty list of at most {MAX_SESSION_IDS} strings.")
    max_wait = payload.get("max_wait")
    if isinstance(max_wait, bool) or not isinstance(max_wait, int | float) or math.isnan(max_wait):
        return _invalid("max_wait", "max_wait must be a number.")
    want_text = payload.get("want_text")
    if not isinstance(want_text, bool):
        return _invalid("want_text", "want_text must be a boolean.")

    delay = min(max(float(max_wait), 0.0), ephemeral_results.WAIT_SLICE_SECONDS)
    states = await ephemeral_results.wait(session_ids, delay)
    results = {session_id: _describe(session_id, states.get(session_id), want_text) for session_id in session_ids}
    return EphemeralWaitResult(True, None, {"results": results})
