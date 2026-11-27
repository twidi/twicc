"""The Codex agent notes its deliveries as turn trigger causes (turn triggers spec §4, §6 class A).

``start`` and ``_send_input`` run the root activity (``_completion_activity``) themselves at send time, so the
delivery must be noted before it: these tests drive the real ``send`` / ``start`` up to the opening publication
and read the committed ``turn_trigger.received`` rows. A note placed after the root activity leaves the cause
pending for the next one, and these tests then find no trigger.
"""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from django.utils import timezone

from tests.test_completion_publication import Manager
from twicc.agent.states import AgentState
from twicc.agent.turn_triggers import TriggerSource
from twicc.core.models import ProcessRun, Project, Session, TimelineEvent, TimelineKind
from twicc.core.services.attachments.types import AttachmentContent, AttachmentManifest, ManifestEntry
from twicc.core.services.timeline_triggers import LINE_EXPECTATIONS
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.codex.agent.hardcoded_commands import HardcodedCommand
from twicc.providers.helpers import AgentSettings
from twicc.request_origin import RequestOrigin, origin_scope

# Completion tokens are bound as ``LogicalTurnInput`` primary keys: they must be UUIDs.
NOTICE = "00000000-0000-4000-8000-000000000001"
MESSAGE = "00000000-0000-4000-8000-000000000002"
RESUME = "00000000-0000-4000-8000-000000000003"
FILES = "00000000-0000-4000-8000-000000000004"
IMAGES = "00000000-0000-4000-8000-000000000005"
GOAL = "00000000-0000-4000-8000-000000000006"
START = "00000000-0000-4000-8000-000000000007"
START_FILES = "00000000-0000-4000-8000-000000000008"
RESTORE = "00000000-0000-4000-8000-000000000009"


@pytest.fixture(autouse=True)
def clean_expectations():
    LINE_EXPECTATIONS._by_session.clear()
    yield
    LINE_EXPECTATIONS._by_session.clear()


@pytest.fixture
def codex_bridge(transactional_db, monkeypatch):
    """A real, non-ephemeral Codex agent whose openings commit through the base manager."""
    from twicc.providers import db_writer

    monkeypatch.setattr(db_writer, "_db_write_lock", asyncio.Lock())
    monkeypatch.setattr(db_writer, "_db_writer_stop_event", asyncio.Event())
    project = Project.objects.create(id="trigger-p", directory="/tmp/trigger")
    session = Session.objects.create(id="trigger-codex", project=project, provider="codex")
    now = timezone.now()
    agent = CodexAgent(session.id, project.id, "/tmp", AgentSettings(), AsyncMock(), AsyncMock(),
                       work_dirs=[], ephemeral=False)
    agent.process_run = ProcessRun.objects.create(
        session_id=session.id, provider="codex", started_at=now,
        last_state_change_at=now, state=AgentState.USER_TURN.value,
    )
    agent.state = AgentState.USER_TURN
    agent._schedule_turn = lambda text, images, **kwargs: None
    agent._notify_state_change = AsyncMock()
    agent._broadcast_process_label = AsyncMock()
    manager = Manager()
    manager._agents[session.id] = agent
    manager._flush_pending_title = AsyncMock()
    manager._broadcast_info = AsyncMock()
    manager._update_session_stopped_at = AsyncMock()
    return manager, agent


def file_only_content(count):
    entries = tuple(ManifestEntry(index, f"doc-{index}.pdf", "PDF", index, index, "file", f"doc-{index}.pdf")
                    for index in range(1, count + 1))
    manifest = AttachmentManifest("trigger-codex", Path("/data/artifacts/trigger-codex/attachments"), entries)
    return AttachmentContent((), manifest, "")


async def publish(manager, agent):
    """Persist the current snapshot (the opening publication). Its result is not asserted: an input settled
    since the opening leaves the snapshot revision equal to the opened row's, so the update reports no change."""
    await manager._persist_completion(agent, agent.completion_controller.snapshot())


def cleanup(agent):
    agent._cancel_completion_timer()
    agent._cancel_compaction_timeout()


def events(kind):
    return list(TimelineEvent.objects.filter(kind=kind).order_by("id"))


def triggers():
    return events(TimelineKind.TURN_TRIGGER_RECEIVED)


def starts():
    return events(TimelineKind.TURN_STARTED)


def ref(native_id):
    return {"kind": "codex_client", "native_id": native_id, "turn_id": None}


def test_codex_shell_notice_opening_writes_trigger(codex_bridge):
    manager, agent = codex_bridge

    async def scenario():
        assert await agent.send("<twicc:context>x</twicc:context>Shells still running", shell_notice=True,
                                completion_token=NOTICE) is True
        await publish(manager, agent)
        cleanup(agent)

    asyncio.run(scenario())
    [start] = starts()
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.SHELL_NOTICE
    assert trigger.data["text"] == "Shells still running"
    assert trigger.data["source_refs"] == [ref(NOTICE)]
    assert trigger.actor == "system"
    assert trigger.provider == "codex"
    assert trigger.pk > start.pk
    assert agent._turn_triggers.is_empty


