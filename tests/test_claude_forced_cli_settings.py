"""The settings TwiCC forces on every Claude launch reach the SDK agent.

``FORCED_CLI_SETTINGS`` holds what the user's own settings.json must not be able to change: today, idle
compaction off (the CLI compacts a 200K+ token conversation left idle for about 54 minutes, and a compaction
nobody asked for must not appear in an idle session). The SDK launch builds its own ``--settings`` JSON, so it
is pinned here; whether the installed CLI still reads the key is the post-bump diagnostic's job
(``scripts/diagnose_claude_sdk.py``), not a unit test's.
"""

import orjson
import pytest

from twicc.providers.claude_code.agent.agent import build_sdk_flag_settings
from twicc.providers.claude_code.constants import FORCED_CLI_SETTINGS


def test_idle_compaction_is_forced_off():
    assert FORCED_CLI_SETTINGS["idleCompaction"] is False


def test_forced_settings_leave_fast_mode_to_the_session():
    """``fastMode`` is the per-session choice each launch path passes itself; the shared table must not shadow it."""
    assert "fastMode" not in FORCED_CLI_SETTINGS


@pytest.mark.parametrize("fast_mode", [True, False])
def test_sdk_settings_carry_the_forced_settings_and_the_fast_mode_choice(fast_mode):
    settings = orjson.loads(build_sdk_flag_settings(fast_mode))
    for key, value in FORCED_CLI_SETTINGS.items():
        assert settings[key] is value
    assert settings["fastMode"] is fast_mode
