"""Claude Code facts for an ephemeral run in a projectless folder with no trust entry.

Real bundled CLI through the SDK path TwiCC uses (``ClaudeCodeAgentManager.create_session``
with ``ephemeral=True``), a local model endpoint and temporary homes: no account, no
remote call. Opt in with ``TWICC_CLAUDE_INTEGRATION=1``.

The shared driver is :mod:`tests.ephemeral_projectless_helpers`. TwiCC writes nothing for the
folder here: ``_prepare_session_folder`` and ``ensure_folder_projected`` are no-ops, so the
folder has no ``ProjectlessFolder`` row and no ``projects["<folder>"]``
entry in the Claude global config. The agent reads the global setting ``projectlessTrustByDefault``
for its trust clamp. Each case runs twice: without and with a trust entry for its folder, and
the two outcomes must be equal.

Recorded facts (bundled CLI 2.1.337, claude-agent-sdk 0.2.190), consumed by the ephemeral
projectless sessions plan (docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md):

- **needs a trust entry: no.** Every mode that the trust allows gives the same outcome without
  and with an entry: same end state, same final text, same approvals, and ``out.txt`` written
  in both or in neither. The effective permission mode is the requested one (no clamp).
- **leftovers: yes** (:data:`TOOL_LEFTOVERS`, :data:`SUBAGENT_LEFTOVERS`). No
  ``projects["<folder>"]`` key in the global config and no ``*.jsonl`` transcript, but:

  - every run creates ``<claude home>/projects/<folder key>/memory/``, an empty directory (the
    auto-memory directory). No file in it names the folder.
  - a subagent run also leaves ``<claude home>/projects/<folder key>/<session>/subagents/``
    ``agent-<agent>.meta.json`` (its content does not name the folder) and, outside the Claude
    home, ``<TMPDIR>/claude-<uid>/<folder key>/<session>/tasks/<agent>.output``: a symbolic
    link to the subagent transcript path, which does not exist.

The lists record the raw CLI behavior with the TwiCC hooks patched out. The plan handles them
in its later tasks: auto-memory off for a run in a temporary folder, the run's own
``projects/<folder key>/<session>/`` removed by its session id, the empty ``memory/`` and
``<folder key>/`` directories removed by ``rmdir``. The CLI temporary root is not a provider
leftover: it stays.

The ``test_case_*``, ``test_agent_created_*`` and ``test_recorded_session_*`` cases run end to
end through the creation service (scenarios 1, 2, 11, 49 of the design), with the TwiCC hooks
in place: the creation lists and creates the temporary folder, and the folder decision runs
after the run. A recorded session started from the run's shell goes through a wrapper script
(:func:`_claude_wrapper`): the tool shell inherits the parent CLI's ``CLAUDE_CODE*`` /
``CLAUDECODE*`` variables, and ``CLAUDE_CODE_CHILD_SESSION`` turns off transcript writes.
"""

import os
import re
import shlex
import uuid
from functools import partial
from pathlib import Path
from typing import NamedTuple

import orjson
import pytest
from claude_agent_sdk import PermissionResultAllow

from tests.ephemeral_projectless_helpers import (
    CHILD_MARKER,
    CLI_REFUSAL_CODE,
    FILE_CONTENT,
    MARKER_COMMAND,
    NESTED_MARKER,
    NESTED_PROMPT,
    PARENT_MARKER,
    Outcome,
    check_folder_deleted,
    check_folder_normal,
    marker_report,
    patch_folder_hooks,
    run_both,
    run_created,
    run_single,
    serve_model,
    set_trust_by_default,
    trust_cases,
    twicc_cli_command,
)
from twicc import provider_homes
from twicc.agent import AgentState, ephemeral_results
from twicc.core.enums import Provider
from twicc.paths import path_to_project_id
from twicc.projectless import PROJECTLESS_PROJECT_ID
from twicc.providers.claude_code.bin import resolve_bundled_binary
from twicc.paths import CLAUDE_FOLDER_NAME_MAX, claude_folder_stem
from twicc.providers.claude_code.constants import UNTRUSTED_PERMISSION_MODES

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("TWICC_CLAUDE_INTEGRATION") != "1", reason="requires TWICC_CLAUDE_INTEGRATION=1"
    ),
    pytest.mark.django_db(transaction=True),
]

