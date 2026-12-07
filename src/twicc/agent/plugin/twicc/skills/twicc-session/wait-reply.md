# `session <SESSION_ID> wait-reply` — block until the session concludes

Wait until a session answers, or blocks on a human. MCP tool: `mcp__twicc__session_wait_reply`. Read `SKILL.md` first: it resolves `$TWICC`.

## Usage

Managed sessions use **confirmed logical completion**, with an initial **one-second** confirmation interval. New root activity, pending delivery, or an assistant hold cancels confirmation. A pending request takes priority over an intermediate answer. The result contains the **last relevant answer** from the selected logical interval, after indexing. Background shells do not extend ordinary confirmation; explicit `--wait-background` preserves its separate waiting rule. Historical sessions without a logical interval retain transcript waiting.

Accepted creates and sends can return `wait_token`. **Prefer `session <ID> wait-reply --wait-token <TOKEN>` when the token is available.** It selects that accepted input.

Without an explicit cursor, the token uses its stored admission cursor. Explicit `--from-line` or `--since` remains a strict answer boundary. Invalid, rejected, or cross-session tokens return `wait_failed`. Several inputs can share one logical interval. A token identifies acceptance, not guaranteed provider processing of each queued input.

After an ordinary timeout, reuse the same token to wait for the same input. To wait for a later answer after a consumed or ignored answer, omit the old token and use that answer's `line_num` as `--from-line`; repeat `--wait-background` if needed.

```bash
$TWICC session '<SESSION_ID>' wait-reply [--wait-token TOKEN] [--after-turn-id ID] [--from-line N] [--since INSTANT] [--wait-timeout N] [--no-reply-text] [--wait-background]
```

The wait that `--wait-reply` runs on the commands that send, for a session **you did not just message**: spawned earlier, steered from the UI, messaged by someone else, or messaged by you without `--wait-reply`.

**When you send the message yourself, use `send-message --wait-reply`**: it reads the cursor server-side. For a separate wait, prefer the returned `wait_token`. If no token is available, pass `--from-line` the returned `last_line`. After a send, supply either its token or an explicit cursor; the default cursor can return a previous answer.

### The cursor

A token supplies its stored cursor unless you pass an explicit cursor. Only a line strictly past the cursor counts; a confirmed answer already past it is returned after indexing. The following table applies when no token is supplied.

| Situation | `--from-line` |
|---|---|
| Send returned no token | Its **`last_line`**. |
| First call without a preceding send | Omit it: the wait starts after the session's last user message, so an answer already given is returned. Exception: while the session's compute is not current (e.g. right after a TwiCC restart), it starts at the current last line — pass `--since` an instant before the spawn or the send. |
| Previous wait ended `replied` or `provider_error` | Its **`line_num`**. Its `since_line_num` points before that line and would return it again. |
| Previous wait ended `timeout`, `ended`, `backend_gone`, `wait_failed` or `awaiting_user_input` | Its **`since_line_num`**, except an ignored background answer: use its **`line_num`** to wait for the next answer. |

`--since INSTANT` — the same cursor as an ISO 8601 instant, when you have a time and not a line, or one moment for several sessions (a line number means a different place in each): the cursor goes just before the first line stamped strictly after it, so that line counts. A line with no timestamp is not a boundary, and such a line that sits before the boundary is not re-scanned, even if it was written after the instant. A timestamp going backwards can only move the cursor earlier, never past a line. Mutually exclusive with `--from-line`. Accepts `2026-09-19T05:38:20+00:00` (the format `messages` returns), `2026-09-19 05:38:20`, or a bare date (its midnight). **No offset means UTC.** An instant older than the session is not an error: the cursor goes just before its first stamped line, which counts.

To continue after a concluded logical turn, pass its `logical_turn_id` as `--after-turn-id`. Pass `resume_from_line` as `--from-line` and omit the old token. Use these fields within the same transcript numbering. This also skips turns that wrote no reply line.

### Other options and limits

- `--wait-timeout` (default 300 s) — caps the wait. An idle session with no answer past the cursor ends with `ended`, but only after a ~5 s flush window: below that, the wait can only report `timeout`.
- `--no-reply-text` — drop the answer's `text` from the result.
- `--wait-background` — a final message read while background work runs behind the agent (`background_work_in_progress` not `null`: a subagent, background shell, Monitor, workflow, scheduled wake-up or goal) does not count; the first confirmed logical answer read once that work has ended is the answer. A wait started or resumed after the work ended therefore counts the final messages already written. An idle agent with that work still running keeps the wait open; once a final message was ignored, an alive idle agent keeps it open until the next one comes, however late; a dead agent ends it (`ended`, carrying the ignored answer). Claude Code reopens a turn when a background shell ends. Codex answers after a process ends only if the agent waited for it within its turn: a process it left running on purpose brings no new answer, so such a wait ends in `timeout` with the last answer attached. On `timeout`, the last ignored final message comes back (`line_num`, `text` unless `--no-reply-text`) with the current `background_work_in_progress`; to wait for the next answer, resume with `--from-line <its line_num> --wait-background` (from that `line_num`, not `since_line_num`). A pending request still ends the wait at once and carries no ignored final message: resuming from its `since_line_num` re-reads the final messages already written.
- A session just spawned, with no indexed transcript yet, is waited on from line 0 (or `--from-line`); `--since` does not apply to it.
- `session self wait-reply` is refused (exit 1): your own answer cannot come while you wait.
- `--since` exists here and on `sessions wait-reply`; `--from-line` only here. The sending commands read their cursor server-side.

