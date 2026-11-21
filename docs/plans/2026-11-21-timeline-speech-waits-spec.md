# Waits in timeline speech

Date: 2026-11-21
Status: Passed independent review (3 rounds), awaiting owner approval.

## 1. Purpose

Timeline speech reads new timeline rows aloud. A listener with earbuds hears what happens without looking at the screen.
Today it reads assistant messages (all of them, or only the final ones), completed manual compactions, and some peer-messaging rows (spec `docs/plans/2026-11-20-timeline-speech-peer-events-spec.md`).

It does not read that a session **waits for the user**: a question, an approval, a form. The session is blocked until the user answers. The listener does not know that they must act.

This spec makes both readers announce such a wait, with a sentence that names the kind of block ("A question is waiting for you.", "A command is waiting for your approval.").

## 2. Current behavior

- A session waits for the user while its agent holds at least one pending request (`BaseAgent._pending_requests`, `src/twicc/agent/base_agent.py`).
- The timeline already records each wait as an interval (session timeline design, `docs/plans/2026-10-13-session-timeline-design.md`, section on `awaiting_input.*`):
  - `awaiting_input.started` when the agent goes from no pending request to at least one;
  - `awaiting_input.ended` when the last pending request clears, when the process dies, and at boot for a process lost while it waited (`timeline_boot._reconcile_lost_processes`).
  - Requests added or removed while the interval is open write nothing.
- The `started` row stores `request_type` and `tool_name` of the **opening request** (`AwaitingInputStartedData`, `src/twicc/core/timeline.py`). In this spec, the opening request is the oldest pending request when the `started` row is written: `timeline_hooks.record_process_changes` reads `pending_requests[0]` at that moment (`_first_pending`).
  - The write happens after the agent's notification, on a worker thread. If the first request is already answered by then, the row names a later request, or none (`request_type` `None`). This spec accepts it: such a row falls to a generic sentence (section 5.2).
- `awaiting_input.ended` repeats these two fields (`AwaitingInputEndedData`; `inherit_started_fields` copies the fields declared on the `ended` type from the open `started` row). With reason `auto_denied`, it also stores `auto_deny_after`.
- The timeline display shows both rows (`describeEvent.js`, `AWAITING`). Both rows belong to the `waits` filter family (`timeline_filters.py`).
- Neither reader reads them:
  - the web reader (`frontend/src/stores/timelineSpeech.js`) admits only assistant messages, final messages, manual compactions and peer rows;
  - the native reader (`src/twicc/tts/native_timeline.py`), which drives the Android app, does the same. In final-only mode (the default), its range is filtered to the families `turns`, `organization`, `compactions`, `peers`: wait rows never reach it.

### 2.1 Auto-deny

- In `bypassPermissions`, the Claude Code CLI still asks for some dangerous actions. TwiCC denies such a request after `AUTO_DENY_DELAY_SECONDS` (120 s) without an answer, and the agent continues (`src/twicc/agent/auto_deny.py`, spec `docs/plans/2026-10-08-bypass-approval-auto-deny-spec.md`).
- Only the Claude SDK agent arms it (`providers/claude_code/agent/agent.py`): a `tool_approval` request, a tool in `AUTO_DENY_TOOLS` (`Bash`, `PowerShell`, `Monitor`, `Write`, `Edit`, `MultiEdit`, `NotebookEdit`), a trusted project, and the `bypassPermissions` mode. The hybrid agent and Codex never arm it.
- An armed request carries `auto_deny_at` (`PendingRequest`, `src/twicc/agent/states.py`). It is set before the request is registered (`_await_pending_request`), so it is known when the `started` row is written.
- The `started` row does not store it today.

## 3. Inventory of the requests