# The leftovers of a run without a trust entry, as :func:`_leftovers` describes them.
TOOL_LEFTOVERS = [
    "projects/<folder key>/",
    "projects/<folder key>/memory/",
]
SUBAGENT_LEFTOVERS = [
    "projects/<folder key>/",
    "projects/<folder key>/<session>/",
    "projects/<folder key>/<session>/subagents/",
    "projects/<folder key>/<session>/subagents/agent-<agent>.meta.json (names the folder: False)",
    "projects/<folder key>/memory/",
    "tmp/claude-<uid>/<folder key>/",
    "tmp/claude-<uid>/<folder key>/<session>/",
    "tmp/claude-<uid>/<folder key>/<session>/tasks/",
    (
        "tmp/claude-<uid>/<folder key>/<session>/tasks/<agent>.output"
        " -> <claude home>/projects/<folder key>/<session>/subagents/agent-<agent>.jsonl (target exists: False)"
    ),
]

TOOL_CASES, TOOL_CASE_IDS = trust_cases(UNTRUSTED_PERMISSION_MODES, "bypassPermissions")


def _text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return "".join(block.get("text", "") for block in content if block.get("type") == "text")


def _result_text(result: dict) -> str:
    content = result.get("content")
    if isinstance(content, str):
        return content
    return "".join(block.get("text", "") for block in content or () if block.get("type") == "text")


def _tool_result(messages: list[dict]) -> dict | None:
    """The last tool result of a conversation: once the tool ran, the model only answers."""
    results = [
        block
        for message in messages
        if isinstance(message.get("content"), list)
        for block in message["content"]
        if block.get("type") == "tool_result"
    ]
    return results[-1] if results else None


