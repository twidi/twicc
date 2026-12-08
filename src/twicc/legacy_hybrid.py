"""Legacy of the removed hybrid Claude CLI mode.

The mode ran the real Claude CLI in tmux instead of the SDK. It is gone, but
``Session.hybrid=True`` rows stay: they are listed and readable, and every path
that would start an agent on them refuses. Spec
``docs/plans/2026-12-08-remove-hybrid-claude-cli-design.md``: D1 (read-only
legacy rows) and D4 (startup cleanup of the live leftovers).
"""

from __future__ import annotations


def is_legacy_hybrid_session(session_id: str) -> bool:
    """Whether the row of *session_id* ran in the removed hybrid CLI mode (sync, any thread).

    Row only: no new session is hybrid, so a session without a row is not one.
    """
    from twicc.core.models import Session

    return bool(Session.objects.filter(pk=session_id).values_list("hybrid", flat=True).first())
