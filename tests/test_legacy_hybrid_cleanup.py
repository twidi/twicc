"""Startup cleanup of the leftovers of the removed hybrid CLI mode (spec D4).

Every test runs a fake ``tmux`` binary (first on ``PATH``) under a fake
``TMUX_TMPDIR``: the real tmux servers and ``/tmp/tmux-<uid>`` are never touched.
"""

import logging
import os
from types import SimpleNamespace

import pytest

from tests.test_question_live_set import record_startup_calls, run_until_uvicorn
from twicc import legacy_hybrid
from twicc.legacy_hybrid import cleanup_legacy_hybrid_state
from twicc.paths import tmux_socket_suffix


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    path = tmp_path / "data"
    path.mkdir()
    monkeypatch.setenv("TWICC_DATA_DIR", str(path))
    return path


@pytest.fixture
def tmux_tmpdir(tmp_path, monkeypatch):
    path = tmp_path / "tmux-tmpdir"
    (path / f"tmux-{os.getuid()}").mkdir(parents=True)
    monkeypatch.setenv("TMUX_TMPDIR", str(path))
    return path


@pytest.fixture
def socket_file(data_dir, tmux_tmpdir):
    """The legacy socket file of this data dir (a plain file: only its presence matters)."""
    path = tmux_tmpdir / f"tmux-{os.getuid()}" / ("twicc-hybrid" + tmux_socket_suffix())
    path.write_text("")
    return path


