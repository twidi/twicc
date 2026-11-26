"""Repair of old Codex ``compacted`` contents stored with their history copies.

A stage of the daily content maintenance pass. Design:
``docs/plans/2026-11-26-codex-compaction-history-repair-design.md``.

State (§6): two nullable columns on the one-row ``ContentCompressionSweep`` table. The stage runs only
after a successful ``record_sweep_state``, so the row exists, and each write updates only its own column:
``record_sweep_state`` and these helpers never overwrite each other's fields.

Read side (§7.1-§7.3), off the writer lock: a page of Codex session ids, the ``compact_summary`` items of
these sessions, and the preparation of one item's ``RepairPlan``. The plan carries the observed ids and
digests that guard its publication.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import NamedTuple

from django.db.models import Q

from twicc.core.content_storage.codec import decode_content, encode_plain
from twicc.core.content_storage.transactions import immediate_content_transaction
from twicc.core.content_storage.types import EncodedContent
from twicc.core.enums import ItemKind, Provider
from twicc.core.models import ContentCompressionSweep, Session, SessionItem, SessionItemContent
from twicc.providers.helpers import get_provider_helpers

# Codex sessions read per page of a walk (§7.1).
PAGE_SIZE = 50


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


class RepairCandidate(NamedTuple):
    """A ``compact_summary`` item and its two content references, as read for the repair."""

    item_id: int
    session_id: str
    # None: inline legacy content, skipped by the preparation.
    current_id: int | None
    original_id: int | None


class RowRewrite(NamedTuple):
    """An in-place rewrite of one content row, guarded by the digest observed at preparation."""

    content_id: int
    observed_sha256: bytes
    encoded: EncodedContent


class RepairPlan(NamedTuple):
    """What the publication of one item writes, with the observations its guards compare against."""

    item_id: int
    session_id: str
    current: RowRewrite | None
    original: RowRewrite | None
    # Point the item's original reference to its current row.
    merge: bool
    # With ``merge``: empty the old original row in place (no other referencer remains).
    empty_original: bool
    # The item's original reference as observed (the merge guards on it).
    original_id: int | None
    observed_current_id: int
    # The old original row's digest, set whenever ``empty_original`` (the emptying guard needs it).
    observed_original_sha256: bytes | None


def repair_session_page(after: str | None) -> list[str]:
    """The next ``PAGE_SIZE`` Codex session ids, by id, after ``after`` (from the first one when None)."""
    sessions = Session.objects.filter(provider=Provider.CODEX.value)
    if after is not None:
        sessions = sessions.filter(id__gt=after)
    return list(sessions.order_by('id').values_list('id', flat=True)[:PAGE_SIZE])


def repair_candidates(session_ids: Sequence[str]) -> list[RepairCandidate]:
    """The ``compact_summary`` items of the sessions, in line order: one seek on ``idx_session_kind_line`` each."""
    candidates = []
    for session_id in session_ids:
        rows = SessionItem.objects.filter(session_id=session_id, kind=ItemKind.COMPACT_SUMMARY.value).order_by(
            'line_num').values_list('id', 'session_id', 'current_content_id', 'original_content_id')
        candidates.extend(RepairCandidate(*row) for row in rows)
    return candidates


class _DecodedRow(NamedTuple):
    id: int
    sha256: bytes
    session_ids: list[str]
    text: str


def _load(content_id: int) -> _DecodedRow:
    """Read one content row once and decode it; every needed column comes from that one instance.

    A second read of a column stored after ``payload`` would walk the payload's overflow chain again.
    Raises ``ContentIntegrityError`` on a corrupt row.
    """
    row = SessionItemContent.objects.get(pk=content_id)
    return _DecodedRow(row.pk, bytes(row.sha256), row.session_ids, decode_content(row))


def _rewrite(row: _DecodedRow, text: str) -> RowRewrite:
    return RowRewrite(row.id, row.sha256, encode_plain(text))


def prepare_repair(candidate: RepairCandidate) -> RepairPlan | None:
    """Plan the repair of one item (§7.3), or None when nothing changes a row and no merge is planned.

    Raises ``ContentIntegrityError`` when a row is corrupt (the stage maps it to ``failed``).
    """
    if candidate.current_id is None:
        return None
    source_line = get_provider_helpers(Provider.CODEX).source_line
    current = _load(candidate.current_id)
    current_reduced = source_line(current.text)
    current_rewrite = _rewrite(current, current_reduced) if current_reduced != current.text else None
    original_id = candidate.original_id
    merge = empty_original = False
    original_rewrite = observed_original_sha256 = None

    if original_id is not None and original_id != current.id:
        original = _load(original_id)
        original_reduced = source_line(original.text)
        if original_reduced != current_reduced:
            if original_reduced != original.text:
                original_rewrite = _rewrite(original, original_reduced)
        elif original.session_ids == [candidate.session_id]:
            # The owner list rules out other sessions; one bounded read rules out the item's own session.
            referenced = SessionItem.objects.filter(session_id=candidate.session_id).filter(
                Q(current_content_id=original.id) | Q(original_content_id=original.id),
            ).exclude(pk=candidate.item_id).exists()
            merge, empty_original = True, not referenced
            # The current row is rewritten even when its text already is the reduction: it becomes plain.
            current_rewrite = _rewrite(current, current_reduced)
            if empty_original:
                observed_original_sha256 = original.sha256
        # Otherwise other owners share the original: it keeps its full text (residue).

    if current_rewrite is None and original_rewrite is None and not merge:
        return None
    return RepairPlan(
        candidate.item_id, candidate.session_id, current_rewrite, original_rewrite, merge, empty_original,
        original_id, current.id, observed_original_sha256,
    )
