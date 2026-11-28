# Statistics refresh traffic: push the changed costs, refresh only what is displayed

Date: 2026-11-28. Status: design.

## 1. Problem

After each cost publication, `notify_statistics_published`
(`src/twicc/providers/statistics_publication.py`) broadcasts to every client
`session_updated` for each root, `project_updated` for each project of the tree,
`workflow_changed`, `statistics_updated {root_ids, project_ids}` and
`activity_updated`. The frontend answers the last two with HTTP reads, in every
tab, whatever is displayed. On 2026-11-28, 00:00-19:02, these reads were about
94 % of all HTTP GETs (36,513 of 38,930):

| # | Trigger -> read | GETs | Useless share | CPU per call |
|---|---|---|---|---|
| 1 | `statistics_updated` -> subagent detail of every descendant of the root present in `store.sessions` (`refreshStatisticsSessions` -> `refreshSessionRecord`) | 22,877 | >= 90 %, proven: a batch changes at most 3 sessions, and in 2,766 batches no subagent at all | 2.1 ms |
| 2 | `statistics_updated` -> `/subagents/` of every root opened in the tab (`fetchSubagentsState`, gate `localState.agentLoaded`) | 4,879 | ~100 % outside the Orchestration agents view | 87-188 ms on the largest trees, about 461 s per day (upper bound) |
| 3 | `activity_updated` -> `/api/home/` (`loadHomeData`) | 4,234 | useless while no weekly-activity reader is displayed | 16 ms + 3 ms gzip |
| 4 | `activity_updated` -> `twicc:activity-updated` -> `/daily-activity/` of every mounted `ContributionGraphs`, hidden or not | 4,523 | useless while the panel or its Stats tab is hidden | 4 ms |

The measures and their evidence are in the analysis report (scratch
`ws_refresh_deep_analysis.md` of the session that wrote this design). The chat
event history (`timeline_changed`) stays as it is: it costs little, and a
session id in its frame contradicts the timeline display design §9.1.

## 2. Goals and non-goals

Goals:

- No HTTP read caused by a statistics broadcast for data that did not change or
  that no view displays.
- Costs reach the displayed views at least as fast as today. A small or short
  lag of a cost is acceptable (owner); a value must be corrected when its
  session's costs change again.

Non-goals:

- `timeline_changed` and the chat event history.
- The Orchestration sessions view: it takes its costs from `/topology/`, which
  this design does not touch.
- An exact ordering of costs across every source (a database revision). The
  owner accepts the rare lags of §4.6.
- A lighter `/api/home/` endpoint, weekly deltas in the payload, a `KeepAlive`
  `max` on project panels, skipping `activity_updated` when no daily or weekly
  value changed, the first-open gap between the initial home read
  (`App.vue`) and the first socket open.
- The cost of the `/subagents/` view itself (`spawn_display_names`): after this
  design it runs only on demand (activation, new agents, Refresh, reconnect).

## 3. Decisions (owner, 2026-11-28)

1. Cost rows travel in `statistics_updated` (option A), not as one
   `session_updated` per subagent (option B).
2. A hidden statistics view shows its old values for one round trip when it
   opens, then updates in place, with no spinner and no empty flash.
3. A hidden document (background browser tab, Android app in background) counts
   as "not displayed" for the statistics views only. When it comes back, a view
   reads again only if a statistics broadcast arrived while it was hidden and
   the view is displayed. The chat history keeps its own rules.
4. In the Orchestration agents view, costs move live from the payload. Turns,
   context and model of agents without a row in the store move on activation,
   on new agents and on the Refresh button.
5. Older costs are rejected by a frontend rule on HTTP responses only (§4.3),
   not by a database revision.

This design supersedes plan task 9 of the root-compute plan where it says to
call `fetchSubagentsState` and `refreshSessionRecord` on `statistics_updated`
(`docs/plans/2026-10-14-root-compute-and-unified-statistics-plan.md`, task 9).
Its rule "do not route subagents into the top-level session list" still holds.

## 4. Case 1: the changed costs in `statistics_updated`

### 4.1 Backend: the payload

