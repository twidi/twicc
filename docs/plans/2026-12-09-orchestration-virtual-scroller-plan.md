# Orchestration tab virtual scrolling — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Render both Orchestration trees (sessions, subagents) as flat row lists in the existing `VirtualScroller`, so only the visible cards mount.

**Architecture:** A pure helper turns each view's shown tree (after "Show inactive" pruning and the panel-level collapse state) into flat rows with connector information, like the sidebar tree (`frontend/src/utils/sessionTree.js` `flattenTree` / `treeGuides`). Each card renders one row and draws its own connector segments. Each view gets its own `VirtualScroller`; the scroller learns an opt-in "keep the anchor when the items change" behaviour. The header moves to its own component so the narrow layout can render it as the first row of the shown list.

**Tech Stack:** Vue 3 `<script setup>`, Web Awesome 3, `node:test` component tests with the `tests/helpers/scrollerComponentHarness.js` renderer.

**Spec:** `docs/plans/2026-12-09-orchestration-virtual-scroller-design.md` (read it first; section numbers below refer to it).

## Global Constraints

- Work in the current checkout (`/home/twidi/dev/twicc-poc`, branch `main`). No branch, no worktree.
- **No commits.** The owner commits on request. Each task ends with its tests green; at the end, list the changed files.
- All code, comments and names in English. No new user-visible text is expected; if one appears, it goes through i18n (`frontend/src/i18n/locales/`).
- Efficiency rules of `CLAUDE.md`: cost follows what changed; unchanged rows keep their object identity; hidden views do no work (spec §5.1).
- Firefox is the owner's browser: no CSS scroll-driven animations, no Chrome-only API.
- The `VirtualScroller` change is opt-in: its other users (chat, session list, timeline, tables, artifacts, share pages) must behave exactly as before.
- Run frontend tests from `frontend/`: one file with `node --test <path>`, everything with `npm test`.
- Do not run `npm install` / `npm ci`. Do not restart dev servers (Vite HMR picks up the changes).

## Review Focus

1. A subagent appears under an earlier launcher while the user is scrolled mid-list: the visible cards must not move (Task 3 tests, Task 4 wiring test).
2. The user collapses a node while scrolled inside its subtree: the collapsed node keeps its place on screen (Task 3 "anchor row removed" test).
3. A card mounts while its view is suspended (activation lag after the tab click): it shows current data and does not throw (Task 2 tests, Task 4 card test).
4. A refresh fails while the list is at its top: the error banner shows, the list stays at its top (Task 3 "at top" test, Task 4 banner-row test).
5. The pane is narrower than 480 px: the header scrolls with the list and the list still mounts only its visible rows (Task 5 tests).

---

### Task 1: Flat tree rows

**Files:**
- Create: `frontend/src/utils/orchestrationRows.js`
- Test: `frontend/src/utils/orchestrationRows.test.js`

**Interfaces:**
- Produces:
  - `TreeRow`: `{ key: string, type: 'node', id: string, node: object, depth: number, isFirst: boolean, isLast: boolean, through: boolean[], hasChildren: boolean, expanded: boolean }`. `key` is `` `node:${id}` ``. `node` is the tree node as given (its `children` stay, the cards read them for `descendantCount` and costs). `through` has the semantics of `sessionTree.flattenTree`: length `max(depth - 1, 0)`, entry `i` true when the ancestor at depth `i + 1` is not the last child. `isFirst` is true for the first row of the list only.
  - `buildTreeRows(roots: object[], { isCollapsed: (id) => boolean, previous?: TreeRow[] | null }) => TreeRow[]` — depth-first, children listed only under expanded nodes; every root has depth 0 and `isLast: true`. A row equal to the previous row with the same key (same `node` object, same scalar fields, same `through` values) is the previous object. When every row is reused and the length is the same, returns `previous` itself.
  - `rowGuides(row: TreeRow) => null | { columns: number[], ownColumn: number, ownEnds: boolean }` — `null` at depth 0; `columns` = indices where `through` is true; `ownColumn = depth - 1`; `ownEnds = isLast`. No maximum depth (unlike the sidebar).

- [ ] **Step 1: Write the failing tests**

