# Timeline turn triggers — design

Status: implemented (see the plan 2026-11-27-timeline-turn-triggers-plan.md); review loop round 6 PASS.

## 1. Summary

A timeline turn can start without a user message: a cron fires, a background task ends after the turn
closed, TwiCC sends a notice, and so on. The timeline then shows a turn with no visible cause.

This design adds one new family of timeline entries, the **turn triggers**. A trigger entry takes the place of
the user message at the start of a turn when no user message exists. It records what started the turn.

Owner decision (2026-11-28): a `cron` or `wakeup` fire **always** gets its entry. When it opens the turn, the
entry is the turn's first row. When it does not (it fires inside an open turn, or another cause opens the turn),
the entry is a row inside that turn.

The design changes no session storage (`SessionItem`, `SessionItemContent`, compute). It only adds timeline
entries, written live, at the cost of one insert per trigger.

## 2. Problem, measured

Source: the real database (read-only), turns recorded through the logical-turn journal (2026-11-12 →
2026-11-27).

| Provider | Turns without a user message | Visible today | Hidden today (no event inside) |
|---|---|---|---|
| Claude | 25 (17 of them are compactions, 1 automatic) | 8 | 17 (the compactions) |
| Codex | 5 to 6 (depends on the window edge) | 4 | 1 to 2 |

The frontend hides a turn with no event inside (`withoutEmptyTurns`, `frontend/src/utils/timeline/rows.js`).
The visible ones show a turn start, then an assistant message or tools, with no cause.

Before 2026-11-12 the volume was much higher (hundreds of task-notification and notice turns). The
logical-turn journal now merges most of them into the open turn. The remaining volume is a few per day.

### Root cause

- A `turn.started` event carries `message_refs` only for an input TwiCC reserved, or for a root line
  classified `USER_MESSAGE` (`base_agent.py`, `_timeline_refs_for_turn`, `_timeline_observe_message`).
- A `user_message.sent` event exists only for a `USER_MESSAGE` item with a non-empty text, and never for a
  TwiCC shell notice (`timeline_messages.py`, `_capture`).
- The triggers below are either classified `SYSTEM` (`isMeta`, `<twicc-…>` prefixes, task notifications) or
  skipped on purpose (shell notice, empty text). So the turn has no first entry.

Example: on 2026-11-27 at 12:33 a `CronCreate` cron fired in session `92e63f03-…`. Its JSONL line has
`isMeta: true`, `turnOrigin: "scheduled"`, `wakeupSource: "schedule_wakeup"`. The `turn.started` event (id
27609) has `message_refs: []` and `input_origins: null`.

## 3. Goals and non-goals

### Goals

- Every timeline turn that a known non-message cause opens gets one trigger entry at its start.
- Every `cron` and `wakeup` fire gets one entry, even when it opens no turn: then the entry is inside the turn
  that holds the fire (§6, "Pending causes").
- The entry says what started the turn and, when there is one, shows its text like a user message.
- No extra SQL read on the live slice path. One insert per trigger. Nothing more under the SQLite writer lock.

### Non-goals

- No change to `SessionItem`, `SessionItemContent`, `compute_item_kind` or any compute version.
- No backfill of past turns. The feature is live-only, like the message entries.
- No automatic TTS reading of trigger entries (web or native Android).
- No details (text, chevron, read, summary) for trigger entries in the chat.
- The two Codex anomalies found during the analysis (§11).

## 4. Trigger sources

A trigger entry exists **only when its cause opens a new timeline turn**. The same cause arriving while a
turn is open (merged into it by the logical-turn journal) creates nothing. Exception: `cron` and `wakeup`. Each
fire gets its entry, inside the turn that holds it when it opens no turn (§6, "Pending causes").

