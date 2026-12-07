"""``twicc sessions wait-reply`` — who is waited on, and from where.

The waiting itself is ``_wait_reply``'s, already covered from the singular and
from ``send-messages``. What is new here is everything around it:

- **the cursors.** A send hands each recipient's back; nothing is sent here, so
  each session starts after its last user message — above its own
  ``last_line`` while its compute is not current — or above the instant
  ``--since`` names, translated per session. One cursor shared across a batch
  would let a chatty session close a quiet one's wait.
- **the selection.** The listing's filters, with explicit ids unioned on top —
  and one refusal the listing does not make, since a bare call would poll every
  session TwiCC has indexed.
- **the reporting.** A named id that does not exist has to come back, or the
  caller cannot align the result with what they asked for.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import orjson
import pytest
import typer
from django.utils import timezone

from twicc.cli import sessions_wait_reply
from twicc.core.enums import ItemKind
from twicc.core.models import Project, Session, SessionType


@pytest.fixture
def project(db):
    return Project.objects.create(id="swr-project", directory="/tmp/swr")


@pytest.fixture
def other_project(db):
    return Project.objects.create(id="swr-other", directory="/tmp/swr-other")


def make_session(project, sid, *, last_line=10, **kwargs):
    return Session.objects.create(
        id=sid, project=project, provider="claude_code", file_path=f"{sid}.jsonl",
        type=SessionType.SESSION, created_at=timezone.now(), mtime=1000,
        last_line=last_line, user_message_count=1, **kwargs,
    )


def stamped(session, line_num, when):
    item = session.items.create(
        line_num=line_num, kind=ItemKind.ASSISTANT_MESSAGE,
        content=orjson.dumps({"type": "assistant", "message": {
            "role": "assistant", "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "hi"}]}}).decode(),
    )
    session.items.filter(pk=item.pk).update(timestamp=when)


@pytest.fixture
def loop(monkeypatch):
    """Record what reaches the shared loop, and answer without polling."""
    seen: dict = {}

    def fake(cursors, *, timeout, want_text, first, wait_background=False, ephemeral_ids=frozenset(),
             ephemeral_states=None):
        seen.update(cursors=dict(cursors), timeout=timeout,
                    want_text=want_text, first=first, wait_background=wait_background,
                    ephemeral_ids=ephemeral_ids, ephemeral_states=ephemeral_states)
        return {sid: {"outcome": "replied", "line_num": 9, "since_line_num": c}
                for sid, c in cursors.items()} | {
                sid: {"outcome": "replied", "line_num": None, "since_line_num": None}
                for sid in ephemeral_ids}

    monkeypatch.setattr("twicc.cli._wait_reply.wait_for_replies", fake)
    return seen


def run(capsysbinary, *ids, **kwargs):
    kwargs.setdefault("timeout", 5.0)
    sessions_wait_reply.main(list(ids), **kwargs)
    return orjson.loads(capsysbinary.readouterr().out)


# ---------------------------------------------------------------------------
# The refusal the listing does not make
# ---------------------------------------------------------------------------


def test_a_bare_call_is_refused(project, capsysbinary):
    """The listing with no filter shows a page; a wait with no filter would
    poll every session TwiCC has indexed and mean nothing by it."""
    make_session(project, "a")

    with pytest.raises(typer.Exit) as exc:
        sessions_wait_reply.main([], timeout=5.0)

    assert exc.value.exit_code == 1
    assert b"at least one session id or one filter" in capsysbinary.readouterr().err


def test_one_id_is_enough(project, capsysbinary, loop):
    make_session(project, "a")

    payload = run(capsysbinary, "a")

    assert set(payload["results"]) == {"a"}


def test_one_filter_is_enough(project, capsysbinary, loop):
    make_session(project, "a")

    payload = run(capsysbinary, project=project.id)

    assert set(payload["results"]) == {"a"}


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def test_explicit_ids_are_added_to_the_filter_not_replaced_by_it(
    project, other_project, capsysbinary, loop,
):
    """The rule the whole plural family follows. Replacing quietly turns a
    scoped call with one named id into a one-session wait."""
    make_session(project, "in-filter")
    make_session(other_project, "named")

    payload = run(capsysbinary, "named", project=project.id)

    assert set(payload["results"]) == {"named", "in-filter"}


def test_a_named_id_is_not_waited_on_twice(project, capsysbinary, loop):
    make_session(project, "a")

    run(capsysbinary, "a", "a", project=project.id)

    assert list(loop["cursors"]) == ["a"]


def test_a_named_id_that_does_not_exist_comes_back(project, capsysbinary, loop):
    """Dropped, the caller cannot line the result up with what they asked."""
    make_session(project, "a")

    payload = run(capsysbinary, "a", "ghost")

    assert payload["results"]["ghost"]["outcome"] == "unknown_session"
    assert "ghost" not in loop["cursors"]
    # And it counts: summarising before the unknown blocks are folded in would
    # report `all_replied` on a batch one of whose ids never ran.
    assert payload["summary"] == {
        "total": 2, "replied": 1, "awaiting_user_input": 0,
        "concluded": 1, "all_replied": False,
    }


def test_an_empty_selection_is_not_an_error(project, capsysbinary, loop):
    payload = run(capsysbinary, project="no-such-project")

    assert payload == {"summary": {
        "total": 0, "replied": 0, "awaiting_user_input": 0,
        "concluded": 0, "all_replied": False,
    }, "results": {}}


# ---------------------------------------------------------------------------
# The cursors
# ---------------------------------------------------------------------------


def test_sessions_whose_compute_is_not_current_start_above_their_own_last_line(project, capsysbinary, loop):
    """One cursor for the batch would let a chatty session close a quiet
    one's wait: line 40 is a different place in every transcript. The rows
    have no `compute_version`, so the compute-window fallback applies."""
    make_session(project, "a", last_line=40)
    make_session(project, "b", last_line=7)

    run(capsysbinary, "a", "b")

    assert loop["cursors"] == {"a": 40, "b": 7}


def test_an_instant_is_translated_per_session(project, capsysbinary, loop):
    """`--since` is what addresses a batch at all — the same moment lands on a
    different line in each transcript."""
    base = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)
    a = make_session(project, "a", last_line=40)
    b = make_session(project, "b", last_line=7)
    for offset in range(1, 4):
        stamped(a, offset, base + timedelta(minutes=offset))
    stamped(b, 1, base + timedelta(minutes=1))
    stamped(b, 2, base + timedelta(minutes=9))

    run(capsysbinary, "a", "b", since="2026-09-20T12:05:00+00:00")

    # `a`: every line is before the instant, so nothing is new — the cursor
    # sits at its last stamped line. `b`: line 2 is after it.
    assert loop["cursors"] == {"a": 3, "b": 1}


def test_the_instant_wins_over_the_last_line(project, capsysbinary, loop):
    a = make_session(project, "a", last_line=40)
    stamped(a, 1, datetime(2026, 9, 20, 12, 0, tzinfo=UTC))

    run(capsysbinary, "a", since="2026-01-01")

    assert loop["cursors"] == {"a": 0}


# ---------------------------------------------------------------------------
# What reaches the loop, and what comes back
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kwargs, key, expected", [
    ({"timeout": 12.0}, "timeout", 12.0),
    ({"timeout": 5.0, "first": True}, "first", True),
    ({"timeout": 5.0}, "first", False),
    ({"timeout": 5.0, "want_text": False}, "want_text", False),
    ({"timeout": 5.0}, "want_text", True),
    ({"timeout": 5.0, "wait_background": True}, "wait_background", True),
    ({"timeout": 5.0}, "wait_background", False),
])
def test_the_flags_reach_the_loop(project, capsysbinary, loop, kwargs, key, expected):
    """A flag that stops at the command is a flag that does nothing, and the
    loop's own tests cannot see it."""
    make_session(project, "a")

    sessions_wait_reply.main(["a"], **kwargs)
    capsysbinary.readouterr()

    assert loop[key] == expected


