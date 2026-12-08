"""``twicc session <ID> wait-reply`` — waiting on a session nobody just prodded
— or one you messaged yourself without ``--wait-reply`` (then pass ``--from-line``
the ``last_line`` the send returned).

Every other wait rides on a command that triggered the turn, so its cursor
falls out of the send. Here nothing was sent by this command: the caller names
the cursor, or it defaults to after the last user message. A named line is the
``line_num`` or ``since_line_num`` a previous wait handed back. That is the whole point — it is what makes a timed-out wait
resumable, and a batch of five that timed out needs five cursors, not one.

The race that killed ``process wait --transition`` does not apply. That
marker was read too late and then never moved again; a cursor is monotonic,
and a session that has simply gone idle is observable — with no answer past
the cursor, it reports ``ended`` rather than hanging to the deadline.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import orjson
import pytest
import typer
from django.utils import timezone

from twicc.agent.states import AgentState
from twicc.cli import session as cli_session
from twicc.core.models import ProcessRun, Project, Session, SessionType


TWICC_PID = 4242


@pytest.fixture(autouse=True)
def fast_loop(monkeypatch, monotonic_clock):
    from twicc.cli import _wait_reply

    monkeypatch.setattr(_wait_reply, "time", monotonic_clock)
    monkeypatch.setattr(_wait_reply, "POLL_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(_wait_reply, "AGENT_FLUSH_SECONDS", 0.02)
    monkeypatch.setattr(_wait_reply, "SESSION_ROW_GRACE_SECONDS", 0.02)


@pytest.fixture(autouse=True)
def live_twicc(monkeypatch):
    from twicc.cli import _twicc_info

    monkeypatch.setattr(
        _twicc_info, "resolve_live_twicc", lambda: type("I", (), {"pid": TWICC_PID})(),
    )


@pytest.fixture
def session(db):
    project = Project.objects.create(id="sw-project", directory="/tmp/sw")
    return Session.objects.create(
        id="sw-session", project=project, provider="claude_code",
        file_path="sw-session.jsonl", type=SessionType.SESSION,
        created_at=timezone.now(), mtime=1000, last_line=10, user_message_count=1,
    )


def running(session):
    now = timezone.now()
    return ProcessRun.objects.create(
        provider=session.provider, session_id=session.id, twicc_pid=TWICC_PID,
        started_at=now, state=AgentState.ASSISTANT_TURN.value,
        last_state_change_at=now, awaiting_user_input=False,
    )


def answer(session, line_num, text="done"):
    from twicc.core.enums import ItemKind

    return session.items.create(
        line_num=line_num, kind=ItemKind.ASSISTANT_MESSAGE,
        content=orjson.dumps({
            "type": "assistant",
            "message": {"role": "assistant", "stop_reason": "end_turn",
                        "content": [{"type": "text", "text": text}]},
        }).decode(),
    )


def run(capsysbinary, **kwargs):
    kwargs.setdefault("timeout", 2.0)
    with pytest.raises(typer.Exit) as exc:
        cli_session.wait_reply("sw-session", **kwargs)
    payload = orjson.loads(capsysbinary.readouterr().out)
    return payload, exc.value.exit_code


# ---------------------------------------------------------------------------
# The cursor
# ---------------------------------------------------------------------------


def test_an_explicit_cursor_finds_an_answer_already_there(session, capsysbinary):
    """What resuming a timed-out wait means: the answer may have landed while
    nobody was looking, and it must not be lost for being early."""
    running(session)
    answer(session, 5, "already said")

    payload, code = run(capsysbinary, from_line=0)

    assert payload["reply"]["outcome"] == "replied"
    assert payload["reply"]["line_num"] == 5
    assert payload["reply"]["text"] == "already said"
    assert code == 0


def test_a_session_whose_compute_is_not_current_starts_at_its_last_line(session, capsysbinary):
    """The fixture row has no `compute_version`, so the compute-window fallback
    applies: the cursor is the current last line, and the answer below it
    belongs to a turn the caller is not waiting for."""
    running(session)
    answer(session, 5, "old news")  # below last_line=10

    # The answer is in the DB before the wait starts, so the first poll
    # already decides; a longer budget only re-reads the same rows.
    payload, code = run(capsysbinary, timeout=0.05)

    assert payload["reply"]["since_line_num"] == 10
    assert payload["reply"]["outcome"] != "replied"


def test_a_line_at_the_cursor_does_not_count(session, capsysbinary):
    """Strictly past, not at: the cursor is the last line already seen."""
    running(session)
    answer(session, 7, "seen before")

    # Decided by the first poll: the line is there before the wait starts.
    payload, _ = run(capsysbinary, from_line=7, timeout=0.05)

    assert payload["reply"]["outcome"] != "replied"


def test_an_idle_session_ends_instead_of_hanging(session, capsysbinary):
    """The defect that opened this whole work, in its new setting.

    ``--transition`` read a marker too late and then waited for a change that
    could never come. Here the session is simply idle, which is observable:
    the wait concludes rather than burning its budget.
    """
    payload, code = run(capsysbinary, timeout=30.0)

    assert payload["reply"]["outcome"] == "ended"
    assert code == 5


# ---------------------------------------------------------------------------
# Exit codes — this command exists to be chained on
# ---------------------------------------------------------------------------


def test_a_block_can_end_the_wait_and_exits_zero(session, capsysbinary):
    """An ending the caller wanted, not a failure: nobody but a human can
    clear a pending request, so waiting on is waiting for nothing."""
    now = timezone.now()
    ProcessRun.objects.create(
        provider=session.provider, session_id=session.id, twicc_pid=TWICC_PID,
        started_at=now, state=AgentState.ASSISTANT_TURN.value,
        last_state_change_at=now, awaiting_user_input=True,
    )

    payload, code = run(capsysbinary)

    assert payload["reply"]["outcome"] == "awaiting_user_input"
    assert code == 0


def test_a_timeout_exits_five(session, capsysbinary):
    """And the budget it ran on is the one that was asked for.

    Asserting the outcome alone lets any budget through: `timeout` and exit 5
    are true whether the wait lasted the 1 s requested or five seconds. A
    mutant halving it, or pinning it to a constant, kept the suite green —
    the same gap the batch wait closed one commit earlier and this file
    reopened.
    """
    from twicc.cli import _wait_reply

    running(session)

    started = _wait_reply.time.monotonic()
    payload, code = run(capsysbinary, timeout=1.0)
    elapsed = _wait_reply.time.monotonic() - started

    assert payload["reply"]["outcome"] == "timeout"
    assert code == 5
    # Both bounds, and both tight. An upper one alone misses a budget that
    # was shrunk; 2.5x of headroom missed one that was doubled.
    assert 0.8 <= elapsed < 1.6


def test_a_vanished_backend_exits_two(session, capsysbinary, monkeypatch):
    """The family's code for "the server is not there", not a wait outcome."""
    monkeypatch.setattr("twicc.cli._twicc_info.resolve_live_twicc", lambda: None)

    payload, code = run(capsysbinary)

    assert payload["reply"]["outcome"] == "backend_gone"
    assert code == 2


