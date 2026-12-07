"""Tests for the wait-for-an-answer loop behind ``create-session --wait-reply``.

Two contracts are locked here. The loop reads the **transcript** to know an
answer arrived — so a session parked in ``ASSISTANT_TURN`` by a Monitor or a
live subagent is reported as soon as it speaks, not hours later when it goes
idle. And it watches the **process** only to know when to give up, because a
turn that crashes or closes on an empty text never produces the marker the
fast path waits for.

The cursor is the third contract: a message at or below it belongs to an
earlier turn and must never be mistaken for the answer to what was just sent.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import orjson
import pytest
from django.utils import timezone

from tests import test_logical_turn_answers
from tests.row_copies import own_copies
from tests.row_snapshots import built_once

from twicc.agent.states import AgentState
from twicc.cli import _wait_reply
from twicc.cli._wait_reply import (
    BACKEND_GONE,
    ENDED,
    PROVIDER_ERROR,
    REPLIED,
    TIMEOUT,
    WAIT_FAILED,
    wait_for_reply,
)
from twicc.core.enums import ItemKind
from twicc.core.models import ProcessRun, Project, Session, SessionItem, SessionType
from twicc.core.prepared_models import prepared_refresh


answer_fixture = test_logical_turn_answers.answer_fixture
content_row_factory = test_logical_turn_answers.content_row_factory

TWICC_PID = 4242

# One poll of simulated wall time. The settle window below is five of these,
# so a test can put an event far enough past the moment a broken loop would
# have concluded for the difference to be observable. Coarse on purpose: the
# margins are counted in ticks, and a finer grain would make them jitter.
TICK_SECONDS = 0.02


@pytest.fixture(autouse=True)
def fast_loop(monkeypatch):
    """Strip the wall-clock out of the loop: these tests are about logic."""
    now = [0.0]

    def sleep(seconds):
        # Advance both deadlines and settle windows without repeating idle
        # database reads between the scenario's meaningful ticks.
        now[0] += max(seconds, TICK_SECONDS)

    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)
    monkeypatch.setattr(_wait_reply, "time", clock)
    monkeypatch.setattr(_wait_reply, "POLL_INTERVAL_SECONDS", 0.001)
    monkeypatch.setattr(_wait_reply, "SESSION_ROW_GRACE_SECONDS", 0.05)
    # Five ticks: long enough for a test to place an event on either side of
    # the window and see the difference.
    monkeypatch.setattr(_wait_reply, "AGENT_FLUSH_SECONDS", 5 * TICK_SECONDS)
    return clock


@pytest.fixture
def on_tick(monkeypatch, fast_loop):
    """Run callbacks from inside the loop, one per poll, without threads.

    The loop's own ``time.sleep`` is the hook: replacing it lets a test change
    the world between two polls exactly the way the watcher would, which is
    what the race-sensitive behaviour below needs to be tested at all.
    """
    def install(schedule):
        """``schedule`` maps a tick number to what the world does at that tick.

        Each tick advances the same simulated monotonic clock that drives
        deadlines and settle windows. Events on either side retain their
        timing, without depending on machine load or sleeping in real time.
        """
        ticks = {"n": 0}
        advance = fast_loop.sleep

        def fake_sleep(_seconds):
            ticks["n"] += 1
            action = schedule.get(ticks["n"])
            if action is not None:
                action()
            advance(TICK_SECONDS)

        monkeypatch.setattr(_wait_reply.time, "sleep", fake_sleep)

    return install


@pytest.fixture(autouse=True)
def live_twicc(monkeypatch):
    """Pin the running instance's pid: ``ProcessRun`` rows are keyed on it."""
    from twicc.cli import _twicc_info

    monkeypatch.setattr(
        _twicc_info, "resolve_live_twicc", lambda: type("Info", (), {"pid": TWICC_PID})(),
    )


def _project_row():
    return Project.objects.create(id="-tmp-twicc-wait", directory="/tmp/twicc-wait")


@pytest.fixture
def project(db):
    # The same row for every test: created once per run (see ``tests/row_snapshots.py``).
    return own_copies(built_once("wait_reply.project", _project_row))


def make_session(project, provider="claude_code", session_id="wait-sess"):
    def create():
        return Session.objects.create(
            id=session_id, project=project, provider=provider,
            file_path=f"{session_id}.jsonl", type=SessionType.SESSION,
            created_at=timezone.now(), mtime=1000, last_line=0, user_message_count=1,
        )

    if session_id != "wait-sess":
        # An id of one test: a row built once costs more than the row when nothing reads it again.
        return create()
    # The row most tests start from, created once per provider and run (see ``tests/row_snapshots.py``):
    # the wait reads ``created_at`` only to know that it is set.
    session = own_copies(built_once(f"wait_reply.session.{provider}", create))
    session.project = project
    return session


def assistant(session, line_num, text, stop_reason):
    """One assistant line, in the shape its provider actually writes.

    ``stop_reason`` is Claude's vocabulary, translated for Codex — the two
    mark the same thing differently, and a test that wrote Claude lines into a
    Codex session would extract nothing and pass or fail for the wrong reason.
    ``None`` means no marker at all on either side.
    """
    if session.provider == "codex":
        item = {"type": "AgentMessage", "id": f"item-{line_num}",
                "content": [{"type": "Text", "text": text}]}
        if stop_reason is not None:
            item["phase"] = "final_answer" if stop_reason == "end_turn" else "commentary"
        content = {"type": "event_msg", "payload": {
            "type": "item_completed", "thread_id": "t", "turn_id": "turn-1", "item": item,
        }}
    else:
        message = {"role": "assistant", "content": [{"type": "text", "text": text}]}
        if stop_reason is not None:
            message["stop_reason"] = stop_reason
        content = {"type": "assistant", "message": message}
    SessionItem.objects.create(
        session=session, line_num=line_num, kind=ItemKind.ASSISTANT_MESSAGE,
        content=orjson.dumps(content).decode(),
    )


@pytest.fixture
def jsonl(tmp_path, monkeypatch):
    """Give a session a real file, so the "is the watcher behind?" check works.

    ``size > last_offset`` is what tells the loop the transcript is still
    being read; ``size == last_offset`` is what lets it conclude.

    The stored path is **relative**, and the provider root is patched to
    resolve it — that is the shape production writes. An earlier version of
    this fixture stored an absolute path, which made every test here pass
    against a resolution step that was in fact broken and never ran.
    """
    from twicc import provider_homes

    # Two *different* roots on purpose: patching both to the same directory
    # would make the provider dispatch look right whichever root it picked.
    roots = {"claude_code": tmp_path / "claude", "codex": tmp_path / "codex"}
    for directory in roots.values():
        directory.mkdir()
    monkeypatch.setattr(provider_homes, "claude_projects_dir", lambda: roots["claude_code"])
    monkeypatch.setattr(provider_homes, "codex_sessions_dir", lambda: roots["codex"])

    def write(session, *, size):
        path = roots[session.provider] / "session.jsonl"
        path.write_bytes(b"x" * size)
        Session.objects.filter(id=session.id).update(
            file_path="session.jsonl", last_offset=0,
        )
        return path

    return write


def process(session, state, *, awaiting=False):
    now = timezone.now()
    return ProcessRun.objects.create(
        provider=session.provider, session_id=session.id, twicc_pid=TWICC_PID,
        started_at=now - timedelta(seconds=5), state=state,
        last_state_change_at=now, awaiting_user_input=awaiting,
    )


def wait(session, **kwargs):
    kwargs.setdefault("since_line_num", 0)
    kwargs.setdefault("timeout", 2.0)
    kwargs.setdefault("want_text", True)
    return wait_for_reply(session.id, **kwargs)


# --- The fast path -----------------------------------------------------------


def test_a_final_message_is_the_answer(project):
    session = make_session(project)
    assistant(session, 3, "on it", "tool_use")
    assistant(session, 5, "done", "end_turn")
    process(session, AgentState.ASSISTANT_TURN.value)

    reply = wait(session)

    assert reply["outcome"] == REPLIED
    assert reply["line_num"] == 5
    assert reply["is_final"] is True
    assert reply["text"] == "done"
    assert reply["since_line_num"] == 0


def test_the_answer_is_reported_while_the_process_is_still_busy(project):
    """The whole point: a held turn must not delay the answer.

    A session parked in ASSISTANT_TURN by a Monitor or a live subagent has
    already written its closing message. Waiting for USER_TURN there costs
    hours; this returns at once.
    """
    session = make_session(project)
    assistant(session, 2, "the analysis", "end_turn")
    process(session, AgentState.ASSISTANT_TURN.value)

    assert wait(session)["outcome"] == REPLIED


def test_no_reply_text_drops_the_text_and_keeps_the_pointer(project):
    session = make_session(project)
    assistant(session, 2, "done", "end_turn")
    process(session, AgentState.ASSISTANT_TURN.value)

    reply = wait(session, want_text=False)

    # Absent rather than null, so "you did not ask for it" never reads as a
    # value the loop found.
    assert "text" not in reply
    assert reply["line_num"] == 2


# --- The cursor --------------------------------------------------------------


def test_a_final_message_at_or_below_the_cursor_is_not_the_answer(project):
    """It belongs to an earlier turn — the staleness the cursor exists for."""
    session = make_session(project)
    assistant(session, 7, "the previous answer", "end_turn")
    process(session, AgentState.ASSISTANT_TURN.value)

    # Decided by the first poll: everything it looks at is in place before
    # the wait starts, so a longer budget only re-reads the same rows.
    reply = wait(session, since_line_num=7, timeout=0.05)

    assert reply["outcome"] == TIMEOUT
    assert reply["since_line_num"] == 7


def test_the_first_final_past_the_cursor_wins(project):
    """A later one would belong to a turn the caller did not trigger."""
    session = make_session(project)
    assistant(session, 4, "answer to mine", "end_turn")
    assistant(session, 9, "answer to something else", "end_turn")
    process(session, AgentState.ASSISTANT_TURN.value)

    assert wait(session, since_line_num=2)["line_num"] == 4


# --- The backstop ------------------------------------------------------------


def test_a_turn_that_ends_without_a_marker_stops_the_wait(project):
    """Otherwise this would hang until the deadline on every crash.

    The last thing the agent said comes back regardless, because it is
    usually what the caller wanted.
    """
    session = make_session(project)
    assistant(session, 3, "I'll start by reading it", "tool_use")
    process(session, AgentState.USER_TURN.value)

    reply = wait(session)

    assert reply["outcome"] == ENDED
    assert reply["line_num"] == 3
    assert reply["is_final"] is False
    assert reply["text"] == "I'll start by reading it"


def test_a_dead_process_stops_the_wait_with_nothing_to_show(project):
    session = make_session(project)

    reply = wait(session)

    assert reply["outcome"] == ENDED
    assert reply["line_num"] is None
    assert "text" not in reply


@pytest.mark.parametrize("provider", ["claude_code", "codex"])
def test_an_answer_still_being_indexed_is_not_a_finished_turn(project, on_tick, jsonl, provider):
    """The defect the first real run exposed, in a test.

    The manager persists the ``ProcessRun`` transition synchronously while the
    answer reaches ``SessionItem`` through the watcher, whose write waits on
    the process-wide DB lock. So the process reads idle while the message that
    closed the turn is still on its way, and a backstop that trusts the
    process alone reports ``ended`` for a session that answered — which is
    what happened live: ``ended`` in 2.8s on a session whose answer sat at
    line 19.
    """
    session = make_session(project, provider=provider)
    row = process(session, AgentState.ASSISTANT_TURN.value)
    # The file is ahead of what the watcher indexed: the turn is NOT settled.
    # Both providers, because each stores its transcript under its own root —
    # a dispatch that always picked one would resolve to a path that does not
    # exist, and a missing file reads as "settled", reviving the dead guard.
    behind = jsonl(session, size=4096)

    def goes_idle():
        ProcessRun.objects.filter(pk=row.pk).update(state=AgentState.USER_TURN.value)

    def watcher_catches_up():
        assistant(session, 19, "the answer", "end_turn")
        behind.write_bytes(b"")

    # Tick 2 puts the process at rest; the answer only lands at tick 12, past
    # the point (tick 9 at the latest: five flush ticks plus the confirming
    # one) where a loop trusting the process alone would have given up. That
    # gap is the test. A loaded machine only stretches the ticks, which makes
    # such a loop give up at an earlier tick, never a later one.
    on_tick({2: goes_idle, 12: watcher_catches_up})

    reply = wait(session, timeout=5.0)

    assert reply["outcome"] == REPLIED
    assert reply["line_num"] == 19


