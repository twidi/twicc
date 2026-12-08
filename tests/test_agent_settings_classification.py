"""Agent-settings change classification: each provider classifies with its own ``AGENT_SETTINGS_CATEGORIES``."""

from twicc.providers.claude_code.helpers import ClaudeCodeHelpers
from twicc.providers.helpers import AgentSettingCategory, AgentSettings


def test_claude_classifies_with_its_own_table():
    helpers = ClaudeCodeHelpers()
    current = AgentSettings(permission_mode="default", selected_model="opus", effort="high")
    requested = AgentSettings(permission_mode="plan", selected_model="sonnet", effort="low")
    changes = helpers.classify_agent_settings_changes(current, requested)
    assert changes[AgentSettingCategory.LIVE] == ["permission_mode"]
    assert changes[AgentSettingCategory.IDLE] == ["selected_model"]
    assert changes[AgentSettingCategory.STARTUP] == ["effort"]