```js
import test from 'node:test'
import assert from 'node:assert/strict'
import { buildTreeRows, rowGuides } from './orchestrationRows.js'

const n = (id, ...children) => ({ id, children })
const open = () => false
// root ─ a ─ a1
//      │    └ a2
//      └ b
const tree = n('root', n('a', n('a1'), n('a2')), n('b'))

test('rows follow depth-first order with depth, last-child and through flags', () => {
    const rows = buildTreeRows([tree], { isCollapsed: open })
    assert.deepEqual(rows.map(r => [r.id, r.depth, r.isLast, r.through, r.hasChildren, r.expanded, r.isFirst]), [
        ['root', 0, true, [], true, true, true],
        ['a', 1, false, [], true, true, false],
        ['a1', 2, false, [true], false, true, false],
        ['a2', 2, true, [true], false, true, false],
        ['b', 1, true, [], false, true, false],
    ])
    assert.equal(rows[1].node, tree.children[0])
    assert.equal(rows[1].key, 'node:a')
})

test('a forest: every root is depth 0 and last, without guides', () => {
    const rows = buildTreeRows([n('x'), n('y', n('y1'))], { isCollapsed: open })
    assert.deepEqual(rows.map(r => [r.id, r.depth, r.isLast]), [['x', 0, true], ['y', 0, true], ['y1', 1, true]])
    assert.equal(rowGuides(rows[0]), null)
    assert.deepEqual(rowGuides(rows[2]), { columns: [], ownColumn: 0, ownEnds: true })
})

test('a collapsed node lists no descendant and says so', () => {
    const rows = buildTreeRows([tree], { isCollapsed: id => id === 'a' })
    assert.deepEqual(rows.map(r => r.id), ['root', 'a', 'b'])
    assert.equal(rows[1].expanded, false)
})

test('guides: continuing ancestor columns, own column, own line ending at the last child', () => {
    const rows = buildTreeRows([tree], { isCollapsed: open })
    assert.deepEqual(rowGuides(rows[2]), { columns: [0], ownColumn: 1, ownEnds: false })
    assert.deepEqual(rowGuides(rows[3]), { columns: [0], ownColumn: 1, ownEnds: true })
})

test('unchanged rows keep their objects; an unchanged list is the previous array', () => {
    const first = buildTreeRows([tree], { isCollapsed: open })
    assert.equal(buildTreeRows([tree], { isCollapsed: open, previous: first }), first)
    const collapsed = buildTreeRows([tree], { isCollapsed: id => id === 'a', previous: first })
    assert.equal(collapsed[0], first[0])
    assert.notEqual(collapsed[1], first[1])
    assert.equal(collapsed[2], first[4])
})
```

- [ ] **Step 2: Run the tests, expect failure**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/orchestrationRows.test.js`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement `buildTreeRows` and `rowGuides` in `frontend/src/utils/orchestrationRows.js`**

Mirror the recursion of `sessionTree.flattenTree` (pass the `notLast` array down, extended only from depth 1). Reuse previous rows through a `Map` by key. Add a file header comment that points to the spec.

- [ ] **Step 4: Run the tests, expect success**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/utils/orchestrationRows.test.js`
Expected: PASS.

---

### Task 2: Cards can mount while suspended

**Files:**
- Modify: `frontend/src/components/orchestration/useVisibleComputed.js`
- Test: `frontend/src/components/orchestration/useVisibleComputed.test.js` (new)

**Interfaces:**
- Produces: `useVisibleComputed(active: Ref<boolean>, options?: { seedWhenHidden?: boolean })`. Default behaviour unchanged. With `seedWhenHidden: true`, a computed that has no previous value runs its getter once even while `active` is false (spec §5.6); after that it behaves as today (keeps its value while hidden, drops live dependencies, recomputes on re-activation).

- [ ] **Step 1: Write the failing tests**

```js
import test from 'node:test'
import assert from 'node:assert/strict'
import { ref, nextTick } from 'vue'
import { useVisibleComputed } from './useVisibleComputed.js'

test('default: hidden on first read returns the initial value without reading the source', () => {
    let reads = 0
    const source = ref(1)
    const value = useVisibleComputed(ref(false))(() => { reads++; return source.value }, 'initial')
    assert.equal(value.value, 'initial')
    assert.equal(reads, 0)
})

test('seedWhenHidden: hidden on first read computes once, then freezes until active', async () => {
    let reads = 0
    const active = ref(false)
    const source = ref(1)
    const value = useVisibleComputed(active, { seedWhenHidden: true })(() => { reads++; return source.value })
    assert.equal(value.value, 1)
    source.value = 2
    await nextTick()
    assert.equal(value.value, 1)
    source.value = 3
    await nextTick()
    assert.equal(value.value, 1)
    const frozenReads = reads
    active.value = true
    assert.equal(value.value, 3)
    assert.equal(reads, frozenReads + 1)
})
```

