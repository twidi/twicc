"""Resume of Claude Code "Code Mode" sessions (design doc §5.7)."""

import asyncio

import orjson
import pytest
from claude_agent_sdk import ResultMessage

from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.providers.claude_code.agent.agent import result_error_diagnostic
from twicc.providers.claude_code.agent.hybrid import launch
from twicc.providers.claude_code.agent.hybrid.agent import HybridClaudeAgent
from twicc.providers.claude_code.code_mode import CODE_MODE_ENV_VAR, session_needs_code_mode
from twicc.providers.helpers import AgentSettings

REFUSAL = (
    "Failed to resume session: This session was started in Code Mode (experimental), which is off in this run, "
    "so it can't be resumed. To resume it, set CLAUDE_CODE_EXPERIMENTAL_CODE_MODE to 1 in the env block of "
    "--settings (the Agent SDK's settings option)."
)


def _argv(*, code_mode: bool) -> list[str]:
    return launch.build_argv(
        session_id="11111111-1111-4111-8111-111111111111",
        settings=AgentSettings(
            selected_model="sonnet", effort="low", thinking_enabled=True, permission_mode="default",
            context_max=200_000, claude_in_chrome=False, fast_mode=False,
        ),
        resume=True,
        temp_title="t",
        addendum_path=None,
        add_dirs=[],
        untrusted=False,
        code_mode=code_mode,
    )


def _settings_of(argv: list[str]) -> dict:
    return orjson.loads(argv[argv.index("--settings") + 1])


def test_hybrid_resume_argv_carries_env():
    assert _settings_of(_argv(code_mode=True))["env"] == {CODE_MODE_ENV_VAR: "1"}
    assert "env" not in _settings_of(_argv(code_mode=False))


@pytest.mark.django_db(transaction=True)
def test_session_needs_code_mode_reads_the_session_file(tmp_path, monkeypatch):
    import twicc.provider_homes as provider_homes

    monkeypatch.setattr(provider_homes, "claude_projects_dir", lambda: tmp_path)
    project = Project.objects.create(id="-tmp-cm")
    (tmp_path / "-tmp-cm").mkdir()
    (tmp_path / "-tmp-cm" / "on.jsonl").write_bytes(
        orjson.dumps({"type": "repl-mode", "replMode": True}) + b"\n"
        + orjson.dumps({"type": "user", "message": {"content": "hi"}}) + b"\n"
    )
    (tmp_path / "-tmp-cm" / "off.jsonl").write_bytes(orjson.dumps({"type": "user", "message": {"content": "hi"}}) + b"\n")
    Session.objects.create(id="on", project=project, provider=Provider.CLAUDE_CODE, file_path="-tmp-cm/on.jsonl")
    Session.objects.create(id="off", project=project, provider=Provider.CLAUDE_CODE, file_path="-tmp-cm/off.jsonl")

    async def check():
        return (
            await session_needs_code_mode("on"),
            await session_needs_code_mode("off"),
            await session_needs_code_mode("missing"),
        )

    assert asyncio.run(check()) == (True, False, False)


def test_result_errors_surface_as_diagnostic():
    message = ResultMessage(
        subtype="error_during_execution", duration_ms=0, duration_api_ms=0, is_error=True, num_turns=0,
        session_id="s", result=None, errors=[REFUSAL],
    )
    assert result_error_diagnostic(message) == REFUSAL
    with_result = ResultMessage(
        subtype="error_during_execution", duration_ms=0, duration_api_ms=0, is_error=True, num_turns=0,
        session_id="s", result="boom", errors=[REFUSAL],
    )
    assert result_error_diagnostic(with_result) == "boom"


def test_hybrid_refused_resume_sets_error(monkeypatch):
    from twicc.providers.claude_code.agent.hybrid import agent as hybrid_module

    screen = (
        "This session was started in Code Mode (experimental), which is off, so it can't be resumed.\n"
        "To resume it, run:\n  CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude --resume x\n\n"
        "Pane is dead (status 1, Sat Nov 28 19:55:22 2026)\n"
    )
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "capture_pane", lambda session_id: screen)
    agent = HybridClaudeAgent("s-hybrid", "project", "/tmp", AgentSettings())
    asyncio.run(agent._record_start_refusal())
    assert agent.error_ui_message["key"] == "backend.claude.hybrid_cli_refused"
    assert "CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude --resume x" in agent.error_ui_message["params"]["diagnostic"]
    assert "Pane is dead" not in agent.error_ui_message["params"]["diagnostic"]


def test_hybrid_unrelated_exit_sets_no_error(monkeypatch):
    from twicc.providers.claude_code.agent.hybrid import agent as hybrid_module

    monkeypatch.setattr(hybrid_module.hybrid_tmux, "capture_pane", lambda session_id: "bye\n")
    agent = HybridClaudeAgent("s-hybrid", "project", "/tmp", AgentSettings())
    asyncio.run(agent._record_start_refusal())
    assert agent.error_ui_message is None


def test_hybrid_code_mode_dialog_is_not_a_refusal(monkeypatch):
    from twicc.providers.claude_code.agent.hybrid import agent as hybrid_module

    screen = "  Code Mode (experimental)\n  ❯ No, start without it\n    Yes, turn on Code Mode\n"
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "capture_pane", lambda session_id: screen)
    agent = HybridClaudeAgent("s-hybrid", "project", "/tmp", AgentSettings())
    asyncio.run(agent._record_start_refusal())
    assert agent.error_ui_message is None


@pytest.mark.parametrize(("resume", "needs", "expected"), [(True, True, True), (True, False, False), (False, True, False)])
def test_hybrid_start_passes_code_mode_to_argv(monkeypatch, tmp_path, resume, needs, expected):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from twicc.core.services import trust
    from twicc.providers.claude_code import sessions_watcher
    from twicc.providers.claude_code.agent.hybrid import agent as hybrid_module

    seen = {}
    monkeypatch.setattr(trust, "project_is_untrusted", lambda project_id: False)
    monkeypatch.setattr(sessions_watcher, "get_watcher", lambda: SimpleNamespace(request_fast_poll=lambda: None))
    monkeypatch.setattr(hybrid_module, "write_addendum_file", lambda session_id, addendum: None)
    monkeypatch.setattr(hybrid_module, "get_session_hybrid_dir", lambda session_id: tmp_path)
    monkeypatch.setattr(hybrid_module, "build_argv", lambda **kwargs: seen.update(kwargs) or ["claude"])
    for name, value in (("session_exists", lambda *a: False), ("create_session", lambda *a: None),
                        ("pane_status", lambda *a: (123, False)), ("paste_text", lambda *a: None),
                        ("composer_ready", lambda *a: True), ("capture_pane", lambda *a: "")):
        monkeypatch.setattr(hybrid_module.hybrid_tmux, name, value)
    agent = HybridClaudeAgent("s-hybrid", "project", "/tmp", AgentSettings(permission_mode="default"))
    agent._state_change_callback = AsyncMock()
    agent._read_system_prompt_addendum = lambda: None
    agent._resolve_temp_title = AsyncMock(return_value="t")
    agent._resolve_and_create_work_dirs = AsyncMock(return_value=[])
    agent._resume_needs_code_mode = AsyncMock(return_value=needs)
    agent._start_liveness_monitor = lambda: None

    async def scenario():
        await agent.start("hi", AsyncMock(), resume=resume)
        if agent._first_paste_task is not None:
            await agent._first_paste_task

    asyncio.run(scenario())
    assert seen["code_mode"] is expected
