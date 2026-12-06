"""Saved-session provider controls, delivery ambiguity, and read-only recovery."""

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import orjson
import pytest

from tests.session_move_provider_helpers import target_for
from twicc.core.enums import Provider
from twicc.paths import project_id_for_move
from twicc.projectless import PROJECTLESS_PROJECT_ID, projectless_root
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.codex.permission_modes import resolve_codex_turn_overrides
from twicc.providers.helpers import AgentSettings
from twicc.providers.session_move import classify_directory

pytestmark = pytest.mark.asyncio


def claude_agent(t, request):
    agent = ClaudeCodeAgent(t.session_id, t.source_id, t.source_directory, AgentSettings(),
                            AsyncMock(), AsyncMock(), AsyncMock())
    agent._client = SimpleNamespace(_query=SimpleNamespace(_send_control_request=request))
    return agent


def transcript(root, project, t):
    path = root / project / f"{t.session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(orjson.dumps({"type": "user", "sessionId": t.session_id}) + b"\n")
    return path


@pytest.mark.parametrize("hot", [True, False])
async def test_hot_and_cold_move_send_no_prompt(tmp_path, monkeypatch, hot):
    from twicc.providers.claude_code import session_move

    t = target_for(tmp_path, Provider.CLAUDE_CODE)
    projects = tmp_path / "transcripts"
    monkeypatch.setattr(session_move, "claude_projects_dir", lambda: projects)
    source = transcript(projects, t.source_id, t)
    # The source transcript survives removal of the working directory.
    Path(t.destination_directory).mkdir()

    async def request(payload, *, timeout):
        assert payload == {"subtype": "set_cwd", "path": t.destination_directory}
        dest = projects / t.destination_id / source.name
        dest.parent.mkdir()
        source.rename(dest)
        return {"status": "ok", "changed": True, "cwd": t.destination_directory, "transcript_relocated": True}

    agent = claude_agent(t, request)
    cold = SimpleNamespace(connect=AsyncMock(), disconnect=AsyncMock(), _query=agent._client._query)
    launch = Mock(return_value=cold)
    monkeypatch.setattr(session_move, "ClaudeSDKClient", launch)
    result = await session_move.move_session(t, agent if hot else None, effective_trust=True)
    assert result.kind == "applied"
    if hot:
        launch.assert_not_called()
    else:
        options = launch.call_args.kwargs["options"]
        assert options.resume == t.session_id and options.permission_mode is None
        assert options.cwd != t.destination_directory and not Path(options.cwd).exists()
        assert options.tools == [] and options.setting_sources == [] and options.strict_mcp_config
        assert not options.hooks and not options.mcp_servers
        assert "no-session-persistence" not in options.extra_args
        cold.connect.assert_awaited_once_with()
        cold.disconnect.assert_awaited_once_with()


async def test_timeout_after_provider_write_is_uncertain(tmp_path, monkeypatch):
    from twicc.providers.claude_code import session_move

    t = target_for(tmp_path, Provider.CLAUDE_CODE)
    projects = tmp_path / "transcripts"
    monkeypatch.setattr(session_move, "claude_projects_dir", lambda: projects)
    src = transcript(projects, t.source_id, t)
    async def request(payload, *, timeout):
        if payload["subtype"] == "list_permission_rules":
            return {"state": {"originalCwd": t.source_directory}}
        src.unlink()
        transcript(projects, t.destination_id, t)
        raise TimeoutError
    agent = claude_agent(t, request)
    assert (await session_move.move_session(t, agent, effective_trust=True)).kind == "uncertain"
    assert await session_move.locate_session(t, None) == "destination"
    assert await session_move.locate_session(t, agent) == "unknown"
    transcript(projects, t.source_id, t)
    assert await session_move.locate_session(t, None) == "unknown"


async def test_same_server_resume_is_not_hot_move(tmp_path):
    from twicc.providers.codex import session_move

    t = target_for(tmp_path, Provider.CODEX)
    codex, thread = AsyncMock(), AsyncMock()
    thread.id = t.session_id
    codex._client.thread_read.return_value.thread = SimpleNamespace(
        id=t.session_id, cwd=SimpleNamespace(root=t.source_directory), status=SimpleNamespace(root=SimpleNamespace(type="idle")))
    agent = CodexAgent(t.session_id, t.source_id, t.source_directory, AgentSettings(permission_mode="auto"),
                       codex, thread, work_dirs=["/scratch"])
    dispatch = AsyncMock()
    assert (await session_move.move_session(t, agent, effective_trust=True, before_dispatch=dispatch)).kind == "applied"
    dispatch.assert_awaited_once_with(t)
    codex.thread_resume_with_policy.assert_not_awaited()
    thread.update_settings_with_policy.assert_awaited_once()
    thread.turn_with_policy.assert_not_awaited()
    codex.close.assert_not_awaited()


