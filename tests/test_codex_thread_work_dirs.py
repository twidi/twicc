"""Codex thread-level configuration bound at thread_start / thread_resume."""

from __future__ import annotations

import asyncio

from tests.agent_start_helpers import install_codex_factory_fakes
from twicc.providers.codex.agent.manager import (
    CodexAgentManager,
    _apply_auto_review_network,
    _apply_codex_work_dirs,
    _apply_request_user_input,
    _apply_update_plan,
)
from twicc.providers.helpers import AgentSettings


def test_new_thread_updates_canonical_work_dirs_without_resume(monkeypatch) -> None:
    roots = ["/data/artifacts/canonical-id", "/data/scratch/canonical-id"]
    codex, resolved = install_codex_factory_fakes(monkeypatch, roots)

    async def scenario():
        manager = CodexAgentManager()
        return await manager._create_agent(
            "draft-id",
            "project-id",
            "/project",
            resume=False,
            settings=AgentSettings(permission_mode="auto_review"),
        )

    agent = asyncio.run(scenario())

    assert resolved == [("canonical-id", "draft-id")]
    assert len(codex.start_calls) == 1
    start_config = codex.start_calls[0]["config"]
    assert start_config["sandbox_workspace_write"]["network_access"] is True
    assert "network_proxy" not in start_config["features"]
    assert codex.resume_calls == []
    assert codex.started_thread is not None
    assert len(codex.started_thread.settings_updates) == 1
    sandbox_policy = codex.started_thread.settings_updates[0]["sandbox_policy"]
    assert sandbox_policy.model_dump(mode="json", by_alias=True)["writableRoots"] == roots
    assert sandbox_policy.root.network_access is True
    assert agent.kwargs["work_dirs"] == roots
    assert agent.seeded_pending_id == "draft-id"


def test_new_fast_thread_forwards_priority_service_tier(monkeypatch) -> None:
    codex, _ = install_codex_factory_fakes(monkeypatch, [])

    async def scenario():
        manager = CodexAgentManager()
        return await manager._create_agent(
            "draft-id",
            "project-id",
            "/project",
            resume=False,
            settings=AgentSettings(permission_mode="yolo", fast_mode=True),
        )

    asyncio.run(scenario())

    assert codex.start_calls[0]["service_tier"] == "priority"


def test_new_yolo_thread_does_not_resume_before_first_turn(monkeypatch) -> None:
    roots = ["/data/artifacts/canonical-id", "/data/scratch/canonical-id"]
    codex, resolved = install_codex_factory_fakes(monkeypatch, roots)

    async def scenario():
        manager = CodexAgentManager()
        return await manager._create_agent(
            "draft-id",
            "project-id",
            "/project",
            resume=False,
            settings=AgentSettings(permission_mode="yolo"),
        )

    agent = asyncio.run(scenario())

    assert resolved == [("canonical-id", "draft-id")]
    assert len(codex.start_calls) == 1
    assert codex.resume_calls == []
    assert codex.started_thread is not None
    assert codex.started_thread.settings_updates == []
    assert agent.kwargs["work_dirs"] == roots


def test_existing_thread_gets_work_dirs_in_first_resume(monkeypatch) -> None:
    roots = ["/data/artifacts/thread-id", "/data/scratch/thread-id"]
    codex, resolved = install_codex_factory_fakes(monkeypatch, roots)

    async def scenario():
        manager = CodexAgentManager()
        return await manager._create_agent(
            "thread-id",
            "project-id",
            "/project",
            resume=True,
            settings=AgentSettings(permission_mode="auto_review"),
        )

    agent = asyncio.run(scenario())

    assert resolved == [("thread-id", None)]
    assert codex.start_calls == []
    assert len(codex.resume_calls) == 1
    _, resume = codex.resume_calls[0]
    assert resume["config"]["sandbox_workspace_write"]["writable_roots"] == roots
    assert "network_proxy" not in resume["config"]["features"]
    assert agent.kwargs["work_dirs"] == roots
    assert agent.context_reset is True


