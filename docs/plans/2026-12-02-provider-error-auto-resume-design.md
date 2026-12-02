# Provider error visibility and auto-resume — design

Date: 2026-12-02. Status: part A implemented (uncommitted), part B to implement.
Review round 1: FAIL (13 major on part B, 6 minor on part A). Round 2: FAIL
(4 major, 10 minor on part B; part A correct). Round 3: FAIL (1 major, 8
minor on part B). Round 4: FAIL (1 major, 7 minor). Round 5: PASS (4
minor, answered in this version).

## 1. Problem

A Codex session stayed on "Codex is thinking" for seven minutes. Real cause:
OpenAI answered `429 Too Many Requests` with a server-given delay. Codex retried
on its own, at the given time, and the request then passed. TwiCC showed
nothing, so the user stopped and restarted the session, which changed nothing.

Two needs:

1. **Inform.** The user sees why a turn waits and until when.
2. **Resume.** When a provider error ends a turn (retries exhausted, quota
   reached), the session resumes on its own when the provider can answer again.
   A session that fails at 02:00 must not stay idle until the morning.

Constraint from the owner: no useless work. No polling while nothing is wrong,
no I/O while a model streams.

## 2. Facts

- Codex retries a failed model request inside the turn, at most 5 times
  (`max_retries=5` in the warning below).
- Codex announces retries 2 to 5 and network waits on the app-server stream:
  `error` notification with `willRetry: true`, message `"Reconnecting... 2/5"`.
  It never carries the delay.
- **Codex never announces the first retry.** Count over every TwiCC SDK debug
  log of the owner (`~/.twicc/logs/sdk/codex/*.jsonl`): `2/5` ×8, `3/5` ×4,
  `4/5` ×2, `5/5` ×2, network ×10, `1/5` ×0.
- The first retry, with its delay and HTTP status, is only in Codex's log
  database `$CODEX_HOME/logs_<N>.sqlite`, table `logs`, target
  `codex_core::responses_retry`, body
  `retrying sampling request (1/5 in 449.99s)... last status: 429 Too Many Requests`.
  Index `idx_logs_thread_id_ts (thread_id, ts DESC, ts_nanos DESC, id DESC)`.
  One-row read: ~1 ms on a 78 MB database.
- The app-server stderr is empty, even with `RUST_LOG=codex_core=debug`
  (`src/twicc/providers/codex/bin.py`): no retry warning there.
- When Codex gives up, the app-server sends `error` with `willRetry: false`,
  then `turn/completed` with `status: failed`. TwiCC kills the agent
  (`kill_reason="error"`, `CodexAgent._handle_stream_event`, `error` branch).
  A `turn/completed` with `status: failed` and no terminal `error` keeps the
  agent alive in `USER_TURN`.
- The error card already offers **Resend** / **Retry**
  (`frontend/src/components/session/detail/items/ApiError.vue`, getter
  `apiErrorRecovery` in `frontend/src/stores/data.js`). Resend re-sends the
  user text when the error directly follows a user message. Retry sends the
  hidden `RESUME_SYSTEM_MESSAGE` (`<twicc-resume>…</twicc-resume>`), classified
  as `TriggerSource.ERROR_RESUME` (`src/twicc/agent/turn_triggers.py`). These
  buttons need a browser: nothing happens at night.
- Stop categories (`src/twicc/providers/stop_errors.py`): `auth`, `limit`,
  `unavailable`, `context`, `refused`, `provider`, `crash`. Producers: Claude
  SDK agent (`claude_stop_error`), Claude hybrid (compute,
  `ClaudeCodeSessionCompute.extract_completion_observations`), Codex agent
  (`codex_stop_error`).
- **One durable point sees every provider-error stop**:
  `record_logical_turn_boundary(kind=TURN_ENDED)` in
  `src/twicc/agent/timeline_hooks.py`, which writes `data["stop_error"]` when
  `snapshot.outcome == "provider_error"`. Both call sites run inside
  `transaction.atomic` through `_completion_transaction`, on a worker thread
  (`base_manager.py`). The Claude hybrid agent terminates its controller
  directly (`hybrid/agent.py`), not through `BaseAgent._completion_terminate`,
  but publishes through the same path (`_completion_end_callback`). The
  invalidated-ending path writes outcome `ended`.