def test_no_session_row_yet_is_not_a_finished_turn(project, on_tick, jsonl, monkeypatch):
    """The same race as above, one window earlier.

    The watcher creates the ``Session`` row when it first reads the file, and
    that write queues behind the same lock. Meanwhile the ``ProcessRun`` row
    exists from the start, so the loop has "it was working" and "it is idle
    now" — and nothing to check the transcript against, because there is no
    row to check. Concluding there would report ``ended`` for an agent that
    answered, which is the whole defect this module exists to avoid.
    """
    # The grace is the only thing bounding a row that never arrives, so it has
    # to outlast the tick the row lands on — otherwise it, and not the fix,
    # would be what keeps the loop alive.
    monkeypatch.setattr(_wait_reply, "SESSION_ROW_GRACE_SECONDS", 1.0)

    session = make_session(project)
    row = process(session, AgentState.ASSISTANT_TURN.value)
    session_id = session.id
    Session.objects.filter(id=session_id).delete()  # the watcher has not written it yet

    def goes_idle():
        ProcessRun.objects.filter(pk=row.pk).update(state=AgentState.USER_TURN.value)

    def watcher_catches_up():
        make_session(project)
        jsonl(Session.objects.get(id=session_id), size=0)
        assistant(Session.objects.get(id=session_id), 19, "the answer", "end_turn")

    # Idle from tick 2; the row only lands at tick 10, five ticks past the
    # point a loop counting from "it was working" would have given up.
    on_tick({2: goes_idle, 10: watcher_catches_up})

    reply = wait_for_reply(session_id, since_line_num=0, timeout=5.0, want_text=True)

    assert reply["outcome"] == REPLIED
    assert reply["line_num"] == 19


def test_an_answer_flushed_after_the_agent_stopped_is_not_lost(project, on_tick, jsonl):
    """The regression a real run caught, and the tests did not.

    An agent declares itself stopped **before** its answer is readable: the
    manager persists that transition synchronously while the line is still to
    be flushed. Measured over five sessions, the answer appeared 0.33 to 0.40s
    later — every single time. A loop that ends on "it stopped" plus "the file
    is fully indexed" therefore reports ``ended`` for a session that answered:
    the file really was complete, it just did not contain the answer yet.
    """
    session = make_session(project)
    row = process(session, AgentState.ASSISTANT_TURN.value)
    jsonl(session, size=0)  # settled: the file check alone would let it conclude

    def stops():
        ProcessRun.objects.filter(pk=row.pk).update(state=AgentState.USER_TURN.value)

    def flushes():
        assistant(session, 19, "the answer", "end_turn")

    # Stopped at tick 2, answer at tick 5 — inside the flush window, which is
    # five ticks. Without that window the loop concludes at tick 2.
    on_tick({2: stops, 5: flushes})

    reply = wait(session, timeout=5.0)

    assert reply["outcome"] == REPLIED
    assert reply["line_num"] == 19


def test_the_offset_is_re_read_while_the_wait_runs(project, on_tick, jsonl):
    """``last_offset`` is a moving target, and the cached row holds a stale one.

    The ``Session`` row is fetched once — ``provider`` and ``file_path`` never
    change — but ``last_offset`` advances every time the watcher indexes more.
    Without the refresh it stays at whatever it was when the row was read, so
    ``_watcher_is_behind`` answers "still catching up" forever and ``ended``
    can never fire: every crashed session would cost the whole deadline.
    """
    session = make_session(project)
    row = process(session, AgentState.ASSISTANT_TURN.value)
    path = jsonl(session, size=4096)  # watcher behind: 4096 written, 0 indexed

    def stops():
        ProcessRun.objects.filter(pk=row.pk).update(state=AgentState.USER_TURN.value)

    def watcher_catches_up():
        # Exactly what the watcher does: the items, then the offset it reached.
        Session.objects.filter(id=session.id).update(last_offset=path.stat().st_size)

    on_tick({2: stops, 4: watcher_catches_up})

    assert wait(session, timeout=5.0)["outcome"] == ENDED


def test_an_agent_that_died_before_writing_anything_does_not_cost_the_deadline(
    project, monkeypatch,
):
    """No ``Session`` row will ever exist, so nothing can prove completeness.

    The watcher writes that row when it first sees the JSONL file; an agent
    that died before writing leaves no file, hence no row, hence no
    ``last_offset`` to compare against. Bounded by its own grace so the caller
    is not left waiting out ``--wait-timeout`` for a session that never
    started.
    """
    monkeypatch.setattr(_wait_reply, "AGENT_FLUSH_SECONDS", 0.02)
    session = make_session(project)
    session_id = session.id
    process(session, AgentState.USER_TURN.value)
    Session.objects.filter(id=session_id).delete()

    reply = wait_for_reply(session_id, since_line_num=0, timeout=5.0, want_text=True)

    assert reply["outcome"] == ENDED
    assert reply["line_num"] is None
    # Ended on its own bound, far short of the deadline it was given.
    assert reply["waited_seconds"] < 1.0


def test_the_flush_window_applies_without_a_session_row_too(project, on_tick, monkeypatch):
    """The no-row ending measures from the wait's start, not from the stop.

    So on its own it concludes the instant the grace elapses, however recently
    the agent stopped — and an agent that stops at the very end of that grace
    has not had a moment to flush. Both bounds have to hold.
    """
    monkeypatch.setattr(_wait_reply, "SESSION_ROW_GRACE_SECONDS", 3 * TICK_SECONDS)
    session = make_session(project)
    session_id = session.id
    row = process(session, AgentState.ASSISTANT_TURN.value)
    Session.objects.filter(id=session_id).delete()

    def stops():
        ProcessRun.objects.filter(pk=row.pk).update(state=AgentState.USER_TURN.value)

    # Stops at tick 4, past the grace — so only the flush window can keep the
    # loop alive long enough for the deadline to be what ends it.
    on_tick({4: stops})

    reply = wait_for_reply(session_id, since_line_num=0, timeout=6 * TICK_SECONDS,
                           want_text=True)

    assert reply["outcome"] == TIMEOUT


def test_an_answer_committed_during_the_settle_check_is_not_lost(project, monkeypatch, jsonl):
    """The scan runs before the check, and the watcher commits both at once.

    Items and ``last_offset`` land in one transaction, so a commit slipping
    between this tick's scan and its offset read leaves an answer in the DB,
    unscanned, while the offset already reads "fully indexed". Simulated by
    committing from inside the check itself — the exact interleaving.
    """
    session = make_session(project)
    jsonl(session, size=0)
    process(session, AgentState.USER_TURN.value)
    monkeypatch.setattr(_wait_reply, "AGENT_FLUSH_SECONDS", 0.0)

    real = _wait_reply._watcher_is_behind
    fired = {"done": False}

    def commits_then_answers(sess):
        if not fired["done"]:
            fired["done"] = True
            assistant(session, 19, "the answer", "end_turn")
        return real(sess)

    monkeypatch.setattr(_wait_reply, "_watcher_is_behind", commits_then_answers)

    reply = wait(session, timeout=2.0)

    assert reply["outcome"] == REPLIED
    assert reply["line_num"] == 19


def test_the_block_is_the_outcome_and_never_a_field_beside_it(project):
    """One place says it, so a caller has one thing to read.

    There used to be a sticky ``awaiting_user_input: true`` reported alongside
    whatever ended the wait, because a block did not end it. A block ends it
    now, the moment it is seen — so the field could only ever have repeated
    the outcome, and it is gone.
    """
    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value, awaiting=True)

    reply = wait(session, timeout=2.0)

    assert reply["outcome"] == "awaiting_user_input"
    assert "awaiting_user_input" not in reply


@pytest.mark.parametrize("provider", ["claude_code", "codex"])
def test_a_settled_transcript_with_no_answer_really_is_over(project, jsonl, provider):
    """The counterpart: once the file is fully indexed, stop waiting.

    Parametrized because the transcript lives under a different root per
    provider, and a dispatch that always picked one would resolve to a path
    that does not exist — silently reviving the dead-guard bug for the other.
    """
    session = make_session(project, provider=provider)
    jsonl(session, size=0)
    assistant(session, 3, "I'll start by reading it", "tool_use")
    process(session, AgentState.USER_TURN.value)

    assert wait(session)["outcome"] == ENDED


def test_an_answer_beats_a_pending_request_seen_on_the_same_tick(project):
    """Order matters: the transcript is read before the process is judged.

    An agent that answers and immediately asks for a tool approval has still
    answered — reporting the block instead would hide the reply behind a
    condition the caller could not act on.
    """
    session = make_session(project)
    assistant(session, 5, "here is the answer", "end_turn")
    process(session, AgentState.ASSISTANT_TURN.value, awaiting=True)

    assert wait(session)["outcome"] == REPLIED


def test_a_pending_click_ends_the_wait_instead_of_riding_the_budget(project, jsonl):
    """It used to run to the deadline and report the condition; now it is the
    ending. Nothing but a human clears the request, so the budget bought
    nothing.

    The block carries no `text`, like the `pending` ending and unlike `ended`
    and `timeout`: what the agent said before blocking is a non-final message,
    and `session <ID> pending-requests` is what describes the block itself.
    """
    session = make_session(project)
    jsonl(session, size=0)
    assistant(session, 3, "Which approach do you prefer?", "tool_use")
    process(session, AgentState.ASSISTANT_TURN.value, awaiting=True)

    reply = wait(session, timeout=30.0)

    assert reply["outcome"] == "awaiting_user_input"
    assert reply["waited_seconds"] < 5.0
    assert "text" not in reply


def test_a_wait_that_never_saw_a_pending_click_says_nothing_about_it(project, jsonl):
    session = make_session(project)
    jsonl(session, size=0)
    process(session, AgentState.ASSISTANT_TURN.value)

    # Decided by the first poll: everything it looks at is in place before
    # the wait starts, so a longer budget only re-reads the same rows.
    reply = wait(session, timeout=0.05)

    assert reply["outcome"] == TIMEOUT
    assert "awaiting_user_input" not in reply


def test_inside_the_backend_the_agent_state_comes_from_memory(project, monkeypatch, jsonl):
    """No query for something the process already holds.

    Over MCP or ``/rpc/`` the command runs in the very process that owns the
    agents. A session working for an hour polls 14 400 times; going to the DB
    each time would ask for state sitting in memory. The registry answering
    "still working" must be enough on its own — here the ``ProcessRun`` row
    says the opposite, and the registry has to win.
    """
    from twicc.agent.registry import AgentManagerRegistry
    from twicc.cli._drop_request import transport

    session = make_session(project)
    jsonl(session, size=0)
    process(session, AgentState.USER_TURN.value)  # the DB says: stopped

    live = type("Info", (), {"state": AgentState.ASSISTANT_TURN, "pending_requests": (),
                          "background_work_in_progress": None})()
    monkeypatch.setattr(transport, "_in_backend", lambda: True)
    monkeypatch.setattr(AgentManagerRegistry, "get_agent_info", lambda self, sid: live)

    # Still working according to memory, so no ``ended`` despite the row.
    assert wait(session, timeout=0.2)["outcome"] == TIMEOUT


def test_a_working_session_costs_one_query_per_tick(project, monkeypatch, jsonl):
    """What a session that runs for an hour actually pays.

    At four polls a second, an hour is 14 400 ticks. Only the transcript scan
    has to happen every time: the ``Session`` row never changes, the agent
    state is in memory, and ``last_offset`` plus the file stat matter only once
    the agent stops. Anything else here is a per-tick cost multiplied by 14 400.
    """
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from twicc.agent.registry import AgentManagerRegistry
    from twicc.cli._drop_request import transport

    session = make_session(project)
    jsonl(session, size=0)
    process(session, AgentState.ASSISTANT_TURN.value)

    live = type("Info", (), {"state": AgentState.ASSISTANT_TURN, "pending_requests": (),
                          "background_work_in_progress": None})()
    monkeypatch.setattr(transport, "_in_backend", lambda: True)
    monkeypatch.setattr(AgentManagerRegistry, "get_agent_info", lambda self, sid: live)

    # Still dozens of ticks at the patched poll interval: plenty to tell
    # "once per wait" from "once per tick".
    with CaptureQueriesContext(connection) as queries:
        wait(session, timeout=0.05)

    tables = [q["sql"] for q in queries]
    # The loop did tick many times: otherwise "once" below proves nothing.
    assert sum("core_sessionitem" in sql for sql in tables) >= 3
    assert sum("core_session" in sql and "core_sessionitem" not in sql for sql in tables) == 1
    assert sum("core_processrun" in sql for sql in tables) == 0
    # Each tick also checks for newly admitted durable logical intervals.
    assert sum("core_logicalturn" in sql for sql in tables) == sum("core_sessionitem" in sql for sql in tables)
    assert all("core_sessionitem" in sql or "core_logicalturn" in sql for sql in tables
               if "core_session" not in sql or "core_sessionitem" in sql)


