"""Wait for a confirmed logical answer, with transcript fallback for unmanaged history.

Managed intervals select their exact last native final after durable confirmation.
Open intervals, unresolved references, and watcher lag never imply success.
Exceptional outcomes remain terminal after the process row disappears. A pending
request for the selected current interval takes priority over intermediate text.

Legacy history retains its strict line cursor, provider-error handling, watcher
flush barrier, and stopped-agent backstop. A record owned by any managed interval
never becomes a legacy final, including intervals consumed by earlier waits.

``--wait-background`` ignores an answer read while background work runs. Only
this explicit ignore permits continuation into a later confirmed interval. An
ignored answer never revives merely because background work ends. Timeouts carry
its text and the current background snapshot. Pending requests carry no ignored
answer. Each wait keeps source scanning separate from logical consumption.
"""

from __future__ import annotations


import os
import time
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from twicc.core.services.logical_turn_answers import WaitProgress


POLL_INTERVAL_SECONDS = 0.25

# How long a session with no ``Session`` row yet is given before "the agent
# stopped" counts as the turn being over.
#
# That row is written by the watcher when it first sees the JSONL file, which
# is **after** ``create-session`` returns — and until it exists there is no
# ``file_path`` and no ``last_offset``, so :func:`_watcher_is_behind` cannot
# run and nothing can prove the transcript is complete. The only case that
# reaches this is an agent that died before writing anything at all; without
# a bound it would wait out the whole deadline.
#
# Measured rather than guessed: three ``create-session`` runs put the row at
# 0.97s, 0.96s and 0.97s after the command returned — stable enough to look
# like a scan interval, not a variable latency. Five times that leaves room
# for a loaded machine while still failing fast. Like
# :data:`AGENT_FLUSH_SECONDS`, this is a bet rather than a proof.
#
# ``send-message`` never reaches it: its cursor is the session's ``last_line``,
# a column of that very row, so having a cursor proves the row exists.
SESSION_ROW_GRACE_SECONDS = 5.0

# How long the agent has to stay stopped before "it stopped" is allowed to end
# the wait.
#
# It declares itself stopped **before** its answer is readable: the manager
# persists the state transition synchronously while the agent still has the
# JSONL line to flush. Measured over five sessions, the answer became visible
# 0.33, 0.34, 0.40, 0.38 and 0.33s after the agent read as stopped — always
# positive, and remarkably tight (70ms of spread) while the stop itself moved
# between 1.7s and 3.3s. So it is a fixed flush cost, not something that scales
# with the turn.
#
# Five seconds is twelve times the worst of those. It is a **bet**, not a
# proof — unlike the ``last_offset`` comparison, nothing here can prove the
# agent will not write again. An earlier version of this module called that
# comparison exact and dropped this window as redundant; a real run then
# reported ``ended`` for a session whose answer landed 0.4s later. The
# comparison only proves the watcher has read everything *on disk*, never that
# the agent has finished writing to it.
AGENT_FLUSH_SECONDS = 5.0

# A wait that holds transcript waiters too reads the kept results of its
# ephemeral waiters at most once per this many seconds, with no backend wait:
# one ``ephemeral:wait`` request per poll tick would be one drop file per tick.
EPHEMERAL_MIXED_POLL_SECONDS = 2.0
# How long past the time left an ``ephemeral:wait`` request of the loop is
# awaited: the time the backend takes to see the request and write its answer.
# A stalled backend holds the wait at most this long past its ``--wait-timeout``.
# Shorter, the last request of a wait would give up before a healthy backend
# answers it, and leave its status file behind until the next backend start.
EPHEMERAL_ANSWER_GRACE_SECONDS = 2.0

REPLIED = "replied"                # a final assistant message landed past the cursor
PROVIDER_ERROR = "provider_error"  # the turn stopped on an error: a provider refusal or an agent crash
ENDED = "ended"                    # the turn is over and no final message appeared
AWAITING = "awaiting_user_input"   # a pending request: the agent is blocked on a human
PENDING = "pending"                # batch only: --wait-first ended the wait before this one concluded
TIMEOUT = "timeout"                # the deadline passed, the session keeps running
BACKEND_GONE = "backend_gone"      # TwiCC stopped or restarted: nothing can be observed
WAIT_FAILED = "wait_failed"        # the wait itself broke; the session is unaffected

# ``--wait-background`` help, shared by the five commands that wait. The three
# that send append " Requires --wait-reply."; the two wait commands use it as
# is. Kept here, beside the rule it describes, so the five cannot drift.
WAIT_BACKGROUND_HELP = (
    "Ignore a final message read while background work runs behind the agent "
    "(`background_work_in_progress` not null: a subagent, background shell, "
    "Monitor, workflow, scheduled wake-up or goal). The answer is the first confirmed "
    "final message read once that work has ended; a wait started after that "
    "counts the messages already written. After an ignored message, an idle "
    "agent keeps the wait open until the next one, however late (a dead agent "
    "ends it: 'ended'). Claude Code reopens a turn when a background shell "
    "ends. Codex does it only if the agent waited for the process, so such a "
    "wait ends in 'timeout'. On 'timeout', the last ignored message is "
    "returned: resume with `session <ID> wait-reply --from-line <its "
    "line_num> --wait-background`. A pending request still ends the wait at once."
)


class _Activity(NamedTuple):
    """What the process side says about one session, read once per tick."""

    working: bool         # starting / assistant_turn, or blocked inside a turn
    awaiting: bool        # blocked on a pending request
    background: dict | None  # ``background_work_in_progress``; None when nothing runs
    alive: bool           # any state but dead: the agent can still write
    request_id: str | None = None  # only available from the live registry


