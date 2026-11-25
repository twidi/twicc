# Codex question state: the source is the log

Status: design v40 (independent review loop: PASS at round 38), waiting for the owner's go. Date: 2026-11-25.

## 1. Summary

`AsyncQuestionState` holds one JSON blob per Codex session. Today the blob is an event log. It mixes a ledger of every
Codex send, the rare questions, and a journal of every turn and every user message. Almost every Codex watcher slice
and every live agent event reads the blob, replays the full log, and rewrites the blob. In about 99 % of the cases
the result does not change.

The rollout source is already a durable, ordered log, stored as `SessionItem` rows. This design stops copying it:

- **The blob stores the result only:** the open questions, the resolved ones (a ~100-byte tombstone each), and the
  rare sends that answer questions through the cards, while they are in flight, unpublished, or still protect an
  excluded open question.
- **A TwiCC send writes what the source text cannot tell into its own source line:** its client id becomes
  `tw1-<origin>-<admission time>-<request_id>` (§5.3). So a plain send never waits for its line, and a recompute
  or a fresh DB gives the same result. Only a send that answers through the cards is stored, and it leaves only on
  a certain fact (§5.9).
- **Read only when a write can follow; write only when the result changes.** An in-memory live set (§5.4) tells,
  without a DB read, whether a session has an open question.

A session without a question does no read and no write on the watcher, live agent, send and timeline paths; a new
question line is its first write. A session with questions reads and writes only for a fact that changes its
state: a new question line, a moved open question, the human line or send that answers, the link of a structured
send whose delivery was not known, and the timeline publication of an answer sent through the cards (§5.7). Section 4 shows the proofs on
the real data. Section 9 lists every behaviour difference.

## 2. Problem, measured

Data: the owner's real DB, read-only, 2026-11-24.

| Measure | Value |
|---|---|
| States | 1,445 rows. Only 14 hold a question. The DB holds 50 questions and 0 dismissals in total. |
| Fact counts | `user_submission` ~16,030 (3,638 of them `send:` at the last measure, 1,268 of these with `delivery_route: steer`), `history_context` ~10,100, `turn_end` ~9,750, `settlement_decision` ~2,600, `live_owner` ~2,590, `control_return` ~2,590, `question` 50. |
| Size | 72.6 MB at the last measure. Since `f8c01530d` each row slims at its next write; once every row is rewritten, 17.2 MB. The biggest row: 55 MB before `f8c01530d`, 3.3 MB after. |
| Growth | The busiest session adds ~300-800 facts per day (~140-350 KB per day). |
| Watcher slices (diagnostic, 13:52-18:08) | 68 `UPDATE core_asyncquestionstate` at 56 ms each and 103 `SELECT` at 12.5 ms each, under the DB writer lock. `merge_question_facts` takes 4.7 % of all slice stack samples. |
| Live agent (before `f8c01530d`) | `CodexAgent._record_async_question_facts`: 325 ms per call, ~0.7 calls per minute, under the writer lock and on the shared thread. |
| Send (before `f8c01530d`) | `prepare_question_send` 593 ms and `accept_question_send` 351 ms, both under the writer lock and on the shared thread. |
| Reduce (biggest row, after `f8c01530d`) | `reduce_question_state` 32 ms per call, on every read and every write. |

Every merge that changes a fact bumps `revision` and broadcasts an `async_questions_updated` snapshot to every
client (`src/twicc/providers/codex/question_snapshots.py`). Journal facts change at every turn. So every Codex turn
broadcasts several identical snapshots.

## 3. What the blob holds today

Shape: `{"schema": 1, "revision", "facts": {key: fact}, "batches": {item_id: batch}}`. A fact is
`QuestionFact(key, kind, at, turn_id, item_id, line, data)` (`src/twicc/providers/codex/async_questions.py`).

### 3.1 Send ledger, for every Codex send

- `CodexAgentManager._send_to_session_under_gate` (`src/twicc/providers/codex/agent/manager.py:379`, called under
  `gate_for(session_id)` at `:325`) calls `prepare_question_send` for every send that is not a command and not empty.
  It stores `send:<request_id>` with status `prepared`, the final text, `client_message_id = request_id` and a
  boundary (`at`, `line=None`, `batch_ids`, `excluded_batch_ids`).
- `accept_question_send` then stores `accepted`, `rejected` or `uncertain` (`manager.py:459`, `:472`;
  `agent.py:1203` through `_finish_question_submission`).
- Readers:
  - `manager.py:430` reads the whole blob to find one `send:` fact for a repeated `request_id`.
  - `prepare_question_send` returns the stored text for a repeated `request_id` (`async_questions.py:215-221`).
  - `CodexAgent._reconcile_question_submissions` (`agent.py:1219`) recovers `prepared` and `uncertain` sends from
    `thread_read`, at agent start (`agent.py:890`) and from `manager._reconcile_question_send_under_gate`
    (`manager.py:483`).
  - `read_question_send_statuses` and `retire_unadmitted_question_sends`
    (`src/twicc/core/services/async_questions.py:118`, `:155`) answer the UI reconcile
    (`views.reconcile_session_async_questions`, `src/twicc/views.py:1210`).
  - `submission_answers` (`async_questions.py:131`) gives the timeline the answer records of one send
    (`src/twicc/core/services/timeline_messages.py:358`).
  - `_submissions` (`async_questions.py:396`) links source user facts to sends by client id, whatever their origin.
    Prepared and uncertain sends shadow later source user facts.

### 3.2 Questions

- `question` facts: an agent message with `delivery == "async"` and questions (`question_fact`, `async_questions.py:66`).
- `dismiss` facts (`dismiss_question_batch`, `async_questions.py:301`).
- The resolution of each batch: the earliest eligible submission or dismissal, by `_compare`
  (`reduce_question_state`, `:505`, the `min` at `:531-533`; `_eligible`, `:446`).

### 3.3 Journal of every turn and message

- `user:<item_id>` facts from the source and from SDK events (`extract_async_question_facts`, `:147`;
  `agent.py:3760-3772`). The source origin comes from the raw line text (`:164-176`): `agent` only for the old
  `Message Type:` / `Sender:` header.
- `turn_end`, `history_context` from the source.
- `live_owner`, `settlement_decision`, `control_return` from the live agent (`agent.py:1359-1424`, called at
  `agent.py:1564`, `:1584`, `:1722`, `:1789`, `:1805`, `:1812`, `:1818`, `:2733`, `:2738`, `:2739`, `:2787`,
  `:2815`, `:2823`, `:3359`, `:3755`).
- At agent start and stop, `_reconcile_async_question_owners` (`agent.py:1475`, called at `:891` and `:3365`) reads
  the pending owners, calls `thread_read` and `goal_get`, and writes `control_return` facts.

### 3.4 Write paths

All writes go through `_write_state` (`async_questions.py:78`), in the main process. The batch compute runs in a
subprocess, but the DB writer applies its facts in the main process (`src/twicc/providers/db_writer.py`, module
docstring; `compute_base.py:4219`).

| Path | Code | When |
|---|---|---|
| Live watcher slice | `compute_base.py:4652` (extract per raw line), `:4851` (insert of the slice items), `:4857` (merge after the loop) | each slice with a user line, a turn start or end, a goal event or a question |
| Batch compute apply | `compute_base.py:3307` (extract), `:4219` (merge) | each full compute of a Codex session: every `CODEX_COMPUTE_VERSION` bump, every rollout migration (`rollout_migration.py:387-391` sets `compute_version=None`) |
| Live agent | `agent.py:1341` `_record_async_question_facts` | each SDK user message, question, turn end; owner facts ~3 per turn |
| Send | `manager.py:436`, `:459`, `:472`; `agent.py:1203` | each send |
| UI | dismiss, reconcile, widget toggle (`src/twicc/core/services/session_update.py:256`) | user actions |

## 4. Findings (proved)

Scripts in the session scratch: `aq_journal.py`, `aq_fold.py`, `aq_clientids.py`, `aq_cid10.py`, `aq_cid_nosend.py`,
`aq_agenttext.py`, `aq_v2.py`, `aq_unlinked.py`. Reviewer scripts: `/tmp/aqreview2/`. All read the real DB in
read-only mode.

### F1. The journal changes no result since 2026-10-07