def test_a_broken_wait_exits_one(session, capsysbinary, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr("twicc.cli._wait_reply.wait_for_reply", boom)

    payload, code = run(capsysbinary)

    assert payload["reply"]["outcome"] == "wait_failed"
    assert code == 1


def test_the_text_can_be_dropped(session, capsysbinary):
    running(session)
    answer(session, 20, "a very long answer")

    payload, _ = run(capsysbinary, want_text=False)

    assert "text" not in payload["reply"]
    assert payload["reply"]["line_num"] == 20


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kwargs, message", [
    ({"timeout": 0}, "--wait-timeout must be > 0"),
    ({"timeout": 1.0, "from_line": -1}, "--from-line must be >= 0"),
])
def test_bad_arguments_are_refused(session, capsysbinary, kwargs, message):
    with pytest.raises(typer.Exit) as exc:
        cli_session.wait_reply("sw-session", **kwargs)

    assert exc.value.exit_code == 1
    assert message in capsysbinary.readouterr().err.decode()


def test_session_wait_reply_on_an_unknown_id_submits_nothing(db, capsysbinary, monkeypatch):
    """An id with no session fails locally, with a live backend too: nothing is submitted."""
    from types import SimpleNamespace

    from twicc.cli._drop_request.polling import PollOutcome

    submitted = []

    def submit(payload, *, kind):
        submitted.append(kind)
        return SimpleNamespace(request_uuid="req", cleanup=lambda: None)

    # A backend that knows no such id: only the ``submitted`` check can tell a request was sent.
    monkeypatch.setattr("twicc.cli._drop_request.transport.submit", submit)
    monkeypatch.setattr("twicc.cli._drop_request.transport.wait", lambda sub, timeout_seconds: PollOutcome(
        "rejected", {"status": "rejected", "errors": [{"field": "session_id", "code": "session_not_found"}]}, True,
    ))

    with pytest.raises(typer.Exit) as exc:
        cli_session.wait_reply("nope", timeout=1.0)

    assert exc.value.exit_code == 1
    captured = capsysbinary.readouterr()
    assert captured.err.decode() == "Error: session 'nope' not found.\n"
    assert captured.out == b""
    assert submitted == []


