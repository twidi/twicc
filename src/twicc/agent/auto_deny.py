"""Auto-deny of unanswered approval requests.

Design: ``docs/plans/2026-10-08-bypass-approval-auto-deny-spec.md`` (Claude) and
``docs/plans/2026-11-23-codex-yolo-approval-auto-deny-spec.md`` (Codex). In
Claude ``bypassPermissions`` and Codex ``yolo`` the provider still prompts for
some dangerous actions, and nobody is expected to watch. TwiCC denies such a
prompt after a delay without an answer, so the agent continues, like the
Claude Code CLI does. ``docs/plans/2026-11-23-approval-timeout-setting-spec.md``
makes the action and the delay configurable (``twicc.approval_timeout``). The
timer lives in ``BaseAgent._await_armable_request``; the provider decides what
is armed, with which deny value and which approve value.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Any, NamedTuple

from twicc.approval_timeout import DEFAULT_APPROVAL_TIMEOUT_SECONDS

if TYPE_CHECKING:
    from .states import PendingRequest

class AutoResolution(StrEnum):
    """How the wait for an armable request ended."""

    # A human (or an agent through the CLI) answered.
    ANSWERED = "answered"
    # The timer resolved it with the deny value: an auto-deny for the timeline.
    TIMER_DENY = "timer_deny"
    # The timer resolved it with the approve value.
    TIMER_APPROVE = "timer_approve"
    # TwiCC resolved it before its deadline (interrupt or stop rules): not an auto-deny.
    RELEASED = "released"
    # An agent-created ephemeral run: nobody can answer, so TwiCC resolved it at
    # arrival, never registered. Not an auto-deny.
    IMMEDIATE = "immediate"


class ArmableValues(NamedTuple):
    """What the provider gives the base agent for an armable request."""

    # The provider's deny value.
    deny: Any
    # The provider's allow value, for this request only.
    approve: Any
    # Epoch seconds when the provider created the request (Codex ``startedAtMs / 1000``,
    # Claude arrival): compared with the instant of an interrupt or a stop.
    origin_at: float


class ArmedOutcome(NamedTuple):
    """The response of an armable request, and how its wait ended."""

    response: Any
    resolution: AutoResolution


# Default delay only: the delay in force comes from the synced settings.
AUTO_DENY_DELAY_SECONDS = DEFAULT_APPROVAL_TIMEOUT_SECONDS

# ``loop.call_later`` runs on the monotonic clock, which does not advance
# during a machine suspend. The timer therefore re-checks the wall-clock
# deadline at most this far apart, bounding the delay after a resume.
AUTO_DENY_CHECK_INTERVAL_SECONDS = 5.0

# Names no delay: the delay is a user setting and can change between requests.
AUTO_DENY_MESSAGE = (
    "The user did not answer this permission request in time, "
    "so TwiCC denied it automatically. The action looked potentially dangerous "
    "(for example an `rm` with `-f` or `-r`, a path built from a variable, or another reason). "
    "Do not retry it as is: find another way to reach your goal, or explain to the user what you need."
)

# The deny message of a request of an agent-created ephemeral run (Claude): no
# person can answer it, so TwiCC denies it at once (design
# ``docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md`` §4.4).
IMMEDIATE_DENY_MESSAGE = "No person can answer this request: TwiCC denied it."

# Claude tools whose prompt in ``bypassPermissions`` is a safety check on a
# potentially dangerous action: the CLI's shell tools (``Monitor`` runs a shell
# command too) and file-write tools. Anything else — questions, plan reviews,
# interactive or MCP tools, a future unknown tool — keeps waiting for the human.
# ``MultiEdit`` is absent from current CLIs; keeping it covers older ones.
AUTO_DENY_TOOLS = frozenset({"Bash", "PowerShell", "Monitor", "Write", "Edit", "MultiEdit", "NotebookEdit"})


def auto_deny_remaining(pending: PendingRequest, now: float) -> float | None:
    """Seconds left before ``pending`` is auto-denied, floored at 0.

    ``None`` when the request is not armed. ``now`` is a wall-clock instant
    (``time.time()``), the clock ``auto_deny_at`` uses.
    """
    if pending.auto_deny_at is None:
        return None
    return max(0.0, round(pending.auto_deny_at - now, 1))
