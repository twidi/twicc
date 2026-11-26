"""Repair of old Codex ``compacted`` contents stored with their history copies.

A stage of the daily content maintenance pass. Design:
``docs/plans/2026-11-26-codex-compaction-history-repair-design.md``.

State (§6): two nullable columns on the one-row ``ContentCompressionSweep`` table. The stage runs only
after a successful ``record_sweep_state``, so the row exists, and each write updates only its own column:
``record_sweep_state`` and these helpers never overwrite each other's fields.
"""

from datetime import datetime
from typing import NamedTuple

from twicc.core.content_storage.transactions import immediate_content_transaction
from twicc.core.models import ContentCompressionSweep


class RepairState(NamedTuple):
    """The repair's persisted columns of the ``ContentCompressionSweep`` row."""

    # Restart hint: the last Codex session id of a fully handled page. None: start from the first page.
    after: str | None
    # Done marker, set after a confirmation walk. Never cleared.
    done_at: datetime | None


def read_repair_state() -> RepairState | None:
    """The repair's state, or None when no maintenance pass was ever recorded."""
    row = ContentCompressionSweep.objects.filter(pk=1).values(
        'compaction_repair_after', 'compaction_repair_done_at').first()
    if row is None:
        return None
    return RepairState(row['compaction_repair_after'], row['compaction_repair_done_at'])


def write_repair_hint(after: str | None, active: frozenset[str]) -> None:
    """Persist the restart hint. ``active`` (appended by ``_apply``) is ignored."""
    with immediate_content_transaction():
        ContentCompressionSweep.objects.filter(pk=1).update(compaction_repair_after=after)


def write_repair_done(now: datetime, active: frozenset[str]) -> None:
    """Persist the done marker. ``active`` (appended by ``_apply``) is ignored."""
    with immediate_content_transaction():
        ContentCompressionSweep.objects.filter(pk=1).update(compaction_repair_done_at=now)
