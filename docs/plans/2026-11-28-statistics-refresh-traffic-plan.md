# Statistics refresh traffic Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the HTTP reads that the statistics broadcasts trigger for unchanged or undisplayed data (94 % of the GETs), while costs reach the displayed views at least as fast as today.

**Architecture:** The backend puts the changed cost rows in `statistics_updated` (values read at notification time) and the batch's daily projects in `activity_updated`, and replaces the skipped-subagent gap of `broadcast_session_updated` by a coalesced `subagents_changed` light frame. The frontend applies the payload costs without reads, protects them against older HTTP responses with one rule in `updateSessionFromServer`, refreshes the weekly and daily statistics views only while they are displayed, and repairs what the old fan-out repaired by accident (compute completion, reconnect, resync "ask").

**Tech Stack:** Django 6 ASGI, Channels in-memory layer, SQLite; Vue 3 `<script setup>`, Pinia; backend tests `uv run pytest`, frontend tests `node --test`.

**Spec:** `docs/plans/2026-11-28-statistics-refresh-traffic-design.md` (read it first; section numbers below refer to it).

## Global Constraints

- Additive payload keys only: `sessions` on `statistics_updated`, `project_ids` on `activity_updated`, snapshot `self_cost` and `subagents_cost`; one new frame type `subagents_changed`. `root_ids` and `project_ids` of `statistics_updated` keep their meaning.
- No migration, no new database column.
- Number rules: payload and snapshot keep 0 as 0 and NULL as null; a row written in the store uses the `serialize_session` rule (`x ? x : null`: 0 shown as null).
- Every read of the database by the statistics consumer goes through `StatisticsConsumer._read` (the `statistics-reader` thread), never the event loop or asgiref's shared thread.
- `orjson`, never stdlib `json`; `NamedTuple` for immutable data (`CLAUDE.md`).
- Frontend: never import `router.js` statically from utils, composables or stores; break store cycles with a lazy `import()`. New pure modules may import `vue` but no store.
- Frontend timings use `performance.now()`.
- Keep `//` comments (never a `/**` block) inside and between `updateSession` and `updateSessionFromServer`: six tests cut from `        updateSession(` to the next `        /**` and need `updateSessionFromServer` inside that slice.
- Many frontend tests cut store actions out of the `data.js` source (or a block out of `useWebSocket.js`) and run them with injected names. A task that adds a module-level name used inside a cut action updates the injected names of every test that cuts it, listed in that task.
- The share-session bundle imports `agentLinkIndex.js` and is not HMR'd: `cd frontend && npm run build` after editing it.
- Every frontend task ends its Step 4 with the whole frontend suite (`cd /home/twidi/dev/twicc-poc/frontend && timeout -k 10 900 npm test`): dozens of tests read the modified files as source (`grep -rl --include=*.test.js <file> frontend/src`), and a task commits only with them green. A test that fails because it codifies the old behaviour is updated in the same task, listed or not (report the unlisted ones); any other failure is a regression to fix. Every backend task ends its Step 4 with the tests that name the modified module (`grep -rln <module> tests/`).
- Run every command from the execution checkout (`cd /home/twidi/dev/twicc-poc && ...`). Backend tests: `uv run pytest <files> -q -p no:randomly`. Frontend tests: `cd frontend && node --test <files>` (whole suite: `npm test`).
- Commits: only when the owner gives the commit go, staging our files one by one (`git add <file>`). `src/twicc/cli/run.py` also holds a local diagnostic hunk that is never committed (it wraps `run_server` and moves the body into `_run_server`): stage only this plan's lines with the recipe of Task 3, Step 5. Never commit `src/twicc/runtime_diagnostics.py`, `tests/test_runtime_diagnostics.py` or the README diagnostic line.

## Review Focus

1. A payload row for a session with no row yet, then an older HTTP read that creates the row: the row shows the payload's costs (spec §4.3). Test: Task 4, `statisticsCosts.store.test.js`.
2. A Refresh of the agents view in flight while a payload lands: the agent's turns and context of the response apply, its costs stay the payload's (§4.4). Test: Task 5, `nestedAgentState.test.js`.
3. A subagent tab waiting on its compute while the completion arrives as `subagents_changed`: its row is re-read and the existing `updateSession` edge re-pulls its tool states (§4.5.1). Test: Task 6.
4. Two graphs mounted, one displayed and one hidden: only the displayed one reads on a signal (§6, §8). Test: Task 8, `statisticsWiring.test.js`.
5. A batch that fails after a cost slice committed: the next notification of the same consumer carries those rows with the database values (§4.1). Test: Task 1.

## File structure

