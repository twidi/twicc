"""Jobs that wait on an external party never hold a thread of asyncio's default executor.

The default executor (``asyncio.to_thread``, ``run_in_executor(None, ...)``) has
``min(32, CPUs + 4)`` threads for the whole process. A job that waits for
another party (an in-process CLI command polling a reply, a remote host, a
process exit) runs on a dedicated ``twicc.blocking_waits`` pool instead, so it
can never queue the short jobs of the rest of TwiCC behind it.
"""

from __future__ import annotations

import ast
import asyncio
import contextvars
import gc
import threading
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest

import twicc
from twicc.blocking_waits import CODEX_WAITS, COMMAND_WAITS, DNS_WAITS, EXTERNAL_WAITS, REPLY_WAITS, WaitPool

from tests.executor_helpers import WAIT_TIMEOUT, RecordingDefaultExecutor
from tests.kept_source_scans import KeptScans


_request_tag: contextvars.ContextVar[str] = contextvars.ContextVar("_request_tag", default="unset")


def test_a_wait_pool_runs_the_job_on_its_own_threads_with_the_caller_context() -> None:
    pool = WaitPool("test-wait-pool", max_workers=2)

    def job(value: int) -> tuple[str, str, int]:
        return threading.current_thread().name, _request_tag.get(), value * 2

    async def scenario() -> tuple[tuple[str, str, int], list[str]]:
        default = RecordingDefaultExecutor()
        asyncio.get_running_loop().set_default_executor(default)
        _request_tag.set("caller")
        return await pool.run(job, 21), default.jobs

    (thread_name, tag, value), default_jobs = asyncio.run(scenario())
    assert thread_name.startswith("test-wait-pool")
    assert (tag, value) == ("caller", 42)
    assert default_jobs == []


def test_a_wait_pool_raises_the_job_exception() -> None:
    pool = WaitPool("test-wait-pool-error", max_workers=1)

    def job() -> None:
        raise LookupError("boom")

    with pytest.raises(LookupError, match="boom"):
        asyncio.run(pool.run(job))


def test_slow_dns_lookups_never_delay_the_stop_paths() -> None:
    """Aborted artifact fetches to slow-DNS hosts fill the DNS pool only: agent kills and stop-time
    joins (``EXTERNAL_WAITS``) still run at once."""
    release = threading.Event()

    async def scenario() -> str:
        lookups = [asyncio.ensure_future(DNS_WAITS.run(release.wait, WAIT_TIMEOUT))
                   for _ in range(DNS_WAITS.max_workers + 4)]
        try:
            return await asyncio.wait_for(EXTERNAL_WAITS.run(lambda: "killed"), 2)
        finally:
            release.set()
            await asyncio.gather(*lookups)

    assert asyncio.run(scenario()) == "killed"


def test_a_wait_pool_thread_never_serves_two_event_loops() -> None:
    """Like the default executor: thread-local state (a Django connection) stays with its loop,
    and the threads of a finished loop end."""
    pool = WaitPool("test-wait-pool-loops", max_workers=1)

    def current_thread() -> threading.Thread:
        return threading.current_thread()

    first = asyncio.run(pool.run(current_thread))
    second = asyncio.run(pool.run(current_thread))

    assert first is not second
    gc.collect()   # the first loops are gone: their executors too
    first.join(WAIT_TIMEOUT)
    second.join(WAIT_TIMEOUT)
    assert [first.is_alive(), second.is_alive()] == [False, False]


def test_full_wait_pools_leave_the_default_executor_free() -> None:
    """Waits that fill their own pool do not delay a short ``to_thread`` job."""
    pool = WaitPool("test-wait-pool-full", max_workers=2)
    release = threading.Event()

    async def scenario() -> str:
        asyncio.get_running_loop().set_default_executor(RecordingDefaultExecutor(max_workers=1))
        waits = [asyncio.ensure_future(pool.run(release.wait, 10)) for _ in range(3)]
        try:
            return await asyncio.wait_for(asyncio.to_thread(lambda: "done"), 2)
        finally:
            release.set()
            await asyncio.gather(*waits)

    assert asyncio.run(scenario()) == "done"