def test_an_invalid_cursor_combination_is_refused_for_any_id(db, capsysbinary, monkeypatch):
    """The cursor check runs first: an unknown id gets the same refusal, and nothing is sent."""
    submitted = []
    monkeypatch.setattr("twicc.cli._drop_request.transport.submit",
                        lambda payload, *, kind: submitted.append(kind))

    with pytest.raises(typer.Exit) as exc:
        cli_session.wait_reply("no-such-session", timeout=1.0, after_turn_id="x")

    assert exc.value.exit_code == 1
    assert "--after-turn-id requires --from-line" in capsysbinary.readouterr().err.decode()
    assert submitted == []


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------


def test_the_flags_travel_from_the_command_line(session, monkeypatch):
    """Calling ``wait_reply()`` directly leaves the Typer wiring untested, and
    an option that never arrives is a silent no-op."""
    from typer.testing import CliRunner

    from twicc.cli import app

    seen: dict = {}

    def probe(session_id, *, from_line, since, timeout, want_text, wait_background):
        # ``session_id`` too: ``ctx.obj`` is the only wiring that carries the
        # positional id down from the group callback, and the direct-call
        # tests bypass the wrapper entirely. Recorded but unasserted, a
        # hardcoded id would wait on the wrong session with the suite green.
        seen.update(session_id=session_id, from_line=from_line, since=since,
                    timeout=timeout, want_text=want_text,
                    wait_background=wait_background)
        raise typer.Exit(0)

    monkeypatch.setattr("twicc.cli.session.wait_reply", probe)

    result = CliRunner().invoke(app, [
        "session", "sw-session", "wait-reply",
        "--from-line", "42", "--wait-timeout", "7", "--no-reply-text", "--wait-background",
    ])

    assert result.exit_code == 0, result.output
    assert seen == {"session_id": "sw-session", "from_line": 42, "since": None,
                    "timeout": 7.0, "want_text": False, "wait_background": True}


def test_the_former_from_flag_still_names_the_cursor(session, monkeypatch):
    from typer.testing import CliRunner

    from twicc.cli import app

    seen = {}

    def probe(session_id, *, from_line, since, timeout, want_text, wait_background):
        seen["from_line"] = from_line
        raise typer.Exit(0)

    monkeypatch.setattr("twicc.cli.session.wait_reply", probe)

    legacy = CliRunner().invoke(app, ["session", "sw-session", "wait-reply", "--from", "42"])
    assert legacy.exit_code == 0, legacy.output
    assert seen["from_line"] == 42

    both = CliRunner().invoke(app, [
        "session", "sw-session", "wait-reply", "--from", "42", "--from-line", "42",
    ])
    assert both.exit_code == 1


def test_the_former_from_flag_is_hidden_from_help_and_the_schema():
    from typer.testing import CliRunner

    from twicc.cli import app
    from twicc.mcp.tools import tools_by_name

    help_text = CliRunner().invoke(app, ["session", "x", "wait-reply", "--help"]).output
    assert "--from-line" in help_text
    assert "--from " not in help_text and "--from\n" not in help_text
    props = tools_by_name()["session_wait_reply"].json_schema["properties"]
    assert "from_line" in props and "from_legacy" not in props


