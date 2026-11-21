# Error stops in timeline speech

Date: 2026-11-21
Status: Passed independent review (4 rounds), awaiting owner approval.

## 1. Purpose

Timeline speech reads new timeline rows aloud. A listener with earbuds hears what happens and knows when to act.
It now announces a session that waits for the user (spec `docs/plans/2026-11-21-timeline-speech-waits-spec.md`).

It does not announce a session that **stops on an error**: an API error, an overloaded provider, a usage limit, an expired login, or a crash of the agent. The turn ends, the session no longer works, and the listener hears nothing.

This spec makes both readers announce such a stop, with a sentence that says what to do when the cause is known ("The session stopped: a usage limit is reached."). It also makes the timeline display show the stop as an error, not as a normal end.

## 2. Current behavior

Facts from the code (investigation and review of 2026-11-21).

### 2.1 The turn ends, the outcome is not on the row

- Every logical turn closes with an outcome: `normal`, `ended` or `provider_error` (`CompletionController.terminate`, `src/twicc/agent/completion.py`; `LogicalTurn.outcome`, `src/twicc/core/models.py`).
- A turn closes through three entry points: `BaseAgent._completion_terminate`, the direct `completion_controller.terminate` of the hybrid agent (`src/twicc/providers/claude_code/agent/hybrid/agent.py`, `observe_jsonl_observations`), and the implicit close in `BaseAgent._set_state(DEAD)` (`base_agent.py`: `"provider_error" if self.error else "ended"`).
- The `turn.ended` row is written later than the close: by `_persist_completion` (`base_manager.py`), from the snapshot queue or from publication retries. It is built by `record_logical_turn_boundary` (`src/twicc/agent/timeline_hooks.py`), which reads agent state at write time (`kill_reason`). For an `ended` or `provider_error` outcome:
  - `reason` is `kill_reason or "error"`. A soft interrupt also has no `kill_reason`, so `reason == "error"` does not tell an error from an interrupt;
  - `data.final_message` is absent (written only for `normal`);
  - the outcome itself is not stored.
- An agent that dies also writes `process.ended` (reason `error` or `auth_required`, `data.error`). An agent that stays alive (hybrid, Codex `failed` turn) writes no `process.ended`.
- The error text is never an `assistant_message.sent` row: it is an `API_ERROR` session item (`isApiErrorMessage`), outside the timeline.

### 2.2 Paths that stop a turn on an error

| Path | Detection | Agent | Outcome today | Data available at the stop |
|---|---|---|---|---|
| Claude SDK, `authentication_failed` | `AssistantMessage.error` (`providers/claude_code/agent/agent.py`) | dies, `kill_reason="auth_required"` | `provider_error` (explicit) | the error value |
| Claude SDK, other API error | `ResultMessage.is_error` without an interrupt → `_handle_error("Claude reported error: …")` | dies | `provider_error` | the `error` of the root `AssistantMessage` just before the result, when it has one; `ResultMessage.api_error_status` (HTTP status, CLI ≥ 2.1.110) |
| Claude SDK, SDK exception or CLI crash | `except (ClaudeSDKError, Exception)` | dies | `provider_error` | none (crash) |
| Claude SDK, start or send failure | "Failed to start process", "Failed to send message", `_record_start_failure` (`agent-start-failed`) | dies | `provider_error` when a turn is open | none (crash) |
| Claude hybrid, terminal API error | an `isApiErrorMessage` JSONL line (not a sidechain) → completion observation `provider_error` (`providers/claude_code/compute.py`, `extract_completion_observations`) → `hybrid/agent.py` | stays alive in `user_turn` | `provider_error` | the line's `error`, `apiErrorStatus`, `apiError` fields; today the observation (`CompletionObservation`, `live_sync.py`: `kind`, `ref_kind`, `native_id`, `line_num`) carries none of them |
| Claude hybrid, first paste failure | "First paste failed" (`hybrid/agent.py`) | dies | `provider_error` when a turn is open | none (crash) |
| Codex, terminal `error` notification (`will_retry` false) | `providers/codex/agent/agent.py` | dies, `kill_reason` `error` or `auth_required` (`_is_unauthorized_error`) | `provider_error` | `payload.error.codex_error_info` |
| Codex, `turn/completed` with status `failed` | `_completion_turn_outcomes` → `provider_error` | stays alive | `provider_error` | `turn.error.codex_error_info` (`TurnError`) |
| Codex, `Failed to open turn`, `Turn run failed`, `Goal continuation failed` | `_handle_error` | dies | `provider_error` | none (crash) |
| Codex, app-server dies mid-turn | the turn stream raises `TransportClosedError`; `agent.py` (`_run_turn`, and the goal path) calls `_transition_to_dead()` without `self.error` | dies | **`ended`** | none (crash) |
| Claude hybrid, tmux pane dies during a turn | `kill_reason="cli-exit"` (`hybrid/agent.py`) | dies | `ended` | none |