# ---------------------------------------------------------------------------
# Every long wait of TwiCC runs on its pool
# ---------------------------------------------------------------------------


class _Recorder:
    """Stands for the blocking function of a site: records the thread that runs it."""

    def __init__(self, result=None) -> None:
        self.threads: list[str] = []
        self.result = result

    def __call__(self, *args, **kwargs):
        self.threads.append(threading.current_thread().name)
        return self.result


def _run_mcp_command(monkeypatch, recorder: _Recorder) -> None:
    from twicc.mcp import server
    from twicc.mcp.dispatch import prepare_tool
    from twicc.mcp.tools import tools_by_name
    from twicc.rpc.invoker import InvocationResult

    recorder.result = InvocationResult(0, {}, None)
    monkeypatch.setattr(server, "_run_invoke", recorder)
    prepared = prepare_tool("workspaces", {}, registry=tools_by_name(), external=False)
    asyncio.run(server.execute_prepared(prepared, session_id=None))


def _run_rpc_command(monkeypatch, recorder: _Recorder) -> None:
    from django.test import RequestFactory

    from twicc.rpc import views
    from twicc.rpc.invoker import InvocationResult

    recorder.result = InvocationResult(0, {}, None)
    monkeypatch.setattr(views, "_run_invoke", recorder)
    request = RequestFactory().post("/rpc/workspaces", data=b"{}", content_type="application/json")
    response = asyncio.run(views.dispatch(request, "workspaces"))
    assert response.status_code == 200


def _run_codex_usage(monkeypatch, recorder: _Recorder) -> None:
    from twicc.providers.codex import usage

    monkeypatch.setattr(usage, "_fetch_usage_raw_blocking", recorder)
    assert asyncio.run(usage.fetch_and_save_usage()) is None


def _run_claude_usage(monkeypatch, recorder: _Recorder) -> None:
    from twicc.providers.claude_code import usage

    monkeypatch.setattr(usage, "_fetch_usage_raw_blocking", recorder)
    assert asyncio.run(usage.fetch_and_save_usage()) is None


def _run_price_sync(monkeypatch, recorder: _Recorder) -> None:
    from twicc import pricing_task

    recorder.result = {}
    monkeypatch.setattr(pricing_task, "_fetch_and_extract_all_blocking", recorder)
    assert asyncio.run(pricing_task.sync_all_providers()) == {}


def _run_android_push(monkeypatch, recorder: _Recorder) -> None:
    from twicc.android_push import delivery

    monkeypatch.setattr(delivery, "_post", recorder)
    asyncio.run(delivery._send_one({"subscription": {}}, {}))


def _run_webhook_dns(monkeypatch, recorder: _Recorder) -> None:
    from twicc.mcp import pinned_https

    recorder.result = [(None, None, None, "", ("93.184.216.34", 443))]
    monkeypatch.setattr(pinned_https, "socket", SimpleNamespace(getaddrinfo=recorder, SOCK_STREAM=1))
    assert asyncio.run(pinned_https._resolve_address("example.com", 443)) == "93.184.216.34"


def _run_codex_runtime(monkeypatch, recorder: _Recorder) -> None:
    from twicc.providers.codex import runtime

    recorder.result = Path("/runtime")
    monkeypatch.setattr(runtime, "ensure_codex_runtime_sync", recorder)
    assert asyncio.run(runtime.ensure_codex_runtime()) == Path("/runtime")


def _run_hermetic_catalog(monkeypatch, recorder: _Recorder) -> None:
    from twicc.providers.codex import hermetic

    recorder.result = Path("/catalog.json")
    monkeypatch.setattr(hermetic.hermetic_catalog, "ensure_catalog", recorder)
    monkeypatch.setattr(hermetic, "codex_binary_path", lambda: Path("/codex"))
    assert asyncio.run(hermetic._catalog_for("model", "variant")) == Path("/catalog.json")


def _run_compute_receiver_join(monkeypatch, recorder: _Recorder) -> None:
    from twicc.providers.compute_ipc import ComputeResultStream

    stream = object.__new__(ComputeResultStream)
    stream.thread = SimpleNamespace(join=recorder, is_alive=lambda: False)
    stream.sender = SimpleNamespace(close=lambda: None)
    stream.started = True
    stream.stop_admission = lambda: None
    asyncio.run(stream.close())


