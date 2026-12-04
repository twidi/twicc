# Anchor the sent message, and mid-turn bubbles — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show a message sent while the agent works at once (Part A), and add an experimental "anchor my message at the top" scroll mode (Part B).

**Architecture:** Part A adds a second optimistic-bubble collection (`localState.midTurnMessages`) next to the unchanged idle slot, with pure matching/placement helpers in `utils/midTurnBubbles.js`. Part B keeps a per-session "send anchor" in the store (`localState.sendAnchors`, pure transitions in `utils/sendAnchor.js`), adds a tail space and a follow switch to the virtual scroller, and drives the list through a `useSendAnchor` composable (pure geometry in `utils/sendAnchorGeometry.js`) wired into `SessionItemsList.vue`.

**Tech Stack:** Vue 3 (`<script setup>`), Pinia, Web Awesome 3, `node --test` (not vitest).

**Spec:** `docs/plans/2026-12-04-anchor-sent-message-design.md` (read it first; this plan argues from it and cites its sections as §A1…§B5).

## Global Constraints

- Frontend only. No backend change (spec §2).
- Tests run with `node --test` from `frontend/`: one file is `cd /home/twidi/dev/twicc-poc/frontend && node --test <path>`; the whole suite is `cd /home/twidi/dev/twicc-poc/frontend && npm test`.
- `frontend/src/stores/data.js` cannot be imported by Node. Store tests slice action sources out of the file (`source.indexOf('        <name>(')` … next `'\n        /**'`) and rebuild them with `new Function(...deps)`. Consequences, for every task touching `data.js`:
  - Put new logic in pure `frontend/src/utils/*.js` modules and test them directly.
  - Never add a JSDoc block (`/**`) **inside** an action body (it cuts the slice). Use `//` comments there.
  - Every **new** action starts with its own JSDoc block (`/** … */`). Without it, the new action is swallowed by the slice of the action above it.
  - **Every read or delete** of a new `localState` map (`midTurnMessages`, `sendAnchors`) uses optional chaining (`this.localState.sendAnchors?.[sessionId]`, `delete this.localState.midTurnMessages?.[sessionId]`), like `data.js:3827-3828`: several fixtures build a `localState` without the new maps.
  - When an action gains a call to a new `this.<action>()`, add a no-op stub of that action to every test fixture that slices the calling action (grep the test files for the caller's slice marker).
  - When an action gains a new free identifier (module helper or constant), add it to the `deps` of every test fixture that slices that action.
- Never read `item.content` directly; use `getParsedContent` / `setParsedContent` (`frontend/src/utils/parsedContent.js`).
- Every user-visible string goes through i18n, in **all five** catalogs (`frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`), at the same position in every catalog, next to the related keys (catalogs are grouped by feature, not sorted: `docs/internationalization.md`). Check with `cd /home/twidi/dev/twicc-poc/frontend && node --test src/i18n/index.test.js && npm run lint:i18n`.
- Setting: code name `anchorSentMessage`, per device (local, never synced: not in `SYNCED_SETTINGS_KEYS`), default `false`. Label "Anchor my message at the top (experimental)". Hint "When you send a message, it moves to the top of the view. The answer appears below it, without automatic scrolling." (spec §B1).
- Mid-turn bubble line numbers live in **−2001 … −2998**. Never reach −3000 (failed sends are `<= -3000`).
- Commits: stage files one by one (`git add <file> <file>`, never `-A` / `.` / a directory), check `git diff --cached --name-only`, then commit with a Conventional Commit subject, a body, and the trailer `Co-Authored-By: Claude <model> <noreply@anthropic.com>` naming the model that runs the task. Commit only if the owner authorized commits for this execution; otherwise stop after the verification step and report.
- Never run `npm install` / `npm ci`. Never touch `node_modules`.
- Web Awesome: icon slots are `slot="start"` / `slot="end"`; custom events keep the `wa-` prefix.

## Review Focus

Inputs and conditions the spec implies that no single task's happy-path test covers. Each line has its test in the owning task.

1. **Two identical short messages** ("ok" sent mid-turn while an older "ok" line exists in history, then the user scrolls up and the old line's content is lazy-loaded): the pending bubble and its failed bubble must survive. Tests: Task 2 `matchMidTurnBubbles ignores lines at or before the send point`, Task 4 `failedSendHealsWith ignores lines at or before the send point`.
2. **The user sits at the very end of the content in anchor mode when the turn ends** (the working row disappears, the content shrinks): the view must not move. Tests: Task 7 `computeTailSpace keeps the resting position reachable after a shrink` and `classifyScroll detects a browser clamp`.
3. **The agent never takes a mid-turn message and the turn ends**: the bubble becomes a failed bubble with the dedicated reason; a new turn inside the grace delay cancels it. Tests: Task 4 `orphan check converts after the grace delay` and `orphan check is cancelled by a new assistant turn`.
4. **The turn end is seen only through a reconnect snapshot** (the socket was down when the agent finished): the orphan check must still run. Tests: Task 4 `processSnapshots` tests `snapshot patched to USER_TURN schedules the orphan check` and `snapshot without the session schedules the orphan check`.
5. **The anchored row disappears through a path outside the transition table** (an async-question failed send forgotten, an ephemeral failed row rekeyed, a staged send cancelled): the anchor must end instead of pointing at a missing row. Test: Task 5 `an anchored row missing after a recompute ends the anchor`.

The merged-line case and the Codex remount keep their tests in their tasks (Task 2 `matchMidTurnBubbles lets one merged line carry several bubbles`, Task 5 `followSendAnchor moves to the merged line`, Task 5 `moveSessionKeyed`, Task 8 `placements go through placeAtBottomOrAnchor`).

---

### Task 1: The `anchorSentMessage` setting

**Files:**
- Modify: `frontend/src/stores/settings.js` (schema ~line 69, validators ~213, getters ~439, setters ~953, persistence `const dict = {` ~1431; also fix the stale comment at ~950: the `showMessageTimestamps` default is `true`, not "off")
- Modify: `frontend/src/components/app/SettingsPopover.vue` (computed ~518, handler ~1192, Sessions section template after the timestamps group ~1945)
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`
- Test: `frontend/src/stores/settingsPersistence.test.js` (existing, must stay green), `frontend/src/components/app/settingsAfterLabel.test.js` (existing), `frontend/src/i18n/index.test.js` (existing)

**Interfaces:**
- Produces: settings state `anchorSentMessage: boolean`; getter `isAnchorSentMessageEnabled`; action `setAnchorSentMessage(enabled: boolean)`.

- [ ] **Step 1: Add the setting to `settings.js`**

`anchorSentMessage: false` in `SETTINGS_SCHEMA` (local-only block), validator `(v) => typeof v === 'boolean'`, getter `isAnchorSentMessageEnabled: (state) => state.anchorSentMessage`, setter `setAnchorSentMessage(enabled)` guarded by the validator, and `anchorSentMessage: store.anchorSentMessage` in the persistence `dict`. Do not add it to `SYNCED_SETTINGS_KEYS`.

- [ ] **Step 2: Add the switch to the Sessions section**

After the timestamps `setting-group`, one `setting-group` with the label `settings.sessions.anchorSentMessage.label`, a `wa-switch` (`size="small"`, `class="setting-after-label"`, `:checked="anchorSentMessage"`, `@change="onAnchorSentMessageChange"`, text `common.status.enabled`), and a hint `<span class="setting-group-hint setting-after-label">` with `settings.sessions.anchorSentMessage.hint`. Handler: `store.setAnchorSentMessage(event.target.checked)`.

- [ ] **Step 3: Add the i18n keys** (after `settings.sessions.autoUnpinOnArchive.label` in every catalog)

| Key | en | fr |
|---|---|---|
| `settings.sessions.anchorSentMessage.label` | Anchor my message at the top (experimental) | Ancrer mon message en haut (expérimental) |
| `settings.sessions.anchorSentMessage.hint` | When you send a message, it moves to the top of the view. The answer appears below it, without automatic scrolling. | À l'envoi, votre message se place en haut de la vue. La réponse s'affiche dessous, sans défilement automatique. |

de: "Meine Nachricht oben verankern (experimentell)" / "Beim Senden rückt Ihre Nachricht an den oberen Rand der Ansicht. Die Antwort erscheint darunter, ohne automatisches Scrollen."
es: "Anclar mi mensaje arriba (experimental)" / "Al enviar un mensaje, se coloca en la parte superior de la vista. La respuesta aparece debajo, sin desplazamiento automático."
pt-BR: "Ancorar minha mensagem no topo (experimental)" / "Ao enviar uma mensagem, ela vai para o topo da visualização. A resposta aparece abaixo dela, sem rolagem automática."

- [ ] **Step 4: Run the guards**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/stores/settingsPersistence.test.js src/components/app/settingsAfterLabel.test.js src/components/app/settingsBeforeDivider.test.js src/i18n/index.test.js && npm run lint:i18n`
Expected: all PASS.

- [ ] **Step 5: Commit**

`git add frontend/src/stores/settings.js frontend/src/components/app/SettingsPopover.vue frontend/src/i18n/locales/en.json frontend/src/i18n/locales/fr.json frontend/src/i18n/locales/de.json frontend/src/i18n/locales/es.json frontend/src/i18n/locales/pt-BR.json` — `feat(settings): add the experimental anchor-sent-message setting`.

---

### Task 2: Pure mid-turn bubble helpers

**Files:**
- Modify: `frontend/src/constants.js` (`SYNTHETIC_ITEM`)
- Create: `frontend/src/utils/midTurnBubbles.js`
- Test: `frontend/src/utils/midTurnBubbles.test.js`

**Interfaces:**
- Produces (constants): `SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE = { baseLineNum: -2001, span: 998, kind: 'optimistic-user-message' }` (same `kind` as the idle bubble, so it renders the same).
- Produces (`utils/midTurnBubbles.js`):
  - `MID_TURN_ORPHAN_GRACE_MS = 5000`
  - `midTurnLineNum(seq: number): number` → `-2001 - (seq % 998)`
  - `isMidTurnLineNum(lineNum: number): boolean` → `-2998 <= lineNum <= -2001`
  - `isOptimisticUserLineNum(lineNum: number): boolean` → `lineNum === -2000 || isMidTurnLineNum(lineNum)`
  - `showsMidTurnBubble({ state: string|undefined, text: string|undefined }): boolean` → `state === 'assistant_turn'` and `(text ?? '').trimStart()` does not start with `/`
  - `carriesText(realText: string, bubbleText: string): boolean` → both trimmed; equal, or `bubbleText` appears in `realText` bounded by start/end of string or a `\n` on each side; empty `bubbleText` → `false`
  - `matchMidTurnBubbles({ bubbles, items, keyOf, textOf }): Array<{ bubbleLineNum: number, lineNum: number }>`
    - `bubbles`: `[{ lineNum, sendPoint, matchKey, text }]` in send order
    - `items`: real items `{ line_num, kind }`; only `kind === 'user_message'` with `line_num > bubble.sendPoint` are candidates
    - Pass 1, in send order: each bubble takes the first unconsumed candidate whose `keyOf(item) === bubble.matchKey`; that candidate is consumed.
    - Pass 2, for bubbles still unmatched: the first candidate (consumed or not) with `carriesText(textOf(item), bubble.text)`.
    - Returns one entry per matched bubble.

- [ ] **Step 1: Write the failing tests** in `utils/midTurnBubbles.test.js` (header `// Run with: node --test src/utils/midTurnBubbles.test.js (from the frontend dir)`):

```js
test('midTurnLineNum stays inside -2001..-2998', () => {
    assert.equal(midTurnLineNum(0), -2001)
    assert.equal(midTurnLineNum(997), -2998)
    assert.equal(midTurnLineNum(998), -2001)
    assert.ok([0, 5, 997, 998, 5000].every(seq => isMidTurnLineNum(midTurnLineNum(seq))))
    assert.equal(isMidTurnLineNum(-2000), false)
    assert.equal(isMidTurnLineNum(-3000), false)
    assert.equal(isOptimisticUserLineNum(-2000), true)
})
test('showsMidTurnBubble only mid-turn and never for a / command', () => {
    assert.equal(showsMidTurnBubble({ state: 'assistant_turn', text: 'go on' }), true)
    assert.equal(showsMidTurnBubble({ state: 'assistant_turn', text: '  /review' }), false)
    assert.equal(showsMidTurnBubble({ state: 'assistant_turn', text: '' }), true) // attachments only
    assert.equal(showsMidTurnBubble({ state: 'user_turn', text: 'go on' }), false)
    assert.equal(showsMidTurnBubble({ state: undefined, text: 'go on' }), false)
})
test('carriesText matches whole lines only', () => {
    assert.equal(carriesText('ok', 'ok'), true)
    assert.equal(carriesText('first\nok', 'ok'), true)
    assert.equal(carriesText('look', 'ok'), false)
    assert.equal(carriesText('ok then', 'ok'), false)
    assert.equal(carriesText('anything', ''), false)
})
// helpers for the next tests: item(line, text) => ({ line_num: line, kind: 'user_message', text })
// keyOf = item => `t:${item.text}`, textOf = item => item.text
test('matchMidTurnBubbles matches in send order', ...)          // two bubbles 'a','b', items [10:'a', 11:'b'] -> [{-2001,10},{-2002,11}]
test('matchMidTurnBubbles ignores lines at or before the send point', ...) // bubble {sendPoint: 9, text:'ok'}, items [5:'ok'] -> []
test('matchMidTurnBubbles ignores non user_message items', ...)  // kind 'assistant_message' with same text -> []
test('matchMidTurnBubbles lets one merged line carry several bubbles', ...) // bubbles 'a','b', items [12:'a\nb'] -> both -> 12
test('matchMidTurnBubbles leaves unmatched bubbles out', ...)    // bubbles 'a','b', items [10:'a'] -> only -2001
```

Write the five `matchMidTurnBubbles` tests with `assert.deepEqual` on the exact arrays given in the comments.

- [ ] **Step 2: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/midTurnBubbles.test.js` — Expected: FAIL (module not found).

- [ ] **Step 3: Implement** the constant and the module with the signatures above. Import `PROCESS_STATE` and `SYNTHETIC_ITEM` from `../constants.js`; derive the range from `SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE`.

- [ ] **Step 4: Run** the same command — Expected: PASS.

- [ ] **Step 5: Commit** `frontend/src/constants.js frontend/src/utils/midTurnBubbles.js frontend/src/utils/midTurnBubbles.test.js` — `feat(chat): add mid-turn bubble helpers`.

---

### Task 3: Mid-turn bubbles in the store and the visual list

**Files:**
- Modify: `frontend/src/stores/data.js`
- Modify: `frontend/src/utils/visualItems.js` (`markLiveTimestampAnchor`)
- Modify: `frontend/src/utils/chatEntrance.js` (swap rule 4)
- Modify: `frontend/src/components/message/MessageInput.vue` (`optimisticMessageText`, ~457)
- Modify: `frontend/src/composables/useWebSocket.js` (stale comment near `send_ack`, ~2046)
- Test: `frontend/src/stores/sessionEvents.integration.test.js` (add tests), `frontend/src/utils/visualItems.test.js` (add tests; it already pins `markLiveTimestampAnchor` at ~76-86), `frontend/src/utils/chatEntrance.test.js` (add tests), new `frontend/src/stores/midTurnStore.test.js`
- Fixtures to update (stubs/deps/`localState`), all re-run in Step 4: `stores/visualItemsShortcuts.test.js`, `stores/streamRetirement.test.js`, `stores/visualItemsDeferral.test.js`, `stores/sessionHistoryReconciliation.test.js`, `components/session/detail/SessionItemsList.deferred.test.js` (they slice `addSessionItems` / `updateSessionItemsContent`: add `resolveMidTurnMessages() {}`), `stores/nestedAgentState.test.js` (slices `unloadSession`). `registerOutgoingSend` is sliced only by the new `stores/midTurnStore.test.js`.

**Interfaces:**
- Consumes: Task 2 helpers and `SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE`.
- Produces (store):
  - `localState.midTurnMessages: { [sessionId]: Array<item> }`. Item = `{ line_num, content: null, kind: 'user_message', syntheticKind: 'optimistic-user-message', display_level: DISPLAY_LEVEL.ALWAYS, group_head: null, group_tail: null, _optimisticCreatedAtMs, _midTurn: { requestId, sendPoint, matchKey, text, entry } }` where `entry` is `{ ...snapshot, sentAt }` — the snapshot passed to `registerInflightSend` plus the `sentAt` that `registerInflightSend` adds (`sentAt` keeps the failed bubble in send order) (used for the §A5 conversion).
  - `addMidTurnMessage(sessionId, requestId, entry, sdkAttachments, composerAttachments): number` — returns the bubble line number and recomputes the visual items, like `setOptimisticMessage` (`data.js:4431`), so the bubble shows at once (§A1). `sendPoint = entry.midTurnSendPoint`. Parsed content built like `setOptimisticMessage` (`helpers.buildOptimisticUserMessageContent(entry.text, sdkAttachments)` + `optimisticAttachmentFields(composerAttachments)`); `matchKey = userMessageMatchKey(helpers, parsed)`. Uses a module-level `let midTurnSeq = 0`.
  - `_removeMidTurnMessage(sessionId, requestId): number|null` — removes the bubble of that request and returns its line number. It does **not** recompute (callers do, after any anchor follow: Task 5 ends anchors whose row is missing at recompute time).
  - `resolveMidTurnMessages(sessionId, items): void` — runs `matchMidTurnBubbles` (keyOf = `item => userMessageMatchKey(helpers, getParsedContent(item))`, textOf = `item => helpers.extractUserMessageText(matchableUserMessage(getParsedContent(item))) ?? ''`, the same normalisation as `userMessageMatchKey`), removes every matched bubble, and calls `this._followSendAnchor(sessionId, bubbleLineNum, lineNum)` for each match (Task 5 defines it; add a no-op `_followSendAnchor` now if Task 5 is not done yet — Task 5 replaces it).
- Inflight snapshot gains `midTurnShown: boolean` and `midTurnSendPoint: number|null`, both computed in `registerOutgoingSend` (`midTurnSendPoint = midTurnShown ? Math.max(this.sessionItems[sessionId]?.length ?? 0, this.sessions[sessionId]?.last_line ?? 0) : null`). The persisted record keeps every field, so every failure route (error frame, agent death, audit, reload hydration, orphan conversion) carries the send point to the failed bubble.
- Accepted limit (designer's call): matched real lines are not remembered across calls. A content reload could offer an already-used line to a second identical bubble with a lower send point; it needs two identical mid-turn messages plus a reload of that range, so it is accepted.

- [ ] **Step 1: Write the failing tests**

In `sessionEvents.integration.test.js`, next to the existing ordering test (~168–178), add (seed `f.store.localState.midTurnMessages = { s: [bubble(-2001), bubble(-2002)] }` with a local `bubble(line)` helper built like the `untimed(...)` helper, `kind: 'user_message'`):

```js
test('mid-turn bubbles sit after streaming blocks and before the working row, in every display mode', t => {
    // ASSISTANT_TURN + one STOPPED streaming block (an active text block hides the working row, data.js ~4090)
    // + two mid-turn bubbles; loop over the four DISPLAY_MODE values (settings.getDisplayMode is mutable)
    for (const mode of Object.values(DISPLAY_MODE)) {
        settings.getDisplayMode = mode; f.store.recomputeVisualItems('s')
        const o = order(f)
        assert.deepEqual(o.slice(-3), [-2001, -2002, WORKING.lineNum])
        assert.ok(o.indexOf(STREAMING.baseLineNum) < o.indexOf(-2001))
    }
})
test('mid-turn bubbles keep send order after an idle bubble', t => {
    // idle optimistic -2000 + bubbles -2001, -2002, ASSISTANT_TURN, no streaming
    assert.deepEqual(order(f), [1, 2, OPTIMISTIC.lineNum, -2001, -2002, WORKING.lineNum])
})
test('mid-turn bubbles are tagged with the optimistic synthetic kind', t => {
    assert.ok(rows(f).filter(r => r.lineNum <= -2001 && r.lineNum >= -2998).every(r => r.syntheticKind === 'optimistic-user-message'))
})
test('a session with only mid-turn bubbles is not rendered empty', t => { /* no real items, one bubble -> visual list has the bubble */ })
```

In `utils/visualItems.test.js` (the existing case at ~76-86, `[user 1, 2, 3, working]` → `[3]`, must stay green):

```js
test('live timestamp anchor skips trailing mid-turn bubbles and the working row', () => {
    // [real 5 (assistant), streaming, bubble(user_message, optimistic kind), working]
    // -> real 5 gets isLiveTimestampAnchor === true
})
test('live timestamp anchor skips a trailing bubble when the working row is hidden', () => {
    // [real 5 (assistant), streaming, bubble] -> real 5 flagged
})
test('idle bubble before the working row keeps today\'s result', () => {
    // [real 5, idle bubble -2000 (isBlockStart), working (isBlockStart)] -> no anchor flagged
})
```

In `chatEntrance.test.js`:

```js
test('a mid-turn bubble replaced by its real line does not enter', () => { /* previous [.., -2001], next [.., 12 user_message] -> 12 not entering */ })
test('a mid-turn bubble turned failed does not enter', () => { /* -2001 removed, -3000 added -> -3000 not entering */ })
test('a failed bubble retried mid-turn does not re-enter', () => { /* -3000 removed, -2002 added -> -2002 not entering */ })
```

New `stores/midTurnStore.test.js`: slice `addMidTurnMessage`, `_removeMidTurnMessage`, `resolveMidTurnMessages` and `registerOutgoingSend` from `data.js` with deps `{ SYNTHETIC_ITEM, DISPLAY_LEVEL, PROCESS_STATE, midTurnLineNum, matchMidTurnBubbles, showsMidTurnBubble, matchableUserMessage (real import from utils/attachmentStrip.js), userMessageMatchKey: (h, p) => p?.text ? 't:' + p.text : null, getProviderHelpers: () => helpers, getParsedContent, setParsedContent, optimisticAttachmentFields: () => ({}), snapshotAttachments: a => a, useSettingsStore: () => settings, inflightSends (a Map) }` (prepend `let midTurnSeq = 0`). `helpers = { buildOptimisticUserMessageContent: text => ({ text }), extractUserMessageText: p => p?.text }`. Stubs: `getSession(id) { return this.sessions[id] }`, `recomputeVisualItems() {}`, a recording `_followSendAnchor`, a recording `_setSendAnchor` (Task 5; a no-op until then), `promoteEphemeralSession() { return false }`, `setOptimisticMessage() {}`, `setProcessState() {}`, and `registerInflightSend(id, snapshot) { inflightSends.set(id, { ...snapshot, sentAt: 1 }) }`. No other fixture slices `registerOutgoingSend` (the files that mention it stub it). Tests:

```js
test('addMidTurnMessage records the send point and keeps send order', ...)   // entry.midTurnSendPoint 9 -> _midTurn.sendPoint 9; two adds -> lineNums [-2001,-2002]; _midTurn.entry keeps sentAt
test('resolveMidTurnMessages removes only matching bubbles after the send point', ...) // items [5:'ok' (old), 10:'ok'] -> bubble removed by 10, _followSendAnchor called with (-2001, 10)
test('an unrelated user_message does not clear a mid-turn bubble', ...)
test('_removeMidTurnMessage removes only its request', ...)
test('a mid-turn send records midTurnShown and the send point', ...)
// processStates.s = ASSISTANT_TURN, sessionItems.s length 7, sessions.s.last_line 9 -> inflight entry has midTurnShown true,
// midTurnSendPoint 9; addMidTurnMessage received the registry entry (with sentAt)
test('a mid-turn / command shows no bubble', ...)                  // text '/x' -> midTurnShown false, no bubble
test('an idle send keeps the idle bubble path', ...)               // state USER_TURN -> optimisticShown true, midTurnShown false
```
(Task 5 adds the anchor-trigger tests to this same file.)

- [ ] **Step 2: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/stores/sessionEvents.integration.test.js src/utils/chatEntrance.test.js src/stores/midTurnStore.test.js src/utils/visualItems.test.js` — Expected: the new tests FAIL.

- [ ] **Step 3: Implement in `data.js`**

1. `localState.midTurnMessages: {}` next to `optimisticMessages` (~933); fix that block's comment (the idle bubble is also cleared by API matches and command completions).
2. `addMidTurnMessage`, `_removeMidTurnMessage`, `resolveMidTurnMessages` as specified in Interfaces (import the Task 2 helpers at the top of `data.js`).
3. `registerOutgoingSend` (~4522): compute `const midTurnShown = !ephemeralSend && showsMidTurnBubble({ state, text })` and `midTurnSendPoint` (Interfaces); add both to the inflight snapshot; after `registerInflightSend`, `if (midTurnShown) this.addMidTurnMessage(sessionId, requestId, inflightSends.get(requestId), sdkAttachments, attachments)` (the registry entry carries `sentAt`; build `sdkAttachments` once for both paths). Rewrite the stale comments: the JSDoc lines (~4509), the `noLineExpected` comment (~4529) and the audit comment (~4849-4853): a Claude mid-turn message now gets a `user_message` line (commit `ea16c1b27`); keep the `noLineExpected` logic unchanged (spec §A6 leaves it; it only matters before the ack).
4. `addSessionItems` (~2636): call `this.resolveMidTurnMessages(sessionId, newItems)` right after `resolveInflightSends`. Leave the idle catch-all (~2638) untouched.
5. `updateSessionItemsContent` (~5236): call `this.resolveMidTurnMessages(sessionId, updatedItems)` next to `clearOptimisticMessageIfMatched`.
6. `cancelStagedOutgoingSend` (~4470): `if (entry?.midTurnShown) this._removeMidTurnMessage(sessionId, requestId)` (then recompute).
7. `_applySendFailure` (~4616): `if (entry.midTurnShown) this._removeMidTurnMessage(sessionId, requestId)`; copy `midTurnSendPoint: entry.midTurnSendPoint ?? null` into `failedSend` (Task 4 sets it).
8. `recomputeVisualItems`:
   - early-empty guard (~3957): also require `!this.localState.midTurnMessages?.[sessionId]?.length`;
   - append `this.localState.midTurnMessages?.[sessionId] ?? []` **after the streaming blocks and before the working row** (between ~4063 and ~4095);
   - tagging loop (~4190–4211): a branch `else if (vi.lineNum <= MID.baseLineNum && vi.lineNum > MID.baseLineNum - MID.span) vi.syntheticKind = MID.kind` using `SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE` (no new free identifier: `SYNTHETIC_ITEM` is already a dep of every fixture).
9. `unloadSession` (~3831): `delete this.localState.midTurnMessages?.[sessionId]`.
10. `apiErrorRecovery` (~1231): return `null` when `midTurnMessages[sessionId]?.length`.
11. `optimisticPreviewUrls` (~129) and its caller (~170): also iterate every bubble of `localState.midTurnMessages`.
12. Update the fixtures listed under **Files** (stubs, deps, `localState`).

Then:
- `visualItems.js` `markLiveTimestampAnchor`: find the end of the trailing run of optimistic user rows (`kind === 'user_message' && syntheticKind === 'optimistic-user-message'`), allowing one working row after them. **If at least one optimistic row was skipped**, start from the row before that run: it must be a live placeholder kind, else return; then run the existing backward walk from there. **If no optimistic row was skipped**, run today's logic unchanged (so `[user 1, 2, 3, working]` still flags 3).
- `chatEntrance.js` rule 4: replace the `OPTIMISTIC` key checks with `isOptimisticUserLineNum(keyLineNum(key))` (import from `./midTurnBubbles.js`), in both directions (optimistic → real/failed, failed → optimistic).
- `MessageInput.vue` `optimisticMessageText`: the text of the last mid-turn bubble when there is one, else the idle bubble's text.
- `useWebSocket.js` ~2046: correct the comment (a Claude mid-turn message does get a `user_message` line now).

- [ ] **Step 4: Run** the Step 2 command plus `src/stores/visualItemsShortcuts.test.js src/stores/streamRetirement.test.js src/stores/visualItemsStability.test.js src/stores/visualItemsDeferral.test.js src/stores/sessionHistoryReconciliation.test.js src/stores/nestedAgentState.test.js src/components/session/detail/SessionItemsList.deferred.test.js src/utils/asyncQuestionStorage.test.js src/utils/asyncQuestionSendRecovery.test.js src/utils/attachmentRecovery.test.js src/components/message/MessageInput.selectionSend.test.js` — Expected: PASS. (`utils/attachmentRecovery.test.js` checks source text: if a checked text changed, update that expectation, not the behaviour.)

- [ ] **Step 5: Commit** every file touched in this task, listed one by one — `feat(chat): show a message sent while the agent works at once`.

---

### Task 4: Orphan mid-turn bubbles and the failed-send self-heal criterion

**Files:**
- Modify: `frontend/src/utils/midTurnBubbles.js`
- Modify: `frontend/src/stores/data.js`
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`
- Test: `frontend/src/utils/midTurnBubbles.test.js`, `frontend/src/stores/midTurnStore.test.js`, `frontend/src/stores/processSnapshots.test.js` (stub + four trigger tests), `frontend/src/utils/asyncQuestionStorage.test.js` (deps + one criterion test), `frontend/src/stores/nestedAgentState.test.js` (stub only: it slices `setProcessState`, `setActiveProcesses` and `unloadSession`)

**Interfaces:**
- Consumes: Task 3 (`midTurnMessages`, `_removeMidTurnMessage`, inflight `midTurnShown`).
- Produces:
  - `failedSendHealsWith(failedSend, item): boolean` in `utils/midTurnBubbles.js` → `true` when `failedSend.midTurnSendPoint == null`, else `item.line_num > failedSend.midTurnSendPoint`.
  - store `_scheduleMidTurnOrphanCheck(sessionId): void` (module-level `const midTurnOrphanTimers = new Map()`; one timer per session; re-scheduling replaces it; fires after `MID_TURN_ORPHAN_GRACE_MS`).
  - store `_convertMidTurnOrphans(sessionId): void`.
  - i18n key `session.sendFailure.midTurnNotTaken`.

- [ ] **Step 1: Write the failing tests**

`midTurnBubbles.test.js`:
```js
test('failedSendHealsWith ignores lines at or before the send point', () => {
    assert.equal(failedSendHealsWith({ midTurnSendPoint: 9 }, { line_num: 9 }), false)
    assert.equal(failedSendHealsWith({ midTurnSendPoint: 9 }, { line_num: 10 }), true)
    assert.equal(failedSendHealsWith({ midTurnSendPoint: null }, { line_num: 1 }), true)
})
```

`midTurnStore.test.js` (slice `_scheduleMidTurnOrphanCheck` and `_convertMidTurnOrphans`; prepend `const midTurnOrphanTimers = new Map()`; deps add `MID_TURN_ORPHAN_GRACE_MS: 0`, `PROCESS_STATE`, and an `inflightSends` Map; the `_applySendFailure` stub records its calls and calls `this._removeMidTurnMessage(sessionId, requestId)` like the real one; `recomputeVisualItems() {}`; wait with `await new Promise(r => setTimeout(r, 0))`):
```js
test('orphan check converts after the grace delay', ...)
// one bubble with _midTurn.entry { sessionId:'s', text:'go' }, processStates.s = USER_TURN -> after timer:
// bubble gone; _applySendFailure called once with (requestId, { ...entry, midTurnShown: true, midTurnSendPoint: 9 },
//   { code: 'mid_turn_not_taken', messageKey: 'session.sendFailure.midTurnNotTaken' })
test('orphan check is cancelled by a new assistant turn', ...) // processStates.s = ASSISTANT_TURN at fire time -> no call, bubble kept
test('orphan check without bubbles does nothing', ...)
test('conversion consumes the in-flight entry', ...)            // inflightSends has requestId before -> gone after the conversion
```

`processSnapshots.test.js` (the `_scheduleMidTurnOrphanCheck` stub records its calls):
```js
test('assistant -> user schedules the orphan check', ...)
test('assistant -> dead schedules the orphan check', ...)
test('snapshot patched to USER_TURN schedules the orphan check', ...)       // setActiveProcesses with the session in user_turn
test('snapshot without the session schedules the orphan check', ...)       // setActiveProcesses([]) while the session was assistant_turn
```

`asyncQuestionStorage.test.js` (it slices the real `resolveInflightSends`):
```js
test('an older identical line does not heal a mid-turn failed bubble', ...) // failedSends entry { midTurnSendPoint: 9, text: 'ok' }, items [{ line_num: 5, kind: 'user_message', parsed: { text: 'ok' } }] -> entry kept; same with line_num 10 -> removed (the fixture reads item.parsed)
```

- [ ] **Step 2: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/midTurnBubbles.test.js src/stores/midTurnStore.test.js` — Expected: new tests FAIL.

- [ ] **Step 3: Implement**

1. `failedSendHealsWith` in `utils/midTurnBubbles.js`.
2. `_scheduleMidTurnOrphanCheck` and `_convertMidTurnOrphans` in `data.js`. `_convertMidTurnOrphans` returns early when `processStates[sessionId]?.state === PROCESS_STATE.ASSISTANT_TURN`; otherwise, for each bubble in send order: `inflightSends.delete(requestId)` first (as `failInflightSend` does, so a late error frame, the audit or `failPendingSendsForSession` cannot fail it a second time), then `this._applySendFailure(bubble._midTurn.requestId, { ...bubble._midTurn.entry, midTurnShown: true, midTurnSendPoint: bubble._midTurn.sendPoint }, { code: 'mid_turn_not_taken', messageKey: 'session.sendFailure.midTurnNotTaken' })` (which removes the bubble, Task 3 step 3.7).
3. Call `this._scheduleMidTurnOrphanCheck(sessionId)` when a turn ends:
   - `setProcessState`: in the existing `if (wasAssistantTurn && state !== ASSISTANT_TURN)` hook (~6148) **and** before `_dropProcessState` in the `state === 'dead'` branch (~6084) when the previous state was `ASSISTANT_TURN`;
   - `setActiveProcesses` (reconnect snapshot): before the rebuild (the loop at ~6213 already walks `processStates`), collect the ids whose state is `ASSISTANT_TURN`; after the rebuild, schedule the check for each of them whose new state is not `ASSISTANT_TURN` — deleted (~6221) **or** patched through `_patchProcessState`.
   Add a recording `_scheduleMidTurnOrphanCheck` stub to `stores/processSnapshots.test.js` and a no-op one to `stores/nestedAgentState.test.js`.
4. `unloadSession`: clear and delete the session's timer.
5. `resolveInflightSends` (~4590, failed-send loop): skip a failed entry unless some matching item satisfies `failedSendHealsWith(entry, item)`. Add `failedSendHealsWith` to the deps of `utils/asyncQuestionStorage.test.js` (the only fixture that slices `resolveInflightSends`; its existing items have no `line_num` and its entries no `midTurnSendPoint`, so `failedSendHealsWith` returns `true` there). `utils/attachmentRecovery.test.js` only checks source text: if a checked text changed, update that expectation.
6. i18n `session.sendFailure.midTurnNotTaken` (after `session.sendFailure.notDelivered`):
   - en: "Sent while the agent was working, but it does not appear in the conversation. The agent may not have received it."
   - fr: "Envoyé pendant que l'agent travaillait, mais absent de la conversation. L'agent ne l'a peut-être pas reçu."
   - de: "Gesendet, während der Agent arbeitete, erscheint aber nicht in der Unterhaltung. Der Agent hat sie möglicherweise nicht erhalten."
   - es: "Enviado mientras el agente trabajaba, pero no aparece en la conversación. Es posible que el agente no lo haya recibido."
   - pt-BR: "Enviada enquanto o agente trabalhava, mas não aparece na conversa. O agente pode não tê-la recebido."

- [ ] **Step 4: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/midTurnBubbles.test.js src/stores/midTurnStore.test.js src/stores/processSnapshots.test.js src/stores/nestedAgentState.test.js src/utils/asyncQuestionStorage.test.js src/utils/asyncQuestionSendRecovery.test.js src/utils/attachmentRecovery.test.js src/i18n/index.test.js && npm run lint:i18n` — Expected: PASS.

- [ ] **Step 5: Commit** (files listed one by one) — `feat(chat): turn an untaken mid-turn message into a failed bubble`.

---

### Task 5: The per-session send anchor in the store

**Files:**
- Create: `frontend/src/utils/sendAnchor.js`
- Test: `frontend/src/utils/sendAnchor.test.js`, `frontend/src/stores/midTurnStore.test.js` (bind test)
- Modify: `frontend/src/stores/data.js`, `frontend/src/stores/settings.js` (the `clearAllSendAnchors` watcher)

**Interfaces:**
- Produces (`utils/sendAnchor.js`):
  - `createSendAnchor(seq: number, rowLineNum: number, requestId: string): SendAnchor` → `{ seq, rowLineNum, requestId, clamp: true, clampPx: null, expanded: false }` (`requestId` lets a failure follow only its own send: two quick idle sends share the `-2000` slot)
  - `moveSessionKeyed(map: object, fromId: string, toId: string): void` → moves `map[fromId]` to `map[toId]` when present
  - `anchorRowMissing(anchor: SendAnchor|null, visualItems: Array): boolean` → `true` when `anchor` exists and no visual item has `lineNum === anchor.rowLineNum`
  - `followSendAnchor(anchor: SendAnchor|null, fromLineNum: number, toLineNum: number|null, { clamp } = {}): SendAnchor|null` → unchanged `anchor` when `!anchor || anchor.rowLineNum !== fromLineNum`; `null` when `toLineNum === null`; else `{ ...anchor, rowLineNum: toLineNum, clamp: clamp ?? anchor.clamp }`.
- Produces (store, `localState.sendAnchors: { [sessionId]: SendAnchor }`, module-level `let sendAnchorSeq = 0`):
  - `_setSendAnchor(sessionId, rowLineNum, requestId)` — `createSendAnchor(++sendAnchorSeq, rowLineNum, requestId)`.
  - `_followSendAnchor(sessionId, fromLineNum, toLineNum, options)` — applies `followSendAnchor`; deletes the entry when the result is `null`. (Replaces the Task 3 no-op.)
  - `endSendAnchor(sessionId)`.
  - `freezeSendAnchorClamp(sessionId, clampPx)` — sets `clampPx` once (keeps an existing value).
  - `expandSendAnchorClamp(sessionId)` — sets `expanded: true`.
  - `clearAllSendAnchors()` — empties `localState.sendAnchors`. Called by a new watcher in `frontend/src/stores/settings.js` `initSettings()`, next to the `showMessageTimestamps` watcher (~1581) and with the same lazy `await import('./data')`: `watch(() => store.anchorSentMessage, async (enabled) => { if (!enabled) (await import('./data')).useDataStore().clearAllSendAnchors() })`.

- [ ] **Step 1: Write the failing tests**

`sendAnchor.test.js`:
```js
test('createSendAnchor starts clamped and not expanded', ...)  // deepEqual { seq: 1, rowLineNum: -2000, requestId: 'r1', clamp: true, clampPx: null, expanded: false }
test('moveSessionKeyed moves an entry and ignores a missing one', ...)
test('anchorRowMissing is true only when the anchored row is absent', ...)
test('followSendAnchor ignores another row', ...)              // anchor on -2001, follow(-2002 -> 12) -> same object
test('followSendAnchor moves to the real line', ...)           // follow(-2001 -> 12) -> rowLineNum 12, clamp true
test('followSendAnchor moves to the merged line', ...)         // two follows (-2001 -> 12 for another anchor, -2002 -> 12) -> rowLineNum 12
test('followSendAnchor to a failed bubble drops the clamp', ...) // follow(-2001 -> -3000, { clamp: false }) -> clamp false
test('followSendAnchor to null ends the anchor', ...)          // -> null
```
`midTurnStore.test.js`:
```js
test('bindDraftSession carries sendAnchors and midTurnMessages', ...)
// source assertion on data.js (pattern of utils/sessionTitle.test.js:207-211): the bindDraftSession body calls
// moveSessionKeyed(this.localState.sendAnchors, draftId, sessionId) and moveSessionKeyed(this.localState.midTurnMessages, draftId, sessionId),
// both before its recomputeVisualItems(sessionId) call
test('a failed send keeps its anchor on the failed row', ...)
// slice _applySendFailure and _followSendAnchor (real, with followSendAnchor in deps); other stubs as in utils/asyncQuestionSendRecovery.test.js
// except _materializeFailedSendItem, which returns { line_num: -3000 }; sendAnchors.s = { rowLineNum: -2000, requestId: 'r1', ... };
// a recompute stub that runs the anchorRowMissing check over [real rows, failed rows] -> after _applySendFailure('r1', ...)
// sendAnchors.s.rowLineNum === -3000 and clamp === false
test('registerOutgoingSend sets the anchor only with the setting on', ...)
// setting on, idle send -> _setSendAnchor(s, -2000, requestId); mid-turn send -> _setSendAnchor(s, -2001, requestId) (the real sliced addMidTurnMessage, fresh midTurnSeq);
// mid-turn '/x' -> no anchor; setting off -> no anchor
test('an anchored row missing after a recompute ends the anchor', ...)
// slice recomputeVisualItems like sessionEvents.integration.test.js; sendAnchors.s = { rowLineNum: -2001, ... }, no bubble -> after recompute sendAnchors.s is undefined;
// with the bubble present -> kept
```

- [ ] **Step 2: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/sendAnchor.test.js src/stores/midTurnStore.test.js` — Expected: new tests FAIL.

- [ ] **Step 3: Implement the module and wire every transition in `data.js`** (spec §B2, §B3):

| Where | Call |
|---|---|
| `registerOutgoingSend`, when the setting is on (`useSettingsStore().isAnchorSentMessageEnabled`) and a bubble shows | `_setSendAnchor(sessionId, midTurnShown ? bubbleLineNum : SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum, requestId)` where `bubbleLineNum` is the value returned by `addMidTurnMessage` (the ephemeral prompt bubble is also `-2000`) |
| `addSessionItems` idle catch-all (~2638), before the delete | find the first `user_message` of `newItems` that `userMessageMatchesOptimistic`; `_followSendAnchor(sessionId, -2000, match ? match.line_num : null)` |
| `clearOptimisticMessageIfMatched` (~4456), when it deletes | `_followSendAnchor(sessionId, -2000, matchedItem.line_num)` |
| `clearOptimisticMessage` (~4439) | `_followSendAnchor(sessionId, -2000, null)` |
| `resolveMidTurnMessages` | already follows (Task 3) |
| `_applySendFailure` | order, with **no recompute between the follow and the registration of the failed row**: (1) build `failedSend.item`; (2) only when `this.localState.sendAnchors?.[sessionId]?.requestId === requestId`: `_followSendAnchor(sessionId, bubbleLineNum, failedSend.item?.line_num ?? null, { clamp: false })` where `bubbleLineNum` is `-2000` (idle) or the mid-turn line returned by `_removeMidTurnMessage` (which does not recompute); (3) register `failedSends[sessionId][requestId]`; (4) remove the idle slot **without** a recompute (`delete this.localState.optimisticMessages[sessionId]` instead of `clearOptimisticMessage`, which recomputes and would make the safety net below end the anchor); (5) the existing final recompute. Otherwise the recompute safety net would see no failed row and end the anchor |
| `resolveInflightSends` failed-send self-heal | `_followSendAnchor(sessionId, entry.item?.line_num, matchingItem.line_num, { clamp: false })` before `removeFailedSend` |
| `removeFailedSend` | `_followSendAnchor(sessionId, entry.item?.line_num, null)` |
| `bindDraftSession` (~2432) | `moveSessionKeyed` for `sendAnchors` and `midTurnMessages`, before its `recomputeVisualItems(sessionId)` |
| `unloadSession` | `delete this.localState.sendAnchors?.[sessionId]` |
| `recomputeVisualItems`, on the non-deferred path and on the early-empty path, after the new visual list is known | `const anchor = this.localState.sendAnchors?.[sessionId]; if (anchor && anchorRowMissing(anchor, newVisualItems)) delete this.localState.sendAnchors[sessionId]` (the `anchor &&` guard keeps `anchorRowMissing` out of the code path of fixtures without anchors) — the safety net for every path the table does not list (async-question failed sends forgotten, ephemeral failed rows rekeyed, a staged send cancelled, …): spec §B3 "disappears with no replacement, for any reason". The rows above carry the anchor to its replacement **before** the recompute runs |

Add `_followSendAnchor() {}` / `_setSendAnchor() {}` stubs (and the `useSettingsStore` / `followSendAnchor` / `createSendAnchor` / `moveSessionKeyed` / `anchorRowMissing` deps) to every fixture that slices a modified action: grep `frontend/src/**/*.test.js` for the slice markers of `registerOutgoingSend(`, `addSessionItems(`, `clearOptimisticMessageIfMatched(`, `clearOptimisticMessage(`, `_applySendFailure(`, `resolveInflightSends(`, `removeFailedSend(`, `bindDraftSession(`, `unloadSession(` and `recomputeVisualItems(`.

- [ ] **Step 4: Run** `cd /home/twidi/dev/twicc-poc/frontend && npm test` — Expected: PASS (whole suite: many fixtures slice these actions).

- [ ] **Step 5: Commit** (files one by one) — `feat(chat): track the anchored sent message per session`.

---

### Task 6: Tail space and follow switch in the virtual scroller

**Files:**
- Modify: `frontend/src/composables/useVirtualScroll.js`
- Modify: `frontend/src/components/virtual-scroller/VirtualScroller.vue`
- Test: `frontend/src/composables/useVirtualScroll.test.js`, `frontend/src/components/virtual-scroller/VirtualScroller.sentinel.test.js`, `frontend/src/components/virtual-scroller/VirtualScroller.render.test.js`

**Interfaces:**
- Produces:
  - `useVirtualScroll` option `tailHeight` (`Ref<number>`, default `ref(0)`); returned `scrollableHeight` (`ComputedRef<number>` = `totalHeight + tailHeight`).
  - The six clamps (`batchUpdateItemHeights` fallback ~631, `scrollToIndex` ~992, `scrollToBottom` ~1059, `writeAnchor` ~1401, `scrollToAnchor` ~1544, `setScrollTop` ~1568) use `scrollableHeight` instead of `totalHeight`. `findIndexAtPosition` keeps `totalHeight`.
  - The three **position-restoring** writes (`writeAnchor` ~1401, `scrollToAnchor` ~1544, `setScrollTop` ~1568) **and `scrollToBottom`** (~1059) clamp to `domMax` finite ? `Math.max(scrollableHeight - viewportHeight, domMax)` : `scrollableHeight - viewportHeight`, with `domMax = container.scrollHeight - container.clientHeight` (`Number.isFinite` guard: some test fakes have no `scrollHeight`, e.g. `useVirtualScrollGeometry.test.js:82`). Reason: `viewportHeight` is sometimes the content box and sometimes `clientHeight` (after `performResume` / `syncScrollPosition`), and the list has a bottom padding, so the reactive limit can sit one padding (+1px sentinel) below the browser's real limit; a user at the very bottom would then move up at a turn end (clamp restore) or after a KeepAlive return, and `scrollToEdge`'s DOM success check would fail its first attempts (~150 ms each). Without a tail this removes a pre-existing shortfall of up to one padding at the bottom (the targets are real earlier positions or the real end); while the DOM is still collapsed during a resume, the reactive limit stays the larger one and the retry frames work as today (`useVirtualScrollSuspension.test.js:620-675` keeps its values). `scrollToIndex` and the `batchUpdateItemHeights` fallback keep the reactive limit (navigation targets; test-only fallback).
  - `VirtualScroller` props `tailHeight` (Number, default 0) and `followBottom` (Boolean, default true); a tail element `<div class="virtual-scroller-tail" aria-hidden="true" :style="{ height: tailHeight + 'px' }" />` between `spacer-after` and the sentinel (`flex-shrink: 0`); class `at-bottom` only when `followBottom && isAtBottomRef && !scrollHold`.
  - `useVirtualScroll` returns `anchorCorrectionSeq` (`Ref<number>`), bumped each time `batchUpdateItemHeights` applies its height compensation (`container.scrollBy(...)` ~629, and the `scrollTop` fallback ~631). Task 7 uses it to tell the scroller's own compensation from a browser clamp.
  - `defineExpose` adds `totalHeight`, `viewportHeight`, `scrollableHeight`, `anchorCorrectionSeq` (consumers read them unwrapped).

- [ ] **Step 1: Write the failing tests**

`useVirtualScroll.test.js` (extend `setup()` with a `tail` option: `const tailHeight = ref(tail ?? 0)`, pass it, and set `container.contentHeight = () => vs.totalHeight.value + tailHeight.value`):
```js
test('scrollToIndex start can reach a row near the end thanks to the tail', ...)
// 40 rows x 36, viewport CLIENT_HEIGHT (400, useVirtualScroll.test.js:20), tail = CLIENT_HEIGHT - 36:
// scrollToIndex(39, { align: 'start' }) -> scrollTop === 39 * 36
test('scrollToBottom includes the tail', ...)      // tail 100 -> scrollTop === container.scrollHeight - container.clientHeight (= totalHeight + 100 + 2*PADDING - CLIENT_HEIGHT; DOM-max rule)
test('without a tail the clamps are unchanged', ...) // tail 0 -> scrollToIndex(39, start) clamps to totalHeight - CLIENT_HEIGHT
test('the height compensation bumps anchorCorrectionSeq', ...) // grow rows above the viewport -> anchorCorrectionSeq increased
test('setScrollTop reaches the DOM max when viewportHeight holds clientHeight', ...)
// fake container with a bottom padding E (scrollHeight = content + tail + E), vs.viewportHeight forced to clientHeight
// (call syncScrollPosition) -> setScrollTop(domMax) lands on scrollHeight - clientHeight, not on scrollableHeight - viewportHeight
test('scrollToAnchor and the KeepAlive restore reach the DOM max the same way', ...)
test('scrollToBottom reaches the DOM max on the first attempt', ...)
test('a container without scrollHeight keeps the reactive limit', ...)  // no NaN write
```
`VirtualScroller.sentinel.test.js`:
```js
test('followBottom false never sets the at-bottom class', ...) // observer reports intersecting -> container class has no 'at-bottom'
```
`VirtualScroller.render.test.js`:
```js
test('the tail element sits between the after-spacer and the sentinel with the given height', ...)
```

- [ ] **Step 2: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/composables/useVirtualScroll.test.js src/components/virtual-scroller/VirtualScroller.sentinel.test.js src/components/virtual-scroller/VirtualScroller.render.test.js` — Expected: new tests FAIL.

- [ ] **Step 3: Implement** as specified in Interfaces. In `VirtualScroller.vue`, pass `tailHeight: toRef(props, 'tailHeight')` to the composable.

- [ ] **Step 4: Run** the Step 2 command plus `src/composables/useVirtualScrollSuspension.test.js src/composables/useVirtualScrollGeometry.test.js src/components/virtual-scroller/VirtualScroller.update.test.js` — Expected: PASS.

- [ ] **Step 5: Commit** (files one by one) — `feat(scroller): add a tail space and a follow-bottom switch`.

---

### Task 7: Anchor geometry and the `useSendAnchor` composable

**Files:**
- Create: `frontend/src/utils/sendAnchorGeometry.js`, `frontend/src/composables/useSendAnchor.js`
- Modify: `frontend/src/utils/chatEvents/scroll.js` (`captureEventScroll` gains `follow = true`: `atBottom: follow && scroller.isAtBottom() && !movedUp`; the composable passes `follow: false`)
- Test: `frontend/src/utils/sendAnchorGeometry.test.js`, `frontend/src/composables/useSendAnchor.test.js`, the existing test file of `captureEventScroll` (grep `captureEventScroll` in `frontend/src/**/*.test.js`; add `captureEventScroll never reports atBottom when follow is false`)

**Interfaces:**
- Produces (`utils/sendAnchorGeometry.js`, pure):
  - `computeTailSpace({ contentHeight, viewportHeight, anchorTop, restingTop }): number` → `Math.max(0, Math.max(anchorTop ?? -Infinity, restingTop ?? -Infinity) + viewportHeight - contentHeight)`; `0` when both are null.
    - **Units.** The scroller's `viewportHeight` is sometimes the content box (ResizeObserver path, `VirtualScroller.vue:516-518`) and sometimes `clientHeight` (`performResume`, `syncScrollPosition`, `useVirtualScroll.js:1477, :1676`), and the list has a bottom padding (`SessionItemsList.vue:2995`). The composable therefore passes `contentHeight = totalHeight` and `viewportHeight = the DOM clientHeight` (from `getScrollState()`; the scroller's reactive `viewportHeight` and `totalHeight` are only the reactive triggers). This over-allocates the tail by the bottom padding at most, so the kept positions are reachable whichever unit the scroller's own clamps use; "Bottom" then lands at most one bottom padding below the anchored position (designer's call, see the spec note in §B5).
  - `anchoredClampPx(viewportHeight: number): number` → `Math.floor(viewportHeight / 2)` (the one-line minimum is applied in CSS, Task 9). The composable passes the DOM `clientHeight`.
  - `classifyScroll({ previousTop, top, currentMax, revisionChanged, compensated, totalHeight, lastTotal, clientHeight, lastClientHeight, tailHeight, lastTail }): 'rest' | 'clamp'` → `'clamp'` only when **all** hold, else `'rest'`:
    1. `!revisionChanged && !compensated` — not a user or explicit scroll, not the scroller's own height compensation (Task 6 `anchorCorrectionSeq`);
    2. `top < previousTop - 0.5` — the view went up;
    3. `totalHeight < lastTotal - 0.5 || clientHeight > lastClientHeight + 0.5` — the geometry shrank since the previous event (content shrink or viewport growth); **without this, every event after the first of a continuous upward scroll (smooth wheel, scrollbar drag, touch fling) would look like a clamp and be undone**;
    4. `top <= currentMax - (tailHeight - lastTail) + 1` — `top` sits at the transient max the browser had before the tail grew again;
    5. `previousTop <= currentMax + 1` — the previous position is reachable again (the tail grew in the same flush).
    - Why: the browser clamps `scrollTop` at layout when the content shrinks or the viewport grows; the ResizeObserver then grows the tail in the same Vue flush, and only then is the scroll event dispatched.
    - **All inputs are DOM values** (never the scroller's `viewportHeight`, whose unit varies): `top`, `currentMax = scrollHeight - clientHeight` and `clientHeight` from `getScrollState()` now; `tailHeight` = the current tail; `previousTop`, `lastTotal`, `lastClientHeight`, `lastTail` = values seen at the previous `onScroll`; `revisionChanged` = `getScrollRevision()` differs from the value seen at the previous `onScroll`; `compensated` = `anchorCorrectionSeq` differs from the value seen at the previous `onScroll`.
  - `planAnchoredRowRestore({ anchorKeyBefore, anchorOffset, rowLineNum, positions }): { action: 'top', top: number } | { action: 'none' }` → when the row `rowLineNum` is in `positions`, `{ action: 'top', top: row.top - anchorOffset }`; else `none`. (`anchorKeyBefore` is only used by the caller to measure `anchorOffset`.)
- Produces (`composables/useSendAnchor.js`):
  ```js
  export function useSendAnchor({ sessionId /* Ref<string> */, enabled /* Ref<boolean> */, scrollerRef, store }) → {
      anchor,              // ComputedRef<SendAnchor|null>: store.localState.sendAnchors[sessionId] when enabled, else null
      tailHeight,          // ComputedRef<number>: computeTailSpace({ contentHeight: totalHeight, viewportHeight: DOM clientHeight, anchorTop: top of anchor.rowLineNum in positions (null when no live anchor), restingTop }); the scroller's reactive totalHeight / viewportHeight / positions are the triggers (see "Units"); 0 when !enabled
      clampFor,            // (lineNum) => number|null: anchor.clampPx when enabled && anchor.clamp && !anchor.expanded && lineNum === anchor.rowLineNum
      apply,               // async () => boolean — see "apply order" below
      captureRows,         // (rows) => snapshot|null — `rows` = the display rows BEFORE the change; see "rows changes" below
      restoreRows,         // (snapshot, rows) => void — `rows` = the display rows AFTER the change; see "rows changes" below
      onScroll,            // () => void — see "scroll events" below
      onResume,            // () => void: seeds restingTop only when it is null, from the scroller's reactive scrollTop (the position writeAnchor intends), never the DOM value (often clamped right after a reattach)
      scrolledSinceApply,  // () => boolean: getScrollRevision() !== appliedRevision
      isApplied,           // () => boolean: appliedSeq === anchor.seq
      isApplying,          // () => boolean: an apply() is in flight
  }
  ```
  - **Scroller access.** Values exposed by `VirtualScroller` arrive unwrapped through `proxyRefs` (see the comment at `useChatNavigation.js:66-68`): read `scrollerRef.value?.totalHeight`, `scrollerRef.value?.viewportHeight`, `scrollerRef.value?.positions`, `scrollerRef.value?.anchorCorrectionSeq` as plain values, never `.value` on them.
  - **Two revision baselines.** `lastRevision` (seen at the previous `onScroll`, input of `classifyScroll`) and `appliedRevision` (input of `scrolledSinceApply`). `setScrollTop`, `scrollToKey` and `scrollToAnchor` bump the revision, so a write made by the composable itself re-records `appliedRevision` **only when the view was not scrolled before the write**: `const kept = !scrolledSinceApply(); write(); if (kept) appliedRevision = getScrollRevision()`. Otherwise a restore after a real user scroll would erase it, and a later placement would jump back to the anchor (spec §B2).
  - **`restingTop`.** Seeded from the scroller's reactive `scrollTop` when `enabled` becomes true (immediate watch) and by `onResume()` when still `null`; set by `apply()` and by `onScroll()` ('rest'); reset to `null` when `enabled` becomes false.
  - **Apply order.** `apply(): Promise<true | 'missing' | 'hidden'>`: `'missing'` when there is no anchor; `'hidden'` when the scroller is suspended or `clientHeight === 0`; otherwise set `appliedSeq = anchor.seq` and `isApplying = true`, then inside `try { … } finally { isApplying = false }`: `store.freezeSendAnchorClamp(sessionId, anchoredClampPx(getScrollState().clientHeight))` (the clamp shapes the row height, so it comes before the scroll); `await nextTick()`; `await scroller.scrollToKey(anchor.rowLineNum, { align: 'start' })` (`false` → return `'missing'`); then, because `scrollToKey` reports success as soon as the row is merely visible, write the exact top once: `scroller.setScrollTop(rowTop)` with `rowTop` read from `positions`; set `restingTop = rowTop`; re-record `appliedRevision` and `lastRevision` (unconditionally: `apply` defines the anchored position); return `true`.
  - **Rows changes.** The composable keeps `renderedAnchorKey`: the anchored row key as of the last post-flush render (a `watch(..., { flush: 'post' })` on `anchor.rowLineNum`). The store follows the anchor (bubble → real line, → failed bubble) **inside** the same action that changes the rows, before the pre-flush watcher runs, so the capture must use the old key.
    - `captureRows()` returns `null` when `!enabled`, when the scroller is suspended / `clientHeight === 0`, or when an anchor exists and is not settled (`anchor && (isApplying() || !isApplied())`). **With no anchor** it still captures (only the first-visible branch applies then), so session-event rows and group changes above the viewport never shift the view in anchor mode (spec §B5). Otherwise it returns `{ anchorOffset, eventSnapshot }`: `anchorOffset` = top of `renderedAnchorKey` in `positions` − DOM `scrollTop` (or `null` when that row is not in `positions`), and `eventSnapshot = captureEventScroll({ scroller, rows, intent: 0, follow: false })` (`utils/chatEvents/scroll.js`, which reads the DOM `scrollTop` and picks a surviving first-visible row).
    - `restoreRows(snapshot)` (after `nextTick`): if a **live** anchor exists at restore time, the view was not scrolled since apply, `anchor.clamp !== false` (spec §B3: following to a failed bubble never moves the view) and `anchorOffset !== null` → `planAnchoredRowRestore` with the **new** `anchor.rowLineNum` → `setScrollTop(top)` when it differs by more than 0.5px. In every other case — including `planAnchoredRowRestore` returning `'none'` (the anchored row vanished, the anchor just ended) — fall through to `planEventScrollRestore({ snapshot: eventSnapshot, rows, positions, intent: 0, revision: getScrollRevision() })` → `scrollToAnchor` only for an `'anchor'` action (it already returns `none` when the first visible row kept its index and top, and when a user or explicit scroll happened in between; `'bottom'` cannot happen since the capture used `follow: false`). Each write follows the "kept" rule above for `appliedRevision`.
  - **Scroll events.** `onScroll()` returns at once when `!enabled`, when the scroller is suspended or `clientHeight === 0` (a KeepAlive detach or a hidden tab resets `scrollTop` to 0). Otherwise `classifyScroll(...)`: `'rest'` → below the DOM max, `restingTop = top`; **at the DOM max** (`top >= currentMax - 1`), `restingTop = Math.max(restingTop ?? -Infinity, anchorTop ?? -Infinity, totalHeight - clientHeight)` — the max is defined by the kept positions plus the over-allocation (bottom padding, 1px sentinel), so setting `restingTop = top` there would grow the tail by up to the padding + 1px at every scroll event at the bottom (a feedback loop), and with no tail it would create a one-time empty space; `totalHeight - clientHeight` keeps a user sitting at the real content end recorded with a zero tail. `'clamp'` → leave `restingTop` unchanged (condition 5 already proves `previousTop` is reachable with the current tail; setting it to `previousTop` would add one padding of empty space per turn end) and `nextTick(() => { const kept = !scrolledSinceApply(); setScrollTop(previousTop); if (kept) appliedRevision = getScrollRevision() })` (the re-record runs inside the `nextTick`, after the write). Always update `previousTop`, `lastRevision` and the seen `anchorCorrectionSeq`.
  - **Accepted (designer's call):** any `pointerdown` in the scroller bumps the user-scroll revision (`useVirtualScroll.js` ~762), so a click on "Show more" or a text selection counts as "scrolled since apply". The consequence is only that later row changes keep the first visible row instead of the anchored row's offset; the view still does not move.
  - Turning the setting off ends every anchor (Task 5, `clearAllSendAnchors`), so turning it on again never revives an old one (spec §B1).

- [ ] **Step 1: Write the failing tests**

`sendAnchorGeometry.test.js`:
```js
test('computeTailSpace fills the viewport right after a send', () =>
    assert.equal(computeTailSpace({ contentHeight: 1000, viewportHeight: 600, anchorTop: 900, restingTop: 0 }), 500))
test('computeTailSpace shrinks to 0 as content grows', () =>
    assert.equal(computeTailSpace({ contentHeight: 2000, viewportHeight: 600, anchorTop: 900, restingTop: 900 }), 0))
test('computeTailSpace keeps the resting position reachable after a shrink', () =>
    assert.equal(computeTailSpace({ contentHeight: 1450, viewportHeight: 600, anchorTop: null, restingTop: 900 }), 50))
test('computeTailSpace is 0 with nothing to keep', () =>
    assert.equal(computeTailSpace({ contentHeight: 100, viewportHeight: 600, anchorTop: null, restingTop: null }), 0))
test('anchoredClampPx is half the viewport', () => assert.equal(anchoredClampPx(601), 300))
// base: a 50px content shrink at the end; clientHeight 600; before: total 1500, tail 0, top 900 (= max);
// after the shrink the browser clamped to 850, then the tail grew to 50 (currentMax back to 900)
const shrink = { previousTop: 900, top: 850, currentMax: 900, revisionChanged: false, compensated: false,
    totalHeight: 1450, lastTotal: 1500, clientHeight: 600, lastClientHeight: 600, tailHeight: 50, lastTail: 0 }
test('classifyScroll detects a browser clamp once the tail made the old position reachable again', () =>
    assert.equal(classifyScroll(shrink), 'clamp'))
test('classifyScroll detects a clamp caused by a viewport growth', () =>
    assert.equal(classifyScroll({ ...shrink, totalHeight: 1500, lastTotal: 1500, clientHeight: 650, lastClientHeight: 600 }), 'clamp'))
test('classifyScroll treats a user or explicit move as rest', () =>
    assert.equal(classifyScroll({ ...shrink, revisionChanged: true }), 'rest'))
test('classifyScroll treats the scroller height compensation as rest', () =>
    assert.equal(classifyScroll({ ...shrink, compensated: true }), 'rest'))
test('classifyScroll treats a continuous upward scroll as rest', () =>
    assert.equal(classifyScroll({ ...shrink, top: 860, totalHeight: 1500, lastTotal: 1500 }), 'rest')) // no shrink
test('classifyScroll treats a drop below an unreachable old position as rest', () =>
    assert.equal(classifyScroll({ ...shrink, currentMax: 850 }), 'rest'))
test('classifyScroll treats a downward move as rest', () =>
    assert.equal(classifyScroll({ ...shrink, top: 950 }), 'rest'))
test('planAnchoredRowRestore keeps the anchored row at its offset on its new key', ...) // rowLineNum 12 at top 960, anchorOffset 0 -> { action:'top', top: 960 }
test('planAnchoredRowRestore does nothing when the row is not rendered', ...)            // -> { action:'none' }
```
`useSendAnchor.test.js` (fake scroller exposing **plain values** — `positions` (array), `totalHeight`, `viewportHeight`, `anchorCorrectionSeq`, `suspended` as getters over test-controlled variables — and the methods `getScrollState`, `getScrollRevision`, `scrollToKey`, `setScrollTop`, `scrollToAnchor`; fake `store` with `localState.sendAnchors` and the `freezeSendAnchorClamp` / `expandSendAnchorClamp` actions):
```js
test('clampFor returns the frozen height only for the anchored row', ...)
test('clampFor is null once expanded, for a failed-bubble anchor, or when disabled', ...)
test('apply freezes the clamp before scrolling, then writes the exact top', ...) // call order: freezeSendAnchorClamp, scrollToKey(row, { align: 'start' }), setScrollTop(rowTop)
test('apply returns missing when the row is missing, hidden when the scroller is hidden, and always clears isApplying', ...)
test('a restore after a user scroll keeps scrolledSinceApply true', ...)
test('captureRows still captures with no anchor (first-visible branch only)', ...)
test('onResume keeps a non-null restingTop and seeds a null one from the reactive scrollTop', ...)
test('tailHeight is 0 when disabled', ...)
test('isApplied is false before apply and true after; a new seq resets it', ...)
test('captureRows returns null while applying or before apply', ...)
test('restoreRows keeps the anchored row offset when not scrolled, on the followed key', ...)
test('restoreRows keeps the view when the anchor followed to a failed bubble', ...)
test('restoreRows keeps the first visible rows when the anchored row vanished', ...) // anchor ended in the same action -> first-visible branch, no TypeError
test('onScroll restores the previous position after a clamp', ...)
test('onScroll ignores events while suspended or hidden', ...)
test('a rest at the DOM max does not raise restingTop beyond the kept positions', ...)
test('repeated scrolls to the bottom keep the tail constant', ...) // 5 scroll events at the DOM max -> tailHeight unchanged
test('a clamp at the DOM max does not raise restingTop', ...)
test('onScroll restores the previous position after a clamp at the DOM max', ...) // fake scroller with viewportHeight = clientHeight and a bottom padding E; setScrollTop fake applies the Task 6 clamp -> lands on previousTop
test('a rest at the real content end with no tail keeps the tail at 0', ...)
test('restingTop is seeded from the current scrollTop when enabled turns on', ...)
```

- [ ] **Step 2: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/sendAnchorGeometry.test.js src/composables/useSendAnchor.test.js` plus the `captureEventScroll` test file — Expected: FAIL (modules missing, `follow` ignored).

- [ ] **Step 3: Implement** both modules and the `follow` flag with the signatures above.

- [ ] **Step 4: Run** the Step 2 command plus `'src/utils/chatEvents/*.test.js'` (quoted glob: Node 22 does not accept a directory) — Expected: PASS.

- [ ] **Step 5: Commit** (files one by one) — `feat(chat): add the send-anchor geometry and composable`.

---

### Task 8: Wire anchor mode into `SessionItemsList.vue`

**Files:**
- Modify: `frontend/src/components/session/detail/SessionItemsList.vue`
- Test: new `frontend/src/components/session/detail/SessionItemsList.anchorMode.test.js` (source drift test)
- Existing tests that slice this file must stay green; they throw a `ReferenceError` on a new free identifier inside a slice they run, so add the new names (`followsBottom`, `anchorMode`, `sendAnchor`, `placeAtBottomOrAnchor`, `stopBottomFollowOperations`) to their parameter lists / stubs where a slice now uses them: `SessionItemsList.deferred.test.js` (the `listSetup` parameter list, the deactivation and follow slices), `SessionItemsList.scroll.test.js` (the event-transaction slices and the `resolveStability…Convert` slice that contains `onUserScroll`), `SessionItemsList.events.test.js` (the `scrollToLineNum` / `handleSearchNavigate` and `rowMemo` slices), `sessionDraftPromotion.test.js`, and the other `SessionItemsList.*.test.js` files (`subagentLoad`, `loading`, `resume`).

**Interfaces:**
- Consumes: Task 1 getter, Task 5 store actions, Task 6 props/exposed values, Task 7 composable.
- Produces (inside the component): `anchorMode` (`computed(() => settingsStore.isAnchorSentMessageEnabled && !props.parentSessionId)`), `followsBottom()` (`() => !anchorMode.value`), `async placeAtBottomOrAnchor(options = {})`:
  - a live anchor that this list already applied and the user scrolled away from (`sendAnchor.isApplied() && sendAnchor.scrolledSinceApply()`) → do nothing (spec §B2: the view stays where the user left it);
  - another live anchor (`sendAnchor.anchor.value`) → `const result = await sendAnchor.apply()`:
    - `true` → done;
    - `'hidden'` (suspended or `clientHeight === 0`) → `pendingScrollToBottom = { isInitial: !!options.isInitial }` and keep the anchor: `onScrollerBecameVisible` calls `placeAtBottomOrAnchor` again when the chat panel shows (spec §B2);
    - `'missing'` (the anchored row is not in the list) → `store.endSendAnchor(props.sessionId)`, then `await scrollToBottomUntilStable(options)`;
  - no anchor → `await scrollToBottomUntilStable(options)`;
  - reveal flow, when `options.isInitial`: on `true` (and on "do nothing"), end the reveal like `scrollToEdgeUntilStable` does (`isInitialScrolling.value = false`); on `'hidden'`, set `isInitialScrolling.value = true`, like the existing hidden first-load path (~1050), so the list stays hidden until the anchor applies.

- [ ] **Step 1: Write the failing tests**

`SessionItemsList.anchorMode.test.js` reads the `.vue` source and asserts:
```js
test('each follow gate has its exact anchor-mode form', () => {
    // the source contains each of these exact forms (one per follow path):
    //   'if (!followsBottom() || (!isAutoScrollingToBottom.value && !scroller.isAtBottom())) return'   // session watcher, same session
    //   'const shouldAutoScroll = followsBottom() && (isAutoScrollingToBottom.value || scroller.isAtBottom())'   // length watcher
    //   'if (followsBottom() && (isAutoScrollingToBottom.value || scroller.isAtBottom()))'   // requestScrollToBottomIfNeeded
    //   'const wasAtBottom = followsBottom() && owner.scroller.isAtBottom()'   // executePendingLoad (rest of the expression unchanged)
    //   'wasNearBottomAtDeactivation = scroller ? followsBottom() && scroller.isAtBottom() : false'   // onDeactivated
    //   'if (followsBottom() && scroller.isAtBottom()) return'   // streaming swap hook
    // and no other line contains 'isAtBottom()' except the provideFooterMotion option ('isAtBottom: () =>'), gated by pinEnabled
})
test('the footer pin is off in anchor mode', () => { /* pinEnabled computed contains '!anchorMode.value' */ })
test('placements go through placeAtBottomOrAnchor', () => {
    // onScrollerBecameVisible, the session watcher first-load call, handleRetry and onComputeCompleted
    // call placeAtBottomOrAnchor(, not scrollToBottomUntilStable(
})
test('a send made while the list is inactive is applied on return', () => {
    // handlePostResume calls sendAnchor.onResume() and applies a live anchor that is not applied yet (placeAtBottomOrAnchor or sendAnchor.apply)
})
test('only search navigation expands the clamp', () => {
    // 'expandSendAnchorClamp' appears in handleSearchNavigate and in the SessionItem @expand-clamp binding, not in scrollToLineNum
})
test('the VirtualScroller receives the tail and the follow switch', () => {
    // template has ':tail-height="sendAnchor.tailHeight.value"' and ':follow-bottom="!anchorMode"'
})
test('the event transaction is skipped in anchor mode', () => { /* the displayItems watcher returns early when anchorMode.value */ })
```
- [ ] **Step 2: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/components/session/detail/SessionItemsList.anchorMode.test.js` — Expected: FAIL.

- [ ] **Step 3: Implement** (spec §B2–§B5; line numbers from the current file):
1. `const sendAnchor = useSendAnchor({ sessionId: toRef(props, 'sessionId'), enabled: anchorMode, scrollerRef, store })`; `anchorMode`, `followsBottom`, `placeAtBottomOrAnchor` as in Interfaces.
2. Follow gates — use exactly the forms of the Step 1 drift test: session watcher same-session branch (~1032), length watcher (~1173), `requestScrollToBottomIfNeeded` (~1996), `executePendingLoad` `wasAtBottom` (~1601), `onDeactivated` `wasNearBottomAtDeactivation` (~748), streaming swap early return (~1251). A plain `followsBottom() &&` prefix is wrong at ~1032 (it inverts a negative guard) and at ~1173 / ~1996 (`a && b || c` still follows). Footer: `pinEnabled: computed(() => !props.parentSessionId && !anchorMode.value)` (~458).
3. Placements — replace `scrollToBottomUntilStable(` by `placeAtBottomOrAnchor(` at ~838 (`onScrollerBecameVisible`), ~1055 (first load), ~1103 (`handleRetry`), ~1132 (`onComputeCompleted`).
4. Apply on send: `watch(() => sendAnchor.anchor.value?.seq, (seq, old) => …)`. When `seq` is new: run the body of `onUserScroll()` that cancels bottom-follow operations (extract it to `stopBottomFollowOperations()` and call it from both), then `await placeAtBottomOrAnchor()` (it handles the hidden panel and a missing row).
5. Rows changes in anchor mode: `watch(displayItems, (next, previous) => …, { flush: 'pre' })` → when `anchorMode.value` and the same guards as the event transaction pass (`sessionActive.value`, `props.viewActive`, scroller present, not suspended, `clientHeight > 0`, ~600-604): `const snap = sendAnchor.captureRows(previous)` then `nextTick(() => sendAnchor.restoreRows(snap, displayItems.value))`. The existing event transaction watcher (~597) returns early when `anchorMode.value` (the new watcher handles event rows too).
6. `onGapScroll` (the `@scroll` handler) also calls `sendAnchor.onScroll()`. `handlePostResume` (~803) calls `sendAnchor.onResume()`, then, when `anchorMode.value`, no apply is in flight (`!sendAnchor.isApplying()`, so it does not race `onScrollerBecameVisible`) and a live anchor is not applied yet (`sendAnchor.anchor.value && !sendAnchor.isApplied()`), `placeAtBottomOrAnchor()` (a send made while this list was KeepAlive-inactive: `onDeactivated` clears `pendingScrollToBottom`).
7. VirtualScroller template: `:tail-height="sendAnchor.tailHeight.value"`, `:follow-bottom="!anchorMode"`.
8. `onBeforeUnmount(() => { if (!props.parentSessionId) store.endSendAnchor(props.sessionId) })` (a KeepAlive eviction is a remount, spec §B3; the Codex draft instance stays cached, so the moved anchor survives).
9. Search: in `handleSearchNavigate` (~2281) only — not in `scrollToLineNum`, which also serves block navigation (~2312), the message-summary visit (~1915) and inline-artifact navigation (~2273) — when `lineNum === sendAnchor.anchor.value?.rowLineNum`, call `store.expandSendAnchorClamp(props.sessionId)` before scrolling.
10. SessionItem slot (~2645): `:clamp-max-height="sendAnchor.clampFor(item.lineNum)"` and `@expand-clamp="store.expandSendAnchorClamp(sessionId)"`; add `sendAnchor.clampFor(item.lineNum)` to `rowMemo` (~1782).

- [ ] **Step 4: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test 'src/components/session/detail/*.test.js' 'src/utils/chatEvents/*.test.js' src/composables/useFooterMotion.test.js src/composables/useSendAnchor.test.js` (quoted globs: Node 22 rejects a directory argument) — Expected: PASS.

- [ ] **Step 5: Commit** (files one by one) — `feat(chat): anchor the sent message at the top in anchor mode`.

---

### Task 9: Clamp the anchored message with "Show more"

**Files:**
- Modify: `frontend/src/components/session/detail/SessionItem.vue`
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`
- Test: new `frontend/src/components/session/detail/SessionItem.clamp.test.js` (source test), `frontend/src/styles/user-message.test.js` (existing, must stay green), `frontend/src/i18n/index.test.js`

**Interfaces:**
- Consumes: Task 8 binds `clampMaxHeight` and listens to `expand-clamp`.
- Produces: `SessionItem` prop `clampMaxHeight: { type: Number, default: null }`; emit `'expand-clamp'`; i18n key `session.anchoredMessage.showMore` (en "Show more", fr "Voir plus", de "Mehr anzeigen", es "Ver más", pt-BR "Ver mais").

- [ ] **Step 1: Write the failing test** `SessionItem.clamp.test.js` (reads the `.vue` source):
```js
test('the clamp wraps the message content, not the failed-send banner', () => {
    // the element with class 'anchored-clamp' closes before '<FailedSendBanner'
})
test('the clamp height has a one-line floor', () => {
    // the bound style contains 'max(' and '1lh'
})
test('Show more emits expand-clamp and uses the i18n key', () => {
    // template contains "emit('expand-clamp')" and "session.anchoredMessage.showMore"
})
test('the clamp exists only when clampMaxHeight is set', () => { /* v-if / :class keyed on clampMaxHeight !== null */ })
test('the clamp wrapper is rendered only for user messages, in both provider branches', () => {
    // the wrapper's condition includes kind === 'user_message'; assistant / working / streaming rows keep their
    // renderer as a direct child of .session-item (CSS at SessionItem.vue ~674, ~1050-1070 relies on it)
})
test('children inside the clamp wrapper keep the bubble spacing', () => {
    // the style block contains a '.anchored-clamp > *:not(:last-child)' rule with 'margin-bottom: var(--wa-space-s)'
})
```

- [ ] **Step 2: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/components/session/detail/SessionItem.clamp.test.js` — Expected: FAIL.

- [ ] **Step 3: Implement**
- Only for `kind === 'user_message'` and only while `clampMaxHeight !== null`: wrap the provider message renderer of the formatted branch (the `ClaudeCodeMessage` block ~286–306 and the `CodexMessage` block ~339–348; split each `v-if` so assistant, working and streaming rows keep rendering exactly as today, as direct children of `.session-item`) in `<div class="anchored-clamp" :style="{ maxHeight: `max(${clampMaxHeight}px, 1lh)` }" ref="clampEl">` with `overflow: hidden`. A user message without a clamp renders exactly as today (no wrapper), so the existing `.session-item > *:nth-child(n + 2):not(:last-child)` spacing (~857) and the user-message CSS tests are untouched.
- Accepted (designer's call): adding or removing the wrapper remounts the message renderer (markdown re-render, images reloaded). It happens at most three times per anchor — the clamp freeze right after the send (the bubble was just rendered), "Show more" (a user action) and the end of the anchor (usually off screen, at the next send). Always wrapping every user message would change the DOM of all user bubbles; not worth it for this experiment.
- Inside the wrapper, `Message.vue` renders a fragment (attachment strip + content list) that loses the `.session-item > *` spacing: add `.anchored-clamp > *:not(:last-child) { margin-bottom: var(--wa-space-s) }`.
- `isOverflowing` ref, updated by a `ResizeObserver` on `clampEl` while clamped (`el.scrollHeight > el.clientHeight + 1`); disconnect on unmount or when the clamp goes away.
- When `clampMaxHeight !== null && isOverflowing`: a `<wa-button size="small" appearance="plain" variant="neutral" class="anchored-clamp-more" @click="emit('expand-clamp')">{{ t('session.anchoredMessage.showMore') }}</wa-button>` right after the wrapper (inside the bubble, before `FailedSendBanner` / `MessageTimestamp`). `wa-button` is already imported in `main.js` (check; import it there if not).
- A short fade at the bottom of the clamped wrapper (CSS mask) so the cut is visible; keep the existing `.session-item[data-kind="user_message"]` rules and their tests intact.
- i18n key in all five catalogs.

- [ ] **Step 4: Run** `cd /home/twidi/dev/twicc-poc/frontend && node --test src/components/session/detail/SessionItem.clamp.test.js src/styles/user-message.test.js src/i18n/index.test.js && npm run lint:i18n` — Expected: PASS.

- [ ] **Step 5: Commit** (files one by one) — `feat(chat): clamp a long anchored message with a show-more control`.

---

### Task 10: Full verification and manual check

**Files:** none (verification only).

- [ ] **Step 1: Run the whole frontend suite**

Run: `cd /home/twidi/dev/twicc-poc/frontend && npm test`
Expected: PASS, no new failure.

- [ ] **Step 2: Build the non-HMR bundles only if touched** — none of `artifact-broker/`, `artifact-shell/`, `artifact-theme/`, `browser-companion/`, `share-session/`, `share-recent/`, `element-select/` is modified by this plan; if a task did modify one, run `cd /home/twidi/dev/twicc-poc/frontend && npm run build`.

- [ ] **Step 3: Hand the manual checklist to the owner** (the owner restarts the dev servers; do not restart them yourself). Checklist, setting OFF then ON:
  1. OFF: send while the agent works → the bubble shows at once, at the bottom, above "working"; it becomes the real message with no jump; follow-the-bottom unchanged.
  2. OFF: send `/something` while the agent works → no bubble (today's behaviour).
  3. ON: idle send → the message sits at the top, empty space below, the answer streams below with no scroll.
  4. ON: send while the agent works → the bubble is at the top; the rest of the current step lands above it, out of view; the real message replaces it with no jump.
  5. ON: a long message → clamped to half the view with "Show more"; the click expands it; the next send moves the clamp.
  6. ON: scroll to the end of the answer, wait for the turn to end → the view does not move.
  7. ON: "Bottom" button → goes to the end of the scrollable area (the anchored position right after a send).
  8. ON: open another session and come back (KeepAlive) → same position; reload → normal bottom placement.
  9. ON: new Codex session, first message → the list opens on the message after the id switch.
  10. ON: stop the agent before it takes a mid-turn message → after a few seconds, the bubble becomes a failed bubble with the "not taken" reason, not clamped, with Retry / Edit / Delete.
  11. ON: send while another tab of the session view (Files, Git…) is active, then come back to the chat → the list lands on the anchored message.
  12. ON while anchored: turn the setting OFF → the empty space and the clamp go away, the view stays; turn it ON again → nothing is re-anchored, following stays off.
  13. ON, right after a send: open/close the mobile keyboard or resize the window; let a pending-request form appear and go → the view does not move.
  14. ON: find-in-session to a match inside the clamped part → the message expands.
  15. ON: open a subagent tab → it behaves as before (no anchor, no tail).
  16. ON: idle Codex `/compact` → when it completes, the bubble goes away and the view does not move.
  17. ON: new Claude session, first message → the list stays on the message through the draft promotion.
  18. ON: send twice while the agent works, scroll a little, let the agent take both → no jump.
  19. ON: with an empty space below the message, switch to another session and back (KeepAlive) → same position, the empty space is still there.
