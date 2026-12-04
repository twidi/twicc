# Anchor the sent message, and show mid-turn sends at once — design

Status: reviewed at spec level (independent adversarial review, both parts PASS); awaiting owner approval.

## 1. Intent

Most chat apps follow the bottom of the conversation while the agent answers. The text the user reads keeps moving. To stop it, the user scrolls up, then must find their place again.

The owner wants to test the alternative seen in recent chat apps (ChatGPT, Claude.ai): when the user sends a message, the message moves to the **top of the visible area**, the answer streams in **below it**, and **nothing scrolls by itself**. The user scrolls when they want to read further.

This is an **experiment**. It ships as an opt-in setting in the Sessions section of the settings (a local UI setting, not a per-session agent setting), off by default. The owner will judge it by use.

While designing it, a second gap appeared: a message sent **while the agent works** (mid-turn) shows nothing until the agent picks it up, which can take seconds or minutes. The anchor mode needs something to anchor at send time, and every user benefits from seeing their message at once. This design therefore has two parts:

- **Part A — mid-turn optimistic bubble.** Always on, for every user.
- **Part B — anchor mode.** The experimental setting. It depends on Part A for mid-turn sends.

## 2. Goals, non-goals, anti-goals

### Goals

- A message the user sends shows at once, whether the agent is idle or working (Part A). Exception: a `/` command sent while the agent works (§A1).
- With the setting on, a message the user sends from this tab lands at the top of the visible area, and the view never moves again without a user action until the next send (Part B).
- A long anchored message does not push the answer out of view: it is clamped to half the visible height, with a "Show more" control.

### Non-goals

- No change to the default behaviour (setting off) other than Part A.
- No backend change. The reloaded history shows each message at its real position.
- No change to the idle bubble (a send while the agent does not work): its position, its single slot and its clearing rules stay as they are.
- No anchoring for messages that the user does not send from this tab (another device, a parent session through `send_message`, text typed in the hybrid CLI terminal, peer messages).
- No anchoring in subagent views (they have no composer).
- No change to the shared-session page (`frontend/src/share-session/`).
- No "Show less" control: expanding a clamped message is one-way.

### Anti-goals

The design fails, even if it technically works, when:

- the view moves by itself while the setting is on (a follow-the-bottom path left active, a late jump when a real line replaces a bubble);
- a mid-turn bubble splits a collapsed tool group, or lands in a place where the user cannot find it;
- a sent message silently disappears while the page stays open (a bubble removed with no real line and no recovery path). A reload or a session unload is the accepted exception (§A6).

## 3. Current state (verified)

### Follow-the-bottom today

There is **no auto-scroll setting**. The list follows the bottom when the user is within 150 px of it. Several independent paths do it:

| # | Path | Where |
|---|---|---|
| 1 | Native `overflow-anchor` on a 1 px sentinel, enabled only while `.at-bottom` is set by an IntersectionObserver | `frontend/src/components/virtual-scroller/VirtualScroller.vue` (template sentinel, `.at-bottom` CSS) |
| 2 | New visual items while at bottom → `scrollToBottomUntilStable()` | `SessionItemsList.vue`, watcher on `visualItems.value?.length` |
| 3 | Session object replaced (same id, already loaded) while at bottom | `SessionItemsList.vue`, the session watcher (`!isFirstLoad && !sessionChanged` branch) |
| 4 | `requestScrollToBottomIfNeeded` (auto-opened diffs in `ToolUseContent.vue`) | `SessionItemsList.vue` `provide(...)` |
| 5 | Session-event structural transaction deciding `'bottom'` | `SessionItemsList.vue` (`planEventScrollRestore`, `frontend/src/utils/chatEvents/scroll.js`) |
| 6 | Gap loading that started at the exact bottom | `SessionItemsList.vue` `executePendingLoad` |
| 7 | KeepAlive reactivation with new items while near bottom | `SessionItemsList.vue` `handlePostResume` |
| 8 | Footer-motion chat pin: while at bottom, a footer change (pending-request form, goal block, hybrid notice, footer shape) rewrites `scrollTop` to keep the bottom in view | `frontend/src/composables/useFooterMotion.js` (`capturePin`), enabled in `SessionItemsList.vue` (`pinEnabled`) |

