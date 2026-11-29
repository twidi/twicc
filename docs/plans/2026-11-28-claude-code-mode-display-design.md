# Claude Code "Code Mode" — tool display design

Status: reviewed (PASS, round 3, 2026-11-28).
Scope: display and classification of Claude Code sessions that run in Code Mode, the hybrid live tracking of such sessions, and their resume from TwiCC. Codex code mode is out of scope (see `docs/archives/plans/2026-07-10-codex-code-mode-display-design.md`).

## 1. Problem

Claude Code 2.1.323+ ships an experimental **Code Mode**. The model no longer calls tools one by one. It has two tools only:

- **`REPL`** — input `{code, description?, timeout?}`. `code` is JavaScript run in a persistent VM. Every tool is a JS global (`Bash({...})`, `tools.Edit({...})`), plus helpers (`` $`cmd` ``, `edit()`, `write()`, `file().text()`, `describeTool()`, `searchTools()`).
- **`Poll`** — input `{}`. Returns the events that arrived (script outcomes, status lines).

Without changes, TwiCC renders a Code Mode session like this (worktree instance, probe session `c187ba0c-…`):

- the nested tools already render natively (Grep, Glob, Write with `+N` stats), because the CLI persists them (§3.4);
- every `data-flow-records` line renders as an "Unhandled event" card;
- every `REPL` call renders as a raw "Repl" card whose only result is `(dispatched #N)`;
- every `Poll` call renders as a visible "Poll" card with the raw event XML;
- the nested Bash / Read / Grep / Glob / WebSearch / … cards show an **empty result** (§3.4);
- the synthetic `repl-error-…` REPL pair renders as a second, empty REPL card.

A session started in Code Mode also cannot be resumed by the TwiCC SDK agent (§2.3), and the hybrid live tracking misreads the synthetic lines (§5.6).

## 2. Activation facts (verified on CLI 2.1.332, bundled in claude-agent-sdk 0.2.189)

### 2.1 Opt-in

- Environment variable `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1`. A `0` in any scope wins.
- The CLI ignores it in project settings files. It reads it from the shell environment, from the user `settings.json` `env` block, or from `--settings`.
- First run: a TUI dialog "Code Mode (experimental)" with **"No, start without it"** pre-selected and "Yes, turn on Code Mode". The answer is stored in the global config (`codeModeCaveatsAcceptedV1`, `codeModeAutoModeCaveatAcceptedV1`).
- Status line when on: `Code Mode (experimental) is on · this session can be resumed only with Code Mode on`.
- Code Mode turns off Remote Control, Claude in Chrome and computer use.
- Models: Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.2 and later (the CLI checks version ≥ 5.5, ≥ 5.2 for the Fable family).

### 2.2 Entry points

