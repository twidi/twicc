# Configurable Approval Timeout (Action and Delay)

**Date:** 2026-11-23
**Status:** Adversarial spec review passed (2 rounds, fixes re-checked; rule 1b added and re-checked); implementation plan written and reviewed.
**Scope:** the auto-deny of approval requests in Claude `bypassPermissions` (SDK sessions) and Codex `yolo`.
**Extends:** [`2026-10-08-bypass-approval-auto-deny-spec.md`](2026-10-08-bypass-approval-auto-deny-spec.md) (Claude) and [`2026-11-23-codex-yolo-approval-auto-deny-spec.md`](2026-11-23-codex-yolo-approval-auto-deny-spec.md) (Codex). Both stay valid. This spec replaces only their fixed delay and their fixed action.

## 1. Goal

Today an armed approval request is denied after a fixed 120 seconds (`AUTO_DENY_DELAY_SECONDS` in `src/twicc/agent/auto_deny.py`).
The user must be able to choose, in the settings:

- **what happens** when nobody answers in time: deny (today), approve, or wait with no time limit;
- **after how long**: a delay from a fixed list.

The choice is one synced setting pair, shared by every device and by both providers.

## 2. Decisions

| Topic | Decision |
| --- | --- |
| Scope of the setting | One pair common to Claude and Codex. No per-provider value, so a disabled provider raises no question. No per-session or per-project value. |
| Actions | `deny` (default), `approve`, `wait`. |
| Delays | 30 s, 1 min, 2 min, 3 min, 5 min, 10 min, 15 min, 30 min, 60 min. Default: 2 min. Stored in seconds. |
| Armed requests | Unchanged: the requests that the two existing specs arm. Questions, elicitations and every other request always wait for the human, whatever the action. |
| When the setting is read | Once, when the request reaches TwiCC. A change does not touch a request that already waits. |
| Who can change it | Only the human, through the settings UI. Both keys are refused by the settings CLI. |
| Message to the model | Says no delay (section 5.3). |
| Timeline | No new event, field or reason. Only an auto-deny is marked as such, as today (section 5.5). |
| Claude hybrid sessions | Out of scope. The CLI keeps its own native behavior. |

## 3. Settings

### 3.1 Keys

Two generic synced settings (`_GENERIC_SYNCED_SETTINGS_DEFAULTS` in `src/twicc/synced_settings.py`):

| Key | Values | Default |
| --- | --- | --- |
| `approvalTimeoutAction` | `"deny"`, `"approve"`, `"wait"` | `"deny"` |
| `approvalTimeoutSeconds` | `30`, `60`, `120`, `180`, `300`, `600`, `900`, `1800`, `3600` | `120` |

A missing or invalid stored value reads as the default. An invalid value never disables the feature, and never selects `approve`.

### 3.2 Not settable by agents

Both keys are refused by the settings CLI (`src/twicc/cli/settings/_keys.py`, `command.py`):

- `twicc settings set` and `unset` refuse them. The refusal says that this is a human-only setting, changed in the settings UI. The current "excluded" refusal ("a UI-only visual preference") does not fit these keys, nor does the "UI-only" owner hint of `twicc info settings`.
- `twicc settings get` and the `twicc settings` dump do not show them either, like the other excluded keys. An agent learns the rule that applies to a request from `pending-requests` (`auto_action`, `auto_deny_at`).
Reason: an agent could otherwise switch the action to `approve`, or shorten the delay before it runs a dangerous command.
This does not make an agent harmless: an agent in these modes can already do almost anything. It only removes a documented, one-command way to change the rule.

### 3.3 Settings UI

The block goes at the end of the **Providers** section (`frontend/src/components/app/SettingsPopover.vue`), after "Default provider for new sessions", with a divider before it. The section is already synced: the block carries no extra synced marker.

- An action select with the three choices. Each choice has a short description:
  - `deny`: the agent gets a refusal and continues with another way;
  - `approve`: the action runs (the provider judged it potentially dangerous);
  - `wait`: the request waits for an answer, with no time limit.
- A delay select with the nine values, labelled in the user's language ("30 seconds", "2 minutes", "1 hour").
- With `wait`, the "After" label and the delay select are **hidden**; the stored delay is kept, ready for a return to `deny` or `approve`.
- A short help line says that the rule applies to dangerous actions in Claude `bypassPermissions` and Codex `yolo`, and never to questions.

