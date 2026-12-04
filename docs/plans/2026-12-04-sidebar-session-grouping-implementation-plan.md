# Manual Session Grouping Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let users group regular sessions in the sidebar with the existing session drag, including across projects.

**Architecture:** Persist a visual placement on each session and validate it against the complete tree under the DB writer lock. The sidebar, rail, and existing session drag consume that placement. The spawn relationship and the archive rules stay authoritative in their existing consumers.

**Tech Stack:** Django 6, SQLite, Channels, Vue 3, Pinia, pytest, Node test runner.

**Spec:** [Manual session grouping](2026-12-04-sidebar-session-grouping-spec.md).

## Global Constraints

- “Start from the session row with the existing mouse or touch gesture for dragging a session link.”
- “The sidebar accepts grouping drops while it displays the tree.” Chat drops stay available in flat mode and during search.
- “Project, workspace, and archive filters keep their current behavior. A link can cross projects.”
- “Setting, changing, or removing a manual parent leaves archive-cascade membership unchanged.”
- Use the existing sidebar ordering, activity, ancestor loading, and row rendering. Never rewrite spawn ancestry or process state. Add no package.
- Localize interface text in all five catalogs. Keep existing CLI and MCP action names and payloads.
- Read `AGENTS.md` and `AGENTS.local.md`. Use exact file staging for approved task commits. Include a Conventional Commit body and the current model trailer.
- Use `twicc.settings_test` for migration generation and verification. Production migration and the dev server restart require the user's explicit request.

## Review Focus

- Concurrent inverse moves and restoration of a spawner may create a cycle even though both sources look valid locally. Task 1 pins the accepted and rejected writes.
- Removing a batch of manual parents can expose a cycle through surviving spawners. Task 2 pins safe restoration, visual-only root fallback, and publication.
- A delayed response may follow a newer WebSocket placement. Task 3 pins the newest relationship and preservation of unrelated row fields.
- A filtered intermediary can make an ancestor look like the direct parent. Task 4 pins hit testing and the mutation sent for that ancestor.
- A backdrop, release without a final move, recycled row, or canceled touch can send a drop to the wrong place. Tasks 4 and 5 exercise those transitions.

## File Map

| Area | Files | Responsibility |
| --- | --- | --- |
| Persistence | `src/twicc/core/models.py`, next `src/twicc/core/migrations/*_session_sidebar_placement.py`, `src/twicc/core/serializers.py` | Placement fields and session row payload |
| Mutations | New `src/twicc/core/services/sidebar_placement.py`, `src/twicc/core/services/session_update.py`, `src/twicc/views.py` | Validate moves and restore rules, keep existing detach timeline and transport |
| Deletion | `src/twicc/providers/db_writer.py`, `src/twicc/core/services/session_visibility.py` | Repair surviving placements within the delete transaction and publish changes |
| Tree and store | `frontend/src/utils/sessionTree.js`, new `frontend/src/utils/sidebarPlacement.js`, `frontend/src/stores/data.js` | Resolve visual ancestry and merge authoritative placement values |
| Drag and controls | `frontend/src/composables/useSessionLinkDrag.js`, `frontend/src/components/session/list/{SessionList,SessionListItem,SessionLinkDragGhost}.vue`, `frontend/src/views/ProjectView.vue` | Single gesture, sidebar hit targets, row feedback, undo, mobile drawer handoff |
| Localization | `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` | Menu, drop, and error messages |

## Task 1: Persist and validate sidebar placement

**Files**

- Create `src/twicc/core/services/sidebar_placement.py`, `tests/test_sidebar_placement.py`, and the next core migration named `session_sidebar_placement` (current leaf is `0189_agent_interaction_wake_kind`).
- Modify `src/twicc/core/models.py` near `tree_detached`, `src/twicc/core/serializers.py::serialize_session`, `src/twicc/core/services/session_update.py`, `src/twicc/views.py::session_detail`, and the five locale catalogs.
- Update `tests/test_tree_detached_update.py` only where its lock fixture must span the new service. Preserve its assertions.

**Interfaces**

