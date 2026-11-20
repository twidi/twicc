# Peer events in the timeline

Date: 2026-11-20
Status: Passed independent review (6 rounds), awaiting user approval.

## 1. Purpose

Peer messaging links this TwiCC instance to other users' instances (design 2026-07-24).
Today, nothing about peers reaches the timeline.
A pairing request or a message from a peer only shows in the peers panel, the inbox, a toast and the external notifications (Android push, Apprise).

The user wants the timeline to record what happens with peers:

- the life of each relation: requests, acceptance, refusal, revocation, breakage;
- the life of each message, received or sent: arrival, delivery to a session, resolution.

The goal is a durable record of "what happened with my peers at time T", in the same place as the rest of the activity.
Reading these events aloud (timeline speech) is a later step. It is out of scope here (section 11).

## 2. Current behavior

- `TimelineKind` (`src/twicc/core/models.py`) has no peer kind. No peer code path calls `record_event`.
- A `TimelineEvent` row with no session and no project is an **instance row**. Only `backend.*` rows are instance rows today.
  The feed shows instance rows in every scope: global, project, workspace (`src/twicc/core/services/timeline_feed.py`).
- The feed treats any row without a session as an instance row.
  A row with a project but no session does not exist today. The feed would show it in every scope.
- The CLI/MCP listing (`src/twicc/core/services/timeline_listing.py`) makes the same assumption.
- The browser list renders any row without a session as an instance line: no session block, no author (`frontend/src/utils/timeline/rows.js`).
- The "Done by" filter (`timeline_filters.AUTHORS`) has no peer author. A row with an unknown `(actor, via)` pair falls into "Unknown".
- Every row attached to a session also shows in that session's chat as an event notice, except the kinds the chat lists as hidden
  (`frontend/src/utils/chatEvents/history.js`, `HIDDEN_KINDS`).
- A peer message has a resolved place, read by the inbox and the push routing (`peer_message_routing`, `src/twicc/external_notifications.py`), in this order:
  1. its own local session: the delivery target for an inbound message, the sending session for an outbound one;
  2. else its hand-attached project, with no session;
  3. else the context of its thread: the nearest thread row that has a project (reply chain first, then the rest of the thread), with that row's own session when it has one;
  4. else nothing.
- The peer relation is human-only: no CLI or MCP command manages it (`src/twicc/core/services/peer_mutation.py`, module doc).
  An inbound message touches no agent until the user delivers it: this is the prompt-injection boundary (`src/twicc/core/services/peer_messages.py`, module doc).
  The agent surface of the peer list shows no address and only active or broken peers (`src/twicc/cli/peers.py`).

## 3. Scope

In scope:

- 18 new event kinds (section 4).
- Where each row belongs: session, project, or instance (section 5).
- A new "Done by" value: **Peer** (section 6).
- A new family **Peers**, and the place of the new kinds in the views (section 7).
- The wording, severity and click target of each row (section 8).
- The feed and CLI/MCP changes for rows with a project but no session (section 9).

Out of scope: section 11.

No backfill. The timeline records peer events from the deployment of this change. Older requests and messages get no row.

## 4. Event kinds

Names follow the timeline rule `subject.verb` (timeline design §4). All are point events, not intervals.

### 4.1 Relation

| Kind | When | Author |
|---|---|---|
| `peer_request.received` | A request creates a new pending request, or a broken or revoked peer asks to reconnect. Also a crossed request: both users added each other, and our pending sent request becomes a received one. A new request on a request that is already pending writes no row. | Peer |
| `peer_request.sent` | We send a pairing request, or we start a reconnection, and the other instance receives it. A failed send writes no row. A retry writes the row when it succeeds for the first time. | the requester (section 6) |
| `peer_request.verified` | The requester typed our verification code correctly. The Accept button unlocks. Once per request. | Peer |
| `peer_request.refused` | We refuse a received request or a received reconnection. | the requester |
| `peer_request.cancelled` | Four cases, told apart by author and data: the other instance withdraws its reconnection request (author Peer); we delete a pending request, sent or received (author: us); we cancel our own reconnection (author: us); a change of our local address removes every pending request and clears every reconnection in progress (author: the requester of the settings change, with the reason). | Peer or the requester |
| `peer.accepted` | The relation becomes active on our side. We accepted a received request (author: us). Or the other instance accepted our request (author Peer). This includes the case where its acceptance waits until our code submission is confirmed: the acceptance is still the other instance's. | Peer or the requester |
| `peer.revoked` | We revoke the relation: it was active or broken, and becomes revoked. A revoke on a peer already revoked writes no `peer.revoked` row. When it only clears a received reconnection in progress, it writes `peer_request.refused`. When it only clears our own sent reconnection in progress, it writes `peer_request.cancelled`. When it changes the state and also clears a reconnection, it writes `peer.revoked` only. | the requester |
| `peer.broken` | An active relation breaks: the other instance rejected our credentials, or our local address changed or was disabled. The reason is part of the row. | the requester of the action that revealed or caused it (a send, a settings change), else System |
| `peer.renamed` | We change the local name of a peer. The row keeps the old and the new name. | the requester |

