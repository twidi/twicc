# Per-shortcut disabling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A user disables any listed keyboard shortcut with a checkbox in Settings → Keyboard shortcuts. The choice is stored per device.

**Architecture:** One pure registry module declares every shortcut (id, group, keys, description key). A small gate helper `isShortcutEnabled(id)` reads a new local setting `disabledShortcuts`. Each existing key detector calls the gate before it acts. The settings section renders from the registry.

**Tech Stack:** Vue 3 (`<script setup>`), Pinia, Web Awesome (`wa-checkbox`), Node test runner (`node --test`).

**Spec:** `docs/plans/2026-11-18-disable-shortcuts-design.md` (read it first; its "Semantics of shared and special detectors" section is binding).

## Global Constraints

- Local-only setting, stored in localStorage via `SETTINGS_SCHEMA`. Never add it to `SYNCED_SETTINGS_KEYS`. No backend change, no migration.
- Setting name: `disabledShortcuts`. Value: array of id strings. Default: `[]`. Only disabled ids are stored.
- A disabled shortcut: no action, **no `preventDefault`, no `stopPropagation`**. The detector behaves as if the key did not match.
- Gate at the key **detector**, never at the action or at an internal `twicc:*` event listener (palette, header and snippet buttons reuse those events).
- With `disabledShortcuts = []`, behaviour is identical to today.
- All new UI text uses i18n: `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json` (follow `docs/internationalization.md`). Code, comments, docs in English.
- Frontend tests: `cd frontend && npm test`. One file: `cd frontend && node --test src/<path>.test.js`. Test files import only modules free of extensionless imports (see `stores/settingsPersistence.test.js`: it scans `settings.js` source instead of importing it).
- **No commit steps.** The owner asks for commits explicitly. Do not run `git add`/`commit`. Do not write the CHANGELOG. Do not run `npm install`, `migrate`, or restart servers.
- Detector rule for tab families: a key that belongs to no row (project routes, digits `6`–`9` and `0`) stays ungated and unchanged.

## Review Focus

Failure modes the spec implies. Each line names the test or check that pins it.

1. **Garbage in localStorage** (`disabledShortcuts` is a string, contains numbers, `null`): falls back to `[]`. Pinned by Task 2 validator test.
2. **`Ctrl+Alt+Shift+PageUp` and plain `Alt+PageUp`** must keep reaching the composer history as today. Pinned by Task 1 `isGoPendingChord` tests.
3. **Project routes `Alt+Shift+6..9,0`**: no row, ungated. Pinned by Task 1 `tabShortcutId` tests.
4. **Command character shared by two providers** (`/` for Claude and Codex): one id `commandActivation:/`. Disabling it removes the trigger and the hint for both. Pinned by Task 1 id test and Task 7 scan.
5. **Triple Escape with one variant disabled**: an ignored press neither counts nor resets the counter. Checked in Task 12 manual list (no unit harness for `App.vue`).

**Deliberate downgrade of spec "Guard against drift" point 2** (a test per detector family proving "no action, no `preventDefault`"): the repo has no harness for the `.vue` key handlers (tests run under `node --test`, no DOM; compiling whole SFCs is out of proportion). Three layers replace it: (a) the gate sits inside the `if` condition by construction, so a disabled shortcut cannot reach `preventDefault`; (b) Task 11 asserts, for every single-purpose handler, that the gate comes before the first `preventDefault`; (c) the Task 12 manual checklist. The owner confirms this downgrade when reviewing the plan.

---

## Detector map (all tasks use these ids)

`SHORTCUT` constant name → id string → what it gates.

