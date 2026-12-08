"""Resume of Claude Code "Code Mode" sessions (design doc §5.7)."""

import asyncio

import orjson
import pytest
from claude_agent_sdk import ResultMessage

from twicc.core.enums import Provider
from twicc.core.models import Project, Session
from twicc.providers.claude_code import code_mode
from twicc.providers.claude_code.agent.agent import result_error_diagnostic
from twicc.providers.claude_code.code_mode import session_needs_code_mode

REFUSAL = (
    "Failed to resume session: This session was started in Code Mode (experimental), which is off in this run, "
    "so it can't be resumed. To resume it, set CLAUDE_CODE_EXPERIMENTAL_CODE_MODE to 1 in the env block of "
    "--settings (the Agent SDK's settings option)."
)


@pytest.mark.django_db(transaction=True)
def test_session_needs_code_mode_reads_the_session_file(tmp_path, monkeypatch):
    from twicc import provider_homes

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


@pytest.mark.parametrize(("resume", "default", "transcript", "expected"), [
    (False, False, True, False),
    (False, True, False, True),
    (True, False, True, True),
    (True, True, False, False),
])
def test_start_needs_code_mode(monkeypatch, settings, resume, default, transcript, expected):
    from unittest.mock import AsyncMock

    settings.CLAUDE_CODE_MODE_DEFAULT = default
    monkeypatch.setattr(code_mode, "session_needs_code_mode", AsyncMock(return_value=transcript))

    assert asyncio.run(code_mode.start_needs_code_mode("s", resume=resume)) is expected
