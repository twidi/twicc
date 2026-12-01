"""Regression tests for Claude command frontmatter discovery."""

import pytest

from twicc.providers.claude_code.commands import _parse_frontmatter, _scan_commands_dir, _scan_skills_dir


@pytest.mark.parametrize(
    ("marker", "description"),
    [("|", "Read emails.\nManage contacts.\n"), (">", "Read emails. Manage contacts.\n")],
)
@pytest.mark.parametrize("source", ["skill", "command"])
def test_discovery_reads_multiline_description(tmp_path, marker, description, source):
    content = f"---\nname: hey\ndescription: {marker}\n  Read emails.\n  Manage contacts.\n---\n# HEY\n"
    if source == "skill":
        directory = tmp_path / "hey"
        directory.mkdir()
        (directory / "SKILL.md").write_text(content)
        commands = _scan_skills_dir(tmp_path)
    else:
        (tmp_path / "hey.md").write_text(content)
        commands = _scan_commands_dir(tmp_path)

    assert len(commands) == 1
    assert commands[0].name == "hey"
    assert commands[0].description == description


def test_frontmatter_reads_existing_fields():
    metadata, body = _parse_frontmatter(
        '---\nname: hey\ndescription: "Read emails"\nargument-hint: "[command]"\n'
        "user-invocable: false\nallowed-tools:\n  - Read\n  - Bash\n---\n# HEY\n"
    )
    assert metadata == {
        "name": "hey",
        "description": "Read emails",
        "argument-hint": "[command]",
        "user-invocable": False,
        "allowed-tools": ["Read", "Bash"],
    }
    assert body == "# HEY\n"


@pytest.mark.parametrize("metadata", ["description: [invalid", "- list", "plain scalar", "", "null"])
def test_invalid_or_empty_frontmatter_uses_body_description(tmp_path, metadata):
    (tmp_path / "hey.md").write_text(f"---\n{metadata}\n---\n# Read emails\n")
    commands = _scan_commands_dir(tmp_path)
    assert len(commands) == 1
    assert commands[0].description == "Read emails"


# ── Rescans: the commands task rescans every command file every 5 minutes ────


@pytest.fixture
def yaml_parses(monkeypatch):
    """Count the YAML parses, from an empty frontmatter cache."""
    from collections import OrderedDict

    import yaml

    from twicc.providers.claude_code import commands

    monkeypatch.setattr(commands, "_frontmatter_cache", OrderedDict(), raising=False)
    parses: list[str] = []
    original = yaml.safe_load

    def counting(text):
        parses.append(text)
        return original(text)

    monkeypatch.setattr(yaml, "safe_load", counting)
    return parses


def _write_skill(root, name, description):
    (root / name).mkdir(exist_ok=True)
    (root / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n# {name}\n")


def test_a_rescan_parses_only_the_frontmatter_that_changed(tmp_path, yaml_parses):
    _write_skill(tmp_path, "alpha", "First alpha")
    _write_skill(tmp_path, "beta", "First beta")
    first = _scan_skills_dir(tmp_path)
    assert [command.description for command in first] == ["First alpha", "First beta"]
    assert len(yaml_parses) == 2

    assert _scan_skills_dir(tmp_path) == first
    assert len(yaml_parses) == 2

    _write_skill(tmp_path, "beta", "Second beta")
    assert [command.description for command in _scan_skills_dir(tmp_path)] == ["First alpha", "Second beta"]
    assert len(yaml_parses) == 3


def test_the_frontmatter_cache_is_bounded(tmp_path, yaml_parses, monkeypatch):
    from twicc.providers.claude_code import commands

    monkeypatch.setattr(commands, "_FRONTMATTER_CACHE_SIZE", 2, raising=False)
    texts = [f"---\nname: skill{index}\n---\n" for index in range(3)]
    for text in texts:
        _parse_frontmatter(text)
    assert len(commands._frontmatter_cache) == 2
    _parse_frontmatter(texts[2])  # still cached
    assert len(yaml_parses) == 3
    _parse_frontmatter(texts[0])  # the oldest one went first
    assert len(yaml_parses) == 4


def test_a_caller_cannot_change_the_cached_frontmatter(yaml_parses):
    content = "---\nname: hey\nallowed-tools:\n  - Read\n---\n# HEY\n"
    metadata, _ = _parse_frontmatter(content)
    metadata["name"] = "changed"
    again, body = _parse_frontmatter(content)
    assert again["name"] == "hey"
    assert body == "# HEY\n"
    assert len(yaml_parses) == 1


def test_invalid_frontmatter_warns_at_every_scan(tmp_path, yaml_parses, monkeypatch):
    import logging

    from twicc.providers.claude_code import commands

    # A logging configuration applied by an earlier test can disable existing loggers.
    monkeypatch.setattr(commands.logger, "disabled", False)
    monkeypatch.setattr(commands.logger, "level", logging.WARNING)
    warnings: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record):
            warnings.append(record.getMessage())

    handler = Collect(logging.WARNING)
    commands.logger.addHandler(handler)
    try:
        (tmp_path / "hey.md").write_text("---\ndescription: [invalid\n---\n# Read emails\n")
        assert [command.description for command in _scan_commands_dir(tmp_path)] == ["Read emails"]
        assert [command.description for command in _scan_commands_dir(tmp_path)] == ["Read emails"]
    finally:
        commands.logger.removeHandler(handler)
    assert len(yaml_parses) == 1
    assert len(warnings) == 2
    assert warnings[0] == warnings[1]
    assert warnings[0].startswith("Invalid command YAML frontmatter: while parsing a flow sequence")


@pytest.mark.parametrize(
    ("content", "metadata", "body"),
    [
        ("---\nname: a\n---\nBody", {"name": "a"}, "Body"),
        ("---\nname: a\n---   \n\n\nBody\n", {"name": "a"}, "Body\n"),
        ("---\nname: a---\nBody", {"name": "a"}, "Body"),
        ("---\r\nname: a\r\n---\r\nBody", {"name": "a"}, "Body"),
        ("---\nname: a\n---\n---\nname: b\n---\nc", {"name": "a"}, "---\nname: b\n---\nc"),
        ("---\nname: a\n---", {"name": "a"}, ""),
        ("---\nname: a\n", {}, "---\nname: a\n"),
        ("x\n---\nname: a\n---\nb", {}, "x\n---\nname: a\n---\nb"),
    ],
)
def test_frontmatter_and_body_boundaries(yaml_parses, content, metadata, body):
    assert _parse_frontmatter(content) == (metadata, body)
    # The same answer from the cache.
    assert _parse_frontmatter(content) == (metadata, body)