def degraded_reply(cursor: int, waited: float, exc: BaseException) -> dict:
    """The block a wait hands back when the wait itself broke.

    Shared so the singular and the batch cannot drift: the empty-``str(exc)``
    guard below is easy to lose in a copy, and a ``KeyboardInterrupt`` would
    then read ``"KeyboardInterrupt: "`` on one side and ``"KeyboardInterrupt"``
    on the other, while both docs promise the same shape. The guard is
    conditional rather than a strip: a message may legitimately end in a
    colon, and trimming it would edit the provider's own words.
    """
    return _empty_reply(WAIT_FAILED, cursor, waited) | {
        "error": f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__,
    }


def default_wait_cursors(sessions) -> dict[str, int]:
    """The cursor a wait starts from when neither --from-line nor --since is given.

    Strictly after the session's last user message (0 when it has none): the
    answer to the last thing it was told is returned even if it came before
    the wait. A session whose compute is not current keeps its ``last_line``:
    its ``kind`` values may predate its newest lines (initial sync,
    compute-version bump, Codex legacy rollout), and the anchor would land on
    an older message — a missed answer, never a wrong one. One query for the
    ready ones, on ``idx_session_kind_line``.
    """
    from django.db.models import Max

    from twicc.core.enums import ItemKind
    from twicc.core.models import SessionItem
    from twicc.core.serializers import session_compute_ready

    cursors: dict[str, int] = {}
    ready: list[str] = []
    for session in sessions:
        if session_compute_ready(session):
            cursors[session.id] = 0
            ready.append(session.id)
        else:
            cursors[session.id] = session.last_line
    if ready:
        rows = (
            SessionItem.objects
            .filter(session_id__in=ready, kind=ItemKind.USER_MESSAGE)
            .values("session_id")
            .annotate(last=Max("line_num"))
            .values_list("session_id", "last")
        )
        for session_id, last in rows:
            cursors[session_id] = last
    return cursors


def wait_for_reply_or_degrade(
    session_id: str,
    *,
    since_line_num: int | None = None,
    timeout: float,
    want_text: bool,
    wait_background: bool = False,
    wait_token: str | None = None,
    after_turn_id: str | None = None,
    ephemeral: bool = False,
    ephemeral_state: dict | None = None,
) -> dict:
    """:func:`wait_for_reply`, unable to take its caller's payload down with it.

    The session exists and is burning tokens by the time anyone waits on it,
    and its id is the one thing the command must always hand back. A wait that
    dies — a locked SQLite across the thousands of queries a long poll makes,
    a Ctrl-C, a shutdown — would otherwise raise past the caller and leave an
    orphan nobody can name. Every failure becomes an outcome instead, which is
    also what the command's "the exit code only says whether the session was
    created" contract requires.

    ``BaseException`` on purpose: ``KeyboardInterrupt`` is the likeliest of
    them from a shell, and the point is to print the id, not to be tidy.
    """
    started = time.monotonic()
    try:
        return wait_for_reply(
            session_id, since_line_num=since_line_num, timeout=timeout,
            want_text=want_text, wait_background=wait_background, wait_token=wait_token,
            **({"after_turn_id": after_turn_id} if after_turn_id is not None else {}),
            ephemeral=ephemeral,
            **({"ephemeral_state": ephemeral_state} if ephemeral_state is not None else {}),
        )
    except BaseException as exc:  # noqa: BLE001 - deliberate, see above
        return degraded_reply(since_line_num, time.monotonic() - started, exc)


def _empty_reply(outcome: str, since_line_num: int, waited: float = 0.0) -> dict:
    """A ``reply`` block for an ending that never got to look at anything.

    Same keys as the loop's own builder, minus what needs a message. Shared so
    the two shapes cannot drift — the loop's builder belongs to a
    ``_SessionWait`` that may not exist yet when this is needed.
    """
    return {
        "outcome": outcome,
        "line_num": None,
        "is_final": None,
        "since_line_num": since_line_num,
        "waited_seconds": round(waited, 1),
    }


def _error_text(parsed: dict, item, helpers) -> str:
    """The message of a terminal provider error, for both providers.

    Codex puts it in a structured ``error.message`` and pops the payload the
    text extractors need, so extraction alone returns the empty string —
    dropping exactly what makes this outcome worth having (a quota tells you
    when to come back, an outage tells you to retry now). Claude's surfaced
    error instead carries the text as a plain content block, which extraction
    does read; hence the fallback rather than a choice between the two.
    """
    error = parsed.get("error")
    if isinstance(error, dict) and isinstance(error.get("message"), str) and error["message"]:
        return error["message"]
    return helpers.extract_indexable_text(item)


