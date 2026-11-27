"""The ``turn_trigger.received`` writer and the expected cron / wake-up prompt lines.

Spec: ``docs/plans/2026-11-27-timeline-turn-triggers-design.md`` (§5 data and origin, §6 "Writing" and "Text
kept", §8 performance rules).

A ``cron`` / ``wakeup`` announcement does not carry its prompt: the prompt is only in the JSONL line named by its
``command_uuid``. The agent records that uuid in :data:`LINE_EXPECTATIONS` when the announcement becomes pending.
The live slice (:func:`capture_trigger_lines`) meets the line and either keeps its text for the turn-opening
transaction, or, when the agent already armed the expectation (``turn.started`` committed without the text),
writes the entry itself. The expectation ends when the entry commits ("Written means committed").
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, NamedTuple

from django.db import transaction

from twicc.agent.turn_triggers import TriggerCause
from twicc.context_injection import strip_context_blocks
from twicc.core.services.session_timeline import record_event_sync
from twicc.core.timeline import TimelineKind, TurnTriggerData
from twicc.request_origin import SYSTEM_ORIGIN, RequestOrigin

if TYPE_CHECKING:
    from twicc.core.models import TimelineEvent

logger = logging.getLogger(__name__)


class TriggerWrite(NamedTuple):
    """Everything needed to write one trigger entry, held in memory (no read at write time)."""

    session_id: str
    project_id: str
    provider: str
    occurred_at: datetime
    cause: TriggerCause
    storage_incarnation: str | None
    history_epoch: int | None


def record_turn_trigger(write: TriggerWrite, *, text: str | None) -> TimelineEvent | None:
    """Write one ``turn_trigger.received`` entry. One insert, no read, no dedupe key. Never raises.

    ``text`` is the text kept for the source (spec §6, "Text kept"). The origin is the one captured at send
    time when the cause holds one (``attachments_only``, ``error_resume``), else ``system`` (spec §5).
    """
    cause = write.cause
    if cause.source is None:
        logger.warning("Turn trigger without a source skipped for session %s", write.session_id)
        return None
    try:
        data = TurnTriggerData(
            source=str(cause.source),
            text=text,
            attachment_count=cause.attachment_count,
            status=cause.status,
            source_refs=[cause.source_ref] if cause.source_ref else None,
            storage_incarnation=write.storage_incarnation,
            history_epoch=write.history_epoch,
        )
        origin = RequestOrigin(**cause.origin) if cause.origin else SYSTEM_ORIGIN
        return record_event_sync(
            TimelineKind.TURN_TRIGGER_RECEIVED,
            session_id=write.session_id,
            project_id=write.project_id,
            occurred_at=write.occurred_at,
            origin=origin,
            provider=write.provider,
            data=data._asdict(),
        )
    except Exception:
        logger.exception("Turn trigger could not be written for session %s", write.session_id)
        return None


class _Handout(NamedTuple):
    """An armed write handed to a slice: the slice's connection and the on-commit discard it registers."""

    connection: object
    on_commit: Callable[[], None]

    def is_pending(self) -> bool:
        """Whether the handing transaction is still open. A commit runs the discard; a rollback drops it.

        Django keeps the on-commit callbacks of an open transaction in ``run_on_commit`` and removes those of
        a rolled-back transaction or savepoint, so the handout is pending only while its callback is listed.
        """
        return any(func is self.on_commit for _sids, func, _robust in self.connection.run_on_commit)


class _Expectation(NamedTuple):
    """One expected prompt line: its text once the slice met it, the write once the agent armed it, and the
    pending handout of that write to a slice."""

    text: str | None = None
    write: TriggerWrite | None = None
    handout: _Handout | None = None


class LineMeeting(NamedTuple):
    """An armed line met by the slice: write the entry with ``text``, then register ``on_commit``."""

    write: TriggerWrite
    text: str | None
    on_commit: Callable[[], None]