@pytest.mark.parametrize(("untrusted", "trusted", "mode"), [(False, False, "yolo"), (True, True, "yolo"),
                                                              (False, True, "auto_review")])
async def test_hot_codex_move_updates_native_and_twicc_permissions(tmp_path, untrusted, trusted, mode):
    from twicc.providers.codex import session_move
    from twicc.core.services.trust import clamp_permission_mode_for_untrusted

    t = target_for(tmp_path, Provider.CODEX)
    settings = AgentSettings(permission_mode=mode, effort="high", selected_model="sticky", fast_mode=True)
    codex, thread = AsyncMock(), AsyncMock()
    thread.id = t.session_id
    codex._client.thread_read.return_value.thread = SimpleNamespace(
        id=t.session_id, cwd=SimpleNamespace(root=t.source_directory), status=SimpleNamespace(root=SimpleNamespace(type="idle")))
    agent = CodexAgent(t.session_id, t.source_id, t.source_directory, settings,
                       codex, thread, untrusted=untrusted, work_dirs=["/scratch", "/artifacts"])
    expected = clamp_permission_mode_for_untrusted(Provider.CODEX, mode) if untrusted or not trusted else mode
    result = await session_move.move_session(t, agent, effective_trust=trusted)
    assert result.kind == "applied"
    assert agent._untrusted is (not trusted)
    assert agent._codex_policy_mode == expected
    assert agent.agent_settings == settings._replace(permission_mode=expected)
    overrides = resolve_codex_turn_overrides(expected, ["/scratch", "/artifacts"])
    thread.update_settings_with_policy.assert_awaited_once_with(cwd=t.destination_directory, **overrides._asdict())
    codex._client.thread_read.return_value.thread.cwd.root = t.destination_directory
    assert await session_move.locate_session(t, agent) == "destination"


async def test_move_notice_does_not_close_the_next_admitted_turn(tmp_path, monkeypatch):
    from claude_agent_sdk import ResultMessage, SystemMessage
    from tests.test_claude_completion import answer, feed, result
    from twicc.agent.states import AgentState
    from twicc.providers.claude_code import session_move

    t = target_for(tmp_path, Provider.CLAUDE_CODE)
    projects = tmp_path / "transcripts"
    monkeypatch.setattr(session_move, "claude_projects_dir", lambda: projects)
    src = transcript(projects, t.source_id, t)
    async def request(payload, *, timeout):
        src.unlink()
        transcript(projects, t.destination_id, t)
        return {"status": "ok", "cwd": t.destination_directory, "changed": True, "transcript_relocated": True}
    agent = claude_agent(t, request)
    agent._set_state(AgentState.USER_TURN)
    assert (await session_move.move_session(t, agent, effective_trust=True)).kind == "applied"
    agent._open_main_turn()  # A next send is already admitted when the notice reaches the SDK reader.
    await feed(agent, [
        SystemMessage(subtype="init", data={"cwd": t.destination_directory, "session_id": t.session_id}),
        ResultMessage(subtype="success", duration_ms=1, duration_api_ms=0, is_error=False,
                      num_turns=0, session_id=t.session_id),
    ])
    assert not agent.completion_controller.is_open
    assert agent._main_turn_open and agent.state == AgentState.USER_TURN
    await feed(agent, [answer("actual"), result()])
    assert agent.completion_controller.candidate() is not None


async def test_codex_busy_before_write(tmp_path):
    from twicc.providers.codex import session_move

    t = target_for(tmp_path, Provider.CODEX)
    codex, thread = AsyncMock(), AsyncMock()
    thread.id = t.session_id
    codex._client.thread_read.return_value.thread = SimpleNamespace(
        id=thread.id, cwd=SimpleNamespace(root=t.source_directory),
        status=SimpleNamespace(root=SimpleNamespace(type="active")),
    )
    agent = CodexAgent(t.session_id, t.source_id, t.source_directory, AgentSettings(), codex, thread)
    dispatch = AsyncMock()
    assert (await session_move.move_session(t, agent, effective_trust=True, before_dispatch=dispatch)).kind == "busy"
    dispatch.assert_not_awaited()
    thread.update_settings_with_policy.assert_not_awaited()


