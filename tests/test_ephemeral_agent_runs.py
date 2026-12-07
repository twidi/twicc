"""Ephemeral runs created by an agent: kept result, no frames, ``ephemeral:wait``, stop.

An agent-created run (CLI or MCP ``create-session --ephemeral``) keeps its
result in memory for a limited time, sends no process frame to the
interface, and answers ``process:stop`` by its id.
Design: docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.4.
"""

from __future__ import annotations

import asyncio
import logging
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import orjson
import pytest

from tests.test_ephemeral_lifecycle import Agent, Manager
from twicc import asgi
from twicc.agent import ephemeral as ephemeral_runs
from twicc.agent import ephemeral_results
from twicc.agent.states import AgentInfo, AgentState
from twicc.core.enums import Provider
from twicc.core.services import temporary_folder_cleanup, temporary_folders
from twicc.core.services.ephemeral_wait import wait_ephemeral_results_from_payload
from twicc.drop_requests_watcher import DropRequestsWatcher, execute_drop_payload
from twicc.pending_session_attributes import set_pending_session_attributes
from twicc.projectless import projectless_root
from twicc.providers.helpers import AgentSettings


class CreatedManager(Manager):
    """The fake manager of the lifecycle tests, with the ``agent_created`` flag and a chosen canonical id."""

    canonical = "canonical"

    async def _create_agent(self, session_id, project_id, cwd, *, settings, **kwargs):
        return Agent(
            self.canonical, project_id, cwd, settings,
            ephemeral=kwargs.get("ephemeral", False), agent_created=kwargs.get("agent_created", False),
        )


def make_manager(*, canonical="canonical", broadcast=None):
    manager = CreatedManager()
    manager.canonical = canonical
    manager._ensure_timeout_monitor_running = Mock()
    if broadcast is None:
        manager._broadcast_info = AsyncMock()
    else:
        manager.set_broadcast_callback(broadcast)
    return manager


async def start_run(manager, *, agent_created=True, cwd="/tmp", provider="claude_code"):
    """Start an ephemeral run for the draft ``draft``, as the creation service does."""
    set_pending_session_attributes("draft", ephemeral=True)
    if agent_created:
        ephemeral_results.begin("draft", provider=provider, project_id="p")
    sid = await manager._start_agent(
        "draft", "p", cwd, "prompt", False, settings=AgentSettings(), ephemeral=True, agent_created=agent_created,
    )
    if agent_created:
        ephemeral_results.bind("draft", sid)
    return manager._agents[sid]


def run(coro_fn):
    ephemeral_runs.clear()
    try:
        return asyncio.run(coro_fn())
    finally:
        ephemeral_runs.clear()


def frames_of(layer):
    return [call.args[1]["data"] for call in layer.group_send.call_args_list]


async def end_user_turn(manager, agent, text):
    agent.ephemeral_final_text = text
    agent._set_state(AgentState.USER_TURN)
    await manager._on_state_change(agent)
    await asyncio.sleep(0)
    await asyncio.gather(*manager._ephemeral_cleanup_tasks)


# --- results of a run ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "end,outcome,text,error",
    [
        ("done_text", "replied", "answer", None),
        ("done_empty", "ended", "", None),
        ("stopped", "ended", "", None),
        ("error", "provider_error", "", "provider exploded"),
        ("timeout", "provider_error", "", "timeout_assistant_turn"),
    ],
)
def test_agent_created_run_records_a_result(end, outcome, text, error):
    async def scenario():
        manager = make_manager()
        with patch("channels.layers.get_channel_layer", return_value=Mock(group_send=AsyncMock())):
            agent = await start_run(manager)
            assert ephemeral_results.state("draft") == "live"
            if end == "done_text":
                await end_user_turn(manager, agent, "answer")
            elif end == "done_empty":
                await end_user_turn(manager, agent, "")
            elif end == "stopped":
                await manager.kill_agent(agent.session_id, reason="manual")
            elif end == "error":
                agent.error = "provider exploded"
                await manager.kill_agent(agent.session_id, reason="crash")
            else:
                await manager.kill_agent(agent.session_id, reason="timeout_assistant_turn")
        assert agent.state == AgentState.DEAD
        assert not manager._agents

    run(scenario)

    expected = ephemeral_results.EphemeralResult(outcome, text, error)
    assert ephemeral_results.state("draft") == "ended"
    assert ephemeral_results.result("draft") == expected
    assert ephemeral_results.result("canonical") == expected