def test_the_summary_counts_answers_and_conclusions_apart(project, capsysbinary, monkeypatch):
    """A session that ended on a pending request concluded, but it did not
    answer — so `all_replied` is false while nothing is left to wait for."""
    make_session(project, "a")
    make_session(project, "b")
    monkeypatch.setattr(
        "twicc.cli._wait_reply.wait_for_replies",
        lambda cursors, **kw: {"a": {"outcome": "replied"},
                               "b": {"outcome": "awaiting_user_input"}},
    )

    payload = run(capsysbinary, "a", "b")

    assert payload["summary"] == {
        "total": 2, "replied": 1, "awaiting_user_input": 1,
        "concluded": 2, "all_replied": False,
    }


# ---------------------------------------------------------------------------
# Refusals, all before anything is read
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kwargs, message", [
    ({"timeout": 0}, "--wait-timeout must be > 0"),
    ({"timeout": 5.0, "since": "bogus"}, "--since"),
    ({"timeout": 5.0, "spawned_by": "x", "descendants": "y"}, "mutually exclusive"),
    ({"timeout": 5.0, "project": "p", "workspace": "w"}, "mutually exclusive"),
])
def test_a_bad_flag_is_named_before_the_selection_is_built(db, capsysbinary, kwargs, message):
    """No session exists here: a check that ran after the query would report
    an empty selection, or nothing at all, instead of the flag."""
    with pytest.raises(typer.Exit) as exc:
        sessions_wait_reply.main(["a"], **kwargs)

    assert exc.value.exit_code == 1
    assert message in capsysbinary.readouterr().err.decode()


