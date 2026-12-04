"""The Claude cron renewal prompt is a TwiCC-internal send.

It must not lift the approve block of the approval timeout
(``docs/plans/2026-11-23-approval-timeout-setting-spec.md``, rule 1b).
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock

from twicc.agent.states import AgentState
from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager


def test_the_cron_renewal_send_keeps_the_approve_block(monkeypatch):
    # The expired crons are already dead in the CLI: skip their DB delete.
    monkeypatch.setattr(
        "twicc.providers.claude_code.agent.manager.run_under_db_write_lock", AsyncMock(),
    )
    expired = SimpleNamespace(
        pk=1, cron_id="cron-1", cron_expr="* * * * *", recurring=True, prompt="watch something",
    )
    agent = SimpleNamespace(
        session_id="sess-cron-renewal",
        state=AgentState.USER_TURN,
        get_expired_recurring_crons=lambda: [expired],
        send=AsyncMock(return_value=True),
    )
    manager = ClaudeCodeAgentManager()
    manager._agents[agent.session_id] = agent

    async def renew():
        await manager._check_expired_crons()
        await asyncio.gather(*manager._cron_renewal_tasks.values())

    asyncio.run(renew())

    agent.send.assert_awaited_once_with(ANY, keep_approve_block=True)


def test_blocked_cron_session_keeps_rows_and_does_not_block_another(monkeypatch):
    from twicc.agent import session_move_gate as gate

    deleted = AsyncMock()
    monkeypatch.setattr("twicc.providers.claude_code.agent.manager.run_under_db_write_lock", deleted)
    monkeypatch.setattr(gate, "_live_agent", lambda _: None)
    manager = ClaudeCodeAgentManager()
    async def scenario():
        sent = asyncio.Event()
        async def send_b(*args, **kwargs):
            sent.set()
            return True
        row = SimpleNamespace(pk=11, cron_id="a", cron_expr="* * * * *", recurring=True, prompt="watch")
        for sid in ("a", "b"):
            manager._agents[sid] = SimpleNamespace(session_id=sid, state=AgentState.USER_TURN,
                get_expired_recurring_crons=lambda: [row], send=AsyncMock(return_value=True) if sid == "a" else send_b)
        move = gate.reserve("a", "move")
        check = asyncio.create_task(manager._check_expired_crons())
        try:
            await asyncio.wait_for(sent.wait(), 1)
            await check
            if "b" in manager._cron_renewal_tasks:
                await manager._cron_renewal_tasks["b"]
            assert deleted.await_count == 1
            manager._agents["a"].send.assert_not_awaited()
        finally:
            await gate.finish(move, "cancelled")
            await asyncio.gather(check, *manager._cron_renewal_tasks.values())

    asyncio.run(scenario())