- [ ] **Step 2: Run, expect the second test to fail**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/components/orchestration/useVisibleComputed.test.js`
Expected: first PASS, second FAIL (`undefined !== 1`).

- [ ] **Step 3: Add the `seedWhenHidden` option**

In the hidden branch, with `seedWhenHidden`, run the getter once if this computed has never run its getter (track it with a closure flag per computed, not with `previous === undefined`: a getter may legitimately return `undefined`, and it must not seed again on every hidden read). Update the file comment.

- [ ] **Step 4: Run, expect success**

Same command. Expected: PASS.

---

### Task 3: The scroller keeps its anchor when its items change (opt-in)

**Files:**
- Modify: `frontend/src/composables/useVirtualScroll.js`
- Modify: `frontend/src/components/virtual-scroller/VirtualScroller.vue` (prop, passed to the composable at line ~403)
- Test: `frontend/src/composables/useVirtualScrollItemsAnchor.test.js` (new; copy the minimal fake container and the `setup` / `placeAt` / `grow` helpers from `useVirtualScroll.test.js`, adding the option to `setup`)

**Interfaces:**
- Produces:
  - `useVirtualScroll({ ..., keepAnchorOnItemsChange?: boolean })`, default `false`.
  - `VirtualScroller` prop `keepAnchorOnItemsChange: { type: Boolean, default: false }`, captured at mount like the other options.
  - Behaviour when on (spec §5.7): when the **key order** of the items changes while the scroller is not suspended, and the scroll position at that moment was above 0.5 px, the first row visible before the change keeps its on-screen offset once the positions are recomputed. If its key is gone, the nearest earlier row of the old order that still exists keeps its offset; if no earlier row survives, nothing is written. At scroll position ≤ 0.5 px nothing is written (the list stays at its top). A replacement that keeps the same keys (a row object updated in place) triggers nothing. Height-change corrections (`batchUpdateItemHeights`) and the suspend / resume anchor restore are untouched.

- [ ] **Step 1: Write the failing tests** (rows of 36 px, `count = 40`, viewport 400)

```js
test('rows inserted above the viewport keep the first visible row in place', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    items.value = [{ id: 'n0' }, { id: 'n1' }, ...items.value]
    await nextTick()
    assert.equal(container.scrollTop, 360 + 72)
})

test('rows removed above the viewport keep the first visible row in place', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    items.value = items.value.slice(2)
    await nextTick()
    assert.equal(container.scrollTop, 360 - 72)
})

test('a removed anchor row hands over to the nearest earlier surviving row', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 370) // row s10 at the top, 10 px scrolled into it; s9 sits at -46 px
    items.value = items.value.filter(item => !['s2', 's3', 's10'].includes(item.id))
    await nextTick()
    assert.equal(container.scrollTop, 324 - 72 + 46)
})

test('at the top, new rows before the first one show: the list stays at its top', async () => {
    const { container, items } = setup({ keepAnchorOnItemsChange: true })
    items.value = [{ id: 'n0' }, ...items.value]
    await nextTick()
    assert.equal(container.scrollTop, 0)
    assert.deepEqual(container.writes, [])
})

test('a replacement with the same keys leaves no pending correction behind', async () => {
    const { vs, container, items } = setup({ keepAnchorOnItemsChange: true })
    placeAt(vs, container, 360)
    items.value = items.value.map(item => (item.id === 's20' ? { ...item } : item))
    await nextTick()
    placeAt(vs, container, 400)
    grow(vs, 0, 0, 46) // row s0 grows by 10 px above the viewport: only the height compensation applies
    await nextTick()
    assert.equal(container.scrollTop, 410)
})

test('off by default: an insert above the viewport writes nothing', async () => {
    const { vs, container, items } = setup()
    placeAt(vs, container, 360)
    items.value = [{ id: 'n0' }, ...items.value]
    await nextTick()
    assert.deepEqual(container.writes, [])
})
```

- [ ] **Step 2: Run, expect failure**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/composables/useVirtualScrollItemsAnchor.test.js`
Expected: the first three FAIL, the last three PASS.