# ---------------------------------------------------------------------------
# The command line and the MCP surface
# ---------------------------------------------------------------------------


def test_the_wait_is_published_as_a_read():
    """It polls and never writes, like its singular. `batch_read` only accepts
    reads, and a client uses `readOnlyHint` to decide whether to ask a human."""
    from twicc.mcp.tools import MCP_READ_ONLY_PATHS, iter_mcp_tools

    assert "sessions/wait-reply" in MCP_READ_ONLY_PATHS

    hints = {t.name: t.annotations.read_only_hint for t in iter_mcp_tools()}
    assert hints["sessions_wait_reply"] is True


def test_the_flags_travel_from_the_command_line(project, monkeypatch):
    """Calling `main()` directly leaves the Typer wiring untested, and an
    option that never arrives is a silent no-op."""
    from typer.testing import CliRunner

    from twicc.cli import app

    seen: dict = {}

    def probe(session_ids, **kwargs):
        seen.update(ids=list(session_ids), **kwargs)
        raise typer.Exit(0)

    monkeypatch.setattr("twicc.cli.sessions_wait_reply.main", probe)

    result = CliRunner().invoke(app, [
        "sessions", "wait-reply", "a", "b", "--since", "2026-09-20",
        "--wait-timeout", "7", "--wait-first", "--no-reply-text", "--wait-background",
        "--spawned-by", "s", "--annotation", "k=v", "--provider", "codex",
        "--state", "user_turn",
    ])

    assert result.exit_code == 0, result.output
    assert seen["ids"] == ["a", "b"]
    assert seen["since"] == "2026-09-20"
    assert seen["timeout"] == 7.0
    assert seen["first"] is True
    assert seen["want_text"] is False
    assert seen["wait_background"] is True
    assert seen["spawned_by"] == "s"
    assert seen["annotation"] == ["k=v"]
    assert seen["provider"] == "codex"
    assert seen["state"] == ["user_turn"]


@pytest.mark.parametrize("flag, key", [("--active", "active"), ("--only-hidden", "only_hidden")])
def test_the_two_visibility_flags_travel_too(project, monkeypatch, flag, key):
    """They cannot ride the probe above — `--active` is exclusive with the
    `--state` it passes — and both were wired at one place with nothing
    watching. Dropping either from the call left the whole suite green."""
    from typer.testing import CliRunner

    from twicc.cli import app

    seen: dict = {}

    def probe(session_ids, **kwargs):
        seen.update(kwargs)
        raise typer.Exit(0)

    monkeypatch.setattr("twicc.cli.sessions_wait_reply.main", probe)

    result = CliRunner().invoke(app, ["sessions", "wait-reply", "a", flag])

    assert result.exit_code == 0, result.output
    assert seen[key] is True


def test_the_defaults_are_the_documented_ones(project, monkeypatch):
    from typer.testing import CliRunner

    from twicc.cli import app

    seen: dict = {}

    def probe(session_ids, **kwargs):
        seen.update(ids=list(session_ids), **kwargs)
        raise typer.Exit(0)

    monkeypatch.setattr("twicc.cli.sessions_wait_reply.main", probe)

    result = CliRunner().invoke(app, ["sessions", "wait-reply", "a"])

    assert result.exit_code == 0, result.output
    assert seen["timeout"] == 300.0
    assert seen["first"] is False
    assert seen["want_text"] is True
    assert seen["since"] is None


# ---------------------------------------------------------------------------
# Every filter, twice over
# ---------------------------------------------------------------------------
#
# Each of these is load-bearing twice here, where it is once in `sessions
# stop`: a filter that never reaches the query selects too much, AND a filter
# missing from `has_filter` either refuses a legitimate call or is ignored
# beside a named id. Nine mutants used to survive this file.