def test_codex_shell_notice_inside_held_turn_writes_nothing(codex_bridge):
    manager, agent = codex_bridge

    async def scenario():
        assert await agent.send("hello", completion_token=MESSAGE) is True
        await publish(manager, agent)
        # The SDK turn ended; a native subagent holds the logical turn open (the agent stays ASSISTANT_TURN).
        agent._actual_root_active = False
        agent._completion_provider_ended()
        agent._completion_holds_changed(frozenset({"subagent:child"}))
        opened = agent.completion_controller.snapshot().turn_id
        assert await agent.send("Shells still running", shell_notice=True, completion_token=NOTICE) is True
        # The notice's own root activity continues the held turn: its cause is merged, then dropped.
        assert agent.completion_controller.snapshot().turn_id == opened
        assert agent._turn_triggers.is_empty
        await publish(manager, agent)
        cleanup(agent)

    asyncio.run(scenario())
    assert len(starts()) == 1
    assert triggers() == []


def test_codex_error_resume_writes_trigger(codex_bridge):
    manager, agent = codex_bridge
    origin = RequestOrigin("agent", "cli", "sender-session")

    async def scenario():
        submission = {"client_message_id": "client-1"}
        with origin_scope(origin):
            assert await agent.send("<twicc-resume>Resume after the API error", completion_token=RESUME,
                                    submission=submission) is True
        await publish(manager, agent)
        cleanup(agent)

    asyncio.run(scenario())
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.ERROR_RESUME
    assert trigger.data["text"] == "<twicc-resume>Resume after the API error"
    # The same native id as the reserved input.
    assert trigger.data["source_refs"] == [ref("client-1")]
    # The origin captured at send time.
    assert (trigger.actor, trigger.via, trigger.actor_ref) == ("agent", "cli", "sender-session")


def test_codex_attachments_only_writes_trigger(codex_bridge):
    manager, agent = codex_bridge

    async def scenario():
        assert await agent.send("", content=file_only_content(2), completion_token=FILES) is True
        await publish(manager, agent)
        cleanup(agent)

    asyncio.run(scenario())
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.ATTACHMENTS_ONLY
    assert "text" not in trigger.data
    assert trigger.data["attachment_count"] == 2
    assert trigger.data["source_refs"] == [ref(FILES)]


def test_codex_attachments_only_counts_legacy_images(codex_bridge):
    manager, agent = codex_bridge
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/gif", "data": "R0lG"}}

    async def scenario():
        assert await agent.send("", images=[image], completion_token=IMAGES) is True
        await publish(manager, agent)
        cleanup(agent)

    asyncio.run(scenario())
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.ATTACHMENTS_ONLY
    assert trigger.data["attachment_count"] == 1


def test_codex_send_with_command_text_is_ordinary(codex_bridge):
    """The defensive ``send`` branch for a hardcoded command text (the manager routes live commands to
    ``run_hardcoded_command`` instead): it is an ordinary delivery."""
    manager, agent = codex_bridge

    async def scenario():
        # A class A cause already pending: the hardcoded command still stands for the user message.
        agent._turn_trigger_note_delivery(RESTORE, "<twicc-resume>retry")
        assert await agent.send("/goal x", completion_token=GOAL) is True
        await publish(manager, agent)
        cleanup(agent)

    asyncio.run(scenario())
    assert len(starts()) == 1
    assert triggers() == []


def test_codex_ordinary_message_writes_nothing(codex_bridge):
    manager, agent = codex_bridge

    async def scenario():
        assert await agent.send("hello", completion_token=MESSAGE) is True
        await publish(manager, agent)
        cleanup(agent)

    asyncio.run(scenario())
    assert len(starts()) == 1
    assert triggers() == []


def test_codex_start_error_resume_writes_trigger(codex_bridge):
    manager, agent = codex_bridge
    agent.state = AgentState.STARTING

    async def scenario():
        await agent.start("<twicc-resume>Resume", AsyncMock(), resume=True, completion_token=START)
        await publish(manager, agent)
        cleanup(agent)

    asyncio.run(scenario())
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.ERROR_RESUME
    assert trigger.data["source_refs"] == [ref(START)]


def test_codex_cold_command_opening_no_turn_keeps_next_trigger(codex_bridge):
    """A cold ``start(command=…)`` whose command opens no turn (bare ``/plan``) notes no cause: the next
    attachments-only send still opens its turn with its trigger."""
    manager, agent = codex_bridge
    agent.state = AgentState.STARTING
    agent.run_plan_command = AsyncMock()

    async def scenario():
        await agent.start("", AsyncMock(), resume=True, command=HardcodedCommand("plan", ""),
                          completion_token=START)
        agent.run_plan_command.assert_awaited_once_with("")
        assert agent._turn_triggers.is_empty
        # The bare ``/plan`` settles the agent idle without a turn.
        agent.state = AgentState.USER_TURN
        assert await agent.send("", content=file_only_content(1), completion_token=FILES) is True
        await publish(manager, agent)
        cleanup(agent)

    asyncio.run(scenario())
    assert len(starts()) == 1
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.ATTACHMENTS_ONLY
    assert trigger.data["attachment_count"] == 1


def test_codex_start_counts_initial_content(codex_bridge):
    manager, agent = codex_bridge
    agent.state = AgentState.STARTING
    agent._initial_content = file_only_content(3)
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/gif", "data": "R0lG"}}

    async def scenario():
        await agent.start("", AsyncMock(), resume=True, images=[image], completion_token=START_FILES,
                          submission={"client_message_id": "client-start"})
        await publish(manager, agent)
        cleanup(agent)

    asyncio.run(scenario())
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.ATTACHMENTS_ONLY
    # The new session's first message carries its attachments in ``_initial_content``: the legacy images are
    # dropped for it.
    assert trigger.data["attachment_count"] == 3
    assert trigger.data["source_refs"] == [ref("client-start")]

