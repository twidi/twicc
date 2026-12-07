# `create-session --wait-reply` — wait for the answer, then follow up

Create the session and wait for its answer in one call, or track and read it later. MCP tool: `mcp__twicc__create_session`. Read `SKILL.md` first: it resolves `$TWICC`.

## Usage

Managed sessions use **confirmed logical completion**, with an initial **one-second** confirmation interval. New root activity, pending delivery, or an assistant hold cancels confirmation. A pending request takes priority over an intermediate answer. The result contains the **last relevant answer** from the selected logical interval, after indexing. Background shells do not extend ordinary confirmation; explicit `--wait-background` preserves its separate waiting rule. Historical sessions without a logical interval retain transcript waiting.

Accepted creates and sends can return `wait_token`. **Prefer `session <ID> wait-reply --wait-token <TOKEN>` when the token is available.** It selects that accepted input.

Without an explicit cursor, the token uses its stored admission cursor. Explicit `--from-line` or `--since` remains a strict answer boundary. Invalid, rejected, or cross-session tokens return `wait_failed`. Several inputs can share one logical interval. A token identifies acceptance, not guaranteed provider processing of each queued input.

After an ordinary timeout, reuse the same token to wait for the same input. To wait for a later answer after a consumed or ignored answer, omit the old token and use that answer's `line_num` as `--from-line`; repeat `--wait-background` if needed.

```bash
$TWICC create-session "<PROMPT>" --wait-reply [--wait-timeout N] [--no-reply-text] [--wait-background]
```

Keeps going after the session is created, until it answers, and adds a `reply` block to the result. One command instead of create, poll, read — and no window in which the answer can slip past you.

- `--no-reply-text` — drops `text`, keeps `line_num`: when you only need the go-ahead, not the payload in your context. The key is **absent**, never `null`.
- `--wait-timeout N` — caps the wait, whatever ends it. Default **300 s**, the ceiling MCP callers are asked to respect; an MCP client may itself give up on a tool silent that long, so over MCP pass a shorter value and come back. From a shell, raise it freely for a long first turn. It cannot be disabled; nothing caps how high you set it.
- `--wait-background` — a final message read while background work runs behind the agent (`background_work_in_progress` not `null`: a subagent, background shell, Monitor, workflow, scheduled wake-up or goal) does not count; the first confirmed logical answer read once that work has ended is the answer. A wait started or resumed after the work ended therefore counts the final messages already written. An idle agent with that work still running keeps the wait open; once a final message was ignored, an alive idle agent keeps it open until the next one comes, however late; a dead agent ends it (`ended`, carrying the ignored answer). Claude Code reopens a turn when a background shell ends. Codex answers after a process ends only if the agent waited for it within its turn: a process it left running on purpose brings no new answer, so such a wait ends in `timeout` with the last answer attached. On `timeout`, the last ignored final message comes back (`line_num`, `text` unless `--no-reply-text`) with the current `background_work_in_progress`; to wait for the next answer, resume with `session <ID> wait-reply --from-line <its line_num> --wait-background` (from that `line_num`, not `since_line_num`). A pending request still ends the wait at once and carries no ignored final message: resuming from its `since_line_num` re-reads the final messages already written.
- `--wait-timeout`, `--no-reply-text` and `--wait-background` require `--wait-reply`: passing them alone is an error, not a no-op.
- A **pending request** (a tool approval or a question, which only a human can clear) ends the wait too, with `outcome: awaiting_user_input`: no line arrives until someone clicks. A current pending request takes priority over an intermediate answer.

## Output format

```json
{"status": "created", "request_uuid": "…", "session_id": "01a0c4d2-…",
 "provider": "claude_code", "project_id": "…",
 "reply": {"outcome": "replied", "line_num": 19, "is_final": true,
           "since_line_num": 0, "waited_seconds": 4.3, "text": "OK"}}
```

`outcome` says what ended the wait:

| `outcome` | Meaning | What `reply` carries |
|---|---|---|
| `replied` | the message closing the turn | that message; with `--wait-background`, the first one read once the background work has ended |
| `awaiting_user_input` | a pending request — a tool approval, or a question you can answer yourself | read it with `session <ID> pending-requests`, then `answer-questions` if it is a question |
| `provider_error` | the turn stopped on an error: the provider refused it (quota, outage, login) — your request was not the problem and retrying now fails the same way — or the agent process crashed | the error line, or the last thing it said |
| `ended` | the turn is over and nothing closed it — an interruption, a stop, an answer whose text was empty, or one whose provider marker is missing (`is_final: null`) | the last thing it said, or `line_num: null` |
| `timeout` | the deadline passed | the last thing it said, if any; resume from `since_line_num`. With `--wait-background`, the last ignored final message, plus `background_work_in_progress` (what still runs); resume from its `line_num` to wait for the next answer |
| `backend_gone` | TwiCC stopped or restarted mid-wait | nothing — the session may well be fine, you just cannot see it from here |
| `wait_failed` | the wait itself broke (a locked DB, a Ctrl-C) — the session is unaffected | nothing, plus an `error` string |

**The exit code never reflects the wait**, only whether the session was created: a script must read `outcome`, not `$?`.

### `awaiting_user_input`

The agent stays blocked until someone clears it. Read it with `$TWICC session <SESSION_ID> pending-requests` (skill: `twicc-session`).

- An entry whose `kind` is `question`: answer it yourself with `answer-questions`. The plain read already carries the question ids and options, so **never pass `--raw` to answer**.
- Anything else is the user's to clear in the UI. `--raw` is how you tell them what it is about: it returns the whole payload, diff included.
- Pass `--no-question-widget` to a session you drive yourself (file: `session-behavior.md`). It does not rule the case out entirely: an MCP server's elicitation reaches that path in every permission mode.

### `timeout`

**Not a failure**: the agent keeps working and the session is intact — only the waiting stopped. Expect it on a worker whose first turn runs long: raise `--wait-timeout`, or take the `session_id` and come back later.

For the same input after an ordinary timeout, prefer `$TWICC session <SESSION_ID> wait-reply --wait-token <TOKEN>` with the create result's token. If no token is available, resume with `$TWICC session <SESSION_ID> wait-reply --from-line <CURSOR>` (skill: `twicc-session`). To wait past a consumed or ignored answer, omit the old token. Pass the `line_num` when the ending consumed a line (`replied`, `provider_error`), the `since_line_num` otherwise. To resume a wait that had `--wait-background`, pass the flag again, and pass the ignored final message's `line_num` when the ending carries one: a wait resumed from `since_line_num` after the work ended counts that message.

### An ephemeral run

With `--ephemeral` (`SKILL.md`, section "Ephemeral runs"), the wait reads the result that TwiCC keeps in memory. There is no transcript.

- The create result has no `wait_token` and no `last_line`. The `reply` has `line_num: null` and `since_line_num: null`.
- `outcome` is `replied` (a final text), `ended` (no text, a stopped run, or a result lost during the wait), `provider_error` (the message is in `error`, not `text`), `timeout`, `backend_gone` or `wait_failed`. Never `awaiting_user_input`: TwiCC resolves every request of the run at once.
- `--wait-background` has no effect: the result always comes after the background work of the run.
- `--no-reply-text` drops `text`. Read it later with `$TWICC session <SESSION_ID> wait-reply`, within 1 hour after the run ends. That wait ignores the token and cursor options.
- After a `timeout`, the run keeps working: wait again with `$TWICC session <SESSION_ID> wait-reply`.
- The "Following up" steps below do not apply: no `send-message`, no `messages`, no row. Only `wait-reply` and `stop` know the id.

## Following up

A `created` status only means the session started and the prompt was handed to the agent; it keeps working in the background.