| Constant | Id | Detector |
|---|---|---|
| `PALETTE` | `palette` | `App.vue` `modKey && e.key === 'k'` |
| `SEARCH` | `search` | `App.vue` `Ctrl/Cmd+Shift+F` |
| `SWITCHER_RECENT` / `SWITCHER_DISPLAYED` | `switcherRecent` / `switcherDisplayed` | `App.vue` Backquote branch (engage only) + Shift flip |
| `TOGGLE_SIDEBAR` | `toggleSidebar` | `App.vue` `Alt+Shift+B` |
| `SESSION_TABS_JUMP` / `_STEP` / `_LAST` | `sessionTabsJump` / `sessionTabsStep` / `sessionTabsLast` | `App.vue` `Alt+Shift` tab branch, session routes |
| `PROJECT_TABS_JUMP` / `_STEP` / `_LAST` | `projectTabsJump` / `projectTabsStep` / `projectTabsLast` | same branch, project routes (jump = digits 1–5 only) |
| `TERMINAL_TABS_JUMP` / `_STEP` / `_LAST` | `terminalTabsJump` / `terminalTabsStep` / `terminalTabsLast` | `App.vue` `Alt+Ctrl+Shift` terminal branch |
| `WORKFLOW_TABS_JUMP` / `_STEP` / `_LAST` | `workflowTabsJump` / `workflowTabsStep` / `workflowTabsLast` | `App.vue` `Alt+Ctrl+Shift` workflow branch |
| `FOCUS_INPUT` | `focusInput` | `App.vue` `Alt+Shift+M` |
| `GO_INPUT` / `GO_PENDING` | `goInput` / `goPending` | `App.vue` `Alt+Shift+PageDown` / `PageUp` |
| `TOGGLE_HYBRID_INPUT` / `TOGGLE_HYBRID` | `toggleHybridInput` / `toggleHybrid` | `App.vue` `Alt+Shift+T` / `H` |
| `EMERGENCY_STOP` / `HARD_KILL` | `emergencyStop` / `hardKill` | `App.vue` triple Escape / `Shift`+triple Escape |
| `MAXIMIZE` / `MINIMIZE` | `maximize` / `minimize` | `App.vue` `Alt+Shift+Enter` / `Backspace` |
| `AGENT_SETTINGS` | `agentSettings` | `App.vue` `Alt+Shift+O` |
| `TOGGLE_EDIT` | `toggleEdit` | `App.vue` `Alt+E` |
| `FIND_SESSION` | `findSession` | `App.vue` `Ctrl/Cmd+F` branch |
| `NEXT_MATCH` / `PREVIOUS_MATCH` | `nextMatch` / `previousMatch` | `SessionItemsList.vue` + `SessionSearchBar.vue` `F3` / `Shift+F3` |
| `SEND` | `send` | `MessageInput.vue` `onKeydown` and `onAsyncQuestionKeydown` |
| `INSERT_FILE` | `insertFile` | `MessageInput.vue` `onInput` `@` |
| `HISTORY_START` | `historyStart` | `MessageInput.vue` `onInput` `!` |
| `HISTORY_FIRST_LINE` | `historyFirstLine` | `MessageInput.vue` `onKeydown` `PageUp` |
| (dynamic) | `commandActivation:<char>` | `MessageInput.vue` `onInput` activation chars |
| `SUBMIT_PENDING` | `submitPending` | pending-request composable + Claude + Codex bodies |
| `TERMINAL_COPY_INSTEAD_SIGNAL` / `TERMINAL_COPY` | `terminalCopyInsteadSignal` / `terminalCopy` | `useTerminal.js` `Ctrl+C` / `Ctrl+Shift+C` |
| `TERMINAL_EOF` | `terminalEof` | informational, no detector |

---

### Task 1: Shortcut registry (pure module)

**Files:**
- Create: `frontend/src/utils/shortcutRegistry.js` (no imports)
- Test: `frontend/src/utils/shortcutRegistry.test.js`

**Interfaces:**
- Produces:
  - `SHORTCUT: Readonly<Record<string, string>>` — the table above (constant name → id).
  - `commandActivationShortcutId(char: string): string` — returns `` `commandActivation:${char}` ``.
  - `isShortcutIdDisabled(disabled: readonly string[], id: string): boolean`.
  - `tabShortcutId(family: 'session'|'project'|'terminal'|'workflow', tabAction: {type: 'direct'|'prev'|'next'|'last-visited', index?: number}): string | null` — `direct` → `<family>TabsJump`, `prev`/`next` → `…Step`, `last-visited` → `…Last`. Returns `null` for `project` + `direct` with `index` outside 1–5.
  - `isGoPendingChord(e: {altKey, shiftKey, ctrlKey, metaKey, key, code}): boolean` — true when `e.code` or `e.key` is `PageUp`/`PageDown`, with Alt and Shift, no Ctrl, no Meta.
  - Group ids (string, stable): `global`, `sessionTabs`, `sessionChat`, `layout`, `composer`, `pending`, `projectTabs`, `terminalTabs`, `workflowTabs`, `search`, `editor`, `terminal`.
  - `buildShortcutGroups(ctx: {t: Function, mod: string, backquoteKeyLabel: string, hybridEnabled: boolean}): Array<{id: string, label: string, shortcuts: Array<{id: string, toggleable: boolean, keys: string[], description: string}>}>` — same groups, rows, keys and description keys as today's `shortcutGroups` in `SettingsPopover.vue:299-443` (copy them from there). Group labels: reuse the existing keys (`settings.shortcuts.groups.*`, `composer.input.label`, `settings.sections.terminal`).
  - `SHORTCUT_ROWS: ReadonlyArray<{id: string, toggleable: boolean}>` — every static row, used by the drift guard.

