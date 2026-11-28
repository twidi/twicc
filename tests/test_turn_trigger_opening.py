"""The agent chooses a turn trigger at the root activity and writes it with ``turn.started``.

Spec: ``docs/plans/2026-11-27-timeline-turn-triggers-design.md`` §5 (time and order, written once) and §6 (class A,
pending causes, writing, restart and loss).

The ``bridge`` fixture runs on ``transactional_db``: every completion transaction really commits, so its
``transaction.on_commit`` callbacks run at commit, on the worker thread, as in production.
"""

import asyncio

import pytest
from django.db import transaction

from tests.test_completion_publication import bridge
from twicc.agent import timeline_hooks
from twicc.agent.turn_triggers import TriggerCause, TriggerSource, TurnTriggerTracker
from twicc.core.models import LogicalTurn, TimelineEvent, TimelineKind
from twicc.core.services.timeline_triggers import LINE_EXPECTATIONS, capture_trigger_lines
from twicc.request_origin import RequestOrigin, origin_scope

__all__ = ["bridge"]


@pytest.fixture(autouse=True)
def clean_expectations():
    LINE_EXPECTATIONS._by_session.clear()
    yield
    LINE_EXPECTATIONS._by_session.clear()


def lifecycle(agent):
    """Track ``command_lifecycle`` like the SDK Claude agent (Task 5 sets it in ``ClaudeCodeAgent.__init__``)."""
    agent._turn_triggers = TurnTriggerTracker(track_lifecycle=True)


async def publish(manager, agent):
    return await manager._persist_completion(agent, agent.completion_controller.snapshot())


async def root_activity(manager, agent):
    agent._completion_activity()
    agent._cancel_completion_timer()
    return await publish(manager, agent)


async def close_turn(manager, agent):
    snapshot = agent.completion_controller.terminate("ended", asyncio.get_running_loop().time())
    assert await manager._persist_completion(agent, snapshot)


def announce_cron(agent, uuid):
    cause = agent._turn_triggers.note_lifecycle(uuid, "started", "schedule_wakeup")
    agent._turn_trigger_register(cause)
    return cause


def expected(agent):
    return set(LINE_EXPECTATIONS._by_session.get(agent.session_id, {}))


def events(kind=None):
    rows = TimelineEvent.objects.order_by("id")
    if kind is not None:
        rows = rows.filter(kind=kind)
    return list(rows)


def triggers():
    return events(TimelineKind.TURN_TRIGGER_RECEIVED)


def starts():
    return events(TimelineKind.TURN_STARTED)


def test_shell_notice_opening_writes_trigger_after_turn_started(bridge):
    manager, agent = bridge

    async def scenario():
        agent._turn_trigger_note_delivery("notice-1", "<twicc:context>x</twicc:context>Shell done", shell_notice=True)
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    [start] = starts()
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.SHELL_NOTICE
    assert trigger.data["text"] == "Shell done"
    assert trigger.occurred_at == start.occurred_at
    assert trigger.pk > start.pk
    assert trigger.actor == "system"
    assert trigger.provider == agent.provider.value
    assert agent._turn_trigger_chosen == {}


def test_class_a_scope_is_the_opening_scope(bridge):
    manager, agent = bridge
    agent._completion_storage_incarnation, agent._completion_history_epoch = "incarnation-1", 3

    async def scenario():
        agent._turn_trigger_note_delivery("restore-1", "<twicc-cron-restart>restore")
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.CRON_RESTORE
    assert (trigger.data["storage_incarnation"], trigger.data["history_epoch"]) == ("incarnation-1", 3)
    # The scope given to ``open_logical_turn``.
    turn = LogicalTurn.objects.get()
    assert (turn.storage_incarnation, turn.history_epoch) == ("incarnation-1", 3)


def test_attachments_only_keeps_count_and_send_origin(bridge):
    manager, agent = bridge
    origin = RequestOrigin("agent", "mcp_internal", "sender")
    ref = {"kind": "claude_uuid", "native_id": "files-1", "turn_id": None}

    async def scenario():
        with origin_scope(origin):
            agent._turn_trigger_note_delivery("files-1", "", attachment_count=2, source_ref=ref)
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.ATTACHMENTS_ONLY
    assert "text" not in trigger.data
    assert trigger.data["attachment_count"] == 2
    assert trigger.data["source_refs"] == [ref]
    assert (trigger.actor, trigger.via, trigger.actor_ref) == ("agent", "mcp_internal", "sender")