| File | Responsibility | Tasks |
|---|---|---|
| `src/twicc/providers/statistics_publication.py` | notification payload (`sessions`, `activity_project_ids`), `NotifiedCosts` | 1 |
| `src/twicc/providers/statistics_runtime.py` | pending-id set, notification-time read, daily project ids | 1 |
| `src/twicc/core/session_queries.py` | snapshot metrics `self_cost`, `subagents_cost` | 2 |
| `src/twicc/providers/subagents_signal.py` (new) | coalesced `subagents_changed` frame | 3 |
| `src/twicc/providers/db_writer.py` | `broadcast_session_updated` feeds the signal for skipped subagents | 3 |
| `src/twicc/cli/run.py` | start/stop the signal next to the timeline signal | 3 |
| `frontend/src/utils/statisticsCosts.js` (new) | recorded payload costs, number rules, the older-response rule | 4, 5 |
| `frontend/src/stores/data.js` | `applyStatisticsCosts`, `updateSessionFromServer` rule, callers' start times, snapshot path, subagent re-reads, home gating | 4-7 |
| `frontend/src/utils/sessionMute.js` | `applyRow(row, requestStartedAt)` | 4 |
| `frontend/src/composables/statisticsRefresh.js` | no fan-out; coalescer kept | 4 |
| `frontend/src/composables/useWebSocket.js` | `statistics_updated`, `activity_updated`, `subagents_changed`, resync "ask" | 4, 6, 7 |
| `frontend/src/utils/agentLinkIndex.js` | payload metrics patch, snapshot metric mapping | 5 |
| `frontend/src/composables/useReconciliation.js` | reconnect subagent step, `onResyncKept`, stale signal | 6, 7 |
| `frontend/src/utils/resync.js` | `handleResyncRequired` returns its action; the toast import is caught | 6 |
| `frontend/src/components/session/detail/SessionItemsList.vue` | `loadSubagentSession` through `updateSessionFromServer`; stale row read on tab open | 4, 6 |
| `frontend/src/utils/statisticsReaders.js` (new) | displayed readers, reactive document visibility, stale flags | 7 |
| `frontend/src/views/HomeView.vue`, `frontend/src/components/project/ProjectDetailPanel.vue`, `frontend/src/views/ProjectView.vue` | reader registration, `visible` prop | 7, 8 |
| `frontend/src/components/activity/ContributionGraphs.vue` | `active` prop, one rule for every read trigger | 8 |
| `frontend/src/utils/agentTreeMetrics.js`, `frontend/src/components/orchestration/AgentTreeNode.vue`, `frontend/src/components/orchestration/OrchestrationPanel.vue` | own and subtree costs | 9 |

---

### Task 1: Backend — the changed costs and daily projects in the notification

**Files:**
- Modify: `src/twicc/providers/statistics_publication.py` (`notify_statistics_published`, new `NotifiedCosts`)
- Modify: `src/twicc/providers/statistics_runtime.py` (`StatisticsConsumer.__init__`, `run_batch`, new `read_notified_costs`)
- Modify (tests): `tests/test_statistics_notifications.py` (exact-dict assertion; the `notify(*args)` stub forwards `*args, **kwargs` to the original), `tests/test_compute_project_notifications.py` (`statistics_notification(*args)` stub accepts `**kwargs`)
- Test: `tests/test_statistics_refresh_payload.py` (new; capture frames with the channel-layer `group_add` / `receive` loop of `tests/test_statistics_notifications.py`)

**Interfaces:**
- Produces: `NotifiedCosts(id: str, self_cost: float | None, subagents_cost: float | None, total_cost: float | None)` (`NamedTuple`).
- Produces: `notify_statistics_published(root_ids, project_ids, workflow_owner_ids, sessions=(), activity_project_ids=()) -> None` (each `NotifiedCosts` goes out as `row._asdict()`: orjson writes a raw NamedTuple as an array). Frames: `statistics_updated` gains `"sessions": [{"id", "self_cost", "subagents_cost", "total_cost"}]`; `activity_updated` gains `"project_ids": [...]`. Frame order unchanged.
- Produces: `read_notified_costs(session_ids: tuple[str, ...]) -> tuple[NotifiedCosts, ...]` (sync): one query for the three costs and `hidden` of the ids, `order_by('id')` (a deterministic payload); hidden rows left out; `Decimal` -> `float`, 0 stays 0, NULL stays None.