- Triggers are separate `turn_trigger.received` rows with `data.source`
  (`src/twicc/core/services/timeline_triggers.py`); `turn.started` rows carry
  no trigger. Index `idx_timeline_session_kind (session_id, kind)` on
  `TimelineEvent`. Actors: `user`, `agent`, `system`, `external`.
- Quota data: `UsageSnapshot` per provider (`five_hour_*`, `seven_day_*`,
  units 0–100 for both providers, `extra_usage_is_enabled`), refreshed every
  5 min by `src/twicc/providers/claude_code/usage_task.py` and
  `src/twicc/providers/codex/usage_task.py`. The loop runs only while agents
  are active or the human is present (`twicc.usage_task.should_run_usage_cycle`).
  Per-model windows (Claude `seven_day_opus`, Codex additional limits) are not
  columns.
- Claude SDK emits `RateLimitEvent` (`status`, `resets_at`, `rate_limit_type`,
  `overage_status`); the agent's `receive_messages()` loop gets it, TwiCC
  ignores it today. It covers per-model windows.
- Canonical backend send: `send_message_to_session_from_payload`
  (`src/twicc/core/services/send_message.py`), used by the CLI and MCP; it
  refuses subagents, stale and unavailable sessions, sessions without project
  directory, disabled providers and sessions blocked on a user click.
- Precedent for backend-initiated sends: `src/twicc/providers/claude_code/cron_restart.py`
  (`system_marker()`, `thread_lane_task`). `"error"` is not in
  `_NO_CRON_RESTART_REASONS`: a Claude session with crons that dies on a
  provider error is cron-restarted at once.
- Worktrees copy the DB and share the provider homes; `devctl.py` sets
  `TWICC_NO_CRON_RESTART=1` there.

## 3. Part A — retry visibility in a running Codex turn (implemented)

Files: `src/twicc/providers/codex/sampling_retry.py`,
`src/twicc/providers/codex/agent/agent.py`,
`frontend/src/i18n/browserTime.js` (+ test),
`frontend/src/components/session/detail/items/WorkingAssistantMessage.vue`,
the five catalogs, `tests/test_codex_sampling_retry.py`.

- The `willRetry` notification is no longer dropped: it sets the retry state.
- A watcher task per open turn (and per manual `/compact`) reads the log
  database **only when a retry is likely**:
  - after 60 s of model silence with no tool running; each fruitless read
    doubles the wait (60 s, 120 s, 240 s…);
  - at once after a `willRetry` notification (it lacks the delay), and once
    more 3 s later when Codex had not written its row yet. The request is a
    flag, so a notification during a read is not lost;
  - 15 s after a known retry time (did the new attempt fail again?). The label
    stays on screen until that read.
  - Every model `item/*` event pushes the next read back. A user message item
    does not. No read while the model streams or a tool runs.
- During a manual `/compact`, no stream event reaches the agent (TwiCC never
  reads the global notification queue): only the log database read applies.
- The status line shows `Codex: waiting after an HTTP 429 error, retrying at
  about 15:04`. The time is fixed, so the label needs no refresh. The browser
  formats `retry_at_ms` in its own time zone (`withBrowserTime`).
- The retry label wins over every other label: `CodexAgent` overrides
  `_broadcast_process_label`, so the compaction and subagent paths cannot hide
  it.
- Label keys: `backend.codex.reconnecting`, `reconnectingAttempt`,
  `retryAfterDelay`, `retryAfterHttpError`.
- A `WARNING` line in `backend.log` per retry.

## 4. Part B — auto-resume after a provider error

### 4.1 Scope

- Providers: Claude SDK, Claude hybrid (live CLI only), Codex.
- Sessions: non-ephemeral rows with `type=session`, hidden ones included
  (orchestration workers are real work). `type=subagent` rows are excluded:
  a subagent error returns to its parent as a tool result.
- A Claude hybrid session whose CLI is dead is not resumed: like the cron
  restart, TwiCC never launches an interactive CLI on a timer.
- Kill switch: `TWICC_NO_AUTO_RESUME=1` (`settings.AUTO_RESUME`). `devctl.py`
  sets it in every worktree, next to `TWICC_NO_CRON_RESTART`.

