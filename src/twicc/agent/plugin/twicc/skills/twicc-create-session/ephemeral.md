# `create-session --ephemeral` — ephemeral runs

Start a run with no transcript, no session row and nothing in the UI, then read its result once. MCP tool: `mcp__twicc__create_session` (the `ephemeral` parameter). Read `SKILL.md` first: it resolves `$TWICC`.

## Usage

```bash
$TWICC create-session --ephemeral [--project PATH-OR-ID | --projectless] --permission-mode safe [--wait-reply] '<PROMPT>'
```

Use it for a one-off answer that you read once.

### Where it runs

- `--project` with a registered project: in that project.
- `--projectless`: always a **new folder that TwiCC deletes when the run ends**, unless another session uses it. Put the full result in the final answer.
- `--project projectless` (or the projectless root path): your own folder when you are a projectless session (the folder stays), else a new folder that TwiCC deletes as above.
- A `--project` path in an existing session folder: in that folder. The folder stays.
- Without `--project` (CLI only; MCP requires a project), the current directory applies the same rules: inside a session folder (your own one included), the run uses that folder; in the directory of a registered project, it uses that project (a subdirectory is not a registered project: refused); in another directory, it is refused (`ephemeral_project_unregistered`).

### Rules

- A non-interactive permission mode is required: Claude Code `bypassPermissions`/`dontAsk`, Codex `yolo`/`strict`. Alias `safe` (or `min`) gives `dontAsk` / `strict` in every folder.
- **Untrusted folder or project** (a new session folder is untrusted unless the user setting "Trust new projectless sessions" is on): pass `--permission-mode safe` (or Claude Code `dontAsk`, Codex `strict`). Another mode (the permissive aliases `open`/`full`/`yolo`/`bypass` included, and the `strict` alias on Claude Code) is clamped to the untrusted default mode, a user setting (`default` / `read_only` out of the box); the creation is then refused (`hidden_requires_non_interactive`) unless that mode is non-interactive.
- The question widget is off by force. An explicit `--question-widget` is refused.
- Refused options: `--hidden`, `--mute-on-user-turn`, `--tree-detached`, `--title`, `--annotation`, `--annotations-file`, and the worktree options. Attachments are allowed.
- No spawner is recorded: `sessions --spawned-by` and `topology` do not list the run.
- No project registration: a directory that is not a registered project is refused (`ephemeral_project_unregistered`).

### Permission requests

Nobody can answer them. TwiCC approves a request at once only when the approval-timeout setting ("When an approval request gets no answer") would approve it. It denies every other request at once, and declines every question. The run goes on.

### The result

- `--wait-reply` returns it (file: `wait-reply.md`). Later, `$TWICC session <SESSION_ID> wait-reply` (skill: `twicc-session`) returns it **within 1 hour** after the run ends. TwiCC keeps at most 100 results (the oldest goes first), and a backend restart loses them all. After that, the id is an unknown session.
- No `wait_token`, no `last_line`. The `reply` has `line_num: null` and `since_line_num: null`.
- `stop` (`session` and `sessions`) stops a live run. Every command other than `wait-reply` and `stop` answers as for an unknown session.

### What the run can do

- **Untrusted folder or project:** with the default rules, the run (Claude Code `dontAsk`, Codex `strict`) can read and answer, but cannot write files or run commands.
- **No TwiCC CLI inside the run.** The run has no TwiCC MCP tools. Every `twicc` command from the run, or from a process that it started, exits `1` with `ephemeral_caller_unsupported` (plain text on stderr). So a run cannot create sessions through TwiCC.
  - This refusal is a guard, **not a sandbox**: a run with a shell can still reach the backend by other means (a raw request), or start a provider directly. It is not a security boundary.
  - Limit: a Codex administrator config (`managed_config.toml`, or macOS MDM) with a legacy `shell_environment_policy.include_only` list replaces the TwiCC list. It drops the `TWICC_EPHEMERAL_RUN` marker, so the CLI refusal does not apply in that setup. A managed `filters` or `set` merges and keeps the marker.

## Errors

Local (exit 1), re-checked server-side (exit 3):

- `ephemeral_option_unsupported` — the message names the refused option.
- `ephemeral_worktree_unsupported` — `--worktree-branch` or `--worktree-path`.
- `ephemeral_project_unregistered`
- `hidden_requires_non_interactive` — an interactive permission mode, after the untrusted clamp; the message names `--ephemeral`.
- `hidden_incompatible_with_question_widget` — `--question-widget`; the message names `--ephemeral`.
- `hidden_unsupported_provider` — the provider has no non-interactive mode.

Server (exit 3):

- `ephemeral_command_unsupported` — a Codex built-in command as the prompt.
- `projectless_folder_temporary` — the `--project` path is in the temporary folder of another ephemeral run.

## Examples

```bash
$TWICC create-session --ephemeral --project /home/twidi/dev/myproj --permission-mode safe --wait-reply 'Summarize the architecture of src/'
$TWICC create-session --ephemeral --projectless --permission-mode safe --wait-reply 'Compute the first 20 primes and give them in the answer'
# → {"status":"created","session_id":"...","reply":{"outcome":"replied","line_num":null,"is_final":true,"since_line_num":null,"waited_seconds":6.1,"text":"..."}}
```

## Related commands

- `$TWICC session <ID> wait-reply` / `stop` — read the result later, or stop a live run. Skill: `twicc-session`.
- `$TWICC sessions wait-reply` / `sessions stop` — several runs, named by id. Skill: `twicc-sessions`.
