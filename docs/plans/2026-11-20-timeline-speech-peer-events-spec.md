# Peer events in timeline speech

Date: 2026-11-20
Status: Passed independent review (6 rounds), awaiting user approval.

## 1. Purpose

Timeline speech reads new timeline rows aloud. A user who walks with earbuds hears what happens without looking at the screen.
Today it reads assistant messages (all of them, or only the final ones) and completed manual compactions: the user follows the progress of the work and knows when to step in.

The timeline now records 18 peer-messaging kinds (spec `docs/plans/2026-11-20-timeline-peer-events-spec.md`).
This spec decides which of them timeline speech reads, and how.

Rule: a row is read when it tells the listener something they do not already know **and** that can make them act, or that reports the progress of work in progress.
An action the listener just did is not read. The delayed result of their action is read (like a manual compaction that completes later).

## 2. Current behavior

- Two readers exist:
  - the **web reader** in the browser (`frontend/src/stores/timelineSpeech.js`);
  - the **native reader** in the backend, which drives the Android app (`src/twicc/tts/native_timeline.py`). The Android app keeps its listening state and replays it without the WebView (`android/policy/.../TtsState.kt`).
- Both read only these kinds: `assistant_message.sent` (ordinary mode), the final message of `turn.ended` (final-only mode, the default), and `compaction.completed` with trigger `manual` (both modes).
- In final-only mode, the native reader reads a range filtered to three families: turns, organization, compactions (`native_timeline.py`, around line 473). No peer row reaches it in that mode. The web reader prunes its pending rows the same way (`timelineSpeech.js`, around line 205).
- An announcement precedes a row when the context changes: the project name, then the session title. After a long silence, the full context is announced again.
- The spoken text of a compaction is a fixed sentence. The backend has no translation catalog: the browser sends its localized sentence in `tts.listen` (`compaction_text`). The backend falls back to English for an older app.
- Hidden sessions: the backend feed both readers read from leaves out the rows of a hidden session (`timeline_feed.py`, `visible_sessions_q`). Each reader checks again on its side, including a cutoff for a session hidden then shown again (`timelineSpeech.js`, `hidden()`; `native_timeline.py`).
- Muted sessions: both readers ask the feed to include them (`timelineSpeech.js`, `include_muted: '1'`; `native_timeline.py`, `include_muted=True`), then skip them on their own side unless the listener includes muted sessions.
- Both readers skip every row whose project is not in their scope: the web reader keeps per-project boundaries (`timelineSpeech.js`, around lines 246 and 503), the native reader too (`native_timeline.py`, around lines 380, 498 and 705). A row without a project (an instance row) is never read.
- Peer rows (spec of the peer events, sections 4 and 5):
  - relation rows have no session and no project;
  - message rows take a session, else a project, else nothing;
  - a received message with no session of its own takes the context of its thread: the nearest thread row that has a project, with that row's session when it has one. For a reply to one of our messages, that is usually the session that sent our message, but it can be the target session of an earlier delivery, or no session at all (a project row);
  - message rows store the message title. For a received message, the title is chosen by the other instance; for a message we sent, it is ours.

## 3. Scope

In scope:

- which peer rows are read, by kind and author (section 4);
- the sentences, in the 5 languages (section 5);
- the context announcement for rows without a session (section 6);
- received messages of hidden or muted sessions (section 7);
- the data the sentences need (section 8);
- both readers and the Android app (section 9).

Out of scope: section 11.

## 4. What is read

"You" is the listening user: a row authored by the user (actor `user`) is not read, except where a line says otherwise.

| Row | Read when | Why |
|---|---|---|
| `peer_message.received` | always (authored by the peer) | the main case: a message waits for your decision |
| `peer_request.received` | always | a request waits for you |
| `peer_request.verified` | always | you can accept now |
| `peer.accepted` | authored by the peer | the delayed result of your request |
| `peer_message.resolved` | always (authored by the peer) | the delayed result of your send, or of an agent's |
| `peer.broken` | reason `remote_credential_rejected`, whatever the author (the send that revealed it is often yours, but the other instance caused it) | your messages no longer go through. A breakage caused by your own address change is not read. |
| `peer_message.failed` | not authored by the user | a send you did not make failed (agent, external client, or any other author) |
| `peer_message.sent` | authored by an agent or an external MCP client | someone wrote to a peer on your behalf. Other non-user authors (system, unknown) are not read. |
| `peer_request.cancelled` | authored by the peer (a withdrawn reconnection), and only when its `peer_request.received` row was read | closes a request heard before. A withdrawal of a request the listener never heard is not read. |

A "needs you" row (`peer_request.received`, `peer_request.verified`, `peer_message.received`) is dropped when it is already settled at the time its sentence is built: the request accepted, refused or gone, the message no longer pending. It no longer needs the listener: they acted on it, or it ended without them (withdrawn, cancelled by an address change, dropped after wrong codes).

Every other peer row is not read: the sent and refused requests, the user's cancellations, acceptances, revocations and renamings, the user's deliveries, resolutions, project changes and session links, and every send or failure authored by the user.