### An ephemeral id

The id of an ephemeral run created by an agent (skill: `twicc-create-session`, file `ephemeral.md`) has no transcript and no session row. TwiCC keeps the result of the run in memory **for 1 hour** after the run ends: at most 100 results, all lost on a backend restart.

- The wait returns the kept result, or waits for the end of a live run. An ended run answers at once, and again on each wait while TwiCC keeps it.
- Valid `--wait-token`, `--after-turn-id`, `--from-line` and `--since` values are ignored. The checks listed under exit code `1` still apply: an invalid value or combination is refused. `--wait-background` has no effect.
- The `reply` has `line_num: null` and `since_line_num: null`. `outcome` is `replied` (a final text), `ended` (no text, a stopped run, or a result lost during the wait), `provider_error` (the message is in `error`, not `text`), `timeout`, `backend_gone` or `wait_failed`. Never `awaiting_user_input`: TwiCC resolves every request of the run at once.
- After 1 hour, after a backend restart, or with no live backend, the id is unknown: exit `1`, session not found. The id of an ephemeral session started from the UI is always unknown here.

## Output format

`{"session_id": ..., "reply": {...}}`. The `reply` block is the one `--wait-reply` returns: `outcome`, `line_num`, `is_final`, `since_line_num`, `waited_seconds`, `text` (unless `--no-reply-text`), `error` (on `wait_failed`).

An identified logical turn carries `logical_turn_id`. A concluded turn also carries `resume_from_line`. A live blocking request carries `request_id` when available. Read `pending-requests` for the current state. After resolution, reuse the receipt to continue waiting for that input.

With `--wait-background`, a `timeout` that ignored a final message carries the last one (`line_num`, `is_final`, `text`) plus `background_work_in_progress`, what still ran at the deadline. Use `resume_from_line` without the old token to wait for the next answer:

```json
{"session_id": "4a8352fb-...", "reply": {"outcome": "timeout", "line_num": 42, "resume_from_line": 42, "is_final": true, "since_line_num": 30, "waited_seconds": 120.0, "text": "done", "background_work_in_progress": {"subagents": 0, "shells": 1, "monitors": 0, "scheduled_wakeup_at": null, "goal": false}}}
```

`outcome`:

- `replied` — the message closing the turn arrived.
- `awaiting_user_input` — a pending request: read it with `pending-requests`, answer it with `answer-questions` if it is a question (file: `questions.md`).
- `provider_error` — the turn stopped on an error: the provider refused it (quota, outage, login), or the agent process crashed.
- `ended` — the turn is over and nothing closed it: an interruption, a stop, an empty answer.
- `timeout`, `backend_gone`, `wait_failed`.

No flag chooses between an answer and a pending request, and a block is an `outcome`, never a separate field. A current pending request takes priority over an intermediate answer.

### Exit codes

- `0` — answered or blocked. So `$TWICC session <ID> wait-reply && …` chains.
- `5` — neither came: `timeout`, `ended` or `provider_error`.
- `2` — TwiCC stopped.
- `1` — a local refusal: bad `--from-line` or `--since`, both passed, `--after-turn-id` without `--from-line` or with `--wait-token`, `--wait-timeout` not > 0, no session, no live process and no kept ephemeral run for the id, or the wait itself broke. Read it before retrying.


## Examples

```bash
$TWICC session 4a8352fb-... wait-reply --wait-token 01a0c4d2-0000-7000-8000-000000000001 --wait-timeout 120
# → {"session_id":"4a8352fb-...","reply":{"outcome":"replied","line_num":42,...,"text":"done"}}
$TWICC session 4a8352fb-... wait-reply --from-line 42 --wait-timeout 60
# Resumes past the answer just read: only a later line counts.
$TWICC session 4a8352fb-... wait-reply --since 2026-09-19T05:38:20+00:00
# Anything said after that moment, without knowing a line number.
$TWICC session 4a8352fb-... wait-reply --wait-background --wait-timeout 300
# The first answer read once the background work has ended.
```

## Related commands

- `$TWICC session <ID> messages` — read the answer by hand. File: `messages.md`.
- `$TWICC session <ID> pending-requests` / `answer-questions` — the `awaiting_user_input` outcome. File: `questions.md`.
- `$TWICC sessions wait-reply` — several sessions, one budget for the batch. Skill: `twicc-sessions`.
- `$TWICC send-message <ID> --wait-reply` — send and wait in one call. Skill: `twicc-send-message`.

## How to present results

1. `replied` — give the answer's `text`, or its summary.
2. `awaiting_user_input` — say the session is blocked on a human, then read what it asks (`questions.md`).
3. `timeout` — say the session is still working; keep the token for the same input, or the cursor if no token exists. With `--wait-background`, give the last ignored answer, if any, and what still runs; resume from its `line_num`.
4. Any other outcome — name it and what it means.