FILTERS = [
    {"project": "swr-project"},
    {"provider": "codex"},
    {"state": ["user_turn"]},
    {"active": True},
    {"only_hidden": True},
    {"spawned_by": "root"},
    {"spawn_tree": "root"},
    {"descendants": "root"},
    {"siblings": "sib"},
    {"annotation": ["role=worker"]},
]


@pytest.mark.parametrize("kwargs", FILTERS, ids=lambda k: next(iter(k)))
def test_every_filter_lifts_the_refusal(project, capsysbinary, loop, kwargs):
    """One left out of `has_filter` refuses a call that names only it."""
    sessions_wait_reply.main([], timeout=5.0, **kwargs)

    capsysbinary.readouterr()  # a refusal would have raised instead


@pytest.mark.parametrize("kwargs", FILTERS, ids=lambda k: next(iter(k)))
def test_every_filter_reaches_the_query(project, other_project, capsysbinary, loop, kwargs):
    """Only `--project swr-project` selects our session; every other filter
    must select nothing here. One that never reaches the builder selects
    everything instead, which on a wait means polling the whole database."""
    make_session(project, "here")
    make_session(other_project, "elsewhere")

    payload = run(capsysbinary, **kwargs)

    # Only `--project swr-project` matches; both sessions are claude_code, so
    # `--provider codex` must select nothing — a dropped filter would select
    # both and be indistinguishable from a filter that matched everything.
    expected = {"here"} if kwargs.get("project") == "swr-project" else set()
    assert set(payload["results"]) == expected


def test_a_hidden_session_is_waited_on(project, capsysbinary, loop):
    """The promise the command is for: orchestration workers are hidden by
    convention, and a wait that skipped them would answer for nobody."""
    make_session(project, "worker", hidden=True)

    payload = run(capsysbinary, project=project.id)

    assert set(payload["results"]) == {"worker"}


def test_a_session_whose_transcript_is_not_indexed_yet_is_waited_on(project, capsysbinary, loop):
    """It started two seconds ago, which makes it the most likely to speak —
    and the listing's own predicate would spare exactly that one."""
    make_session(project, "fresh")
    Session.objects.filter(id="fresh").update(created_at=None, user_message_count=0)

    payload = run(capsysbinary, project=project.id)

    assert set(payload["results"]) == {"fresh"}


def test_an_archived_session_is_not_waited_on(project, capsysbinary, loop):
    """Archiving kills the agent, so it will never speak again."""
    make_session(project, "live")
    make_session(project, "gone", archived=True)

    payload = run(capsysbinary, project=project.id)

    assert set(payload["results"]) == {"live"}


def test_only_hidden_narrows_rather_than_reveals(project, capsysbinary, loop):
    make_session(project, "visible")
    make_session(project, "worker", hidden=True)

    payload = run(capsysbinary, project=project.id, only_hidden=True)

    assert set(payload["results"]) == {"worker"}


def test_a_project_directory_is_normalised_like_the_listing(project, capsysbinary, loop, tmp_path):
    """The help promises "id or directory path". Passing the path raw matches
    nothing — exit 0 on an empty batch, a false negative with no signal."""
    from typer.testing import CliRunner

    from twicc.cli import app
    from twicc.cli._drop_request.project import derive_project_id

    directory = str(tmp_path)
    pid = derive_project_id(directory)[0]
    Project.objects.filter(id="swr-project").update(id=pid, directory=directory)
    make_session(Project.objects.get(id=pid), "here")

    result = CliRunner().invoke(app, ["sessions", "wait-reply", "--project", directory])

    assert result.exit_code == 0, result.output
    assert set(orjson.loads(result.stdout)["results"]) == {"here"}


# ---------------------------------------------------------------------------
# The two refusals that are not about a missing filter
# ---------------------------------------------------------------------------


def test_state_dead_is_refused(project, capsysbinary):
    """`dead` is "no TwiCC process", so those sessions will never speak — and
    it is the one filter that would lift the bare-call refusal while selecting
    every session in the database."""
    make_session(project, "a")

    with pytest.raises(typer.Exit) as exc:
        sessions_wait_reply.main([], timeout=5.0, state=["dead"])

    assert exc.value.exit_code == 1
    assert b"never speak again" in capsysbinary.readouterr().err


