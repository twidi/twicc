"""Agent helpers for lifecycle tests: initialized contracts and completion checks."""

import asyncio

from twicc.agent.base_agent import BaseAgent
from twicc.agent.completion import COMPLETION_DELAY_SECONDS
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.providers.helpers import AgentSettings


class InitializedAgent(BaseAgent):
    provider = Provider.CODEX

    def __init__(self, session_id, project_id, *, provider=Provider.CODEX):
        super().__init__(session_id, project_id, '/tmp', AgentSettings())
        self.provider = provider

    def get_pid(self):
        return None


async def assert_ending_confirmed_after_delay(agent, *, margin: float = 1.0) -> None:
    """Assert the logical completion of a turn that just ended physically.

    The physical end only creates a completion candidate. The agent keeps
    ASSISTANT_TURN until the candidate deadline (``COMPLETION_DELAY_SECONDS``).
    Then the confirmation closes that same interval and settles USER_TURN.
    """
    # Pytest does not rewrite asserts in this helper module: every assert carries its own message.
    loop = asyncio.get_running_loop()
    candidate = agent.completion_controller.candidate()
    assert agent.state == AgentState.ASSISTANT_TURN, f"state {agent.state} before the confirmation window ends"
    assert candidate is not None, "the physical turn end created no completion candidate"
    remaining = candidate.deadline - loop.time()
    assert 0 < remaining <= COMPLETION_DELAY_SECONDS, f"candidate deadline in {remaining:.3f} s"
    while agent.state == AgentState.ASSISTANT_TURN:
        assert loop.time() < candidate.deadline + margin, "the completion candidate was never confirmed"
        await asyncio.sleep(0.02)
    assert agent.state == AgentState.USER_TURN, f"state {agent.state} after the confirmation window"
    assert loop.time() >= candidate.deadline, "confirmed before the candidate deadline"
    snapshot = agent.completion_controller.snapshot()
    assert (snapshot.turn_id, snapshot.outcome) == (candidate.turn_id, "normal"), (
        f"closed {snapshot.turn_id}/{snapshot.outcome}, candidate {candidate.turn_id}"
    )