Commit `09fd990b5` ("make async questions immediately available") removed the readiness gate. Before it, a batch
stayed `collecting` until the agent returned control. After it, a batch is `ready` when its question arrives.

- `reduce_question_state` still calls `_reconstruct_question_history`. It keeps only the `question` and `dismiss`
  facts of the result.
- The owner facts have two readers. Both only write more owner facts: `_reconstruct_question_history` and
  `_reconcile_async_question_owners` / `_async_question_recovery_groups`.
- The stop path reads `collecting` batches (`agent.py:1516`). No stored batch has this status.
- No other reader of `live_owner`, `control_return`, `settlement_decision`, `history_context` or `turn_end` exists
  in `src/twicc` or `frontend/src`. The snapshot sent to the UI holds no fact.

Replay of the 1,445 real states with and without the five journal kinds: **0 batch difference, 0 order difference.**

### F2. The source text gives the origin of most user lines

- 1,396 sends have origin `agent`. All their texts start with `:: message from ` or `:: message via `: the sender
  header of `src/twicc/cli/_drop_request/sender_header.py` (`SENDER_HEADER_PREFIX`, `has_sender_header`, `:115`).
  The source classifier of `extract_async_question_facts` does not know this header. It classifies these lines as
  `human`. Today only the send ledger hides them.
- TwiCC shell notices (`:: notice from TwiCC`, sent through `agent.send(text, shell_notice=True)`,
  `src/twicc/agent/base_manager.py:2349`) have no send record and classify as `human` too.
- `has_sender_header` covers the two sender headers and the shell notice header.
- The raw line can start with a `<twicc:context>` block (`apply_pending_context`, `src/twicc/context_injection.py:461`):
  66 raw rollout lines have a sender header after the block, 17 a shell notice. The live extraction reads the raw line
  (`compute_base.py:4652`) before `transform_inline` strips the block (`:1143`). `strip_context_blocks`
  (`context_injection.py:136`) removes it.
- The header does not cover every agent send. `prefix_sender_header` adds no header to a self-send or to a text that
  starts with `/`, and the CLI still sets `send_origin = "agent"` (`src/twicc/cli/send_message/command.py:191`).
- An attachment send puts a `<twicc:attachments>` manifest part before the user text (`agent.py:1611-1616`).
  The raw text then starts with the manifest, so a header after it is not a prefix. `transform_inline` moves the
  manifest out (`compute_base.py:1166`) and strips the context block (`:1143`) in the stored copy. 133 real lines
  carry a manifest; none has a header.
- In the 14 question sessions, 34 stored lines move from `human` to non-`human` with `has_sender_header`. None of
  them changes a batch result.

### F3. "The source is the log" gives today's batches, with or without the send ledger

Model (`aq_v2.py`): process in source order (`_ordered`). A question opens a batch. A submission resolves every
eligible batch where it is earlier than the current resolution. Submissions:

- each accepted human send record, at its admission boundary;
- each source user line that no send record claims by client id, at its own position, when its stored text
  classifies as `human` with `has_sender_header`.

| Case | Compared with | Result on 50 batches |
|---|---|---|
| With the send records | today's replay | 0 status difference, 0 `resolved_request_id` difference |
| Without any send record (a fresh DB, a re-synced session) | today's replay without the `send:` facts | 0 status difference, 0 `resolved_request_id` difference |

Only 49 of the 811 submissions of these sessions resolve a batch. A replay of the batches from the `question` and
`dismiss` facts alone keeps the same order. The real data holds no steer race (F7): the replay that keeps only the
unsettled sends and the sends with `batch_ids` also gives 0 difference (`/tmp/aqreview2/v2cmp.py`).

### F4. The UI asks the backend only about question sends

- The UI reconciles a send with the backend only when `retainsAsyncQuestionSend(entry)` is true
  (`frontend/src/utils/asyncQuestionState.js:198`): a send with `batch_ids`, or an entry already marked
  `acceptancePending` (`frontend/src/utils/asyncQuestions.js:5`). `acceptancePending` is set only after the UI
  receives the acceptance (`frontend/src/utils/ephemeralSessions.js:65`).
- The UI checks a plain send against the JSONL `user_message` lines (`auditInflightSends`,
  `frontend/src/stores/data.js:4437`). That audit skips question sends (`shouldAuditInflightSend`,
  `ephemeralSessions.js:79`).

### F5. No caller sends the same `request_id` twice

- The composer and the failed-send Retry make a new id (`frontend/src/components/session/detail/items/FailedSendBanner.vue:110`).
  A question Retry passes the old id only as `retryRequestId`.
- The CLI makes a new id for each call (`src/twicc/cli/send_message/command.py:280`, `src/twicc/cli/send_messages.py:282`).

The repeated-id paths (`manager.py:430`, the stored-text return in `prepare_question_send`) protect only against a
duplicated frame.

### F6. TwiCC send lines carry their client id

- Almost every send links to a source line by its client id. Only 2 of the 3,638 sends are never linked: the only
  `uncertain` send of the DB (session `01a1ba6c-a928-7962-91d1-feddbf8b3901`, since 2026-11-08) and one `accepted`
  send of 2026-11-21 whose line never arrived.
- A send without a send record uses the completion token as its client id (`agent.py:857`, `:924`, `:1208-1210`,
  `:1576-1577`). The first message of a new session is such a send (always line 13).

### F7. The steer race: the source cannot tell the admission time

A steer is admitted at T0, but Codex writes its line when it injects it into the running turn. A question that the
agent writes between them comes before the steer line in the source. The spec keeps it ready (§5.4: "A question
generated after the submission boundary remains unresolved"). Only the send record knows T0. A full compute replays
the source; without T0 it would retire the question.

### F8. In append order, a question line comes before the replies that follow it

The watcher ingests the rollout in order. The batch compute applies all the facts of a session in one call. The live
agent records a question when its SDK event arrives; the watcher records the same question from its line before it
ingests any later line. A question reaches the state after a later reply only when the source is replayed with a new
extraction, or when a live action (a dismissal, a send) resolves a batch before the watcher ingests an earlier
outside line.

### F9. The Codex client id is a free string that the rollout keeps

TwiCC chooses the client id of every send it delivers (`client_user_message_id`, `agent.py:996`, `:1216`, `:1576`;
`sdk_wrappers.py:101-146`). The protocol types it as a plain string (`src/openai_codex/generated/v2_all.py:11488`,
`:13685`). Codex writes it into the rollout user item (`client_id`), and TwiCC reads it back
(`message_sources.py:12-17`). Today it is a bare UUID (3,754 of 3,754 real lines, `aq_cidfmt.py`). Nothing parses it:
the UI matches its sends by `request_id` and by text, the timeline and the completion tracking compare it as an
opaque value.

So a TwiCC send can carry, in its own source line, the two facts the source text cannot tell: its origin and its
admission time.

### F10. TwiCC's own agents cannot ask async questions

Since `dfe5f9c0a` (2026-10-08), every interactive TwiCC Codex agent and its native subagents run with a model
catalogue that has no async question tool (`make_codex_config(disable_async_questions=True)`, `manager.py:1067-1069`;
`codex/bin.py:100-117`). The last of the 50 real questions is dated 2026-10-08. So a question reaches TwiCC only
through the watcher, from a rollout that a Codex client outside TwiCC writes (the Codex TUI, `codex exec`), in source
order. Consequences for this design:
- a live TwiCC agent never sees a question event: the SDK question recording goes (§5.11);
- a question never arrives without a line;
- the steer race of F7 cannot happen with a TwiCC turn; the admission time in the client id (§5.3) costs nothing and
  keeps the rule right if the tool comes back.

## 5. Design

### 5.1 Principles

1. The source (`SessionItem`) is the log. The blob stores no copy of it.
2. What the source cannot tell about a TwiCC send travels inside the source line itself (the client id, §5.3).
   A plain send is never stored. A send that answers through the cards is stored and leaves only on a certain fact
   (§5.9); while it stays, it costs no read and no write.
3. Store only what can still change a result. Read only when a write can follow. Write only when the result
   changes.
4. Questions keep their rules (spec `docs/plans/2026-10-05-codex-async-questions-composer-spec.md` §5 and §7).
   Only sessions with questions pay for them.

### 5.2 Stored state, schema 2

```json
{
  "schema": 2,
  "revision": 12,
  "batches": {
    "<item_id>": {"item_id": "…", "turn_id": "…", "at": "…", "line": 410, "status": "ready", "questions": [ … ]},
    "<item_id>": {"item_id": "…", "status": "sent | dismissed", "request_id": "…", "dismiss_request_id": null,
                  "also_sent": []}
  },
  "sends": { "<request_id>": { … } },
  "legacy_origins": { "<client_id>": "agent | internal" }
}
```

- A **ready batch** keeps its position (`at`, `line`, `turn_id`) and its questions, in source order (`_ordered`).
- A **resolved batch** is a tombstone: `item_id`, `status`, `request_id`, `dismiss_request_id` when a dismissal
  resolved it, and `also_sent`: the `request_id`s of the structured sends that selected it after it was already
  resolved (they prove `accepted` to a late UI reconcile, §5.10; usually empty) (~100 bytes). It is final (R7). It stops a replayed question from opening again, and it answers the UI
  about that batch (§5.8).
- `sends` holds only **structured sends** (the UI sent `async_questions`; the composer attaches the ready
  `batch_ids` to every send made while a batch is ready, `asyncQuestions.js:141`), with today's fields except `text` and the route fields that only the removed linking read (`target_turn_id`,
  `delivery_route`, `source_item_id`), and the flag `published` (§5.9). An outcome write that changes
  nothing else (the line linked the send first) writes nothing. A plain send is never stored.