Two more paths scroll to the bottom **unconditionally**. They are placements, not follows:

- opening a session (first load or session change), including the first load that runs in the same mounted list when a Claude draft becomes a real session;
- `onComputeCompleted` in `SessionItemsList.vue`, when the metadata compute finishes for a session the list already shows.

The streaming → real item swap preserves the reading position (height floor, then restore), but only when the view is **not** at bottom: near the bottom, it returns early and leaves the scroll to follow-the-bottom (`store.$onAction` on `_retireStreamingBlocks` in `SessionItemsList.vue`).

The scroll bounds of the virtual scroller come from `totalHeight` (sum of item heights): every explicit scroll clamps to `totalHeight - viewportHeight` (`frontend/src/composables/useVirtualScroll.js`, `scrollToIndex`, `scrollToAnchor` and others).

The chat navigation toolbar has a "bottom" button (`ChatNavToolbar.vue`); the command palette has the same move. Its enabled state comes from the sentinel (`frontend/src/composables/useChatNavigation.js`, `canGoBottom`).

### Optimistic bubble today

- `registerOutgoingSend` (`frontend/src/stores/data.js`) shows a bubble only when the process state is not `ASSISTANT_TURN` (`optimisticShown`). Besides the composer, it serves Retry (`FailedSendBanner.vue`), `GoalBlock.vue`, `ApiError.vue`, `PlanImplementationBody.vue` and `asyncQuestionState.js`.
- `localState.optimisticMessages` holds **one** bubble per session, with the fixed synthetic line number `-2000` (`SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE`, `frontend/src/constants.js`). A second send overwrites the first.
- The bubble is appended at the **end** of the item list in `recomputeVisualItems`. Several later steps assume synthetic rows are trailing (the `syntheticKind` tagging loop, `realEnd` in `frontend/src/utils/chatEvents/placement.js`, `markLiveTimestampAnchor` and the conversation-mode block computation in `frontend/src/utils/visualItems.js`).
- Live WebSocket additions clear the bubble on **any** incoming `user_message`, matching or not (`addSessionItems`). API loads clear it only on a content match (`clearOptimisticMessageIfMatched`, `userMessageMatchesOptimistic`: text, else attachment count, plus a timestamp guard).
- Send failures turn a send into a **failed bubble** (`_applySendFailure`, `_materializeFailedSendItem`) with Retry / Edit / Delete. Failed bubbles sit after all real items, in send order. Their text comes from a reason key (`session.sendFailure.notDelivered` by default, `unconfirmed`, …).

### What the agent writes for a mid-turn message

The agent consumes a mid-turn message between two steps (typically after the current tool call):

- **Codex:** `turn/steer`; the rollout later records a `UserMessage` item → `user_message` kind.
- **Claude Code (SDK):** the CLI records a `queued_command` attachment. Since commit `ea16c1b27`, the compute rewrites it into a regular user line → `user_message` kind. Exception: a prompt starting with `/` (or empty) stays an attachment, classified `SYSTEM`, displayed in debug mode only.
- **Claude Code (hybrid CLI):** a plain user line or the same `queued_command` attachment; both end as `user_message`.

The agent takes a mid-turn message only at the **end of its current step**: after the current model response and the tool calls it requested have run. The real user line therefore lands after everything that step produced. On Claude Code, one JSONL line holds one content block, and a tool call that follows a text line opens a **new** tool group (`src/twicc/providers/claude_code/compute.py`, `has_suffix`; `src/twicc/providers/compute_base.py`). When the user sends during the final answer, Claude writes the line after that answer; Codex either takes the steer or, when it rejects it as the turn ends, starts a new turn with the same input (`_send_after_rejected_steer` in `src/twicc/providers/codex/agent/agent.py`).

The real user line is an ALWAYS item: it closes the open tool group.

Stale comments still say a Claude mid-turn message "never writes a user_message line" (`data.js` near `noLineExpected` and the audit, `useWebSocket.js` near `send_ack`). `frontend/src/providers/baseHelpers.js` already describes the current behaviour.

### New session: draft → real id

