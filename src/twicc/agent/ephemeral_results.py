"""Results of ephemeral runs created by an agent, kept in memory for a limited time.

An agent-created ephemeral run (CLI or MCP ``create-session --ephemeral``) has
no transcript: its final answer exists only here. The creation service opens
an entry (:func:`begin`) before the start, keyed by the draft id; the run end
records the outcome once (:func:`record`). A Codex run gets its canonical id
after the start: :func:`bind` adds it as an alias, in any order with
:func:`record`. A wait or a stop accepts both ids.

A live entry never expires. An ended entry stays for ``RESULT_TTL_SECONDS``,
and at most ``RESULT_LIMIT`` ended entries stay: the oldest goes first. A
backend restart loses everything. All calls run on the backend event loop.
Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.4.
"""

from __future__ import annotations

import asyncio
import time
from typing import Literal, NamedTuple

RESULT_TTL_SECONDS = 3600.0
RESULT_LIMIT = 100
# The message of a ``provider_error`` whose run gave no error text (CLI-facing).
UNKNOWN_ERROR_MESSAGE = "The ephemeral run ended with an error."
# The longest wait of one ``ephemeral:wait`` request. The CLI waits longer with
# successive requests, so that no request holds the backend for long.
WAIT_SLICE_SECONDS = 5.0
# The most ids one ``ephemeral:wait`` request takes. Kept here, in a module of
# standard imports only: the CLI reads it without loading the request service.
MAX_SESSION_IDS = 100

# The clock of the expiry. Replaced by the tests.
_clock = time.monotonic


class EphemeralResult(NamedTuple):
    outcome: str
    text: str
    error: str | None


class _Run:
    __slots__ = ("aliases", "ended_at", "project_id", "provider", "result")

    def __init__(self, provider: str, project_id: str) -> None:
        self.provider = provider
        self.project_id = project_id
        self.aliases: list[str] = []
        self.result: EphemeralResult | None = None
        self.ended_at: float | None = None


_runs: dict[str, _Run] = {}  # draft id -> run
_aliases: dict[str, str] = {}  # canonical id -> draft id
_ended: dict[str, None] = {}  # draft ids of the ended runs, oldest first
_waiters: set[asyncio.Event] = set()


def _outcome(status: str, text: str, error: str | None) -> EphemeralResult:
    """Map a run status (ephemeral design §4.5) to the outcome of a wait (spec §4.4)."""
    if status == "done":
        return EphemeralResult("replied" if text else "ended", text, None)
    if status == "error":
        return EphemeralResult("provider_error", text, error or UNKNOWN_ERROR_MESSAGE)
    return EphemeralResult("ended", text, None)


def _wake() -> None:
    for event in _waiters:
        event.set()


def _remove(draft_id: str) -> None:
    run = _runs.pop(draft_id, None)
    if run is None:
        return
    for alias in run.aliases:
        if _aliases.get(alias) == draft_id:
            del _aliases[alias]
    _ended.pop(draft_id, None)


def _prune() -> None:
    """Drop the ended runs older than the retention delay, oldest first."""
    if not _ended:
        return
    limit = _clock() - RESULT_TTL_SECONDS
    while _ended:
        draft_id = next(iter(_ended))
        ended_at = _runs[draft_id].ended_at
        if ended_at is None or ended_at > limit:
            return
        _remove(draft_id)


def _find(session_id: object) -> tuple[str, _Run] | None:
    if not isinstance(session_id, str):
        return None
    _prune()
    draft_id = session_id if session_id in _runs else _aliases.get(session_id)
    if draft_id is None:
        return None
    return draft_id, _runs[draft_id]


def begin(draft_id: str, *, provider: str, project_id: str) -> None:
    """Open the live entry of a run, before its start."""
    _remove(draft_id)
    _runs[draft_id] = _Run(provider, project_id)


def bind(draft_id: str, canonical_id: str) -> None:
    """Add the canonical id of a run as an alias of its draft id. Ignored without an entry."""
    run = _runs.get(draft_id)
    if run is None or canonical_id == draft_id or canonical_id in run.aliases:
        return
    run.aliases.append(canonical_id)
    _aliases[canonical_id] = draft_id


def record(draft_id: str, status: str, text: str, error: str | None) -> None:
    """Record the end of a run. The first call wins; an id with no entry is ignored."""
    found = _find(draft_id)
    if found is None or found[1].result is not None:
        return
    draft_id, run = found
    run.result = _outcome(status, text, error)
    run.ended_at = _clock()
    _ended[draft_id] = None
    while len(_ended) > RESULT_LIMIT:
        _remove(next(iter(_ended)))
    _wake()


def forget(draft_id: str) -> None:
    """Forget a run: a failed start, or a backend stop (the result is lost)."""
    found = _find(draft_id)
    if found is None:
        return
    _remove(found[0])
    _wake()


def forget_provider(provider: str) -> None:
    """Forget every live run of ``provider``: its manager stopped, no run end will come."""
    live = [draft_id for draft_id, run in _runs.items() if run.provider == provider and run.result is None]
    for draft_id in live:
        _remove(draft_id)
    if live:
        _wake()


def state(session_id: str) -> Literal["live", "ended"] | None:
    """Return ``"live"``, ``"ended"``, or ``None`` for an unknown (or expired) id."""
    found = _find(session_id)
    if found is None:
        return None
    return "live" if found[1].result is None else "ended"


def result(session_id: str) -> EphemeralResult | None:
    """Return the kept result of an ended run, else ``None``."""
    found = _find(session_id)
    return None if found is None else found[1].result


def run_info(session_id: str) -> tuple[str, str] | None:
    """Return ``(provider, project_id)`` of a known run."""
    found = _find(session_id)
    return None if found is None else (found[1].provider, found[1].project_id)


def run_ids(session_id: str) -> tuple[str, ...]:
    """Return every id of the run of ``session_id``: that id first, then the others."""
    found = _find(session_id)
    if found is None:
        return ()
    draft_id, run = found
    return (session_id, *(other for other in (draft_id, *run.aliases) if other != session_id))


async def wait(session_ids: list[str], max_wait: float) -> dict[str, str | None]:
    """Return the state of each id once one of them is not live, or after ``max_wait`` seconds.

    ``max_wait`` is clamped to ``[0, WAIT_SLICE_SECONDS]``. An unknown id is not
    live: the wait returns at once.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + min(max(max_wait, 0.0), WAIT_SLICE_SECONDS)
    while True:
        states = {session_id: state(session_id) for session_id in session_ids}
        remaining = deadline - loop.time()
        if remaining <= 0 or any(value != "live" for value in states.values()):
            return states
        event = asyncio.Event()
        _waiters.add(event)
        try:
            await asyncio.wait_for(event.wait(), remaining)
        except TimeoutError:
            pass
        finally:
            _waiters.discard(event)


def _reset_for_tests() -> None:
    _runs.clear()
    _aliases.clear()
    _ended.clear()
    _wake()
    _waiters.clear()