class LineExpectations:
    """Expected cron / wake-up prompt lines, per ``(session_id, line_uuid)`` (spec §6, "Writing"; §8).

    Process-wide. One lock guards the state. Each entry ends at its commit, when its announcement is dropped,
    or at the next turn opening (the agent calls :meth:`discard` / :meth:`discard_many`).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # session_id → line_uuid → expectation. A session key exists only while it holds an expectation.
        self._by_session: dict[str, dict[str, _Expectation]] = {}

    def has(self, session_id: str) -> bool:
        """Whether the session expects any line. No lock: a dict membership test is atomic."""
        return session_id in self._by_session

    def expect(self, session_id: str, line_uuid: str) -> None:
        """Start expecting a line. An existing expectation keeps its text and write."""
        with self._lock:
            self._by_session.setdefault(session_id, {}).setdefault(line_uuid, _Expectation())

    def discard(self, session_id: str, line_uuid: str) -> None:
        """Stop expecting a line (no-op when not expected)."""
        self.discard_many(session_id, (line_uuid,))

    def discard_many(self, session_id: str, line_uuids: Iterable[str]) -> None:
        """Stop expecting the given lines of a session; the other lines stay."""
        with self._lock:
            lines = self._by_session.get(session_id)
            if lines is None:
                return
            for line_uuid in line_uuids:
                lines.pop(line_uuid, None)
            if not lines:
                del self._by_session[session_id]

    def text_for(self, session_id: str, line_uuid: str) -> str | None:
        """The text the slice captured for an expected line, or None."""
        with self._lock:
            expectation = self._by_session.get(session_id, {}).get(line_uuid)
            return None if expectation is None else expectation.text

    def arm(self, session_id: str, line_uuid: str, write: TriggerWrite) -> None:
        """Hand the write to the slice: it writes the entry when it meets the line. No-op when not expected."""
        with self._lock:
            lines = self._by_session.get(session_id)
            if lines is not None and line_uuid in lines:
                lines[line_uuid] = lines[line_uuid]._replace(write=write)

    def meet(self, session_id: str, line_uuid: str, text_of: Callable[[], str]) -> LineMeeting | None:
        """The slice met a line. Unexpected → None. Not armed → keep its text, None. Armed → the meeting.

        ``text_of`` runs only for an expected line. An armed write is handed out once per transaction: a
        second meeting while the first handout is pending gives None. After a rollback, the next meeting
        hands the write out again. Register ``LineMeeting.on_commit`` with ``transaction.on_commit`` at once,
        outside this lock.
        """
        with self._lock:
            lines = self._by_session.get(session_id)
            expectation = None if lines is None else lines.get(line_uuid)
            if expectation is None:
                return None
            text = text_of() or None
            if expectation.write is None:
                lines[line_uuid] = expectation._replace(text=text)
                return None
            if expectation.handout is not None and expectation.handout.is_pending():
                return None

            def on_commit() -> None:
                self.discard(session_id, line_uuid)

            lines[line_uuid] = expectation._replace(
                handout=_Handout(connection=transaction.get_connection(), on_commit=on_commit)
            )
            return LineMeeting(write=expectation.write, text=text, on_commit=on_commit)


LINE_EXPECTATIONS = LineExpectations()


def prompt_text(parsed: dict) -> str:
    """The prompt text of a JSONL user line, the ``<twicc:context>`` block stripped (spec §6, "Text kept")."""
    message = parsed.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n".join(
            block["text"]
            for block in content
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
        )
    else:
        text = ""
    return strip_context_blocks(text).strip()


def capture_trigger_lines(session_id: str, records: Sequence[tuple]) -> None:
    """Match the slice's parsed ``(item, parsed)`` records against the session's expected lines.

    In memory only, and skipped at once when the session expects nothing (spec §8). Call inside the slice
    transaction, which already holds the writer: an armed line is written there once, and its expectation ends
    on commit; a rollback keeps it armed for the retry.
    """
    if not LINE_EXPECTATIONS.has(session_id):
        return
    for _item, parsed in records:
        line_uuid = parsed.get("uuid") if isinstance(parsed, dict) else None
        if not line_uuid:
            continue
        meeting = LINE_EXPECTATIONS.meet(session_id, line_uuid, lambda parsed=parsed: prompt_text(parsed))
        if meeting is None:
            continue
        record_turn_trigger(meeting.write, text=meeting.text)
        transaction.on_commit(meeting.on_commit)
