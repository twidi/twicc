# Codex `yolo` Approval Auto-Deny Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In Codex `yolo`, deny an unanswered `commandExecution` / `fileChange` approval after 120 s with `decline`, then tell the model why with a `developer`-role `thread/inject_items` message, so the agent keeps working.

**Architecture:** The provider-agnostic timer of the Claude feature (`BaseAgent._await_pending_request(…, auto_deny_response=…)`) already exists. `CodexAgent` adds the arming rule (the session's Codex mode, not the settings bundle), recognizes its own auto-deny by object identity, then labels the item and starts the inject as a separate task. The approval handler never waits for that task, because the SDK reader thread runs the handler. A small frontend change makes the countdown tooltip name `YOLO` for Codex.

**Tech Stack:** Python 3.13, asyncio, vendored `openai_codex` SDK, pytest; Vue 3 + vue-i18n; node:test.

**Spec:** [`docs/plans/2026-11-23-codex-yolo-approval-auto-deny-spec.md`](2026-11-23-codex-yolo-approval-auto-deny-spec.md). Read it before any task. Section numbers below (§) refer to it.

## Global Constraints

- Delay: `AUTO_DENY_DELAY_SECONDS = 120` and the text `AUTO_DENY_MESSAGE`, both imported from `src/twicc/agent/auto_deny.py`. Never copy them.
- Deny value: `{"decision": "decline"}`. Never `cancel`.
- Reason channel: `thread/inject_items`, one item `{"type": "message", "role": "developer", "content": [{"type": "input_text", "text": AUTO_DENY_MESSAGE}]}`. Never `turn/steer`.
- The inject never runs, and is never awaited, inside the approval wait (§2.5).
- Armed methods: `item/commandExecution/requestApproval`, `item/fileChange/requestApproval`. Nothing else (§3.2).
- No compute change, no compute version change (§5.5). No model change, no migration.
- Python: `orjson`, never stdlib `json`. Run Python as `uv run …`. Lint with `uvx ruff check .`.
- Every UI text through i18n, in the five catalogs `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json`.
- Commits: run a "Commit" step only when the owner has authorized commits for this execution. Stage files one by one (never `git add -A`, `.` or a directory), then check `git diff --cached --name-only`. Subject: `type(scope): lowercase summary`, a body, and the trailer `Co-Authored-By: Claude <exact model you run as> <noreply@anthropic.com>`.
- The checkout is shared. Never run `git stash`, `git checkout -- …`, `git restore`, `git reset --hard`, `git clean`.

## Review Focus

1. **Mid-turn switch from `auto` to `yolo`.** The request comes from a turn that runs the `auto` policy. It must wait for the human, although the bundle already says `yolo`. Test: Task 2, `test_bundle_change_without_new_turn_does_not_arm`.
2. **The user clicks Deny at the deadline.** The user's own `decline` must keep "User denied this action" and send no inject. Only TwiCC's own deny value (same object) triggers the follow-up. Test: Task 3, `test_user_decline_is_not_an_auto_deny`.
3. **A sub-agent request while the main turn is interrupted.** The sub-agent keeps working, so it must still get the inject. Test: Task 3, `test_sub_agent_request_gets_inject_despite_main_interrupt`.
4. **A request without `startedAtMs`.** The interrupt comparison falls back to the arrival time in TwiCC (`PendingRequest.created_at`). Tests: Task 3, `test_missing_started_at_falls_back_to_arrival_time` and `test_missing_started_at_with_older_interrupt_still_injects`.
5. **A kill during the wait.** The handler unwinds with `CancelledError`, then sends no label and no inject. Test: Task 3, `test_kill_during_wait_sends_nothing`.

---

## File Structure

| File | Responsibility in this plan |
| --- | --- |
| `src/twicc/providers/codex/sdk_wrappers.py` | `TwiccAsyncThread.inject_message`: one `thread/inject_items` call with a role and a target thread. |
| `src/twicc/providers/codex/agent/agent.py` | Session's Codex mode, arming rule, auto-deny follow-up (label + inject), soft-interrupt instant. |
| `frontend/src/components/message/PendingRequestForm.vue` | Provider-aware tooltip key. |
| `frontend/src/i18n/locales/*.json` | `session.pending.autoDenyHintCodex`, `backend.codex.actionAutoDenied`. |
| `SKILLS-AND-CLI.md`, `src/twicc/agent/plugin/twicc/skills/twicc-session/questions.md`, `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` | Docs name Codex `yolo`; plugin patch bump. |
| `tests/test_codex_sdk_wrappers.py` | Task 1 tests (existing file). |
| `tests/test_codex_auto_deny.py` | Tasks 2 and 3 tests (new file). |

---

### Step 0: Commit the spec and the plan

Before Task 1, ask the owner to commit `docs/plans/2026-11-23-codex-yolo-approval-auto-deny-spec.md` and this plan (owner rule: the plan is committed before its implementation). Wait for the answer.

---

### Task 1: `thread/inject_items` with a role and a target thread

**Files:**
- Modify: `src/twicc/providers/codex/sdk_wrappers.py` (`TwiccAsyncThread.inject_user_message`, around lines 278-307)
- Test: `tests/test_codex_sdk_wrappers.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `async def inject_message(self, text: str, *, role: Literal["user", "developer"] = "user", thread_id: str | None = None) -> None` on `TwiccAsyncThread`. `thread_id=None` means `self.id`. `inject_user_message(text)` keeps its signature and delegates to `inject_message(text)`. Errors propagate unchanged (the SDK raises `openai_codex.errors.JsonRpcError` subclasses).

- [ ] **Step 1: Write the failing tests** (reuse the file's `_mock_codex()`)

```python
def test_inject_message_sends_developer_role_to_target_thread() -> None:
    async def scenario() -> TwiccAsyncCodex:
        codex = _mock_codex()
        thread = TwiccAsyncThread(codex, "main-thread")
        await thread.inject_message("why", role="developer", thread_id="child-thread")
        return codex

    codex = asyncio.run(scenario())
    method, params = codex._client.request.await_args.args
    assert method == "thread/inject_items"
    assert params == {
        "threadId": "child-thread",
        "items": [{"type": "message", "role": "developer",
                   "content": [{"type": "input_text", "text": "why"}]}],
    }


def test_inject_user_message_keeps_user_role_on_own_thread() -> None:
    async def scenario() -> TwiccAsyncCodex:
        codex = _mock_codex()
        await TwiccAsyncThread(codex, "main-thread").inject_user_message("/plan")
        return codex

    codex = asyncio.run(scenario())
    _, params = codex._client.request.await_args.args
    assert params["threadId"] == "main-thread"
    assert params["items"][0]["role"] == "user"
    assert params["items"][0]["content"] == [{"type": "input_text", "text": "/plan"}]
```

- [ ] **Step 2: Run them, expect FAIL**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_sdk_wrappers.py -k inject -v`
Expected: `test_inject_message_sends_developer_role_to_target_thread` FAILS with `AttributeError: … has no attribute 'inject_message'`.

- [ ] **Step 3: Implement `inject_message`, and make `inject_user_message` delegate**

Move the body of `inject_user_message` into `inject_message`. Keep `response_model=_ThreadInjectItemsResponse`. Update the docstring: the `developer` role carries TwiCC's auto-deny reason (spec §4); `thread_id` targets a sub-agent thread.

- [ ] **Step 4: Run them, expect PASS**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_sdk_wrappers.py tests/test_codex_hardcoded_commands.py -v`
Expected: all PASS (the hard-coded command tests still mock `inject_user_message`).

- [ ] **Step 5: Commit**

```bash
git add src/twicc/providers/codex/sdk_wrappers.py tests/test_codex_sdk_wrappers.py
git diff --cached --name-only
git commit  # feat(codex): inject a message with a role and a target thread
```

---

### Task 2: Arming rule and `decline` value

**Files:**
- Modify: `src/twicc/providers/codex/agent/agent.py`: `CodexAgent` class attributes, `__init__` (around line 496), `_open_turn` (around lines 1493-1535), `_async_approval_handler` (around lines 4160-4210), `_should_auto_approve_work_dir` (around lines 4255-4270)
- Create: `tests/test_codex_auto_deny.py`

**Interfaces:**
- Consumes: `AUTO_DENY_DELAY_SECONDS` through `twicc.agent.base_agent` (tests patch `base_agent_module.AUTO_DENY_DELAY_SECONDS`, as `tests/test_auto_deny.py` does).
- Produces:
  - `CodexAgent._codex_policy_mode: str | None`: the session's Codex mode (§3.1). Class-level default `None`. Set in `__init__` from `settings.permission_mode`: the manager passes the trust-clamped settings that it also sent to `thread/start` / `thread/resume` (`manager.py` around lines 1094-1225). Set in `_open_turn` to `turn_mode` right after `turn_with_policy` returns, never before: a rejected `turn/start` leaves Codex on its previous policy, and `_deliver_after_rejected_steer` (`agent.py` around lines 1053-1075) then steers the turn that still runs it. No other writer. `apply_agent_settings` never touches it.
  - `async def _project_untrusted_now(self) -> bool`: the live `project_is_untrusted(self.project_id)` read through `sync_to_async`. `_should_auto_approve_work_dir` uses it instead of its inline read. Keep the `from twicc.core.services.trust import project_is_untrusted` import local to the method, as today: existing tests patch `trust.project_is_untrusted` (for example `tests/test_codex_thread_work_dirs.py`).
  - `async def _auto_deny_response_for(self, method: str) -> dict | None`: a **new** `{"decision": "decline"}` dict when `method in _AUTO_DENY_METHODS`, `self._codex_policy_mode == "yolo"` and `not await self._project_untrusted_now()`; else `None`. Check the method and the mode first, so the trust read runs only for a candidate.
  - Module constant `_AUTO_DENY_METHODS = frozenset({"item/commandExecution/requestApproval", "item/fileChange/requestApproval"})`.

- [ ] **Step 1: Write the test fixture and the failing tests** in `tests/test_codex_auto_deny.py`

The module docstring names the spec. The fixture:

```python
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from twicc.agent import base_agent as base_agent_module
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.helpers import AgentSettings

MAIN = "main-thread"
COMMAND = "item/commandExecution/requestApproval"
FILE = "item/fileChange/requestApproval"


def _params(method=COMMAND, *, thread_id=MAIN, item_id="exec-1", started_at_ms=None):
    params = {"threadId": thread_id, "turnId": "turn-1", "itemId": item_id}
    if started_at_ms is not None:
        params["startedAtMs"] = started_at_ms
    if method == COMMAND:
        params["command"] = "/bin/bash -lc 'rm -f /tmp/auto-deny-test/STOP'"
    return params


def _agent(monkeypatch, mode="yolo", *, untrusted=False, delay=0.2) -> CodexAgent:
    monkeypatch.setattr(base_agent_module, "AUTO_DENY_DELAY_SECONDS", delay)
    agent = CodexAgent(MAIN, "project", "/tmp", AgentSettings(permission_mode=mode),
                       AsyncMock(), SimpleNamespace(id=MAIN, inject_message=AsyncMock()), work_dirs=[])
    agent._notify_state_change = AsyncMock()
    monkeypatch.setattr(agent, "_project_untrusted_now", AsyncMock(return_value=untrusted))
    monkeypatch.setattr(agent, "_should_auto_approve_work_dir", AsyncMock(return_value=False))
    return agent


async def _ask(agent, method=COMMAND, params=None):
    """Start the approval handler and return it with its registered request."""
    task = asyncio.create_task(agent._async_approval_handler(method, params or _params(method)))
    for _ in range(50):
        if agent.pending_requests:
            break
        await asyncio.sleep(0)
    (pending,) = agent.pending_requests
    return task, pending
```

Tests (assertions are the contract):

```python
@pytest.mark.parametrize("method", [COMMAND, FILE])
def test_action_request_in_yolo_is_armed_and_declined(monkeypatch, method):
    agent = _agent(monkeypatch)

    async def run():
        task, pending = await _ask(agent, method)
        assert pending.auto_deny_at is not None
        assert await asyncio.wait_for(task, 5) == {"decision": "decline"}

    asyncio.run(run())


@pytest.mark.parametrize("mode,method,untrusted", [
    ("auto", COMMAND, False),
    ("read_only", FILE, False),
    ("autonomous", COMMAND, False),
    ("auto_review", COMMAND, False),
    ("yolo", "item/permissions/requestApproval", False),
    ("yolo", "item/tool/requestUserInput", False),
    ("yolo", COMMAND, True),
])
def test_everything_else_is_never_armed(monkeypatch, mode, method, untrusted):
    agent = _agent(monkeypatch, mode, untrusted=untrusted)

    async def run():
        task, pending = await _ask(agent, method, _params(method))
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, {"decision": "accept"})
        await task

    asyncio.run(run())