def test_the_defaults_are_the_documented_ones(session, monkeypatch):
    from typer.testing import CliRunner

    from twicc.cli import app

    seen: dict = {}

    def probe(session_id, *, from_line, since, timeout, want_text, wait_background):
        # ``session_id`` too: ``ctx.obj`` is the only wiring that carries the
        # positional id down from the group callback, and the direct-call
        # tests bypass the wrapper entirely. Recorded but unasserted, a
        # hardcoded id would wait on the wrong session with the suite green.
        seen.update(session_id=session_id, from_line=from_line, since=since,
                    timeout=timeout, want_text=want_text,
                    wait_background=wait_background)
        raise typer.Exit(0)

    monkeypatch.setattr("twicc.cli.session.wait_reply", probe)

    result = CliRunner().invoke(app, ["session", "sw-session", "wait-reply"])

    assert result.exit_code == 0, result.output
    assert seen == {"session_id": "sw-session", "from_line": None, "since": None,
                    "timeout": 300.0, "want_text": True, "wait_background": False}


def test_the_payload_names_the_session_it_waited_on(session, capsysbinary):
    """A caller batching several of these calls has only the payload to tell
    the answers apart — the request order is not something a result carries.
    """
    running(session)

    payload, _ = run(capsysbinary, timeout=0.05)

    assert payload["session_id"] == "sw-session"


def test_the_wait_is_published_as_a_read():
    """It polls and never writes, like its two siblings.

    Two things hang on the classification: `readOnlyHint`, which a client uses
    to decide whether to ask a human, and `batch_read`, which accepts reads
    only — and `batch_read` is how a caller waits on several sessions at once,
    since the plural command is deliberately not built.
    """
    from twicc.mcp.tools import MCP_READ_ONLY_PATHS, iter_mcp_tools

    assert "session/wait-reply" in MCP_READ_ONLY_PATHS

    hints = {t.name: t.annotations.read_only_hint for t in iter_mcp_tools()}
    assert hints["session_wait_reply"] is True
    assert hints["session_stop"] is False


def test_the_cli_help_carries_the_contract():
    """The subcommand's docstring is the help a script author reads.

    A one-line `help=` on the decorator silently replaces it, which is how
    the exit codes went missing the first time. Nothing caught that, so the
    fix could have been undone by the next person shortening the help.
    """
    from twicc.mcp.tools import _click_leaf

    description = _click_leaf("session/wait-reply").help

    # The exit codes are the answer over MCP, where a non-zero code is
    # business data rather than a failure.
    assert "Exit 0" in description

    # The resume rule, asserted as a *pairing* rather than as three words.
    # Checking that `provider_error` and `since_line_num` merely appear let a
    # mutant through that inverted the rule while keeping both — which is the
    # exact defect this test was added to guard.
    assert "`replied`, and `provider_error`" in description
    assert "resumes from its `line_num`" in description
    assert "resumes from its `since_line_num`" in description

    # The two spellings of the cursor, and that they are one cursor. A
    # description naming only `--from-line` sends an agent holding a timestamp to
    # invent a line number.
    assert "--since is\nthe same cursor as an instant" in description
    assert "mutually exclusive" in description

    # And the vocabulary a caller has to branch on. The `pending` *outcome* is
    # batch-only and must stay out: it cannot happen here. The word itself now
    # appears on its own — a pending request is one of the two endings.
    for outcome in ("replied", "ended", "timeout", "provider_error",
                    "backend_gone", "wait_failed", "awaiting_user_input"):
        assert f"`{outcome}`" in description, outcome
    assert "`pending`" not in description


def test_the_mcp_description_carries_the_contract():
    """The MCP tool has its own short description (the CLI help exceeds the
    client cap), so the same contract is asserted on it: exit codes, the
    resume rule as a pairing, the two cursors, and every outcome.
    """
    from twicc.mcp.tools import iter_mcp_tools

    description = next(
        t.description for t in iter_mcp_tools() if t.name == "session_wait_reply"
    )

    assert "Exit 0" in description
    assert 'confirmed logical completion' in description
    assert 'one second without root activity, pending delivery, or assistant holds' in description
    assert 'pending request takes priority over intermediate text' in description
    assert 'wait_token selects an accepted input' in description
    assert 'stored admission cursor' in description
    assert 'line_num after replied/provider_error or an ignored background answer' in description
    assert 'otherwise since_line_num' in description
    # The resume after a concluded logical turn, as a pairing too: the turn id
    # goes with its resume line, not with the answer's line_num.
    assert 'after_turn_id=reply.logical_turn_id, from_line=reply.resume_from_line' in description
    assert 'reply.request_id' in description
    assert "from_line" in description and "since" in description
    assert "mutually exclusive" in description
    for outcome in ("replied", "ended", "timeout", "provider_error",
                    "backend_gone", "wait_failed", "awaiting_user_input"):
        assert outcome in description, outcome
    assert "`pending`" not in description


