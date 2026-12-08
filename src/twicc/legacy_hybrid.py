"""Legacy of the removed hybrid Claude CLI mode.

The mode ran the real Claude CLI in tmux instead of the SDK. It is gone, but
``Session.hybrid=True`` rows stay: they are listed and readable, and every path
that would start an agent on them refuses. Spec
``docs/plans/2026-12-08-remove-hybrid-claude-cli-design.md``: D1 (read-only
legacy rows) and D4 (startup cleanup of the live leftovers).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

from twicc.paths import get_data_dir, tmux_socket_suffix

logger = logging.getLogger(__name__)

# Legacy: base name of the tmux socket the removed hybrid mode ran its CLIs on.
# The per-data-dir suffix completes it (``devctl.py tmux_socket_names`` mirrors it).
LEGACY_HYBRID_TMUX_SOCKET_BASE = "twicc-hybrid"

# Legacy: drop directory of the removed hybrid mode's hook event files, in the data dir.
LEGACY_HYBRID_HOOKS_DIR_NAME = "hybrid-hooks"

# Upper bound of the ``kill-server`` call. The boot waits for it, off the event loop.
LEGACY_TMUX_KILL_TIMEOUT_SECONDS = 5.0

_NO_SERVER_RUNNING = "no server running"


def is_legacy_hybrid_session(session_id: str) -> bool:
    """Whether the row of *session_id* ran in the removed hybrid CLI mode (sync, any thread).

    Row only: no new session is hybrid, so a session without a row is not one.
    """
    from twicc.core.models import Session

    return bool(Session.objects.filter(pk=session_id).values_list("hybrid", flat=True).first())


def legacy_hybrid_tmux_socket_name() -> str:
    """The tmux socket name of the removed hybrid mode for this data dir (read at call time)."""
    return LEGACY_HYBRID_TMUX_SOCKET_BASE + tmux_socket_suffix()


def legacy_hybrid_tmux_socket_path() -> Path:
    """Where tmux puts that socket: ``${TMUX_TMPDIR:-/tmp}/tmux-<uid>/<name>``."""
    tmux_tmpdir = os.environ.get("TMUX_TMPDIR") or "/tmp"
    return Path(tmux_tmpdir) / f"tmux-{os.getuid()}" / legacy_hybrid_tmux_socket_name()


def cleanup_legacy_hybrid_state() -> None:
    """Remove the live leftovers of the removed hybrid mode (sync, blocking: run it off the event loop).

    Runs at every backend startup and is idempotent. It never raises: it logs
    what it removed at INFO and each failure at WARNING.

    1. Kill the legacy tmux server, which stops the orphan ``claude`` CLIs of
       the old mode. Without its socket file (the normal case) no subprocess
       runs. tmux keeps the socket file after its server exits, so the file is
       unlinked after a kill and when no server runs on it: the next startup
       spawns nothing. After a timeout or another failure the file stays (the
       server may be alive), and the next startup tries again.
    2. Remove ``<data>/hybrid-hooks/``: after step 1 no hook command polls it.

    ``<data>/hybrid/`` stays: it holds copies of files the user attached to the
    legacy sessions, which are user data.
    """
    try:
        _kill_legacy_tmux_server()
    except Exception as exc:
        logger.warning("Legacy hybrid cleanup: tmux step failed: %s", exc, exc_info=True)
    try:
        _remove_legacy_hooks_dir()
    except Exception as exc:
        logger.warning("Legacy hybrid cleanup: hooks dir step failed: %s", exc, exc_info=True)


def _kill_legacy_tmux_server() -> None:
    if not hasattr(os, "getuid"):
        return  # Windows: no tmux, so the hybrid mode never ran there.
    socket_path = legacy_hybrid_tmux_socket_path()
    if not socket_path.exists():
        return
    tmux = shutil.which("tmux")
    if tmux is None:
        return
    socket_name = socket_path.name
    try:
        result = subprocess.run(
            [tmux, "-L", socket_name, "kill-server"],
            capture_output=True,
            text=True,
            timeout=LEGACY_TMUX_KILL_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        logger.warning(
            "Legacy hybrid cleanup: tmux -L %s kill-server timed out after %ss",
            socket_name, LEGACY_TMUX_KILL_TIMEOUT_SECONDS,
        )
        return
    except OSError as exc:
        logger.warning("Legacy hybrid cleanup: tmux -L %s kill-server failed: %s", socket_name, exc)
        return
    if result.returncode == 0:
        logger.info("Legacy hybrid cleanup: killed the tmux server of socket %s", socket_name)
        _unlink_socket_file(socket_path)
        return
    output = f"{result.stderr or ''}{result.stdout or ''}".strip()
    if _NO_SERVER_RUNNING in output:
        if _unlink_socket_file(socket_path):
            logger.info("Legacy hybrid cleanup: removed the stale tmux socket %s", socket_path)
        return
    logger.warning(
        "Legacy hybrid cleanup: tmux -L %s kill-server exited with %s: %s",
        socket_name, result.returncode, output,
    )


def _unlink_socket_file(socket_path: Path) -> bool:
    """Unlink the legacy socket file once no server runs on it. Return False (logged) on failure.

    tmux keeps the file after its server exits. Without this, every startup
    would spawn tmux again. Nothing creates this socket name any more, so
    nothing reconnects to it. ``missing_ok`` covers a server that removed it.
    """
    try:
        socket_path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Legacy hybrid cleanup: cannot remove the tmux socket %s: %s", socket_path, exc)
        return False
    return True


def _remove_legacy_hooks_dir() -> None:
    hooks_dir = get_data_dir() / LEGACY_HYBRID_HOOKS_DIR_NAME
    if not hooks_dir.is_dir():
        return
    errors: list[str] = []

    def on_error(function, path, exc):
        errors.append(f"{path}: {exc}")

    shutil.rmtree(hooks_dir, onexc=on_error)
    if errors:
        logger.warning("Legacy hybrid cleanup: cannot fully remove %s: %s", hooks_dir, "; ".join(errors))
        return
    logger.info("Legacy hybrid cleanup: removed %s", hooks_dir)