- [ ] **Step 1: Write failing tests** in `shortcutRegistry.test.js`:
  - `tabShortcutId('project', {type:'direct', index:6}) === null`, `index:0 → null`, `index:5 → 'projectTabsJump'`.
  - `tabShortcutId('session', {type:'direct', index:0}) === 'sessionTabsJump'`.
  - All 12 family × action pairs map to the id of the detector map (loop over `session|project|terminal|workflow` × `direct|prev|next|last-visited`, with `index:1` for `direct`).
  - `isGoPendingChord({key:'PageUp', code:'PageUp', altKey:true, shiftKey:true, ctrlKey:false, metaKey:false}) === true`; also true when only `code` or only `key` carries `PageDown`; false with `ctrlKey:true`; false with `shiftKey:false` (plain `Alt+PageUp`); false for `key:'ArrowUp'`.
  - `commandActivationShortcutId('/') === 'commandActivation:/'`.
  - `buildShortcutGroups` with a stub `t = k => k`: every `shortcuts[].id` is unique and is a value of `SHORTCUT`; the row with id `terminalEof` has `toggleable === false`; every other static row has `toggleable === true`; with `hybridEnabled:false` ids `toggleHybridInput` and `toggleHybrid` are absent; `goPending` uses description key `settings.shortcuts.goPending` when `hybridEnabled` is false and `settings.shortcuts.goPendingHybrid` when true.
  - Every value of `SHORTCUT` (except `terminalEof`) appears in `SHORTCUT_ROWS` with `toggleable: true`, and the reverse.
- [ ] **Step 2: Run** `cd frontend && node --test src/utils/shortcutRegistry.test.js` — expect FAIL (module missing).
- [ ] **Step 3: Implement** the module per the interface block. `keys` per row: copy from `SettingsPopover.vue` (`mod` replaces the Ctrl/⌘ rows; the switcher rows use `['Ctrl', backquoteKeyLabel]` and `['Ctrl','Shift', backquoteKeyLabel]`; triple Escape keys use `t('settings.shortcuts.tripleEscape')`).
- [ ] **Step 4: Run** the same command — expect PASS.

---

### Task 2: `disabledShortcuts` setting and gate helper

**Files:**
- Modify: `frontend/src/stores/settings.js` (`SETTINGS_SCHEMA` ~line 44, `SETTINGS_VALIDATORS` ~150, getters ~388, actions ~610, `collectAllSyncedSettings` dict ~1309)
- Create: `frontend/src/utils/shortcutGate.js`
- Test: `frontend/src/stores/settingsDisabledShortcuts.test.js`

**Interfaces:**
- Consumes: `isShortcutIdDisabled` from Task 1.
- Produces:
  - Store state `disabledShortcuts: string[]` (default `[]`), getter `getDisabledShortcuts`, action `setShortcutDisabled(id: string, disabled: boolean): void` (adds/removes, keeps the list unique). It **assigns a new array** (never `push`/`splice`): the default `[]` is shared by reference through `{ ...SETTINGS_SCHEMA }`.
  - `isShortcutEnabled(id: string): boolean` in `utils/shortcutGate.js`: `!isShortcutIdDisabled(useSettingsStore().disabledShortcuts, id)`. It reads reactive state, so a `computed` that calls it tracks the setting.

- [ ] **Step 1: Write failing tests** (source scan, like `settingsPersistence.test.js`; read `settings.js` as text):
  - `SETTINGS_SCHEMA` block contains `disabledShortcuts: []`.
  - `SETTINGS_VALIDATORS` block has a `disabledShortcuts` validator: extract its source (write the validator on one line so the extraction works) and evaluate it with `new Function` — `([])` true, `(['palette'])` true, `('palette')` false, `([1])` false, `(null)` false.
  - the `const dict = {` block contains `disabledShortcuts:`.
  - `SYNCED_SETTINGS_KEYS` (import `../constants.js`) does not contain `disabledShortcuts`.
  - the action `setShortcutDisabled` exists in the source and its body contains neither `.push(` nor `.splice(`.