# --- Conditions the caller must be able to tell apart -------------------------


def api_error(session, line_num, *, terminal, text="You've hit your usage limit.", structured=False):
    """One ``API_ERROR`` item.

    ``terminal`` is what ``isApiErrorMessage`` marks: the error the CLI
    surfaces once retries are exhausted. Without it the line is a retry the
    CLI is still working through — same kind, opposite meaning.
    ``structured`` uses Codex's shape, where the text lives in
    ``error.message`` and the payload the extractors need has been popped.
    """
    if structured:
        content = {"type": "twicc_provider_error", "isApiErrorMessage": True,
                   "error": {"type": "usage_limit", "message": text}}
    else:
        content = {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": text}]}}
        if terminal:
            content["isApiErrorMessage"] = True
        else:
            content = {"type": "system", "subtype": "api_error",
                       "retryAttempt": 3, "maxRetries": 10, "content": text}
    SessionItem.objects.create(
        session=session, line_num=line_num, kind=ItemKind.API_ERROR,
        content=orjson.dumps(content).decode(),
    )


def test_a_provider_refusal_is_not_a_crash(project):
    """A quota error and a crash both mean "no answer" and call for opposite
    responses: come back tomorrow, versus go and investigate."""
    session = make_session(project)
    api_error(session, 13, terminal=True)
    process(session, AgentState.ASSISTANT_TURN.value)

    reply = wait(session)

    assert reply["outcome"] == PROVIDER_ERROR
    assert reply["line_num"] == 13
    assert "usage limit" in reply["text"]


def test_a_codex_refusal_carries_its_message(project):
    """Codex puts the text in ``error.message`` and pops what extraction reads.

    Falling back to extraction alone returns the empty string — which drops
    the only thing that makes this outcome actionable: whether to come back
    tomorrow or retry now.
    """
    session = make_session(project, provider="codex")
    api_error(session, 13, terminal=True, structured=True,
              text="You've hit your usage limit. Try again at Sep 19th.")
    process(session, AgentState.ASSISTANT_TURN.value)

    reply = wait(session)

    assert reply["outcome"] == PROVIDER_ERROR
    assert "Sep 19th" in reply["text"]


def test_a_retry_the_cli_is_still_working_through_is_not_a_refusal(project):
    """``type=system, subtype=api_error`` is progress, not an ending.

    Claude writes one per attempt of a 529 and keeps going — the watcher makes
    the same distinction for the same reason. Treating it as terminal tells
    the caller "your request was not the problem and retrying now fails the
    same way" about an error the provider healed one second later.
    """
    session = make_session(project)
    api_error(session, 3, terminal=False, text="API Error: 529 overloaded_error")
    process(session, AgentState.ASSISTANT_TURN.value)

    # Decided by the first poll: everything it looks at is in place before
    # the wait starts, so a longer budget only re-reads the same rows.
    assert wait(session, timeout=0.05)["outcome"] == TIMEOUT


def test_an_answer_below_a_terminal_error_is_not_lost(project):
    """Even a *surfaced* error must not outrank a reply written after it.

    Order is what decides: the error sits at the lower line number, so a loop
    that scans errors first returns it and drops the answer below.
    """
    session = make_session(project)
    api_error(session, 3, terminal=True, text="API Error: 500")
    assistant(session, 9, "recovered, here it is", "end_turn")
    process(session, AgentState.ASSISTANT_TURN.value)

    reply = wait(session)

    assert reply["outcome"] == REPLIED
    assert reply["text"] == "recovered, here it is"


def test_an_answer_below_a_retry_is_not_lost(project):
    """The recovered turn: retries first, then the reply.

    Scanning errors before messages would return the retry at the lower line
    number and throw away the answer sitting right below it.
    """
    session = make_session(project)
    api_error(session, 3, terminal=False, text="API Error: 529 overloaded_error")
    assistant(session, 9, "the real answer", "end_turn")
    process(session, AgentState.ASSISTANT_TURN.value)

    reply = wait(session)

    assert reply["outcome"] == REPLIED
    assert reply["text"] == "the real answer"


def test_a_backend_that_went_away_is_not_a_finished_turn(project, monkeypatch):
    """Every poll re-reads the live instance, not just the first one.

    A backend that stops or restarts mid-wait makes every later poll see no
    ``ProcessRun`` row — which reads exactly like a finished turn. Reporting
    ``ended`` there would be a lie shaped like a crash.
    """
    from twicc.cli import _twicc_info

    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value)

    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        return type("Info", (), {"pid": TWICC_PID})() if calls["n"] == 1 else None

    monkeypatch.setattr(_twicc_info, "resolve_live_twicc", flaky)

    assert wait(session, timeout=2.0)["outcome"] == BACKEND_GONE


def test_a_backend_that_restarted_is_not_the_same_backend(project, monkeypatch):
    """A new pid means the rows this loop reads are about a dead instance.

    Distinct from the agent restarting under the same backend, which is normal
    and must keep the wait going.
    """
    from twicc.cli import _twicc_info

    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value)

    calls = {"n": 0}

    def restarted():
        calls["n"] += 1
        pid = TWICC_PID if calls["n"] == 1 else TWICC_PID + 1
        return type("Info", (), {"pid": pid})()

    monkeypatch.setattr(_twicc_info, "resolve_live_twicc", restarted)

    assert wait(session, timeout=2.0)["outcome"] == BACKEND_GONE


@pytest.mark.parametrize("boom", [
    RuntimeError("database is locked"),
    KeyboardInterrupt(),
])
def test_a_broken_wait_still_hands_back_an_outcome(project, monkeypatch, boom):
    """The id must survive the wait, whatever kills it.

    A long poll makes thousands of queries; one locked SQLite, or a Ctrl-C
    from a shell, and an unguarded call would raise past the command before it
    printed the session it just created — leaving an agent running that nobody
    can name. ``KeyboardInterrupt`` is in the list because it is the likeliest
    one and is not an ``Exception``.
    """
    from twicc.cli import _wait_reply as module

    def explode(*_args, **_kwargs):
        raise boom

    monkeypatch.setattr(module, "wait_for_reply", explode)

    reply = module.wait_for_reply_or_degrade(
        "sess", since_line_num=7, timeout=1.0, want_text=True,
    )

    assert reply["outcome"] == WAIT_FAILED
    assert reply["since_line_num"] == 7
    assert type(boom).__name__ in reply["error"]


# --- The startup window ------------------------------------------------------


def test_a_session_row_that_does_not_exist_yet_is_not_a_finished_turn(project, monkeypatch):
    """``create-session`` returns before the watcher has seen the JSONL file.

    Without the grace period the very first tick would read "no row" as "the
    turn is over" and every wait would report ``ended`` immediately. The
    deadline is set below the grace so only a premature conclusion could beat
    it: getting ``timeout`` is the proof that none happened.
    """
    monkeypatch.setattr(_wait_reply, "SESSION_ROW_GRACE_SECONDS", 5.0)

    reply = wait_for_reply(
        "not-created-yet", since_line_num=0, timeout=0.2, want_text=True,
    )

    assert reply["outcome"] == TIMEOUT


def test_the_deadline_hands_back_the_cursor_to_resume_from(project):
    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value)

    # Decided by the first poll: everything it looks at is in place before
    # the wait starts, so a longer budget only re-reads the same rows.
    reply = wait(session, since_line_num=41, timeout=0.05)

    assert reply["outcome"] == TIMEOUT
    assert reply["line_num"] is None
    assert reply["since_line_num"] == 41
    assert reply["waited_seconds"] >= 0


def test_the_deadline_is_actually_honoured(project):
    """Pin the duration, not just the outcome.

    Asserting only ``waited_seconds >= 0`` is vacuous: multiplying the
    deadline by ten leaves every other test green, and the overrun would also
    blow past the mirrored read timeout ``--remote`` computes from it, turning
    a wait into a transport failure.
    """
    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value)

    reply = wait(session, timeout=0.3)

    assert reply["outcome"] == TIMEOUT
    assert 0.3 <= reply["waited_seconds"] < 1.5


def test_a_session_still_booting_is_not_a_finished_turn(project, jsonl):
    """``starting`` counts as working.

    Plugin and MCP initialisation routinely outlast the grace and settle
    windows, so dropping that state would report ``ended`` on a session that
    has not had a chance to speak yet.
    """
    session = make_session(project)
    jsonl(session, size=0)  # settled: only the state can hold the window open
    process(session, AgentState.STARTING.value)

    # Twice the flush window: a loop reading ``starting`` as idle would end
    # ``ended`` after one window plus the confirming tick, well before this.
    assert wait(session, timeout=0.2)["outcome"] == TIMEOUT


def test_the_deadline_keeps_what_the_agent_did_say(project):
    """A caller that times out mid-turn still gets the evidence it spoke."""
    session = make_session(project)
    assistant(session, 4, "I'm on it", "tool_use")
    process(session, AgentState.ASSISTANT_TURN.value)

    # Decided by the first poll: everything it looks at is in place before
    # the wait starts, so a longer budget only re-reads the same rows.
    reply = wait(session, timeout=0.05)

    assert reply["outcome"] == TIMEOUT
    assert reply["line_num"] == 4
    assert reply["text"] == "I'm on it"


def test_an_unmarked_message_is_not_an_answer(project):
    """``is_final`` must be ``True``, not merely "not False".

    ``None`` means the marker is missing — common on subagent transcripts and
    on interrupted messages — and reading it as an answer would hand back a
    preamble as the reply.
    """
    session = make_session(project)
    assistant(session, 4, "no marker here", None)
    process(session, AgentState.ASSISTANT_TURN.value)

    # Decided by the first poll: everything it looks at is in place before
    # the wait starts, so a longer budget only re-reads the same rows.
    reply = wait(session, timeout=0.05)

    assert reply["outcome"] == TIMEOUT
    assert reply["line_num"] == 4


def test_the_last_message_is_the_one_reported_not_the_first(project):
    session = make_session(project)
    assistant(session, 2, "first", "tool_use")
    assistant(session, 6, "most recent", "tool_use")
    process(session, AgentState.ASSISTANT_TURN.value)

    # Decided by the first poll: everything it looks at is in place before
    # the wait starts, so a longer budget only re-reads the same rows.
    assert wait(session, timeout=0.05)["text"] == "most recent"


# --- The command's own surface -----------------------------------------------
#
# The loop is covered above; these pin what surrounds it — the flag guards, and
# the read timeout ``--remote`` computes from them. Both were entirely untested
# until a review mutated them and watched 3573 tests stay green.


def run_cli(*args):
    from typer.testing import CliRunner

    from twicc.cli import app

    return CliRunner().invoke(app, ["create-session", *args])


@pytest.mark.parametrize(("args", "flag"), [
    (["--wait-timeout", "42"], "--wait-timeout"),
    (["--no-reply-text"], "--no-reply-text"),
    # The documented default, spelled out: comparing against the value instead
    # of "was it passed" would let this one through silently.
    (["--wait-timeout", "300"], "--wait-timeout"),
    (["--wait-background"], "--wait-background"),
])
def test_the_wait_flags_are_refused_without_the_wait(args, flag):
    result = run_cli("hello", *args)

    assert result.exit_code == 1
    assert f"{flag} requires --wait-reply" in result.output


@pytest.mark.parametrize("value", ["0", "-5"])
def test_a_deadline_that_cannot_elapse_is_refused(value):
    result = run_cli("hello", "--wait-reply", "--wait-timeout", value)

    assert result.exit_code == 1
    assert "--wait-timeout must be > 0" in result.output


