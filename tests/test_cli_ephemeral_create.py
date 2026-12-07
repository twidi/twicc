"""CLI and MCP surfaces of agent-created ephemeral runs.

``create-session --ephemeral`` refuses the options that have no meaning for a
run with no session row, applies the ``--hidden`` interaction rule, sends no
spawner, keeps the caller's folder, and refuses an unregistered directory.
``session <id> wait-reply`` and ``session <id> stop`` reach a run that has no
session row through the ``ephemeral:wait`` and ``process:stop`` requests, and
only when the local lookup finds no session: the normal path costs nothing.
Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.4.
The transport is faked (no backend); the commands and the rows are real.
"""

from __future__ import annotations

import asyncio
import base64
import os
from types import SimpleNamespace

import orjson
import pytest
from typer.testing import CliRunner

from tests.test_projectless_cli import _caller, data_dir, folder, ordinary_dir, projectless_project, root  # noqa: F401
from twicc.agent import ephemeral_results
from twicc.cli import app
from twicc.cli._drop_request import bootstrap_local, transport, whoami
from twicc.cli._drop_request.polling import PollOutcome
from twicc.core.models import Project, Session, SessionType
from twicc.mcp import server as mcp_server
from twicc.paths import path_to_project_id
from twicc.projectless import PROJECTLESS_PROJECT_ID

EPHEMERAL_ID = "eph-1"
NI_MODE = ("--permission-mode", "dontAsk")


class FakeTransport:
    """Record each ``(kind, payload)`` and answer from a script per kind.

    ``answers[kind]`` is a list of outcomes, consumed in order (the last one
    repeats), or a callable ``(payload) -> PollOutcome``. ``session:create``
    answers ``created`` with :data:`EPHEMERAL_ID` by default.
    """

    def __init__(self):
        self.calls: list = []
        self.cleanups = 0
        self.answers: dict = {
            "session:create": [PollOutcome("created", {
                "session_id": EPHEMERAL_ID, "provider": "claude_code", "project_id": PROJECTLESS_PROJECT_ID,
            }, True)],
        }

    def kinds(self):
        return [kind for kind, _ in self.calls]

    def payloads(self, kind):
        return [payload for seen, payload in self.calls if seen == kind]

    def submit(self, payload, *, kind):
        self.calls.append((kind, payload))
        fake = self

        class _Submission:
            request_uuid = f"req-{len(fake.calls)}"

            def cleanup(self):
                fake.cleanups += 1

            def outcome(self):
                answer = fake.answers[kind]
                if callable(answer):
                    return answer(payload)
                return answer.pop(0) if len(answer) > 1 else answer[0]

            poll = outcome

        return _Submission()

    def wait(self, submission, timeout_seconds):
        return submission.outcome()


def fetched(**states):
    """An ``ephemeral:wait`` answer: ``{id: entry}``."""
    return PollOutcome("fetched", {"status": "fetched", "results": states}, True)


@pytest.fixture
def fake(monkeypatch, data_dir):  # noqa: F811
    fake = FakeTransport()
    monkeypatch.setattr(transport, "ensure_server_available", lambda: None)
    monkeypatch.setattr(transport, "submit", fake.submit)
    monkeypatch.setattr(transport, "wait", fake.wait)
    monkeypatch.setattr(bootstrap_local, "read_synced_settings", lambda: {
        "disabledProviders": [], "defaultProvider": "claude_code",
    })
    monkeypatch.setattr("twicc.cli._twicc_info.resolve_live_twicc", lambda: SimpleNamespace(pid=4242))
    return fake


@pytest.fixture
def submitted(fake, monkeypatch, db):
    """CLI mode, a human caller (no session in the PID ancestry)."""
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: None)
    return fake


def _invoke(*args):
    return CliRunner().invoke(app, list(args))


def _create(*args):
    return _invoke("create-session", "hi", "--ephemeral", *args)


def _created_payload(fake):
    [payload] = fake.payloads("session:create")
    return payload


def _errors(result):
    return [(e["field"], e["code"]) for e in orjson.loads(result.stdout)["errors"]]


def _messages(result):
    return [e["message"] for e in orjson.loads(result.stdout)["errors"]]


# --- create-session --ephemeral: refusals ---------------------------------------


