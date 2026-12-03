"""The light active-session snapshot: same ids as ``get_active_agents``, without ``get_info()``."""

import asyncio
from types import SimpleNamespace

import pytest

from twicc.agent.base_manager import BaseAgentManager
from twicc.agent.registry import get_agent_manager_registry
from twicc.agent.states import AgentState


def _agent(session_id, state, *, info=True):
    """A registered agent; ``info=False`` makes ``get_info()`` fail the test if called."""

    def get_info():
        if not info:
            raise AssertionError(f'get_info() called for {session_id}')
        return SimpleNamespace(session_id=session_id, state=state)

    return SimpleNamespace(session_id=session_id, state=state, get_info=get_info)


def _agents(*agents):
    return {agent.session_id: agent for agent in agents}


ALL_STATES = [state for state in AgentState]


def test_manager_returns_non_dead_ids_without_get_info():
    manager = BaseAgentManager()
    manager._agents = _agents(*(_agent(f's-{state.value}', state, info=False) for state in ALL_STATES))
    assert manager.active_session_ids() == frozenset(
        f's-{state.value}' for state in ALL_STATES if state != AgentState.DEAD
    )
    assert isinstance(manager.active_session_ids(), frozenset)


def test_manager_without_agents_is_empty():
    assert BaseAgentManager().active_session_ids() == frozenset()


def test_manager_matches_get_active_agents():
    manager = BaseAgentManager()
    manager._agents = _agents(*(_agent(f's-{state.value}', state) for state in ALL_STATES))
    assert manager.active_session_ids() == frozenset(info.session_id for info in manager.get_active_agents())


@pytest.fixture
def registry_agents(monkeypatch):
    """Put fake agents in the real registry's provider managers."""
    registry = get_agent_manager_registry()
    managers = [manager for _, manager in registry.items()]
    assert len(managers) >= 2

    def install(*per_manager, info=True):
        for manager, states in zip(managers, per_manager, strict=False):
            monkeypatch.setattr(manager, '_agents', _agents(*(
                _agent(f'{type(manager).__name__}-{index}-{state.value}', state, info=info)
                for index, state in enumerate(states)
            )))
        return registry

    return install


def test_registry_aggregates_non_dead_ids_without_get_info(registry_agents):
    registry = registry_agents(
        [AgentState.ASSISTANT_TURN, AgentState.DEAD, AgentState.USER_TURN],
        [AgentState.DEAD, AgentState.STARTING, AgentState.ASSISTANT_TURN],
        info=False,
    )
    ids = registry.active_session_ids()
    assert isinstance(ids, frozenset)
    assert len(ids) == 4
    assert not any(session_id.endswith(f'-{AgentState.DEAD.value}') for session_id in ids)


def test_registry_matches_get_active_agents(registry_agents):
    registry = registry_agents(
        [AgentState.ASSISTANT_TURN, AgentState.DEAD],
        [AgentState.USER_TURN, AgentState.DEAD, AgentState.STARTING],
    )
    assert registry.active_session_ids() == frozenset(info.session_id for info in registry.get_active_agents())


def test_content_activity_drive_sets_the_same_snapshot(registry_agents):
    from twicc.core.content_storage.lifecycle import active_session_ids
    from twicc.providers import db_writer

    registry = registry_agents([AgentState.ASSISTANT_TURN, AgentState.DEAD], [AgentState.USER_TURN])
    expected = frozenset(info.session_id for info in registry.get_active_agents())
    assert len(expected) == 2
    for manager_agents in (manager._agents for _, manager in registry.items()):
        for agent in manager_agents.values():
            agent.get_info = lambda: pytest.fail('get_info() called by a content-activity drive')

    async def job():
        return active_session_ids.get()

    assert asyncio.run(db_writer._run_with_content_activity(job)) == expected
    assert active_session_ids.get() == frozenset()