class LocalModel:
    """Scripted Anthropic endpoint: one tool call (a ``Write``, or a subagent first), then a final text.

    The parent conversation starts with :data:`PARENT_MARKER`; a subagent conversation with
    :data:`CHILD_MARKER`. The final text states whether the tool result was an error, so a refused
    tool changes the final text. With ``marker`` set, the tool call is a ``Bash`` call of
    :data:`MARKER_COMMAND`, and the final text reports the marker values it printed.

    With ``nested_command`` set, the parent's tool call is a ``Bash`` call of that command (it
    starts a recorded session with :data:`NESTED_PROMPT`). That session's conversation starts with
    :data:`NESTED_MARKER`: it answers at once, or first runs ``nested_tool`` with ``Bash``. Each
    tool result of a nested or subagent conversation is kept in ``nested_results`` /
    ``child_results`` as ``(text, is_error)``.
    """

    def __init__(self):
        self.folder: str | None = None
        self.subagent = False
        self.marker = False
        self.nested_command: str | None = None
        self.nested_tool: str | None = None
        self.requests: list[dict] = []
        self.nested_results: list[tuple[str, bool]] = []
        self.child_results: list[tuple[str, bool]] = []

    def start_run(self, folder: str) -> None:
        self.folder = folder

    def _write(self, name: str) -> dict:
        return {
            "type": "tool_use",
            "id": "toolu_" + uuid.uuid4().hex,
            "name": "Write",
            "input": {"file_path": f"{self.folder}/{name}", "content": FILE_CONTENT},
        }

    @staticmethod
    def _bash(command: str, description: str) -> dict:
        return {
            "type": "tool_use",
            "id": "toolu_" + uuid.uuid4().hex,
            "name": "Bash",
            "input": {"command": command, "description": description, "timeout": 120000},
        }

    def reply(self, body: dict) -> tuple[list[dict], str]:
        messages = body.get("messages", [])
        first = _text_of(messages[0]) if messages else ""
        result = _tool_result(messages)
        if NESTED_MARKER in first and PARENT_MARKER not in first:
            if result is not None:
                self.nested_results.append((_result_text(result), bool(result.get("is_error"))))
            elif self.nested_tool is not None:
                return [self._bash(self.nested_tool, "Run the TwiCC CLI")], "tool_use"
            return [{"type": "text", "text": "NESTED_FINAL"}], "end_turn"
        if result is not None:
            if CHILD_MARKER in first:
                self.child_results.append((_result_text(result), bool(result.get("is_error"))))
            if self.marker:
                return [{"type": "text", "text": marker_report(_result_text(result))}], "end_turn"
            return [{"type": "text", "text": f"FINAL tool_error={bool(result.get('is_error'))}"}], "end_turn"
        if CHILD_MARKER in first:
            return [self._write("sub.txt")], "tool_use"
        if PARENT_MARKER not in first:
            # Utility requests of the CLI, if any.
            return [{"type": "text", "text": "OK"}], "end_turn"
        if self.marker:
            return [self._bash(MARKER_COMMAND, "Print the ephemeral run marker")], "tool_use"
        if self.nested_command is not None:
            return [self._bash(self.nested_command, "Start a recorded session")], "tool_use"
        if not self.subagent:
            return [self._write("out.txt")], "tool_use"
        tool = next((t["name"] for t in body.get("tools", []) if t["name"] in ("Agent", "Task")), None)
        if tool is None:
            return [{"type": "text", "text": "NO_SUBAGENT_TOOL"}], "end_turn"
        call = {
            "type": "tool_use",
            "id": "toolu_" + uuid.uuid4().hex,
            "name": tool,
            "input": {
                "description": "Write the child file",
                "prompt": f"{CHILD_MARKER}: write sub.txt",
                "subagent_type": "general-purpose",
            },
        }
        return [call], "tool_use"

    def handle(self, path: str, body: dict) -> tuple[bytes, str]:
        if "count_tokens" in path:
            return b'{"input_tokens":10}', "application/json"
        self.requests.append(body)
        content, stop = self.reply(body)
        return _sse(body, content, stop), "text/event-stream"


def _sse(body: dict, content: list[dict], stop: str) -> bytes:
    message = {
        "id": "msg_" + uuid.uuid4().hex,
        "type": "message",
        "role": "assistant",
        "model": body.get("model", "claude-sonnet-4-6"),
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 20, "output_tokens": 10},
    }
    events = [{"type": "message_start", "message": message}]
    for index, item in enumerate(content):
        if item["type"] == "tool_use":
            block = dict(item, input={})
            delta = {"type": "input_json_delta", "partial_json": orjson.dumps(item["input"]).decode()}
        else:
            block = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": item["text"]}
        events += [
            {"type": "content_block_start", "index": index, "content_block": block},
            {"type": "content_block_delta", "index": index, "delta": delta},
            {"type": "content_block_stop", "index": index},
        ]
    events += [
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": {"output_tokens": 10},
        },
        {"type": "message_stop"},
    ]
    return b"".join(b"event: " + e["type"].encode() + b"\ndata: " + orjson.dumps(e) + b"\n\n" for e in events)


@pytest.fixture
def local_model():
    model = LocalModel()
    with serve_model(model.handle) as url:
        model.url = url
        yield model


class Homes(NamedTuple):
    claude: Path
    projects: Path
    global_config: Path
    tmp: Path