def test_the_remote_read_timeout_outlasts_the_wait():
    """``--remote`` holds the connection for the drop request *and* the wait.

    Without this the client gives up at its ordinary timeout while the session
    it just created keeps running, and the caller never learns its id — the
    failure the whole `reply` block exists to prevent.
    """
    from twicc.cli import _remote

    def read_timeout(**params):
        resolved = type("R", (), {"path": "create-session", "params": params})()
        return _remote._request_timeout(resolved).read

    plain = read_timeout(timeout=30)
    waiting = read_timeout(timeout=30, wait_reply=True, wait_timeout=None)
    explicit = read_timeout(timeout=30, wait_reply=True, wait_timeout=900)

    assert plain == 30 + _remote._WAIT_TIMEOUT_MARGIN
    assert waiting > _remote._DEFAULT_WAIT_TIMEOUT
    assert explicit > 900


def test_the_mirrored_default_cannot_drift():
    """``_remote`` duplicates the default rather than import a command module.

    Deliberate — that module sits on the ``--help`` path for every command —
    but a silent divergence would make a remote wait give up before the server
    answers, so the copy is pinned here instead.
    """
    from twicc.cli import _remote
    from twicc.cli.create_session.command import DEFAULT_WAIT_TIMEOUT_SECONDS

    assert _remote._DEFAULT_WAIT_TIMEOUT == DEFAULT_WAIT_TIMEOUT_SECONDS


# --- send-message's half ------------------------------------------------------
#
# Its cursor is the one thing that differs from create-session's: read
# server-side the instant the agent takes the message, it is what keeps the
# previous turn's closing message from answering for this one.


def run_send_cli(*args):
    from typer.testing import CliRunner

    from twicc.cli import app

    return CliRunner().invoke(app, ["send-message", "some-session", "hi", *args])


@pytest.mark.parametrize(("args", "flag"), [
    (["--wait-timeout", "42"], "--wait-timeout"),
    (["--no-reply-text"], "--no-reply-text"),
    (["--wait-timeout", "300"], "--wait-timeout"),
    (["--wait-background"], "--wait-background"),
])
def test_send_message_refuses_the_wait_flags_without_the_wait(args, flag):
    result = run_send_cli(*args)

    assert result.exit_code == 1
    assert f"{flag} requires --wait-reply" in result.output


@pytest.mark.parametrize("value", ["0", "-5"])
def test_send_message_rejects_a_deadline_that_cannot_elapse(value):
    result = run_send_cli("--wait-reply", "--wait-timeout", value)

    assert result.exit_code == 1
    assert "--wait-timeout must be > 0" in result.output


def test_the_cursor_reaches_the_caller_when_the_service_produced_one():
    """``last_line`` rides the generic ``status_extra`` passthrough.

    Without it the wait restarts from 0 and the previous turn's closing
    message answers for this one — which is the exact defect the cursor
    exists to prevent, and what a real two-turn run showed when the backend
    was still running a build without the field.
    """
    from twicc.cli._drop_request.output import build_final

    outcome = type("O", (), {"status": "sent", "data": {
        "session_id": "s", "provider": "claude_code", "project_id": "p",
        "last_line": 1243,
    }})()

    assert build_final(outcome, request_uuid="r", timeout=30)["last_line"] == 1243


def test_a_command_with_no_cursor_does_not_grow_a_null_one():
    """``create-session`` has no use for it; an absent key says so."""
    from twicc.cli._drop_request.output import build_final

    outcome = type("O", (), {"status": "created", "data": {
        "session_id": "s", "provider": "claude_code", "project_id": "p",
    }})()

    assert "last_line" not in build_final(outcome, request_uuid="r", timeout=30)


# ---------------------------------------------------------------------------
# Command wiring — the cursor actually reaches the wait
# ---------------------------------------------------------------------------
#
# ``build_final`` carrying ``last_line`` and the loop honouring a cursor are
# both locked above, but neither pins the one line that joins them. A mutant
# replacing the command's ``since_line_num=`` argument with a literal ``0``
# survived every test in this file — and a run with that mutant is exactly the
# two-turn failure the field exists to prevent, where the previous turn's
# closing message answers for the new one.


def _run_send_message(monkeypatch, status_data: dict, *,
                      wait_timeout=None, no_reply_text: bool = False,
                      wait_background: bool = False) -> dict:
    """Drive ``send_message_cmd --wait-reply`` over a stubbed transport.

    Everything the command does before the send is real (prompt resolution,
    the ``--attach`` resolution) except the stubbed session lookup; only the two
    process boundaries are cut — the drop-request round trip, and the wait
    loop, which is replaced by a probe returning the arguments it received.
    """
    import typer

    from twicc.cli import _wait_reply as wait_reply_module
    from twicc.cli._drop_request import session_lookup, transport, whoami
    from twicc.cli._drop_request.polling import PollOutcome
    from twicc.cli.send_message.command import send_message_cmd

    project = Project.objects.create(id="cursor-wiring-project")
    session = Session.objects.create(
        id="cursor-wiring-session", project=project, provider="claude_code",
    )

    monkeypatch.setattr(transport, "ensure_server_available", lambda: None)
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: None)
    monkeypatch.setattr(
        session_lookup, "lookup_session",
        lambda sid: type("R", (), {
            "session_id": session.id, "provider": "claude_code",
            "spawned_by_id": None, "stale": False,
        })(),
    )

    class _Submission:
        request_uuid = "req-cursor-wiring"

        def cleanup(self):
            pass

    monkeypatch.setattr(transport, "submit", lambda payload, *, kind: _Submission())
    monkeypatch.setattr(
        transport, "wait",
        lambda sub, timeout_seconds: PollOutcome("sent", status_data, True),
    )

    seen: dict = {}

    def _probe(session_id, *, since_line_num, timeout, want_text, wait_background=False, wait_token=None):
        seen["wait_token"] = wait_token
        seen["session_id"] = session_id
        seen["since_line_num"] = since_line_num
        seen["timeout"] = timeout
        seen["want_text"] = want_text
        seen["wait_background"] = wait_background
        return {"outcome": REPLIED}

    monkeypatch.setattr(wait_reply_module, "wait_for_reply_or_degrade", _probe)

    with pytest.raises(typer.Exit):
        send_message_cmd(
            session_id=session.id, prompt="hello", no_expand=False, attach=[],
            wait_reply=True, wait_timeout=wait_timeout, no_reply_text=no_reply_text,
            wait_background=wait_background, timeout=30,
        )
    return seen


@pytest.mark.django_db
def test_send_message_hands_the_server_cursor_to_the_wait(monkeypatch):
    seen = _run_send_message(monkeypatch, {
        "session_id": "cursor-wiring-session", "provider": "claude_code",
        "project_id": "cursor-wiring-project", "last_line": 87,
    })

    assert seen["since_line_num"] == 87


@pytest.mark.django_db
def test_send_message_starts_from_zero_when_the_server_sent_no_cursor(monkeypatch):
    """An older backend, or a result kind that carries no cursor.

    Waiting from 0 then risks returning an earlier message, but the command
    must still wait rather than crash on the missing key.
    """
    seen = _run_send_message(monkeypatch, {
        "session_id": "cursor-wiring-session", "provider": "claude_code",
        "project_id": "cursor-wiring-project",
    })

    assert seen["since_line_num"] == 0


# ---------------------------------------------------------------------------
# Service wiring — where the cursor is produced
# ---------------------------------------------------------------------------
#
# The two tests above pin the CLI end of the chain. This one pins its source:
# the single line in ``send_message_to_session_from_payload`` that reads
# ``Session.last_line`` once the agent has taken the message. Deleting it left
# the whole suite green, while every ``--wait-reply`` would have silently
# restarted from 0 and returned the previous turn's answer.


@pytest.mark.django_db(transaction=True)
def test_legacy_manager_keeps_the_boundary_before_the_agent_takes_the_message(monkeypatch):
    """An answer indexed during delivery must remain strictly past admission."""
    import asyncio

    from asgiref.sync import sync_to_async

    from twicc.core.services.send_message import send_message_to_session_from_payload

    project = Project.objects.create(id="cursor-service-project", directory="/tmp")
    session = Session.objects.create(
        id="cursor-service-session", project=project,
        provider="claude_code", last_line=100,
    )

    class _Manager:
        async def send_to_session(self, session_id, *args, **kwargs):
            # What the watcher does while the agent starts its turn.
            await sync_to_async(
                lambda: Session.objects.filter(id=session_id).update(last_line=137),
            )()

    class _Registry:
        def get(self, provider):
            return _Manager()

    import twicc.agent.registry as registry_module
    import twicc.core.services.send_message as service_module

    monkeypatch.setattr(registry_module, "get_agent_manager_registry", lambda: _Registry())
    # Unrelated precondition: the runtime provider gate reads process-wide
    # state no test sets up.
    monkeypatch.setattr(service_module, "ensure_provider_running", lambda provider: None)

    result = asyncio.run(send_message_to_session_from_payload(
        {"session_id": session.id, "text": "hello"},
    ))

    assert result.success is True
    assert result.status_extra["last_line"] == 100


# ---------------------------------------------------------------------------
# A pending request — the wait's second ending
# ---------------------------------------------------------------------------
#
# Not a flag, and never was one worth having: nothing but a human clears a
# pending request, so a wait that rides through it burns its whole budget to
# learn what the first poll already knew. `--wait-reply` means "tell me when
# it is no longer my turn to wait", and that has two answers.


def test_a_block_ends_the_wait(project):
    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value, awaiting=True)

    reply = wait(session, timeout=2.0)

    assert reply["outcome"] == "awaiting_user_input"


def test_an_answer_wins_a_tie_against_a_block(project, on_tick):
    """Both endings at once, and the transcript is scanned first.

    A turn that answered and then asked for something has answered — giving
    back ``awaiting_user_input`` would hide a reply the caller can read.
    """
    session = make_session(project)
    row = process(session, AgentState.ASSISTANT_TURN.value)

    def answered_and_blocked():
        assistant(session, 5, "done, now approve this", "end_turn")
        ProcessRun.objects.filter(pk=row.pk).update(awaiting_user_input=True)

    on_tick({2: answered_and_blocked})

    reply = wait(session, timeout=2.0)

    assert reply["outcome"] == REPLIED
    assert reply["line_num"] == 5


def test_a_block_that_appears_later_still_ends_the_wait(project, on_tick):
    """Not only a session already blocked when the wait starts — the
    interesting case is the turn that runs, then asks."""
    session = make_session(project)
    row = process(session, AgentState.ASSISTANT_TURN.value)

    on_tick({2: lambda: ProcessRun.objects.filter(pk=row.pk).update(awaiting_user_input=True)})

    reply = wait(session, timeout=2.0)

    assert reply["outcome"] == "awaiting_user_input"


def test_the_degrade_wrapper_ends_on_a_block_too(project):
    """``wait_for_reply_or_degrade`` is what the commands actually call, and
    an ending that stops at the wrapper is an ending nobody gets."""
    from twicc.cli._wait_reply import wait_for_reply_or_degrade

    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value, awaiting=True)

    reply = wait_for_reply_or_degrade(
        session.id, since_line_num=0, timeout=2.0, want_text=True,
    )

    assert reply["outcome"] == "awaiting_user_input"


# ---------------------------------------------------------------------------
# Waiting on several sessions at once
# ---------------------------------------------------------------------------
#
# One loop polls them all, and the single-session wait is its one-session
# case — so every test above exercises this code too, which is what made the
# extraction safe to do at all.


def wait_many(sessions_cursors, **kwargs):
    from twicc.cli._wait_reply import wait_for_replies

    kwargs.setdefault("timeout", 2.0)
    kwargs.setdefault("want_text", True)
    return wait_for_replies(sessions_cursors, **kwargs)


def test_each_session_gets_its_own_answer(project):
    """Cursors are per session, so are the answers: a shared one would let a
    chatty session's line close a quiet one's wait."""
    one = make_session(project, session_id="many-one")
    two = make_session(project, session_id="many-two")
    process(one, AgentState.ASSISTANT_TURN.value)
    process(two, AgentState.ASSISTANT_TURN.value)
    assistant(one, 5, "from one", "end_turn")
    assistant(two, 9, "from two", "end_turn")

    replies = wait_many({one.id: 0, two.id: 0})

    assert replies[one.id]["text"] == "from one"
    assert replies[two.id]["text"] == "from two"
    assert replies[one.id]["line_num"] == 5
    assert replies[two.id]["line_num"] == 9