- Store `Session.sidebar_parent` as a nullable self FK with `SET_NULL` and reverse name `sidebar_children`. Store `sidebar_tree_root: bool = False` for a visual root caused by an unsafe deletion fallback. Store `tree_placement_revision: int = 0` for ordering full row reads.
- `serialize_session` emits `sidebar_parent_id: str | None`, `sidebar_tree_root: bool`, `tree_placement_revision: int`, and the existing `tree_detached: bool`. The latter four values form the placement bundle. Keep the new keys out of `SESSION_LISTING_FIELDS`.
- `configured_parent_id(session: Session) -> str | None` returns the manual parent if present. A flagged visual root or detached session returns `None` otherwise. The fallback is `spawned_by_id`.
- `apply_sidebar_parent_change(session_id: str, parent_id: str | None) -> bool` is async for REST. `apply_session_tree_detached_change(session: Session, tree_detached: bool, *, allow_hidden: bool = True) -> bool` remains async and keeps both callers. The bool reports a changed bundle. Both raise `SidebarPlacementError(code: str)` for a refused placement.
- In the existing session detail PATCH, `{"sidebar_parent_id":"…"}` targets that session. `{"sidebar_parent_id":null}` removes the manual placement and clears a deletion fallback. Both forms are single-key requests. `{"tree_detached":true|false}` remains explicit detach or reattach and can still accompany existing fields. A successful response is the standard full session row. Error keys: `backend.sessions.sidebar_placement_bad_request`, `backend.sessions.sidebar_placement_unavailable`, `backend.sessions.sidebar_placement_cycle`.

- [ ] **1.1 Add failing service and API cases.** Use the fixtures and request helper in `tests/test_tree_detached_update.py` as the pattern. Use `tests.db_write_helpers.run_with_writer` with transaction-enabled DB access for the concurrency test. Keep hidden rows valid for the legacy CLI operation.

  | Test | Assertions |
  | --- | --- |
  | `test_cross_project_move_persists_without_changing_spawn` | PATCH `B` under `C` in another project returns 200. The row and `session_updated` carry the same placement and revision. `B.project_id`, `B.spawned_by_id`, `B.spawn_root_id` and `B.tree_detached` keep their values. GET returns the saved parent. |
  | `test_remove_manual_parent_preserves_detachment` | A detached source stays detached after group and remove. An attached source ends below its spawner after remove. A regular independent source returns to a root. |
  | `test_drop_on_spawner_and_legacy_actions_clear_manual_parent` | Dropping on the spawner and legacy attach yield `sidebar_parent_id is None` and `tree_detached is False`. Legacy detach yields `sidebar_parent_id is None` and `tree_detached is True`. Record one detach interval transition when the flag changes. |
  | `test_sidebar_parent_rejects_bad_requests` | A non-object body, empty string, overlong ID, object, number, boolean, and a manual placement mixed with another key return 400. A missing, hidden, or subagent target returns 404. Original bundle and revision survive. A request mixing a manual placement with a pin or archive change leaves the other field as it was. |
  | `test_reject_cycle_for_move_clear_and_legacy_attach` | Reject self and descendant moves. For spawner `A → B`, group `B` under `C`, then `A` under `B`. Clearing `B`'s manual parent, dropping `B` on `A`, or explicitly reattaching `B` each fails. REST returns 409. The legacy payload returns `success is False` with code `sidebar_placement_cycle`. No new frame or timeline event. |
  | `test_two_opposite_moves_commit_once` | Submit `A` below `B` and `B` below `A` concurrently. Exactly one mutation succeeds, one reports a cycle, and one configured edge exists afterward. |
  | `test_same_direct_parent_is_a_noop` | A repeated manual link or an already restored spawner leaves the revision and timeline count fixed. |
  | `test_legacy_combined_patch_keeps_placement_publication` | Legacy detach plus a valid pin succeeds. Cyclic legacy reattach plus pin rejects before changing the pin. A valid detach published before later unrelated input fails still sends its updated row. |
  | `test_placement_reply_never_returns_newly_hidden_source` | Hide or delete the source between a valid placement write and the final row read. Assert 404 and no hidden-row payload. |