def _agent_activity(session_id: str, twicc_pid: int | None) -> _Activity:
    """Is it working, is it blocked on a click, and what runs behind it.

    ``background`` is the agent's ``background_work_in_progress`` — the same
    snapshot the ``process`` block exposes, ``None`` when nothing runs and
    always ``None`` for a dead agent.

    Read from the **in-memory agent registry** when this runs inside the
    backend — over MCP or ``/rpc/`` the command executes in the very process
    that owns the agents, so the answer is already there and a query would ask
    the DB for something we hold. A session that works for an hour polls 14 400
    times; that is 14 400 queries saved.

    From a plain shell the registry belongs to another process, so
    ``ProcessRun`` answers instead — the persisted mirror of the same state.
    It can lag the registry by one transition, never lead it, so the shell path
    is at worst slightly late and never wrong.
    """
    from twicc.agent.states import AgentState
    from twicc.cli._drop_request.transport import _in_backend

    working_states = (AgentState.STARTING, AgentState.ASSISTANT_TURN)

    if _in_backend():
        from twicc.agent.registry import get_agent_manager_registry

        info = get_agent_manager_registry().get_agent_info(session_id)
        if info is None:
            return _Activity(False, False, None, False)
        awaiting = bool(info.pending_requests)
        # The ``or awaiting`` mirrors the DB branch below rather than relying on
        # "a pending request implies ASSISTANT_TURN" holding forever: a request
        # blocks *inside* a running turn, so the agent is working either way.
        return _Activity(
            awaiting or info.state in working_states, awaiting,
            info.background_work_in_progress or None, True,
            info.pending_requests[0].request_id if awaiting else None,
        )

    from twicc.cli._process_state import (
        AWAITING_VIRTUAL_STATE,
        DEAD_VIRTUAL_STATE,
        project_virtual_state,
    )
    from twicc.core.models import ProcessRun

    row = (
        ProcessRun.objects
        .filter(twicc_pid=twicc_pid, session_id=session_id)
        .order_by("-started_at")
        .first()
    )
    virtual = project_virtual_state(row)
    # ``awaiting_user_input`` masks the state underneath, and that state is
    # always ``ASSISTANT_TURN``: a pending request blocks inside a running
    # turn. Reading it as "stopped" would end the wait on a session whose turn
    # is very much alive and one click from answering.
    awaiting = virtual == AWAITING_VIRTUAL_STATE
    working = awaiting or virtual in (
        AgentState.STARTING.value, AgentState.ASSISTANT_TURN.value,
    )
    # Same projection as ``serialize_compact_process``: a DEAD row may still
    # hold the last snapshot it was written with, and a dead agent runs nothing.
    background = (
        row.background_work_in_progress if virtual != DEAD_VIRTUAL_STATE else None
    ) or None
    return _Activity(working, awaiting, background, virtual != DEAD_VIRTUAL_STATE)


def _watcher_is_behind(session) -> bool:
    """Is the JSONL on disk ahead of what the watcher has indexed?

    The two sources this loop reads do not land together. The manager persists
    the ``ProcessRun`` transition synchronously, while the answer reaches
    ``SessionItem`` through the watcher, whose write takes the process-wide
    ``_db_write_lock`` — the same lock the background-compute apply loop holds,
    a chunk at a time, for as long as a chunk takes. So "the agent went idle"
    can be visible while the message that closed its turn is not, and the lag
    has no useful upper bound: a timer cannot cover it.

    Plain JSONL uses its size against the logical ``Session.last_offset``.
    Only compressed or missing Codex paths require sibling resolution. A
    restored plain sibling retains the complete size comparison, even when
    this waiter still holds the old compressed path.

    Compressed sources read at most the first frame header, without decoding.
    A declared size above the offset proves backlog. Unknown sizes, smaller
    frames and concatenated tails cannot prove EOF. They retain the existing
    ``False`` advisory fallback, as do missing or unreadable sources. Thus
    unmanaged compressed history can end its wait before all content is
    indexed when the first header cannot prove backlog. Answer confirmation
    and managed intervals retain their existing rules.
    """
    path = _session_jsonl_path(session)
    if path is None:
        return False
    if session.provider != "codex" or path.suffix != ".zst":
        try:
            return os.path.getsize(path) > session.last_offset
        except OSError:
            if session.provider != "codex":
                return False

    from twicc.providers.codex.rollout_sources import compressed_backlog_hint, resolve_rollout

    try:
        selected = resolve_rollout(path)
        if selected.suffix == ".zst":
            return compressed_backlog_hint(selected, session.last_offset) is True
        return os.path.getsize(selected) > session.last_offset
    except OSError:
        return False


def _session_jsonl_path(session):
    """Absolute path of a session's transcript, or ``None``.

    ``Session.file_path`` is stored **relative to its provider's root** — the
    watchers write ``str(relative)`` and every reader re-joins it. Calling
    ``getsize`` on it directly resolves against the caller's cwd, raises, and
    silently turns the check above into a constant ``False``; that is exactly
    what happened here until a review caught it, leaving a guard the whole
    design leans on as dead code in production.
    """
    from pathlib import Path

    from twicc.core.enums import Provider
    from twicc.provider_homes import claude_projects_dir, codex_sessions_dir

    if not session.file_path:
        return None
    path = Path(session.file_path)
    if path.is_absolute():
        return path
    roots = {
        Provider.CLAUDE_CODE.value: claude_projects_dir,
        Provider.CODEX.value: codex_sessions_dir,
    }
    root = roots.get(session.provider)
    return None if root is None else root() / path