def _run_kill(monkeypatch, recorder: _Recorder) -> None:
    import psutil

    from twicc.agent.base_agent import BaseAgent

    def process(pid):
        recorder(pid)
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(psutil, "Process", process)
    asyncio.run(BaseAgent._kill_system_process(SimpleNamespace(), 123456))


def _run_inactive_title_write(monkeypatch, recorder: _Recorder) -> None:
    from twicc.providers.claude_code import title_publication, titles
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    decision = SimpleNamespace(title="New title")
    completed = []
    coordinator = SimpleNamespace(current_decision=lambda session_id: decision, manages=lambda session_id: False,
                                  complete_inactive=lambda *args: completed.append(args))
    monkeypatch.setattr(title_publication, "get_title_coordinator", lambda: coordinator)
    monkeypatch.setattr(titles, "rename_session_in_jsonl", recorder)

    async def ingest(session_id):
        return None

    async def title_lane(function):
        return function()

    manager = object.__new__(ClaudeCodeAgentManager)
    manager._ingest_title_available = ingest
    manager._resolve_title_process = lambda session_id: None
    manager._title_lane = title_lane
    asyncio.run(manager._reconcile_inactive_title("session-1"))
    assert completed == [(decision, None)]


class _StopSync(BaseException):
    """Ends ``_run_initial_sync`` right after the producer ran (its drain needs a live DB writer)."""


def _run_initial_sync(orchestrator_module, monkeypatch, recorder: _Recorder) -> None:
    from twicc.providers import db_writer

    def sync_all(*args, **kwargs):
        recorder()
        raise _StopSync

    async def progress(*args, **kwargs):
        return None

    monkeypatch.setattr(orchestrator_module, "sync_all", sync_all)
    monkeypatch.setattr(orchestrator_module, "_count_total_sessions", lambda: 0)
    monkeypatch.setattr(orchestrator_module, "broadcast_startup_progress", progress)
    monkeypatch.setattr(db_writer, "get_thread_queue", lambda: None)
    orchestrator_class = next(value for name, value in vars(orchestrator_module).items()
                              if name.endswith("Orchestrator") and name != "BaseOrchestrator")
    orchestrator = object.__new__(orchestrator_class)
    orchestrator._sync_stop_event = threading.Event()
    with pytest.raises(_StopSync):
        asyncio.run(orchestrator._run_initial_sync())


def _run_codex_initial_sync(monkeypatch, recorder: _Recorder) -> None:
    from twicc.providers.codex import orchestrator

    _run_initial_sync(orchestrator, monkeypatch, recorder)


def _run_claude_initial_sync(monkeypatch, recorder: _Recorder) -> None:
    from twicc.providers.claude_code import orchestrator

    _run_initial_sync(orchestrator, monkeypatch, recorder)


def _run_events_runtime_close(monkeypatch, recorder: _Recorder) -> None:
    from twicc.mcp.events import runtime

    monkeypatch.setattr(runtime, "close_thread_lane", lambda lane: None)
    events = object.__new__(runtime.EventsRuntime)
    events.supervisor_task = None
    events.request_stop = lambda: None
    events.thread = SimpleNamespace(ident=1, join=recorder)
    events.delivery_tasks = set()
    events.delivery_lane = None
    events.loop = None
    asyncio.run(events.close())


def _run_compute_worker_stop(monkeypatch, recorder: _Recorder) -> None:
    from twicc.providers import background_compute_task, db_writer

    async def close_stream(run_id):
        return None

    monkeypatch.setattr(db_writer, "close_compute_result_stream", close_stream)
    alive = [True]

    def join(timeout):
        recorder(timeout)
        alive[0] = False

    process = SimpleNamespace(pid=1, is_alive=lambda: alive[0], join=join, close=lambda: None)
    queue_stub = SimpleNamespace(put_nowait=lambda item: None, cancel_join_thread=lambda: None, close=lambda: None)
    ctx = SimpleNamespace(result_stream=None, worker_stop_event=threading.Event(), command_queue=queue_stub,
                          process=process, run_id="run-1")
    asyncio.run(background_compute_task.stop_compute_worker(ctx))