def test_frozen_addendum_reaches_start_verbatim_and_is_not_replayed_on_resume(monkeypatch) -> None:
    from twicc.pending_session_attributes import pop_pending_session_attributes, set_pending_session_attributes

    codex, _ = install_codex_factory_fakes(monkeypatch, [])
    frozen = 'Original user-owned developer instructions.\r\nNo inline artifact retrofit.\n'
    set_pending_session_attributes('frozen-draft', system_prompt_addendum=frozen)
    set_pending_session_attributes('canonical-id', system_prompt_addendum='Do not replay this new value.')

    async def scenario():
        manager = CodexAgentManager()
        await manager._create_agent(
            'frozen-draft', 'project-id', '/project', resume=False,
            settings=AgentSettings(permission_mode='yolo'),
        )
        await manager._create_agent(
            'canonical-id', 'project-id', '/project', resume=True,
            settings=AgentSettings(permission_mode='yolo'),
        )

    try:
        asyncio.run(scenario())
        assert codex.start_calls[0]['developer_instructions'] == frozen
        assert len(codex.resume_calls) == 1
        resume_config = codex.resume_calls[0][1]
        assert 'developer_instructions' not in resume_config
        assert 'developer_instructions' not in resume_config['config']
    finally:
        pop_pending_session_attributes('frozen-draft')
        pop_pending_session_attributes('canonical-id')


def test_resumed_standard_thread_forwards_default_service_tier(monkeypatch) -> None:
    codex, _ = install_codex_factory_fakes(monkeypatch, [])

    async def scenario():
        manager = CodexAgentManager()
        return await manager._create_agent(
            "thread-id",
            "project-id",
            "/project",
            resume=True,
            settings=AgentSettings(permission_mode="yolo", fast_mode=False),
        )

    asyncio.run(scenario())

    assert codex.resume_calls[0][1]["service_tier"] == "default"


def test_work_dir_config_preserves_existing_workspace_settings() -> None:
    config = {"sandbox_workspace_write": {"network_access": True}}
    _apply_codex_work_dirs(config, ["/scratch/session"])

    assert config["sandbox_workspace_write"] == {
        "network_access": True,
        "writable_roots": ["/scratch/session"],
    }


def test_auto_review_network_preserves_existing_features_and_roots() -> None:
    config = {
        "features": {"default_mode_request_user_input": True},
        "sandbox_workspace_write": {"writable_roots": ["/scratch/session"]},
    }
    _apply_auto_review_network(config)

    assert config["features"] == {"default_mode_request_user_input": True}
    assert config["sandbox_workspace_write"] == {
        "network_access": True,
        "writable_roots": ["/scratch/session"],
    }
    assert "suppress_unstable_features_warning" not in config


def test_request_user_input_enabled_forces_the_default_mode_feature() -> None:
    config: dict = {}
    _apply_request_user_input(config, enabled=True)

    assert config["features"]["default_mode_request_user_input"] is True
    assert config["suppress_unstable_features_warning"] is True
    assert "tools" not in config


def test_update_plan_is_forced_on_for_every_thread() -> None:
    """Codex 0.151 made ``update_plan`` opt-in; the Tasks tab needs it."""
    config: dict = {"tools": {"experimental_request_user_input": {"enabled": False}}}
    _apply_update_plan(config)

    assert config["tools"]["update_plan"] == {"enabled": True}
    # Sibling entries of the ``tools`` table are left alone.
    assert config["tools"]["experimental_request_user_input"] == {"enabled": False}


def test_request_user_input_disabled_drops_the_tool_and_the_feature() -> None:
    config: dict = {}
    _apply_request_user_input(config, enabled=False)

    assert config["features"]["default_mode_request_user_input"] is False
    assert config["tools"]["experimental_request_user_input"] == {"enabled": False}


def test_new_thread_without_question_widget_disables_request_user_input(monkeypatch) -> None:
    codex, _ = install_codex_factory_fakes(monkeypatch, [])

    async def scenario():
        manager = CodexAgentManager()
        return await manager._create_agent(
            "draft-id",
            "project-id",
            "/project",
            resume=False,
            settings=AgentSettings(permission_mode="yolo", question_widget=False),
        )

    asyncio.run(scenario())

    config = codex.start_calls[0]["config"]
    assert config["features"]["default_mode_request_user_input"] is False
    assert config["tools"]["experimental_request_user_input"] == {"enabled": False}


def test_resumed_thread_keeps_request_user_input_when_widget_unset(monkeypatch) -> None:
    codex, _ = install_codex_factory_fakes(monkeypatch, [])

    async def scenario():
        manager = CodexAgentManager()
        return await manager._create_agent(
            "thread-id",
            "project-id",
            "/project",
            resume=True,
            settings=AgentSettings(permission_mode="yolo"),
        )

    asyncio.run(scenario())

    config = codex.resume_calls[0][1]["config"]
    assert config["features"]["default_mode_request_user_input"] is True
    # ``update_plan`` is always forced on; ``request_user_input`` stays untouched.
    assert config["tools"] == {"update_plan": {"enabled": True}}
