"""devctl's provider-home handling (section 9 of the provider-home design)."""

import importlib.util
from pathlib import Path

import pytest


def _load_devctl():
    path = Path(__file__).resolve().parents[1] / "devctl.py"
    spec = importlib.util.spec_from_file_location("devctl", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def devctl_script():
    """The script, executed once: the tests change it through ``monkeypatch`` only, and it keeps no state."""
    return _load_devctl()


@pytest.fixture
def devctl(devctl_script, tmp_path, monkeypatch):
    module = devctl_script
    monkeypatch.setattr(module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(module, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(module, "is_git_worktree", lambda: False)
    return module


def test_purge_provider_home_vars(devctl):
    env = {"CLAUDE_CONFIG_DIR": "/a", "CLAUDE_SECURESTORAGE_CONFIG_DIR": "", "CODEX_HOME": "/b", "PATH": "/bin"}
    devctl.purge_provider_home_vars(env)
    assert env == {"PATH": "/bin"}


def test_provider_home_env_only_defined_keys(devctl):
    assert devctl.provider_home_env({"CODEX_HOME": "/b", "TWICC_PORT": "3500"}) == {"CODEX_HOME": "/b"}
    assert devctl.provider_home_env({"CLAUDE_SECURESTORAGE_CONFIG_DIR": ""}) == {"CLAUDE_SECURESTORAGE_CONFIG_DIR": ""}
    assert devctl.provider_home_env({}) == {}


def test_build_process_env_keeps_no_inherited_home_and_readds_the_env_ones(devctl, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/inherited-claude")
    monkeypatch.setenv("CODEX_HOME", "/inherited-codex")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "sdk-py")
    devctl.ENV_FILE.write_text("CODEX_HOME=/mine\nTWICC_PORT=3500\n")
    env = devctl.build_process_env({"env": {"TWICC_DEBUG": "1"}})
    assert "CLAUDE_CONFIG_DIR" not in env
    assert env["CODEX_HOME"] == "/mine"
    assert "CLAUDE_CODE_ENTRYPOINT" not in env
    assert env["TWICC_DEBUG"] == "1"


def test_build_process_env_without_env_file(devctl, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", "/inherited-codex")
    env = devctl.build_process_env({})
    assert "CODEX_HOME" not in env


def test_worktree_codex_plugin_flag_only_without_own_home(devctl, monkeypatch):
    monkeypatch.setattr(devctl, "is_git_worktree", lambda: True)
    config = devctl.get_process_config(3501, 5174)
    backend_env = config["back"]["env"]
    assert backend_env["TWICC_NO_CODEX_PLUGIN"] == "1"
    assert "TWICC_NO_TMUX_CLEANUP" not in backend_env

    devctl.ENV_FILE.write_text("CODEX_HOME=/mine\n")
    config = devctl.get_process_config(3501, 5174)
    assert "TWICC_NO_CODEX_PLUGIN" not in config["back"]["env"]


def test_describe_provider_homes(devctl):
    home = Path.home()
    assert devctl.describe_provider_homes({}) == [
        f"Claude Code home: {home / '.claude'} (default)",
        f"Codex home: {home / '.codex'} (default)",
    ]
    assert devctl.describe_provider_homes({
        "CLAUDE_CONFIG_DIR": "/x", "CLAUDE_SECURESTORAGE_CONFIG_DIR": "", "CODEX_HOME": "/y",
    }) == [
        "Claude Code home: /x (CLAUDE_CONFIG_DIR from .env)",
        f"Claude Code credentials: {home / '.claude'} (CLAUDE_SECURESTORAGE_CONFIG_DIR empty)",
        "Codex home: /y (CODEX_HOME from .env)",
    ]
    assert devctl.describe_provider_homes({"CLAUDE_SECURESTORAGE_CONFIG_DIR": "/z"})[1] == (
        "Claude Code credentials: /z (CLAUDE_SECURESTORAGE_CONFIG_DIR from .env)"
    )


def test_line_warnings_for_non_plain_lines(devctl):
    devctl.ENV_FILE.write_text(
        "export CLAUDE_CONFIG_DIR=/x\n"
        "CODEX_HOME=${HOME}/codex\n"
        "CLAUDE_SECURESTORAGE_CONFIG_DIR=/y # keep\n"
        "TWICC_PORT=3500 # unrelated key, not checked\n"
        "# CODEX_HOME=/commented\n"
    )
    warnings = devctl.provider_home_line_warnings()
    assert len(warnings) == 3
    assert "CLAUDE_CONFIG_DIR" in warnings[0] and "'export ' prefix" in warnings[0]
    assert "CODEX_HOME" in warnings[1] and "interpolation" in warnings[1]
    assert "CLAUDE_SECURESTORAGE_CONFIG_DIR" in warnings[2] and "inline '#' comment" in warnings[2]


def test_line_warnings_plain_lines_are_silent(devctl):
    devctl.ENV_FILE.write_text("CLAUDE_CONFIG_DIR=/x\nCODEX_HOME=/y\nCLAUDE_SECURESTORAGE_CONFIG_DIR=\n")
    assert devctl.provider_home_line_warnings() == []


def test_unused_home_hints(devctl, tmp_path):
    codex = tmp_path / "codex"
    codex.mkdir()
    (codex / "tmp").mkdir()  # what Codex creates on its first run — no signal
    claude = tmp_path / "claude"
    claude.mkdir()
    hints = devctl.provider_home_hints({"CODEX_HOME": str(codex), "CLAUDE_CONFIG_DIR": str(claude)})
    assert hints == [
        f'CODEX_HOME={codex} looks unused: run "twicc codex login" from this instance\'s terminal',
        f"CLAUDE_CONFIG_DIR={claude} looks unused: log in from a Claude session of this instance",
    ]
    (codex / "auth.json").write_text("{}")
    (claude / "projects").mkdir()
    assert devctl.provider_home_hints({"CODEX_HOME": str(codex), "CLAUDE_CONFIG_DIR": str(claude)}) == []
    # Credentials elsewhere → the Claude check is skipped
    (claude / "projects").rmdir()
    assert devctl.provider_home_hints({
        "CLAUDE_CONFIG_DIR": str(claude), "CLAUDE_SECURESTORAGE_CONFIG_DIR": "",
    }) == []
    assert devctl.provider_home_hints({}) == []


def test_kill_tmux_refuses_on_the_default_data_dir(devctl, monkeypatch):
    monkeypatch.setattr(devctl, "DATA_DIR", devctl.DEFAULT_DATA_DIR)
    with pytest.raises(SystemExit) as exc:
        devctl.kill_tmux()
    assert exc.value.code == 1


def _kill_tmux_calls(devctl, monkeypatch):
    calls = []

    class Result:
        returncode = 0

    monkeypatch.setattr(devctl.shutil, "which", lambda name: "/usr/bin/tmux")
    monkeypatch.setattr(devctl.subprocess, "run", lambda argv, **kw: calls.append(argv) or Result())
    devctl.kill_tmux()
    return calls


@pytest.mark.parametrize("env_line", [None, "TWICC_CLAUDE_HYBRID_ENABLED=0", "TWICC_CLAUDE_HYBRID_ENABLED=1"])
@pytest.mark.parametrize("inherited", [None, "0", "1"])
def test_kill_tmux_always_targets_both_suffixed_sockets(devctl, monkeypatch, env_line, inherited):
    """The terminal socket and the legacy socket of the removed hybrid mode, whatever the flag says.

    Both sockets are suffixed per data dir, so neither can reach another
    instance. A leftover hybrid flag, in the ``.env`` or inherited, is ignored.
    """
    if inherited is None:
        monkeypatch.delenv("TWICC_CLAUDE_HYBRID_ENABLED", raising=False)
    else:
        monkeypatch.setenv("TWICC_CLAUDE_HYBRID_ENABLED", inherited)
    if env_line is not None:
        devctl.ENV_FILE.write_text(env_line + "\n")

    calls = _kill_tmux_calls(devctl, monkeypatch)

    terminal_socket, legacy_socket = devctl.tmux_socket_names()
    assert terminal_socket != "twicc"
    assert legacy_socket == "twicc-hybrid" + devctl.tmux_socket_suffix() != "twicc-hybrid"
    assert calls == [
        ["/usr/bin/tmux", "-L", terminal_socket, "kill-server"],
        ["/usr/bin/tmux", "-L", legacy_socket, "kill-server"],
    ]


def test_status_prints_the_terminal_socket_only(devctl, monkeypatch, capsys):
    """A leftover hybrid flag in the ``.env`` changes nothing: the legacy socket is never printed."""
    devctl.ENV_FILE.write_text("TWICC_CLAUDE_HYBRID_ENABLED=1\n")
    monkeypatch.setattr(devctl, "print_provider_homes", lambda: None)
    monkeypatch.setattr(devctl, "is_running", lambda key, processes: (False, None))
    processes = {"back": {"name": "Backend", "port": 1}, "front": {"name": "Frontend", "port": 2}}

    devctl.status(processes)

    out = capsys.readouterr().out
    terminal_socket, _ = devctl.tmux_socket_names()
    assert f"tmux socket: terminals -L {terminal_socket}\n" in out
    assert "twicc-hybrid" not in out
    assert "hybrid" not in out.lower()


# --fresh-providers: the fresh Claude home skips the CLI's first-run screens


@pytest.fixture
def fresh(devctl, tmp_path, monkeypatch):
    main = tmp_path / "main-claude.json"
    monkeypatch.setattr(devctl, "main_instance_claude_config", lambda: main)
    monkeypatch.setattr(devctl, "main_instance_codex_home", lambda: tmp_path / "no-codex")
    return devctl, main, tmp_path / devctl.PROVIDER_HOMES_DIR_NAME / "claude" / ".claude.json"


def test_a_fresh_claude_home_gets_the_onboarding_and_the_main_theme(fresh):
    import json
    import stat

    devctl, main, seeded = fresh
    main.write_text(json.dumps({"theme": "light-daltonized", "hasCompletedOnboarding": True, "oauthAccount": {"x": 1},
                                "projects": {"/p": {"hasTrustDialogAccepted": True}}}))
    devctl.setup_fresh_provider_homes()
    # Only what skips the first-run screens: no account, no project trust.
    assert json.loads(seeded.read_text()) == {"hasCompletedOnboarding": True, "theme": "light-daltonized"}
    assert stat.S_IMODE(seeded.stat().st_mode) == 0o600


def test_without_a_readable_main_config_the_onboarding_alone_is_seeded(fresh):
    import json

    devctl, main, seeded = fresh
    main.write_text("{broken")
    devctl.setup_fresh_provider_homes()
    assert json.loads(seeded.read_text()) == {"hasCompletedOnboarding": True}


def test_a_home_configured_before_the_seeding_gets_it_once(fresh):
    import json

    devctl, main, seeded = fresh
    seeded.parent.mkdir(parents=True)
    devctl.ENV_FILE.write_text(f"CLAUDE_CONFIG_DIR={seeded.parent}\nCLAUDE_SECURESTORAGE_CONFIG_DIR=\n")
    devctl.setup_fresh_provider_homes()
    assert json.loads(seeded.read_text()) == {"hasCompletedOnboarding": True}
    seeded.write_text('{"numStartups": 3}')  # the CLI rewrote it since
    devctl.setup_fresh_provider_homes()
    assert seeded.read_text() == '{"numStartups": 3}'


def test_a_home_configured_elsewhere_is_left_alone(fresh, tmp_path):
    devctl, main, seeded = fresh
    elsewhere = tmp_path / "my-claude"
    elsewhere.mkdir()
    devctl.ENV_FILE.write_text(f"CLAUDE_CONFIG_DIR={elsewhere}\n")
    devctl.setup_fresh_provider_homes()
    assert not (elsewhere / ".claude.json").exists()
    assert not seeded.exists()