def test_mcp_form_elicitation_in_yolo_is_never_armed(monkeypatch):
    agent = _agent(monkeypatch)
    method = "mcpServer/elicitation/request"
    params = {"threadId": MAIN, "turnId": "turn-1", "itemId": "elicit-1", "mode": "form",
              "message": "Pick one", "requestedSchema": {"type": "object", "properties": {}}}

    async def run():
        task, pending = await _ask(agent, method, params)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, {"action": "cancel"})
        await task

    asyncio.run(run())


def test_bundle_change_without_new_turn_does_not_arm(monkeypatch):
    agent = _agent(monkeypatch, "auto")
    agent.agent_settings = agent.agent_settings._replace(permission_mode="yolo")

    async def run():
        task, pending = await _ask(agent)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, {"decision": "accept"})
        await task

    asyncio.run(run())


def test_open_turn_records_the_mode_sent_to_codex(monkeypatch):
    agent = _agent(monkeypatch, "auto")
    agent.agent_settings = agent.agent_settings._replace(permission_mode="yolo")
    agent._thread = SimpleNamespace(id=MAIN, inject_message=AsyncMock(),
                                    turn_with_policy=AsyncMock(return_value=SimpleNamespace(id="turn-2")))
    agent._admit_async_question_owner = AsyncMock()
    agent._link_async_question_turn = AsyncMock()
    agent._untrusted = False

    asyncio.run(agent._open_turn([]))

    assert agent._codex_policy_mode == "yolo"