class _SessionWait:
    """Track one selected interval and separate reading from durable consumption.

    The batch and singular APIs share this state. ``progress()`` exposes the
    safe line cursor and the last consumed logical position for reconstruction.
    """

    def __init__(self, session_id: str, since_line_num: int | None = None, *, started: float,
                 twicc_pid, want_text: bool, wait_background: bool = False,
                 wait_token: str | None = None, after_turn_id: str | None = None,
                 resume_after_turn_id: str | None = None):
        self.session_id = session_id
        if since_line_num is None:
            from twicc.core.services.logical_turns import input_for_token
            association = input_for_token(session_id=session_id, token=wait_token) if wait_token is not None else None
            since_line_num = association.admission_cursor if association is not None else 0
        self.since_line_num = since_line_num
        self.scanned_up_to = since_line_num
        self.started = started
        self.twicc_pid = twicc_pid
        self.want_text = want_text
        self.wait_background = wait_background
        # Keep the provider and original path. The backlog check resolves a
        # changed Codex representation. Refresh last_offset only when needed.
        self.session = None
        self.stopped_since = None
        self.confirming = False
        self.last_message = None
        # ``wait_background`` only: the last final message ignored because
        # background work ran when it was read, and the latest snapshot. Both
        # stay ``None`` without the flag, so every ending keeps its shape.
        self.last_ignored = None
        self.ignored_legacy_up_to = since_line_num
        self.background = None
        self.wait_token = wait_token
        self.after_turn_id = resume_after_turn_id or after_turn_id
        self.resume_after_turn_id = resume_after_turn_id
        self.consumed_up_to = since_line_num
        self.last_logical_turn_id = self.after_turn_id
        self.logical_turn_id = None
        self.empty_since = None
        self.empty_confirming = False
        self.empty_flush_ready = False
        from twicc.core.services.logical_turn_answers import NativeAnswerCache
        self.native_cache = NativeAnswerCache(session_id)

    def progress(self) -> WaitProgress:
        from twicc.core.services.logical_turn_answers import WaitProgress
        return WaitProgress(self.consumed_up_to, self.last_logical_turn_id)

    def _consume_turn(self, turn, turns, message=None):
        boundary = self.consumed_up_to
        own_lines = [line for ref in turn.final_refs for line in self.native_cache.lines(ref)]
        if own_lines:
            boundary = max(boundary, max(own_lines))
        if message is not None:
            boundary = max(boundary, message.line_num)
        later_lines = [line for later in turns if later.position > turn.position
                       for ref in ([later.first_ref] if later.first_ref else []) + later.final_refs
                       for line in self.native_cache.lines(ref)]
        if later_lines:
            boundary = min(boundary, max(self.consumed_up_to, min(later_lines) - 1))
        self.consumed_up_to = boundary
        self.last_logical_turn_id = str(turn.pk)

    def _legacy_is_owned(self, line, turns, activity):
        for index, turn in enumerate(turns):
            start = self.native_cache.lines(turn.first_ref)
            next_starts = [source_line for later in turns[index + 1:]
                           for source_line in self.native_cache.lines(later.first_ref)]
            if next_starts and line >= min(next_starts):
                continue
            final_lines = self.native_cache.lines(turn.final_refs[-1]) if turn.final_refs else []
            if (turn.outcome == 'normal' and final_lines and line > max(final_lines)
                    and not activity.alive):
                continue
            if start:
                if line >= min(start):
                    return True
            elif line > turn.source_floor:
                # A known-empty interval owns no final, but only the existing
                # flush barrier permits historical records beyond its floor.
                if turn.outcome == 'normal' and not turn.final_refs and not turn.first_ref:
                    if self.empty_flush_ready and not activity.alive:
                        continue
                return True
        return False

    def _legacy_precedes_turn(self, line, turn):
        if turn is None:
            return True
        start = self.native_cache.lines(turn.first_ref)
        if start:
            return line < min(start)
        if turn.outcome == 'normal' and not turn.first_ref and not turn.final_refs:
            # Known-empty coverage has its separate watcher-flush barrier.
            return True
        # An unresolved opening cannot order records newer than admission.
        return line <= turn.source_floor

    def _managed_step(self):
        """Select a durable interval before considering unmanaged transcript results."""
        from twicc.core.models import LogicalTurn
        from twicc.core.services.logical_turn_answers import resolve_logical_answer, select_logical_turn

        turns = list(LogicalTurn.objects.filter(session_id=self.session_id).order_by('position'))
        if not turns and self.wait_token is None and self.after_turn_id is None:
            return False, None
        self.native_cache.refresh()
        if self.native_cache.all_messages:
            self.scanned_up_to = max(self.scanned_up_to, max(self.native_cache.all_messages))
        try:
            if self.logical_turn_id is None or self.wait_token is not None:
                turn = select_logical_turn(session_id=self.session_id, cursor=self.since_line_num,
                    wait_token=self.wait_token, after_turn_id=self.after_turn_id, cache=self.native_cache,
                    turns=turns, validate_resume=(
                        self.resume_after_turn_id is not None and self.after_turn_id == self.resume_after_turn_id
                    ))
                if turn is None and self.wait_token is not None:
                    # An exact native withdrawal suspended this receipt. Its
                    # original turn can finish before the message is redelivered.
                    return True, None
                if turn is not None and self.logical_turn_id != str(turn.pk):
                    self.logical_turn_id = str(turn.pk)
                    self.empty_since = None
                    self.empty_confirming = False
                    self.empty_flush_ready = False
            else:
                turn = next((row for row in turns if str(row.pk) == self.logical_turn_id), None)
                if turn is None:
                    return True, self.build(WAIT_FAILED)
        except ValueError as exc:
            return True, self.build(WAIT_FAILED) | {'error': str(exc)}

        answer = resolve_logical_answer(turn, cursor=self.since_line_num, cache=self.native_cache) if turn else None
        if answer is not None and answer.status == 'invalidated':
            return True, self.build(WAIT_FAILED) | {'error': 'Logical turn source changed'}
        activity = _agent_activity(self.session_id, self.twicc_pid)
        self.background = activity.background
        empty_history = any(
            row.outcome == 'normal' and not row.first_ref and not row.final_refs
            and any(line > max(self.since_line_num, row.source_floor)
                    and not any(boundary <= line for later in turns if later.position > row.position
                                for boundary in self.native_cache.lines(later.first_ref))
                    for line in self.native_cache.all_messages)
            for row in turns)
        if empty_history:
            if self.empty_since is None:
                self.empty_since = time.monotonic()
            if time.monotonic() - self.empty_since >= AGENT_FLUSH_SECONDS and self.session is not None:
                self.session.refresh_from_db(fields=['last_offset'])
                if _watcher_is_behind(self.session):
                    self.empty_confirming = False
                elif self.empty_confirming:
                    self.empty_flush_ready = True
                else:
                    self.empty_confirming = True

        # Keep historical records before managed coverage. Consumed intervals
        # still participate in ownership, so their finals never become legacy.
        unowned_messages = [message for line, message in sorted(self.native_cache.all_messages.items())
                            if line > max(self.since_line_num, self.ignored_legacy_up_to)
                            and not self._legacy_is_owned(line, turns, activity)
                            and self._legacy_precedes_turn(line, turn)]
        legacy = [message for message in unowned_messages if message.is_final is True]
        if legacy and self.wait_token is None:
            if self.wait_background and activity.background is not None:
                self.last_ignored = legacy[-1]
                self.ignored_legacy_up_to = max(self.ignored_legacy_up_to, legacy[-1].line_num)
            else:
                self.consumed_up_to = max(self.consumed_up_to, legacy[0].line_num)
                return True, self.build(REPLIED, legacy[0])
        if turn is None:
            if unowned_messages:
                self.last_message = unowned_messages[-1]
            errors = [(line, text) for line, text in sorted(self.native_cache.errors.items())
                      if line > self.since_line_num and not self._legacy_is_owned(line, turns, activity)]
            if errors:
                line, text = errors[0]
                self.consumed_up_to = max(self.consumed_up_to, line)
                block = self.build(PROVIDER_ERROR, line_num=line)
                if self.want_text:
                    block['text'] = text
                return True, block
            if activity.awaiting:
                return True, self.build_awaiting(activity)
            return True, self._stopped_backstop(activity)
        observed_messages = [self.native_cache.answer(ref, cursor=self.since_line_num)
                             for ref in turn.final_refs]
        observed_messages = [message for message in observed_messages if message is not None]
        if observed_messages:
            self.last_message = observed_messages[-1]
        if answer.status == 'pending':
            if activity.awaiting and turns and turn.pk == turns[-1].pk:
                return True, self.build_awaiting(activity, logical_turn_id=str(turn.pk))
            return True, None
        if answer.status == 'ended' and turn.outcome == 'normal' and not turn.final_refs and not turn.first_ref:
            if empty_history and not self.empty_flush_ready:
                return True, None
        if answer.status == 'provider_error':
            later_starts = [line for later in turns if later.position > turn.position
                            for line in self.native_cache.lines(later.first_ref)]
            errors = [(line, text) for line, text in sorted(self.native_cache.errors.items())
                      if line > max(self.since_line_num, turn.source_floor)
                      and (not later_starts or line < min(later_starts))]
            self._consume_turn(turn, turns)
            if errors:
                line, text = errors[-1]
                block = self.build(PROVIDER_ERROR, line_num=line, logical_turn_id=str(turn.pk))
                if self.want_text:
                    block['text'] = text
                return True, block
        if answer.status == 'replied' and self.wait_background and activity.background is not None:
            self.last_ignored = answer.message
            self._consume_turn(turn, turns, answer.message)
            self.after_turn_id = str(turn.pk)
            self.logical_turn_id = None
            self.wait_token = None
            return True, None
        self._consume_turn(turn, turns, answer.message)
        if answer.status == 'ended' and self.last_ignored is not None and turn.outcome == 'normal':
            self.after_turn_id = str(turn.pk)
            self.logical_turn_id = None
            self.wait_token = None
            if activity.awaiting:
                return True, self.build_awaiting(activity)
            if activity.alive:
                return True, None
        return True, self.build(answer.status, answer.message, logical_turn_id=str(turn.pk))

    def build_awaiting(self, activity, *, logical_turn_id=None) -> dict:
        block = self.build(AWAITING, logical_turn_id=logical_turn_id)
        if activity.request_id is not None:
            block["request_id"] = activity.request_id
        return block

    def build(self, outcome: str, message=None, *, line_num=None, logical_turn_id=None) -> dict:
        block = {
            "outcome": outcome,
            "line_num": message.line_num if message is not None else line_num,
            "is_final": message.is_final if message is not None else None,
            "since_line_num": self.since_line_num,
            "waited_seconds": round(time.monotonic() - self.started, 1),
        }
        if self.want_text and message is not None:
            block["text"] = message.text
        if logical_turn_id is not None:
            block["logical_turn_id"] = logical_turn_id
            if outcome in (REPLIED, ENDED, PROVIDER_ERROR):
                block["resume_from_line"] = self.consumed_up_to
        return block

    def build_cut_short(self, outcome: str) -> dict:
        """The block of a wait stopped from outside: ``timeout`` or ``pending``.

        The last thing the session said, as always — except that under
        ``wait_background`` an answer may have been ignored because work ran
        behind it. The caller gets that answer and what still ran, so a
        timeout on a long background job does not throw the answer away. The
        cursor is untouched: resuming from ``since_line_num`` reads that answer
        again and judges it on the snapshot of that new reading; resuming from
        its ``line_num`` waits for the next one.
        """
        if self.last_ignored is None:
            return self.build(outcome, self.last_message)
        return self.build(outcome, self.last_ignored) | {
            "background_work_in_progress": self.background,
            "resume_from_line": self.last_ignored.line_num,
        }

    def step(self) -> dict | None:
        """One poll for this session. Returns its ending, or ``None`` to go on."""
        from twicc.core.enums import ItemKind
        from twicc.core.models import Session, SessionItem
        from twicc.providers.helpers import get_provider_helpers

        # The row appears when the watcher first sees the JSONL file, which is
        # *after* ``create-session`` returns — until then there is nothing to
        # scan, and that window is "still starting", not "nothing".
        if self.session is None:
            self.session = (
                Session.objects
                .filter(id=self.session_id)
                .only("id", "provider", "file_path", "last_offset")
                .first()
            )

        handled, block = self._managed_step()
        if handled:
            return block

        activity = None
        if self.session is not None:
            new_items = list(
                SessionItem.objects
                .filter(session_id=self.session_id, line_num__gt=self.scanned_up_to,
                        kind__in=[ItemKind.ASSISTANT_MESSAGE, ItemKind.API_ERROR])
                .order_by("line_num")
            )
            if new_items:
                self.scanned_up_to = new_items[-1].line_num
                helpers = get_provider_helpers(self.session.provider)

                # An answer is looked for **first**, on purpose: a turn that hit
                # a retryable error and then recovered writes both, and the
                # error sits at the lower line number. Reporting it would throw
                # away the reply sitting right below it.
                messages = helpers.get_indexable_messages(
                    [item for item in new_items if item.kind == ItemKind.ASSISTANT_MESSAGE]
                )
                finals = [message for message in messages if message.is_final is True]
                if finals and self.wait_background:
                    # Read AFTER the scan, in the same tick: a final message
                    # written just after the work ended meets a snapshot that
                    # already says so. One that meets running work is
                    # ignored — the cursor has moved past it all the same.
                    activity = _agent_activity(self.session_id, self.twicc_pid)
                    self.background = activity.background
                    if activity.background is not None:
                        self.last_ignored = finals[-1]
                        finals = []
                if finals:
                    # The *first* final message past the cursor is the answer to
                    # what the caller just sent. A later one would belong to a
                    # turn the caller did not trigger.
                    self.consumed_up_to = max(self.consumed_up_to, finals[0].line_num)
                    return self.build(REPLIED, finals[0])
                if messages:
                    self.last_message = messages[-1]

                for item in new_items:
                    if item.kind != ItemKind.API_ERROR:
                        continue
                    from twicc.core.content_storage.readers import load_current

                    load_current([item])
                    parsed = helpers.parse_item_content(item)
                    if parsed is None or not parsed.get("isApiErrorMessage"):
                        # A retry the CLI is still working through
                        # (``type=system, subtype=api_error, retryAttempt=N/M``).
                        # It classifies as ``API_ERROR`` but the turn is alive —
                        # ``sessions_watcher`` makes the same distinction for the
                        # same reason. Only the surfaced error is terminal.
                        continue
                    # The provider refused the turn — a quota, an outage. Shaped
                    # like "no answer", but the caller's request was never the
                    # problem and retrying it now would fail the same way.
                    block = self.build(PROVIDER_ERROR, line_num=item.line_num)
                    if self.want_text:
                        block["text"] = _error_text(parsed, item, helpers)
                    return block

        if activity is None:
            activity = _agent_activity(self.session_id, self.twicc_pid)
            self.background = activity.background

        if activity.awaiting:
            # Checked AFTER the transcript scan above, so a turn that both
            # answered and then blocked reports the answer: an arrived reply is
            # always the better ending.
            return self.build_awaiting(activity)

        return self._stopped_backstop(activity)

    def _stopped_backstop(self, activity):
        if activity.working or (self.wait_background and (
            activity.background is not None
            or (self.last_ignored is not None and activity.alive)
        )):
            # A fresh turn (a cron, a wake-up, a subagent finishing) restarts
            # the count from zero: whatever was being waited out no longer
            # describes the session. Under ``wait_background``, two more
            # things keep an idle agent's wait open: work running behind it (a
            # shell left running in ``user_turn``), and — once a final message
            # was ignored — the next final message still owed, however long
            # it takes to come (Claude Code reopens the turn only on the
            # model's first output, seconds later). Only a new final message,
            # a pending request, a provider error, the agent dying or the
            # deadline end that wait.
            self.stopped_since = None
            self.confirming = False
            return None

        if self.stopped_since is None:
            self.stopped_since = time.monotonic()
        stopped_for = time.monotonic() - self.stopped_since

        if self.session is not None:
            # Only now are ``last_offset`` and the file stat worth their cost:
            # while the agent works neither can end the wait, and a session
            # running for an hour would pay 14 400 of each for nothing.
            if stopped_for >= AGENT_FLUSH_SECONDS:
                self.session.refresh_from_db(fields=["last_offset"])
                if not _watcher_is_behind(self.session):
                    if not self.confirming:
                        # The scan above ran before this check, and the watcher
                        # commits items and ``last_offset`` in one transaction:
                        # a commit landing between the two would leave an answer
                        # in the DB, unscanned, while the offset already says
                        # "fully indexed". One more tick re-scans before
                        # concluding.
                        self.confirming = True
                    else:
                        # Stopped long enough to have flushed, everything it
                        # wrote is indexed, and a scan since then found no
                        # answer: none is coming. An interruption, a stop, or a
                        # closing message whose text was empty (extraction drops
                        # those). Under ``wait_background`` only a dead agent
                        # gets here with an ignored final message, which it
                        # carries: nothing more will come after it.
                        return self.build(ENDED, self.last_ignored or self.last_message)
        elif (
            stopped_for >= AGENT_FLUSH_SECONDS
            and time.monotonic() - self.started >= SESSION_ROW_GRACE_SECONDS
        ):
            # No row to check against, and long past the point one should have
            # appeared: the agent died before writing anything. The flush window
            # applies here too — without it this branch would conclude the
            # moment the grace elapsed, however recently the agent stopped,
            # which is the one thing the window exists to prevent.
            return self.build(ENDED, self.last_message)

        return None


