# `session <SESSION_ID> move`

Move a saved session to an existing TwiCC project or worktree. MCP tool: `mcp__twicc__session_move`. Read `SKILL.md` first to resolve `$TWICC`.

## Usage

```bash
$TWICC session <SESSION_ID|self|parent> move --project ID_OR_DIRECTORY [--after-turn] [--timeout N] [--copy-files [--copy-to TEXT] [--overwrite]]
```

- Pass the destination's project ID or directory. Use an absolute directory over MCP or RPC. Create and register any new destination before calling this command.
- By default a busy session returns `move_busy`. Use `--after-turn` to wait for another session's current turn. An active session cannot wait on its own turn.
- `--timeout` sets the caller's wait in seconds (default 90). An accepted move can finish after a timeout.
- Claude Code requires effective trust at the destination, including inherited trust. Codex applies the destination's existing trust settings.
- The session must be visible and have a saved transcript. Sessions that ran in the removed hybrid CLI mode, and subagents, cannot move.
- A projectless session can move into a project; its session folder stays unchanged. Projectless is never a destination: `projectless`, or a path at or inside the projectless root, returns `projectless_destination`.

### Copy options (human at the CLI only)

- `--copy-files` — copy the files of a projectless session into the destination before the move; refused with `copy_not_allowed` from a session, RPC or MCP.
- `--copy-to TEXT` — target folder relative to the destination directory, created when absent (default: its root).
- `--overwrite` — overwrite every conflicting file (default: skip conflicts).
- `--copy-to` or `--overwrite` without `--copy-files` returns `invalid_move`.
- For a large folder, raise `--timeout`: a copy longer than the wait ends it with `timeout`, and the move continues.
- An agent that needs the files copies them with its own tools.

## Errors

- `projectless_destination` — the destination is the projectless project.
- `copy_not_allowed` — a copy option from any caller but a person at the CLI; move without copy options.
- `copy_not_available` — the session is not projectless, so it has no files to copy.
- `copy_target_outside` — `--copy-to` resolves outside the destination directory.
- `copy_target_invalid` — `--copy-to` is not a usable folder inside the destination directory.
- `copy_failed` — the copy stopped on a file error; the session was not moved.

## Output format

With `--copy-files`, the result carries a `copy` object — `copied`, `overwritten`, `skipped` (conflicts not overwritten) and `excluded` (symbolic links, `.git` and the like, file/directory clashes), each a list of paths relative to the session folder — on success and on a rejection after the copy started.

## Examples

```bash
$TWICC session abc123 move --project /home/me/repository
$TWICC session abc123 move --project /home/me/worktrees/fix --after-turn
$TWICC session abc123 move --project /home/me/repository --copy-files --copy-to notes --timeout 600
```

## How to present results

- On success, report the confirmed destination from `project_id`. The response also contains `status: updated`, `session_id`, `provider` and `request_uuid`.
- On `needs_trust`, relay the error to the user. It identifies the directory and any additional trust root Claude Code reports. The user can review trust in the TwiCC move dialog.
- On `move_location_unconfirmed` or a timeout, check the session location before retrying.
- With a `copy` object, report the counts of each list, and name the skipped and excluded files.