### 4.2 State

One nullable JSON column on `Session`: `auto_resume`. Null: no series.

```json
{"phase": "scheduled", "due_at": "…", "attempt": 2,
 "first_failure_at": "…", "category": "limit", "reason": "quota",
 "anchor_event_id": 123456}
```

- `phase`: `scheduled` (waiting for `due_at`) or `in_flight` (resume sent,
  its turn not ended yet).
- `reason`: `quota` or `backoff`, for display.
- `anchor_event_id`: the `turn.ended` `TimelineEvent` of the latest failure.

The migration adds a nullable column (plain `ADD COLUMN` on SQLite, no
backfill). The column is on `Session`, not on the huge tables.

### 4.3 Transitions, in the `turn.ended` transaction

The column changes **in the same writer transaction** as the `turn.ended`
row, inside `record_logical_turn_boundary(kind=TURN_ENDED)`, only when the
event row is created (a dedupe hit changes nothing). So the process-state
broadcast that follows already sees the new value, and no crash can leave a
stale value behind a published turn end.

| Outcome of the ended turn | Column before | Column after |
|---|---|---|
| `provider_error`, eligible (§4.4) | null | `scheduled`, attempt 1, new anchor |
| `provider_error`, eligible | `scheduled` (a cron-restart turn or a turn typed in the hybrid terminal failed) | `scheduled`, attempt + 1, new anchor, due time recomputed |
| `provider_error`, eligible | `in_flight` | `scheduled`, attempt + 1, new anchor |
| `provider_error`, not eligible, or series over (§4.5) | any | null |
| `normal` | `in_flight` | null: the resume worked |
| `normal` | `scheduled` | unchanged: a cron-restart turn must not cancel the series; a user turn is caught at fire time (§4.8 step 2) |
| `ended` | `in_flight` | null: the user interrupted the resumed turn |
| `ended` | `scheduled` | unchanged |
| `ended` or `provider_error` while `backend_stop_requested()` | any | unchanged: startup handles it (§4.9) |

The backend-stop row comes first. A backend stop kills the provider processes
before TwiCC sets `kill_reason="shutdown"` (`backend_stop.py`), so the turn
can end as `ended` or as a category-less `provider_error`: only the stop flag
tells a restart apart.

When a failure finds the column `scheduled`, the new due time is the
**earlier** of the old one and the recomputed one: a cron restart that fails
every 5 minutes must not push the resume back each time.

A `normal` end during a backend stop still applies its row: work that
finished must not be resumed at startup.

After commit, `transaction.on_commit(..., robust=True)` hands the new value to
the auto-resume service on the main loop (`loop.call_soon_threadsafe`, same
pattern as `timeline_decisions.py`). When the column changed, the service arms
or drops the timer **and** schedules `broadcast_session_updated(session_id)`:
no existing broadcast is guaranteed to follow the commit (the `turn.ended`
publication can commit after the `DEAD` path's `session_updated`, and the
`USER_TURN` path sends none). No loop registered (tests, CLI): no-op.

### 4.4 Eligibility

| Category | Resume? |
|---|---|
| `unavailable` (5xx, overloaded, connection) | yes |
| `limit`, rate or quota kind | yes |
| `limit`, spend or billing kind | no: money, the user decides |
| any other category | no |

Spend/billing kinds: Codex `sessionBudgetExceeded`,
`apiKeySpendLimitExceeded`, `projectSpendLimitExceeded`,
`organizationSpendLimitExceeded`; Claude `billing_error`. Pure helpers next to
the tables in `stop_errors.py`: `codex_resume_blocked(info)`,
`claude_resume_blocked(error)`. Category values and the timeline speech spec
stay unchanged.

Plumbing of the flag, next to the category on every path:

- `CompletionSnapshot` gets `resume_blocked: bool = False`
  (`completion_types.py`), set by `CompletionController.terminate` from a new
  `resume_blocked` argument, like `stop_error`.
- `BaseAgent._completion_note_stop_error(category, *, replace=True,
  resume_blocked=False)` stores it with the category (the two existing
  `replace=False` callers keep working); `_completion_take_stop_error`
  returns both.