Peer rows are read in both modes (all messages, final messages only). Summaries never apply to them.
In final-only mode, both readers must therefore take the peer rows of this section into their source and keep them pending: the native final-only range includes them.

## 5. Sentences

### 5.1 Rules

- One fixed sentence per case, translated in the 5 catalogs, following `docs/i18n-glossary.md` (peer → fr "pair", pairing → "appairage", relationship, request, refuse…) and each language's register (fr "vous").
- `{peer}` is the peer's **local name** (the stored name field), never the field that holds the name the other instance claims. When the peer has no local name, the sentence uses its "a peer" variant.
  The accept dialog prefills the local name with the claimed name, and keeps the claimed name when the user clears it (`PeersManagerDialog.vue`). A local name can therefore be the claimed name: the user confirmed it by accepting. This is accepted: the user saw the name when accepting.
- `{title}` is read only when it is the title of a message **we** sent: the outbound message of `sent`, `failed` and `resolved`, or our message that a received reply answers. The title of a received row is never read.
  The reply composer prefills the title with "Re: " and the received title. A sent title can therefore repeat a remote string: the user (or the agent) confirmed it by sending. This is accepted.
- A received message uses the reply sentence only when it answers one of **our** messages. A reply to a received message, a reply whose parent is unknown, a new message, and an older row use "{peer} sent you a message.".
- The title comes last, after a colon. A sentence without a title exists for each titled case, for a message with an empty title.
- Read strings are bounded in length, like on screen.

### 5.2 Table (English source, French)

| Case | English | French |
|---|---|---|
| received, new message | {peer} sent you a message. | {peer} vous a envoyé un message. |
| received, new message, no name | A peer sent you a message. | Un pair vous a envoyé un message. |
| received, reply to one of our messages | {peer} replied to your message: {title}. | {peer} a répondu à votre message : {title}. |
| received, reply, no name | A peer replied to your message: {title}. | Un pair a répondu à votre message : {title}. |
| request received | A new pairing request has arrived. | Une nouvelle demande d'appairage est arrivée. |
| request received, reconnection | A reconnection request has arrived. | Une demande de reconnexion est arrivée. |
| request verified | The verification code was entered: you can accept the request. | Le code de vérification a été saisi : vous pouvez accepter la demande. |
| accepted by the peer | {peer} accepted your pairing request. | {peer} a accepté votre demande d'appairage. |
| accepted by the peer, reconnection | {peer} accepted the reconnection. | {peer} a accepté la reconnexion. |
| resolved, delivered | {peer} passed your message to an agent: {title}. | {peer} a transmis à un agent votre message : {title}. |
| resolved, done | {peer} handled your message: {title}. | {peer} a traité votre message : {title}. |
| resolved, refused | {peer} refused your message: {title}. | {peer} a refusé votre message : {title}. |
| broken (credentials rejected) | {peer} no longer accepts your messages: the relationship is broken. | {peer} n'accepte plus vos messages : la relation est rompue. |
| failed, not by the user (one sentence for every author) | A message to {peer} could not be sent: {title}. | Un message pour {peer} n'a pas pu être envoyé : {title}. |
| sent, by an agent | The agent sent a message to {peer}: {title}. | L'agent a envoyé un message à {peer} : {title}. |
| sent, by an external client | An external client sent a message to {peer}: {title}. | Un client externe a envoyé un message à {peer} : {title}. |
| reconnection withdrawn | The reconnection request was withdrawn. | La demande de reconnexion a été retirée. |

The no-name and no-title variants of the other rows follow the same pattern: "a peer" in the place of the name ("A peer refused your message: {title}.", "A message to a peer could not be sent: {title}." / "Un message pour un pair n'a pas pu être envoyé : {title}.", "The agent sent a message to a peer: {title}." / "L'agent a envoyé un message à un pair : {title}."), and the sentence without ": {title}" when the title is empty.
The owner chose these sentences by listening to them (inline page of 2026-11-20). The plan writes the de, es and pt-BR versions.

## 6. Context announcement

- A row with a session keeps the current announcement: project, then session, when they change.
- A row without a session starts with the introduction **"Peer messaging."** (fr "Messagerie entre pairs."). A project row announces its project first, when it changes.
- The introduction is a context like the others: it is said when the previous spoken row had another context, and again after the long silence that already resets the context. It is said once while the context stays the same.
- The context is the pair (spoken project, session or introduction). A change of either part is a context change. Example: after a project row, an instance row has no project to announce, so its context changes and the introduction is said again.
- Relation rows and every row without a project are read in every scope, like the instance rows they are. Both readers stop skipping rows without a project.

## 7. Received messages of hidden or muted sessions

- A received message (`peer_message.received`) is read even when its session is hidden, or muted and muted sessions are not included.
  Every received message needs the user's decision: it must not stay silent because the session that sent the original message is an agent session the user hid or muted.