| Launch | How Code Mode is turned on | Result |
|---|---|---|
| Interactive CLI (TwiCC hybrid mode) | user `settings.json` `env` block, or `--settings` | on (verified through TwiCC's own hybrid launch, §11) |
| Interactive CLI | process environment variable | on, but the TwiCC hybrid launch purges every inherited `CLAUDE_CODE*` variable |
| Non-interactive (`-p`, SDK), new session | process environment variable | **off** (no `repl-mode` line) |
| Non-interactive (`-p`, SDK), new session | `--settings '{"env":{"CLAUDE_CODE_EXPERIMENTAL_CODE_MODE":"1"}}'` | **on** |
| Non-interactive, resume of a Code Mode session | nothing extra | **refused** (§2.3) |
| Non-interactive, resume of a Code Mode session | same `--settings` env block | on |

The public docs say Code Mode works "only in the interactive terminal". The CLI itself points SDK users to the `settings` option (§2.3), and the probes confirmed that it works for new and resumed sessions.

### 2.3 Resume refusals

A non-interactive resume of a Code Mode session without the setting fails before any API call:

```
Failed to resume session: This session was started in Code Mode (experimental), which is off in this run, so it can't be resumed. To resume it, set CLAUDE_CODE_EXPERIMENTAL_CODE_MODE to 1 in the env block of --settings (the Agent SDK's settings option).
```

followed by a `result` message `subtype: error_during_execution`. A session started without Code Mode always resumes without it.

The CLI has other refusal reasons for a Code Mode resume (from the bundled CLI's reason table): an unsupported model ("it only works with Opus 5.5, Sonnet 5.5 and later models"), credentials (API key helper, `ANTHROPIC_AUTH_TOKEN`, custom auth headers), a non-first-party provider, Code Mode turned off by the organization, tool options that leave `REPL` out (`--tools`, `--disallowedTools`, deny rules), a declined first-run dialog. TwiCC cannot fix them; it must show the CLI text (§5.7).

### 2.4 TwiCC launch paths today

- SDK agent (`providers/claude_code/agent/agent.py`): `ClaudeAgentOptions(settings=build_sdk_flag_settings(...))` (inline JSON string). No Code Mode. Resume of a Code Mode session fails (§2.3).
- Hybrid agent (`providers/claude_code/agent/hybrid/launch.py`): interactive CLI with `--settings <inline JSON>` from `build_hooks_settings(...)`. The env purge drops every inherited `CLAUDE_CODE*` variable, so only the user `settings.json` `env` block turns Code Mode on. A resume needs the user to still have it on.

## 3. Observed transcript format

Source: probes on a throwaway project (`/tmp/twicc-codemode-test`): five with the interactive CLI in tmux, three non-interactive runs, one hybrid session through TwiCC itself (Sonnet 5.5, low effort). Every shape below was seen in a real JSONL line (file references in §13).

### 3.1 New top-level line types

| `type` | Content | Seen in |
|---|---|---|
| `repl-mode` | `{"replMode": <bool>, …}` (may also carry `typedEvents`, `cloudsOnly`) | Code Mode sessions. Part of the opening metadata block (line 1, 3 or 5 in the probes, after `custom-title` / `agent-name` when present), re-appended during the session. The CLI reads it **last-wins**. |
| `data-flow-records` | `{"v":1,"records":[...]}` — `{"response_id"}`, `{"response_id","listed"}`, `{"tool_name","tool_use_id","inner_call_index"}` (nested call index inside a REPL id), or `{"tool_name":"REPL"\|"Poll","tool_use_id",…,"no_message":true}`; subagent files add a top-level `agentId` | **every** CLI 2.1.332 session, Code Mode or not |
| `host-row` | `{"ranByToolUseId": <REPL id>, "rowUuid", "block": <tool_use or tool_result block>}` | non-interactive Code Mode only. The nested `tool_use` copy can be written even before the REPL assistant line. |

`tools-used`, `queue-operation`, `file-history-delta`, `cost-state`, `api-request*` already exist and are already SYSTEM.

### 3.2 The REPL call and its first result

```json
{"type":"assistant","message":{"content":[{"type":"tool_use","id":"toolu_01U4…","name":"REPL",
  "input":{"code":"const [a,b] = await Promise.all([$`ls -la`, $`git status --short`]); ({ls:a.output, git:b.output})"}}]}}
```

`description` and `timeout` are optional inputs. Two result shapes, chosen by the CLI from the permission mode:

- **Async** (auto, bypassPermissions): the result arrives at once.
  ```json
  {"type":"user","message":{"content":[{"tool_use_id":"toolu_01U4…","type":"tool_result","content":"(dispatched #2)","is_error":false}]},
   "toolUseResult":{"code":"…","result":"(dispatched #2)","stdout":"","stderr":"","evalId":2,"asyncDispatched":true},
   "detachedToolUseIds":["toolu_01U4…"]}
  ```
  The outcome comes later as an **event** (§3.3).
- **Sync** (default, acceptEdits, plan): the result arrives when the script ends. The content is `<repl-output>`, an optional `<tools-used-before-summary>…</tools-used-before-summary>` line, `<log>…</log>` elements (0..n), an optional `<result>…</result>` or `<error>…</error>`, then `</repl-output>`.
  ```json
  {"type":"user","message":{"content":[{"tool_use_id":"toolu_017v…","type":"tool_result","content":"<repl-output>\n<tools-used-before-summary>Bash, Read</tools-used-before-summary>\n<result>sam. 28 nov 2026 19:40:32 CET\n</result>\n</repl-output>","is_error":false}]},
   "toolUseResult":{"code":"…","result":"sam. 28 nov 2026 19:40:32 CET\n","stdout":"","stderr":"","toolsUsed":["Bash","Read"]}}
  ```

`evalId` numbering restarts at 1 after a resume (new VM). A subagent shares the parent's VM numbering but has its own transcript.

### 3.3 Script outcome events

Grammar (one element per event; attribute order as observed):

```
<event nonce="…" kind="repl-eval" at="<ISO>" eval="<N>" ms="<duration>" status="settled">
<log>…</log>            (0..n, in order)
<result>…</result>      (0..1)
<error>…</error>        (0..1)
</event>
<event nonce="…" kind="repl-status" at="<ISO>" pending="1">no output yet — 1 eval pending: #2 running for 0s. Poll again to keep waiting.</event>
```

`&`, `<`, `>` inside bodies are escaped as `&amp;`, `&lt;`, `&gt;`. Events reach the transcript in two carriers, and each `repl-eval` event appears exactly once:

- **`Poll` tool_result** — `content` is a string: a `<system>authentic event nonces …</system>` line, an optional `<tools-used-before-summary>…</tools-used-before-summary>` line, then the events. `"(no pending events)"` when empty. `toolUseResult` = `{content, eventCount, remainingWakeCount, toolsUsed?, provenance?}`.
- **`poll_events` attachment** with a non-empty `envelopes` array (one event string per entry), `toolsUsed`, and an optional `media` array aligned with `envelopes` (each entry a list of `{"type":"image","source":{"type":"base64",…}}` blocks — the bytes of an image the script read). The other `poll_events` attachments (`deliveredVia: "poll_tool"`, empty `envelopes`) only announce a Poll delivery and carry nothing.

In the probes, no carrier held two `repl-eval` events (one held a `repl-eval` and a `repl-status`). The CLI documents that events arriving close together are delivered together, so two `repl-eval` events in one carrier are possible (two scripts ending at once).

`queue-operation` lines also copy the event text. They are bookkeeping and stay SYSTEM.

Observed outcomes: success (`<result>`), thrown error (`<error>ShellError: …`), script timeout (`<error>Error: REPL execution timed out after 30000ms …`), declined permission, user interrupt (`<error>The user interrupted this script …`, delivered after the `[Request interrupted by user]` marker).

### 3.4 Synthetic nested pairs

When a script's outcome is written (async: after the event carrier; sync: after the REPL result), the CLI writes one assistant/user pair per tool the script called, in call order. `queued_command` attachments may interleave with them.

```json
{"type":"assistant","isVirtual":true,"madeBy":"other","message":{"id":"<uuid>","model":"<synthetic>","usage":{…all zero…},
  "content":[{"type":"tool_use","id":"repl_5ebd1d0e-…","name":"Bash","input":{"command":"ls -la"}}]}}
{"type":"user","isVirtual":true,"turnCompanion":true,"message":{"content":[{"type":"tool_result","tool_use_id":"repl_5ebd1d0e-…","content":"","is_error":false}]},
  "toolUseResult":{"stdout":"total 516\n…","stderr":"","interrupted":false,"isImage":false,"noOutputExpected":false}}
```

- Every synthetic line carries `isVirtual: true`.
- Ids: `repl_<uuid>` in the interactive CLI, `toolu_cc_<32 hex>` in non-interactive runs.
- Names: the real tool names (`Bash`, `Read`, `Edit`, `Write`, `Grep`, `Glob`, `WebSearch`, `Agent`, `Monitor`, `NotebookEdit`, `AskUserQuestion`, `EnterPlanMode`, `ExitPlanMode`, MCP tools, …) **and** the helper `describeTool` (`{"name"}`); `searchTools` is expected to follow the same rule.
- Helpers map to tools: `` $`…` `` → `Bash` (`timeout` in the input when set), `file().text()` → `Read`, `edit()` → `Edit` (`replace_all` in the input), `write()` → `Write`.
- `toolUseResult` is the full native one (`structuredPatch`, `originalFile`, `agentId`, `taskId`, …). TwiCC already reads it for Edit/Write stats and diffs, agent links, the Monitor task map.
- **`content` is empty** (`""`) on success. A non-interactive run writes `"This call finished. Its result was not saved."` in the live `host-row` copy, then `""` in the synthetic pair. Error results keep a native error text (`"Exit code 1"`, `"Exit code 143\nCommand timed out after 2s"`, `"The user doesn't want to proceed …"`).
- `ExitPlanMode` has an empty input `{}`; the plan is in `toolUseResult.plan` / `toolUseResult.filePath`.
- A Read of an image has a placeholder in `toolUseResult.file.base64` (`"[108 base64 chars — image bytes moved to the REPL result …]"`); dimensions are in `toolUseResult.file.dimensions`; the bytes are in the event's `media` (§3.3).
- Task notifications (Agent, Monitor) reference the nested id: `<tool-use-id>repl_…</tool-use-id>`.

A failed script can also get a synthetic **`REPL`** pair with id `repl-error-<uuid>`, input `{}`, `is_error: true`, content = the first error line, `toolUseResult` = `{"error": …}`. Seen after a ShellError and a timeout; absent after an interrupt and a declined question. It duplicates the outcome event.

### 3.5 Live behaviour

- The nested pairs are written **only when the script ends**. While a script runs (a long build, a pending AskUserQuestion, a subagent), the transcript shows the REPL call and nothing else. (Non-interactive runs also write `host-row` copies live.)
- Consequence: a task notification for a nested call (an async Agent that ends, a Monitor event, a background Bash that ends) can be written **before** the synthetic `tool_use` it references, when the script keeps running after it launched that call.
- Hooks see nested calls under their own names and ids: `PreToolUse` / `PostToolUse` carry `tool_name: "Bash"`, `tool_use_id: "repl_…"`; `PermissionRequest` carries `tool_name: "Bash"` / `"AskUserQuestion"` and the real `tool_input` (no `tool_use_id`). The REPL itself also gets `PreToolUse` / `PostToolUse` (`tool_response` = `{code, result, stdout, stderr, toolsUsed}`).
- Nested permission prompts happen in every mode that prompts for that tool, async modes included: a nested AskUserQuestion prompted in bypassPermissions (probe `4d0e…`).
- Subagents run in Code Mode too, same format, in their own `subagents/agent-*.jsonl`; their lines carry the **parent's** `sessionId`. The `.meta.json` sidecar carries `toolUseId` (nested id) and `enclosingToolUseId` (REPL id).
- The task tools (`TaskCreate`…) are absent unless `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` (the TwiCC SDK agent sets it; the hybrid launch does not). When present they are nested tools like any other.

## 4. Goals and non-goals

Goals:

1. Every nested tool renders like its direct counterpart: same header, summary, input and **result** (no empty results), including results that land before their call (§3.5).
2. The `REPL` call renders as one readable card: "Run code" header, the model's `description` (or the first code line) as summary, the JavaScript as input, the script outcome (logs, value or error, images) as result, a spinner while the script runs.
3. `Poll`, `repl-error-…`, `repl-mode`, `data-flow-records`, `host-row` lines are invisible outside debug mode.
4. Hybrid live tracking stays right: synthetic lines neither reopen a turn nor wipe the pending GUI prompts of other scripts.
5. A Code Mode session resumes from TwiCC, in SDK mode and in hybrid mode; a resume refused by the CLI shows the CLI's reason.
6. Zero change for non-Code-Mode sessions, except the three new SYSTEM line types (which fix the "Unhandled event" cards of every CLI 2.1.332 session).

Non-goals:

- Parsing the JavaScript. The CLI persists every nested call (§3.4), so the Codex static extractor (`parseCodeModeScript.js`, `code_mode_script.py`) is not needed. See §9.
- Showing nested calls live while a script runs (the interactive transcript has no live trace).
- Turning Code Mode on for new SDK sessions (§10, open question).
- Grouping nested cards visually under their REPL card.
- Constraining the model picker of a Code Mode session (the CLI refusal is shown instead, §5.7).

## 5. Backend design (`src/twicc/providers/claude_code/`, plus one generic hook)

Shared rules for every step below:

- A **synthetic line** is a line with `isVirtual: true`. A **nested id** starts with `repl_` or `toolu_cc_`. Both conditions are required to rewrite a nested result.
- Every per-session map is keyed by the TwiCC `session_id` **parameter** of the compute hooks, never by `parsed_json['sessionId']` (subagent lines carry the parent's `sessionId`; `_transform_inline_provider` already reassigns a local `session_id` from the line in its Monitor branches — the new code must not use that local). *Later change: the Monitor map now uses the parameter too, and those reassignments are gone.*
- Every rewrite keeps the original in `twiccOriginalContent` / `twiccOriginalEntry`, sets a marker, and is idempotent: a recompute runs `transform_inline` on the stored, already-rewritten content (`compute_base.py`, recompute path), so a marked line is left as is (only the maps are fed from it).

### 5.1 Line classification (`compute.py`, `compute_item_kind`)

- Add `repl-mode`, `data-flow-records`, `host-row` to the SYSTEM top-level type list.
- An assistant line whose `tool_use` blocks are all named `Poll`, or all have an id starting with `repl-error-`, is SYSTEM. (Their result lines are tool_result lines, already DEBUG_ONLY.)
- Bump `CLAUDE_CODE_COMPUTE_VERSION` (`src/twicc/settings.py`): classification, rewrites and links change. *Owner decision (2026-11-29): no bump. No stored session runs in Code Mode, and new system line types follow the unversioned rule of `compute_item_kind`; already stored lines keep their shape until a recompute made for another reason.*

### 5.2 Runtime fields (`compute.py`, `extract_runtime_fields`)

Ignore `message.model == "<synthetic>"`. Today the last seen model wins (batch and live) and is written to `Session.model`; a slice ending on synthetic pairs would set the session model to `<synthetic>`. Cost is already safe (zero-usage lines are skipped).

### 5.3 Nested result content (`compute.py`, `_transform_inline_provider`)

**Name map.** `_code_mode_tool_names: {session_id: {nested_id: tool_name}}`, added to `live_state_maps` and reset in `begin_session_compute` / `end_session_compute`. Filled from synthetic assistant lines. On a miss (process restart between the two lines of a pair), the name is guessed from the `toolUseResult` shape (`stdout`+`interrupted` → Bash, `file`+`type` → Read, `filenames`+`mode` → Grep, `filenames` → Glob, `structuredPatch`+`oldString` → Edit, `type: create|update` → Write, `answers` → AskUserQuestion, `plan` → ExitPlanMode, `taskId`+`timeoutMs` → Monitor, `agentId` → Agent, `commandName` → Skill, `inputSchema` → describeTool), else generic.

**Rewrite.** For a synthetic user line whose `tool_result` blocks all have nested ids, each block whose content is empty (`""`, `[]`, or `"This call finished. Its result was not saved."`) gets a `content` rebuilt from `toolUseResult`. The line gets `twiccCodeModeContent: true`.

"Native" = the shape a direct call of the tool writes, checked on real direct-call lines of CLI 2.1.32x. "TwiCC" = no direct-call sample was available; a readable summary built from `toolUseResult`.

| Tool | Rebuilt `content` | Source |
|---|---|---|
| `Bash` | `stdout`, then `stderr` on a new line when not empty | native |
| `Read` text | `file.content` with line numbers: `"{startLine+i}\t{line}"` per line | native |
| `Read` notebook | one line per cell: `[{cellType}] {cell_id}` then the `source` | TwiCC |
| `Read` image | `"[image {type}, {dimensions.originalWidth}×{dimensions.originalHeight}]"` (the bytes are on the REPL card, §5.4) | TwiCC |
| `Grep` (`files_with_matches`) | `"Found {numFiles} files\n"` + `filenames` joined by `\n` | native |
| `Grep` (`content`, `count`) | `content` | native |
| `Glob` | `filenames` joined by `\n`; `"No files found"` when empty | native |
| `WebSearch` | `"Web search results for query: \"{query}\"\n\n"` then each text item of `results`, and each link list as `- [title](url)` lines | native header, TwiCC body |
| `WebFetch` | `result` | native |
| `Edit` | `"The file {filePath} has been updated successfully."` | native |
| `Write` | create: `"File created successfully at: {filePath}"`; update: the Edit sentence | native |
| `NotebookEdit` | `"Updated cell {cell_id}"` | TwiCC |
| `AskUserQuestion` | `"The user answered: "` + `"{question}"="{answer}"` pairs from `answers`, joined by `, ` | native prefix, TwiCC body |
| `ExitPlanMode` | `plan` (Markdown) | TwiCC |
| `EnterPlanMode` | `message` | TwiCC |
| `Agent` | async ack (`isAsync`): `"Async agent launched successfully.\nagentId: {agentId}"`; else the text items of `content` joined by `\n` | native (shortened) |
| `Monitor` | `"Monitor started (task {taskId})"` | native (shortened) |
| `Skill` | `"Launching skill: {commandName}"` | native |
| `describeTool` | `"{name}\n\n{description}"` | TwiCC |
| MCP / other | `toolUseResult` when it is a string; else its JSON (2-space indent) | TwiCC |

Never touch a block whose content is not empty (errors keep their text); never touch a non-synthetic line; leave `toolUseResult` unchanged (the frontend reads `structuredPatch` / `originalFile` from it).

### 5.4 REPL outcome chaining

**Goal:** the REPL card gets a second result row carrying the script outcome, and stays "running" until then.

**Eval map.** `_repl_eval_to_tool_use_id: {session_id: {eval_id: repl_tool_use_id}}` (in `live_state_maps`, reset like the others). Filled by the transform on every async dispatch result (`toolUseResult.asyncDispatched` and an int `evalId`, tool_result id = the REPL id); the newest dispatch for an eval id wins (ids restart after a resume).

**History fact.** `providers/claude_code/history_facts.extract_history_facts` emits a `CODE_CELL` fact keyed `str(evalId)` with `{"call_id": <REPL tool_use_id>}` on the same dispatch lines (the kind exists, Codex-only today). On a map miss (process restart, partial recompute), the transform resolves the eval through `iter_resolver_items(session_id, HistoryFactKind.CODE_CELL, str(eval_id), before_line=line_num)` (newest first) and re-checks the candidate line's `toolUseResult.evalId` and its tool_result id.

**Rewrite of the carriers** (marker `twiccReplOutcome: true`):

- a `Poll` tool_result line holding `repl-eval` events;
- a `poll_events` attachment line with a non-empty `envelopes` array, rewritten from `type: "attachment"` into `type: "user"` with a `message` (like the existing Monitor attachment rewrite); the `twiccOriginalEntry` copy drops `media` (the bytes move into the new blocks, never stored twice);
- a sync REPL tool_result (`<repl-output>…</repl-output>` content), rewritten in place (same `tool_use_id`).

Each `repl-eval` event whose eval resolves to a REPL id (sync: the result's own id) becomes one `tool_result` block:

```json
{"type":"tool_result","tool_use_id":"<REPL id>","is_error":<has error>,
 "content":"<first line of the error, or the result text>"   (or a list: text block + image blocks from media),
 "twiccRepl":{"evalId":2,"ms":182,"logs":["…"],"result":"…","error":null,"toolsUsed":["Bash"]}}
```

Bodies are unescaped (`&lt;` → `<`, `&gt;` → `>`, `&amp;` → `&`). The parser accepts every optional element of §3.2 and §3.3 and degrades to "no rewrite" on anything it does not recognise. Events of other kinds (`repl-status`) and evals that do not resolve are dropped from the rewritten blocks (they stay in the original copy). The Poll's own block is dropped: the hidden Poll call stays unpaired (it is SYSTEM, §5.1). When no event of a carrier resolves, the carrier is not rewritten at all (a Poll line keeps its Poll block; no line is ever left without blocks). Images in a Poll `content` list attach to the line's single eval when there is one, else to the first.

**Several results on one line.** A carrier can hold several `repl-eval` events (§3.3). Today a line pairs only its first `tool_result` (`ContentAnalysis.tool_result_id`, `create_tool_result_link_live`). New generic hook on `BaseSessionCompute`:

```python
def extra_tool_result_infos(self, parsed_json: dict) -> tuple[ToolResultInfo, ...]:
    """Additional tool_result refs carried by the same line (default: none)."""
    return ()
```

- batch (`compute_session_metadata`): after the primary ref, each extra ref goes through the same pairing code (remap, `tool_use_map` lookup, `compute_link_extra`, `compute_link_error_override`, link serialization, agent result counts) — the current inline block becomes a local function called once per ref;
- live (`sync_session_slice`): `create_tool_result_link_live` delegates to a sibling that links one given `ToolResultInfo`; the caller links the primary ref, then each extra ref, and appends every `ToolResultUpdate`.

Claude returns, from the second block on, the blocks that carry `twiccRepl`. Every other line keeps exactly one ref (no behaviour change for other multi-result lines).

**Link extra and errors.** `compute_link_extra('REPL', parsed, tool_use_id=…)` selects the block of `tool_use_id` in the line and returns `{"is_terminated": true}` when that block carries `twiccRepl`, `None` otherwise (dispatch result). `extract_tool_result_info` / `analyze_content` read the error text of a `twiccRepl` block from `twiccRepl.error` (first line, as for Bash).

### 5.5 Results that land before their call

Generic, opt-in mechanism in `BaseSessionCompute`, for the case of §3.5:

```python
def accepts_early_result(self, tool_use_id: str) -> bool:
    """Whether a result for this id may precede its tool_use (default: False)."""
    return False
```

Claude returns `True` for nested ids.

- **Batch.** When a result ref is not in `tool_use_map` and the provider accepts it early, the line is kept in `early_results[ref]` (line, timestamp, error, parsed line). When a later line adds `ref` to `tool_use_map`, each kept line goes through the pairing code of §5.4 with the new tool_use line. Leftovers at the end are dropped (same as today).
- **Live.** When `create_tool_result_link_live` finds no candidate and the provider accepts the ref early, the provider records `{session_id: {ref: [line_num, …]}}` (`_early_results`, in `live_state_maps`, bounded: kept only for nested ids). After a slice creates its items, for each `tool_use` id of the slice with recorded early lines, the base loads those items and links them with an explicit tool_use line (sibling of the live link function, skipping the candidate search). A process restart between the two lines loses the record; the next full recompute links them (documented limit). The live map is bounded: at most 256 ids per session, the oldest dropped first (no turn-end drop: a live slice transforms every line before it links any, so a turn-end drop could remove a record its own slice still needs).
- Rows are ordered by result line, so an early row comes first in the card's result list. Frontend readers that assume "row 0 = the start acknowledgement" must identify that row by its shape: `aggregateMonitorOutput` (`claude_code/toolHelpers.js`) skips the row whose content starts with `Monitor started` instead of index 0. A `run_in_background` Bash card may show its completion row first (accepted, cosmetic).
- The Monitor task map (`_monitor_task_to_tool_use_id`) is also fed from the synthetic Monitor result, so Monitor event fragments that land before it stay SYSTEM (unchanged behaviour); only the terminal notification (which names the tool_use id) benefits from this section.

### 5.6 Hybrid live tracking (`compute.py`, `extract_completion_observations`; `agent/hybrid/agent.py`)

Today every assistant line gives `activity` and every tool_result line gives `progress`; `progress` calls `_completion_activity` (may reopen a turn) and `_clear_all_pendings("reap")` (the PermissionRequest payload has no tool_use_id, so any result proves "answered"). In Code Mode this is wrong twice: synthetic lines written after an interrupt reopen the turn (probe `a435…`, lines 80 → 90-91 → 92), and the outcome of one script wipes the GUI prompt of another script still waiting (nested prompts happen in async modes too, §3.5).

New observation kind `tool_progress` with a new `CompletionObservation` field `tool_names: tuple[str, ...] = ()`:

| Raw line (recognised by shape, before any rewrite or map) | Observation today | New observation |
|---|---|---|
| synthetic assistant line (`isVirtual`, nested `tool_use`) | `activity` | `tool_progress`, names = its `tool_use` names |
| synthetic user line (`isVirtual`) | `progress` | none |
| REPL dispatch result (`toolUseResult.code` and `toolUseResult.asyncDispatched`) | `progress` | `tool_progress`, names = `("REPL",)` |
| sync REPL result (content string starts with `<repl-output>`, `toolUseResult.code` present) | `progress` | `tool_progress`, names = `("REPL",)` + `toolUseResult.toolsUsed` |
| Poll result (`toolUseResult.eventCount` present) | `progress` | `tool_progress`, names = `toolUseResult.toolsUsed` minus `Poll` |

Hybrid agent: `tool_progress` clears only the pendings whose `tool_name` is in `tool_names`, and does not call `_completion_activity` (the REPL / Poll assistant lines already report activity). Every other observation is unchanged. The observations still run on the raw line, before the rewrites. They have one consumer: `sessions_watcher` → agent manager → `HybridClaudeAgent`, root hybrid sessions only.

`toolsUsed` lists the tools used since the previous delivery, not the tools of one outcome. Residual cases, accepted: two scripts waiting on prompts of the same tool name can still clear each other's GUI prompt; a nested prompt answered in the TUI while its sync script keeps running stays as a stale GUI widget until the next line that names that tool (or the turn end).

### 5.7 Resume of a Code Mode session

New helper `session_uses_code_mode(session) -> bool` (`providers/claude_code/`): reads the JSONL (`claude_projects_dir() / session.file_path`). It scans the last 256 KiB backwards for the last `repl-mode` line; when none, it scans the head until the first `user` or `assistant` line (at most 256 KiB). It returns `replMode is True` from the line found, else `False`. Errors (missing file, bad JSON) return `False`.

- SDK agent: when resuming and the helper is true, the `settings` JSON passed to `ClaudeAgentOptions` gets `"env": {"CLAUDE_CODE_EXPERIMENTAL_CODE_MODE": "1"}` merged into what `build_sdk_flag_settings` returns.
- Hybrid agent: same merge into the inline `--settings` JSON built by `build_hooks_settings`, for a resume (`resume=True`).
- New sessions: unchanged (§10).
- The helper reads a file: callers run it with `asyncio.to_thread` (the agent start path is async).
- Refusal display, SDK: the refusal comes back as a `ResultMessage` with `subtype: "error_during_execution"`, `result: None` and `errors: ["Failed to resume session: …"]` (verified: the CLI writes the text both to stderr and to the result's `errors`). The SDK agent error branch today shows only `msg.result` (`backend.claude.reported_unknown_error` here); it must use `"\n".join(msg.errors)` as the diagnostic when `msg.result` is empty. This is generic: every refusal reason of §2.3 then shows its CLI text.
- Refusal display, hybrid: the interactive CLI prints the refusal (ending with `To resume it, run: CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude --resume <id>`) and exits with status 1 (verified). The pane stays inspectable (`remain-on-exit on`), but the liveness loop (`agent/hybrid/agent.py`, CLI exit branch) kills the tmux session with no error. New: before `kill_session`, when the CLI exited within its start phase (state `STARTING`), capture the pane; if it holds `can't be resumed` (and the exit is a plain `cli-exit`, not a kill), set `error` / `error_ui_message` (`backend.claude.hybrid_cli_refused`, the last non-empty lines of the pane as a parameter). *Superseded: every CLI exit during start before the first paste is now a start failure (`backend.agent.startFailed.start_failed`, the pane lines as its diagnostic), and its first send is rejected so the user can retry it; `backend.claude.hybrid_cli_refused` is gone. Tests: `tests/test_hybrid_start_failure.py`.*

The SDK stream then carries nested `tool_use` blocks (`toolu_cc_…`) as assistant messages, and `can_use_tool` receives nested tool names. The live paths of the SDK agent (active tools, streamed tool input, approvals) must tolerate them; the implementation plan includes a live check.

## 6. Frontend design (`frontend/src/providers/claude_code/`)

### 6.1 REPL card (`toolHelpers.js`)

- `getHeaderLabel('REPL')` → `session.tools.headers.runCode` (existing key, shared with Codex).
- `computeToolSummary` / `getSummaryRendering`: `input.description` when present (existing fallback), else the first non-empty line of `input.code`, truncated.
- `INPUT_OVERRIDES.REPL = { code: { valueType: 'string-code', language: 'javascript' } }` (same override shape as Codex `exec`).
- `transformDisplayResult('REPL', rows)` → the last row carrying `twiccRepl`; `null` when every row is a dispatch ack (`(dispatched #N)`: no result yet); else `undefined` (default display: a declined call, a session not recomputed yet).
- `getResultRendering('REPL')` → new `ReplResultContent.vue` (`components/session/detail/items/claude_code/`): logs (code block), then the value (code block) or the error text, then images.
- `showsResultOnError('REPL')` → `true` (a failed script keeps its logs, partial output and images visible).
- `getExpectedResultCount('REPL')` → 1; `isToolRunning('REPL')` → `false` on error, else `isExecChainRunning({extra, processState, backgroundShells})` from `providers/codex/execRunning.js` (moved to a shared module `providers/utils/execRunning.js`, both providers import it). A subagent session has no process state (null = "assume running"): an outcome that never resolves keeps its REPL card spinning until `isStaleToolUse` stops it (accepted).
- `getVerb('REPL')` → `session.tools.verbs.running`.

### 6.2 Nested cards

They are plain tool_use/tool_result pairs with native names, rendered by the existing branches. Additions: `computeToolSummary` / `getSummaryRendering` show `input.name` for `describeTool` (and `input.query` for `searchTools`); a nested `Bash` (id `repl_` / `toolu_cc_`) without `description` shows its first command line as summary (direct Bash calls are unchanged).

### 6.3 i18n and bundles

- New keys for the result component labels (logs, value, error) and the backend message `backend.claude.hybrid_cli_refused` (§5.7, since removed), in every catalog (`frontend/src/i18n/locales/*.json`), per `docs/internationalization.md`.
- `ReplResultContent.vue` is reachable from the share-session bundle: run `cd frontend && npm run build` after the change (CLAUDE.md, "Not HMR'd bundles").

## 7. Hybrid composer readiness (defect found during the live test)

Not specific to Code Mode. On CLI 2.1.332, the composer's top border carries the session title. A title longer than the pane is cut with an ellipsis and keeps **one** trailing dash (`" Hybrid code mode test. Step 1: … ─"`), at 80 and at 160 columns. `_COMPOSER_BORDER_RE` (`agent/hybrid/tmux.py`) required two dashes, so `composer_ready` stayed false and every hybrid session whose first message is long failed to start ("failed to start within 1 minute"). Fix: accept the exact cut form `… ─` at the end of the line (third alternative), with a unit test on captured screens (short title, cut title, wrapped title tail, dialogs that must not match).

## 8. Compatibility

- Detection is shape-based (tool names `REPL` / `Poll`, id prefixes `repl_`, `toolu_cc_`, `repl-error-`, `isVirtual`, line types). No version or model gating.
- Non-Code-Mode sessions only gain the three SYSTEM line types; the new base hooks default to no-ops.
- The compute version bump recomputes every Claude session once. *(Dropped: no bump, see §5.)*
- The format is experimental: every parser degrades to the current behaviour (raw card) on an unknown shape, never raises.

## 9. Sharing with Codex

- Shared: the "Run code" header key, the `string-code`/`javascript` input override shape, the `is_terminated` link-extra convention and `isExecChainRunning` (moved to a shared module), the `CODE_CELL` history fact kind.
- Not shared: the JS static extractor. Codex persists only the outer script, so TwiCC parses the JS; Claude persists every nested call with its native result, so there is nothing to parse. The event formats also differ (Codex: plain-text status header; Claude: `<event>` XML), so the output parsers stay per provider.

## 10. Open question (product)

Should TwiCC turn Code Mode on for **new SDK sessions** when the user turned it on in their `settings.json`? The CLI accepts it through `settings` (§2.2), but the docs scope it to the interactive terminal. Default in this design: no (only resume is enabled). Decision for the user.

## 11. Live findings in TwiCC (hybrid, through the UI)

- A hybrid session started from the TwiCC UI runs in Code Mode with TwiCC's real argv (`--chrome`, `--plugin-dir`, `--settings` hooks, `--allowedTools mcp__twicc`). The CLI drops Chrome itself.
- A nested AskUserQuestion shows in the TwiCC question widget (PermissionRequest hook, nested name) and the GUI answer reaches the script (`answers: {"Continue?": "Yes"}` in the synthetic result).
- A nested Bash in acceptEdits mode ran without a prompt (write in the project).
- The first-run Code Mode dialog and "add directory" trust dialogs show in the hybrid terminal and must be answered there within the start timeout.
- Interactive refused resume (`CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=0`): the CLI prints the refusal and exits with status 1.

## 12. Risks

- **Experimental format.** Names, ids and event grammar may change in any CLI release. All parsing is defensive and covered by fixtures.
- **Synthetic rows after the fact.** A pending nested AskUserQuestion has no tool card until it is answered; the hybrid widget comes from the PermissionRequest hook (§11).
- **Early results across a restart.** §5.5 live records are in memory; a restart between a notification and its synthetic call defers the link to the next full recompute.
- **First-run Code Mode dialog in hybrid mode.** While it shows, the agent stays `STARTING`; the manager stops a `STARTING` agent after `PROCESS_TIMEOUT_STARTING` (60 s), long before `READY_TIMEOUT` (600 s) would trigger the fallback paste. The user must answer the dialog in the terminal within that minute (same as the trust dialogs, §11); otherwise the start fails with the generic timeout and the next send retries.

## 13. Test plan

- Fixtures: trimmed real lines from the probe sessions (Bash, Read text/image/notebook, Grep, Glob, Edit, Write, WebSearch, Agent, Monitor, AskUserQuestion, EnterPlanMode, ExitPlanMode, NotebookEdit, describeTool, async dispatch, Poll with one event, a carrier with two `repl-eval` events (built from two real events), `poll_events` with media, sync `<repl-output>` with and without logs, `repl-error-…`, interrupt with synthetic lines after the marker, timeout, `host-row`, `data-flow-records`, `repl-mode` at line 1 and re-appended, a subagent line with the parent `sessionId`).
- Backend unit tests: classification; `<synthetic>` model ignored; content rebuild per tool; name map miss; eval map, fact fallback, restart of eval ids after a resume; multi-ref batch and live; early results batch and live; link extra; idempotent recompute; completion observations (`tool_progress`, synthetic lines after an interrupt); hybrid targeted pending reap; resume helper (head, tail, last-wins, false, missing file); settings merge (SDK and hybrid); composer border regex.
- Regression: a non-Code-Mode 2.1.332 session computes to the same kinds and links except the three line types.
- Frontend tests: REPL header, summary, input, result pick, running state, error display; `ReplResultContent` rendering; `describeTool` summary.
- Live test in the worktree (fresh provider homes, Sonnet 5.5, low effort): a hybrid session with Code Mode on (default and bypass modes, an approval, an AskUserQuestion answered from the GUI, an interrupt, two parallel scripts), then an SDK resume of that session; check the cards, spinners, pending prompts and turn state.

## 14. Reference material

- Probe sessions (worktree `provider-homes/claude/projects/-tmp-twicc-codemode-test/`):
  - `c187ba0c-5218-416a-9ded-50d4bab7190b` — files and shell, bypass; its tail is a non-interactive resume (`toolu_cc_`, `host-row`);
  - `4d0e4205-20cc-4fc6-8068-8cbfced6264a` — agent (+ `subagents/`), web, Monitor, image, notebook, declined question in bypass, interrupt;
  - `672c6cd9-3ea8-4c3d-ae8a-b9ed996b1213` — default mode, approvals, answered question, plan mode;
  - `a435127e-b9e0-42ef-a8c0-b283069c87ee` — two parallel scripts, timeout, interrupt;
  - `507f6c57-de52-445d-a87d-0ec63278eadf` — hybrid session through TwiCC (acceptEdits, GUI answer);
  - the other `.jsonl` files — non-interactive runs.
- Hook payload captures of probe `672c…`: `/tmp/cm-hooks/*.json`.
- Tool description as sent to the API: `api-request-shape` line of any Code Mode session (`shape.tools[name=REPL].description`).
- Docs: <https://code.claude.com/docs/en/code-mode>, <https://code.claude.com/docs/en/env-vars>.