The value sets the code meets:

- Claude: the bundled CLI (2.1.327) writes 13 `error` values: `authentication_failed`, `oauth_org_not_allowed`, `account_on_hold`, `verification_required`, `billing_error`, `rate_limit`, `overloaded`, `invalid_request`, `model_not_found`, `server_error`, `unknown`, `max_output_tokens`, `cloud_credential_error`. The SDK type `AssistantMessageError` lists only 6, but the SDK passes the raw value through. Older CLIs (2.1.81 to 2.1.91) wrote 529 and 500 errors as `"error": "unknown"` with no `apiErrorStatus`; the current CLI writes `server_error` for an API at capacity, and recent lines carry `apiErrorStatus` (for example 403 on `authentication_failed`). A context overflow is `invalid_request` with `apiError: "message_over_context_limit"` (JSONL only).
- Provider processes share TwiCC's process group (Codex `subprocess.Popen` and the Claude SDK `anyio.open_process` start no new session). A backend stop (`devctl.py stop`/`restart` sends `SIGTERM` to the group; a terminal Ctrl-C hits the whole foreground group) reaches the app-server and the CLI at the same time as the backend, before the backend sets `kill_reason="shutdown"` (`interrupt_or_kill("shutdown")`, `base_manager.py`).
- During the run, `uvicorn.Server.serve()` replaces TwiCC's signal handler with its own (`capture_signals`, `handle_exit` only sets `should_exit`). TwiCC's handler, which sets the shutdown event of `run_server` (`cli/run.py`), runs only after uvicorn's graceful shutdown, when uvicorn replays the signal. So while the event loop processes the children's end of stream, the shutdown event is not set yet, `kill_reason` is `None` and the agent is not marked as stopping. The shutdown event is also a local of `run_server`: agents cannot read it.
- In-app stops call `request_shutdown()` directly, which sets the shutdown event before the providers are stopped with `kill_reason="shutdown"`.
- Codex: `CodexErrorInfoValue` (`src/openai_codex/generated/v2_all.py`) plus the object variants `httpConnectionFailed`, `responseStreamConnectionFailed`, `responseStreamDisconnected`, `responseTooManyFailedAttempts`, `activeTurnNotSteerable` (some carry `httpStatusCode`) and `inferenceHookDenied`.

### 2.3 Display and speech

- The timeline display draws `turn.ended` in two places: the turn rail in the `all` and `messages` views (`TimelineTurnLine.vue`: "Turn ended" / "Turn ended in {duration}"), and the plain row (`describeEvent.js`: "Turn ended", `circle-check`, severity `success`). `withoutEmptyTurns` (`frontend/src/utils/timeline/rows.js`) hides a finished turn with no other event inside it.
- The "Waits and problems" view lists `process.ended` problems only (`timeline_filters.py`: `problem_q`, `_PROBLEM_KINDS`, `view_kinds`, `possible_kinds`, `can_match`). A hybrid or Codex `failed` stop is invisible there.
- Timeline speech reads none of these rows, in either mode: final-only mode needs a `final_message`, absent here; all-messages mode reads `assistant_message.sent` rows, and the error is not one of them.

## 3. Scope

In scope:

- a new field on `turn.ended` with the category of the error that stopped the turn (section 4);
- the categories and their mapping per path, and where the category is kept until the row is written (section 5);
- reading these rows in both readers and on Android (sections 6 to 9, 11);
- the timeline display of these rows (section 10).

