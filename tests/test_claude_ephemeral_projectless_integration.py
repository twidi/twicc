"""Claude Code facts for an ephemeral run in a projectless folder with no trust entry.

Real bundled CLI through the SDK path TwiCC uses (``ClaudeCodeAgentManager.create_session``
with ``ephemeral=True``), a local model endpoint and temporary homes: no account, no
remote call. Opt in with ``TWICC_CLAUDE_INTEGRATION=1``.

TwiCC writes nothing for the folder here: ``_prepare_session_folder`` and
``ensure_folder_projected`` are no-ops, so the folder has no ``ProjectlessFolder`` row and no
``projects["<folder>"]`` entry in the Claude global config. The agent reads the global setting
``projectlessTrustByDefault`` for its trust clamp. Each case runs twice: without and with a
trust entry for its folder, and the two outcomes must be equal.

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
"""

import asyncio
import os
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

import orjson
import pytest
from asgiref.sync import sync_to_async
from claude_agent_sdk import PermissionResultAllow

from twicc import provider_homes
from twicc.agent import AgentState
from twicc.agent.base_manager import BaseAgentManager
from twicc.core.services import projectless_folders
from twicc.paths import CLAUDE_FOLDER_NAME_MAX, claude_folder_stem
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.providers.claude_code.constants import UNTRUSTED_PERMISSION_MODES
from twicc.providers.helpers import AgentSettings

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("TWICC_CLAUDE_INTEGRATION") != "1", reason="requires TWICC_CLAUDE_INTEGRATION=1"
    ),
    pytest.mark.django_db(transaction=True),
]

PARENT_MARKER = "PARENT_MARKER"
CHILD_MARKER = "CHILD_MARKER"
FILE_CONTENT = "WRITTEN_BY_THE_RUN"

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

TOOL_CASES = [(True, mode) for mode in sorted(UNTRUSTED_PERMISSION_MODES | {"bypassPermissions"})] + [
    (False, mode) for mode in sorted(UNTRUSTED_PERMISSION_MODES)
]


class Outcome(NamedTuple):
    """What a run did, compared between the runs without and with a trust entry."""

    state: str
    final_text: str | None
    error: str | None
    approvals: tuple[str, ...]
    written: tuple[str, ...]