def fetch_ephemeral_states(
    session_ids: list[str], *, max_wait: float, want_text: bool, timeout_seconds: float | None = None,
) -> dict[str, dict] | None:
    """Read the kept state of agent-created ephemeral runs with ``ephemeral:wait`` requests.

    The backend answers once one of the ids is not live, or after ``max_wait``
    seconds (clamped to 5 s on its side). Each entry is ``{"state": "live"}``,
    ``{"state": "unknown"}`` or ``{"state": "ended", "outcome", "text"?,
    "error"?}``. Returns ``None`` when a request did not succeed: refused,
    failed (a backend that does not know the kind), or no answer in time.

    One request takes at most ``MAX_SESSION_IDS`` (100) ids: more ids take more
    requests, and only the first one waits. Each answer is awaited at most its
    ``max_wait`` plus 10 s. ``timeout_seconds`` also bounds the whole read, all
    its requests together: a request that has no time left is not sent, and
    the read gives ``None``.
    Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.4.
    """
    import math

    from twicc.agent.ephemeral_results import MAX_SESSION_IDS
    from twicc.cli._drop_request import transport

    session_ids = list(session_ids)
    deadline = None if timeout_seconds is None else time.monotonic() + timeout_seconds
    states: dict[str, dict] = {}
    for start in range(0, len(session_ids), MAX_SESSION_IDS):
        chunk_wait = max_wait if start == 0 else 0
        request_timeout = math.ceil(chunk_wait) + 10
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            request_timeout = min(request_timeout, left)
        submission = transport.submit(
            {"session_ids": session_ids[start:start + MAX_SESSION_IDS], "max_wait": chunk_wait,
             "want_text": want_text},
            kind="ephemeral:wait",
        )
        try:
            outcome = transport.wait(submission, timeout_seconds=request_timeout)
        finally:
            submission.cleanup()
        if outcome.status != "fetched" or not isinstance(outcome.data, dict):
            return None
        results = outcome.data.get("results")
        if not isinstance(results, dict):
            return None
        states.update(results)
    return states