- `legacy_origins` (migration only, §5.12): `client_id → origin` of old non-human sends whose lines come after a
  batch that is still ready; it ends with those batches.
- A row exists only for a question session: every row has a batch (a structured send needs a ready batch at its
  prepare, `validate_question_answers`, `codex/async_questions.py:565-571`; the migration deletes the rows without
  batches, §5.12; nothing else creates a row). So the start-up load reads the whole table (14 rows on the real DB),
  with no extra column or index. A session is "live" in memory when it has a ready batch, a structured send or a
  `legacy_origins` entry.
- A new row starts its `revision` at the current Unix time in seconds, then increments. That value is always above
  every revision a client may still hold (today's rows reach 8,690), so a page open across the upgrade never drops a
  new question (`asyncQuestionState.js:274` drops only a lower revision).
- No journal fact, no `user:` fact, no `dismiss` fact, no claim, no `rollout_id` (no producer sets it today).

### 5.3 The TwiCC client id

Every send that TwiCC delivers with a `submission` gets the client id
`tw1-<origin>-<admission ms, base 36>-<request_id>`, where `<origin>` is `h` (human), `a` (agent) or `i` (internal):
parsed with at most three splits (a `request_id` may hold `-`), built once, in `_send_to_session_under_gate` (`manager.py:379`), at the admission under the gate, and used
everywhere the `request_id` is used as a client id today (`submission["client_message_id"]`, the
`NativeMessageRef("codex_client", …)` of `agent.py:863`, `:935`). The `request_id` stays the key of the UI and of the
stored structured sends.

A source user line whose client id parses as `tw1-…` carries its origin and its admission boundary
(`at` = the admission time, `batch_ids = excluded_batch_ids = []`, as `build_question_boundary` makes with no ready
batch). Any other client id (a bare UUID of the lines written before the change, a completion token of a send
without submission) reads as today: origin from the text (R0), position from the line.

### 5.4 The live set (main process, in memory)

The state of every question session (every row with batches, §5.2), with a "live" sub-flag (a ready batch, a
structured send or a `legacy_origins` entry), plus the fences (§5.9), and per session: its ready batches with their `at`, `line` and questions (they gate the human
lines in memory with the same comparison as `_compare`: the two lines when both have one, else the two `at`; the `line` lets a replayed question detect a moved line without a read; the questions answer
a snapshot load without a read); for each structured send, `client id → (request_id, status, in_flight, published, batch_ids, excluded_batch_ids)`; and the
client ids of `legacy_origins`.

- Built at backend start, before the watcher, the initial sync and the timeline task start (a capture before it
  would miss the answer records), by one query that reads the whole table (14 rows on the real DB). It
  keeps, per question session, its `revision`, its ready batches, its structured sends, its `legacy_origins` ids
  and its tombstones with their `status`, `request_id` and `also_sent` (50 tombstones on the real DB, a few KB in
  memory); R1 "a known `item_id` does not open again" then decides in memory, so a full compute of a session whose
  questions are all tombstones neither reads the row nor needs the subprocess to extract its user lines.
- Updated at the commit of every write (`transaction.on_commit`); a rolled-back write leaves it unchanged. A session
  deletion (`_apply_delete_sessions_payload`, `db_writer.py:3250-3274`; the row goes by cascade) drops its entry at
  the same commit.
- Guarded by a `threading.Lock` (event loop, compute worker thread, `on_commit` callbacks). Every write runs in the
  main process (§3.4).

It decides, without DB access, whether a group reads the row (§5.7).

### 5.5 When a send is recorded

Only a **structured send** is recorded. An `async_questions` with an empty `batch_ids` keeps today's meaning: it
excludes every ready batch (`build_question_boundary`, `codex/async_questions.py:477-481`); with ready batches it is a
structured send whose `excluded_batch_ids` are all of them (its row has batches, so the start-up load sees it);
without ready batch it is a plain send. A non-human send with `async_questions` stays invalid, as today
(`core/services/async_questions.py:226-227`). `prepare_question_send` and `accept_question_send` run for it as today, on
the small row, under the gate. Every other send (a plain human send, an agent send, an internal send) runs neither:
its final text is its text, and its line carries what it needs (§5.3).

- Every send first checks the in-memory fences (§5.9): a fenced `request_id` raises `async_questions_not_admitted`,
  as `prepare_question_send` does today (`core/services/async_questions.py:216-220`).
- Every outcome write of a structured send, on every route (`_finish_question_submission`, `agent.py:997`, `:1217`,
  `:1583`, `:1685`, `:1700`; the manager, `manager.py:457-476`), is decided in memory first: when the live set
  already holds the same status (a second write, or a link by a COMPUTE_ONLY apply or a recovery), holds `accepted`
  (final: no later outcome changes it, `core/services/async_questions.py:288-290`), or no longer holds the send, it
  takes no writer lock and reads nothing. `uncertain` over `prepared` is not written to the row either: after the change no
  reader of the row tells them apart (the reconcile and a duplicate frame answer both alike, the line links both).
  The live set keeps an in-memory `uncertain` mark, so a later `rejected` outcome never removes a send whose delivery
  is unknown (today's rank guard of `_merge_fact`, `codex/async_questions.py:368-372`). A `rejected` outcome removes the send in its first write.
- A repeated `request_id` of a structured send: today's behaviour (`manager.py:430-450`), decided from the live set
  (the stored send and its status are there): `accepted` returns `True` with no read; `prepared`/`uncertain` raises
  `send_uncertain`. A rejected structured send is removed at its first `rejected` write; a duplicate frame or a reconcile waits on the
  gate until the send path ends, and the manager's later `rejected` write finds no send and does nothing. A removed accepted send with `batch_ids` is found in memory too, through the
  tombstone its `request_id` resolved or lists in `also_sent`: `True`, with no read and no `async_questions_stale`
  (today: `True`, `manager.py:449-451`). A removed send with an empty `batch_ids` resolved no batch: a duplicate frame
  of it is delivered again (§9, D3). So `text` has no reader once delivered and is not stored.
- The Codex watcher holds `gate_for(session_id)` for its whole slice (`codex/sessions_watcher.py:526-536`, released
  at `:594`), and the send path holds the same gate until its outcome. So a live slice never links or consumes a send
  while its send path runs; only the COMPUTE_ONLY batch compute apply (`background_compute.py:486-494`) and the
  timeline recoveries can.
- A structured send is never removed while its own send path runs, unless its status is already `accepted` (final;
  a later outcome write on a missing send is a no-op), as end condition (0) of §5.9 says, or it is `rejected` (removed
  at its first `rejected` write). The send path marks its end in memory when it
  leaves `gate_for` (`manager.py:325`), on every route: scheduled (only `_finish_question_submission` writes,
  `agent.py:1583`; the manager skips its write, `manager.py:458`), steer, and the failure routes (`manager.py:468-476`). The end check of §5.9 runs in memory at that mark and after every commit that changes a fact
  of the send (`published`, its excluded batches, its status). An `accepted` send is removed in the write that brings
  its last fact (its consumption, or the resolution of its last excluded batch), even during its send path (end
  condition (0)); a live slice never meets an in-flight send (gate). The deferred task below is needed only for a
  non-accepted send whose facts complete during its flight through a non-gated source: a structured send with an
  empty `batch_ids` (published at its prepare) whose last excluded batch a COMPUTE_ONLY apply resolves while its
  outcome stays `uncertain`, and the start-up re-check. When the check finds the send done and the last write did not remove
  it, it sets `removal_pending` in the live set and schedules one event-loop task (`loop.call_soon_threadsafe`: an
  `on_commit` callback can run on the compute worker thread while the writer lock is still held, and
  `run_under_db_write_lock` is not reentrant, `db_writer.py:1703`). The task takes the writer lock, checks the facts
  again on the row, and removes the send in one small write. A second fact commit sees `removal_pending` and
  schedules nothing. The scheduling is skipped when the loop is closed (shutdown); a task that fails clears
  `removal_pending`; in both cases the start-up check schedules it again. The start-up build of the live set runs the same in-memory end check, so a removal lost with the
  process is scheduled again (rare: only this interleaving). The live set holds the mark (`in_flight`). `accept_question_send` on a
  structured send that is no longer stored is a no-op that returns the snapshot (today it raises,
  `core/services/async_questions.py:286-287`).
- A repeated `request_id` of a plain send: delivered again (§9, D3). F5: no caller sends the same id twice.
- A plain send still builds its `submission` dict in memory (client id of §5.3, boundary, origin,
  `_delivery_future`), so the delivery flow and its outcome stay as today; `_finish_question_submission`
  (`agent.py:1182-1203`) and the manager accept calls (`manager.py:459`, `:472`) skip the persistence for it
  (`recorded: false`; `accept_question_send` would raise without a stored send, `core/services/async_questions.py:286-287`).
- At a plain human send, if the live set shows a ready batch whose `at` is not after the admission (the earliest
  ready `at` ≤ the admission time; else the send cannot resolve anything), the manager applies R5 at the delivery outcome
  (`delivered`), in one transaction under `run_under_db_write_lock`, as `accept_question_send` does today: a ready
  batch resolves at acceptance, not at the line. Else nothing is read or written.

### 5.6 Processing rules

Facts arrive in groups: a slice, a compute apply, a send step, a UI action. A group reads the
row only when the live set says a write can follow (§5.7). It processes the group in `_ordered` order and writes once,
at the end of the group, if the state changed. A live slice loads the state at most once, keeps it in memory for
its whole `live_state_transaction`, applies the rules at the merge point of today (`compute_base.py:4857`, before the
timeline publication at `:4484`), lets the timeline publication read and consume structured sends from that
in-memory state (`submission_answers` reads the slice state when it runs inside the slice, the row otherwise), and
writes once at the end of the transaction.

- **R0 Classification of a user line without TwiCC client id.** Classify the line in its stored form, after
  `transform_inline` (it moves the `<twicc:attachments>` manifest out and strips the `<twicc:context>` blocks). Today
  both paths extract before the transform (live slice: extract `compute_base.py:4652`, transform `:4653`; batch
  compute: `:3307`, `:3309`); the change moves the user-line extraction after `transform_inline` in both paths. Then
  today's rules and `has_sender_header`: a sender header gives `agent`, a shell notice gives `internal`. A bare `/plan`
  that `_restore_plan_prefix` puts in front of an attachment-only prompt (`codex/compute.py:4241-4242`,
  `twiccPlanCommand`) stays `human`, as today.
- **Pre-pass of a group.** Every question fact of the group updates the position of the ready batch it matches
  (`line`, `at`, `turn_id`, by `item_id`; the first `questions` win, as `_merge_fact` does today). A rollout rewrite
  renumbers the lines; the pre-pass keeps the comparisons of the group on the new numbering. Tombstones have no
  position.
- **R1 Question.** A known `item_id` (ready or tombstone) does not open again. For a new batch, apply (R7): first the accepted human structured sends of `sends`;
  then, for a question with a `line`, the stored user lines after it that are not in the current group, through R3.
  The query uses two line ranges (between the question line and the first line of the group; after the last line of
  the group; a batch compute's group is its read range, line 1 to `observed_input_upper`). When both ranges are empty
  (append order, full compute), no query runs. Else it reads only `kind = user_message` rows, in line order, in pages
  (`iter_current_items` budgets), and stops at the first row after the current resolution (`line_num`, or
  `timestamp` against an unlined resolution, before any decode). A row without `timestamp` never stops it. It
  assumes that row timestamps grow with `line_num` (0 inversions in 1,343,633 real Codex rows, §9 D9).
- **R2 Dismissal.** As today (`dismiss_question_batch`): only a ready batch. A repeated `request_id` for the same
  batch returns the snapshot; for another batch it is invalid (`dismiss_request_id`).
- **R3 Source user line.**
  1. Its client id is a structured send of `sends`: the line links it (status `accepted` when it was `prepared` or
     `uncertain`; an `accepted` one is already applied: the line changes nothing, and the gate of §5.7 skips it in
     memory); the send is the
     submission at its admission boundary, with its `batch_ids` and `excluded_batch_ids` (R5).
  1b. Its client id is in `legacy_origins`: that origin, at the line's own position.
  2. Its client id parses as `tw1-…`: origin and boundary from the client id. A `h` line is a submission at its
     admission boundary; `a` and `i` lines resolve nothing.
  3. Else: R0; a `human` line is a submission at its own position.
- **R5 Accepted human send** (structured accept, plain-send outcome of §5.5, R3): a submission at its admission
  boundary (R7). A structured send whose `batch_ids` name a batch that is already a tombstone, or that loses a batch of its
  `batch_ids` to an earlier submission of the same group (R7), adds its `request_id` to that batch's `also_sent`.
- **R6 Removed: shadowing.** Today a `prepared` or `uncertain` send hides later source lines. A TwiCC line carries
  its client id, so R3 reads it for what it is, and a line without that id is never this send (§9, D5).
- **R7 Earliest submission, then final.** A submission applies to each ready batch where `_eligible` is true; the
  earliest one (`_compare`) wins inside a group, as today's `min` (`async_questions.py:531-533`). A dismissal applies
  to a ready batch. A resolved batch is final: a later group never changes a tombstone (§9, D13).

The steer race (F7) needs nothing more: the steer line carries its admission time, so a question written between the
admission and the line stays ready, live, in every recompute and in a fresh DB.

### 5.7 When a group reads and writes

| Group | Reads the row when | Writes when |
|---|---|---|
| Slice or compute apply with a question fact | only when the question's `item_id` is unknown to the live set (a new question), or when it is a ready batch whose `line` or `at` moved (a rollout rewrite: the pre-pass must persist the new position); a replayed question of a tombstone, or of a ready batch at the same position, is skipped in memory | a batch opens or changes |
| Slice or compute apply with user lines | the line's client id is not an `accepted` structured send (skipped in memory), and the session has a ready batch that is not after the line's position (compared as `_compare` does: lines when both have one, else `at`) and the line is a `human` submission (R3); or the line's client id is a `prepared`/`uncertain` structured send (from the parsed records, in memory; an `accepted` one needs no link: its acceptance applied it, and its publication is gated by its client id). A line whose client id is a `legacy_origins` entry is non-human by construction and resolves nothing: the in-memory membership alone decides, with no read. User lines are extracted only when the group has a question fact, or the session has a ready batch or a `legacy_origins` entry (a full compute runs in a subprocess: its job carries the session's ready flag, the known batch item ids and the client ids of its `prepared`/`uncertain` structured sends and of `legacy_origins`; the subprocess extracts a user line only when the session has a ready batch, when the group holds a question whose `item_id` is not known, or when the line's client id is one of the carried ids — this is also how a batch compute links a structured send, since the apply receives only the extracted facts, `compute_base.py:3307`, `:4218-4222`) | a batch resolves, a structured send links or ends |
| Slice or compute apply with user lines, session not live | never | never |
| Slice without question and user line | never | never |
| Timeline publication of a TwiCC user line (`_capture` → `submission_answers`, `timeline_messages.py:353-361`) | only when the live set lists a structured send with that client id that is not `published` (today: a read for every TwiCC user line) | when it consumes it (§5.9) |
| Plain send | never (a ready batch in the live set: R5 at the outcome) | only that R5 |
| Structured send | prepare and accept, under the gate | prepare and accept |
| Agent start | never (no structured send is checked at agent start) | never |
| UI: snapshot load | never: the live set holds the ready batches with their questions, the asked tombstones and the `revision` of every question session; the view takes the revision from memory before it resolves the session (`_resolve_session_or_404`, `views.py:1238`), then uses the widget flag of the row it already loads (no extra read): a toggle that commits between the two gives a newer flag with an older revision, which the UI guard either drops (a newer broadcast is already applied) or applies with the right flag. The widget is off in many sessions (684 of 1,474 real Codex sessions, mostly hidden ones created with it off, `cli/create_session/command.py:491-496`), so no in-memory copy of the flag is kept. A session outside the live set answers no batch, no resolution and `revision` 0 (safe: without a batch the widget flag has no visible effect, `MessageInput.vue:165-168`, `AsyncQuestions.vue:17`). A WS reconnect reloads every Codex session (`asyncQuestionState.js:465-473`), so this matters | never |
| UI: dismiss | always (user action) | always |
| UI: widget toggle | only for a question session (it raises the `revision` that orders its flag after older snapshots, `core/services/async_questions.py:177-180`); a session outside the live set has no row: the toggle writes nothing and broadcasts its flag with `revision` 0, the value its loads answer, so the guard never drops them | only for a question session |

`revision` moves only when the snapshot content changes (ready batches, a new resolution, a new `also_sent` entry,
the widget flag). A write
that changes only `sends` keeps `revision` and broadcasts nothing.

### 5.8 Snapshot and UI

Today every snapshot carries the resolution of every batch the session ever had
(`core/services/async_questions.py:63-75`), on each load and each broadcast. A client needs a resolution only for a
batch that one of its drafts or pending sends references (`recoverResolvedAnswers`, `reconcileSend`,
`frontend/src/utils/asyncQuestions.js`); a resolution missing from the snapshot leaves the draft as it is.

- A resolution carries `status`, `request_id` and `also_sent`; the UI counts a send listed in `also_sent` as its own
  send (`recoverResolvedAnswers`, `asyncQuestions.js:87-113`: `ownSend`), so the answers it sent are not copied back
  into the draft.
- A broadcast carries the ready batches and only the resolutions that this write created or changed (a new
  `also_sent` entry changes a resolution).
- A reconcile response (`retire_unadmitted_question_sends`, `core/services/async_questions.py:171-173`) carries the
  statuses and the resolutions of the batches that the reconciled sends name, from memory. It has no `batches`, no
  `revision` and no `widget_enabled` field. The UI merge keeps the stored value of every absent field and merges the
  resolutions (`applyAsyncQuestionSnapshot`, `asyncQuestionState.js:271-276`, today replaces the whole snapshot and
  iterates `snapshot.batches`: the change makes it field-wise). A reconcile can be the first snapshot of a session
  (`loadAsyncQuestions` applies it before the GET answer, `:254-263`); the GET answer then brings the ready batches.
- A load (`GET …/async-questions/`) carries the ready batches and the resolutions of the item ids the client sends
  (its drafts and pending sends). The tombstones stay in the row: the server can answer any id at any time.
- The UI merges the received resolutions into its stored snapshot instead of replacing them
  (`applyAsyncQuestionSnapshot`, `frontend/src/utils/asyncQuestionState.js:271`). A resolution is final (R7), so
  the merge takes every received resolution whatever the revision; the revision guard (`:273-274`) applies to the
  ready batches and to `widget_enabled` (a widget toggle raises `revision` to order its flag after older snapshots,
  `core/services/async_questions.py:177-180`).
- A first snapshot of a session (nothing stored yet) starts from `{batches: [], resolutions: {}, revision: 0,
  widget_enabled: true}` before the merge, so a reconcile answer received first (at every page load,
  `main.js:361` → `refreshActiveAsyncQuestions`) never leaves `batches` undefined for `MessageInput.vue:168` and
  `AsyncQuestions.vue:18`.
- A send that a reconcile answered `uncertain` is not reconciled again in the same page: it can change only when its
  line links it, and the resolutions of the next load or broadcast show that (`request_id` / `also_sent`,
  `reconcileSend`, `asyncQuestions.js:147-149`). So a stuck `uncertain` send costs one reconcile per page, not one
  per load and reconnect.
- `recoverResolvedAnswers` (`asyncQuestions.js:87-113`) and `reconcileSend` (`:150-152`) treat a send listed in
  `also_sent` as the resolving send: `ownSend`, the captured answers keyed on that send's id, and the accepted ids.

### 5.9 Lifetime of every kept item

| Item | Ends when (a fact) | Cost while kept |
|---|---|---|
| Ready batch | its first eligible submission or a dismissal (R7) | the session is live: a human line reads the row once and resolves it |
| Tombstone | never: it is the result (a replayed question must not reopen; the UI may ask about it) | none until a question fact or a UI request names it |
| Structured send, `rejected` | at its first `rejected` write (from `_run_turn`, `agent.py:1698-1700`, or the manager, `manager.py:468-476`, whichever comes first): `rejected` means an explicit rejection or a pre-delivery guard (`question_send_failure_status`, `agent.py:458-471`); the input never left. The other `rejected` write finds no send and does nothing | none |
| Structured send, `accepted` | its acceptance already applied it (R5). It stays for two jobs only: the timeline answers of its line, and the protection of its `excluded_batch_ids` (a replay of its line, which carries no selection, must not resolve an excluded batch). It leaves when both are done: `published` (row "published" below) and none of its excluded batches is still ready. The consumption write drops `answer_records` and `typed_text` (`text` is never stored, §5.5): a send kept only for its exclusions keeps only its boundary and ids. No proof of absence is used: a line can reach the source late (a restart, an initial sync, a close that still writes), and a recovery can publish it late (`recover_referenced_messages`, from any `turn.started` / `turn.ended` event that names its `codex_client` ref, `timeline_hooks.py:81-85`, written as late as the ending decision applies, `timeline_decisions.py:430-458`). Dropping it on a guess would lose its answers or resolve an excluded batch | none: its line needs no link and is skipped in memory; its publication is gated by its client id in memory; no periodic check, no read at agent start |
| Structured send, `prepared` or `uncertain` | its line links it (live slice, or the batch compute that processes the lines of an initial sync): then it is `accepted` (row above). If the line never comes, it stays `uncertain`: a UI reconcile answers `uncertain`, as today. Today every agent start and every reconcile of such a send runs a `thread_read`; after the change none does (§9, D21) | none |
| Structured send, published | only an `accepted` send leaves (a consumption of a `prepared`/`uncertain` send links it first: status `accepted` and R5, in the same write, since its line exists), except a send with an empty `batch_ids`: it resolves nothing, the UI never reconciles it (`retainsAsyncQuestionSend`, `asyncQuestions.js:5-7`), so it leaves on (1) and (2) whatever its status; all facts hold: (0) its send path has finished, or its status is already `accepted` (final: `accept_question_send` never downgrades it, `core/services/async_questions.py:288-290`, and a later outcome write on a missing send is a no-op); (1) `published`: the timeline recorded its user message with the answers, on any path (the live slice, `recover_referenced_messages`, `record_verified_messages`), and `record_event_sync` reported created or found (a small API change, `session_timeline.py:136-197`; failed: not published); the consumption sets `published` in the write of its group; a structured send without records (an empty `batch_ids`, `async_answer_records` returns `[]`; a legacy send with `batch_ids` but no `answer_records`) is `published` from its prepare or from the migration; every other structured send waits for the consumption of its records, `skipped` ones included (the timeline shows a "Skipped" block for them, `answerRecords.js:19-23`); a legacy send already linked at migration counts as published (its line went through the timeline capture at ingestion); a definitive early return of `_capture` for its line (no text, a shell notice, a compaction, no identity, `timeline_messages.py:296-313`) also counts as published: no path will ever publish it; (2) none of its `excluded_batch_ids` is still ready (a replay of its line, which carries no selection, must not resolve an excluded batch). It is removed in the write of the group where the last fact comes: the consumption, the resolution of its last excluded batch, or the last outcome write of its send path (that write removes it directly when the other facts already hold; the end mark of §5.5 covers a non-accepted send with an empty `batch_ids`, whose outcome writes nothing) | none: the gates are in memory |
| Fence | the process ends (a delayed frame cannot outlive the process); kept in memory | memory only |

Items without end: the tombstone (~100 bytes, the result itself), and a structured send whose certain end never
comes (§9, D20). User lines are extracted for a session only while it has a ready batch or a `legacy_origins`
entry; a `prepared`/`uncertain` structured send links through the in-memory check of the parsed message records
in a live slice, and through the extraction of its carried client id in a batch compute (§5.7).

### 5.10 Each path after the change

| Path | Today | After |
|---|---|---|
| Watcher slice, session without open question | read + reduce + write when the slice has a user line, a turn start or end or a goal event | nothing, except a new question line, the link of a `prepared`/`uncertain` structured send, or the line of a structured send that waits for its publication (one small read and write in its slice) |
| Watcher slice, session with an open question | read + reduce + write | a small read and write only for a new question line, a moved ready batch, the human line that answers, the link of a `prepared`/`uncertain` structured send, or the publication of a structured send |
| Batch compute apply | merge of all facts of the session | nothing for replayed tombstones and unmoved ready batches (memory); a small read and write only for a new question, a moved ready batch, a human line that answers, or the link of a carried `prepared`/`uncertain` client id |
| Live agent SDK events | one merge per user message, question and turn end | nothing (F10) |
| Live agent owner facts | ~3 merges per turn | removed |
| Agent start | `_ensure_async_question_session` under the writer lock (`agent.py:888`); blob read; `thread_read` for prepared/uncertain sends; owner reconcile with `thread_read` + `goal_get` | resume: nothing; a new thread keeps `_ensure_async_question_session` |
| Agent stop | `_settle_async_questions` write + owner reconcile | removed |
| Plain send (human, agent, internal) | 1 blob read + prepare write + accept write | nothing; R5 at the outcome only when a question is open |
| Structured send | prepare + accept on the big blob | prepare + accept on the small row |
| UI reconcile | statuses from the facts, under the writer lock (`manager.py:362`) and, for `uncertain`, a `thread_read`; the view reads `Project` and resolves the agent settings for the temporary app-server client (`views.py:1224-1229`) | the view reads neither `Project` nor the settings (the temporary client is removed; `reconcile_question_sends` takes only the session id and the request ids); under `gate_for` as today (`manager.py:358`; a send is prepared under the same gate, and the live set changes at commit, so an id absent from memory is final), with no read and no writer lock: the structured sends and their status, the tombstones (`request_id`, `also_sent` prove `accepted`) and the fences are all in the live set; else a new in-memory fence, reported as `not_admitted` in the same response, as today (`core/services/async_questions.py:164-171`; the UI acts on `accepted`, `rejected` and `not_admitted`, `asyncQuestionState.js:214-223`). The response carries only the statuses and the resolutions of the batches its sends name (§5.8), from memory |
| Snapshot load / broadcast | reduce of the whole log; every resolution | no read (live set); ready batches + the asked or new resolutions |
| Timeline publication of a TwiCC user line | one `SELECT` per line (`submission_answers`) | 0, except a structured send |

### 5.11 Code removed or changed

- Removed: `_reconstruct_question_history`, `reduce_question_state` (replaced by the rules), the `turn_end` and
  `history_context` extraction in `extract_async_question_facts` and `question_fact`, the shadowing in
  `_submissions`, the recording of plain sends.
- Removed in `agent.py`: `_admit_async_question_owner`, `_link_async_question_turn`, `_continue_async_questions`,
  `_settle_async_questions`, `_async_question_recovery_groups`, `_reconcile_async_question_owners`, their call
  sites, and the attributes `_async_question_group`, `_async_question_turns`, `_async_question_pending_owners`,
  `_async_question_recovery_turns`. Removed: the whole SDK fact recording at `agent.py:3750-3772` (user
  messages, turn ends and questions: a TwiCC agent never receives a question, F10).
- Kept and renamed: `_async_question_outcome` becomes `_turn_outcome`. `agent.py:1792-1794` reads it to cancel the
  auto-review retry and the plan prompt after a turn that did not complete. It is reset at `agent.py:1723`; at
  `:3753-3754` it is set today only when `_async_question_group` exists; after the change it is set on every
  `turn/completed` of that handler.
- `_ensure_async_question_session` (`agent.py:888`, `:1315-1339`) runs only for a new thread, not on resume.
- Removed: `_reconcile_question_submissions` (`agent.py:1219`) and `_reconcile_question_send_under_gate` with its
  temporary app-server client (`manager.py:483`): only the source line settles a send (§5.9, D21). A UI reconcile
  of a `prepared`/`uncertain` structured send answers `uncertain` until its line links it.
- New: the TwiCC client id (§5.3) and its parser; the live set (§5.4); the revision start of new rows; the
  snapshot change (§5.8) in `read_question_snapshot`, `publish_question_snapshot_on_commit`,
  `views.session_async_questions`, `applyAsyncQuestionSnapshot` and `loadAsyncQuestions`.
- `submission_answers` runs only behind the in-memory gate, looks the send up by client id through the live set
  (client id → `request_id`), reads the slice state inside a slice, and consumes the send only after
  `record_event_sync` reports created or found (its new return value).
- Fences move from the row to memory (`retire_unadmitted_question_sends`); every send checks them.
- Changed: the source classifier (R0) and the place of the user-line extraction (after `transform_inline`).

### 5.12 Conversion of the existing rows

A Django data migration converts every row once. It embeds its own code: the project rule forbids an application
import in a migration. The code applies today's rules over the legacy facts in source order (`_ordered`, `_compare`,
`_eligible`, the client-id linking), copied as they are today (F3: the same batches).

- Batches: ready batches with their position; resolved batches as tombstones. The real rows have no `collecting`
  batch and no dismissal.
- Sends kept: the legacy sends with `batch_ids` or `answer_records` (the legacy boundary cannot tell a structured
  send from a plain one: `build_question_boundary` fills `batch_ids` for every send, `async_questions.py:461-482`)
  whose end (§5.9) has not come: a `prepared`/`uncertain` one not linked to a source line, one with records not yet
  published, or one with an excluded batch still ready (a legacy send already linked, or without records, counts as
  published). A legacy send whose selected batch another submission resolved is added to
  that tombstone's `also_sent` (0 on the real DB, `/tmp/aqreview26/alsosent.py`). The real DB has 18 sends with `batch_ids`, all linked and published, no ready batch, and 0 with
  `answer_records`: 0 kept.
- `legacy_origins`: for a session with a ready batch at migration, the origin of every non-human legacy send whose
  line comes after that batch (an old headerless agent self-send keeps its origin at the next full compute). It ends
  when those batches resolve. The real DB has no ready batch: empty.
- Plain sends are dropped: their lines are already ingested and classified.
- Rows without batches are deleted (they held only a revision, 1,431 of 1,445 rows on the real DB): their sessions
  answer `revision` 0 until a question arrives; a page open across the upgrade keeps its higher revision and ignores
  those loads, with no visible effect (no batch); the first question row starts above it (§5.2).
- Fences are dropped (memory now).
- The row keeps `revision` (the UI ignores a snapshot with a lower revision,
  `asyncQuestionState.js:274`).
- Cost on the real DB: the replay of all rows ~0.25 s; the parse of the 73 MB 0.24 s.

Lines written before the change keep their bare UUID client id and read as today (R3 step 3). Only a steer of that
era whose question is still ready loses its admission time; the real DB has no ready batch.

## 6. Cost after the change

| Path | Before (per occurrence) | After |
|---|---|---|
| Watcher slice in a session without open question | up to ~100 ms under the writer lock on the busiest session (read 12.5 ms + reduce ~30 ms + `UPDATE` 56 ms) | 0, except a new question line, the link of a `prepared`/`uncertain` structured send, or the publication of a structured send's line (one small read and write each) |
| Watcher slice in a session with an open question | the same | 0 for agent and internal lines; a small read and write for the human line that answers |
| Live agent event | 325 ms under the lock and on the shared thread (before `f8c01530d`) | 0 (F10) |
| Plain send | prepare 593 ms + accept 351 ms (before `f8c01530d`) | 0 (a small read and write at the outcome only while a question is open) |
| Agent resume | writer lock for `_ensure_async_question_session`; blob read; `thread_read` | 0 |
| Timeline publication of a TwiCC user line | one `SELECT` per line | 0, except a structured send |
| WS broadcasts | several identical snapshots per Codex turn, each with every resolution | only on a snapshot change, with only the new resolutions |
| Storage | 72.6 MB (17.2 MB once `f8c01530d` rewrote every row), +140-350 KB per day for the busiest session | ~100 bytes per resolved question, plus the structured sends while they wait |
| Backend start | — | one query: the whole table (14 rows on the real DB) |
| Source lookup (R1) | none | no query in append order and in a full compute; else only `user_message` rows up to the current resolution; worst case on the real data: 237 rows after one question |

## 7. Tests

Adapt to schema 2: `tests/test_codex_async_question_protocol.py`, `tests/test_async_question_state.py`,
`tests/test_async_question_integration.py`, `tests/test_codex_async_question_send.py`,
`tests/test_async_question_api.py`, `tests/test_async_question_mcp_integration.py`,
`tests/test_codex_attachments_with_async_questions.py`, `tests/test_timeline_question_answers.py`, and the frontend
`asyncQuestion*` tests for the snapshot merge.

- Remove the tests of the removed owner lifecycle (`tests/test_codex_async_question_lifecycle.py`, and the owner
  parts of the protocol tests).
- Adapt the tests that use removed or changed APIs: `tests/test_codex_recompute_persistence.py`,
  `tests/test_timeline_messages.py`, `tests/test_codex_goal_context.py`, `tests/test_codex_completion.py`,
  `tests/test_codex_goal_steering.py`, `tests/test_codex_send_fallback.py`, `tests/test_codex_attachment_delivery.py`,
  `tests/test_codex_auto_deny.py`, and every test that asserts a client id equal to the `request_id`.
- Keep every test that checks a batch result. A test that feeds `user:` facts in any order (for example
  `tests/test_codex_async_question_protocol.py:673-702`) keeps its assertion: the user lines move into source rows
  that R1 reads.

New tests:

1. Query capture: a slice (with and without user lines), an SDK event, a plain send, an agent send, an agent start and
   a timeline publication in a session without question make no query on `core_asyncquestionstate`.
2. With an open question: agent and internal lines make no query; a human line reads once and writes once.
3. Client id: every delivered send with a submission carries `tw1-<origin>-<ms>-<request_id>`; the timeline,
   the completion tracking and the UI still match their sends; a bare UUID and a completion token read as today.
4. Steer race (F7): a question written after a steer's admission and before its line stays ready live, after a full
   recompute, after a rollout renumbering, and in a fresh DB.
5. Origin from the client id: an agent self-send without header and a human send whose text starts with a sender
   header or with `<twicc-resume>` get their sender's origin, live and in a recompute.
6. R0 for lines without TwiCC client id: a sender header, a shell notice, both behind a `<twicc:context>` block, and
   a header after a `<twicc:attachments>` manifest, do not resolve a ready batch.
7. A plain human send while a batch is ready resolves it at the outcome; a rejected send resolves nothing.
8. Structured send: links at its line, from the parsed records (live slice) and from the batch compute group (a
   line ingested by the initial sync); ends when the timeline records its event (and on a dedupe hit) and none of its
   excluded batches is ready; a failed `record_event_sync` keeps it; `rejected` ends it at its first `rejected`
   write; a `prepared`/`uncertain` one whose line never comes stays `uncertain`, with no `thread_read` anywhere.
9. R1: a question replayed after its reply line is ingested resolves from the source rows; the lines of the same
   group are not applied twice.
10. UI: a broadcast carries only the new resolutions; a load returns the resolutions of the asked ids; a draft for a
    batch resolved long ago still recovers its answers; reconcile answers `accepted` from a structured send or a
    tombstone, `not_admitted` for a fenced id.
11. Migration: rows built from the real shapes give the same snapshot as `read_question_snapshot` before the
    conversion (for the asked ids); the kept sends follow §5.12.
12. A replayed question for a tombstone does not open it again.
13. The auto-review retry and the plan prompt still stop after a turn that did not complete (`_turn_outcome`).
14. Pre-pass: inside one full-compute group, a rollout rewrite that moves a question and an earlier reply down keeps
    the batch ready.
15. The live set: built from one read of the whole table at start; follows each commit; a rolled-back write leaves it unchanged.
16. A structured send whose line and publication come in the same slice: the event carries its answers, and the
    slice writes the row once.
17. A structured send that excluded a ready batch: after its publication it stays while the excluded batch is
    ready; a full recompute then does not resolve the excluded batch; it ends when that batch resolves.
18. `record_event_sync` reports created, found and failed; only created and found consume a structured send.
19. A `human` line whose position is before every ready batch makes no query.
20. `legacy_origins`: an old headerless agent self-send after a batch ready at migration does not resolve it at the
    next full compute; the entry ends when the batch resolves.
21. Scheduled structured send (start route) linked by a COMPUTE_ONLY batch compute apply and consumed by the timeline recovery it wakes, before
    `_finish_question_submission`: the link makes it `accepted`, and the consumption write removes it (no deferred
    task); the later outcome write is skipped in memory; the session is no longer live.
22. Race: a COMPUTE_ONLY batch compute apply links, and the timeline recovery it wakes publishes, a structured
    send before its send path writes the outcome: no error, the outcome writes are skipped in memory, the send
    is removed in the consumption write (it is `accepted` since its link); a `rejected` structured send is removed at its first `rejected` write and the
    sender sees the rejection.
23. `published` set by the consumption; the send ends when its last excluded batch resolves later, with no re-read
    of the timeline.
24. A structured send that selected a batch already resolved by another submission: the tombstone lists it in
    `also_sent`, and a late UI reconcile answers `accepted`.
25. An agent start makes no query on `core_asyncquestionstate`, whatever the structured sends of the session. A full compute of a session that is not live, with a question and its reply in the
    group, resolves the question (fresh DB: the 50 real batches come back resolved).
26. An `accepted` structured send whose line is published late by `recover_referenced_messages` (a backlog line
    before `timeline_since`) still publishes its answers; a session that only holds such a send extracts no user
    line and makes no query per slice.
27. An agent start or a UI reconcile of a session with an `uncertain` structured send makes no `thread_read`.
28. UI: a resolution received with a lower revision is still merged; a send listed in `also_sent` is the own send
    (no answers copied back, accepted id reported).
29. A live TwiCC agent records no question fact (F10).
30. Deferred removal: a structured send with an empty `batch_ids`, `uncertain`, whose last excluded batch a
    COMPUTE_ONLY apply resolves during its flight, is removed by the one event-loop task at the end mark; an
    accepted send never needs that task. A live slice never meets an in-flight send (gate).
31. A structured accept that adds its `request_id` to `also_sent` moves `revision` and broadcasts; the sender's UI
    keeps its answers as sent.
32. A full compute of a session without a ready batch or `legacy_origins` entry, and without a question fact,
    extracts no user line in the subprocess.
33. A full compute of a question session whose questions are all tombstones makes no query and extracts no user
    line; a new question in the same group still opens its batch.
34. The deferred removal (test 30) runs as one event-loop task outside any transaction; a second fact commit schedules
    nothing; a removal lost with the process is scheduled again at start.
35. UI reconcile of known ids makes no query on `core_asyncquestionstate` and never takes the writer lock; a send
    answered `uncertain` is not reconciled again in the same page.
36. An attachment-only structured send (only `skipped` records) and a send whose line `_capture` rejects for good
    count as published.
37. A duplicated frame of a consumed structured send returns `True` without reading `text`.
38. A UI reconcile of an absent id answers `not_admitted` in the same response (fence in memory).
39. A snapshot load or a WS reconnect makes no query on `core_asyncquestionstate`.
40. A reconcile response without `batches`, `revision` or `widget_enabled` keeps the stored values in the UI.
41. A line of an `accepted` and `published` structured send makes no read and no write (no link needed); an
    unpublished one costs the one read and write of its publication.
42. A snapshot load answers from memory for every session, ready batches included; a GET answer older than a widget
    toggle broadcast does not apply its widget flag.
43. A reconcile answer as the first snapshot of a session leaves `batches` as an empty list; the composer renders.
44. `async_questions` with an empty `batch_ids` and ready batches is stored with all of them excluded; without ready
    batch it is a plain send; a non-human one is refused.
45. A text-only send made while a question is ready keeps its `skipped` records until the timeline consumes them
    (the "Skipped" block shows), and leaves in that consumption write: no extra writer-lock transaction.
46. A load that races a widget toggle never shows the old flag after a newer broadcast; a session created with the
    widget off answers `widget_enabled: false`.
47. A timeline recovery that publishes a `prepared` structured send after a restart links it first (status `accepted`,
    R5) in the same write; the UI reconcile then answers `accepted`.
48. A widget toggle of a session without question writes nothing and broadcasts `revision` 0; its later loads apply.
49. The steer route's second outcome write takes no writer lock when the status is unchanged.
50. The migration deletes the rows without batches; a legacy send with `batch_ids` and no `answer_records` counts as
    published.
51. A page open across the upgrade receives the first question of a session (the new row's revision is above every
    old one).
52. A second outcome write with the same status, an outcome write on a removed send, and the agent's accept after a
    COMPUTE_ONLY link take no writer lock; a `rejected` outcome removes the send in its first write.
53. A UI reconcile reads neither `Project` nor the agent settings.

Before shipping: replay all real states read-only with the new rules and the migration code; compare the snapshots.

## 8. Not changed

- The table format stays one JSON row per session (owner decision).
- The Claude question widget (`src/twicc/providers/claude_code/pending_question.py`) is not concerned.

## 9. Behaviour differences

- **D1. Sender headers, shell notices and internal markers behind a context block no longer answer questions**
  (fix, F2). Today such a line counts as a human reply when no send record claims it, live (raw text) and in a
  replay; an internal prompt behind a `<twicc:context>` block (the Auto-review retry prompt, `agent.py:137`, sent at
  `:1806`) counts as human live. The spec forbids both (§5.4: "Internal prompts, context updates, automatic
  continuations, and agent-to-agent messages do not retire questions"). On the real data no batch changes.
- **D3. A duplicated frame of a plain send, or of a removed structured send with an empty `batch_ids`,** is
  delivered again. Today the ledger returns the stored result. F5: no
  caller sends the same id twice.
- **D5. No shadowing** (R6). Today a `prepared` or `uncertain` send hides every later source line of its turn (all
  turns without a target turn) until it settles; the stuck `uncertain` send of the real DB hides every later outside
  reply of its session. After: an outside line counts at once (fix).
- **D6. UI reconcile.** The UI asks only for question sends in status `staged`, `dispatched` or `uncertain`
  (`asyncQuestionState.js:197-198`); they are structured, so recorded, and the record answers as today. After a
  structured send is removed, the tombstone it resolved, or that lists it in `also_sent`, answers `accepted`. A `rejected`
  structured send is removed at its outcome: a late reconcile answers `not_admitted` (the UI shows "not sent")
  instead of `rejected` (the UI shows "rejected"); both restore the draft.
- **D9. Timestamps that disagree with lines.** The R1 scan stop compares row timestamps. A `tw1` line takes its
  admission time as its position, which precedes its own timestamp (F7): a scan can stop before reading such a line
  whose admission is earlier than the current resolution, and keep a later resolution (another `request_id`). It needs a `tw1`
  line whose admission precedes the current resolution while its row comes later in the file, and an R1 scan outside
  append order (a fresh DB, or a full compute with rows ingested live past its read range). Today TwiCC sends are
  serialized by the gate and Codex writes them in order, so it would need an outside writer active at the same time
  as a TwiCC steer. A later row with an earlier timestamp can give another result. Real DB:
  all 50 questions have a line, 0 inversions in 1,343,633 rows.
- **D11. Live lines during a rollout replacement.** A new outside human line with the new numbering, compared with a
  ready batch that still has its old line, can be judged not eligible; if that line lands after the full compute read
  its items, the batch stays ready. It needs a ready question during a legacy-to-canonical rollout migration.
- **D12. An internal prompt sent with origin `human` still retires questions**, as today: the API-error Retry sends
  `<twicc-resume>…` with `send_origin="human"` (`asgi.py:1443`); its client id says `h`. Spec §5.4 says internal
  prompts do not retire questions; this design keeps today's result.
- **D13. A resolved batch is final.** Today the reduce re-evaluates every batch at every merge, so a later fact can
  change a resolution (an `uncertain` send proven accepted later replaces a later dismissal; an outside line typed
  before a dismissal but ingested after it replaces the dismissal). After: the first resolution stays. The batch is
  resolved in both cases; only `status` (`sent` / `dismissed`) and `request_id` can differ.
- **D14. Fences in memory.** A fence ends with the process. A delayed frame cannot outlive the process, so the result
  is the same.
- **D17. Lines written before the change** keep their bare UUID: an old steer line whose question is still ready
  loses its admission time and counts at its own position (the migration keeps only the non-human origins, §5.12).
  The real DB has no ready batch.
- **D20. A structured send whose certain end never comes stays** (§5.9): an answer whose line is never published,
  or a send whose line never comes. No fact proves that it became useless, and a guess would lose answers or
  resolve an excluded batch. It costs its place in the row (~1 KB) and in the start-up load; no read, no write, no
  check. It exists only when an outside Codex client asked questions and the user answered through the cards; the
  real DB has none.
- **D21. No `thread_read` recovery.** Today a `prepared`/`uncertain` send is looked up in the thread history at
  every agent start and every UI reconcile (`agent.py:1219-1252`, `manager.py:358-361`). After: only its source
  line settles it; until then the UI keeps showing it as uncertain (no retry), as today when the lookup finds
  nothing.
- **D18. A question ingested after a plain send's acceptance, with an earlier `at`.** Today the stored send record
  resolves it at once. After: the question resolves when the send's line arrives (its client id gives the admission
  boundary). It needs an outside client writing a question while TwiCC delivers a send to the same thread.

## 10. Owner decisions

None left: the technical choices are made in this document. The UI change of §5.8 and the client id format of §5.3
are part of the design.

## 11. Rejected approaches (do not reintroduce)

The review loop (38 rounds) tried and rejected each of these. Each one failed on a concrete scenario.

| Approach | Why it was rejected |
|---|---|
| Keep the full send ledger, the journal, or a cleanup with retention (hourly, 24 h, 30 days) | Re-reads and rewrites data that changes nothing; the owner rejected the logic itself |
| One row per fact | Owner decision: the table format stays one JSON row per session |
| Pending entries waiting for a send's line (in memory or durable), with caps (64, 16) | Never ends when the line never comes; caps are arbitrary; lost at restart |
| "E-dead" (writer gone + source fully read) as an end | `DEAD` comes before the transport close on a terminal error (`agent.py:3843` vs `:3859`); the crash path never calls `close()`; ingestion paths (initial sync, rewrite) do not run the rules |
| F9 order ("a later send's line ends an earlier one") as an end | Needs every send tracked; shell notices take the gate but are not tracked; no end when the session never sends again |
| R8 "claims" (store what the source alone would misread) | Replaced by the client id: the source line carries origin and admission time |
| Any `thread_read` check (once, repeated, or `thread/turns/list`) | "Not found" is no proof (hydration, pagination, cold start before delivery); costs an RPC per resume |
| Time horizons for unpublished answers (48 h, 7 days, hourly pass) | No key maps a line to its logical turn; recovery can publish later; a guess loses answers |
| Removing a send before its outcome is written | The later `accept_question_send` raised (agent DEAD, `send_uncertain` for a delivered message) |
| Proof of absence for `prepared`/`uncertain`/`accepted` structured sends | Every proof had a hole (late lines, late publication); keep until a certain fact (D20) |
| A `live` column, a `has_batches` column, an in-memory widget-off set | Redundant (every row has a batch) or wrong (684 of 1,474 real sessions have the widget off) |
| A `linked` flag on accepted sends; storing `text`; storing route fields | Written, never read |
| A per-slice "is anything open" DB read; per-load or per-reconnect reads; reconcile reading `Project` or taking the writer lock | Repeated reads with a known answer; the live set answers |
| Source lookup for the UI reconcile bounded by the browser `sentAt` | Browser clock vs server clock (delivered sends shown as "not sent") |
| Treating a line with a client id as human by its text alone | 1,396 agent sends look human by text (no `:: message` check today); only the client id or the header tells |

Implementation order (owner agreed): step 1 = remove the journal and the owner lifecycle, the `tw1` client id, no
storage of plain sends, the in-memory live set and its read gates; step 2 = the structured-send rules (§5.5, §5.9)
with their tests. Step 1 brings almost all the gain.