- [ ] **1.2 Run the red check.** `uv run pytest tests/test_sidebar_placement.py -q`. Expect failures because the placement fields and transport are absent.
- [ ] **1.3 Add and serialize the fields.** Generate the migration with `uv run python -m django makemigrations core -n session_sidebar_placement --settings=twicc.settings_test`. Confirm that it adds only the three fields with the listed defaults. No data migration.
- [ ] **1.4 Implement the shared mutation path.** Resolve a fresh source and target by ID under `run_under_db_write_lock` with a synchronous DB transaction via `sync_to_async`. Source and target for manual grouping must be visible top-level persisted `SessionType.SESSION` rows. Drafts and ephemeral cards are client-side only. Follow configured parent IDs across project and visibility boundaries. Reject any repeated ID before writing a newly active edge. Starting from the proposed direct parent, stop at a root or a missing row. Keep these cases atomic.

  | Request | Parent | Visual root | Detach flag |
  | --- | --- | --- | --- |
  | Set manual parent other than spawner | Requested ID | false | Preserve |
  | Target spawner | null | false | false |
  | Clear manual parent | null | false | Preserve |
  | Existing explicit detach or reattach | null | false | Requested flag |

  Compare old and new values after validation. Increment the revision only for a changed bundle. Keep the existing detach interval writer through `record_event_sync` and its request origin. Use the existing `_save_and_record` boundary for the timeline guard if it remains in `session_update.py`. Manual-only moves produce no detach event. Catch `SidebarPlacementError` in the legacy payload path and return an `UpdateSessionError`. Keep legacy creation behavior.

- [ ] **1.5 Wire session detail PATCH.** Reject a non-object body before inspecting keys. Handle the new single-key request and return before touching unrelated fields. Use `ui_error` and the three placement keys for 400, 404, and 409. Keep `backend.request.boolean_required` and its current response for an invalid legacy flag. For the legacy branch, validate and apply the placement with `allow_hidden=False` before unrelated writes. Publish a changed placement immediately if there are additional fields. Let the usual final response and broadcast handle unrelated successes. For a single placement field, publish and return the fresh row once. A missing or hidden fresh source yields 404. The CLI continues to allow hidden sources with its current no-broadcast behavior.
- [ ] **1.6 Run the green checks.** `uv run pytest tests/test_sidebar_placement.py tests/test_tree_detached_update.py tests/test_tree_detached_cli.py tests/test_tree_detached_creation.py tests/test_timeline_origin_guard.py tests/test_timeline_origin_writers.py -q`. Expect all pass. Run `uv run python -m django makemigrations --check --dry-run --settings=twicc.settings_test`. Expect “No changes detected”.
- [ ] **1.7 Checkpoint.** Stage this task's paths only if commits are part of the execution. Use `feat(sessions): persist manual sidebar placement`. Explain the independent relationship and shared validation in the commit body.

## Task 2: Repair placement when a parent is deleted

**Files**

- Modify `src/twicc/core/services/sidebar_placement.py`, `src/twicc/providers/db_writer.py::_apply_delete_sessions_payload` and its dispatch branch, and `src/twicc/core/services/session_visibility.py`.
- Add cases to `tests/test_sidebar_placement.py`. Use `tests/test_content_history_lifecycle.py` for a real deletion payload fixture.
- Update the removal mocks in `tests/test_timeline_origin_writers.py`, `tests/test_agent_hidden_broadcast_gate.py`, and `tests/test_timeline_flag_hooks.py`. Extend `frontend/src/utils/archiveTree.test.js`.

**Interfaces**

- `recover_deleted_sidebar_parents(session_ids: Iterable[str]) -> list[str]` is synchronous. Call it inside the existing writer transaction immediately after `Session.objects.filter(id__in=ids).delete()`. It consumes the surviving IDs captured with `sidebar_parent_id__in=ids` before deletion.
- `_apply_delete_sessions_payload(payload, *, sidebar_updates: list[str] | None = None) -> list[str]` keeps the return value as deleted IDs. The optional sink receives changed survivor IDs only after a successful transaction.
- Promote the existing `_broadcast_session_removed` helper to `broadcast_session_removed(session_id: str) -> None` for the hide and deletion callers. Reuse `broadcast_session_row` for surviving rows.

