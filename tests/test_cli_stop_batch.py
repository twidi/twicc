"""The shared stop mechanism, behind ``sessions stop``.

It had **no** test of its own: `sessions stop`'s suite mocks the whole
function to test selection, so mutants survived the full suite until this
file existed.

What matters here is the contract every caller reads: one entry per input id,
in input order, with a status that says what actually happened.

Scope: the **pre-check** half — the half that decides whether a drop is
emitted at all — and, through the ``server`` fake transport, the submit/poll
half for a found session. An id with no session row is reported locally and
never submitted (``session stop`` and ``sessions stop`` alike).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.utils import timezone

from twicc.agent.states import AgentState
from twicc.cli import _stop_batch
from twicc.core.models import ProcessRun, Project, Session


TWICC_PID = 4242


@pytest.fixture
def server(monkeypatch):
    """A backend that knows no session but those of ``server.stopped``.

    Any other id is rejected with ``session_not_found``, as the backend does.
    ``server.submitted`` records every id sent.
    """
    from twicc.cli._drop_request.polling import PollOutcome

    server = SimpleNamespace(stopped=set(), submitted=[], cleanups=0)

    class _Submission:
        def __init__(self, session_id):
            self.session_id = session_id
            self.request_uuid = f"req-{session_id}"

        def poll(self):
            if self.session_id in server.stopped:
                return PollOutcome("stopped", {
                    "status": "stopped", "session_id": self.session_id, "provider": "claude_code",
                    "project_id": "batch-project",
                }, True)
            return PollOutcome("rejected", {"status": "rejected", "errors": [
                {"field": "session_id", "code": "session_not_found", "message": "Session not found"},
            ]}, True)

        def cleanup(self):
            server.cleanups += 1

    def submit(payload, *, kind):
        assert kind == "process:stop"
        server.submitted.append(payload["session_id"])
        return _Submission(payload["session_id"])

    monkeypatch.setattr("twicc.cli._drop_request.transport.submit", submit)
    return server


@pytest.fixture
def project(db):
    return Project.objects.create(id="batch-project", directory="/tmp/batch")


def make_session(project, sid, **kwargs):
    return Session.objects.create(
        id=sid, project=project, provider="claude_code", file_path=f"{sid}.jsonl",
        created_at="2026-09-18T10:00:00Z", user_message_count=1, **kwargs,
    )


def make_run(sid):
    return ProcessRun.objects.create(
        session_id=sid, provider="claude_code", twicc_pid=TWICC_PID,
        state=AgentState.ASSISTANT_TURN.value, started_at=timezone.now(),
        last_state_change_at=timezone.now(),
    )


def test_an_unknown_id_is_reported_not_dropped(project, db, server):
    """One entry per input id is the contract of the shared function:
    `sessions stop` re-keys it by id under `results`."""
    result = _stop_batch.stop_session_ids(
        ["ghost"], timeout=1, force=False, twicc_pid=TWICC_PID,
    )

    assert [e["session_id"] for e in result] == ["ghost"]
    assert result[0]["status"] == "skipped_unknown"
    assert result[0]["session_known"] is False
    assert result[0]["error"]


def test_a_subagent_is_refused_with_its_own_status(project, db):
    """The lookup codes are mapped to distinct statuses on purpose — collapsing
    them to `skipped_unknown` would tell a caller its id was a typo."""
    parent = make_session(project, "parent")
    Session.objects.create(
        id="sub", project=project, provider="claude_code", file_path="sub.jsonl",
        created_at="2026-09-18T10:00:00Z", user_message_count=1,
        type="subagent", parent_session=parent,
    )

    result = _stop_batch.stop_session_ids(
        ["sub"], timeout=1, force=False, twicc_pid=TWICC_PID,
    )

    assert result[0]["status"] == "skipped_subagent"


def test_the_output_follows_the_input_order(project, db, server):
    """`sessions stop` keys it under `results` in the same order, so a
    reordering breaks it."""
    result = _stop_batch.stop_session_ids(
        ["c", "a", "b"], timeout=1, force=False, twicc_pid=TWICC_PID,
    )

    assert [e["session_id"] for e in result] == ["c", "a", "b"]


def test_a_known_session_is_flagged_known_even_when_skipped(project, db, server):
    """`session_known` separates a typo from a session that genuinely cannot
    be stopped — the whole reason the field exists."""
    make_session(project, "stale", stale=True)

    # Only the session-known flag matters here; no transport response is needed.
    result = _stop_batch.stop_session_ids(
        ["stale", "ghost"], timeout=0, force=False, twicc_pid=TWICC_PID,
    )

    assert [e["session_known"] for e in result] == [True, False]


def test_a_live_row_alone_counts_as_known(project, db, server):
    """A brand-new session the JSONL watcher has not seen yet: no `Session`
    row, but TwiCC does have a trace of it."""
    make_run("brand-new")

    result = _stop_batch.stop_session_ids(
        ["brand-new"], timeout=1, force=False, twicc_pid=TWICC_PID,
    )

    assert result[0]["session_known"] is True
    assert result[0]["status"] == "skipped_unknown"


def test_a_row_from_another_instance_does_not_count_as_known(project, db, server):
    """Scoped to this TwiCC: a previous instance's row says nothing about what
    this one knows."""
    ProcessRun.objects.create(
        session_id="elsewhere", provider="claude_code", twicc_pid=TWICC_PID + 1,
        state=AgentState.ASSISTANT_TURN.value, started_at=timezone.now(),
        last_state_change_at=timezone.now(),
    )

    result = _stop_batch.stop_session_ids(
        ["elsewhere"], timeout=1, force=False, twicc_pid=TWICC_PID,
    )

    assert result[0]["session_known"] is False


def test_the_caller_is_skipped_before_any_submission(project, monkeypatch):
    """No drop is submitted for the caller; its entry says where to go instead."""
    make_session(project, "me")

    def no_submit(payload, *, kind):
        raise AssertionError(f"nothing may be submitted here, got {payload}")

    monkeypatch.setattr("twicc.cli._drop_request.transport.submit", no_submit)
    [entry] = _stop_batch.stop_session_ids(
        ["me"], timeout=1, force=False, twicc_pid=TWICC_PID, caller_id="me",
    )
    assert entry["status"] == "skipped_self"
    assert entry["request_uuid"] is None
    assert "`session self stop`" in entry["error"]
    assert entry["session_known"] is True


def test_a_found_session_is_submitted_once(project, server):
    make_session(project, "found")
    server.stopped.add("found")

    [entry] = _stop_batch.stop_session_ids(["found"], timeout=1, force=False, twicc_pid=TWICC_PID)

    assert entry["status"] == "stopped"
    assert server.submitted == ["found"]


def test_session_stop_on_a_found_session_submits_once(project, server, monkeypatch):
    """``session <id> stop`` (the single-session command) sends one ``process:stop`` for a known session."""
    from typer.testing import CliRunner

    from twicc.cli import app

    monkeypatch.setattr("twicc.cli._drop_request.transport.ensure_server_available", lambda: None)
    monkeypatch.setattr("twicc.cli._drop_request.transport.wait", lambda sub, timeout_seconds: sub.poll())
    make_session(project, "found")
    server.stopped.add("found")

    result = CliRunner().invoke(app, ["session", "found", "stop"])

    assert result.exit_code == 0, result.output
    assert server.submitted == ["found"]
    assert server.cleanups == 1


def test_sessions_stop_on_an_unknown_id_submits_nothing(project, server):
    """An id with no session row gets ``skipped_unknown`` locally: nothing is submitted for it."""
    make_session(project, "found")
    server.stopped.add("found")

    found, ghost = _stop_batch.stop_session_ids(["found", "ghost"], timeout=1, force=False, twicc_pid=TWICC_PID)

    assert found["status"] == "stopped"
    assert ghost == {
        "session_id": "ghost", "session_known": False, "status": "skipped_unknown", "request_uuid": None,
        "provider": None, "session_title": None, "project_id": None, "error": "Session 'ghost' not found",
    }
    assert server.submitted == ["found"]


def test_session_stop_on_an_unknown_id_submits_nothing(project, server, monkeypatch):
    """``session <id> stop`` reports the lookup error, exit 1, and submits nothing."""
    import orjson
    from typer.testing import CliRunner

    from twicc.cli import app

    monkeypatch.setattr("twicc.cli._drop_request.transport.ensure_server_available", lambda: None)
    monkeypatch.setattr("twicc.cli._drop_request.transport.wait", lambda sub, timeout_seconds: sub.poll())

    result = CliRunner().invoke(app, ["session", "ghost", "stop"])

    assert result.exit_code == 1, result.output
    assert orjson.loads(result.output) == {"status": "validation_error", "errors": [
        {"field": "SESSION_ID", "code": "session_not_found", "message": "Session 'ghost' not found"},
    ]}
    assert server.submitted == []
