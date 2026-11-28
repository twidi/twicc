"""In-memory tracker of the causes that can open a timeline turn.

Spec: ``docs/plans/2026-11-27-timeline-turn-triggers-design.md``. Sources: §4. Class A (TwiCC sends the
prompt), class B (the CLI injects it) and the "Pending causes" rule: §6. Bounded state: §8.

Pure: no DB, no Django model. The agent feeds it the deliveries and the stream announcements, then asks it at
each root activity which cause, if any, opened the new turn.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import NamedTuple

from twicc.agent.completion_types import NativeMessageRef
from twicc.context_injection import strip_context_blocks


class TriggerSource(StrEnum):
    """The sources of a ``turn_trigger.received`` entry (spec §4)."""

    CRON = "cron"
    WAKEUP = "wakeup"
    BACKGROUND_TASK = "background_task"
    SHELL_NOTICE = "shell_notice"
    CRON_RESTORE = "cron_restore"
    CRON_RENEWAL = "cron_renewal"
    ERROR_RESUME = "error_resume"
    ATTACHMENTS_ONLY = "attachments_only"
    UNKNOWN = "unknown"


# Class A: TwiCC sends the prompt (spec §6). The other sources are class B announcements.
CLASS_A_SOURCES: frozenset[TriggerSource] = frozenset(
    {
        TriggerSource.SHELL_NOTICE,
        TriggerSource.CRON_RESTORE,
        TriggerSource.CRON_RENEWAL,
        TriggerSource.ERROR_RESUME,
        TriggerSource.ATTACHMENTS_ONLY,
    }
)

# Class A prefixes, tested after the ``<twicc:context>`` block is stripped (spec §6, class A).
_PREFIX_SOURCES: tuple[tuple[str, TriggerSource], ...] = (
    ("<twicc-cron-restart>", TriggerSource.CRON_RESTORE),
    ("<twicc-cron-renewal>", TriggerSource.CRON_RENEWAL),
    ("<twicc-resume>", TriggerSource.ERROR_RESUME),
)

# ``command_lifecycle.wakeup_source`` values that name a class B source (spec §4).
_WAKEUP_SOURCES: dict[str, TriggerSource] = {
    "schedule_wakeup": TriggerSource.CRON,
    "loop_wakeup": TriggerSource.WAKEUP,
}


class TriggerCause(NamedTuple):
    """One pending cause: a delivery (class A or ordinary) or a class B announcement.

    ``source`` is None for an ordinary delivery. ``line_uuid`` is the JSONL prompt line uuid of a ``cron`` /
    ``wakeup`` announcement. ``source_ref`` is a ``NativeMessageRef._asdict()`` of the trigger line when known.
    ``key``: a delivery → its token; a ``command_lifecycle`` → its ``command_uuid``; a task notification →
    ``"task:" + task_id``.
    """

    source: TriggerSource | None
    text: str | None = None
    status: str | None = None
    attachment_count: int | None = None
    line_uuid: str | None = None
    source_ref: dict | None = None
    origin: dict | None = None
    key: str = ""


class RootActivityOutcome(NamedTuple):
    """The decision at a root activity: the trigger of the opened turn, and the other pending causes."""

    trigger: TriggerCause | None
    dropped: tuple[TriggerCause, ...]


def classify_delivery(text: str, *, shell_notice: bool, attachment_count: int) -> TriggerSource | None:
    """Return the class A source of a TwiCC delivery, or None for an ordinary delivery (spec §6, class A)."""
    if shell_notice:
        return TriggerSource.SHELL_NOTICE
    stripped = strip_context_blocks(text).lstrip()
    for prefix, source in _PREFIX_SOURCES:
        if stripped.startswith(prefix):
            return source
    if not stripped and attachment_count > 0:
        return TriggerSource.ATTACHMENTS_ONLY
    return None


# The wrapper of a TwiCC internal prompt: a ``<twicc-…>`` opening tag at the start, and its closing tag at the end when
# the prompt has one (``<twicc-cron-restart>`` has none).
_PROMPT_WRAPPER_RE = re.compile(r"\A\s*<(twicc-[a-z][a-z-]*)>\s*(.*?)\s*(?:</\1>)?\s*\Z", re.DOTALL)


def delivered_trigger_text(text: str) -> str:
    """The text a class A trigger keeps (spec §6, "Text kept").

    Neither the injected ``<twicc:context>`` block nor the ``<twicc-…>`` wrapper of a TwiCC internal prompt (cron
    restore, cron renewal, error resume) is shown: they are markers for the agent, not content.
    """
    text = strip_context_blocks(text)
    match = _PROMPT_WRAPPER_RE.match(text)
    return match.group(2) if match else text


class TurnTriggerTracker:
    """Pending causes since the last root activity, in-flight delivery uuids and task owner records (spec §6).

    ``track_lifecycle`` is True only for the SDK Claude agent, the only provider with ``command_lifecycle``.
    When False, no in-flight uuid is kept, so the state stays bounded on Codex and hybrid (spec §8).
    """

    def __init__(self, *, track_lifecycle: bool) -> None:
        self._track_lifecycle = track_lifecycle
        # Insertion-ordered by cause key: re-noting a key keeps its first position.
        self._pending: dict[str, TriggerCause] = {}
        # TwiCC delivery uuid → its cause, until its ``completed`` / ``cancelled`` lifecycle.
        self._in_flight: dict[str, TriggerCause] = {}
        # task_id → main_owned, from ``task_started`` until its notification or a TwiCC stop.
        self._task_owners: dict[str, bool] = {}

    @property
    def is_empty(self) -> bool:
        """True when the tracker holds no state at all."""
        return not (self._pending or self._in_flight or self._task_owners)

    def _add_pending(self, cause: TriggerCause) -> None:
        # Assignment: a re-noted key keeps its first position and takes the latest value.
        self._pending[cause.key] = cause

    def note_delivery(self, uuid: str, cause: TriggerCause) -> None:
        """Note a TwiCC delivery as a pending cause; keep its uuid in flight when tracking lifecycles.

        The key is the uuid (the delivery token). A pending ``unknown`` announcement of the same uuid (its
        ``started`` came first) is replaced: a TwiCC delivery uuid is never ``unknown`` (spec §6, class B).
        """
        if not cause.key:
            cause = cause._replace(key=uuid)
        self._add_pending(cause)
        if self._track_lifecycle:
            self._in_flight[uuid] = cause

    def forget_delivery(self, uuid: str) -> None:
        """Drop a rejected delivery: its pending cause (if still pending) and its in-flight uuid."""
        self._pending.pop(uuid, None)
        self._in_flight.pop(uuid, None)

    def note_lifecycle(self, command_uuid: str, state: str, wakeup_source: str | None) -> TriggerCause | None:
        """Handle a ``command_lifecycle`` event (spec §6, class B).

        ``started`` of an in-flight delivery re-arms it as a pending cause and returns None. Any other
        ``started`` returns the new pending announcement (``cron``, ``wakeup`` or ``unknown``).
        ``completed`` / ``cancelled`` forget the in-flight uuid.
        """
        if not self._track_lifecycle:
            return None
        if state in ("completed", "cancelled"):
            self._in_flight.pop(command_uuid, None)
            return None
        if state != "started":
            return None
        delivery = self._in_flight.get(command_uuid)
        if delivery is not None:
            self._add_pending(delivery)
            return None
        source_ref = NativeMessageRef(kind="claude_uuid", native_id=command_uuid)._asdict()
        source = _WAKEUP_SOURCES.get(wakeup_source)
        if source is None:
            announcement = TriggerCause(source=TriggerSource.UNKNOWN, source_ref=source_ref, key=command_uuid)
        else:
            announcement = TriggerCause(source=source, line_uuid=command_uuid, source_ref=source_ref, key=command_uuid)
        self._add_pending(announcement)
        return announcement

    def forget_pending(self, key: str) -> None:
        """Drop a pending cause by key (no-op when absent): a repeated announcement of a decided fire."""
        self._pending.pop(key, None)

    def note_task_started(self, task_id: str, *, main_owned: bool) -> None:
        """Record the owner of a task. A repeated ``task_started`` keeps the first record."""
        self._task_owners.setdefault(task_id, main_owned)

    def forget_task(self, task_id: str) -> None:
        """Drop the owner record of a task TwiCC stopped: its notification is then not owned."""
        self._task_owners.pop(task_id, None)

    def note_task_notification(self, task_id: str, *, status: str | None, summary: str | None) -> None:
        """Add a ``background_task`` pending cause for a task positively owned by the main agent."""
        if self._task_owners.pop(task_id, False):
            self._add_pending(
                TriggerCause(source=TriggerSource.BACKGROUND_TASK, text=summary, status=status, key=f"task:{task_id}")
            )

    def on_root_activity(self, *, opened: bool) -> RootActivityOutcome:
        """Decide the trigger at a root activity and clear the pending causes (spec §6, "Pending causes").

        Continuing the open turn drops every cause. Opening a turn: any ordinary delivery → no trigger;
        else the first class A delivery; else the first announcement.
        """
        pending = tuple(self._pending.values())
        self._pending.clear()
        trigger = None
        if opened and all(cause.source is not None for cause in pending):
            trigger = next((cause for cause in pending if cause.source in CLASS_A_SOURCES), None)
            if trigger is None and pending:
                trigger = pending[0]
        dropped = tuple(cause for cause in pending if cause is not trigger)
        return RootActivityOutcome(trigger=trigger, dropped=dropped)