- Claude SDK: both `claude_stop_error` call sites. Codex: the `error` branch
  and the `turn/completed status=failed` branch; `_completion_turn_stop_errors`
  stores a `(category, resume_blocked)` pair instead of a string, and its
  reader unpacks it; the reader's `pop(turn_id, "provider")` default becomes
  `("provider", False)`. Hybrid: `CompletionObservation`
  (`live_sync.py`) gets `resume_blocked`, set by
  `extract_completion_observations`, passed to the hybrid terminate call.

Never eligible:

- a stop that was asked for: `kill_reason` in `DELIBERATE_STOP_REASONS` or
  `"shutdown"`, or `backend_stop_requested()`;
- ephemeral agents, `type=subagent` rows;
- `settings.AUTO_RESUME` off.

### 4.5 When to resume

1. **Quota block** (category `limit` only). First available source:
   - the agent hint: Claude SDK `RateLimitEvent` with `status == "rejected"`
     and no usable overage (`overage_status != "allowed"`) → its `resets_at`
     (covers per-model windows). The agent keeps the last such event of the
     turn; the hook reads it from the agent;
   - the provider's latest `UsageSnapshot`, fetched less than 10 minutes ago,
     with `extra_usage_is_enabled` false, and a window at
     `utilization >= 100` with `resets_at` in the future → the latest such
     `resets_at`.

   Resume at that time plus 60 s.
2. **Backoff** by attempt:
   - `unavailable`: 2, 5, 10, 20, then every 30 min;
   - `limit` without a known reset: 5, 15, 30, 60, then every 60 min.

The backoff series ends 24 h after `first_failure_at` (column → null). A quota
reset is always honoured, even days away (Codex weekly window).

At fire time, for `limit`, the service fetches the provider usage directly,
off the loop (the provider's `fetch_and_save_usage`), then re-runs rule 1. A
full window postpones to its reset without sending. The fetch uses the same
`allow_refresh` rule as the provider's usage loop (Claude: not on macOS, no
Keychain prompt; Codex: the keyring check), factored into one helper per
provider and shared by the loop and the fire. `broadcast_usage_updated`
follows the fetch, as in the loops. A per-model Codex window
stays invisible: those failures follow the `limit` backoff.

Part A's known retry time is not used: when Codex gives up, its last retry
time is in the past.

### 4.6 Concurrency

- **No new lock.** User-facing sends run inside `send_lane(session_id)`
  (`src/twicc/agent/send_lanes.py`), one ordered queue per session: the WS
  path and the drop/CLI/MCP path (`send_message_from_drop_payload`) hold it.
  The cron restart and the settings-only send call `send_to_session` without
  it; neither matters here. The lane lock is not reentrant: inside it, the
  fire calls `send_message_to_session_from_payload`, never the drop wrapper.
  The fire runs its cheap checks (§4.8 steps 1–3) and its send inside the
  lane; the usage fetch (step 4) runs before it takes the lane.
  A user send that arrives during the fire waits in the lane, then clears the
  `in_flight` series: the user took over. A soft control waiting on
  `wait_for_send_barrier` also waits for the resume send.
- Cancellation on send: both managers' `send_to_session` call
  `auto_resume.cancel_for_send(session_id)` at entry, only for a send that
  carries input (text, images or attachments; a settings-only send with
  `text=""` keeps the series). It is synchronous on the single event loop and
  takes no lock. The check is in memory first (the service knows which
  sessions have a series), so a send without series does no DB work; the
  column write is then scheduled off the loop. That write is conditional:
  it clears the column only while its `anchor_event_id` and `phase` are still
  the ones seen at cancel time (`filter(...).update()`), so it never erases a
  newer series that a fast failure of the user's own turn wrote meanwhile.
- `keep_auto_resume` is a keyword argument of `send_to_session` (both
  managers) and of `send_message_to_session_from_payload`, **never a payload
  key**: drop-request payloads come from files that agents write, and a
  forged key must not bypass cancellation. Only the fire and the Claude cron
  restart pass it.
- Column writes outside the `turn.ended` transaction (cancel, fire, startup)
  run off the loop under `run_under_db_write_lock`, then
  `broadcast_session_updated(session_id)` (`db_writer.py`). A hidden session
  gets no broadcast, as for every other session update.

### 4.7 Cancellation