- It stays out of the timeline display, as today (peer events spec, section 5.2). The feed the display uses keeps its exclusion. In both readers, speech gets these rows through a source only speech uses. The exemption also covers the cutoff of a session hidden then shown again.
- For a hidden session, the announcement does not name the session: the row is announced as a row without a session (its project, then the introduction). A muted session keeps the normal announcement.
- The hidden and muted states are read when the sentence is built, like the local name: a session hidden at that moment is not named.
- Rows of muted sessions reach the readers (once the final-only source includes the peer rows, section 4): the exemption is on the reader side. Rows of hidden sessions do not: the speech-only source carries them.
- The speech-only source covers the same range as the reader's main source: from the activation boundary during bootstrap, from the id cursor afterwards, and it follows the main source's resets (a reload after a truncated page, a fresh recovery). It never scans the whole history again, and a row it carries is read once.
- A reading starts only when both sources are caught up to the same point, so the watermark never drops a row the speech-only source delivers later than the main one.
- The speech-only source carries every received message of its range that has a session, whatever the hidden state when it reads; a row the main source also delivers is read once. A session shown between the two reads can therefore not lose its row.
- No other peer kind and no other row of these sessions is read.

## 8. Data the sentences need

- `peer_message.received` records whether it answers one of our messages, and the title of that message. Both are copied when the row is written. It is never the title of a received message.
- That title is ours: the CLI/MCP projection treats it like the title of an outbound message (peer events spec, section 9.3): it is kept. The projection already shows that a received row exists.
  The documentation of the timeline command and of the `twicc-timeline` skill, and the redaction description, say so (they state today that an inbound title only appears after delivery). A `SKILL.md` change bumps the plugin version.
- `peer.accepted` says whether it ends a reconnection or a first pairing.
- Every other sentence uses data the rows already store: the kind, the author, the reason, the status, `direction` and `reconnect` of request rows, the peer id, the outbound title.
- The peer's current local name is read when the sentence is built, not stored with the speech.
- Rows written before this change lack the new data: a received message uses "{peer} sent you a message.", and `peer.accepted` uses "accepted your pairing request".

## 9. Readers

- Both readers apply sections 4 to 8 the same way. The same rows give the same sentences.
- The native reader has no translation catalog. The browser sends the localized sentences as templates with their slots (`{peer}`, `{title}`), and the localized introduction, when it enables native listening, as it does for the compaction sentence. The backend fills them.
- The recovery data that keeps pending peer rows (the pending rows that survive a non-fresh recovery, below) follows the same rules: the app sends it only when it has some; an older app keeps today's recovery behavior (in final-only mode it loses them, as it loses compactions today); a backend downgrade refuses a replay that carries it, the same accepted risk.
- An activation that holds no templates (an older Android app, or an activation started before the upgrade, which the app replays as stored) uses the English sentences and the English introduction "Peer messaging." until the next activation. The browser comes from the backend, so a current page never sends templates to an older backend. The app sends the templates only when it has some, like the compaction sentence. After a backend downgrade, an app that replays stored templates is refused by the older protocol: the same accepted risk as the compaction sentence today.
- The Android app keeps the templates in its listening state and replays them on recovery and resume, without the WebView, as for the compaction sentence.
- A pending peer row survives a non-fresh recovery of the native reader (a short network loss, a reopened native session), from either source, like a pending final-message obligation. Today, in final-only mode (the default), such a recovery keeps only the final-message obligations and loses any other pending row, a pending manual compaction included; manual compactions get the same protection. In ordinary mode, the existing cursor already keeps pending rows.
- The existing reading rules stay, for peer rows as for manual compactions: the activation boundary (rows at or before the start are not read), the watermark (rows older than the last started reading, minus its margin, are not read), the backlog rules after a network loss, deduplication.

## 10. Safety

- A claimed name is never read (section 5.1).
- The only titles read are ours.
- Every string read is bounded in length.
- The abuse budget of the peer events spec (section 10) already bounds unauthenticated rows. Speech adds no new path for them: the only unauthenticated rows read have fixed sentences without any remote string.
- Accepted noise: an attacker can use the whole budget in minutes, up to 20 fixed sentences in a burst; a paired peer's message flood is not bounded (peer events spec, section 9.2) and each message is read. The remedies are to stop listening, and to revoke the peer.

## 11. Out of scope

- Reading peer rows in the timeline display or the chat: unchanged.
- A sentence per non-read row.
- Coalescing a burst of received messages or requests into one sentence.
- Rows written before this change: no backfill.

## 12. Acceptance

- Each row of section 4 is read in both modes, by both readers, with the sentence of section 5. No other peer row is read.
- A row authored by the user is not read, except the cases section 4 names.
- The claimed-name field and a received row's own title are never read (a local name or a sent title that repeats a remote string is accepted, section 5.1).
- A row without a session starts with "Peer messaging." when the context changes, and not again while the context stays the same.
- A relation row is read in every scope, by both readers.
- A received message of a hidden or muted session is read; it stays out of the timeline; a hidden session is not named.
- An older Android app, an activation started before the upgrade, or an older row gives the English or untitled sentence, never an error.
- A pending peer row (and a pending manual compaction) survives a non-fresh native recovery, from either source.
- A row that both sources deliver is read once, and a reading starts only when both sources are caught up.