| Source | Provider | What it is | Text kept |
|---|---|---|---|
| `cron` | Claude | A `CronCreate` prompt fires. Stream: `command_lifecycle` `started` with `wakeup_source: "schedule_wakeup"`. JSONL line: `turnOrigin: "scheduled"`, `wakeupSource: "schedule_wakeup"`. Every fire gets an entry: at the turn start when it opens the turn, else inside the turn | the prompt |
| `wakeup` | Claude | A `ScheduleWakeup` wake-up fires (also used by the dynamic `/loop` mode). Stream: `command_lifecycle` `started` with `wakeup_source: "loop_wakeup"`. Every fire gets an entry, like `cron` | the prompt |
| `background_task` | Claude | A background shell of the main agent ends after the turn closed. Stream: `system` / `task_notification` (`task_id`, `status`, `summary`). Monitors, subagents and workflows send the same notification, but they hold the turn open while they run (`monitor:`, `agent:`, `workflow:` holds), so their end arrives inside the open turn and merges into it (§6, "Pending causes"): in practice only background shells, which hold nothing, open a turn this way (both cases since 2026-11-12 are `local_bash`) | the notification summary (e.g. `Background command "…" completed (exit code 0)`) and its status |
| `shell_notice` | Claude, Codex | TwiCC's notice "background shell(s) still running" (`SHELL_NOTICE_HEADER`) | the notice |
| `cron_restore` | Claude | TwiCC's internal `<twicc-cron-restart>` prompt after a resume | the prompt |
| `cron_renewal` | Claude | TwiCC's internal `<twicc-cron-renewal>` prompt, sent when TwiCC finds a recurring cron past its 7-day expiry | the prompt |
| `error_resume` | Claude, Codex | TwiCC's `<twicc-resume>` instruction sent by the "Retry" button after an API error | the instruction |
| `attachments_only` | Claude, Codex | A user message with attachments and no text | none (attachment count) |
| `unknown` | Claude | A `command_lifecycle` `started` for a command that is not a TwiCC delivery and has no known `wakeup_source` (for example a native peer message) | none |

Notes:

- The SDK stream announces each class B cause **before** the root activity that opens the turn (§6). On
  2026-11-27 12:33 the `command_lifecycle` of the cron arrived at .811, the CLI wrote the prompt line at .823,
  the turn opened on the `requesting` status at .852. On 2026-11-24 02:06 (turn 25125) a `task_notification`
  arrived at 08.906, the previous turn closed at 08.953 (end of its completion delay), and the `requesting`
  status opened turn 25125 at 09.004.
- `command_lifecycle.command_uuid` is the uuid of the prompt's JSONL line. For a TwiCC delivery, it is the
  uuid TwiCC gives to the message (the completion token).
- A pending `ScheduleWakeup` holds the turn open (the `wakeup` hold in `_completion_assistant_holds`), so its
  wake-up usually merges into the open turn. The wake-up then gets its entry inside that turn. When it opens a
  turn, its entry is the turn's first row.
- `attachments_only` is a real user message. It is a trigger source and not a `user_message.sent` variant, so
  that no consumer of `user_message.sent` (message decisions, classifier context, origins) meets an empty
  text.

### Excluded, with evidence

| Case | Why excluded |
|---|---|
| Compaction (manual `/compact` or automatic, Claude) | It opens a turn, but that turn is always empty and already hidden. The compaction events already describe it. `/compact` is a TwiCC delivery (an ordinary one), and the compaction summary line is no stream announcement, so no rule of §6 matches it. |
| Monitor events, and the end of a Monitor, subagent or workflow | A live Monitor, subagent or workflow holds the turn open (`monitor:`, `agent:`, `workflow:` holds). Its intermediate events are not announced; its end notification arrives inside the still-open turn (the terminal `task_updated` releases the hold about 1 ms before the notification, within the 1 s completion delay), so it merges into that turn. |
| Notifications of tasks the main agent does not own (shells of a subagent) and of tasks TwiCC itself stopped | They almost never open a main turn (measured on the SDK logs: about 9,000 idle cases without an opening, a few dozen followed by an opening within 3 s, not shown to be causal). They are ignored as announcements, so that a stale one never labels a later turn. A rare true opener of this kind keeps no trigger: accepted. |
| Codex `/goal` start and continuations | The compute publishes `user_message.sent "/goal …"`; continuations merge into the open turn. |
| Codex auto-review retry, "Implement the plan", `/compact`, subagent end | They merge into the open turn or open no turn. |
| A user slash command (e.g. `/review`) | It is an ordinary TwiCC delivery. Its line is a `USER_MESSAGE`, so the user message entry exists; the four settings commands (`/clear`, `/model`, `/effort`, `/fast`) are `SYSTEM` and open an empty, hidden turn. |