@pytest.mark.parametrize("args", [
    ["--hidden"], ["--mute-on-user-turn"], ["--tree-detached"], ["--title", "x"],
    ["--annotation", "a=1"], ["--annotations-file", "f"],
])
def test_ephemeral_refuses_options(submitted, args):
    result = _create("--projectless", *NI_MODE, *args)
    assert result.exit_code == 1, result.output
    assert _errors(result) == [(args[0], "ephemeral_option_unsupported")]
    assert _messages(result) == [f"--ephemeral cannot be combined with {args[0]}."]
    assert submitted.calls == []


def test_ephemeral_requires_non_interactive_mode(submitted):
    result = _create("--projectless", "--permission-mode", "default")
    assert result.exit_code == 1, result.output
    assert _errors(result) == [("--permission-mode", "hidden_requires_non_interactive")]
    assert "--ephemeral" in _messages(result)[0]

    result = _create("--projectless", *NI_MODE, "--question-widget")
    assert result.exit_code == 1, result.output
    assert _errors(result) == [("--question-widget", "hidden_incompatible_with_question_widget")]
    assert "--ephemeral" in _messages(result)[0]
    assert submitted.calls == []


def test_ephemeral_forces_the_question_widget_off(submitted):
    result = _create("--projectless", *NI_MODE)
    assert result.exit_code == 0, result.output
    payload = _created_payload(submitted)
    assert payload["ephemeral"] is True
    assert payload["question_widget"] is False


def test_ephemeral_unregistered_directory(submitted, ordinary_dir):  # noqa: F811
    result = _create("--project", ordinary_dir, *NI_MODE)
    assert result.exit_code == 1, result.output
    assert _errors(result) == [("--project", "ephemeral_project_unregistered")]
    assert submitted.calls == []
    assert not Project.objects.filter(pk=path_to_project_id(ordinary_dir)).exists()


def test_ephemeral_refusal_order(submitted, ordinary_dir):  # noqa: F811
    # The worktree refusal comes before the project checks, as on the server.
    result = _create("--project", ordinary_dir, "--worktree-branch", "b", *NI_MODE)
    assert result.exit_code == 1, result.output
    assert _errors(result) == [("--worktree-branch", "ephemeral_worktree_unsupported")]
    result = _create("--project", ordinary_dir, "--worktree-path", "/tmp/wt", *NI_MODE)
    assert result.exit_code == 1, result.output
    assert _errors(result) == [("--worktree-branch", "ephemeral_worktree_unsupported")]
    assert submitted.calls == []


def test_a_normal_creation_sends_no_ephemeral_key(submitted):
    result = _invoke("create-session", "hi", "--projectless")
    assert result.exit_code == 0, result.output
    assert "ephemeral" not in _created_payload(submitted)


# --- create-session --ephemeral: which folder -----------------------------------


@pytest.mark.parametrize("project_args", [[], ["--project", "projectless"]])
def test_ephemeral_sends_no_spawner_but_keeps_the_caller_folder(
    submitted, monkeypatch, projectless_project, folder, project_args,  # noqa: F811
):
    caller = _caller(projectless_project, folder)
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: caller)
    monkeypatch.chdir(folder)
    result = _create(*project_args, *NI_MODE)
    assert result.exit_code == 0, result.output
    payload = _created_payload(submitted)
    assert payload["ephemeral"] is True
    assert payload["spawned_by_session_id"] is None
    assert payload["projectless_folder"] == folder
    assert payload["project_id"] == PROJECTLESS_PROJECT_ID


def test_projectless_flag_with_ephemeral_is_case_b(submitted, monkeypatch, projectless_project, folder):  # noqa: F811
    caller = _caller(projectless_project, folder)
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: caller)
    monkeypatch.chdir(folder)
    result = _create("--projectless", *NI_MODE)
    assert result.exit_code == 0, result.output
    payload = _created_payload(submitted)
    assert payload["project_id"] == PROJECTLESS_PROJECT_ID
    assert "projectless_folder" not in payload
    assert "directory" not in payload


@pytest.mark.parametrize("case", ["project", "normal_folder_path"])
def test_ephemeral_case_d(submitted, ordinary_dir, folder, case):  # noqa: F811
    if case == "project":
        Project.objects.create(id=path_to_project_id(ordinary_dir), directory=ordinary_dir)
        result = _create("--project", ordinary_dir, *NI_MODE)
    else:
        sub = os.path.join(folder, "sub")
        os.mkdir(sub)
        result = _create("--project", sub, *NI_MODE)
    assert result.exit_code == 0, result.output
    payload = _created_payload(submitted)
    if case == "project":
        assert payload["directory"] == ordinary_dir
        assert "projectless_folder" not in payload
    else:
        assert payload["projectless_folder"] == folder
        assert "directory" not in payload