def test_ordinary_delivery_opening_writes_nothing(bridge):
    manager, agent = bridge

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    assert len(starts()) == 1
    assert triggers() == []
    assert agent._turn_trigger_chosen == {}


@pytest.mark.parametrize("notified", ["in_completion_delay", "after_close"])
def test_task_notification_after_closed_turn_writes_trigger(bridge, notified):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_triggers.note_task_started("task-1", main_owned=True)
        assert await root_activity(manager, agent)
        agent._completion_provider_ended()
        agent._cancel_completion_timer()
        if notified == "in_completion_delay":
            agent._turn_triggers.note_task_notification("task-1", status="completed", summary="Build done")
        await close_turn(manager, agent)
        if notified == "after_close":
            agent._turn_triggers.note_task_notification("task-1", status="completed", summary="Build done")
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    first, second = starts()
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.BACKGROUND_TASK
    assert (trigger.data["text"], trigger.data["status"]) == ("Build done", "completed")
    assert trigger.occurred_at == second.occurred_at
    assert trigger.pk > second.pk


def test_continue_root_activity_writes_nothing_for_other_sources(bridge):
    """Only a ``cron`` / ``wakeup`` fire gets an entry inside an open turn; the other sources keep the old rule."""
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        agent._turn_trigger_note_delivery("notice-1", "Shell done", shell_notice=True)
        agent._turn_trigger_register(agent._turn_triggers.note_lifecycle("peer-1", "started", None))
        await root_activity(manager, agent)

    asyncio.run(scenario())
    assert len(starts()) == 1
    assert triggers() == []
    assert expected(agent) == set()
    assert agent._turn_trigger_expected == set()
    assert not agent._turn_trigger_standalone
    assert agent._turn_trigger_chosen == {}


def test_found_turn_started_writes_no_second_trigger(bridge):
    manager, agent = bridge

    async def scenario():
        agent._turn_trigger_note_delivery("notice-1", "Shell done", shell_notice=True)
        assert await root_activity(manager, agent)
        turn_id = agent.completion_controller.snapshot().turn_id
        # A cancellation-safe writer committed while its caller saw a cancel: the next publication of the
        # same opening finds the ``turn.started`` row. A chosen cause still held must not write again.
        agent._completion_opened_ids.discard(turn_id)
        agent._turn_trigger_chosen[turn_id] = TriggerCause(TriggerSource.SHELL_NOTICE, text="Again", key="again")
        # Same facts: the journal row is unchanged, so the publication reports nothing new stored.
        await publish(manager, agent)
        assert turn_id in agent._completion_opened_ids, "the second publication committed"
        return turn_id

    turn_id = asyncio.run(scenario())
    assert len(starts()) == 1
    [trigger] = triggers()
    assert trigger.data["text"] == "Shell done"
    # Popped on commit: the publication that created the row handled the trigger.
    assert turn_id not in agent._turn_trigger_chosen


def test_rollback_keeps_trigger_for_retry(bridge, monkeypatch):
    manager, agent = bridge
    original = timeline_hooks.record_turn_trigger
    calls = []

    def write_then_fail_once(write, *, text):
        event = original(write, text=text)
        calls.append(event)
        if len(calls) == 1:
            transaction.set_rollback(True)
        return event

    monkeypatch.setattr(timeline_hooks, "record_turn_trigger", write_then_fail_once)

    async def scenario():
        agent._turn_trigger_note_delivery("notice-1", "Shell done", shell_notice=True)
        assert not await root_activity(manager, agent)
        turn_id = agent.completion_controller.snapshot().turn_id
        assert await asyncio.to_thread(events) == []
        assert agent._turn_trigger_chosen[turn_id].source == TriggerSource.SHELL_NOTICE
        assert await publish(manager, agent)
        return turn_id

    turn_id = asyncio.run(scenario())
    assert len(calls) == 2
    [start] = starts()
    [trigger] = triggers()
    assert trigger.pk > start.pk
    assert turn_id not in agent._turn_trigger_chosen


