"""Pure logical-turn completion decisions using caller-supplied monotonic time."""

import logging
from uuid import uuid4

from twicc.agent.completion_types import CompletionCandidate, CompletionSnapshot, NativeMessageRef

COMPLETION_DELAY_SECONDS = 1.0
logger = logging.getLogger(__name__)


class CompletionController:
    def __init__(self, *, run_id: str, delay_seconds: float = COMPLETION_DELAY_SECONDS) -> None:
        self.run_id = run_id
        self.delay_seconds = delay_seconds
        self._snapshot = CompletionSnapshot("", run_id, 0, 0, None, (), None)
        self._ended = False
        self._deferred = False
        self._holds: frozenset[str] = frozenset()
        self._awaiting = False
        self._inputs: dict[str, str] = {}
        self._input_end_serials: dict[str, int] = {}
        self._end_serial = 0
        self._candidate: CompletionCandidate | None = None
        self._restart_causes: dict[tuple[str, str], None] = {}

    def _note_restart_cause(self, cause: str, token: str = "") -> None:
        # Keep independent announcements until root activity consumes them.
        key = (cause, token)
        self._restart_causes.pop(key, None)
        self._restart_causes[key] = None

    def note_shell_delivery(self) -> None:
        """Annotate later root activity without opening or extending an interval."""
        self._note_restart_cause("shell")

    def snapshot(self) -> CompletionSnapshot:
        return self._snapshot

    @property
    def is_open(self) -> bool:
        return self._snapshot.ordinal > 0 and self._snapshot.outcome is None

    def _changed(self, now: float, *, cause: str) -> None:
        if not self.is_open:
            return
        previous = self._candidate
        self._snapshot = self._snapshot._replace(revision=self._snapshot.revision + 1)
        self._candidate = None
        if previous is not None:
            logger.debug("completion candidate_cancelled interval=%s revision=%s cause=%s",
                         previous.turn_id, self._snapshot.revision, cause)
        if self._ended and not self._holds and not self._awaiting and not any(
            status in ("pending", "uncertain") for status in self._inputs.values()
        ):
            self._candidate = CompletionCandidate(
                self._snapshot.turn_id, self._snapshot.revision, now + self.delay_seconds,
            )
            logger.debug("completion candidate_created interval=%s revision=%s duration=%.3f cause=%s",
                         self._snapshot.turn_id, self._snapshot.revision, self.delay_seconds, cause)

    def activity(self, now: float, *, first_ref: NativeMessageRef | None = None) -> None:
        self._deferred = False
        if (self.is_open and not self._ended
                and (first_ref is None or self._snapshot.first_ref is not None)):
            # Token deltas keep the same active fact. They do not create a
            # revision or a writer admission until eligibility or identity changes.
            return
        if not self.is_open:
            previous = self._snapshot
            self._snapshot = CompletionSnapshot(
                str(uuid4()), self.run_id, self._snapshot.ordinal + 1, 0, None, (), None,
            )
            if previous.ordinal:
                cause = next(reversed(self._restart_causes), ("hold" if self._holds else "unannounced_root", ""))[0]
                logger.debug("completion root_restart interval=%s revision=%s cause=%s previous_interval=%s",
                             self._snapshot.turn_id, self._snapshot.revision, cause, previous.turn_id)
        self._ended = False
        self._restart_causes.clear()
        if first_ref is not None and self._snapshot.first_ref is None:
            self._snapshot = self._snapshot._replace(first_ref=first_ref)
        self._changed(now, cause="root")

    def provider_ended(self, now: float, *, final_ref: NativeMessageRef | None = None) -> None:
        if not self.is_open:
            return
        self._deferred = False
        refs = self._snapshot.final_refs
        if self._ended and (final_ref is None or final_ref in refs):
            return
        if final_ref is not None and final_ref not in refs:
            self._snapshot = self._snapshot._replace(final_refs=(*refs, final_ref))
        self._ended = True
        self._end_serial += 1
        self._changed(now, cause="provider_end")

    def set_holds(self, holds: frozenset[str], now: float) -> None:
        if self._holds != holds:
            self._holds = holds
            if holds:
                self._note_restart_cause("hold")
            else:
                self._restart_causes.pop(("hold", ""), None)
            self._changed(now, cause="hold")

    def set_awaiting(self, awaiting: bool, now: float) -> None:
        if self._awaiting != awaiting:
            self._awaiting = awaiting
            self._changed(now, cause="awaiting")

    def input_pending(self, token: str, now: float) -> None:
        if self._inputs.get(token) == "pending":
            return
        self._inputs[token] = "pending"
        self._note_restart_cause("input", token)
        self._input_end_serials[token] = self._end_serial
        self._changed(now, cause="input")

    def input_settled(self, token: str, status: str, now: float) -> None:
        if status not in ("accepted", "rejected", "uncertain"):
            raise ValueError("Invalid input delivery status")
        if token not in self._inputs or self._inputs[token] == status:
            return
        self._inputs[token] = status
        if status == "rejected":
            self._restart_causes.pop(("input", token), None)
        if status == "accepted" and self._input_end_serials[token] == self._end_serial:
            # Acceptance invalidates only a result from before this admission.
            # A fast result can arrive before durable acceptance returns.
            self._ended = False
        self._changed(now, cause="input")

    def candidate(self) -> CompletionCandidate | None:
        return self._candidate

    def defer_due(self, candidate: CompletionCandidate, now: float) -> bool:
        """Consume one eligible ending while preserving its open turn identity."""
        if self._candidate != candidate or now < candidate.deadline or not self.is_open:
            return False
        self._ended = False
        self._deferred = True
        self._changed(now, cause="deferred")
        return True

    def reconsider(self, now: float) -> None:
        """Rearm only after the provider proves settled idle shell delivery."""
        if (not self._deferred or not self.is_open or self._candidate is not None or self._holds or self._awaiting
                or any(status in ("pending", "uncertain") for status in self._inputs.values())):
            return
        self._ended = True
        self._deferred = False
        self._changed(now, cause="reconsider")

    def claim_due(self, candidate: CompletionCandidate, now: float) -> CompletionSnapshot | None:
        if self._candidate != candidate or now < candidate.deadline or not self.is_open:
            return None
        logger.debug("completion confirmed interval=%s revision=%s duration=%.3f",
                     candidate.turn_id, candidate.revision,
                     now - candidate.deadline + self.delay_seconds)
        return self.terminate("normal", now)

    def terminate(self, outcome: str, now: float, *, stop_error: str | None = None,
                  resume_blocked: bool = False) -> CompletionSnapshot | None:
        if outcome not in ("normal", "ended", "provider_error"):
            raise ValueError("Invalid completion outcome")
        if not self.is_open:
            return None
        if self._candidate is not None and outcome != "normal":
            logger.debug("completion candidate_cancelled interval=%s revision=%s cause=%s",
                         self._snapshot.turn_id, self._snapshot.revision, outcome)
        self._candidate = None
        # Only an error close carries a stop category and its resume block.
        error_close = outcome == "provider_error"
        self._snapshot = self._snapshot._replace(revision=self._snapshot.revision + 1, outcome=outcome,
                                                 stop_error=stop_error if error_close else None,
                                                 resume_blocked=bool(resume_blocked) and error_close)
        # Future input belongs to the next interval. Closed identities remain immutable.
        self._inputs = {}
        self._input_end_serials = {}
        # Input announcements belong to the closed interval. A shell delivery
        # or an active hold can still announce root activity after closure.
        self._restart_causes = {key: None for key in self._restart_causes
                                if key[0] == "shell" or (key[0] == "hold" and self._holds)}
        return self._snapshot
