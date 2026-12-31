"""Explain a Codex writer conflict. Only the SDK establishes that a thread is locked."""

import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import UUID

from openai_codex.errors import JsonRpcError
import psutil

from twicc.agent.exceptions import AgentStartError
from twicc.agent.start_failure import REASON_SESSION_LOCKED
from twicc.core.ui_messages import ui_message
from twicc.instance_lock import LOCK_FILENAME
from twicc.provider_homes import codex_home


_MESSAGES = {
    "desktop": (
        "ChatGPT Desktop has locked this session. Simply viewing a session can keep it locked, "
        "even when no task is running. Quit ChatGPT Desktop completely, then try again."
    ),
    "cli": "Codex CLI has locked this session. Close the session in Codex CLI, then try again.",
    "twicc": (
        "Another TwiCC instance has locked this session. Stop the session process in that instance, then try again."
    ),
    "unknown": (
        "Another application has locked this Codex session. Close the session in that application "
        "(ChatGPT Desktop, Codex CLI, an IDE extension or another TwiCC instance), then try again. "
        "You may need to quit ChatGPT Desktop completely."
    ),
}


def is_writer_conflict(error: BaseException) -> bool:
    # -32600 also covers unrelated invalid requests. Some versions prefix the store error.
    return (isinstance(error, JsonRpcError) and error.code == -32600
            and re.search(r"\bthread \S+ already has an active writer$", error.message) is not None)


def session_locked_error(owner: str = "unknown") -> AgentStartError:
    return AgentStartError(
        _MESSAGES[owner], reason=REASON_SESSION_LOCKED,
        ui_message=ui_message(f"backend.codex.sessionLocked.{owner}"),
    )


def _linux_writer_pid(path: Path) -> int | None:
    # Match the kernel's device and inode, ignoring waiters (lines containing "->").
    stat = path.stat()
    key = f"{os.major(stat.st_dev):02x}:{os.minor(stat.st_dev):02x}:{stat.st_ino}"
    with open("/proc/locks", encoding="ascii") as locks:
        for line in locks:
            if key in line:
                match line.split():
                    case [_, "FLOCK", "ADVISORY", "WRITE", pid, device_inode, "0", "EOF"] if device_inode == key:
                        return int(pid)
    return None


def _macos_writer_pid(path: Path) -> int | None:
    # Darwin can omit the lock flags. Only consider a single process with this exact file open.
    output = subprocess.check_output(
        ["/usr/sbin/lsof", "-nP", "-Fp", str(path)], stderr=subprocess.DEVNULL, timeout=1,
    )
    pids = {int(line[1:]) for line in output.splitlines() if line.startswith(b"p")}
    return pids.pop() if len(pids) == 1 else None


def _writer_pid(path: Path) -> int | None:
    if sys.platform == "linux":
        return _linux_writer_pid(path)
    if sys.platform == "darwin":
        return _macos_writer_pid(path)
    return None


def lock_owner(thread_id: str) -> str | None:
    """Best effort, off the event loop. Never expose a process name or command line to the UI."""
    try:
        if str(UUID(thread_id)) != thread_id:
            return None
        pid = _writer_pid(codex_home().path / "thread-writer-locks" / f"{thread_id}.lock")
        if not pid or pid < 0:
            return None
        process = psutil.Process(pid)
        if Path(process.exe()).name != "codex":
            return None
        args = process.cmdline()[1:]
        if "app-server" not in args:
            if args[:1] in (["resume"], ["exec"]) or process.terminal():
                return "cli"
            return None
        parent = process.parent()
        if parent is None or parent.pid == os.getpid():
            return None
        if parent.name() in {"ChatGPT", "Codex"}:
            return "desktop"
        # Works for both the installed CLI and a checkout launched with ./run.py.
        if any(Path(file.path).name == LOCK_FILENAME for file in parent.open_files()):
            return "twicc"
    except (OSError, ValueError, psutil.Error, subprocess.SubprocessError):
        # The writer can exit, permissions can hide it, or lsof can time out.
        pass
    return None