- [ ] **2.1 Write failing deletion cases.** `test_deleted_manual_parent_restores_normal_placement` deletes a manual parent and asserts the source survives, returns to its spawner, and advances its placement revision once. `test_deleted_manual_parent_uses_visual_root_for_cycle` builds `A → B` in spawn ancestry, groups `B` under `P`, then groups `A` under `B`. Deleting `P` makes `B` a visual root. Assert `B.tree_detached is False` and the real topology still reports `B` as a child of `A`. `test_deleted_parent_batch_repairs_final_graph` deletes two manual parents in one payload. Assert all survivors receive a cycle-free placement and each revision increments once. `test_delete_dispatch_publishes_surviving_placements` captures the removed IDs and the fresh row frames after the transaction.
- [ ] **2.2 Pin archive display as a regression check.** In `archiveTree.test.js`, pass `buildArchiveTree` a spawn branch with a live manual parent outside the branch, then a visual root fallback. Assert the attached spawn child stays listed in both cases. Add a detached spawn child with a manual parent and assert it stays excluded. This test passes before the deletion change.
- [ ] **2.3 Run the red check.** `uv run pytest tests/test_sidebar_placement.py -k 'deleted or delete_dispatch' -q`. Expect failures for fallback or publication. From `frontend/`, run `node --test src/utils/archiveTree.test.js` and expect a pass.
- [ ] **2.4 Repair surviving placements in the delete transaction.** Resolve surviving rows after Django clears the foreign keys, including any removed spawn links. Consider the captured manual children as roots while starting the repair. Try their normal parents in sorted ID order, incorporating earlier accepted edges. Keep `sidebar_tree_root` true only for the rows whose fallback would create a cycle. Persist one revision increment per affected row and leave `tree_detached` as it was.
- [ ] **2.5 Publish after commit.** Keep search document deletion and its existing deleted-ID contract. Emit `session_removed` for deleted rows and fresh `session_updated` for survivors through shared helpers. Move the hide caller and the three mocks to the public removal helper. Hiding or marking stale retains the stored manual parent.
- [ ] **2.6 Run the green checks.** `uv run pytest tests/test_sidebar_placement.py tests/test_content_history_lifecycle.py tests/test_codex_guardian_session_filtering.py tests/test_archive_hidden_descendants.py tests/test_timeline_origin_writers.py tests/test_agent_hidden_broadcast_gate.py tests/test_timeline_flag_hooks.py -q`. From `frontend/`, run `node --test src/utils/archiveTree.test.js`. Expect all pass.
- [ ] **2.7 Checkpoint.** If committing, stage only these paths and use `fix(sessions): restore placement after parent deletion`.

## Task 3: Consume placement in the sidebar tree and data store

**Files**

- Create `frontend/src/utils/sidebarPlacement.js` and `frontend/src/utils/sidebarPlacement.test.js`.
- Modify `frontend/src/utils/sessionTree.js` and `frontend/src/stores/data.js`.
- Extend `frontend/src/utils/{sessionTree,sidebarBlocks,railActiveSessionsTree,treeRootWindows}.test.js`. Reuse the existing production callers of `treeParentId`.

**Interfaces**

- `treeParentId(session): string | null` uses the same precedence as `configured_parent_id`, with absent new fields treated as their defaults.
- `mergeSidebarPlacement(previous, incoming): Object` returns the incoming row, except it drops the four placement keys if the incoming revision is older or omitted for a previously versioned row. It preserves unrelated payload fields. Equal revision is allowed. A row without a previous version uses the incoming row as is.
- `store.setSessionSidebarParent(projectId, sessionId, parentId): Promise<Object>` sends the new placement field. `setSessionTreeDetached(projectId, sessionId, value): Promise<Object>` retains its existing call signature. Both merge a fresh successful row or throw a localized error. Both use a shared store action `_patchSessionPlacement(projectId, sessionId, patch): Promise<Object>`.