def test_a_cursor_is_honoured_per_session(project):
    """The quiet session's answer sits below its own cursor: it must not be
    returned, even though the other session's cursor would have let it pass.
    """
    one = make_session(project, session_id="cur-one")
    two = make_session(project, session_id="cur-two")
    process(one, AgentState.ASSISTANT_TURN.value)
    process(two, AgentState.ASSISTANT_TURN.value)
    assistant(one, 5, "old news", "end_turn")
    assistant(two, 9, "fresh", "end_turn")

    # Decided by the first poll: everything it looks at is in place before
    # the wait starts, so a longer budget only re-reads the same rows.
    replies = wait_many({one.id: 7, two.id: 0}, timeout=0.05)

    assert replies[one.id]["outcome"] == TIMEOUT
    assert replies[two.id]["outcome"] == REPLIED


def test_the_first_answer_ends_the_batch_when_asked(project):
    """The others are ``pending``, the word ``processes wait`` already uses:
    they did not fail, the wait simply stopped caring."""
    fast = make_session(project, session_id="first-fast")
    slow = make_session(project, session_id="first-slow")
    process(fast, AgentState.ASSISTANT_TURN.value)
    process(slow, AgentState.ASSISTANT_TURN.value)
    assistant(fast, 5, "here", "end_turn")

    replies = wait_many({fast.id: 0, slow.id: 0}, timeout=3.0, first=True)

    assert replies[fast.id]["outcome"] == REPLIED
    assert replies[slow.id]["outcome"] == "pending"


def test_wait_all_waits_for_the_slow_one(project):
    """The default. Without it the batch would return on the fast session and
    the caller would read the slow one's silence as an answer."""
    fast = make_session(project, session_id="all-fast")
    slow = make_session(project, session_id="all-slow")
    process(fast, AgentState.ASSISTANT_TURN.value)
    process(slow, AgentState.ASSISTANT_TURN.value)
    assistant(fast, 5, "here", "end_turn")

    # Decided by the first poll: everything it looks at is in place before
    # the wait starts, so a longer budget only re-reads the same rows.
    replies = wait_many({fast.id: 0, slow.id: 0}, timeout=0.05)

    assert replies[fast.id]["outcome"] == REPLIED
    assert replies[slow.id]["outcome"] == TIMEOUT


def test_a_crashed_turn_does_not_end_a_first_batch(project):
    """``--wait-first`` asks for an answer, and a turn that ended without one
    has not given it.

    The pairing is what makes this deterministic: the crashed session concludes
    on its own, the working one never will. If an ending cut the batch, the
    worker would come back ``pending`` instead of running out its budget — the
    first one out would have decided for everyone.
    """
    crashed = make_session(project, session_id="crash-one")
    working = make_session(project, session_id="crash-two")
    process(working, AgentState.ASSISTANT_TURN.value)

    # Six flush windows: room for the crashed one to conclude on its own
    # (one window plus the confirming tick) well before the deadline, even
    # on a loaded machine.
    replies = wait_many({crashed.id: 0, working.id: 0}, timeout=0.6, first=True)

    assert replies[crashed.id]["outcome"] == ENDED
    assert replies[working.id]["outcome"] == TIMEOUT


def test_an_empty_batch_waits_for_nothing(project):
    assert wait_many({}) == {}


def test_an_answer_returns_at_once_not_at_the_deadline(project):
    """``if not waiting: return`` is the only normal exit, and it is new.

    Every other test here uses a timeout of a few seconds, so "returned on the
    answer" and "returned when the budget ran out" look identical to them —
    a mutant that waits out the deadline before returning keeps the suite
    green and merely makes it slower. In production that is the right answer
    delivered five minutes late, with the MCP client long gone.
    """
    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value)
    assistant(session, 5, "immediate", "end_turn")

    # Read the clock itself, not ``waited_seconds``: that field is stamped when the block
    # is *built*, so a mutant that builds it at once and then loops to the
    # deadline leaves it at 0.0. The first version of this test asserted the
    # field and let its own mutant through.
    started = _wait_reply.time.monotonic()
    reply = wait(session, timeout=30.0)
    elapsed = _wait_reply.time.monotonic() - started

    assert reply["outcome"] == REPLIED
    assert elapsed < 1.0


def test_a_batch_returns_when_the_last_one_answers(project):
    """The same guard for several: the loop must stop when the set empties,
    not when the budget does."""
    one = make_session(project, session_id="quick-one")
    two = make_session(project, session_id="quick-two")
    process(one, AgentState.ASSISTANT_TURN.value)
    process(two, AgentState.ASSISTANT_TURN.value)
    assistant(one, 5, "a", "end_turn")
    assistant(two, 5, "b", "end_turn")

    started = _wait_reply.time.monotonic()
    replies = wait_many({one.id: 0, two.id: 0}, timeout=30.0)
    elapsed = _wait_reply.time.monotonic() - started

    assert {r["outcome"] for r in replies.values()} == {REPLIED}
    assert elapsed < 1.0


def test_a_block_ends_a_first_batch(project):
    """``--wait-first`` fires on either ending, and the tuple that decides it
    had only its answer half covered."""
    blocked = make_session(project, session_id="fb-blocked")
    other = make_session(project, session_id="fb-other")
    process(blocked, AgentState.ASSISTANT_TURN.value, awaiting=True)
    process(other, AgentState.ASSISTANT_TURN.value)

    replies = wait_many({blocked.id: 0, other.id: 0}, timeout=3.0, first=True)

    assert replies[blocked.id]["outcome"] == "awaiting_user_input"
    assert replies[other.id]["outcome"] == "pending"


def test_a_cut_wait_still_reports_what_it_had_seen(project):
    """``pending`` is not "nothing happened": the session may have spoken
    without closing its turn, and reporting that line is what lets a caller
    see how far it got.

    The order in the map matters and is the point: the slow session is stepped
    first, so it has been seen once before the fast one's answer cuts the
    batch. Cut before ever being polled, it would legitimately report nothing.
    """
    fast = make_session(project, session_id="cut-fast")
    slow = make_session(project, session_id="cut-slow")
    process(fast, AgentState.ASSISTANT_TURN.value)
    process(slow, AgentState.ASSISTANT_TURN.value)
    assistant(slow, 4, "thinking out loud", "tool_use")
    assistant(fast, 5, "done", "end_turn")

    replies = wait_many({slow.id: 0, fast.id: 0}, timeout=3.0, first=True)

    assert replies[slow.id]["outcome"] == "pending"
    assert replies[slow.id]["line_num"] == 4


@pytest.mark.django_db
@pytest.mark.parametrize("given, expected", [(None, 300.0), (12.0, 12.0)])
def test_send_message_hands_the_budget_to_the_wait(monkeypatch, given, expected):
    """Both halves: the documented default, and an explicit value.

    The `--reply-timeout` → `--wait-timeout` rename touched this line on both
    singular commands, and nothing asserted either end of it — a rename that
    forgot one of them would have kept the suite green.
    """
    seen = _run_send_message(monkeypatch, {
        "session_id": "cursor-wiring-session", "provider": "claude_code",
        "project_id": "cursor-wiring-project", "last_line": 3,
    }, wait_timeout=given)

    assert seen["timeout"] == expected


@pytest.mark.django_db
def test_send_message_drops_the_text_when_asked(monkeypatch):
    seen = _run_send_message(monkeypatch, {
        "session_id": "cursor-wiring-session", "provider": "claude_code",
        "project_id": "cursor-wiring-project", "last_line": 3,
    }, no_reply_text=True)

    assert seen["want_text"] is False


@pytest.mark.django_db
@pytest.mark.parametrize("args, key, expected", [
    ([], "timeout", 300.0),
    (["--wait-timeout", "12"], "timeout", 12.0),
    (["--no-reply-text"], "want_text", False),
    ([], "wait_background", False),
    (["--wait-background"], "wait_background", True),
])
def test_create_session_hands_its_wait_arguments_over(monkeypatch, tmp_path, args, key, expected):
    """Same wiring on the other singular command, and its cursor with it:
    a new session's transcript is empty, so the wait must start at 0."""
    from twicc.cli import _wait_reply as wait_reply_module
    from twicc.cli._drop_request import transport
    from twicc.cli._drop_request import bootstrap_local
    from twicc.cli._drop_request.polling import PollOutcome

    seen: dict = {}

    def _probe(session_id, *, since_line_num, timeout, want_text, wait_background=False):
        seen.update(since_line_num=since_line_num, timeout=timeout, want_text=want_text,
                    wait_background=wait_background)
        return {"outcome": REPLIED}

    class _Sub:
        request_uuid = "req-budget"

        def cleanup(self):
            pass

    monkeypatch.setattr(transport, "ensure_server_available", lambda: None)
    monkeypatch.setattr(bootstrap_local, "read_synced_settings", lambda: {
        "disabledProviders": [], "defaultProvider": "claude_code",
    })
    monkeypatch.setattr(transport, "submit", lambda payload, *, kind: _Sub())
    monkeypatch.setattr(transport, "wait", lambda sub, timeout_seconds: PollOutcome(
        "created", {"session_id": "s", "provider": "claude_code", "project_id": "p"}, True,
    ))
    monkeypatch.setattr(wait_reply_module, "wait_for_reply_or_degrade", _probe)

    result = run_cli("hello", "--project", str(tmp_path), "--wait-reply", *args)

    assert result.exit_code == 0, result.output
    assert seen[key] == expected
    assert seen["since_line_num"] == 0


def test_a_degraded_batch_and_a_degraded_single_say_the_same_thing(project):
    """Both go through one helper, so an exception with no message reads the
    same on each — a copy would drop the guard and print a trailing colon."""
    from twicc.cli._wait_reply import degraded_reply, wait_for_reply_or_degrade

    def boom(*args, **kwargs):
        raise KeyboardInterrupt

    session = make_session(project)
    import twicc.cli._wait_reply as module
    original = module.wait_for_reply
    module.wait_for_reply = boom
    try:
        single = wait_for_reply_or_degrade(
            session.id, since_line_num=3, timeout=1.0, want_text=True,
        )
    finally:
        module.wait_for_reply = original

    batch = degraded_reply(3, single["waited_seconds"], KeyboardInterrupt())

    assert single["error"] == "KeyboardInterrupt"
    assert single == batch


def test_a_backend_that_vanishes_keeps_the_answers_already_in_hand(project, monkeypatch):
    """The batch stops, it does not forget.

    A session that answered before the backend went away has answered; folding
    those results into the give-up throws away work the caller can use.

    This test failed three times before it passed, and each time the code was
    the thing at fault: a mutation harness killed by a timeout had left
    ``return results | {…}`` as a bare ``return {…}`` in the source. The
    failure was real and the test was right — worth remembering the next time
    a new test looks broken.
    """
    from twicc.cli._wait_reply import _SessionWait, wait_for_replies

    answered = make_session(project, session_id="gone-answered")
    pending_one = make_session(project, session_id="gone-pending")

    def fake_step(self):
        return {"outcome": REPLIED} if self.session_id == answered.id else None

    monkeypatch.setattr(_SessionWait, "step", fake_step)

    calls = {"n": 0}

    def vanishing():
        calls["n"] += 1
        # The pid read, then one tick, then gone.
        return type("I", (), {"pid": TWICC_PID})() if calls["n"] <= 2 else None

    monkeypatch.setattr("twicc.cli._twicc_info.resolve_live_twicc", vanishing)

    replies = wait_for_replies(
        {answered.id: 0, pending_one.id: 0}, timeout=3.0, want_text=True,
    )

    assert replies[answered.id]["outcome"] == REPLIED
    assert replies[pending_one.id]["outcome"] == BACKEND_GONE


def test_a_refused_turn_does_not_end_a_first_batch(project):
    """Four documents say "crashed **or was refused**" never ends a batch, and
    only the crash half was covered. A provider refusal is not an answer."""
    refused = make_session(project, session_id="refused-one")
    working = make_session(project, session_id="refused-two")
    process(refused, AgentState.ASSISTANT_TURN.value)
    process(working, AgentState.ASSISTANT_TURN.value)
    api_error(refused, 4, terminal=True)

    # The refusal is in place before the wait starts, so it is read on the
    # first poll; a batch it wrongly cut would come back ``pending`` there.
    replies = wait_many({refused.id: 0, working.id: 0}, timeout=0.05, first=True)

    assert replies[refused.id]["outcome"] == PROVIDER_ERROR
    assert replies[working.id]["outcome"] == TIMEOUT