### 4.2 Messages

| Kind | When | Author |
|---|---|---|
| `peer_message.received` | A paired instance sends us a message or a reply. | Peer |
| `peer_message.delivered` | We deliver a received message to a session. **Every delivery** writes a row, a redelivery to another session included. | the requester |
| `peer_message.done` | We resolve a received message as dealt with, without an agent. | the requester |
| `peer_message.refused` | We refuse a received message. | the requester |
| `peer_message.session_linked` | A delivery to a new session gets its session after the fact (the draft became a real session). | the requester |
| `peer_message.project_changed` | We attach a project by hand to a message, change it, or remove it. | the requester |
| `peer_message.sent` | We send a message or a reply, and the other instance accepts it. | the sender (section 6) |
| `peer_message.failed` | A stored outbound message ends as failed (the other instance could not be reached or rejected it). A send refused before any message is stored (unknown or inactive peer, invalid title, message too large…) writes no row: the sender gets the error directly. | the sender |
| `peer_message.resolved` | The other instance tells us how it resolved one of our messages: delivered, done or refused. | Peer |

Rules:

- A resolution of a received message can change later (design 2026-09-01). **Each change writes a row.** These changes are rare.
- `peer_message.sent` and `peer_message.failed` exclude each other: one stored outbound message writes one of them.
- `peer_message.resolved`: the other instance reports every resolution, but our side keeps only the first one. So one row at most per sent message. A message already failed on our side gets no `resolved` row.

### 4.3 Excluded

| Event | Why |
|---|---|
| A pending request dropped, a received reconnection cleared, or a verification code regenerated, after too many wrong codes | It is the protection against a guessing attacker. The timeline must not echo the attack. |
| Our own code confirmed by the other instance (requester side) | The user did it themselves. It has no outcome of its own: the outcome is `peer.accepted`, if the other user accepts. |
| Attachments purged, 7 days after a resolution | Maintenance. It changes nothing for the user. |
| A new request on a request already pending (it can replace the claimed name, the token and the code), or a replayed message | The owner's decision: one row per request. Section 10. |

## 5. Where a row belongs

### 5.1 Rule

A row takes a session when one is known, else a project when one is known, else nothing.

| Events | Session | Project |
|---|---|---|
| Relation events (4.1) | never | never |
| Message events (4.2) | the message's place at the time of the event, in the order of section 2 | the project of that place |

For a message, the place is exactly what the inbox and the push routing compute today (`peer_message_projects_map`, `peer_message_routing`). In order:

1. its own local session, with that session's project;
2. else its hand-attached project, with no session;
3. else the context of its thread, as in section 2;
4. else nothing: an instance row.

Special cases:

- `peer_message.delivered`: the session is the delivery target, when it exists. A delivery to a new draft session has no session yet. Its row **never takes the thread's session**: in that session's chat it would read as a delivery there, while the message goes elsewhere. It takes the project of the general rule (hand-attached, else the thread's), with no session, else nothing. The later `peer_message.session_linked` row takes the new session.
- Relation events never take a session, `peer.broken` included, even when a send from a session revealed it. The `peer_message.failed` row of that send is in the session's chat. The breakage stays visible in every scope, even when that session is hidden or muted.
- `peer_message.project_changed`: the attach operation exists only for a message with no own session (`attach_project` refuses the others). The row takes no session. Its project is the new one. When the project is removed, the row takes the removed project.

The place is fixed when the row is written. Rows are append-only: a later delivery or a later project change does not move older rows.

### 5.2 Visibility

| A row with… | Shows in… |
|---|---|
| a session | that session (timeline filter and chat), its project, the workspaces of that project, the global timeline |
| a project and no session (a **project row**, new) | that project, its workspaces, the global timeline |
| neither (an instance row) | every scope, as today |

The other filters apply as today:

- A session filter shows the rows of that session only. Project rows and instance rows do not show.
- A provider filter keeps every row without a provider (filters design 4.5). Project rows and instance rows have no provider. They stay.
- The rows of a hidden session, and of a muted one unless muted sessions are included, stay out. Project rows and instance rows are never excluded by this rule.
  Peer rows attached to a session follow this rule like every other row of that session, the "needs you" rows included.
  Example: a reply to a message sent by a hidden agent session takes that session (rule 3 above). Its row stays out while the session is hidden, and shows when the session is shown again.
  The user still learns of the reply: the inbox, the toast and the external notifications do not depend on the timeline.

### 5.3 Chat

A row attached to a session shows in that session's chat as an event notice, like the other session rows.
Example: a delivery shows its row (section 8.1) in the target chat. The chat uses the same wording as the timeline.
No peer kind joins `HIDDEN_KINDS`.

## 6. Authors

### 6.1 New author: Peer

A row caused by the other instance has:

- `actor = external`, `via = peer`;
- `actor_ref` = the peer id;
- `actor_name` = the peer's label at the time of the event: its local name, else the name it claims.

The "Done by" filter gets a new value, **Peer**. It matches exactly these rows.
The browser shows "by <peer label>", like "by <MCP client name>" for an external MCP.

A received request is not authenticated until the user accepts it. A reconnection or a crossed request matches an existing peer by its address only.
So every row about a received request or reconnection that is not accepted yet never uses the local name, whatever its author:
`peer_request.received`, `peer_request.verified`, `peer_request.refused`, and `peer_request.cancelled` for a received request.
Their label is always the name the request claims, shown as a claimed name.
"Not accepted yet" is the state at the time of the event: these rows keep this rule after a later acceptance.

On every other row, a label that falls back to the claimed name (a peer with no local name) also renders as a claimed name. An unauthenticated reconnection request can change that claimed name.

A peer can also have no name at all: a request we send without a local name has none until the other instance answers. Its rows then show the address the user typed, in the browser only.
It renders as plain text, as the peers panel and the push already do.

### 6.2 Other authors

Every other row follows the existing origin rules (actor-origin design 2026-10-14):

- **The requester**: the user from the UI, the CLI or the RPC, or an agent through the CLI or MCP, from the request that caused the change.
- **The sender** of a message: the origin of the send request, by the same rules. Examples: a message the user writes in the composer is authored by the user; a message an agent sends is authored by that agent, with its session when known; a human CLI send or an external MCP client keeps its own origin.
- **System**: a change no request caused. No peer row is expected to use it today: a breakage is found inside a send or a settings change (section 4.1). It stays the fallback when no origin is known.

### 6.3 Rendering

Today an instance line shows no author. Peer instance rows and project rows show their author, like session rows do.
A project row names its project where a session row names its project: global, workspace, and a project page when the row's project is one of its worktrees.

## 7. Families and views

### 7.1 Family

New family **Peers** with the 18 kinds of section 4. Every kind stays in exactly one family (pinned by a test).

### 7.2 Views

| View | Question it answers | Peer kinds |
|---|---|---|
| All | everything | all 18 |
| Messages | what was said | `peer_message.received`, `peer_message.sent` |
| Activity (API key `without_turns`) | everything but the message and turn rows | all 18 |
| Waits and problems | where I am needed, what went wrong | needs you: `peer_request.received`, `peer_request.verified`, `peer_message.received`; their settlement: `peer.accepted`, `peer_request.refused`, `peer_request.cancelled`, `peer_message.delivered`, `peer_message.done`, `peer_message.refused` (all rows of these kinds, including the few that settle a sent request or repeat a delivery: accepted for simplicity); problems: `peer_message.failed`, `peer.broken` |

Rules:

- Today Messages and Activity are complements: Activity is every kind outside the Messages view (`timeline_filters.py`). `peer_message.received` and `peer_message.sent` are in **both** views. This is a deliberate overlap.
- The session chat loads its notices from the Activity view (`frontend/src/stores/data.js`). The overlap keeps these two kinds in the chat (section 5.3).
- A "needs you" row is a point event, not an interval like `awaiting_input`. The view also shows the row that settles it, as it shows `awaiting_input.ended` for a wait.
  Some cases have no settling row in this view: a request dropped or a reconnection cleared after wrong codes (section 4.3), a withdrawal beyond the budget (section 10), a received reconnection cleared by the revoke of a broken peer (it writes `peer.revoked`, which is not in this view). Their "needs you" row stays alone. Accepted.

## 8. Display

### 8.1 Wording

One short sentence per row, with the peer label and, for a message, its title. All text goes through i18n, in the 5 catalogs.
The sentence depends on the author where section 4 gives one kind several meanings.

Examples (English source):

| Row | Wording |
|---|---|
| `peer_request.received` | Pairing request from Alice (https://alice.example) |
| `peer_request.received`, reconnection | Alice asks to reconnect |
| `peer.accepted`, by us | Pairing with Alice accepted |
| `peer.accepted`, by the peer | Alice accepted the pairing |
| `peer.broken` | Relation with Alice broken: Alice rejected our credentials |
| `peer_message.received` | Message from Alice: "Deploy notes" |
| `peer_message.delivered` | Message from Alice delivered: "Deploy notes" |
| `peer_message.resolved`, refused | Alice refused "Deploy notes" |

The text of a message is not shown. It stays in the inbox (section 10).

### 8.2 Severity

| Row | Severity |
|---|---|
| `peer_message.failed` | danger |
| `peer.broken` | warning |
| every other peer row | neutral |

### 8.3 Click

| Row | Opens |
|---|---|
| a relation row | the peers manager, on that peer when it still exists |
| a message row | the inbox, on that message when it still exists |

A deleted peer (a refused or removed pending request) opens the manager without a selection. A message is never deleted (its peer link is protected and history survives revocation), so a message row always finds its message; a load failure shows the review dialog's error, as today.

## 9. Feed and listing

### 9.1 Behavior

The browser feed (`GET /api/timeline/`, first pages, `before` pages, `after_id` fetches, the click boundary) and the CLI/MCP listing apply the scope rule of section 5.2: session rows, project rows, instance rows.
Each keeps its current handling of hidden and muted sessions (the CLI excludes hidden sessions only, as today).
A project scope keeps including its worktrees, as today: a project row of a worktree shows on its main project's page.
Today both read every row without a session as an instance row. With this change, an instance row is a row with **no session and no project**. A project row follows the project scope.

### 9.2 Performance

The feed is tuned for SQLite without ANALYZE, as in production. The changes keep that tuning:

- A first page and a `before` page keep one ordered index walk per query, stopping at one page plus one row. No query sorts its whole scope.
- Rows without a session are rare: on the owner's production database, 277 of 20 867 rows, all `backend.*`. Peer rows add few.
  Reading the rows without a session of a scope on the session index stays cheap. Checked with `EXPLAIN QUERY PLAN` on that database: an extra condition on the project, kept out of the index choice, keeps the session index.
- The `after_id` fetch keeps its primary-key range.
- Two new filters select so few rows that an ordered walk of the scope would read the whole scope before the page fills. Two filters already have this problem: the `twicc` family alone and the external MCP author alone. The new filters get the same kind of treatment:
  - **the Peers family alone**: no query may sort all peer rows. For example, an ordered walk per peer kind on the kind index, merged as the feed already merges its queries. Each walk stops at one page plus one row;
  - **the Peer author alone**: an index serves it in order. The external authors (external MCP, Peer, and any later external path) share one partial index: `actor = 'external' AND via IS NOT NULL`. An author filter walks only the rows of the external authors; their volumes stay modest. The index leaves out the rows with `actor = 'external'` and no `via`: user messages and compaction requests read from a session file without a TwiCC send, which can be many for some users.
- Peer rows stay rare under unauthenticated abuse: rows caused by unauthenticated requests have a budget (section 10). Without it, a hostile sender could grow the set of rows without a session without end. Every query that walks that set (the instance query of a project or provider page, the `twicc` family alone) would slow down, not only the new shapes.
- A paired peer is trusted, as in the peer messaging design: it can already fill the inbox without limit. A flood from a paired peer is not bounded here. Revoking the peer is the remedy. The benchmark uses a realistic share of peer message rows.
- The opt-in benchmark `tests/test_timeline_filters_bench.py` (one million rows, 3 scopes, 2 pages) gets cases for project rows, the Peers family alone, the Peer author alone, the Peer author with another family, and the external MCP author alone.
  **All** cases, old and new, also run with the volume the budget allows over several years of continuous abuse. Bounds stay the same: under 100 ms for a single filter, under 500 ms for a combination.

### 9.3 CLI and MCP

The CLI/MCP listing (`twicc timeline`) is read by agents and by external MCP clients.
Peer rows reach it in a **redacted form**. It keeps the agent surface of peer messaging: no address, no claimed name, no remote-chosen text before the user routed the message to a session.

| Data | In the CLI/MCP projection |
|---|---|
| peer address | never |
| a name claimed by a request (the rows of section 6.1 that use it) | never |
| the id of a peer, and its current local name (the name the user gave, read at read time) | only when the peer is active or broken at read time, as in the agent peer list. Never a stored label and never a name the other instance claims: a peer accepted without a local name shows no name. |
| the title and the message id of an inbound message (both chosen by the other instance) | only when the message has a delivery target session at read time. A delivery to a new draft that never became a session does not count. A later done or refused keeps the exposure. |
| the message id and the title of an outbound message | yes |
| any peer id or name on the rows of section 6.1 (a request or reconnection not accepted yet) | never |
| the old and new names of `peer.renamed` | never: only the current local name, under the rule above |
| kind, time, author type, reason, status, session, project | yes |
| the author reference and name of a non-peer author (a session, an MCP client) | yes, as on every other row today |

The redaction applies at read time. The stored row keeps the full data of section 10 for the browser.

Other rules:

- Project rows follow the project scope, as in the browser feed.
- A CLI filter on session properties treats a project row like an instance row.
- The CLI has no family, view or author filter today. This change adds none.
- The documentation of the timeline command and of the `twicc-timeline` skill describes the peer rows and their redaction. A `SKILL.md` change bumps the plugin version.

## 10. Content, privacy and abuse

A row keeps what the wording and the click need:

- the peer id and its label at the time of the event;
- the peer address, for a request;
- the message id and its title, for a message;
- the reason, the status or the old and new values, where the kind has them.

A row never keeps:

- a token, or the verification code;
- the text of a message, its attachments, or the delivery note.

Remote-controlled strings (claimed name, address, title) are bounded by the existing peer limits. They render as text.

Abuse:

- `peer_request.received` comes from an unauthenticated endpoint. A row is written only when a request creates a new pending request or a new reconnection (section 4.1). A new request on a request already pending writes no row.
  The existing limits only slow the rest down. A hostile sender can cycle without any user action:
  - a new request, then wrong codes until it is dropped: about one row per minute per source IP; up to 20 cycles at a time with many source IPs;
  - a reconnection request that claims the address of a broken or revoked peer, then its withdrawal: two rows per cycle, about ten rows per minute per source IP. The withdrawal endpoint has no rate limit.

  The rate limits key on the source IP. Behind a reverse proxy, every request has the proxy's IP, and the limits become global.

  **Budget:** the rows caused by an unauthenticated request (`peer_request.received`, and `peer_request.cancelled` when the other instance withdraws) share one global budget: **at most 20 rows per rolling 24 hours**. Beyond it, the request is handled as today (state, toast, push), but writes no row.
  `peer_request.verified` stays out of the budget: it needs the code the user gave out of band, and it writes at most one row per request.
  Real pairing requests are a few per month: outside an attack, the budget never limits them. Under abuse, the set of rows without a session stays small (section 9.2).
  Trade-off, accepted: an attacker can use the whole budget in minutes. A real request on the same day then writes no row. Its toast and push still fire.
- `peer_message.received` only comes from paired instances. A replayed message (same message id) writes no row.

Retention: rows without a session are deleted only by a full reset of the timeline (`sync --reset`), as every row. Deleting a session deletes its rows, its peer rows included, like every other row of that session. Accepted.

Reliability:

- A row is written only after the peer change succeeds.
- A failure to write a row never affects the peer operation (timeline rule: the recording never raises into a writer).
- The database uniqueness rule on `dedupe_key` does not cover rows without a session. The recording service checks it in the application. Peer rows must not depend on the database rule: each write site writes its row once, and a write site that needs a dedupe key (a retried send) relies on the application check, which runs under the database write lock.

## 11. Out of scope

- Timeline speech for peer rows (web and Android). The existing readers read only their own kinds. They ignore the new ones.
- Changes to Android push or external notifications.
- A backfill of older requests and messages.
- The events of section 4.3.

## 12. Acceptance

- Each event of section 4 writes one row of its kind, with the author of section 6, in the place of section 5.1, within the budget of section 10.
- Beyond the budget, an unauthenticated request writes no row. Its state change, toast and push are unchanged. The budget is shared by `peer_request.received` and the peer's withdrawals.
- No event of section 4.3 writes a row.
- A project row shows in its project, in the workspaces of that project and in the global timeline. It does not show in another project. A project scope keeps including its worktrees (section 9.1).
- An instance row still shows in every scope.
- The Peers family and the Peer author filter return exactly the peer rows and the peer-caused rows.
- The views contain the kinds of section 7.2.
- Every row has a translated wording in the 5 catalogs, the severity of section 8.2 and the click target of section 8.3.
- A session-attached peer row shows in that session's chat.
- The CLI/MCP listing applies the project-row scope rule and the redaction of section 9.3. No address, claimed name or undelivered inbound title reaches it.
- The benchmark passes its bounds with the new cases.
