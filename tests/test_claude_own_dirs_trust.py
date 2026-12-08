"""TwiCC trusts its own ``--add-dir`` roots in the CLI, so a hybrid start opens no trust dialog.

The interactive CLI asks "Adding a new directory: … Do you trust it?" for each
``--add-dir`` that no trusted ``projects`` entry covers; an entry covers its
subtree (verified on CLI 2.1.332, in and out of a git repository, through a
symlink too). Nobody answers in tmux, so the start timed out.
"""

import asyncio

import orjson
import pytest

from twicc.providers.claude_code import trust as claude_trust
from twicc.providers.claude_code.agent.hybrid.agent import HybridClaudeAgent
from twicc.providers.helpers import AgentSettings


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / ".claude.json"
    monkeypatch.setattr("twicc.provider_homes.claude_global_config_path", lambda: path)
    return path


def _projects(path):
    return orjson.loads(path.read_bytes())["projects"]


def test_missing_roots_are_trusted_in_one_write_keeping_every_other_key(config, monkeypatch):
    config.write_bytes(orjson.dumps({
        "hasCompletedOnboarding": True,
        "projects": {"/work": {"hasTrustDialogAccepted": True, "allowedTools": ["Bash"]}, "/data/hybrid": {"x": 1}},
    }))
    writes = []
    real = claude_trust._mutate_trust
    monkeypatch.setattr(claude_trust, "_mutate_trust", lambda *args, **kwargs: writes.append(args) or real(*args, **kwargs))

    assert claude_trust.ensure_own_dirs_trusted(["/data/scratch", "/data/artifacts", "/data/hybrid"]) == [
        "/data/artifacts", "/data/hybrid", "/data/scratch"]
    assert len(writes) == 1
    data = orjson.loads(config.read_bytes())
    assert data["hasCompletedOnboarding"] is True
    assert data["projects"]["/work"] == {"hasTrustDialogAccepted": True, "allowedTools": ["Bash"]}
    assert data["projects"]["/data/hybrid"] == {"x": 1, "hasTrustDialogAccepted": True}
    assert data["projects"]["/data/artifacts"] == {"hasTrustDialogAccepted": True}


def test_trusted_roots_cost_one_read_and_no_write(config, monkeypatch):
    config.write_bytes(orjson.dumps({"projects": {"/data/hybrid": {"hasTrustDialogAccepted": True}}}))
    monkeypatch.setattr(claude_trust, "_mutate_trust", lambda *args, **kwargs: pytest.fail("no write expected"))
    assert claude_trust.ensure_own_dirs_trusted(["/data/hybrid"]) == []


def test_a_false_on_an_own_root_is_overwritten(config):
    """The CLI writes ``false`` by itself for a working directory it ran in untrusted: no decision."""
    config.write_bytes(orjson.dumps({"projects": {"/data/scratch": {"hasTrustDialogAccepted": False, "x": 1}}}))
    assert claude_trust.ensure_own_dirs_trusted(["/data/scratch"]) == ["/data/scratch"]
    assert _projects(config)["/data/scratch"] == {"hasTrustDialogAccepted": True, "x": 1}


def test_only_actual_writes_are_reported(config):
    config.write_bytes(b"[1, 2]")  # a JSON value _mutate_trust refuses to rewrite
    assert claude_trust.ensure_own_dirs_trusted(["/data/hybrid"]) == []
    assert config.read_bytes() == b"[1, 2]"


def test_an_unreadable_config_is_never_rewritten(config):
    config.write_bytes(b"{not json")
    assert claude_trust.ensure_own_dirs_trusted(["/data/hybrid"]) == []
    assert config.read_bytes() == b"{not json"


def test_a_missing_config_gets_the_roots(config):
    assert claude_trust.ensure_own_dirs_trusted(["/data/hybrid"]) == ["/data/hybrid"]
    assert _projects(config) == {"/data/hybrid": {"hasTrustDialogAccepted": True}}


