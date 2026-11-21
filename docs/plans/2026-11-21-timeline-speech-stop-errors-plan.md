# Error Stops in Timeline Speech Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A turn that stops on an error writes the category of that error on its `turn.ended` row (`stop_error`), both timeline speech readers (web and native/Android) announce it with one fixed, translated sentence per category, and the timeline display shows it as an error.

**Architecture:** The category is computed by pure mappers (`src/twicc/providers/stop_errors.py`) in the agents, noted for the open turn, and frozen into the immutable `CompletionSnapshot` when the controller closes the turn. Every later write of the `turn.ended` row (snapshot queue, publication retry, DEAD reconcile) reads it from that snapshot. A process-wide "backend stop requested" flag (`src/twicc/backend_stop.py`) plus the provider exit status withhold the crash category for an external stop. The readers reuse the waits pattern: one pure description in Python and JS (`stop_speech.py`, `stopSpeech.js`, parity test), an "unhandled" facts function and endpoint read at selection, fixed-text rows that move no watermark.

**Tech Stack:** Django 6 (SQLite), pytest + pytest-asyncio, uvicorn 0.54, claude-agent-sdk 0.2.184, vendored `openai_codex`, Vue 3 + Pinia, vue-i18n flat-key catalogs, frontend tests with `node --test` (`node:test` + `node:assert/strict`).

**Spec:** `docs/plans/2026-11-21-timeline-speech-stop-errors-spec.md` (binding). Model: the waits spec and plan (`docs/plans/2026-11-21-timeline-speech-waits-spec.md`, `docs/plans/2026-11-21-timeline-speech-waits-plan.md`), whose implementation this plan mirrors (`wait_speech.py`, `wait_speech_facts.py`, `waitSpeech.js`, the wait branches of `native_timeline.py` and `timelineSpeech.js`). Read the spec first.

## Global Constraints