- [ ] **Step 2: Run** `cd frontend && node --test src/stores/settingsDisabledShortcuts.test.js src/stores/settingsPersistence.test.js` — expect the new tests FAIL.
- [ ] **Step 3: Implement** the schema entry, validator (`Array.isArray(v) && v.every(x => typeof x === 'string')`), getter, action and the `dict` entry. Add one comment line saying the value stores disabled ids only. Create `shortcutGate.js`.
- [ ] **Step 4: Run** the same command — expect PASS (`settingsPersistence.test.js` must still pass: it proves the new key persists).

---

### Task 3: Settings section UI

**Files:**
- Modify: `frontend/src/components/app/SettingsPopover.vue` (replace `shortcutGroups` computed at ~299-443 and the template at ~2387-2400; add styles near ~2839-2900)
- Modify: `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json`

**Interfaces:**
- Consumes: `buildShortcutGroups`, `commandActivationShortcutId` (Task 1); `store.disabledShortcuts`, `store.setShortcutDisabled` (Task 2).
- Produces: new catalog keys `settings.shortcuts.toggleLabel` (aria label, "Enable this shortcut") and `settings.shortcuts.notDisableable` (tooltip for rows without a checkbox: "Handled by the terminal; it cannot be disabled").

- [ ] **Step 1: Replace** the `shortcutGroups` computed: call `buildShortcutGroups({ t, mod, backquoteKeyLabel: backquoteKeyLabel.value, hybridEnabled: store.isClaudeHybridEnabled })`. Insert the dynamic command-activation rows (keep the existing provider/char collection code, lines 299-329) into the group with `id === 'composer'` right after the `insertFile` row; each such row gets `id: commandActivationShortcutId(char)` and `toggleable: true`.
- [ ] **Step 2: Template.** In each `.shortcut-item`, add in front a `<wa-checkbox>` for toggleable rows, `:checked="!store.disabledShortcuts.includes(shortcut.id)"`, `:aria-label="$t('settings.shortcuts.toggleLabel')"`, `@change` handler guarded with `event.target === event.currentTarget` that calls `store.setShortcutDisabled(shortcut.id, !event.target.checked)`. Non-toggleable rows render an inert spacer of the same width with `:title="$t('settings.shortcuts.notDisableable')"`. Add class `is-disabled` on a disabled row; style it muted (reduced opacity on keys and description, not on the checkbox). Use `:key="shortcut.id"`. Confirm `wa-checkbox` is imported in `main.js` (it is, line 96).
- [ ] **Step 3: Catalogs.** Add the two keys to all five JSON files (keep alphabetical order as the files do; translate per `docs/i18n-glossary.md`).
- [ ] **Step 4: Run** `cd frontend && npm test && npm run lint:i18n && npm run i18n:android:check`. Expect all pass. If `i18n:android:check` reports a stale generated file, run `npm run i18n:android:generate` and re-check.

---

### Task 4: Gate the global detectors in `App.vue` (simple branches)

**Files:**
- Modify: `frontend/src/App.vue` (`handleGlobalKeydown`, ~249-640)

**Interfaces:**
- Consumes: `SHORTCUT`, `tabShortcutId`, `isGoPendingChord` not needed here; `isShortcutEnabled` from `utils/shortcutGate.js`.

For every branch below, add the gate **into the `if` condition** (a failed gate skips the whole branch, so nothing is swallowed). Import `SHORTCUT` from `utils/shortcutRegistry.js` and `isShortcutEnabled` from `utils/shortcutGate.js`.

