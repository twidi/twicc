"""Codex facts for an ephemeral run in a projectless folder with no trust entry.

Real bundled app-server through the SDK path TwiCC uses (``CodexAgentManager.create_session``
with ``ephemeral=True``), a local model endpoint and temporary homes: no account, no remote
call. Opt in with ``TWICC_CODEX_INTEGRATION=1`` (the Codex runtime must be downloaded).

The shared driver is :mod:`tests.ephemeral_projectless_helpers`. TwiCC writes nothing for the
folder here: ``_prepare_session_folder`` and ``ensure_folder_projected`` are no-ops, so the
folder has no ``ProjectlessFolder`` row and no ``projects."<folder>"``
entry in ``config.toml``. The agent reads the global setting ``projectlessTrustByDefault``
for its trust clamp. Each case runs twice: without and with a trust entry for its folder, and
the two outcomes must be equal.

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
  that names the folder. The scan covers the Codex home only (the app-server writes its own
  temporary files in ``<codex home>/tmp``): the process ``TMPDIR`` and the real ``HOME`` are not
  scanned.
"""

import os
import threading
import tomllib
import uuid
from functools import partial
from pathlib import Path
from typing import NamedTuple

import orjson
import pytest

from tests.ephemeral_projectless_helpers import (
    CHILD_MARKER,
    FILE_CONTENT,
    MARKER_COMMAND,
    PARENT_MARKER,
    Outcome,
    marker_report,
    patch_folder_hooks,
    run_both,
    run_single,
    serve_model,
    trust_cases,
)
from twicc import provider_homes
from twicc.agent import AgentState
from twicc.providers.codex.constants import UNTRUSTED_PERMISSION_MODES
from twicc.providers.codex.runtime import is_runtime_ready

pytestmark = [
    pytest.mark.skipif(
        os.environ.get("TWICC_CODEX_INTEGRATION") != "1" or not is_runtime_ready(),
        reason="requires TWICC_CODEX_INTEGRATION=1 and the downloaded Codex runtime",
    ),
    pytest.mark.django_db(transaction=True),
]

WRITE_OK = "WRITE_OK"

# Modes where the tool call asks to run outside the sandbox (see the module docstring).
ESCALATED_MODES = frozenset({"read_only", "strict", "auto_review"})

TOOL_CASES, TOOL_CASE_IDS = trust_cases(UNTRUSTED_PERMISSION_MODES, "yolo")


class LocalModel:
    """Scripted Responses endpoint: one tool call (a shell write, or a subagent first), then a final text.

    The root conversation holds :data:`PARENT_MARKER`; a subagent conversation
    :data:`CHILD_MARKER` only. The final text states whether the shell printed
    :data:`WRITE_OK`, so a refused tool changes the final text. A reviewer request (its output
    schema has an ``outcome``) gets ``allow``. With ``marker`` set, the shell call runs
    :data:`MARKER_COMMAND`, and the final text reports the marker values it printed.
    """

    def __init__(self):
        self.folder: str | None = None
        self.subagent = False
        self.escalate = False
        self.marker = False
        self.reviews = 0
        # Set once the child's shell write has run: the root turn ends only after it.
        self.child_wrote = threading.Event()
        # Never reset: a timed-out wait in any run of the test fails it.
        self.child_wait_timed_out = False

    def start_run(self, folder: str) -> None:
        self.folder = folder
        self.reviews = 0
        self.child_wrote.clear()

    def _write(self, name: str) -> dict:
        command = MARKER_COMMAND if self.marker else f"printf {FILE_CONTENT} > {name} && echo {WRITE_OK}"
        arguments = {"cmd": command, "workdir": self.folder}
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
        if outputs:
            if is_child:
                self.child_wrote.set()
            elif self.subagent:
                # The root turn ends only once its child's write has run: at the end of the root
                # turn the run ends, and its cleanup stops the process.
                self.child_wait_timed_out |= not self.child_wrote.wait(10)
            output = outputs[-1].get("output")
            if self.marker:
                return [self._message(marker_report(_output_text(output)))]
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

    def handle(self, path: str, body: dict) -> tuple[bytes, str]:
        return _sse(self.reply(body)), "text/event-stream"


def _output_text(output) -> str:
    """The text of a ``function_call_output``: a string, or a list of content items."""
    if isinstance(output, str):
        return output
    return "".join(item.get("text", "") for item in output or () if isinstance(item, dict))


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
    with serve_model(model.handle) as url:
        model.url = url
        try:
            yield model
        finally:
            # Release a root request still waiting, before the server joins its threads.
            model.child_wrote.set()


class Homes(NamedTuple):
    codex: Path
    config: Path


