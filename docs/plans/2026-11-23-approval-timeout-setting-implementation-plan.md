# Configurable Approval Timeout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the user choose, in the synced settings, what happens to an unanswered armed approval (deny, approve, wait) and after which delay, for Claude `bypassPermissions` (SDK) and Codex `yolo`, with the interrupt and stop rules of the spec.

**Architecture:** A light module `src/twicc/approval_timeout.py` owns the allowed values and reads the two synced keys tolerantly. `BaseAgent` gets one armable wait (`_await_armable_request`) that reads the setting at arrival, arms the timer with an action, records how the wait ended (`AutoResolution`), applies rule 1 (no approve after an interrupt) and rule 3 (deny at once during a stop), and an interrupt hook (`note_interrupt_requested`) that the manager calls on every interrupt and stop. Each provider gives its deny and approve values; Codex adds rule 2 (release main-thread approvals on a soft interrupt). The frontend gets the settings block and an action-aware countdown.

**Tech Stack:** Python 3.13, asyncio, Django synced settings, typer CLI, pytest; Vue 3 + Pinia + vue-i18n + Web Awesome; node:test.

**Spec:** [`docs/plans/2026-11-23-approval-timeout-setting-spec.md`](2026-11-23-approval-timeout-setting-spec.md). Read it before any task. "§" refers to it. Background: the Claude and Codex auto-deny specs it extends.

## Global Constraints

- Keys and values (spec §3.1): `approvalTimeoutAction` ∈ `"deny"`, `"approve"`, `"wait"`, default `"deny"`; `approvalTimeoutSeconds` ∈ `30, 60, 120, 180, 300, 600, 900, 1800, 3600`, default `120`. A missing or invalid value reads as the default.
- Deny message (spec §5.3), exact text:
  `The user did not answer this permission request in time, so TwiCC denied it automatically. The action looked potentially dangerous (for example an `rm` with `-f` or `-r`, a path built from a variable, or another reason). Do not retry it as is: find another way to reach your goal, or explain to the user what you need.`