def test_state_dead_is_refused_before_anything_is_read(project, capsysbinary):
    """Below the query it would still exit 1, with the builder's message about
    a workspace instead — and after having selected every session first."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    make_session(project, "a")

    with CaptureQueriesContext(connection) as queries, pytest.raises(typer.Exit):
        sessions_wait_reply.main([], timeout=5.0, state=["dead"], workspace="nope")

    assert b"never speak again" in capsysbinary.readouterr().err
    assert [q for q in queries.captured_queries if "core_session" in q["sql"]] == []


def test_active_and_state_are_mutually_exclusive(project, capsysbinary):
    """Named here rather than left to the builder, which raises its own later:
    the message has to name the two flags the caller passed."""
    with pytest.raises(typer.Exit) as exc:
        sessions_wait_reply.main([], timeout=5.0, active=True, state=["user_turn"])

    assert exc.value.exit_code == 1
    assert b"--active and --state are mutually exclusive" in capsysbinary.readouterr().err


# ---------------------------------------------------------------------------
# A broken wait must not take the batch with it
# ---------------------------------------------------------------------------


def test_the_batch_survives_a_broken_wait(project, capsysbinary, monkeypatch):
    """N sessions means N times the queries, so this is the command most
    exposed to a locked database over a long poll. Losing the payload would
    take the cursors with it; a re-run resumes, except for a session whose
    compute is not current — which is what this test's rows are, so the
    cursors it returns are the ones to resume from."""
    make_session(project, "a", last_line=40)
    make_session(project, "b", last_line=7)

    def boom(cursors, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr("twicc.cli._wait_reply.wait_for_replies", boom)

    payload = run(capsysbinary, "a", "b")

    assert set(payload["results"]) == {"a", "b"}
    assert payload["results"]["a"]["outcome"] == "wait_failed"
    assert payload["results"]["a"]["since_line_num"] == 40
    assert payload["results"]["b"]["since_line_num"] == 7


def test_a_ctrl_c_is_caught_too(project, capsysbinary, monkeypatch):
    """Why the guard reads `BaseException` and not `Exception`.

    Caught here rather than left to escape: an escaping ``KeyboardInterrupt``
    stops the whole pytest run, which is a red signal for the wrong reason and
    hides every test after it.
    """
    make_session(project, "a")

    def boom(cursors, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("twicc.cli._wait_reply.wait_for_replies", boom)

    try:
        payload = run(capsysbinary, "a")
    except KeyboardInterrupt:
        pytest.fail("the interrupt escaped: the batch and its cursors are lost")

    assert payload["results"]["a"]["outcome"] == "wait_failed"


def test_an_unknown_workspace_is_refused(project, capsysbinary, loop):
    """It exits 1 rather than selecting nothing, so it cannot ride the table
    above — and a silently empty batch would read as "nothing to wait for"."""
    with pytest.raises(typer.Exit) as exc:
        sessions_wait_reply.main([], timeout=5.0, workspace="no-such-workspace")

    assert exc.value.exit_code == 1


def test_a_known_workspace_reaches_the_query(project, other_project, capsysbinary, loop, monkeypatch):
    """The other half: `--workspace` must also lift the refusal and narrow."""
    make_session(project, "here")
    make_session(other_project, "elsewhere")
    monkeypatch.setattr(
        "twicc.workspaces.read_workspaces",
        lambda: {"workspaces": [{"id": "w1", "name": "W", "projectIds": [project.id]}]},
    )

    payload = run(capsysbinary, workspace="w1")

    assert set(payload["results"]) == {"here"}


def test_real_batch_wait_keeps_compressed_backlog_pending(project, provider_home, capsysbinary, monkeypatch):
    """The CLI shares the bounded backlog check and one deadline across sessions."""
    from types import SimpleNamespace
    import zstandard
    from twicc.cli import _twicc_info, _wait_reply

    compressed = make_session(project, 'compressed', last_line=0, last_offset=50_000)
    plain = make_session(project, 'plain', last_line=0, last_offset=0)
    root = provider_home.codex / 'sessions'
    root.mkdir(parents=True, exist_ok=True)
    (root / 'rollout-compressed.jsonl.zst').write_bytes(zstandard.ZstdCompressor().compress(b'x' * 100_000))
    (root / 'rollout-plain.jsonl').write_bytes(b'x')
    Session.objects.filter(pk=compressed.pk).update(provider='codex', file_path='rollout-compressed.jsonl.zst')
    Session.objects.filter(pk=plain.pk).update(provider='codex', file_path='rollout-plain.jsonl')
    now = [0.0]
    monkeypatch.setattr(_wait_reply, 'time', SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda duration: now.__setitem__(0, now[0] + duration),
    ))
    monkeypatch.setattr(_wait_reply, 'AGENT_FLUSH_SECONDS', 0)
    monkeypatch.setattr(_twicc_info, 'resolve_live_twicc', lambda: SimpleNamespace(pid=4242))
    payload = run(capsysbinary, compressed.id, plain.id, timeout=1)
    assert {sid: result['outcome'] for sid, result in payload['results'].items()} == {
        'compressed': 'timeout', 'plain': 'timeout',
    }


# ---------------------------------------------------------------------------
# Agent-created ephemeral runs (design 2026-12-06 projectless-ephemeral §4.4)
# ---------------------------------------------------------------------------


@pytest.fixture
def ephemeral_lookup(monkeypatch):
    """A live backend, and a recording ``fetch_ephemeral_states`` that answers ``lookup.states``."""
    lookup = type("Lookup", (), {})()
    lookup.calls = []
    lookup.states = {}

    def fetch(session_ids, *, max_wait, want_text, timeout_seconds=None):
        lookup.calls.append((list(session_ids), max_wait, want_text))
        return None if lookup.states is None else {
            sid: lookup.states.get(sid, {"state": "unknown"}) for sid in session_ids
        }

    monkeypatch.setattr("twicc.cli._twicc_info.resolve_live_twicc", lambda: type("I", (), {"pid": 1})())
    monkeypatch.setattr("twicc.cli._wait_reply.fetch_ephemeral_states", fetch)
    return lookup


def test_sessions_wait_reply_mixes_ephemeral_ids(project, capsysbinary, loop, ephemeral_lookup):
    make_session(project, "a")
    ephemeral_lookup.states = {"eph-live": {"state": "live"}, "eph-ended": {"state": "ended", "outcome": "ended"}}

    payload = run(capsysbinary, "a", "eph-live", "ghost", "eph-ended")

    assert ephemeral_lookup.calls == [(["eph-live", "ghost", "eph-ended"], 0, True)]
    assert list(loop["cursors"]) == ["a"]
    assert loop["ephemeral_ids"] == frozenset({"eph-live", "eph-ended"})
    # The entries just read reach the wait: the ended one concludes with no request.
    assert loop["ephemeral_states"] == {
        "eph-live": {"state": "live"}, "eph-ended": {"state": "ended", "outcome": "ended"},
    }
    assert {sid: block["outcome"] for sid, block in payload["results"].items()} == {
        "a": "replied", "eph-live": "replied", "ghost": "unknown_session", "eph-ended": "replied",
    }


def test_sessions_wait_reply_with_only_ephemeral_ids_waits(project, capsysbinary, loop, ephemeral_lookup):
    ephemeral_lookup.states = {"eph": {"state": "live"}}

    payload = run(capsysbinary, "eph")

    assert loop["cursors"] == {}
    assert loop["ephemeral_ids"] == frozenset({"eph"})
    assert payload["results"]["eph"]["outcome"] == "replied"


def test_a_failed_ephemeral_lookup_keeps_unknown_session(project, capsysbinary, loop, ephemeral_lookup):
    make_session(project, "a")
    ephemeral_lookup.states = None

    payload = run(capsysbinary, "a", "eph")

    assert payload["results"]["eph"] == {"outcome": "unknown_session", "session_id": "eph"}
    assert loop["ephemeral_ids"] == frozenset()


def test_known_ids_cost_no_ephemeral_lookup(project, capsysbinary, loop, ephemeral_lookup):
    make_session(project, "a")

    run(capsysbinary, "a")

    assert ephemeral_lookup.calls == []


def test_a_broken_wait_degrades_the_ephemeral_ids_too(project, capsysbinary, monkeypatch, ephemeral_lookup):
    make_session(project, "a")
    ephemeral_lookup.states = {"eph": {"state": "live"}}

    def boom(cursors, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr("twicc.cli._wait_reply.wait_for_replies", boom)

    payload = run(capsysbinary, "a", "eph")

    assert payload["results"]["eph"]["outcome"] == "wait_failed"
    assert payload["results"]["eph"]["since_line_num"] is None
    assert payload["results"]["a"]["outcome"] == "wait_failed"