def test_record_keeps_the_first_value():
    ephemeral_results.begin("d", provider="codex", project_id="p")
    ephemeral_results.record("d", "done", "first", None)
    ephemeral_results.record("d", "error", "", "late")

    assert ephemeral_results.result("d") == ephemeral_results.EphemeralResult("replied", "first", None)


def test_record_without_begin_is_ignored():
    ephemeral_results.record("never-begun", "done", "text", None)

    assert ephemeral_results.state("never-begun") is None
    assert ephemeral_results.result("never-begun") is None
    assert ephemeral_results.run_info("never-begun") is None


def test_dead_records_even_when_the_lifecycle_is_not_current():
    async def scenario():
        manager = make_manager()
        manager._completion_lifecycle_is_current = lambda *args: False
        ephemeral_results.begin("draft", provider="claude_code", project_id="p")
        agent = Agent("draft", "p", "/tmp", AgentSettings(), ephemeral=True, agent_created=True)
        agent.state = AgentState.DEAD
        agent.kill_reason = "manual"
        await manager._on_state_change(agent)

    run(scenario)

    assert ephemeral_results.state("draft") == "ended"
    assert ephemeral_results.result("draft").outcome == "ended"


def test_shutdown_forgets_the_result():
    async def scenario():
        manager = make_manager()
        with patch("channels.layers.get_channel_layer", return_value=Mock(group_send=AsyncMock())):
            agent = await start_run(manager)
            await manager.kill_agent(agent.session_id, reason="shutdown")
        assert agent.state == AgentState.DEAD

    run(scenario)

    assert ephemeral_results.state("draft") is None
    assert ephemeral_results.state("canonical") is None


def test_shutdown_forgets_live_results_of_the_provider():
    ephemeral_results.begin("claude-live", provider="claude_code", project_id="p")
    ephemeral_results.begin("claude-ended", provider="claude_code", project_id="p")
    ephemeral_results.record("claude-ended", "done", "text", None)
    ephemeral_results.begin("codex-live", provider="codex", project_id="p")

    run(lambda: make_manager().shutdown(timeout=1))

    assert ephemeral_results.state("claude-live") is None
    assert ephemeral_results.state("claude-ended") == "ended"
    assert ephemeral_results.state("codex-live") == "live"