- Approve values: Claude `PermissionResultAllow()`; Codex `{"decision": "accept"}`. Deny values unchanged: Claude `PermissionResultDeny(message=AUTO_DENY_MESSAGE, interrupt=False)`; Codex `{"decision": "decline"}`.
- Armed requests are unchanged (Claude: `AUTO_DENY_TOOLS` in `bypassPermissions`, trusted; Codex: `_AUTO_DENY_METHODS` in the session's Codex mode `yolo`, trusted). Questions and elicitations are never armed.
- No timeline model change (§5.5). No compute change. No database change, no migration.
- Python: `orjson`, never `json`; run via `uv run …`; lint `uvx ruff check <files>`. Frontend: every text through i18n, in the five catalogs `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json` (translations follow `docs/internationalization.md`); every new Web Awesome component imported in `frontend/src/main.js` (this plan uses only `wa-select`, `wa-option`, `wa-divider`, already imported).
- Commits: only when the owner authorized commits for this execution; stage files one by one; check `git diff --cached --name-only`; Conventional Commit subject, a body, trailer `Co-Authored-By: Claude <exact model you run as> <noreply@anthropic.com>`; no plugin version in a commit title.
- Shared checkout: never `git stash`, `git checkout -- …`, `git restore`, `git reset --hard`, `git clean`. Backend restart is reserved to the owner.

## Review Focus

1. **A Codex sub-agent `approve` request when the user presses Interrupt, pending or created after it.** It must be denied, not run, until the next message. Test: Task 2 `test_interrupt_downgrades_pending_approve_and_broadcasts`, `test_request_created_after_an_interrupt_is_blocked_until_the_next_message`, Task 5 `test_sub_agent_approve_after_main_interrupt_is_denied_with_reason`.
2. **A Codex `yolo` soft interrupt while a main-thread request waits with `wait`.** The session must not stay blocked. Test: Task 5 `test_soft_interrupt_releases_main_thread_requests_at_once` and `test_queued_main_thread_request_after_interrupt_is_released`.
3. **A request that arrives while a stop runs.** It must resolve at once with the deny value, never wait or approve. Test: Task 2 `test_request_during_stop_is_denied_at_once`.
4. **An invalid stored setting** (`"approuve"`, `45`, `null`). It must read as `deny` / 120, never as `approve` or `wait`. Test: Task 1 `test_invalid_values_read_as_defaults`.
5. **The user changes the setting while a request waits.** That request keeps its action and delay. Test: Task 2 `test_setting_is_read_once_at_arrival`.

---

## File Structure

| File | Responsibility |
| --- | --- |
| `src/twicc/approval_timeout.py` (new) | Allowed values, defaults, `ApprovalTimeout`, `read_approval_timeout()`. No agent import. |
| `src/twicc/synced_settings.py` | The two generic defaults. |
| `src/twicc/agent/auto_deny.py` | Message without delay; `AutoResolution`, `ArmableValues`, `ArmedOutcome`. |
| `src/twicc/agent/states.py` | `PendingRequest.auto_action`, `.auto_deny_delay`; payload keys. |
| `src/twicc/agent/base_agent.py` | `_await_armable_request`, timer action, `_release_pending_request`, `note_interrupt_requested`, `last_auto_deny_delay`. |
| `src/twicc/agent/timeline_hooks.py` | `auto_deny_after` from `last_auto_deny_delay`. |
| `src/twicc/agent/base_manager.py` | Calls `note_interrupt_requested` on every interrupt and stop path. |
| `src/twicc/providers/claude_code/agent/agent.py` | Armable values (deny + approve). |
| `src/twicc/providers/codex/agent/agent.py` | Armable values; tail by resolution; rule 2. |
| `src/twicc/cli/settings/_keys.py`, `command.py`, `src/twicc/cli/info/settings.py` | `human_only` category. |
| `src/twicc/providers/pending_question.py`, `src/twicc/mcp/events/delivery.py`, `catalog.py` | `auto_action`. |
| `frontend/src/constants.js`, `frontend/src/stores/settings.js`, `frontend/src/components/app/SettingsPopover.vue` | The settings block. |
| `frontend/src/utils/autoDeny.js`, `frontend/src/utils/pendingRequestDraftStorage.js`, `frontend/src/components/message/PendingRequestForm.vue` | Action-aware countdown, delay label, draft hash. |
| Docs: `SKILLS-AND-CLI.md`, `src/twicc/agent/plugin/twicc/skills/twicc-session/questions.md`, `src/twicc/agent/plugin/twicc/skills/twicc-orchestration/control-cookbook.md`, `plugin.json` | `auto_action`, settings-dependent delay. |
| Tests: `tests/test_approval_timeout.py` (new), `tests/test_auto_deny.py`, `tests/test_claude_auto_deny.py`, `tests/test_codex_auto_deny.py`, `tests/test_settings_cli.py`, `tests/test_pending_question.py`, `tests/test_mcp_events_payload.py`, `tests/test_timeline_provider.py`, `frontend/src/utils/autoDeny.test.js` | — |

---

### Task 1: Allowed values, tolerant reading, new message, human-only CLI

**Files:**
- Create: `src/twicc/approval_timeout.py`, `tests/test_approval_timeout.py`
- Modify: `src/twicc/synced_settings.py` (`_GENERIC_SYNCED_SETTINGS_DEFAULTS`), `src/twicc/agent/auto_deny.py` (`AUTO_DENY_MESSAGE`), `tests/test_auto_deny.py` (`test_the_message_names_the_delay_in_minutes`), `src/twicc/cli/settings/_keys.py` (`classify_key`, new `HUMAN_ONLY_KEYS`), `src/twicc/cli/settings/command.py` (`_reject_key`), `src/twicc/cli/info/settings.py` (`_OWNER_HINTS`, groups), `tests/test_settings_cli.py`

The CLI part is in the same task, so the two keys are never settable through the CLI, not even between two commits.

**Interfaces:**
- Produces, in `src/twicc/approval_timeout.py`:
  - `APPROVAL_TIMEOUT_ACTIONS: tuple[str, ...] = ("deny", "approve", "wait")`, `DEFAULT_APPROVAL_TIMEOUT_ACTION = "deny"`
  - `APPROVAL_TIMEOUT_SECONDS: tuple[int, ...] = (30, 60, 120, 180, 300, 600, 900, 1800, 3600)`, `DEFAULT_APPROVAL_TIMEOUT_SECONDS = 120`
  - `ACTION_KEY = "approvalTimeoutAction"`, `SECONDS_KEY = "approvalTimeoutSeconds"`
  - `class ApprovalTimeout(NamedTuple): action: str; seconds: float`
  - `def read_approval_timeout() -> ApprovalTimeout`: reads `twicc.synced_settings.read_synced_settings()` (imported inside the function); each value outside its tuple (wrong type included; `bool` is not an `int` here) reads as its default.
- `synced_settings.py` imports the two defaults and two keys from `twicc.approval_timeout` (a light module, no agent import) and adds both keys to `_GENERIC_SYNCED_SETTINGS_DEFAULTS`.
- `auto_deny.py`: `AUTO_DENY_MESSAGE` = the Global Constraints text; `AUTO_DENY_DELAY_SECONDS = DEFAULT_APPROVAL_TIMEOUT_SECONDS` (imported), kept as the default delay only.
- CLI: `HUMAN_ONLY_KEYS = frozenset({ACTION_KEY, SECONDS_KEY})` in `_keys.py`; `classify_key()` returns `"human_only"` for them, checked before `generic`; `_reject_key` gets a `human_only` branch: code `"human_only"`, message `f"{key!r} is a human-only setting; change it in the TwiCC settings UI."`, exit 1 (it already gates `get`, `set`, `unset`); `twicc info settings` gets a `"human_only"` group with hint `"human-only, change it in the TwiCC settings UI"`. The `twicc settings` dump keeps only generic keys (unchanged).

- [ ] **Step 1: Write the failing tests** (`tests/test_approval_timeout.py`)

```python
import pytest

from twicc import approval_timeout as module
from twicc.approval_timeout import ApprovalTimeout, read_approval_timeout
from twicc.synced_settings import SYNCED_SETTINGS_DEFAULTS


def _with(monkeypatch, stored):
    monkeypatch.setattr("twicc.synced_settings.read_synced_settings", lambda: stored)


def test_defaults_are_deny_and_two_minutes():
    assert SYNCED_SETTINGS_DEFAULTS["approvalTimeoutAction"] == "deny"
    assert SYNCED_SETTINGS_DEFAULTS["approvalTimeoutSeconds"] == 120


@pytest.mark.parametrize("action", ["deny", "approve", "wait"])
@pytest.mark.parametrize("seconds", [30, 120, 3600])
def test_valid_values_are_read(monkeypatch, action, seconds):
    _with(monkeypatch, {"approvalTimeoutAction": action, "approvalTimeoutSeconds": seconds})
    assert read_approval_timeout() == ApprovalTimeout(action, seconds)


@pytest.mark.parametrize("action,seconds", [
    ("approuve", 45), (None, None), (1, "120"), ("APPROVE", True), ("", 0),
])
def test_invalid_values_read_as_defaults(monkeypatch, action, seconds):
    _with(monkeypatch, {"approvalTimeoutAction": action, "approvalTimeoutSeconds": seconds})
    assert read_approval_timeout() == ApprovalTimeout("deny", 120)


@pytest.mark.parametrize("action,seconds,expected", [
    ("approve", 45, ApprovalTimeout("approve", 120)),
    ("approuve", 30, ApprovalTimeout("deny", 30)),
])
def test_each_key_falls_back_on_its_own(monkeypatch, action, seconds, expected):
    _with(monkeypatch, {"approvalTimeoutAction": action, "approvalTimeoutSeconds": seconds})
    assert read_approval_timeout() == expected


def test_missing_keys_read_as_defaults(monkeypatch):
    _with(monkeypatch, {})
    assert read_approval_timeout() == ApprovalTimeout(module.DEFAULT_APPROVAL_TIMEOUT_ACTION, 120)
```

In `tests/test_settings_cli.py` (M3: test the real gate, not the file's hand-written `_validate_settable_key` mirror; also add the `human_only` branch to that mirror so it stays honest):

```python
@pytest.mark.parametrize("key", ["approvalTimeoutAction", "approvalTimeoutSeconds"])
def test_approval_timeout_keys_are_refused_by_the_real_gate(key, capsys):
    import typer
    from twicc.cli.settings._keys import classify_key
    from twicc.cli.settings.command import _reject_key
    assert classify_key(key) == "human_only"
    with pytest.raises(typer.Exit):
        _reject_key(key)
    captured = capsys.readouterr()
    assert "human_only" in captured.out + captured.err
    assert "human-only" in captured.out + captured.err


def test_info_settings_marks_approval_timeout_keys_human_only():
    from twicc.cli.info.settings import build
    entries = {e["key"]: e for e in _get_schema_entries(build())}
    for key in ("approvalTimeoutAction", "approvalTimeoutSeconds"):
        assert entries[key]["owner"] == "human_only"
        assert "UI-only" not in entries[key]["hint"]


def test_settings_dump_hides_approval_timeout_keys():
    from twicc.cli.settings.command import build_settings_dump
    assert "approvalTimeoutAction" not in orjson.dumps(build_settings_dump()).decode()
```

(Use the file's `orjson` import, or add it.)

In `tests/test_auto_deny.py`, replace `test_the_message_names_the_delay_in_minutes` with:

```python
def test_the_message_names_no_delay():
    assert AUTO_DENY_DELAY_SECONDS == 120
    assert "in time" in AUTO_DENY_MESSAGE
    assert "minute" not in AUTO_DENY_MESSAGE and "second" not in AUTO_DENY_MESSAGE
    assert "find another way" in AUTO_DENY_MESSAGE
```

- [ ] **Step 2: Run, expect FAIL**

Run: `cd /home/twidi/dev/twicc-poc && timeout -k 5 600 uv run pytest tests/test_approval_timeout.py tests/test_auto_deny.py tests/test_settings_cli.py -q -p no:cacheprovider`
Expected: `ModuleNotFoundError: twicc.approval_timeout`; `test_the_message_names_no_delay` fails on `"in time"`; the CLI tests fail (`classify_key` returns `"unknown"`).

- [ ] **Step 3: Implement the module, the two defaults, the message and the CLI category** (Interfaces above).

- [ ] **Step 4: Run, expect PASS**

Run: the same command.
Expected: all pass, including the generic-descriptions consistency test of `tests/test_settings_cli.py` (the two keys are `human_only`, not generic).

- [ ] **Step 5: Commit** — `feat(settings): add the human-only approval timeout settings`

```bash
git add src/twicc/approval_timeout.py tests/test_approval_timeout.py src/twicc/synced_settings.py \
  src/twicc/agent/auto_deny.py tests/test_auto_deny.py src/twicc/cli/settings/_keys.py \
  src/twicc/cli/settings/command.py src/twicc/cli/info/settings.py tests/test_settings_cli.py
```

---

### Task 2: Armable wait in `BaseAgent`

**Files:**
- Modify: `src/twicc/agent/auto_deny.py`, `src/twicc/agent/states.py` (`PendingRequest`, `serialize_agent_info`), `src/twicc/agent/base_agent.py` (`__init__`, `_await_pending_request`, `_check_auto_deny`), `src/twicc/agent/timeline_hooks.py` (around line 220)
- Test: `tests/test_auto_deny.py`, `tests/test_timeline_provider.py`

**Interfaces:**
- Consumes: `read_approval_timeout`, `ApprovalTimeout` (Task 1).
- Produces, in `src/twicc/agent/auto_deny.py`:
  - `class AutoResolution(StrEnum): ANSWERED = "answered"; TIMER_DENY = "timer_deny"; TIMER_APPROVE = "timer_approve"; RELEASED = "released"`
  - `class ArmableValues(NamedTuple): deny: Any; approve: Any; origin_at: float` — `origin_at`: epoch seconds when the provider created the request (Codex `startedAtMs / 1000`, Claude arrival).
  - `class ArmedOutcome(NamedTuple): response: Any; resolution: AutoResolution`
- `PendingRequest` gains `auto_action: str | None = None` (`"deny"` / `"approve"`, set only when armed) and `auto_deny_delay: float | None = None`.
- `serialize_agent_info`: for an entry with `auto_deny_at is not None`, also `entry["auto_action"] = pr.auto_action` and `entry["auto_deny_delay_seconds"] = pr.auto_deny_delay`.
- `BaseAgent`:
  - new state in `__init__`: `self._interrupt_requested_at: float | None = None`, `self._approvals_stop_requested = False`, `self._approve_blocked = False` (spec rule 1b), `self._pending_resolutions: dict[str, AutoResolution] = {}`, `self.last_auto_deny_delay: float | None = None`.
  - `def clear_approve_block(self) -> None`: `self._approve_blocked = False`.
  - `_note_external_send(self, *, lift_approve_block: bool = True)` (existing, `base_agent.py` ~1684, called by both providers only for real external inputs: `start`, `send` without `shell_notice`, Codex `run_hardcoded_command`, Codex `_run_plan_implementation_turn`) also calls `clear_approve_block()` when `lift_approve_block` is true. This is the only place that lifts the block.
  - `async def _await_pending_request(self, request: PendingRequest, *, auto_deny_response: Any = None) -> Any` keeps working unchanged in this task (Tasks 4 and 5 move the providers off `auto_deny_response`; Task 5 removes the parameter).
  - `async def _await_armable_request(self, request: PendingRequest, values: ArmableValues) -> ArmedOutcome`:
    1. `timeout = read_approval_timeout()` (import the name into `base_agent` so tests patch `base_agent_module.read_approval_timeout`).
    2. Rule 3: `if self._approvals_stop_requested:` log INFO, return `ArmedOutcome(values.deny, AutoResolution.RELEASED)` without registering.
    3. `timeout.action == "wait"`: register unarmed (no deadline, no `auto_action`), await.
    4. Else: `covered = self._interrupt_requested_at is not None and values.origin_at <= self._interrupt_requested_at`; `action = "deny" if covered or self._approve_blocked or timeout.action == "deny" else "approve"`; register `replace(request, auto_deny_at=request.created_at + timeout.seconds, auto_action=action, auto_deny_delay=timeout.seconds)` with the timer.
    5. Return `ArmedOutcome(response, resolution)`. Only `_await_armable_request` reads and pops `self._pending_resolutions[request.request_id]` (default `ANSWERED`), in its **own** `try/finally` around the shared body, so the entry is read after the Future resolved and popped also on cancellation. The shared body's `finally` never touches `_pending_resolutions`. `_await_pending_request` pops it too, in its own `finally`, and discards it, so no entry leaks (an old-path auto-deny before Tasks 4/5, a released unarmed request).
    Registration (steps 2-4) runs with no `await` before the request is in `self._pending_requests` (`read_approval_timeout()` is sync), so a caller that checks a condition right before calling it cannot race an interrupt.
  - The timer (`_check_auto_deny`) takes the `ArmableValues`. At the deadline it reads the **current** entry in `self._pending_requests` (its `auto_action` can have been downgraded): `"approve"` → record `TIMER_APPROVE`, resolve with `values.approve`, INFO log "Auto-approving…"; else → record `TIMER_DENY`, `auto_denied_request_ids.add(id)`, `self.last_auto_deny_delay = entry.auto_deny_delay`, resolve with `values.deny`.
  - `def _release_pending_request(self, request_id: str, response: Any) -> bool`: resolve the pending Future now with `response` and record `RELEASED`; `False` when unknown or already done.
  - `def mark_interrupt_requested(self, *, stop: bool) -> bool` (sync): `self._interrupt_requested_at = time.time()`; `self._approve_blocked = True`; `stop` → `self._approvals_stop_requested = True`; replace every pending entry whose `auto_action == "approve"` with `auto_action="deny"`; return `True` when an entry changed.
  - `async def note_interrupt_requested(self, *, stop: bool) -> None`: `mark_interrupt_requested(stop=stop)`, then, when it returned `True` and `self.state != AgentState.DEAD`, `await self._notify_state_change()`. A caller that must not wait (hard kill) uses the sync part, and broadcasts later.
  - Keep one internal body shared by `_await_pending_request` and `_await_armable_request` (registration, broadcast, `finally` cleanup); do not duplicate its `finally` block. `_await_armable_request` calls that internal body, never `_await_pending_request` (whose `finally` discards the resolution).
- `timeline_hooks.py`: `auto_deny_after` = `getattr(agent, "last_auto_deny_delay", None) or AUTO_DENY_DELAY_SECONDS`.

- [ ] **Step 1: Write the failing tests** (`tests/test_auto_deny.py`; keep the existing tests of `_await_pending_request(..., auto_deny_response=DENY)` as they are in this task)

```python
from twicc.approval_timeout import ApprovalTimeout
from twicc.agent.auto_deny import ArmableValues, AutoResolution

APPROVE = object()


def _values(origin_at=None):
    return ArmableValues(DENY, APPROVE, time.time() if origin_at is None else origin_at)


@pytest.fixture
def timeout(monkeypatch):
    """Set the approval timeout setting the base agent reads."""
    def set_(action, seconds=0.2):
        monkeypatch.setattr(base_agent_module, "read_approval_timeout", lambda: ApprovalTimeout(action, seconds))
        monkeypatch.setattr(base_agent_module, "AUTO_DENY_CHECK_INTERVAL_SECONDS", 0.02)
    return set_


async def _registered(agent, task):
    for _ in range(50):
        if agent.pending_requests:
            return agent.pending_requests[0]
        await asyncio.sleep(0)
    raise AssertionError("request never registered")


def test_deny_action_resolves_with_deny_and_marks_auto_denied(timeout):
    timeout("deny")
    agent = _make_agent()
    outcome = asyncio.run(agent._await_armable_request(_request(), _values()))
    assert outcome.response is DENY and outcome.resolution is AutoResolution.TIMER_DENY
    assert agent.auto_denied_request_ids == {"r-1"} and agent.last_auto_deny_delay == 0.2


def test_approve_action_resolves_with_approve_and_no_auto_denied_mark(timeout):
    timeout("approve")
    agent = _make_agent()
    outcome = asyncio.run(agent._await_armable_request(_request(), _values()))
    assert outcome.response is APPROVE and outcome.resolution is AutoResolution.TIMER_APPROVE
    assert agent.auto_denied_request_ids == set()


def test_wait_action_arms_nothing(timeout):
    timeout("wait")
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(_request(), _values()))
        pending = await _registered(agent, task)
        assert pending.auto_deny_at is None and pending.auto_action is None
        agent.resolve_pending_request(pending.request_id, "user")
        return await task

    outcome = asyncio.run(run())
    assert outcome == ("user", AutoResolution.ANSWERED)


def test_setting_is_read_once_at_arrival(timeout):
    timeout("approve", seconds=100)
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(_request(), _values()))
        pending = await _registered(agent, task)
        timeout("deny", seconds=0.01)  # the user changes the setting meanwhile
        await asyncio.sleep(0.1)
        assert agent.pending_requests[0].auto_action == "approve"
        assert agent.pending_requests[0].auto_deny_delay == 100
        task.cancel()

    asyncio.run(run())


@pytest.mark.parametrize("stop", [False, True])
def test_interrupt_downgrades_pending_approve_and_broadcasts(timeout, stop):
    timeout("approve")
    agent = _make_agent()
    notified = []

    async def notify():
        notified.append(agent.pending_requests[0].auto_action if agent.pending_requests else None)

    agent._notify_state_change = notify

    async def run():
        task = asyncio.create_task(agent._await_armable_request(_request(), _values()))
        await _registered(agent, task)
        await agent.note_interrupt_requested(stop=stop)
        assert notified[-1] == "deny"
        return await task

    outcome = asyncio.run(run())
    assert outcome.response is DENY and outcome.resolution is AutoResolution.TIMER_DENY


def test_request_created_before_an_interrupt_is_armed_deny(timeout):
    timeout("approve")
    agent = _make_agent()
    asyncio.run(agent.note_interrupt_requested(stop=False))
    outcome = asyncio.run(agent._await_armable_request(_request(), _values(origin_at=time.time() - 60)))
    assert outcome.response is DENY


def test_request_created_after_an_interrupt_is_blocked_until_the_next_message(timeout):
    timeout("approve")
    agent = _make_agent()
    asyncio.run(agent.note_interrupt_requested(stop=False))
    later = _values(origin_at=time.time() + 1)
    assert asyncio.run(agent._await_armable_request(_request("r-1"), later)).response is DENY
    agent._note_external_send()
    assert asyncio.run(agent._await_armable_request(_request("r-2"), _values(origin_at=time.time() + 1))).response is APPROVE


def test_an_internal_send_keeps_the_block(timeout):
    timeout("approve")
    agent = _make_agent()
    asyncio.run(agent.note_interrupt_requested(stop=False))
    agent._note_external_send(lift_approve_block=False)
    assert asyncio.run(agent._await_armable_request(_request(), _values(origin_at=time.time() + 1))).response is DENY


@pytest.mark.parametrize("action", ["deny", "approve", "wait"])
def test_request_during_stop_is_denied_at_once(timeout, action):
    timeout(action, seconds=100)
    agent = _make_agent()
    asyncio.run(agent.note_interrupt_requested(stop=True))
    outcome = asyncio.run(asyncio.wait_for(agent._await_armable_request(_request(), _values()), 1))
    assert outcome == (DENY, AutoResolution.RELEASED)
    assert agent.pending_requests == () and agent.auto_denied_request_ids == set()


def test_release_resolves_at_once_without_auto_denied_mark(timeout):
    timeout("wait")
    agent = _make_agent()

    async def run():
        task = asyncio.create_task(agent._await_armable_request(_request(), _values()))
        pending = await _registered(agent, task)
        assert agent._release_pending_request(pending.request_id, "released") is True
        assert agent._release_pending_request(pending.request_id, "again") is False
        return await task

    assert asyncio.run(run()) == ("released", AutoResolution.RELEASED)
    assert agent.auto_denied_request_ids == set()


def test_payload_carries_action_and_delay_when_armed(timeout):
    armed = replace(_request(), auto_deny_at=time.time() + 30, auto_action="approve", auto_deny_delay=30)
    entry = serialize_agent_info(AgentInfo(...))["pending_requests"][0]  # build AgentInfo as test_the_payload_carries_the_remaining_seconds_only_when_armed does
    assert entry["auto_action"] == "approve" and entry["auto_deny_delay_seconds"] == 30
```

(For the last test, copy the `AgentInfo` construction of the existing payload test in the same file.)

In `tests/test_timeline_provider.py`, next to the test that asserts `ended.data["auto_deny_after"] == AUTO_DENY_DELAY_SECONDS`, add a copy where the fake agent also has `last_auto_deny_delay=30` and assert `ended.data["auto_deny_after"] == 30`.

- [ ] **Step 2: Run, expect FAIL** — `cd /home/twidi/dev/twicc-poc && timeout -k 5 600 uv run pytest tests/test_auto_deny.py tests/test_timeline_provider.py -q -p no:cacheprovider` → `ImportError` on `ArmableValues`, then attribute errors.

- [ ] **Step 3: Implement** the Interfaces above.

- [ ] **Step 4: Run, expect PASS** — same command, plus `tests/test_claude_auto_deny.py tests/test_codex_auto_deny.py tests/test_timeline_process_hooks.py tests/test_timeline_service.py` (still on the old parameter, they must stay green).

- [ ] **Step 5: Commit** — `feat(agent): arm approvals with the configured action and delay`

```bash
git add src/twicc/agent/auto_deny.py src/twicc/agent/states.py src/twicc/agent/base_agent.py \
  src/twicc/agent/timeline_hooks.py tests/test_auto_deny.py tests/test_timeline_provider.py
```

---

### Task 3: The manager reports every interrupt and stop

**Files:**
- Modify: `src/twicc/agent/base_manager.py` (`kill_agent` ~208, `hard_kill_agent` ~240, `interrupt_agent` ~281, `shutdown` ~340, start-failure cleanup ~670)
- Test: `tests/test_auto_deny.py` (new section) or a new `tests/test_approval_interrupt_reporting.py`

**Interfaces:**
- Consumes: `BaseAgent.note_interrupt_requested(*, stop: bool)` (Task 2).
- Produces: every path below awaits `agent.note_interrupt_requested(...)` **before** it sends anything to the provider:
  - `interrupt_agent`: `stop=False`, after the `ASSISTANT_TURN` check, before `agent.soft_interrupt()` — also when `soft_interrupt()` then sends nothing.
  - `kill_agent`: `stop=True`, before `agent.mark_stopping()`.
  - `hard_kill_agent`: the sync `agent.mark_interrupt_requested(stop=True)` before `request_force_kill()` (a hard kill must not wait on a broadcast); its existing broadcast after `mark_stopping()` carries the downgraded entries.
  - `shutdown`: `stop=True` for each agent, before its `interrupt_or_kill(reason="shutdown")` (wrap the two calls in a small coroutine per agent inside the existing gather).
  - start-failure cleanup: `stop=True`, before `interrupt_or_kill(reason=kill_reason)`.
  - Not covered, on purpose: the two `agent.interrupt_or_kill(reason="apply-settings")` calls of `src/twicc/providers/claude_code/agent/manager.py` (~650, ~1962). They run only in `USER_TURN`, where no approval is pending.

- [ ] **Step 1: Write the failing tests** (build the manager as `tests/test_codex_completion.py` does around line 1143: `manager = CodexAgentManager(); manager._agents[agent.session_id] = agent`; use a `SimpleNamespace`/`MagicMock` agent whose `note_interrupt_requested`, `soft_interrupt`, `interrupt_or_kill` are `AsyncMock`s attached to one parent mock, so the call order is visible)

```python
def test_interrupt_agent_reports_before_the_soft_interrupt():
    ...  # agent.state = AgentState.ASSISTANT_TURN
    assert parent.mock_calls[:2] == [call.note_interrupt_requested(stop=False), call.soft_interrupt()]


def test_interrupt_agent_reports_even_when_nothing_is_sent():
    ...  # soft_interrupt returns False
    parent.note_interrupt_requested.assert_awaited_once_with(stop=False)


def test_kill_agent_reports_a_stop_before_interrupt_or_kill():
    ...
    names = [c[0] for c in parent.mock_calls]
    assert names.index("note_interrupt_requested") < names.index("interrupt_or_kill")
    parent.note_interrupt_requested.assert_awaited_once_with(stop=True)


def test_shutdown_reports_a_stop_for_each_agent():
    ...  # two agents; await manager.shutdown(timeout=1)
    for agent in agents:
        agent.note_interrupt_requested.assert_awaited_once_with(stop=True)


def test_hard_kill_marks_the_stop_before_the_force_kill():
    ...  # mark_interrupt_requested is a plain Mock on the parent
    names = [c[0] for c in parent.mock_calls]
    assert names.index("mark_interrupt_requested") < names.index("request_force_kill")
    parent.mark_interrupt_requested.assert_called_once_with(stop=True)


def test_start_failure_cleanup_reports_a_stop_before_interrupt_or_kill():
    ...  # drive the start-failure path of _start_agent as the existing start-failure tests do
    names = [c[0] for c in parent.mock_calls]
    assert names.index("note_interrupt_requested") < names.index("interrupt_or_kill")
```

(The executor fills the fixture lines marked `...` from the cited test; the assertions are the contract.)

- [ ] **Step 2: Run, expect FAIL** — `cd /home/twidi/dev/twicc-poc && timeout -k 5 600 uv run pytest <test file> -q -p no:cacheprovider` → `note_interrupt_requested` never awaited.

- [ ] **Step 3: Implement** the calls listed above.

- [ ] **Step 4: Run, expect PASS** — the same file, plus `tests/test_codex_completion.py tests/test_claude_completion.py tests/test_attachment_ws_ordering.py`.

- [ ] **Step 5: Commit** — `feat(agent): report every interrupt and stop to the pending approvals`

---

### Task 4: Claude arms with deny and approve

**Files:**
- Modify: `src/twicc/providers/claude_code/agent/agent.py` (`_handle_pending_request` ~921-945, `send` ~2438), `src/twicc/providers/claude_code/agent/manager.py` (cron renewal send ~1586)
- Test: `tests/test_claude_auto_deny.py`, `tests/test_claude_completion.py`, and a cron renewal test (next to the existing `_check_expired_crons` tests, or new)

**Interfaces:**
- Consumes: `_await_armable_request`, `ArmableValues`, `AutoResolution` (Task 2).
- Produces: `ClaudeCodeAgent.send` gains a keyword `keep_approve_block: bool = False` and passes `lift_approve_block=not keep_approve_block` to its existing `self._note_external_send()` call. The Claude cron renewal send (`src/twicc/providers/claude_code/agent/manager.py` ~1586, `await agent.send(message)`) passes `keep_approve_block=True`: a TwiCC-internal prompt never lifts the block.
- Produces: when the existing arming condition holds, `values = ArmableValues(PermissionResultDeny(message=AUTO_DENY_MESSAGE, interrupt=False), PermissionResultAllow(), request.created_at)` and `response = (await self._await_armable_request(request, values)).response`; otherwise `response = await self._await_pending_request(request)` (no `auto_deny_response`). The rest of the handler (setMode mirror, logging) is unchanged.

- [ ] **Step 1: Migrate the file's delay patching, then write the failing tests**

Replace `monkeypatch.setattr(base_agent_module, "AUTO_DENY_DELAY_SECONDS", 0.1)` by a fixture patching `base_agent_module.read_approval_timeout` (as Task 2's `timeout` fixture). Add:

```python
def test_an_unanswered_action_tool_is_approved_with_approve(monkeypatch, timeout):
    timeout("approve", 0.1)
    agent = _make_agent(monkeypatch)
    result = asyncio.run(agent._handle_pending_request("Bash", DANGEROUS, ToolPermissionContext()))
    assert isinstance(result, PermissionResultAllow)


def test_approve_after_an_interrupt_is_a_deny(monkeypatch, timeout):
    timeout("approve", 0.2)
    agent = _make_agent(monkeypatch)

    async def run():
        task, _ = await _ask(agent, "Bash", DANGEROUS)
        await agent.note_interrupt_requested(stop=False)
        return await task

    result = asyncio.run(run())
    assert isinstance(result, PermissionResultDeny) and result.message == AUTO_DENY_MESSAGE


def test_wait_leaves_an_action_tool_unarmed(monkeypatch, timeout):
    timeout("wait")
    agent = _make_agent(monkeypatch)

    async def run():
        task, pending = await _ask(agent, "Bash", DANGEROUS)
        assert pending.auto_deny_at is None
        agent.resolve_pending_request(pending.request_id, PermissionResultAllow())
        await task

    asyncio.run(run())
```

The existing "never armed" and "deny" tests keep their assertions under `timeout("deny", 0.1)`.

In `tests/test_claude_completion.py`, next to the test that calls `agent.send("A", completion_token="exact-A")` (~line 440), add `test_send_lifts_the_approve_block`: same fixture, `agent._approve_blocked = True`, `await agent.send("A", completion_token="exact-A")`, assert `agent._approve_blocked is False`. Add two more on the same fixture: `send(..., shell_notice=True)` keeps `_approve_blocked` True; `send(..., keep_approve_block=True)` keeps it True. The first and the shell-notice tests already pass after Task 2 (regression guards); only the `keep_approve_block` test fails first (`TypeError`, unknown keyword).

Cron renewal test: a stub agent whose `send` is an `AsyncMock` and whose `get_expired_recurring_crons` returns one expired cron; run `_check_expired_crons` (patch the DB delete as the existing cron tests do); assert `agent.send.assert_awaited_once_with(ANY, keep_approve_block=True)`.

- [ ] **Step 2: Run, expect FAIL** — `cd /home/twidi/dev/twicc-poc && timeout -k 5 600 uv run pytest tests/test_claude_auto_deny.py tests/test_claude_completion.py <cron test file> -q -p no:cacheprovider` → the approve test gets a `PermissionResultDeny`; the `keep_approve_block` and cron tests fail.

- [ ] **Step 3: Implement** the Interfaces above.

- [ ] **Step 4: Run, expect PASS** — the same files plus `tests/test_auto_deny.py`.

- [ ] **Step 5: Commit** — `feat(claude): auto-approve or auto-deny per the approval timeout setting`

---

### Task 5: Codex arms with deny and approve, and releases on a soft interrupt

**Files:**
- Modify: `src/twicc/providers/codex/agent/agent.py` (`_auto_deny_response_for`, `_async_approval_handler_impl` tail, `soft_interrupt`), `src/twicc/agent/base_agent.py` (remove `auto_deny_response` from `_await_pending_request`), `tests/test_auto_deny.py` (move its `auto_deny_response=DENY` tests to `_await_armable_request` with `timeout("deny")`)
- Test: `tests/test_codex_auto_deny.py`, `tests/test_codex_send_fallback.py`

**Interfaces:**
- Consumes: Task 2 API; `_codex_policy_mode`, `_soft_interrupt_requested_at_ms`, `_handle_auto_deny`, `_AUTO_DENY_METHODS` (existing).
- Produces:
  - `async def _armable_values_for(self, method: str, params: dict | None, request: PendingRequest) -> ArmableValues | None` replaces `_auto_deny_response_for`: same condition (method, `_codex_policy_mode == "yolo"`, trusted); `ArmableValues({"decision": "decline"}, {"decision": "accept"}, origin_at)`, `origin_at = startedAtMs / 1000` when `params["startedAtMs"]` is an `int`, else `request.created_at`.
  - `def _is_released_on_arrival(self, method: str, params: dict | None, request: PendingRequest) -> bool`: rule 2 for a queued request — `_codex_policy_mode == "yolo"`, `method in _AUTO_DENY_METHODS`, `self._thread is not None` and main thread (`params["threadId"] == self._thread.id`), `_soft_interrupt_requested_at_ms is not None` and `>= started_ms` (same `started_ms` rule as `_handle_auto_deny`). Sync.
  - `def _label_interrupted(self, params: dict | None) -> None`: `setdefault` the `backend.codex.turnInterrupted` label on `params["itemId"]` (reuse in `_handle_auto_deny`'s interrupted branch).
  - Handler tail, after the two existing short-circuits and `make_pending_request`, in this order (M2: the only `await` before the registration is the trust read inside `_armable_values_for`; it runs **first**, so a soft interrupt that lands during it is seen by the sync check that follows, and nothing awaits between that check and the registration inside `_await_armable_request`):
    1. `values = await self._armable_values_for(method, params, request)`.
    2. `values is None` → today's unarmed path (`_await_pending_request(request)` + `_record_decision_outcome`).
    3. `self._is_released_on_arrival(method, params, request)` → `_label_interrupted(params)`, return `{"decision": "decline"}` (no registration, no inject).
    4. Else `outcome = await self._await_armable_request(request, values)`: `TIMER_DENY` → `_handle_auto_deny(params, request)`; `RELEASED` → `_label_interrupted(params)`; `TIMER_APPROVE` / `ANSWERED` → `_record_decision_outcome(method, params, outcome.response)`. Return `outcome.response`. The identity check `response is auto_deny_response` disappears.
  - `soft_interrupt`, right after the stamp and before the RPC: when `_codex_policy_mode == "yolo"` and `self._thread is not None`, `_release_pending_request(id, {"decision": "decline"})` for every pending request whose `tool_name` is `commandExecution` or `fileChange` and whose `tool_input["threadId"] == self._thread.id`. Iterate over `list(self._pending_requests.values())`: the release changes the dict.
  - `BaseAgent._await_pending_request(self, request)`: no `auto_deny_response` parameter any more.
  - Codex lifts the block only through the existing `_note_external_send()` calls (Task 2): `send` without `shell_notice`, `run_hardcoded_command`, `_run_plan_implementation_turn`. Nothing else to change in Codex for the block.

- [ ] **Step 1: Migrate the fixture, then write the failing tests**

In `tests/test_codex_auto_deny.py`, `_agent(monkeypatch, mode, *, untrusted, delay)` patches `base_agent_module.read_approval_timeout` to `ApprovalTimeout(action, delay)` (new keyword `action="deny"`) instead of `AUTO_DENY_DELAY_SECONDS`. Existing tests keep their assertions, except these four, which set a main-thread soft-interrupt stamp before the request and now hit rule 2 on arrival (the request never registers, so `_ask` cannot unpack it): `test_main_thread_interrupt_skips_inject_and_keeps_label`, `test_queued_request_created_before_interrupt_gets_interrupt_label`, `test_missing_started_at_falls_back_to_arrival_time`, `test_interrupt_at_the_request_creation_instant_skips_inject`. Rewrite each to call `agent._async_approval_handler(COMMAND, params)` directly, as `test_queued_main_thread_request_after_interrupt_is_released` below does, and keep their assertions on the inject and the label. Add:

```python
def test_approve_accepts_without_label_or_inject(monkeypatch):
    agent = _agent(monkeypatch, action="approve")

    async def run():
        task, _ = await _ask(agent)
        return await asyncio.wait_for(task, 5)

    assert asyncio.run(run()) == {"decision": "accept"}
    agent._thread.inject_message.assert_not_awaited()
    assert "exec-1" not in agent._user_terminated_tool_ids


def test_sub_agent_approve_after_main_interrupt_is_denied_with_reason(monkeypatch):
    agent = _agent(monkeypatch, action="approve")

    async def run():
        task, _ = await _ask(agent, params=_params(thread_id="child-thread", started_at_ms=1_000))
        await agent.note_interrupt_requested(stop=False)
        agent._soft_interrupt_requested_at_ms = 2_000
        assert await asyncio.wait_for(task, 5) == {"decision": "decline"}
        await asyncio.gather(*agent._auto_deny_inject_tasks)

    asyncio.run(run())
    agent._thread.inject_message.assert_awaited_once()


@pytest.mark.parametrize("action", ["deny", "approve", "wait"])
def test_soft_interrupt_releases_main_thread_requests_at_once(monkeypatch, action):
    agent = _agent(monkeypatch, action=action, delay=100)
    agent._completion_interrupt_candidate = AsyncMock(return_value=False)
    agent._current_turn = SimpleNamespace(interrupt=AsyncMock())

    async def run():
        task, _ = await _ask(agent)
        await agent.soft_interrupt()
        return await asyncio.wait_for(task, 1)

    assert asyncio.run(run()) == {"decision": "decline"}
    agent._thread.inject_message.assert_not_awaited()
    assert _label_key(agent) == "backend.codex.turnInterrupted"


def test_soft_interrupt_keeps_sub_agent_requests_waiting(monkeypatch):
    agent = _agent(monkeypatch, action="wait")
    agent._completion_interrupt_candidate = AsyncMock(return_value=False)
    agent._current_turn = SimpleNamespace(interrupt=AsyncMock())

    async def run():
        task, pending = await _ask(agent, params=_params(thread_id="child-thread"))
        await agent.soft_interrupt()
        await asyncio.sleep(0.05)
        assert not task.done()
        agent.resolve_pending_request(pending.request_id, {"decision": "accept"})
        await task

    asyncio.run(run())


def test_sub_agent_request_after_interrupt_is_denied_until_next_message(monkeypatch):
    agent = _agent(monkeypatch, action="approve")

    async def run():
        await agent.note_interrupt_requested(stop=False)
        result = await asyncio.wait_for(agent._async_approval_handler(
            COMMAND, _params(thread_id="child-thread", started_at_ms=int(time.time() * 1000) + 1_000)), 5)
        await asyncio.gather(*agent._auto_deny_inject_tasks)
        return result

    assert asyncio.run(run()) == {"decision": "decline"}


def test_queued_main_thread_request_after_interrupt_is_released(monkeypatch):
    agent = _agent(monkeypatch, action="wait")
    agent._soft_interrupt_requested_at_ms = 2_000
    result = asyncio.run(asyncio.wait_for(
        agent._async_approval_handler(COMMAND, _params(started_at_ms=1_000)), 1))
    assert result == {"decision": "decline"}
    assert agent.pending_requests == ()
    assert _label_key(agent) == "backend.codex.turnInterrupted"
```

In `tests/test_codex_send_fallback.py`, add `test_send_lifts_the_approve_block`: the file's `fixture()`, `agent._approve_blocked = True`, `await agent.send("Follow-up")` (as `test_rejected_steer_opens_turn_and_preserves_images_and_context` does, with `apply_pending_context` patched, then its `cleanup`), assert `agent._approve_blocked is False`; and `test_shell_notice_keeps_the_approve_block`: same, with `send("notice", shell_notice=True)`, assert it stays True. Both are regression guards: they already pass after Task 2 (Codex needs no code for the block).

- [ ] **Step 2: Run, expect FAIL** — `cd /home/twidi/dev/twicc-poc && timeout -k 5 600 uv run pytest tests/test_codex_auto_deny.py tests/test_codex_send_fallback.py -q -p no:cacheprovider` → the new `tests/test_codex_auto_deny.py` tests fail (approve gets `decline`, the release tests time out); the two send tests already pass.

- [ ] **Step 3: Implement** the Interfaces above, then remove `auto_deny_response` from `_await_pending_request` and move the old base tests to `_await_armable_request`.

- [ ] **Step 4: Run, expect PASS** — `cd /home/twidi/dev/twicc-poc && timeout -k 5 1200 uv run pytest tests/test_codex*.py tests/test_auto_deny.py tests/test_claude_auto_deny.py tests/test_ephemeral_lifecycle.py -q -p no:cacheprovider` → all pass. `grep -rn "auto_deny_response" src tests` → no hit.

- [ ] **Step 5: Commit** — `feat(codex): auto-approve per the setting and release approvals on interrupt`

---

### Task 6: `auto_action` in the CLI, the MCP event and the docs

**Files:**
- Modify: `src/twicc/providers/pending_question.py` (`out_of_scope_entry`), `src/twicc/mcp/events/delivery.py` (`build_data`), `src/twicc/mcp/events/catalog.py` (`session.concluded` `payloadSchema`), `SKILLS-AND-CLI.md` (`pending-requests` entry), `src/twicc/agent/plugin/twicc/skills/twicc-session/questions.md` (keys list, line ~41), `src/twicc/agent/plugin/twicc/skills/twicc-orchestration/control-cookbook.md` (line ~63), `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` (patch bump of the current version)
- Test: `tests/test_pending_question.py`, `tests/test_mcp_events_payload.py`, `tests/test_mcp_events_catalog.py`

**Interfaces:**
- Consumes: `PendingRequest.auto_action` (Task 2).
- Produces: `out_of_scope_entry` adds `entry["auto_action"] = pending.auto_action` next to `auto_deny_at` / `auto_deny_in_seconds` (same `auto_deny_at is not None` condition); `build_data` adds `data["auto_action"]` next to `auto_deny_at`; the catalog declares `auto_action` as an optional string, enum `["deny", "approve"]`, description "Only with auto_deny_at: what TwiCC does at that instant."
- Docs: say that `auto_action` (`deny` or `approve`) tells what happens at `auto_deny_at`, that the delay depends on the user's settings, and that an `approve` request runs the action when it clears.

- [ ] **Step 1: Write the failing tests** — in each test file, copy the existing armed-request test and assert `auto_action` (in `test_an_auto_deniable_request_carries_its_deadline` of `tests/test_mcp_events_payload.py`, set `"auto_action": "deny"` next to `auto_deny_at`: a real armed request always has an action, and the payload is validated against the catalog enum): `out_of_scope_entry(replace(pending, auto_deny_at=…, auto_action="approve"))["auto_action"] == "approve"`; `build_data(…, pending_request=armed)["auto_action"] == "approve"`. Existing fixtures to update: add `auto_action=None` to the `REQUEST` stand-in of `tests/test_mcp_events_payload.py` (~line 14), and declare `auto_action` in the `expected["payloadSchema"]` of `test_complete_catalog_matches_authoritative_spec_json` (`tests/test_mcp_events_catalog.py` ~259-283), next to `auto_deny_at`.
- [ ] **Step 2: Run, expect FAIL** — `cd /home/twidi/dev/twicc-poc && timeout -k 5 600 uv run pytest tests/test_pending_question.py tests/test_mcp_events_payload.py tests/test_mcp_events_catalog.py -q -p no:cacheprovider`.
- [ ] **Step 3: Implement** the serializers and the docs; bump `plugin.json` by one patch (re-read the current value first).
- [ ] **Step 4: Run, expect PASS** — same command.
- [ ] **Step 5: Commit** — `feat(cli): report the auto action of an armed request`

---

### Task 7: The settings block

**Files:**
- Modify: `frontend/src/constants.js` (`SYNCED_SETTINGS_KEYS`), `frontend/src/stores/settings.js` (state, `SETTINGS_VALIDATORS`, getters, setters, sync payload — follow `autoUnpinOnArchive` at lines ~110, ~181, ~396, ~669, ~1343), `frontend/src/components/app/SettingsPopover.vue` (Providers section, after the "Default provider for new sessions" `setting-group`, ~line 1611), `frontend/src/i18n/locales/*.json`
- Modify also: `frontend/src/utils/autoDeny.js` (the allowed values and `approvalDelayLabel`, moved here from the countdown task so this block is complete on its own)
- Test: `frontend/src/utils/autoDeny.test.js` (behavior: the values and the label); `frontend/src/stores/approvalTimeoutSetting.test.js` (source-regex, the style of `showProviderIconsSetting.test.js`: `settings.js` cannot be imported in Node)

**Interfaces:**
- Produces, in `frontend/src/utils/autoDeny.js` (pure, no i18n import): `APPROVAL_TIMEOUT_ACTIONS = ['deny', 'approve', 'wait']`, `APPROVAL_TIMEOUT_SECONDS = [30, 60, 120, 180, 300, 600, 900, 1800, 3600]`, `isApprovalTimeoutAction(v)`, `isApprovalTimeoutSeconds(v)` (number in the list; strings refused), and `approvalDelayLabel(seconds, t)` → `t('settings.providers.approvalTimeout.delaySeconds', { count }, count)` for `seconds < 60`, `…delayHours` when `seconds % 3600 === 0`, else `…delayMinutes` with `count = seconds / 60`. Plural keys (English): "{count} second | {count} seconds", "{count} minute | {count} minutes", "{count} hour | {count} hours".
- Produces in the store: state `approvalTimeoutAction`, `approvalTimeoutSeconds` (initial `null`, backend default applies); `SETTINGS_VALIDATORS` use the two predicates above; getters `getApprovalTimeoutAction` / `getApprovalTimeoutSeconds`; setters `setApprovalTimeoutAction(value)` / `setApprovalTimeoutSeconds(value)` ignore invalid values; both keys in `SYNCED_SETTINGS_KEYS` and in the sync payload. The delay select's change handler passes `Number(event.target.value)` (a `wa-select` value is a string).
- UI (spec §3.3): a `wa-divider`, then one `setting-group` with: the action `wa-select` (three options, each with its description), the delay `wa-select` (nine options, labels from `approvalDelayLabel`), `disabled` when the action is `wait`, and a help line. i18n keys under `settings.providers.approvalTimeout.*` (English):
  - `label`: "When an approval request gets no answer"
  - `action.deny`: "Deny" / `action.denyDescription`: "The agent gets a refusal and continues with another way."
  - `action.approve`: "Approve" / `action.approveDescription`: "The action runs. The provider judged it potentially dangerous."
  - `action.wait`: "Wait" / `action.waitDescription`: "The request waits for an answer, with no time limit."
  - `delay.label`: "After"
  - `help`: "Applies to the dangerous actions that Claude asks about in bypass permissions mode and Codex in YOLO mode. Questions always wait for you."

- [ ] **Step 1: Write the failing tests**

```js
// frontend/src/utils/autoDeny.test.js
const t = (key, params, count) => `${key.split('.').pop()}:${count}`

test('approval timeout values accept only the spec lists', () => {
    for (const v of ['deny', 'approve', 'wait']) assert.equal(isApprovalTimeoutAction(v), true)
    for (const v of ['approuve', '', null, true]) assert.equal(isApprovalTimeoutAction(v), false)
    for (const v of [30, 120, 3600]) assert.equal(isApprovalTimeoutSeconds(v), true)
    for (const v of [45, '120', null, true, 0]) assert.equal(isApprovalTimeoutSeconds(v), false)
})

test('approvalDelayLabel picks seconds, minutes or hours', () => {
    assert.equal(approvalDelayLabel(30, t), 'delaySeconds:30')
    assert.equal(approvalDelayLabel(120, t), 'delayMinutes:2')
    assert.equal(approvalDelayLabel(1800, t), 'delayMinutes:30')
    assert.equal(approvalDelayLabel(3600, t), 'delayHours:1')
})
```

`approvalTimeoutSetting.test.js` (source-regex): both keys appear in `SYNCED_SETTINGS_KEYS` (`constants.js`), the store declares both state fields, and its validators reference `isApprovalTimeoutAction` / `isApprovalTimeoutSeconds`.
- [ ] **Step 2: Run, expect FAIL** — `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/autoDeny.test.js src/stores/approvalTimeoutSetting.test.js`.
- [ ] **Step 3: Implement** `autoDeny.js` additions, store, constants, the block and the i18n keys (including the three delay plural keys) in the five catalogs.
- [ ] **Step 4: Run, expect PASS** — `cd /home/twidi/dev/twicc-poc/frontend && timeout -k 5 900 npm test && timeout -k 5 600 npm run lint:i18n`.
- [ ] **Step 5: Commit** — `feat(settings): choose the approval timeout action and delay`

---

### Task 8: Action-aware countdown and tooltip

**Files:**
- Modify: `frontend/src/utils/autoDeny.js` (remove `AUTO_DENY_DELAY_SECONDS`; add `autoDenyTextKeys`; `withoutAutoDenyKeys` also drops `auto_action`), `frontend/src/utils/autoDeny.test.js`, `frontend/src/components/message/PendingRequestForm.vue` (~lines 18, 174-217, 285-314), `frontend/src/i18n/locales/*.json`
- Test: `frontend/src/utils/autoDeny.test.js`

**Interfaces:**
- Consumes: `approvalDelayLabel` (the settings-block task).
- Produces in `autoDeny.js`: `export function autoDenyTextKeys(isCodex, action)` → `{ countdown, pending, hint }`, the i18n keys for the label "… in {remaining}", the `0:00` label and the tooltip: `action === 'approve'` → `session.pending.autoApproveIn`, `session.pending.autoApproving`, `session.pending.autoApproveHint` (+`Codex` suffix when `isCodex`); any other action → the deny keys `autoDenyIn`, `autoDenying`, `autoDenyHint` (+`Codex`).
- `withoutAutoDenyKeys` drops `auto_action` too (the draft hash ignores it, spec §5.4). `auto_deny_delay_seconds` stays hashed (fixed for the request's life).
- `PendingRequestForm.vue` uses `autoDenyTextKeys(provider.value === PROVIDER.CODEX, pendingRequest.auto_action)` for the three texts; the tooltip gets `{delay}` = `approvalDelayLabel(pendingRequest.auto_deny_delay_seconds, t)`. The two existing hint keys change from `{count}` minutes to `{delay}` in all five catalogs. English:
  - `autoApproveIn`: "Auto-approve in {remaining}"; `autoApproving`: "Auto-approving…"
  - `autoDenyHint`: "Bypass permissions mode: this request is denied automatically when nobody answers within {delay}."
  - `autoDenyHintCodex`: "YOLO mode: this request is denied automatically when nobody answers within {delay}."
  - `autoApproveHint`: "Bypass permissions mode: this request is approved automatically when nobody answers within {delay}."
  - `autoApproveHintCodex`: "YOLO mode: this request is approved automatically when nobody answers within {delay}."

- [ ] **Step 1: Write the failing tests** (`autoDeny.test.js`; replace the `AUTO_DENY_DELAY_SECONDS` import)

```js
test('autoDenyTextKeys picks the texts by provider and action', () => {
    assert.deepEqual(autoDenyTextKeys(false, 'deny'), {
        countdown: 'session.pending.autoDenyIn', pending: 'session.pending.autoDenying', hint: 'session.pending.autoDenyHint' })
    assert.deepEqual(autoDenyTextKeys(true, 'approve'), {
        countdown: 'session.pending.autoApproveIn', pending: 'session.pending.autoApproving', hint: 'session.pending.autoApproveHintCodex' })
    assert.equal(autoDenyTextKeys(true, undefined).hint, 'session.pending.autoDenyHintCodex')
})

test('withoutAutoDenyKeys drops auto_action but keeps the delay', () => {
    const request = { request_id: 'r', auto_deny_in_seconds: 3, autoDenyDeadlineMs: 9, auto_action: 'approve', auto_deny_delay_seconds: 30 }
    assert.deepEqual(withoutAutoDenyKeys(request), { request_id: 'r', auto_deny_delay_seconds: 30 })
})
```

- [ ] **Step 2: Run, expect FAIL** — `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/autoDeny.test.js`.
- [ ] **Step 3: Implement** `autoDeny.js`, the component and the i18n keys in the five catalogs.
- [ ] **Step 4: Run, expect PASS** — `cd /home/twidi/dev/twicc-poc/frontend && timeout -k 5 900 npm test && timeout -k 5 600 npm run lint:i18n`; `grep -rn "AUTO_DENY_DELAY_SECONDS" frontend/src` → no hit.
- [ ] **Step 5: Commit** — `feat(frontend): show the auto action and delay of an armed request`

---

### Task 9: Full checks and manual validation

- [ ] **Step 1:** `cd /home/twidi/dev/twicc-poc && uvx ruff check <every touched Python file> && timeout -k 5 3600 uv run pytest -q -p no:cacheprovider` → no new failure (report pre-existing ones, do not fix them); `cd frontend && timeout -k 5 900 npm test` → pass.
- [ ] **Step 2:** Ask the owner to restart the backend (reserved), and wait.
- [ ] **Step 3:** Manual validation, spec §8.2, with the cheapest models (Claude `sonnet` + `low`, Codex `gpt-luna` + `low`), dangerous `rm -f` on a scratch file, settings changed in the UI:
  1. `deny` + 30 s: denied after 30 s; the agent continues.
  2. `approve` + 30 s: the command runs after 30 s; the countdown reads "Auto-approve in …"; the tooltip names the action and "30 seconds".
  3. `approve`, soft interrupt during the wait: the command does not run (regression check).
  4. `wait`: no countdown; the request waits; the delay select is disabled.
  5. Codex, `wait`: soft interrupt during a main-thread request: the form disappears at once and the session returns to the user turn.
  6. `cd /home/twidi/dev/twicc-poc && uv run twicc settings set approvalTimeoutAction approve` is refused with the human-only reason.
  Report each result; stop at the first failure. Archive and hide the test sessions afterwards.