- [ ] **3.1 Write failing tree and merge cases.**
  - `test('manual parent wins and deletion fallback is a root', ...)` asserts manual parent beats detached or spawned default. With no manual parent, a visual root beats the spawn link. Legacy records retain their tree.
  - Extend the existing filtered ancestry fixtures. Compare trees, hints, project marks, and scope membership with an equivalent fixture built with `spawned_by`. A hidden parent is a barrier. A project-filtered parent can be traversed between visible nodes.
  - Extend the rail and window cases to move running `C` from `A → B → C` to `D → C`. The active branch and cumulative activity move to the new ancestors. Verify the untouched `spawn_ancestors` still reports original membership.
  - `test('older row preserves placement but applies unrelated fields', ...)` starts with revision 4 and receives revision 3 with a different parent and fresh title. Assert revision 4 and all four placement values survive. Assert the fresh title applies. Also check revision 0, missing revision, and later explicit nulls.
- [ ] **3.2 Run the red check.** From `frontend/`, run `node --test src/utils/{sidebarPlacement,sessionTree,sidebarBlocks,railActiveSessionsTree,treeRootWindows}.test.js`. Expect failures for the new cases.
- [ ] **3.3 Switch the ancestry helper.** Return the new parent before checking `sidebar_tree_root` or `tree_detached`, then fall back to `spawned_by`. Keep missing ancestor fetch, rail, sidebar block extension, project marks, and activity on their existing paths. Keep the Orchestration tab and archive code on spawn data.
- [ ] **3.4 Share the placement store request and merge.** Add the row merge before the existing `updateSession` record update so snapshots, standard WebSocket rows, and REST use it. Send only the selected placement field through `apiFetch`. Merge via `updateSessionFromServer` with its standard request start time. Use confirmed state, with no optimistic placement or rollback. For an HTTP response received after its source was removed from the store, skip merging it. Parse the semantic error when available and use the standard localized fallback for a non-JSON or network error. Update the old pattern assertions in `SessionListItem.tree.test.js` to require this shared confirmed path.
- [ ] **3.5 Run the green checks.** From `frontend/`, run `node --test src/utils/{sidebarPlacement,sessionTree,sidebarBlocks,railActiveSessionsTree,treeRootWindows,orchestrationActivity}.test.js src/components/session/list/SessionListItem.tree.test.js`. Expect all pass.
- [ ] **3.6 Checkpoint.** If committing, use `feat(sidebar): render manual parents in the session tree`.

## Task 4: Add sidebar drop destinations to the existing session drag

**Files**

- Modify `frontend/src/composables/useSessionLinkDrag.js` and its test, `frontend/src/utils/sidebarPlacement.js` and its test, and `frontend/src/components/session/list/{SessionList,SessionListItem,SessionLinkDragGhost}.vue`.
- Extend `frontend/src/components/session/list/{SessionList.tree,SessionListItem.sessionLink,SessionListItem.touch,SessionListItem.rail,SessionListItem.tree}.test.js`. Localize new messages in the five catalogs.

**Interfaces**

- `sidebarDropEligibility(source, target, lookup): 'eligible' | 'same_parent' | 'cycle' | 'invalid'` is pure. `lookup(id)` reads loaded real sessions by ID. Treat self, a known descendant, and a known cyclic chain as `cycle`. An unknown ancestor ends the local check. The server validates the complete graph. Use the configured parent, even when the displayed parent skips a filtered row.
- `startSessionLinkDrag(session, { pointerId, pointerType, x, y, sidebarDrop })` extends the existing interface. Optional `sidebarDrop` has `root: HTMLElement`, `eligibility: (sourceId, targetId) => ReturnType<typeof sidebarDropEligibility>`, `move: (sourceId, targetId) => Promise<boolean>`, `rejectCycle: () => void`, and `exitToChat?: (dragId: number, x: number, y: number) => boolean` for Task 5. Keep the existing composer registry and `sessionLinkDrag.overSessionId` for chat consumers. Add `sessionLinkDrag.overSidebarSessionId: string | null` for row feedback.
- Export `SIDEBAR_SESSION_DROP_ATTR = 'data-sidebar-session-drop'` from the drag composable. The start and end events carry the same `detail.dragId: number` for that gesture. The start also carries `detail.sidebarGrouping: boolean`. Keep `detail.inserted` on end and add `detail.grouped: boolean`.

