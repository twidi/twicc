"""Agent-settings change classification: one table per provider, no override.

The per-call ``categories`` override existed only for the removed hybrid CLI
mode. Every provider now classifies with its own ``AGENT_SETTINGS_CATEGORIES``.
"""

import inspect

from twicc.providers.claude_code.helpers import ClaudeCodeHelpers
from twicc.providers.helpers import AgentSettingCategory, AgentSettings, BaseProviderHelpers


def test_classify_has_no_categories_parameter():
    params = inspect.signature(BaseProviderHelpers.classify_agent_settings_changes).parameters
    assert list(params) == ["self", "current", "requested"]


def test_claude_classifies_with_its_own_table():
    helpers = ClaudeCodeHelpers()
    current = AgentSettings(permission_mode="default", selected_model="opus", effort="high")
    requested = AgentSettings(permission_mode="plan", selected_model="sonnet", effort="low")
    changes = helpers.classify_agent_settings_changes(current, requested)
    assert changes[AgentSettingCategory.LIVE] == ["permission_mode"]
    assert changes[AgentSettingCategory.IDLE] == ["selected_model"]
    assert changes[AgentSettingCategory.STARTUP] == ["effort"]