- [ ] **Step 1: Single-id branches.** Gate with one id each: `Ctrl/Cmd+K` → `PALETTE`; `Ctrl/Cmd+Shift+F` → `SEARCH`; the whole `Ctrl/Cmd+F` branch → `FIND_SESSION` (it covers the CodeMirror toggle too); `Alt+Shift+O` → `AGENT_SETTINGS`; `Alt+Shift+M` → `FOCUS_INPUT` (whole branch, including the popover-close part); `Alt+Shift+T` → `TOGGLE_HYBRID_INPUT`; `Alt+Shift+H` → `TOGGLE_HYBRID`; `Alt+E` → `TOGGLE_EDIT`; `Alt+Shift+B` → `TOGGLE_SIDEBAR`.
- [ ] **Step 2: Two-code branches.** `Alt+Shift+PageDown/PageUp`: id = `e.code === 'PageDown' ? GO_INPUT : GO_PENDING`; gate in the condition. `Alt+Shift+Enter/Backspace`: id = `MAXIMIZE` for `Enter`/`NumpadEnter`, `MINIMIZE` for `Backspace`; make the inner condition `if (layoutAction && isShortcutEnabled(layoutAction === 'maximize' ? SHORTCUT.MAXIMIZE : SHORTCUT.MINIMIZE) && !hasBlockingOverlay())`.
- [ ] **Step 3: Tab branches.** Terminal, workflow and the `Alt+Shift` session/project branch: after `tabAction` is computed, replace `if (tabAction)` by `if (tabAction && gateTab(family, tabAction))`, with `family` = `'terminal'` / `'workflow'` / (`PROJECT_DETAIL_ROUTES.has(route.name) ? 'project' : 'session'`) and a local helper `gateTab(family, action)`: `const id = tabShortcutId(family, action); return id === null || isShortcutEnabled(id)`.
- [ ] **Step 4: Run** `cd frontend && npm test` — expect PASS. Re-read the diff: every changed condition must add the gate with `&&`, nothing else.

---

### Task 5: Session switcher and triple Escape in `App.vue`

**Files:**
- Modify: `frontend/src/App.vue` (switcher ~258-292, Escape block ~564-612)

- [ ] **Step 1: Switcher engage.** In the Backquote branch condition, add `&& (sessionSwitcher.active.value || isShortcutEnabled(e.shiftKey ? SHORTCUT.SWITCHER_DISPLAYED : SHORTCUT.SWITCHER_RECENT))`. While the panel is active, cycle presses stay ungated. The keyup handler is not changed.
- [ ] **Step 2: Shift flip.** In the `e.key === 'Shift'` branch, compute `const target = sessionSwitcher.mode.value === 'mru' ? SHORTCUT.SWITCHER_DISPLAYED : SHORTCUT.SWITCHER_RECENT`. If `!isShortcutEnabled(target)`, `return` without `preventDefault`, without toggling (the panel keeps its list). Arrows and Escape inside the panel stay ungated.
- [ ] **Step 3: Triple Escape.** As the **first statement** inside `if (e.key === 'Escape' && !e.repeat) {`, add: `if (!isShortcutEnabled(e.shiftKey ? SHORTCUT.HARD_KILL : SHORTCUT.EMERGENCY_STOP)) return`. This runs before the cooldown test and the counter, so an ignored press neither counts nor resets. Do not change the existing early returns.
- [ ] **Step 4: Run** `cd frontend && npm test` — expect PASS.

---

### Task 6: Composer detectors in `MessageInput.vue`

**Files:**
- Modify: `frontend/src/components/message/MessageInput.vue` (`onAsyncQuestionKeydown` ~189, `onInput` ~908-950, `onKeydown` ~1363-1390)

**Interfaces:**
- Consumes: `SHORTCUT`, `commandActivationShortcutId`, `isGoPendingChord`, `isShortcutEnabled`.

- [ ] **Step 1: Send.** In `onAsyncQuestionKeydown` add `if (!isShortcutEnabled(SHORTCUT.SEND)) return` after the first guard. In `onKeydown` gate the `Ctrl/Cmd+Enter` branch: `if ((event.metaKey || event.ctrlKey) && event.key === 'Enter' && isShortcutEnabled(SHORTCUT.SEND))`.
- [ ] **Step 2: History keys.** In `onKeydown`, keep the `ArrowUp` path ungated. Make `PageUp` count only when `isShortcutEnabled(SHORTCUT.HISTORY_FIRST_LINE) && !isGoPendingChord(event)`; the chord is owned by the `goPending` row and must never open the history (spec Rule 2). Restructure the condition as: `const isHistoryKey = event.key === 'ArrowUp' || (event.key === 'PageUp' && !isGoPendingChord(event) && isShortcutEnabled(SHORTCUT.HISTORY_FIRST_LINE))`.
- [ ] **Step 3: Text-change triggers in `onInput`.** `@` branch: add `&& isShortcutEnabled(SHORTCUT.INSERT_FILE)`. Command branch: `commandActivationChars.value.find(c => newText[0] === c && isShortcutEnabled(commandActivationShortcutId(c)))`. `!` branch: add `&& isShortcutEnabled(SHORTCUT.HISTORY_START)`. The snippet-bar buttons (`openHistoryFromButton`, `openAtFromButton`, `openCommandFromButton`) are not changed.
- [ ] **Step 4: Run** `cd frontend && npm test` — expect PASS.