- **Map spawned work:** `$TWICC topology self` — the full spawned-session tree rooted at your top-level ancestor, with compact process state for every node (skill: `twicc-topology`).
- **Wait for the answer later:** prefer `$TWICC session <SESSION_ID> wait-reply --wait-token <TOKEN>` with the create result's token. For one cursor-based batch, `$TWICC sessions wait-reply <SESSION_ID>...` waits until each child answers or blocks on a pending request (skill: `twicc-sessions`). Each wait starts after the child's last user message, so an answer already given is returned — except while a session's compute is not current (e.g. right after a TwiCC restart): then pass `--since` an instant before the spawn or the send. Exit 0 whatever the outcomes: read `summary.all_replied` and each `outcome`.
- **Continue the conversation:** once at `user_turn`, `$TWICC send-message <SESSION_ID> '<text>'` (skill: `twicc-send-message`). Change settings mid-session with `$TWICC update-session <SESSION_ID> settings ...` (skill: `twicc-update-session`).
- **Let the child talk back:** tell the spawned session, in the prompt, to load the `twicc-send-message` skill and use `send-message parent '<text>'`. `parent` resolves to you via its `spawned_by` link; the reply lands in your own session. Under `--permission-mode dontAsk` / `strict` the child cannot run the `$TWICC` CLI: tell it to use the `mcp__twicc__send_message` tool instead (file: `session-behavior.md`). With the TwiCC MCP server disabled, fetch the child's final message via `$TWICC session <ID> messages --tail 1` instead.

### Check state (snapshot)

Read `process.state` from `$TWICC sessions get <SESSION_ID>` (skill: `twicc-sessions`). `session <ID>` exits 1 until the watcher writes the new session's row.

- `starting` → still booting; retry shortly.
- `assistant_turn` → still working.
- `awaiting_user_input` → blocked on a pending request. Do NOT call `send-message`: it is refused. Read what is asked with `$TWICC session <ID> pending-requests` — **not** `messages`, which does not carry it. A `question` you answer with `answer-questions`; anything else needs the user in the UI.
- `user_turn` → done; fetch the reply with `$TWICC session <ID> messages --tail 1`.
- `dead` → no live process: the turn finished, or the agent stopped. Check `messages --tail 1`:
  - last message from the assistant **with `is_final: true`** → the turn completed; `is_final: false` → it stopped mid-turn; `is_final: null` → undecided: the text is probably the answer, but nothing here proves the turn ended.
  - a trailing **user** message → nothing readable came back.
  - an **empty list** → the last item carries no readable text. Re-read with `--tail 2` and apply the same checks, keeping in mind that "the child's closing message was empty" is a real outcome. Do not widen further: a longer window reaches the previous turn, whose closing message also says `is_final: true`.
  - Read the **last** message and check its field rather than filtering on `--is-final true`: the filter spans the whole session and would hand you a previous turn's answer.

## Examples

```bash
$TWICC create-session --title 'Review last commit' --wait-reply --wait-timeout 120 'Review the last commit and report the risks'
$TWICC create-session --title 'Audit src' --wait-reply --wait-background --wait-timeout 300 'Audit src/ and report the risks'
$TWICC session 01a0c4d2-... wait-reply --wait-token 01a0c4d2-0000-7000-8000-000000000001 --wait-timeout 60
$TWICC session 01a0c4d2-... wait-reply --from-line 19 --wait-timeout 60
# Resumes past the answer read at line 19: only a later line counts.
```

## Related commands

- `$TWICC session <ID> wait-reply` / `pending-requests` / `answer-questions` / `messages` — one session. Skill: `twicc-session`.
- `$TWICC sessions wait-reply` / `sessions get` — several sessions. Skill: `twicc-sessions`.
- `$TWICC send-message <ID> --wait-reply` — send a follow-up and wait. Skill: `twicc-send-message`.