The detection only records a trigger on a **positive identification** (§6). A turn that opens without a
reserved input is not, by itself, a trigger. A turn opened by any TwiCC delivery (§6, class A), slash commands
included, never takes a class B trigger.

## 5. The trigger entry

### Kind

One new timeline kind, `turn_trigger.received`, with the source in its data. All sources share the kind, so
one filter family covers them and the chat can select by source.

### Data

| Field | Meaning |
|---|---|
| `source` | One of the sources of §4 |
| `text` | The text kept for this source (§4), or absent |
| `attachment_count` | For `attachments_only` only |
| `status` | For `background_task` only: the notification status (e.g. `completed`, `failed`, `stopped`) |
| `source_refs` | The native identity of the trigger line, when known |
| `storage_incarnation`, `history_epoch` | The source scope, like the message entries |

### Actor and origin

- `attachments_only` and `error_resume`: the origin captured at send time.
- All other sources: `system`.

### Time and order

- `occurred_at` is never earlier than the `occurred_at` of the turn's `turn.started`. A CLI-injected prompt
  line is dated a few milliseconds before the turn opens (the cron line above: 30 ms before), so the line's own
  date is not used when it is earlier.
- A standalone `cron` / `wakeup` entry (a fire that opens no turn, §6) is dated when the agent decides it, at
  the root activity: strictly after the `turn.started` of the turn that holds it (now, at least 1 µs after the
  turn's opening date, for a same-clock reading). The slice can commit it
  before that `turn.started`, so its id can be lower; its date still sorts it inside the turn.
- The feed and the frontend sort by `occurred_at`, then id. The entry's `occurred_at` is never earlier than the
  `turn.started` one (above), and its id is greater (it is inserted after `turn.started`, in the same
  transaction or after its commit, never committed before it). No other event of the turn is dated earlier:
  the cause precedes any output of the turn. So the entry sorts as the first row of the turn rail.
- An opening entry is written once per turn. It is written only in the same transaction that **creates** the
  `turn.started` row (not when a retried publication finds it), or after that row is committed (class B).
  A standalone entry is written once per fire, by the slice. No dedupe read is added.

## 6. Detection

Two classes of causes, both identified in memory, and one common rule that decides, at the next root
activity, whether a cause becomes the trigger of a new turn ("Pending causes").

### Class A: TwiCC sends the prompt

Sources: `shell_notice`, `cron_restore`, `cron_renewal`, `error_resume`, `attachments_only`.

- A **TwiCC delivery** is any prompt TwiCC hands to the provider: `send` (including `shell_notice=True`), the
  prompt of a `start` (for example the cron restore after a resume, or a Retry on a dead process), and a
  prompt deferred until after a restart. This covers both providers.
- At delivery time TwiCC knows the text, so it identifies the class A source: the `shell_notice` flag, the
  `<twicc-cron-restart>`, `<twicc-cron-renewal>` and `<twicc-resume>` prefixes (after any injected
  `<twicc:context>` block), or an empty text with attachments. Any other delivery is an **ordinary delivery**
  (a user or agent message, a slash command).
- The agent notes every delivery in memory as a **pending cause**, including the deliveries it does not
  reserve as inputs (shell notice, slash commands). The rule that turns pending causes into a trigger is
  common to both classes (below, "Pending causes").

### Class B: the CLI injects the prompt

Sources: `cron`, `wakeup`, `background_task`, `unknown`. Claude only.

**Identification from the SDK stream, by exact identity.**

- The SDK stream announces each class B cause before the root activity that opens the turn (§4 notes):
  - `command_lifecycle` with `state: "started"`: its `command_uuid` names the prompt line; its
    `wakeup_source` gives `cron` or `wakeup`; a command that is no TwiCC delivery (its `command_uuid` is no
    TwiCC delivery uuid) and has no known `wakeup_source` gives `unknown`;
  - `system` / `task_notification` for a task **positively known** as owned by the main agent in this process,
    and not stopped by TwiCC: it gives `background_task`, with its `summary` and `status`. A task with no known
    owner (for example the `stopped` notifications the CLI emits at resume for orphans of the previous
    process) is not owned.
  - Ownership cannot come from the live-task maps: the CLI sends a terminal `task_updated` before the
    `task_notification` (2,256 of 2,262 "Background command …" notifications), and the agent releases the task
    from its live maps on that `task_updated`. So the agent keeps a separate **owner record** for each
    main-owned task, from its `task_started` until its `task_notification` (or the end of the process). When
    TwiCC stops a task, it removes the task's record: its notification is then not owned.
- The parsed SDK messages drop `command_lifecycle` today (the parser returns `None` for it; `agent.py`, receive
  loop). TwiCC must read it from the raw stream, **in stream order with the parsed messages**: at the point
  where the agent consumes messages and parses them, never through a tap that runs ahead of root messages
  still queued. `task_notification` is already a parsed system message that the agent handles.
- Each announcement is a **pending cause**.
- A `command_lifecycle` `started` whose `command_uuid` is a TwiCC delivery uuid is never `unknown`: it makes
  that delivery a pending cause again, with its class (the CLI can start a queued delivery after a root
  activity already cleared the pending set; about 60 cases in the SDK logs, all merged today). For this, the agent
  keeps the uuids of its in-flight deliveries until their `command_lifecycle` `completed` or `cancelled`
  arrives, or the process ends.

### Pending causes (both classes)

The decision is taken at the **next root activity**, never when a cause arrives. This follows the same
principle as the completion controller's restart causes, which are kept until root activity consumes them.

- The agent keeps, in memory, the pending causes received since the last root activity: deliveries (class A
  or ordinary) and announcements (class B).
- At the next root activity:
  - if it **continues** the open logical turn (including a turn still in its completion delay), every pending
    cause is merged work: all are dropped, except `cron` and `wakeup` (below);
  - if it **opens** a new logical turn:
    - any ordinary delivery among the pending causes: no trigger (the user message stands for it);
    - otherwise the first pending class A delivery, if any, is the trigger;
    - otherwise the first pending announcement, if any, is the trigger;
    - no pending cause: no trigger (positive identification only);
  - in both cases, the pending causes are cleared.
- A `cron` or `wakeup` cause that is not the trigger (merged into the open turn, or pending at an opening that
  another cause wins: an ordinary delivery, a class A delivery, or a first cron of the same minute) is not
  dropped. It becomes a **standalone entry** of the current turn. The agent builds its write at that root
  activity: dated now (§5), with the opening scope of the current turn (the agent's current scope when the
  turn has none), and arms its expectation (below, "Writing"). Other sources keep the rule above: no entry.
- Example (turn 25125, §4 notes): the `task_notification` arrived while the previous turn was in its
  completion delay; that turn closed; the next root activity opened turn 25125; the announcement is its
  trigger.

### Writing

- Class A, `background_task` and `unknown`: the agent has all the data in memory. It writes the entry in the
  transaction that creates `turn.started`. No read, one insert.
- `cron` and `wakeup`: the announcement does not carry the prompt. For a cron, the prompt is only in the JSONL
  line named by `command_uuid` (a wake-up prompt is also in the earlier `ScheduleWakeup` tool input; the design
  uses the line for both). The CLI writes that line around the announcement (a few milliseconds before or
  after). Each pending `cron` or `wakeup` announcement
  records, **when it becomes pending**, the expected line uuid in memory (one expectation per announcement; two
  crons on the same minute give two):
  - the live slice, which already parses its new lines (`record_indexed_messages`, `records`), looks up each
    new root line uuid in the session's expectations (an in-memory lookup, skipped when the session expects
    nothing);
  - when the slice meets the line, it keeps its text with the expectation;
  - at the opening, the trigger's expectation survives; the other `cron` / `wakeup` expectations become
    standalone entries (above, "Pending causes") and survive too;
  - when the trigger's text is there, the transaction that creates `turn.started` writes the entry;
  - otherwise the expectation is **armed** with its write (after the `turn.started` commit for the trigger, at
    the root activity for a standalone entry);
  - one rule for both: **armed + text present → written at the next slice**. Each slice writes, in its own
    transaction (which already holds the writer), every armed expectation of the session that holds its text,
    whether this slice or an earlier one met the line. Once per expectation: it ends at the commit. So a line
    met before the arming is not lost. The slice reads no row for this: the state is in memory, and the slice
    skips it when the session expects nothing;
  - the trigger's expectation ends when its entry is committed, or when a later turn opens after the
    `turn.started` of its own turn is committed (an opening that comes while that publication is still pending
    keeps it, so a late publication still finds its text);
  - a standalone expectation ends when its entry is committed, at the first opening of a later turn (an
    opening whose turn is not the turn it was armed in: its line was written long before), or at the end of
    the agent's process. The opening that arms it keeps it. So a slice never keeps paying for an unmet
    standalone;
  - an opening never ends an expectation that is both armed and met (standalone or trigger): its text is in
    memory, and the next slice of the session writes it and ends it at its commit. It lives at most one slice
    longer. The check is one locked in-memory call, no SQL;
  - a repeated `command_lifecycle` `started` of a fire already decided (a standalone entry, a chosen trigger,
    an armed line) is ignored: no pending cause, no second expectation, no second entry.