def test_results_expire_after_one_hour(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(ephemeral_results, "_clock", lambda: now[0])
    ephemeral_results.begin("d", provider="codex", project_id="p")
    ephemeral_results.bind("d", "thread")
    ephemeral_results.record("d", "done", "text", None)

    now[0] += ephemeral_results.RESULT_TTL_SECONDS - 1
    assert ephemeral_results.state("thread") == "ended"
    now[0] += 1 + 1e-6
    assert ephemeral_results.state("d") is None
    assert ephemeral_results.state("thread") is None
    assert ephemeral_results.result("d") is None


def test_live_runs_never_expire(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(ephemeral_results, "_clock", lambda: now[0])
    ephemeral_results.begin("live", provider="codex", project_id="p")

    now[0] += 10 * ephemeral_results.RESULT_TTL_SECONDS
    assert ephemeral_results.state("live") == "live"


def test_result_limit_drops_the_oldest():
    ephemeral_results.begin("live", provider="codex", project_id="p")
    for index in range(ephemeral_results.RESULT_LIMIT + 1):
        ephemeral_results.begin(f"run-{index}", provider="codex", project_id="p")
        ephemeral_results.record(f"run-{index}", "done", "text", None)

    assert ephemeral_results.result("run-0") is None
    assert ephemeral_results.state("run-0") is None
    assert ephemeral_results.state("run-1") == "ended"
    assert ephemeral_results.state(f"run-{ephemeral_results.RESULT_LIMIT}") == "ended"
    # A live run never counts toward the limit and is never dropped.
    assert ephemeral_results.state("live") == "live"


def test_codex_canonical_and_draft_ids_share_one_result():
    ephemeral_results.begin("draft", provider="codex", project_id="project")
    ephemeral_results.bind("draft", "thread")
    assert ephemeral_results.state("thread") == "live"
    assert ephemeral_results.run_info("thread") == ("codex", "project")
    ephemeral_results.record("draft", "error", "", "boom")

    expected = ephemeral_results.EphemeralResult("provider_error", "", "boom")
    assert ephemeral_results.result("draft") == expected
    assert ephemeral_results.result("thread") == expected
    assert ephemeral_results.run_info("draft") == ("codex", "project")


def test_record_before_bind():
    """A Codex run can end, and record, before ``create_session`` returns the canonical id."""
    ephemeral_results.begin("draft", provider="codex", project_id="p")
    ephemeral_results.record("draft", "done", "early", None)
    ephemeral_results.bind("draft", "thread")

    assert ephemeral_results.result("thread") == ephemeral_results.EphemeralResult("replied", "early", None)


def test_forget_removes_every_id():
    ephemeral_results.begin("draft", provider="codex", project_id="p")
    ephemeral_results.bind("draft", "thread")
    ephemeral_results.forget("draft")

    assert ephemeral_results.state("draft") is None
    assert ephemeral_results.state("thread") is None


def test_codex_shaped_agent_uses_both_ids(fresh_data_dir, monkeypatch):
    folder = os.path.join(projectless_root(), "tmp001")
    os.makedirs(folder)
    assert temporary_folders.list_folder(folder, run_id="draft")
    scheduled = Mock()
    monkeypatch.setattr(temporary_folder_cleanup, "schedule_run_ended", scheduled)
    manager = make_manager(canonical="thread")
    registry = SimpleNamespace(
        kill_agent=AsyncMock(side_effect=manager.kill_agent),
        hard_kill_agent=AsyncMock(side_effect=manager.hard_kill_agent),
    )
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry", lambda: registry)

    async def scenario():
        with patch("channels.layers.get_channel_layer", return_value=Mock(group_send=AsyncMock())):
            agent = await start_run(manager, cwd=folder, provider="codex")
            assert (agent.session_id, agent.ephemeral_draft_id) == ("thread", "draft")
            status = await execute_drop_payload({"session_id": "thread"}, "process:stop")
            assert agent.state == AgentState.DEAD
        waited = await wait_ephemeral_results_from_payload(
            {"session_ids": ["thread"], "max_wait": 0, "want_text": True},
        )
        return status, waited

    status, waited = run(scenario)

    assert status["status"] == "stopped"
    assert (status["session_id"], status["provider"], status["project_id"]) == ("thread", "codex", "p")
    registry.kill_agent.assert_awaited_once_with("thread", reason="manual")
    scheduled.assert_called_once_with("draft", shutdown=False)
    assert waited.success
    assert waited.status_extra == {"results": {"thread": {"state": "ended", "outcome": "ended", "text": ""}}}


# --- frames -------------------------------------------------------------------------------


def broadcast_scenario(*, agent_created):
    layer = Mock(group_send=AsyncMock())

    async def scenario():
        manager = make_manager(broadcast=asgi.broadcast_process_state)
        with (
            patch("channels.layers.get_channel_layer", return_value=layer),
            patch("twicc.asgi.get_channel_layer", return_value=layer),
            patch("twicc.asgi.get_agent_manager_registry", return_value=SimpleNamespace(get=lambda provider: manager)),
        ):
            agent = await start_run(manager, agent_created=agent_created)
            hidden = await agent._is_session_hidden()
            await end_user_turn(manager, agent, "answer")
        return hidden

    hidden = run(scenario)
    return frames_of(layer), hidden


def test_agent_created_run_broadcasts_nothing():
    frames, hidden = broadcast_scenario(agent_created=True)

    assert hidden is True
    types = {frame["type"] for frame in frames}
    assert not types & {"process_state", "ephemeral_result", "session_bound", "ephemeral_admission_failed"}
    assert ephemeral_results.result("draft").outcome == "replied"


def test_ui_ephemeral_run_still_broadcasts():
    frames, hidden = broadcast_scenario(agent_created=False)

    assert hidden is False
    types = [frame["type"] for frame in frames]
    assert types.count("ephemeral_result") == 1
    assert "process_state" in types
    assert ephemeral_results.state("draft") is None


def test_agent_created_admission_is_never_shown():
    async def scenario():
        layer = Mock(group_send=AsyncMock())
        with patch("channels.layers.get_channel_layer", return_value=layer):
            admission = ephemeral_runs.reserve("agent-draft", "codex", "p", agent_created=True)
            ui = ephemeral_runs.reserve("ui-draft", "codex", "p")
            assert admission.agent_created and not ui.agent_created
            assert ephemeral_runs.pending_snapshot() == [
                {"draft_session_id": "ui-draft", "provider": "codex", "project_id": "p"},
            ]
            await ephemeral_runs.finish(admission, failed=True)
            await ephemeral_runs.finish(ui, failed=True)
        return frames_of(layer)

    frames = run(scenario)

    assert [frame["draft_session_id"] for frame in frames if frame["type"] == "ephemeral_admission_failed"] == [
        "ui-draft",
    ]


@pytest.mark.django_db(transaction=True)
def test_active_processes_snapshot_skips_agent_created_runs():
    from channels.testing import WebsocketCommunicator

    from twicc.asgi import WSConsumer

    async def scenario():
        ui = AgentInfo("ui", "p", Provider.CODEX, AgentState.ASSISTANT_TURN, None, 1, 1, 1,
                       extra={"ephemeral": True, "ephemeral_draft_id": "ui"})
        created = ui._replace(session_id="created", extra={
            "ephemeral": True, "ephemeral_draft_id": "created", "agent_created": True,
        })
        registry = SimpleNamespace(get_active_agents=lambda: [ui, created],
                                   active_session_ids=lambda: frozenset({"ui", "created"}),
                                   set_broadcast_callback=Mock())
        seen = []

        async def display(records):
            seen.extend(record["session_id"] for record in records)
            return {}

        comm = WebsocketCommunicator(WSConsumer.as_asgi(), "/ws/?subscribe=active_processes")
        comm.scope["client"] = ("127.0.0.1", 43210)
        with (
            patch("twicc.asgi.get_agent_manager_registry", return_value=registry),
            patch("twicc.asgi.get_bulk_session_and_project_display", side_effect=display),
        ):
            connected, _ = await comm.connect()
            assert connected
            frame = await comm.receive_json_from()
            await comm.disconnect()
        return frame, seen

    frame, seen = run(scenario)

    assert [process["session_id"] for process in frame["processes"]] == ["ui"]
    assert seen == ["ui"]


# --- ephemeral:wait -----------------------------------------------------------------------


def test_wait_returns_when_the_result_arrives():
    async def scenario():
        ephemeral_results.begin("d", provider="codex", project_id="p")
        ephemeral_results.begin("other", provider="codex", project_id="p")
        task = asyncio.create_task(ephemeral_results.wait(["d", "other"], 5.0))
        await asyncio.sleep(0.05)
        assert not task.done()
        ephemeral_results.record("d", "stopped", "", None)
        first = await asyncio.wait_for(task, 1.0)
        at_once = await asyncio.wait_for(ephemeral_results.wait(["other"], 0), 0.1)
        return first, at_once

    first, at_once = run(scenario)

    assert first == {"d": "ended", "other": "live"}
    assert at_once == {"other": "live"}


def test_wait_returns_at_once_for_an_unknown_id():
    async def scenario():
        ephemeral_results.begin("d", provider="codex", project_id="p")
        return await asyncio.wait_for(ephemeral_results.wait(["d", "unknown"], 5.0), 0.5)

    assert run(scenario) == {"d": "live", "unknown": None}


def test_wait_ends_on_its_delay():
    async def scenario():
        ephemeral_results.begin("d", provider="codex", project_id="p")
        loop = asyncio.get_running_loop()
        started = loop.time()
        result = await ephemeral_results.wait(["d"], 0.1)
        return result, loop.time() - started

    result, elapsed = run(scenario)

    assert result == {"d": "live"}
    assert 0.09 <= elapsed < 1.0


def test_ephemeral_wait_drop_kind():
    ephemeral_results.begin("live", provider="codex", project_id="p")
    ephemeral_results.begin("replied", provider="codex", project_id="p")
    ephemeral_results.record("replied", "done", "the answer", None)
    ephemeral_results.begin("failed", provider="claude_code", project_id="p")
    ephemeral_results.record("failed", "error", "", "boom")
    ids = ["live", "replied", "failed", "unknown"]

    without_text = asyncio.run(execute_drop_payload(
        {"session_ids": ids, "max_wait": 0, "want_text": False}, "ephemeral:wait",
    ))
    with_text = asyncio.run(execute_drop_payload(
        {"session_ids": ids, "max_wait": 0.0, "want_text": True}, "ephemeral:wait",
    ))

    assert without_text["status"] == "fetched"
    assert "fetched_at" in without_text
    assert without_text["results"] == {
        "live": {"state": "live"},
        "replied": {"state": "ended", "outcome": "replied"},
        "failed": {"state": "ended", "outcome": "provider_error", "error": "boom"},
        "unknown": {"state": "unknown"},
    }
    assert with_text["results"]["replied"] == {"state": "ended", "outcome": "replied", "text": "the answer"}
    assert with_text["results"]["failed"] == {"state": "ended", "outcome": "provider_error", "text": "", "error": "boom"}


def test_ephemeral_wait_clamps_its_delay(monkeypatch):
    seen = []

    async def wait(session_ids, max_wait):
        seen.append(max_wait)
        return {session_id: None for session_id in session_ids}

    monkeypatch.setattr(ephemeral_results, "wait", wait)
    for value in (-3, 60, 1.5):
        asyncio.run(wait_ephemeral_results_from_payload({"session_ids": ["x"], "max_wait": value, "want_text": False}))

    assert seen == [0.0, 5.0, 1.5]


@pytest.mark.parametrize("field", ["session_ids", "max_wait", "want_text"])
def test_ephemeral_wait_rejects_a_malformed_payload(field):
    good = {"session_ids": ["x"], "max_wait": 0, "want_text": False}
    bad_values = {
        "session_ids": [[], "x", [1], ["x"] * 101, None],
        "max_wait": ["1", True, None, float("nan")],
        "want_text": ["yes", 1, None],
    }[field]

    for value in bad_values:
        status = asyncio.run(execute_drop_payload({**good, field: value}, "ephemeral:wait"))
        assert status["status"] == "rejected", value
        assert [(error["field"], error["code"]) for error in status["errors"]] == [(field, "invalid_payload")]
        assert status["errors"][0]["message"]


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def test_ephemeral_wait_logs_at_debug(fresh_data_dir, monkeypatch):
    # A handler on the module logger itself: the twicc loggers do not propagate once
    # the logging config is applied, and that config can disable existing loggers.
    logger = logging.getLogger("twicc.drop_requests_watcher")
    monkeypatch.setattr(logger, "disabled", False)
    handler = _Records()
    previous_level = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    watcher = DropRequestsWatcher()
    watcher.directory.mkdir(parents=True, exist_ok=True)

    def drop(name, payload):
        path = watcher.directory / f"{name}.json"
        path.write_bytes(orjson.dumps({"payload": payload}))
        return path

    def watcher_lines(level):
        return [record for record in handler.records
                if "[DropRequestsWatcher]" in record.getMessage() and record.levelno >= level]

    try:
        ok = drop("ok", {"kind": "ephemeral:wait", "session_ids": ["x"], "max_wait": 0, "want_text": False})
        asyncio.run(watcher._process_file(ok))
        assert orjson.loads((watcher.directory / "ok.status.json").read_bytes())["status"] == "fetched"
        assert not watcher_lines(logging.INFO)

        monkeypatch.setattr(
            "twicc.core.services.ephemeral_wait.wait_ephemeral_results_from_payload",
            AsyncMock(side_effect=RuntimeError("broken")),
        )
        failed = drop("failed", {"kind": "ephemeral:wait", "session_ids": ["x"], "max_wait": 0, "want_text": False})
        asyncio.run(watcher._process_file(failed))
        warnings = [record for record in watcher_lines(logging.WARNING)
                    if "[DropRequestsWatcher] failed" in record.getMessage()]
        assert len(warnings) == 1

        other = drop("other", {"kind": "process:stop"})
        asyncio.run(watcher._process_file(other))
        assert [record.levelno for record in watcher_lines(logging.INFO)
                if "received other" in record.getMessage()] == [logging.INFO]
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)


# --- process:stop -------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("case", ["live", "ended", "unknown", "ui_created"])
def test_process_stop_on_an_agent_created_id(monkeypatch, case):
    registry = SimpleNamespace(kill_agent=AsyncMock(return_value=True), hard_kill_agent=AsyncMock(return_value=True))
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry", lambda: registry)
    if case in ("live", "ended"):
        ephemeral_results.begin("run", provider="codex", project_id="project")
        if case == "ended":
            ephemeral_results.record("run", "done", "text", None)
    elif case == "ui_created":
        ephemeral_runs.reserve("run", "codex", "project")

    status = run(lambda: execute_drop_payload({"session_id": "run"}, "process:stop"))

    if case in ("live", "ended"):
        assert status["status"] == "stopped"
        assert (status["session_id"], status["provider"], status["project_id"]) == ("run", "codex", "project")
    else:
        assert status["status"] == "rejected"
        assert status["errors"][0]["code"] == "session_not_found"
    if case == "live":
        registry.kill_agent.assert_awaited_once_with("run", reason="manual")
    else:
        registry.kill_agent.assert_not_awaited()


def test_process_stop_force_on_a_live_agent_created_id(monkeypatch):
    registry = SimpleNamespace(kill_agent=AsyncMock(return_value=True), hard_kill_agent=AsyncMock(return_value=True))
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry", lambda: registry)
    ephemeral_results.begin("run", provider="codex", project_id="project")

    status = run(lambda: execute_drop_payload({"session_id": "run", "force": True}, "process:stop"))

    assert status["status"] == "stopped"
    registry.hard_kill_agent.assert_awaited_once_with("run")
    registry.kill_agent.assert_not_awaited()


def test_process_stop_by_the_draft_id_reaches_the_canonical_agent(monkeypatch):
    """A Codex run lives under its canonical id: a stop by its draft id still reaches it."""
    killed = {"thread"}
    registry = SimpleNamespace(
        kill_agent=AsyncMock(side_effect=lambda session_id, reason: session_id in killed),
        hard_kill_agent=AsyncMock(),
    )
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry", lambda: registry)
    ephemeral_results.begin("draft", provider="codex", project_id="project")
    ephemeral_results.bind("draft", "thread")

    status = run(lambda: execute_drop_payload({"session_id": "draft"}, "process:stop"))

    assert status["status"] == "stopped"
    assert [call.args[0] for call in registry.kill_agent.await_args_list] == ["draft", "thread"]


# --- review round 1 -------------------------------------------------------------------------


def test_provider_error_always_has_a_message():
    ephemeral_results.begin("d", provider="codex", project_id="p")
    ephemeral_results.record("d", "error", "", None)

    assert ephemeral_results.result("d") == ephemeral_results.EphemeralResult(
        "provider_error", "", ephemeral_results.UNKNOWN_ERROR_MESSAGE,
    )
    assert ephemeral_results.UNKNOWN_ERROR_MESSAGE


def test_agent_error_without_text_or_reason_gets_the_fallback_message():
    async def scenario():
        manager = make_manager()
        ephemeral_results.begin("draft", provider="claude_code", project_id="p")
        agent = Agent("draft", "p", "/tmp", AgentSettings(), ephemeral=True, agent_created=True)
        agent.state = AgentState.DEAD
        await manager._on_state_change(agent)

    run(scenario)

    assert ephemeral_results.result("draft").error == ephemeral_results.UNKNOWN_ERROR_MESSAGE


def test_process_stop_warns_when_a_live_run_has_no_agent(monkeypatch):
    logger = logging.getLogger("twicc.core.services.process_kill")
    monkeypatch.setattr(logger, "disabled", False)
    handler = _Records()
    previous_level = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    registry = SimpleNamespace(kill_agent=AsyncMock(return_value=False), hard_kill_agent=AsyncMock(return_value=False))
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry", lambda: registry)
    ephemeral_results.begin("run", provider="codex", project_id="project")
    try:
        status = run(lambda: execute_drop_payload({"session_id": "run"}, "process:stop"))
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous_level)

    assert status["status"] == "stopped"
    assert [record.levelno for record in handler.records] == [logging.WARNING]