# --- create-session over MCP ----------------------------------------------------


@pytest.fixture
def mcp_fake(transactional_db, fake):
    return fake


def _mcp_create(project, *, session_id):
    return asyncio.run(mcp_server.dispatch_tool("create_session", {
        "prompt": "hi", "project": project, "ephemeral": True, "permission_mode": "dontAsk",
    }, session_id=session_id))


def test_mcp_schema_has_the_ephemeral_option():
    from twicc.mcp.tools import iter_mcp_tools

    [tool] = [t for t in iter_mcp_tools() if t.name == "create_session"]
    option = tool.input_schema["properties"]["ephemeral"]
    assert option["type"] == "boolean"
    assert "1 hour" in option["description"]


def test_mcp_projectless_value_joins_the_caller_folder(mcp_fake, folder):  # noqa: F811
    project = Project.objects.create(id=PROJECTLESS_PROJECT_ID)
    _caller(project, folder)
    result = _mcp_create("projectless", session_id="caller")
    assert result["exit_code"] == 0, result
    payload = _created_payload(mcp_fake)
    assert payload["projectless_folder"] == folder
    assert payload["spawned_by_session_id"] is None
    assert payload["ephemeral"] is True


def test_mcp_external_caller_is_case_b(mcp_fake, folder, monkeypatch):  # noqa: F811
    from twicc.core.models import McpConnection, McpOAuthClient
    from twicc.mcp.identity import ExternalCaller, external_caller

    # The audit row of an external call goes through the DB writer: no background worker here.
    monkeypatch.setattr("twicc.providers.db_writer._db_write_lock", asyncio.Lock())
    monkeypatch.setattr("twicc.providers.db_writer._db_writer_stop_event", asyncio.Event())
    Project.objects.create(id=PROJECTLESS_PROJECT_ID)
    client = McpOAuthClient.objects.create(id="client")
    connection = McpConnection.objects.create(id="connection", client=client, resource="https://mcp.example/mcp")
    token = external_caller.set(ExternalCaller(connection.id, "Test owner"))
    try:
        result = _mcp_create("projectless", session_id=None)
    finally:
        external_caller.reset(token)
    assert result["exit_code"] == 0, result
    payload = _created_payload(mcp_fake)
    assert payload["project_id"] == PROJECTLESS_PROJECT_ID
    assert "projectless_folder" not in payload


def test_mcp_projectless_value_from_a_normal_caller_is_case_b(mcp_fake, ordinary_dir):  # noqa: F811
    Project.objects.create(id=PROJECTLESS_PROJECT_ID)
    project = Project.objects.create(id=path_to_project_id(ordinary_dir), directory=ordinary_dir)
    Session.objects.create(
        id="normal-caller", project=project, provider="claude_code", file_path="normal-caller.jsonl",
        type=SessionType.SESSION,
    )
    result = _mcp_create("projectless", session_id="normal-caller")
    assert result["exit_code"] == 0, result
    payload = _created_payload(mcp_fake)
    assert payload["project_id"] == PROJECTLESS_PROJECT_ID
    assert "projectless_folder" not in payload
    assert payload["spawned_by_session_id"] is None


# --- create-session --ephemeral --wait-reply ------------------------------------


def _answer_with_text(payload):
    entry = {"state": "ended", "outcome": "replied"}
    if payload["want_text"]:
        entry["text"] = "answer"
    return fetched(**{EPHEMERAL_ID: entry})


@pytest.mark.parametrize("args", [[], ["--no-reply-text"], ["--wait-background"]])
def test_create_ephemeral_wait_reply(submitted, args):
    answers = [fetched(**{EPHEMERAL_ID: {"state": "live"}})]
    submitted.answers["ephemeral:wait"] = lambda payload: answers.pop(0) if answers else _answer_with_text(payload)

    result = _create("--projectless", *NI_MODE, "--wait-reply", *args)

    assert result.exit_code == 0, result.output
    output = orjson.loads(result.stdout)
    assert "wait_token" not in output
    assert output["session_id"] == EPHEMERAL_ID
    reply = output["reply"]
    expected = {"outcome": "replied", "line_num": None, "is_final": True, "since_line_num": None}
    if "--no-reply-text" not in args:
        expected["text"] = "answer"
    assert {key: value for key, value in reply.items() if key != "waited_seconds"} == expected
    waits = submitted.payloads("ephemeral:wait")
    assert len(waits) == 2
    assert all(wait["session_ids"] == [EPHEMERAL_ID] and wait["max_wait"] == 5.0 for wait in waits)
    assert all(wait["want_text"] is ("--no-reply-text" not in args) for wait in waits)