def test_a_hybrid_start_trusts_the_roots_of_its_add_dirs(config, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from twicc.core.services import trust
    from twicc.providers.claude_code import sessions_watcher
    from twicc.providers.claude_code.agent.hybrid import agent as hybrid_module

    data = tmp_path / "data"
    monkeypatch.setattr("twicc.paths.get_data_dir", lambda: data)
    # An add-dir outside the data dir never makes its parent trusted.
    work_dirs = [str(data / "artifacts" / "s"), str(data / "scratch" / "s"), str(tmp_path / "user" / "project")]
    monkeypatch.setattr(trust, "project_is_untrusted", lambda project_id, directory=None: False)
    monkeypatch.setattr(sessions_watcher, "get_watcher", lambda: SimpleNamespace(request_fast_poll=lambda: None))
    monkeypatch.setattr(hybrid_module, "write_addendum_file", lambda session_id, addendum: None)
    monkeypatch.setattr(hybrid_module, "get_session_hybrid_dir", lambda session_id: data / "hybrid" / "s")
    argv = {}
    monkeypatch.setattr(hybrid_module, "build_argv", lambda **kwargs: argv.update(kwargs) or ["claude"])
    trusted_at_launch = []

    def create_session(*args):
        # The CLI reads its trust at start: the entries must exist before.
        trusted_at_launch.append(set(_projects(config)))

    for name, value in (("session_exists", lambda *a: False), ("create_session", create_session),
                        ("pane_status", lambda *a: (123, False)), ("paste_text", lambda *a: None),
                        ("composer_ready", lambda *a: True), ("capture_pane", lambda *a: "")):
        monkeypatch.setattr(hybrid_module.hybrid_tmux, name, value)
    agent = HybridClaudeAgent("s", "project", "/tmp", AgentSettings(permission_mode="default"))
    agent._state_change_callback = AsyncMock()
    agent._read_system_prompt_addendum = lambda: None
    agent._resolve_temp_title = AsyncMock(return_value="t")
    agent._resolve_and_create_work_dirs = AsyncMock(return_value=work_dirs)
    agent._start_needs_code_mode = AsyncMock(return_value=False)
    agent._start_liveness_monitor = lambda: None

    async def scenario():
        await agent.start("hi", AsyncMock(), resume=False)
        if agent._first_paste_task is not None:
            await agent._first_paste_task

    asyncio.run(scenario())
    roots = {str(data / "artifacts"), str(data / "scratch"), str(data / "hybrid")}
    assert trusted_at_launch == [roots]
    assert set(_projects(config)) == roots
    assert argv["add_dirs"] == [*work_dirs, str(data / "hybrid" / "s")]


def test_a_failing_trust_write_does_not_block_the_start(monkeypatch):
    def broken(directories):
        raise OSError("read-only home")

    monkeypatch.setattr(claude_trust, "ensure_own_dirs_trusted", broken)
    agent = HybridClaudeAgent("s", "project", "/tmp", AgentSettings())
    asyncio.run(agent._trust_own_dirs())  # logs, does not raise


# ---------------------------------------------------------------------------
# The shared writer, as the project-trust sync uses it
# ---------------------------------------------------------------------------


def test_write_trust_follows_each_human_decision(config):
    for value in (True, False, True):
        claude_trust.write_trust("/projects/a", value)
        assert _projects(config)["/projects/a"] == {"hasTrustDialogAccepted": value}


def test_write_trust_keeps_every_other_key_of_the_user_config(config):
    config.write_bytes(orjson.dumps({
        "hasCompletedOnboarding": True,
        "projects": {"/work": {"hasTrustDialogAccepted": True, "allowedTools": ["Bash"]}, "/projects/b": {"x": 1}},
    }))

    claude_trust.write_trust("/projects/b", True)
    claude_trust.write_trust("/projects/a", False)

    data = orjson.loads(config.read_bytes())
    assert data["hasCompletedOnboarding"] is True
    assert data["projects"]["/work"] == {"hasTrustDialogAccepted": True, "allowedTools": ["Bash"]}
    assert data["projects"]["/projects/b"] == {"x": 1, "hasTrustDialogAccepted": True}
    assert data["projects"]["/projects/a"] == {"hasTrustDialogAccepted": False}


@pytest.mark.parametrize("change", [
    lambda: claude_trust.write_trust("/projects/a", True),
    lambda: claude_trust.write_trust("/projects/a", False),
    lambda: claude_trust.clear_trust("/projects/a"),
], ids=["trust", "untrust", "clear"])
def test_an_unparseable_config_is_never_rewritten(config, change):
    config.write_bytes(b"{not json")
    change()
    assert config.read_bytes() == b"{not json"


def test_an_unchanged_decision_rewrites_nothing(config):
    claude_trust.write_trust("/projects/a", True)
    before = config.stat()
    assert claude_trust._mutate_trust({"/projects/a": True}) == []
    after = config.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_clear_trust_removes_only_the_flag(config):
    config.write_bytes(orjson.dumps({"projects": {"/projects/a": {"hasTrustDialogAccepted": True, "allowedTools": []}}}))
    claude_trust.clear_trust("/projects/a")
    assert _projects(config)["/projects/a"] == {"allowedTools": []}
    before = config.stat()
    claude_trust.clear_trust("/projects/a")  # absent flag: no write
    claude_trust.clear_trust("/projects/never")
    assert config.stat().st_mtime_ns == before.st_mtime_ns


def test_write_trust_refuses_an_invalid_config(config):
    config.write_bytes(b"{broken")
    claude_trust.write_trust("/projects/a", True)
    assert config.read_bytes() == b"{broken"
