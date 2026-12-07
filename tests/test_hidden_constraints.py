"""``validate_hidden_constraints``: the ``--hidden`` rules, their codes and their messages."""

from __future__ import annotations

import pytest

from twicc.cli._drop_request.validation import validate_hidden_constraints
from twicc.providers.helpers import AgentSettings, get_provider_helpers


def outcome(errors):
    return [(error.field, error.code, str(error.message), error.message.ui_message["key"]) for error in errors]


def test_a_visible_session_has_no_constraint():
    assert validate_hidden_constraints("claude_code", AgentSettings(permission_mode="default"), hidden=False) == []


@pytest.mark.parametrize("provider,mode", [("claude_code", "dontAsk"), ("codex", "strict")])
def test_a_non_interactive_mode_without_the_widget_passes(provider, mode):
    settings = AgentSettings(permission_mode=mode, question_widget=False)

    assert validate_hidden_constraints(provider, settings, hidden=True) == []


def test_an_interactive_mode_is_refused():
    errors = validate_hidden_constraints("claude_code", AgentSettings(permission_mode="default"), hidden=True)

    assert outcome(errors) == [(
        "--permission-mode", "hidden_requires_non_interactive",
        ("--hidden requires a non-interactive permission_mode. "
        "Provider claude_code accepts: bypassPermissions, dontAsk. Got: 'default'."),
        "backend.hidden.permission_mode",
    )]


def test_the_question_widget_is_refused():
    errors = validate_hidden_constraints(
        "codex", AgentSettings(permission_mode="yolo", question_widget=True), hidden=True,
    )

    assert outcome(errors) == [(
        "--question-widget", "hidden_incompatible_with_question_widget",
        "--hidden is incompatible with question_widget=True. Pass --no-question-widget to override.",
        "backend.hidden.question_widget",
    )]


def test_both_refusals_come_together():
    errors = validate_hidden_constraints(
        "codex", AgentSettings(permission_mode="auto", question_widget=True), hidden=True,
    )

    assert [error.code for error in errors] == [
        "hidden_requires_non_interactive", "hidden_incompatible_with_question_widget",
    ]


def test_a_provider_without_a_non_interactive_mode_is_refused(monkeypatch):
    helpers = get_provider_helpers("claude_code")
    monkeypatch.setattr(helpers, "NON_INTERACTIVE_PERMISSION_MODES", frozenset())

    errors = validate_hidden_constraints(
        "claude_code", AgentSettings(permission_mode="dontAsk", question_widget=True), hidden=True,
    )

    assert outcome(errors) == [(
        "--hidden", "hidden_unsupported_provider",
        ("--hidden is not supported for provider 'claude_code'. "
        "No non-interactive permission mode is configured for it."),
        "backend.hidden.unsupported_provider",
    )]