- The slice and the transaction that creates `turn.started` read and update the expectation **inside their
  writer admission**. So exactly one of them writes the entry, and no window exists where neither does.
- Standalone arming runs on the event loop, outside writer admission. Exactly one writer per uuid still holds:
  only the slice writes armed lines, and the opening path writes only an unarmed chosen cause.
- "Written" means **committed**. The chosen trigger (any source) and its expectation end only when the
  transaction that writes the entry commits. If that transaction rolls back (the `turn.started` publication or
  the slice is retried), they stay for the retry, like the existing restore of the opening state.
- No query is added. The only write is the entry itself.

### Text kept

- `background_task`: the stream `summary`.
- `cron`, `wakeup`: the prompt, from the JSONL line named by `command_uuid`.
- Class A: the delivered text, without the injected `<twicc:context>` block.
- Long texts are kept whole, like message entries.

### Restart and loss

- The pending causes and the expected line live in memory. These cases lose the trigger, and are accepted
  (rare, live-only feature):
  - a backend restart between the cause and the write;
  - a `cron` or `wakeup` line that the slice meets before its announcement arrives;
  - a `cron` or `wakeup` line (opening trigger or standalone entry) that the slice does not meet before the
    next turn opens (a line met and armed before that opening is kept and written);
  - a rare true opener among the ignored notifications (§4, "Excluded");
  - hybrid mode only: a class A delivery that the CLI queues during an open turn and starts after that turn
    closed (hybrid has no `command_lifecycle` to re-arm it);
  - a same-second coincidence: a delivery is pending when another cause opens the turn, and the CLI runs that
    delivery later as a separate turn. If the delivery is ordinary, the first turn keeps no trigger; if it is a
    class A delivery, it labels a turn it did not open (and, re-armed by its later `command_lifecycle`
    `started`, also its own turn: two entries for one delivery).