# --- session <id> wait-reply on an ephemeral id ---------------------------------


@pytest.mark.parametrize("args", [
    [], ["--from-line", "5"], ["--wait-token", "t"], ["--since", "2026-01-01"],
    ["--from-line", "5", "--after-turn-id", "x"],
])
def test_session_wait_reply_on_an_ephemeral_id(submitted, args):
    # The lookup reads the entry with the text: an ended run concludes from it, with no second request.
    submitted.answers["ephemeral:wait"] = [
        fetched(**{EPHEMERAL_ID: {"state": "ended", "outcome": "replied", "text": "answer"}}),
    ]

    result = _invoke("session", EPHEMERAL_ID, "wait-reply", *args)

    assert result.exit_code == 0, result.output
    output = orjson.loads(result.stdout)
    assert output["session_id"] == EPHEMERAL_ID
    assert output["reply"]["outcome"] == "replied"
    assert output["reply"]["text"] == "answer"
    assert output["reply"]["line_num"] is None
    [lookup] = submitted.payloads("ephemeral:wait")
    assert lookup == {"session_ids": [EPHEMERAL_ID], "max_wait": 0, "want_text": True}


def test_session_wait_reply_on_a_live_ephemeral_id(submitted):
    submitted.answers["ephemeral:wait"] = [
        fetched(**{EPHEMERAL_ID: {"state": "live"}}),
        fetched(**{EPHEMERAL_ID: {"state": "ended", "outcome": "ended"}}),
    ]

    result = _invoke("session", EPHEMERAL_ID, "wait-reply", "--no-reply-text")

    assert result.exit_code == 5, result.output
    assert orjson.loads(result.stdout)["reply"]["outcome"] == "ended"
    lookup, wait = submitted.payloads("ephemeral:wait")
    assert (lookup["max_wait"], lookup["want_text"]) == (0, False)
    assert (wait["max_wait"], wait["want_text"]) == (5.0, False)


@pytest.mark.parametrize("wait_timeout, expected", [(None, 10.0), ("3", 3.0), ("0.2", 1.0)])
def test_the_lookup_is_bounded_by_the_wait_budget(submitted, monkeypatch, wait_timeout, expected):
    """The lookup waits for its answer at most the budget (1 s floor, 10 s ceiling), and counts in it."""
    seen = {}

    def wait(submission, timeout_seconds):
        seen["lookup_timeout"] = timeout_seconds
        return fetched(**{EPHEMERAL_ID: {"state": "live"}})

    def probe(session_id, *, timeout, **kwargs):
        seen.update(timeout=timeout, **kwargs)
        return {"outcome": "replied"}

    monkeypatch.setattr(transport, "wait", wait)
    monkeypatch.setattr("twicc.cli._wait_reply.wait_for_reply_or_degrade", probe)
    args = [] if wait_timeout is None else ["--wait-timeout", wait_timeout]

    result = _invoke("session", EPHEMERAL_ID, "wait-reply", *args)

    assert result.exit_code == 0, result.output
    # The bound is a deadline for the whole lookup: its one request gets what remains of it.
    assert expected - 0.5 < seen["lookup_timeout"] <= expected
    budget = 300.0 if wait_timeout is None else float(wait_timeout)
    assert 0 <= seen["timeout"] <= budget
    assert seen["ephemeral"] is True
    assert seen["ephemeral_state"] == {"state": "live"}


def test_sessions_wait_reply_looks_up_more_than_100_ids(submitted, capsysbinary):
    from twicc.cli import sessions_wait_reply

    ids = [f"eph-{index:03}" for index in range(150)]
    submitted.answers["ephemeral:wait"] = lambda payload: fetched(**{
        sid: ({"state": "ended", "outcome": "replied", "text": "hi"} if sid == "eph-140" else {"state": "unknown"})
        for sid in payload["session_ids"]
    })

    sessions_wait_reply.main(ids, timeout=5.0)

    output = orjson.loads(capsysbinary.readouterr().out)
    assert [len(wait["session_ids"]) for wait in submitted.payloads("ephemeral:wait")] == [100, 50]
    assert output["results"]["eph-140"]["outcome"] == "replied"
    assert output["results"]["eph-140"]["text"] == "hi"
    assert output["results"]["eph-000"]["outcome"] == "unknown_session"
    assert output["summary"]["total"] == 150


