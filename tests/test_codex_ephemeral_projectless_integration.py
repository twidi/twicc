"""Codex facts for an ephemeral run in a projectless folder with no trust entry.

Real bundled app-server through the SDK path TwiCC uses (``CodexAgentManager.create_session``
with ``ephemeral=True``), a local model endpoint and temporary homes: no account, no remote
call. Opt in with ``TWICC_CODEX_INTEGRATION=1`` (the Codex runtime must be downloaded).

TwiCC writes nothing for the folder here: ``_prepare_session_folder`` and
``ensure_folder_projected`` are no-ops, so the folder has no ``ProjectlessFolder`` row and no
``projects."<folder>"`` entry in ``config.toml``. The agent reads the global setting
``projectlessTrustByDefault`` for its trust clamp. Each case runs twice: without and with a
trust entry for its folder, and the two outcomes must be equal.

The tool call writes in the folder, the workspace of the run. It asks to run outside the sandbox
in :data:`ESCALATED_MODES` only: a read-only sandbox cannot write (``read_only`` asks the user, and
the test approves; ``strict`` refuses), and ``auto_review`` sends the request to its reviewer (the
local model answers ``allow``). ``yolo`` refuses every escalation request, and the workspace
modes write without one.

Recorded facts (bundled ``codex-cli`` 0.174.0, vendored ``openai_codex`` SDK 1.98.0), consumed by
the ephemeral projectless sessions plan (docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md):

- **needs a trust entry: no.** Every mode that the trust allows gives the same outcome without
  and with a ``projects."<folder>"`` entry: same end state, same final text, same approvals and
  reviews, and ``out.txt`` written in both or in neither. The effective permission mode is the
  requested one (no clamp).
- **leftovers: none.** After the run: no ``projects."<folder>"`` entry in ``config.toml``, no
  rollout under ``<codex home>/sessions/`` or ``archived_sessions/`` (the ``auto_review``
  reviewer thread and a ``spawn_agent`` subagent included), and no other file in the Codex home
  that names the folder.
"""

import asyncio
import os
import threading
import tomllib
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

import orjson
import pytest
from asgiref.sync import sync_to_async

from twicc import provider_homes
from twicc.agent import AgentState
from twicc.agent.base_manager import BaseAgentManager
from twicc.core.services import projectless_folders
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.providers.codex.constants import UNTRUSTED_PERMISSION_MODES
from twicc.providers.codex.runtime import is_runtime_ready
from twicc.providers.helpers import AgentSettings

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("TWICC_CODEX_INTEGRATION") != "1" or not is_runtime_ready(),
        reason="requires TWICC_CODEX_INTEGRATION=1 and the downloaded Codex runtime",
    ),
    pytest.mark.django_db(transaction=True),
]

PARENT_MARKER = "PARENT_MARKER"
CHILD_MARKER = "CHILD_MARKER"
FILE_CONTENT = "WRITTEN_BY_THE_RUN"
WRITE_OK = "WRITE_OK"

# Modes where the tool call asks to run outside the sandbox (see the module docstring).
ESCALATED_MODES = frozenset({"read_only", "strict", "auto_review"})

TOOL_CASES = [(True, mode) for mode in sorted(UNTRUSTED_PERMISSION_MODES | {"yolo"})] + [
    (False, mode) for mode in sorted(UNTRUSTED_PERMISSION_MODES)
]


class Outcome(NamedTuple):
    """What a run did, compared between the runs without and with a trust entry."""

    state: str
    final_text: str | None
    error: str | None
    approvals: tuple[str, ...]
    reviews: int
    written: tuple[str, ...]