Out of scope: section 12.

## 4. The `stop_error` field

- `TurnEndedData` gets a new field **`stop_error: str | None = None`**: the category of the error that stopped the turn (section 5).
- It is set when the logical turn's outcome is `provider_error` (which includes the Codex app-server crash of section 5.4), except for an external stop (section 5.5). A turn that ends normally, on an interrupt, on a stop the user asked for, or on a timeout never carries it.
- It is stored only when set: `validate_data` drops it when `None`, so every other `turn.ended` row keeps its stored shape.
- `turn.*` rows have no `STARTED_OF` entry: nothing inherits it.
- `SCHEMA_VERSION` goes from 9 to 10 (`src/twicc/core/timeline.py`).
- The CLI/MCP timeline projection passes `data` through, so it shows the field. No CLI/MCP documentation lists the payload fields of `turn.ended` today (`twicc-timeline/SKILL.md`, `SKILLS-AND-CLI.md`, `src/twicc/mcp/descriptions.py`); the plan checks it again and documents the field only if such a list exists (a `SKILL.md` change bumps the plugin version).
- Rows written before this change have no field: they are not read (section 6) and keep today's display.

## 5. Categories

### 5.1 Values

| Value | Meaning for the listener |
|---|---|
| `auth` | the provider login or credentials are no longer accepted: log in again |
| `limit` | a usage, rate or billing limit is reached: wait, or change the plan or the model |
| `unavailable` | the provider is overloaded or unreachable: retry later |
| `context` | the conversation is too long for the model: compact or start a new session |
| `refused` | the provider rejected the request (bad request, unknown model, policy, account on hold) |
| `provider` | another provider error, or a provider error without a known category |
| `crash` | the agent stopped on an error that is not a provider error (an SDK, CLI, app-server or TwiCC failure) |

### 5.2 Mapping

The mapping is a pure function per provider. First match wins. An unknown or non-string value never raises: it falls to the next rule, and finally to `provider`.

**Claude** (the `error` value of the SDK message or of the hybrid JSONL line):

| `error` | Category |
|---|---|
| `authentication_failed`, `oauth_org_not_allowed`, `verification_required`, `cloud_credential_error` | `auth` |
| `rate_limit`, `billing_error` | `limit` |
| `overloaded`, `server_error` | `unavailable` |
| `invalid_request` with `apiError == "message_over_context_limit"` (hybrid line only: the SDK message has no `apiError`) | `context` |
| `invalid_request`, `model_not_found`, `account_on_hold` | `refused` |
| `max_output_tokens` | `provider` |
| `unknown`, absent, any other value | the HTTP status rule below |

HTTP status rule (Claude: `ResultMessage.api_error_status` on the SDK path, `apiErrorStatus` on the hybrid line; Codex: `httpStatusCode` of an object variant):

| Status | Category |
|---|---|
| 401, 403 | `auth` |
| 429 | `limit` |
| 500–599, 529 | `unavailable` |
| any other 4xx | `refused` |
| absent or any other value | `provider` |

**Claude SDK, which message:** only a root `AssistantMessage` (`parent_tool_use_id` is `None`) counts, and only the last one received before the `ResultMessage` that stops the turn. A sub-agent's error or an error the CLI recovered from earlier in the turn never supplies the category.

**Codex** (`codex_error_info` of the `error` notification, or of `turn.error` on a `failed` turn):