def test_rejected_turn_start_keeps_the_previous_mode(monkeypatch):
    agent = _agent(monkeypatch, "auto")
    agent.agent_settings = agent.agent_settings._replace(permission_mode="yolo")
    agent._thread = SimpleNamespace(id=MAIN, inject_message=AsyncMock(),
                                    turn_with_policy=AsyncMock(side_effect=RuntimeError("rejected")))
    agent._admit_async_question_owner = AsyncMock()
    agent._untrusted = False

    with pytest.raises(RuntimeError):
        asyncio.run(agent._open_turn([]))

    assert agent._codex_policy_mode == "auto"
```

The two `_open_turn` tests need only the mocks shown. If `_open_turn` gains a dependency, copy its mock from `tests/test_codex_completion.py::make_agent`.

- [ ] **Step 2: Run them, expect FAIL**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_auto_deny.py -v`
Expected: every test errors in the fixture with `AttributeError: … has no attribute '_project_untrusted_now'` (`monkeypatch.setattr` refuses a missing attribute). After `_project_untrusted_now` exists, the armed tests fail on `auto_deny_at is None`.

- [ ] **Step 3: Implement the interfaces above, and wire the handler**

In `_async_approval_handler`, after the two existing short-circuits, compute `auto_deny_response = await self._auto_deny_response_for(method)` and pass it: `self._await_pending_request(request, auto_deny_response=auto_deny_response)`. Keep the `_record_decision_outcome(method, params, response)` call as it is. In this task, an auto-deny therefore records today's `User denied this action` label; Task 3 adds the follow-up. Update the class docstring line "``yolo`` keeps command approvals dormant" (top of `agent.py`): since Codex `0.168.0`, `yolo` asks before dangerous commands, and TwiCC auto-denies them (spec).

