# `session <SESSION_ID> stop` — stop the live agent

Stop the agent behind one session, your own included. MCP tool: `mcp__twicc__session_stop`. Read `SKILL.md` first: it resolves `$TWICC`.

## Usage

```bash
$TWICC session <SESSION_ID|self> stop [--timeout N] [--force]
```

- `--force` — SIGKILL now, without the grace window.
- `--timeout` (default 30 s) — the wait for the server's final status; the kill may still apply after it.
- Idempotent: an already-stopped session reports `stopped`.
- The way to stop your own session (`session self stop`): `sessions stop` never does.

### An ephemeral id

The id of an ephemeral run created by an agent (skill: `twicc-create-session`, section "Ephemeral runs") has no session row, but `stop` accepts it while TwiCC keeps the run:

- A live run is stopped and answers `stopped`. Its kept result becomes `outcome: ended` for `wait-reply` (file: `wait-reply.md`).
- An ended run answers `stopped`, as a session with no live agent does, for 1 hour after its end.
- After that, after a backend restart, or for the id of an ephemeral session started from the UI: exit `1` with `session_not_found`.

## Examples

```bash
$TWICC session abc123 stop
$TWICC session abc123 stop --force
$TWICC session self stop
```

## Related commands

- `$TWICC sessions stop` — several sessions at once (never the calling one). Skill: `twicc-sessions`.
- `$TWICC session <ID>` — `process.state` tells whether an agent still runs. File: `row.md`.

## How to present results

1. Report the `status`; `stopped` also covers a session that was already stopped.
