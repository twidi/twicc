"""Optional operator-provided launcher for interactive agent processes."""

import os
from collections.abc import Callable
from pathlib import Path


def configure_agent_launcher(
    resolve_binary: Callable[[], str | Path],
    env: dict[str, str],
) -> str | None:
    """Return the launcher path and give it the real executable via the child environment."""
    launcher = os.environ.get("TWICC_AGENT_LAUNCHER")
    if not launcher:
        return None

    env["TWICC_AGENT_REAL_BINARY"] = str(resolve_binary())
    return launcher
