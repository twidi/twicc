# Auto-Deny of Approval Requests in Codex `yolo`

**Date:** 2026-11-23
**Status:** Adversarial spec review passed (4 rounds); awaiting user review before the implementation plan.
**Scope:** Codex agents in the `yolo` permission mode.
**Extends:** [`2026-10-08-bypass-approval-auto-deny-spec.md`](2026-10-08-bypass-approval-auto-deny-spec.md) (the Claude rule). Its section 2.3 ("Codex: out of scope") is out of date: Codex changed after that spec (section 2.1).

## 1. Goal

`yolo` is the Codex equivalent of Claude `bypassPermissions`.
The user starts the agent and expects it to work to the end without interruption.

Since Codex `0.168.0`, Codex in `yolo` asks for approval before some dangerous commands (for example `rm -f`).
TwiCC then waits for a human with no time limit, and the session stays blocked.

TwiCC must apply the Claude rule to these requests:

- The backend denies the request automatically after **120 seconds** without an answer.
- The agent **continues its turn**. The deny never stops the agent.
- The agent receives the same English message as Claude: the deny is automatic, the action looked dangerous, and it must find another way.
- The backend owns the timer. It works when no frontend is connected.
- The form, the CLI/MCP output and the timeline show the deadline, as they do for Claude.

## 2. Verified facts

All facts below were verified on 2026-11-23, in the Codex source (`~/dev/codex`: tag `rust-v0.170.0`, the vendored version, and `main` at `748ab55ca7`, which behaves the same for every point below), in the TwiCC SDK logs, and with a spike on the real binary of the vendored version (`rust-v0.170.0`, model `gpt-6-luna`, effort `low`, throwaway `CODEX_HOME`).

### 2.1 Why `yolo` now asks

