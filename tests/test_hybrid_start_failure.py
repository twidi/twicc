"""A hybrid CLI that fails while starting: reported, and its first send rejected (retryable).

Before these rules, a CLI exiting during start left no error, and its first
send resolved as "uncertain" ("do not retry"), although it was never pasted.
"""

import asyncio

import pytest

from twicc.agent.exceptions import AGENT_START_FAILED, AgentStartError, SendDeliveryError
from twicc.agent.states import AgentState
from twicc.providers.claude_code.agent.hybrid import agent as hybrid_module
from twicc.providers.claude_code.agent.hybrid.agent import HybridClaudeAgent
from twicc.providers.helpers import AgentSettings

TOKEN = "start-token"
CODE_MODE_REFUSAL = (
    "This session was started in Code Mode (experimental), which is off, so it can't be resumed.\n"
    "To resume it, run:\n  CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude --resume x\n\n"
    "Pane is dead (status 1, Sat Nov 28 19:55:22 2026)\n"
)


def _starting_agent(tmp_path) -> HybridClaudeAgent:
    agent = HybridClaudeAgent("s-hybrid", "project", str(tmp_path), AgentSettings())
    agent.state = AgentState.STARTING
    agent._completion_start_token = TOKEN
    agent._completion_input_pending(TOKEN)
    return agent


def _receipt_failure(agent: HybridClaudeAgent) -> BaseException | None:
    receipt = agent._completion_input_receipts[TOKEN]
    assert receipt.done()
    return receipt.exception()


@pytest.mark.parametrize(("screen", "expected"), [
    (CODE_MODE_REFUSAL, "CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude --resume x"),
    ("error: unknown option '--frobnicate'\n", "error: unknown option '--frobnicate'"),
    ("", "the CLI exited without output"),
])
def test_exit_before_the_first_paste_is_a_retryable_start_failure(monkeypatch, tmp_path, screen, expected):
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "capture_pane", lambda session_id: screen)

    async def scenario():
        agent = _starting_agent(tmp_path)
        await agent._record_start_exit()
        return agent, _receipt_failure(agent)

    agent, failure = asyncio.run(scenario())
    assert isinstance(failure, AgentStartError) and failure.code == AGENT_START_FAILED
    assert agent.error_ui_message == failure.ui_message
    assert agent.error_ui_message["key"] == "backend.agent.startFailed.start_failed"
    diagnostic = agent.error_ui_message["params"]["diagnostic"]
    assert expected in diagnostic and "Pane is dead" not in diagnostic
    assert agent._completion_inputs[TOKEN].status == "rejected"


def test_exit_after_the_first_paste_changes_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "capture_pane", lambda session_id: "bye\n")

    async def scenario():
        agent = _starting_agent(tmp_path)
        agent._first_paste_landed = True
        await agent._record_start_exit()
        return agent

    agent = asyncio.run(scenario())
    assert agent.error_ui_message is None
    assert not agent._completion_input_receipts[TOKEN].done()


def test_liveness_reports_the_exit_and_the_receipt_survives_death(monkeypatch, tmp_path):
    """The DEAD transition no longer overwrites the rejection with "uncertain"."""
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "capture_pane", lambda session_id: "boom\n")
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "pane_status", lambda session_id: (None, True))
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "kill_session", lambda session_id: None)
    monkeypatch.setattr(HybridClaudeAgent, "LIVENESS_INTERVAL", 0)

    async def scenario():
        agent = _starting_agent(tmp_path)
        await agent._liveness_loop()
        return agent, _receipt_failure(agent)

    agent, failure = asyncio.run(scenario())
    assert agent.state == AgentState.DEAD
    assert isinstance(failure, AgentStartError)
    assert "boom" in failure.ui_message["params"]["diagnostic"]