class _EphemeralWait:
    """Wait on an agent-created ephemeral run: no transcript, no cursor, a kept result.

    Its blocks have the keys of :meth:`_SessionWait.build`, with no line: the
    run has no transcript. The poll loop reads the states of all ephemeral
    waiters with one :func:`fetch_ephemeral_states` call and hands each entry
    to :meth:`conclude`.
    """

    def __init__(self, session_id: str, *, started: float, want_text: bool):
        self.session_id = session_id
        self.started = started
        self.want_text = want_text

    def build(self, outcome: str, *, text: str | None = None, error: str | None = None) -> dict:
        block = {
            "outcome": outcome,
            "line_num": None,
            # True only with a final text, as ``_SessionWait.build`` gives None with no message.
            "is_final": True if outcome == REPLIED else None,
            "since_line_num": None,
            "waited_seconds": round(time.monotonic() - self.started, 1),
        }
        if self.want_text and text:
            block["text"] = text
        if error is not None:
            block["error"] = error
        return block

    def build_cut_short(self, outcome: str) -> dict:
        return self.build(outcome)

    def conclude(self, entry) -> dict | None:
        """The ending of this run for one fetched entry, or ``None`` while it is live."""
        state = entry.get("state") if isinstance(entry, dict) else None
        if state == "live":
            return None
        if state != "ended":
            # Unknown: the result expired, or the backend restarted, during the wait.
            return self.build(ENDED)
        outcome = entry.get("outcome")
        if outcome == PROVIDER_ERROR:
            error = entry.get("error")
            return self.build(PROVIDER_ERROR, error=error if isinstance(error, str) else None)
        text = entry.get("text")
        return self.build(outcome if outcome in (REPLIED, ENDED) else ENDED,
                          text=text if isinstance(text, str) else None)