The series (column and timer) is cleared when:

- a send with input reaches the session (§4.6);
- `kill_agent` runs with a deliberate reason, or `hard_kill_agent` runs
  (`base_manager.py`), **before** their early returns for an absent or `DEAD`
  agent: stopping a session whose agent already died still cancels; the session
  is archived (`apply_session_archived_change`, `session_update.py`) or its
  row is deleted (`db_writer.py`);
- the user clicks **Cancel** on the error card
  (`POST /api/projects/<project>/sessions/<id>/auto-resume/cancel/`), or runs
  `twicc update-session <id> cancel-auto-resume` (new sub-command under
  `src/twicc/cli/update_session/`; the MCP tool follows automatically). The
  `twicc-update-session` skill and `SKILLS-AND-CLI.md` document it; the plugin
  version gets a patch bump. `update-sessions` (batch) does not get it.

### 4.8 The fire

At `due_at`: steps 1–3 run first, outside the lane (cheap, they settle most
refusals). Then, for `limit` only, the usage fetch of step 4 runs, outside
the lane (a network call must not hold user sends), skipped when the
provider's latest snapshot is younger than 2 minutes. Then, inside
`send_lane(session_id)`, steps 1–3 again, the quota decision, and steps 5–6:

1. Re-read the row off the loop. Clear when: no row, archived,
   `type != session`, `AUTO_RESUME` off.
2. Clear when the session moved on since the anchor: a `TimelineEvent` with
   `id > anchor_event_id` and either kind `user_message.sent` with an actor
   other than `system`, or kind `turn_trigger.received` with `data.source`
   not in `{cron_restore, cron_renewal, error_resume}`. Both use the
   `(session_id, kind)` index.
3. The agent must be absent, `DEAD` (not hybrid), or `USER_TURN` with no
   pending request. Otherwise reschedule in 60 s (a cron restart or another
   system turn runs).
4. For `limit`: quota check (§4.5) with the snapshot fetched before the lane.
   Still blocked → reschedule to the reset, no send.
5. Write `phase: in_flight`, then send under `system_marker()` through
   `send_message_to_session_from_payload(
   {"session_id": …, "text": RESUME_SYSTEM_MESSAGE}, keep_auto_resume=True)`.
   That function passes `keep_auto_resume` to both managers and, through a
   new Claude branch next to the existing Codex provider kwargs,
   `cancel_cron_restart=False`. It inherits the canonical checks, settings
   resolution and cwd of every CLI/MCP send.
6. A refusal that cannot heal (`session_not_found`, `is_subagent`,
   `session_stale`, `session_unavailable`, `project_no_directory`,
   `provider_disabled`) clears the series. An uncertain delivery
   (`send_uncertain`) keeps `in_flight`: the message may have arrived, and the
   `turn.ended` transition (§4.3) or the in-flight watchdog decides. Any other
   refusal or failure (`awaiting_user_input`, `AgentStartError`,
   `SendDeliveryError`, other) → reschedule with the next backoff step.

**In-flight watchdog.** Each `in_flight` write arms one timer 10 minutes
later. When it fires, the column is still `in_flight` with the same anchor,
no `turn.started` exists after the write, and the agent is not in
`ASSISTANT_TURN`: the resume never started a turn (an undelivered uncertain
send). The series is then rescheduled with the next backoff step. Any
`turn.ended` transition or cancel drops the timer.

`RESUME_SYSTEM_MESSAGE` gets one backend constant (`twicc/agent/auto_resume.py`).
A Python test reads `ApiError.vue` and checks the frontend copy is identical.
The resume always uses the hidden instruction, even when the failure directly
followed a user message: the user message is already in the provider's
context, and a hidden instruction adds no second visible user bubble.

### 4.9 Startup

After both orchestrators have finished their initial sync and started their
watchers (after the Claude cron restarts are launched), the service reads
every `Session` with `auto_resume` set, off the loop:

- `scheduled`: arm the timer. A past `due_at` fires after a random 0–30 s
  jitter, so a quota reset does not fire every session at once.
- `in_flight`: the backend stopped before the resumed turn ended, or after an
  uncertain send whose watchdog had not fired yet. Schedule `attempt + 1`
  with the backoff.

