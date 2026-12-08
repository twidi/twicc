"""Writes of the Claude Code per-project trust flag into the CLI's global config file.

``write_trust`` and ``clear_trust`` change only ``hasTrustDialogAccepted`` of one
project entry. Every other key of the user config stays, and a file that is not
a JSON object is never rewritten.
"""

import orjson
import pytest

from twicc.providers.claude_code import trust as claude_trust


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / ".claude.json"
    monkeypatch.setattr("twicc.provider_homes.claude_global_config_path", lambda: path)
    return path


def _projects(path):
    return orjson.loads(path.read_bytes())["projects"]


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


@pytest.mark.parametrize("content", [b"{not json", b"[1, 2]"], ids=["invalid", "not-an-object"])
@pytest.mark.parametrize("change", [
    lambda: claude_trust.write_trust("/projects/a", True),
    lambda: claude_trust.write_trust("/projects/a", False),
    lambda: claude_trust.clear_trust("/projects/a"),
], ids=["trust", "untrust", "clear"])
def test_an_unparseable_config_is_never_rewritten(config, change, content):
    config.write_bytes(content)
    change()
    assert config.read_bytes() == content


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