def test_first_paste_failure_before_pasting_is_rejected_with_its_report(monkeypatch, tmp_path):
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "kill_session", lambda session_id: None)

    async def scenario():
        agent = _starting_agent(tmp_path)

        async def refuse(*args, **kwargs):
            raise SendDeliveryError("attachment gone", code="attachment_missing")

        agent._materialize_attachments = refuse
        await agent._first_paste("hello", None, None)
        return agent, _receipt_failure(agent)

    agent, failure = asyncio.run(scenario())
    assert agent.state == AgentState.DEAD
    assert isinstance(failure, SendDeliveryError) and failure.code == "attachment_missing"


def _receipt_result(agent: HybridClaudeAgent):
    receipt = agent._completion_input_receipts[TOKEN]
    assert receipt.done() and receipt.exception() is None
    return receipt.result()


def test_exit_while_the_paste_is_in_flight_is_uncertain(monkeypatch, tmp_path):
    """The CLI may have got the message (it died on submit): never offer a retry that duplicates it."""
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "capture_pane", lambda session_id: "crash\n")

    async def scenario():
        agent = _starting_agent(tmp_path)
        agent._first_paste_started = True
        await agent._record_start_exit()
        return agent, _receipt_result(agent)

    agent, result = asyncio.run(scenario())
    assert result is False
    assert agent._completion_inputs[TOKEN].status == "uncertain"
    assert agent.error_ui_message["key"] == "backend.agent.startFailed.start_failed"


def test_start_exit_is_recorded_as_a_start_failure(monkeypatch, tmp_path):
    from twicc.agent.states import AGENT_START_FAILED_KILL_REASON

    monkeypatch.setattr(hybrid_module.hybrid_tmux, "capture_pane", lambda session_id: "boom\n")

    async def scenario():
        agent = _starting_agent(tmp_path)
        agent.kill_reason = "cli-exit"
        await agent._record_start_exit()
        return agent

    assert asyncio.run(scenario()).kill_reason == AGENT_START_FAILED_KILL_REASON


def test_a_long_exit_screen_keeps_its_last_line(monkeypatch, tmp_path):
    screen = "\n".join(["x" * 200] * 5 + ["To resume it, run: claude --resume x"]) + "\n"
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "capture_pane", lambda session_id: screen)

    async def scenario():
        agent = _starting_agent(tmp_path)
        await agent._record_start_exit()
        return agent

    diagnostic = asyncio.run(scenario()).error_ui_message["params"]["diagnostic"]
    assert diagnostic.endswith("To resume it, run: claude --resume x")
    assert diagnostic.startswith("…") and len(diagnostic) <= 500


def _stub_kill(monkeypatch):
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "pane_status", lambda session_id: (None, True))
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "kill_session", lambda session_id: None)


def test_a_stop_before_the_paste_rejects_the_send(monkeypatch, tmp_path):
    """E.g. the 60 s start timeout behind an unanswered first-run dialog: the user can retry."""
    _stub_kill(monkeypatch)

    async def scenario():
        agent = _starting_agent(tmp_path)
        await agent.kill("timeout_starting")
        return agent, _receipt_failure(agent)

    agent, failure = asyncio.run(scenario())
    assert agent.state == AgentState.DEAD
    assert isinstance(failure, SendDeliveryError) and failure.code != "send_uncertain"
    assert failure.ui_message["key"] == "backend.claude.hybrid_stopped_before_delivery"


def test_a_stop_after_the_paste_started_stays_uncertain(monkeypatch, tmp_path):
    _stub_kill(monkeypatch)

    async def scenario():
        agent = _starting_agent(tmp_path)
        agent._first_paste_started = True
        await agent.kill("manual")
        return _receipt_result(agent)

    assert asyncio.run(scenario()) is False


def _pasting_agent(tmp_path, monkeypatch, paste):
    agent = _starting_agent(tmp_path)

    async def materialize(*args, **kwargs):
        return "hello"

    async def ready():
        return True

    agent._materialize_attachments = materialize
    agent._wait_until_composer_ready = ready
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "paste_text", paste)
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "kill_session", lambda session_id: None)
    return agent


