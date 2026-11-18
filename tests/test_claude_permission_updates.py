"""Permission updates between the Claude Code CLI, the SDK and the UI.

Since SDK 0.2.184, ``PermissionUpdate.to_dict()`` raises ``ValueError`` for a type it does
not know or a field its type needs, omits ``ruleContent`` when it is ``None`` and sends
``destination: "session"`` when none is set. TwiCC must neither fail a request on one odd
update nor keep the old ``ruleContent: ""`` workaround.
"""

from __future__ import annotations

from unittest.mock import MagicMock

from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny, PermissionUpdate

from twicc.providers.claude_code.agent import permissions
from twicc.providers.claude_code.agent.hybrid.responses import to_hook_output
from twicc.providers.claude_code.agent.permissions import (
    permission_update_to_dict,
    serialize_and_filter_suggestions,
)

CWD = "/work/project"

RULE_WITH_CONTENT = {
    "type": "addRules",
    "rules": [{"toolName": "Bash", "ruleContent": "echo:*"}],
    "behavior": "allow",
    "destination": "localSettings",
}
WHOLE_TOOL_RULE = {"type": "addRules", "rules": [{"toolName": "Read"}], "behavior": "allow", "destination": "session"}
UNKNOWN_TYPE = {"type": "somethingNew", "destination": "session"}
MISSING_BEHAVIOR = {"type": "addRules", "rules": [{"toolName": "Bash"}], "destination": "session"}


def _updates(*raws: dict) -> list[PermissionUpdate]:
    return [PermissionUpdate.from_dict(raw) for raw in raws]


# ----------------------------------------------------------------------
# permission_update_to_dict
# ----------------------------------------------------------------------


def test_a_valid_update_is_serialized() -> None:
    assert permission_update_to_dict(PermissionUpdate.from_dict(RULE_WITH_CONTENT)) == RULE_WITH_CONTENT


def test_an_already_serialized_dict_is_returned_as_is() -> None:
    assert permission_update_to_dict(RULE_WITH_CONTENT) is RULE_WITH_CONTENT


def test_an_update_the_sdk_cannot_serialize_gives_none_and_a_warning(monkeypatch) -> None:
    # The module logger is replaced: the app logging setup can filter or disable real records.
    fake_logger = MagicMock()
    monkeypatch.setattr(permissions, "logger", fake_logger)
    assert permission_update_to_dict(PermissionUpdate.from_dict(UNKNOWN_TYPE)) is None
    fake_logger.warning.assert_called_once()
    assert "somethingNew" in str(fake_logger.warning.call_args)


def test_an_update_lacking_a_required_field_gives_none() -> None:
    assert permission_update_to_dict(PermissionUpdate.from_dict(MISSING_BEHAVIOR)) is None


# ----------------------------------------------------------------------
# serialize_and_filter_suggestions
# ----------------------------------------------------------------------


def test_an_odd_suggestion_is_dropped_and_the_others_are_kept() -> None:
    result = serialize_and_filter_suggestions(
        _updates(RULE_WITH_CONTENT, UNKNOWN_TYPE, MISSING_BEHAVIOR, WHOLE_TOOL_RULE), CWD,
    )
    assert result == [RULE_WITH_CONTENT, WHOLE_TOOL_RULE]


def test_a_whole_tool_rule_has_no_rule_content_key() -> None:
    [suggestion] = serialize_and_filter_suggestions(_updates(WHOLE_TOOL_RULE), CWD)
    assert suggestion["rules"] == [{"toolName": "Read"}]


def test_a_suggestion_without_destination_reads_session() -> None:
    raw = {k: v for k, v in RULE_WITH_CONTENT.items() if k != "destination"}
    [suggestion] = serialize_and_filter_suggestions(_updates(raw), CWD)
    assert suggestion["destination"] == "session"


# ----------------------------------------------------------------------
# The answer the UI sends back (ws.py rebuilds it with PermissionUpdate.from_dict)
# ----------------------------------------------------------------------


def test_a_whole_tool_rule_goes_back_to_the_cli_without_rule_content() -> None:
    # The UI drops an empty ruleContent from the rule; the CLI rejects "ruleContent": null.
    [suggestion] = serialize_and_filter_suggestions(_updates(WHOLE_TOOL_RULE), CWD)
    wire = PermissionUpdate.from_dict(suggestion).to_dict()
    assert wire["rules"] == [{"toolName": "Read"}]


def test_a_rule_with_content_survives_the_round_trip() -> None:
    [suggestion] = serialize_and_filter_suggestions(_updates(RULE_WITH_CONTENT), CWD)
    assert PermissionUpdate.from_dict(suggestion).to_dict() == RULE_WITH_CONTENT


# ----------------------------------------------------------------------
# Hybrid hook output
# ----------------------------------------------------------------------


def _decision(response) -> dict:
    return to_hook_output(response)["hookSpecificOutput"]["decision"]


def test_the_hook_output_carries_the_serialized_updates() -> None:
    decision = _decision(PermissionResultAllow(updated_permissions=_updates(RULE_WITH_CONTENT, WHOLE_TOOL_RULE)))
    assert decision["updatedPermissions"] == [RULE_WITH_CONTENT, WHOLE_TOOL_RULE]


def test_the_hook_output_sends_all_updates_or_none() -> None:
    # An update the SDK cannot serialize may be a restriction the others come with.
    decision = _decision(PermissionResultAllow(updated_permissions=_updates(RULE_WITH_CONTENT, UNKNOWN_TYPE)))
    assert decision["behavior"] == "allow"
    assert "updatedPermissions" not in decision


def test_the_hook_output_keeps_the_updated_input_when_updates_are_dropped() -> None:
    decision = _decision(
        PermissionResultAllow(updated_input={"answers": {"q": "a"}}, updated_permissions=_updates(UNKNOWN_TYPE)),
    )
    assert decision["updatedInput"] == {"answers": {"q": "a"}}


def test_a_deny_has_no_updates() -> None:
    assert _decision(PermissionResultDeny(message="no")) == {"behavior": "deny", "message": "no"}

