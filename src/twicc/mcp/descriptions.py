"""MCP-only tool descriptions, for commands whose CLI help is too long.

Clients cap a tool description at 1024 characters, and the external surface
appends ``EXTERNAL_DESCRIPTION_SUFFIX`` (``server.py``) to every one, so a
description must stay within ``MAX_DESCRIPTION_LENGTH``. By default a tool's
description is the command's full CLI help (``tools._description_for``); the
commands below exceed the cap, so their MCP description is a short text that
names the MCP parameters (``wait_reply``, ``from_line``) instead of the CLI
flags. The details stay in the CLI help, the parameter descriptions and the
skills. Keep each text in sync with its command's CLI help.
"""

from __future__ import annotations

MAX_DESCRIPTION_LENGTH = 1024

EXTERNAL_DESCRIPTION_SUFFIX = "\nExternal MCP: use explicit IDs. No self or parent references."

MCP_DESCRIPTIONS: dict[str, str] = {
    "timeline": """Read recorded events. Default order is newest first. For older pages use before=pagination.next_cursor.
Use after_id to read inserts in ascending ID order. Save pagination.next_after_id. Keep the same filters. Updates to existing rows require a fresh read.
Scope: all projects, or project, workspace or session. A main project includes its worktrees. Filters use current session metadata. Hidden sessions are excluded by default; filiation includes them. Use include_hidden or only_hidden. Archived sessions are included.
Returns items and reference tables for sessions and projects. full=true expands session details. A workspace read adds its workspace record. limit defaults to 20, max 100. Session filters exclude instance and project events without a session. Peer payloads are redacted.""",
    "create-session": """Create a session. PROMPT is required. Omitted settings use defaults.
created reports success of creation. With wait_reply, inspect reply.outcome separately. The wait returns the last indexed answer of a confirmed logical turn, or an earlier blocking request. Confirmation initially takes one second without root activity, pending delivery, or assistant holds. wait_background skips answers read during background work and can follow later turns.
To keep a receipt across client disconnects, create without wait_reply, then call session_wait_reply with wait_token. Reuse it after an ordinary timeout on the same input. Without a token, use from_line=0. Read process.state for the agent lifecycle.
projectless=true creates the session in a new session folder; from a projectless session, project='projectless' (or a path inside your folder) joins your own folder. ephemeral: no transcript, non-interactive mode only; read the result with wait_reply.""",
    "send-message": """Send to an existing session. Settings stay as stored. With attach, prompt is optional.
sent reports acceptance. With wait_reply, inspect reply.outcome separately. It waits for the last indexed answer after confirmed logical completion or an earlier blocking request. If wait_background skips an answer, the wait can follow later turns.
To keep a receipt across client disconnects, send without wait_reply, then call session_wait_reply with wait_token. Reuse it after an ordinary timeout on the same input. Without a token, use the returned last_line as from_line. To continue after a concluded logical turn, pass reply.logical_turn_id and reply.resume_from_line to session_wait_reply.""",
    "send-messages": """Send the same message to several sessions. Each send runs an agent and spends tokens. message is optional with attach.

Selection: session_ids UNIONED with spawned_by/descendants/siblings/annotation. Returns results by id and summary. Exit 0 for per-session failures; 6 if none sent.

sent means accepted, not completed. Each accepted send returns wait_token and last_line captured before provider delivery. For later waits, prefer session_wait_reply per returned token; reuse it after an ordinary timeout for the same input. Without a token, use each last_line as from_line. sessions_wait_reply accepts no tokens; for a batch, use since from before the send.

wait_reply returns the last relevant indexed answer after confirmed logical completion, initially one second. Pending requests take priority over intermediate text. wait_first stops at the first conclusion. wait_background ignores answers during background work and waits for later intervals.""",
    "session/wait-reply": """Wait for confirmed logical completion or a blocking request. Sends nothing.
Prefer create/send wait_token: wait_token selects an accepted input using its stored admission cursor; reuse it after timeout or request resolution. No token: from_line=last_line.
For later work, omit the old token: line_num after replied/provider_error or an ignored background answer; otherwise since_line_num. Or after a concluded turn: after_turn_id=reply.logical_turn_id, from_line=reply.resume_from_line (skips reply-less turns). Repeat wait_background.
from_line/since: mutually exclusive, strict bounds. No token/bounds: after last user message; stale compute: last_line; unindexed: 0.
Confirm after one second without root activity, pending delivery, or assistant holds. A pending request takes priority over intermediate text; reply.request_id names it when known.
Exit 0 replied/awaiting_user_input; 5 timeout/ended/provider_error; 2 backend_gone; 1 wait_failed/refused.""",
    "sessions/wait-reply": """Wait for several sessions. Sends nothing. One wait_timeout covers all; wait_first stops at first conclusion. Same completion rules as session_wait_reply; wait_background applies per session.

Selection: listing filters UNIONED with session_ids; an id or filter is required. Hidden included, archived excluded, state=dead refused.

Prefer session_wait_reply per returned wait_token after a send. This plural tool accepts no tokens or from_line. For one cursor-based batch, use since (ISO 8601) from before the send. Otherwise start after each last user message, or current last_line if compute is stale; unindexed: 0.

Returns summary (total, replied, awaiting_user_input, concluded, all_replied) and reply per id; unknown id: unknown_session. Exit 0: inspect outcomes; 1: refusal. Retry a timed-out batch with since=batch start. To wait past an ignored background answer, use singular from_line=its line_num without the old token, with wait_background again.""",
}