def test_the_budget_is_one_for_the_batch_not_one_each(project):
    """The headline claim of the batch wait, asserted in the help, the skill,
    SKILLS-AND-CLI and the MCP schema — and timed nowhere.

    Three sessions that never answer must exhaust ONE budget between them, not
    three in sequence.
    """
    ids = {}
    for name in ("budget-a", "budget-b", "budget-c"):
        session = make_session(project, session_id=name)
        process(session, AgentState.ASSISTANT_TURN.value)
        ids[session.id] = 0

    started = _wait_reply.time.monotonic()
    replies = wait_many(ids, timeout=0.4)
    elapsed = _wait_reply.time.monotonic() - started

    assert {r["outcome"] for r in replies.values()} == {TIMEOUT}
    # 2.5x the budget: three budgets in sequence (1.2 s) still fail it.
    assert elapsed < 1.0


def test_a_block_is_read_every_tick_and_not_only_at_the_start(project, on_tick):
    """A wait that sampled the state once would miss the turn that runs first.

    Here nothing is pending when the wait starts; the request appears on the
    second poll.
    """
    session = make_session(project)
    row = process(session, AgentState.ASSISTANT_TURN.value)

    on_tick({2: lambda: ProcessRun.objects.filter(pk=row.pk).update(awaiting_user_input=True)})

    reply = wait(session, timeout=30.0)

    assert reply["outcome"] == "awaiting_user_input"


@pytest.mark.django_db
@pytest.mark.parametrize("wait_background", [False, True])
def test_send_message_hands_wait_background_to_the_wait(monkeypatch, wait_background):
    seen = _run_send_message(monkeypatch, {
        "session_id": "cursor-wiring-session", "provider": "claude_code",
        "project_id": "cursor-wiring-project", "last_line": 3,
    }, wait_background=wait_background)

    assert seen["wait_background"] is wait_background


# Managed intervals require their durable conclusion, independently of process state.
def managed_turn(session, *, position=1, outcome=None, refs=('a1',), first='a1'):
    from uuid import uuid4
    from twicc.core.models import LogicalTurn
    if session.storage_incarnation is None:
        session.storage_incarnation = str(uuid4())
        session.save(update_fields=['storage_incarnation'])
    ref = lambda value: {"kind": 'claude_uuid', "native_id": value, "turn_id": None}
    return LogicalTurn.objects.create(id=uuid4(), session_id=session.id, provider=session.provider,
        run_id=uuid4(), ordinal=1, position=position, source_floor=0,
        storage_incarnation=session.storage_incarnation, history_epoch=session.history_epoch,
        first_ref=ref(first) if first else None, final_refs=[ref(value) for value in refs],
        opened_at=timezone.now(), closed_at=timezone.now() if outcome else None, outcome=outcome)


def native_assistant(session, line, text, identity):
    assistant(session, line, text, 'end_turn')
    item = SessionItem.objects.get(session=session, line_num=line)
    parsed = orjson.loads(item.content)
    parsed['uuid'] = identity
    item.content = orjson.dumps(parsed).decode()
    item.save(update_fields=['content'])


def test_managed_open_interval_waits_for_later_parent_final(project, on_tick):
    session = make_session(project)
    turn = managed_turn(session)
    native_assistant(session, 2, 'intermediate', 'a1')
    process(session, AgentState.ASSISTANT_TURN.value)
    def close():
        native_assistant(session, 5, 'last answer', 'a2')
        turn.final_refs.append({"kind": 'claude_uuid', "native_id": 'a2', "turn_id": None})
        turn.outcome = 'normal'
        turn.closed_at = timezone.now()
        turn.save()
    on_tick({2: close})
    assert wait(session)['text'] == 'last answer'


def test_managed_pending_request_wins_over_intermediate_final(project):
    session = make_session(project)
    managed_turn(session)
    native_assistant(session, 2, 'intermediate', 'a1')
    process(session, AgentState.ASSISTANT_TURN.value, awaiting=True)
    assert wait(session)['outcome'] == 'awaiting_user_input'


def test_newer_pending_request_preserves_completed_older_answer(project):
    session = make_session(project)
    managed_turn(session, outcome='normal')
    native_assistant(session, 2, 'older answer', 'a1')
    managed_turn(session, position=2, refs=('b1',), first='b1')
    process(session, AgentState.ASSISTANT_TURN.value, awaiting=True)
    assert wait(session)['text'] == 'older answer'


@pytest.mark.parametrize('outcome', ['ended', 'provider_error'])
def test_managed_terminal_stop_never_replies_from_transcript(project, outcome):
    session = make_session(project)
    managed_turn(session, outcome=outcome)
    native_assistant(session, 2, 'intermediate', 'a1')
    assert wait(session)['outcome'] == outcome


@pytest.mark.parametrize('outcome', ['normal', 'ended'])
def test_empty_interval_keeps_cursor_before_later_answer(project, outcome):
    from twicc.cli._wait_reply import _SessionWait
    session = make_session(project)
    first = managed_turn(session, outcome=outcome, refs=(), first=None)
    managed_turn(session, position=2, outcome='normal', refs=('b1',), first='b1')
    native_assistant(session, 8, 'later answer', 'b1')
    waiter = _SessionWait(session.id, 0, started=0, twicc_pid=TWICC_PID, want_text=True)
    assert waiter.step()['outcome'] == ENDED
    progress = waiter.progress()
    assert progress.consumed_up_to == 0
    assert progress.last_logical_turn_id == str(first.pk)
    resumed = _SessionWait(session.id, progress.consumed_up_to, started=0, twicc_pid=TWICC_PID,
                           want_text=True, after_turn_id=progress.last_logical_turn_id)
    assert resumed.step()['text'] == 'later answer'


def test_unindexed_managed_final_survives_missing_process(project):
    session = make_session(project)
    managed_turn(session, outcome='normal', refs=('a2',))
    native_assistant(session, 2, 'intermediate', 'a1')
    assert wait(session, timeout=.3)['outcome'] == TIMEOUT


def test_mixed_historical_answer_precedes_managed_first_record(project):
    session = make_session(project)
    assistant(session, 2, 'historical answer', 'end_turn')
    managed_turn(session, first='a1')
    native_assistant(session, 5, 'intermediate', 'a1')
    assert wait(session)['text'] == 'historical answer'


def test_unindexed_first_ref_does_not_classify_later_record_as_legacy(project):
    session = make_session(project)
    managed_turn(session, first='a1')
    native_assistant(session, 5, 'unowned until first record indexes', 'other')
    assert wait(session, timeout=.3)['outcome'] == TIMEOUT


def test_invalid_wait_token_fails_without_transcript_fallback(project):
    session = make_session(project)
    assistant(session, 2, 'historical answer', 'end_turn')
    result = _wait_reply.wait_for_reply_or_degrade(session.id, since_line_num=0, timeout=1,
                                                  want_text=True, wait_token='invalid')
    assert result['outcome'] == WAIT_FAILED


def test_consumed_managed_final_never_becomes_legacy(project):
    from twicc.cli._wait_reply import _SessionWait
    session = make_session(project)
    turn = managed_turn(session, outcome='normal')
    native_assistant(session, 2, 'consumed answer', 'a1')
    waiter = _SessionWait(session.id, 0, started=0, twicc_pid=TWICC_PID,
                          want_text=True, after_turn_id=str(turn.pk))
    assert waiter.step() is None


def test_known_empty_interval_allows_earlier_unowned_history_after_flush(project):
    session = make_session(project)
    managed_turn(session, outcome='normal', refs=(), first=None)
    assistant(session, 2, 'historical answer', 'end_turn')
    reply = wait(session)
    assert reply['outcome'] == REPLIED
    assert reply['text'] == 'historical answer'
    assert reply['waited_seconds'] >= .1


def test_managed_provider_error_preserves_indexed_error_details(project):
    session = make_session(project)
    managed_turn(session, outcome='provider_error')
    native_assistant(session, 2, 'intermediate', 'a1')
    api_error(session, 5, terminal=True, text='provider unavailable')
    reply = wait(session)
    assert reply['outcome'] == PROVIDER_ERROR
    assert reply['line_num'] == 5
    assert reply['text'] == 'provider unavailable'


def test_managed_late_lower_source_line_survives_later_interval(project, on_tick):
    session = make_session(project)
    managed_turn(session, outcome='normal', refs=('a1', 'a2'))
    native_assistant(session, 2, 'intermediate', 'a1')
    managed_turn(session, position=2, outcome='normal', refs=('b1',), first='b1')
    native_assistant(session, 8, 'later answer', 'b1')
    on_tick({2: lambda: native_assistant(session, 5, 'A2', 'a2')})
    assert wait(session)['text'] == 'A2'


def test_normal_managed_stop_allows_later_unmanaged_answer(project):
    session = make_session(project)
    managed_turn(session, outcome='normal')
    native_assistant(session, 2, 'managed answer', 'a1')
    native_assistant(session, 9, 'unmanaged answer', 'b1')
    assert wait(session, since_line_num=2)['text'] == 'unmanaged answer'


def test_live_managed_owner_blocks_unknown_final_while_journal_lags(project):
    session = make_session(project)
    managed_turn(session, outcome='normal')
    native_assistant(session, 2, 'managed answer', 'a1')
    native_assistant(session, 9, 'unconfirmed answer', 'b1')
    process(session, AgentState.ASSISTANT_TURN.value)
    assert wait(session, since_line_num=2, timeout=.3)['outcome'] == TIMEOUT


def test_interrupted_managed_stop_blocks_late_unobserved_final(project):
    session = make_session(project)
    turn = managed_turn(session, outcome='ended')
    native_assistant(session, 2, 'intermediate', 'a1')
    native_assistant(session, 9, 'late unconfirmed final', 'unknown')
    from twicc.cli._wait_reply import _SessionWait
    waiter = _SessionWait(session.id, 2, started=0, twicc_pid=TWICC_PID,
                          want_text=True, after_turn_id=str(turn.pk))
    assert waiter.step() is None


def test_source_invalidation_precedes_historical_fallback(project):
    session = make_session(project)
    managed_turn(session, outcome='normal')
    assistant(session, 1, 'historical answer', 'end_turn')
    native_assistant(session, 2, 'managed answer', 'a1')
    Session.objects.filter(pk=session.pk).update(history_epoch=1)
    assert wait(session)['outcome'] == WAIT_FAILED


def test_cursor_after_managed_coverage_keeps_legacy_stopped_backstop(project):
    session = make_session(project)
    managed_turn(session, outcome='normal')
    native_assistant(session, 2, 'consumed answer', 'a1')
    assert wait(session, since_line_num=2, timeout=.3)['outcome'] == ENDED


def test_managed_timeout_keeps_own_intermediate_text(project):
    session = make_session(project)
    managed_turn(session, outcome='normal', refs=('a1', 'a2'))
    native_assistant(session, 2, 'intermediate', 'a1')
    managed_turn(session, position=2, outcome='normal', refs=('b1',), first='b1')
    native_assistant(session, 8, 'later answer', 'b1')
    reply = wait(session, timeout=.3)
    assert reply['outcome'] == TIMEOUT
    assert reply['text'] == 'intermediate'


@pytest.mark.parametrize('cursor,expected', [(0, 'managed answer'), (2, 'later unmanaged answer')])
def test_managed_answer_orders_unmanaged_fallback_by_source(answer_fixture, cursor, expected):
    from twicc.cli._wait_reply import _SessionWait
    f = answer_fixture
    turn = f.turn(refs=('A1',), first='A1')
    f.index('A1', 2, 'managed answer')
    f.index('B1', 9, 'later unmanaged answer')
    waiter = _SessionWait(f.session.id, cursor, started=0, twicc_pid=None, want_text=True)
    assert waiter.step()['text'] == expected
    assert waiter.progress().consumed_up_to == (2 if cursor == 0 else 9)
    if cursor == 0:
        assert waiter.progress().last_logical_turn_id == str(turn.pk)


def test_historical_fallback_precedes_selected_managed_answer(answer_fixture):
    from twicc.cli._wait_reply import _SessionWait
    f = answer_fixture
    f.turn(refs=('A1',), first='A1')
    f.index('history', 1, 'historical answer')
    f.index('A1', 2, 'managed answer')
    waiter = _SessionWait(f.session.id, 0, started=0, twicc_pid=None, want_text=True)
    assert waiter.step()['text'] == 'historical answer'
    assert waiter.progress().consumed_up_to == 1
    assert waiter.progress().last_logical_turn_id is None


