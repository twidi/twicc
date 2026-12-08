"""A turn held for its background shells says so, instead of a bare "thinking".

After a NO verdict on an ending, the session stays in ASSISTANT_TURN while the
shells it named still run. The status label names them, for the live clients
and for the snapshot a late client reads. Root activity withdraws it: the
agent works again, and its own activity is the status.
"""

import asyncio
import pytest

from tests.test_claude_completion import answer, make_agent as claude_agent
from tests.test_codex_completion import make_agent as codex_agent
from tests.test_completion_publication import bridge, open_candidate
from tests.test_semantic_completion_integration import evidence
from tests.test_semantic_shell_completion import capture, shell
from twicc.agent.semantic_types import Classification
from twicc.core.enums import Provider
from twicc.core.models import Session
from twicc.core.ui_messages import ui_message

# Export imported fixtures for pytest discovery.
__all__ = ['bridge']


async def pending_ending(manager, agent):
    """An ending with one root shell, awaiting its verdict (see the semantic completion tests)."""
    from uuid import uuid4

    incarnation = str(uuid4())
    agent.provider = manager.provider = Provider.CODEX
    await asyncio.to_thread(lambda: Session.objects.filter(pk=agent.session_id).update(
        provider="codex", storage_incarnation=incarnation, history_epoch=1, file_path="completion-s.jsonl"))
    agent._completion_storage_incarnation = incarnation
    agent._completion_history_epoch = 1
    ticket = open_candidate(manager, agent)
    agent._completion_capture_ending_evidence = evidence
    agent._completion_shells_are_current = lambda context: True
    await manager._confirm_completion(agent, ticket)
    if agent._completion_tasks:
        await asyncio.gather(*tuple(agent._completion_tasks))
    return agent._completion_pending_ending


async def claude_rejected(monkeypatch, keys=("tests",)):
    agent = claude_agent()
    for key in keys:
        await shell(agent, key)
    context = capture(agent, monkeypatch)
    agent._completion_ending_rejected(context)
    await agent._completion_announce_shell_hold()
    return agent


async def codex_rejected(monkeypatch, keys=("process",)):
    agent = codex_agent()
    for key in keys:
        agent._track_shell((agent.session_id, key), 10, "uv run pytest")
    context = capture(agent, monkeypatch)
    agent._completion_ending_rejected(context)
    await agent._completion_announce_shell_hold()
    return agent


async def settle(agent):
    """Let the spawned label withdrawal run."""
    for _ in range(3):
        await asyncio.sleep(0)


@pytest.mark.parametrize(("keys", "label"), [
    (("tests",), "waiting for 1 background shell"),
    (("tests", "lint"), "waiting for 2 background shells"),
])
def test_claude_rejected_ending_names_its_shells(monkeypatch, keys, label):
    async def scenario():
        agent = await claude_rejected(monkeypatch, keys)
        expected = ui_message("backend.claude.waiting_shells", {"count": len(keys)}, count=len(keys))
        agent._broadcast_process_label.assert_awaited_once_with(label, expected)
        # A client that connects later reads the same status.
        assert agent.current_status_label() == label
        assert agent.current_status_label_ui_message() == expected
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_claude_root_activity_withdraws_the_shell_label(monkeypatch):
    async def scenario():
        agent = await claude_rejected(monkeypatch)
        agent._broadcast_process_label.reset_mock()
        # The shell result reaches the agent: it works again.
        agent._completion_observe_message(answer("conclusion"))
        await settle(agent)
        agent._broadcast_process_label.assert_awaited_once_with("")
        assert agent.current_status_label() is None
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_claude_turn_end_leaves_no_stale_shell_label(monkeypatch):
    async def scenario():
        agent = await claude_rejected(monkeypatch)
        agent._completion_terminate("ended")
        await settle(agent)
        agent._broadcast_process_label.assert_awaited_with("")
        assert agent._completion_shell_hold_count() == 0
        assert agent.current_status_label() is None
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_claude_higher_priority_hold_keeps_its_wording(monkeypatch):
    async def scenario():
        agent = await claude_rejected(monkeypatch)
        agent._live_monitor_tasks = {"monitor"}
        assert agent.current_status_label() == "monitoring"
        agent._live_monitor_tasks = set()
        assert agent.current_status_label() == "waiting for 1 background shell"
        agent._cancel_completion_timer()
    asyncio.run(scenario())


@pytest.mark.parametrize(("keys", "label"), [
    (("process",), "waiting for 1 background shell"),
    (("process", "server"), "waiting for 2 background shells"),
])
def test_codex_rejected_ending_names_its_shells(monkeypatch, keys, label):
    async def scenario():
        agent = await codex_rejected(monkeypatch, keys)
        expected = ui_message("backend.codex.waitingForShells", {"count": len(keys)}, count=len(keys))
        agent._broadcast_process_label.assert_awaited_once_with(label, expected)
        assert agent.current_status_label() == label
        assert agent.current_status_label_ui_message() == expected
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_codex_root_activity_withdraws_the_shell_label(monkeypatch):
    async def scenario():
        agent = await codex_rejected(monkeypatch)
        agent._broadcast_process_label.reset_mock()
        agent._completion_activity()
        await settle(agent)
        agent._broadcast_process_label.assert_awaited_once_with("")
        assert agent.current_status_label() is None
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_codex_subagent_hold_keeps_its_wording(monkeypatch):
    async def scenario():
        agent = await codex_rejected(monkeypatch)
        agent._subagent_hold_active = True
        agent._live_subagents = {"child": "/root/child"}
        assert agent.current_status_label() == "waiting for 1 subagent"
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_announcement_without_a_hold_shows_nothing(monkeypatch):
    """Root activity between the verdict and the announcement took the hold back."""
    async def scenario():
        agent = await codex_rejected(monkeypatch)
        agent._completion_activity()
        await settle(agent)
        agent._broadcast_process_label.reset_mock()
        await agent._completion_announce_shell_hold()
        agent._broadcast_process_label.assert_not_awaited()
        assert agent._completion_shell_hold_shown is False
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_manager_announces_the_hold_after_a_no_verdict_outside_the_write_lock(bridge):
    from twicc.providers import db_writer

    async def scenario():
        manager, agent = bridge
        context = await pending_ending(manager, agent)
        announced = []

        async def announce():
            announced.append(db_writer._db_write_lock.locked())

        agent._completion_announce_shell_hold = announce
        await manager.apply_ending_decision(agent, context.id, classification=Classification('NO', 'Still testing'))
        assert announced == [False]
        agent._cancel_completion_timer()
    asyncio.run(scenario())


def test_manager_does_not_announce_after_a_yes_verdict(bridge):
    async def scenario():
        manager, agent = bridge
        context = await pending_ending(manager, agent)
        announced = []

        async def announce():
            announced.append(True)

        agent._completion_announce_shell_hold = announce
        await manager.apply_ending_decision(agent, context.id, classification=Classification('YES', 'Server kept'))
        assert announced == []
        agent._cancel_completion_timer()
    asyncio.run(scenario())