def _run_artifact_dns(monkeypatch, recorder: _Recorder) -> None:
    from twicc.artifacts import proxy

    recorder.result = [(None, None, None, "", ("10.0.0.2", 80)), (None, None, None, "", ("10.0.0.2", 80))]
    monkeypatch.setattr(proxy, "socket", SimpleNamespace(getaddrinfo=recorder, SOCK_STREAM=1))
    assert asyncio.run(proxy._default_resolver("printer.lan", 80)) == ["10.0.0.2"]


def _run_wait_reply_command(monkeypatch, recorder: _Recorder) -> None:
    from twicc.mcp import server
    from twicc.mcp.dispatch import prepare_tool
    from twicc.mcp.tools import tools_by_name
    from twicc.rpc.invoker import InvocationResult

    recorder.result = InvocationResult(0, {}, None)
    monkeypatch.setattr(server, "_run_invoke", recorder)
    prepared = prepare_tool("session_wait_reply", {"session_id": "session-1"}, registry=tools_by_name(), external=False)
    asyncio.run(server.execute_prepared(prepared, session_id=None))


SITES = {
    "mcp command": (_run_mcp_command, COMMAND_WAITS),
    "rpc command": (_run_rpc_command, COMMAND_WAITS),
    "mcp wait-reply command": (_run_wait_reply_command, REPLY_WAITS),
    "codex usage": (_run_codex_usage, EXTERNAL_WAITS),
    "claude usage": (_run_claude_usage, EXTERNAL_WAITS),
    "price sync": (_run_price_sync, EXTERNAL_WAITS),
    "android push": (_run_android_push, EXTERNAL_WAITS),
    "webhook dns": (_run_webhook_dns, DNS_WAITS),
    "artifact dns": (_run_artifact_dns, DNS_WAITS),
    "codex runtime": (_run_codex_runtime, CODEX_WAITS),
    "hermetic catalog": (_run_hermetic_catalog, CODEX_WAITS),
    "compute receiver join": (_run_compute_receiver_join, EXTERNAL_WAITS),
    "process tree kill": (_run_kill, EXTERNAL_WAITS),
    "inactive title write": (_run_inactive_title_write, EXTERNAL_WAITS),
    "codex initial sync": (_run_codex_initial_sync, EXTERNAL_WAITS),
    "claude initial sync": (_run_claude_initial_sync, EXTERNAL_WAITS),
    "events runtime join": (_run_events_runtime_close, EXTERNAL_WAITS),
    "compute worker join": (_run_compute_worker_stop, EXTERNAL_WAITS),
}


@pytest.mark.parametrize("site", sorted(SITES))
def test_each_long_wait_runs_on_its_dedicated_pool(site, monkeypatch) -> None:
    run, pool = SITES[site]
    recorder = _Recorder()
    run(monkeypatch, recorder)
    assert len(recorder.threads) == 1
    assert recorder.threads[0].startswith(pool.name + "_")


@pytest.mark.parametrize(("argv", "pool"), [
    (["session", "abc", "wait-reply"], REPLY_WAITS),
    (["session", "abc", "move", "--project=-dst", "--after-turn"], REPLY_WAITS),
    (["session", "abc", "move", "--project=-dst"], COMMAND_WAITS),
    (["sessions", "wait-reply", "--", "a"], REPLY_WAITS),
    (["create-session", "--wait-reply", "--", "prompt"], REPLY_WAITS),
    (["send-message", "--wait-reply=true", "--", "a", "prompt"], REPLY_WAITS),
    (["send-message", "--", "a", "wait-reply"], COMMAND_WAITS),   # a prompt, not an option
    (["session", "abc"], COMMAND_WAITS),
    (["sessions", "stop", "--", "a"], COMMAND_WAITS),
])
def test_commands_that_wait_for_a_reply_never_share_the_short_command_pool(argv, pool) -> None:
    from twicc.rpc.views import invocation_pool

    assert invocation_pool(argv) is pool