- `notify_statistics_published(root_ids, project_ids, workflow_owner_ids,
  sessions=(), activity_project_ids=())` adds:
  - to `statistics_updated`: `sessions: [{"id", "self_cost", "subagents_cost",
    "total_cost"}]`;
  - to `activity_updated`: `project_ids` (§8).

  `root_ids` and `project_ids` of `statistics_updated` keep their meaning:
  additive keys only. The test stubs that replace the function
  (`tests/test_statistics_notifications.py` `notify(*args)`,
  `tests/test_compute_project_notifications.py` `statistics_notification(*args)`)
  accept the new keywords.
- The payload numbers follow the snapshot rule: 0 stays 0, null when the
  database holds NULL. The frontend applies the row rule of `serialize_session`
  (0 shown as null) when it writes a row (§4.2).
- A notification never misses a written row:
  - before `publish_tree_costs`, `StatisticsConsumer` adds the ids of
    `tree.session_costs` to a pending set (a batch can fail after a cost slice
    committed; its retry no longer sees those rows as changed);
  - between `publish_derived` and the notification, one read through the
    consumer's own reader (`self._read`, the statistics reader thread, never the
    event loop or asgiref's shared thread) takes the current three costs and
    `hidden` of the pending ids. The payload carries these values: never a
    value the database does not hold. Extra ids are harmless;
  - after `notify_statistics_published` returned, the consumer clears the set.
    A process restart drops it: every client then reconnects (§4.5).
- Hidden sessions are left out. Only roots can be hidden; the subagents of a
  hidden root are not hidden and stay in the payload, as the watcher frames
  already push them.
- A batch notified but not acknowledged is retried with no changed row: sending
  the same values twice, or none, is harmless.
- Size: a normal batch carries 1 to 3 rows (< 400 bytes). A repricing or a
  compute-version bump of a large tree can carry thousands of rows once (about
  2 MB for the whole database): still far below today's fan-out. The row dicts
  are built on the statistics reader thread, and `sessions` goes out in frames
  of at most 1,000 rows; every frame repeats the batch's `root_ids` and
  `project_ids`, and all of them precede `activity_updated`.

### 4.2 Frontend: apply the costs

- `useWebSocket.js` `statistics_updated` passes `msg.sessions` to a new store
  action `applyStatisticsCosts(rows)`. It:
  - records, for **every** payload id (holder or not), the values and the time
    it applied them: `statisticsCosts[id] = {at, self_cost, subagents_cost,
    total_cost}`, `at` from `performance.now()` (a clock that cannot jump). No
    view reads it: a non-reactive module-level `Map`, not Pinia state. One entry
    per session at most (about 18,000 in the real database): no expiry is
    needed;
  - patches the three cost fields of rows **already in the store**, with the
    row number rule (0 shown as null), without creating a row and without
    calling `updateSession` with a partial object (side effects, phantom row
    through `||= {}`);
  - patches the cost metrics of the matching `agentLinkIndex` entries, with the
    snapshot number rule (0 stays 0) (§5).
- `refreshStatisticsSessions` no longer reads anything for a statistics
  broadcast: no `refreshSessionRecord` fan-out, no `fetchSubagentsState`.

### 4.3 Frontend: an HTTP response older than the payload takes the payload's costs

An HTTP read whose request started before a payload was applied, and whose
response lands after it, can carry older costs (a `/subagents/` read takes
87-188 ms; every session read and every session PATCH returns the full row).
Rule, in one place:

- `updateSessionFromServer(row, { requestStartedAt })` is the one entry point:
  when `statisticsCosts[row.id].at` is later than `requestStartedAt`, the row's
  three cost values are replaced by the recorded values (row number rule) before
  the merge. Its other fields apply. This holds for a new holder and an existing
  one alike. `loadSubagentSession` (`SessionItemsList.vue`) calls it instead of
  `addSession` (the added `draft: false` is harmless for a subagent);
  `addSession` keeps serving WebSocket rows, with no rule.
- Every caller that applies an HTTP row passes the time its request started,
  taken just before the request, one per request: `refreshSessionRecord`,
  `loadSubagentSession`, the session list loads (`_fetchSessionsPage` returns
  the start time with its data; `_doLoadSessions` can send two requests per
  call), `loadStickySessions`, `loadSessionById` (it uses `fetch`),
  `renameSession`, `dismissSessionGoal`, `setSessionArchived`,
  `setSessionPinMode`, `setSessionTreeDetached`, and the mute PATCH. These are
  all the callers of `updateSessionFromServer` today.