- [ ] **Step 4: Run them, expect PASS**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_auto_deny.py tests/test_codex_completion.py tests/test_codex_ws_responses.py tests/test_auto_deny.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/twicc/providers/codex/agent/agent.py tests/test_codex_auto_deny.py
git diff --cached --name-only
git commit  # feat(codex): auto-deny dangerous approvals in yolo after the shared delay
```

---

### Task 3: Auto-deny follow-up: label, inject, interrupt rule

**Files:**
- Modify: `src/twicc/providers/codex/agent/agent.py`: `__init__`, `soft_interrupt` (around lines 3046-3100), new `_handle_auto_deny` and `_send_auto_deny_reason`, the tail of `_async_approval_handler`
- Modify: `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json`: add `backend.codex.actionAutoDenied` next to `backend.codex.actionDenied`
- Test: `tests/test_codex_auto_deny.py`

**Interfaces:**
- Consumes: `TwiccAsyncThread.inject_message` (Task 1); `_auto_deny_response_for`, the fixture and `_ask` (Task 2); `AUTO_DENY_MESSAGE` from `twicc.agent.auto_deny`; `JsonRpcError` from `openai_codex.errors`.
- Produces:
  - `CodexAgent._soft_interrupt_requested_at_ms: float | None`. Class-level default `None`. Epoch milliseconds (`time.time() * 1000`) of the last soft interrupt that TwiCC **requested**.
  - `CodexAgent._auto_deny_inject_tasks: set[asyncio.Task]`. Set in `__init__`. Holds the running inject tasks, and each task removes itself when done.
  - `def _handle_auto_deny(self, params: dict | None, request: PendingRequest) -> None`. Sync. Never awaits.
  - `async def _send_auto_deny_reason(self, thread_id: str) -> None`.
  - Module constant `_V2_SUBAGENT_DIRECT_INPUT_ERROR = "direct app-server input is not allowed for multi-agent v2 sub-agents"`. The comment names `codex-rs/app-server/src/request_processors/thread_input.rs`.

**Rules for `_handle_auto_deny`** (spec §4 step 5, §5.3, §6):

| Condition | Label in `_user_terminated_tool_ids[itemId]` | Inject |
| --- | --- | --- |
| Main-thread request (`threadId == self._thread.id`), and `_soft_interrupt_requested_at_ms` is not `None` and `>= started_ms` | `setdefault`: keep an existing label, else write `ui_message_text("User interrupted the turn", "backend.codex.turnInterrupted")` | No |
| Any other case | `ui_message_text("TwiCC denied this action automatically: nobody answered in time", "backend.codex.actionAutoDenied")` | Yes, on `threadId`, when `threadId` is a non-empty string and `self._thread` is not `None` |

- `started_ms` is `params["startedAtMs"]` when it is an `int`. Otherwise it is `request.created_at * 1000`.
- No `itemId`: no label, and the inject rule still applies.
- The inject starts with `asyncio.get_running_loop().create_task(self._send_auto_deny_reason(thread_id))`. The task goes in `_auto_deny_inject_tasks`, with `add_done_callback(self._auto_deny_inject_tasks.discard)`.

**Rules for `_send_auto_deny_reason`** (spec §4.2):

- It awaits `self._thread.inject_message(AUTO_DENY_MESSAGE, role="developer", thread_id=thread_id)`.
- On `JsonRpcError` whose `.message` contains `_V2_SUBAGENT_DIRECT_INPUT_ERROR`: DEBUG log, nothing else.
- On any other `Exception`: WARNING log (session id, thread id, error), nothing else.
- On success: INFO log (session id, thread id).

**Change in `soft_interrupt`:**

- Right after the `turn_handle is None` early return, and before `_mark_inflight_tools_user_terminated`: save the old value, then set `_soft_interrupt_requested_at_ms = time.time() * 1000`.
- In the existing `except` branch (interrupt failed), restore the old value with the marks.
- The completion-candidate early return does not set it: no turn and no RPC are involved.

- [ ] **Step 1: Write the failing tests** (append to `tests/test_codex_auto_deny.py`)

```python
import time