| Provider | `request_type` | `tool_name` | What it is |
|---|---|---|---|
| Claude (SDK and hybrid) | `ask_user_question` | `AskUserQuestion` | a question with choices |
| Claude SDK | `ask_user_question` | `elicitationForm` | a form sent by an MCP server |
| Claude SDK | `ask_user_question` | `elicitationUrl` | an MCP link to open |
| Claude (SDK and hybrid) | `tool_approval` | `ExitPlanMode` | a plan to approve |
| Claude (SDK and hybrid) | `tool_approval` | any other tool (`Bash`, `Edit`, `WebFetch`, `mcp__…`, …) | a tool approval |
| Codex | `ask_user_question` | `toolRequestUserInput` | a question |
| Codex | `ask_user_question` | `elicitationForm`, `elicitationUrl` | an MCP form or link |
| Codex | `ask_user_question` | `planImplementation` | the plan is ready: implement it or stay in Plan mode |
| Codex | `tool_approval` | `commandExecution` | a command to approve |
| Codex | `tool_approval` | `fileChange` | a file change to approve |
| Codex | `tool_approval` | `permissions` | a request for more permissions |
| Codex | `tool_approval` | `mcpToolCall` | an MCP tool call to approve |
| Codex | `tool_approval` | `autoReviewDenial` | Auto-review denied an action; the user can override it |
| Claude hybrid | `hybrid_terminal` | the original tool | a hybrid request whose GUI channel expired: answer it in the terminal |

- `hybrid_terminal` never opens an interval: a pending request switches to it after the hook delay (`hybrid/agent.py`, `_schedule_gui_expiry`), while the interval is already open. It writes no row.
- Some requests never become pending, so they never open an interval (auto-approved before any pending request exists):
  - TwiCC's own MCP tools (`mcp__twicc__*`);
  - the requests that target only the session's artifacts and scratch directories;
  - the Codex MCP tool-call approvals in the `yolo` mode (`codex/agent/agent.py`).
- Codex **async questions** (`request_user_input_async`, spec `docs/plans/2026-10-05-codex-async-questions-composer-spec.md`) create no pending request: they do not suspend the turn, and the turn ends with a final message that is already read. They are not waits and stay out of this spec.
- When Codex's elicitation feature is off, `toolRequestUserInput` also carries MCP tool approvals (`codex/agent/approvals.py`, module notes). They read as a question (section 5.2, line 4). This spec accepts it: the listener still learns that the session needs them.

## 4. What is read

| Row | Read when |
|---|---|
| `awaiting_input.started` | the wait is **not armed** for auto-deny (section 6), **and** the wait is **still open** when its sentence is built (section 7), **and** the session passes the visibility rules (section 8) |

- `awaiting_input.ended` is never read.
- One wait gives at most one sentence. A second request added while the interval is open gives no sentence: the session is already announced as blocked.
- A `started` row with `request_type` `hybrid_terminal` is not read (it does not occur today, section 3).
- Wait rows are read in both modes (all messages, final messages only). Summaries never apply to them: the sentence is a fixed text, like a manual compaction.
- Accepted repeat: a hybrid prompt survives a backend restart in tmux. At boot, `_reconcile_lost_processes` closes its interval, then the hooks watcher registers the prompt again as a new pending request (`hybrid/agent.py`, `_register_permission_request`). This opens a new interval, so a listener who listens across the restart hears the same wait again.

## 5. Sentences

### 5.1 Rules

- One fixed sentence per case, translated in the 5 catalogs, following `docs/i18n-glossary.md` (approval → fr "approbation", permission → fr "autorisation", deny → fr "refuser", es "denegar", de "ablehnen", pt-BR "negar", question → fr "question", request → fr "demande", plan → fr "plan", MCP kept) and each language's register (fr "vous").
- Auto-review uses the term of the existing catalogs, in the form of `session.autoReview.*` (not the settings label `agentSettings.permission.autoReview`, which de writes "Auto-Prüfung"): fr "revue automatique", es "revisión automática", de "automatische Prüfung", pt-BR "revisão automática". A voice would mispronounce the English name in another language.
- The glossary's "command" is a slash command or a palette entry. A shell command is therefore "shell command" (fr "commande shell").
- No slot: the sentence never reads a tool name, a question text, a command or a path. A tool name like `mcp__server__tool` reads badly aloud, and the request content can be long or sensitive.
- The case comes from `request_type` and `tool_name` of the `started` row (section 5.2). The rule is a pure function, the same in both readers.
- The context announcement precedes the sentence, as for an assistant message: the project when it changes, then the session title when it changes, and the full context again after a long silence.