All texts go through i18n, in the five catalogs.

## 4. Behavior

1. An armed request reaches TwiCC (the arming rules of the two existing specs, unchanged).
2. TwiCC reads the two settings.
   - `wait`: the request is **not armed**. It waits for the human with no countdown, exactly like a request that was never armed.
   - `deny` or `approve`: the request is armed with a deadline of `created_at + approvalTimeoutSeconds`, and with its action.
3. The form shows the countdown. Its label and its tooltip name the action and the delay of this request (section 5.4).
4. The user answers before the deadline: the normal path applies, as today.
5. Nobody answers before the deadline:
   - `deny`: today's behavior, unchanged. Claude gets `PermissionResultDeny(message=AUTO_DENY_MESSAGE, interrupt=False)`. Codex gets `decline`, then the reason as a `developer` message, with the existing interrupt and sub-agent rules.
   - `approve`: the provider's allow value. Claude gets `PermissionResultAllow()`; Codex gets `{"decision": "accept"}`, for this request only, never "for session". No message is sent to the model: the action runs.
6. The request leaves the process state, as today.

### 4.1 Interrupts and stops

An interrupt says "stop". An automatic approval after it would run a dangerous action against the user's last instruction. A long delay, or `wait`, must not keep an interrupted or stopping session blocked either. Three rules cover this.

**The instant that counts** is the moment an interrupt or a stop of the session is requested, by the user, an agent or TwiCC itself (inactivity stop, cron restart, shutdown, archive…), even when TwiCC then sends nothing to the provider (for example a Codex session in its sub-agent hold, with no main turn to interrupt). A request "is covered" when Codex created it (`startedAtMs`) or, for Claude, when it reached TwiCC, before that instant.

**Rule 1: approve never fires on a covered request.** An armed `approve` request covered by an interrupt or a stop falls back to the deny path at its deadline, on every thread (main thread and Codex sub-agents):

- Claude gets `PermissionResultDeny(message=AUTO_DENY_MESSAGE, interrupt=False)`.
- Codex gets `decline`, with the existing reason rule of the Codex spec: no reason for a main-thread request after a soft interrupt; a sub-agent request gets the reason (its turn continues).

Where this changes the outcome:

- **Codex sub-agent requests.** A soft interrupt stops only the main thread's turn; Codex does not cascade it (Codex spec §6). The sub-agent's approval stays pending, so a late `accept` **would run** the command.
- **Claude, before the interrupt result arrives.** `ClaudeCodeAgent.soft_interrupt` and the interrupt step of `interrupt_or_kill` only send the SDK interrupt. The pending callbacks are cancelled when the CLI's interrupt result arrives (`_cancel_all_pending_futures` in the result handling), and a kill can wait up to 30 s for it. A deadline inside that window would otherwise give an allow to a CLI the user is stopping.

**Rule 1b: no approve until the next message.** After an interrupt or a stop is requested, every request armed later in the session gets the action `deny`, even when the setting says `approve`, until an external input reaches the session: a message from the user or an orchestrator, a Codex slash command, or the user's answer to the Codex plan-implementation prompt. TwiCC's own inputs do not count: a background-shell notice, the Claude cron renewal prompt, the auto-review retry, and the turns that Codex starts by itself (such as a `/goal` continuation). This covers the Codex sub-agents that keep working after a main-thread interrupt (no cascade): their dangerous actions are denied, not run, and they continue with the refusal. The block is lifted when the input reaches the agent, even if its delivery then fails (accepted: the user can send again).

**Rule 2: a Codex soft interrupt releases the main-thread approvals at once.** On a soft interrupt, Codex drops the pending approvals of the aborted main turn (`abort_all_tasks` → `InputQueue.clear_pending` → `clear_pending_waiters`; `codex-rs/core/src/tasks/mod.rs`, `codex-rs/core/src/session/input_queue.rs`, `codex-rs/core/src/state/turn.rs`), so a late answer runs nothing. But TwiCC's wait for them stays open, and it blocks the SDK reader thread: the interrupt and the turn end cannot be read until it resolves (Codex spec §2.5). With a long delay or `wait`, the interrupted session would stay blocked for up to 60 min, or until a human answers a stale form.
So, in a session whose Codex mode is `yolo`, every covered main-thread `commandExecution` or `fileChange` request resolves **at once** with `decline`, whatever the action setting (`wait` included): the requests pending at the interrupt, and those that reach TwiCC after it (queued in the SDK pipe, `startedAtMs` before the interrupt). The Codex reason rule applies: no reason is sent, and the item gets the interrupt label. Other modes keep today's behavior: they are outside this feature.

