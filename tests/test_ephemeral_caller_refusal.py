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
    from twicc.ephemeral_marker import EPHEMERAL_RUN_ENV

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
# The instance ``.env`` neither sets nor clears the marker
# ---------------------------------------------------------------------------


@pytest.fixture
def env_loader(tmp_path):
    """Run the ``.env`` loader again against ``<tmp_path>/.env``; restore everything after."""
    from twicc import paths

    saved_env = dict(os.environ)
    saved_loaded, saved_warnings = paths._ENV_LOADED, list(paths._ENV_WARNINGS)
    saved_undo = dict(paths._ENV_LOAD_UNDO)
    saved_secrets = dict(paths._ENV_SECRETS)
    os.environ["TWICC_DATA_DIR"] = str(tmp_path)
    for key in (*paths.PROVIDER_HOME_KEYS, *paths.ENV_SECRET_KEYS):
        os.environ.pop(key, None)
    paths._reset_env_loader()
    yield tmp_path / ".env"
    os.environ.clear()
    os.environ.update(saved_env)
    paths._ENV_LOADED = saved_loaded
    paths._ENV_WARNINGS[:] = saved_warnings
    paths._ENV_LOAD_UNDO.clear()
    paths._ENV_LOAD_UNDO.update(saved_undo)
    paths._ENV_SECRETS.clear()
    paths._ENV_SECRETS.update(saved_secrets)


@pytest.mark.parametrize(
    ("inherited", "line"),
    [(None, f"{MARKER}=1"), ("1", f"{MARKER}="), ("1", f"{MARKER}=0")],
    ids=["file-sets", "file-clears", "file-changes"],
)
def test_env_file_never_changes_the_marker(env_loader, inherited, line):
    from twicc import paths

    if inherited is None:
        os.environ.pop(MARKER, None)
    else:
        os.environ[MARKER] = inherited
    env_loader.write_text(f"{line}\nTWICC_PORT=3500\n")
    paths.ensure_env_loaded()
    # A local value: a failed assertion on ``os.environ`` itself would print the whole environment.
    marker = os.environ.get(MARKER)
    assert marker == inherited
    port = os.environ.get("TWICC_PORT")
    assert port == "3500"
    assert paths.get_env_load_warnings() == [f"Ignoring {MARKER} in {env_loader}: environment-only"]


# ---------------------------------------------------------------------------
# Claude Code: the agent process environment
# ---------------------------------------------------------------------------


def _claude_options(monkeypatch, *, ephemeral: bool):
    from twicc import mcp
    from twicc.core.services import trust
    from twicc.providers.claude_code import sessions_watcher
    from twicc.providers.claude_code.agent import agent as module

    captured = []
    fake = SimpleNamespace(connect=AsyncMock(), query=AsyncMock())

    def client(*, options):
        captured.append(options)
        return fake

    monkeypatch.setattr(module, "ClaudeSDKClient", client)
    monkeypatch.setattr(module, "patch_client_for_logging", lambda *args: None)
    monkeypatch.setattr(module, "attach_elicitation_handler", lambda *args: None)
    monkeypatch.setattr(sessions_watcher, "get_watcher", lambda: SimpleNamespace(request_fast_poll=lambda: None))
    monkeypatch.setattr(trust, "project_is_untrusted", lambda project, directory=None: False)
    monkeypatch.setattr(mcp, "mcp_enabled", lambda: False)
    agent = module.ClaudeCodeAgent(
        "id",
        "project",
        "/project",
        AgentSettings(permission_mode="default"),
        AsyncMock(),
        AsyncMock(),
        AsyncMock(),
        ephemeral=ephemeral,
    )
    agent._resolve_and_create_work_dirs = AsyncMock(return_value=[])
    agent._seed_context_baseline = AsyncMock()
    agent._reconcile_context = AsyncMock()
    agent._run_message_loop = AsyncMock()

    async def run():
        await agent.start("prompt", AsyncMock(), resume=False)
        if agent._message_loop_task:
            await agent._message_loop_task

    asyncio.run(run())
    assert agent.error is None
    return captured[0]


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


def _codex_config(monkeypatch, *, ephemeral: bool):
    from openai_codex import CodexConfig

    from tests.test_codex_thread_work_dirs import _install_factory_fakes
    from twicc.providers.codex.agent import manager as module

    codex, _ = _install_factory_fakes(monkeypatch, [])
    config = CodexConfig(env={"PATH": "/codex-path"}, config_overrides=("model_catalog_json=\"/catalog\"",))

    async def make_config(**kwargs):
        return config

    monkeypatch.setattr(module, "make_codex_config", make_config)
    codex._ensure_initialized = AsyncMock()
    codex._client = SimpleNamespace(
        request=AsyncMock(return_value=SimpleNamespace(config=SimpleNamespace(model_dump=dict)))
    )
    asyncio.run(
        module.CodexAgentManager()._create_agent(
            "draft", "project", "/project", resume=False, settings=AgentSettings(permission_mode="auto"),
            ephemeral=ephemeral,
        )
    )
    return config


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
