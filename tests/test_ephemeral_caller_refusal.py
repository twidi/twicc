"""An ephemeral run cannot use the TwiCC CLI.

The agent process of every ephemeral run carries ``TWICC_EPHEMERAL_RUN=1``: every process the run
starts inherits it, at any depth. ``twicc.cli.main`` refuses every command from such a process,
before any other work. Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md
§4.4 ("An ephemeral run cannot use the TwiCC CLI"), §6.
"""

import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from twicc.providers.helpers import AgentSettings

MARKER = "TWICC_EPHEMERAL_RUN"
REFUSAL = (
    "Error: This command comes from an ephemeral run: the TwiCC CLI refuses it. (ephemeral_caller_unsupported)"
)


def test_marker_name():
    from twicc.paths import EPHEMERAL_RUN_ENV

    assert EPHEMERAL_RUN_ENV == MARKER


# ---------------------------------------------------------------------------
# CLI refusal
# ---------------------------------------------------------------------------


def _forbid_cli_work(monkeypatch):
    """Every step of ``main`` after the refusal fails the test: the refusal comes first."""
    from twicc import cli, paths, provider_homes
    from twicc.cli import _remote

    monkeypatch.setattr(_remote, "maybe_forward", MagicMock(side_effect=AssertionError("forwarded")))
    monkeypatch.setattr(cli, "get_env_load_warnings", MagicMock(side_effect=AssertionError("env warnings")))
    monkeypatch.setattr(paths, "get_env_load_warnings", MagicMock(side_effect=AssertionError("env warnings")))
    monkeypatch.setattr(provider_homes, "validate", MagicMock(side_effect=AssertionError("provider homes")))
    monkeypatch.setattr(cli, "app", MagicMock(side_effect=AssertionError("command ran")))


@pytest.mark.parametrize(
    "argv",
    [
        ["whoami"],
        ["sessions"],
        ["create-session", "--prompt", "hello"],
        ["--version"],
        ["--remote", "peer", "sessions"],
        ["--remote=peer", "whoami"],
    ],
    ids=["whoami", "sessions", "create-session", "--version", "remote", "remote-equals"],
)
def test_cli_refuses_an_ephemeral_caller(monkeypatch, capsys, argv):
    from twicc.cli import main

    _forbid_cli_work(monkeypatch)
    monkeypatch.setenv(MARKER, "1")
    monkeypatch.setattr(sys, "argv", ["twicc", *argv])
    with pytest.raises(SystemExit) as exc_info:
        main()
    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == REFUSAL + "\n"