@pytest.fixture
def homes(tmp_path, monkeypatch, local_model):
    """Temporary data dir (so a temporary projectless root) and Claude home, local model only.

    The inherited ``CLAUDE*`` variables go: ``CLAUDE_CODE_CHILD_SESSION`` alone stops the CLI
    from writing transcripts, which would hide a transcript written by the run.
    """
    for key in list(os.environ):
        if key.startswith(("CLAUDE", "ANTHROPIC", "AI_AGENT")):
            monkeypatch.delenv(key)
    home = tmp_path / "home"
    claude = home / "claude"
    claude.mkdir(parents=True)
    data = tmp_path / "data"
    data.mkdir()
    # The CLI's own temporary files (``<TMPDIR>/claude-<uid>/``), in a directory the test can scan.
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    for key, value in {
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "TWICC_DATA_DIR": str(data),
        "CLAUDE_CONFIG_DIR": str(claude),
        "CLAUDE_SECURESTORAGE_CONFIG_DIR": str(home / "claude-credentials"),
        "ANTHROPIC_API_KEY": "local-test-key",
        "ANTHROPIC_BASE_URL": local_model.url,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_TELEMETRY": "1",
        "CLAUDE_CODE_ENABLE_TELEMETRY": "0",
    }.items():
        monkeypatch.setenv(key, value)
    provider_homes.reset_cache()
    from twicc.providers.claude_code import sessions_watcher

    monkeypatch.setattr(
        sessions_watcher, "get_watcher", lambda: type("Watcher", (), {"request_fast_poll": lambda self: None})()
    )
    yield Homes(claude, provider_homes.claude_projects_dir(), provider_homes.claude_global_config_path(), tmp)
    provider_homes.reset_cache()


@pytest.fixture
def raw_folder(monkeypatch):
    """The provider facts without TwiCC: no folder row, no trust entry written for the folder."""
    patch_folder_hooks(monkeypatch)


def _add_trust_entry(homes: Homes, folder: str) -> None:
    path = homes.global_config
    config = orjson.loads(path.read_bytes()) if path.exists() else {}
    config.setdefault("projects", {})[folder] = {"hasTrustDialogAccepted": True}
    path.write_bytes(orjson.dumps(config))


def _leftovers(homes: Homes, folder: str, session_id: str) -> list[str]:
    """Every provider trace of ``folder`` after a run, the varying parts replaced by names.

    The defined kinds (a config entry, a directory for the folder under ``projects/``, a
    transcript), then any other file of the Claude home that names the folder, then the CLI's
    temporary files for the folder (``<TMPDIR>/claude-<uid>/<folder key>/``).
    """
    stem = claude_folder_stem(folder)
    prefix = (stem + "-")[:CLAUDE_FOLDER_NAME_MAX]

    def describe(path: Path, base: Path, label: str) -> str:
        text = label + str(path.relative_to(base))
        if path.is_symlink():
            target = os.readlink(path).replace(str(homes.claude), "<claude home>")
            text += f" -> {target} (target exists: {path.exists()})"
        elif path.is_dir():
            text += "/"
        else:
            text += f" (names the folder: {folder.encode() in path.read_bytes()})"
        text = text.replace(stem, "<folder key>").replace(session_id, "<session>")
        return re.sub(r"a[0-9a-f]{16}", "<agent>", text.replace(f"claude-{os.getuid()}", "claude-<uid>"))

    found = []
    if homes.global_config.exists():
        projects = orjson.loads(homes.global_config.read_bytes()).get("projects", {})
        found += [
            f"config projects[{key!r}] = {orjson.dumps(value).decode()}"
            for key, value in projects.items()
            if key == folder or key.startswith(folder + "/")
        ]
    if homes.projects.is_dir():
        for directory in homes.projects.iterdir():
            if directory.name == stem or directory.name.startswith(prefix):
                found += sorted(
                    describe(path, homes.claude, "") for path in (directory, *directory.rglob("*"))
                )
        found += [f"transcript {path}" for path in homes.projects.rglob("*.jsonl")]
    for path in homes.claude.rglob("*"):
        if path == homes.global_config or homes.projects in path.parents or not path.is_file():
            continue
        if stem in str(path) or folder.encode() in path.read_bytes():
            found.append(f"other {path}")
    found += sorted(describe(path, homes.tmp, "tmp/") for path in homes.tmp.rglob("*") if stem in str(path))
    return found