- TwiCC `yolo` uses a `granular` approval policy with `sandbox_approval = false` (`_YOLO_APPROVAL` in `src/twicc/providers/codex/permission_modes.py`). The reason is MCP elicitations; see the comment there.
- Codex commit `86b2eca691` (PR #59120, first stable release `rust-v0.168.0`) changed the exec policy: with this policy, a command that matches the dangerous-command heuristic (`rm -f`, …) now **asks for approval**.
  Before, Codex rejected it itself, and the model received `rm -f style commands are not permitted. Use a safer approach`.
- No other TwiCC policy restores the old behavior without breaking MCP elicitations.
- The request is `item/commandExecution/requestApproval` with `availableDecisions: ["accept","cancel"]` and no `reason`.

### 2.2 `decline` keeps the agent working

- `decline` is absent from `availableDecisions`, but Codex accepts it: the app-server does not compare the decision with that list.
- Production evidence: session `01a1eb03-1c35-7c62-ab9d-21450bd95bf9`, 2026-11-23 13:03:24 UTC. The user clicked "Deny" (TwiCC sends `decline`). The model received `Rejected("rejected by user")`, continued its turn and committed its work.
- `cancel` (`Abort`) interrupts the turn (`turn_aborted`). It is therefore never the auto-deny value.

### 2.3 A deny cannot carry a reason

- The v2 response has one field: `decision`. `decline` has no payload.
- The app-server converts `decline` to the fixed core rejection `"rejected by user"` (`bespoke_event_handling.rs`).
- The model then sees only `exec command rejected by user` (or an equivalent error inside a code-mode script).

### 2.4 The reason goes through `thread/inject_items`

- `thread/inject_items` with a `developer`-role message, sent while the turn is active, goes into the same pending-input queue as `turn/steer`. Codex reads it at its next model request (`inject_client_response_items`, `core/src/session/inject.rs`).
  When the turn is already finishing, Codex records the message in the history instead. The model reads it at the next turn.
- Spike results, same task ("step 1 `rm -f`; step 2 `ls`; then explain step 1 and its cause"):

| Variant | Turn continues | Step 2 done | Model's explanation |
| --- | --- | --- | --- |
| `decline` only | Yes | Yes | "rejected… I can't determine more specific details" |
| `decline` + inject (`developer`) | Yes | Yes | "rejected by the approval system as potentially dangerous, and approval timed out. I did not retry it." |
| `decline` + `turn/steer` | Yes | **No** | The model read the reason as a new user instruction and stopped step 2. |

- The injected message lands in the rollout right after the tool output, before the next model call.
- `turn/steer` is rejected: it is a user message, which changes the model's behavior and shows in the conversation as if the user wrote it.
- Codex refuses `thread/inject_items` on a **multi-agent v2 sub-agent** thread: "direct app-server input is not allowed for multi-agent v2 sub-agents" (`ensure_direct_input_allowed`, `codex-rs/app-server/src/request_processors/thread_input.rs`).
  Most current models use multi-agent v2. Production shows a dangerous-command approval from such a sub-agent (SDK log of session `01a1eb03-…`, 2026-11-23 12:14:15 UTC).
  For these threads, no direct channel exists: the sub-agent gets the `decline` alone.

### 2.5 Constraint: the reason cannot be sent from inside the approval wait

The vendored SDK has one thread that reads the app-server output. That thread runs the approval handler and waits for its answer (`_reader_loop` in `src/openai_codex/client.py`).
While the handler waits, no RPC response can be read. An RPC sent and awaited during the wait never returns: the SDK request has no timeout, so the session's transport deadlocks. The spike observed it, stopped by its own 30-second limit.
The reason must therefore be sent **without waiting for it inside the approval handler**. In the spike, the inject was started as a background task and the `decline` was returned at once. Both arrived, in either order, and the result above held.

The same reader thread handles one server request at a time, for every thread of the app-server process. A second approval reaches TwiCC only after the first one is answered.

### 2.6 Code mode hides the per-command label

Current models run in code mode: the model writes a script, and the script calls `exec_command` / `apply_patch`.
The rollout keeps only the outer script call, never the nested calls.
TwiCC stores its refusal label (`User denied this action`) under the approval's item id, which is a nested call id. The compute looks labels up by the call ids of the rollout, so it never finds this one.
In code mode, the user therefore sees the script's error output (`Script error: … Rejected("rejected by user")`), not the TwiCC label. This is the case today for a manual Deny too.

## 3. Scope

### 3.1 What is armed

A request is armed when all conditions are true:

- the method is `item/commandExecution/requestApproval` or `item/fileChange/requestApproval`;
- the session's Codex mode is `yolo` (see "Which mode applies" below);
- the project is not untrusted at the time of the request (live read, as for Claude).

**Which mode applies: the session's Codex mode.** It is the last mode, after the trust clamp, that TwiCC sent to Codex for the session's main thread: the last `turn/start` override, else the `thread/start` / `thread/resume` policy.

- Codex keeps that policy for later turns, including the turns that Codex runs itself (goal continuations), which TwiCC never opens.
- Requests from sub-agent threads use the same mode. A sub-agent belongs to the session, and the session's mode is the user's current choice.

Why not the settings bundle: a settings change during a turn updates the bundle at once, but Codex keeps the policy of the running turn.
Example: a turn opened in `auto` that switches to `yolo` mid-turn still produces `auto` requests. They are not armed, and they wait for the human as in `auto`.

Why not the sub-agent's own policy: TwiCC cannot know it reliably.
- Codex gives a sub-agent the policy of the turn that spawns it, and replaces it with the policy of the turn that reloads it (`codex-rs/core/src/agent/child_config.rs`: "Spawn and reload share live runtime policy").
- A reload happens on any message to a closed or cold-restored sub-agent, and every agent restart in TwiCC starts a new app-server.
- A nested sub-agent gets the policy of the sub-agent that spawned it, which TwiCC does not see.

Accepted limitation: after a mode change, a sub-agent can still run with its previous policy until Codex reloads it. Its requests then follow the session's Codex mode, not the sub-agent's policy. Example: a sub-agent spawned in `auto` keeps asking in `auto` after the session switches to `yolo`; its requests are armed.

The two methods are the Codex actions that `decline` refuses while the turn continues.
`fileChange` was not seen in `yolo`; it is armed because its `decline` has the same meaning (`"rejected by user"`, the turn continues).

The session's Codex mode is read **once**, when the request reaches TwiCC. The 120 s also start then (section 4).
A mode change during the wait does not arm, disarm or move the timer (same rule as Claude).

### 3.2 What always waits for the human

| Request | Why |
| --- | --- |
| `item/permissions/requestApproval` | A request for more permissions, not a safety check on an action. |
| MCP elicitations (`mcpToolCall`, `elicitationForm`, `elicitationUrl`) | A server asks the user for data or a decision. `yolo` already auto-approves MCP tool calls. |
| `item/tool/requestUserInput` | A question to the user. |
| `autoReviewDenial`, `planImplementation` | TwiCC-owned prompts that ask the user for a decision. |
| Any request in another permission mode | The user chose to be asked. |

The existing short-circuits run first and do not change: the `yolo` MCP tool-call auto-approval and the work-dir auto-approval.
The MCP tool-call auto-approval keeps reading the settings bundle, not the session's Codex mode. This spec does not change it.

## 4. Behavior

1. Codex, in `yolo`, sends an armed request (section 3.1).
2. TwiCC registers the pending request with a deadline: `auto_deny_at = created_at + 120`.
3. The form shows the request with the remaining time.
4. The user answers before the deadline: the normal path applies, and the timer stops.
5. Nobody answers before the deadline:
   1. TwiCC answers `decline`. Codex refuses the action and the turn continues.
   2. TwiCC sends the deny message (section 4.1) to Codex as a `developer`-role message with `thread/inject_items`.
      - The target is the thread named by the request (`threadId`), which is not always the session's main thread.
      - The send never runs inside the approval wait (section 2.5).
      - For a main-thread request, TwiCC sends it only when no soft interrupt happened since Codex created the request (the request's start time, not its arrival in TwiCC: requests can wait in the SDK pipe behind another one, section 2.5).
      - A soft interrupt stops only the main thread's turn: Codex does not cascade it to sub-agent threads. A sub-agent request therefore gets the inject whatever the state of the main turn (section 6).
      - A kill cancels the wait itself, so no auto-deny and no inject follow (section 6).
   3. The model reads the message before its next action and continues its work.
      A multi-agent v2 sub-agent refuses the inject (section 2.4). It continues with the `decline` alone.
6. The request leaves the process state. The form disappears on every connected client.
   The timeline records the wait as auto-denied (existing Claude path).
   The injected message is not shown in the conversation.
   The refused action shows as described in section 5.3.

### 4.1 Deny message

The same text as Claude: `AUTO_DENY_MESSAGE` in `src/twicc/agent/auto_deny.py`.

```text
The user did not answer this permission request within 2 minutes, so TwiCC denied it automatically. The action looked potentially dangerous (for example an `rm` with `-f` or `-r`, a path built from a variable, or another reason). Do not retry it as is: find another way to reach your goal, or explain to the user what you need.
```

### 4.2 When the message cannot be sent

The `decline` alone keeps the agent working (section 2.2). If the inject fails, TwiCC logs it and does nothing else: no retry, no other channel, no error shown to the user.
The refusal for a multi-agent v2 sub-agent is expected: it is not logged as a warning.

## 5. Design

### 5.1 What is reused as is

The Claude feature already built the provider-agnostic parts. They apply to Codex without change:

- the timer in `BaseAgent._await_pending_request(…, auto_deny_response=…)`, its wall-clock deadline and its suspend-safe checks;
- `PendingRequest.auto_deny_at` and `auto_deny_in_seconds` in the process-state payload;
- the countdown, the `Auto-denying…` state and the answer lock in the shared `PendingRequestForm.vue`;
- the CLI/MCP `pending-requests` keys and the `session.concluded` event field (two documentation files name only Claude; section 7);
- the timeline: `auto_deny_armed`, the `auto_denied` reason and `auto_deny_after`.

### 5.2 Codex arming and deny (`CodexAgent`)

- The Codex approval handler applies the rule of section 3.1 and passes `{"decision": "decline"}` as the deny value.
- After an auto-deny, the agent starts the inject of section 4 as a separate task. The approval handler returns `decline` without waiting for that task.
- The inject uses `thread/inject_items` with a `developer` role and the request's thread id. The existing wrapper (`TwiccAsyncThread.inject_user_message` in `src/twicc/providers/codex/sdk_wrappers.py`) sends only a `user` message to its own thread, so it must accept both.

### 5.3 What the user sees for the refused action

Today a `decline` records `User denied this action` (`backend.codex.actionDenied`) for the refused item. The compute shows it as the tool's error when the item has its own result line.
After an auto-deny, the agent records a distinct, translated label instead: TwiCC denied the action automatically after the delay. Exception: after a main-thread soft interrupt, the interrupt label applies (section 6).

The label shows only where today's label shows: a command or file change with its own result line, in the session's main thread.
In code mode (current models) and in sub-agent sessions, the user sees the script's error output instead (section 2.6). This gap exists today for a manual Deny. This spec does not close it.
The form countdown, the `Auto-denying…` state and the timeline entry give the visible signal in every case.

### 5.4 Tooltip wording

The countdown tooltip says "Bypass permissions mode: …" (`session.pending.autoDenyHint`). This is wrong for Codex.
The tooltip names the mode of the session's provider: `bypassPermissions` for Claude, `YOLO` for Codex.

### 5.5 Compute

No compute change and no compute version change.
A `developer`-role `response_item` is not a handled item, so the compute already classifies it as `SYSTEM` (shown only in debug mode).
Manual validation confirms it on a new session (section 8.2).

## 6. Edge cases

| Case | Behavior |
| --- | --- |
| The user answers in the same instant as the timer | The first answer wins (existing timer rule). No inject when the user's answer wins. |
| Several approvals | The SDK reads them one at a time (section 2.5). Each armed request gets its own 120 s when it reaches TwiCC, so n armed requests in a row take up to n × 120 s. An unarmed request (for example an MCP elicitation) in front of an armed one blocks it until the human answers. Accepted limitation. |
| Agent kill during the wait | The pending Future is cancelled (existing path). No `decline` from the timer, no inject. |
| Soft interrupt (Interrupt button) during the wait of a main-thread request | The pending Future is not cancelled today, so the timer still fires and answers `decline` to an aborted turn. TwiCC sends no inject: the message would tell the model, at the next turn, that nobody answered, which is false. The auto-deny writes no label of its own and never overwrites an existing one: an item already marked "User interrupted the turn" keeps that label. A request queued in the pipe at interrupt time was not marked yet, so it gets the interrupt label. The interrupt counts from the moment TwiCC requests it: its `turn/interrupt` RPC cannot complete while the request waits (section 2.5). |
| Soft interrupt during the wait of a sub-agent request | The sub-agent's turn continues (no cascade). The auto-deny and the inject apply as usual. |
| Goal continuation turn (`/goal`) in `yolo` | Codex runs the turn with the thread's stored policy (section 3.1). The request is armed. |
| Sub-agent request after the parent turn has ended | The request follows the session's Codex mode (section 3.1). The inject rule does not depend on the main turn. |
| Sub-agent still on its previous policy after a mode change | Its requests follow the session's Codex mode (accepted limitation, section 3.1). |
| The turn ends between the `decline` and the inject | Codex records the message in the history. The model reads it at the next turn (section 2.4). |
| The inject arrives while the model writes its final answer | Codex treats the pending input as a follow-up and runs one more model request. The agent can add a short message after its final answer. Accepted. |
| A request from a multi-agent v1 sub-agent thread | The inject targets that thread, so the sub-agent that tried the action reads it. |
| A request from a multi-agent v2 sub-agent thread | Codex refuses the inject. The sub-agent continues with the `decline` alone (section 2.4). |
| Backend restart | A Codex agent dies with the backend. No pending request survives. |
| No browser connected | The backend timer fires. |
| Mode change during the wait | No effect (section 3.1). |
| Mode change while a sub-agent approval blocks the SDK reader | The new turn's `turn/start` response cannot be read before that approval is answered. The first request of the new turn can then reach TwiCC before the session's Codex mode is updated, and is armed on the previous mode: one request auto-denied after a `yolo` → other mode switch (with its visible countdown), or one request waiting for the human after a switch to `yolo`. Accepted limitation: it needs a pending sub-agent approval, a mode change and a new message at the same time. |
| Codex later adds `decline` to `availableDecisions`, or a reason field | No effect on this rule. A reason field would make the inject unnecessary; that change is a separate decision. |

## 7. Files touched

| File | Change |
| --- | --- |
| `src/twicc/providers/codex/agent/agent.py` | Arming rule, deny value, inject after an auto-deny, auto-deny label. |
| `src/twicc/providers/codex/sdk_wrappers.py` | `thread/inject_items` wrapper accepts a `developer` role and a target thread. |
| `frontend/src/components/message/PendingRequestForm.vue` | Provider-aware tooltip. |
| `frontend/src/i18n/locales/*.json` | Tooltip wording per provider; Codex auto-deny label. |
| `SKILLS-AND-CLI.md`, `src/twicc/agent/plugin/twicc/skills/twicc-session/questions.md` | The deadline keys are described as "a dangerous action in Claude `bypassPermissions`". Add Codex `yolo`. |
| `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` | Patch version bump (skill file change). |

The Claude spec stays unchanged: it is a historical document.

No database model change and no migration.

## 8. Testing

### 8.1 Automated

- The arming rule: armed for the two methods when the session's Codex mode is `yolo` (main thread, goal continuation, sub-agent) in a trusted project; never armed for the requests of section 3.2, when the session's Codex mode is another mode (also when the settings bundle already says `yolo`), or in an untrusted project.
- An auto-deny returns `decline` and starts the inject on the request's thread; the approval handler does not wait for the inject.
- A user answer before the deadline starts no inject.
- An auto-deny of a main-thread request after a soft interrupt starts no inject and ends with the interrupt label, also when the interrupt RPC has not returned yet, and also for a request created before the interrupt that reaches TwiCC after it.
- An auto-deny of a sub-agent request after a main-thread soft interrupt still starts the inject.
- An inject failure is logged and changes nothing else; the v2 sub-agent refusal is not a warning.
- The auto-deny label replaces `User denied this action` only for an auto-denied item, except after a main-thread soft interrupt (section 6).

### 8.2 Manual validation

Use the cheapest model (`luna`, effort `low`) and a short timer.

1. A Codex session in `yolo` asks to run `rm -f` on a test file. The form shows the countdown, and the tooltip names `YOLO`.
2. Nobody answers. The form disappears. The timeline shows the wait as auto-denied. The agent continues its turn and says that the action was denied automatically. With `luna` (code mode), the refused command shows the script error, not the label (section 5.3).
3. The injected message is not visible in the conversation (debug mode off).
4. The same test with the browser closed during the wait: the agent continues.
5. An answer before the deadline behaves as today.
6. The same request in `auto` mode shows no countdown and waits.