def test_cron_trigger_without_text_arms_expectation_on_commit(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        announce_cron(agent, "cron-1")
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    [start] = starts()
    assert triggers() == []
    armed = LINE_EXPECTATIONS._by_session[agent.session_id]["cron-1"].write
    assert armed is not None
    assert armed.occurred_at == start.occurred_at
    assert armed.cause.source == TriggerSource.CRON
    assert agent._turn_trigger_chosen == {}
    # The slice meets the line after the commit and writes the entry in its own transaction.
    with transaction.atomic():
        capture_trigger_lines(agent.session_id, [(None, {"uuid": "cron-1", "message": {"content": "Run checks"}})])
    [trigger] = triggers()
    assert trigger.data["text"] == "Run checks"
    assert trigger.occurred_at == start.occurred_at
    assert trigger.pk > start.pk
    assert expected(agent) == set()


def test_cron_trigger_with_text_writes_in_opening_transaction(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        announce_cron(agent, "cron-1")
        assert LINE_EXPECTATIONS.meet(agent.session_id, "cron-1", lambda: "Run checks") is None
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    [start] = starts()
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.CRON
    assert trigger.data["text"] == "Run checks"
    assert trigger.data["source_refs"] == [{"kind": "claude_uuid", "native_id": "cron-1", "turn_id": None}]
    assert trigger.occurred_at == start.occurred_at
    assert trigger.pk > start.pk
    assert expected(agent) == set()
    assert agent._turn_trigger_expected == set()
    assert agent._turn_trigger_chosen == {}


def test_shell_notice_inside_held_turn_then_cron_turn(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        agent._completion_holds_changed(frozenset({"shell"}))
        agent._cancel_completion_timer()
        agent._turn_trigger_note_delivery("notice-1", "Shell done", shell_notice=True)
        await root_activity(manager, agent)
        agent._completion_holds_changed(frozenset())
        agent._cancel_completion_timer()
        await close_turn(manager, agent)
        announce_cron(agent, "cron-1")
        LINE_EXPECTATIONS.meet(agent.session_id, "cron-1", lambda: "Run checks")
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    assert len(starts()) == 2
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.CRON
    assert trigger.occurred_at == starts()[1].occurred_at


def test_two_crons_one_opening_write_the_trigger_and_a_standalone_entry(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        announce_cron(agent, "cron-1")
        announce_cron(agent, "cron-2")
        assert expected(agent) == {"cron-1", "cron-2"}
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    [start] = starts()
    assert expected(agent) == {"cron-1", "cron-2"}
    assert agent._turn_trigger_standalone == {"cron-2": agent.completion_controller.snapshot().turn_id}
    # Both lines in one slice: the opening trigger first, then the second cron inside the turn.
    meet_lines(agent, ("cron-1", "First prompt"), ("cron-2", "Second prompt"))
    first, second = triggers()
    assert (first.data["source"], first.data["text"]) == (TriggerSource.CRON, "First prompt")
    assert first.occurred_at == start.occurred_at
    assert (second.data["source"], second.data["text"]) == (TriggerSource.CRON, "Second prompt")
    assert second.occurred_at > start.occurred_at
    assert second.data["source_refs"] == [{"kind": "claude_uuid", "native_id": "cron-2", "turn_id": None}]
    assert expected(agent) == set()


def meet_lines(agent, *lines):
    """One live slice that meets the given ``(uuid, prompt)`` lines, committed with its on-commit callbacks."""
    with transaction.atomic():
        capture_trigger_lines(
            agent.session_id, [(None, {"uuid": uuid, "message": {"content": text}}) for uuid, text in lines])


def test_cron_merged_into_open_turn_gets_its_own_entry(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        announce_cron(agent, "cron-1")
        await root_activity(manager, agent)

    asyncio.run(scenario())
    [start] = starts()
    assert triggers() == []
    assert set(agent._turn_trigger_standalone) == {"cron-1"}
    meet_lines(agent, ("cron-1", "Run checks"))
    [trigger] = triggers()
    assert (trigger.data["source"], trigger.data["text"]) == (TriggerSource.CRON, "Run checks")
    assert trigger.occurred_at >= start.occurred_at
    assert trigger.pk > start.pk
    assert expected(agent) == set()
    # A later slice that meets the line again writes no second entry.
    meet_lines(agent, ("cron-1", "Run checks"))
    assert len(triggers()) == 1


def test_cron_line_met_before_the_continue_decision_is_written_at_the_next_slice(bridge):
    manager, agent = bridge
    lifecycle(agent)
    agent._completion_storage_incarnation, agent._completion_history_epoch = "incarnation-1", 3

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        announce_cron(agent, "cron-1")
        await asyncio.to_thread(meet_lines, agent, ("cron-1", "Run checks"))
        assert await asyncio.to_thread(triggers) == []
        await root_activity(manager, agent)

    asyncio.run(scenario())
    assert triggers() == []
    meet_lines(agent)
    [start] = starts()
    [trigger] = triggers()
    assert trigger.data["text"] == "Run checks"
    assert (trigger.data["storage_incarnation"], trigger.data["history_epoch"]) == ("incarnation-1", 3)
    assert trigger.occurred_at >= start.occurred_at
    assert expected(agent) == set()


def test_cron_pending_with_an_ordinary_delivery_gets_an_entry_inside_the_turn(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        announce_cron(agent, "cron-1")
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    [start] = starts()
    # No trigger at the head of the turn: the user message stands for it.
    assert triggers() == []
    assert agent._turn_trigger_chosen == {}
    meet_lines(agent, ("cron-1", "Run checks"))
    [trigger] = triggers()
    assert (trigger.data["source"], trigger.data["text"]) == (TriggerSource.CRON, "Run checks")
    assert trigger.occurred_at > start.occurred_at
    assert trigger.pk > start.pk


def test_cron_pending_with_a_class_a_opener_gets_an_entry_inside_the_turn(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        announce_cron(agent, "cron-1")
        agent._turn_trigger_note_delivery("notice-1", "Shell done", shell_notice=True)
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    [start] = starts()
    [notice] = triggers()
    assert notice.data["source"] == TriggerSource.SHELL_NOTICE
    meet_lines(agent, ("cron-1", "Run checks"))
    notice, cron = triggers()
    assert (cron.data["source"], cron.data["text"]) == (TriggerSource.CRON, "Run checks")
    assert cron.occurred_at > notice.occurred_at == start.occurred_at


def test_wakeup_merged_into_held_turn_gets_its_own_entry(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        agent._completion_provider_ended()
        agent._completion_holds_changed(frozenset({"wakeup"}))
        agent._cancel_completion_timer()
        cause = agent._turn_triggers.note_lifecycle("wake-1", "started", "loop_wakeup")
        agent._turn_trigger_register(cause)
        await root_activity(manager, agent)

    asyncio.run(scenario())
    assert len(starts()) == 1
    meet_lines(agent, ("wake-1", "Check the deploy"))
    [trigger] = triggers()
    assert (trigger.data["source"], trigger.data["text"]) == (TriggerSource.WAKEUP, "Check the deploy")


def test_standalone_written_in_its_turn_is_forgotten_at_the_next_opening(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        announce_cron(agent, "cron-1")
        await root_activity(manager, agent)
        await asyncio.to_thread(meet_lines, agent, ("cron-1", "Run checks"))
        await close_turn(manager, agent)
        # The next opening forgets the written standalone line: the agent state stays bounded.
        agent._turn_trigger_note_delivery("message-2", "again")
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    first_start, second_start = starts()
    [trigger] = triggers()
    assert trigger.data["text"] == "Run checks"
    assert first_start.occurred_at <= trigger.occurred_at < second_start.occurred_at
    assert expected(agent) == set()
    assert not agent._turn_trigger_standalone
    assert agent._turn_trigger_expected == set()


def test_standalone_met_before_its_arm_survives_the_next_opening_until_the_next_slice(bridge):
    """Armed + met, but no slice committed before the next opening: the opening keeps it, the next slice writes it."""
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        announce_cron(agent, "cron-1")
        # The slice meets the line before the continue decision: nothing armed yet, nothing written.
        await asyncio.to_thread(meet_lines, agent, ("cron-1", "Run checks"))
        await root_activity(manager, agent)
        await close_turn(manager, agent)
        agent._turn_trigger_note_delivery("message-2", "again")
        assert await root_activity(manager, agent)
        assert expected(agent) == {"cron-1"}
        await asyncio.to_thread(meet_lines, agent)

    asyncio.run(scenario())
    first_start, second_start = starts()
    [trigger] = triggers()
    assert trigger.data["text"] == "Run checks"
    assert first_start.occurred_at <= trigger.occurred_at < second_start.occurred_at
    assert expected(agent) == set()
    meet_lines(agent, ("cron-1", "Run checks"))
    assert len(triggers()) == 1


def test_opening_trigger_met_after_its_arm_check_survives_the_next_opening(bridge):
    """The slice met the line after the opening checked its text: armed on commit, written at the next slice."""
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        announce_cron(agent, "cron-1")
        assert await root_activity(manager, agent)
        # The text lands after the commit path checked it, with no slice commit afterwards.
        LINE_EXPECTATIONS.meet(agent.session_id, "cron-1", lambda: "Run checks")
        await close_turn(manager, agent)
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        assert expected(agent) == {"cron-1"}
        await asyncio.to_thread(meet_lines, agent)

    asyncio.run(scenario())
    first_start, _second_start = starts()
    [trigger] = triggers()
    assert trigger.data["text"] == "Run checks"
    assert trigger.occurred_at == first_start.occurred_at
    assert expected(agent) == set()


def test_unmet_standalone_ends_at_the_first_opening_of_a_later_turn(bridge):
    """A standalone whose line the slice never met ends at the next opening: slices stop paying for it."""
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        announce_cron(agent, "cron-1")
        await root_activity(manager, agent)
        await close_turn(manager, agent)
        agent._turn_trigger_note_delivery("message-2", "again")
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    assert not LINE_EXPECTATIONS.has(agent.session_id)
    assert not agent._turn_trigger_standalone
    assert agent._turn_trigger_expected == set()
    meet_lines(agent, ("cron-1", "Late"))
    assert triggers() == []


def test_standalone_armed_at_an_opening_survives_that_opening(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        await close_turn(manager, agent)
        announce_cron(agent, "cron-1")
        agent._turn_trigger_note_delivery("message-2", "again")
        assert await root_activity(manager, agent)
        assert expected(agent) == {"cron-1"}
        await asyncio.to_thread(meet_lines, agent, ("cron-1", "Run checks"))

    asyncio.run(scenario())
    _first_start, second_start = starts()
    [trigger] = triggers()
    assert trigger.occurred_at > second_start.occurred_at


@pytest.mark.parametrize("written", [False, True])
def test_repeated_started_of_a_standalone_writes_no_second_entry(bridge, written):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        announce_cron(agent, "cron-1")
        await root_activity(manager, agent)
        await asyncio.to_thread(meet_lines, agent, ("cron-1", "Run checks"))
        if written:
            assert len(await asyncio.to_thread(triggers)) == 1
        # The CLI repeats ``started`` for the same command: ignored, nothing pending again.
        announce_cron(agent, "cron-1")
        assert not agent._turn_triggers._pending
        await close_turn(manager, agent)
        assert await root_activity(manager, agent)
        await asyncio.to_thread(meet_lines, agent, ("cron-1", "Run checks"))

    asyncio.run(scenario())
    assert len(starts()) == 2
    [trigger] = triggers()
    assert trigger.occurred_at < starts()[1].occurred_at


def test_repeated_started_of_a_chosen_trigger_writes_no_second_entry(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        announce_cron(agent, "cron-1")
        LINE_EXPECTATIONS.meet(agent.session_id, "cron-1", lambda: "Run checks")
        agent._completion_activity()
        agent._cancel_completion_timer()
        # Repeated before the opening commits: the chosen cause is decided.
        announce_cron(agent, "cron-1")
        assert not agent._turn_triggers._pending
        await root_activity(manager, agent)
        await asyncio.to_thread(meet_lines, agent, ("cron-1", "Run checks"))

    asyncio.run(scenario())
    [start] = starts()
    [trigger] = triggers()
    assert trigger.occurred_at == start.occurred_at


def test_standalone_committed_before_turn_started_still_sorts_after_it(bridge, monkeypatch):
    """The +1 µs clamp: the slice can commit a losing-at-opening standalone before ``turn.started`` commits."""
    from django.utils import timezone

    manager, agent = bridge
    lifecycle(agent)
    frozen = timezone.now()

    async def scenario():
        announce_cron(agent, "cron-1")
        agent._turn_trigger_note_delivery("message-1", "hello")
        # One clock reading for the opening and the standalone decision.
        with monkeypatch.context() as patched:
            patched.setattr(timezone, "now", lambda: frozen)
            agent._completion_activity()
        agent._cancel_completion_timer()
        await asyncio.to_thread(meet_lines, agent, ("cron-1", "Run checks"))
        assert await publish(manager, agent)

    asyncio.run(scenario())
    [start] = starts()
    [trigger] = triggers()
    assert trigger.pk < start.pk
    assert start.occurred_at == frozen
    assert trigger.occurred_at > start.occurred_at
    ordered = sorted((start, trigger), key=lambda event: (event.occurred_at, event.pk))
    assert ordered == [start, trigger]


def test_process_end_discards_standalone_expectations(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        announce_cron(agent, "cron-1")
        await root_activity(manager, agent)
        assert set(agent._turn_trigger_standalone) == {"cron-1"}
        await agent._transition_to_dead()

    asyncio.run(scenario())
    assert expected(agent) == set()
    assert not agent._turn_trigger_standalone
    assert agent._turn_trigger_expected == set()
    meet_lines(agent, ("cron-1", "Run checks"))
    assert triggers() == []


def test_background_task_merged_into_open_turn_writes_nothing(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)
        agent._turn_triggers.note_task_started("task-1", main_owned=True)
        agent._turn_triggers.note_task_notification("task-1", status="completed", summary="Build done")
        await root_activity(manager, agent)

    asyncio.run(scenario())
    meet_lines(agent)
    assert len(starts()) == 1
    assert triggers() == []
    assert not agent._turn_trigger_standalone


def test_cron_line_never_seen_before_next_opening_loses_trigger(bridge):
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        announce_cron(agent, "cron-1")
        assert await root_activity(manager, agent)
        assert expected(agent) == {"cron-1"}
        await close_turn(manager, agent)
        agent._turn_trigger_note_delivery("message-1", "hello")
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    assert expected(agent) == set()
    assert not LINE_EXPECTATIONS.has(agent.session_id)
    assert agent._turn_trigger_expected == set()
    with transaction.atomic():
        capture_trigger_lines(agent.session_id, [(None, {"uuid": "cron-1", "message": {"content": "Late"}})])
    assert len(starts()) == 2
    assert triggers() == []


def test_trigger_write_failure_does_not_roll_back_turn_started(bridge, monkeypatch):
    manager, agent = bridge

    def fail(write, *, text):
        raise RuntimeError("trigger storage unavailable")

    monkeypatch.setattr(timeline_hooks, "record_turn_trigger", fail)

    async def scenario():
        agent._turn_trigger_note_delivery("notice-1", "Shell done", shell_notice=True)
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    assert len(starts()) == 1
    assert triggers() == []
    assert agent._turn_trigger_chosen == {}


def test_process_end_discards_only_this_agent_expectations(bridge):
    manager, agent = bridge
    lifecycle(agent)
    LINE_EXPECTATIONS.expect("other-session", "cron-x")
    LINE_EXPECTATIONS.expect(agent.session_id, "slice-owned")
    seen_in_callback = []

    async def on_state_change(changed):
        seen_in_callback.append(expected(changed))

    async def scenario():
        announce_cron(agent, "cron-1")
        agent._state_change_callback = on_state_change
        await agent._transition_to_dead()

    asyncio.run(scenario())
    # The DEAD notification still sees the expectation; it ends before the done event.
    assert seen_in_callback == [{"cron-1", "slice-owned"}]
    assert agent._dead_callback_done_event.is_set()
    assert expected(agent) == {"slice-owned"}
    assert LINE_EXPECTATIONS.has("other-session")


def test_ephemeral_agent_tracks_nothing(bridge):
    manager, agent = bridge
    agent.ephemeral = True
    lifecycle(agent)

    async def scenario():
        agent._turn_trigger_note_delivery("notice-1", "Shell done", shell_notice=True)
        cause = agent._turn_triggers.note_lifecycle("cron-1", "started", "schedule_wakeup")
        assert cause is not None and cause.line_uuid == "cron-1"
        agent._turn_trigger_register(cause)
        agent._completion_activity()
        agent._cancel_completion_timer()

    asyncio.run(scenario())
    assert agent._turn_trigger_chosen == {}
    assert agent._turn_trigger_expected == set()
    assert LINE_EXPECTATIONS._by_session == {}


def test_late_publication_keeps_its_cron_expectation(bridge):
    """R7: a later opening keeps the line of a chosen cause whose opening has not committed yet."""
    manager, agent = bridge
    lifecycle(agent)

    async def scenario():
        announce_cron(agent, "cron-1")
        LINE_EXPECTATIONS.meet(agent.session_id, "cron-1", lambda: "Run checks")
        agent._completion_activity()
        first_id = agent.completion_controller.snapshot().turn_id
        first = agent.completion_controller.terminate("ended", asyncio.get_running_loop().time())
        # T2 opens on the loop while T1's publication still waits for the writer.
        agent._turn_trigger_note_delivery("message-1", "hello")
        agent._completion_activity()
        agent._cancel_completion_timer()
        assert expected(agent) == {"cron-1"}
        assert await manager._persist_completion(agent, first)
        assert await publish(manager, agent)
        return first_id

    first_id = asyncio.run(scenario())
    first_start, second_start = starts()
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.CRON
    assert trigger.data["text"] == "Run checks"
    assert trigger.occurred_at == first_start.occurred_at
    assert first_start.pk < trigger.pk < second_start.pk
    assert first_id not in agent._turn_trigger_chosen
    assert expected(agent) == set()
    assert agent._turn_trigger_expected == set()


@pytest.mark.parametrize("source", ["shell_notice", "cron"])
def test_dead_drain_handles_the_opening_before_the_discard(bridge, source):
    manager, agent = bridge
    lifecycle(agent)
    manager._bind_completion_callbacks(agent)
    seen_in_callback = []

    async def on_state_change(changed):
        # Runs after the drain of the completion tasks, before the discard.
        armed = LINE_EXPECTATIONS._by_session.get(changed.session_id, {}).get("cron-1")
        seen_in_callback.append((len(await asyncio.to_thread(triggers)), armed is not None and armed.write is not None))

    async def scenario():
        if source == "shell_notice":
            agent._turn_trigger_note_delivery("notice-1", "Shell done", shell_notice=True)
        else:
            announce_cron(agent, "cron-1")
        agent._completion_activity()
        assert agent._completion_tasks, "the opening snapshot is queued for the drain"
        agent._state_change_callback = on_state_change
        await agent._transition_to_dead()

    asyncio.run(scenario())
    assert len(starts()) == 1
    if source == "shell_notice":
        assert seen_in_callback == [(1, False)]
        [trigger] = triggers()
        assert trigger.data["source"] == TriggerSource.SHELL_NOTICE
    else:
        # The drain armed the cron before the DEAD discard ended it.
        assert seen_in_callback == [(0, True)]
        assert triggers() == []
        assert expected(agent) == set()
    assert agent._turn_trigger_chosen == {}


def test_trigger_opening_before_the_session_row_writes_trigger_with_turn_started(bridge):
    """The first turn of a new session opens before the watcher creates the Session row."""
    from uuid import uuid4

    from twicc.agent.completion_types import NativeMessageRef
    from twicc.core.models import Session

    manager, agent = bridge
    Session.objects.filter(pk=agent.session_id).delete()
    token = str(uuid4())

    async def scenario():
        agent._turn_trigger_note_delivery(token, "<twicc-cron-restart>restore")
        agent._completion_input_pending(token)
        agent._timeline_reserve_input(token, NativeMessageRef("codex_client", token))
        agent._completion_input_settled(token, "accepted")
        assert await root_activity(manager, agent)

    asyncio.run(scenario())
    [start] = starts()
    [trigger] = triggers()
    assert trigger.data["source"] == TriggerSource.CRON_RESTORE
    assert trigger.session_id == start.session_id == agent.session_id
    assert trigger.occurred_at == start.occurred_at
    assert trigger.pk > start.pk
    assert agent._turn_trigger_chosen == {}
