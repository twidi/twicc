# Question answers in the timeline

Date: 2026-11-18
Status: Passed independent review (4 rounds), awaiting user approval.

## 1. Purpose

The timeline shows when an agent asks the user a question.
It does not show what the user answered.

The user wants to scroll back and see, for each question widget:

- each question;
- the selected option, or the selected options for a multi-select question;
- or the free text the user typed;
- or that the user skipped the question.

The goal is a durable record of "what I answered at time T".

## 2. Current behavior

- A blocking question request opens and closes an `awaiting_input` interval:
  `awaiting_input.started` and `awaiting_input.ended`, with `request_type=ask_user_question`
  (`src/twicc/core/timeline.py`, `process_transition_events`).
- The rows show "Question for you", then "Question answered", with no content
  (`frontend/src/utils/timeline/describeEvent.js`, `AWAITING`).
- "Question answered" also appears when the user declines the question, and when the process stops.
- The interval follows the boolean `ProcessRun.awaiting_user_input`, not one request.
  One interval can cover several requests at the same time, for example a question and a tool approval.
  The `started` row takes the request type of the first pending request. The `ended` row inherits it (`STARTED_OF`).
- The same `awaiting_input.*` rows also show in the chat, as event notices.
  The chat and the timeline panel share one rendering (`frontend/src/components/timeline/TimelineEventLine.vue`).
- Codex async questions (`request_user_input_async`) are not pending requests.
  They create no `awaiting_input` interval.
  Their answers leave with a normal user message, formatted by `format_question_answers`
  (`src/twicc/providers/codex/async_questions.py`).
  That message appears as `user_message.sent` in the timeline panel. The chat hides that kind and shows the message itself.
  Skipped questions do not appear in the formatted text.

## 3. Scope

### 3.1 Covered question widgets

| Widget | Provider | Skip possible |
|---|---|---|
| `AskUserQuestion` | Claude Code, SDK mode, and hybrid mode when the answer comes through TwiCC | Yes (`partial`) |
| `elicitationForm` (MCP form elicitation) | Claude Code (SDK mode) and Codex | Yes, for optional fields |
| `toolRequestUserInput` (blocking `request_user_input`) | Codex | No: the widget submits every answer or dismisses |
| Async questions (`request_user_input_async`), answered in the composer | Codex | Yes: every question is optional |

Answer sources:

- The web widget answers every covered widget.
- `session answer-questions` and `session cancel-questions` (CLI or MCP) also resolve
  `AskUserQuestion` and `toolRequestUserInput` requests. They cannot answer `elicitationForm`,
  and they cannot answer a request that holds a secret question.
- Only a human composer send can carry async answers (`prepare_question_send` refuses other origins).

### 3.2 Non-goals

- Tool approvals, plan approval (`planImplementation`), `elicitationUrl`, and MCP tool approvals disguised as
  `toolRequestUserInput` or as an elicitation.
- Claude hybrid pendings that end without a TwiCC answer: an answer or an Esc in the terminal,
  a prompt left to the terminal after the widget expires (`hybrid_terminal`), a prompt kept alive across a TwiCC restart.
  TwiCC cannot tell an answer from an interruption there. These rows keep the current behavior.
- Answers read back from provider transcripts (JSONL).
- Backfill of existing timeline rows.
- A dismissed async question batch.
- A plain message that retires async batches without a structured answer payload
  (for example `question_widget=False`, or a human `send-message` from a terminal).
- Any change to what the agent receives as the answer.
- Any change to TTS.

### 3.3 Anti-goals

- A question must not produce a third timeline row. One blocking question stays at two rows
  (`started` and `ended`). One async answer stays at one row (the user message).
- A secret answer must never be stored.
- The record must never guess. A value that the code cannot attribute with certainty is not recorded as such.

## 4. Chosen approach

### 4.1 Approaches considered

| Approach | Verdict |
|---|---|
| A. Add the answers to the existing `awaiting_input.ended` row, and to the existing `user_message.sent` row for async questions | **Chosen.** No new row and no new kind. |
| B. A new `question.answered` kind, merged with the `awaiting_input` rows in the panel only | Rejected. The CLI, MCP and filters still see three events. |
| C. Replace `awaiting_input.ended` with a `question.answered` row for questions | Rejected. It breaks the `started` / `ended` pairing (`STARTED_OF`) and the "waits" filter. |

The user chose A on 2026-11-18.

### 4.2 Blocking widgets

- TwiCC captures the answer when it resolves the pending request with a decision from the web widget or from the CLI/MCP service.
- TwiCC keeps the capture until the `awaiting_input` interval closes.
- The `awaiting_input.ended` row carries every answer record captured during its interval.
  One interval can therefore carry several records.
- In Claude SDK mode and in Codex, a pending question that ends without a decision also gets a record,
  with the outcome `interrupted`.
  Examples: the process stops, or the user interrupts the turn.
- In hybrid mode, only a decision delivered through TwiCC creates a record (see §3.2).
- The row keeps its current origin columns (`actor`, `via`). The answerer lives in each record (§5.1).
  The actor filter therefore returns the same rows as today.

### 4.3 Codex async questions

- Only a send that carries a structured answer payload from the composer creates a record.
- The answers attach to the `user_message.sent` row of the message that carried them.
- The link between the submission and that row must be exact, from TwiCC's own send capture.
  The link must not depend on matching the message text.
- A message without an exact link keeps the current row content, with no answer record.
- The record lists every question of every batch included in the send. Unanswered questions are `skipped`.
- Batches excluded from the send are not part of the record.
- `data.text` stays the message as sent, formatted answers included.
  The record keeps the text that the user typed in the composer apart from the answers.

## 5. Answer record