### 5.2 Cases

The first matching line wins.

| # | `request_type` | `tool_name` | Key | English | French |
|---|---|---|---|---|---|
| 1 | `ask_user_question` | `planImplementation` | `planReady` | The plan is ready and waits for your decision. | Le plan est prêt et attend votre décision. |
| 2 | `ask_user_question` | `elicitationForm` | `form` | A form is waiting for you. | Un formulaire vous attend. |
| 3 | `ask_user_question` | `elicitationUrl` | `link` | A link is waiting for you to open it. | Un lien à ouvrir vous attend. |
| 4 | `ask_user_question` | any other value (`AskUserQuestion`, `toolRequestUserInput`, unknown, empty) | `question` | A question is waiting for you. | Une question vous attend. |
| 5 | `tool_approval` | `ExitPlanMode` | `planApproval` | A plan is waiting for your approval. | Un plan attend votre approbation. |
| 6 | `tool_approval` | `autoReviewDenial` | `autoReview` | Auto-review denied an action: your decision is needed. | La revue automatique a refusé une action : votre décision est attendue. |
| 7 | `tool_approval` | `Bash`, `PowerShell`, `Monitor`, `commandExecution` | `command` | A shell command is waiting for your approval. | Une commande shell attend votre approbation. |
| 8 | `tool_approval` | `Edit`, `Write`, `MultiEdit`, `NotebookEdit`, `fileChange` | `files` | A file change is waiting for your approval. | Une modification de fichiers attend votre approbation. |
| 9 | `tool_approval` | `WebFetch`, `WebSearch` | `web` | Web access is waiting for your approval. | Un accès au web attend votre approbation. |
| 10 | `tool_approval` | `permissions` | `permissions` | A request for more permissions is waiting for you. | Une demande d'autorisations supplémentaires vous attend. |
| 11 | `tool_approval` | `mcpToolCall`, or a name that starts with `mcp__` | `mcpTool` | An MCP tool is waiting for your approval. | Un outil MCP attend votre approbation. |
| 12 | `tool_approval` | any other value | `approval` | An approval request is waiting for you. | Une demande d'approbation vous attend. |
| 13 | `hybrid_terminal` | any | — | not read (section 4) | — |
| 14 | any other value, or none | any | `request` | A request is waiting for you. | Une demande vous attend. |

- Matching on `tool_name` is exact and case-sensitive, except the `mcp__` prefix of line 11.
- A tool name added later by a provider falls to line 4, 12 or 14: a correct generic sentence, never an error.
- A row with `request_type` `None` (no pending request was left when the row was written, section 2) falls to line 14.
- The owner approved this level of detail (2026-11-21). The plan writes the de, es and pt-BR versions, and the owner can still adjust the wording.

## 6. Auto-deny

- A wait whose opening request is armed for auto-deny is **never read**. The agent continues by itself after the delay: the listener does not need to act.
- The `started` row records whether the opening request (section 2) is armed: a new field **`auto_deny_armed: bool | None = None`**, true when `PendingRequest.auto_deny_at` is set.
  - It is stored only when true. `validate_data` drops it when `None`, on **both** payload types, as it drops `answers` on `AwaitingInputEndedData` today. Without the drop, every unarmed row would store `auto_deny_armed: null`.
  - The field is added to `AwaitingInputStartedData` **and** to `AwaitingInputEndedData`, as the session timeline design requires (an `ended` kind has the fields of its `started` kind). `inherit_started_fields` copies it to the `ended` row only when the `started` row stores it, so only a true value. It stays true there, also when a human answered: it says the request was armed, not that it was denied.
  - The name must differ from `auto_deny_after`. `auto_deny_after` is the delay that the `ended` row stores only with reason `auto_denied`. Sharing that name would make every `ended` row of an armed wait inherit a delay, also when a human answered.
  - The field changes the payload shape: `SCHEMA_VERSION` goes from 8 to 9 (`src/twicc/core/timeline.py`).
  - The CLI/MCP timeline projection passes `data` through unchanged, so it shows the field. The plan checks whether a documentation of the timeline command lists the payload fields of this kind, and updates it if so (a `SKILL.md` change bumps the plugin version).