- Claude Code accepts the client's session id: nothing remounts.
- Codex mints a new id: `bindDraftSession` moves the optimistic bubble to the new id, then `router.replace` mounts a **new** `SessionView` / `SessionItemsList` (KeepAlive keyed by `route.params.sessionId` in `ProjectView.vue`).

## 4. Approaches considered

### Empty space below the anchored message (Part B)

| Approach | Verdict |
|---|---|
| **A non-virtual tail element** inside `VirtualScroller`, between the after-spacer and the sentinel. Its height follows §B3. The scroll bounds include it. | **Chosen.** One element, no change to the item list. |
| A CSS `min-height` on "the last turn" | Rejected: a virtual list has no per-turn wrapper. |
| A fake "spacer" item in the visual item list | Rejected: it would leak into gap loading, scroll transactions, search, row classes and every "synthetic rows are trailing" assumption. |

### Position of a mid-turn bubble (Part A)

| Approach | Verdict |
|---|---|
| **The bubble stays at the end of the conversation until the agent takes the message** (like queued messages in the Claude Code CLI). | **Chosen by the owner.** The rows the agent adds before it takes the message go above the bubble, which is where the real line lands. The swap moves nothing. |
| The bubble records an insertion point at send time (where the user typed it), and rows arriving later go below it. | Rejected by the owner. The agent takes a message only at the end of its current step (§3). When the user sends while the model writes text or thinks, the step's tool call lands below the bubble, then the real line lands below that tool call: the message moves down at the swap, and this case is frequent. |

## 5. Part A — mid-turn optimistic bubble

Part A adds **mid-turn bubbles** next to the existing idle bubble. The idle bubble keeps its current behaviour (§2 non-goals).

### A1. When it shows

- **Every** send on the `registerOutgoingSend` path (composer, Retry, goal block, API-error Resend, plan implementation, question answers) made while the process state is `ASSISTANT_TURN` shows a mid-turn bubble at once.
- **Exception, both providers:** a message whose text, after trimming, starts with `/` keeps today's behaviour (no bubble). On Claude Code such a prompt becomes a system line shown in debug mode only, so no real line would replace the bubble. Codex is included for one simple rule.
- A Retry made mid-turn replaces its failed bubble with a mid-turn bubble.

### A2. Where it shows