def test_a_provider_error_consumes_a_line_like_an_answer_does(session, capsysbinary):
    """Why the resume rule singles it out.

    `provider_error` points at the line the provider wrote, exactly as
    `replied` points at the answer. Resuming from `since_line_num` — the rule
    for every *other* ending — hands back the same error forever, and an agent
    following the documented rule would never get past a quota limit.

    Prose cannot be tested; this is the behaviour the prose describes.
    """
    from twicc.core.enums import ItemKind

    running(session)
    session.items.create(
        line_num=15, kind=ItemKind.API_ERROR,
        content=orjson.dumps({
            "type": "system", "subtype": "api_error", "isApiErrorMessage": True,
            "result": "You've hit your usage limit.",
        }).decode(),
    )

    first, _ = run(capsysbinary, from_line=0)
    assert first["reply"]["outcome"] == "provider_error"
    assert first["reply"]["line_num"] == 15

    # The rule for the other endings, applied here: the same error comes back.
    again, _ = run(capsysbinary, from_line=first["reply"]["since_line_num"])
    assert again["reply"]["line_num"] == 15

    # The rule this ending actually needs.
    past, _ = run(capsysbinary, from_line=first["reply"]["line_num"], timeout=0.05)
    assert past["reply"]["outcome"] != "provider_error"


# ---------------------------------------------------------------------------
# What ends the wait
# ---------------------------------------------------------------------------


def test_an_answer_ends_the_wait(session, capsysbinary):
    """One of the two endings; the other is a pending request."""
    running(session)
    answer(session, 20, "here")

    payload, code = run(capsysbinary, from_line=0)

    assert payload["reply"]["outcome"] == "replied"
    assert code == 0


def test_an_answer_wins_a_tie_against_a_block(session, capsysbinary):
    """Both endings at once, and the answer wins: the transcript is scanned
    before the agent's state is read."""
    now = timezone.now()
    ProcessRun.objects.create(
        provider=session.provider, session_id=session.id, twicc_pid=TWICC_PID,
        started_at=now, state=AgentState.ASSISTANT_TURN.value,
        last_state_change_at=now, awaiting_user_input=True,
    )
    answer(session, 20, "answered then asked")

    payload, code = run(capsysbinary, from_line=0)

    assert payload["reply"]["outcome"] == "replied"
    assert code == 0


def test_a_block_never_waits_out_the_budget(session, capsysbinary):
    """The half that used to need a flag, and is now the only behaviour.

    A pending request is not a slow turn: no line will ever arrive until a
    human clears it, so riding the deadline out would burn the whole budget to
    learn what the first poll already knew.
    """
    now = timezone.now()
    ProcessRun.objects.create(
        provider=session.provider, session_id=session.id, twicc_pid=TWICC_PID,
        started_at=now, state=AgentState.ASSISTANT_TURN.value,
        last_state_change_at=now, awaiting_user_input=True,
    )

    payload, code = run(capsysbinary, timeout=30.0)

    assert payload["reply"]["outcome"] == "awaiting_user_input"
    assert payload["reply"]["waited_seconds"] < 5.0
    assert code == 0


def test_the_sub_command_answers_to_its_name(session, monkeypatch):
    """`wait-reply`, not `wait`: the rename has to reach the command line.

    A group still registering the old name would leave every documented
    invocation exiting 2, and calling the function directly never notices.
    The old name is gone outright — there is no compatibility to keep, the
    flags it took never shipped anywhere.
    """
    from typer.testing import CliRunner

    from twicc.cli import app

    monkeypatch.setattr("twicc.cli.session.wait_reply", lambda *a, **k: None)

    assert CliRunner().invoke(app, ["session", "sw-session", "wait-reply"]).exit_code == 0
    assert CliRunner().invoke(app, ["session", "sw-session", "wait"]).exit_code != 0