- The mute PATCH: `utils/sessionMute.js` writes its response straight into
  `sessions[id]` and has no store import on purpose. It gains a parameter
  `applyRow(row, requestStartedAt)`, called only under its existing
  `requestId === state.latestRequestId` guard, with the start time taken inside
  `persist()` just before `apiFetch` (requests are queued). The store action
  `setSessionMuteOnUserTurn` passes
  `(row, at) => this.updateSessionFromServer(row, { requestStartedAt: at })`.
- WebSocket frames always apply. Most are built from a fresh read and sent at
  once (the watcher, the agent manager, `broadcast_session_updated`); the
  update services and the session PATCH view broadcast the row loaded at
  request start (§4.6).

### 4.4 The snapshot follows the same rule and also feeds the rows

- `applyAgentSnapshot` maps the snapshot's `self_cost` and `subagents_cost` into
  `metrics.selfCost` and `metrics.subagentsCost`, next to `totalCost` (snapshot
  number rule). It stays a pure index function (the share bundle uses it; share
  payloads carry no metrics).
- `fetchSubagentsState` records its request start. Before `applyAgentSnapshot`,
  for each agent whose `statisticsCosts[id].at` is later than that start, it
  replaces the agent's three cost values in the response by the recorded values
  (never deletes the keys: the turns and context of the same entry must still
  apply).
- On the `applied` outcome only (a discarded response patches nothing), it then
  patches the three costs of the existing rows of every agent of the response
  (the agents the snapshot skipped for a live stamp included), with the row
  number rule, as a direct patch like `applyStatisticsCosts`.
- The `/subagents/` snapshot metrics (`session_queries.py`, owner payload only)
  gain `self_cost` and `subagents_cost` next to `total_cost`, with the snapshot
  number rule.

### 4.5 What the fan-out repaired by accident

1. **Subagent rows that `broadcast_session_updated` skips.** It pushes only
   `type == SESSION` rows with a user message. Its callers include the compute
   completion (`db_writer.py`), Codex flagged and availability changes
   (`codex/helpers.py`, `codex/source_binding.py`), plan snapshots
   (`codex/plan_snapshots.py`) and title automation. When one of them targets a
   subagent, the row stays stale; for the compute completion, an open subagent
   tab stays in "being prepared" until a reload or a new slice of that subagent.
   Fix, in `broadcast_session_updated` itself: a skipped subagent joins a
   coalesced light frame `subagents_changed {session_ids}`, whatever its
   user-message count (the watcher rule). One frame per 0.5 s at most, so a
   compute-version bump that completes hundreds of subagents at once stays a few
   frames. The coalescer follows `timeline_signal.py`: started and stopped with
   an explicit loop next to `start_timeline_signal` in `cli/run.py`, a no-op
   without one, a closed loop caught. The frontend:
   - for each id with a row in the store: `refreshSessionRecord(id)`, coalesced
     per id and at most 4 in flight (one GET, the full row through
     `updateSessionFromServer`, so the `updateSession` side effects run, the
     tool-state re-pull on the `compute_version_up_to_date` edge included);
   - records the ids for 60 s: a row that enters the store in that time (an
     in-flight subagent read built before the change) is read once more.

   The light frame adds no row and wakes neither the share consumer nor the TTS
   reader (they react to `session_updated`).
2. **Reconnect.** The reconnect sweep (`reconcileSweep.js`) re-reads only the
   rows with loaded items, and `refreshAllLoadedToolStates` re-reads the
   snapshot of the roots with loaded items. Rows without loaded items (the
   watcher pushes every subagent row) can miss every field during the outage.
   On a real reconnect (`onReconnected` with `isReconnection`), after the sweep:
   - `refreshSessionRecord` once for each subagent row without loaded items
     whose root (`parent_session_id`) is in `localState.agentLoaded` (coalesced,
     at most 4 in flight; about 70 GETs today, about 7 reconnects a day);
   - the other subagent rows without loaded items are marked stale. A marked row
     is read once when its root enters `agentLoaded` or its subagent tab opens,
     then the mark clears.

   A `resync_required` frame that keeps the page open (its "ask" state, which
   runs no reconciliation today) runs the same steps: the sweep,
   `refreshAllLoadedToolStates`, the two steps above, and the stale flags of §7
   and §8.
