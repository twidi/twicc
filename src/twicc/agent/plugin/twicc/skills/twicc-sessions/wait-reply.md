# `sessions wait-reply` — block until several sessions conclude

The plural of `session <ID> wait-reply`: one loop polls them all. MCP tool: `mcp__twicc__sessions_wait_reply`. Read `SKILL.md` first: it resolves `$TWICC`.

## Usage

Managed sessions use **confirmed logical completion**, with an initial **one-second** confirmation interval. New root activity, pending delivery, or an assistant hold cancels confirmation. A pending request takes priority over an intermediate answer. The result contains the **last relevant answer** from the selected logical interval, after indexing. Background shells do not extend ordinary confirmation; explicit `--wait-background` preserves its separate waiting rule. Historical sessions without a logical interval retain transcript waiting.

Accepted creates and sends can return `wait_token`. **Prefer `session <ID> wait-reply --wait-token <TOKEN>` when the token is available.** It selects that accepted input.

Without an explicit cursor, the token uses its stored admission cursor. Explicit `--from-line` or `--since` remains a strict answer boundary. Invalid, rejected, or cross-session tokens return `wait_failed`. Several inputs can share one logical interval. A token identifies acceptance, not guaranteed provider processing of each queued input.

After an ordinary timeout, reuse the same token to wait for the same input. To wait for a later answer after a consumed or ignored answer, omit the old token and use that answer's `line_num` as `--from-line`; repeat `--wait-background` if needed.

```bash
$TWICC sessions wait-reply [SESSION_ID...] [--since INSTANT] [--wait-first|--wait-all] [--wait-timeout N] [--no-reply-text] [--wait-background] [FILTERS]
```

For sessions **nobody just messaged**: spawned earlier, steered from the UI, messaged by someone else — or messaged by you with `send-messages` without `--wait-reply` (prefer a singular wait per returned token; for one cursor-based batch, pass `--since` an instant taken before the send). When you send the messages yourself, use `send-messages --wait-reply`: it reads each cursor server-side. **After a send without `--wait-reply`, supply its token or an explicit cursor.** This plural command accepts no tokens; the singular command accepts one token per call.

- **One budget covers the batch**: it costs one wall-clock wait, not N.
- Each session concludes the same two ways the singular does: an answer, or a **pending request** only a human can clear. A current pending request takes priority over an intermediate answer.
- `--wait-all` (default) waits for every one; `--wait-first` stops at the first to conclude, leaving the rest `outcome: pending`. A session whose turn crashed or was refused never ends a `--wait-first` batch.
- `--wait-timeout` (default 300 s) — the budget for the whole batch.
- `--no-reply-text` — drop each answer's `text`; `line_num` stays.
- `--wait-background` — per session, a final message read while background work runs behind the agent (`background_work_in_progress` not `null`: a subagent, background shell, Monitor, workflow, scheduled wake-up or goal) does not count; the first confirmed logical answer read once that work has ended is the answer. A wait started or resumed after the work ended therefore counts the final messages already written. An idle agent with that work still running keeps the wait open; once a final message was ignored, an alive idle agent keeps it open until the next one comes, however late; a dead agent ends it (`ended`, carrying the ignored answer). Claude Code reopens a turn when a background shell ends. Codex answers after a process ends only if the agent waited for it within its turn: a process it left running on purpose brings no new answer, so such a wait ends in `timeout` with the last answer attached. On `timeout` or `pending`, the last ignored final message comes back (`line_num`, `text` unless `--no-reply-text`) with the current `background_work_in_progress`; to wait for the next answer, resume with `session <ID> wait-reply --from-line <its line_num> --wait-background` (from that `line_num`, not `since_line_num`). A pending request still ends the wait at once and carries no ignored final message: resuming from its `since_line_num` re-reads the final messages already written.
- **A bare call is refused**: at least one id or one filter. A wait with no filter would poll every indexed session until the deadline.

### Selection

Filters: `--project`, `--workspace`, `--provider`, `--state`, `--active`, `--only-hidden`, `--spawned-by`, `--spawn-tree`, `--descendants`, `--siblings` and `--annotation`, with named ids **unioned** on top (never replacing them). Each works as in the listing (file: `list.md`, section "Filters"), with these differences:

- `--include-hidden` and `--include-archived` do not apply. Hidden is always on (orchestration workers are hidden by convention); archived always off (archiving kills the agent). `--only-hidden` still narrows.
- `--state dead` is refused: a session with no process will never speak. `--active` is the shorthand for "wait on everything alive".
- Filters see indexed sessions only: a child spawned seconds ago matches none yet, so **name its id** (from its `create-session` result).
- A barrier on a subset (one phase, one annotation) names only that subset's ids: filters never narrow ids, so a named id outside the subset widens the barrier.