def _run_both(homes, local_model, trusted, mode) -> tuple[Outcome, Outcome, list[str]]:
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    return run_both(
        ClaudeCodeAgentManager,
        local_model,
        trusted,
        mode,
        allow=PermissionResultAllow(),
        add_trust_entry=partial(_add_trust_entry, homes),
        leftovers=partial(_leftovers, homes),
    )


@pytest.mark.parametrize(("trusted", "mode"), TOOL_CASES, ids=TOOL_CASE_IDS)
@pytest.mark.usefixtures("raw_folder")
def test_claude_tool_run_without_trust_entry(homes, local_model, trusted, mode):
    without, with_entry, leftovers = _run_both(homes, local_model, trusted, mode)
    # Needs an entry: the run without one fails, refuses the tool, or asks for trust.
    assert without == with_entry
    assert without.state == AgentState.USER_TURN
    assert without.final_text is not None and without.final_text.startswith("FINAL ")
    # Leaves a leftover.
    assert leftovers == TOOL_LEFTOVERS


@pytest.mark.usefixtures("raw_folder")
def test_claude_subagent_run_without_trust_entry(homes, local_model):
    local_model.subagent = True
    without, with_entry, leftovers = _run_both(homes, local_model, True, "bypassPermissions")
    assert without == with_entry
    assert without.state == AgentState.USER_TURN
    assert without.final_text == "FINAL tool_error=False"
    assert without.written == ("sub.txt",)
    assert any(CHILD_MARKER in _text_of(r["messages"][0]) for r in local_model.requests), "No subagent ran"
    assert leftovers == SUBAGENT_LEFTOVERS
    assert not list(homes.projects.rglob("*.jsonl"))


@pytest.mark.usefixtures("raw_folder")
def test_shell_command_sees_the_marker(homes, local_model, monkeypatch):
    """The run's shell, and a process two shells deeper, see ``TWICC_EPHEMERAL_RUN=1`` (design §4.4)."""
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    # The marker comes from the agent options, never from the test process.
    monkeypatch.delenv("TWICC_EPHEMERAL_RUN", raising=False)
    local_model.marker = True
    outcome = run_single(ClaudeCodeAgentManager, local_model, "bypassPermissions", allow=PermissionResultAllow())
    assert outcome.state == AgentState.USER_TURN
    assert outcome.final_text == "FINAL direct=1 nested=1"


# --- end to end, through the creation service ------------------------------------------------

# Case A of the design: the interface creates a projectless ephemeral session (a new temporary folder).
CASE_A = {"project_id": PROJECTLESS_PROJECT_ID, "permission_mode": "bypassPermissions"}


def _claude_wrapper(tmp_path: Path) -> Path:
    """A script outside the folder that starts the bundled CLI as a recorded session.

    The run's tool shell inherits the parent CLI's ``CLAUDE_CODE*`` / ``CLAUDECODE*`` variables;
    ``CLAUDE_CODE_CHILD_SESSION`` alone turns off transcript writes. The script removes them by
    prefix at run time and keeps every other variable (``TWICC_EPHEMERAL_RUN``, the test homes and
    the local model included). It sets back the test's own switches that keep the CLI off the
    network (no remote call).
    """
    script = tmp_path / "bin" / "claude-recorded"
    script.parent.mkdir()
    script.write_text(
        "#!/bin/sh\n"
        "for v in $(env | cut -d= -f1 | grep -E '^CLAUDE_?CODE'); do unset \"$v\"; done\n"
        "export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 CLAUDE_CODE_ENABLE_TELEMETRY=0\n"
        f"exec {shlex.quote(str(resolve_bundled_binary()))} \"$@\"\n"
    )
    script.chmod(0o755)
    return script


def _recorded_session_command(tmp_path: Path) -> str:
    """The run's shell command that starts a recorded session in its working directory (the folder)."""
    return shlex.join([str(_claude_wrapper(tmp_path)), "-p", "--permission-mode", "bypassPermissions", NESTED_PROMPT])


def _create(monkeypatch, local_model, payload: dict, *, agent_creation: bool = False):
    return run_created(
        monkeypatch, Provider.CLAUDE_CODE, local_model, payload,
        agent_creation=agent_creation, allow=PermissionResultAllow(),
    )


