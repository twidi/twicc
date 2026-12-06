"""TwiCC — The Web Interface for Claude and Codex.

Every ``twicc`` import runs this module first. It loads the instance ``.env`` before any other
TwiCC module reads the environment, and points Django at the TwiCC settings.

The command line (``main``) loads on first use only: it pulls typer, httpx and the command
modules. A process started for Django alone (the migration child, a ``python -c`` script) then
never loads them.
"""

import os

from twicc.paths import ensure_env_loaded

# Only the load happens here; the warnings, the provider home validation and any exit happen in
# ``main()``: an exit at import would kill every Django-only entry point.
ensure_env_loaded()

# Force the TwiCC settings unless a twicc-specific variant is already set (e.g. for tests): a stray
# DJANGO_SETTINGS_MODULE from another project must not break twicc.
if not os.environ.get("DJANGO_SETTINGS_MODULE", "").startswith("twicc.settings"):
    os.environ["DJANGO_SETTINGS_MODULE"] = "twicc.settings"

__all__ = ["main"]


def __getattr__(name: str):
    if name == "main":
        from twicc.cli import main

        return main
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
