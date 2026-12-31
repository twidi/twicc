"""Codex rejects a resume before it can accept the message."""

import asyncio
import os
import subprocess
import sys
from unittest.mock import AsyncMock, Mock

from openai_codex.errors import InvalidRequestError, JsonRpcError
import psutil
import pytest

from twicc.agent.exceptions import AgentStartError
from twicc.agent.start_failure import classify_start_failure
from twicc.core.enums import Provider
from twicc.core.ui_messages import exception_message, ui_message
from twicc.providers.codex.agent.manager import CodexAgentManager
from twicc.providers.helpers import AgentSettings

THREAD = "01952930-abcd-7777-8888-0123456789ab"
CONFLICT = f"thread {THREAD} already has an active writer"


def test_writer_conflict_is_a_retryable_start_failure(tmp_path):
    error = InvalidRequestError(-32600, CONFLICT)
    failure = classify_start_failure(error, directory=str(tmp_path), provider=Provider.CODEX)
    assert failure.code == "agent_start_failed"
    assert failure.reason == "session_locked"
    assert exception_message(failure).ui_message == ui_message("backend.codex.sessionLocked.unknown")
    assert THREAD not in str(failure)


@pytest.mark.parametrize("error", [
    JsonRpcError(-32602, CONFLICT), InvalidRequestError(-32600, "invalid thread id"), RuntimeError(CONFLICT),
])
def test_other_failures_keep_their_diagnostic(tmp_path, error):
    failure = classify_start_failure(error, directory=str(tmp_path), provider=Provider.CODEX)
    assert failure.reason == "start_failed"
    assert failure.diagnostic == str(error)


def test_send_reports_the_owner_outside_the_manager_lock(tmp_path, monkeypatch):
    from twicc.providers.codex import writer_lock

    manager = CodexAgentManager()
    manager._check_session_writable = AsyncMock(return_value=None)
    error = InvalidRequestError(-32600, f"thread-store conflict: {CONFLICT}")
    manager._create_agent = AsyncMock(side_effect=error)

    def owner(thread_id):
        assert not manager._lock.locked()
        assert thread_id == THREAD
        return "desktop"

    monkeypatch.setattr(writer_lock, "lock_owner", owner)
    with pytest.raises(AgentStartError) as caught:
        asyncio.run(manager.send_to_session(THREAD, "project", str(tmp_path), "hello", AgentSettings()))
    assert caught.value.reason == "session_locked"
    assert caught.value.__cause__ is error
    assert caught.value.ui_message == ui_message("backend.codex.sessionLocked.desktop")
    assert "ChatGPT Desktop" in str(caught.value)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux kernel lock table")
def test_linux_only_reports_an_exclusive_lock_on_this_file(tmp_path):
    import fcntl

    from twicc.providers.codex.writer_lock import _linux_writer_pid

    path = tmp_path / "thread.lock"
    with path.open("wb") as file:
        assert _linux_writer_pid(path) is None
        fcntl.flock(file, fcntl.LOCK_EX)
        assert _linux_writer_pid(path) == os.getpid()
        other = tmp_path / "other.lock"
        other.touch()
        assert _linux_writer_pid(other) is None


@pytest.mark.parametrize(("output", "expected"), [
    (b"p35\nf4\nlW\n", 35),
    (b"p35\nf4\n", 35),  # macOS can omit lock flags
    (b"p35\nf4\np99\nf5\n", None),
    (b"", None),
])
def test_macos_rejects_ambiguous_owners(monkeypatch, tmp_path, output, expected):
    from twicc.providers.codex.writer_lock import _macos_writer_pid

    monkeypatch.setattr(subprocess, "check_output", lambda *args, **kwargs: output)
    assert _macos_writer_pid(tmp_path / "thread.lock") == expected


@pytest.mark.parametrize(("command", "parent", "twicc", "expected"), [
    (["codex", "app-server"], "ChatGPT", False, "desktop"),
    (["codex", "app-server"], "python3", True, "twicc"),
    (["codex", "app-server"], "Code Helper", False, None),
    (["codex", "resume", THREAD], "bash", False, "cli"),
    (["codex"], "unknown", False, None),
])
def test_identify_application(monkeypatch, command, parent, twicc, expected):
    from twicc.providers.codex import writer_lock

    process = Mock()
    process.exe.return_value = "/bin/codex"
    process.cmdline.return_value = command
    process.terminal.return_value = None
    launcher = process.parent.return_value
    launcher.name.return_value = parent
    launcher.pid = 2345
    launcher.open_files.return_value = [Mock(path="/data/twicc.lock")] if twicc else []
    monkeypatch.setattr(psutil, "Process", lambda pid: process)
    monkeypatch.setattr(writer_lock, "_writer_pid", lambda path: 1234)
    assert writer_lock.lock_owner(THREAD) == expected


@pytest.mark.parametrize("error", [psutil.AccessDenied(1234), FileNotFoundError(), subprocess.TimeoutExpired("lsof", 1)])
def test_unavailable_owner_is_optional(monkeypatch, error):
    from twicc.providers.codex import writer_lock

    monkeypatch.setattr(writer_lock, "_writer_pid", Mock(side_effect=error))
    assert writer_lock.lock_owner(THREAD) is None