@pytest.mark.parametrize("flag,key", [("--hidden", "backend.hidden.permission_mode"),
                                      ("--ephemeral", "backend.ephemeral.permission_mode")])
def test_hidden_rule_messages_follow_the_flag(flag, key):
    from twicc.cli._drop_request.validation import validate_hidden_constraints

    errors = validate_hidden_constraints("claude_code", AgentSettings(permission_mode="default"), hidden=True, flag=flag)

    assert [(error.code, error.message.ui_message["key"]) for error in errors] == [
        ("hidden_requires_non_interactive", key),
    ]
    assert errors[0].message.startswith(f"{flag} requires")


def test_hidden_rule_refuses_an_unknown_flag():
    from twicc.cli._drop_request.validation import validate_hidden_constraints

    with pytest.raises(ValueError, match="--other"):
        validate_hidden_constraints("claude_code", AgentSettings(), hidden=True, flag="--other")


# --- final review fixes -------------------------------------------------------------------


def test_hot_disable_ends_the_temporary_folder_of_an_agent_that_did_not_die(fresh_data_dir):
    """A DEAD callback that never comes: the folder entry is ended, no decision starts (a shutdown)."""
    folder = os.path.join(projectless_root(), "tmp002")
    os.makedirs(folder)
    assert temporary_folders.list_folder(folder, run_id="draft")

    class StuckAgent(Agent):
        async def interrupt_or_kill(self, reason="manual"):
            self.kill_reason = reason  # never reaches DEAD

    async def scenario():
        manager = make_manager()
        agent = StuckAgent("draft", "p", folder, AgentSettings(), ephemeral=True)
        manager._agents[agent.session_id] = agent
        await manager.shutdown(timeout=0.05)
        assert not manager._agents
        assert agent.state != AgentState.DEAD
        assert not temporary_folder_cleanup._tasks

    run(scenario)

    (entry,) = temporary_folders.entries()
    assert (entry.path, entry.live) == (folder, False)
    assert os.path.isdir(folder)


@pytest.mark.django_db(transaction=True)
def test_process_stop_at_the_expiry_instant(monkeypatch):
    """The result expires between two reads of the stop: no ``TypeError``, the run reads as ended."""
    registry = SimpleNamespace(kill_agent=AsyncMock(return_value=True), hard_kill_agent=AsyncMock(return_value=True))
    monkeypatch.setattr("twicc.agent.registry.get_agent_manager_registry", lambda: registry)
    ttl = ephemeral_results.RESULT_TTL_SECONDS
    # The end, then one value per expiry check: kept at the first read, expired from the second on.
    moments = [0.0, ttl - 1, ttl + 1]
    monkeypatch.setattr(ephemeral_results, "_clock", lambda: moments.pop(0) if len(moments) > 1 else moments[0])
    ephemeral_results.begin("run", provider="codex", project_id="project")
    ephemeral_results.record("run", "done", "text", None)

    status = run(lambda: execute_drop_payload({"session_id": "run"}, "process:stop"))

    assert status["status"] == "stopped"
    assert (status["session_id"], status["provider"], status["project_id"]) == ("run", "codex", "project")
    registry.kill_agent.assert_not_awaited()