- [ ] **Step 3: Implement in `useVirtualScroll.js`**

Only when the option is on:
- A `flush: 'sync'` watcher on `orderedKeys` (it keeps its array when the keys are equal, `useVirtualScroll.js:240-245`) records a pending change with the **DOM** scroll position (`containerRef.value.scrollTop`, not `scrollTop.value`, which lags one frame behind `handleScroll`). It records nothing while `suspended.value` is true or while a resume restore is still retrying (`savedAnchors` non-null), and entering a suspension clears any pending change, so the resume path (`performResume` / `restoreSavedAnchor`, whose retries stop on a newer `explicitScrollSeq`) never meets it.
- A watcher on `positions` with `flush: 'post'` (the DOM then already holds the new rows and spacers, so the browser does not clamp the write to the old `scrollHeight`; its callback receives the old array) consumes the pending change: anchor found in the old positions with `findIndexAtPosition`, its key (or the nearest earlier surviving key) resolved in the new positions, target written through the existing `setScrollTop` path. While `isProgrammaticScroll` is true (the edge buttons' `scrollToTop` / `scrollToBottom` smooth scroll; `batchUpdateItemHeights` uses the same guard, `useVirtualScroll.js:598`), it drops the pending change without writing.
Read the existing suspension and anchor code (`getScrollAnchor`, `scrollToAnchor`, `performResume`, `restoreSavedAnchor`) first, and keep their invariants.

- [ ] **Step 4: Run the new file and the existing scroller suites**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/composables/useVirtualScrollItemsAnchor.test.js src/composables/useVirtualScroll*.test.js src/components/virtual-scroller/*.test.js`
Expected: all PASS.

---

### Task 4: Both views render rows in a `VirtualScroller`

**Files:**
- Create: `frontend/src/components/orchestration/OrchestrationRowGuides.vue`
- Modify: `frontend/src/components/orchestration/OrchestrationNode.vue`, `frontend/src/components/orchestration/AgentTreeNode.vue`
- Modify: `frontend/src/components/orchestration/treeNode.css`
- Modify: `frontend/src/components/orchestration/OrchestrationPanel.vue`
- Test: `frontend/src/components/orchestration/OrchestrationPanel.render.test.js`

**Interfaces:**
- Consumes: `buildTreeRows`, `rowGuides`, `TreeRow` (Task 1); `useVisibleComputed(active, { seedWhenHidden: true })` (Task 2); `VirtualScroller` prop `keepAnchorOnItemsChange` (Task 3).
- Produces:
  - `OrchestrationRowGuides.vue`: props `{ row: TreeRow }`; its own scoped styles (the card's scoped `treeNode.css` does not reach inside it; the `--orch-*` variables inherit); renders nothing for depth 0; otherwise one full-height line per `columns` entry, the own line (stopping at the elbow when `ownEnds`), and the elbow. Column `c` sits at `c × (--orch-inset + --orch-elbow-w) + --orch-inset`; the card starts at `depth × (--orch-inset + --orch-elbow-w)`. Same variables, colours and widths as today's `.onode-kids` pseudo-elements.
  - `OrchestrationNode.vue` props: `node`, `currentSessionId`, `row: TreeRow` (required); emits `toggle` (no payload). `AgentTreeNode.vue` props: `node`, `sessionId`, `projectId`, `row: TreeRow` (required); emits `toggle`. Neither renders children any more; both read `row.expanded` for the toggle button and use `useVisibleComputed(active, { seedWhenHidden: true })`.
  - Panel list items: node rows from `buildTreeRows`, plus frozen constant rows of other types for the content around the cards (`{ key, type }` with `type` in `'state' | 'error' | 'parent' | 'note' | 'empty-line'`, and a `state` / `message` field where needed). Each view's items array is a view computed (`sessionComputed` / `agentComputed`): it stops updating while the view is hidden (spec §5.1).
  - Panel collapse state: `collapsed = { sessions: reactive(new Set()), agents: reactive(new Set()) }`, toggled by the cards' `toggle` event (spec §5.3).

- [ ] **Step 1: Adapt the fixture and write the failing tests**

In the fixture: compile `VirtualScroller` with `virtualScroller()` from the harness and pass it as the panel's dependency; add `OrchestrationRowGuides.vue`, `../../utils/orchestrationRows.js`; add an `agentCount` option that creates that many extra stopped subagents under `root`. Replace the assertions that look for `.onode-kids` with "the child card is not mounted" (`!f.instances.has(id) || f.instances.get(id).$.isUnmounted`).

```js
test('only the rows near the viewport mount, whatever the tree size', async t => {
    const f = fixture(t, { agents: true, agentCount: 60 }); await f.paint()
    const mounted = [...f.instances.values()].filter(i => !i.$.isUnmounted).length
    assert.ok(mounted > 0 && mounted < 20, `${mounted} cards mounted`)
})

test('the collapse state survives the pruning and the unmount of the collapsed card', async t => {
    const f = fixture(t, { agents: true }); await f.paint()
    f.toggle('branch'); await flush()
    f.setShowInactive(false); await flush()
    f.setShowInactive(true); await flush()
    assert.ok(!f.instances.has('finished') || f.instances.get('finished').$.isUnmounted)
    const toggle = descendants(f.instances.get('branch').$el, n => n.props.class === 'ocard-toggle')[0]
    assert.equal(toggle.props['aria-expanded'], false)
})

test('a card mounted while its view is suspended shows current data', async t => {
    // Mount one AgentTreeNode directly, with AGENT_TREE_CONTEXT.active = ref(false).
    const f = fixture(t, { agents: true, active: false }); await flush()
    const card = f.mountAgentCard('live', { active: false })
    assert.ok(card.text.includes('live'))
})

test('the error banner is a row above the tree and the list asks to keep its anchor', async t => {
    const f = fixture(t); await f.paint()
    t.mock.method(globalThis, 'fetch', async () => ({ ok: false, status: 500 }))
    await f.refresh()
    assert.ok(text(f.root).includes('Failed'))
    const scrollers = descendants(f.root, n => n.props.class?.includes?.('virtual-scroller'))
    assert.ok(scrollers.length >= 1)
    assert.equal(f.scrollerProps('sessions').keepAnchorOnItemsChange, true)
})
```

Rewrite the existing test "switching to sessions suspends the mounted subagent view and retains scroll": `.orch-content` no longer exists. It asserts that each view has its own scroller container (`.orch-list[data-view]`) and that a `scrollTop` set on one does not change the other; the fake renderer never hides an element, so the real hide / restore check is manual (Task 6, Step 3). Keep its other assertions (suspended updates, collapse state).

`f.setShowInactive(value)` drives the `wa-switch` `onChange`; `f.mountAgentCard(id, { active })` mounts the compiled `AgentNode` with the fixture's store and a provided context; `f.scrollerProps(view)` returns the props the panel gives to that view's `VirtualScroller` (read them from the scroller instance). The error message comes from `session.orchestration.loadError` (use its English text in the assertion).

- [ ] **Step 2: Run, expect failure**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/components/orchestration/OrchestrationPanel.render.test.js`
Expected: the new tests FAIL; some existing ones may fail until Step 3 is done.

- [ ] **Step 3: Cards — one row each**

In both card components: remove the `.onode-kids` block and the local `expanded` ref; add the `row` prop, the `toggle` emit, `<OrchestrationRowGuides :row="row" />` placed **after** `.ocard` (the fixture helpers read the card as the row's first child), and `style="--orow-depth: …"` on `.onode`. Switch to `{ seedWhenHidden: true }`. Update the header comments ("rendered recursively" is no longer true).

- [ ] **Step 4: `treeNode.css`**

Replace the `.onode-kids` rules with the row layout: left padding from `--orow-depth`; every node row except the list's first (`row.isFirst`) gets today's top gap (`2 × --orch-pad`), and the guides span that gap so a child's line still touches the card above. Remove `content-visibility` and `contain-intrinsic-size` from `.ocard` and their comment (spec §5.8).

- [ ] **Step 5: Panel — rows in one scroller per view**

- Each `.orch-view` holds one `VirtualScroller` with `class="orch-list"`, `:data-view="'sessions' | 'agents'"`, `:items`, `:item-key="item => item.key"`, `:min-item-height="120"`, `:follow-bottom="false"`, `prevent-auto-scroll-to-bottom`, `keep-anchor-on-items-change`; the default slot renders by `item.type` (the node row renders the card with `@toggle`); the views keep `v-show` and the lazy first mount (`mountedViews`).
- The scroller replaces `.orch-content` as the scroll container. `.orch-view` becomes `flex: 1; min-height: 0` so it bounds the scroller (`height: 100%`); otherwise the scroller grows to its content and mounts every row, which no Node test can see; keep the content's horizontal padding on the scroller; put vertical spacing inside the first and last rows, not on the scroller (rows are laid out from 0).
- "Scroll to bottom" button: in the scroller's `before` slot, absolutely positioned at the top right (takes no layout room, scrolls with the list). "Scroll to top": in the `after` slot, right-aligned. `hasOverflow` reads the shown view's scroller (`scrollableHeight > viewportHeight + 1`); the buttons call its `scrollToBottom` / `scrollToTop` with `{ behavior: 'smooth' }`.
- Remove `scrollMemory` and its two watchers: the scroller already saves its anchor when its view is hidden and restores it when shown (auto-suspend in `useVirtualScroll.updateViewportHeight`). Remove `contentEl`, `sessionsTreeEl`, `agentsTreeEl` and the overflow watchers that become dead.
- Update the panel's top comment and the "Lazy mounting" comment.

- [ ] **Step 6: Run the orchestration and scroller tests**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/components/orchestration/*.test.js src/utils/orchestrationRows.test.js src/components/virtual-scroller/*.test.js src/styles/*.test.js`
Expected: all PASS (`src/styles/glow.test.js` reads `treeNode.css`; keep the selectors it checks).

---

### Task 5: Header component and the narrow layout

**Files:**
- Create: `frontend/src/components/orchestration/OrchestrationHeader.vue`
- Modify: `frontend/src/components/orchestration/OrchestrationPanel.vue`
- Test: `frontend/src/components/orchestration/OrchestrationPanel.render.test.js`

**Interfaces:**
- Consumes: Task 4's panel items.
- Produces:
  - `OrchestrationHeader.vue`: props `{ canSwitchView: boolean, view: 'sessions' | 'agents', orchestrationActivity: object | null, showInactive: boolean, refreshing: boolean, summary: object | null, showCosts: boolean }`; emits `update:view`, `update:showInactive`, `refresh`. It holds today's `.orch-header` markup (segmented control, mode tag, "Show inactive" switch, Refresh button, `OrchestrationSummary`) and its CSS.
  - Panel `narrow` flag: true when the panel's width is ≤ 480 px, from `useResizeObserver` on the panel root (the element with `container: orch / inline-size`).
  - A `{ key: 'header', type: 'header' }` constant row, first in both views' items when `narrow` is true.

- [ ] **Step 1: Write the failing tests**

In the fixture, replace the `@vueuse/core` stub by one that records the `useResizeObserver` callbacks, and add `f.resize(width)` that calls them with `[{ contentRect: { width } }]`. Compile `OrchestrationHeader.vue` in the fixture only in Step 3, once the file exists.

```js
test('narrow: the header is the first row of the shown list and not above it', async t => {
    const f = fixture(t, { agents: true, agentCount: 60 }); await f.paint()
    f.resize(400); await flush()
    assert.equal(f.listItems('agents')[0].type, 'header')
    assert.equal(f.headersOutsideLists().length, 0)
    const mounted = [...f.instances.values()].filter(i => !i.$.isUnmounted).length
    assert.ok(mounted < 20)
})

test('narrow: the header stays while the shown view is not mounted yet', async t => {
    const f = fixture(t, { agents: true, both: true }); await f.paint()
    f.resize(400); await flush()
    const group = descendants(f.root, n => n.type === 'wa-radio-group')[0]
    group.value = 'agents'; group.props.onChange({ target: group, currentTarget: group })
    await flush() // before the paint: the agents list is not mounted yet
    // The sessions list keeps its (hidden, v-show) header row; the shown view needs its own header above the placeholder.
    assert.equal(f.headersOutsideLists().length, 1)
})

test('wide: one header above the lists, no header row', async t => {
    const f = fixture(t, { agents: true }); await f.paint()
    f.resize(800); await flush()
    assert.notEqual(f.listItems('agents')[0].type, 'header')
    assert.equal(f.headersOutsideLists().length, 1)
})
```

`f.listItems(view)` returns the `items` prop of that view's scroller; `f.headersOutsideLists()` returns the `OrchestrationHeader` instances that are not inside a scroller.

- [ ] **Step 2: Run, expect failure**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/components/orchestration/OrchestrationPanel.render.test.js`
Expected: the three new tests FAIL.

- [ ] **Step 3: Extract `OrchestrationHeader.vue` and use it**

Wide: one header above the views (`v-if="!narrow"`). Narrow: the header row renders `OrchestrationHeader` inside the shown list; while the shown view's list is not mounted yet (`!mountedViews[view]`: first open, first switch to a view), the header renders above the placeholder, so the switch the user just clicked never disappears. `OrchestrationHeader` defines the view options itself and binds the switch as `:model-value="view"` / `@update:model-value="emit('update:view', $event)"`. Remove the `@container orch (max-width: 480px)` rules that made `.orch-frame` scroll; the frame never scrolls now. Keep `container: orch / inline-size` on the panel root: `treeNode.css` still uses that container query. Name the threshold `const NARROW_MAX_WIDTH = 480`.

In narrow mode the "scroll to bottom" button must stay at the top of the list, under the header row, not over the header's Refresh button: offset its `top` by the header row's measured height (the scroller's `getItemHeight('header')`, 0 until measured).

`src/styles/glide.test.js` ("the two segmented controls use SegmentedControl", lines ~345-347) matches the `SegmentedControl` markup and import in `OrchestrationPanel.vue`: point it at `OrchestrationHeader.vue`, with the header's binding above.

`OrchestrationNode.detachedTag.test.js` ("on a narrow pane the tags move to their own line, with the panel breakpoint") asserts the panel contains `@container orch (max-width: 480px)`: change that assertion to `panel.includes('NARROW_MAX_WIDTH = 480')`, and keep its check of the `treeNode.css` block.

- [ ] **Step 4: Run, expect success**

Run: `cd /home/twidi/dev/twicc-poc/frontend && node --test src/components/orchestration/*.test.js src/styles/glide.test.js`
Expected: PASS (the updated `OrchestrationNode.detachedTag.test.js` and `glide.test.js` included).

---

### Task 6: Full suite, measurement and manual checks

**Files:**
- Modify: `docs/plans/2026-12-09-orchestration-virtual-scroller-design.md` (status line: implemented, with the measured numbers)

- [ ] **Step 1: Full frontend suite**

Run: `cd /home/twidi/dev/twicc-poc/frontend && timeout -k 5 600 npm test`
Expected: 0 failures.

- [ ] **Step 2: Measure on the reference session (Chrome MCP, main instance)**

Open `http://localhost:5173/project/-home-twidi-dev-sparkup-session-summary-poc/session/c04e0d41-5583-471d-b27c-1ad8a3a29dec` (801 subagents). Install a `long-animation-frame` `PerformanceObserver` and a click-time frame logger, as in the `beaf2ca6c` investigation (no `MutationObserver` that reads layout: it distorts the numbers). Click Chat, wait, click Orchestration, three times; also measure the first switch to each view. Record: time from click to the first frame, the longest task caused by the panel, the number of `.ocard` in the DOM.
Expected (spec §7): no panel long task above 200 ms; `.ocard` count bounded by the viewport (tens, not hundreds); tab paint close to ~270 ms.

- [ ] **Step 3: Time the row building (spec §7)**

In the same tab's console: import `/src/utils/orchestrationRows.js` (Vite serves it), take the session's agent tree from the data store (`document.querySelector('#app').__vue_app__.config.globalProperties.$pinia._s.get('data').getAgentTree(<session id>)`), and time `buildTreeRows([...], { isCollapsed: () => false })` over 20 runs with `performance.now()`: cold (no `previous`) and warm (with `previous`). Report both.

- [ ] **Step 4: Manual checks in the same tab**

Scroll the whole agents tree; collapse and expand a launcher while scrolled inside it; toggle "Show inactive"; switch views back and forth after scrolling each; narrow the pane below 480 px (dock layout) and scroll. Expected: no visible jump, each view keeps its scroll position, connectors look as before, the header scrolls away in the narrow layout.

- [ ] **Step 5: Update the spec status line and report**

Set the status to "implemented" with the measured numbers. Report to the owner: the numbers, the changed files, anything that deviated from the spec.
