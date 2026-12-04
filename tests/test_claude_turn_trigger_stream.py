"""The SDK Claude agent feeds the turn trigger tracker: deliveries, ``command_lifecycle`` and task owners.

Spec: ``docs/plans/2026-11-27-timeline-turn-triggers-design.md`` §4 (sources) and §6 (class A, class B,
pending causes).
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from claude_agent_sdk import ResultMessage, UserMessage
from claude_agent_sdk.types import AssistantMessage, ToolResultBlock, ToolUseBlock

from tests.shell_notice_helpers import first_step, run_async
from tests.test_shell_notice_claude import feed, make_agent, system
from twicc.agent.states import AgentState
from twicc.agent.turn_triggers import TriggerSource, TurnTriggerTracker
from twicc.core.services.timeline_triggers import LINE_EXPECTATIONS
from twicc.providers.claude_code.agent import sdk_logger
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.claude_code.agent.hybrid.agent import HybridClaudeAgent
from twicc.providers.claude_code.agent.raw_stream import CommandLifecycle, parse_stream_message
from twicc.providers.helpers import AgentSettings


@pytest.fixture(autouse=True)
def clean_expectations():
    LINE_EXPECTATIONS._by_session.clear()
    yield
    LINE_EXPECTATIONS._by_session.clear()


def pending(agent):
    return list(agent._turn_triggers._pending.values())


def tool_use(tool_use_id, name, parent=None, **tool_input):
    return AssistantMessage(content=[ToolUseBlock(id=tool_use_id, name=name, input=tool_input)],
                            model="m", parent_tool_use_id=parent)


RESULT = {
    "type": "result", "subtype": "success", "duration_ms": 1, "duration_api_ms": 1, "is_error": False,
    "num_turns": 1, "session_id": "s",
}
LIFECYCLE = {
    "type": "command_lifecycle", "command_uuid": "fcba7307", "state": "started",
    "wakeup_source": "schedule_wakeup", "uuid": "x", "session_id": "s",
}


# ----------------------------------------------------------------------
# Raw stream parsing
# ----------------------------------------------------------------------


def test_parse_stream_message_returns_command_lifecycle():
    assert parse_stream_message(LIFECYCLE) == CommandLifecycle("fcba7307", "started", "schedule_wakeup")
    assert parse_stream_message({"type": "command_lifecycle", "command_uuid": "c", "state": "completed"}) == (
        CommandLifecycle("c", "completed", None)
    )


def test_parse_stream_message_delegates_other_types():
    assert isinstance(parse_stream_message(RESULT), ResultMessage)
    # A malformed lifecycle is an unknown type for the SDK parser: dropped.
    assert parse_stream_message({"type": "command_lifecycle", "command_uuid": 3, "state": "started"}) is None


class FakeQuery:
    def __init__(self, items):
        self.items = items

    async def receive_messages(self):
        for item in self.items:
            yield item


def _patched_stream(monkeypatch, tmp_path, enabled):
    monkeypatch.setattr(sdk_logger, "SDK_LOGGING_ENABLED", enabled)
    monkeypatch.setattr(sdk_logger, "LOGS_DIR", tmp_path)
    client = SimpleNamespace(_query=FakeQuery([LIFECYCLE, {"type": "future_type"}, RESULT]), query=AsyncMock())
    sdk_logger.patch_client(client, "session-1")

    async def collect():
        return [msg async for msg in client.receive_messages()]

    return client, asyncio.run(collect())


def test_patch_client_yields_lifecycle_without_debug_logging(monkeypatch, tmp_path):
    client, messages = _patched_stream(monkeypatch, tmp_path, False)
    assert messages[0] == CommandLifecycle("fcba7307", "started", "schedule_wakeup")
    assert isinstance(messages[1], ResultMessage)
    assert len(messages) == 2
    assert not (tmp_path / "session-1.jsonl").exists()
    # Without debug logging, ``query`` stays the SDK one.
    assert isinstance(client.query, AsyncMock)


def test_patch_client_yields_lifecycle_with_debug_logging(monkeypatch, tmp_path):
    _client, messages = _patched_stream(monkeypatch, tmp_path, True)
    assert messages[0] == CommandLifecycle("fcba7307", "started", "schedule_wakeup")
    assert isinstance(messages[1], ResultMessage)
    lines = [orjson.loads(line) for line in (tmp_path / "session-1.jsonl").read_bytes().splitlines()]
    assert [line["data"]["type"] for line in lines] == ["command_lifecycle", "future_type", "result"]
    assert {line["direction"] for line in lines} == {"received"}


def test_patch_client_refuses_when_not_connected(monkeypatch, tmp_path):
    from claude_agent_sdk import CLIConnectionError

    monkeypatch.setattr(sdk_logger, "SDK_LOGGING_ENABLED", False)
    client = SimpleNamespace(_query=None, query=AsyncMock())
    sdk_logger.patch_client(client, "session-1")

    async def consume():
        async for _msg in client.receive_messages():
            pass

    with pytest.raises(CLIConnectionError):
        asyncio.run(consume())


def test_sdk_agent_tracks_lifecycles_and_hybrid_does_not():
    assert make_agent()._turn_triggers._track_lifecycle is True
    hybrid = HybridClaudeAgent("h-1", "project", "/tmp", AgentSettings())
    assert hybrid._turn_triggers._track_lifecycle is False


# ----------------------------------------------------------------------
# Receive loop
# ----------------------------------------------------------------------


def _loop_agent(messages):
    agent = make_agent()
    agent.state = AgentState.USER_TURN
    agent._completion_observe_message = lambda msg: pytest.fail(f"observed {msg!r}")
    agent._note_shell_notice_stream = lambda msg: pytest.fail(f"bookkept {msg!r}")

    async def receive_messages():
        for msg in messages:
            yield msg

    agent._client = SimpleNamespace(receive_messages=receive_messages)
    agent._handle_error = AsyncMock()
    agent._notify_state_change = AsyncMock()
    return agent


def test_lifecycle_started_cron_registers_line_expectation():
    agent = _loop_agent([CommandLifecycle("cron-line", "started", "schedule_wakeup")])
    agent.last_activity = 0.0
    asyncio.run(agent._run_message_loop())
    [cause] = pending(agent)
    assert (cause.source, cause.line_uuid) == (TriggerSource.CRON, "cron-line")
    assert set(LINE_EXPECTATIONS._by_session[agent.session_id]) == {"cron-line"}
    assert agent._turn_trigger_expected == {"cron-line"}
    # Never activity: no state change, no activity stamp.
    assert agent.state == AgentState.USER_TURN
    assert agent.last_activity == 0.0


def test_lifecycle_of_a_delivery_re_arms_it():
    agent = _loop_agent([CommandLifecycle("tok-1", "started", None)])
    agent._turn_trigger_note_delivery("tok-1", "<twicc-resume>go")
    agent._turn_triggers.on_root_activity(opened=False)
    asyncio.run(agent._run_message_loop())
    [cause] = pending(agent)
    assert cause.source == TriggerSource.ERROR_RESUME
    assert agent._turn_trigger_expected == set()


# ----------------------------------------------------------------------
# Deliveries
# ----------------------------------------------------------------------


def _send_agent():
    agent = make_agent()
    queried = []

    async def query(stream):
        queried.append(stream)

    agent._client = SimpleNamespace(query=query)
    agent._clear_waiting_label = AsyncMock()
    agent._build_query_prompt = AsyncMock(return_value="prompt")
    seen_at_first_await = []

    async def notify():
        seen_at_first_await.append(pending(agent))

    agent._notify_state_change = notify
    return agent, seen_at_first_await


def test_send_notes_delivery_with_its_class():
    agent, seen = _send_agent()
    assert asyncio.run(agent.send("Shells still running", shell_notice=True, completion_token="notice-1")) is True
    [notice] = pending(agent)
    assert (notice.source, notice.text, notice.key) == (TriggerSource.SHELL_NOTICE, "Shells still running", "notice-1")
    assert notice.source_ref == {"kind": "claude_uuid", "native_id": "notice-1", "turn_id": None}
    # Noted before the first await of ``send``.
    assert seen == [[notice]]

    assert asyncio.run(agent.send("<twicc-resume>Retry", completion_token="resume-1")) is True
    resume = pending(agent)[1]
    assert (resume.source, resume.text) == (TriggerSource.ERROR_RESUME, "Retry")
    assert agent._turn_triggers._in_flight.keys() == {"notice-1", "resume-1"}


def test_send_notes_ordinary_and_slash_deliveries():
    agent, _seen = _send_agent()
    asyncio.run(agent.send("/review", completion_token="slash-1"))
    asyncio.run(agent.send("hello", completion_token="msg-1"))
    assert [(cause.key, cause.source) for cause in pending(agent)] == [("slash-1", None), ("msg-1", None)]


def test_send_counts_attachments_of_an_empty_message():
    agent, _seen = _send_agent()
    asyncio.run(agent.send("", images=[{"type": "image"}], documents=[{"type": "document"}], completion_token="f-1"))
    [cause] = pending(agent)
    assert (cause.source, cause.attachment_count, cause.text) == (TriggerSource.ATTACHMENTS_ONLY, 2, None)


def _start_agent(monkeypatch):
    from twicc.providers.claude_code import sessions_watcher

    monkeypatch.setattr(sessions_watcher, "get_watcher", lambda: SimpleNamespace(request_fast_poll=lambda: None))
    return ClaudeCodeAgent("root-1", "project", "/tmp", AgentSettings(), AsyncMock(), AsyncMock(), AsyncMock())


def test_start_notes_delivery(monkeypatch):
    agent = _start_agent(monkeypatch)
    # Up to the first suspension of ``start``: the delivery is noted before any await.
    first_step(agent.start("<twicc-cron-restart>restore crons", AsyncMock(), completion_token="restore-1"))
    [cause] = pending(agent)
    assert (cause.source, cause.text, cause.key) == (
        TriggerSource.CRON_RESTORE, "restore crons", "restore-1",
    )
    assert cause.source_ref == {"kind": "claude_uuid", "native_id": "restore-1", "turn_id": None}


def test_deferred_restart_delivery_is_noted_inside_agent_start(monkeypatch):
    """``_restart_after_kill`` forwards the parked text and token down to ``agent.start``, which notes them.

    ``_register_and_start`` is replaced by its tail (its DB work is skipped): this proves the noting happens
    inside ``agent.start``, so every path that ends in it is covered.
    """
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    agent = _start_agent(monkeypatch)
    manager = ClaudeCodeAgentManager()
    manager._check_session_writable = AsyncMock(return_value=(agent.project_id, agent.cwd))
    manager._check_launch_directory = AsyncMock()
    manager._create_agent = AsyncMock(return_value=agent)

    async def register_and_start(started, text, resume, **start_kwargs):
        # The tail of ``_register_and_start``: ``agent.start(text, ..., resume=resume, **start_kwargs)``.
        first_step(started.start(text, AsyncMock(), resume=resume, **start_kwargs))

    manager._register_and_start = register_and_start
    asyncio.run(manager._restart_after_kill(
        "root-1", "project", "/tmp", "<twicc-cron-restart>parked", settings=AgentSettings(),
        completion_token="parked-1",
    ))
    [cause] = pending(agent)
    assert (cause.source, cause.key) == (TriggerSource.CRON_RESTORE, "parked-1")


def test_hybrid_deliveries_are_noted_without_source_ref(monkeypatch):
    hybrid = HybridClaudeAgent("h-1", "project", "/tmp", AgentSettings())
    hybrid._materialize_attachments = AsyncMock(return_value="text")
    hybrid._checked_paste = AsyncMock(return_value=True)
    asyncio.run(hybrid.send("<twicc-resume>Retry", completion_token="h-send"))
    first_step(hybrid.start("<twicc-cron-restart>restore", AsyncMock(), completion_token="h-start"))
    assert [(cause.key, cause.source, cause.source_ref) for cause in pending(hybrid)] == [
        ("h-send", TriggerSource.ERROR_RESUME, None),
        ("h-start", TriggerSource.CRON_RESTORE, None),
    ]
    assert hybrid._turn_triggers._in_flight == {}


# ----------------------------------------------------------------------
# Task owners
# ----------------------------------------------------------------------


@run_async
async def test_main_monitor_end_inside_held_turn_is_merged():
    agent = make_agent()
    agent._completion_activity()
    turn = agent.completion_controller.snapshot().turn_id
    await feed(agent,
               tool_use("toolu_m", "Monitor", command="tail -f log"),
               system("task_started", task_id="m1", task_type="local_bash", tool_use_id="toolu_m",
                      description="Watch", is_backgrounded=True))
    await agent._update_live_monitor_tasks(UserMessage(
        content=[ToolResultBlock(tool_use_id="toolu_m", content="Monitor started (task m1, timeout 600s)")],
    ))
    # The Monitor holds the turn.
    assert "monitor:m1" in agent._completion_assistant_holds()
    assert agent._turn_triggers._task_owners == {"m1": True}
    await feed(agent,
               system("task_updated", task_id="m1", patch={"status": "completed"}),
               system("task_notification", task_id="m1", status="completed", summary="Monitor ended"))
    assert "monitor:m1" not in agent._completion_assistant_holds()
    [cause] = pending(agent)
    assert cause.source == TriggerSource.BACKGROUND_TASK
    # The next root activity continues the still-open turn: the cause merges into it.
    agent._completion_activity()
    agent._cancel_completion_timer()
    assert agent.completion_controller.snapshot().turn_id == turn
    assert pending(agent) == []
    assert agent._turn_trigger_chosen == {}


@run_async
async def test_owner_record_survives_terminal_task_updated():
    agent = make_agent()
    await feed(agent,
               tool_use("toolu_b", "Bash", command="sleep 9", run_in_background=True),
               system("task_started", task_id="b1", task_type="local_bash", tool_use_id="toolu_b",
                      description="Sleep", is_backgrounded=True),
               system("task_updated", task_id="b1", patch={"status": "completed"}))
    assert "b1" not in agent._live_shell_tasks
    await feed(agent, system("task_notification", task_id="b1", status="completed",
                             summary='Background command "sleep 9" completed (exit code 0)'))
    [cause] = pending(agent)
    assert (cause.source, cause.status, cause.text, cause.key) == (
        TriggerSource.BACKGROUND_TASK, "completed", 'Background command "sleep 9" completed (exit code 0)', "task:b1",
    )
    assert agent._turn_triggers._task_owners == {}


@run_async
async def test_main_agent_and_workflow_tasks_are_owned():
    agent = make_agent()
    await feed(agent,
               tool_use("toolu_a", "Agent", description="Implement"),
               system("task_started", task_id="a1", task_type="local_agent", tool_use_id="toolu_a",
                      description="Implement"),
               tool_use("toolu_w", "Workflow"),
               system("task_started", task_id="w1", task_type="local_workflow", tool_use_id="toolu_w",
                      workflow_name="flow"))
    assert agent._turn_triggers._task_owners == {"a1": True, "w1": True}


@run_async
async def test_subagent_shell_notification_is_ignored():
    agent = make_agent()
    await feed(agent,
               tool_use("toolu_agent", "Agent", description="Implement"),
               system("task_started", task_id="a1", task_type="local_agent", tool_use_id="toolu_agent",
                      description="Implement"),
               tool_use("toolu_sub", "Bash", parent="toolu_agent", command="sleep 9"),
               system("task_started", task_id="b2", task_type="local_bash", tool_use_id="toolu_sub",
                      description="Sleep", is_backgrounded=True),
               system("task_notification", task_id="b2", status="completed", summary="done"))
    assert pending(agent) == []
    assert agent._turn_triggers._task_owners == {"a1": True}


@run_async
async def test_unknown_tool_use_task_is_not_owned():
    agent = make_agent()
    await feed(agent,
               system("task_started", task_id="b3", task_type="local_bash", tool_use_id="toolu_unknown",
                      is_backgrounded=True),
               system("task_notification", task_id="b3", status="completed", summary="done"))
    assert pending(agent) == []


@run_async
async def test_stopped_subagent_notification_is_ignored():
    agent = make_agent()
    order = []

    async def stop_task(task_id):
        order.append(("stop_task", dict(agent._turn_triggers._task_owners)))

    agent._client = SimpleNamespace(stop_task=stop_task)
    agent._completion_holds_changed = lambda holds: None
    await feed(agent,
               tool_use("toolu_a", "Agent", description="Implement"),
               system("task_started", task_id="a1", task_type="local_agent", tool_use_id="toolu_a",
                      description="Implement"))
    await agent.stop_subagent("a1")
    # The record is gone before the SDK call: the ``stopped`` notification can arrive during it.
    assert order == [("stop_task", {})]
    await feed(agent, system("task_notification", task_id="a1", status="stopped", summary="stopped"))
    assert pending(agent) == []


@run_async
async def test_resume_orphan_notification_is_ignored():
    agent = make_agent()
    await feed(agent, system("task_notification", task_id="orphan", status="stopped", summary="stopped"))
    assert pending(agent) == []
    assert agent._turn_triggers.is_empty


def test_tracker_is_replaced_not_shared():
    first, second = make_agent(), make_agent()
    assert isinstance(first._turn_triggers, TurnTriggerTracker)
    assert first._turn_triggers is not second._turn_triggers


# ----------------------------------------------------------------------
# Rejected deliveries and ephemeral agents
# ----------------------------------------------------------------------


def test_rejected_delivery_is_forgotten():
    agent = make_agent()

    async def scenario():
        agent._turn_trigger_note_delivery("resume-1", "<twicc-resume>go")
        agent._completion_input_settled("resume-1", "rejected")

    asyncio.run(scenario())
    assert pending(agent) == []
    assert agent._turn_triggers._in_flight == {}


def _hybrid():
    hybrid = HybridClaudeAgent("h-1", "project", "/tmp", AgentSettings())
    hybrid._materialize_attachments = AsyncMock(return_value="text")
    return hybrid


def test_refused_hybrid_paste_then_opening_gives_no_trigger():
    from twicc.agent.exceptions import SendDeliveryError

    hybrid = _hybrid()
    hybrid._checked_paste = AsyncMock(return_value=False)

    async def scenario():
        with pytest.raises(SendDeliveryError):
            await hybrid.send("<twicc-resume>Retry", completion_token="h-refused")
        assert pending(hybrid) == []
        # The user types in the TUI: a root activity opens a turn.
        before = hybrid.completion_controller.snapshot().turn_id
        hybrid._completion_activity()
        hybrid._cancel_completion_timer()
        assert hybrid.completion_controller.snapshot().turn_id != before

    asyncio.run(scenario())
    assert hybrid._turn_trigger_chosen == {}


def test_refused_hybrid_start_content_is_forgotten():
    from twicc.agent.exceptions import SendDeliveryError

    hybrid = _hybrid()
    hybrid._refuse_command_with_content = lambda content: (_ for _ in ()).throw(SendDeliveryError("refused"))
    content = SimpleNamespace(user_text="", manifest=SimpleNamespace(entries=("file",)))
    with pytest.raises(SendDeliveryError):
        asyncio.run(hybrid.start("", AsyncMock(), content=content, completion_token="h-start"))
    assert pending(hybrid) == []


def test_failed_hybrid_first_paste_is_forgotten(monkeypatch):
    from twicc.providers.claude_code.agent.hybrid import agent as hybrid_module

    hybrid = _hybrid()
    hybrid._materialize_attachments = AsyncMock(side_effect=RuntimeError("disk full"))
    hybrid._transition_to_dead = AsyncMock()
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "kill_session", lambda session_id: None)
    hybrid._completion_start_token = "h-first"
    hybrid._turn_trigger_note_delivery("h-first", "<twicc-cron-restart>restore")
    asyncio.run(hybrid._first_paste("<twicc-cron-restart>restore", None, None))
    assert pending(hybrid) == []


def test_landed_hybrid_first_paste_stays_pending(monkeypatch):
    from twicc.providers.claude_code.agent.hybrid import agent as hybrid_module

    hybrid = _hybrid()
    hybrid._wait_until_composer_ready = AsyncMock(return_value=True)
    hybrid._notify_delivered = AsyncMock(side_effect=RuntimeError("callback failed"))
    hybrid._transition_to_dead = AsyncMock()
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "paste_text", lambda session_id, text: None)
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "kill_session", lambda session_id: None)
    hybrid._completion_start_token = "h-first"
    hybrid._turn_trigger_note_delivery("h-first", "<twicc-cron-restart>restore")
    asyncio.run(hybrid._first_paste("<twicc-cron-restart>restore", None, None))
    assert [cause.key for cause in pending(hybrid)] == ["h-first"]


@run_async
async def test_ephemeral_agent_records_no_task_owner():
    agent = make_agent()
    agent.ephemeral = True
    await feed(agent,
               tool_use("toolu_b", "Bash", command="sleep 9", run_in_background=True),
               system("task_started", task_id="b1", task_type="local_bash", tool_use_id="toolu_b",
                      is_backgrounded=True),
               system("task_notification", task_id="b1", status="completed", summary="done"))
    assert agent._turn_triggers.is_empty
