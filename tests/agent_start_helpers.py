"""Fake provider SDKs that start an agent for real and capture what it sends.

- Codex: :func:`install_codex_factory_fakes` replaces the client and the agent behind
  ``CodexAgentManager._create_agent``; the fake client records the ``thread_start`` and
  ``thread_resume`` calls.
- Claude Code: :func:`start_claude_agent` starts a ``ClaudeCodeAgent`` with a fake SDK client and
  returns the ``ClaudeAgentOptions`` it built.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from typing import Any, NamedTuple
from unittest.mock import AsyncMock, MagicMock

from twicc.providers.codex.agent import manager as manager_module
from twicc.providers.helpers import AgentSettings


class FakeCodex:
    def __init__(self) -> None:
        self.start_calls: list[dict] = []
        self.resume_calls: list[tuple[str, dict]] = []
        self.started_thread: FakeThread | None = None

    async def thread_start_with_policy(self, **kwargs):
        self.start_calls.append(deepcopy(kwargs))
        self.started_thread = FakeThread("canonical-id")
        return self.started_thread

    async def thread_resume_with_policy(self, thread_id, **kwargs):
        self.resume_calls.append((thread_id, deepcopy(kwargs)))
        return SimpleNamespace(id=thread_id)

    async def close(self) -> None:
        pass


class FakeAgent:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.seeded_pending_id: str | None = None
        self.context_reset = False

    async def _seed_context_baseline(self, *, pending_id: str) -> None:
        self.seeded_pending_id = pending_id

    def _reset_context_baseline(self) -> None:
        self.context_reset = True


class FakeThread:
    def __init__(self, thread_id: str) -> None:
        self.id = thread_id
        self.settings_updates: list[dict] = []

    async def update_settings_with_policy(self, **kwargs) -> None:
        self.settings_updates.append(deepcopy(kwargs))


def install_codex_factory_fakes(monkeypatch, work_dirs: list[str]):
    codex = FakeCodex()
    resolved: list[tuple[str, str | None]] = []

    async def fake_make_codex_config(*, cwd, disable_async_questions, use_agent_launcher):
        # Pytest does not rewrite asserts in this helper module: every assert carries its own message.
        assert disable_async_questions is True, "the agent config must filter async questions"
        # Interactive agents go through the optional process launcher.
        assert use_agent_launcher is True, "the agent config must use the agent launcher"
        return {"cwd": cwd}

    async def fake_resolve(session_id, *, pending_id=None):
        resolved.append((session_id, pending_id))
        return work_dirs

    monkeypatch.setattr(manager_module, "make_codex_config", fake_make_codex_config)
    monkeypatch.setattr(manager_module, "TwiccAsyncCodex", lambda *, config: codex)
    monkeypatch.setattr(manager_module, "attach_stderr_logging", lambda *args: None)
    monkeypatch.setattr(manager_module, "resolve_and_create_work_dirs", fake_resolve)
    monkeypatch.setattr(manager_module, "CodexAgent", FakeAgent)
    monkeypatch.setattr(manager_module, "inject_context", lambda *args, **kwargs: None)

    from twicc import mcp
    from twicc.core.services import trust
    from twicc.mcp import identity

    monkeypatch.setattr(mcp, "mcp_enabled", lambda: False)
    monkeypatch.setattr(trust, "project_is_untrusted", lambda project_id, directory=None: False)
    monkeypatch.setattr(identity, "register_draft_alias", lambda *args: None)
    return codex, resolved


class ClaudeStart(NamedTuple):
    """What :func:`start_claude_agent` captured: the SDK options, the agent and the SDK log patch."""

    options: Any
    agent: Any
    patch_logging: MagicMock


def start_claude_agent(monkeypatch, cwd: str = "/project", *, ephemeral: bool, mcp: bool = False) -> ClaudeStart:
    """Start a Claude Code agent with a fake SDK client; return the options it built.

    Trust is off and the work dirs are empty. ``mcp`` is what ``twicc.mcp.mcp_enabled()``
    returns (the TwiCC MCP kill switch); with it on, a normal agent writes its MCP config file.
    The agent must start without error. ``agent._resolve_and_create_work_dirs`` and
    ``patch_logging`` are mocks: a test can check that an ephemeral agent never calls them.
    """
    from twicc import mcp as mcp_module
    from twicc.core.services import trust
    from twicc.providers.claude_code import sessions_watcher
    from twicc.providers.claude_code.agent import agent as module

    captured = []
    fake = SimpleNamespace(connect=AsyncMock(), query=AsyncMock())

    def client(*, options):
        captured.append(options)
        return fake

    patch_logging = MagicMock()
    monkeypatch.setattr(module, "ClaudeSDKClient", client)
    monkeypatch.setattr(module, "patch_client_for_logging", patch_logging)
    monkeypatch.setattr(module, "attach_elicitation_handler", lambda *args: None)
    monkeypatch.setattr(sessions_watcher, "get_watcher", lambda: SimpleNamespace(request_fast_poll=lambda: None))
    monkeypatch.setattr(trust, "project_is_untrusted", lambda project, directory=None: False)
    monkeypatch.setattr(mcp_module, "mcp_enabled", lambda: mcp)
    agent = module.ClaudeCodeAgent(
        "id", "project", cwd, AgentSettings(permission_mode="default"),
        AsyncMock(), AsyncMock(), AsyncMock(), ephemeral=ephemeral,
    )
    agent._resolve_and_create_work_dirs = AsyncMock(return_value=[])
    agent._seed_context_baseline = AsyncMock()
    agent._reconcile_context = AsyncMock()
    agent._run_message_loop = AsyncMock()

    async def scenario():
        await agent.start("prompt", AsyncMock(), resume=False)
        if agent._message_loop_task:
            await agent._message_loop_task

    asyncio.run(scenario())
    assert agent.error is None, f"the agent failed to start: {agent.error}"
    return ClaudeStart(captured[0], agent, patch_logging)