### The cursor

- **Each session starts after its own last user message**, so an answer already given is returned. Exception: while a session's compute is not current (e.g. right after a TwiCC restart), it starts at its current last line — pass `--since` an instant before the spawn or the send.
- `--since` — the cursor as an **ISO 8601 instant** (`2026-09-30T14:05:00+00:00`), translated per session. **No offset means UTC**; a bare date means its midnight UTC. Only a line written strictly after it counts.
- There is no `--from-line`: line 42 is a different place in every transcript, which is why an instant is what addresses a batch.
- `--since` exists on `sessions wait-reply` and `session <ID> wait-reply` only (the singular also takes `--from-line`) — not on `create-session`, `send-message` or `send-messages`, whose `--wait-reply` reads the cursor server-side.
- A named id with a live process but no indexed transcript yet (just spawned) is waited on from line 0; `--since` does not apply to it.

### An ephemeral id

The id of an ephemeral run created by an agent (skill: `twicc-create-session`, file `ephemeral.md`) has no transcript and no session row. No filter selects it: **name it**. TwiCC keeps the result of the run in memory **for 1 hour** after the run ends: at most 100 results, all lost on a backend restart.

- Its block is the one the singular returns for an ephemeral id (skill: `twicc-session`, file `wait-reply.md`): `line_num: null`, `since_line_num: null`, never `awaiting_user_input`. A `provider_error` carries its message in `error`, not `text`.
- A valid `--since` is ignored for it (an invalid one is refused, exit `1`). `--wait-background` has no effect.
- An ended run concludes at once with its kept outcome. A live run concludes when it ends.
- After 1 hour, after a backend restart, or with no live backend, it comes back as `outcome: unknown_session`.

## Output format

`summary` + `results`, one `reply` block per id — the block the singular returns (Skill: `twicc-session`, file `wait-reply.md`).

- A named id with neither a session, a live process nor a kept ephemeral run comes back as `outcome: unknown_session`, carrying only that and `session_id` — none of the four keys every other block has (nothing was waited on) — rather than being dropped.
- A session whose history is unavailable (`unavailable_reason` set on its row, or on its parent's) is not waited on: its reply is its content. It comes back as `outcome: session_unavailable`, with `session_id`, `unavailable_reason` and an `error` message naming it. Final: do not retry.
- `summary` — `total` (every id asked for, unknown ones included), `replied`, `awaiting_user_input`, `concluded`, `all_replied`. `replied` counts `outcome: replied` alone; `concluded` also counts the ones ended on a pending request, so `all_replied` can be `false` with nothing left to wait for.

### Exit codes

- `0` — whatever the outcomes: a per-id verdict does not fit in one code. Branch on `summary.all_replied` or on each `outcome`.
- `1` — a local refusal, before anything is waited on.

## Resuming a timed-out batch

Re-running resumes, except for a session whose compute is not current; `--since <the instant the batch started>` resumes in every case. Per session: hand each block's `since_line_num` to `$TWICC session <ID> wait-reply --from-line`. With `--wait-background`, a re-run counts the final messages already written, the ignored ones included once the work has ended: to wait for the next answer, resume each session carrying an ignored final message from its `line_num` instead.


## Examples

```bash
$TWICC sessions wait-reply --spawned-by self --wait-timeout 300
$TWICC sessions wait-reply abc123 def456 --wait-first
$TWICC sessions wait-reply abc123 def456 --wait-background --wait-timeout 300
$TWICC sessions wait-reply --active --annotation role=implementer --since 2026-09-30T14:05:00+00:00
```

## Related commands

- `$TWICC session <ID> wait-reply` — one session, with `--from-line`. Skill: `twicc-session`.
- `$TWICC send-messages --wait-reply` — send and wait in one call. Skill: `twicc-send-messages`.
- `$TWICC sessions` — preview what the filters select. File: `list.md`.

## How to present results

1. Report `summary`: how many replied, how many are blocked on a human.
2. Per session: `replied` — its `text` or a summary; `awaiting_user_input` — say it is blocked on a human; `pending` / `timeout` — still working (with `--wait-background`, give the last ignored answer, if any, and what still runs).
3. Any other outcome (`unknown_session`, `session_unavailable`, `ended`, `provider_error`, …) — name it and what it means.
