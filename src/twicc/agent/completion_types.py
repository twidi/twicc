"""Immutable controller facts; these values never contain transcript text."""

from typing import NamedTuple


class NativeMessageRef(NamedTuple):
    kind: str  # claude_uuid, claude_message, codex_item, unresolved
    native_id: str
    turn_id: str | None = None


class VerifiedMessageRef(NamedTuple):
    """Runtime timeline proof with the interval's opening source scope."""

    ref: NativeMessageRef
    provider: str
    source_floor: int
    storage_incarnation: str | None
    history_epoch: int | None


class CompletionCandidate(NamedTuple):
    turn_id: str
    revision: int
    deadline: float


class CompletionSnapshot(NamedTuple):
    turn_id: str
    run_id: str
    ordinal: int
    revision: int
    first_ref: NativeMessageRef | None
    final_refs: tuple[NativeMessageRef, ...]
    outcome: str | None
    # The stop category of a provider_error close (spec 2026-11-21 error stops §5.3), else None.
    stop_error: str | None = None
    # A provider_error close that only the user may resume (spend or billing limit);
    # auto-resume design 2026-12-02 §4.4. Always False for other outcomes.
    resume_blocked: bool = False


class CompletionInput(NamedTuple):
    """Immutable admission facts; a receipt exposes only committed acceptance."""

    turn_id: str | None
    admission_cursor: int
    status: str