- Rows written before this change lack the field: they count as not armed.
- Accepted limit: the decision uses the opening request only. If an armed request opens the interval and a request that needs the user (a question) is added before the interval closes, the wait is not read, and the second request gives no row (section 4). This needs two parallel requests in one turn of a `bypassPermissions` session: rare.

## 7. A wait that is already over

- A wait is read only if it is still open when its sentence is built, just before the reading starts. An answered wait needs nothing from the listener.
- "Still open" means: no `awaiting_input.ended` row of the same session has a higher `id` than the `started` row. "Higher `id`" is the timeline's order rule (session timeline design, section 3): `ended` rows written at boot carry back-dated times.
  - A process that dies writes its `ended` row (section 2). A backend that stops without it writes it at the next boot. So a wait never stays open after its process.
- A wait found over leaves the queue without being consumed and without any sentence, like a settled peer row (peer speech spec, section 4).
- **When.** Both readers check it at selection: when the wait row is the queue head and its reading is about to start. Earlier checks are allowed (at admission, or when the source delivers the matching `ended` row), as optimizations. The check at selection stays the rule.
- A reading that has started is never interrupted when its wait ends.
- A failure to read this state follows the existing failure rule of peer facts in each reader.
- Accepted limit: `record_event_sync` logs and swallows a write error. A lost `ended` row of a process that then died leaves its wait "open" for ever. Such a wait can be read although it is over. Boot does not repair it, because its `ProcessRun` is already `DEAD`.

## 8. Visibility: hidden and muted sessions

- The rules of assistant messages apply, with no exemption:
  - a row of a muted session (`mute_on_user_turn`) is read only when the listener includes muted sessions;
  - a row of a hidden session is never read;
  - a row at or before the `hidden.ended` row of a session hidden then shown again is not read (the existing cutoff).
- The received-message exemption of the peer speech spec (section 7) does not apply to wait rows. The speech-only source that carries received messages of hidden sessions does not carry wait rows.
- The hidden and muted states are checked again when the sentence is built, as for the other rows.
- This mute rule differs from the browser notifications on purpose. `processStateNotifications.js` applies `mute_on_user_turn` only to the end of a turn, and still notifies a pending request of a muted session. For speech, the owner chose the rule of assistant messages (2026-11-21). The implementation must not align speech with the notifications.

## 9. Readers

- Both readers apply sections 4 to 8 the same way. The same rows give the same sentences.
- The rules of section 4 that depend only on the row (armed, `hybrid_terminal`) and the case rule of section 5.2 live in one pure description, written in Python and in JS. A parity test runs both on one case table and pins the English texts to `en.json`, as for peer speech (`tests/test_timeline_peer_speech_sync.py`).
- **Final-only mode.** The native final-only range adds the `waits` family. The web reader keeps wait rows in its queue in that mode, as it keeps manual compactions and peer rows.
- **Fixed texts.** Wait rows are fixed-text rows in both readers: never summarized, kept pending in both modes.
- **Templates.** The native reader has no translation catalog. The browser sends the localized sentences when it enables native listening, as it sends the compaction sentence and the peer templates. The backend uses them. An activation without them (an older Android app, or an activation started before the upgrade) uses the English sentences until the next activation. The app sends them only when it has some.
- **Protocol.** The sentences travel in a new `listen` field, `wait_texts`: an object keyed by the sentence keys of section 5.2, validated like `peer_texts` (`native_protocol.py`: bounded number of entries, ASCII-letter keys, bounded strings). The native reader keeps only the known keys, as it does for `peer_texts`. A backend downgrade refuses an Android replay that carries the new field: the same accepted risk as the peer templates.
- **Android.** The app keeps these sentences in its listening state and replays them on recovery and resume, without the WebView, as it does for the compaction sentence and the peer templates. This covers the bridge that receives them from the page (`NativeTtsBridge.kt`), the protocol model (`TtsProtocol.kt`) and the listening state (`TtsState.kt`).
- **Recovery.** A pending wait row survives a non-fresh recovery of the native reader (a short network loss, a reopened native session), like a pending peer row or a pending manual compaction (`pending_event_ids`). The wait is checked again before it is read (section 7): a wait answered during the outage is not read, a wait still open is read.
- **Watermark.** A started wait reading does not move the watermark, as a final-message reading does not today. The `started` row is written at once by the agent. The assistant message that comes before it in the session arrives later through the file watcher, with an earlier `occurred_at`. If a wait reading moved the watermark, that message could fall more than the margin before it and never be read (all-messages mode).
  - This covers the three watermarks: the native reader's (`TimelineListener.started`), the web reader's (`rememberStart`), and the Android app's recovery checkpoint (`TtsState.kt`, `checkpoint` and `checkpointEvents`). A non-fresh recovery sends that checkpoint as its boundary, so it must not move either.
  - Today the app tells a final-message reading apart only by its `final_ending_id`. The native offer therefore marks a wait reading with its own field, `wait: true` on the candidate frame, and the app skips the checkpoint for it, as it does for a final message. The native reader keeps the same mark on its selected reading, so `TimelineListener.started` skips its own watermark.
  - Accepted limit: an older Android app ignores the mark and moves its checkpoint on a wait reading. After a non-fresh recovery, it can lose such a late assistant message, until the app is updated.
  - Accepted order: that late message is read after the wait sentence, since the queue is already past the wait when the message arrives.