async def test_codex_lost_reply_repairs_policy_only_after_live_confirmation(tmp_path):
    from twicc.providers.codex import session_move

    t = target_for(tmp_path, Provider.CODEX)
    codex, thread = AsyncMock(), AsyncMock()
    thread.id = t.session_id
    read = SimpleNamespace(id=t.session_id, cwd=SimpleNamespace(root=t.source_directory),
                           status=SimpleNamespace(root=SimpleNamespace(type="idle")))
    codex._client.thread_read.return_value.thread = read
    agent = CodexAgent(t.session_id, t.source_id, t.source_directory, AgentSettings(permission_mode="yolo"),
                       codex, thread, work_dirs=["/scratch"])
    thread.update_settings_with_policy.side_effect = TimeoutError
    assert (await session_move.move_session(t, agent, effective_trust=False)).kind == "uncertain"
    assert not await session_move.reconcile_live_policy(t, agent, effective_trust=False)
    assert thread.update_settings_with_policy.await_count == 1
    read.cwd.root = t.destination_directory
    assert await session_move.locate_session(t, agent) == "destination"
    assert agent.project_id == t.source_id and thread.update_settings_with_policy.await_count == 1
    thread.update_settings_with_policy.side_effect = None
    assert await session_move.reconcile_live_policy(t, agent, effective_trust=False)
    policy = resolve_codex_turn_overrides(agent.agent_settings.permission_mode, ["/scratch"])
    thread.update_settings_with_policy.assert_awaited_with(**policy._asdict())
    assert agent._untrusted and agent._codex_policy_mode != "yolo" and agent.project_id == t.destination_id


async def test_unique_claude_filename_with_foreign_contents_is_unknown(tmp_path, monkeypatch):
    from twicc.providers.claude_code import session_move

    t = target_for(tmp_path, Provider.CLAUDE_CODE)
    monkeypatch.setattr(session_move, "claude_projects_dir", lambda: tmp_path)
    path = transcript(tmp_path, t.destination_id, t)
    path.write_text('{"sessionId":"another-session","type":"user"}\n')
    assert await session_move.locate_session(t, None) == "unknown"


async def test_null_source_directory_uses_the_native_project_id(tmp_path):
    from twicc.providers.session_move import classify_directory

    t = target_for(tmp_path, Provider.CODEX)._replace(source_directory=None)
    assert classify_directory(t, str(tmp_path / "source")) == "source"


async def test_cold_codex_checks_the_rollout_before_resuming(tmp_path, monkeypatch):
    from twicc.providers.codex import session_move

    t = target_for(tmp_path, Provider.CODEX)
    locate = AsyncMock(return_value="other")
    launch = AsyncMock()
    monkeypatch.setattr(session_move, "locate_session", locate)
    monkeypatch.setattr(session_move, "make_codex_config", launch)
    assert (await session_move.move_session(t, None, effective_trust=True)).kind == "uncertain"
    locate.assert_awaited_once_with(t, None)
    launch.assert_not_awaited()


def projectless_target(tmp_path, provider):
    """A target whose source is a projectless session folder, under the test's own data dir."""
    folder = os.path.join(projectless_root(), "k3x9q2")
    slot = project_id_for_move(Provider.CLAUDE_CODE, folder) if provider == Provider.CLAUDE_CODE else None
    return target_for(tmp_path, provider)._replace(
        source_id=PROJECTLESS_PROJECT_ID, source_directory=folder, source_slot=slot,
    )


@pytest.mark.usefixtures("fresh_data_dir")
async def test_claude_locates_projectless_source(tmp_path, monkeypatch):
    from twicc.providers.claude_code import session_move

    t = projectless_target(tmp_path, Provider.CLAUDE_CODE)
    projects = tmp_path / "transcripts"
    monkeypatch.setattr(session_move, "claude_projects_dir", lambda: projects)
    source = transcript(projects, t.source_slot, t)
    assert await session_move.locate_session(t, None) == "source"

    destination = projects / t.destination_id / source.name
    destination.parent.mkdir()
    source.rename(destination)
    assert await session_move.locate_session(t, None) == "destination"


@pytest.mark.usefixtures("fresh_data_dir")
@pytest.mark.parametrize("provider", [Provider.CLAUDE_CODE, Provider.CODEX])
async def test_classify_subdirectory_of_folder_is_source(tmp_path, provider):
    t = projectless_target(tmp_path, provider)
    assert classify_directory(t, t.source_directory) == "source"
    assert classify_directory(t, os.path.join(t.source_directory, "src", "app")) == "source"
    assert classify_directory(t, os.path.join(projectless_root(), "other1")) == "other"
    assert classify_directory(t, os.path.join(projectless_root(), "other1", "k3x9q2")) == "other"
    assert classify_directory(t, projectless_root()) == "other"
    assert classify_directory(t, t.destination_directory) == "destination"
    # After the re-home, the recorded target has no source directory: the root is never the source.
    assert classify_directory(t._replace(source_directory=None, source_slot=None), t.source_directory) == "other"
