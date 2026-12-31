"""The SDK model string must be one the CLI accepts on a live model switch.

The CLI refuses ``set_model('haiku[1m]')``: the ``haiku`` setting switches
models in plan mode and "has no 1M form". The model's full name with the
suffix (``claude-haiku-5-5[1m]``) is accepted, at start and on a live switch.
Other latest aliases keep their ``[1m]`` form (``sonnet[1m]`` is accepted).
"""

import pytest

from twicc.core.enums import Provider
from twicc.providers.helpers import AgentSettings, get_provider_helpers

ONE_M = 1_000_000
STANDARD = 200_000


@pytest.fixture
def helpers():
    return get_provider_helpers(Provider.CLAUDE_CODE)


def test_haiku_with_1m_goes_out_under_its_full_name(helpers):
    haiku = helpers.find_model("haiku")
    assert haiku is not None and haiku.latest and haiku.provider_extra.supports_1m

    assert helpers.resolve_sdk_model("haiku", ONE_M) == f"{haiku.full_name}[1m]"


def test_haiku_without_1m_keeps_its_alias(helpers):
    assert helpers.resolve_sdk_model("haiku", STANDARD) == "haiku"


@pytest.mark.parametrize("alias", ["sonnet", "opus"])
def test_other_latest_aliases_keep_their_1m_form(helpers, alias):
    assert helpers.resolve_sdk_model(alias, ONE_M) == f"{alias}[1m]"


@pytest.mark.parametrize("alias", ["opus", "sonnet"])
def test_claude_56_aliases_and_pinned_55(helpers, alias):
    latest = helpers.find_model(alias)
    assert latest.full_name == f"claude-{alias}-5-6"
    assert helpers.resolve_sdk_model(f"{alias}-5.5", ONE_M) == f"claude-{alias}-5-5[1m]"

    settings = AgentSettings(selected_model=alias, thinking_enabled=False, fast_mode=True)
    adjusted = helpers.enforce_agent_settings_consistency(settings)
    assert adjusted.thinking_enabled is True
    assert adjusted.fast_mode is False
    pinned = helpers.enforce_agent_settings_consistency(settings._replace(selected_model=f"{alias}-5.5"))
    assert pinned.fast_mode is (alias == "opus")
