"""The environment marker of an ephemeral run.

TwiCC sets ``TWICC_EPHEMERAL_RUN=1`` on the agent process of every ephemeral run (Claude Code
``env`` option, Codex app-server ``env`` and shell environment policy). Every process the run
starts inherits it, at any depth, including a provider session started from its shell. The TwiCC
CLI (``twicc.cli.main``) refuses every command from a process that carries it
(``ephemeral_caller_unsupported``). The instance ``.env`` never sets nor clears it
(``twicc.paths.ensure_env_loaded``). A run that clears the variable itself escapes the refusal:
an accepted limitation.

Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.4, §6.

No import: ``twicc.paths`` and the CLI entry point read it before anything else loads.
"""

EPHEMERAL_RUN_ENV = "TWICC_EPHEMERAL_RUN"
EPHEMERAL_RUN_VALUE = "1"