def test_a_landed_first_paste_is_accepted(monkeypatch, tmp_path):
    async def scenario():
        agent = _pasting_agent(tmp_path, monkeypatch, lambda session_id, text: None)
        await agent._first_paste("hello", None, None)
        return agent

    agent = asyncio.run(scenario())
    assert agent._first_paste_started and agent._first_paste_landed
    assert agent._completion_inputs[TOKEN].status == "accepted"


def test_a_paste_that_fails_after_starting_is_uncertain(monkeypatch, tmp_path):
    """``paste_text`` pastes then presses Enter: a later tmux timeout may follow a delivered message."""
    import subprocess

    def paste(session_id, text):
        raise subprocess.TimeoutExpired("tmux send-keys", 5)

    async def scenario():
        agent = _pasting_agent(tmp_path, monkeypatch, paste)
        await agent._first_paste("hello", None, None)
        return agent, _receipt_result(agent)

    agent, result = asyncio.run(scenario())
    assert agent.state == AgentState.DEAD and result is False
    assert agent._completion_inputs[TOKEN].status == "uncertain"


def test_a_failed_paste_report_says_paste_not_start(monkeypatch, tmp_path):
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "kill_session", lambda session_id: None)

    async def scenario():
        agent = _starting_agent(tmp_path)

        async def broken(*args, **kwargs):
            raise OSError("disk full")

        agent._materialize_attachments = broken
        await agent._first_paste("hello", None, None)
        return agent, _receipt_failure(agent)

    agent, failure = asyncio.run(scenario())
    assert failure.ui_message == agent.error_ui_message
    assert failure.ui_message["key"] == "backend.claude.first_paste_failed"


# ---------------------------------------------------------------------------
# The trust clamp of an untrusted project must not read as a setting change
# ---------------------------------------------------------------------------


class _Agent:
    def __init__(self, mode, hybrid=True):
        self.is_hybrid = hybrid
        self.project_id = "p"
        self.cwd = "/p"
        self.agent_settings = AgentSettings(permission_mode=mode)


def _clamped(agent, mode):
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    return asyncio.run(ClaudeCodeAgentManager._hybrid_trust_clamped(agent, AgentSettings(permission_mode=mode)))


@pytest.fixture
def trust(monkeypatch):
    import twicc.core.services.trust as trust_module

    state = {"untrusted": True, "calls": 0}

    def untrusted(project_id, directory=None):
        state["calls"] += 1
        return state["untrusted"]

    monkeypatch.setattr(trust_module, "project_is_untrusted", untrusted)
    monkeypatch.setattr(trust_module, "clamp_permission_mode_for_untrusted", lambda provider, mode: "default")
    return state


def test_an_untrusted_hybrid_send_compares_the_clamped_mode(trust):
    assert _clamped(_Agent("default"), "bypassPermissions").permission_mode == "default"


def test_a_trusted_hybrid_send_keeps_the_requested_mode(trust):
    trust["untrusted"] = False
    assert _clamped(_Agent("default"), "bypassPermissions").permission_mode == "bypassPermissions"


def test_no_trust_lookup_without_a_mode_difference_or_for_the_sdk(trust):
    assert _clamped(_Agent("bypassPermissions"), "bypassPermissions").permission_mode == "bypassPermissions"
    assert _clamped(_Agent("default", hybrid=False), "bypassPermissions").permission_mode == "bypassPermissions"
    assert trust["calls"] == 0


def test_a_failed_paste_keeps_the_report_its_error_carries(monkeypatch, tmp_path):
    monkeypatch.setattr(hybrid_module.hybrid_tmux, "kill_session", lambda session_id: None)
    own = {"key": "backend.claude.some_reason", "params": {}}

    class Carrying(Exception):
        ui_message = own

    async def scenario():
        agent = _starting_agent(tmp_path)

        async def broken(*args, **kwargs):
            raise Carrying("nope")

        agent._materialize_attachments = broken
        await agent._first_paste("hello", None, None)
        return _receipt_failure(agent)

    assert asyncio.run(scenario()).ui_message == own