---

### Task 7: Pending-request submit detectors

**Files:**
- Modify: `frontend/src/composables/usePendingRequestSubmitShortcut.js` (handler ~line 23)
- Modify: `frontend/src/components/session/detail/items/claude_code/PendingRequestBody.vue` (`onSubmitShortcut` ~326)
- Modify: `frontend/src/components/session/detail/items/codex/PendingRequestBody.vue` (`onSubmitShortcut` ~231)

- [ ] **Step 1:** In each of the three handlers, add `if (!isShortcutEnabled(SHORTCUT.SUBMIT_PENDING)) return` right after the existing `Enter` + modifier guard. The check precedes `preventDefault`, so a disabled shortcut swallows nothing.
- [ ] **Step 2: Run** `cd frontend && npm test` — expect PASS.

---

### Task 8: Find-match detectors

**Files:**
- Modify: `frontend/src/components/session/detail/SessionItemsList.vue` (`handleSessionSearchKeydown` ~2040)
- Modify: `frontend/src/components/session/list/SessionSearchBar.vue` (`handleKeydown` ~187)

- [ ] **Step 1:** In `SessionItemsList.vue`, the `F3` branch becomes `if (e.key === 'F3' && isShortcutEnabled(e.shiftKey ? SHORTCUT.PREVIOUS_MATCH : SHORTCUT.NEXT_MATCH))`. The `Escape` branch stays as is.
- [ ] **Step 2:** In `SessionSearchBar.vue`, for the two `Enter`/`F3` branches: `Enter` stays ungated; `F3` is gated by the same id expression. Implement with a local `const f3Allowed = e.key !== 'F3' || isShortcutEnabled(e.shiftKey ? SHORTCUT.PREVIOUS_MATCH : SHORTCUT.NEXT_MATCH)` and add `f3Allowed &&` to the two navigation branches only.
- [ ] **Step 3: Run** `cd frontend && npm test` — expect PASS.

---

### Task 9: Terminal copy detectors

**Files:**
- Modify: `frontend/src/composables/useTerminal.js` (~1719, the `event.ctrlKey && event.code === 'KeyC'` branch)

- [ ] **Step 1:** Change the condition to `event.ctrlKey && event.code === 'KeyC' && isShortcutEnabled(event.shiftKey ? SHORTCUT.TERMINAL_COPY : SHORTCUT.TERMINAL_COPY_INSTEAD_SIGNAL)`. A disabled combination falls through to `return true` (key goes to xterm/PTY). Do not touch the mobile/touch key handling (~lines 117-210, 1671, 1895, 1948).
- [ ] **Step 2: Run** `cd frontend && npm test` — expect PASS.

---

### Task 10: Hide hints of disabled shortcuts

**Files:**
- Modify: `frontend/src/i18n/composerPlaceholder.js` and `composerPlaceholder.test.js`
- Modify: `frontend/src/components/message/MessageInput.vue` (`placeholderText` computed, ~571)
- Modify: `frontend/src/components/session/detail/SessionHeader.vue` (`searchTooltip` ~487)
- Modify: `frontend/src/components/sidebar/SidebarRail.vue` (`navigation.search` / `navigation.commandPalette` tooltips ~178-180)
- Modify: `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json`

**Hint inventory and decisions** (spec: do not advertise a disabled shortcut; static help prose may stay):