**Rule 3: a request that reaches TwiCC while a stop runs is denied at once.** A Codex kill cancels the requests that wait at that instant (`interrupt_or_kill` → `_cancel_all_pending_futures`), but the SDK reads server requests one at a time (Codex spec §2.5): a request queued behind them reaches TwiCC after the cancel, then blocks the reader and the stop. The same gap exists for Claude between the interrupt and the end of the kill.
So, once a stop is requested, an armable request (the armed tools and methods of the two existing specs) that reaches TwiCC resolves at once with the deny value, whatever the action setting, on every thread. No timer, no reason inject, no auto-deny label.

Accepted limitation: a request that is never armable (Codex `permissions`, an elicitation, `requestUserInput`) and that is queued during a Codex stop still blocks the stop until a human answers, as today.

## 5. Design

### 5.1 Backend timer

- `BaseAgent._await_pending_request` takes, from the provider, both the deny value and the approve value of an armed request. It reads the two settings itself, so both providers get the same rule.
- `PendingRequest` records the action and the delay of an armed request, next to `auto_deny_at`.
- The timer resolves with the approve value only when the action is `approve` and rule 1 of section 4.1 allows it. Otherwise it resolves with the deny value. Rules 2 and 3 of section 4.1 resolve a request before its deadline.
- The **effective action** of an armed request is `approve` only while no interrupt covers it (section 4.1), else `deny`. Every place that shows or reports the action (form, payload, `pending-requests`, `session.concluded`) uses the effective action, computed when it is serialized. So after an interrupt the form reads "Auto-deny", and an orchestration parent reads `auto_action: "deny"`.
- An interrupt request that changes the effective action of a pending request broadcasts the process state at once. Without it, the form would keep "Auto-approve" until the deadline: a soft interrupt sends no new process state today, and its RPC cannot return while a Codex approval waits.
- An interrupt request counts even when its RPC then fails: the requests it covered keep the effective action `deny`. Denying is the safe side, and the action changes at most once. Accepted limitation: when the `turn/interrupt` RPC of a Codex `yolo` session fails, the main-thread requests already released by rule 2 got `decline` without the reason, and the turn continues. This is rare: a failure usually means that no turn is running any more, or that the session is dying.
- Only the **timer** adds the request to `auto_denied_request_ids`, and only when it resolves with the deny value. A resolution by rule 2 or rule 3 of section 4.1 ends the wait like an interrupt or a kill does: it is not an auto-deny for the timeline.
- `AUTO_DENY_DELAY_SECONDS` stays as the default of `approvalTimeoutSeconds`. No code reads it as "the" delay any more.

### 5.2 Provider follow-up

- **Claude:** no follow-up beyond the value itself.
- **Codex:** the existing follow-up (label, reason inject) runs only after an automatic **deny**. An automatic approve records nothing: the command runs and produces its own output.

### 5.3 Deny message

`AUTO_DENY_MESSAGE` no longer names the delay:

```text
The user did not answer this permission request in time, so TwiCC denied it automatically. The action looked potentially dangerous (for example an `rm` with `-f` or `-r`, a path built from a variable, or another reason). Do not retry it as is: find another way to reach your goal, or explain to the user what you need.
```

The Codex auto-deny label already says "nobody answered in time" and stays as it is.

### 5.4 Process-state payload and form

- Each armed request in the process-state payload carries, next to `auto_deny_in_seconds`:
  - `auto_action`: the effective action, `"deny"` or `"approve"` (section 5.1);
  - its delay in seconds.