@pytest.fixture
def homes(tmp_path, monkeypatch, local_model):
    """Temporary data dir (so a temporary projectless root) and Codex home, local model only.

    The inherited ``CODEX*`` / ``OPENAI*`` variables go: a suite run from a Codex session would pass
    its own sandbox and thread variables to the app-server. The runtime needs only ``CODEX_HOME``,
    set below. ``HOME`` stays: the Codex runtime lives in the user cache, and a new ``HOME`` would
    download it again. The app-server writes its own temporary files in ``<codex home>/tmp``.
    """
    for key in list(os.environ):
        if key.startswith(("CODEX", "OPENAI")):
            monkeypatch.delenv(key)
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
    patch_folder_hooks(monkeypatch)
    yield Homes(codex, config)
    provider_homes.reset_cache()


def _add_trust_entry(homes: Homes, folder: str) -> None:
    with homes.config.open("a") as config:
        config.write(f'\n[projects."{os.path.realpath(folder)}"]\ntrust_level = "trusted"\n')


def _rollouts(homes: Homes) -> list[Path]:
    return [path for name in ("sessions", "archived_sessions") for path in (homes.codex / name).rglob("*.jsonl")]


def _leftovers(homes: Homes, folder: str, session_id: str) -> list[str]:
    """Every provider trace of ``folder`` in the Codex home, the defined kinds first.

    ``session_id`` (the draft id) appears nowhere: Codex mints its own thread id.
    """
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


def _run_both(homes, local_model, trusted, mode) -> tuple[Outcome, Outcome, list[str]]:
    from twicc.providers.codex.agent.manager import CodexAgentManager

    local_model.escalate = mode in ESCALATED_MODES
    return run_both(
        CodexAgentManager,
        local_model,
        trusted,
        mode,
        allow={"decision": "accept"},
        add_trust_entry=partial(_add_trust_entry, homes),
        leftovers=partial(_leftovers, homes),
        extras=lambda: (("reviews", local_model.reviews),),
    )


@pytest.mark.parametrize(("trusted", "mode"), TOOL_CASES, ids=TOOL_CASE_IDS)
def test_codex_tool_run_without_trust_entry(homes, local_model, trusted, mode):
    without, with_entry, leftovers = _run_both(homes, local_model, trusted, mode)
    # Needs an entry: the run without one fails, refuses the tool, or asks for trust.
    assert without == with_entry
    assert without.state == AgentState.USER_TURN
    assert without.final_text is not None and without.final_text.startswith("FINAL ")
    # Leaves a leftover.
    assert leftovers == []
    if mode == "auto_review":
        assert dict(without.extras)["reviews"], "The reviewer never ran"
        assert not _rollouts(homes)


def test_codex_subagent_run_without_trust_entry(homes, local_model):
    local_model.subagent = True
    without, with_entry, leftovers = _run_both(homes, local_model, True, "yolo")
    assert without == with_entry
    assert without.state == AgentState.USER_TURN
    assert without.final_text == "FINAL write_ok=False"
    assert without.written == ("sub.txt",)
    assert local_model.child_wrote.is_set(), "No subagent wrote"
    assert not local_model.child_wait_timed_out, "The root turn waited 10 s for its child"
    assert leftovers == []
    assert not _rollouts(homes)


@pytest.mark.parametrize(
    "policy",
    [
        None,
        'inherit = "core"',
        'inherit = "none"',
        'include_only = ["PATH", "HOME"]',
        'filters = { PATH = "include", HOME = "include" }',
    ],
    ids=["default-policy", "inherit-core", "inherit-none", "include-only", "filters-include"],
)
def test_shell_command_sees_the_marker(homes, local_model, monkeypatch, policy):
    """The run's shell, and a process two shells deeper, see ``TWICC_EPHEMERAL_RUN=1`` (design §4.4).

    A user ``shell_environment_policy`` that passes less keeps the marker: an ``inherit`` that
    drops it (``core``, ``none``), or an include list (``include_only`` or ``filters``), which
    Codex applies after ``set``. TwiCC sets the marker through the policy and adds it to the
    include list.
    """
    from twicc.providers.codex.agent.manager import CodexAgentManager

    # The marker comes from the agent config, never from the test process.
    monkeypatch.delenv("TWICC_EPHEMERAL_RUN", raising=False)
    if policy is not None:
        with homes.config.open("a") as config:
            config.write(f"\n[shell_environment_policy]\n{policy}\n")
    local_model.marker = True
    outcome = run_single(CodexAgentManager, local_model, "yolo", allow={"decision": "accept"})
    assert outcome.state == AgentState.USER_TURN
    assert outcome.final_text == "FINAL direct=1 nested=1"