This section fixes the information. The plan fixes the field names and the storage shape.

### 5.1 One record per request (blocking) or per batch (async)

- The request or batch identity.
- The widget kind (`tool_name`).
- The outcome (§5.2).
- The time of the decision. With several records in one interval, this time can differ from the row time.
- The answerer: the web widget, or the CLI/MCP service with the calling session when there is one.
  `elicitationForm` and async records always come from the web widget. `interrupted` has no answerer.
- For `elicitationForm`: the form message that the MCP server sent, because it carries the real question.
- One entry per question, in the order the agent asked them.

### 5.2 Outcomes

| Outcome | Meaning |
|---|---|
| `answered` | Every question has an answer |
| `partial` | Some questions have an answer, the rest are skipped: Claude `partial`, an accepted `elicitationForm` with empty optional fields, or a Codex async batch |
| `skipped` | Codex async only: the batch was part of the send, and the user answered none of its questions |
| `declined` | The request was cancelled or declined: Claude cancel, Codex empty answer map, elicitation `decline` or `cancel`, `session cancel-questions` |
| `interrupted` | Claude SDK mode and Codex only (never Claude hybrid): the request ended with no decision, because the process stopped or the turn was interrupted |

### 5.3 One entry per question

- The header and the question text, as the agent wrote them.
- The status: `answered`, `skipped` or `secret`.
- For `answered`: the selected options, and the free text, kept apart.
  A multi-select question can have several selected options.
- For `secret`: no value. Only the fact that the user answered.
- For an `elicitationForm`, each field of the form is one question:
  - The field title, or its name when it has no title, is the question text. The record also keeps its description.
  - A choice field (single or multiple) records its selected options, with the label shown to the user.
  - A text field records free text.
  - A number or boolean field records its value as the user saw it.
  - An empty optional field is `skipped`.

### 5.4 Exactness

- Selected options and free text must stay distinct.
  Today the Claude widget sends a multi-select answer as one string joined with `", "`.
  A label that contains `", "` makes that string ambiguous.
  The capture must use a form that keeps each selected label apart.
- A free text equal to an option label may be recorded as that option. This is acceptable.
- The record keeps the complete free text. The display may shorten it.

## 6. Display

- The `awaiting_input.ended` row shows a compact question and answer block under its line.
  The block shows in the timeline panel and in the chat notice, which share one rendering.
- The async `user_message.sent` row in the timeline panel shows the same block, then the text the user typed.
  It does not show the formatted answers from `data.text` a second time.
  When the user typed no text, the row shows the block only.
  This rule is display only: the CLI and MCP return `data.text` unchanged.
- Row wording:
  - When the row has `request_type=ask_user_question` and exactly one record, its wording reflects the outcome.
    Example: "Question declined" instead of "Question answered".
  - In every other case, the row keeps its current wording. Each record shows its own outcome in the block.
- A skipped question shows a muted "skipped" mark. A secret question shows "answered (hidden)".
- Rows without a record (old rows, out-of-scope requests, hybrid terminal answers) keep the current display.
  For them, "Question answered" can still appear after a decline or an interruption.
  A row with several records keeps "Question answered" even when some or all of its records are not `answered`.
  Its block then shows the real outcomes.
- Every new label uses i18n (`docs/internationalization.md`).

Sketch:

```
✋ Question for you                                   14:02
✓ Question answered                                  14:05
    Database?                PostgreSQL
    Migration strategy?      "keep both for a while"   (free text)
    Deadline?                skipped
```

## 7. Constraints

- Write timeline rows only through `record_event` / `record_event_sync`.
- The new payload fields are optional. Old rows stay valid. Bump `SCHEMA_VERSION` in `src/twicc/core/timeline.py`.
- The CLI `timeline` command and the MCP `timeline` tool expose the new fields like other payload fields.
- The capture is in memory until the interval closes. A backend crash in that window loses the record.
  This is acceptable.
- The answer to the agent stays byte-identical to today.

### 7.1 Known limits

- **Shared intervals.** A question and a tool approval can be pending at the same time. They then share one interval.
  The `ended` row takes the time of the last request to close, and the wording of the `started` row's request type,
  for example "Approval handled". If TwiCC auto-denied the approval, the row carries `reason=auto_denied`
  and the system origin. When the `started` row is the approval, its wording is "Approval denied automatically".
  When it is the question, the question wording applies, with the auto-deny tag. The answer block still shows under that row, with each record's own outcome and answerer.
- **Malformed widget payload.** The backend replaces it with a safe default (cancel, or an empty answer map).
  The record then says `declined`, although the user did not decline.
- **Duplicate Claude question texts.** Claude answers are keyed by question text.
  Two questions with the same text in one request cannot be told apart. The record must not guess between them.
- **Claude hybrid status-file failure.** In Claude hybrid mode, TwiCC sends a GUI answer through a status file.
  If that write fails, the `answered` record stays, but the agent did not receive the answer.
  The user can then answer differently in the terminal. This needs a local I/O failure, so it is rare.

## 8. Decisions made by the author (to check)

- CLI/MCP answers are covered for `AskUserQuestion` and `toolRequestUserInput`, because they resolve the same request.
- In Claude SDK mode and in Codex, `interrupted` gets a record. A row with exactly one record therefore never shows
  "Question answered" for a covered question that nobody answered.
- Claude `elicitationForm` is covered like Codex `elicitationForm`, because both use the same widget.
- `elicitationUrl` is not covered, because it has no answer content.
- A dismissed async batch gets no record and no row.
- An async batch included in a send with no answered question gets the outcome `skipped`.
- The answer block shows in the chat notices too, because the chat and the panel share one rendering,
  and the user wants to find past answers when scrolling back in the chat.
