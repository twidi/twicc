# Orchestration tab: virtual scrolling for both trees

Date: 2026-12-09. Status: implemented (2026-12-09). Measured in Chrome, Vite dev, on the reference session (806
subagents): 8 to 17 cards in the DOM instead of 806; tab paint ~270 ms after the click on first open (re-open: frame
ends at 300–420 ms, mostly the route view transition, not the panel); panel task after the paint 94–190 ms on re-open
(was ~1 s), 107–252 ms on first open (one sample above the 200 ms target. In one 149 ms first-open sample, Vue
patches took 65 ms in total. Of these, the mount of 8 AgentTreeNode cards took 40 ms, with Vue perf-mode overhead.
The rest of the task was outside Vue patches: layout and computeds. The 252 ms sample was not attributed),
85–88 ms on a first view switch; row building 0.2 ms (cold) / 0.6 ms (with `previous`) for 806 rows, agent tree 4 ms.

## 1. Problem

The Orchestration tab (`frontend/src/components/orchestration/OrchestrationPanel.vue`) renders every card of its two trees:
the spawned sessions (`sessions` view) and the subagents (`agents` view). A real session with 801 subagents has about
18,500 elements in the panel.

Commit `beaf2ca6c` already moved this cost out of the click: the tab paints first (~270 ms after the click, measured in
Chrome, Vite dev), and off-screen cards skip layout (`content-visibility: auto` on `.ocard`). One cost is left: when the
panel activates after the paint, Vue re-patches **every** card. On that session this is a ~1 s main-thread block, at each
opening of the tab. It grows with the size of the tree. Live updates and the view switch have the same shape: their cost
follows the number of mounted cards.

## 2. Goal

Mount only the cards the user can see, in both views. The rendering cost of opening, re-opening, switching views and
live updates then depends on the viewport, not on the size of the tree.

## 3. Non-goals and anti-goals

- **No change to the look or the behaviour** of the trees. Cards, connectors, collapse buttons, time bars, summary
  tiles, "Show inactive", "Spawned by", the hidden-session note, refresh and polling stay as they are.
- **No batch / progressive rendering.** Virtual scrolling makes it useless: only the viewport and its buffer render.
- **No backend change.** The topology and subagent payloads stay the same.
- **No new scroller component.** The existing one is reused.
- Anti-goal: a list that jumps, flickers or loses its scroll position while data updates or cards change height.

## 4. Approaches

| Approach | Verdict |
|---|---|
| **A. Flat rows + the existing `VirtualScroller`** (`frontend/src/components/virtual-scroller/VirtualScroller.vue`) | **Chosen.** Only visible rows mount. The scroller already measures variable heights, keeps a load/unload buffer, survives hidden tab panels and exposes scroll-to-top/bottom. `TimelinePanel.vue` is a precedent for a top-anchored list with content before the rows. |
| B. Render cards progressively, in batches per frame | Rejected (owner decision). The total cost stays proportional to the tree, and the UI is busy for longer. |
| C. Keep `content-visibility: auto` only | Already shipped. It removes layout cost, not the Vue patch cost, which is what remains. |
| D. Virtualize the top-level nodes only, keep the recursive components | Rejected. One top-level node can hold the whole tree (all 800 subagents under one launcher). |

## 5. Design

### 5.1 One flat list of rows per view

Each view turns the tree it shows into a flat, ordered list of rows (depth-first order, as the cards appear today). The
input is the tree after the "Show inactive" pruning and after the collapse state (a collapsed node's descendants are not
rows). A row carries what one card needs to draw itself alone: the node, its depth, and the connector information that
the nesting gives today (whether each ancestor level still has a line running down, whether the node is the last child,
whether it has children).

The row list is derived data, computed for the whole tree. This part stays proportional to the tree size, like the
time-bar geometry and the summary already are. It is plain data work with no component or DOM; the builder measures it
on the reference session (section 7). Like the other view data, the row list stops updating while its view is hidden. Rows whose content did not change keep their identity, like the existing
`reuseUnchanged*` helpers do for nodes, so the scroller does not re-patch unchanged rows.

### 5.2 One card per row, no recursion

`OrchestrationNode` and `AgentTreeNode` stop rendering their children. Each renders one card for one row. The shared
`treeNode.css` keeps the look of both trees identical to today, connectors included: the connectors, today drawn by the
nesting (`.onode-kids`), are drawn per row from the row's connector information.

The first level keeps today's rules: the sessions view has one root (the current session) with connectors to its
children; the agents view is a forest whose top-level cards have no connector.

### 5.3 Collapse state lives in the panel

Today each card holds its own `expanded` flag. A card that scrolls out of view unmounts, so the flag moves up to the
panel: one set of collapsed node ids per view. Every node starts expanded, and the state lives as long as the panel is
mounted.

Intended change: today a node's flag dies with its card, so collapsing an ancestor or pruning the node ("Show inactive")
resets it to expanded. With the state in the panel, a node keeps its collapsed state through both.

### 5.4 One scroller per view