@pytest.fixture
def fake_tmux(tmp_path, monkeypatch):
    """Install a fake ``tmux`` whose body is given; return the file where it logs its arguments."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "tmux-calls.log"

    def install(body: str):
        script = bin_dir / "tmux"
        script.write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\n{body}\n')
        script.chmod(0o755)
        monkeypatch.setenv("PATH", str(bin_dir))
        return calls

    return install


@pytest.fixture
def logs():
    """Records of the module logger, captured on the logger itself.

    ``settings_test.py`` sets ``disable_existing_loggers``: a test that applied
    that logging config may have disabled the logger, and propagation is not
    guaranteed. The logger state is restored on exit.
    """
    logger = legacy_hybrid.logger
    records: list[logging.LogRecord] = []

    class Collector(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler = Collector(level=logging.DEBUG)
    was_disabled, was_level = logger.disabled, logger.level
    logger.disabled = False
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        yield records
    finally:
        logger.removeHandler(handler)
        logger.disabled = was_disabled
        logger.setLevel(was_level)


def read_calls(calls) -> list[str]:
    return calls.read_text().splitlines() if calls.exists() else []


# -- tmux step -----------------------------------------------------------------------------------


def test_kills_the_legacy_server_when_the_socket_file_exists(socket_file, fake_tmux, logs):
    calls = fake_tmux("exit 0")
    cleanup_legacy_hybrid_state()
    assert tmux_socket_suffix() != ""
    assert read_calls(calls) == [f"-L {socket_file.name} kill-server"]
    assert any("killed the tmux server" in r.getMessage() and r.levelno == logging.INFO for r in logs)


def test_stale_socket_file_is_unlinked_then_skipped(socket_file, fake_tmux, logs):
    """Review focus 3: a socket file without a server is removed, so the next boot spawns nothing."""
    calls = fake_tmux(f'echo "no server running on {socket_file}" >&2\nexit 1')
    cleanup_legacy_hybrid_state()
    assert read_calls(calls) == [f"-L {socket_file.name} kill-server"]
    assert not socket_file.exists()
    assert any("stale tmux socket" in r.getMessage() and r.levelno == logging.INFO for r in logs)
    assert not [r for r in logs if r.levelno >= logging.WARNING]

    cleanup_legacy_hybrid_state()
    assert read_calls(calls) == [f"-L {socket_file.name} kill-server"]


def test_no_subprocess_without_a_socket_file(data_dir, tmux_tmpdir, fake_tmux, monkeypatch):
    calls = fake_tmux("exit 0")
    spawned = []
    monkeypatch.setattr(legacy_hybrid.subprocess, "run", lambda *a, **kw: spawned.append(a))
    cleanup_legacy_hybrid_state()
    assert spawned == []
    assert read_calls(calls) == []


def test_no_error_without_a_tmux_binary(socket_file, tmp_path, monkeypatch, logs):
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    cleanup_legacy_hybrid_state()
    assert socket_file.exists()
    assert not [r for r in logs if r.levelno >= logging.WARNING]


def test_no_error_without_the_tmux_dir(data_dir, tmp_path, fake_tmux, monkeypatch):
    calls = fake_tmux("exit 0")
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path / "missing"))
    cleanup_legacy_hybrid_state()
    assert read_calls(calls) == []


def test_no_tmux_step_without_user_ids(socket_file, fake_tmux, monkeypatch, logs):
    """Windows has no ``os.getuid`` and no tmux: the step is skipped, with no warning."""
    calls = fake_tmux("exit 0")
    monkeypatch.delattr(legacy_hybrid.os, "getuid")
    cleanup_legacy_hybrid_state()
    assert read_calls(calls) == []
    assert logs == []


def test_a_failing_kill_logs_a_warning_and_keeps_the_socket(socket_file, fake_tmux, logs):
    calls = fake_tmux('echo "lost server" >&2\nexit 1')
    cleanup_legacy_hybrid_state()
    assert read_calls(calls) == [f"-L {socket_file.name} kill-server"]
    assert socket_file.exists()
    warnings = [r for r in logs if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "lost server" in warnings[0].getMessage()


def test_a_kill_over_the_timeout_logs_a_warning(socket_file, fake_tmux, monkeypatch, logs):
    monkeypatch.setattr(legacy_hybrid, "LEGACY_TMUX_KILL_TIMEOUT_SECONDS", 0.2)
    calls = fake_tmux("exec /bin/sleep 30")
    cleanup_legacy_hybrid_state()
    assert read_calls(calls) == [f"-L {socket_file.name} kill-server"]
    assert socket_file.exists()
    warnings = [r for r in logs if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "timed out" in warnings[0].getMessage()


def test_the_timeout_is_five_seconds():
    assert legacy_hybrid.LEGACY_TMUX_KILL_TIMEOUT_SECONDS == 5


def test_an_unexpected_error_never_raises(socket_file, monkeypatch, logs):
    def explode(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(legacy_hybrid.shutil, "which", explode)
    cleanup_legacy_hybrid_state()
    assert any("boom" in r.getMessage() for r in logs)


# -- Data dir step -------------------------------------------------------------------------------


def test_removes_the_hooks_dir_and_keeps_the_hybrid_dir(data_dir, tmux_tmpdir, logs):
    hooks = data_dir / "hybrid-hooks"
    (hooks / "sub").mkdir(parents=True)
    (hooks / "abc.json").write_text("{}")
    (hooks / "abc.json.tmp").write_text("{}")
    (hooks / "abc.status.json").write_text("{}")
    (hooks / "sub" / "x").write_text("x")
    kept = data_dir / "hybrid" / "session-1"
    kept.mkdir(parents=True)
    (kept / "attached.png").write_bytes(b"png")

    cleanup_legacy_hybrid_state()

    assert not hooks.exists()
    assert (kept / "attached.png").read_bytes() == b"png"
    assert any(str(hooks) in r.getMessage() and r.levelno == logging.INFO for r in logs)


def test_both_steps_run_on_one_call(socket_file, data_dir, fake_tmux):
    calls = fake_tmux("exit 0")
    (data_dir / "hybrid-hooks").mkdir()
    cleanup_legacy_hybrid_state()
    assert read_calls(calls) == [f"-L {socket_file.name} kill-server"]
    assert not (data_dir / "hybrid-hooks").exists()


def test_no_error_without_any_leftover(data_dir, tmux_tmpdir, logs):
    cleanup_legacy_hybrid_state()
    assert logs == []


def test_a_hooks_dir_that_cannot_be_removed_logs_a_warning(data_dir, tmux_tmpdir, monkeypatch, logs):
    (data_dir / "hybrid-hooks").mkdir()

    def failing_rmtree(path, onexc):
        onexc(os.rmdir, path, PermissionError("denied"))

    monkeypatch.setattr(legacy_hybrid.shutil, "rmtree", failing_rmtree)
    cleanup_legacy_hybrid_state()
    warnings = [r for r in logs if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "denied" in warnings[0].getMessage()


# -- Boot order ----------------------------------------------------------------------------------


def test_boot_runs_the_cleanup_after_the_process_run_cleanup_and_before_moves_and_orchestrators(monkeypatch):
    record_startup_calls(monkeypatch)
    order: list[str] = []

    def recorder(name):
        async def record(*args, **kwargs):
            order.append(name)

        return record

    def legacy_cleanup():
        order.append("cleanup_legacy_hybrid_state")

    async def start_all(shutdown_event, search_index_ready):
        order.append("start_all")

    async def noop(*args, **kwargs):
        return None

    from tests.cli_run_helpers import import_cli_run

    run = import_cli_run()
    monkeypatch.setattr("twicc.agent.process_run_cleanup.cleanup_stale_process_runs",
                        recorder("cleanup_stale_process_runs"))
    monkeypatch.setattr("twicc.legacy_hybrid.cleanup_legacy_hybrid_state", legacy_cleanup)
    monkeypatch.setattr("twicc.core.services.session_move_attribution.recover_dispatched_moves",
                        recorder("recover_dispatched_moves"))
    monkeypatch.setattr("twicc.providers.claude_code.agent.move_recovery.restore", recorder("restore_move_inputs"))
    monkeypatch.setattr(
        run,
        "get_orchestrator_registry",
        lambda: SimpleNamespace(start_all=start_all, request_thread_stop_all=lambda: None, wait_initial_sync_done=noop),
    )

    run_until_uvicorn()

    assert order == [
        "cleanup_stale_process_runs",
        "cleanup_legacy_hybrid_state",
        "recover_dispatched_moves",
        "restore_move_inputs",
        "start_all",
    ]