| Hint | Decision |
|---|---|
| Composer placeholder: command chars, `!`/history, `@`, send keys | **Adapt** (this task) |
| `session.search.openTooltip`, `navigation.search`, `navigation.commandPalette` (all take `{shortcut}`; the last two are the live rail tooltips in `SidebarRail.vue` ~178-180) | **Adapt**: plain variant when `findSession` / `search` / `palette` is disabled |
| Button tooltips with a fixed key in the catalog text: sidebar toggle (`navigation.closeSidebar/openSidebar`, `sidebar.rail.close/open`), layout (`session.layout.*Tooltip`), palette/search rail (`sidebar.rail.palette*`, `sidebar.rail.search*`), `composer.hybrid.permanentTooltip`, `files.editor.toggleEdit`, `session.search.previousTooltip` / `nextTooltip` | **Out of scope, stay as is** (the `sidebar.rail.palette*` / `sidebar.rail.search*` keys are unused fallbacks: `SidebarRail.vue` overrides them with the `navigation.*` labels). They are static tooltip text of a control that stays usable by mouse; adapting each needs a plain variant × 5 locales. The owner can ask for it later. |
| `tips.entries.*` (static help prose) | Stay as is |
| `session.switcher.switchHint` (in-panel Shift hint; in-panel keys are not gated) | Stays as is |

**Interfaces:**
- Produces: `getComposerPlaceholder(t, locale, opts)` accepts new optional booleans `sendEnabled = true`, `atEnabled = true`, `historyHintEnabled = true`. New catalog keys: `composer.shortcuts.keyboardSendOnly` ("Shortcuts: {keys} to send"), `composer.shortcuts.keyboardStartOnlyWithSend` ("Shortcuts: At start: {startHints}; {keys} to send"), `composer.shortcuts.touchStartOnly` ("Shortcuts: At start: {startHints}"), `session.search.openTooltipPlain` ("Search in conversation"), `navigation.searchPlain` ("Full-text search"), `navigation.commandPalettePlain` ("Open command palette").

Message selection (touch devices have no send keys, so `sendEnabled` is ignored there):