def test_session_wait_reply_on_an_unknown_ephemeral_id(submitted):
    submitted.answers["ephemeral:wait"] = [fetched(**{EPHEMERAL_ID: {"state": "unknown"}})]

    result = _invoke("session", EPHEMERAL_ID, "wait-reply")

    assert result.exit_code == 1, result.output
    assert f"session '{EPHEMERAL_ID}' not found" in result.stderr
    assert submitted.kinds() == ["ephemeral:wait"]


def test_an_invalid_cursor_combination_is_still_refused_for_any_id(submitted):
    result = _invoke("session", EPHEMERAL_ID, "wait-reply", "--after-turn-id", "x")
    assert result.exit_code == 1, result.output
    assert "--after-turn-id requires --from-line" in result.stderr
    assert submitted.calls == []


def test_unknown_id_with_the_backend_down_submits_nothing(submitted, monkeypatch, capsysbinary):
    from twicc.cli import sessions_wait_reply

    monkeypatch.setattr("twicc.cli._twicc_info.resolve_live_twicc", lambda: None)

    result = _invoke("session", EPHEMERAL_ID, "wait-reply")
    assert result.exit_code == 1, result.output
    assert f"session '{EPHEMERAL_ID}' not found" in result.stderr

    sessions_wait_reply.main([EPHEMERAL_ID], timeout=5.0)
    output = orjson.loads(capsysbinary.readouterr().out)
    assert output["results"] == {EPHEMERAL_ID: {"outcome": "unknown_session", "session_id": EPHEMERAL_ID}}
    assert submitted.calls == []


@pytest.mark.parametrize("failure", ["failed", "rejected", "timeout"])
def test_first_lookup_failure_is_unknown(submitted, failure):
    submitted.answers["ephemeral:wait"] = [{
        "failed": PollOutcome("failed", {"status": "failed", "error": "Unknown payload kind: 'ephemeral:wait'"}, True),
        "rejected": PollOutcome("rejected", {"status": "rejected", "errors": []}, True),
        "timeout": PollOutcome(None, None, True),
    }[failure]]

    result = _invoke("session", EPHEMERAL_ID, "wait-reply")

    assert result.exit_code == 1, result.output
    assert f"session '{EPHEMERAL_ID}' not found" in result.stderr
    assert submitted.kinds() == ["ephemeral:wait"]
    assert submitted.cleanups == 1


def test_a_found_session_submits_no_ephemeral_wait(submitted, monkeypatch):
    from django.utils import timezone

    project = Project.objects.create(id="found-project", directory="/tmp/found")
    Session.objects.create(
        id="found", project=project, provider="claude_code", file_path="found.jsonl",
        type=SessionType.SESSION, created_at=timezone.now(), user_message_count=1,
    )
    seen = {}

    def probe(session_id, **kwargs):
        seen.update(kwargs)
        return {"outcome": "replied", "line_num": 3}

    monkeypatch.setattr("twicc.cli._wait_reply.wait_for_reply_or_degrade", probe)

    result = _invoke("session", "found", "wait-reply")

    assert result.exit_code == 0, result.output
    assert "ephemeral" not in seen
    assert submitted.calls == []


# --- other commands on an ephemeral id ------------------------------------------


@pytest.fixture
def live_run():
    ephemeral_results.begin(EPHEMERAL_ID, provider="claude_code", project_id=PROJECTLESS_PROJECT_ID)
    yield EPHEMERAL_ID
    ephemeral_results._reset_for_tests()