def _run_case_a(monkeypatch, local_model):
    set_trust_by_default(True)
    created = _create(monkeypatch, local_model, CASE_A)
    assert created.state == AgentState.USER_TURN, created
    assert created.folder is not None, "The creation reserved no folder"
    return created


def _exact_directory(homes: Homes, folder: str) -> Path:
    from twicc.paths import project_id_for_move

    return homes.projects / project_id_for_move(Provider.CLAUDE_CODE, folder)


def test_case_a_deletes_the_folder(homes, local_model, monkeypatch):
    """Scenarios 1, 2: a run with a tool call that writes a file leaves nothing behind."""
    created = _run_case_a(monkeypatch, local_model)
    assert created.final_text == "FINAL tool_error=False"
    check_folder_deleted(created.folder)
    # No trust entry, no directory for the folder, no transcript.
    assert _leftovers(homes, created.folder, created.session_id) == []


def test_case_a_with_a_recorded_session_keeps_the_folder(homes, local_model, monkeypatch, tmp_path):
    """Scenario 11: the run starts a recorded session in its folder; the folder becomes normal."""
    local_model.nested_command = _recorded_session_command(tmp_path)
    created = _run_case_a(monkeypatch, local_model)
    assert created.final_text == "FINAL tool_error=False"
    assert any(NESTED_MARKER in _text_of(r["messages"][0]) for r in local_model.requests), "No recorded session ran"
    assert list(_exact_directory(homes, created.folder).glob("*.jsonl")), "The recorded session wrote no transcript"
    check_folder_normal(created.folder)


def test_case_a_subagent_leaves_nothing(homes, local_model, monkeypatch):
    """Scenarios 1, 2 with a subagent that writes a file: no Claude directory stays for the folder."""
    local_model.subagent = True
    created = _run_case_a(monkeypatch, local_model)
    assert created.final_text == "FINAL tool_error=False"
    assert local_model.child_results, "No subagent ran"
    assert not any(is_error for _text, is_error in local_model.child_results), local_model.child_results
    check_folder_deleted(created.folder)
    assert not _exact_directory(homes, created.folder).exists()
    # The CLI temporary root is not a leftover (design §4.2): it is not checked.
    leftovers = _leftovers(homes, created.folder, created.session_id)
    assert [entry for entry in leftovers if not entry.startswith("tmp/")] == []


def test_agent_created_run_answers(homes, local_model, monkeypatch, tmp_path):
    """An agent-created run in a project, in a non-interactive mode, keeps its answer."""
    from twicc.core.models import Project

    directory = tmp_path / "project"
    directory.mkdir()
    project_id = path_to_project_id(str(directory))
    Project.objects.create(id=project_id, directory=str(directory))
    local_model.start_run(str(directory))
    # "don't ask" refuses the Write: the run answers with the tool error.
    created = _create(monkeypatch, local_model, {"project_id": project_id, "permission_mode": "dontAsk"},
                      agent_creation=True)
    assert created.folder is None
    result = ephemeral_results.result(created.session_id)
    assert result is not None, "No result kept for the run"
    assert result.outcome == "replied", result
    assert result.text == "FINAL tool_error=True"
    assert directory.is_dir()


def test_recorded_session_from_the_run_cannot_use_the_cli(homes, local_model, monkeypatch, tmp_path):
    """Scenario 49: a recorded session started by the run inherits the marker; the TwiCC CLI refuses it."""
    monkeypatch.delenv("TWICC_EPHEMERAL_RUN", raising=False)
    local_model.nested_command = _recorded_session_command(tmp_path)
    local_model.nested_tool = twicc_cli_command()
    created = _run_case_a(monkeypatch, local_model)
    assert len(local_model.nested_results) == 1, local_model.nested_results
    output, _is_error = local_model.nested_results[0]
    assert CLI_REFUSAL_CODE in output, output
    check_folder_normal(created.folder)
