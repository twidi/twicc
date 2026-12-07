"""Shared driver of the ephemeral projectless integration tests (Claude Code and Codex).

Each provider module brings its local model, its homes and its leftover scan. This module runs
the ephemeral session through the real manager in a new folder under a temporary projectless
root, with the TwiCC hooks that write trust for the folder patched out, and compares a run
without a trust entry with a run with one.

The end-to-end cases go through the creation service instead (:func:`run_created`): the WS path
of the interface (case A) or the drop path of an agent, with the real manager of the registry,
the real temporary folder and the real folder decision after the run.
"""

import asyncio
import os
import re
import shlex
import sys
import threading
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NamedTuple, Protocol

import orjson
from asgiref.sync import sync_to_async

from twicc.agent import AgentState
from twicc.agent.base_manager import BaseAgentManager
from twicc.core.enums import Provider
from twicc.core.services import projectless_folders, temporary_folder_cleanup
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.providers.helpers import AgentSettings

PARENT_MARKER = "PARENT_MARKER"
CHILD_MARKER = "CHILD_MARKER"
FILE_CONTENT = "WRITTEN_BY_THE_RUN"
PROMPT = f"{PARENT_MARKER}: write the file, then answer."
# The prompt of a recorded session that a run starts from its shell.
NESTED_MARKER = "NESTED_MARKER"
NESTED_PROMPT = f"{NESTED_MARKER}: answer."
# The refusal code of the TwiCC CLI in a process of an ephemeral run (design §4.4).
CLI_REFUSAL_CODE = "ephemeral_caller_unsupported"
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


class Finished(NamedTuple):
    """The end of a run: the agent, the state its result was emitted in, the approved requests."""

    agent: Any
    state: str
    approvals: tuple[str, ...]


# The time budget of one run in :func:`drive_run`, below the 120 s limit of a test. A run takes
# a few seconds; a recorded session started from the run's shell adds a few more.
RUN_BUDGET_SECONDS = 90
# The budget of each of the two runs of :func:`run_both`: their sum stays below the test limit.
RUN_BOTH_BUDGET_SECONDS = 50