- The delay is fixed for the life of the request. The action changes at most once (`approve` → `deny`, after an interrupt). Neither changes on every payload, so the frontend's equal-value comparison of `pending_requests` stays stable.
- The pending-request draft hash (`hashPendingRequest`, `frontend/src/utils/pendingRequestDraftStorage.js`) ignores `auto_action`, like the deadline keys: a draft saved before an interrupt still restores after it.
- The countdown label reads "Auto-deny in 1:42" or "Auto-approve in 1:42". The `0:00` state reads "Auto-denying…" or "Auto-approving…". The existing answer lock at `0:00` applies to both.
- The tooltip names the session provider's mode (as today), the action and the request's delay.
- The frontend mirror `AUTO_DENY_DELAY_SECONDS` (`frontend/src/utils/autoDeny.js`) is removed: the tooltip reads the request's delay.

### 5.5 Timeline

No change to the timeline model, its events, its reasons or the frontend description.

- An automatic deny keeps today's rows: the `auto_denied` reason and `auto_deny_after`. `auto_deny_after` now stores the request's real delay instead of the constant. The field already exists for this purpose: a later change of the delay leaves old rows right. When several parallel requests close one wait, it stores the delay of the last auto-denied one.
- An automatic approve ends the wait like any answered request. It gets no `auto_denied` reason, because the timer does not add it to `auto_denied_request_ids` (section 5.1).
- `auto_deny_armed` keeps its meaning: "this wait clears by itself". It is true for `deny` and `approve`, false for `wait`.
- Consequence, accepted: the spoken timeline (`src/twicc/tts/wait_speech.py`, `frontend/src/utils/timeline/waitSpeech.js`) keeps skipping armed waits, because the agent continues by itself. This now also covers long delays (up to 60 min) and `approve`. A user who wants to hear about these waits chooses `wait`.

### 5.6 CLI, MCP and documentation

- `pending-requests` (`out_of_scope_entry` in `src/twicc/providers/pending_question.py`) adds `auto_action` (`"deny"` or `"approve"`) next to `auto_deny_at` and `auto_deny_in_seconds`. The two existing keys keep their names, so current consumers do not break.
- The `session.concluded` event (`build_data` in `src/twicc/mcp/events/delivery.py`) adds `auto_action` next to `auto_deny_at`. The event catalog (`src/twicc/mcp/events/catalog.py`) declares it.
- With `wait`, none of these keys appear: the request is not armed.
- `SKILLS-AND-CLI.md`, `src/twicc/agent/plugin/twicc/skills/twicc-session/questions.md` and `src/twicc/agent/plugin/twicc/skills/twicc-orchestration/control-cookbook.md` describe `auto_action`, and that the delay depends on the user's settings. Patch bump of `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json`.

## 6. Edge cases

| Case | Behavior |
| --- | --- |
| The setting changes while a request waits | No effect on that request. The next request uses the new values. |
| `wait`, then the user switches to `deny` while a request waits | That request stays unarmed and waits for the human. |
| A stored value outside the lists | Read as the default (`deny`, 120 s). |
| The user answers at the deadline | The first resolution wins (existing rule). |
| `approve` and a soft interrupt or a kill | Deny path, on every thread (section 4.1, rule 1). |
| Codex `yolo` soft interrupt with a main-thread request pending or still queued (any action, `wait` included) | `decline` at once, no reason, interrupt label (section 4.1, rule 2). The session is not blocked. |
| A request reaches TwiCC while a stop runs | Deny value at once, any action (section 4.1, rule 3). The stop is not blocked. |
| User interrupt with no main turn to interrupt (Codex sub-agent hold) | Still counts: covered sub-agent `approve` requests fall back to deny (section 4.1). |
| `approve` on a Codex sub-agent request, no interrupt | The sub-agent's command runs. No message is sent. |
| A main-thread soft interrupt during the wait of a Codex sub-agent `approve` request | Deny path at the deadline: `decline`, and the sub-agent gets the reason (section 4.1, rule 1). A sub-agent request created after the interrupt, before the next message, is armed `deny` (rule 1b). |
| `approve`, then an interrupt, while the form is shown | The form and `pending-requests` switch to the effective action `deny` (section 5.1). |
| `approve` on a Claude `Write` / `Edit` | The file change runs. |
| Untrusted project | Never armed, whatever the action (existing rule). |
| Claude hybrid session | Not covered. The CLI applies its own behavior. |
| Several devices | The settings are synced. Every device shows the same choice. |

## 7. Files touched

