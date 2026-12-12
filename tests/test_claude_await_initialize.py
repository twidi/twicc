"""``--await-initialize`` reaches the CLI once on a resume, with or without the operator launcher."""

from claude_agent_sdk import ClaudeAgentOptions
from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

from twicc.providers.claude_code.agent.agent import await_initialize_through_launcher

LAUNCHER = "/opt/twicc-agent-scope"


def _command(launcher: str | None, resume: str | None) -> list[str]:
    options = ClaudeAgentOptions(cli_path=launcher, resume=resume)
    await_initialize_through_launcher(options, launcher)
    transport = SubprocessCLITransport(prompt="x", options=options)
    # connect() resolves the CLI before it builds the command: without a launcher, the bundled one.
    transport._cli_path = launcher or transport._find_bundled_cli()
    return transport._build_command()


def test_resume_through_the_launcher_passes_the_flag_once():
    assert _command(LAUNCHER, "session-id").count("--await-initialize") == 1


def test_resume_without_launcher_gets_the_flag_once_from_the_sdk():
    assert _command(None, "session-id").count("--await-initialize") == 1


def test_new_session_through_the_launcher_has_no_flag():
    assert "--await-initialize" not in _command(LAUNCHER, None)