- The other existing reading rules stay: the activation boundary (rows at or before the start are not read), the watermark rule for the other rows, the backlog rules after a network loss, deduplication.
- Consequences of the boundary rule, stated for clarity: a wait already open when listening starts is not read; a wait opened during an outage longer than the recovery cutoff is not read. The cutoff is 120 s in both readers: `RECOVERY_CUTOFF_MS` on the web, and the long-outage rule of the Android app (`TtsState.kt`), whose fresh recovery clears the checkpoint and the pending ids. An Android resume after a pause (from the notification) also starts a new boundary (`TtsState.kt`, `ResumeTimeline`): a wait still open from before the pause, or opened during it, is not read.

## 10. Safety

- The sentence reads no content of the request (section 5.1): no tool input, no question text, no URL.
- No new remote source: wait rows come from the user's own agents.

## 11. Out of scope

- Reading `awaiting_input.ended` (an answer, a refusal, an auto-deny).
- A sentence for a request added to an open interval.
- Reading the question text, the command, the file names or the tool name.
- A change of the timeline display or of the chat.
- A change of how intervals are recorded, other than the auto-deny field of section 6.
- Rows written before this change: no backfill.
- The open follow-up of peer speech: a permanent failure of the facts read blocks the web queue until the next activation. Wait rows use the same path (section 7), so the follow-up covers them too.

## 12. Acceptance

- A wait row not armed for auto-deny, still open, of a visible session, is read in both modes, by both readers, with the sentence of section 5.2, after the context announcement.
- A wait armed for auto-deny is never read. A row written before this change counts as not armed.
- A `hybrid_terminal` row is never read.
- A wait answered before its selection is not read, also after a native recovery. A wait still open after a native recovery is read.
- A reading that has started is not interrupted when its wait ends.
- A wait of a hidden session is never read. A wait of a muted session is read only when the listener includes muted sessions.
- A second request added to an open interval gives no sentence.
- A wait already open when listening starts is not read.
- An unknown or `None` `request_type` or `tool_name` gives the generic sentence of its line, never an error.
- The parity test covers the admission rules of section 4 that depend only on the row, and every line of section 5.2.
- A wait reading does not move the watermark, in the native reader, the web reader and the Android checkpoint: an earlier assistant message of the same session that arrives later is still read (all-messages mode), also after a non-fresh Android recovery with an updated app.
- A wait opened during an outage longer than the recovery cutoff is not read, in both readers.
- An older Android app or an activation started before the upgrade gives the English sentences, never an error.
- An `ended` row never carries `auto_deny_after` unless its reason is `auto_denied`.
