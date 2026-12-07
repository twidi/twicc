---
name: twicc-create-session
description: Create a new TwiCC session with a prompt and optional agent settings (provider, model, effort, permission mode, etc.). Use when you or the user want to spawn a fresh Claude Code/Codex session, kick off a sub-task in another project, or scaffold from a script.
argument-hint: <prompt>
---

# TwiCC Create Session

Spawn a new agent session; it appears in TwiCC exactly as if started from the UI. This file covers the base command and indexes the option topics; each topic has its own file next to it.

## When to use

- You or the user want to start a new session in a project.
- You want to kick off work on a sub-task or separate project.
- You or the user want a session outside any project (`--projectless`).
- You want a one-off answer with no transcript and no trace in the UI (`--ephemeral`).
- A script needs to queue work into TwiCC programmatically.

## How to invoke

**Prefer the `mcp__twicc__*` tools — inside a TwiCC session you normally have all of them.** One per command below (the command with `/` and `-` turned into `_`, e.g. `mcp__twicc__create_session`, `mcp__twicc__update_session_settings`). Use them instead of the `$TWICC` CLI: same arguments, same JSON result, no shell, and your session identity travels with the call so `self`/`parent` resolve on their own. **Most of them are deferred, so a tool missing from your visible tool list is not a missing tool** — search your full tool list for the one you need (`ToolSearch` on Claude Code, `ALL_TOOLS` on Codex), and fall back to the `$TWICC` CLI below only when the search finds nothing (outside a session, or when scripting from a terminal).

TwiCC's executable varies by launch mode (uvx, dev, installed tool). ALWAYS USE THIS TO RESOLVE $TWICC AT THE START OF EACH BASH INVOCATION:

```bash
TWICC=${TWICC_BIN:-$(command -v twicc 2>/dev/null)}
[ -n "$TWICC" ] || { echo "TwiCC executable not found in this context" >&2; exit 1; }
```

Then run `$TWICC <args>` — **never quote `$TWICC`** (use `$TWICC args`, never `"$TWICC" args`): it may expand to multiple words, which quoting would break.

## Usage

```bash
$TWICC create-session [OPTIONS] '<PROMPT>'
```

- `PROMPT` — the first user message: inline text or a path to a UTF-8 file. Over `--remote` the file is read locally; prefix an absolute path with `remote:` to read it on the remote server instead. `@@` include markers are expanded (see `--no-expand`). Available slash/dollar commands: `$TWICC info commands` (skill: `twicc-info`).
- `--project PATH-OR-ID` — directory path or project id (**drop the leading dash** on ids). A non-existent directory is auto-created as a project. Default: the current working directory.
- `--projectless` — create the session without a project, in a new session folder under the projectless root (`<data_dir>/projectless/`). Cannot be combined with `--project`, `--worktree-branch` or `--worktree-path` (exit 2).
- Joining a session folder (no `--projectless`):
  - A `--project` path inside an existing session folder joins that folder and its trust decision.
  - `--project projectless`, or the projectless root path, joins your own folder when you are a projectless session, else creates a new folder.
  - Without `--project` (CLI only; MCP requires a project), the current directory applies the same rules: a child of a projectless session joins its folder.
- `--provider claude_code|codex` — falls back to the target project's `default_provider` (inherited through parent projects / git worktree main repo), then the user's global default. `$TWICC info` shows the available providers, the default, and the disabled ones (skill: `twicc-info`). When orchestrating and choosing the provider **yourself**, prefer providers flagged `orchestration: true` there; an explicit user choice prevails for any enabled provider (see `twicc-orchestration`).
- `--preset NAME` — saved agent-settings preset; per-flag options override its values. `__defaults__` forces the user-configured defaults explicitly. List them with `$TWICC info presets` (skill: `twicc-info`).
- `--title TEXT` — **always pass this** (except with `--ephemeral`, which refuses it): a concise 5–7 word title derived from the prompt. Supplied titles are validated (`title_origin: "user"`) and freeze automatic updates. Human or other clients that omit a title use backend automation when enabled. Eligible agent-created sessions without a supplied title also use it.
- `--no-expand` — disable `@@` include expansion. By default an `@@/abs/path`, `@@~/path` or `@@{/path with spaces}` marker in the prompt (or in the file it is read from) is replaced by that file's UTF-8 content, recursively (5 levels max).
  - Inside a file, `@@./path` and `@@../path` resolve against that file's own directory (never the cwd), so only the entry point needs an absolute path; in inline text they are an error.
  - A missing file expands to nothing — a marker alone on its line takes the whole line with it, so includes are optional. A directory, unreadable or non-UTF-8 file is an error.
  - `@@@@` escapes a literal `@@`. The final text is capped at 500 KB.
  - Over `--remote`, markers resolve on the client; use `@@remote:/abs/path` for a file on the remote server.