@pytest.mark.parametrize("kwargs, message", [
    ({"timeout": 0}, "--wait-timeout must be > 0"),
    ({"timeout": 1.0, "from_line": -1}, "--from-line must be >= 0"),
    ({"timeout": 1.0, "since": "bogus"}, "--since"),
    ({"timeout": 1.0, "from_line": 2, "since": "2026-09-19"}, "--from-line and --since"),
])
def test_a_bad_flag_is_named_before_the_session_is_looked_up(db, capsysbinary, kwargs, message):
    """Every check runs before the lookup, and the session here does not exist.

    Reordering them behind it makes a typo report "session not found", which
    sends the caller looking for the wrong problem. Nothing pinned the order,
    so a refactor moved it without noticing.
    """
    with pytest.raises(typer.Exit) as exc:
        cli_session.wait_reply("no-such-session", **kwargs)

    assert exc.value.exit_code == 1
    assert message in capsysbinary.readouterr().err.decode()


# ---------------------------------------------------------------------------
# `--since` — the same cursor, named as an instant
# ---------------------------------------------------------------------------


def stamped(session, line_num, when, text="tick"):
    """One item carrying a timestamp, which is all `--since` reads."""
    item = answer(session, line_num, text)
    session.items.filter(pk=item.pk).update(timestamp=when)
    return item


def at(session, since):
    return cli_session._cursor_at(session, cli_session._parse_instant(since))


@pytest.fixture
def timeline(session):
    """Lines 1..5, one minute apart, starting at 12:00 UTC.

    Plus another session holding a line at every one of those instants, offset
    by half a minute: a cursor is a line number, which means nothing outside
    the session it was read from, and a query that forgot to scope would still
    look right on a fixture with one session in it.
    """
    base = datetime(2026, 9, 19, 12, 0, tzinfo=UTC)
    decoy = Session.objects.create(
        id="sw-decoy", project=session.project, provider="claude_code",
        file_path="sw-decoy.jsonl", type=SessionType.SESSION,
        created_at=timezone.now(), mtime=1000, last_line=5, user_message_count=1,
    )
    for offset in range(5):
        stamped(session, offset + 1, base + timedelta(minutes=offset))
        stamped(decoy, offset + 1, base + timedelta(minutes=offset, seconds=30))
    return base


@pytest.mark.parametrize("since,expected", [
    # At the instant of line 3: the first line stamped strictly after it is
    # line 4, so the cursor is 3 and line 4 is the next thing said.
    ("2026-09-19T12:02:00+00:00", 3),
    # A microsecond earlier: line 3 is now strictly after, and is returned.
    ("2026-09-19T12:01:59.999999+00:00", 2),
    # No offset is UTC, not the server's zone — same answer as the first.
    ("2026-09-19 12:02:00", 3),
    # A bare date is its midnight, which is before every line here.
    ("2026-09-19", 0),
    # Whitespace from a shell or a JSON payload, stripped rather than refused.
    ("  2026-09-19T12:02:00+00:00  ", 3),
    # Older than the session: the wait starts above the first stamped line,
    # rather than refusing. Every line here carries one.
    ("2020-01-01T00:00:00+00:00", 0),
    # Past the last line: nothing before it is new.
    ("2026-09-19T23:00:00+00:00", 5),
])
def test_an_instant_becomes_the_line_below_the_first_one_after_it(session, timeline, since, expected):
    assert at(session, since) == expected


def test_the_cursor_it_computes_is_the_cursor_the_wait_uses(session, timeline, capsysbinary):
    """The translation is not a separate feature: `--since` and the matching
    `--from-line` must select the same line, or the two spellings drift apart."""
    running(session)

    payload, code = run(capsysbinary, since="2026-09-19T12:01:00+00:00")

    assert payload["reply"]["since_line_num"] == 2
    assert payload["reply"]["line_num"] == 3  # the first line strictly after
    assert code == 0


def test_a_transcript_without_timestamps_is_new_from_the_top(session):
    """No line carries one, so the instant cannot be placed at all.

    Not the same rule as the test below: there, an untimed line among stamped
    ones is simply not a boundary. Here there is nothing to place the instant
    against, and the whole transcript is new rather than none of it.
    """
    answer(session, 1)
    answer(session, 2)

    assert at(session, "2026-09-19T12:00:00+00:00") == 0