def _text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return "".join(block.get("text", "") for block in content if block.get("type") == "text")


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
    tool changes the final text.
    """

    def __init__(self):
        self.folder: str | None = None
        self.subagent = False
        self.requests: list[dict] = []

    def _write(self, name: str) -> dict:
        return {
            "type": "tool_use",
            "id": "toolu_" + uuid.uuid4().hex,
            "name": "Write",
            "input": {"file_path": f"{self.folder}/{name}", "content": FILE_CONTENT},
        }

    def reply(self, body: dict) -> tuple[list[dict], str]:
        messages = body.get("messages", [])
        first = _text_of(messages[0]) if messages else ""
        result = _tool_result(messages)
        if result is not None:
            return [{"type": "text", "text": f"FINAL tool_error={bool(result.get('is_error'))}"}], "end_turn"
        if CHILD_MARKER in first:
            return [self._write("sub.txt")], "tool_use"
        if PARENT_MARKER not in first:
            # Utility requests of the CLI, if any.
            return [{"type": "text", "text": "OK"}], "end_turn"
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

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = orjson.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if "count_tokens" in self.path:
                payload, content_type = b'{"input_tokens":10}', "application/json"
            else:
                model.requests.append(body)
                content, stop = model.reply(body)
                payload, content_type = _sse(body, content, stop), "text/event-stream"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    model.url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield model
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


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
    # TwiCC writes nothing for the folder: no folder row, no provider trust entry.
    async def prepare_session_folder(self, folder):
        pass

    async def ensure_folder_projected(path, provider):
        pass

    monkeypatch.setattr(BaseAgentManager, "_prepare_session_folder", prepare_session_folder)
    monkeypatch.setattr(projectless_folders, "ensure_folder_projected", ensure_folder_projected)
    from twicc.providers.claude_code import sessions_watcher

    monkeypatch.setattr(
        sessions_watcher, "get_watcher", lambda: type("Watcher", (), {"request_fast_poll": lambda self: None})()
    )
    yield Homes(claude, provider_homes.claude_projects_dir(), provider_homes.claude_global_config_path(), tmp)
    provider_homes.reset_cache()


def _set_trust_by_default(trusted: bool) -> None:
    from twicc.synced_settings import read_synced_settings, write_synced_settings

    write_synced_settings({**read_synced_settings(), projectless_folders.TRUST_BY_DEFAULT_SETTING: trusted})


def _new_folder() -> str:
    """A new empty session folder under the temporary projectless root, named by the real rule."""
    os.makedirs(projectless_root(), exist_ok=True)
    folder = projectless_folders.reserve_session_folder()
    os.mkdir(folder)
    return folder


def _add_trust_entry(homes: Homes, folder: str) -> None:
    path = homes.global_config
    config = orjson.loads(path.read_bytes()) if path.exists() else {}
    config.setdefault("projects", {})[folder] = {"hasTrustDialogAccepted": True}
    path.write_bytes(orjson.dumps(config))


def _process_gone(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return True
    return stat.rsplit(")", 1)[1].split()[0] == "Z"


async def _run(manager, folder: str, mode: str, prompt: str) -> tuple[Outcome, str, str]:
    """Run one ephemeral session to its end, approve each permission request, wait for the CLI exit.

    Returns the outcome, the effective permission mode of the agent after its start, and the
    session id.
    """
    finished = asyncio.Event()
    captured = {}
    complete = manager._complete_ephemeral

    async def complete_and_capture(agent, state):
        await complete(agent, state)
        if agent.ephemeral_result_emitted and "agent" not in captured:
            captured.update(agent=agent, state=state)
            finished.set()

    manager._complete_ephemeral = complete_and_capture
    approvals = []
    pids = set()
    session_id = str(uuid.uuid4())
    await manager.create_session(
        session_id, PROJECTLESS_PROJECT_ID, folder, prompt, AgentSettings(permission_mode=mode), ephemeral=True
    )
    async with asyncio.timeout(60):
        while not finished.is_set():
            for agent in list(manager._agents.values()):
                if (pid := agent.get_pid()) is not None:
                    pids.add(pid)
                for request_id, request in list(agent._pending_requests.items()):
                    approvals.append(f"{request.request_type}:{request.tool_name}")
                    agent.resolve_pending_request(request_id, PermissionResultAllow())
            await asyncio.sleep(0.02)
        while manager._ephemeral_cleanup_tasks or manager._agents:
            await asyncio.sleep(0.02)
        while not all(_process_gone(pid) for pid in pids):
            await asyncio.sleep(0.05)
    agent = captured["agent"]
    assert agent.state == AgentState.DEAD
    assert pids, "The CLI never started"
    written = tuple(sorted(name for name in ("out.txt", "sub.txt") if os.path.exists(f"{folder}/{name}")))
    for name in written:
        assert Path(folder, name).read_text() == FILE_CONTENT
    outcome = Outcome(
        str(captured["state"]), agent.ephemeral_final_text, agent.error, tuple(approvals), written
    )
    return outcome, agent.agent_settings.permission_mode, session_id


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


def _check_trust_setting(folder: str, trusted: bool) -> None:
    from twicc.core.models import ProjectlessFolder
    from twicc.core.services.trust import project_is_untrusted

    assert not ProjectlessFolder.objects.filter(path=folder).exists()
    assert project_is_untrusted(PROJECTLESS_PROJECT_ID, directory=folder) is not trusted


def _run_both(homes, local_model, trusted, mode, *, subagent=False) -> tuple[Outcome, Outcome, list[str]]:
    """Run without a trust entry, collect the leftovers, then run with an entry in a new folder."""
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    _set_trust_by_default(trusted)
    local_model.subagent = subagent
    prompt = f"{PARENT_MARKER}: write the file, then answer."

    async def run():
        manager = ClaudeCodeAgentManager()
        try:
            folder = _new_folder()
            await sync_to_async(_check_trust_setting)(folder, trusted)
            local_model.folder = folder
            without, effective, session_id = await _run(manager, folder, mode, prompt)
            assert effective == mode
            leftovers = await asyncio.to_thread(_leftovers, homes, folder, session_id)
            folder = _new_folder()
            _add_trust_entry(homes, folder)
            local_model.folder = folder
            with_entry, effective, _ = await _run(manager, folder, mode, prompt)
            assert effective == mode
            return without, with_entry, leftovers
        finally:
            await manager.shutdown()

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("trusted", "mode"), TOOL_CASES, ids=[f"{'trusted' if t else 'untrusted'}-{m}" for t, m in TOOL_CASES]
)
def test_claude_tool_run_without_trust_entry(homes, local_model, trusted, mode):
    without, with_entry, leftovers = _run_both(homes, local_model, trusted, mode)
    # Needs an entry: the run without one fails, refuses the tool, or asks for trust.
    assert without == with_entry
    assert without.state == AgentState.USER_TURN
    assert without.final_text is not None and without.final_text.startswith("FINAL ")
    # Leaves a leftover.
    assert leftovers == TOOL_LEFTOVERS


def test_claude_subagent_run_without_trust_entry(homes, local_model):
    without, with_entry, leftovers = _run_both(homes, local_model, True, "bypassPermissions", subagent=True)
    assert without == with_entry
    assert without.state == AgentState.USER_TURN
    assert without.final_text == "FINAL tool_error=False"
    assert without.written == ("sub.txt",)
    assert any(CHILD_MARKER in _text_of(r["messages"][0]) for r in local_model.requests), "No subagent ran"
    assert leftovers == SUBAGENT_LEFTOVERS
    assert not list(homes.projects.rglob("*.jsonl"))