| File | Change |
| --- | --- |
| `src/twicc/synced_settings.py` | The two keys and their defaults; tolerant reading. |
| `src/twicc/cli/settings/_keys.py`, `src/twicc/cli/settings/command.py`, `src/twicc/cli/info/settings.py` | Both keys refused by the CLI, with a human-only reason, also in the `twicc info settings` owner hint. |
| `src/twicc/agent/auto_deny.py` | Message without the delay; the allowed values. |
| `src/twicc/agent/states.py` | `PendingRequest` action and delay; payload keys. |
| `src/twicc/agent/base_agent.py` | Timer reads the settings, chooses the value, interrupt fallback (rule 1), deny at once during a stop (rule 3), effective action. |
| `src/twicc/agent/timeline_hooks.py` | `auto_deny_after` from the request's delay. |
| `src/twicc/providers/claude_code/agent/agent.py` | Approve value; interrupt instant (soft interrupt and kill). |
| `src/twicc/providers/codex/agent/agent.py` | Approve value; follow-up only after a deny; release of main-thread requests on a soft interrupt (rule 2). |
| `src/twicc/agent/base_manager.py` | The interrupt / stop instant, taken when an interrupt or a stop is requested, whatever its origin (section 4.1). |
| `src/twicc/providers/pending_question.py`, `src/twicc/mcp/events/delivery.py`, `src/twicc/mcp/events/catalog.py` | `auto_action`. |
| `frontend/src/components/app/SettingsPopover.vue`, `frontend/src/stores/settings.js`, `frontend/src/constants.js` (`SYNCED_SETTINGS_KEYS`) | The settings block; the two keys synced. |
| `frontend/src/utils/pendingRequestDraftStorage.js` | The draft hash ignores `auto_action`. |
| `frontend/src/components/message/PendingRequestForm.vue`, `frontend/src/utils/autoDeny.js` | Action-aware countdown and tooltip; mirror constant removed. |
| `frontend/src/i18n/locales/*.json` | All new texts, in the five catalogs. |
| Skill docs, `SKILLS-AND-CLI.md`, `plugin.json` | Section 5.6. |

No database model change and no migration.

## 8. Testing

### 8.1 Automated

- Settings: defaults; an invalid stored value reads as the default; both keys refused by `twicc settings set` and `unset` with the human-only reason, and absent from `get` and the dump.
- Timer: `wait` arms nothing; `deny` and `approve` arm with the configured delay; the delay is read once, at arrival; a later change does not move an armed request.
- Resolution: `deny` gives the deny value and the auto-denied mark; `approve` gives the approve value and no auto-denied mark; `approve` after a soft interrupt or a kill request gives the deny value, also for a Codex sub-agent request and for an interrupt that sent nothing; the reported action switches to `deny` after an interrupt.
- Block: after an interrupt or a stop, a request armed later gets `deny` even with `approve`, until a message is sent to the session; the next message lifts it.
- Release: a Codex `yolo` soft interrupt resolves covered main-thread command/file requests at once with `decline`, pending or arriving later, also with `wait`; a request that arrives while a stop runs is denied at once; neither is marked auto-denied in the timeline.
- Codex: no label and no inject after an automatic approve; today's deny follow-up unchanged.
- Payload, `pending-requests` and `session.concluded`: `auto_action` and the delay for an armed request; no key for `wait`.
- Timeline: `auto_deny_after` equals the request's delay; an automatic approve has no `auto_denied` reason.
- Frontend: countdown label and tooltip for each action; the "After" label and the delay select hidden with `wait`.

### 8.2 Manual validation

Use the cheapest models (Claude `sonnet` + effort `low`, Codex `luna` + effort `low`).

1. Set `deny` + 30 s. A dangerous command waits 30 s, then is denied; the agent continues.
2. Set `approve` + 30 s. The command runs after 30 s. The countdown reads "Auto-approve".
3. Set `approve`, then soft-interrupt during the wait: the command does not run. This is a regression check only: on a Codex main thread and on Claude after the interrupt result, the command would not run anyway. The automated tests prove the fallback.
4. Set `wait`: no countdown; the request waits.
5. Codex, `wait`: soft-interrupt during a pending main-thread request. The form disappears at once, and the session returns to the user turn.
6. `twicc settings set approvalTimeoutAction approve` is refused.
