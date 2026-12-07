"""Shared driver of the ephemeral projectless integration tests (Claude Code and Codex).

Each provider module brings its local model, its homes and its leftover scan. This module runs
the ephemeral session through the real manager in a new folder under a temporary projectless
root, with the TwiCC hooks that write trust for the folder patched out, and compares a run
without a trust entry with a run with one.
"""

import asyncio
import os
import re
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NamedTuple, Protocol

import orjson
from asgiref.sync import sync_to_async

from twicc.agent import AgentState
from twicc.agent.base_manager import BaseAgentManager
from twicc.core.services import projectless_folders
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.providers.helpers import AgentSettings

PARENT_MARKER = "PARENT_MARKER"
CHILD_MARKER = "CHILD_MARKER"
FILE_CONTENT = "WRITTEN_BY_THE_RUN"
PROMPT = f"{PARENT_MARKER}: write the file, then answer."
# A shell command that prints the ephemeral run marker as the tool sees it, then as a process two
# shells deeper sees it (design 2026-12-06 §4.4: every process of the run inherits the marker).
MARKER_COMMAND = (
    'echo "direct=$(printenv TWICC_EPHEMERAL_RUN)"; '
    'sh -c "sh -c \'echo nested=\\$(printenv TWICC_EPHEMERAL_RUN)\'"'
)


def marker_report(output: str) -> str:
    """The final text of a marker run: the ``direct=`` and ``nested=`` values that the command printed."""
    return "FINAL " + " ".join(f"{name}={value}" for name, value in re.findall(r"\b(direct|nested)=(\S*)", output))


class Outcome(NamedTuple):
    """What a run did, compared between the runs without and with a trust entry.

    ``extras`` holds the provider's own observations (for example the reviewer requests of Codex).
    """

    state: str
    final_text: str | None
    error: str | None
    approvals: tuple[str, ...]
    written: tuple[str, ...]
    extras: tuple = ()


class LocalModel(Protocol):
    """What the driver needs from a provider's scripted model."""

    def start_run(self, folder: str) -> None:
        """Point the model at the folder of the next run and reset its per-run state."""


def trust_cases(untrusted_modes: frozenset[str], trusted_only_mode: str) -> tuple[list, list[str]]:
    """The ``(trusted, mode)`` cases and their ids: every mode the trust allows."""
    cases = [(True, mode) for mode in sorted(untrusted_modes | {trusted_only_mode})]
    cases += [(False, mode) for mode in sorted(untrusted_modes)]
    return cases, [f"{'trusted' if trusted else 'untrusted'}-{mode}" for trusted, mode in cases]