| `codex_error_info` | Category |
|---|---|
| `unauthorized` (or the agent's unauthorized check on the `error` notification) | `auth` |
| `usageLimitExceeded`, `rateLimitExceeded`, `sessionBudgetExceeded` | `limit` |
| `serverOverloaded`, `internalServerError`, `flexUnavailable`, `policyCapacityUnavailable` | `unavailable` |
| `contextWindowExceeded` | `context` |
| `badRequest`, `modelNotFound`, `cyberPolicy`, `misalignmentPolicyViolation`, `inferenceHookDenied`, `tooManyDenials` | `refused` |
| object variant with `httpStatusCode` | the HTTP status rule above |
| object variant `httpConnectionFailed`, `responseStreamConnectionFailed`, `responseStreamDisconnected`, `responseTooManyFailedAttempts` without a status | `unavailable` |
| `threadRollbackFailed`, `sandboxError`, `activeTurnNotSteerable`, `other`, absent, any other value | `provider` |

**Crash paths** (`crash`): the Claude SDK exception or CLI crash, the Claude start and send failures, the hybrid first paste failure, the Codex `_handle_error` paths, the Codex app-server crash (section 5.4), and any other path that ends a turn with outcome `provider_error` and records no category.

### 5.3 Where the category lives until the row is written

- The category is bound to the **turn**, not to the agent: the agent records it for the turn id before the turn closes, on every close entry point of section 2.1.
- The `turn.ended` row reads it from there when it is written, also when the write is a publication retry. A next turn of the same agent (hybrid, Codex `failed`: the agent stays alive) never overwrites or resets the category of a turn whose row is not written yet.
- On the hybrid path, the completion observation carries the category (or the raw `error`, `apiErrorStatus`, `apiError` values) from the JSONL computation to the agent, so the agent can bind it to the turn it closes.

### 5.4 Codex app-server crash

- Today, when the Codex app-server dies during a turn while no stop was requested, the agent dies with outcome `ended` and no error: the stop is silent and looks like an interrupt.
- New rule: a `TransportClosedError` of the turn stream (in `_run_turn` and in the goal path) is a crash when **no stop was requested**: `kill_reason` is not set, the agent is not marked as stopping (`_stop_requested`, set by `mark_stopping` before `interrupt_or_kill` can await), and the death is not an external stop (section 5.5). Codex has no interrupt flag to check: a soft interrupt never closes the transport, and every requested stop sets `kill_reason` or the stopping mark before it closes the transport.
- On a crash, the agent records the category `crash` for the open turn, sets `kill_reason="error"`, an error text and its UI message (key `backend.codex.appServerClosed`, "The Codex app-server stopped unexpectedly.", in the 5 catalogs; the `stderr` tail of the `TransportClosedError` may follow the text as a diagnostic), then dies. The outcome becomes `provider_error` (the death rule of `_set_state(DEAD)`).
- What changes, all intended: `turn.ended` carries `stop_error: "crash"`; `process.ended` carries `data.error` and its UI message (its reason was already `kill_reason or "error"`, shown as "Crashed"); the error toast shows; `wait-reply` returns `provider_error` instead of `ended` for that turn.
- A transport close during a requested stop or an external stop (section 5.5) keeps today's behavior.

### 5.5 External stop

A death is **not** a crash, and the turn gets no `stop_error`, when any of these three conditions holds at the moment the agent classifies it:

1. **A process-wide "backend stop requested" flag is set.** TwiCC sets it as soon as a stop signal arrives: it runs its own subclass of `uvicorn.Server` whose `handle_exit` sets the flag, then calls the parent's. `request_shutdown()` sets the same flag for in-app stops. The flag is a module-level threading event that agents read. Reason: the Python signal handler runs on the main thread, which is also the thread that must run before the loop processes a child's end of stream, so the flag is set first in practice.
2. **The provider process ended on a stop signal, or cleanly.** Before it classifies a crash, the agent reads the exit status of its provider process (Codex: the app-server process `returncode`, `_proc` stays set until `close()`; Claude SDK: the `exit_code` of the `ProcessError`, or the transport process `returncode` on paths that only carry it in a message text, such as the "Failed to send message" `CLIConnectionError`; otherwise the status is unknown).
   - An end by `SIGTERM`, `SIGINT` or `SIGHUP` (return code −15, −2, −1, or exit status 143, 130, 129) is an external stop. A clean exit (status 0) is not a crash either: the Codex app-server can drain and exit 0 on a stop signal.
   - `SIGKILL` (for example the out-of-memory killer), `SIGSEGV`, `SIGABRT` and any other non-zero exit stay crashes. An unknown status does not prevent the crash classification.
   - The status is read **before** the agent closes or terminates the provider process itself (`client.close()` sends `SIGTERM`; the Claude `_shutdown_sdk_client` terminates the CLI). A status caused by TwiCC's own terminate never counts.
   - The agent waits for the status only when the stream or the transport reports that the process ended, and at most **1 second**, without blocking the event loop (a non-blocking poll with `asyncio.sleep`, or a wait in a worker thread; never the shared asgiref thread). When the process is still alive (a failure that is not a process death), it classifies at once.
   - This removes the race of condition 1, and also covers a person who stops the provider process on purpose.
3. **`kill_reason == "shutdown"`.**

- It applies to every crash path: the Codex rule of section 5.4, the Claude SDK exception path, and the others of section 5.2. A provider error that the provider reports itself (an API error, a Codex `error` notification, a `failed` turn) is not affected: it is not a process death.
- The check runs once, when the agent classifies the stop and binds the category to the turn (section 5.3). A later write of the row, a publication retry included, never checks again and never drops a category already bound.
- The turns of an external stop keep today's outcome and reason; only the `stop_error` field and the crash classification are withheld.
- Reason: a backend stop or restart signals the provider processes at the same time as the backend (section 2.2). Without this rule, every session in a running turn would be announced as crashed at each restart, while the native reader still runs.

## 6. What is read

| Row | Read when |
|---|---|
| `turn.ended` | `data.stop_error` is a non-empty string, **and** the stop is not already handled (section 7), **and** the session passes the visibility rules (section 8) |

- A value of section 5.1 reads its sentence. Any other non-empty string (a future value) reads the `provider` sentence: the row says the turn stopped on an error, which is enough to warn.
- Read in both modes (all messages, final messages only). Summaries never apply: the sentence is a fixed text.
- `process.ended` is not read (it would announce the same stop twice when the agent dies). The `API_ERROR` item is not a timeline row.

## 7. A stop already handled

- A stop is read only if the session has not started a new turn since: at selection, no `turn.started` row of the same session has a higher `id` than the `turn.ended` row. "Higher `id`" is the timeline's order rule.
- Example: the user saw the error on screen and clicked "Retry" before the reader reached the row. The new turn already runs: the warning is obsolete.
- TwiCC has no automatic retry, and a Codex goal continuation stops after a `failed` turn: a new turn after a stop usually comes from a person or a scheduled message, which makes the warning obsolete too.
- Accepted case: a hybrid agent stays alive after a `provider_error` stop, and its CLI can open a turn by itself (when a background shell ends, or on a task notification). Such a turn also makes the stop count as handled, and the warning is not read. If that turn fails too, its own stop is read.
- A stop found handled leaves the queue without being consumed and without a sentence, like a wait found over.
- Both readers check it at selection (the queue head, just before speaking), with the failure rule of the open-wait check of the waits spec (section 7 there). This check is separate from the open-wait check: the open-wait check stays for wait rows only.
- A started reading is never interrupted when a new turn starts.

## 8. Visibility

The rules of assistant messages and waits apply, with no exemption:

- a row of a muted session (`mute_on_user_turn`) is read only when the listener includes muted sessions;
- a row of a hidden session is never read;
- the `hidden.ended` cutoff applies.

## 9. Sentences

### 9.1 Rules

- One fixed sentence per category, translated in the 5 catalogs, following `docs/i18n-glossary.md`:
  - provider → fr "fournisseur", es "proveedor", de "Anbieter", pt-BR "provedor";
  - usage → fr "utilisation", de "Nutzung" (never "Verbrauch"); quota is a usage limit of a provider;
  - conversation → fr "conversation", es "conversación", de "Unterhaltung", pt-BR "conversa";
  - logging in: the glossary has no sign-in entry and its "reconnect" entry is the peer and network sense. The sentence follows the existing catalog wording for the provider login ("Login required" / fr "Connexion requise", key `en.json`/`fr.json` line 2641 area): fr "vous connecter à nouveau", never "vous reconnecter".
- The register of each language: fr "vous", es "tú", de "du", pt-BR "você".
- No slot: no error text, no model name, no HTTP code. The error text can be long, technical or in English.
- The context announcement precedes the sentence: project, then session, as for an assistant message.

### 9.2 Table

| Category | Catalog key (`session.timelineSpeech.stop.<key>`) | Wire key (in `wait_texts`) | English | French |
|---|---|---|---|---|
| `auth` | `auth` | `stopAuth` | The session stopped: you need to log in again. | La session s'est arrêtée : vous devez vous connecter à nouveau. |
| `limit` | `limit` | `stopLimit` | The session stopped: a usage limit is reached. | La session s'est arrêtée : une limite d'utilisation est atteinte. |
| `unavailable` | `unavailable` | `stopUnavailable` | The session stopped: the provider is unavailable for now. | La session s'est arrêtée : le fournisseur est indisponible pour le moment. |
| `context` | `context` | `stopContext` | The session stopped: the conversation is too long. | La session s'est arrêtée : la conversation est trop longue. |
| `refused` | `refused` | `stopRefused` | The session stopped: the provider rejected the request. | La session s'est arrêtée : le fournisseur a rejeté la requête. |
| `provider` | `provider` | `stopProvider` | The session stopped on a provider error. | La session s'est arrêtée sur une erreur du fournisseur. |
| `crash` | `crash` | `stopCrash` | The session stopped on an error. | La session s'est arrêtée sur une erreur. |

The plan writes the de, es and pt-BR versions. The owner can still adjust the wording.

## 10. Timeline display

- A `turn.ended` row with `stop_error` is an error, in every place that draws it:
  - the turn rail (`TimelineTurnLine.vue`): "Turn stopped by an error", or "Turn stopped by an error after {duration}", instead of "Turn ended" / "Turn ended in {duration}";
  - the plain row (`describeEvent.js`): the same wording, severity `danger`, the icon of `process.ended` (`power-off`);
  - both show the category as a short tag ("Login required", "Usage limit", "Provider unavailable", "Conversation too long", "Request rejected", "Provider error", "Error"), translated in the 5 catalogs.
- A stopped turn is never hidden as an empty turn: `withoutEmptyTurns` keeps a turn whose `turn.ended` has `stop_error`, even with no other event inside.
- The "Waits and problems" view lists these rows. The server adds `turn.ended` with `stop_error` to its problem filter and to every function derived from the problem kinds (`problem_q`, `_PROBLEM_KINDS`, `view_kinds`, `possible_kinds`, `can_match`), and their docstrings follow. The existing test that pins the server's problem list against the frontend severity covers the new rows.
- A row without the field keeps today's display.
- When the agent dies, the display shows both rows, `turn.ended` and `process.ended`, both as errors. This is accepted: they say two things (the turn failed, the process ended).

## 11. Readers

- Both readers apply sections 6 to 9 the same way. The read rule and the category-to-key rule live in one pure description, in Python and JS, pinned by a parity test, like the waits (`tests/test_timeline_wait_speech_sync.py`). The category mapping of section 5.2 is backend-only (it runs in the agents), with its own unit tests.
- **Final-only mode.** The native final-only range already includes the `turns` family (`native_timeline.py`, refresh filter): `turn.ended` rows reach it. Both readers keep stop rows pending in that mode, as fixed-text rows.
- **Fixed texts and recovery.** Stop rows are fixed-text rows: never summarized, kept pending in both modes, restored after a non-fresh native recovery (`pending_event_ids`), checked again at selection (section 7).
- **Templates, no new wire field.** The native reader takes its sentences from the browser. The 7 sentences travel in the existing `listen` field **`wait_texts`**, under their wire keys of section 9.2. The browser merges the `session.timelineSpeech.stop.*` block into the `wait_texts` object it sends; the native reader keeps the stop wire keys as well as the wait keys.
  - Reason: the Android app 0.5.35 already keeps and replays `wait_texts` whatever its keys (letters only, at most 64 entries; 13 + 7 = 20). No Android change, no new APK.
  - An activation without them (an older app, or an activation started before the upgrade) uses the English sentences.
- **Watermark.** A stop reading moves no watermark (native, web, Android checkpoint), for the reason of the waits spec: the `turn.ended` row is written at once by the agent, while the last assistant messages of the turn can arrive later through the file watcher.
  - The native candidate frame of a stop reading carries the existing mark **`"wait": True`**; the native and web readers mark a stop reading like a wait reading. The Android app 0.5.35 skips its checkpoint for any candidate with that mark. The mark therefore means "a fixed text written at once by the agent; do not move the checkpoint", for waits and stops alike. The mark is decided as "wait row or stop row"; the open-wait check stays for wait rows only (section 7).
  - Accepted limit: an Android app older than 0.5.35 moves its checkpoint on a stop reading, as on a wait reading.
- **Order.** A stopped turn has no `final_message`, so final-only mode reads only the stop sentence. In all-messages mode, an assistant message of the turn that arrives after the stop row was read is read after the stop sentence: accepted, as for waits.
- The other existing reading rules stay: activation boundary, backlog rules after a network loss (recovery cutoff of 120 s in both readers), deduplication. A stop that happened before listening started, or during a long outage, is not read.

## 12. Out of scope

- A hybrid failure that writes no `isApiErrorMessage` line: the turn stays open until the 3-hour inactivity timeout. A separate fix.
- A hybrid tmux pane that dies during a turn (`kill_reason="cli-exit"`, outcome `ended`): the user can end the CLI on purpose (`/exit`, closing the pane), so it is not an error. Not read.
- Claude `RateLimitEvent` (`status = "rejected"`): not handled by TwiCC today. A separate subject.
- A Claude SDK API error followed by `ResultMessage.is_error == False`: the turn ends `normal` and no stop is detected. No fixture shows the CLI does it; if it happens, it is a separate fix.
- A context overflow on the Claude SDK path: the SDK message has no `apiError`, so it reads `refused`. Accepted.
- A 529 or 500 written by an old Claude CLI (`"error": "unknown"` without `apiErrorStatus`): it reads `provider`. Accepted; current CLIs write `server_error` or carry the status.
- Stops outside a turn (a process that dies while idle), timeouts (`timeout_assistant_turn`: outcome `ended`), and deliberate stops: not read.
- Reading the error text, the model or the HTTP code.
- Changes to MCP events, the Retry button, or `wait-reply` beyond the Codex crash of section 5.4.
- Rows written before this change: no backfill.

## 13. Acceptance

- A turn that ends with outcome `provider_error` writes `turn.ended` with `stop_error` set to the category of section 5.2, on each path of section 2.2. A `normal` or `ended` turn never carries the field.
- A backend stop or restart during a running turn (group `SIGTERM`, Ctrl-C) writes no `stop_error` and gives no reading, for Codex and for the Claude SDK path, even when the provider process dies before the backend sets `kill_reason` (section 5.5). A provider process ended by `SIGKILL`, `SIGSEGV` or `SIGABRT` during a turn is a crash.
- The category reaches the row on every close entry point, also after a publication retry, and the next turn of a live agent never changes it. The hybrid observation carries it from the JSONL line.
- The Claude mapping covers the 13 CLI values and the HTTP status rule (unit test: `error: "unknown"` with status 529 gives `unavailable`); the Codex mapping covers every `CodexErrorInfoValue`, the object variants and their status. Only root SDK messages count.
- The Codex app-server crash during a turn without a requested stop gives `stop_error: "crash"`, `process.ended` with `data.error` and the `backend.codex.appServerClosed` UI message, outcome `provider_error`; a transport close during a requested stop (`kill_reason` set or `_stop_requested`) or an external stop (section 5.5) keeps today's behavior.
- A `turn.ended` with `stop_error`, of a visible session, not handled, is read in both modes, by both readers, after the context announcement, with the sentence of section 9.2.
- A stop followed by a new `turn.started` of the same session before its selection is not read, also after a native recovery. A stop still unhandled after a native recovery is read. A started reading is not interrupted by a new turn.
- A stop of a hidden session is never read; of a muted session, only when muted sessions are included; at or before the `hidden.ended` cutoff, not read.
- An unknown non-empty `stop_error` reads the `provider` sentence. A row without the field is not read. `process.ended` is never read.
- A stop reading moves no watermark (native, web, Android checkpoint with app 0.5.35), and the open-wait check never runs for it.
- An older app or an activation without the stop sentences reads English, never an error.
- The display shows a stopped turn as an error with its category on the rail and on the plain row; an empty stopped turn stays visible; the "Waits and problems" view lists it; the server filter, `view_kinds`/`possible_kinds`/`can_match` and the frontend severity agree.
- The parity test covers the read rule and every category of section 5.1, plus unknown, empty and malformed values.