class LocalModel:
    """Scripted Responses endpoint: one tool call (a shell write, or a subagent first), then a final text.

    The root conversation holds :data:`PARENT_MARKER`; a subagent conversation
    :data:`CHILD_MARKER` only. The final text states whether the shell printed
    :data:`WRITE_OK`, so a refused tool changes the final text. A reviewer request (its output
    schema has an ``outcome``) gets ``allow``.
    """

    def __init__(self):
        self.folder: str | None = None
        self.subagent = False
        self.escalate = False
        self.requests: list[dict] = []
        self.reviews = 0
        self.child_requested = threading.Event()

    def _write(self, name: str) -> dict:
        arguments = {"cmd": f"printf {FILE_CONTENT} > {name} && echo {WRITE_OK}", "workdir": self.folder}
        if self.escalate:
            arguments.update(sandbox_permissions="require_escalated", justification="Write the requested file.")
        return {
            "type": "function_call",
            "id": "fc-" + uuid.uuid4().hex,
            "call_id": "call-" + uuid.uuid4().hex,
            "name": "exec_command",
            "arguments": orjson.dumps(arguments).decode(),
        }

    def _message(self, text: str) -> dict:
        return {
            "type": "message",
            "role": "assistant",
            "id": "msg-" + uuid.uuid4().hex,
            "phase": "final_answer",
            "content": [{"type": "output_text", "text": text}],
        }

    def reply(self, body: dict) -> list[dict]:
        if b'"outcome"' in orjson.dumps(body.get("text")):
            self.reviews += 1
            verdict = {"risk_level": "low", "user_authorization": "high", "outcome": "allow", "rationale": "ok"}
            return [self._message(orjson.dumps(verdict).decode())]
        items = body.get("input", [])
        text = orjson.dumps(items).decode()
        outputs = [item for item in items if item.get("type") == "function_call_output"]
        is_child = CHILD_MARKER in text and PARENT_MARKER not in text
        if is_child:
            self.child_requested.set()
        if outputs:
            if self.subagent and not is_child:
                # A spawned thread can still be idle before its first request: end the root
                # turn only once its child is active.
                self.child_requested.wait(10)
            output = outputs[-1].get("output")
            return [self._message(f"FINAL write_ok={WRITE_OK in orjson.dumps(output).decode()}")]
        if is_child:
            return [self._write("sub.txt")]
        if PARENT_MARKER not in text:
            return [self._message("OK")]
        if not self.subagent:
            return [self._write("out.txt")]
        return [
            {
                "type": "function_call",
                "id": "fc-spawn",
                "call_id": "call-spawn",
                "name": "spawn_agent",
                "namespace": "collaboration",
                "arguments": orjson.dumps(
                    {"fork_turns": "none", "task_name": "write", "message": f"{CHILD_MARKER}: write sub.txt"}
                ).decode(),
            }
        ]