- [ ] **Step 1: Write the failing tests** in `tests/test_statistics_refresh_payload.py` (all retry tests reuse **one** `StatisticsConsumer` instance: the pending set is instance state):
  - `test_statistics_updated_carries_the_rows_read_at_notification_time`: a root and a subagent whose costs change in one batch; a patched `publication.publish_derived` changes one cost in the database before calling the original; the `sessions` of `statistics_updated` carry the **database** value, not the prepared one; `root_ids` and `project_ids` unchanged.
  - `test_hidden_rows_are_left_out_of_the_payload`: a hidden root's row is absent; its subagent's row is present.
  - `test_a_failure_after_a_committed_slice_still_notifies_its_rows_next_time`: `publish_derived` raises once after `publish_tree_costs` committed; the next `run_batch` on the same consumer notifies those rows.
  - `test_a_failed_notification_keeps_the_ids_for_the_next_attempt`; `test_a_retry_after_the_notification_sends_no_row` (the acknowledgement fails; the retry's `sessions` is empty).
  - `test_activity_updated_carries_the_non_null_projects_of_the_daily_keys`: the global (null) key never appears.
  - `test_every_daily_key_comes_with_its_global_key`: `prepare_affected_days` and the hinted keys (`batch.root_daily_keys`) always pair a project key with the global key, so a batch with a daily key always lists a project (Task 8 relies on it; today `statistics_prepare.py` pairs them).
  - `test_the_notification_read_runs_on_the_statistics_reader`: a patched `read_notified_costs` records `threading.current_thread().name`; it starts with `statistics-reader`.
- [ ] **Step 2: Run, expect FAIL:** `uv run pytest tests/test_statistics_refresh_payload.py -q -p no:randomly`.
- [ ] **Step 3: Implement.**
  - `StatisticsConsumer.__init__`: `self._notify_pending: set[str] = set()`.
  - `run_batch`: add the ids of `tree.session_costs` to `self._notify_pending` **before** `publish_tree_costs`; after `_workflow_owners`: `costs = await self._read(read_notified_costs, tuple(self._notify_pending)) if self._notify_pending else ()` and `activity = tuple(dict.fromkeys(day.project_id for day in days if day.project_id is not None))`; call `notify_statistics_published(roots, tree.project_ids, owners, sessions=costs, activity_project_ids=activity)`; clear `self._notify_pending` only after it returned.
  - `notify_statistics_published`: add the two keys.
  - Update the two stubs and the exact-dict assertion of the parametrized `tests/test_statistics_notifications.py` test: with `cost=2.25` its `sessions` holds the root and the child rows sorted by id with their new values; with `cost=None` it is empty; `activity_updated.project_ids` is `['notify']` in both cases (the batch still has daily keys).
- [ ] **Step 4: Run, expect PASS:** `uv run pytest tests/test_statistics_refresh_payload.py tests/test_statistics_notifications.py tests/test_compute_project_notifications.py tests/test_statistics_runtime.py tests/test_statistics_publication.py tests/test_statistics_final_fixes.py tests/test_statistics_daily_keys.py tests/test_root_statistics_integration.py tests/test_tree_aggregate_contention.py tests/test_thread_lanes_process_roots.py -q -p no:randomly`, then `grep -rln 'statistics_runtime\|statistics_publication\|notify_statistics_published' tests/ | xargs timeout -k 5 900 uv run pytest -q -p no:randomly`.
- [ ] **Step 5: Commit** (on the owner's go): `perf(statistics): carry the changed costs and daily projects in the broadcasts`.

### Task 2: Backend — own and subagents costs in the snapshot metrics

**Files:**
- Modify: `src/twicc/core/session_queries.py` (`values_list` about line 403, `metrics` about line 412)
- Test: `tests/test_subagents_tree_endpoint.py`

**Interfaces:**
- Produces: owner snapshot entries gain `"self_cost"` and `"subagents_cost"` next to `"total_cost"` (`float(x) if x is not None else None`: 0 stays 0). Share payloads unchanged (no metrics).

- [ ] **Step 1: Failing test** `test_owner_snapshot_metrics_carry_own_and_subagents_costs`: a launcher with a child; the owner response holds the three values (a 0 stays `0.0`); the share payload holds none of them.
- [ ] **Step 2: Run, expect FAIL:** `timeout -k 5 600 uv run pytest tests/test_subagents_tree_endpoint.py -q -p no:randomly`.
- [ ] **Step 3: Implement:** add the two fields to the `values_list`, to the default tuple and the unpack of `subagents.get(...)` (about lines 407-409), and to `metrics`.
- [ ] **Step 4: Run, expect PASS:** `grep -rln session_queries tests/ | xargs timeout -k 5 900 uv run pytest tests/test_subagents_tree_endpoint.py tests/test_share_nested_subagents.py -q -p no:randomly`.
- [ ] **Step 5: Commit** (on the owner's go): `feat(agents): own and subagents costs in the subagents snapshot`.

### Task 3: Backend — `subagents_changed` instead of a silent skip

**Files:**
- Create: `src/twicc/providers/subagents_signal.py`
- Modify: `src/twicc/providers/db_writer.py` (`broadcast_session_updated`)
- Modify: `src/twicc/cli/run.py` (import; `start_subagents_signal(asyncio.get_running_loop())` next to `start_timeline_signal` at about line 400; `stop_subagents_signal()` next to both `stop_timeline_signal()` calls at about lines 564 and 691)
- Test: `tests/test_subagents_signal.py` (new)

**Interfaces:**
- Produces: `start_subagents_signal(loop=None) -> None`, `stop_subagents_signal() -> None`, `note_subagent_changed(session_id: str) -> None` (never raises; no loop = no-op; a closed loop is caught), `COALESCE_SECONDS = 0.5`, `MESSAGE_TYPE = "subagents_changed"`. One frame `{"type": "subagents_changed", "session_ids": [...unique ids...]}` to the `updates` group per window. Same module structure as `src/twicc/core/services/timeline_signal.py` (module-level loop, timer, `call_soon_threadsafe` arming, start/stop).

- [ ] **Step 1: Failing tests:**
  - `test_skipped_subagent_joins_the_light_frame`: `broadcast_session_updated(subagent_id)` sends no `session_updated` and one `subagents_changed` with that id after the window, also with 0 user messages.
  - `test_a_burst_coalesces_into_one_frame`: 300 notes in one window -> one frame, 300 unique ids.
  - `test_roots_keep_todays_frame`: a visible root with user messages gets `session_updated`; a hidden root and a root with 0 user messages get nothing.
  - `test_no_loop_is_a_no_op_and_a_closed_loop_is_caught`.
- [ ] **Step 2: Run, expect FAIL:** `timeout -k 5 600 uv run pytest tests/test_subagents_signal.py -q -p no:randomly`.
- [ ] **Step 3: Implement.** In `broadcast_session_updated.payload()`, return a marker for a non-hidden `SUBAGENT` row instead of `None`; on that marker call `note_subagent_changed(session_id)` instead of `group_send`. Root rule unchanged. Wire start/stop in `cli/run.py`.
- [ ] **Step 4: Run, expect PASS:** `uv run pytest tests/test_subagents_signal.py tests/test_compute_apply_signals.py tests/test_statistics_notifications.py -q -p no:randomly`, then the tests that monkeypatch it and the tests that run the `run.py` startup body: `grep -rln 'broadcast_session_updated\|cli_run_helpers\|start_timeline_signal' tests/ | xargs timeout -k 5 900 uv run pytest -q -p no:randomly`.
- [ ] **Step 5: Commit** (on the owner's go). For `src/twicc/cli/run.py`, stage only this task's lines:
  1. `git show HEAD:src/twicc/cli/run.py > /tmp/run_staged.py`, then add to it only the import and the start/stop lines of this task;
  2. `BLOB=$(git hash-object -w /tmp/run_staged.py)`;
  3. `git update-index --cacheinfo 100644,$BLOB,src/twicc/cli/run.py`;
  4. check `git diff --cached src/twicc/cli/run.py` (only this task's lines) and `git diff src/twicc/cli/run.py` (only the diagnostic hunk left).
  Message: `fix(broadcast): announce changed subagent rows with a light frame`.

### Task 4: Frontend — apply the payload costs and protect them from older HTTP responses

**Files:**
- Create: `frontend/src/utils/statisticsCosts.js`
- Modify: `frontend/src/stores/data.js` (new action `applyStatisticsCosts`; `updateSessionFromServer`; the callers below)
- Modify: `frontend/src/utils/sessionMute.js`, `frontend/src/composables/statisticsRefresh.js` (delete `refreshStatisticsSessions`; keep `createStatisticsRefresh` and `refreshStatisticsHome`), `frontend/src/composables/useWebSocket.js` (`statistics_updated`; drop the `refreshStatisticsSessions` import), `frontend/src/components/session/detail/SessionItemsList.vue` (`loadSubagentSession`)
- Test: `frontend/src/utils/statisticsCosts.test.js` (new), `frontend/src/stores/statisticsCosts.store.test.js` (new, on the `sessionRestReconciliation.test.js` harness: cut actions from the `data.js` source), rewrite `frontend/src/composables/statisticsRefresh.test.js` (cut `case 'statistics_updated':` out of `useWebSocket.js`, as `wsAgentDispatch.test.js` does), update `frontend/src/utils/sessionMute.test.js`
- Modify (test harness): inject `recordedCostsFor` and `rowCosts` in the tests that cut `updateSessionFromServer` and call it with a start time (`src/utils/sessionTitle.test.js` for `renameSession`, `src/stores/sessionRestReconciliation.test.js`, `src/stores/nestedAgentState.test.js`); adapt the source regex of `src/components/session/list/SessionListItem.tree.test.js` (about line 120) to the new `setSessionTreeDetached` call. `src/stores/tasksStability.test.js`, `src/stores/sessionSnapshotStability.test.js` and `src/components/session/list/SessionList.loading.test.js` cut `updateSessionFromServer` but never pass a start time: run them, change nothing unless they fail.

**Interfaces:**
- Produces (`statisticsCosts.js`, module-level non-reactive `Map`, no store import):
  - `recordStatisticsCosts(rows, now = performance.now()) -> void` (every payload id, holder or not; values kept with the payload rule).
  - `recordedCostsFor(sessionId, requestStartedAt) -> {self_cost, subagents_cost, total_cost} | null`: the recorded values when recorded after `requestStartedAt`, else null.
  - `rowCosts(values) -> {self_cost, subagents_cost, total_cost}` (row rule) and `metricsCosts(values) -> {selfCost, subagentsCost, totalCost}` (snapshot rule).
  - `resetStatisticsCosts()` (tests).
- Produces (store): `applyStatisticsCosts(rows)`; `updateSessionFromServer(session, { requestStartedAt } = {})`.
- Produces (`sessionMute.js`): `applySessionMuteOnUserTurn(sessions, apiFetch, projectId, sessionId, value, applyRow)`; `applyRow({ id: sessionId, ...updatedSession }, requestStartedAt)` is called only under the existing `requestId === state.latestRequestId` guard, with the start taken inside `persist()` just before `apiFetch`.

- [ ] **Step 1: Failing tests:**
  - `statisticsCosts.test.js`: `recordedCostsFor` returns values only for a request started before the record; `rowCosts` maps 0 to null; `metricsCosts` keeps 0.
  - `statisticsCosts.store.test.js`: `applyStatisticsCosts` patches only rows in the store (row rule) and never creates one; a payload for an absent session then `updateSessionFromServer(row, { requestStartedAt: before })` creates the row with the **payload** costs and the response's other fields (Review Focus 1); a request started after the payload applies its own costs; no `requestStartedAt` applies its own costs; `setSessionArchived` passes its start time (its older response keeps the payload costs); `addSession` (the WebSocket path) applies its costs with no rule.
  - `statisticsRefresh.test.js`: the `statistics_updated` case calls `applyStatisticsCosts` and neither `refreshSessionRecord` nor `fetchSubagentsState`; the coalescer test stays.
  - `sessionMute.test.js`: the response goes through `applyRow` with an `id` and a start time, only for the latest request.
- [ ] **Step 2: Run, expect FAIL:** `cd frontend && timeout -k 5 600 node --test src/utils/statisticsCosts.test.js src/stores/statisticsCosts.store.test.js src/composables/statisticsRefresh.test.js src/utils/sessionMute.test.js`.
- [ ] **Step 3: Implement.**
  - `applyStatisticsCosts(rows)`: `recordStatisticsCosts(rows)`; `$patch` the three fields (`rowCosts`) of each row present in `this.sessions`.
  - `updateSessionFromServer(session, { requestStartedAt } = {})`: when `requestStartedAt != null` and `recordedCostsFor(session.id, requestStartedAt)` returns values, merge `rowCosts(values)` into the session before `updateSession({ ...session, draft: false })`.
  - Start times, taken just before each request, one per request: `refreshSessionRecord`; `_fetchSessionsPage` returns `{ ...data, requestStartedAt }` and `mergePage` passes it; `loadStickySessions`; `loadSessionById` (`fetch`); `renameSession`; `dismissSessionGoal`; `setSessionArchived`; `setSessionPinMode`; `setSessionTreeDetached`; `setSessionMuteOnUserTurn` passes `(row, at) => this.updateSessionFromServer(row, { requestStartedAt: at })`. `loadSubagentSession` calls `store.updateSessionFromServer(row, { requestStartedAt })` instead of `addSession`. Check `grep -rn --exclude=*.test.js "updateSessionFromServer(" frontend/src`: every call except the definition passes a start time.
  - `useWebSocket.js` `statistics_updated`: `store.applyStatisticsCosts(msg.sessions || [])`; `refreshStatisticsSessions` is no longer called there.
- [ ] **Step 4: Run, expect PASS:** `timeout -k 5 600 node --test` on the Step 2 files plus every test file of the harness list above, `src/stores/sessionHistoryReconciliation.test.js` and `src/composables/reconcileSweep.test.js`.
- [ ] **Step 4b: Whole frontend suite:** `cd /home/twidi/dev/twicc-poc/frontend && timeout -k 10 900 npm test` (Global Constraints rule).
- [ ] **Step 5: Commit** (on the owner's go): `perf(statistics): apply pushed costs instead of re-reading every subagent`.

### Task 5: Frontend — the agents view takes its costs from the payload and from fresher snapshots

**Files:**
- Modify: `frontend/src/utils/agentLinkIndex.js` (`applyAgentSnapshot` metric mapping; new `patchAgentCosts`)
- Modify: `frontend/src/stores/data.js` (`applyStatisticsCosts` calls `patchAgentCosts`; `fetchSubagentsState`)
- Modify: `frontend/src/components/orchestration/OrchestrationPanel.vue` (the comment at about line 334 that says costs "only move with a read")
- Test: `frontend/src/utils/agentLinkIndex.test.js`; `frontend/src/stores/nestedAgentState.test.js` (it cuts `fetchSubagentsState`: add the injected names `recordedCostsFor`, `rowCosts`, `metricsCosts`, `patchAgentCosts`); `frontend/src/stores/statisticsCosts.store.test.js` (it cuts `applyStatisticsCosts`: add `patchAgentCosts`, `metricsCosts` and the agent maps in its `localState`)

**Interfaces:**
- Consumes: `recordedCostsFor`, `metricsCosts`, `rowCosts` (Task 4).
- Produces: `patchAgentCosts(state, costsById) -> void` (`costsById`: `Map<agentId, {selfCost, subagentsCost, totalCost}>`): merges the costs into the entry's `metrics` (creating it when undefined); equal values keep the entry object; changed values replace it in `agentLinks[owner][tool]` **and** `agentLinkIndex[id]`; writes no `agentRevisions` stamp.
- `applyAgentSnapshot` maps `self_cost` -> `metrics.selfCost` and `subagents_cost` -> `metrics.subagentsCost` (snapshot rule), next to `totalCost`.

- [ ] **Step 1: Failing tests:**
  - `agentLinkIndex.test.js`: `patchAgentCosts` creates missing metrics, keeps identity for equal values, replaces the entry in both maps for changed values, leaves `agentRevisions` untouched; a later snapshot still applies the agent's turns and context; `applyAgentSnapshot` maps `selfCost` and `subagentsCost`.
  - `statisticsCosts.store.test.js`: a payload patches `agentLinkIndex[id].metrics` through `applyStatisticsCosts` (missing metrics created, 0 stays 0, no `agentRevisions` stamp).
  - `nestedAgentState.test.js`: a payload recorded after the request start -> that agent's three costs in the response are replaced by the recorded values before `applyAgentSnapshot` (keys kept), and its `userMessageCount` and `contextUsage` apply (Review Focus 2); on `applied`, the existing rows of the response's agents get their costs (row rule), including an agent skipped for a live stamp; a `discarded` outcome patches no row.
- [ ] **Step 2: Run, expect FAIL:** `cd frontend && timeout -k 5 600 node --test src/utils/agentLinkIndex.test.js src/stores/nestedAgentState.test.js src/stores/statisticsCosts.store.test.js`.
- [ ] **Step 3: Implement** as in the Interfaces. `fetchSubagentsState` takes `requestStartedAt` just before its `apiFetch` (a re-issue takes its own), adjusts the `agents` array, and patches rows with `$patch` (never `updateSession` with a partial object).
- [ ] **Step 4: Run, expect PASS:** the Step 2 files plus `node --test src/utils/agentTreeStability.test.js src/components/orchestration/*.test.js`; then `cd frontend && npm run build` (share bundle).
- [ ] **Step 4b: Whole frontend suite:** `cd /home/twidi/dev/twicc-poc/frontend && timeout -k 10 900 npm test` (Global Constraints rule).
- [ ] **Step 5: Commit** (on the owner's go): `perf(agents): live agent costs from the statistics payload`.

### Task 6: Frontend — what the fan-out repaired: changed subagent rows, reconnect, resync "ask"

**Files:**
- Modify: `frontend/src/composables/useWebSocket.js` (`subagents_changed`; take `onResyncKept` from `useReconciliation()` next to `onReconnected`; `resync_required`: `if (handleResyncRequired(msg.reason) === 'ask') onResyncKept().catch(error => console.error('Resync reconciliation failed:', error))`)
- Modify: `frontend/src/utils/resync.js` (`handleResyncRequired` returns `'reload' | 'defer' | 'ask' | null`; `showResyncToast`'s `import()` gets a `.catch`)
- Modify: `frontend/src/stores/data.js` (`refreshSubagentRows`, `_noteSessionEntered`, `markSubagentRowsAfterReconnect`, `readStaleSubagentRowsOfRoot`, `readStaleSubagentRow`; `fetchSubagentsState` calls `readStaleSubagentRowsOfRoot(sessionId)` where it sets `agentLoaded`, at both places)
- Modify: `frontend/src/composables/useReconciliation.js` (`onReconnected` with `isReconnection` calls `store.markSubagentRowsAfterReconnect()` after `refreshAllLoadedToolStates`; a new `onResyncKept()` with no parameter, **returned by `useReconciliation()` next to `onReconnected`** (no second top-level `export`: `sessionHistoryReconciliation.test.js` evaluates the module body), runs only `sweepLoadedSessions(store)`, `refreshAllLoadedToolStates` and `markSubagentRowsAfterReconnect`, not the full reconciliation. A real reconnect that arrives while a reconciliation runs (`isReconciling`) sets a sticky `pendingRealReconnect` flag; the post-steps use `isReconnection || pendingRealReconnect`, then clear it)
- Modify: `frontend/src/components/session/detail/SessionItemsList.vue` (in the session-change watcher at about line 932, for a subagent tab whose row is present: `store.readStaleSubagentRow(sessionId)`)
- Test: `frontend/src/stores/subagentRefresh.store.test.js` (new, `data.js`-source harness), `frontend/src/utils/resync.test.js` (stubs `document`, `sessionStorage`), `frontend/src/composables/resyncDispatch.test.js` (new: cut `case 'resync_required':` up to `case 'hidden_sessions':` from `useWebSocket.js`), `frontend/src/stores/sessionHistoryReconciliation.test.js` (its store stub gains `markSubagentRowsAfterReconnect`; new assertions below), `frontend/src/stores/nestedAgentState.test.js` (its fake store gains `readStaleSubagentRowsOfRoot() {}`), `frontend/src/components/session/detail/sessionDraftPromotion.test.js` (it cuts the session-change watcher: each fake store gains `readStaleSubagentRow` (a recorder); it hosts the tab-open test), `frontend/src/composables/subagentsChangedDispatch.test.js` (new: cut `case 'subagents_changed':` from `useWebSocket.js`), and every test that cuts `updateSession` (Task 4 list plus `statisticsCosts.store.test.js`: the hook is the `this._noteSessionEntered` method; their fake stores add a no-op)

**Interfaces:**
- Produces (store):
  - `refreshSubagentRows(ids)`: `refreshSessionRecord` for each id with a row in the store, at most 4 in flight; per id, the `createStatisticsRefresh` rule (one read in flight, one trailing read when a change lands during it); remembers every id for 60 s (`performance.now()`).
  - `_noteSessionEntered(id)`: called by `updateSession` when it creates a row, **after** its `$patch` (the row must exist); a row remembered within 60 s is read once more through the per-id read directly (not through `refreshSubagentRows`, which would remember the id again).
  - State: the 60 s memory is a module-level `Map<id, time>` in `data.js` (non-reactive, nothing displays it); the stale marks are `localState.staleSubagentRows`, a plain object `{[id]: true}` added to the store's `localState` initial state. The new harness seeds both.
  - `markSubagentRowsAfterReconnect()`: for each subagent row without loaded items: root (`parent_session_id`) in `localState.agentLoaded` -> `refreshSubagentRows([id])`; else add it to `localState.staleSubagentRows`.
  - `readStaleSubagentRowsOfRoot(rootId)` and `readStaleSubagentRow(id)`: read the marked rows once, then clear their marks.
- Consumes: `refreshSessionRecord` with its start time (Task 4).

- [ ] **Step 1: Failing tests:**
  - `subagentRefresh.store.test.js`: `subagents_changed` re-reads only rows in the store, at most 4 in flight, once per id; a remembered id whose row enters the store within 60 s is read again, after 60 s it is not; the re-read row flips `compute_version_up_to_date` and the existing `updateSession` edge re-pulls tool states when items are loaded (Review Focus 3); after a reconnect, rows without loaded items of roots in `agentLoaded` are re-read once and the others are marked, then read once by `readStaleSubagentRowsOfRoot` or `readStaleSubagentRow`.
  - `resync.test.js`: `handleResyncRequired` returns `'ask'` inside the cooldown and the toast import failure is caught.
  - `resyncDispatch.test.js`: on `'ask'` the block calls `onResyncKept()`; on `'reload'` or `'defer'` it does not.
  - `sessionHistoryReconciliation.test.js`: `onReconnected(..., true)` calls `markSubagentRowsAfterReconnect`, `onReconnected(..., false)` does not; `onResyncKept()` runs the sweep, the tool states and the marks.
  - `sessionDraftPromotion.test.js`: the session-change watcher calls `readStaleSubagentRow(sessionId)` for a subagent tab whose row is present, and not for a root tab.
  - `subagentsChangedDispatch.test.js`: the case calls `store.refreshSubagentRows(msg.session_ids || [])`.
- [ ] **Step 2: Run, expect FAIL:** `cd frontend && timeout -k 5 600 node --test` on the new and changed test files above.
- [ ] **Step 3: Implement** as in the Interfaces.
- [ ] **Step 4: Run, expect PASS:** the new tests plus `timeout -k 5 600 node --test src/components/session/detail/sessionDraftPromotion.test.js src/utils/resync.test.js src/composables/reconcileSweep.test.js src/stores/*.test.js` and the Task 4 harness list.
- [ ] **Step 4b: Whole frontend suite:** `cd /home/twidi/dev/twicc-poc/frontend && timeout -k 10 900 npm test` (Global Constraints rule).
- [ ] **Step 5: Commit** (on the owner's go): `fix(sync): re-read changed subagent rows and reconnect gaps without the statistics fan-out`.

### Task 7: Frontend — the displayed rule and the home refresh

**Files:**
- Create: `frontend/src/utils/statisticsReaders.js`
- Modify: `frontend/src/stores/data.js` (`registerWeeklyReader()`, `onActivityUpdated(projectIds)`, `markStatisticsStale()`; the weekly kind is one lazy instance per store in a module-level `WeakMap`, like `homeRefreshes` in `statisticsRefresh.js`, with `onShow = () => store.loadHomeData()`)
- Modify: `frontend/src/composables/useWebSocket.js` (`activity_updated`: only `store.onActivityUpdated(msg.project_ids || [])`; it no longer dispatches the window event itself)
- Modify: `frontend/src/composables/useReconciliation.js` (real reconnect and `onResyncKept`: `store.markStatisticsStale()`)
- Modify: `frontend/src/views/HomeView.vue` (`registerWeeklyReader()` on mount, its unregister on unmount), `frontend/src/components/project/ProjectDetailPanel.vue` (new prop `visible`, default `true`; `watch(() => isActive.value && props.visible, on => ..., { immediate: true })` registers and unregisters a weekly reader (the panel mounts already active); unregister on unmount), `frontend/src/views/ProjectView.vue` (`:visible="!isArtifactsMode"`)
- Test: `frontend/src/utils/statisticsReaders.test.js` (new), `frontend/src/stores/statisticsReaders.store.test.js` (new, `data.js`-source harness, store part), `frontend/src/composables/activityDispatch.test.js` (new: cut `case 'activity_updated':` from `useWebSocket.js`), `frontend/src/views/HomeView.test.js` (its fake store gains `registerWeeklyReader`; the register call sits inside `onMounted`), `frontend/src/views/ProjectViewStatsVisibility.test.js` (new), `frontend/src/composables/statisticsWiring.test.js`, `frontend/src/stores/sessionHistoryReconciliation.test.js` (stub gains `markStatisticsStale`), a source test that `ProjectView.vue` passes `:visible="!isArtifactsMode"`

**Interfaces:**
- Produces (`statisticsReaders.js`; imports `vue`, no store):
  - Document visibility: `useDocumentVisibility()` of `@vueuse/core`, called once at module level (one listener, reactive, no custom listener or HMR guard; without a `document` it reads as visible). `isDocumentVisible()` returns `testOverride.value ?? visibility.value === 'visible'`; `setDocumentVisibleForTests(value | null)` sets the override (tests only). A Vue `watch` on `isDocumentVisible()` re-runs on every change. Not `utils/presence.js` (desktop presence means recent input: a page watched without input would stop updating) nor `isPageActive()` (requires window focus: a visible second screen would stop updating).
  - `createReaderKind(onShow) -> { register() -> unregister, isDisplayed(), onSignal(read) }`: displayed = at least one registration and `documentVisible`; `onSignal(read)`: displayed -> `read()`, else stale; becoming displayed with stale set -> `onShow()` once, stale cleared.
- Produces (store): the weekly kind with `onShow = () => this.loadHomeData()`; `registerWeeklyReader() -> unregister`; `onActivityUpdated(projectIds)`: `weekly.onSignal(() => this.loadHomeData())`, then `window.dispatchEvent(new CustomEvent('twicc:activity-updated', { detail: { projectIds } }))`; `markStatisticsStale()`: `weekly.onSignal(() => this.loadHomeData())` (displayed: read at once; else: stale), then `window.dispatchEvent(new CustomEvent('twicc:statistics-stale'))`.

- [ ] **Step 1: Failing tests:**
  - `statisticsReaders.test.js`: no reader -> a signal marks stale and reads nothing; a registration then reads once; a displayed reader reads on the signal; two registrations, one removed -> still displayed; `setDocumentVisibleForTests(false)` counts as hidden and `true` reads once when stale; a `watch` on `isDocumentVisible()` fires on `setDocumentVisibleForTests`.
  - `activityDispatch.test.js`: the case calls only `store.onActivityUpdated(msg.project_ids || [])`.
  - store (`statisticsReaders.store.test.js`): `markStatisticsStale()` reads at once when a weekly reader is displayed, and only on show otherwise; `onActivityUpdated` dispatches one `twicc:activity-updated` with `detail.projectIds`.
  - `sessionHistoryReconciliation.test.js`: `onReconnected(..., true)` and `onResyncKept()` call `markStatisticsStale`; `onReconnected(..., false)` does not.
  - `statisticsWiring.test.js`: the `loadHomeData` coalescer holds; the initial load and the startup polling still call `loadHomeData` directly.
  - source test in `frontend/src/views/ProjectViewStatsVisibility.test.js` (new): `ProjectView.vue` passes `:visible="!isArtifactsMode"`; `ProjectDetailPanel.vue` registers only while `isActive && visible`, with `immediate: true` (a panel mounted active registers at once).
- [ ] **Step 2: Run, expect FAIL:** `cd frontend && timeout -k 5 600 node --test` on the new and changed test files above.
- [ ] **Step 3: Implement** as in the Interfaces.
- [ ] **Step 4: Run, expect PASS:** `cd frontend && timeout -k 5 600 node --test src/utils/statisticsReaders.test.js src/stores/statisticsReaders.store.test.js src/composables/activityDispatch.test.js src/views/HomeView.test.js src/composables/statisticsWiring.test.js src/stores/projectsListLoading.test.js src/composables/useListCascade.test.js src/stores/sessionHistoryReconciliation.test.js`.
- [ ] **Step 4b: Whole frontend suite:** `cd /home/twidi/dev/twicc-poc/frontend && timeout -k 10 900 npm test` (Global Constraints rule).
- [ ] **Step 5: Commit** (on the owner's go): `perf(home): refresh weekly activity only while it is displayed`.

### Task 8: Frontend — the Stats graphs read only while displayed

**Files:**
- Modify: `frontend/src/components/activity/ContributionGraphs.vue` (prop `active`, default `true`; one rule for every read trigger; project filter)
- Modify: `frontend/src/components/project/ProjectDetailPanel.vue` (`:active="isActive && visible && activeTab === 'stats'"` on `ContributionGraphs`)
- Test: `frontend/src/composables/statisticsWiring.test.js` (injected names: a `defineProps` stub with the `active` default, `isDocumentVisible`, the listeners)

**Interfaces:**
- Consumes: `isDocumentVisible()` (reactive, Task 7), `twicc:activity-updated` with `detail.projectIds`, `twicc:statistics-stale` (Task 7).
- Rule, one function `requestRead()`: displayed (`props.active && isDocumentVisible()`) -> `refreshDailyActivity()`; else `stale = true`. Triggers: `twicc:activity-updated` when concerned (a project or workspace graph: `detail.projectIds` shares a project with `props.projectIds ?? [props.projectId]`; the global graph: `detail.projectIds.length > 0`, see Task 1's pairing test), `useStartupPolling`, `watch(() => props.projectIds)`, the first mount, `twicc:statistics-stale`. `selectedProvider` and `watch(() => props.projectId)` keep calling `refreshDailyActivity` directly (a user action on a displayed graph; a hidden graph never changes project, the panel is keyed by project). A `twicc:activity-updated` without `detail` counts as concerned (it reads like today). `watch(() => props.active && isDocumentVisible())`: becoming true with `stale` -> one refresh, `stale = false`. Both window listeners are removed on unmount.

- [ ] **Step 1: Failing tests** (`statisticsWiring.test.js`; its existing graph test sends `new Event('twicc:activity-updated')`: change it to `new CustomEvent('twicc:activity-updated', { detail: { projectIds: ['p'] } })` with `active: true`; its `defineProps` stub returns a `reactive({...})` object so the `active` watch fires): mounted hidden reads nothing; a signal while hidden sets stale and the activation reads once; the startup polling and a `projectIds` change while hidden set stale; a graph of an unlisted project ignores the signal; the global graph ignores a signal with no project; `twicc:statistics-stale` reads at once when displayed; two graphs, only the displayed one reads (Review Focus 4); the coalescer and the unmount removal still hold.
- [ ] **Step 2: Run, expect FAIL:** `cd frontend && node --test src/composables/statisticsWiring.test.js`.
- [ ] **Step 3: Implement** the rule above.
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 4b: Whole frontend suite:** `cd /home/twidi/dev/twicc-poc/frontend && timeout -k 10 900 npm test` (Global Constraints rule).
- [ ] **Step 5: Commit** (on the owner's go): `perf(stats): read daily activity only while the Stats tab is displayed`.

### Task 9: Frontend — own and subtree costs in the agents view

**Files:**
- Modify: `frontend/src/utils/agentTreeMetrics.js`, `frontend/src/components/orchestration/AgentTreeNode.vue`, `frontend/src/components/orchestration/OrchestrationPanel.vue` (`agentForestCost` user)
- Test: rewrite `frontend/src/utils/agentTreeMetrics.test.js`; modify `frontend/src/components/orchestration/OrchestrationPanel.render.test.js`: its leaf `live` shows only its own cost, read today from `total_cost` / `metrics.totalCost` (assertions at about lines 159, 196, 260, 293 and 362): add `selfCost` to its link metrics, `self_cost` to the `sessions.live` rows those assertions read (`self_cost: 9` for the row at about line 286) and `self_cost: 12` to the snapshot at about line 351, so each assertion keeps its intent under the new own-cost rule

**Interfaces:**
- Produces: `agentOwnCost(dataStore, agentId, metrics) -> number | null` (row `self_cost`, else `metrics.selfCost`); `agentSubtreeCost(dataStore, node) -> number | null` (row `total_cost`, else `metrics.totalCost`; the sum over children only when neither exists); `agentForestCost` sums `agentSubtreeCost` of the top nodes. `agentCost` is removed; update every import (`grep -rn agentCost frontend/src`).

- [ ] **Step 1: Failing tests:** a launcher with self 3.37, total 27.25 and children summing 23.89: own = 3.37, subtree = 27.25 (never 51.14); the toolbar total over two launchers counts each agent once; an agent with no total falls back to the sum of its children; nothing known -> null.
- [ ] **Step 2: Run, expect FAIL:** `cd frontend && node --test src/utils/agentTreeMetrics.test.js`.
- [ ] **Step 3: Implement**; `AgentTreeNode.vue` shows `agentOwnCost` as own and `agentSubtreeCost` as Σ; correct the comments of `agentTreeMetrics.js` that state the opposite.
- [ ] **Step 4: Run, expect PASS** plus `node --test src/components/orchestration/*.test.js`.
- [ ] **Step 4b: Whole frontend suite:** `cd /home/twidi/dev/twicc-poc/frontend && timeout -k 10 900 npm test` (Global Constraints rule).
- [ ] **Step 5: Commit** (on the owner's go): `fix(agents): stop double-counting nested agent costs`.

### Task 10: Whole-change verification

- [ ] **Step 1:** `cd /home/twidi/dev/twicc-poc && uvx ruff check .` — no new finding in the changed files.
- [ ] **Step 2:** `cd /home/twidi/dev/twicc-poc && timeout -k 10 2400 uv run pytest -q -p no:randomly`, alone (no other suite running): all pass except the known flaky tests (full suite only: `test_dev_manifest_watchers`, `test_tts_simple_text` stay_fast, `test_data_backups_watcher`, `test_claude_title_sync`, `test_timeline_triggers_writer::test_record_turn_trigger_skips_a_cause_without_source`, and the SQLite shared-cache GC hang of `test_live_sync_aggregates`); rerun any failure alone.
- [ ] **Step 3:** `cd /home/twidi/dev/twicc-poc/frontend && npm test` and `npm run build`: pass.
- [ ] **Step 4:** Mutation pass in a plain copy outside the checkout (`rm -rf /tmp/srt_mut && mkdir /tmp/srt_mut && cp -r src /tmp/srt_mut/src && cp -r frontend /tmp/srt_mut/frontend`: an independent `node_modules` copy, never a link; no git worktree); the running compute process must never import mutated code. Each mutant: one string replacement, then `grep` (or `diff` against the checkout) proves it landed before its tests run, then the file is restored. Each run: `( ulimit -v 4000000; timeout -k 5 600 <command> )`. First prove the mutated sources load: `PYTHONPATH=/tmp/srt_mut/src uv run --no-sync python -c "import twicc; print(twicc.__file__)"` prints a `/tmp/srt_mut` path. Run the backend tests with `PYTHONPATH=/tmp/srt_mut/src timeout -k 5 600 uv run --no-sync pytest <files>` from the checkout; run the frontend tests with `timeout -k 5 600 node --test <files>` inside `/tmp/srt_mut/frontend`. After each Python restore, delete that module's `__pycache__` entry (stale bytecode would run the old mutant), and restore through a shell `trap` so an interrupted run never leaves a mutant in the copy. Mutants: the pending-id set, the notification-time read, the hidden filter, `recordedCostsFor`'s comparison, the start time of one caller, `patchAgentCosts` identity, the reader display rule, the graph project filter, the subtree cost. Each must fail at least one test. Remove the copy after (`rm -rf /tmp/srt_mut`).
- [ ] **Step 5:** Independent whole-change review (fresh subagent, adversarial, against the spec). Fix and re-review until PASS.
- [ ] **Step 6:** Report to the owner: the measure plan of spec §12 (he restarts the backend and reloads the page), and the device check of spec §6: on the Android app, put TwiCC in the background with the Stats tab open and confirm in `backend.log` that no `/daily-activity/` read arrives.