- Accepted rare double entry: `unknown` is written without reading its line, so if that line ever is a user
  message, the turn shows both the user message and the `unknown` entry (one `unknown` start in all SDK logs,
  2026-10-03).

### Hybrid mode

The hybrid Claude agent has no SDK stream: class B does not apply to it. Class A applies: its turns go through
the logical-turn journal (`HybridClaudeAgent` calls `_completion_input_pending` and `_completion_activity`).
Hybrid mode recorded no turn since 2026-10-01.

## 7. Display

### Timeline panel

- The trigger entry is the first row of the turn rail, in place of the user message.
- Each source has its own icon and label, e.g. "Cron started", "Scheduled wake-up", "Background task ended",
  "TwiCC notice", "Crons restored", "Cron renewed", "Resume
  after error", "Message with attachments only", "Turn started automatically" (`unknown`). Final wording and
  translations are set in the plan (5 locales).
- When the entry has a text: the first line is shown, and a chevron expands the full text, like a user
  message.
- When the entry has a text: manual reading (speech button) and summary (summary button, same length
  threshold as today) are available, like on an assistant message today. This extends the summary backend,
  which today accepts assistant messages only, to trigger entries.
- A turn whose only events are its trigger and tool work stays visible (it is no longer "empty").

### Filters

- A new filter family, "Turn triggers", that holds the new kind.
- The "Messages" view includes the trigger entries, as they stand for the missing user message.
- The trigger entries also stay in the "Activity" view (`without_turns`), as the peer messages do. The chat
  reads its notices from that view, so the chat rule below depends on it.

