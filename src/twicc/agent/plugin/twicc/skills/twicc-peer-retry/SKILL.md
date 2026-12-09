---
name: twicc-peer-retry
description: Send a failed peer message again — the same message under the same id, so the peer never receives it twice. Use it instead of a new peer-send when a send to a peer TwiCC instance failed.
argument-hint: <message_id> [--peer <peer>]
---

# TwiCC Peer Retry

Send a `failed` outbound peer message again. The same message goes out, under the same `message_id`: if the peer already stored it (the first send timed out after the message was out), it does not receive it twice. As for any peer message, the REMOTE user still reviews it before any of their agents gets it.

## When to use

- A `peer-send` ended in `unreachable` or `send_failed`, and `peer-message` now shows `failed`.
- The user asks to send again a peer message that failed (the other instance was offline, for example).

Never run a new `peer-send` for a failed message: it makes a new message with a new id, and the peer can then receive it twice.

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
$TWICC peer-retry <MESSAGE_ID> [--peer <PEER>] [--timeout <SECONDS>]
```

### Arguments

- `MESSAGE_ID` — the `message_id` of the failed message (`pm_...`), from the `peer-send` output or `peer-message`.

### Options

- `--peer PEER` — the peer's id or exact local name; needed only when two peers hold this message id (`ambiguous_message`).
- `--timeout SECONDS` — seconds to wait for the server's response: 30 by default, 468 when the message carries files (always 468 over `--remote`).

## Errors

### Local (exit 1)

- `invalid_message_id` — the id does not match the peer-message identifier grammar.
- `unknown_message` — no message you sent has this id.
- `ambiguous_message` — pass `--peer`.
- `not_found` — `--peer` matches no peer.
- `not_failed` — only a `failed` message can be sent again; check it with `peer-message`.
- `attachments_purged` — its files were removed 7 days after the failure; send a new message with `peer-send`.

### Server (exit 3)

- The local codes, re-checked server-side.
- `peer_broken` / `not_active` / `local_origin_changed` — the peer cannot receive messages now; only the user can fix it in Settings › Peers.
- `unreachable` — the peer could not be reached, or did not answer in time; the message may still have been stored.
- `send_failed` — the peer answered with an error.

Every server-side failure surfaces as `rejected` (exit 3); the distinction is in the error `code`.

**Exit 5, exit 4, and exit 3 with `unreachable` or `send_failed` do not prove that the message was not sent.** Run `$TWICC peer-message <message_id>` before you retry again.

## Output format

```json
{"status": "sent", "message_id": "pm_1a2b3c4d5e6f7a8b", "peer_id": "peer_a1b2c3d4", "peer_status": "pending", "request_uuid": "..."}
{"status": "rejected", "errors": [{"field": "peer", "code": "unreachable", "message": "..."}], "request_uuid": "...", "message_id": "pm_1a2b3c4d5e6f7a8b", "peer_id": "peer_a1b2c3d4"}
```

`peer_status` is the remote delivery state. It is `pending` for a message the peer now stores, or the answer the peer already gave (`delivered`, `done`, `refused`) when the first send had reached it after all.

### Exit codes

- `0` — Sent (stored on the peer)
- `1` — Local validation error
- `2` — TwiCC server not running, or bad CLI usage (unknown option, missing argument; the error message tells them apart)
- `3` — Server rejected
- `4` — Server error
- `5` — Timeout
- `7` — `--remote` only: transport failure; the message may still have been sent.

## Examples

```bash
$TWICC peer-retry pm_1a2b3c4d5e6f7a8b
# → {"status":"sent","message_id":"pm_1a2b3c4d5e6f7a8b","peer_id":"peer_a1b2c3d4","peer_status":"pending",...}
$TWICC peer-retry pm_1a2b3c4d5e6f7a8b --peer David
```

## Related commands

- `$TWICC peer-message <message_id>` — check the status of a sent message. Skill: `twicc-peer-message`.
- `$TWICC peer-send <peer> '<title>' '<text>'` — send a new message. Skill: `twicc-peer-send`.

## How to present results

1. On success, tell the user the message is on its way again and awaits the remote user's review; with another `peer_status`, report that answer.
2. On `peer_broken`, `not_active` or `local_origin_changed`, tell the user to check the relationship in Settings › Peers.
3. On `unreachable`, tell the user the other instance is still unreachable (offline, for example) and offer to retry later.