3. **Project rows.** `_fetchHomeData` replaced every `store.projects[id]` at
   every batch, in every tab. Projects keep their own `project_updated` frames
   and the reconnect reloads them; a project row is no longer re-read by
   statistics while no weekly reader is displayed. Accepted.

### 4.6 Accepted lags

- A `session_updated` from an update service (archive, pin, mute,
  tree-detach: `core/services/session_update.py`) or from the session PATCH
  view (`views.py`) carries the row loaded at request start. If a publication
  lands in between, other clients show the older costs until the next
  publication of that session (the caller's own tab is corrected by its HTTP
  response).
- The rule can briefly write the recorded values over a newer read (a request
  started before payload P1 whose server read came after a newer write V2), and
  the snapshot row patch can write over a row a watcher frame already set; the
  payload of that newer write corrects it when it lands.

- A watcher or agent-manager `session_updated` built before a publication and
  delivered after its `statistics_updated` writes the older costs until the next
  publication of that session. Not observed: the watcher re-reads the row under
  its slice lease and sends the frame at once.
- After an outage, a root row without loaded items that the reconnect does not
  re-read (its project's session list is reloaded only when the project changed
  or is current) keeps its costs until the next batch of that root.
- A watcher `session_updated` built before a compute apply and delivered after
  the `subagents_changed` read can set `compute_version_up_to_date` back to
  false; a finished subagent's tab would then stay "being prepared" until a
  reload. Very unlikely (frame order, 0.5 s coalescing).

## 5. Case 2: the agents view takes its costs from the payload