- [ ] **4.1 Add failing drag and target cases.**
  - Extend the EventTarget harness in `useSessionLinkDrag.test.js`. A mouse and a touch release on a sidebar row call its move once. This works without a composer. A chat drop calls the existing insert once. Release on an ineligible row, outside the view, after Escape, or after touch cancel calls neither.
  - `test('release rechecks the node at the release coordinates', ...)` replaces the row at the final point, simulates a move missing before release, and expects the current valid ID or no action. A group callback rejection cleans up and emits an end event. The chat case still ends with `inserted: true`.
  - `test('visible ancestor differs from configured direct parent', ...)` asserts the visible ancestor is eligible, even if it matches the row rendered above the source. Assert that an actual same-parent drop is a no-op, a spawner restoration can proceed, and a known descendant returns `cycle`. Add a release case that calls `rejectCycle` once without calling `move` or inserting a link.
  - Extend the row wiring tests to pin chat-only mode during search, eligibility on cross-filter rows, existing long-press-without-motion multi-select, and absence of sidebar drop targets in rail previews. Verify sidebar drop feedback depends on the current row ID, including after reuse.
  - `test('superseded drop reports no success', ...)` holds the PATCH response, merges a newer WebSocket placement to a different target, then resolves the response. Assert the newer parent remains and the older drop reports no successful group or toast.

- [ ] **4.2 Run the red check.** From `frontend/`, run `node --test src/composables/useSessionLinkDrag.test.js src/utils/sidebarPlacement.test.js src/components/session/list/{SessionList.tree,SessionListItem.sessionLink,SessionListItem.touch,SessionListItem.rail,SessionListItem.tree}.test.js`. Expect failures limited to the new behavior.
- [ ] **4.3 Extend the existing drag controller.** Check the release coordinates using both `PointerEvent` and `changedTouches`. Resolve the row beneath the pointer within the registered list root. Recheck the latest row ID and eligibility on release. Route a cycle to `rejectCycle` and show `backend.sessions.sidebar_placement_cycle` through the localized toast. Leave the eligible highlight off that row. Only one destination handles a release. Keep the existing travel threshold, click suppression, Escape, cancellation, and iframe handling. Clean up before awaiting any write and use a finally path for the end notification. Chat-only behavior stays available without `sidebarDrop`.
- [ ] **4.4 Connect the list and rows.** Pass the scoped drop adapter to `SessionListItem` for the interactive sidebar list only. The row gesture can arm if a chat is eligible or the sidebar tree can accept a regular source. Keep selection mode and modifiers on their existing paths. Mark regular target rows in tree mode, including pinned and active cross-filter rows. Never add selection or navigation as a side effect of a group drop. Apply a target style to the currently eligible row. Keep the existing link ghost and use a drop affordance consistent with the new destination.
- [ ] **4.5 Wire commits and undo into the list.** `commitSidebarDrop(sourceId: string, targetId: string): Promise<boolean>` uses the current source project and calls `setSessionSidebarParent`. After the merge, confirm that `liveSource && treeParentId(liveSource) === targetId`. Otherwise end the gesture without success feedback. If the confirmed link has no direct edge in the current projection, show `session.list.sidebarPlacementSaved` (“Session grouped.”). Use `tree.nodes.get(sourceId)?.parentId` for that feedback only. Surface failures via the existing toast and semantic errors, with `session.list.sidebarPlacementFailed` (“Could not update the session group.”) as fallback. The list menu offers `session.list.removeSidebarParent` (“Remove manual parent”) for a manual parent or visual root fallback. Use `setSessionSidebarParent(…, null)`. Keep detach and reattach available for spawned sessions, with feedback on refusal. Translate all new messages.
- [ ] **4.6 Run the green checks.** Repeat 4.2. Run `npm run lint:i18n` from `frontend/` and check for no new violations. Expect the targeted tests to pass.
- [ ] **4.7 Checkpoint.** If committing, use `feat(sidebar): group sessions with the existing drag gesture`.

