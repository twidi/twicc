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

    asyncio.run(manager._check_expired_crons())

    agent.send.assert_awaited_once_with(ANY, keep_approve_block=True)