@pytest.mark.django_db(transaction=True)
def test_deferred_settings_of_an_untrusted_hybrid_keep_the_clamped_mode(trust):
    """No restart, and the live apply stores the mode the CLI really runs (not the unclamped row value)."""
    from unittest.mock import AsyncMock

    from twicc.core.enums import Provider
    from twicc.core.models import Project, Session
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager
    from twicc.providers.helpers import get_provider_helpers

    project = Project.objects.create(id="untrusted-hybrid")
    session = Session.objects.create(
        id="hybrid-1", project=project, provider=Provider.CLAUDE_CODE, file_path="h.jsonl",
        permission_mode="bypassPermissions",
    )
    helpers = get_provider_helpers(Provider.CLAUDE_CODE)
    running = helpers.enforce_agent_settings_consistency(
        helpers.resolve_agent_settings(AgentSettings.from_session(session)),
    )._replace(permission_mode="default")
    # An idle setting (the model) changes too: the live apply runs.
    Session.objects.filter(id=session.id).update(
        selected_model="sonnet" if running.selected_model != "sonnet" else "opus",
    )

    class FakeHybrid:
        is_hybrid = True
        session_id = "hybrid-1"
        project_id = "untrusted-hybrid"
        cwd = "/untrusted-hybrid"
        state = AgentState.USER_TURN
        agent_settings = running
        apply_live_settings = AsyncMock()
        interrupt_or_kill = AsyncMock()

        def background_shell_count(self):
            return 0

    agent = FakeHybrid()
    manager = ClaudeCodeAgentManager.__new__(ClaudeCodeAgentManager)
    manager._pending_after_restart = {}
    asyncio.run(manager._apply_pending_settings(agent))
    agent.interrupt_or_kill.assert_not_awaited()
    (applied,), _ = agent.apply_live_settings.await_args
    assert applied.permission_mode == "default"


def test_an_error_after_the_paste_still_kills_the_cli(monkeypatch, tmp_path):
    killed = []

    async def scenario():
        agent = _pasting_agent(tmp_path, monkeypatch, lambda session_id, text: None)
        monkeypatch.setattr(hybrid_module.hybrid_tmux, "kill_session", lambda session_id: killed.append(session_id))

        async def broken_delivered():
            raise RuntimeError("delivery hook failed")

        agent._notify_delivered = broken_delivered
        await agent._first_paste("hello", None, None)
        return agent

    agent = asyncio.run(scenario())
    assert agent.state == AgentState.DEAD and killed
    assert agent._completion_inputs[TOKEN].status == "accepted"


@pytest.mark.parametrize("shells", [0, 1], ids=["idle", "background-shells"])
def test_a_send_to_an_untrusted_hybrid_applies_the_clamped_mode(trust, shells):
    """The USER_TURN send path: no restart, and both live-apply calls get the clamped mode.

    With background shells, a real startup change (thinking) takes the deferral
    branch, whose live apply must get the clamped mode too.
    """
    from unittest.mock import AsyncMock

    from tests.test_claude_attachment_delivery import FakeAgent, RecordingLock
    from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager

    events: list = []

    class Hybrid(FakeAgent):
        is_hybrid = True
        applied: list = []

        def background_shell_count(self) -> int:
            return shells

        async def apply_live_settings(self, settings) -> None:
            self.applied.append(settings)

    manager = ClaudeCodeAgentManager()
    manager._lock = RecordingLock(events)
    manager._check_ephemeral_readonly = lambda *args: None
    manager._check_session_writable = AsyncMock(return_value=("project-id", "/project"))
    running = AgentSettings(permission_mode="default", selected_model="sonnet")
    agent = manager._agents["session-id"] = Hybrid(events, settings=running)
    requested = running._replace(permission_mode="bypassPermissions", selected_model="opus")
    if shells:
        requested = requested._replace(thinking_enabled=not running.thinking_enabled)

    asyncio.run(manager.send_to_session("session-id", "project-id", "/project", "hi", requested))

    assert not any(isinstance(event, tuple) and event[0] == "kill" for event in events)
    assert [settings.permission_mode for settings in agent.applied] == ["default"]
    assert agent.applied[0].selected_model == "opus"
    assert agent.sent and agent.sent[0][0] == "hi"
