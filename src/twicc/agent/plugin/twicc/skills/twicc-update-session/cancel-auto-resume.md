# `update-session <SESSION_ID> cancel-auto-resume` — cancel the automatic resume after a provider error

Cancel the resume that TwiCC scheduled after a turn failed on a rate limit, a quota or a provider outage. MCP tool: `mcp__twicc__update_session_cancel_auto_resume`. Read `SKILL.md` first: it resolves `$TWICC`.

## Usage

```bash
$TWICC update-session '<SESSION_ID>' cancel-auto-resume
```

- The session's `auto_resume` field (in `$TWICC session <ID>`) shows a pending series: `phase` (`scheduled` or `in_flight`), `due_at`, `attempt`; `null` means none.
- A message sent to the session, a stop or an archive also cancels the series: use this command only to stop the resume without any of these.
- The agent keeps running when it runs; nothing is sent.

## Output format

The common `updated` result (see `SKILL.md`) plus `cancelled`: `true` when a series existed and is now cleared, `false` when there was nothing to cancel (still exit `0`).

```json
{"status":"updated","session_id":"...","provider":"...","project_id":"...","request_uuid":"...","cancelled":true}
```

## Examples

```bash
$TWICC update-session 4a8352fb-... cancel-auto-resume
```

## Related commands

- `$TWICC session <ID>` — read `auto_resume` before or after the cancel. Skill: `twicc-session`.
- `$TWICC session <ID> stop` — stop the agent; it cancels the series too. Skill: `twicc-session`.