def test_console_entry_point_refuses_an_ephemeral_caller():
    """The real entry point (``twicc:main`` through the lazy package attribute), in a new process."""
    import subprocess

    result = subprocess.run(
        [sys.executable, "-m", "twicc", "whoami"],
        env={**os.environ, MARKER: "1"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == REFUSAL + "\n"


@pytest.mark.parametrize("value", [None, ""], ids=["absent", "empty"])
def test_cli_runs_without_the_marker(monkeypatch, capsys, value):
    from twicc.cli import main
    from twicc.version import get_version

    if value is None:
        monkeypatch.delenv(MARKER, raising=False)
    else:
        monkeypatch.setenv(MARKER, value)
    monkeypatch.setattr(sys, "argv", ["twicc", "--version"])
    with pytest.raises(SystemExit) as exc_info:
        main()
    assert exc_info.value.code in (0, None)
    captured = capsys.readouterr()
    assert captured.out == f"twicc {get_version()}\n"
    assert "ephemeral_caller_unsupported" not in captured.err


# ---------------------------------------------------------------------------
# Claude Code: the agent process environment
# ---------------------------------------------------------------------------


def _claude_options(monkeypatch, *, ephemeral: bool):
    from tests.agent_start_helpers import start_claude_agent

    return start_claude_agent(monkeypatch, ephemeral=ephemeral).options


@pytest.mark.django_db
def test_claude_ephemeral_env_has_the_marker(monkeypatch):
    monkeypatch.delenv(MARKER, raising=False)
    assert _claude_options(monkeypatch, ephemeral=True).env[MARKER] == "1"


@pytest.mark.django_db
def test_claude_normal_env_has_no_marker(monkeypatch):
    monkeypatch.delenv(MARKER, raising=False)
    assert MARKER not in _claude_options(monkeypatch, ephemeral=False).env


# ---------------------------------------------------------------------------
# Codex: the app-server environment and its shell environment policy
# ---------------------------------------------------------------------------


def _codex_start(monkeypatch, *, ephemeral: bool, inherited: dict | None = None):
    """Run the Codex factory with fakes; return the ``CodexConfig`` and the ``thread_start`` config.

    ``inherited`` is the effective user config that ``config/read`` returns.
    """
    from openai_codex import CodexConfig

    from tests.agent_start_helpers import install_codex_factory_fakes
    from twicc.providers.codex.agent import manager as module

    codex, _ = install_codex_factory_fakes(monkeypatch, [])
    config = CodexConfig(env={"PATH": "/codex-path"}, config_overrides=("model_catalog_json=\"/catalog\"",))

    async def make_config(**kwargs):
        return config

    monkeypatch.setattr(module, "make_codex_config", make_config)
    codex._ensure_initialized = AsyncMock()
    codex._client = SimpleNamespace(
        request=AsyncMock(
            return_value=SimpleNamespace(config=SimpleNamespace(model_dump=lambda: dict(inherited or {})))
        )
    )
    asyncio.run(
        module.CodexAgentManager()._create_agent(
            "draft", "project", "/project", resume=False, settings=AgentSettings(permission_mode="auto"),
            ephemeral=ephemeral,
        )
    )
    return config, codex.start_calls[0]["config"]


def _codex_config(monkeypatch, *, ephemeral: bool):
    return _codex_start(monkeypatch, ephemeral=ephemeral)[0]


def test_codex_ephemeral_config_has_the_marker(monkeypatch):
    monkeypatch.delenv(MARKER, raising=False)
    config = _codex_config(monkeypatch, ephemeral=True)
    assert config.env == {"PATH": "/codex-path", MARKER: "1"}
    assert f'shell_environment_policy.set.{MARKER}="1"' in config.config_overrides
    # The overrides already there stay.
    assert config.config_overrides[0] == 'model_catalog_json="/catalog"'


def test_codex_normal_config_has_no_marker(monkeypatch):
    monkeypatch.delenv(MARKER, raising=False)
    config = _codex_config(monkeypatch, ephemeral=False)
    assert config.env == {"PATH": "/codex-path"}
    assert not any(MARKER in override for override in config.config_overrides)



def _policy(**fields) -> dict:
    """A ``shell_environment_policy`` as ``config/read`` returns it: every field, ``None`` when unset."""
    keys = ("inherit", "ignore_default_excludes", "exclude", "set", "include_only", "filters", "experimental_use_profile")
    return {"shell_environment_policy": {key: fields.get(key) for key in keys}}


@pytest.mark.parametrize(
    ("inherited", "expected"),
    [
        ({}, None),
        (_policy(), None),
        (_policy(include_only=[]), None),
        (_policy(inherit="core", exclude=["*AWS*"]), None),
        (_policy(include_only=["PATH", "HOME"]), {"include_only": ["PATH", "HOME", MARKER]}),
        (_policy(filters={"*AWS*": "exclude"}), None),
        (_policy(filters={"PATH": "include", "*AWS*": "exclude"}), {"filters": {MARKER: "include"}}),
    ],
    ids=["no-policy", "empty-policy", "empty-include-only", "no-include", "include-only", "filters-exclude",
         "filters-include"],
)
def test_codex_ephemeral_thread_config_keeps_the_marker_in_an_include_list(monkeypatch, inherited, expected):
    """Codex applies ``include_only`` after ``set``: a user include list must name the marker too."""
    _, thread_config = _codex_start(monkeypatch, ephemeral=True, inherited=inherited)
    assert thread_config.get("shell_environment_policy") == expected


def test_codex_normal_thread_config_has_no_shell_policy(monkeypatch):
    _, thread_config = _codex_start(monkeypatch, ephemeral=False)
    assert "shell_environment_policy" not in thread_config