- Field: `TurnEndedData.stop_error: str | None = None`, stored only when set (`validate_data` drops it when `None`). `SCHEMA_VERSION` 9 → 10. No migration (payload key only).
- Categories (spec §5.1), in this order everywhere: `auth`, `limit`, `unavailable`, `context`, `refused`, `provider`, `crash`.
- `stop_error` is set only when the turn outcome is `provider_error`, except for an external stop (spec §5.5). `normal` and `ended` turns never carry it.
- External stop (spec §5.5): the backend-stop flag is set, **or** the provider exit status is `0`, `-15`, `-2`, `-1`, `143`, `130`, `129`, **or** `kill_reason == "shutdown"`. A requested stop is no crash either: `_stop_requested` set, or a `kill_reason` already set that is not a crash reason (crash reasons: `error`, `auth_required`, `startup-failed`, `agent-start-failed`); this covers `DELIBERATE_STOP_REASONS` (`manual`, `force`, `archived`, `src/twicc/agent/states.py:57`) and `apply-settings`, whose `SIGKILL` fallback (`_kill_system_process`) would otherwise read as a crash. `SIGKILL`, `SIGSEGV`, `SIGABRT`, any other non-zero status and an unknown status stay crashes. The status is read before TwiCC closes or terminates the provider process, and before the agent overwrites `kill_reason`. Wait for it at most **1 second** (`EXIT_STATUS_WAIT_SECONDS = 1.0`), only when the stream or the transport reports that the process ended, never blocking the event loop. After that wait, the crash path re-checks the agent: if it became `DEAD`, got `_stop_requested`, or its `kill_reason` changed during the wait, it returns without any change (another path owns the death).
- The check runs once, when the agent classifies the stop. A row write (retry included) never checks again.
- Read rule (spec §6): `turn.ended` with `data.stop_error` a non-empty string, not handled (no `turn.started` of the same `session_id` with a higher `id`, checked at **selection**), and the session visible. An unknown non-empty value reads the `provider` sentence. `process.ended` is never read.
- A stop found handled leaves the queue **without being consumed** and without a sentence. A started reading is never interrupted. The handled check is separate from the open-wait check; the open-wait check runs for wait rows only.
- Stop rows are fixed-text rows: no summary, read in both modes, kept pending in final-only mode, restored by `pending_event_ids`. A stop reading moves **no** watermark (native `started`, web `rememberStart`, Android checkpoint through the existing candidate mark `"wait": True`).
- Sentences: catalog prefix `session.timelineSpeech.stop.`; wire keys in `wait_texts`: `stopAuth`, `stopLimit`, `stopUnavailable`, `stopContext`, `stopRefused`, `stopProvider`, `stopCrash`. No slot. No new `listen` field. No Android change, no APK.
- All UI text through i18n in the 5 catalogs `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`, following `docs/i18n-glossary.md` and the register: fr "vous", es "tú", de "du", pt-BR "você". New keys stay together, in the same order and at the same anchor in every catalog.
- The CLI/MCP documentation lists no payload field of `turn.ended` (checked: `src/twicc/agent/plugin/twicc/skills/twicc-timeline/SKILL.md`, `SKILLS-AND-CLI.md`, `src/twicc/mcp/descriptions.py`). No doc change, so no plugin version bump.
- `orjson`, never stdlib `json`. `NamedTuple` for immutable data. Write `TimelineEvent` rows only through `record_event` / `record_event_sync`. Keep the names `record_logical_turn_boundary` and the `BaseAgentManager` methods: the owner's untracked `src/twicc/runtime_diagnostics.py` times them by name.
- Agent helpers read new attributes with `getattr(self, name, default)`: some tests build agents with `object.__new__` / `CodexAgent.__new__` (for example `tests/test_codex_provider_errors.py:130`).
- Python: `cd /home/twidi/dev/twicc-poc && uv run pytest <files> -q`. Lint: `cd /home/twidi/dev/twicc-poc && uvx ruff check <files>`. Frontend: `cd /home/twidi/dev/twicc-poc/frontend && node --test <files>`, then `npm test`. Never Vitest. Never a bare `python` or `pytest`.
- Never run `migrate`, `devctl.py`, `npm install`/`npm ci`, `uv add`. Never an APK build.
- Do not write the CHANGELOG (explicit request only).
- Git: one commit per task. Stage each file by explicit path. Never `git add -A`, `git add .`, `git stash`, `git checkout -- <path>`, `git restore`, `git reset --hard`, `git clean`, `git add -p`. The checkout is shared with the owner. **Rule: never stage a file or a hunk you did not write.** When this plan was written, `git status` showed the owner's modified `README.md` and `src/twicc/cli/run.py` (temporary diagnostics: `run_server` split into a wrapper and `_run_server`) and untracked `docs/plans/2026-07-18-shared-artifact-import-design.md`, `docs/plans/2026-07-18-telemetry-dashboard-design.md`, `docs/plans/2026-10-26-session-timeline-followups.md`, `docs/plans/2026-10-27-test-suite-speedup-handoff.md`, the spec, this plan, `src/twicc/runtime_diagnostics.py`, `tests/test_runtime_diagnostics.py`. That list can change: run `git status --short` before each commit. A file that holds both your hunks and foreign hunks is staged hunk by hunk (Task 2, Step 5 gives the method). The spec and this plan are committed only when the owner asks.
- Commit trailer, last line of every message: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A backend stop or restart while a turn runs** (the group `SIGTERM` reaches the CLI or the app-server before TwiCC sets `kill_reason`): no `stop_error`, no reading. Task 2 test `test_the_server_marks_the_backend_stop_before_uvicorn_handles_the_signal`; Task 4 test `test_a_cli_ended_by_a_stop_signal_records_no_stop_error`; Task 6 tests `test_an_app_server_ended_by_a_stop_signal_is_no_crash` and `test_a_transport_close_after_the_backend_stop_flag_is_no_crash`.
2. **A category lost on a publication retry, or changed by the next turn of a live agent**: the retried row keeps the category of its own turn. Task 3 test `test_a_stop_category_survives_a_publication_retry_and_the_next_turn`.
3. **A stop the user already retried** (a new `turn.started` of the same session before the reader reaches the row), and a new turn of **another** session that must not hide it. Task 8 test `test_unhandled_stops_compares_ids_per_session`; Task 9 tests `test_a_stop_retried_before_its_selection_is_dropped_not_consumed`, `test_a_new_turn_of_another_session_does_not_handle_a_stop`; Task 10 test `a stop retried before its selection is dropped without being consumed`.
4. **An unknown or malformed provider value** (a new CLI `error` string, a number, a list, a string status, `True` as a status, an unknown Codex object): never an exception, the next rule, finally `provider`. Task 1 test `test_unknown_and_malformed_values_never_raise`; Task 7 parity cases `future`, `empty`, `number`, `list`, `proto`.
5. **A stopped turn with nothing inside it** (the API error comes before any message): the rail keeps it. Task 11 test `a stopped turn is kept even with nothing inside`.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/twicc/providers/stop_errors.py` (new) | pure category mappers: HTTP status rule, Claude, Codex. Django-free (imported by compute workers) |
| `src/twicc/backend_stop.py` (new) | process-wide backend-stop flag, external exit status rule, bounded non-blocking exit status wait |
| `src/twicc/cli/run.py` | stop-aware `uvicorn.Server` subclass built at call time; the `request_shutdown` closure marks the flag (anchored by symbol: the owner's diagnostics may split `run_server`) |
| `tests/conftest.py` | autouse reset of the backend-stop flag |
| `src/twicc/core/timeline.py` | `TurnEndedData.stop_error`, drop when `None`, `SCHEMA_VERSION = 10` |
| `src/twicc/agent/completion_types.py`, `src/twicc/agent/completion.py` | `CompletionSnapshot.stop_error`; `terminate(..., stop_error=)` |
| `src/twicc/agent/base_agent.py` | note the category for the open turn, default classification, crash rule |
| `src/twicc/agent/timeline_hooks.py` | write `stop_error` on the `turn.ended` row from the snapshot |
| `src/twicc/providers/claude_code/agent/agent.py` | Claude SDK categories and crash paths |
| `src/twicc/providers/live_sync.py`, `src/twicc/providers/claude_code/compute.py`, `src/twicc/providers/claude_code/agent/hybrid/agent.py` | hybrid observation carries the category to the closing turn |
| `src/twicc/providers/codex/agent/agent.py` | Codex categories, app-server crash (spec §5.4) |
| `src/twicc/tts/stop_speech.py` (new), `frontend/src/utils/timeline/stopSpeech.js` (new) | pure description: read rule, key, English texts, wire keys |
| `src/twicc/tts/wait_speech_facts.py`, `src/twicc/tts/stop_speech_facts.py` (new) | shared "no later row" rule; `unhandled_stops` |
| `src/twicc/tts/views.py`, `src/twicc/urls.py` | `GET /api/tts/stop-speech/` |
| `src/twicc/tts/native_timeline.py` | native reader reads stops |
| `frontend/src/stores/timelineSpeech.js` | web reader reads stops; stop sentences merged into `waitTexts` |
| `frontend/src/utils/timeline/describeEvent.js`, `frontend/src/utils/timeline/rows.js`, `frontend/src/components/timeline/TimelineTurnLine.vue` | display |
| `src/twicc/core/services/timeline_filters.py` | "Waits and problems" lists stopped turns |
| `frontend/src/i18n/locales/*.json` | `backend.codex.appServerClosed`, 7 speech keys, 9 display keys |
| `frontend/public/help/{,fr/,de/,es/,pt-BR/}timeline-speech.md` | help paragraph |

### Decisions this plan locks

- **The category lives on the closing snapshot.** `CompletionSnapshot` gets an 8th field `stop_error: str | None = None`, set only by `CompletionController.terminate(..., stop_error=)` and only for `provider_error`. Every writer of `turn.ended` already receives that snapshot: the snapshot queue (`_completion_drain_snapshots` → `_persist_completion`), the publication retries (`_completion_pending_publications`), the DEAD reconcile (`_reconcile_dead_completion_admitted` uses `completion_controller.snapshot()`). So `base_manager.py` needs **no change**, and a next turn gets a new snapshot. This is the strongest form of "bound to the turn" (spec §5.3).
- **One note slot, keyed by turn id.** Before a close, the agent calls `_completion_note_stop_error(category)`; it binds `(open turn id, category)`. `_completion_terminate` consumes it through `_completion_take_stop_error(outcome)`. A note for another turn id is ignored. `None` as a noted value means "withheld" (external stop).
- **Default classification at the close.** A `provider_error` close with no note for its turn is classified then: `_crash_stop_error(None)` → `"crash"`, or `None` for an external or requested stop (Requested stops below). This covers "any other path" of spec §5.2 (hybrid first paste failure, future paths).
- **Classify before overwriting `kill_reason`.** Claude and Codex `_handle_error` set `self.kill_reason = kill_reason` (`agent.py:2941`, Codex `agent.py:3282`). The crash note runs first, so a `kill_reason == "shutdown"` set by the manager is still seen.
- **The ending decision payload keeps its shape.** `base_agent.py:707` builds `"snapshot": {**snapshot._asdict(), ...}`: drop `stop_error` there (an open snapshot never has one). `timeline_decisions._snapshot` rebuilds positionally and stays unchanged.
- **Mappers in `twicc.providers` (empty package `__init__`)**, so `compute.py` can import them in a compute worker. The hybrid observation carries the **category** (`CompletionObservation.stop_error: str = ""`), not the raw fields. The Codex mapper accepts the SDK model (`model_dump(mode="json", by_alias=True)`) or its JSON form.
- **Backend-stop flag in `twicc/backend_stop.py`** (stdlib only, no Django). `run.py` builds the server with a module-level factory `_stop_aware_server(config)`. The factory reads `uvicorn.Server` **at call time** and defines the subclass on it (no module-level or cached subclass): `tests/test_title_auto_task.py:569` monkeypatches `uvicorn.Server` with a fake, and a subclass of the real class would bypass it and hang that test. `run.py` references are by symbol, never by line: the owner's temporary diagnostics split `run_server` into a wrapper and `_run_server`.
- **Requested stops are no crash.** `_crash_stop_error` returns `None` for `_stop_requested` and for a `kill_reason` already set that is not a crash reason (`_CRASH_KILL_REASONS = {"error", "auth_required", "startup-failed", AGENT_START_FAILED_KILL_REASON}` in `base_agent.py`). At the default close the `kill_reason` is the one the dying path set (`error`, `startup-failed`): those stay crashes.
- **No reentrancy across the status wait.** Claude and Codex `_handle_error` and the Codex transport-close path had no `await` before `_transition_to_dead()`; the status wait adds one (up to 1 s). During it, the Claude message loop can raise its own `ProcessError`, or `interrupt_or_kill("manual" | "apply-settings")` can set a deliberate `kill_reason`. So each crash path reads `kill_reason` before the wait and, after it, returns without changing anything when `self.state == AgentState.DEAD`, `self._stop_requested`, or `self.kill_reason` differs from the value read before.
- **Exit status reading.** Codex: `subprocess.Popen.poll()` of the app-server (`_app_server_process()`, the same private path as `get_pid`, `agent.py:3294`). Claude: `exc.exit_code` of a `ProcessError`, else the transport process `returncode` (`_cli_process()`, the path of `get_pid`, `agent.py:400`). Wait (poll every 0.05 s with `asyncio.sleep`, at most `EXIT_STATUS_WAIT_SECONDS`) only when the error says the process ended: a Codex `TransportClosedError` whose text starts with `Codex process closed stdout` (`src/openai_codex/client.py:909-911`), or a Claude `CLIConnectionError` whose text names a terminated process or stdin (`terminated process`, `process that exited`, `process stdin`: `claude_agent_sdk/_internal/transport/subprocess_cli.py` `write`). Any other error (`Turn subscription closed`, `Failed to start Claude Code`, `Not connected`, a TwiCC bug) reads the status once. No process handle → `None` at once. Codex polls only a real `subprocess.Popen` (`_app_server_process` checks `isinstance`); tests override `_app_server_process` itself.
- **Facts: a separate function and endpoint**, `stop_speech_facts.unhandled_stops` and `GET /api/tts/stop-speech/` (`{"event_id", "unhandled"}`), not an extension of the wait-speech endpoint: spec §7 requires a check separate from the open-wait check, and one response shape per row kind keeps both readers' branches plain. The two-query rule is the same as `open_waits` with other kinds: extract it into `wait_speech_facts.without_later_row(cited_kind, later_kind, event_ids)` and call it from both. Same id parser (`peer_speech_facts.parse_request`, 100 ids).
- **Queue marks.** Web entries get `stop: true` (never `wait: true`: the drain's wait branch runs the open-wait check). `rememberStart` skips the watermark for `wait || stop`. Native: the candidate frame carries `'wait': True` and `self.selected['wait']` is true for a wait row **or** a stop row; the open-wait branch of `_select` stays `is_wait_speech_row` only.
- **Native protocol: no change.** `_speech_texts` (`native_protocol.py:61`) already accepts any `[A-Za-z]{1,64}` key; 13 + 7 = 20 ≤ `MAX_PEER_TEXTS` (64). A test pins it.
- **Android: no change.** `NativeTtsBridge.kt:76-84` keeps any letters-only key of `waitTexts` (≤ 64 entries, ≤ 1024 chars); `TtsState.kt:366` and `:399` skip the checkpoint for a candidate with `"wait": true`; `versionName = "0.5.35"` (`android/app/build.gradle.kts:31`).
- **Display.** The view model gets `stopped: boolean`. The plain row uses icon `power-off` (the only `process.ended` icon, `describeEvent.js:168`; "Crashed" is that icon with severity `danger`), severity `danger`, tag `session.timeline.stopError.<key>` where `<key>` is `stopSpeechKey(event)` (an unknown value shows "Provider error", like the reading). The rail renders the tags only for a stopped turn. The server problem condition is `kind = turn.ended AND reason <> '' AND data has key stop_error` (the only writer stores non-empty categories; a stopped turn always has `reason = kill_reason or "error"`).
- **Legacy unmanaged boundaries** (`_managed_specs`, `timeline_hooks.py:103`) carry no category: every live agent is managed.

---

### Task 1: Pure stop categories

**Files:**
- Create: `src/twicc/providers/stop_errors.py`
- Test: `tests/test_stop_errors.py` (new)

**Interfaces:**
- Produces (module `twicc.providers.stop_errors`, stdlib only):
  - `STOP_ERROR_CATEGORIES: tuple[str, ...] = ("auth", "limit", "unavailable", "context", "refused", "provider", "crash")`
  - `CRASH = "crash"`
  - `http_status_stop_error(status: object) -> str` — `401`, `403` → `auth`; `429` → `limit`; `500`–`599` (529 included) → `unavailable`; any other `400`–`499` → `refused`; anything else (absent, not an `int`, a `bool`, `302`, `600`) → `provider`.
  - `claude_stop_error(error: object, *, api_error_status: object = None, api_error: object = None) -> str` — spec §5.2 Claude table, first match wins; a non-string or unknown `error` falls to `http_status_stop_error(api_error_status)`.
  - `codex_stop_error(info: object, *, unauthorized: bool = False) -> str` — `info` is a `CodexErrorInfo` model (normalized with `info.model_dump(mode="json", by_alias=True)` when it has `model_dump`; a failing dump counts as absent), an enum or string value, a one-key dict object variant, or `None`. Spec §5.2 Codex table, first match wins; `unauthorized=True` gives `auth` first.

Tables as data (sets of exact strings), not nested ifs:

| Claude `error` | Category |
|---|---|
| `authentication_failed`, `oauth_org_not_allowed`, `verification_required`, `cloud_credential_error` | `auth` |
| `rate_limit`, `billing_error` | `limit` |
| `overloaded`, `server_error` | `unavailable` |
| `invalid_request` with `api_error == "message_over_context_limit"` | `context` |
| `invalid_request`, `model_not_found`, `account_on_hold` | `refused` |
| `max_output_tokens` | `provider` |
| `unknown`, absent, other | HTTP status rule |

| Codex value | Category |
|---|---|
| `unauthorized` (or `unauthorized=True`) | `auth` |
| `usageLimitExceeded`, `rateLimitExceeded`, `sessionBudgetExceeded` | `limit` |
| `serverOverloaded`, `internalServerError`, `flexUnavailable`, `policyCapacityUnavailable` | `unavailable` |
| `contextWindowExceeded` | `context` |
| `badRequest`, `modelNotFound`, `cyberPolicy`, `misalignmentPolicyViolation`, `inferenceHookDenied`, `tooManyDenials` | `refused` |
| one-key dict whose inner dict has an `int` (not `bool`) `httpStatusCode` | HTTP status rule |
| one-key dict `httpConnectionFailed`, `responseStreamConnectionFailed`, `responseStreamDisconnected`, `responseTooManyFailedAttempts` without a usable status (its body absent, not a dict, or without an `int` status) | `unavailable` |
| `threadRollbackFailed`, `sandboxError`, `activeTurnNotSteerable`, `other`, absent, other | `provider` |

- [ ] **Step 1: Write the failing tests**

`tests/test_stop_errors.py` (pure, no DB):

```python
import pytest
from openai_codex.generated.v2_all import CodexErrorInfo, CodexErrorInfoValue
from twicc.providers.stop_errors import (
    STOP_ERROR_CATEGORIES, claude_stop_error, codex_stop_error, http_status_stop_error,
)

def test_the_categories_are_the_seven_of_the_spec():
    assert STOP_ERROR_CATEGORIES == ("auth", "limit", "unavailable", "context", "refused", "provider", "crash")

@pytest.mark.parametrize(("error", "category"), [
    ("authentication_failed", "auth"), ("oauth_org_not_allowed", "auth"), ("verification_required", "auth"),
    ("cloud_credential_error", "auth"), ("rate_limit", "limit"), ("billing_error", "limit"),
    ("overloaded", "unavailable"), ("server_error", "unavailable"), ("invalid_request", "refused"),
    ("model_not_found", "refused"), ("account_on_hold", "refused"), ("max_output_tokens", "provider"),
    ("unknown", "provider"),
])
def test_every_claude_cli_value_maps_to_its_category(error, category):
    assert claude_stop_error(error) == category

def test_a_context_overflow_needs_the_api_error_marker():
    assert claude_stop_error("invalid_request", api_error="message_over_context_limit") == "context"
    assert claude_stop_error("invalid_request", api_error="something_else") == "refused"
    assert claude_stop_error("rate_limit", api_error="message_over_context_limit") == "limit"

@pytest.mark.parametrize(("error", "status", "category"), [
    ("unknown", 529, "unavailable"), (None, 401, "auth"), (None, 403, "auth"), ("future_value", 429, "limit"),
    ("unknown", 500, "unavailable"), (None, 599, "unavailable"), (None, 404, "refused"), (None, 400, "refused"),
    (None, 302, "provider"), (None, 600, "provider"), (None, None, "provider"),
])
def test_the_http_status_rule_applies_to_unknown_and_absent_errors(error, status, category):
    assert claude_stop_error(error, api_error_status=status) == category

def test_a_known_claude_value_wins_over_the_status():
    assert claude_stop_error("rate_limit", api_error_status=500) == "limit"

@pytest.mark.parametrize(("value", "category"), [
    ("unauthorized", "auth"), ("usageLimitExceeded", "limit"), ("rateLimitExceeded", "limit"),
    ("sessionBudgetExceeded", "limit"), ("serverOverloaded", "unavailable"), ("internalServerError", "unavailable"),
    ("flexUnavailable", "unavailable"), ("policyCapacityUnavailable", "unavailable"),
    ("contextWindowExceeded", "context"), ("badRequest", "refused"), ("modelNotFound", "refused"),
    ("cyberPolicy", "refused"), ("misalignmentPolicyViolation", "refused"), ("inferenceHookDenied", "refused"),
    ("tooManyDenials", "refused"), ("threadRollbackFailed", "provider"), ("sandboxError", "provider"),
    ("other", "provider"), (None, "provider"),
])
def test_every_codex_error_info_value_maps_to_its_category(value, category):
    assert codex_stop_error(value) == category
    if value is not None:
        assert codex_stop_error(CodexErrorInfo.model_validate(value)) == category

def test_every_codex_enum_member_is_in_the_table():
    # A new SDK value must be classified on purpose: it reads "provider" until then.
    known = {member.value for member in CodexErrorInfoValue}
    assert known == {"contextWindowExceeded", "sessionBudgetExceeded", "usageLimitExceeded", "rateLimitExceeded",
                     "flexUnavailable", "serverOverloaded", "modelNotFound", "policyCapacityUnavailable",
                     "cyberPolicy", "misalignmentPolicyViolation", "tooManyDenials", "internalServerError",
                     "unauthorized", "badRequest", "threadRollbackFailed", "sandboxError", "other"}

@pytest.mark.parametrize(("value", "category"), [
    ({"httpConnectionFailed": {"httpStatusCode": 503}}, "unavailable"),
    ({"responseStreamConnectionFailed": {"httpStatusCode": 401}}, "auth"),
    ({"responseStreamDisconnected": {"httpStatusCode": 429}}, "limit"),
    ({"responseTooManyFailedAttempts": {"httpStatusCode": 400}}, "refused"),
    ({"httpConnectionFailed": {"httpStatusCode": None}}, "unavailable"),
    ({"responseStreamDisconnected": {}}, "unavailable"),
    ({"activeTurnNotSteerable": {"turnKind": "review"}}, "provider"),
])
def test_codex_object_variants_use_their_status_or_are_unavailable(value, category):
    assert codex_stop_error(value) == category
    assert codex_stop_error(CodexErrorInfo.model_validate(value)) == category

def test_the_unauthorized_check_wins():
    assert codex_stop_error("other", unauthorized=True) == "auth"
    assert codex_stop_error({"httpConnectionFailed": {"httpStatusCode": 503}}, unauthorized=True) == "auth"

def test_unknown_and_malformed_values_never_raise():
    for error in (5, ["rate_limit"], {"a": 1}, True, "constructor", "toString", ""):
        assert claude_stop_error(error) == "provider"
    for status in ("429", True, 4.29, -1, [429]):
        assert http_status_stop_error(status) == "provider"
        assert claude_stop_error("unknown", api_error_status=status) == "provider"
    for info in (5, [], {"a": 1}, {"a": 1, "b": 2}, "futureValue", "constructor"):
        assert codex_stop_error(info) == "provider"
    # A connection variant with a malformed body has no usable status: still a connection failure.
    assert codex_stop_error({"httpConnectionFailed": "x"}) == "unavailable"
    assert codex_stop_error({"httpConnectionFailed": {"httpStatusCode": "503"}}) == "unavailable"
    assert codex_stop_error({"httpConnectionFailed": {"httpStatusCode": True}}) == "unavailable"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_stop_errors.py -q`
Expected: FAIL (`ModuleNotFoundError: twicc.providers.stop_errors`).

- [ ] **Step 3: Implement `src/twicc/providers/stop_errors.py`**

Module doc: spec §5.1 and §5.2, "pure, stdlib only: compute workers import it", the callers (the three agents, `ClaudeCodeSessionCompute.extract_completion_observations`). Frozensets per table line; a string lookup only after `isinstance(value, str)`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_stop_errors.py -q && uvx ruff check src/twicc/providers/stop_errors.py tests/test_stop_errors.py`
Expected: PASS, no lint error.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/providers/stop_errors.py tests/test_stop_errors.py
git commit -m "feat(timeline): map provider errors to stop categories" -m "<body: pure Claude, Codex and HTTP status mappers of the error stops spec, section 5.2; unknown values fall to provider>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Backend-stop flag and exit status rule

**Files:**
- Create: `src/twicc/backend_stop.py`
- Modify: `src/twicc/cli/run.py`, anchored by symbol (never by line: the owner's temporary diagnostics split `run_server` into a wrapper and `_run_server`, and both shapes must work): the function that builds `uvicorn.Server(config)` (`run_server` at `HEAD`, `_run_server` under the diagnostics), its `request_shutdown` closure, the `import uvicorn` at its top; plus a new module-level factory
- Modify: `tests/conftest.py` (autouse fixture)
- Test: `tests/test_backend_stop.py` (new), `tests/test_title_auto_task.py` (run only)

`src/twicc/cli/run.py` can hold the owner's uncommitted diagnostic hunks. They do not block this task. Never revert, move or stage them: Step 5 stages only this task's hunks.

**Interfaces:**
- Produces (module `twicc.backend_stop`, stdlib only):
  - `EXIT_STATUS_WAIT_SECONDS: float = 1.0` (callers read it through the module, so tests can patch it)
  - `mark_backend_stop_requested() -> None` and `backend_stop_requested() -> bool` over a module-level `threading.Event` named `_STOP_REQUESTED`
  - `is_external_exit_status(status: object) -> bool` — `True` for `0` and for `-s` and `128 + s` with `s` in `signal.SIGTERM`, `signal.SIGINT`, `signal.SIGHUP`; `False` for `None`, a `bool`, a non-`int`, and every other value
  - `async wait_exit_status(read: Callable[[], int | None], *, timeout: float, interval: float = 0.05) -> int | None` — returns `read()` when it is not `None` or `timeout <= 0`; else polls with `await asyncio.sleep(interval)` until a status or `timeout`
- Produces (`twicc.cli.run`): `_stop_aware_server(config) -> uvicorn.Server` — reads `uvicorn.Server` at call time (`import uvicorn` inside the function, then `uvicorn.Server`), defines inside the function a subclass of that class whose `handle_exit(self, sig, frame)` calls `mark_backend_stop_requested()`, then `super().handle_exit(sig, frame)`, and returns an instance built with `config`. No module-level or cached subclass: `tests/test_title_auto_task.py:569` replaces `uvicorn.Server` with a fake. The function that builds `uvicorn.Server(config)` calls `_stop_aware_server(config)` instead, and its `request_shutdown` closure calls `mark_backend_stop_requested()` as its first statement.
- Produces (`tests/conftest.py`): an autouse fixture `fresh_backend_stop_flag(monkeypatch)` that sets `backend_stop._STOP_REQUESTED` to a new `threading.Event()` for every test. Later tasks rely on it and never set the flag without it.

- [ ] **Step 1: Write the failing tests**

`tests/test_backend_stop.py`:

```python
import asyncio
import signal
import threading
import time

import pytest
from twicc import backend_stop
from tests.cli_run_helpers import import_cli_run

# The autouse fixture of tests/conftest.py gives every test a fresh flag.

def test_the_flag_is_process_wide():
    assert not backend_stop.backend_stop_requested()
    thread = threading.Thread(target=backend_stop.mark_backend_stop_requested)
    thread.start()
    thread.join()
    assert backend_stop.backend_stop_requested()

def test_each_test_starts_with_a_clear_flag():
    # Runs after test_the_flag_is_process_wide in file order: the conftest fixture reset the flag.
    assert not backend_stop.backend_stop_requested()

@pytest.mark.parametrize(("status", "external"), [
    (0, True), (-15, True), (-2, True), (-1, True), (143, True), (130, True), (129, True),
    (-9, False), (-11, False), (-6, False), (1, False), (137, False), (139, False), (134, False),
    (None, False), (True, False), ("-15", False),
])
def test_stop_signals_and_a_clean_exit_are_external(status, external):
    assert backend_stop.is_external_exit_status(status) is external

def test_wait_exit_status_returns_at_once_when_known_or_not_waiting():
    reads = []
    def read():
        reads.append(1)
        return None
    assert asyncio.run(backend_stop.wait_exit_status(lambda: -15, timeout=1.0)) == -15
    assert asyncio.run(backend_stop.wait_exit_status(read, timeout=0.0)) is None
    assert reads == [1]

def test_wait_exit_status_polls_without_blocking_the_loop():
    async def scenario():
        values = iter([None, None, -15])
        ticks = []
        async def ticker():
            for _ in range(3):
                ticks.append(1)
                await asyncio.sleep(0.01)
        ticking = asyncio.create_task(ticker())
        assert await backend_stop.wait_exit_status(lambda: next(values), timeout=1.0, interval=0.02) == -15
        # A blocking wait (time.sleep) would leave the ticker at 0 ticks here.
        assert len(ticks) >= 2
        await ticking
        started = time.monotonic()
        assert await backend_stop.wait_exit_status(lambda: None, timeout=0.1, interval=0.02) is None
        assert 0.09 <= time.monotonic() - started < 0.5
    asyncio.run(scenario())

def test_the_server_marks_the_backend_stop_before_uvicorn_handles_the_signal():
    import uvicorn
    run = import_cli_run()
    server = run._stop_aware_server(uvicorn.Config(app=lambda scope, receive, send: None, log_config=None))
    assert isinstance(server, uvicorn.Server)
    server.handle_exit(signal.SIGTERM, None)
    assert backend_stop.backend_stop_requested()
    assert server.should_exit is True

def test_the_factory_subclasses_the_server_class_found_at_call_time(monkeypatch):
    class Fake:
        def __init__(self, config):
            self.config = config
    monkeypatch.setattr("uvicorn.Server", Fake)
    run = import_cli_run()
    server = run._stop_aware_server("config")
    assert isinstance(server, Fake) and server.config == "config"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_backend_stop.py -q`
Expected: FAIL (`ModuleNotFoundError: twicc.backend_stop`, then `AttributeError: _stop_aware_server`).

- [ ] **Step 3: Implement**

- `backend_stop.py`: module doc names spec §5.5 conditions 1 and 2 and why the flag exists (uvicorn's `capture_signals` replaces TwiCC's handler; `handle_exit` runs on the main thread before the loop processes the children's end of stream).
- `run.py`, four edits, all anchored by symbol: (1) the module-level factory `_stop_aware_server(config)`, next to the other module helpers (for example after `_orchestrate_global_search`); it imports `from twicc.backend_stop import mark_backend_stop_requested` itself (inside the factory, next to its `import uvicorn`), so the subclass's `handle_exit` has it; (2) in the function that builds the server, `from twicc.backend_stop import mark_backend_stop_requested` next to its `import uvicorn`; (3) in that function, `server = uvicorn.Server(config)` becomes `server = _stop_aware_server(config)`; (4) `mark_backend_stop_requested()` as the first statement of its `request_shutdown` closure. (`backend_stop` is stdlib-only: a module-level import is also fine; then edits 1 and 2 share it.) Touch nothing of the owner's diagnostic wrapper.
- `tests/conftest.py`: the autouse fixture (Interfaces).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_backend_stop.py tests/test_title_auto_task.py tests/test_timeline_signal.py tests/test_mcp_startup.py -q && uvx ruff check src/twicc/backend_stop.py src/twicc/cli/run.py tests/test_backend_stop.py tests/conftest.py`
Expected: PASS (`tests/test_title_auto_task.py` included: its fake `uvicorn.Server` must still be used), no new lint error.

- [ ] **Step 5: Commit**

Stage the new files and `tests/conftest.py` by path. Then stage `src/twicc/cli/run.py`:

- If `git status --short` showed `src/twicc/cli/run.py` unmodified before this task: `git add src/twicc/cli/run.py`.
- Else (the owner's hunks are there), first run `git diff --cached --quiet -- src/twicc/cli/run.py`. If it exits non-zero (the owner has **staged** content in `run.py`), **stop and report NEEDS_CONTEXT**: never apply over, reset or unstage the owner's staged work. Otherwise stage only this task's hunks, non-interactively: rebuild this task's change on the `HEAD` version and apply that patch to the index.

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/backend_stop.py tests/test_backend_stop.py tests/conftest.py
# Only when run.py holds foreign hunks, and only after `git diff --cached --quiet -- src/twicc/cli/run.py` exited 0:
T=$(mktemp -d) && git show HEAD:src/twicc/cli/run.py > "$T/run.py"
# Apply to "$T/run.py" the same four edits of Step 3 (Edit tool, same symbol anchors: at HEAD the function is run_server):
#   the factory, the import next to `import uvicorn`, the `server =` line, the first line of `request_shutdown`.
diff -u --label a/src/twicc/cli/run.py --label b/src/twicc/cli/run.py <(git show HEAD:src/twicc/cli/run.py) "$T/run.py" > "$T/run.task.patch"
git apply --cached --check "$T/run.task.patch" && git apply --cached "$T/run.task.patch"
git diff --cached -- src/twicc/cli/run.py   # must show only this task's hunks
git diff -- src/twicc/cli/run.py            # must still show the owner's hunks, and none of this task's
git commit -m "feat(agent): flag a backend stop as soon as its signal arrives" -m "<body: process-wide flag set by a uvicorn.Server subclass and request_shutdown; exit status rule of the error stops spec, section 5.5>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

If either check fails (the index of `run.py` held nothing before, as checked above), unstage only that file with `git reset -q -- src/twicc/cli/run.py` (a path reset touches the index only, never the working tree; `git restore` stays forbidden), fix the patch and retry. Never stage, revert or move the owner's hunks.

---

### Task 3: Record the stop category on the turn row

**Files:**
- Modify: `src/twicc/core/timeline.py:14` (`SCHEMA_VERSION`), `:70-77` (`TurnEndedData`), `:306-319` (`validate_data`)
- Modify: `src/twicc/agent/completion_types.py:28-35` (`CompletionSnapshot`)
- Modify: `src/twicc/agent/completion.py:162-179` (`terminate`)
- Modify: `src/twicc/agent/base_agent.py`: `__init__` (next to `_completion_endings`, `:252`), `_completion_terminate` (`:488-499`), the ending payload (`:707`), `_set_state` (`:881-882`, docstring only if needed), new helpers next to `_completion_terminate`
- Modify: `src/twicc/agent/timeline_hooks.py:84-90` (`record_logical_turn_boundary`)
- Test: `tests/test_timeline_stop_errors.py` (new), `tests/test_completion_publication.py`, `tests/test_timeline_question_answers.py:406`

**Interfaces:**
- Consumes: Task 1 `CRASH`; Task 2 `backend_stop.backend_stop_requested`, `backend_stop.is_external_exit_status`.
- Produces:
  - `TurnEndedData.stop_error: str | None = None` (last field; comment: "the category of the error that stopped the turn, spec 2026-11-21 error stops §4; stored only when set").
  - `SCHEMA_VERSION = 10`.
  - `CompletionSnapshot.stop_error: str | None = None` (8th field, after `outcome`).
  - `CompletionController.terminate(outcome: str, now: float, *, stop_error: str | None = None) -> CompletionSnapshot | None` — the closed snapshot carries `stop_error` only when `outcome == "provider_error"`, else `None`.
  - `BaseAgent._completion_note_stop_error(self, category: str | None, *, replace: bool = True) -> None` — binds `(open turn id, category)` in `self._completion_stop_error_note`; no-op when no turn is open (`completion_controller` missing or `not is_open`); `replace=False` keeps an existing note of the same turn.
  - `BaseAgent._crash_stop_error(self, exit_status: int | None = None) -> str | None` — `None` when `backend_stop_requested()`, `is_external_exit_status(exit_status)`, `self._stop_requested`, or `self.kill_reason` is set and not in `_CRASH_KILL_REASONS = frozenset({"error", "auth_required", "startup-failed", AGENT_START_FAILED_KILL_REASON})` (module constant of `base_agent.py`; `AGENT_START_FAILED_KILL_REASON` from `twicc.agent.states`); else `"crash"`. A `kill_reason` of `shutdown`, of `DELIBERATE_STOP_REASONS` or `apply-settings` therefore gives `None`. Callers in `_handle_error` call it **before** they assign their own `kill_reason`.
  - `BaseAgent._completion_take_stop_error(self, outcome: str) -> str | None` — clears the note; for `provider_error` returns the noted value of the open turn when one exists, else `self._crash_stop_error()`; for any other outcome returns `None`.
  - `_completion_terminate(outcome)` calls `completion_controller.terminate(outcome, now, stop_error=self._completion_take_stop_error(outcome))` (take it before `terminate`, while the turn is open).
  - `record_logical_turn_boundary` adds `data["stop_error"] = snapshot.stop_error` when `kind == TURN_ENDED`, `snapshot.outcome == "provider_error"` and `snapshot.stop_error` is truthy. Signature unchanged.

- [ ] **Step 1: Write the failing tests**

`tests/test_timeline_stop_errors.py`:

```python
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.utils import timezone

from twicc import backend_stop
from twicc.agent.base_agent import BaseAgent
from twicc.agent.completion import CompletionController
from twicc.agent.completion_types import CompletionSnapshot
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, TimelineEvent, TimelineKind
from twicc.core.timeline import validate_data
from twicc.providers.helpers import AgentSettings

class Agent(BaseAgent):  # as tests/test_completion_publication.py:24
    provider = Provider.CODEX
    def get_pid(self):
        return None

# The flag is reset for every test by the autouse fixture of tests/conftest.py (Task 2).

def test_turn_ended_stores_the_stop_error_only_when_set():
    assert "stop_error" not in validate_data("turn.ended", {})
    assert "stop_error" not in validate_data("turn.ended", {"stop_error": None})
    assert validate_data("turn.ended", {"stop_error": "limit"})["stop_error"] == "limit"

@pytest.mark.parametrize("outcome", ["normal", "ended", "provider_error"])
def test_the_controller_keeps_a_category_only_on_a_provider_error(outcome):
    controller = CompletionController(run_id="run")
    controller.activity(0.0)
    closed = controller.terminate(outcome, 1.0, stop_error="limit")
    assert closed.stop_error == ("limit" if outcome == "provider_error" else None)
    controller.activity(2.0)
    assert controller.snapshot().stop_error is None

def test_a_note_binds_to_the_open_turn_only():
    async def scenario():
        agent = Agent("s", "p", "/tmp", AgentSettings())
        agent._completion_note_stop_error("limit")          # no open turn: ignored
        agent._completion_activity()
        agent._completion_note_stop_error("auth")
        agent._completion_note_stop_error("limit", replace=False)  # keeps "auth"
        first = agent._completion_terminate("provider_error")
        assert first.stop_error == "auth"
        agent._completion_activity()
        second = agent._completion_terminate("provider_error")      # no note: the default
        assert second.stop_error == "crash"
        agent._completion_activity()
        agent._completion_note_stop_error("limit")
        assert agent._completion_terminate("ended").stop_error is None
        agent._cancel_completion_timer()
    asyncio.run(scenario())

@pytest.mark.parametrize("cause", ["flag", "shutdown"])
def test_an_external_stop_withholds_the_default_crash(cause):
    async def scenario():
        agent = Agent("s", "p", "/tmp", AgentSettings())
        agent._completion_activity()
        if cause == "flag":
            backend_stop.mark_backend_stop_requested()
        else:
            agent.kill_reason = "shutdown"
        assert agent._completion_terminate("provider_error").stop_error is None
        agent._cancel_completion_timer()
    asyncio.run(scenario())

@pytest.mark.parametrize(("kill_reason", "stop_requested", "status", "expected"), [
    (None, False, -9, "crash"), (None, False, None, "crash"), ("error", False, -9, "crash"),
    ("startup-failed", False, None, "crash"), ("agent-start-failed", False, None, "crash"),
    ("manual", False, -9, None), ("force", False, -9, None), ("archived", False, -9, None),
    ("apply-settings", False, -9, None), ("shutdown", False, None, None), (None, True, -9, None),
    (None, False, -15, None), (None, False, 0, None),
])
def test_a_requested_or_external_stop_is_no_crash(kill_reason, stop_requested, status, expected):
    agent = Agent("s", "p", "/tmp", AgentSettings())
    agent.kill_reason = kill_reason
    agent._stop_requested = stop_requested
    assert agent._crash_stop_error(status) == expected

def test_a_death_closes_the_turn_with_its_noted_category():
    async def scenario():
        agent = Agent("s", "p", "/tmp", AgentSettings())
        agent._completion_activity()
        agent._completion_note_stop_error("auth")
        agent.error = "boom"
        agent._set_state(AgentState.DEAD)
        assert agent.completion_controller.snapshot().outcome == "provider_error"
        assert agent.completion_controller.snapshot().stop_error == "auth"
    asyncio.run(scenario())

@pytest.mark.django_db
@pytest.mark.parametrize(("outcome", "stop_error", "stored"), [
    ("provider_error", "limit", "limit"), ("provider_error", None, None),
    ("ended", None, None), ("normal", None, None),
])
def test_the_boundary_writes_the_category_of_its_snapshot(outcome, stop_error, stored):
    from twicc.agent.timeline_hooks import record_logical_turn_boundary
    project = Project.objects.create(id="stop-p", directory="/tmp/stop-p")
    session = Session.objects.create(id="stop-s", project=project, provider="codex")
    snapshot = CompletionSnapshot(str(uuid4()), str(uuid4()), 1, 2, None, (), outcome, stop_error)
    agent = SimpleNamespace(session_id=session.pk, project_id=project.pk, provider=Provider.CODEX,
                            _completion_endings={}, _timeline_refs_for_turn=lambda *a, **k: [],
                            _timeline_origins_for_refs=lambda refs: [])
    event_id = record_logical_turn_boundary(agent=agent, snapshot=snapshot, kind=TimelineKind.TURN_ENDED,
                                            occurred_at=timezone.now(), background_work=None)
    data = TimelineEvent.objects.get(pk=event_id).data
    assert data.get("stop_error") == stored
    assert ("stop_error" in data) is (stored is not None)
```

(The `controller.terminate("normal", ...)` case runs on an open interval: `terminate` accepts `normal`. If the `SimpleNamespace` agent misses an attribute `record_logical_turn_boundary` reads, copy it from `tests/test_timeline_final_messages.py:205`.)

`tests/test_completion_publication.py`, next to `test_exceptional_boundary_uses_termination_time_after_open_persistence` (`:967`), same `bridge` fixture and `open_candidate` helper:

```python
def test_a_stop_category_survives_a_publication_retry_and_the_next_turn(bridge):
    async def scenario():
        manager, agent = bridge
        open_candidate(manager, agent)
        assert await manager._persist_completion(agent, agent.completion_controller.snapshot())
        agent._completion_note_stop_error("limit")
        closed = agent._completion_terminate("provider_error")
        agent._cancel_completion_timer()
        if agent._completion_tasks:
            await asyncio.gather(*tuple(agent._completion_tasks))
        with patch.object(manager, "_persist_process_run_transition_admitted", side_effect=RuntimeError("rollback")):
            assert not await manager._end_completion(agent, closed)
        agent._cancel_completion_timer()
        # The live agent opens its next turn and notes another category before the retry.
        agent._completion_activity()
        agent._completion_note_stop_error("auth")
        agent._cancel_completion_timer()
        assert await manager._retry_completion(agent, closed)
        ended = await asyncio.to_thread(lambda: list(
            TimelineEvent.objects.filter(kind=TimelineKind.TURN_ENDED).values_list("data", flat=True)))
        assert [row.get("stop_error") for row in ended] == ["limit"]
        agent._cancel_completion_timer()
    asyncio.run(scenario())
```

`tests/test_timeline_question_answers.py:406`: `assert SCHEMA_VERSION == 10`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_stop_errors.py tests/test_completion_publication.py tests/test_timeline_question_answers.py -q`
Expected: FAIL (`ValueError: turn.ended: unknown payload keys ['stop_error']`, `TypeError` on `terminate(..., stop_error=)` and on the 8-argument `CompletionSnapshot`, missing `_completion_note_stop_error`, schema assertion).

- [ ] **Step 3: Implement** (signatures in the Interfaces block)

- `timeline.py`: field, `if payload_type is TurnEndedData and payload["stop_error"] is None: payload.pop("stop_error")` (comment "rows without a stop keep their stored shape"), `SCHEMA_VERSION = 10`.
- `completion.py` `terminate`: `outcome=outcome, stop_error=stop_error if outcome == "provider_error" else None` in the `_replace`.
- `base_agent.py`: `self._completion_stop_error_note: tuple[str, str | None] | None = None` in `__init__`; the three helpers (docstrings cite spec §5.3 and §5.5; read `completion_controller`, the note and `kill_reason` with `getattr`); `_completion_terminate` change; at `:707` build the payload snapshot without `stop_error` (for example `{key: value for key, value in snapshot._asdict().items() if key != "stop_error"}` merged with the two ref keys).
- `timeline_hooks.py`: the `stop_error` key inside the existing `if kind == TimelineKind.TURN_ENDED:` block.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_stop_errors.py tests/test_completion_publication.py tests/test_completion_controller.py tests/test_completion_integration.py tests/test_timeline_final_messages.py tests/test_timeline_question_answers.py tests/test_timeline_model.py tests/test_timeline_enums_sync.py tests/test_logical_turns.py tests/test_logical_turn_answers.py tests/test_timeline_decisions.py tests/test_timeline_decision_recovery.py tests/test_wait_reply.py tests/test_wait_background.py tests/test_mcp_events_turns.py tests/test_mcp_events_logical_turns.py tests/test_mcp_events_payload.py -q && uvx ruff check src/twicc/core/timeline.py src/twicc/agent/completion.py src/twicc/agent/completion_types.py src/twicc/agent/base_agent.py src/twicc/agent/timeline_hooks.py tests/test_timeline_stop_errors.py tests/test_completion_publication.py`
Expected: PASS, no new lint error. A test that asserts the exact `data` of a `provider_error` `turn.ended` row now sees `"stop_error": "crash"` (the default): that change is intended (spec §5.2, last line); update such an expectation, and only that.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/core/timeline.py src/twicc/agent/completion.py src/twicc/agent/completion_types.py src/twicc/agent/base_agent.py src/twicc/agent/timeline_hooks.py tests/test_timeline_stop_errors.py tests/test_completion_publication.py tests/test_timeline_question_answers.py
git commit -m "feat(timeline): record why a turn stopped on an error" -m "<body: the closing snapshot carries the category noted for its turn; turn.ended stores stop_error; default crash unless an external stop; SCHEMA_VERSION 10>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Claude SDK agent categories

**Files:**
- Modify: `src/twicc/providers/claude_code/agent/agent.py`: imports (`:22-30`), `get_pid` (`:400-421`), `_run_message_loop` (`:2507-2904`: loop head after `:2546`, auth branch `:2767-2774`, ResultMessage error branch `:2794-2850`), `_handle_error` (`:2906-2947`)
- Test: `tests/test_claude_completion.py`

**Interfaces:**
- Consumes: Task 1 `claude_stop_error`; Task 2 `backend_stop.wait_exit_status`, `backend_stop.EXIT_STATUS_WAIT_SECONDS`; Task 3 `_completion_note_stop_error`, `_crash_stop_error`.
- Produces:
  - `ClaudeCodeAgent._cli_process(self)` → the SDK transport process (`self._client._transport._process`) or `None`; `get_pid` returns its `pid`.
  - `async ClaudeCodeAgent._cli_exit_status(self, exc: BaseException | None) -> int | None` — an `int` `exc.exit_code` (a `ProcessError` or subclass) wins; else the process `returncode` through `wait_exit_status`, with `timeout=EXIT_STATUS_WAIT_SECONDS` only when `isinstance(exc, CLIConnectionError)` **and** its text names a terminated process or stdin (contains `terminated process`, `process that exited` or `process stdin`: the `write` errors of `claude_agent_sdk/_internal/transport/subprocess_cli.py`); every other error (`Failed to start Claude Code`, `Not connected. Call connect() first.`, `ProcessTransport is not ready for writing`, a TwiCC bug) uses `timeout=0` (one read). `None` when there is no process; a `returncode` that is not an `int` counts as `None`.
- Behavior:
  - In `_run_message_loop`, a local `last_root_error: object = None` is set to `msg.error` for every `AssistantMessage` with `parent_tool_use_id is None` (before the `elif` chain), and reset to `None` after each `ResultMessage` branch.
  - Auth branch: `self._completion_note_stop_error(claude_stop_error(msg.error))` before `self._completion_terminate("provider_error")`.
  - ResultMessage error branch (the `else` that calls `_handle_error("Claude reported error: …")`): `self._completion_note_stop_error(claude_stop_error(last_root_error, api_error_status=msg.api_error_status))` first.
  - `_handle_error`, right after the log and **before** any assignment (`self.error`, `self.kill_reason`): `previous = self.kill_reason`; `status = await self._cli_exit_status(exc)`; then, if `self.state == AgentState.DEAD`, `self._stop_requested`, or `self.kill_reason != previous`, **return at once without any change** (another path owns the death: the message loop's own `ProcessError`, or `interrupt_or_kill("manual" | "apply-settings")` during the wait). Else `self._completion_note_stop_error(self._crash_stop_error(status), replace=False)`, then the existing body. The order "note → `_transition_to_dead` → `_shutdown_sdk_client`" stays.

- [ ] **Step 1: Write the failing tests**

In `tests/test_claude_completion.py`, extend the helper: `def result(*, error=False, status=None)` passes `api_error_status=status`. Add `failed(identity, error, *, parent=None)` = `answer(identity, parent=parent)` with `.error = error`. A client that raises: `class Crashing: async def receive_messages(self): yield answer(); raise exc` (assign `agent._client`, then `await agent._run_message_loop()`). Mock `agent._shutdown_sdk_client = AsyncMock()` in every new test (as `test_authentication_error_bypasses_a_matching_stream_branch`, `:364`). The conftest fixture of Task 2 resets the backend-stop flag.

```python
def test_an_api_error_result_records_the_category_of_the_last_root_assistant_error(): ...
    # feed [answer("a"), failed("e", "rate_limit"), result(error=True, status=429)]
    # → state DEAD, snapshot().outcome == "provider_error", snapshot().stop_error == "limit"

def test_the_status_rule_covers_an_unknown_error(): ...
    # failed("e", "unknown") + result(error=True, status=529) → "unavailable"

def test_a_sub_agent_or_recovered_error_never_supplies_the_category(): ...
    # case 1: failed("sub", "rate_limit", parent="tool-1"), answer("root"), result(error=True, status=None) → "provider"
    # case 2: failed("e", "billing_error"), answer("recovered"), result(error=True, status=401) → "auth"

def test_an_authentication_failure_records_auth(monkeypatch): ...
    # as test_authentication_error_bypasses_a_matching_stream_branch → snapshot().stop_error == "auth"

@pytest.mark.parametrize("exc", [ProcessError("Command failed", exit_code=-9), ProcessError("x", exit_code=-11),
                                 ProcessError("x", exit_code=-6), ProcessError("x", exit_code=1),
                                 RuntimeError("bug"), ClaudeSDKError("sdk")])
def test_a_cli_crash_records_crash(exc): ...
    # Crashing client → outcome "provider_error", stop_error "crash"

@pytest.mark.parametrize("exit_code", [-15, -2, -1, 143, 130, 129, 0])
def test_a_cli_ended_by_a_stop_signal_records_no_stop_error(exit_code): ...
    # ProcessError("x", exit_code=exit_code) → outcome "provider_error"
    # (unchanged), stop_error None; agent.error is still set (today's behavior)

def test_a_crash_after_the_backend_stop_flag_records_no_stop_error(): ...
    # mark_backend_stop_requested(); Crashing(RuntimeError) → stop_error None

def test_the_cli_exit_status_comes_from_the_error_or_the_process(monkeypatch): ...
    # monkeypatch backend_stop.EXIT_STATUS_WAIT_SECONDS = 0.2
    # ProcessError(exit_code=-15) → -15 without reading the process (agent._cli_process = Mock(side_effect=AssertionError))
    # CLIConnectionError("Failed to write to process stdin") + process whose returncode turns -15 on the 3rd read → -15
    # CLIConnectionError("Cannot write to terminated process (exit code: -15)") + returncode -15 → -15
    # CLIConnectionError("Failed to start Claude Code: boom") and CLIConnectionError("Not connected. Call connect() first.")
    #   + returncode None → None after exactly one read (no wait)
    # RuntimeError + process returncode None → None after exactly one read
    # no process (agent._cli_process = lambda: None) → None

def test_the_exit_status_is_read_before_the_cli_is_shut_down(): ...
    # order = []; agent._cli_exit_status = AsyncMock(side_effect=lambda exc: order.append("status") or None)
    # agent._shutdown_sdk_client = AsyncMock(side_effect=lambda: order.append("shutdown"))
    # await agent._handle_error("x", exc=RuntimeError()) after one root answer → order == ["status", "shutdown"]

def test_a_stop_requested_during_the_status_wait_keeps_its_kill_reason(): ...
    # feed [answer("a")] to open a turn; agent._transition_to_dead = AsyncMock()
    # async def status(exc): agent.kill_reason = "manual"; agent._stop_requested = True; return -9
    # agent._cli_exit_status = status
    # await agent._handle_error("SDK error: x", exc=ProcessError("x", exit_code=-9))
    # → kill_reason == "manual", agent.error is None, _transition_to_dead not awaited,
    #   agent._completion_stop_error_note is None (no category bound), _shutdown_sdk_client not awaited

def test_a_second_error_during_the_status_wait_changes_nothing(): ...
    # open a turn; gate = asyncio.Event()
    # async def status(exc): if isinstance(exc, CLIConnectionError): await gate.wait(); return None
    #                        return -9   (a ProcessError answers at once)
    # agent._cli_exit_status = status
    # wrap agent._transition_to_dead in a counter that awaits the original (installed before both calls)
    # first = asyncio.create_task(agent._handle_error("Failed to send message: x",
    #                                                 exc=CLIConnectionError("Failed to write to process stdin")))
    # await asyncio.sleep(0)   # the first call now waits on the gate
    # await agent._handle_error("SDK error: y", exc=ProcessError("y", exit_code=-9))   # dies: error "SDK error: y"
    # gate.set(); await first → agent.error == "SDK error: y", state DEAD, the counter == 1
```

Import `ProcessError`, `CLIConnectionError`, `ClaudeSDKError` from `claude_agent_sdk`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_claude_completion.py -q`
Expected: FAIL (`stop_error == "crash"` instead of the category, missing `_cli_exit_status`).

- [ ] **Step 3: Implement** (Interfaces block). Import `CLIConnectionError` from `claude_agent_sdk`, `from twicc import backend_stop` and `from twicc.providers.stop_errors import claude_stop_error`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_claude_completion.py tests/test_claude_ui_messages.py tests/test_agent_start_failure.py tests/test_claude_monitor_liveness.py tests/test_claude_workflow_liveness.py -q && uvx ruff check src/twicc/providers/claude_code/agent/agent.py tests/test_claude_completion.py`
Expected: PASS, no new lint error.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/providers/claude_code/agent/agent.py tests/test_claude_completion.py
git commit -m "feat(claude): classify the error that stops a Claude SDK turn" -m "<body: last root AssistantMessage error and api_error_status; crash paths read the CLI exit status before shutdown; external stops withhold the crash>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Claude hybrid categories

**Files:**
- Modify: `src/twicc/providers/live_sync.py:27-33` (`CompletionObservation`)
- Modify: `src/twicc/providers/claude_code/compute.py:2890-2911` (`extract_completion_observations`)
- Modify: `src/twicc/providers/claude_code/agent/hybrid/agent.py:886-893` (`observe_jsonl_observations`)
- Test: `tests/test_hybrid_completion.py`

**Interfaces:**
- Consumes: Task 1 `claude_stop_error`; Task 3 `terminate(..., stop_error=)`, default classification.
- Produces:
  - `CompletionObservation.stop_error: str = ""` (last field; `""` on every kind but `provider_error`).
  - The `provider_error` observation of an `isApiErrorMessage` line carries `claude_stop_error(parsed.get("error"), api_error_status=parsed.get("apiErrorStatus"), api_error=parsed.get("apiError"))` (top-level fields of the line).
  - The hybrid close: `self.completion_controller.terminate(outcome, now, stop_error=(event.stop_error or "provider") if outcome == "provider_error" else None)`.
- The first paste failure (`hybrid/agent.py:380-393`) needs no code: the DEAD close applies the default (`crash`). Its test pins it.

- [ ] **Step 1: Write the failing tests**

In `tests/test_hybrid_completion.py` (helper `observation(kind, identity="", ref_kind="claude_uuid")` gains `stop_error=""` passed through):

```python
@pytest.mark.parametrize(("line", "category"), [
    ({"error": "rate_limit"}, "limit"),
    ({"error": "invalid_request", "apiError": "message_over_context_limit"}, "context"),
    ({"error": "unknown", "apiErrorStatus": 529}, "unavailable"),
    ({"error": "authentication_failed", "apiErrorStatus": 403}, "auth"),
    ({}, "provider"),
])
def test_an_api_error_line_carries_its_category(line, category):
    from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
    parsed = {"type": "assistant", "uuid": "e", "isApiErrorMessage": True, "isSidechain": False,
              "message": {"content": [{"type": "text", "text": "API Error"}]}, **line}
    (event,) = ClaudeCodeSessionCompute().extract_completion_observations(parsed, 3)
    assert (event.kind, event.stop_error) == ("provider_error", category)
    assert ClaudeCodeSessionCompute().extract_completion_observations({**parsed, "isSidechain": True}, 3) == ()

def test_a_hybrid_provider_error_closes_the_turn_with_its_category():
    # handle_hybrid_jsonl_signals(user_message "u", final "a", provider_error stop_error="limit")
    # → state USER_TURN, snapshot().outcome == "provider_error", snapshot().stop_error == "limit";
    # then user_message "u2" opens a new turn whose snapshot().stop_error is None;
    # a provider_error observation with stop_error "" closes as "provider".

def test_a_first_paste_failure_closes_an_open_turn_as_a_crash(monkeypatch):
    # make_agent(); open a turn with observe_jsonl_observations((observation("user_message", "u"),));
    # agent._materialize_attachments = AsyncMock(return_value="Hello");
    # agent._wait_until_composer_ready = AsyncMock(side_effect=RuntimeError("pane gone"));
    # tmux.kill_session patched as tests/test_claude_ui_messages.py:378 does;
    # await agent._first_paste("Hello", None, None) → snapshot().outcome == "provider_error", stop_error == "crash"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_hybrid_completion.py -q`
Expected: FAIL (`TypeError`/`AttributeError` on `stop_error`, category `crash` instead of `limit`).

- [ ] **Step 3: Implement** (Interfaces block). In `compute.py`, import the mapper inside the method, next to the existing lazy `CompletionObservation` import.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_hybrid_completion.py tests/test_timeline_message_associations.py tests/test_claude_ui_messages.py tests/test_cli_session_wait.py tests/test_wait_default_cursor.py -q && uvx ruff check src/twicc/providers/live_sync.py src/twicc/providers/claude_code/compute.py src/twicc/providers/claude_code/agent/hybrid/agent.py tests/test_hybrid_completion.py`
Expected: PASS, no new lint error.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/providers/live_sync.py src/twicc/providers/claude_code/compute.py src/twicc/providers/claude_code/agent/hybrid/agent.py tests/test_hybrid_completion.py
git commit -m "feat(claude): carry the hybrid API error category to the closing turn" -m "<body: the completion observation of an isApiErrorMessage line carries its category; the hybrid close binds it>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Codex categories and app-server crash

**Files:**
- Modify: `src/twicc/providers/codex/agent/agent.py`: `__init__` (`:517`), `_run_turn` (docstring `:1571-1578`, `TransportClosedError` `:1683-1690`, fallback branch `:1704-1708`, failed branch `:1719-1724`), goal path (`:2676-2716`), `_handle_error` (`:3267-3292`), `get_pid` (`:3294-3320`), `_handle_stream_event` (`turn/completed` `:3501-3502`, `error` `:3596-3634`)
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` (after `backend.codex.agentStateCannotSend`, line 3967)
- Test: `tests/test_codex_completion.py`, `tests/test_codex_goal_steering.py`

**Interfaces:**
- Consumes: Task 1 `codex_stop_error`, `CRASH`; Task 2 `backend_stop`; Task 3 helpers.
- Produces:
  - `CodexAgent._completion_turn_stop_errors: dict[str, str] = {}` (physical turn id → category), next to `_completion_turn_outcomes`.
  - `CodexAgent._app_server_process(self) -> subprocess.Popen | None` (the `_codex._client._sync._proc` path, `getattr` at each step), returned only when it is a `subprocess.Popen` instance (test doubles of `_codex` are `Mock`/`AsyncMock`, `tests/test_codex_completion.py:15`: their `poll()` must never be called); `get_pid` keeps its own result (it reads `pid` on the same path).
  - `CodexAgent._reports_process_end(exc: BaseException | None) -> bool` (static) — `True` only for a `TransportClosedError` whose text starts with `Codex process closed stdout` (the reader's end-of-stream error, `src/openai_codex/client.py:909-911`). `Turn subscription closed`, `Turn is no longer streaming`, `Codex process is not running` and any other error are `False`.
  - `async CodexAgent._app_server_exit_status(self, *, process_ended: bool) -> int | None` — `wait_exit_status(process.poll, timeout=EXIT_STATUS_WAIT_SECONDS if process_ended else 0)`; `None` without a process; a result that is not an `int` counts as `None`.
  - `async CodexAgent._classify_transport_close(self, exc: TransportClosedError) -> None` — no-op when `self.kill_reason` or `self._stop_requested` (read with `getattr`); else `status = await self._app_server_exit_status(process_ended=self._reports_process_end(exc))`; after the wait, no-op when `self.state == AgentState.DEAD`, `self._stop_requested`, or `self.kill_reason` is no longer `None` (a stop arrived during the wait); no-op when `self._crash_stop_error(status) is None`; else log an error, `self._completion_note_stop_error(CRASH)`, `self.kill_reason = "error"`, `self.error = f"The Codex app-server stopped unexpectedly: {exc}"`, `self.error_ui_message = ui_message("backend.codex.appServerClosed")`.
- Behavior:
  - `turn/completed` with status `failed`: `self._completion_turn_stop_errors[turn.id] = codex_stop_error(getattr(getattr(payload.turn, "error", None), "codex_error_info", None))`.
  - `_run_turn` failed branch: `self._completion_note_stop_error(self._completion_turn_stop_errors.pop(turn_handle.id, "provider"))` before `_completion_finish_immediately("provider_error")`; the fallback branch and the interrupted case pop the entry too (no leak).
  - Goal path: pop the entry where it pops `_completion_turn_outcomes` (`:2682`) into a local, and note it before `_completion_finish_immediately("provider_error")` (`:2713`).
  - Both `except TransportClosedError` blocks (`:1683`, goal `:2685`): inside the existing `if self.state != AgentState.DEAD:`, `await self._classify_transport_close(exc)`, then re-check `if self.state != AgentState.DEAD:` before `self.last_activity = time.time()` and `_transition_to_dead()` (the wait can let another path finish the death). Update the `_run_turn` docstring (crash rule of spec §5.4).
  - `error` notification: `self._completion_note_stop_error(codex_stop_error(payload.error.codex_error_info, unauthorized=is_auth_error))` before `_transition_to_dead()`.
  - `_handle_error`, right after the log and **before** any assignment (`self.error`, `self.kill_reason`): `previous = self.kill_reason`; `status = await self._app_server_exit_status(process_ended=self._reports_process_end(exc))`; if `self.state == AgentState.DEAD`, `self._stop_requested`, or `self.kill_reason != previous`, **return at once without any change**; else `self._completion_note_stop_error(self._crash_stop_error(status), replace=False)`, then the existing body (assignments, `self._codex.close()`, `_transition_to_dead()`).

Catalog key `backend.codex.appServerClosed` (exact):

| en | fr | de | es | pt-BR |
|---|---|---|---|---|
| The Codex app-server stopped unexpectedly. | L'app-server Codex s'est arrêté de manière inattendue. | Der app-server von Codex wurde unerwartet gestoppt. | El app-server de Codex se detuvo de forma inesperada. | O app-server do Codex parou inesperadamente. |

- [ ] **Step 1: Write the failing tests**

`tests/test_codex_completion.py` (existing `make_agent`, `event`, `final`, `Turn`, `run`, `cleanup`). New helper:

```python
class ClosingTurn(Turn):
    def __init__(self, events, error):
        super().__init__(events)
        self.error = error
    async def stream(self):
        for value in self.events:
            yield value
        raise self.error

CLOSED = TransportClosedError("Codex process closed stdout. stderr_tail=boom")
```

The conftest fixture of Task 2 resets the backend-stop flag. Every new test patches `backend_stop.EXIT_STATUS_WAIT_SECONDS` with `0.05`. Tests replace `agent._app_server_process` itself (a lambda returning a `SimpleNamespace(poll=...)`), which bypasses the `Popen` check.

```python
@pytest.mark.parametrize(("info", "category"), [
    ("usageLimitExceeded", "limit"), ({"httpConnectionFailed": {"httpStatusCode": 503}}, "unavailable"), (None, "provider"),
])
def test_a_failed_turn_records_the_category_of_its_error(info, category): ...
    # failed = event("turn/completed", status="failed")
    # failed.payload.turn.error = SimpleNamespace(codex_error_info=CodexErrorInfo.model_validate(info) if info else None)
    # await run(agent, [final(), failed]) → state USER_TURN, outcome "provider_error", stop_error == category,
    # agent._completion_turn_stop_errors == {}

@pytest.mark.parametrize("returncode", [-9, -11, -6, 1, None, "no-process"])
def test_an_app_server_crash_during_a_turn_is_a_crash(returncode): ...
    # agent._app_server_process = lambda: None if returncode == "no-process" else SimpleNamespace(poll=lambda: returncode)
    # await agent._run_turn("", None, turn_handle=ClosingTurn([final()], CLOSED))
    # → state DEAD, kill_reason "error", error.startswith("The Codex app-server stopped unexpectedly: "),
    #   "stderr_tail=boom" in error, error_ui_message == ui_message("backend.codex.appServerClosed"),
    #   snapshot().outcome == "provider_error", snapshot().stop_error == "crash"

@pytest.mark.parametrize("returncode", [-15, -2, -1, 143, 130, 129, 0])
def test_an_app_server_ended_by_a_stop_signal_is_no_crash(returncode): ...
    # → state DEAD, kill_reason None, error None, snapshot().outcome == "ended", stop_error None

def test_a_transport_close_that_does_not_report_a_process_end_reads_the_status_once(): ...
    # reads = []; agent._app_server_process = lambda: SimpleNamespace(poll=lambda: reads.append(1))  (returns None)
    # ClosingTurn([final()], TransportClosedError("Turn subscription closed")) → len(reads) == 1, stop_error "crash"

@pytest.mark.django_db
def test_an_app_server_crash_writes_its_error_on_process_ended(): ...
    # Project "project" and Session "completion-codex" (provider codex) in the DB; run the crash of
    # test_an_app_server_crash_during_a_turn_is_a_crash (poll -9) on make_agent(); then agent.ephemeral = False and
    # record_process_ended(agent, ProcessSnapshot(AgentState.ASSISTANT_TURN.value, False, None))  (twicc.agent.timeline_hooks)
    # → the process.ended row: reason "error", data["error"].startswith("The Codex app-server stopped unexpectedly: "),
    #   data["error_ui_message"] == ui_message("backend.codex.appServerClosed")

def test_a_stop_requested_during_the_status_wait_keeps_its_kill_reason(): ...
    # async def status(*, process_ended): agent.kill_reason = "manual"; agent._stop_requested = True; return -9
    # agent._app_server_exit_status = status
    # case 1: await agent._run_turn("", None, turn_handle=ClosingTurn([final()], CLOSED))
    #   → kill_reason "manual", error None, snapshot().outcome "ended", stop_error None
    # case 2 (fresh agent, open turn): status sets kill_reason "apply-settings";
    #   await agent._handle_error("Turn run failed: x", exc=RuntimeError("x"))
    #   → kill_reason "apply-settings", error None, agent._codex.close not awaited, no category noted

def test_a_transport_close_after_the_backend_stop_flag_is_no_crash(): ...
    # mark_backend_stop_requested(); poll -9 → outcome "ended", error None

@pytest.mark.parametrize("requested", ["kill_reason", "stopping"])
def test_a_transport_close_during_a_requested_stop_keeps_todays_behavior(requested): ...
    # agent.kill_reason = "manual" or agent.mark_stopping(); poll -9 → error None,
    # agent._app_server_process never called (Mock(side_effect=AssertionError))

@pytest.mark.parametrize(("info", "unauthorized", "category"), [
    ("contextWindowExceeded", False, "context"), ("other", True, "auth"),
])
def test_a_terminal_error_notification_records_its_category(monkeypatch, info, unauthorized, category): ...
    # agent._completion_activity(); patch CodexAgent._is_unauthorized_error to return `unauthorized`;
    # patch twicc.providers.codex.auth.mark_unauthenticated_and_broadcast with AsyncMock;
    # payload = ErrorNotification.model_validate({"error": {"message": "x", "codexErrorInfo": info},
    #     "threadId": agent.session_id, "turnId": "physical-1", "willRetry": False})
    # await agent._handle_stream_event(SimpleNamespace(method="error", payload=payload))
    # → snapshot().stop_error == category

@pytest.mark.parametrize(("returncode", "category"), [(-15, None), (-9, "crash")])
def test_a_handle_error_crash_reads_the_exit_status_before_closing(returncode, category): ...
    # order = []; agent._app_server_process = lambda: SimpleNamespace(poll=lambda: order.append("poll") or returncode)
    # agent._codex.close = AsyncMock(side_effect=lambda: order.append("close"))
    # agent._completion_activity(); await agent._handle_error("Turn run failed: x", exc=RuntimeError("x"))
    # → order[:2] == ["poll", "close"], snapshot().stop_error == category, kill_reason "error"
```

`tests/test_codex_goal_steering.py`, next to `test_transport_close_during_shutdown_preserves_shutdown_reason` (`:385`):

```python
def test_an_app_server_crash_during_a_goal_is_a_crash():
    # agent_fixture(); agent._codex.close = AsyncMock(); agent._settle_async_questions = AsyncMock();
    # keep _transition_to_dead real; await agent.run_goal_command("Work"); event(router, "turn/started", "a");
    # router.fail_all(TransportClosedError("Codex process closed stdout. stderr_tail=")); await agent._turn_task
    # → kill_reason "error", error_ui_message == ui_message("backend.codex.appServerClosed"),
    #   completion_controller.snapshot().stop_error == "crash"
```

(`agent_fixture` has no `_proc`: the status is unknown, which never prevents the crash.)

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_completion.py tests/test_codex_goal_steering.py -q`
Expected: FAIL (outcome `ended` and no error on a crash, `crash` instead of the provider category).

- [ ] **Step 3: Implement** (Interfaces block) and add the catalog key in the 5 catalogs.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_codex_*.py tests/test_async_question_integration.py tests/test_hermetic_codex_sites.py -q && uvx ruff check src/twicc/providers/codex/agent/agent.py tests/test_codex_completion.py tests/test_codex_goal_steering.py && cd frontend && npm test`
Expected: PASS, no new lint error. An existing test that closes the transport **without** a requested stop now sees a crash (spec §5.4, intended): update it only if it models an unrequested app-server death; if it models a requested stop, set `kill_reason` in the test instead. `tests/test_codex_migration_integration.py` stays skipped (no `TWICC_CODEX_INTEGRATION`).

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/providers/codex/agent/agent.py tests/test_codex_completion.py tests/test_codex_goal_steering.py frontend/src/i18n/locales/en.json frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json frontend/src/i18n/locales/pt-BR.json
git commit -m "feat(codex): classify the error that stops a Codex turn" -m "<body: codex_error_info of the error notification and of a failed turn; an app-server death without a requested or external stop is a crash with its UI message>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Pure stop speech description, catalogs, parity test and help

**Files:**
- Create: `src/twicc/tts/stop_speech.py`, `frontend/src/utils/timeline/stopSpeech.js`
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` (after `session.timelineSpeech.wait.request`, line 2815)
- Modify: `frontend/public/help/timeline-speech.md`, `frontend/public/help/{fr,de,es,pt-BR}/timeline-speech.md` (after the waits paragraph: en and fr end at "…include them." / "…incluez.", lines 29 and 26)
- Test: `tests/test_tts_stop_speech.py` (new), `tests/test_timeline_stop_speech_sync.py` (new), `frontend/src/utils/timeline/stopSpeech.test.js` (new)

**Interfaces:**
- Produces (Python, `twicc.tts.stop_speech`, no Django import):
  - `STOP_SPEECH_KIND = "turn.ended"`
  - `DEFAULT_STOP_TEXTS: dict[str, str]` — the 7 English texts, in category order.
  - `STOP_SPEECH_KEYS: tuple[str, ...] = tuple(DEFAULT_STOP_TEXTS)`
  - `STOP_WIRE_KEYS: dict[str, str]` — `auth` → `stopAuth`, `limit` → `stopLimit`, `unavailable` → `stopUnavailable`, `context` → `stopContext`, `refused` → `stopRefused`, `provider` → `stopProvider`, `crash` → `stopCrash`; `STOP_KEY_BY_WIRE: dict[str, str]` (the inverse).
  - `is_stop_speech_row(event: Mapping) -> bool` — kind `turn.ended` and `data.stop_error` is a non-empty `str`; a `data` that is not a mapping counts as `{}`.
  - `stop_speech_key(event: Mapping) -> str | None` — `None` when not a stop row; the value when it is in `STOP_SPEECH_KEYS`; else `"provider"`.
- Produces (JS, `stopSpeech.js`): `STOP_SPEECH_KEYS` (array, same order), `stopWireKey(key) -> string`, `isStopSpeechRow(event)`, `stopSpeechKey(event)` — same rules; lookups through a `Set`/`Map` so `"constructor"` is unknown (→ `provider`), as in `waitSpeech.js`.

Catalog texts (exact):

| key | en | fr | de | es | pt-BR |
|---|---|---|---|---|---|
| `auth` | The session stopped: you need to log in again. | La session s'est arrêtée : vous devez vous connecter à nouveau. | Die Sitzung wurde gestoppt: du musst dich erneut anmelden. | La sesión se detuvo: tienes que iniciar sesión de nuevo. | A sessão parou: você precisa fazer login novamente. |
| `limit` | The session stopped: a usage limit is reached. | La session s'est arrêtée : une limite d'utilisation est atteinte. | Die Sitzung wurde gestoppt: ein Nutzungslimit ist erreicht. | La sesión se detuvo: se alcanzó un límite de uso. | A sessão parou: um limite de uso foi atingido. |
| `unavailable` | The session stopped: the provider is unavailable for now. | La session s'est arrêtée : le fournisseur est indisponible pour le moment. | Die Sitzung wurde gestoppt: der Anbieter ist im Moment nicht verfügbar. | La sesión se detuvo: el proveedor no está disponible por ahora. | A sessão parou: o provedor está indisponível no momento. |
| `context` | The session stopped: the conversation is too long. | La session s'est arrêtée : la conversation est trop longue. | Die Sitzung wurde gestoppt: die Unterhaltung ist zu lang. | La sesión se detuvo: la conversación es demasiado larga. | A sessão parou: a conversa está longa demais. |
| `refused` | The session stopped: the provider rejected the request. | La session s'est arrêtée : le fournisseur a rejeté la requête. | Die Sitzung wurde gestoppt: der Anbieter hat die Anfrage abgelehnt. | La sesión se detuvo: el proveedor rechazó la solicitud. | A sessão parou: o provedor rejeitou a solicitação. |
| `provider` | The session stopped on a provider error. | La session s'est arrêtée sur une erreur du fournisseur. | Die Sitzung wurde wegen eines Anbieterfehlers gestoppt. | La sesión se detuvo por un error del proveedor. | A sessão parou por um erro do provedor. |
| `crash` | The session stopped on an error. | La session s'est arrêtée sur une erreur. | Die Sitzung wurde wegen eines Fehlers gestoppt. | La sesión se detuvo por un error. | A sessão parou por um erro. |

Glossary basis: session (Sitzung, sesión, sessão), stop (stoppen, detener, parar), provider (Anbieter, proveedor, provedor), usage (Nutzung, uso), conversation (Unterhaltung, conversación, conversa), request, network sense (fr requête, Anfrage, solicitud, solicitação), reject, the server turns down (fr rejeter, ablehnen, rechazar, rejeitar). The de colon is followed by a lowercase word, as in `session.timelineSpeech.wait.autoReview`. The en and fr texts are the spec's.

Help paragraph, right after the waits paragraph of each page (exact):

- en: "A session that **stops on an error** is announced in both modes. When the cause is known, the sentence says it: you need to log in again, a usage limit is reached, the provider is unavailable for now, the conversation is too long, or the provider rejected the request. The stop is not read when the session already started a new turn, for example after **Retry**. A TwiCC stop or restart is never announced as an error. Hidden sessions are never read; muted sessions only when you include them."
- fr: "Une session qui **s'arrête sur une erreur** est annoncée dans les deux modes. Quand la cause est connue, la phrase la donne : vous devez vous connecter à nouveau, une limite d'utilisation est atteinte, le fournisseur est indisponible pour le moment, la conversation est trop longue, ou le fournisseur a rejeté la requête. L'arrêt n'est pas lu quand la session a déjà démarré un nouveau tour, par exemple après **Réessayer**. Un arrêt ou un redémarrage de TwiCC n'est jamais annoncé comme une erreur. Les sessions masquées ne sont jamais lues ; les sessions en sourdine seulement quand vous les incluez."
- de: "Eine Sitzung, die **wegen eines Fehlers stoppt**, wird in beiden Modi angesagt. Ist die Ursache bekannt, nennt der Satz sie: du musst dich erneut anmelden, ein Nutzungslimit ist erreicht, der Anbieter ist im Moment nicht verfügbar, die Unterhaltung ist zu lang, oder der Anbieter hat die Anfrage abgelehnt. Der Stopp wird nicht angesagt, wenn die Sitzung schon einen neuen Durchgang gestartet hat, zum Beispiel nach **Erneut versuchen**. Ein Stopp oder Neustart von TwiCC wird nie als Fehler angesagt. Ausgeblendete Sitzungen werden nie vorgelesen, stummgeschaltete nur, wenn du sie einschließt."
- es: "Una sesión que **se detiene por un error** se anuncia en ambos modos. Cuando se conoce la causa, la frase la dice: tienes que iniciar sesión de nuevo, se alcanzó un límite de uso, el proveedor no está disponible por ahora, la conversación es demasiado larga, o el proveedor rechazó la solicitud. La detención no se lee cuando la sesión ya inició un nuevo turno, por ejemplo después de **Reintentar**. Una detención o un reinicio de TwiCC nunca se anuncia como un error. Las sesiones ocultas nunca se leen; las silenciadas, solo cuando las incluyes."
- pt-BR: "Uma sessão que **para por um erro** é anunciada nos dois modos. Quando a causa é conhecida, a frase a informa: você precisa fazer login novamente, um limite de uso foi atingido, o provedor está indisponível no momento, a conversa está longa demais, ou o provedor rejeitou a solicitação. A parada não é lida quando a sessão já iniciou um novo turno, por exemplo depois de **Tentar novamente**. Uma parada ou um reinício do TwiCC nunca é anunciado como um erro. Sessões ocultas nunca são lidas; sessões silenciadas, só quando você as inclui."

The bold button names are the catalog values of `common.actions.retry` (line 460 of each catalog). Keep the line wrapping of each page.

- [ ] **Step 1: Write the failing tests**

`tests/test_tts_stop_speech.py` (pure):

```python
import pytest
from twicc.providers.stop_errors import STOP_ERROR_CATEGORIES
from twicc.tts.stop_speech import (
    DEFAULT_STOP_TEXTS, STOP_KEY_BY_WIRE, STOP_SPEECH_KEYS, STOP_WIRE_KEYS, is_stop_speech_row, stop_speech_key,
)

def stop(value, kind="turn.ended"):
    return {"kind": kind, "session_id": "s", "data": {"stop_error": value}}

@pytest.mark.parametrize("category", STOP_ERROR_CATEGORIES)
def test_every_category_reads_its_own_sentence(category):
    assert stop_speech_key(stop(category)) == category

def test_unknown_values_read_the_provider_sentence_and_others_are_not_read():
    assert stop_speech_key(stop("future")) == "provider"
    assert stop_speech_key(stop("constructor")) == "provider"
    for value in ("", None, 5, ["limit"], {"a": 1}, True):
        assert stop_speech_key(stop(value)) is None
    assert stop_speech_key({"kind": "turn.ended", "data": {}}) is None
    assert stop_speech_key({"kind": "turn.ended", "data": "oops"}) is None
    assert stop_speech_key(stop("limit", kind="turn.started")) is None
    assert stop_speech_key({"kind": "process.ended", "reason": "error", "data": {"error": "x"}}) is None
    assert is_stop_speech_row(stop("limit"))

def test_keys_texts_and_wire_keys():
    assert STOP_SPEECH_KEYS == STOP_ERROR_CATEGORIES
    assert list(STOP_WIRE_KEYS.values()) == ["stopAuth", "stopLimit", "stopUnavailable", "stopContext",
                                             "stopRefused", "stopProvider", "stopCrash"]
    assert {STOP_KEY_BY_WIRE[wire] for wire in STOP_WIRE_KEYS.values()} == set(STOP_SPEECH_KEYS)
    assert DEFAULT_STOP_TEXTS["limit"] == "The session stopped: a usage limit is reached."
    assert all("{" not in text for text in DEFAULT_STOP_TEXTS.values())
```

`tests/test_timeline_stop_speech_sync.py`, modeled on `tests/test_timeline_wait_speech_sync.py` (same `_run_node`, `REPO`, `LOCALES`; `PREFIX = "session.timelineSpeech.stop."`):
- `CASES`: one per category, plus `future`, `proto` (`"constructor"`), `empty` (`""`), `none` (`None`), `number` (`5`), `list` (`["limit"]`), `object` (`{"a": 1}`), `bool` (`True`), `no-field` (`data: {}`), `malformed-data` (`data: "oops"`), `started-kind`, `process-ended`.
- `test_case_ids_are_unique`, `test_both_readers_choose_the_same_key_for_every_case(js)` (`rows` and `keys`), `test_the_keys_and_wire_keys_match(js)` (`js["allKeys"] == list(STOP_SPEECH_KEYS)`, `js["wireKeys"] == [STOP_WIRE_KEYS[key] for key in STOP_SPEECH_KEYS]`), `test_the_english_catalog_holds_the_backend_fallback_texts`, `test_every_catalog_holds_every_key_in_order[locale]` (fr, de, es, pt-BR; no `{`).

`frontend/src/utils/timeline/stopSpeech.test.js` (`node:test`): `stopSpeechKey` for `limit`, `crash`, `future` (→ `provider`), `null` for `""`, a missing field and a `turn.started` row; `stopWireKey('context') === 'stopContext'`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_stop_speech.py tests/test_timeline_stop_speech_sync.py -q; cd frontend && node --test src/utils/timeline/stopSpeech.test.js`
Expected: FAIL (`ModuleNotFoundError: twicc.tts.stop_speech`, missing JS module).

- [ ] **Step 3: Implement**

- `stop_speech.py`: module doc names the spec sections (§6, §9.2, §11), the JS copy and the parity test, like `wait_speech.py`.
- `stopSpeech.js`: the same, with the header comment of `waitSpeech.js` adapted.
- Catalogs: the 7 keys after `session.timelineSpeech.wait.request` in each catalog, in key order.
- Help pages: the paragraph above.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_stop_speech.py tests/test_timeline_stop_speech_sync.py tests/test_timeline_wait_speech_sync.py tests/test_timeline_peer_speech_sync.py -q && uvx ruff check src/twicc/tts/stop_speech.py tests/test_tts_stop_speech.py tests/test_timeline_stop_speech_sync.py && cd frontend && node --test src/utils/timeline/stopSpeech.test.js && npm test`
Expected: PASS (the i18n catalog tests of `npm test` included).

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/tts/stop_speech.py frontend/src/utils/timeline/stopSpeech.js frontend/src/utils/timeline/stopSpeech.test.js tests/test_tts_stop_speech.py tests/test_timeline_stop_speech_sync.py frontend/src/i18n/locales/en.json frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json frontend/src/i18n/locales/pt-BR.json frontend/public/help/timeline-speech.md frontend/public/help/fr/timeline-speech.md frontend/public/help/de/timeline-speech.md frontend/public/help/es/timeline-speech.md frontend/public/help/pt-BR/timeline-speech.md
git commit -m "feat(tts): describe which error stops timeline speech reads and how" -m "<body>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Unhandled-stop facts and endpoint

**Files:**
- Modify: `src/twicc/tts/wait_speech_facts.py` (extract the body of `open_waits`)
- Create: `src/twicc/tts/stop_speech_facts.py`
- Modify: `src/twicc/tts/views.py` (import `:32`, new view after `tts_wait_speech`, `:268-287`), `src/twicc/urls.py:66`
- Test: `tests/test_tts_stop_speech_facts.py` (new)

**Interfaces:**
- Consumes: `peer_speech_facts.parse_request(params) -> tuple[int, ...]` (raises `FeedError`, at most `MAX_EVENT_IDS` = 100 ids), `timeline_filters.kind_in`.
- Produces:
  - `wait_speech_facts.without_later_row(cited_kind: str, later_kind: str, event_ids: Sequence[int]) -> dict[int, bool]` — one entry per cited row of `cited_kind` with a session, `True` when no `later_kind` row of the same session has a higher id. Same two queries as today's `open_waits` (query 1 with `kind_in(cited_kind)`, query 2 with plain `kind=later_kind` on `idx_timeline_session_kind`). `open_waits(event_ids)` returns `without_later_row(AWAITING_INPUT_STARTED, AWAITING_INPUT_ENDED, event_ids)`.
  - `stop_speech_facts.unhandled_stops(event_ids: Sequence[int]) -> dict[int, bool]` = `without_later_row(TURN_ENDED, TURN_STARTED, event_ids)`. Callers read a stop only when `result.get(event_id) is True`. Module doc: spec §7, both callers, the two-query bound.
  - `GET /api/tts/stop-speech/?event_ids=1,2` → `200 {"items": [{"event_id": 1, "unhandled": true}, …]}` (one item per cited `turn.ended` row with a session, request order); `400 {"error", "ui_message"}` on a bad id list; `405` on another method. View `tts_stop_speech`, shape of `tts_wait_speech`. Route `path("api/tts/stop-speech/", tts_views.tts_stop_speech)` after the wait-speech route.

- [ ] **Step 1: Write the failing tests**

`tests/test_tts_stop_speech_facts.py` (`pytest.mark.django_db`; rows through `record_event_sync`, `occurred_at` increasing, `provider="codex"`; the `client` fixture copied from `tests/test_tts_wait_speech_facts.py:21`):

```python
def test_a_stop_without_a_later_turn_is_unhandled(): ...
    # turn.ended(s, stop_error "limit") → unhandled_stops([id]) == {id: True}

def test_a_later_turn_start_handles_the_stop(): ...
    # ended(s), started(s) → {ended.id: False}

def test_unhandled_stops_compares_ids_per_session(): ...
    # started(s) (old), ended(s), started(other), ended(other2) → {ended_s: True, ended_other2: True};
    # then started(s) → {ended_s: False, ended_other2: True}

def test_other_kinds_and_unknown_ids_are_absent(): ...
    # an awaiting_input.started id, a turn.started id and 999999 → absent, no error

def test_a_batch_costs_at_most_two_queries(django_assert_max_num_queries): ...
    # 3 sessions, 6 ended rows → with django_assert_max_num_queries(2): unhandled_stops(ids)

def test_the_endpoint_returns_one_item_per_stop_in_request_order(client): ...
    # ?event_ids=<handled>,<other kind>,<unhandled> → items == [{"event_id": handled, "unhandled": False},
    #                                                            {"event_id": unhandled, "unhandled": True}]

def test_the_endpoint_refuses_a_bad_id_list(client): ...
    # event_ids=0 → 400, backend.tts.eventIdsRange; 101 distinct ids → 400, backend.tts.eventIdsLimit; POST → 405
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_stop_speech_facts.py -q`
Expected: FAIL (`ModuleNotFoundError`, 404).

- [ ] **Step 3: Implement** (Interfaces block). Update the module doc of `wait_speech_facts.py` (the shared rule and its second user).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_tts_stop_speech_facts.py tests/test_tts_wait_speech_facts.py tests/test_tts_peer_speech_facts.py -q && uvx ruff check src/twicc/tts/wait_speech_facts.py src/twicc/tts/stop_speech_facts.py src/twicc/tts/views.py src/twicc/urls.py tests/test_tts_stop_speech_facts.py`
Expected: PASS, no lint error.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/tts/wait_speech_facts.py src/twicc/tts/stop_speech_facts.py src/twicc/tts/views.py src/twicc/urls.py tests/test_tts_stop_speech_facts.py
git commit -m "feat(tts): tell whether a spoken error stop is still unhandled" -m "<body>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: Native reader reads stops

**Files:**
- Modify: `src/twicc/tts/native_timeline.py`: imports (`:32-33`), `__init__` (`:191-192`), `_activate` (`:312-313`), `_is_fixed_text` (`:421-424`), new `_stop_text` next to `_wait_text` (`:434-436`), `_spoken_text` (`:448-455`), `_offer` (`:808`), `_select` (`:889-901`, `:957-958`), `started` (`:972`, comment)
- Test: `tests/test_native_tts_timeline.py`, `tests/test_native_tts_protocol.py`

**Interfaces:**
- Consumes: Task 7 `DEFAULT_STOP_TEXTS`, `STOP_KEY_BY_WIRE`, `is_stop_speech_row`, `stop_speech_key`; Task 8 `unhandled_stops`.
- Produces:
  - `TimelineListener._stop_texts: dict[str, str]` (category key → page text), built in `_activate` from `activation.get('wait_texts')` keys found in `STOP_KEY_BY_WIRE`; `_wait_texts` keeps its filter on `DEFAULT_WAIT_TEXTS`.
  - `TimelineListener._stop_text(key) -> str` — page text, else `DEFAULT_STOP_TEXTS[key]`.
  - Candidate frame `'wait': True` for a wait row **or** a stop row; `self.selected['wait']` is the same test.
- `_select`: in the `else` branch, `elif is_stop_speech_row(event):` read `unhandled_stops([event_id])` through `sync_to_async`, re-check the same fence as the wait branch, drop without consuming when `result.get(event_id) is not True` (`self.pending.pop(0)`, `await self._offer()`, return). A raised exception is not caught. Import `unhandled_stops` as a module-level name so tests can monkeypatch `native_timeline.unhandled_stops`. The final-only filter already includes `turns` (`:589`): no change.

- [ ] **Step 1: Write the failing tests**

`tests/test_native_tts_protocol.py`, next to `test_listen_accepts_wait_texts` (`:204`):

```python
def test_listen_accepts_stop_wire_keys_in_wait_texts():
    texts = {'question': 'Une question vous attend.', 'stopLimit': "La session s'est arrêtée : une limite d'utilisation est atteinte."}
    assert parse_native_command(final_listen(wait_texts=texts))['wait_texts'] == texts
```

`tests/test_native_tts_timeline.py`, a new block after the waits block, helpers next to `wait_row`:

```python
LIMIT = 'The session stopped: a usage limit is reached.'

async def stop_row(second, stop_error='limit', session='s'):
    return await sync_to_async(record_event_sync)('turn.ended', project_id='p', session_id=session,
        occurred_at=CLICK + timedelta(seconds=second), provider='codex', actor='agent',
        data={'stop_error': stop_error})

async def turn_start(second, session='s'):
    return await sync_to_async(record_event_sync)('turn.started', project_id='p', session_id=session,
        occurred_at=CLICK + timedelta(seconds=second), provider='codex', actor='agent', data={})
```

Tests (use `read_all`, `read_next`, `select`, `finish`, `replace_native`, `second_session` of the file):

```python
@pytest.mark.parametrize('final_only', [False, True])
async def test_stops_are_read_with_their_sentence_in_both_modes(harness, final_only):
    # stop_row(1, 'limit'), stop_row(2, 'auth'), stop_row(3, 'crash'), stop_row(4, 'future') →
    # [(LIMIT, 'Project. Session.'), ('The session stopped: you need to log in again.', ''),
    #  ('The session stopped on an error.', ''), ('The session stopped on a provider error.', '')]

async def test_a_turn_end_without_stop_error_and_a_process_end_stay_silent(harness):
    # turn.ended data {} ; turn.ended stop_error '' ; process.ended reason 'error' data {'error': 'x'} → pending == []

@pytest.mark.parametrize('retried', [False, True])
async def test_a_stop_retried_before_its_selection_is_dropped_not_consumed(harness, retried):
    # second_session(); msg = event(1); s = stop_row(2, session='s2'); enable; select(h, msg);
    # if retried: turn_start(3, session='s2'); finish(h); spoken = read_next(h)
    # retried: spoken is None, len(h.opened) == 1, s.id not in consumed / excluded_event_ids, pending == []
    # else: spoken == (LIMIT, 'Session 2.')

async def test_a_new_turn_of_another_session_does_not_handle_a_stop(harness):
    # second_session(); stop_row(1); turn_start(2, session='s2') → read_all == [(LIMIT, 'Project. Session.')]

async def test_a_failed_handled_state_read_keeps_the_stop_at_the_head(harness, monkeypatch):
    # mirror test_a_failed_open_state_read_keeps_the_wait_at_the_head with native_timeline.unhandled_stops

async def test_the_open_wait_check_never_runs_for_a_stop(harness, monkeypatch):
    # monkeypatch native_timeline.open_waits to raise AssertionError; stop_row(1) → read_all == [(LIMIT, 'Project. Session.')]

async def test_a_stop_before_listening_starts_is_not_read(harness): ...   # stop_row(-5)
async def test_a_stop_during_a_long_outage_is_not_read(harness): ...      # mirror the wait outage test
@pytest.mark.parametrize('final_only', [False, True])
async def test_a_stop_at_or_before_the_shown_cutoff_is_not_read(harness, final_only): ...
@pytest.mark.parametrize('change', ['muted', 'hidden'])
async def test_a_stop_of_a_session_muted_or_hidden_after_admission_is_not_read(harness, change): ...
@pytest.mark.parametrize('include_muted', [False, True])
async def test_a_stop_of_a_muted_session_is_read_only_when_muted_sessions_are_included(harness, include_muted): ...
@pytest.mark.parametrize('final_only', [False, True])
async def test_a_stop_of_a_hidden_session_is_never_read(harness, final_only): ...

async def test_stop_templates_fill_the_sentences(harness):
    # enable with wait_texts={'stopLimit': "La session s'est arrêtée : une limite d'utilisation est atteinte.",
    #                         'question': 'Une question vous attend.', 'stopFuture': 'Ignored.'} → the French sentence

async def test_an_activation_without_stop_texts_reads_english(harness): ...

async def test_the_candidate_of_a_stop_is_marked_like_a_wait(harness):
    # stop pending → h.session._candidate['wait'] is True

async def test_a_stop_reading_does_not_move_the_watermark(harness):
    # stop_row(40) read and started → listener.watermark is None; a later assistant message dated 30 is read

async def test_a_started_stop_reading_is_not_interrupted_by_a_new_turn(harness):
    # stop selected and started; turn_start; refresh → playback still holds the reading; finish completes it

async def test_stops_never_get_summaries(harness, fake_summaries): ...

@pytest.mark.parametrize('retried', [False, True])
async def test_a_pending_stop_survives_a_non_fresh_recovery_and_is_checked_again(harness, retried):
    # mirror test_a_pending_wait_survives_a_non_fresh_recovery_and_is_checked_again, with turn_start for `retried`
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py -q -k "stop"`
Expected: FAIL (stops never pending). The protocol test passes already: it pins the existing behavior.

- [ ] **Step 3: Implement** (Interfaces block). Update the docstrings of `_is_fixed_text` and the `started` comment (waits spec §9, stops spec §11).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_native_tts*.py -q && uvx ruff check src/twicc/tts tests/test_native_tts_protocol.py tests/test_native_tts_timeline.py`
Expected: PASS, no lint error.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add src/twicc/tts/native_timeline.py tests/test_native_tts_timeline.py tests/test_native_tts_protocol.py
git commit -m "feat(tts): read error stops in native timeline speech" -m "<body>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: Web reader reads stops

**Files:**
- Modify: `frontend/src/stores/timelineSpeech.js`: imports (`:13`), `stopText` and the merged `waitSpeechTexts` (`:45-47`), `prepare` (`:222`, `:230-232`), `rememberStart` (`:305-307`), `readRowFacts` (`:322-331`), `drain` (`:353`, `:394`, after the wait branch `:424-436`, the play call `:466`), `consume` (`:608-616`), `_fetchStopSpeech` next to `_fetchWaitSpeech` (`:879-880`)
- Test: `frontend/src/stores/timelineSpeech.test.js`, `frontend/src/stores/nativeTts.integration.test.js`

**Interfaces:**
- Consumes: Task 7 `STOP_SPEECH_KEYS`, `isStopSpeechRow`, `stopSpeechKey`, `stopWireKey`; Task 8 `GET /api/tts/stop-speech/`.
- Produces:
  - `stopText = key => i18n.global.t(\`session.timelineSpeech.stop.${key}\`)`.
  - `waitSpeechTexts()` returns the 13 wait texts by wait key, then the 7 stop texts by wire key (`stopWireKey(key)`). The native `client.listen` call is unchanged (`waitTexts: waitSpeechTexts()`).
  - Queue entry `{ message, speechTime, stop: true }`.
  - Store action `_fetchStopSpeech({ eventIds }) -> { items }` (`fetchEventBatches('/api/tts/stop-speech/', eventIds)`).
- Behavior: `consume` admits `isStopSpeechRow(event)` in the fixed-text branch (same consumed / pending / watermark conditions); `prepare` keeps `entry.stop` in final-only mode and skips its summary; `drain`: `summarized` is false for `next.stop`; `readRowFacts` runs for `next.peer || next.wait || next.stop` and fetches `next.peer ? _fetchPeerSpeech : next.stop ? _fetchStopSpeech : _fetchWaitSpeech`; a `next.stop` branch after the wait branch: `facts?.unhandled !== true` → remove the entry without consuming it, `purge`, return; else `next.text = stopText(stopSpeechKey(event))`, `purge`, the same head re-check as the wait branch; the play call reads `entry.text` for `entry.peer || entry.wait || entry.stop`; `rememberStart` moves the watermark only when `!entry.endingId && !entry.wait && !entry.stop`.

- [ ] **Step 1: Write the failing tests**

`timelineSpeech.test.js`: in `setup` (`:53`), add `stopFacts = new Map(), stopRequests = []` and a stub `store._fetchStopSpeech = async ({ eventIds }) => { stopRequests.push(eventIds); return { items: eventIds.map(id => ({ event_id: id, unhandled: true, ...stopFacts.get(id) })) } }`; return both. Helpers next to `wait` (`:1764`):

```js
const stop = (id, { second = id, session = 's', project = 'p', stopError = 'limit' } = {}) => ({
    id, kind: 'turn.ended', occurred_at: at(second), project_id: project, session_id: session,
    actor: 'agent', data: { stop_error: stopError },
})
const turnStart = (id, { second = id, session = 's', project = 'p' } = {}) => ({
    id, kind: 'turn.started', occurred_at: at(second), project_id: project, session_id: session, actor: 'agent', data: {},
})
```

Tests:
- `stops are read with their sentences in the ordinary mode`: `stop(1)`, `stop(2, { stopError: 'auth' })`, `stop(3, { stopError: 'future' })` → texts `['The session stopped: a usage limit is reached.', 'The session stopped: you need to log in again.', 'The session stopped on a provider error.']`, first announcement `'Project. Session.'`; `stopRequests` `[[1], [2], [3]]`; `waitRequests` `[]`.
- `stops are read in the final-message mode, in time order with final messages` (pattern of the wait test of the same name).
- `a turn end without a stop error and a process end are not read`: `turn.ended` with `data: {}`, `turn.ended` with `stop_error: ''`, and `process.ended` with `reason: 'error'`, `data: { error: 'boom' }` → no open, `pendingCount` 0, `stopRequests` `[]`.
- `a stop retried before its selection is dropped without being consumed`: `message(1)`, `stop(2)`, `stopFacts.set(2, { unhandled: false })` → only `'Message 1'` is read; a re-delivered `live([stop(2)])` is not admitted again; a new `live([stop(3)])` is read.
- `a stop of a muted session is read only when muted sessions are included; a hidden one never`.
- `a stop at or before the shown cutoff is not read`.
- `a stop before listening starts is not read` (explicit `occurred_at: '2026-11-04T10:29:55.000000Z'`).
- `a stop during a 120-second outage is not read`.
- `a started stop reading is not interrupted when a new turn starts`: start the reading, `live([turnStart(6)])`, `end()` → `opens.length` 1.
- `stops never request a summary`.
- `a stop reading does not move the watermark`: read `stop(40)`, then `live([message(30, 30)])` → `'Message 30'` is read.
- `a failed stop state read reports the error once and keeps the row` (pattern of `a failed wait state read reports the error once and keeps the row`, `:1926`).

`nativeTts.integration.test.js` (`:232-242`): import `STOP_SPEECH_KEYS`, `stopWireKey`; `Object.keys(waitTexts)` equals `[...WAIT_SPEECH_KEYS, ...STOP_SPEECH_KEYS.map(stopWireKey)]`; `waitTexts.stopLimit === 'The session stopped: a usage limit is reached.'`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/stores/timelineSpeech.test.js src/stores/nativeTts.integration.test.js`
Expected: FAIL (stops never read, stop keys missing from `waitTexts`).

- [ ] **Step 3: Implement** (Interfaces block). Update the comments that list the fixed-text rows ("a compaction notice, a peer sentence, a wait sentence and a stop sentence").

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/stores/timelineSpeech.test.js src/stores/nativeTts.integration.test.js && npm test`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add frontend/src/stores/timelineSpeech.js frontend/src/stores/timelineSpeech.test.js frontend/src/stores/nativeTts.integration.test.js
git commit -m "feat(tts): read error stops in web timeline speech" -m "<body>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: Timeline display of stopped turns

**Files:**
- Modify: `frontend/src/utils/timeline/describeEvent.js:326-329` (`turn.ended`), `:373-395` (view-model typedef), `:415-430` (return)
- Modify: `frontend/src/components/timeline/TimelineTurnLine.vue:28-49` (sentence, template, styles)
- Modify: `frontend/src/utils/timeline/rows.js:152-176` (`withoutEmptyTurns` and its doc)
- Modify: `frontend/src/utils/timeline/filters.js:148-152` (doc of `showsTurnRail` only: `waits_problems` now holds stopped `turn.ended` rows, but never `turn.started`, so it still draws no rail; the code is unchanged)
- Modify: `src/twicc/core/services/timeline_filters.py:209-236` (`_PROBLEM_KINDS`, `problem_q`), `:251-280` (`view_kinds`, `possible_kinds`, `can_match` docstrings), module doc (`:1-4`)
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` (after `session.timeline.turnRunningFor`, line 2732)
- Test: `frontend/src/utils/timeline/describeEvent.test.js`, `frontend/src/utils/timeline/rows.test.js`, `frontend/src/components/timeline/TimelineEventRow.test.js`, `tests/test_timeline_filters.py`, `tests/test_timeline_filters_sync.py`, `tests/test_timeline_filters_bench.py` (one combination, a few `turn.ended` rows with a reason)

**Interfaces:**
- Consumes: Task 7 `isStopSpeechRow`, `stopSpeechKey`.
- Produces:
  - View model field `stopped: boolean` (`described.stopped ?? false`); a stopped `turn.ended` gives `{ icon: 'power-off', severity: 'danger', parts: [text(t('session.timeline.turnStopped'))], tags: [t(\`session.timeline.stopError.${stopSpeechKey(event)}\`)], badge, stopped: true }`. Any other `turn.ended` keeps today's view model.
  - `TimelineTurnLine`: when `vm.stopped` and not running, the sentence is `t('session.timeline.turnStopped')` or `t('session.timeline.turnStoppedAfter', { duration })`; the root gets class `timeline-turn-line--stopped` (text color `var(--wa-color-danger-60)`, the token of the danger row icon, `TimelineEventLine.vue:222`); each `vm.tags` entry renders after the sentence, before the badge, as `<wa-tag size="small" variant="danger" class="timeline-turn-tag">` (same inline spacing as `.timeline-turn-badge`). A non-stopped rail renders no tag.
  - `withoutEmptyTurns` never drops a turn whose `turn.ended` is a stop row (`isStopSpeechRow`).
  - `timeline_filters`: `_PROBLEM_KINDS = (PROCESS_ENDED, BACKEND_ENDED, WORKFLOW_ENDED, TURN_ENDED)`; `problem_q` adds `| (kind_in(turn_ended) & ~Q(reason="") & Q(data__has_key="stop_error"))`. The `reason` term comes first: a normal end stores `reason=""` (`record_logical_turn_boundary`, `timeline_hooks.py:91-92`), so the JSON of most `turn.ended` rows is never parsed. `view_kinds("waits_problems")` and `possible_kinds` follow from `_PROBLEM_KINDS`; the `can_match` docstring lists Turns among the families that can match in `waits_problems`.

Display catalog texts (exact):

| key | en | fr | de | es | pt-BR |
|---|---|---|---|---|---|
| `session.timeline.turnStopped` | Turn stopped by an error | Tour arrêté par une erreur | Durchgang wegen eines Fehlers gestoppt | Turno detenido por un error | Turno parado por um erro |
| `session.timeline.turnStoppedAfter` | Turn stopped by an error after {duration} | Tour arrêté par une erreur après {duration} | Durchgang nach {duration} wegen eines Fehlers gestoppt | Turno detenido por un error tras {duration} | Turno parado por um erro após {duration} |
| `session.timeline.stopError.auth` | Login required | Connexion requise | Anmeldung erforderlich | Se requiere iniciar sesión | Login necessário |
| `session.timeline.stopError.limit` | Usage limit | Limite d'utilisation | Nutzungslimit | Límite de uso | Limite de uso |
| `session.timeline.stopError.unavailable` | Provider unavailable | Fournisseur indisponible | Anbieter nicht verfügbar | Proveedor no disponible | Provedor indisponível |
| `session.timeline.stopError.context` | Conversation too long | Conversation trop longue | Unterhaltung zu lang | Conversación demasiado larga | Conversa longa demais |
| `session.timeline.stopError.refused` | Request rejected | Requête rejetée | Anfrage abgelehnt | Solicitud rechazada | Solicitação rejeitada |
| `session.timeline.stopError.provider` | Provider error | Erreur du fournisseur | Anbieterfehler | Error del proveedor | Erro do provedor |
| `session.timeline.stopError.crash` | Error | Erreur | Fehler | Error | Erro |

The `auth` tag reuses the wording of `session.timeline.loginRequired` after its colon (line 2641 of each catalog).

- [ ] **Step 1: Write the failing tests**

`describeEvent.test.js`, next to `turn.ended: the background-work badge…` (`:301`):

```js
test('turn.ended with a stop error: danger, the process error icon, the category tag', () => {
    const vm = describe('turn.ended', { data: { background_work: null, stop_error: 'limit' } })
    assert.deepEqual([words(vm), vm.icon, vm.severity, vm.tags, vm.stopped], ['Turn stopped by an error', 'power-off', 'danger', ['Usage limit'], true])
    assert.deepEqual(describe('turn.ended', { data: { stop_error: 'future' } }).tags, ['Provider error'])
    assert.deepEqual(describe('turn.ended', { data: { stop_error: 'crash' } }).tags, ['Error'])
    const plain = describe('turn.ended', { data: { stop_error: '' } })
    assert.deepEqual([words(plain), plain.icon, plain.severity, plain.stopped], ['Turn ended', 'circle-check', 'success', false])
})
```

`rows.test.js`, next to the empty-turn test (`:432`):

```js
test('a stopped turn is kept even with nothing inside', () => {
    const events = [ev('2026-10-14T12:00:40.000000Z', 'a', { kind: 'turn.ended', data: { stop_error: 'limit' } }), turnEv('turn.started', 10)]
    const kinds = build(events, { turnRail: true }).filter((row) => row.type === 'event').map((row) => `${row.event.kind}:${row.rail?.role}`)
    assert.deepEqual(kinds, ['turn.ended:end', 'turn.started:start'])
})
```

`TimelineEventRow.test.js`, next to `a turn on a rail: …` (`:171`):

```js
test('a stopped turn on a rail: the error wording with its duration and the category tag', async (t) => {
    const events = [make('turn.ended', { occurred_at: at(40), data: { stop_error: 'auth' } }), make('assistant_message.sent', { occurred_at: at(30) }), make('turn.started', { occurred_at: at(10) })]
    const end = await render(t, events, { turnRail: true, index: 0 })
    const [line] = byClass(end, 'timeline-turn-line--end')
    assert.match(classesOf(line), /timeline-turn-line--stopped/)
    assert.equal(textOf(byClass(end, 'timeline-turn-text')[0]).startsWith('session.timeline.turnStoppedAfter:30s'), true)
    assert.deepEqual(byClass(end, 'timeline-turn-tag').map(textOf), ['Login required'])
    assert.match(classesOf(byClass(end, 'timeline-row')[0]), /timeline-row--danger/)
    const plain = await render(t, turnEvents(), { turnRail: true, index: 0 })
    assert.equal(byClass(plain, 'timeline-turn-tag').length, 0)
})
```

`tests/test_timeline_filters.py`:
- `test_problems_are_the_warning_and_danger_ends_and_the_unclean_stop` (`:147`): also save `build("turn.ended", reason="error", data={"stop_error": "limit"})`, `build("turn.ended", reason="", data={"stop_error": "limit"})` (pins the `reason` guard: never written, never listed) and `build("turn.ended", reason="error", data={})` (an interrupt); the expected set gains the first row only; `len(expected) == len(PROBLEM_REASONS) + 4`. (`build` defaults to `reason=""`, `tests/test_timeline_filters.py:45`.)
- `test_possible_kinds_are_exactly_the_kinds_the_view_and_families_can_match` (`:306`): add `build("turn.ended", reason="error", data={"stop_error": "limit"})` to the problem rows it saves (a stopped turn always has a non-empty `reason`).
- `test_the_combinations_that_can_never_match` (`:323`): drop `("turns",)` from the impossible list for `waits_problems`; add `"turns"` to the family loop that can match.

`tests/test_timeline_filters_sync.py`: the JavaScript also imports `describeEvent` and prints `stoppedSeverity` (`describeEvent({ id: 1, kind: 'turn.ended', data: { stop_error: 'limit' }, occurred_at: '2026-10-14T12:00:00.000000Z', actor: 'agent' }, { sessions: {}, time: { locale: 'en-GB', timeZone: 'UTC' } }).severity`) and `endedSeverity` (same without the field). Assert `stoppedSeverity == "danger"`, `endedSeverity == "success"`, and `TimelineKind.TURN_ENDED in view_kinds("waits_problems")`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_filters.py tests/test_timeline_filters_sync.py -q; cd frontend && node --test src/utils/timeline/describeEvent.test.js src/utils/timeline/rows.test.js src/components/timeline/TimelineEventRow.test.js`
Expected: FAIL (stopped rows not listed, `Turn ended` wording, the empty stopped turn dropped).

Add one combination to `COMBINATIONS` in `tests/test_timeline_filters_bench.py` (`:125`), with its row in the module doc table (`:21-45`): `("waits_problems", "turns", "session_agent", "claude_code", False)`, "#27 waits_problems / turns: the stopped turns (the new problem kind)". The default view without a family filter is already measured: the single `view=waits_problems` (`singles`, `:433`). In the same file, make the generator measure the JSON path of the new problem term. Today every generated `turn.ended` row has `reason=""` (the main loop of `_generate`, `reason = ""` before the `process.ended` branch, `:317`), so `~Q(reason="")` always short-circuits. Add two module constants next to `PROBLEM_SHARE_OF_PROCESS_ENDED` (`:119`), `TURN_ENDED_REASON_EVERY = 50` and `TURN_STOPPED_EVERY = 500`, and in the main loop, for `kind == TimelineKind.TURN_ENDED` only: `index % TURN_STOPPED_EVERY == 7` gives `reason = "error"` and `data = {"stop_error": "limit"}` and counts one more in `problems`; else `index % TURN_ENDED_REASON_EVERY == 0` gives `reason = "manual"` (data unchanged). Use the row `index`, **never** `rng`: an extra draw would shift every later draw of the seeded generator and change the generated mix. About 2 % of the `turn.ended` rows get `manual` and 0.2 % become stopped turns. No existing expectation moves: the author shares come from `actor`/`via`/`precision` (unchanged), the doc table percentages are about other kinds, and `Problems` is printed only. Add one sentence to the module doc next to the problem share: "A few `turn.ended` rows carry a reason (2 % `manual`, 0.2 % a stopped turn with `stop_error`), so the problem filter parses their payload." Then record the baseline before Step 3: `cd /home/twidi/dev/twicc-poc && TWICC_TIMELINE_BENCH=1 uv run pytest tests/test_timeline_filters_bench.py -s -q` (keep the timing of `view=waits_problems`). #27 has no meaningful baseline: before Step 3, `possible_kinds(waits_problems, turns)` is empty and `fetch_feed` reads no page (`if not can_match(...)`, `src/twicc/core/services/timeline_feed.py:381` and `:491`).

- [ ] **Step 3: Implement** (Interfaces block), the doc of `showsTurnRail` (`filters.js:148-152`: "`waits_problems` holds stopped `turn.ended` rows but no `turn.started`, so no rail"), and the 9 catalog keys after `session.timeline.turnRunningFor` in each catalog, in table order.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /home/twidi/dev/twicc-poc && uv run pytest tests/test_timeline_filters.py tests/test_timeline_filters_sync.py tests/test_timeline_api.py tests/test_timeline_api_filters.py tests/test_timeline_hidden_sessions.py -q && uvx ruff check src/twicc/core/services/timeline_filters.py tests/test_timeline_filters.py tests/test_timeline_filters_sync.py && cd frontend && node --test src/utils/timeline/describeEvent.test.js src/utils/timeline/rows.test.js src/components/timeline/TimelineEventRow.test.js && npm test`
Expected: PASS, no lint error.

Then run the opt-in benchmark again: `cd /home/twidi/dev/twicc-poc && TWICC_TIMELINE_BENCH=1 uv run pytest tests/test_timeline_filters_bench.py -s -q`. Expected: `view=waits_problems` stays under `SINGLE_BOUND_MS` (100 ms) and at the baseline of Step 2 (no regression beyond run-to-run noise); #27 stays under `COMBINATION_BOUND_MS` (500 ms), with no before/after comparison, and its global first page returns events (the table printed by the bench). Report both runs in the task summary.

- [ ] **Step 5: Commit**

```bash
cd /home/twidi/dev/twicc-poc && git add frontend/src/utils/timeline/describeEvent.js frontend/src/utils/timeline/describeEvent.test.js frontend/src/utils/timeline/rows.js frontend/src/utils/timeline/rows.test.js frontend/src/components/timeline/TimelineTurnLine.vue frontend/src/components/timeline/TimelineEventRow.test.js frontend/src/utils/timeline/filters.js src/twicc/core/services/timeline_filters.py tests/test_timeline_filters.py tests/test_timeline_filters_bench.py tests/test_timeline_filters_sync.py frontend/src/i18n/locales/en.json frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json frontend/src/i18n/locales/pt-BR.json
git commit -m "feat(timeline): show a turn stopped by an error as an error" -m "<body: rail and plain row wording, danger severity, category tag; stopped empty turns stay; Waits and problems lists them>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: Full suites and whole-branch review

- [ ] Run: `cd /home/twidi/dev/twicc-poc && uv run pytest -q` — Expected: no failure.
- [ ] Run: `cd /home/twidi/dev/twicc-poc/frontend && npm test` — Expected: all pass.
- [ ] Run: `cd /home/twidi/dev/twicc-poc && uvx ruff check .` — Expected: no new error in the changed files.
- [ ] Check: `cd /home/twidi/dev/twicc-poc && git status --short` lists none of the owner's files as staged or committed by this branch (the files of Global Constraints and any other file `git status --short` shows that no task wrote), and that `git diff -- src/twicc/cli/run.py` still shows the owner's diagnostic hunks when they were present.
- [ ] Whole-branch review against the spec: every line of spec §13 maps to a test of Tasks 1–11; the five Review Focus lines have their tests.
- [ ] Remind the owner: restart the backend (`cd /home/twidi/dev/twicc-poc && uv run ./devctl.py restart back`); no migration; no APK (Android 0.5.35 already keeps the stop sentences and the `wait` mark); nothing is pushed; the CHANGELOG is not written.

---

## Self-Review

- **Spec coverage:** §4 field, drop, schema, CLI docs → Task 3 and Global Constraints. §5.1–5.2 mappers → Task 1; per-path wiring → Tasks 4 (SDK, auth, exception, start/send), 5 (hybrid, first paste), 6 (Codex error, failed turn, `_handle_error`, app-server crash). §5.3 turn binding, retries, next turn → Task 3 (snapshot field, publication retry test). §5.4 → Task 6 (catalog key, `kill_reason`, error, outcome). §5.5 → Task 2 (flag, server subclass, `request_shutdown`, exit status rule, bounded wait) and the classification points of Tasks 3, 4, 6. §6–§9 → Tasks 7–10. §10 → Task 11. §11 parity, final-only, recovery, templates, watermark, Android → Tasks 7, 9, 10 and Decisions. §12 out of scope: no task touches it. §13 → Task 12 review.
- **Type consistency:** `stop_error` (snapshot, payload, observation), `_completion_note_stop_error` / `_completion_take_stop_error` / `_crash_stop_error`, `unhandled_stops` / `unhandled`, `STOP_WIRE_KEYS` / `stopWireKey`, `stop: true` (web) versus `'wait': True` (native candidate), `stopped` (view model): the same names in every task.
- **Proportion:** code blocks hold test assertions and exact texts; bodies are left to the signatures, except the small `ClosingTurn` helper.