def test_other_commands_on_an_ephemeral_id_are_unknown(submitted, live_run, tmp_path):
    from mcp.shared.exceptions import MCPError

    from twicc.mcp.events import catalog
    from twicc.mcp.events.methods import EventMethods, SubscribeParams
    from twicc.mcp.identity import ExternalCaller, external_caller

    shown = _invoke("session", live_run)
    unknown = _invoke("session", "ghost-id")
    assert shown.exit_code == unknown.exit_code != 0
    assert shown.stderr.replace(live_run, "<id>") == unknown.stderr.replace("ghost-id", "<id>")

    class Verification:
        async def verify(self, *args):
            raise AssertionError("an unknown session is refused before the verification")

    methods = EventMethods(None, Verification(), data_dir=str(tmp_path))
    params = SubscribeParams.model_validate({
        "name": catalog.EVENT_NAME, "arguments": {"session_id": live_run},
        "delivery": {"mode": "webhook", "url": "https://receiver.example/events",
                     "secret": "whsec_" + base64.b64encode(b"s" * 32).decode()},
    })
    token = external_caller.set(ExternalCaller("connection", "Test owner"))
    try:
        with pytest.raises(MCPError) as exc:
            asyncio.run(methods.subscribe(None, params))
    finally:
        external_caller.reset(token)
    assert exc.value.data == {"reason": "unknown_session"}
    assert submitted.calls == []


# --- session <id> stop on an ephemeral id ----------------------------------------


def test_session_stop_on_an_ephemeral_id(submitted):
    submitted.answers["process:stop"] = [PollOutcome("stopped", {
        "status": "stopped", "session_id": EPHEMERAL_ID, "provider": "claude_code",
        "project_id": PROJECTLESS_PROJECT_ID,
    }, True)]
    result = _invoke("session", EPHEMERAL_ID, "stop")
    assert result.exit_code == 0, result.output
    assert orjson.loads(result.stdout)["status"] == "stopped"
    assert submitted.payloads("process:stop") == [{"session_id": EPHEMERAL_ID}]


def test_session_stop_on_an_unknown_id_keeps_the_local_error(submitted):
    submitted.answers["process:stop"] = [PollOutcome("rejected", {"status": "rejected", "errors": [
        {"field": "session_id", "code": "session_not_found", "message": "Session not found"},
    ]}, True)]

    result = _invoke("session", "ghost-id", "stop")

    assert result.exit_code == 1, result.output
    assert _errors(result) == [("SESSION_ID", "session_not_found")]
    assert _messages(result) == ["Session 'ghost-id' not found"]
    assert submitted.kinds() == ["process:stop"]
    assert submitted.cleanups == 1


def test_session_stop_on_a_found_session_submits_once(submitted):
    from django.utils import timezone

    project = Project.objects.create(id="found-project", directory="/tmp/found")
    Session.objects.create(
        id="found", project=project, provider="claude_code", file_path="found.jsonl",
        type=SessionType.SESSION, created_at=timezone.now(), user_message_count=1,
    )
    submitted.answers["process:stop"] = [PollOutcome("stopped", {
        "status": "stopped", "session_id": "found", "provider": "claude_code", "project_id": "found-project",
    }, True)]
    result = _invoke("session", "found", "stop")
    assert result.exit_code == 0, result.output
    assert submitted.kinds() == ["process:stop"]


def test_every_clamped_permission_alias_is_documented():
    """Every permissive alias is clamped in an untrusted project: the help and the documents name them all."""
    from pathlib import Path

    from twicc.cli._drop_request.help_strings import PERMISSION_UNTRUSTED_HINT
    from twicc.providers.claude_code.constants import AGENT_SETTINGS_ALIASES as CLAUDE_ALIASES
    from twicc.providers.codex.constants import AGENT_SETTINGS_ALIASES as CODEX_ALIASES

    clamped = set()
    for aliases in (CLAUDE_ALIASES, CODEX_ALIASES):
        trusted = aliases["permission_mode"]
        untrusted = aliases["permission_mode_if_untrusted"]
        clamped |= {alias for alias in trusted if alias not in untrusted}
    # ``strict`` is clamped on Claude Code only; the documents name it apart.
    permissive = clamped - {"strict"}
    assert permissive == {"open", "full", "yolo", "bypass"}

    assert all(f"'{alias}'" in PERMISSION_UNTRUSTED_HINT for alias in clamped)
    repository = Path(__file__).resolve().parents[1]
    skills = repository / "src/twicc/agent/plugin/twicc/skills"
    documents = [
        skills / "twicc-create-session/agent-settings.md",
        skills / "twicc-create-session/ephemeral.md",
        skills / "twicc-create-session/session-behavior.md",
        skills / "twicc-update-session/settings.md",
        skills / "twicc-orchestration/SKILL.md",
        repository / "SKILLS-AND-CLI.md",
    ]
    for document in documents:
        # The sentence on the clamp names every clamped alias.
        clamp_lines = [line for line in document.read_text().splitlines() if "clamp" in line]
        assert any(all(f"`{alias}`" in line for alias in permissive) for line in clamp_lines), document.name