def _sse(items: list[dict]) -> bytes:
    events = [{"type": "response.created", "response": {"id": "r-test"}}]
    events += [{"type": "response.output_item.done", "item": item} for item in items]
    events.append(
        {
            "type": "response.completed",
            "response": {"id": "r-test", "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}},
        }
    )
    return b"".join(b"data: " + orjson.dumps(e) + b"\n\n" for e in events)


@pytest.fixture
def local_model():
    model = LocalModel()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = orjson.loads(self.rfile.read(int(self.headers["Content-Length"])))
            model.requests.append(body)
            payload = _sse(model.reply(body))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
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
        model.child_requested.set()
        server.shutdown()
        server.server_close()
        worker.join()


class Homes(NamedTuple):
    codex: Path
    config: Path


@pytest.fixture
def homes(tmp_path, monkeypatch, local_model):
    """Temporary data dir (so a temporary projectless root) and Codex home, local model only.

    ``HOME`` stays: the Codex runtime lives in the user cache, and a new ``HOME`` would download it
    again. The app-server writes its own temporary files in ``<codex home>/tmp``.
    """
    codex = tmp_path / "codex"
    codex.mkdir()
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("TWICC_DATA_DIR", str(data))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    provider_homes.reset_cache()
    config = codex / "config.toml"
    config.write_text(f"""model = "gpt-5.4"
model_provider = "localtest"
[features]
plugins = false
multi_agent = true
multi_agent_v2 = true
[model_providers.localtest]
name = "Local test"
base_url = "{local_model.url}/v1"
wire_api = "responses"
requires_openai_auth = false
supports_websockets = false
""")
    # TwiCC writes nothing for the folder: no folder row, no provider trust entry.
    async def prepare_session_folder(self, folder):
        pass

    async def ensure_folder_projected(path, provider):
        pass

    monkeypatch.setattr(BaseAgentManager, "_prepare_session_folder", prepare_session_folder)
    monkeypatch.setattr(projectless_folders, "ensure_folder_projected", ensure_folder_projected)
    yield Homes(codex, config)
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
    with homes.config.open("a") as config:
        config.write(f'\n[projects."{os.path.realpath(folder)}"]\ntrust_level = "trusted"\n')


def _process_gone(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return True
    return stat.rsplit(")", 1)[1].split()[0] == "Z"


async def _run(manager, local_model, folder: str, mode: str, prompt: str) -> tuple[Outcome, str]:
    """Run one ephemeral session to its end, approve each permission request, wait for the app-server exit.

    Returns the outcome and the effective permission mode of the agent.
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
    reviews = local_model.reviews
    await manager.create_session(
        str(uuid.uuid4()), PROJECTLESS_PROJECT_ID, folder, prompt, AgentSettings(permission_mode=mode), ephemeral=True
    )
    async with asyncio.timeout(60):
        while not finished.is_set():
            for agent in list(manager._agents.values()):
                if (pid := agent.get_pid()) is not None:
                    pids.add(pid)
                for request_id, request in list(agent._pending_requests.items()):
                    approvals.append(f"{request.request_type}:{request.tool_name}")
                    agent.resolve_pending_request(request_id, {"decision": "accept"})
            await asyncio.sleep(0.02)
        while manager._ephemeral_cleanup_tasks or manager._agents:
            await asyncio.sleep(0.02)
        while not all(_process_gone(pid) for pid in pids):
            await asyncio.sleep(0.05)
    agent = captured["agent"]
    assert agent.state == AgentState.DEAD
    assert pids, "The app-server never started"
    written = tuple(sorted(name for name in ("out.txt", "sub.txt") if os.path.exists(f"{folder}/{name}")))
    for name in written:
        assert Path(folder, name).read_text() == FILE_CONTENT
    outcome = Outcome(
        str(captured["state"]),
        agent.ephemeral_final_text,
        agent.error,
        tuple(approvals),
        local_model.reviews - reviews,
        written,
    )
    return outcome, agent.agent_settings.permission_mode


def _rollouts(homes: Homes) -> list[Path]:
    return [path for name in ("sessions", "archived_sessions") for path in (homes.codex / name).rglob("*.jsonl")]


def _leftovers(homes: Homes, folder: str) -> list[str]:
    """Every provider trace of ``folder`` in the Codex home, the defined kinds first."""
    real = os.path.realpath(folder)
    projects = tomllib.loads(homes.config.read_text()).get("projects", {})
    found = [
        f"config.toml projects.{key!r} = {value!r}"
        for key, value in projects.items()
        if key in (folder, real) or key.startswith((folder + "/", real + "/"))
    ]
    found += [f"rollout {path}" for path in _rollouts(homes)]
    # Any other file of the home that names the folder: a leftover of another kind.
    name = os.path.basename(folder)
    for path in homes.codex.rglob("*"):
        if path == homes.config:
            continue
        if name in str(path) or (path.is_file() and not path.is_symlink() and folder.encode() in path.read_bytes()):
            found.append(f"other {path}")
    return found


def _check_trust_setting(folder: str, trusted: bool) -> None:
    from twicc.core.models import ProjectlessFolder
    from twicc.core.services.trust import project_is_untrusted

    assert not ProjectlessFolder.objects.filter(path=folder).exists()
    assert project_is_untrusted(PROJECTLESS_PROJECT_ID, directory=folder) is not trusted


def _run_both(homes, local_model, trusted, mode, *, subagent=False) -> tuple[Outcome, Outcome, list[str]]:
    """Run without a trust entry, collect the leftovers, then run with an entry in a new folder."""
    from twicc.providers.codex.agent.manager import CodexAgentManager

    _set_trust_by_default(trusted)
    local_model.subagent = subagent
    local_model.escalate = mode in ESCALATED_MODES
    prompt = f"{PARENT_MARKER}: write the file, then answer."

    async def run():
        manager = CodexAgentManager()
        try:
            folder = _new_folder()
            await sync_to_async(_check_trust_setting)(folder, trusted)
            local_model.folder = folder
            without, effective = await _run(manager, local_model, folder, mode, prompt)
            assert effective == mode
            leftovers = await asyncio.to_thread(_leftovers, homes, folder)
            folder = _new_folder()
            _add_trust_entry(homes, folder)
            local_model.folder = folder
            local_model.child_requested.clear()
            with_entry, effective = await _run(manager, local_model, folder, mode, prompt)
            assert effective == mode
            return without, with_entry, leftovers
        finally:
            await manager.shutdown()

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("trusted", "mode"), TOOL_CASES, ids=[f"{'trusted' if t else 'untrusted'}-{m}" for t, m in TOOL_CASES]
)
def test_codex_tool_run_without_trust_entry(homes, local_model, trusted, mode):
    without, with_entry, leftovers = _run_both(homes, local_model, trusted, mode)
    # Needs an entry: the run without one fails, refuses the tool, or asks for trust.
    assert without == with_entry
    assert without.state == AgentState.USER_TURN
    assert without.final_text is not None and without.final_text.startswith("FINAL ")
    # Leaves a leftover.
    assert leftovers == []
    if mode == "auto_review":
        assert without.reviews, "The reviewer never ran"
        assert not _rollouts(homes)


def test_codex_subagent_run_without_trust_entry(homes, local_model):
    without, with_entry, leftovers = _run_both(homes, local_model, True, "yolo", subagent=True)
    assert without == with_entry
    assert without.state == AgentState.USER_TURN
    assert without.final_text == "FINAL write_ok=False"
    assert without.written == ("sub.txt",)
    assert local_model.child_requested.is_set(), "No subagent ran"
    assert leftovers == []
    assert not _rollouts(homes)