def wait_for_replies(
    cursors: dict,
    *,
    timeout: float,
    want_text: bool,
    first: bool = False,
    wait_background: bool = False,
    wait_tokens: dict[str, str] | None = None,
    after_turn_ids: dict[str, str] | None = None,
    ephemeral_ids: frozenset[str] = frozenset(),
    ephemeral_states: dict[str, dict] | None = None,
) -> dict:
    """Wait on one or more sessions; return one reply block per id.

    ``cursors`` maps session_id → the line each wait starts above, which for a
    broadcast is the ``last_line`` its own send returned. One loop polls them
    all every :data:`POLL_INTERVAL_SECONDS`, and one shared deadline covers the
    batch: the sessions are watched together, so the timeout is a wall-clock
    budget rather than N × timeout.

    ``first`` stops as soon as one session **answers** — or blocks on a human,
    which is the other way a wait concludes. A turn that crashed or was refused
    does not end the batch: the others may still answer, and the caller asked
    for an answer.
    Sessions still waiting when that happens get ``outcome: "pending"``.

    ``wait_background`` applies the rule of the module docstring to every
    session alike: a final message counts only when it is read while nothing
    runs behind that session.

    Never raises for a business outcome: every ending is an ``outcome`` value,
    because the send or the creation it follows already succeeded and must not
    be reported as a failure.

    ``ephemeral_ids`` are agent-created ephemeral runs: no transcript, no
    cursor, a result kept by the backend (design
    docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.4). Their
    cursor in ``cursors``, if any, is ignored. With only such ids, one
    ``ephemeral:wait`` request that waits up to 5 s replaces the poll sleep.
    With transcript waiters too, the poll keeps its pace and the ephemeral
    states are read with no backend wait, at most once per
    :data:`EPHEMERAL_MIXED_POLL_SECONDS`. ``ephemeral_states`` are the entries
    the caller has just read (its lookup): an ended one concludes at once, with
    no request.
    """
    from twicc.cli._twicc_info import resolve_live_twicc

    if not cursors and not ephemeral_ids:
        return {}

    info = resolve_live_twicc()
    twicc_pid = info.pid if info is not None else None
    started = time.monotonic()
    deadline = started + timeout

    waiting = {
        session_id: _SessionWait(
            session_id, cursor, started=started, twicc_pid=twicc_pid,
            want_text=want_text, wait_background=wait_background,
            wait_token=(wait_tokens or {}).get(session_id),
            resume_after_turn_id=(after_turn_ids or {}).get(session_id),
        )
        for session_id, cursor in cursors.items()
        if session_id not in ephemeral_ids
    }
    ephemeral = {
        session_id: _EphemeralWait(session_id, started=started, want_text=want_text)
        for session_id in sorted(ephemeral_ids)
    }
    # The creation, or the lookup of ``session wait-reply``, has just read the
    # states: a mixed wait reads them again only after the interval.
    last_fetch = started
    results: dict = {}

    def cut_short(outcome: str) -> dict:
        return results | {
            session_id: waiter.build_cut_short(outcome)
            for session_id, waiter in (waiting | ephemeral).items()
        }

    def gone() -> dict:
        # ``results |`` and not a bare dict: a session that answered before
        # the backend went away has answered, and folding it into the
        # give-up would throw away work the caller can use.
        return results | {
            session_id: waiter.build(BACKEND_GONE)
            for session_id, waiter in (waiting | ephemeral).items()
        }

    def backend_changed() -> bool:
        live = resolve_live_twicc()
        return live is None or live.pid != twicc_pid

    def conclude_ephemeral(states: dict) -> bool:
        """Conclude the ephemeral waiters whose entry is not live; True when ``--first`` must stop."""
        for session_id, waiter in list(ephemeral.items()):
            block = waiter.conclude(states.get(session_id))
            if block is None:
                continue
            results[session_id] = block
            del ephemeral[session_id]
            if first and block["outcome"] in (REPLIED, AWAITING):
                return True
        return False

    if ephemeral_states and conclude_ephemeral(
        {session_id: entry for session_id, entry in ephemeral_states.items() if session_id in ephemeral},
    ):
        return cut_short(PENDING)

    while True:
        # TwiCC still there? Read every tick, not once: a backend that stops or
        # restarts mid-wait would otherwise make every later poll see no
        # ``ProcessRun`` row, which reads exactly like a finished turn — the
        # loop would report ``ended`` for an agent that is alive and working.
        # Once per tick for the whole batch, not once per session.
        if backend_changed():
            return gone()

        for session_id, waiter in list(waiting.items()):
            block = waiter.step()
            if block is None:
                continue
            results[session_id] = block
            del waiting[session_id]
            if first and block["outcome"] in (REPLIED, AWAITING):
                return cut_short(PENDING)

        if ephemeral:
            now = time.monotonic()
            # A stalled backend must not hold the wait past its own deadline.
            request_budget = max(0.0, deadline - now) + EPHEMERAL_ANSWER_GRACE_SECONDS
            states = None
            fetch = True
            if not waiting:
                # The request holds the backend up to 5 s: it is the sleep of this tick.
                states = fetch_ephemeral_states(
                    list(ephemeral), max_wait=min(5.0, max(0.0, deadline - now)), want_text=want_text,
                    timeout_seconds=request_budget,
                )
            elif now - last_fetch >= EPHEMERAL_MIXED_POLL_SECONDS:
                last_fetch = now
                states = fetch_ephemeral_states(
                    list(ephemeral), max_wait=0, want_text=want_text, timeout_seconds=request_budget,
                )
            else:
                fetch = False
            if fetch and (states is None or any(
                not isinstance(states.get(session_id), dict)
                or states[session_id].get("state") not in ("live", "ended")
                for session_id in ephemeral
            )) and backend_changed():
                # A restarted backend has lost the results, and answers
                # "unknown": that is not an ending of the run.
                return gone()
            if fetch and states is None and time.monotonic() >= deadline:
                # The request ran out of the wait's own time: that is the wait's timeout.
                return cut_short(TIMEOUT)
            if fetch and states is None:
                for session_id, waiter in ephemeral.items():
                    results[session_id] = waiter.build(WAIT_FAILED) | {"error": "ephemeral:wait failed"}
                ephemeral.clear()
            elif fetch and conclude_ephemeral(states):
                return cut_short(PENDING)

        if not waiting and not ephemeral:
            return results

        if time.monotonic() >= deadline:
            return cut_short(TIMEOUT)

        if waiting:
            time.sleep(POLL_INTERVAL_SECONDS)