- A mid-turn bubble stays **at the end of the conversation until the agent takes the message** (owner's choice). Every row the agent adds before that (the rest of the current step: streaming text, thinking, tool calls, tool results, session events) goes **above** the bubble.
- The only row below the bubbles is the working message (the "agent is working" indicator), so it stays the last row. Failed bubbles keep their current place.
- A tool group is therefore never split by a bubble.
- This is where the agent writes the real line (§3): at the end of the step in progress. The swap moves nothing.
- **Accepted race:** the next step can start to stream before the real line reaches the browser (streaming comes from the agent stream, the line from the file watcher). That streaming block first shows above the bubble; when the line arrives, the block goes after it, and the message moves up by the block's height. It needs a watcher lag longer than the model's time to first token, so it is rare. §B3 keeps the view still.
- **Display modes:** the bubble shows as the real `user_message` will at the end of the conversation, in every display mode. In CONVERSATION mode, it opens a new user block, as the real line will.

### A3. Several bubbles

- A session can hold **several** mid-turn bubbles (the user may send twice while the agent works). Each has its own identity.
- Bubbles always keep **send order**, an idle bubble followed by mid-turn bubbles included.

### A4. Replacement by the real line

- A mid-turn bubble is replaced only by a real `user_message` that **matches its content** (text, else attachment count). An unrelated `user_message` (another device, a parent session, the hybrid terminal) does not clear it.
- On every path (live WebSocket, or API load after a reconnect, a gap fill or a lazy load of older lines), a mid-turn bubble matches only a line that comes **after the end of the conversation at send time, in source order**. An older identical line (loaded when the user scrolls up) never clears it. The match does not depend on clock agreement between browser and server: the timestamp guard of `userMessageMatchesOptimistic` is not the criterion for mid-turn bubbles.
- Several bubbles are matched in send order.
- If the agent merges several mid-turn messages into one real line, that line replaces every bubble whose content it carries.
- The swap does not move the view.

### A5. A mid-turn bubble that never gets its real line

- **Send failure** (error frame, agent death before acceptance): today's failed-bubble path applies to **that** bubble only. The other bubbles of the session stay.
- **Turn ended, no real line:** the turn ends (USER_TURN or DEAD), whatever the acknowledgement state, and no matching line arrives within a short grace delay. The bubble becomes a **failed bubble** with its usual actions (Retry / Edit / Delete) and a **dedicated reason text**, for example: "Sent while the agent was working, but it does not appear in the conversation. The agent may not have received it." Retry can then send it a second time; the text says why the user may want to.
- The failed bubble takes the place of failed bubbles (after the real rows). The message therefore moves a little in this error case. **Accepted** (designer's call): it is an error notice, and it is rare.
- **A new turn during the grace delay** (the process state returns to `ASSISTANT_TURN`, for example because the agent takes the queued message as a new turn) cancels the conversion: the bubble stays pending.
- **A matching line that arrives after the conversion** removes the failed bubble, as the existing self-heal does for failed sends (`resolveInflightSends`). The message then shows at its real position. The §A4 criterion applies here too, on every path (live additions, API loads, the send audit): only a line after the send point, in source order, removes a failed bubble that came from a mid-turn bubble. An older identical line never does.
- Designer's call: a false failure (a real line that failed to match) is recoverable with Delete; a silent loss is not.

### A6. Housekeeping and limits

- The mid-turn bubbles follow a new session across the draft → real id bind, like the idle bubble does today.
- Paths that read or clear the idle slot today (compaction / goal / plan command completions, session unload, ephemeral sessions, the composer history picker, `apiErrorRecovery`, preview URLs, the row-entrance animation keyed on line `-2000` in `frontend/src/utils/chatEntrance.js`) keep working, and take mid-turn bubbles into account where they show or count bubbles.
- The stale comments listed in §3 are corrected. Whether `noLineExpected` must change is left to the builder, with the facts of §3.
- **Accepted limitation:** Claude keeps `ASSISTANT_TURN` after the turn while background work (subagents, monitors, a scheduled wakeup) is live (`src/twicc/providers/claude_code/agent/agent.py`). During that hold, §A5 "turn ended" does not fire, and a message the agent never takes stays a pending bubble. Nothing is lost: the bubble stays visible.
- **Accepted limitation:** a session unload while the page stays open (`unloadSession`: a failed reconciliation after a reconnect for a session not on screen, `unloadProject`) drops its pending mid-turn bubbles, like a reload does.
- **Accepted limitation:** a reload drops pending mid-turn bubbles, like it drops the idle bubble today. A message the agent never takes then leaves no trace. Today a mid-turn send shows nothing at all, so this is no regression.

## 6. Part B — anchor mode

### B1. The setting

- **Code name:** `anchorSentMessage` (per device: local, never synced; default `false`; owner's decision), next to `showMessageTimestamps` in `frontend/src/stores/settings.js`.
- **UI:** a switch in Settings → **Sessions** (`SettingsPopover.vue`).
  - Label: "Anchor my message at the top (experimental)".
  - Hint: "When you send a message, it moves to the top of the view. The answer appears below it, without automatic scrolling."
- All strings go through i18n, in every catalog of `frontend/src/i18n/locales/`.
- When on, it **replaces** follow-the-bottom: all eight paths of §3 stop following. When off, today's behaviour is unchanged.
- Toggling the setting takes effect at once:
  - **on:** following stops at once. Nothing is anchored until the next send.
  - **off:** the empty tail space and any clamp go away; the view keeps its position as far as the new bounds allow; follow-the-bottom resumes.

### B2. Trigger

- A send **the user triggers in this tab** anchors when it shows a bubble (idle or mid-turn). This covers every entry point of §A1: the composer (including the first message of a new session and the selection-comment send, which goes through the composer), Retry on a failed bubble, the goal block, Resend on an API error, plan implementation, question answers.
- Nothing else anchors (§2 non-goals).
- A `/` command sent mid-turn has no bubble (A1), so it does not anchor; the view does not move. An idle `/` command shows the idle bubble, so it anchors.
- Sending always anchors, even if the user had scrolled up in the history.
- If the chat panel is hidden at send time (another tab of the session view is active), the anchor applies when the chat panel becomes visible, unless the user sent again meanwhile.
- **Live anchor.** An anchor is *live* from the send until its lifetime ends (§B3 lifetime): not yet applied (hidden panel), or applied with its tail space or clamp possibly still in place.
- **A live anchor beats every placement at the bottom.** When a placement at the bottom would run for a session with a live anchor, the view stays on the anchored message (or, if the user scrolled since, where the user left it). This covers the Claude draft promotion (same mounted list, first-load path), the Codex draft → real id remount (new list), and `onComputeCompleted`.
- **The draft → real id switch carries the anchor over**, with its tail space and its clamp, for both providers. The Codex remount it causes is not a "remount" in the sense of the lifetime rules.

### B3. Anchor geometry

- The anchored message's top sits at the **top of the visible area** of the list (below anything that overlays the top of the list at send time). The geometry is set when the anchor applies; an overlay that opens or closes later (search bar, …) does not move the view.
- **Tail space.** An empty space after the content keeps two scroll positions reachable:
  - the **anchored position** (the anchored message at the top), while the anchor is live;
  - the **current position**, always, while the setting is on.

  The tail space is the smallest space that keeps both reachable. Consequences:
  - Right after the send, the content below the message is short: the tail space fills the rest, so the message stays at the top.
  - As the answer grows, the tail space shrinks, then disappears. The view does not move: the answer simply extends below the fold.
  - When the content shrinks (a group collapses, the working message disappears at turn end) or the viewport grows (the mobile keyboard closes, a form unmounts), the tail space grows just enough to keep the current position. The view does not move, even for a user who sat at the very end of the content.
- **Viewport height changes never move the view** (composer growing, pending-request form or goal block mounting or unmounting, mobile keyboard, window resize).
- **Rows the agent adds above a pending mid-turn bubble** (the rest of the current step, §A2) do not move the view: the anchored bubble stays at the top, and those rows sit above it, out of view. The user scrolls up to see them. Owner's choice, made knowing this effect. Known consequence: if the bubble stays pending for long (Claude background-work hold, §A6), everything the agent writes meanwhile collects above it, out of view. Accepted (designer's call): the agent normally takes a message at once when its turn has ended, so this needs a message it never takes.
- **The swap with the real line never moves what the user reads.**
  - Common case: the real line lands at the bubble's position; nothing moves.
  - Message lands higher: a merged line (§A4) replaces several bubbles and the anchored bubble was not the first, or the next step's streaming showed first (§A2 accepted race). In both branches below, the message stays the anchored message (clamp and tail space follow it).
    - The user has **not scrolled** since the anchor applied: the anchored message stays at the top of the visible area, and the rows now after it appear below it like any new content.
    - The user has scrolled: the rows on screen stay in place. The message reappears at its real position; the view does not scroll to it.
- **The anchored row becomes a failed bubble** (§A5): the anchor follows the message to the failed bubble at the end of the list, and the view does not move. The clamp does not follow (§B4). If a late matching line then replaces the failed bubble (§A5), the anchor follows the real line, still without a clamp, and the view does not move.
- **The anchored row disappears with no replacement**, for any reason. Examples: a session unload that drops the bubble (§A6); an idle `/compact`, `/goal` or `/plan` bubble removed when the command completes; a failed bubble deleted; an idle bubble cleared by an unrelated `user_message` (§3, unchanged idle rule). The anchor ends there. The tail space then only keeps the current position, and shrinks as new content arrives. The user's own real line, if it arrives later, is not anchored.
- **Lifetime of an anchor:** it ends at the next anchoring send, when its row disappears with no replacement, at a remount of the list (KeepAlive eviction, reload, direct page load; not the draft → real id switch, §B2), or when the setting is turned off. A KeepAlive return keeps it.

### B4. Long anchored message: "Show more"

Superseded by [Expandable user messages](2026-12-04-expandable-user-messages-design.md).

- Only the **anchored** message is clamped (owner's choice among three options).
- Maximum bubble height: half the current message list viewport. The header and composer are outside that viewport. The budget follows list resizes, including when the mobile keyboard opens or closes.
- The first full line of text and any attachments above it take priority over the height budget. A message without text keeps a one-line minimum.
- When the message exceeds the budget, the last full visible line fades out. If only the first line fits, it stays fully opaque.
- The **"Show more"** control reveals the full message. It uses the message text color, a larger font than the time, and a down chevron. It sits on the left of the footer, with the time on the right when displayed. The answer below moves down when the user expands the message.
- The clamp stays until the user clicks "Show more" or the anchor ends (§B3 lifetime).
- The clamp applies to the whole message bubble (text, attachments strip, images).
- A failed bubble is never clamped: its Retry / Edit / Delete actions stay visible.
- A find-in-session navigation to a match inside the clamped part expands the message.

### B5. Everything else while the setting is on

- **Opening a session** without a live anchor still lands at the bottom (placement, unchanged).
- **New content** never scrolls the view, even when the user sits at the very bottom.
- **KeepAlive return** restores the saved position; no jump to the bottom.
- **"Bottom"** (toolbar button, command palette, native End key) goes to the end of the scrollable area, tail space included. Right after a send, that end is the anchored position (within the list's bottom padding, designer's call: the tail may over-allocate by that padding so the anchored position stays reachable whatever unit the scroller measures). The button is enabled whenever the view is not there.
- **Streaming → real item swap:** its position preservation (height floor, then restore) applies **at the bottom too**, since nothing follows the bottom any more.
- **Subagent views** are not affected.

## 7. Decisions

### Taken by the owner

- Trigger: only a message the user sends in this tab anchors: the composer, and every other in-UI send that shows a bubble (Retry, goal block, Resend, plan implementation, question answers). Messages arriving by any other way do not (§B2).
- "Show more": only the anchored message is clamped, until the click or the end of the anchor (option A of three; option C — unclamp at turn end — rejected because it moves the answer the user reads).
- Mid-turn sends get an optimistic bubble (§A1).
- The mid-turn bubble stays at the end of the conversation until the agent takes the message; in anchor mode, the rest of the current step then lands above the anchored bubble, out of view (§A2, §B3, §4).
- The setting is experimental, off by default, in the Sessions section.

### Taken by the designer

- Setting name and wording (§B1).
- Tail-space approach (§4).
- The idle bubble stays unchanged; only mid-turn bubbles are new (§5).
- `/` commands sent mid-turn: no bubble, both providers (§A1).
- Matching of mid-turn bubbles on content, against lines after the send point in source order only, on every path; merged lines replace several bubbles (§A4).
- Accepted race: the next step's streaming may show above the bubble before the real line arrives (§A2).
- Accepted limitation: a held `ASSISTANT_TURN` keeps an untaken message pending (§A6).
- Orphan mid-turn bubble after the turn ends → failed bubble with a dedicated reason; a new turn during the grace delay cancels it; a late matching line removes it (§A5).
- Reload and session unload drop pending mid-turn bubbles (§A6).
- Sending always anchors, even from far up in the history (§B2).
- A live anchor beats every placement at the bottom, and survives the draft → real id switch (§B2).
- The tail space keeps the current position reachable at all times, not only the anchored one (§B3).
- A failed bubble is never clamped (§B4).
- Viewport changes, the bubble → real line swap and a vanished anchor never move the view (§B3).
- Tail-space lifetime (§B3), "Show more" height follows the message list viewport (§B4), and the "bottom" target (§B5).
- No "Show less" (§2).

## 8. Left to the builder

- Data structure of the bubble collection and its keys.
- How the steps that assume trailing synthetic rows handle mid-turn bubbles placed before the working message and after streaming blocks.
- The grace delay of §A5, and the exact wording of its reason text (in every locale).
- How a real line is recognised as carrying a bubble's content when the agent merges several messages (§A4).
- How the tail-space height enters the scroll bounds, and how the anchor request reaches the list (store state vs. event), including across the Codex remount and a hidden chat panel.
- How each follow-the-bottom path is neutralised.
- The "Show more" control's look (it follows the existing UI style) and its i18n keys.
- Tests. Expected coverage: the visual placement of mid-turn bubbles (at the end, step rows above them, working message below, send order, all display modes), the multi-bubble matching, the orphan path, and the tail-space computation.
- Checking on real sessions whether Claude Code (SDK and hybrid) merges several queued messages into one line.
