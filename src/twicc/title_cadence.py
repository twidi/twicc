"""
When an automatic title is checked again during a session's life.

Pure functions, no I/O and no clock of their own: the caller passes the time, so
the live backend passes the check's wall clock, including closing requests
without a new message. A replay supplies historical check times.

A check is due when TWO conditions hold together:

- at least ``CHECK_MIN_MESSAGES`` new relevant messages since the last check;
- at least ``CHECK_MIN_INTERVAL`` since that same check.

One alone never triggers anything: time without new messages changes nothing,
and a burst of messages is not worth a check until the interval has passed. The
rule is evaluated when a new user message arrives, so a check fires at the first
relevant message past both conditions. New messages are counted from the end of
the session back to the last check, never over the whole history. Closing
requests use their separate message-count rule.

On real sessions (130 of 35 to 90 messages) this gives about 7 checks for a
45-message session, and 92% of the checks fire at the 6th new message.
"""
import re
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from typing import NamedTuple

from twicc.title_transcript import has_title_content

# New relevant messages since the last check.
CHECK_MIN_MESSAGES = 6
# Time since the last check.
CHECK_MIN_INTERVAL = timedelta(minutes=15)
# A closing check (stop, archive) needs this many new messages, whatever the time.
CLOSING_MIN_MESSAGES = 3

# ``/compact``, ``/context``: a command with no argument says nothing about the subject.
_BARE_SLASH_COMMAND = re.compile(r"/[\w-]+")


class TitleCheckState(NamedTuple):
    """What the last check left behind.

    ``count`` is the number of relevant messages a successful check was based on
    (``None`` before the first success: the first title is still to come). ``at``
    is when the last check ran, successful or not: new messages are those after
    it, so a failed attempt waits for new messages as well as the interval.
    """
    count: int | None = None
    at: datetime | None = None


def is_relevant_message(text: str) -> bool:
    """Whether a user message counts toward the cadence (and nourishes a title)."""
    return has_title_content(text) and not _BARE_SLASH_COMMAND.fullmatch(text.strip())


def interval_elapsed(state: TitleCheckState, now: datetime) -> bool:
    """Whether the interval since the last check has passed: no message read before."""
    return state.at is None or now - state.at >= CHECK_MIN_INTERVAL


def messages_needed(state: TitleCheckState, *, closing: bool) -> int:
    """How many new relevant messages make a check due: counting can stop there."""
    if closing:
        return CLOSING_MIN_MESSAGES
    return 1 if state.count is None else CHECK_MIN_MESSAGES


def title_check_due(state: TitleCheckState, new_count: int, now: datetime) -> bool:
    """Whether a check is due now.

    ``new_count`` is the number of relevant messages since the last check (all of
    them before any check). ``now`` is the check's wall clock. Whether the title
    may be touched at all (a title the user validated is frozen) is the caller's
    business, not this rule's.
    """
    return interval_elapsed(state, now) and new_count >= messages_needed(state, closing=False)


def closing_check_due(state: TitleCheckState, new_count: int) -> bool:
    """Whether a last check is worth running when the user stops or archives.

    The user is done, so the interval does not apply: only enough new messages
    to be worth a call.
    """
    return new_count >= messages_needed(state, closing=True)


def after_check(state: TitleCheckState, count: int, now: datetime, *, succeeded: bool) -> TitleCheckState:
    """The state once a check has run (the title kept or changed counts as success).

    ``count`` is the number of relevant messages the title was built from.
    """
    if succeeded:
        return TitleCheckState(count, now)
    return state._replace(at=now)


class SimulatedChecks(NamedTuple):
    """Result of :func:`simulate_checks`: counts of relevant messages at each check."""
    checks: list[int]
    closing: int | None   # count at which a closing check would run, if any


def simulate_checks(messages: Iterable[tuple[datetime, str]]) -> SimulatedChecks:
    """Replay the rule over ``(time, text)`` messages, in order, with no waiting.

    Returns the relevant-message counts at which a check would have fired, the
    first one being the first title. ``closing`` is the final count when a closing
    check would also run at the end (a stop or an archive right after the last
    message), else ``None``. Every simulated check succeeds.
    """
    state = TitleCheckState()
    count = new_count = 0
    checks: list[int] = []
    for when, text in messages:
        if not is_relevant_message(text):
            continue
        count += 1
        new_count += 1
        if title_check_due(state, new_count, when):
            checks.append(count)
            state = after_check(state, count, when, succeeded=True)
            new_count = 0
    closing = count if checks and closing_check_due(state, new_count) else None
    return SimulatedChecks(checks, closing)


def relevant_texts(messages: Sequence[tuple[datetime, str]]) -> list[str]:
    """The texts that count, in order (what a title is built from)."""
    return [text for _, text in messages if is_relevant_message(text)]