### 4.10 Notifications

`read_session_visibility_flags` returns `mute_on_user_turn=True` when the
row's `auto_resume` has `attempt >= 2` or `phase == "in_flight"` (row path
only; the pending-attributes path has no such field). Consequences, thanks to
§4.3:

- the first failure notifies as today (attempt 1, `scheduled`);
- the failures of resumed turns are muted (attempt ≥ 2);
- a resumed turn that succeeds notifies (column cleared in the same
  transaction, before the process-state broadcast);
- a series that ends after 24 h clears the column: that last failure
  notifies.

Accepted side effect: while a `scheduled` series at attempt ≥ 2 waits, a turn
that is not a resume and ends `normal` (a cron-restart turn, a turn typed in
the hybrid terminal) is muted too. At night that is the wanted behaviour; a
user who typed the turn sees its end.

The in-app error toast that a Claude SDK or Codex agent death shows
(`kill_reason === 'error'`, `frontend/src/composables/useWebSocket.js`) does
not read the mute flag. The frontend skips it while the session's
`auto_resume` has `attempt >= 2` or `phase == "in_flight"`, the same rule.

### 4.11 Display

- `serialize_session` gets `auto_resume` (explicit field). The frontend store
  keeps it from `session_updated`. The CLI/MCP reduced projection keeps it.
- The error card of the last failure shows under the message: `Auto-resume at
  about 03:05 (attempt 2)` (browser time zone) and a **Cancel** button.
  `in_flight`: `Auto-resume in progress`. Manual Resend / Retry stay.
- No card (a hybrid failure the compute did not render as an API error): the
  session header shows the same line and button.
- i18n keys: `session.autoResume.scheduled`, `session.autoResume.inFlight`,
  `session.autoResume.cancel`, in the five catalogs.

### 4.12 Cost

- One sleeping timer per session with a series, none otherwise.
- Per failure: one `UsageSnapshot` read and one column write, inside the
  existing `turn.ended` transaction.
- Per fire: one row read, two indexed `TimelineEvent` existence queries, one
  usage fetch for `limit`, one column write.
- Zero work while no turn has failed. A send to a session without series
  does no DB work.

## 5. Tests

- `stop_errors`: `codex_resume_blocked` / `claude_resume_blocked` for every
  spend/billing value and a few others.
- Flag plumbing: `resume_blocked` reaches the snapshot from Claude SDK, hybrid
  observation and both Codex paths.
- Transitions (§4.3): every row of the table; dedupe hit changes nothing;
  on-commit hand-off only after commit.
- Scheduling: quota rule from the Claude hint, from a fresh snapshot, refused
  for a stale snapshot or extra usage; backoff steps per category; 24 h end;
  quota beyond 24 h kept.
- Eligibility: each category, deliberate stops, ephemeral agents, subagent
  rows, kill switch.
- Fire: each refusal of §4.8; cron-restart triggers do not cancel; fresh
  usage fetch postpones a blocked quota; send under `system_marker()` with
  `keep_auto_resume`; `cancel_cron_restart=False` for Claude; reschedule on a
  refused or failed send.
- Concurrency: user send during a fire (lane order); settings-only send keeps
  the series; a payload key `keep_auto_resume` has no effect.
- Transitions under `backend_stop_requested()` keep the column; a failing
  cron restart keeps the earlier due time.
- Fire refusals: non-healing ones clear, others reschedule.
- `kill_agent` and `hard_kill_agent` on a dead session cancel.
- A transition broadcasts `session_updated` after commit.
- A conditional cancel never erases a newer series.
- `send_uncertain` keeps `in_flight`; the watchdog reschedules a resume that
  never started; a `normal` end during a backend stop clears `in_flight`.
- The fire skips the usage fetch when cheap checks refuse or a snapshot is
  younger than 2 minutes.
- Fire-time usage fetch uses the shared `allow_refresh` helper.
- Startup: `scheduled` past due with jitter; `in_flight` → next attempt.
- Cancellation: input send, deliberate stop, archive, delete, endpoint, CLI
  sub-command.
- Notifications: mute rule of §4.10.
- `RESUME_SYSTEM_MESSAGE` copy matches `ApiError.vue`.
- Frontend: card line, Cancel action, header fallback.
