"""The permission clamp of an untrusted project is documented wherever agents read about permission modes."""

from __future__ import annotations

from pathlib import Path


def test_every_clamped_permission_alias_is_documented():
    """Every permissive alias is clamped in an untrusted project: the help and the documents name them all."""
    from twicc.cli._drop_request.help_strings import PERMISSION_UNTRUSTED_HINT
    from twicc.providers.claude_code.constants import AGENT_SETTINGS_ALIASES as CLAUDE_ALIASES
    from twicc.providers.codex.constants import AGENT_SETTINGS_ALIASES as CODEX_ALIASES

    clamped = set()
    for aliases in (CLAUDE_ALIASES, CODEX_ALIASES):
        trusted = aliases["permission_mode"]
        untrusted = aliases["permission_mode_if_untrusted"]
        clamped |= {alias for alias in trusted if alias not in untrusted}
    # ``strict`` is clamped on Claude Code only; the documents name it apart.
    permissive = clamped - {"strict"}
    assert permissive == {"open", "full", "yolo", "bypass"}

    assert all(f"'{alias}'" in PERMISSION_UNTRUSTED_HINT for alias in clamped)
    repository = Path(__file__).resolve().parents[1]
    skills = repository / "src/twicc/agent/plugin/twicc/skills"
    documents = [
        skills / "twicc-create-session/agent-settings.md",
        skills / "twicc-create-session/session-behavior.md",
        skills / "twicc-update-session/settings.md",
        skills / "twicc-orchestration/SKILL.md",
        repository / "SKILLS-AND-CLI.md",
    ]
    for document in documents:
        # The sentence on the clamp names every clamped alias.
        clamp_lines = [line for line in document.read_text().splitlines() if "clamp" in line]
        assert any(all(f"`{alias}`" in line for alias in permissive) for line in clamp_lines), document.name
