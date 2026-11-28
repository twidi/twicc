"""Hybrid composer readiness against real CLI 2.1.332 screens (design doc §7)."""

import pytest

from twicc.providers.claude_code.agent.hybrid import tmux

RULE = "─" * 80
NBSP_PROMPT = "❯\xa0"

SHORT_TITLE = "\n".join([" Fix the build ─────────────────────────────────────────────", NBSP_PROMPT, RULE, "  ⏵⏵ accept edits on"])
CUT_TITLE = "\n".join([
    " Hybrid code mode test. Step 1: in one REPL call, run `date > /tmp/twicc-code… ─",
    NBSP_PROMPT, RULE, "  ⏵⏵ accept edits on (shift+tab to cycle)",
])
WRAPPED_TITLE_TAIL = "\n".join(["backend ──", NBSP_PROMPT, RULE])
NO_TITLE = "\n".join([RULE, NBSP_PROMPT, RULE])

TRUST_DIALOG = "\n".join([
    RULE, " Accessing workspace:", " /tmp/twicc-codemode-test", " ❯ No, exit", "   Yes, I trust this folder",
    " Enter to confirm · Esc to cancel",
])
CODE_MODE_DIALOG = "\n".join([
    RULE, "  Code Mode (experimental)", "  ❯ No, start without it", "    Yes, turn on Code Mode",
    "  Enter to confirm · Esc to start without it",
])
PERMISSION_PROMPT = "\n".join([
    RULE, " Bash command", " echo hi > /tmp/twicc-codemode-test/out.txt", " Do you want to proceed?",
    " ❯ 1. Yes", "   2. No", " Esc to cancel · Tab to amend",
])
QUESTION = "\n".join([
    RULE, " ☐ Color", "Pick a color?", "❯ 1. Red", "     A warm color", "  2. Blue", RULE, "  3. Chat about this",
    "Enter to select · ↑/↓ to navigate · Esc to cancel",
])
TYPED_TEXT = "\n".join([CUT_TITLE.splitlines()[0], "❯ draft the user is typing", RULE])


@pytest.mark.parametrize("screen", [SHORT_TITLE, CUT_TITLE, WRAPPED_TITLE_TAIL, NO_TITLE], ids=["short", "cut", "wrapped", "none"])
def test_empty_composer_ready(monkeypatch, screen):
    monkeypatch.setattr(tmux, "capture_pane", lambda session_id: screen)
    assert tmux.composer_ready("s") is True


@pytest.mark.parametrize(
    "screen", [TRUST_DIALOG, CODE_MODE_DIALOG, PERMISSION_PROMPT, QUESTION, TYPED_TEXT],
    ids=["trust", "code-mode", "permission", "question", "typed"],
)
def test_dialogs_and_drafts_not_ready(monkeypatch, screen):
    monkeypatch.setattr(tmux, "capture_pane", lambda session_id: screen)
    assert tmux.composer_ready("s") is False


def test_composer_text_under_cut_title():
    assert tmux._composer_text(TYPED_TEXT) == "draft the user is typing"
    assert tmux._composer_text(CUT_TITLE) == ""
