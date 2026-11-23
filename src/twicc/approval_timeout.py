"""Configurable rule for unanswered approval requests.

Design: ``docs/plans/2026-11-23-approval-timeout-setting-spec.md``. Two synced
settings choose what TwiCC does when nobody answers an armed approval request:
the action (``deny``, ``approve`` or ``wait``) and the delay before it runs.

Both keys are human-only: the settings CLI refuses them, so an agent cannot
change the rule that applies to its own requests.

This module stays light (no agent or Django import at module level) so that
``twicc.synced_settings`` can import its defaults.
"""

from __future__ import annotations

from typing import NamedTuple

ACTION_KEY = "approvalTimeoutAction"
SECONDS_KEY = "approvalTimeoutSeconds"

APPROVAL_TIMEOUT_ACTIONS: tuple[str, ...] = ("deny", "approve", "wait")
DEFAULT_APPROVAL_TIMEOUT_ACTION = "deny"

APPROVAL_TIMEOUT_SECONDS: tuple[int, ...] = (30, 60, 120, 180, 300, 600, 900, 1800, 3600)
DEFAULT_APPROVAL_TIMEOUT_SECONDS = 120


class ApprovalTimeout(NamedTuple):
    """The rule in force: what to do, and after how many seconds."""

    action: str
    seconds: float


def read_approval_timeout() -> ApprovalTimeout:
    """Read the rule from the synced settings.

    Each key falls back on its own default when it is missing or holds a value
    outside its allowed set (a wrong type included). An invalid value therefore
    never disables the rule, and never selects ``approve``.
    """
    from twicc.synced_settings import read_synced_settings

    settings = read_synced_settings()

    action = settings.get(ACTION_KEY)
    if not isinstance(action, str) or action not in APPROVAL_TIMEOUT_ACTIONS:
        action = DEFAULT_APPROVAL_TIMEOUT_ACTION

    seconds = settings.get(SECONDS_KEY)
    # ``type(...) is int`` rejects ``bool`` (a subclass of ``int``) and floats.
    if type(seconds) is not int or seconds not in APPROVAL_TIMEOUT_SECONDS:
        seconds = DEFAULT_APPROVAL_TIMEOUT_SECONDS

    return ApprovalTimeout(action, seconds)