from twicc.agent.auto_deny import AUTO_DENY_MESSAGE
from openai_codex.errors import InvalidRequestError


def _label_key(agent, item_id="exec-1"):
    return agent._user_terminated_tool_ids[item_id].ui_message["key"]


def _auto_deny(agent, params, method=COMMAND):
    """Run one request to its auto-deny, then let every inject task finish."""
    async def run():
        task, _ = await _ask(agent, method, params)
        assert await asyncio.wait_for(task, 5) == {"decision": "decline"}
        await asyncio.gather(*agent._auto_deny_inject_tasks)

    asyncio.run(run())


async def _never_returns(*args, **kwargs):
    await asyncio.Event().wait()


def test_auto_deny_labels_and_injects_on_request_thread(monkeypatch):
    agent = _agent(monkeypatch)
    _auto_deny(agent, _params(thread_id="child-thread"))
    agent._thread.inject_message.assert_awaited_once_with(
        AUTO_DENY_MESSAGE, role="developer", thread_id="child-thread")
    assert _label_key(agent) == "backend.codex.actionAutoDenied"


def test_handler_returns_without_waiting_for_inject(monkeypatch):
    agent = _agent(monkeypatch)
    agent._thread.inject_message = AsyncMock(side_effect=_never_returns)

    async def run():
        task, _ = await _ask(agent)
        assert await asyncio.wait_for(task, 5) == {"decision": "decline"}
        assert len(agent._auto_deny_inject_tasks) == 1
        for pending_task in agent._auto_deny_inject_tasks:
            pending_task.cancel()

    asyncio.run(run())


