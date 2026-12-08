"""The environment TwiCC forces on Claude Code reaches the hybrid CLI like the SDK agent.

``FORCED_CLI_ENV`` holds what a TwiCC feature depends on whatever the launch path: the todo/task
tools (the only source of ``Session.tasks`` on current models) and the Bash timeout ceiling.
``MCP_CLI_ENV`` rides along when TwiCC's MCP server is wired.
"""

import pytest

from twicc.providers.claude_code.agent.hybrid import tmux as hybrid_tmux
from twicc.providers.claude_code.constants import FORCED_CLI_ENV, MCP_CLI_ENV


def test_forced_env_turns_the_task_tools_on():
    assert FORCED_CLI_ENV["CLAUDE_CODE_ENABLE_TODO_TOOLS"] == "1"


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("fresh_data_dir", "provider_home")
@pytest.mark.parametrize("mcp_enabled", [True, False])
def test_sdk_options_carry_the_forced_cli_env(monkeypatch, tmp_path, mcp_enabled):
    from tests.agent_start_helpers import start_claude_agent

    # An inherited value must not win over the forced one.
    monkeypatch.setenv("CLAUDE_CODE_ENABLE_TODO_TOOLS", "0")
    env = start_claude_agent(monkeypatch, str(tmp_path), mcp=mcp_enabled).options.env
    for key, value in FORCED_CLI_ENV.items():
        assert env[key] == value
    for key, value in MCP_CLI_ENV.items():
        if mcp_enabled:
            assert env[key] == value
        else:
            assert key not in env


@pytest.mark.parametrize("mcp_on", [True, False])
def test_hybrid_launch_carries_the_forced_env(monkeypatch, mcp_on):
    import twicc.mcp

    monkeypatch.setattr(twicc.mcp, "mcp_enabled", lambda: mcp_on)
    # An inherited value must not win over the forced one, nor be unset.
    monkeypatch.setenv("CLAUDE_CODE_ENABLE_TODO_TOOLS", "0")
    command = hybrid_tmux.launch_command(["claude"])
    for key, value in FORCED_CLI_ENV.items():
        assert f"{key}={value}" in command
        assert f"-u {key}" not in command
    for key, value in MCP_CLI_ENV.items():
        assert (f"{key}={value}" in command) is mcp_on