def test_a_short_command_runs_while_reply_waits_fill_their_pool(monkeypatch) -> None:
    """Orchestration: parents poll for replies while their children need short commands to answer."""
    from twicc.rpc import views
    from twicc.rpc.invoker import InvocationResult

    release = threading.Event()
    monkeypatch.setattr(views, "REPLY_WAITS", WaitPool("test-reply-wait", max_workers=2))

    def invoke(argv):
        if "wait-reply" in argv:
            release.wait(WAIT_TIMEOUT)
        return InvocationResult(0, {}, None)

    async def scenario() -> None:
        polls = [asyncio.ensure_future(views.invocation_pool(["session", str(index), "wait-reply"]).run(invoke, ["wait-reply"]))
                 for index in range(3)]
        try:
            short = views.invocation_pool(["session", "abc"]).run(invoke, ["session", "abc"])
            assert (await asyncio.wait_for(short, 2)).exit_code == 0
        finally:
            release.set()
            await asyncio.gather(*polls)

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# Source guard
# ---------------------------------------------------------------------------

# Dotted names (``qualified_name``) of the jobs that wait on an external party (see
# ``twicc.blocking_waits``), matched on their last components. None of them may be handed to
# the default executor, today's call sites or new ones.
LONG_WAIT_SUFFIXES = (
    "_run_invoke",                      # in-process CLI command (wait-reply polls up to 300 s)
    "_fetch_usage_raw_blocking",        # HTTP + token refresh through a whole provider turn
    "_fetch_and_extract_all_blocking",  # OpenRouter catalogue download
    "_post",                            # Android web push
    "getaddrinfo", "getnameinfo",       # DNS
    "ensure_codex_runtime_sync",        # runtime download + store lock
    "ensure_catalog",                   # codex subprocesses + cache lock
    "rename_session_in_jsonl",          # python subprocess
    "_do_kill",                         # psutil.wait_procs
    "sync_all",                         # initial sync producer (minutes)
    "next_notification",                # a Codex goal or turn-less notification
    "subscription.next",                # a Codex turn event
    "shutdown",                         # an executor draining its running jobs
)


