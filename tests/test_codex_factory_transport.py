"""The Codex factory closes its transport when it fails or is cancelled after initialization.

``CodexAgentManager._create_agent`` owns the app-server transport until it
returns the agent: an error or a cancellation after the transport started
(``thread_start`` initializes it) must close it, or the subprocess leaks.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from tests.agent_start_helpers import FakeThread, install_codex_factory_fakes
from twicc.providers.codex.agent import manager as module
from twicc.providers.helpers import AgentSettings


def install(monkeypatch, stage, outcome):
    """Make the factory block (``cancel``) or raise (``fail``) at ``stage``; return the fake client and its event."""
    codex, _ = install_codex_factory_fakes(monkeypatch, [])
    codex.close = AsyncMock()
    reached = asyncio.Event()

    async def stop_here():
        reached.set()
        if outcome == "fail":
            raise RuntimeError(stage)
        await asyncio.Future()

    if stage == "thread_start":
        async def thread_start(**kwargs):
            await stop_here()

        codex.thread_start_with_policy = thread_start
    else:
        thread = FakeThread("canonical-id")

        async def update_settings(**kwargs):
            await stop_here()

        thread.update_settings_with_policy = update_settings
        codex.thread_start_with_policy = AsyncMock(return_value=thread)
    return codex, reached


def create():
    # ``auto`` is a workspace-write mode: the new thread gets a settings update after its start.
    return module.CodexAgentManager()._create_agent(
        "draft", "project", "/project", resume=False, settings=AgentSettings(permission_mode="auto"),
    )


@pytest.mark.parametrize("stage", ["thread_start", "settings_update"])
def test_cancellation_closes_the_initialized_transport(monkeypatch, stage):
    codex, reached = install(monkeypatch, stage, "cancel")

    async def run():
        task = asyncio.create_task(create())
        await reached.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    codex.close.assert_awaited_once()


@pytest.mark.parametrize("stage", ["thread_start", "settings_update"])
def test_failure_closes_the_initialized_transport(monkeypatch, stage):
    codex, _ = install(monkeypatch, stage, "fail")

    with pytest.raises(RuntimeError, match=stage):
        asyncio.run(create())

    codex.close.assert_awaited_once()