| `@` hint | send keys shown | start hints | message key |
|---|---|---|---|
| on | on (keyboard) | none / some | `keyboard` / `keyboardWithStart` (today) |
| on | off, or touch | none / some | `touch` / `touchWithStart` (today's touch messages) |
| off | on (keyboard) | none / some | `keyboardSendOnly` / `keyboardStartOnlyWithSend` |
| off | off, or touch | some | `touchStartOnly` |
| off | off, or touch | none | empty string (no placeholder) |

My calls: the history hint shows only when the `!` row is enabled (it leads with `!`). Accepted limit: with `!` enabled and `historyFirstLine` disabled, the hint still names PageUp. `commandChars` are filtered by the caller.

- [ ] **Step 1: Write failing tests** in `composerPlaceholder.test.js` for each row of the table above (assert the message key chosen, using a recording `t` stub that returns the key and stores its calls), plus: `historyHintEnabled:false` drops the history hint from `startHints`; defaults give today's output (existing tests stay green).
- [ ] **Step 2: Run** `cd frontend && node --test src/i18n/composerPlaceholder.test.js` — expect FAIL.
- [ ] **Step 3: Implement.** In `MessageInput.vue` pass `sendEnabled: isShortcutEnabled(SHORTCUT.SEND)`, `atEnabled: isShortcutEnabled(SHORTCUT.INSERT_FILE)`, `historyHintEnabled: isShortcutEnabled(SHORTCUT.HISTORY_START)` and `commandChars` filtered by `isShortcutEnabled(commandActivationShortcutId(c))`. The call sits in a `computed`, so the setting is tracked. In `SessionHeader.vue`, `searchTooltip` returns `t('session.search.openTooltipPlain')` when `!isShortcutEnabled(SHORTCUT.FIND_SESSION)`. In `SidebarRail.vue`, the same pattern: `navigation.searchPlain` when `!isShortcutEnabled(SHORTCUT.SEARCH)`, `navigation.commandPalettePlain` when `!isShortcutEnabled(SHORTCUT.PALETTE)` (inside the computed that builds those labels, so the setting is tracked). Add the six catalog keys in all five locales.
- [ ] **Step 4: Run** `cd frontend && npm test && npm run lint:i18n && npm run i18n:android:check` — expect PASS (regenerate Android strings as in Task 3 if needed).

---

### Task 11: Drift guards

**Files:**
- Create: `frontend/src/utils/shortcutDrift.test.js`

- [ ] **Step 1: Write the tests** (Node, read sources with `readFileSync`, walk `frontend/src` recursively, skip `*.test.js` and `shortcutRegistry.js`):
  - For every `SHORTCUT` constant whose id is toggleable, **except the 12 `*_TABS_*` constants**: at least one non-test source file matches the regex `SHORTCUT\.<NAME>\b` (word boundary: `TERMINAL_COPY` must not match `TERMINAL_COPY_INSTEAD_SIGNAL`). The 12 tab constants are gated through `tabShortcutId(` (all 12 pairs are unit-tested in Task 1); assert `tabShortcutId(` appears in `App.vue`.
  - Every `SHORTCUT.<NAME>` token found in any source file is a key of `SHORTCUT`.
  - `commandActivationShortcutId(` appears in `MessageInput.vue` and `SettingsPopover.vue` (both sides derive the id with the same helper).
  - `SettingsPopover.vue` no longer contains the literal `keys: ['Alt', 'Shift'` (the list comes from the registry only).
  - **Ordering:** for each single-purpose handler — `handler` in `usePendingRequestSubmitShortcut.js`, `onSubmitShortcut` in both `PendingRequestBody.vue`, `onAsyncQuestionKeydown` in `MessageInput.vue`, `handleSessionSearchKeydown` in `SessionItemsList.vue` — extract the function source (from its `function <name>` to the next top-level `function` or `onMounted`) and assert the index of `isShortcutEnabled(` is lower than the index of the first `preventDefault`. Exception: `handler` in `usePendingRequestSubmitShortcut.js` has no `preventDefault` (its callbacks do it); for it, assert the gate comes before the `onShortcut(` call. The extraction of a function ends at the next top-level `function` or at `onMounted(`.
  - `isShortcutEnabled(` appears in each of: `App.vue`, `MessageInput.vue`, `usePendingRequestSubmitShortcut.js`, `claude_code/PendingRequestBody.vue`, `codex/PendingRequestBody.vue`, `SessionItemsList.vue`, `SessionSearchBar.vue`, `useTerminal.js`.
- [ ] **Step 2: Run** `cd frontend && node --test src/utils/shortcutDrift.test.js` — expect PASS. If one fails, a gate is missing: fix the detector, not the test.

---

### Task 12: Rule in project instructions, final run, manual checklist

**Files:**
- Modify: `CLAUDE.md` and `AGENTS.md` (identical files; make the same edit in both), section "Frontend traps".

- [ ] **Step 1:** Add one bullet to "Frontend traps" in both files: **Keyboard shortcuts:** declare every new shortcut in `frontend/src/utils/shortcutRegistry.js` and gate its detector with `isShortcutEnabled(SHORTCUT.X)` (`utils/shortcutGate.js`). Gate at the key detector, never at an internal `twicc:*` event listener.
- [ ] **Step 2: Run** `cd frontend && npm test && npm run lint:i18n && npm run i18n:android:check` — expect all PASS. Also `cd /home/twidi/dev/twicc-poc && uvx ruff check .` is not needed (no Python change).
- [ ] **Step 3: Manual checklist** for the owner (frontend HMR; no server restart). In Settings → Keyboard shortcuts, uncheck one row at a time and confirm:
  - `⌘/Ctrl+K`: palette does not open; the browser keeps the key. The command palette entry for the same action still works.
  - `Alt+Shift+1`: tab does not change; the palette tab commands still work.
  - `Ctrl+\`` unchecked, `Ctrl+Shift+\`` checked: only the displayed-sessions switcher opens; `Shift` does not flip it to the recent list.
  - Triple `Esc` unchecked, `Shift`+triple `Esc` checked: plain triple `Esc` does nothing; `Shift` triple `Esc` still hard-kills.
  - `Alt+Shift+PageUp` unchecked: nothing happens, and the composer history does **not** open. `Alt+PageUp` alone still opens it.
  - `@` unchecked: typing `@` inserts text, no picker; the `@` snippet button still opens it.
  - `/` unchecked: the command picker no longer opens at the start of the input; the placeholder no longer lists `/`.
  - `⌘/Ctrl+↵` (send) unchecked: the message is not sent; the placeholder drops the send hint; the Send button still works.
  - Pending request `⌘/Ctrl+↵` unchecked: a Claude approval and a Codex approval both ignore the key.
  - Terminal `Ctrl+C` unchecked: `Ctrl+C` with a selection reaches the PTY; `Ctrl+Shift+C` still copies. The `Ctrl+D` row has no checkbox.
  - Reload the page: the unchecked rows stay unchecked. Open another browser profile: all rows are checked.