async def drive_run(
    manager, start: Callable[[], Awaitable[None]], *, allow: Any, budget: float = RUN_BUDGET_SECONDS
) -> Finished:
    """Call ``start()``, then drive the ephemeral run it starts to its end, within ``budget`` seconds.

    Approves each permission request with ``allow`` (the provider's approval value), waits for the
    run's result, for the agent cleanup, for the provider process exit, then for the temporary
    folder decisions of the run end (tracked tasks, never a blind sleep).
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
    try:
        await start()
        async with asyncio.timeout(budget):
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
            await temporary_folder_cleanup.drain()
    finally:
        # The class method again: a later run wraps it once more, never a wrapper.
        del manager._complete_ephemeral
    agent = captured["agent"]
    assert agent.state == AgentState.DEAD, f"agent state {agent.state} after the run"
    assert pids, "The provider process never started"
    return Finished(agent, str(captured["state"]), tuple(approvals))


async def run_once(
    manager, folder: str, mode: str, *, allow: Any, extras: Callable[[], tuple], budget: float = RUN_BUDGET_SECONDS
) -> tuple[Outcome, str, str]:
    """Run one ephemeral session to its end in ``folder``, through the manager directly.

    ``allow`` is the provider's approval value. Returns the outcome, the effective permission mode
    of the agent after its start, and the draft session id.
    """
    session_id = str(uuid.uuid4())

    async def start():
        await manager.create_session(
            session_id, PROJECTLESS_PROJECT_ID, folder, PROMPT, AgentSettings(permission_mode=mode), ephemeral=True
        )

    end = await drive_run(manager, start, allow=allow, budget=budget)
    written = tuple(sorted(name for name in ("out.txt", "sub.txt") if os.path.exists(f"{folder}/{name}")))
    for name in written:
        content = Path(folder, name).read_text()
        assert content == FILE_CONTENT, f"{name} holds {content!r}"
    outcome = Outcome(end.state, end.agent.ephemeral_final_text, end.agent.error, end.approvals, written, extras())
    return outcome, end.agent.agent_settings.permission_mode, session_id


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
            without, effective, session_id = await run_once(
                manager, folder, mode, allow=allow, extras=extras, budget=RUN_BOTH_BUDGET_SECONDS
            )
            assert effective == mode, f"effective mode {effective!r} without an entry, requested {mode!r}"
            found = await asyncio.to_thread(leftovers, folder, session_id)
            folder = await asyncio.to_thread(new_folder)
            add_trust_entry(folder)
            local_model.start_run(folder)
            with_entry, effective, _ = await run_once(
                manager, folder, mode, allow=allow, extras=extras, budget=RUN_BOTH_BUDGET_SECONDS
            )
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


def twicc_cli_command() -> str:
    """A TwiCC CLI command with the test's own interpreter (an absolute path).

    ``uv run`` would find no project in the session folder.
    """
    return shlex.join([sys.executable, "-m", "twicc", "whoami"])


class Created(NamedTuple):
    """A run started by the creation service, after its end and its folder decision."""

    session_id: str  # the draft id
    folder: str | None  # the new folder the creation reserved, if any
    state: str
    final_text: str | None
    error: str | None
    approvals: tuple[str, ...]


def run_created(
    monkeypatch,
    provider: Provider,
    local_model: LocalModel,
    payload: dict,
    *,
    agent_creation: bool,
    allow: Any,
) -> Created:
    """Create an ephemeral session through the creation service and drive it to its end.

    ``agent_creation`` picks the drop path of an agent (``create_session_from_drop_payload``);
    otherwise the WS path of the interface (``allow_ephemeral=True``). The real manager of the
    registry runs the session. A new folder that the creation reserves is reported to the local
    model (``start_run``) before the start; for a run in an existing directory, the test calls
    ``start_run`` itself. ``payload`` adds to (or overrides) the session id, the provider, the
    prompt, the empty layout and the ephemeral flag.
    """
    from twicc.agent import registry as registry_module
    from twicc.core.services import session_creation
    from twicc.providers import db_writer
    from twicc.providers import state as provider_state

    reserved: list[str] = []
    real_reserve = session_creation.reserve_session_folder

    def reserve_and_report() -> str:
        folder = real_reserve()
        reserved.append(folder)
        local_model.start_run(folder)
        return folder

    monkeypatch.setattr(session_creation, "reserve_session_folder", reserve_and_report)
    monkeypatch.setitem(provider_state._states, provider, provider_state.ProviderState.RUNNING)
    registry = registry_module.AgentManagerRegistry()
    monkeypatch.setattr(registry_module, "_registry", registry)
    session_id = str(uuid.uuid4())
    data = {
        "session_id": session_id,
        "provider": provider.value,
        "text": PROMPT,
        "layout": {},
        "ephemeral": True,
        **payload,
    }

    async def start():
        if agent_creation:
            result = await session_creation.create_session_from_drop_payload(data)
        else:
            result = await session_creation.create_session_from_payload(data, allow_ephemeral=True)
        assert result.success, f"Creation refused: {result.errors}"

    async def run():
        db_writer.start_db_writer()
        try:
            return await drive_run(registry.get(provider), start, allow=allow)
        finally:
            for known in registry.PROVIDER_MANAGERS:
                await registry.get(known).shutdown()
            await db_writer.stop_db_writer()

    end = asyncio.run(run())
    return Created(
        session_id,
        reserved[0] if reserved else None,
        end.state,
        end.agent.ephemeral_final_text,
        end.agent.error,
        end.approvals,
    )


def check_folder_deleted(folder: str) -> None:
    """The run's temporary folder is gone, with no row and no list entry (scenarios 1, 2)."""
    from twicc.core.models import ProjectlessFolder
    from twicc.core.services import temporary_folders

    assert not os.path.lexists(folder), f"{folder} still exists after the run"
    assert not ProjectlessFolder.objects.filter(path=folder).exists(), f"{folder} has a ProjectlessFolder row"
    assert not temporary_folders.is_temporary(folder), f"{folder} is still listed as temporary"


def check_folder_normal(folder: str) -> None:
    """A recorded session used the run's folder: it stays, as a normal folder (scenarios 11, 12)."""
    from twicc.core.models import ProjectlessFolder
    from twicc.core.services import temporary_folders

    assert os.path.isdir(folder), f"{folder} was deleted after the run"
    assert ProjectlessFolder.objects.filter(path=folder).exists(), f"{folder} has no ProjectlessFolder row"
    assert not temporary_folders.is_temporary(folder), f"{folder} is still listed as temporary"


def run_case_a(monkeypatch, provider: Provider, local_model: LocalModel, mode: str, *, allow: Any) -> Created:
    """Case A of the design: the interface creates a projectless ephemeral session in ``mode``.

    The global trust setting is on, so every mode is allowed. The run ends in ``USER_TURN`` in a
    new temporary folder.
    """
    set_trust_by_default(True)
    created = run_created(
        monkeypatch, provider, local_model, {"project_id": PROJECTLESS_PROJECT_ID, "permission_mode": mode},
        agent_creation=False, allow=allow,
    )
    assert created.state == AgentState.USER_TURN, created
    assert created.folder is not None, "The creation reserved no folder"
    return created


def registered_project(directory: Path, local_model: LocalModel) -> str:
    """Register ``directory`` (created here) as a project, point the local model at it; return its id."""
    from twicc.core.models import Project
    from twicc.paths import path_to_project_id

    directory.mkdir()
    project_id = path_to_project_id(str(directory))
    Project.objects.create(id=project_id, directory=str(directory))
    local_model.start_run(str(directory))
    return project_id