def wait_for_reply(
    session_id: str,
    *,
    since_line_num: int | None = None,
    timeout: float,
    want_text: bool,
    wait_background: bool = False,
    wait_token: str | None = None,
    after_turn_id: str | None = None,
    ephemeral: bool = False,
    ephemeral_state: dict | None = None,
) -> dict:
    """Poll until the session answers, blocks on a human, the turn ends, or
    ``timeout`` elapses.

    The one-session case of :func:`wait_for_replies`, kept as its own name
    because that is what every singular command asks for.

    Returns the ``reply`` block of the command's JSON payload. ``text`` is
    present only when ``want_text`` and a message was found, never ``null``.

    ``ephemeral`` waits on an agent-created ephemeral run instead: the cursor,
    the token and ``wait_background`` do not apply. ``ephemeral_state`` is its
    entry, just read by the caller: an ended run concludes with no request.
    """
    if ephemeral:
        return wait_for_replies(
            {}, timeout=timeout, want_text=want_text, ephemeral_ids=frozenset({session_id}),
            ephemeral_states={session_id: ephemeral_state} if ephemeral_state is not None else None,
        )[session_id]
    return wait_for_replies(
        {session_id: since_line_num},
        timeout=timeout, want_text=want_text, wait_background=wait_background,
        wait_tokens={session_id: wait_token} if wait_token is not None else None,
        **({"after_turn_ids": {session_id: after_turn_id}} if after_turn_id is not None else {}),
    )[session_id]