@pytest.mark.parametrize('want_text', [True, False])
def test_old_journal_preserves_unowned_terminal_api_error(answer_fixture, content_row_factory, want_text):
    from twicc.cli._wait_reply import _SessionWait
    f = answer_fixture
    f.turn(refs=('A1',), first='A1')
    f.index('A1', 2, 'managed answer')
    parsed = {'type': 'system', 'isApiErrorMessage': True,
              'error': {'message': 'unmanaged provider unavailable'}}
    SessionItem.objects.create(session=f.session, line_num=9, kind=ItemKind.API_ERROR, content='',
        current_content=content_row_factory(orjson.dumps(parsed).decode(), True, f.provider))
    waiter = _SessionWait(f.session.id, 2, started=0, twicc_pid=None, want_text=want_text)
    reply = waiter.step()
    assert reply['outcome'] == 'provider_error'
    assert reply['line_num'] == 9
    if want_text:
        assert reply['text'] == 'unmanaged provider unavailable'
    else:
        assert 'text' not in reply


def test_old_journal_preserves_unowned_timeout_intermediate(answer_fixture):
    from twicc.cli._wait_reply import _SessionWait, TIMEOUT
    f = answer_fixture
    f.turn(refs=('A1',), first='A1')
    f.index('A1', 2, 'managed answer')
    f.index('B1', 9, 'unmanaged intermediate', final=False)
    waiter = _SessionWait(f.session.id, 2, started=0, twicc_pid=None, want_text=True)
    assert waiter.step() is None
    reply = waiter.build_cut_short(TIMEOUT)
    assert reply['text'] == 'unmanaged intermediate'
    assert reply['line_num'] == 9
    assert reply['is_final'] is False


@pytest.mark.django_db
def test_send_message_hands_accepted_token_to_its_wait(monkeypatch):
    seen = _run_send_message(monkeypatch, {
        "session_id": "cursor-wiring-session", "provider": "claude_code",
        "project_id": "cursor-wiring-project", "last_line": 0, "wait_token": "accepted-input",
    })
    assert seen["wait_token"] == "accepted-input"


@pytest.mark.parametrize('provider', ['codex', 'claude_code'])
def test_plain_wait_keeps_existing_size_check(project, jsonl, monkeypatch, provider):
    """A valid plain source must not resolve or inspect a compressed sibling."""
    from twicc.providers.codex import rollout_sources
    session = make_session(project, provider=provider)
    path = jsonl(session, size=200)
    prepared_refresh(session)
    seen = []
    getsize = _wait_reply.os.path.getsize

    def size(value):
        seen.append(value)
        return getsize(value)

    monkeypatch.setattr(_wait_reply.os.path, 'getsize', size)
    monkeypatch.setattr(rollout_sources, 'resolve_rollout', lambda *_: pytest.fail('sibling resolution'))
    monkeypatch.setattr(rollout_sources, 'compressed_backlog_hint', lambda *_: pytest.fail('header read'))
    assert _wait_reply._watcher_is_behind(session)
    session.last_offset = 200
    assert not _wait_reply._watcher_is_behind(session)
    assert seen == [path, path]


@pytest.mark.parametrize('stored_compressed', [False, True])
def test_compressed_wait_detects_declared_logical_backlog(project, jsonl, stored_compressed):
    import zstandard
    session = make_session(project, provider='codex')
    path = jsonl(session, size=100_000)
    compressed = path.with_suffix('.jsonl.zst')
    compressed.write_bytes(zstandard.ZstdCompressor().compress(path.read_bytes()))
    path.unlink()
    prepared_refresh(session)
    if stored_compressed:
        session.file_path += '.zst'
    session.last_offset = 50_000
    assert _wait_reply._watcher_is_behind(session)


@pytest.mark.parametrize('kind', ['unknown_size', 'at_offset', 'below_offset', 'concatenated', 'invalid'])
def test_compressed_wait_uses_unknown_source_fallback(project, jsonl, kind):
    import zstandard
    session = make_session(project, provider='codex')
    path = jsonl(session, size=100)
    if kind == 'invalid':
        data = b'not a frame'
    else:
        size = 100 if kind != 'below_offset' else 50
        data = zstandard.ZstdCompressor(write_content_size=kind != 'unknown_size').compress(b'x' * size)
        if kind == 'concatenated':
            data += zstandard.ZstdCompressor().compress(b'y' * 10_000)
    compressed = path.with_suffix('.jsonl.zst')
    compressed.write_bytes(data)
    path.unlink()
    prepared_refresh(session)
    session.file_path += '.zst'
    session.last_offset = 100
    assert not _wait_reply._watcher_is_behind(session)


@pytest.mark.parametrize('keep_compressed', [False, True])
def test_wait_stale_compressed_path_prefers_restored_plain(project, jsonl, keep_compressed):
    session = make_session(project, provider='codex')
    path = jsonl(session, size=10_000)
    if keep_compressed:
        path.with_suffix('.jsonl.zst').write_bytes(b'invalid unused sibling')
    prepared_refresh(session)
    session.file_path += '.zst'
    session.last_offset = 9999
    assert _wait_reply._watcher_is_behind(session)
    session.last_offset = 10_000
    assert not _wait_reply._watcher_is_behind(session)


def test_compressed_wait_never_decodes_or_blocks_other_waiters(project, jsonl, monkeypatch):
    import zstandard
    from pathlib import Path
    from twicc.providers.codex import rollout_sources
    session = make_session(project, provider='codex')
    path = jsonl(session, size=100_000)
    compressed = path.with_suffix('.jsonl.zst')
    compressed.write_bytes(zstandard.ZstdCompressor().compress(path.read_bytes()))
    path.unlink()
    Session.objects.filter(pk=session.pk).update(file_path='session.jsonl.zst', last_offset=50_000)
    other = make_session(project, session_id='other')
    process(other, AgentState.ASSISTANT_TURN)
    reads = []
    original_open = Path.open

    class HeaderReader:
        def __enter__(self):
            self.source = original_open(compressed, 'rb')
            return self

        def read(self, count=-1):
            assert 0 <= count <= 18
            data = self.source.read(count)
            reads.append(len(data))
            return data

        def __exit__(self, *args):
            self.source.close()

    def opened(value, *args, **kwargs):
        return HeaderReader() if value == compressed else original_open(value, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', opened)
    monkeypatch.setattr(rollout_sources, '_decoded_chunks', lambda *_a, **_k: pytest.fail('decode during wait'))
    monkeypatch.setattr(rollout_sources.tempfile, 'NamedTemporaryFile', lambda *_a, **_k: pytest.fail('copy during wait'))
    result = _wait_reply.wait_for_replies({session.id: 0, other.id: 0}, timeout=.3, want_text=False, first=False)
    assert {sid: block['outcome'] for sid, block in result.items()} == {session.id: TIMEOUT, other.id: TIMEOUT}
    assert reads and max(reads) <= 18
    assert result[other.id]['waited_seconds'] <= .3 + TICK_SECONDS


# ---------------------------------------------------------------------------
# Agent-created ephemeral runs: no transcript, a kept result read with ``ephemeral:wait``
# ---------------------------------------------------------------------------
#
# Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.4.


def fetched(states):
    from twicc.cli._drop_request.polling import PollOutcome

    return PollOutcome("fetched", {"status": "fetched", "results": states}, True)


@pytest.fixture
def ephemeral_server(monkeypatch, fast_loop):
    """Answer each ``ephemeral:wait`` with ``server.script(payload)``.

    A request whose answer says every id is still live holds the fake clock for
    its ``max_wait``, as the backend does.
    """
    from twicc.cli._drop_request import transport

    server = SimpleNamespace(requests=[], timeouts=[], cleanups=0, script=None)

    class _Submission:
        request_uuid = "req-ephemeral"

        def __init__(self, payload):
            self.payload = payload

        def cleanup(self):
            server.cleanups += 1

    def submit(payload, *, kind):
        assert kind == "ephemeral:wait"
        server.requests.append(payload)
        return _Submission(payload)

    def wait(submission, timeout_seconds):
        server.timeouts.append(timeout_seconds)
        outcome = server.script(submission.payload)
        results = (outcome.data or {}).get("results") or {}
        if outcome.status == "fetched" and submission.payload["max_wait"] > 0 and all(
            entry.get("state") == "live" for entry in results.values()
        ):
            fast_loop.sleep(submission.payload["max_wait"])
        return outcome

    monkeypatch.setattr(transport, "submit", submit)
    monkeypatch.setattr(transport, "wait", wait)
    return server


def always_live(payload):
    return fetched({session_id: {"state": "live"} for session_id in payload["session_ids"]})


def test_wait_for_replies_with_only_ephemeral_ids(ephemeral_server):
    ephemeral_server.script = lambda payload: fetched(
        {"e1": {"state": "ended", "outcome": "replied", "text": "hi"}},
    )

    result = _wait_reply.wait_for_replies({}, ephemeral_ids=frozenset({"e1"}), timeout=10.0, want_text=True)

    assert result == {"e1": {
        "outcome": REPLIED, "line_num": None, "is_final": True, "since_line_num": None,
        "waited_seconds": 0.0, "text": "hi",
    }}
    assert ephemeral_server.requests == [{"session_ids": ["e1"], "max_wait": 5.0, "want_text": True}]
    # Bounded by the time left plus the answer grace, not by the 10 s margin.
    assert ephemeral_server.timeouts == [10.0 + _wait_reply.EPHEMERAL_ANSWER_GRACE_SECONDS]


@pytest.mark.parametrize("entry, expected", [
    ({"state": "ended", "outcome": "ended", "text": ""}, {"outcome": ENDED, "is_final": None}),
    ({"state": "ended", "outcome": "ended", "text": "partial"}, {"outcome": ENDED, "is_final": None, "text": "partial"}),
    ({"state": "ended", "outcome": "provider_error", "text": "", "error": "quota"},
     {"outcome": PROVIDER_ERROR, "is_final": None, "error": "quota"}),
    ({"state": "unknown"}, {"outcome": ENDED, "is_final": None}),
])
def test_an_ephemeral_ending_has_the_reply_shape(ephemeral_server, entry, expected):
    ephemeral_server.script = lambda payload: fetched({"e1": entry})

    [block] = _wait_reply.wait_for_replies(
        {}, ephemeral_ids=frozenset({"e1"}), timeout=10.0, want_text=True,
    ).values()

    assert block == {"line_num": None, "since_line_num": None, "waited_seconds": 0.0, **expected}


def test_no_reply_text_drops_the_ephemeral_text(ephemeral_server):
    ephemeral_server.script = lambda payload: fetched({"e1": {"state": "ended", "outcome": "replied"}})

    block = _wait_reply.wait_for_reply("e1", timeout=10.0, want_text=False, ephemeral=True)

    assert block["outcome"] == REPLIED
    assert "text" not in block
    assert ephemeral_server.requests[0]["want_text"] is False


def test_ephemeral_only_wait_uses_the_slice(ephemeral_server):
    ephemeral_server.script = always_live

    block = _wait_reply.wait_for_reply("e1", timeout=12.0, want_text=True, ephemeral=True)

    assert block["outcome"] == TIMEOUT
    assert block["line_num"] is None
    assert [request["max_wait"] for request in ephemeral_server.requests] == [5.0, 5.0, 2.0]
    assert ephemeral_server.timeouts == [left + _wait_reply.EPHEMERAL_ANSWER_GRACE_SECONDS for left in (12.0, 7.0, 2.0)]


def test_mixed_wait_fetches_every_two_seconds(project, ephemeral_server):
    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value)
    ephemeral_server.script = always_live

    result = _wait_reply.wait_for_replies(
        {session.id: 0}, ephemeral_ids=frozenset({"e1"}), timeout=5.0, want_text=True,
    )

    assert {sid: block["outcome"] for sid, block in result.items()} == {session.id: TIMEOUT, "e1": TIMEOUT}
    assert [request["max_wait"] for request in ephemeral_server.requests] == [0, 0]
    assert all(request["session_ids"] == ["e1"] for request in ephemeral_server.requests)