@contextmanager
def serve_model(handle: Callable[[str, dict], tuple[bytes, str]]) -> Iterator[str]:
    """Serve ``handle(path, body) -> (payload, content type)`` on loopback; yield the base URL."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = orjson.loads(self.rfile.read(int(self.headers["Content-Length"])))
            payload, content_type = handle(self.path, body)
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
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def patch_folder_hooks(monkeypatch) -> None:
    """TwiCC writes nothing for the folder: no folder row, no provider trust entry."""

    async def prepare_session_folder(self, folder):
        pass

    async def ensure_folder_projected(path, provider):
        pass

    monkeypatch.setattr(BaseAgentManager, "_prepare_session_folder", prepare_session_folder)
    monkeypatch.setattr(projectless_folders, "ensure_folder_projected", ensure_folder_projected)


def set_trust_by_default(trusted: bool) -> None:
    from twicc.synced_settings import read_synced_settings, write_synced_settings

    write_synced_settings({**read_synced_settings(), projectless_folders.TRUST_BY_DEFAULT_SETTING: trusted})


def new_folder() -> str:
    """A new empty session folder under the temporary projectless root, named by the real rule."""
    os.makedirs(projectless_root(), exist_ok=True)
    folder = projectless_folders.reserve_session_folder()
    os.mkdir(folder)
    return folder


def check_trust_setting(folder: str, trusted: bool) -> None:
    """The folder has no row: its trust is the global setting."""
    from twicc.core.models import ProjectlessFolder
    from twicc.core.services.trust import project_is_untrusted

    assert not ProjectlessFolder.objects.filter(path=folder).exists(), f"{folder} has a ProjectlessFolder row"
    untrusted = project_is_untrusted(PROJECTLESS_PROJECT_ID, directory=folder)
    assert untrusted is not trusted, f"{folder}: untrusted={untrusted}, expected trusted={trusted}"


def process_gone(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return True
    return stat.rsplit(")", 1)[1].split()[0] == "Z"


async def run_once(
    manager, folder: str, mode: str, *, allow: Any, extras: Callable[[], tuple]
) -> tuple[Outcome, str, str]:
    """Run one ephemeral session to its end, approve each permission request, wait for the process exit.

    ``allow`` is the provider's approval value. Returns the outcome, the effective permission mode
    of the agent after its start, and the draft session id.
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
    try:
        await manager.create_session(
            session_id, PROJECTLESS_PROJECT_ID, folder, PROMPT, AgentSettings(permission_mode=mode), ephemeral=True
        )
        async with asyncio.timeout(60):
            while not finished.is_set():
                for agent in list(manager._agents.values()):
                    if (pid := agent.get_pid()) is not None:
                        pids.add(pid)
                    for request_id, request in list(agent._pending_requests.items()):
                        approvals.append(f"{request.request_type}:{request.tool_name}")
                        agent.resolve_pending_request(request_id, allow)
                await asyncio.sleep(0.02)
            while manager._ephemeral_cleanup_tasks or manager._agents:
                await asyncio.sleep(0.02)
            while not all(process_gone(pid) for pid in pids):
                await asyncio.sleep(0.05)
    finally:
        # The class method again: a later run wraps it once more, never a wrapper.
        del manager._complete_ephemeral
    agent = captured["agent"]
    assert agent.state == AgentState.DEAD, f"agent state {agent.state} after the run"
    assert pids, "The provider process never started"
    written = tuple(sorted(name for name in ("out.txt", "sub.txt") if os.path.exists(f"{folder}/{name}")))
    for name in written:
        content = Path(folder, name).read_text()
        assert content == FILE_CONTENT, f"{name} holds {content!r}"
    outcome = Outcome(
        str(captured["state"]), agent.ephemeral_final_text, agent.error, tuple(approvals), written, extras()
    )
    return outcome, agent.agent_settings.permission_mode, session_id


def run_both(
    manager_class,
    local_model: LocalModel,
    trusted: bool,
    mode: str,
    *,
    allow: Any,
    add_trust_entry: Callable[[str], None],
    leftovers: Callable[[str, str], list[str]],
    extras: Callable[[], tuple] = tuple,
) -> tuple[Outcome, Outcome, list[str]]:
    """Run without a trust entry, collect the leftovers, then run with an entry in a new folder.

    ``leftovers(folder, session_id)`` scans the provider files after the first run.
    ``add_trust_entry(folder)`` writes the provider's trust entry before the second run. Both
    runs must keep the requested permission mode.
    """
    set_trust_by_default(trusted)

    async def run():
        manager = manager_class()
        try:
            folder = await asyncio.to_thread(new_folder)
            await sync_to_async(check_trust_setting)(folder, trusted)
            local_model.start_run(folder)
            without, effective, session_id = await run_once(manager, folder, mode, allow=allow, extras=extras)
            assert effective == mode, f"effective mode {effective!r} without an entry, requested {mode!r}"
            found = await asyncio.to_thread(leftovers, folder, session_id)
            folder = await asyncio.to_thread(new_folder)
            add_trust_entry(folder)
            local_model.start_run(folder)
            with_entry, effective, _ = await run_once(manager, folder, mode, allow=allow, extras=extras)
            assert effective == mode, f"effective mode {effective!r} with an entry, requested {mode!r}"
            return without, with_entry, found
        finally:
            await manager.shutdown()

    return asyncio.run(run())


def run_single(
    manager_class, local_model: LocalModel, mode: str, *, allow: Any, extras: Callable[[], tuple] = tuple
) -> Outcome:
    """Run once in a new trusted folder; the requested permission mode must stay."""
    set_trust_by_default(True)

    async def run():
        manager = manager_class()
        try:
            folder = await asyncio.to_thread(new_folder)
            local_model.start_run(folder)
            outcome, effective, _ = await run_once(manager, folder, mode, allow=allow, extras=extras)
            assert effective == mode, f"effective mode {effective!r}, requested {mode!r}"
            return outcome
        finally:
            await manager.shutdown()

    return asyncio.run(run())