### Chat

- The chat shows timeline events as simple notice lines (`SessionEventNotice`), with no details. This stays
  so: no text, no chevron, no read, no summary.
- A trigger entry appears in the chat **only when no real message already stands for it in the chat**:

| Source | In the chat |
|---|---|
| `cron`, `wakeup`, `background_task`, `cron_restore`, `cron_renewal`, `error_resume`, `unknown` | yes |
| `shell_notice` | no (the notice is already a message in the chat) |
| `attachments_only` | no (the message is already in the chat) |

Tool rows do not count as messages for this rule.

### Speech

- The automatic timeline reading (web `timelineSpeech`, native `native_timeline`) never reads a trigger
  entry.
- Manual reading is the speech button of §7.

## 8. Performance rules

- The live slice adds no SQL statement. Its uuid lookup runs in memory, on lines it already parsed, and only
  for a session that expects a line.
- Class A, `background_task`, `unknown`, and `cron` / `wakeup` whose line the slice met before the commit,
  write inside the transaction that creates `turn.started`.
- `cron` / `wakeup` otherwise write inside the slice transaction that already holds the writer, at the first
  slice where the expectation is both armed and holds its text (opening triggers and standalone entries alike).
- No periodic task, no scan, no retry, no dedupe read. In-memory state per live session, every part bounded
  and cleared by a known event or at the end of the process:
  - the pending causes since the last root activity (cleared at each root activity);
  - one expectation per pending `cron` / `wakeup` announcement (the trigger's ends at the first turn opening
    after its own `turn.started` is committed, at the latest; a standalone one ends at its commit or at the
    first opening of a later turn, at the latest; one both armed and met lives until the next slice commit);
  - the agent's map of standalone line uuids to the turn they were armed in (an opening ends those of earlier
    turns; cleared at the process end): bounded by the fires of one turn;
  - the uuids of the in-flight TwiCC deliveries (each removed at its `command_lifecycle` `completed` or
    `cancelled`);
  - the owner records of the main-owned tasks (each removed at its `task_notification`, or when TwiCC stops
    the task).