- `applyStatisticsCosts` patches `metrics.selfCost`, `metrics.subagentsCost` and
  `metrics.totalCost` of the agents listed in the payload (snapshot agent ids
  are Session ids). An entry without metrics yet (a live link before its first
  snapshot) gets them. The patch writes no `agentRevisions` stamp (a live stamp
  would make the next snapshot skip the agent's turns, context and model).
  Equal values keep the entry object; changed values replace it in both maps
  that hold it (`agentLinks[owner][tool]` and `agentLinkIndex[id]`), so
  `buildAgentTree` rebuilds that node and its ancestors' wrappers only.
- No statistics broadcast reads `/subagents/` any more. The view keeps its own
  reads: activation, new agents, Refresh. First load, tool-state refresh and
  reconnect keep theirs. The `OrchestrationPanel.vue` comment that says costs
  "only move with a read" is corrected.

### 5.1 Double-counted subtree costs (found by the analysis)

A launcher's `total_cost` already includes its whole subtree
(`statistics_prepare.py` accumulates descendants into each launcher; the
statistics spec: "a subagent includes its entire subtree"). The agents view
adds the children again, and shows the total as the agent's own cost. Real DB:
launcher `ac88d27be3313824c`, self 3.37, total 27.25, children 23.89; the view
shows 51.14 as subtree and 27.25 as own.

Fix (`agentTreeMetrics.js`, `AgentTreeNode.vue`, the toolbar total
`agentForestCost` of `OrchestrationPanel.vue`):

- own cost = `self_cost` (row, else snapshot `selfCost`);
- subtree cost = `total_cost` (row, else snapshot `totalCost`);
- the sum over children only when the agent has no total;
- the comments of `agentTreeMetrics.js` that state the opposite are corrected.

## 6. When a statistics view is "displayed"

The document visibility comes from one place: `useDocumentVisibility` of
`@vueuse/core`, called once (one listener, reactive). Not `utils/presence.js`
(on desktop it means recent input: a page watched without input would stop
updating) nor `isPageActive()` (it requires window focus: a visible second
screen would stop updating). The rule:

| Reader | Displayed while |
|---|---|
| weekly activity (one rule for the kind) | at least one reader is registered (`HomeView` is mounted; a `ProjectDetailPanel` is active and visible) and the document is visible |
| daily graph (one rule per `ContributionGraphs`) | its own panel is active and visible, its `activeTab` is `stats`, and the document is visible |

`ProjectView` hides the panel with `v-show` in artifacts mode while its
`:active` stays `!sessionId`. It passes a new prop `visible`
(`!isArtifactsMode`) to `ProjectDetailPanel`; `active` and the other users of
`isActive` (timeline, files, git and terminal tabs, the tab-route watcher and
the other readers of `isActive` in `ProjectDetailPanel.vue`) do not change.

Assumption to verify on a device: the Android WebView fires
`visibilitychange` when the app goes to the background. If it does not, the app
behaves as a visible page, as today: no regression.

## 7. Case 3: `/api/home/` only while a weekly reader is displayed

- On `activity_updated`: weekly kind displayed -> `loadHomeData()` (unchanged
  coalescer); otherwise the store sets `homeActivityStale`.
- When the weekly kind becomes displayed (a reader registers, or the document
  becomes visible) with `homeActivityStale` set: one `loadHomeData()`, then the
  flag clears.
- A real reconnect, or the resync "ask" state, sets the flag (an
  `activity_updated` may have been lost): displayed readers read at once, the
  others on show. Today nothing reads it after a reconnect.
- The initial load, the startup polling and the retry keep calling
  `loadHomeData` directly.

## 8. Case 4: `/daily-activity/` only while the Stats tab is displayed

- `ContributionGraphs` gains a prop `active` (default `true`).
  `ProjectDetailPanel` passes `isActive && visible && activeTab === 'stats'`.
- `activity_updated` gains `project_ids`: the non-null projects of the batch's
  daily keys (`days` in `run_batch`; the null key is the global row). The
  `twicc:activity-updated` window event carries them in its `detail`. The
  global graph is concerned when the batch has at least one daily key.
- Every read trigger of a graph follows one rule. Triggers: the
  `twicc:activity-updated` signal (when concerned), the startup polling
  (`useStartupPolling`), a change of `projectIds` (workspace membership), the
  first mount, a real reconnect or the resync "ask" state (the store emits one
  `twicc:statistics-stale` window event for both). Displayed:
  `refreshDailyActivity()` (unchanged coalescer). Hidden: set the graph's stale
  flag. A provider change (`selectedProvider`) is a user action on a displayed
  graph and reads as today. A `projectId` change cannot happen to a hidden
  graph: the panel is keyed by project.
- A project or workspace graph whose projects are not in `project_ids` ignores
  the signal.
- When the graph becomes displayed with the stale flag set: one refresh, then
  the flag clears. A first display after a hidden mount reads once (a first
  mount starts empty today too).
- Its listeners are removed on unmount.

## 9. Visible behaviour

| View | Today | After |
|---|---|---|
| Subagent tab header, agents view costs | Updated after a GET of every subagent | Updated by the frame itself, one round trip sooner |
| Agents view own and subtree cost | Own shows the subtree total; subtree counts nested agents twice | Own = own cost; subtree = total |
| Subagent row changed by a path that skips subagents (compute completion, title, Codex flags, plan snapshot) | Healed by the next fan-out | Re-read on the `subagents_changed` frame, only if the row is in the store |
| Agents view: turns, context, model of agents without a store row | Also moved at each batch | Move on activation, new agents, Refresh |
| Home, project header sparklines, Stats graphs | Re-read at each batch, even hidden | Displayed: same as today. Hidden: old values for one round trip on show (server 4-19 ms + network), then in-place update |
| Background tab or app | Kept reading | Reads nothing for statistics; reads once on return if a broadcast came |
| After a socket drop | Home and graphs not re-read until the next batch | Displayed ones re-read at once, others on show; subagent rows of opened roots re-read once, the others when their root opens |

## 10. Guarantees kept

From the statistics spec §5, §6 and §10 and plan task 9:

- One consumer; a partly published batch is retried safely, and its
  notification still lists every row it wrote, with the values the database
  holds (§4.1).
- Session and project updates, workflow notifications and the activity signal
  are still sent after each publication, before the queue acknowledgement;
  payloads are built off the event loop.
- The frontend refreshes the affected **displayed** statistics, including global
  activity. The changes: turns, context and model of storeless agents in an
  open agents view (decision 4), project rows no longer re-read by statistics
  (§4.5.3), and the lags of §4.6.
- Not only the startup polling: displayed readers refresh on the signal; hidden
  ones on show.
- External field names and meanings: additive keys only (`sessions` on
  `statistics_updated`, `project_ids` on `activity_updated`, snapshot
  `self_cost` and `subagents_cost`), plus the new `subagents_changed` frame.
  Existing numbers keep their rules (snapshot zero stays 0, row zero stays
  null).
- Exact replacements, not deltas.
- Subagents are not routed into the top-level session list to deliver costs.
- Mounted graphs refresh through `fetchDailyActivity`, remove their listener on
  unmount, and concurrent signals still coalesce with one trailing refresh.

## 11. Tests

Backend:

- `statistics_updated` carries the changed rows of a batch (roots and
  subagents) with the values read at notification time, without hidden
  sessions; `root_ids` and `project_ids` unchanged. Update
  `tests/test_statistics_notifications.py` (exact dict, one `session_updated`,
  the `notify(*args)` stub) and the `statistics_notification(*args)` stub of
  `tests/test_compute_project_notifications.py`.
- A failure after a cost slice committed and before the notification: the next
  successful attempt notifies those rows with their current values. A failure of
  the notification keeps the ids for the next attempt. A failure after the
  notification: the retry sends no row. Hidden rows are filtered from the whole
  pending set. The read runs on the statistics reader.
- `activity_updated.project_ids` holds the non-null projects of the batch's
  daily keys.
- The snapshot metrics carry `self_cost` and `subagents_cost` (0 stays 0).
- `broadcast_session_updated` on a subagent sends no `session_updated` and joins
  a `subagents_changed` frame, also with no user message; bursts coalesce; root
  sessions keep today's behaviour. The coalescer is a no-op without a loop and
  survives a closed loop (one `asyncio.run` per test).

Frontend (`npm test`, `node --test`):

- A statistics broadcast reads nothing: no subagent detail, no `/subagents/`.
  Rewrite `statisticsRefresh.test.js` (it codifies the fan-out).
- `applyStatisticsCosts` patches only rows in the store (row number rule),
  never creates one, patches `agentLinkIndex` metrics (creating missing
  metrics, no live stamp), keeps entry identity for equal values and replaces
  the entry in both maps for changed values.
- HTTP rule: a response whose request started before the payload takes the
  payload's recorded costs, for a new holder and an existing one, and its other
  fields apply; a later request applies its own costs; every caller of
  `updateSessionFromServer` passes a start time (test the mute PATCH through
  `applyRow` under its latest-request guard, updating `utils/sessionMute.test.js`,
  and one other PATCH such as archive); a payload for a session with no holder
  still protects the row created later; WebSocket frames always apply.
- Snapshot: an older snapshot keeps the recorded costs but applies its turns and
  context; `selfCost` and `subagentsCost` are mapped; on `applied` only, the
  existing rows' costs are patched; a discarded response patches nothing.
- `subagents_changed`: re-reads rows in the store only, at most 4 in flight,
  once per id (and their tool states on the compute edge); a row that enters the
  store within 60 s is read again; an open subagent tab leaves "being prepared".
- Reconnect and resync "ask" state: one re-read of each subagent row without
  loaded items of a root in `agentLoaded`; the other such rows are marked and
  read once when their root enters `agentLoaded` or their tab opens; home and
  graphs flagged; displayed ones read at once.
- Displayed rule: home reads only while a weekly reader is displayed; each graph
  reads only while it is displayed itself (a hidden graph does not read because
  another graph is displayed); hidden sets the flag; show reads once;
  `document.hidden` and artifacts mode count as hidden; startup polling and
  initial load of home untouched (`projectsListLoading.test.js`,
  `useListCascade.test.js`).
- Graphs: mounted hidden reads nothing; the startup polling and a `projectIds`
  change while hidden set the flag; activation reads once; a graph of an
  unlisted project ignores the signal; the global graph ignores a batch with no
  daily key; the coalescer and the unmount removal still hold. Add the new names
  to the injected list of `statisticsWiring.test.js` (it runs the
  `ContributionGraphs` script with fixed names, a `defineProps` stub, and
  evaluates the `loadHomeData` source).
- Agents view: own cost < subtree cost for a launcher with children; subtree =
  total, never plus the children; the toolbar total counts each agent once.
  Rewrite `agentTreeMetrics.test.js` (it codifies the sum of children).

## 12. Rollout and measure

- One backend restart, one page reload, and `cd frontend && npm run build`: the
  share-session bundle imports `agentLinkIndex.js` and is not HMR'd. No
  migration.
- Measure from `backend.log` access lines: GETs per route per hour before and
  after, for the same kind of use. Expected: subagent detail and `/subagents/`
  from statistics near 0; `/api/home/` and `/daily-activity/` only while those
  views are displayed.