@pytest.mark.parametrize("failure", ["failed", "rejected", "timeout", "backend_gone", "backend_restarted"])
def test_ephemeral_fetch_failure_mid_wait(ephemeral_server, monkeypatch, failure):
    from twicc.cli import _twicc_info
    from twicc.cli._drop_request.polling import PollOutcome

    gone = []
    restarted = type("Info", (), {"pid": TWICC_PID + 1})()
    monkeypatch.setattr(
        _twicc_info, "resolve_live_twicc",
        lambda: (restarted if failure == "backend_restarted" else None) if gone
        else type("Info", (), {"pid": TWICC_PID})(),
    )
    answers = [fetched({"e1": {"state": "live"}})]

    def script(payload):
        if answers:
            return answers.pop(0)
        if failure in ("backend_gone", "backend_restarted"):
            gone.append(True)
            return PollOutcome(None, None, True)
        return {
            "failed": PollOutcome("failed", {"status": "failed", "error": "Unknown payload kind"}, True),
            "rejected": PollOutcome("rejected", {"status": "rejected", "errors": []}, True),
            "timeout": PollOutcome(None, None, True),
        }[failure]

    ephemeral_server.script = script

    block = _wait_reply.wait_for_reply("e1", timeout=60.0, want_text=True, ephemeral=True)

    if failure in ("backend_gone", "backend_restarted"):
        assert block["outcome"] == BACKEND_GONE
        assert "error" not in block
    else:
        assert block["outcome"] == WAIT_FAILED
        assert block["error"] == "ephemeral:wait failed"
    assert len(ephemeral_server.requests) == 2


def test_every_fetch_cleans_up(ephemeral_server, monkeypatch):
    from twicc.cli._drop_request import transport
    from twicc.cli._drop_request.polling import PollOutcome

    answers = [fetched({"e1": {"state": "live"}}), fetched({"e1": {"state": "live"}}),
               PollOutcome("failed", {"status": "failed", "error": "boom"}, True)]
    ephemeral_server.script = lambda payload: answers.pop(0)

    _wait_reply.wait_for_reply("e1", timeout=60.0, want_text=True, ephemeral=True)

    assert len(ephemeral_server.requests) == ephemeral_server.cleanups == 3

    def broken_wait(submission, timeout_seconds):
        raise RuntimeError("transport broke")

    monkeypatch.setattr(transport, "wait", broken_wait)
    with pytest.raises(RuntimeError):
        _wait_reply.fetch_ephemeral_states(["e1"], max_wait=0, want_text=False)
    assert ephemeral_server.cleanups == 4


def test_sessions_wait_reply_first_with_an_ephemeral_id(project, ephemeral_server):
    """``--first`` stops on an ephemeral answer like on any other one."""
    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value)
    ephemeral_server.script = lambda payload: fetched({"e1": {"state": "ended", "outcome": "replied", "text": "a"}})

    result = _wait_reply.wait_for_replies(
        {session.id: 0}, ephemeral_ids=frozenset({"e1"}), timeout=30.0, want_text=True, first=True,
    )

    assert result["e1"]["outcome"] == REPLIED
    assert result["e1"]["line_num"] is None
    assert result[session.id]["outcome"] == "pending"
    assert len(ephemeral_server.requests) == 1


@pytest.mark.parametrize("entry", [{"state": "ended", "outcome": "ended"}, {"state": "unknown"}])
def test_an_ephemeral_ending_with_no_answer_does_not_stop_a_first_wait(project, ephemeral_server, on_tick, entry):
    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value)
    ephemeral_server.script = lambda payload: fetched({"e1": entry})
    # The fetch comes after 2 s of waiting (100 ticks); the answer of the transcript waiter after it.
    on_tick({150: lambda: assistant(session, 5, "here", "end_turn")})

    result = _wait_reply.wait_for_replies(
        {session.id: 0}, ephemeral_ids=frozenset({"e1"}), timeout=30.0, want_text=True, first=True,
    )

    assert result["e1"]["outcome"] == ENDED
    assert result[session.id]["outcome"] == REPLIED
    assert result[session.id]["text"] == "here"


@pytest.mark.parametrize("mixed", [False, True])
def test_an_unknown_answer_from_a_restarted_backend_is_backend_gone(project, ephemeral_server, monkeypatch, mixed):
    """A restarted backend has lost the kept results: its "unknown" is not an ending of the run."""
    from twicc.cli import _twicc_info

    restarted = []
    monkeypatch.setattr(
        _twicc_info, "resolve_live_twicc",
        lambda: type("Info", (), {"pid": TWICC_PID + (1 if restarted else 0)})(),
    )

    def script(payload):
        restarted.append(True)
        return fetched({"e1": {"state": "unknown"}})

    ephemeral_server.script = script
    cursors = {}
    if mixed:
        session = make_session(project)
        process(session, AgentState.ASSISTANT_TURN.value)
        cursors = {session.id: 0}

    result = _wait_reply.wait_for_replies(cursors, ephemeral_ids=frozenset({"e1"}), timeout=30.0, want_text=True)

    assert {block["outcome"] for block in result.values()} == {BACKEND_GONE}
    assert set(result) == {"e1", *cursors}


def test_an_unknown_answer_from_the_same_backend_is_ended(ephemeral_server):
    ephemeral_server.script = lambda payload: fetched({"e1": {"state": "unknown"}})

    block = _wait_reply.wait_for_reply("e1", timeout=30.0, want_text=True, ephemeral=True)

    assert block["outcome"] == ENDED


@pytest.mark.parametrize("first", [False, True])
def test_an_ended_lookup_concludes_at_once_in_a_mixed_wait(project, ephemeral_server, first):
    """The entry the lookup read is used: no request, and no wait for the 2-s mixed fetch."""
    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value)
    ephemeral_server.script = always_live

    result = _wait_reply.wait_for_replies(
        {session.id: 0}, ephemeral_ids=frozenset({"e1"}), timeout=0.5, want_text=True, first=first,
        ephemeral_states={"e1": {"state": "ended", "outcome": "replied", "text": "done"}},
    )

    assert result["e1"]["outcome"] == REPLIED
    assert result["e1"]["text"] == "done"
    assert result["e1"]["waited_seconds"] == 0.0
    assert ephemeral_server.requests == []
    # ``--first`` stops at once on it; without it the transcript waiter runs its budget.
    assert result[session.id]["outcome"] == ("pending" if first else TIMEOUT)


def test_a_live_lookup_entry_still_waits(ephemeral_server):
    answers = [fetched({"e1": {"state": "ended", "outcome": "replied", "text": "later"}})]
    ephemeral_server.script = lambda payload: answers.pop(0)

    block = _wait_reply.wait_for_reply(
        "e1", timeout=30.0, want_text=True, ephemeral=True, ephemeral_state={"state": "live"},
    )

    assert block["text"] == "later"
    assert len(ephemeral_server.requests) == 1


def test_more_than_100_ids_take_several_requests(ephemeral_server):
    ids = [f"e{index:03}" for index in range(250)]
    ephemeral_server.script = lambda payload: fetched({
        sid: {"state": "ended", "outcome": "ended"} for sid in payload["session_ids"]
    })

    states = _wait_reply.fetch_ephemeral_states(ids, max_wait=5.0, want_text=False)

    assert [len(request["session_ids"]) for request in ephemeral_server.requests] == [100, 100, 50]
    assert [request["max_wait"] for request in ephemeral_server.requests] == [5.0, 0, 0]
    assert sorted(states) == ids
    assert ephemeral_server.cleanups == 3


def test_the_wait_loop_chunks_its_fetches(ephemeral_server):
    ids = frozenset(f"e{index:03}" for index in range(150))
    ephemeral_server.script = always_live

    result = _wait_reply.wait_for_replies({}, ephemeral_ids=ids, timeout=5.0, want_text=True)

    assert {block["outcome"] for block in result.values()} == {TIMEOUT}
    assert [len(request["session_ids"]) for request in ephemeral_server.requests] == [100, 50]
    assert [request["max_wait"] for request in ephemeral_server.requests] == [5.0, 0]


def test_a_failed_chunk_fails_the_whole_read(ephemeral_server):
    from twicc.cli._drop_request.polling import PollOutcome

    answers = [fetched({}), PollOutcome("rejected", {"status": "rejected", "errors": []}, True)]
    ephemeral_server.script = lambda payload: answers.pop(0)

    assert _wait_reply.fetch_ephemeral_states([f"e{i}" for i in range(150)], max_wait=0, want_text=False) is None
    assert ephemeral_server.cleanups == 2


def test_the_transport_timeout_can_be_given(ephemeral_server):
    ephemeral_server.script = always_live

    _wait_reply.fetch_ephemeral_states(["e1"], max_wait=0, want_text=False, timeout_seconds=2.5)

    assert ephemeral_server.timeouts == [2.5]


def test_the_cli_ephemeral_read_does_not_load_the_request_service():
    """The request service pulls hundreds of backend modules (and needs Django set up).

    The CLI reads only the id limit, from a module of standard imports: a fresh
    interpreter, a fake transport, no Django setup.
    """
    import subprocess
    import sys
    from pathlib import Path

    code = """
import sys
from twicc.cli import _wait_reply
from twicc.cli._drop_request import transport
from twicc.cli._drop_request.polling import PollOutcome

class Submission:
    request_uuid = "r"
    def cleanup(self):
        pass

transport.submit = lambda payload, *, kind: Submission()
transport.wait = lambda submission, timeout_seconds: PollOutcome("fetched", {"results": {"e1": {"state": "live"}}}, True)
assert _wait_reply.fetch_ephemeral_states(["e1"], max_wait=0, want_text=False) == {"e1": {"state": "live"}}
print("twicc.core.services.ephemeral_wait" in sys.modules)
"""
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "False"


def test_the_read_timeout_is_shared_by_its_requests(ephemeral_server, fast_loop):
    """``timeout_seconds`` bounds the whole read: 150 ids, two requests, one budget."""
    def slow(payload):
        fast_loop.sleep(2.0)
        return fetched({sid: {"state": "ended", "outcome": "ended"} for sid in payload["session_ids"]})

    ephemeral_server.script = slow
    ids = [f"e{index:03}" for index in range(150)]

    states = _wait_reply.fetch_ephemeral_states(ids, max_wait=0, want_text=False, timeout_seconds=3.0)

    assert ephemeral_server.timeouts == [3.0, 1.0]
    assert sorted(states) == ids

    ephemeral_server.requests.clear()
    ephemeral_server.timeouts.clear()
    assert _wait_reply.fetch_ephemeral_states(ids, max_wait=0, want_text=False, timeout_seconds=2.0) is None
    # The first answer used the whole budget: the second request is not sent.
    assert len(ephemeral_server.requests) == 1


def stalled_backend(monkeypatch, fast_loop):
    """A backend that never answers: each request gives up at its own timeout, on the fake clock."""
    from twicc.cli._drop_request import transport
    from twicc.cli._drop_request.polling import PollOutcome

    timeouts = []

    def wait(submission, timeout_seconds):
        timeouts.append(timeout_seconds)
        fast_loop.sleep(timeout_seconds)
        return PollOutcome(None, None, True)

    monkeypatch.setattr(transport, "wait", wait)
    return timeouts


def test_a_stalled_backend_does_not_hold_an_ephemeral_wait_past_its_timeout(ephemeral_server, fast_loop, monkeypatch):
    timeouts = stalled_backend(monkeypatch, fast_loop)

    block = _wait_reply.wait_for_reply("e1", timeout=12.0, want_text=True, ephemeral=True)

    assert block["outcome"] == TIMEOUT
    assert timeouts == [12.0 + _wait_reply.EPHEMERAL_ANSWER_GRACE_SECONDS]
    assert fast_loop.monotonic() == 12.0 + _wait_reply.EPHEMERAL_ANSWER_GRACE_SECONDS


def test_a_stalled_backend_does_not_hold_a_mixed_wait_past_its_timeout(project, ephemeral_server, fast_loop,
                                                                        monkeypatch):
    session = make_session(project)
    process(session, AgentState.ASSISTANT_TURN.value)
    timeouts = stalled_backend(monkeypatch, fast_loop)

    result = _wait_reply.wait_for_replies(
        {session.id: 0}, ephemeral_ids=frozenset({"e1"}), timeout=3.0, want_text=True,
    )

    assert {sid: block["outcome"] for sid, block in result.items()} == {session.id: TIMEOUT, "e1": TIMEOUT}
    assert timeouts and all(timeout <= 3.0 + _wait_reply.EPHEMERAL_ANSWER_GRACE_SECONDS for timeout in timeouts)
    assert fast_loop.monotonic() <= 3.0 + _wait_reply.EPHEMERAL_ANSWER_GRACE_SECONDS + 2 * TICK_SECONDS