Each view renders its rows in its own `VirtualScroller`, anchored at the top (no stay-at-bottom behaviour). Both views
stay mounted once shown and are toggled with `v-show`, as today. The lazy first mount of a view and the deferred
activation of the panel (both from commit `beaf2ca6c` and earlier) stay.

The content around the rows keeps its place and behaviour: the "Spawned by" line, the hidden-session note, the error
banner, the empty-state lines and the loading placeholders. In the wide layout, the header (toolbar and summary tiles)
stays above the list. In the narrow layout (container below 480 px), the header scrolls away with the list, as today.
Constraint from the scroller: it is its own scroll container, and it lays its rows out from 0 without knowing the height
of anything placed before them in its container. So content inside the scroller before the rows is either one of the
rows (part of the list, measured like a row) or takes no layout room while a first row keeps its height (a dedicated room row if needed, present in every state,
loading, empty and error included: the pattern `TimelinePanel.vue` uses for its band). This applies to the "Spawned by" line, the note, the banner, and the header in the narrow layout.

The narrow layout must keep virtualization: the scroller of the shown view stays the scroll container of the list. Today's
mechanism (the whole frame scrolls) would give the scroller a viewport as tall as its content, so it would mount every
row. The header is shared by both views, while each view has its own scroller.

Within that constraint, where each piece sits is left to the builder.

### 5.5 Scrolling features keep working

- Each view remembers its own scroll position across view switches, as today.
- The scroll-to-top and scroll-to-bottom buttons appear only when the list overflows, and keep today's placement: the
  bottom button floats at the top of the list and scrolls with it; the top button follows the last row.

### 5.6 A mounted card always shows current data

A view is **suspended** when its presentation work is frozen (`useVisibleComputed.js`): it keeps what it shows and does
not follow data changes. This is the case when the tab is not shown, when the other view is selected, and during the
two-frame lag between the tab click and the panel's activation (commit `beaf2ca6c`). On re-activation, everything
recomputes once.

Today a card mounts only once its view is active. With the scroller, a row can mount while its view is still suspended
(for example during the activation lag after the tab click, when the scroller resumes and widens its range). Rule: a
card shows its current data whenever it is mounted, whatever the activation state. Suspension (`useVisibleComputed.js`)
still stops updates of cards already rendered while the view is hidden.

### 5.7 The scroll position stays stable when the row list changes

Rows appear and disappear above the viewport: a new subagent under an earlier launcher, a topology poll, a node pruned by
"Show inactive", a collapse. Rules, when the row list or the content before it changes:

- When the list is at its top, it stays at its top: new content before the first row shows (the error banner after a
  failed refresh, the hidden-session note, a new first row).
- Otherwise, the first visible row that still exists keeps its position on screen; if it is gone, the nearest surviving
  row before it keeps its position.

Today the browser's native scroll anchoring gives this behaviour (it does not anchor at scroll offset 0). The scroller turns native anchoring off and corrects its
position only on row height changes and on suspend / resume, not when the list itself changes. Extending it is in scope.
The change must not alter the behaviour of the scroller's other users (chat, timeline, lists).

### 5.8 `content-visibility` is removed from `.ocard`

With virtual scrolling it gives nothing, and it conflicts with the scroller's measurement: a buffered row outside the
viewport would report the 8 rem placeholder size instead of its real height, and the scroller would keep correcting its
offsets.

## 6. Accepted trade-off

Cards outside the rendered range are not in the DOM. The chat list has the same limitations:

- The browser's find-in-page (Ctrl+F) does not find them.
- Keyboard Tab navigation stops at the rendered range.
- A focused card that scrolls past the unload buffer loses the focus.
- An open tooltip or annotation popover closes when its card unmounts.
- Rows not measured yet use an estimated height: the scrollbar thumb can change size and position while the user
  scrolls over new rows, and a drag on the thumb lands on an estimated offset.

## 7. Success criteria

Measured on a session with about 800 subagents (the reference session of the investigation), in the same conditions as
the `beaf2ca6c` measurements:

- The number of mounted cards depends on the viewport and buffer, not on the tree size, in both views and in both the
  wide and the narrow layouts.
- No long task above 200 ms caused by the panel when the tab opens for the first time, re-opens (today ~1 s), or
  switches to a view for the first time. The duration of the data work of section 5.1 is reported.
- The tab still paints about as fast as after `beaf2ca6c` (~270 ms in Vite dev).
- Scrolling through the whole tree, collapsing / expanding a node, toggling "Show inactive", switching views and live
  updates (a subagent starts or stops, a cost changes) show no visible jump of the scroll position.
- Both views look the same as before, connectors included, in the wide and the narrow layouts.

## 8. Left to the builder

- The exact row shape and how the connector information is encoded.
- Where the content around the rows sits relative to the scroller, and how the narrow layout keeps the header scrolling
  with the list.
- The scroller settings (estimated row height, buffers).
- How scroll memory and the edge buttons use the scroller's API.
- The tests: behaviour tests for the row list (order, depth, connectors, pruning, collapse) and for the panel (only the
  rendered range is mounted, the collapse state survives a card's unmount, live updates reach mounted cards, a card
  mounted while its view is suspended shows current data, the visible rows keep their place when rows are added or
  removed above them).