def test_a_line_without_a_timestamp_is_not_a_boundary(session):
    """The mixed case, which the all-null one does not cover.

    Counting an untimed line as "after" would stop the search at line 3 and
    put the cursor at 2 — for *every* instant, since line 3 is after all of
    them. It is not a boundary in either direction; only a stamped line is.
    """
    base = datetime(2026, 9, 19, 12, 0, tzinfo=UTC)
    stamped(session, 1, base)
    stamped(session, 2, base + timedelta(minutes=1))
    answer(session, 3)  # no timestamp
    stamped(session, 4, base + timedelta(minutes=3))

    assert at(session, "2026-09-19T12:03:00+00:00") == 4  # nothing after it
    assert at(session, "2026-09-19T12:00:30+00:00") == 1  # line 2 is the first after


def test_an_untimed_line_near_the_top_does_not_pin_the_cursor(session):
    """The regression this formula was rewritten twice to avoid.

    Claude Code writes untimed `system` lines early and often: line 14 of the
    session this was written in, line 1 of 220 others in the same database.
    Treating one as "after" made every instant resolve just below it, so
    `--since <a minute ago>` on a 6 000-line session answered with a message
    from three days earlier — a wrong answer where the bug it replaced only
    gave a missing one.
    """
    base = datetime(2026, 9, 19, 12, 0, tzinfo=UTC)
    answer(session, 1)  # no timestamp, first line
    for offset in range(2, 7):
        stamped(session, offset, base + timedelta(minutes=offset))

    assert at(session, "2026-09-19T12:04:30+00:00") == 4
    # And the sentence the documents make about it: an instant older than the
    # session starts above the first *stamped* line, which is 1 and not 0.
    assert at(session, "2020-01-01T00:00:00+00:00") == 1


def test_a_timestamp_that_goes_backwards_never_hides_a_line(session):
    """Timestamps are not monotonic — 121 249 adjacent inversions in this
    machine's own database.

    Line 2 was written after the instant and line 3 before it. Taking the
    last line at or before the instant lands on 3, and line 2 is never
    returned to anyone. The cursor can only ever sit too low.
    """
    base = datetime(2026, 9, 19, 12, 0, tzinfo=UTC)
    stamped(session, 1, base)
    stamped(session, 2, base + timedelta(minutes=9))
    stamped(session, 3, base + timedelta(minutes=2))

    assert at(session, "2026-09-19T12:05:00+00:00") == 1


def test_an_empty_transcript_starts_above_the_first_line(session):
    assert at(session, "2026-09-19T12:00:00+00:00") == 0


def test_the_two_cursors_are_mutually_exclusive(session, capsysbinary):
    with pytest.raises(typer.Exit) as exc:
        cli_session.wait_reply("sw-session", from_line=2, since="2026-09-19", timeout=2.0)

    assert exc.value.exit_code == 1
    assert b"--from-line and --since" in capsysbinary.readouterr().err


@pytest.mark.parametrize("since", [
    "bogus", "yesterday", "", "   ", "2026-09",
    # Not a date at all, and a date that cannot exist: both come back as
    # "no match".
    "2026-13-01", "2026-02-30",
    # Well formed enough to be parsed, then impossible. These *raise* out of
    # the parser instead of coming back empty, and to a caller they read
    # exactly like the typos above.
    "2026-09-19T25:00:00Z", "2026-09-19T12:60:00Z",
])
def test_an_unparseable_instant_is_refused_by_name(session, capsysbinary, since):
    with pytest.raises(typer.Exit) as exc:
        cli_session.wait_reply("sw-session", since=since, timeout=2.0)

    assert exc.value.exit_code == 1
    assert b"--since" in capsysbinary.readouterr().err


def test_the_instant_travels_from_the_command_line(session, monkeypatch):
    from typer.testing import CliRunner

    from twicc.cli import app

    seen: dict = {}

    def probe(session_id, *, from_line, since, timeout, want_text, wait_background):
        seen.update(session_id=session_id, from_line=from_line, since=since)
        raise typer.Exit(0)

    monkeypatch.setattr("twicc.cli.session.wait_reply", probe)

    result = CliRunner().invoke(app, ["session", "sw-session", "wait-reply", "--since", "2026-09-19"])

    assert result.exit_code == 0, result.output
    assert seen == {"session_id": "sw-session", "from_line": None, "since": "2026-09-19"}