## Task 5: Keep both destinations reachable on narrow layouts

**Files**

- Modify `frontend/src/views/ProjectView.vue`, `frontend/src/composables/useSessionLinkDrag.js`, and `frontend/src/components/session/list/{SessionList,SessionListItem}.vue`.
- Extend `frontend/src/composables/useSessionLinkDrag.test.js` and `frontend/src/components/session/list/{SessionListItem.touch,SessionListItem.sessionLink}.test.js`. Add `frontend/src/views/ProjectView.sidebarDrag.test.js` for event and drawer handoff coverage.

**Interfaces**

- Supply `exitToChat(dragId: number, x: number, y: number): boolean` from the narrow drawer to the scope adapter while groups are available. The callback returns whether that gesture closed the drawer. It acts only during a grouping drag and only when the current composer belongs to a different session from the source.
- Extend the drag options with `releaseScrollPin?: () => void`. The source row supplies an idempotent callback tied to its exact touch pin. The controller calls it on finish, cancellation, and a successful chat handoff, before any async drop action settles.
- Keep the checkbox and `syncSidebarState()` as the source of drawer open state. Associate any drag-led close with its `dragId`. An end event from an earlier gesture cannot reopen the drawer for a newer gesture.

- [ ] **5.1 Add failing narrow-layout cases.** A grouping drag starts with the drawer open and can finish on a row. A drag moving beyond the chat-facing edge with an eligible composer closes the drawer once. Test a release that first crosses the edge at pointer-up while the backdrop still intercepts hit tests. Assert a single chat insertion after the render flush. Assert that an earlier drag's delayed end cannot reopen a newer drag's drawer. Canceling or missing after a drag-led close reopens the drawer. Flat or search mode keeps the current chat-only start behavior. Leaving the drawer keeps it open when no composer is present or the composer is the source. Assert stable rows during a vertical touch drag and restoration of scroll state on release, Escape, and touch cancel.
- [ ] **5.2 Run the red check.** From `frontend/`, run `node --test src/composables/useSessionLinkDrag.test.js src/views/ProjectView.sidebarDrag.test.js src/components/session/list/{SessionListItem.touch,SessionListItem.sessionLink}.test.js`. Expect the new handoff cases to fail.
- [ ] **5.3 Implement the narrow drawer handoff.** Keep it open for a grouping drag. Check its visible bounds and the existing minimum travel on move and release before crossing its right edge requests the chat. Disable pointer interception by the drawer and veil during a drag-led close, including while they animate. When a close and release occur before the drawer render flush, await Vue `nextTick()` and confirm the same gesture still owns the release before hit testing. Keep one pending release per gesture. Keep the long-press scroll pin through the vertical grouping drag. Release it at pointer end, cancel, or chat handoff. Bind cleanup to that gesture so a delayed result cannot release a newer pin. Restore the drawer only if the matching gesture closed it and no chat received the link. A sidebar drop leaves the drawer open.
- [ ] **5.4 Run automated verification.** Repeat 5.2. Run `npm test` from `frontend/`. Run `uv run pytest tests/test_sidebar_placement.py tests/test_tree_detached_update.py tests/test_tree_detached_cli.py tests/test_archive_hidden_descendants.py tests/test_mutation_fresh_row.py -q` from the repo root. Expect no failures from the feature.
- [ ] **5.5 Validate the integrated path in an available dev instance.** Use synthetic or disposable sessions. At desktop and mobile widths, drag to a row and to a chat with the same gesture. Check cancellation, no chat open, search, a cross-project link, and an active descendant under two collapsed ancestors. Open two clients and verify that a confirmed move and undo appear in both. Open the spawner's archive dialog after a manual move and verify the existing membership. An instance needs the migration and current backend. If it is unavailable, complete the automated checks and record browser validation as pending until the user authorizes the required operation.
- [ ] **5.6 Checkpoint.** If committing, use `fix(sidebar): keep chat and grouping reachable on mobile`. Report automated results and any pending browser check.