- `--ephemeral` — start an ephemeral run: no transcript, no session row. Read the section "Ephemeral runs" before you use it.
- `--timeout SECONDS` — seconds to wait for the server's response (default 30). If the CLI times out (exit `5`, or exit `7` over `--remote`), the session may still get created: check `$TWICC sessions --limit 5` before creating it again.

## Output format

```json
{"status":"created","session_id":"...","provider":"...","project_id":"...","request_uuid":"..."}
{"status":"created","session_id":"...","...":"...","reply":{"outcome":"replied","line_num":19,"is_final":true,"since_line_num":0,"waited_seconds":4.3,"text":"..."}}
{"status":"validation_error","errors":[{"field":"--effort","code":"invalid_choice","message":"..."}]}
{"status":"rejected","errors":[{"field":"...","code":"...","message":"..."}],"request_uuid":"..."}
{"status":"failed","error":"...","request_uuid":"..."}
{"status":"timeout","received_seen":true,"message":"...","request_uuid":"..."}
```

An accepted create can return `wait_token`; prefer `session <ID> wait-reply --wait-token <TOKEN>` for a later wait. Reuse that token after an ordinary timeout to wait for the same input. If no token is available, use the cursors described in `wait-reply.md`. An ephemeral run returns no `wait_token` and no `last_line` (section "Ephemeral runs").

The `reply` block comes only with `--wait-reply` (file: `wait-reply.md`). A `created` status only means the session started and the prompt was handed to the agent — not that the agent has finished; it keeps working in the background.

### Exit codes

- `0` — session created
- `1` — local validation error
- `2` — TwiCC server not running, or bad CLI usage (unknown option, missing argument; the error message tells them apart)
- `3` — server rejected
- `4` — server error
- `5` — timeout
- `7` — `--remote` only: transport failure (unreachable, rejected token, timeout); the session may still get created.

## Errors

- Local (exit 1): `invalid_choice` — value out of the provider's allowed set (a typo on a supported field; a flag the provider does not support is silently ignored instead).
- Server (exit 3):
  - `provider_disabled` — enable the provider from the UI.
  - `project_not_found` / `project_no_directory` — `--project` did not resolve.
  - `projectless_folder_not_found` — the `--project` path points inside a session folder that does not exist.
  - `projectless_folder_temporary` — the `--project` path is in the temporary folder of an ephemeral run: no session can join it.
  - `manager_busy` — transient; retry.
  - `agent_start_failed` — the agent did not start, and the message was not delivered: a new send is safe. `reason` is `working_directory_missing`, `cli_not_found`, `permission_denied` or `start_failed`.

Codes specific to a topic (annotations, `--hidden`, worktree) are in its file. The `--ephemeral` codes are in the section "Ephemeral runs".

## Examples

```bash
$TWICC create-session 'Run the tests and fix the failing ones'
$TWICC create-session --project /home/twidi/dev/myproj --provider claude_code 'Add a /healthz endpoint'
$TWICC create-session --project /home/twidi/dev/myproj --preset 'deep think' /home/twidi/prompts/audit.md
$TWICC create-session --projectless --title 'Draft a release note' 'Draft a release note for 2.0'
$TWICC create-session --provider claude_code 'Hello'
# → {"status":"created","session_id":"...","provider":"claude_code","project_id":"...","request_uuid":"..."}
```

## Ephemeral runs

`--ephemeral` (MCP: the `ephemeral` parameter) starts an ephemeral run: no transcript, no session row, nothing in the UI. Use it for a one-off answer that you read once.

- **Where it runs:**
  - Any registered project (`--project`).
  - `--projectless`, or `--project projectless` (or the projectless root path) when you are not a projectless session: a **new folder that TwiCC deletes when the run ends**, unless another session uses it. Put the full result in the final answer.
  - From a projectless session: `--project projectless` (or the projectless root path), or no `--project` (CLI only), runs in your own folder. The folder stays.
  - A `--project` path in an existing session folder runs in that folder. The folder stays.
- **Rules:**
  - A non-interactive permission mode is required: Claude Code `bypassPermissions`/`dontAsk`, Codex `yolo`/`strict` (alias `open` or `strict`).
  - The question widget is off by force. An explicit `--question-widget` is refused.
  - Refused options: `--hidden`, `--mute-on-user-turn`, `--tree-detached`, `--title`, `--annotation`, `--annotations-file`, and the worktree options. Attachments are allowed.
  - No spawner is recorded: `sessions --spawned-by` and `topology` do not list the run.
  - No project registration: a directory that is not a registered project is refused (`ephemeral_project_unregistered`).
  - The refusal codes are in "Errors" below.