def _qualified_name(node: ast.expr) -> str | None:
    """``a.b.c`` for a name or attribute chain, else None (a call result, a literal...)."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def is_long_wait(name: str | None) -> bool:
    if name is None:
        return False
    if name.endswith(".join") and not name.endswith("path.join"):
        return True   # a thread or process exit (``os.path.join`` builds a path)
    # A dotted suffix also matches inside a name (``self._subscription.next``).
    return any(name == suffix or name.endswith("." + suffix) or ("." in suffix and name.endswith(suffix))
               for suffix in LONG_WAIT_SUFFIXES)


def _keyword(node: ast.Call, name: str):
    return next((keyword.value for keyword in node.keywords if keyword.arg == name), None)


def _job(node: ast.expr | None) -> str | None:
    """The function a job runs: through ``functools.partial(function, ...)`` too."""
    while (isinstance(node, ast.Call) and node.args
           and (_qualified_name(node.func) or "").rsplit(".", 1)[-1] == "partial"):
        node = node.args[0]
    return _qualified_name(node) if node is not None else None


def _is_none(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def default_executor_jobs(tree: ast.AST):
    """``(line, job)`` of every job that runs on the default executor.

    ``asyncio.to_thread``, ``run_in_executor(None, ...)`` (positional or
    keyword), ``sync_to_async(..., thread_sensitive=False)`` without
    ``executor``, and a loop's ``getaddrinfo`` / ``getnameinfo`` (asyncio runs
    both there). A ``functools.partial`` job counts as its function.
    """
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        called = _qualified_name(node.func) or ""
        last = called.rsplit(".", 1)[-1]
        if last == "to_thread" and node.args:
            yield node.lineno, _job(node.args[0])
        elif last == "run_in_executor":
            positional = list(node.args)
            executor = positional.pop(0) if positional else _keyword(node, "executor")
            function = positional[0] if positional else _keyword(node, "func")
            if _is_none(executor):
                yield node.lineno, _job(function)
        elif last in ("sync_to_async", "database_sync_to_async") and node.args:
            sensitive = _keyword(node, "thread_sensitive")
            if (isinstance(sensitive, ast.Constant) and sensitive.value is False
                    and _keyword(node, "executor") is None):
                yield node.lineno, _job(node.args[0])
        elif (isinstance(node.func, ast.Attribute) and node.func.attr in ("getaddrinfo", "getnameinfo")
              and not (isinstance(node.func.value, ast.Name) and node.func.value.id == "socket")):
            yield node.lineno, node.func.attr   # ``loop.getaddrinfo(...)``: not ``socket.getaddrinfo(...)``


# The called names ``default_executor_jobs`` looks for (``database_sync_to_async`` contains one).
DEFAULT_EXECUTOR_CALL_NAMES = ("to_thread", "run_in_executor", "sync_to_async", "getaddrinfo", "getnameinfo")


def may_run_default_executor_jobs(source: str) -> bool:
    """False when ``default_executor_jobs`` can yield nothing for this source: it names none of the calls.

    Parsing every module of TwiCC costs seconds; most of them never name one
    of these calls. The parser reads identifiers in their NFKC form, hence the
    same form here.
    """
    if not (source.isascii() or unicodedata.is_normalized("NFKC", source)):
        source = unicodedata.normalize("NFKC", source)
    return any(name in source for name in DEFAULT_EXECUTOR_CALL_NAMES)


# Modules outside this rule, with the reason.
EXEMPT_MODULES: set[str] = set()


def test_no_long_wait_is_handed_to_the_default_executor() -> None:
    root = Path(twicc.__file__).parent
    # The modules that name one of the calls are megabytes of source: more than a second to parse and
    # walk. Their jobs change only with their source or with this module.
    scans = KeptScans("default-executor-jobs", Path(__file__))
    offenders = []
    for path in sorted(root.rglob("*.py")):
        if str(path.relative_to(root)) in EXEMPT_MODULES:
            continue
        source = path.read_text()
        if not may_run_default_executor_jobs(source):
            continue
        jobs = scans.result(
            source, lambda text, path=path: list(default_executor_jobs(ast.parse(text, filename=str(path))))
        )
        for line, job in jobs:
            if is_long_wait(job):
                offenders.append(f"{path.relative_to(root)}:{line}: {job}")
    scans.keep()
    assert offenders == []


@pytest.mark.parametrize(("source", "flagged"), [
    ("await asyncio.to_thread(self.thread.join, 5)", True),
    ("await asyncio.to_thread(os.path.join, a, b)", False),
    ("await asyncio.to_thread(next, iterator)", False),
    ("await asyncio.to_thread(self._subscription.next)", True),
    ("await asyncio.to_thread(executor.shutdown, wait=True)", True),
    ("await loop.run_in_executor(None, _do_kill)", True),
    ("await loop.run_in_executor(pool, _do_kill)", False),
    ("await sync_to_async(sync_all, thread_sensitive=False)()", True),
    ("await sync_to_async(sync_all, thread_sensitive=False, executor=pool)()", False),
    ("await sync_to_async(sync_all)()", False),
    ("await loop.getaddrinfo(host, port)", True),
    ("await asyncio.get_running_loop().getnameinfo(address)", True),
    ("await EXTERNAL_WAITS.run(socket.getaddrinfo, host, port)", False),
    ("await asyncio.to_thread(functools.partial(process.join, 2))", True),
    ("await loop.run_in_executor(None, partial(self._executor.shutdown, wait=True))", True),
    ("await loop.run_in_executor(executor=None, func=_do_kill)", True),
    ("await loop.run_in_executor(executor=pool, func=_do_kill)", False),
    ("await asyncio.to_thread(functools.partial(os.path.join, a), b)", False),
    ("await asyncio.\uff54o_thread(self.thread.join, 5)", True),   # the parser reads ``to_thread``
])
def test_the_source_guard_sees_qualified_targets(source, flagged) -> None:
    jobs = list(default_executor_jobs(ast.parse(source)))
    assert any(is_long_wait(job) for _line, job in jobs) is flagged
    assert not jobs or may_run_default_executor_jobs(source)