- If a statement has to be prepared, it uses `twicc.core.prepared_queries`, in line with the ongoing slice
  work.

## 9. Interfaces touched

- Backend: `TimelineKind` (choices migration on `TimelineEvent` only), the payload type registry, the filter
  families and views, the summary sources, the API docstring of the timeline endpoint, the agents' delivery and
  turn-opening paths, the Claude agent's raw stream reading, and the live slice's per-line lookup.
- Frontend: timeline wording and icons, the message-text roles, the turn rail, the filter families, the chat
  selection, the speech and summary controls of a timeline row, i18n in 5 locales.
- CLI and MCP: the new kind appears in `twicc timeline` output as is. No new option.

## 10. Verification

- Unit tests per source: a trigger is recorded when the cause opens a turn, and not when it merges into an open
  turn, except `cron` / `wakeup`.
- `cron` / `wakeup` fires that open no turn: a cron merged into an open turn (one entry inside it, dated after
  its `turn.started`, written once); its line met before the continue decision (written at the next slice); a
  cron pending with an ordinary or a class A opener (an entry inside the turn, after the opener); two crons
  before one opening (the first is the trigger, the second a standalone entry, each with its own text); a
  wake-up merged into a held turn; a standalone armed at an opening survives that opening; a standalone never
  met ends at the first opening of a later turn (the session then expects nothing); a standalone or an opening
  trigger both armed and met with no slice before the next opening is kept and written once by the next slice;
  a written standalone is
  forgotten at the next opening; the process end discards it; a repeated `started` of a standalone or of a
  chosen trigger writes no second entry; a losing-at-opening standalone committed by the slice before its
  `turn.started` (lower id, same clock reading) still sorts after it, by the +1 µs date; a `background_task`
  merged into an open turn still writes nothing.
- The slice writes an armed expectation whose text an earlier slice captured, also with an empty prompt; a
  slice with only unmet or unarmed expectations runs no statement.
- Ordering: the entry is after `turn.started` in `occurred_at` and id.
- Pending causes: an announcement or delivery followed by a root activity that continues the open turn
  (dropped); one that arrives during the completion delay, then the turn closes and the next root activity
  opens a new turn (trigger, the turn 25125 case); an announcement and an ordinary delivery before one opening
  (no trigger); a class A delivery and an announcement before one opening (class A wins); two announcements
  (the first wins).
- A shell notice delivered inside a held turn, then a later cron turn: the cron is the trigger.
- Ignored notifications: a subagent-owned task, a task TwiCC stopped, a resume-time orphan of the previous
  process.
- A main-owned background shell whose terminal `task_updated` precedes its `task_notification`: still owned,
  the trigger is recorded.
- A rollback of the transaction that writes the entry (publication or slice): the retry still writes it.
- A queued TwiCC delivery whose `command_lifecycle` `started` arrives after a root activity cleared the pending
  set: it is a pending cause again (never `unknown`); two crons on the same minute: two expectations, two
  entries.
- `cron` / `wakeup` text: slice meets the line before the `turn.started` commit, after it, and never before the
  next turn opens (no trigger).
- A turn opened by a slash command, then a merged task notification: no trigger.
- `command_lifecycle` is read from the raw stream with and without the debug SDK logger.
- A user message opening the turn with a class A delivery: no trigger.
- Class A through `send`, `start` and the deferred after-restart path.
- A retried `turn.started` publication that finds its row: no second trigger.
- No extra statement on the live slice: a query-count test on a slice without trigger lines.
- Frontend: rail placement, chevron, read and summary controls, filter family, chat selection, no automatic
  reading.
- A live check on the dev instance: a one-shot cron in a session, then the timeline shows "Cron started"
  with the prompt.

## 11. Out of scope, kept aside

- Codex sessions computed before the 0.169 goal extension hide their `/goal` message (stale compute version).
- Codex `user_message.sent` events whose origin is `external` inside turns opened by the user through the UI.