- **Permission requests:** nobody can answer them. TwiCC approves a request at once only when the approval-timeout setting ("When an approval request gets no answer") would approve it. It denies every other request at once, and declines every question. The run goes on.
- **The result:** `--wait-reply` returns it (file: `wait-reply.md`). Later, `$TWICC session <SESSION_ID> wait-reply` (skill: `twicc-session`) returns it **within 1 hour** after the run ends. TwiCC keeps at most 100 results (the oldest goes first), and a backend restart loses them all. After that, the id is an unknown session.
  - No `wait_token`, no `last_line`. The `reply` has `line_num: null` and `since_line_num: null`.
  - `stop` (`session` and `sessions`) stops a live run. Every command other than `wait-reply` and `stop` answers as for an unknown session.
- **Untrusted folders and projects:** the run gets only Claude Code `dontAsk` or Codex `strict`. With the default rules, the run can read and answer, but cannot write files or run commands. A new session folder is untrusted unless the user setting "Trust new projectless sessions" is on.
- **No TwiCC CLI inside the run.** The run has no TwiCC MCP tools. Every `twicc` command from the run, or from a process that it started, exits `1` with `ephemeral_caller_unsupported` (plain text on stderr). So a run cannot create sessions through TwiCC.
  - This refusal is a guard, **not a sandbox**: a run with a shell can still reach the backend by other means (a raw request), or start a provider directly. It is not a security boundary.
  - Limit: a Codex administrator config (`managed_config.toml`, or macOS MDM) with a legacy `shell_environment_policy.include_only` list replaces the TwiCC list. It drops the `TWICC_EPHEMERAL_RUN` marker, so the CLI refusal does not apply in that setup. A managed `filters` or `set` merges and keeps the marker.

### Errors

Local (exit 1), re-checked server-side (exit 3):

- `ephemeral_option_unsupported` — the message names the refused option.
- `ephemeral_worktree_unsupported` — `--worktree-branch` or `--worktree-path`.
- `ephemeral_project_unregistered`
- `hidden_requires_non_interactive` — an interactive permission mode; the message names `--ephemeral`.
- `hidden_incompatible_with_question_widget` — `--question-widget`; the message names `--ephemeral`.
- `hidden_unsupported_provider` — the provider has no non-interactive mode.

Server (exit 3):

- `ephemeral_command_unsupported` — a Codex built-in command as the prompt.

### Examples

```bash
$TWICC create-session --ephemeral --project /home/twidi/dev/myproj --permission-mode strict --wait-reply 'Summarize the architecture of src/'
$TWICC create-session --ephemeral --projectless --permission-mode strict --wait-reply 'Compute the first 20 primes and give them in the answer'
# → {"status":"created","session_id":"...","reply":{"outcome":"replied","line_num":null,"is_final":true,"since_line_num":null,"waited_seconds":6.1,"text":"..."}}
```

## Topics

**ALWAYS READ THE TOPIC'S FILE BEFORE YOU USE ITS OPTIONS.** It holds the topic's options, their constraints, errors and examples; this file holds the base options, the general errors and basic examples, plus a short preview of some topic items. The files sit next to this `SKILL.md`. MCP tool for all: `mcp__twicc__create_session`.

| Topic | Purpose | File |
|---|---|---|
| Agent settings | `--model`, `--effort`, `--permission-mode`, `--thinking`, `--claude-in-chrome`, `--fast-mode`, `--context-max`: values, aliases, defaults, untrusted projects. | `agent-settings.md` |
| Wait for the answer, follow up | `--wait-reply`, `--wait-timeout`, `--no-reply-text`, `--wait-background`, the `outcome` table; then how to track, read, and continue the child. | `wait-reply.md` |
| Worktree | `--worktree-branch`, `--worktree-path`, `--worktree-start-from`: land the session in a new or existing git worktree. | `worktree.md` |
| Session behavior | `--hidden`, `--no-question-widget`, `--mute-on-user-turn`, `--tree-detached`, annotations, attachments. | `session-behavior.md` |

## Related commands

- `$TWICC info [models|agent-settings|presets|commands]` — discover providers, models, agent-settings values, presets, and slash / dollar commands before crafting a session. Skill: `twicc-info`.
- `$TWICC send-message <session_id>` — send a follow-up. Skill: `twicc-send-message`.
- `$TWICC sessions --spawned-by self --active` — track sessions you spawned (`sessions get <ID>` for one spawned seconds ago). Skill: `twicc-sessions`.
- `$TWICC topology self` — map the spawned-session tree around you. Skill: `twicc-topology`.
- `$TWICC update-session <session_id> settings` — change agent settings. Skill: `twicc-update-session`.
- `$TWICC session <session_id>` — one session's row (reduced; `--full` for every field). Skill: `twicc-session`.
- `$TWICC sessions --project <PROJECT>` — browse sessions in the project. Skill: `twicc-sessions`.

## How to present results

1. On success, give the title, session id, and a clickable link: `[link text](/project/{project_id}/session/{session_id})`.
2. On validation error, summarize the failing fields with expected values.
3. On exit 3, diagnose from `errors[].code` (Errors above, or the topic's file).
