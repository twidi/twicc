# `session <SESSION_ID> move`

Move a saved session to an existing TwiCC project or worktree. MCP tool: `mcp__twicc__session_move`. Read `SKILL.md` first to resolve `$TWICC`.

## Usage

```bash
$TWICC session <SESSION_ID|self|parent> move --project ID_OR_DIRECTORY [--after-turn] [--timeout N]
```

- Pass the destination's project ID or directory. Use an absolute directory over MCP or RPC. Create and register any new destination before calling this command.
- By default a busy session returns `move_busy`. Use `--after-turn` to wait for another session's current turn. An active session cannot wait on its own turn.
- `--timeout` sets the caller's wait in seconds (default 90). An accepted move can finish after a timeout.
- Claude Code requires effective trust at the destination, including inherited trust. Codex applies the destination's existing trust settings.
- The session must be visible and have a saved transcript. Hybrid sessions and subagents cannot move.

## Examples

```bash
$TWICC session abc123 move --project /home/me/repository
$TWICC session abc123 move --project /home/me/worktrees/fix --after-turn
```

## How to present results

- On success, report the confirmed destination from `project_id`. The response also contains `status: updated`, `session_id`, `provider` and `request_uuid`.
- On `needs_trust`, relay the error to the user. It identifies the directory and any additional trust root Claude Code reports. The user can review trust in the TwiCC move dialog.
- On `move_location_unconfirmed` or a timeout, check the session location before retrying.