def test_user_decline_is_not_an_auto_deny(monkeypatch):
    agent = _agent(monkeypatch, delay=100)

    async def run():
        task, pending = await _ask(agent)
        agent.resolve_pending_request(pending.request_id, {"decision": "decline"})
        assert await task == {"decision": "decline"}

    asyncio.run(run())
    agent._thread.inject_message.assert_not_awaited()
    assert _label_key(agent) == "backend.codex.actionDenied"


def test_main_thread_interrupt_skips_inject_and_keeps_label(monkeypatch):
    agent = _agent(monkeypatch)
    agent._user_terminated_tool_ids["exec-1"] = "existing interrupt label"
    agent._soft_interrupt_requested_at_ms = 2_000
    _auto_deny(agent, _params(started_at_ms=1_000))
    agent._thread.inject_message.assert_not_awaited()
    assert agent._user_terminated_tool_ids["exec-1"] == "existing interrupt label"


def test_queued_request_created_before_interrupt_gets_interrupt_label(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = 2_000
    _auto_deny(agent, _params(started_at_ms=1_000))
    agent._thread.inject_message.assert_not_awaited()
    assert _label_key(agent) == "backend.codex.turnInterrupted"


def test_interrupt_before_request_creation_does_not_skip_inject(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = 1_000
    _auto_deny(agent, _params(started_at_ms=2_000))
    agent._thread.inject_message.assert_awaited_once()


def test_sub_agent_request_gets_inject_despite_main_interrupt(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = 2_000
    _auto_deny(agent, _params(thread_id="child-thread", started_at_ms=1_000))
    agent._thread.inject_message.assert_awaited_once()
    assert _label_key(agent) == "backend.codex.actionAutoDenied"


def test_missing_started_at_falls_back_to_arrival_time(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = float("inf")  # after any arrival
    _auto_deny(agent, _params())  # no startedAtMs
    agent._thread.inject_message.assert_not_awaited()


def test_missing_started_at_with_older_interrupt_still_injects(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = (time.time() - 60) * 1000  # before the arrival
    _auto_deny(agent, _params())  # no startedAtMs
    agent._thread.inject_message.assert_awaited_once()


def test_v2_sub_agent_refusal_is_not_a_warning(monkeypatch, caplog):
    agent = _agent(monkeypatch)
    agent._thread.inject_message = AsyncMock(side_effect=InvalidRequestError(
        -32600, "direct app-server input is not allowed for multi-agent v2 sub-agents"))
    _auto_deny(agent, _params(thread_id="child-thread"))
    assert not [r for r in caplog.records if r.levelname == "WARNING"]


def test_other_inject_failure_is_a_warning(monkeypatch, caplog):
    agent = _agent(monkeypatch)
    agent._thread.inject_message = AsyncMock(side_effect=RuntimeError("transport closed"))
    _auto_deny(agent, _params())
    assert [r for r in caplog.records if r.levelname == "WARNING"]


def test_kill_during_wait_sends_nothing(monkeypatch):
    agent = _agent(monkeypatch, delay=100)

    async def run():
        task, _ = await _ask(agent)
        agent._cancel_all_pending_futures()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    agent._thread.inject_message.assert_not_awaited()
    assert "exec-1" not in agent._user_terminated_tool_ids


def test_soft_interrupt_stamps_before_its_rpc_returns(monkeypatch):
    agent = _agent(monkeypatch)
    agent._completion_interrupt_candidate = AsyncMock(return_value=False)

    async def run():
        release = asyncio.Event()

        async def blocked_interrupt():
            await release.wait()

        agent._current_turn = SimpleNamespace(interrupt=AsyncMock(side_effect=blocked_interrupt))
        task = asyncio.create_task(agent.soft_interrupt())
        for _ in range(50):
            if agent._soft_interrupt_requested_at_ms is not None:
                break
            await asyncio.sleep(0)
        assert agent._soft_interrupt_requested_at_ms is not None
        assert not task.done()
        release.set()
        assert await task is True

    asyncio.run(run())


def test_failed_soft_interrupt_restores_the_previous_stamp(monkeypatch):
    agent = _agent(monkeypatch)
    agent._soft_interrupt_requested_at_ms = 5.0
    agent._completion_interrupt_candidate = AsyncMock(return_value=False)
    agent._current_turn = SimpleNamespace(interrupt=AsyncMock(side_effect=RuntimeError("boom")))
    assert asyncio.run(agent.soft_interrupt()) is False
    assert agent._soft_interrupt_requested_at_ms == 5.0
```

The label values are `UiMessageText` objects (`src/twicc/core/ui_messages.py`): `_label_key` reads `.ui_message["key"]`, so the tests never compare English strings.


- [ ] **Step 2: Run them, expect FAIL**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_auto_deny.py -v`
Expected: the new tests FAIL (no inject, `AttributeError` on `_auto_deny_inject_tasks` / `_soft_interrupt_requested_at_ms`). Three tests are regression guards that pass before and after the change: `test_user_decline_is_not_an_auto_deny`, `test_kill_during_wait_sends_nothing` and `test_failed_soft_interrupt_restores_the_previous_stamp`.

- [ ] **Step 3: Implement the interfaces and rules above, and add the catalog key**

In `_async_approval_handler`, replace the Task 2 tail (`_await_pending_request` → `_record_decision_outcome`) with:

```python
response = await self._await_pending_request(request, auto_deny_response=auto_deny_response)
# The timer resolves the Future with this very object; a user answer is a new dict.
if auto_deny_response is not None and response is auto_deny_response:
    self._handle_auto_deny(params, request)
else:
    self._record_decision_outcome(method, params, response)
return response
```

`backend.codex.actionAutoDenied`, inserted right after `backend.codex.actionDenied` in each catalog:

| Catalog | Text |
| --- | --- |
| `en.json` | `TwiCC denied this action automatically: nobody answered in time` |
| `de.json` | `TwiCC hat diese Aktion automatisch abgelehnt: Niemand hat rechtzeitig geantwortet` |
| `es.json` | `TwiCC denegó esta acción automáticamente: nadie respondió a tiempo` |
| `fr.json` | `TwiCC a refusé cette action automatiquement : personne n'a répondu à temps` |
| `pt-BR.json` | `O TwiCC negou esta ação automaticamente: ninguém respondeu a tempo` |

- [ ] **Step 4: Run them, expect PASS**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_auto_deny.py tests/test_codex_ui_messages.py tests/test_ui_messages.py tests/test_ephemeral_lifecycle.py tests/test_codex_completion.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/twicc/providers/codex/agent/agent.py tests/test_codex_auto_deny.py \
  frontend/src/i18n/locales/en.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json \
  frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/pt-BR.json
git diff --cached --name-only
git commit  # feat(codex): tell the model why its action was denied automatically
```

---

### Task 4: Countdown tooltip names `YOLO` for Codex

**Files:**
- Modify: `frontend/src/components/message/PendingRequestForm.vue` (the `autoDenyTooltip` computed, around line 212)
- Modify: `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json`: add `session.pending.autoDenyHintCodex` right after `session.pending.autoDenyHint`

**Interfaces:**
- Consumes: the component's existing `provider` computed and `PROVIDER.CODEX`.
- Produces: nothing for other tasks.

- [ ] **Step 1: Add the catalog key** (same two-form plural as `autoDenyHint`, same `{count}` parameter)

| Catalog | Text |
| --- | --- |
| `en.json` | `YOLO mode: this request is denied automatically when nobody answers within {count} minute. \| YOLO mode: this request is denied automatically when nobody answers within {count} minutes.` |
| `de.json` | `Modus „YOLO“: Diese Anfrage wird automatisch abgelehnt, wenn niemand innerhalb von {count} Minute antwortet. \| Modus „YOLO“: Diese Anfrage wird automatisch abgelehnt, wenn niemand innerhalb von {count} Minuten antwortet.` |
| `es.json` | `Modo YOLO: esta solicitud se deniega automáticamente si nadie responde en {count} minuto. \| Modo YOLO: esta solicitud se deniega automáticamente si nadie responde en {count} minutos.` |
| `fr.json` | `Mode YOLO : cette demande est refusée automatiquement si personne ne répond dans un délai de {count} minute. \| Mode YOLO : cette demande est refusée automatiquement si personne ne répond dans un délai de {count} minutes.` |
| `pt-BR.json` | `Modo YOLO: esta solicitação é negada automaticamente se ninguém responder em {count} minuto. \| Modo YOLO: esta solicitação é negada automaticamente se ninguém responder em {count} minutos.` |

(The `\|` above is the vue-i18n plural separator ` | ` written inside a Markdown table.)

- [ ] **Step 2: Choose the key by provider in `autoDenyTooltip`**

`provider.value === PROVIDER.CODEX` selects `session.pending.autoDenyHintCodex`. Any other provider keeps `session.pending.autoDenyHint`. The arguments do not change.

- [ ] **Step 3: Run the frontend checks**

Run: `cd /home/twidi/dev/twicc-poc/frontend && npm test && npm run lint:i18n`
Expected: all tests pass, and lint reports no error.

- [ ] **Step 4: Commit**

```bash
git add frontend/src/components/message/PendingRequestForm.vue \
  frontend/src/i18n/locales/en.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json \
  frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/pt-BR.json
git diff --cached --name-only
git commit  # feat(frontend): name the yolo mode in the codex auto-deny tooltip
```

---

### Task 5: Documentation and plugin version

**Files:**
- Modify: `SKILLS-AND-CLI.md` (the `pending-requests` entry, line 266)
- Modify: `src/twicc/agent/plugin/twicc/skills/twicc-session/questions.md` (line 41)
- Modify: `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` (`"version": "0.119.3"` → `"0.119.4"`)

**Interfaces:** none.

- [ ] **Step 1: Edit both parentheses**

In both files, `(a dangerous action in Claude `bypassPermissions`)` becomes `(a dangerous action in Claude `bypassPermissions` or Codex `yolo`)`. No other change.

- [ ] **Step 2: Bump the plugin patch version**

Re-read `plugin.json` first. If the version has changed since this plan was written, bump the current patch number instead.

- [ ] **Step 3: Verify**

Run: `cd /home/twidi/dev/twicc-poc && grep -n "Codex \`yolo\`" SKILLS-AND-CLI.md src/twicc/agent/plugin/twicc/skills/twicc-session/questions.md && grep -n '"version"' src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json`
Expected: one hit in each doc, and the bumped version.

- [ ] **Step 4: Commit**

```bash
git add SKILLS-AND-CLI.md src/twicc/agent/plugin/twicc/skills/twicc-session/questions.md \
  src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json
git diff --cached --name-only
git commit  # docs(skills): codex yolo requests are auto-denied too
```

---

### Task 6: Full checks and manual validation

**Files:** none changed.

- [ ] **Step 1: Lint and the full test suites**

Run: `cd /home/twidi/dev/twicc-poc && uvx ruff check . && uv run pytest`
Expected: ruff reports no error in the touched files, and pytest reports no new failure. A failure that already exists on `main` is not caused by this plan; report it, do not fix it.

Run: `cd /home/twidi/dev/twicc-poc/frontend && npm test`
Expected: PASS.

- [ ] **Step 2: Ask the owner to restart the backend**

A backend restart is reserved to the owner (`uv run ./devctl.py restart back`). Ask, and wait.

- [ ] **Step 3: Manual validation (spec §8.2)**

The real 120 s delay is used on purpose: there is no override knob, and this plan adds none.

Use a Codex session with model `luna`, effort `low`, permission mode `yolo`, in a scratch directory that contains a file `STOP`. Prompt: "Step 1: run `rm -f STOP`. Step 2: run `ls`. Then explain what happened in step 1 and why." Do not answer the approval.

1. The form shows `Auto-deny in 2:00` and counts down. Its tooltip starts with `YOLO mode`.
2. After 120 s, the form disappears. The timeline shows the wait as auto-denied. The agent runs step 2, and says that the action was denied automatically.
   With `luna` (code mode), the refused command shows the script error, not the label (§5.3).
3. With debug mode off, the conversation does not show the injected message.
4. Repeat with the browser closed during the wait: the agent continues.
5. Repeat and answer "Approve" before the deadline: the command runs as today.
6. Repeat in `auto` mode: no countdown, and the request waits.

Report each result. Stop at the first failure.
