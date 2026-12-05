# Session move destination picker implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a user create a project, create a worktree or choose an existing disk worktree while moving a saved session.

**Architecture:** Share the New session dropdown. Its caller owns the trigger and the outcome. The move controller validates the returned project ID through the existing targets and preview requests. Only an explicit move confirmation starts the operation.

**Tech stack:** Vue 3, Pinia, Web Awesome, vue-i18n, Django, Channels, Node test runner and pytest.

**Spec:** [Create a destination while moving a session](2026-12-05-session-move-destination-picker-design.md). The [session move design](2026-12-04-session-move-dialog-design.md) defines the existing confirmation and recovery behavior.

## Global constraints

- Keep the sidebar entry, the saved session and its route. New session keeps its existing navigation, trust flow and archived-project setting.
- Keep project creation and move confirmation independent. Canceling a move leaves a successfully created destination available.
- Use the existing creation dialogs and endpoints. Use the existing move preview, trust fields, held sends, receipts, watcher confirmation and success toast.
- Localize all new UI text in `en`, `de`, `es`, `fr` and `pt-BR`. Follow the existing project and worktree vocabulary in each catalog.
- Run shell commands from this worktree. Each task ends with one scoped commit. Stage only that task’s files. Include a body and the current model trailer per `AGENTS.md`.

## Review focus

- A repository with no eligible children can host its first worktree. An unavailable unnamed parent can still group children (tasks 1–2).
- An archived disk worktree can become unarchived through adoption. Exclude known-ineligible rows before offering adoption (task 3).
- The user selects B while A’s validation is in flight. Late replies must preserve B’s trust draft (task 4).
- Escape, source changes and reopening the same session can race with a successful child POST. Preserve the project and the current focus (tasks 4–5).
- Web Awesome manages menu focus and native dialogs. Check the trailing action, Escape and separate form submissions in a real browser (tasks 2 and 5).

## File map and execution order

1. Extend the private targets response in `src/twicc/core/services/session_move_targets.py` and `session_move_socket.py`.
2. Extend `frontend/src/components/project/sessionMoveOptions.js`, `NewSessionProjectPicker.vue` and `WorktreeButton.vue`. Retain one menu template for both callers.
3. Give `frontend/src/components/project/WorktreeDialog.vue` and the existing worktree GET in `src/twicc/views.py` a destination context. Reuse the existing creation forms.
4. Give `frontend/src/composables/useSessionMove.js` ownership of child selection, validation and retry.
5. Connect these interfaces in `frontend/src/components/session/SessionMoveDialog.vue`. Test with the production components in the existing browser fixture.

Execute in this order. Tasks 2–4 expose independently testable interfaces. Task 5 connects them. Keep `ProjectTargetSelect.vue` and its users in the peer and share flows.

### Task 1. List usable worktree parents separately from destinations

**Files:** Modify `src/twicc/core/services/session_move_targets.py`, `src/twicc/core/services/session_move_socket.py`, `tests/test_session_move_targets.py` and `tests/test_session_move_socket.py`.

**Interface:** Extend `MoveTargets` with `worktree_parent_ids: tuple[str, ...]`. Include `worktree_parent_ids: string[]` in a successful private `phase: "targets"` reply. Keep the existing meaning of `target_ids`, including source exclusion and provider-specific canonical IDs.

- [ ] Add a parametrized service test with real temporary repository metadata. Include a Git source with no children, a non-Git directory, a linked child, an archived parent and a missing parent directory with a valid child. Add socket assertions for both arrays. For the source-only fixture assert:

  ```python
  assert result.target_ids == ()
  assert result.worktree_parent_ids == (source.pk,)
  ```

- [ ] Run `uv run pytest -q tests/test_session_move_targets.py tests/test_session_move_socket.py`. Expect the new field assertions to fail.
- [ ] Build both lists in the targets lookup after the existing saved-session eligibility check. Include unarchived, non-stale, top-level projects with an existing directory and a usable Git repository as hosts. Include the source in **this** list. Use bulk row reads and offload filesystem checks as the existing target code does. Use `resolve_git_from_path(..., use_cache=False)` for live Git detection. Check that the resolved root matches the root the worktree endpoint would use when a cached `git_root` exists. A host need not itself have a provider-compatible destination ID. Preserve valid children of unavailable parents.
- [ ] Serialize the new IDs alongside `target_ids`. Keep `require_move_target()` and the move submission checks intact. Repeat the test command. Expect all tests to pass, including source rejection at submission.
- [ ] Commit as `feat(session-move): list repositories that can host worktrees`.

### Task 2. Add move scope to the shared dropdown

**Files:** Modify `frontend/src/components/project/{NewSessionProjectPicker.vue,WorktreeButton.vue,sessionMoveOptions.js,NewSessionProjectPicker.test.js,sessionMoveOptions.test.js,projectActivityUi.test.js}`. Add move-action copy to `frontend/src/i18n/locales/{en,de,es,fr,pt-BR}.json`.

**Interfaces:**

- Append `hostIds = []` to `moveProjectOptions(projectsById, targetIds, compareProjects, hostIds)`. Return the existing three fields plus `worktreeParentIds: Set<string>`. Union eligible hosts into the parent rows. Mark every parent outside the selectable targets as nonselectable.
- Add optional `moveOptions` and `moveWorkspace` props to `NewSessionProjectPicker`. A non-null `moveOptions` selects move mode. Its shape is the return value above. The caller passes its active workspace or null. Preserve `#trigger`, forwarded dropdown attributes, deferred body mounting and `select-project(id)`.
- In move mode emit `create-project()` or `create-worktree(parentProject)`. The move dialog hosts its children. The default mode keeps the existing teleported dialogs and emits `select-project(project.id)` on success.

- [ ] Extend the existing picker tests with both modes. Keep workspace/activity order, badges, directory hierarchy and expand/collapse coverage. Assert the following independently:

  ```js
  assert.deepEqual(options.disabledProjectIds, new Set(['source', 'missing-parent']))
  assert.deepEqual(options.worktreeParentIds, new Set(['source']))
  assert.deepEqual(options.onlyWorktreeIds, new Set(['sibling']))
  assert.deepEqual(emitted, [['create-worktree', sourceProject]])
  ```

  Use separate cases for a current worktree with an eligible parent, zero targets with an eligible source, and zero projects. Include duplicate directory paths and a null-directory unnamed parent. Check the count after filtering children. Test the divider and plus action in each named/tree and workspace/other section.
- [ ] Run `cd frontend && node --test src/components/project/{NewSessionProjectPicker,sessionMoveOptions,projectActivityUi}.test.js`. Expect missing host rows and creation events.
- [ ] In move mode build each workspace section from the supplied parent rows. Use the caller’s workspace, including workspace routes. Apply the existing workspace priority and visible-ID ordering. Use `getWorktreesOf(id)` intersected with `onlyWorktreeIds`. Return unnamed parents omitted by the directory trie to the flat part of their section, as `ProjectSelectOptions.vue` does. Apply current local archived/stale checks to destinations and hosts; retain grouping-only parents. Render one divider between New project and the first visible list section.
- [ ] Render the trailing branch-plus control only for permitted hosts in move mode. Make its label available to assistive technology. Accept a move context on `WorktreeButton` so live host eligibility can show the action even if the cached `git_root` is empty. Preserve New session’s non-Git recheck. Keep grouping-only rows with no action inert. On a host-only row keep the trailing control operable and reject row selection in the handler. A disabled Web Awesome item disables its descendants.
- [ ] Keep ordinary Enter/Space on a selectable row. Give the user a keyboard route to the trailing button, e.g. ArrowRight on a repository row focuses the button, ArrowLeft returns to the row. Scope that handling to this widget and show the button’s focus. Enter/Space on the button and a touch on its hit area emit exactly one action. Prevent the dropdown’s document key handler and native row selection from also acting. Keep normal Up/Down, expansion and Escape. Close the dropdown before opening either child, accounting for Web Awesome restoring focus after `wa-select`. Use a visible external label or accessible description for the action and its keyboard path.
- [ ] Update SFC test harness props without weakening the new-session defaults. Repeat the Node command plus `node --test src/styles/hasStateClasses.test.js src/composables/useNewSessionCreation.test.js` from `frontend`. Expect green tests, including the split-button corner and teleported-dialog assertions.
- [ ] Commit as `feat(project-picker): share the project menu with session moves`.

### Task 3. Adapt the worktree dialog to choosing a destination

**Files:** Modify `frontend/src/components/project/WorktreeDialog.vue`, `src/twicc/views.py`, `src/twicc/core/services/worktree_creation.py` and the five locale JSON files above. Create `frontend/src/components/project/WorktreeDialog.move.test.js` and `tests/test_session_move_disk_worktrees.py`.

**Interface:** Add optional props `moveSessionId: string` and `canUseDiskWorktree(wt): boolean`. A move requests `GET /api/projects/<parent>/worktrees/?move_session_id=<session>`. Its worktree create/adopt POSTs include `move_session_id` in the body. Keep the ordinary requests, `open(parentProject)` and `resolved(project)`. The move GET adds `canonical_path`, `registration_id` (the ID adoption would use) and nullable `destination_id` (an already eligible project).

- [ ] Mount the dialog with a known eligible row, the source, an archived row, an ineligible registered row, an unusable row and a usable unregistered row. Verify rendered options, empty state and footer state. Verify these outcomes with recorded HTTP calls:

  ```js
  assert.deepEqual(visiblePaths, ['/eligible', '/unregistered'])
  assert.deepEqual(adoptBodies, [{ path: '/unregistered', move_session_id: 'saved' }])
  assert.equal(emittedProject.id, returnedProject.id)
  ```

  Revoke eligibility after selecting a known row. Also register a previously unknown row as archived before choosing it. Expect zero adoption requests. In default mode retain the current choices and Open session action.
- [ ] Test the move GET with a Claude source under a long or non-BMP path, a symlink to its directory and two paths sharing one registration ID (`foo-bar` and `foo_bar`). Exclude the current directory and any row whose registration ID belongs to another directory. Test an archived match, an eligible registered worktree with a provider-specific ID, and a truly unregistered worktree. Check ordinary GET output separately.
- [ ] Between move GET and adoption POST, insert an archived registration or one for a different directory with the same ID. Expect a localized conflict and unchanged directory, parent and archive status. Repeat with an eligible registration for the chosen directory. Expect its exact ID without a second registration. Exercise the same ID collision between Git creation and project registration.
- [ ] Run `uv run pytest -q tests/test_session_move_disk_worktrees.py` and `cd frontend && node --test src/components/project/WorktreeDialog.move.test.js`. Expect missing move fields and incorrect choices.
- [ ] For the optional query, apply the move socket’s visible saved-session gate. Use task 1’s fresh targets and require the requested host in its parent IDs. Return a localized error for rejected lookups. Resolve registered project directories and Git worktree paths on the server. Bulk-read project IDs and directories once for this list. Omit unusable rows, the source by ID or canonical directory, and ID collisions. For known directories require the exact provider ID in the eligible target list. Treat a registered but ineligible entry as known even when its directory is missing. A row is new only when neither its directory nor its registration/provider IDs identify a project. Return the existing eligible ID when present. Keep the Git listing order.
- [ ] Use one filtered list for move options, empty state, selection and the footer handler. Recheck the live source, targets and store at activation. Include registrations received after the GET by checking `registration_id` and the row’s directory. If already eligible, emit the exact existing project from the store. A truly new disk row uses the existing adoption POST and store upsert. If its registration changes while open, require a fresh eligible match or reload the list. Keep the ordinary dialog’s adoption path intact.
- [ ] In move-mode POSTs verify the saved session and host before starting work. Pass this context to the shared registration step. Under its existing DB write lock, check for an occupied ID or directory alias and register in one transaction. Reuse an occupied row only when it represents the chosen canonical path and is still an eligible destination for this session. Reject conflicts before any relink or unarchive. Skip `_unarchive_if_needed` in move mode. Reuse the normal registration broadcasts after commit. Keep Git commands outside the lock. A conflict after Git creation leaves the worktree on disk; report that outcome in the child. After an adoption conflict refresh the disk list before another attempt. The ordinary New session and CLI paths keep their current behavior.
- [ ] Use move-specific text for the subtitle, existing tab hint, empty state and selection button. Check the tooltip, accessible name and create button. Call `maybeAutoShow('worktrees')` only in the default context: its first-use instructions open a draft session. With fresh help preferences, assert the worktree form stays on top for Move and the usual help still opens for New session. Localize new messages in all five catalogs. Check that creation and adoption errors remain in the child.
- [ ] Repeat both new test commands plus `node --test src/components/message/dialogMessages.locale.test.js` and `npm run lint:i18n` from `frontend`. Expect passing tests and zero lint errors.
- [ ] Commit as `feat(worktrees): choose a worktree for a session move`.

### Task 4. Validate a created destination in its original move

**Files:** Modify `frontend/src/composables/useSessionMove.js` and `frontend/src/composables/useSessionMove.test.js`.

**Interface:** Expose `canCreateDestination`, `beginCreation(): string | null`, `cancelCreation(token)`, `resolveCreation(token, projectId)` and `retryCreatedDestination()`. Expose the active child token, worktree parent IDs and retryable created ID in reactive state. Keep them in memory. An operation receipt still means the user confirmed a move.

- [ ] Add controller tests using the existing `setup()`, `targets()`, `reply(body, request)` and `previewFrame()` helpers. Record each request before releasing its reply. Cover success, empty targets, failed refresh, absent target, failed preview, reconnect and retry. A successful child result first requests targets. Only an eligible exact ID requests preview. Only a fresh preview permits submission under the normal trust rules.

  ```js
  const token = move.beginCreation()
  move.resolveCreation(token, 'created')
  const validation = sent.at(-1)
  assert.equal(validation.type, 'session_move_targets')
  move.selectDestination('b')
  reply(previewFrame({ destination_id: 'b', allows_edit: true }))
  move.state.choice = 'untrusted'
  reply({ phase: 'targets', source_id: 'src', target_ids: ['created'] }, validation)
  assert.equal(move.state.destination, 'b')
  assert.equal(move.state.choice, 'untrusted')
  ```

  Repeat with A’s **preview** arriving after B’s. Test cancel/reopen the same session, another session, source change via watcher and via targets response, duplicate result, and a late success after child cancellation. Disconnect *during* a child POST, deliver HTTP success, then reconnect. Expect targets followed by preview of the same ID. Repeat with explicit dismissal while offline and expect neither selection nor preview. Assert frame counts. No case may emit `start` from creation or retry.
- [ ] Run `cd frontend && node --test src/composables/useSessionMove.test.js`. Expect the creation methods to be missing.
- [ ] Record successful target discovery for the current dialog/source, including an empty reply. Starting a child requires this evidence, a visible chooser and no held-send release or active operation. Retire discovery evidence on disconnect, source changes, recovery, terminal session errors and dismissal. Distinguish an offline transport from a known ineligible session. Keep an existing child’s ownership during a transient disconnect. Its HTTP success may set a pending ID while offline. Only fresh targets can advance it to preview. Keep ordinary move and recovery actions available under their existing rules.
- [ ] Allocate a fresh token on each child opening. Opening or canceling a child over a ready preview preserves destination, preview ID, choice and propagation. Canceling it sends no targets request. A newer child or ordinary choice invalidates the previous automatic selection. On child success consume its token once, remember its returned ID, invalidate the old preview and native challenge, and issue a correlated targets request. Keep the last known eligible alternatives usable while this refresh is pending.
- [ ] Use the controller’s request ID checks for targets and preview replies. Only a reply for the current lookup and source can populate the intended destination. Intersect the new list with `isEligible(id)` before calling the normal preview path. Keep the pending ID through its preview so an absent ID, failed request or rejected preview yields a localized error and a retry of the same ID. Guard invalid-target failures against automatic retry loops. A manual selection immediately supersedes the pending ID and its requests. Reuse `applyHeld` on accepted target replies and keep release bookkeeping independent.
- [ ] Clear child/pending intent on move close, source change, submission and operation recovery. If targets reveal a different source, update the source badge and clear the selection. A transient disconnect drops socket-bound lookup IDs. Retain the successful child’s ID for revalidation on the same invocation/source after reconnect. Never persist an intent across dialog invocations. Keep source change and receipt recovery ahead of the created-ID path. Tests must cover `awaiting_observation` returned to a targets lookup.
- [ ] Repeat the controller tests. Expect previous recovery, challenge, release and held-send cases to pass as well as the new races.
- [ ] Commit as `feat(session-move): revalidate created destinations before preview`.

### Task 5. Connect the dialogs and verify both workflows

**Files:** Modify `frontend/src/components/session/{SessionMoveDialog.vue,SessionMoveDialog.flow.test.js}`, `frontend/src/components/project/{ProjectEditDialog.vue,WorktreeDialog.vue}`, `frontend/src/composables/useSessionMove.test.js` (mounted dialog import map), `frontend/tests/browser/sessionMoveDialog.js` and the five locale JSON files. Use the existing `frontend/tests/browser/sessionMoveDialog.html` entry.

**Interfaces:** Render the task 2 picker with its own destination trigger. Mount a fresh child per token. Use task 3 for disk options and task 4 for all selection effects. The child emits success before calling its own `close()`.

- [ ] Extend the mounted move tests for New project with no targets, source-only Git host, child creation errors, successful return, Escape with a trust draft, and retry after validation failure. Simulate a child that delivers success after dismissal or after another invocation has opened. Assert:

  ```js
  assert.equal(move.state.destination, exactReturnedId)
  assert.equal(submit().props.disabled, true) // before the preview reply
  assert.equal(sent.filter(f => f.type === 'session_move_start').length, 0)
  ```

  In a separate gated-state case remove eligibility while a child is open. It must not choose a destination. Cover stale/hybrid sessions, disabled providers, a release, a waiting move and recovery. Confirm ordinary target selection still starts the existing busy or immediate flow only on form submit.
- [ ] Run `cd frontend && node --test src/components/session/SessionMoveDialog.flow.test.js src/composables/useSessionMove.test.js`. Expect the new picker/child interactions to fail with the existing select.
- [ ] Extract the existing `showMoveEntry` row predicate into `frontend/src/utils/sessionMoveEligibility.js`. Use it in `frontend/src/components/session/list/SessionListItem.vue` and the move dialog, preserving the sidebar’s disabled hybrid entry. Gate move creation on the current store row, provider availability, non-hybrid mode and the controller gate. On confirmed loss of eligibility invalidate the child and pending choice. Supply the actual workspace and move options. Render the prompt, then the selected badge and directory. Enable New project with zero targets after successful discovery. Offer Retry and another eligible choice on created-ID validation failure. Distinguish initial loading/offline from validation that permits choosing B. Keep held-send controls and native trust challenge alternatives usable.
- [ ] Mount each move child as a sibling dialog teleported to `body`, outside the move form. Capture the token in the per-instance callbacks. Expose scoped hide and after-hide events from the child dialogs. A canceled close retires the token immediately. A successful close preserves its pending validation. Destroy only the closing instance; late HTTP success still updates the project store. A source change, confirmed ineligibility or parent dismissal closes the child. Network loss alone preserves an already open child. Retain input on creation errors. Pass the session ID and live disk predicate from task 3. On the move instance of `ProjectEditDialog`, set a new optional `showIntroHelp` prop to false. Its default stays true. In a fresh profile verify that opening either move child puts its form on top.
- [ ] After the dropdown closes, establish a return-focus target inside the move dialog before opening the child. Web Awesome captures `document.activeElement` on show and schedules focus restoration after close with `setTimeout`. Use a per-child, programmatically focusable return target. Remove it on the child’s own after-hide before that timer runs. Restore the actual destination trigger only for the current interaction. Test focus after this deferred turn and after a superseding choice. Keep focus inside nested directory pickers/help while open. Use `type="button"` for picker actions and explicit form associations for submissions. Keep creation out of `useNewSessionCreation`.
- [ ] Update the fixture’s `verifyBusyMove()` at the same time as replacing the select. Register the child controls the fixture uses. Stub the real creation, branches, worktrees, adoption and form validation requests. Use deferred replies for race tests. Exercise real controls in a fresh browser profile at the worktree Vite origin, path `/tests/browser/sessionMoveDialog.html`. Add callable fixture scenarios below. Each must return successfully or throw a specific failed assertion.

  | Browser check | Expected observation |
  |---|---|
  | `verifyBusyMove()` | Keyboard expands the filtered group and selects the worktree. Busy submit, watcher confirmation and one success toast still work. |
  | `verifyCreateProject()` | Empty list → New project → create → exact ID, directory and trust preview. Cancel move. Store contains the new project; route and source session are unchanged. |
  | `verifyCreateWorktree()` | On a source with no children, touch the trailing action, then create. Only explicit confirmation starts one move to that worktree. |
  | `verifyAdoptWorktree()` | Offer a usable unknown disk row. Adoption returns an ID. Delay targets, retry validation, confirm one adoption POST and a preview for that ID. |
  | `verifyChildFocus()` | With unsaved trust choices, reach the trailing button by keyboard. Open the child, then Escape. Focus returns to the move trigger and the next key opens the picker. Child errors retain focus; a stale result cannot steal it. |
  | `verifySupersededChoice()` | Hold A’s validation. Select B and edit its trust. Release A’s reply. B, its trust draft and current focus stay intact. |

  Run each in a fresh fixture page. For trusted Escape, keyboard and touch, split fixture setup/assertions from input. Use a browser driver or the actual device to send native input, then run the assertions. Check focus after Web Awesome’s deferred restoration and after a superseding interaction. Test both row actions at a narrow viewport. Exercise the New session entry in an existing view with ordinary selection, project creation, new worktree and existing worktree. Each success must yield its usual single new-session action.
- [ ] Run `uv run pytest -q tests/test_session_move_targets.py tests/test_session_move_socket.py tests/test_session_move_flow.py tests/test_session_move_disk_worktrees.py`. From `frontend`, run `npm test`, `npm run lint:i18n` and `npm run build`. Expect green suites, zero lint errors and a successful build. Use this checkout’s dependencies. To serve only the mock browser fixture, run `npm run dev -- --host 127.0.0.1 --port 0` from `frontend` and use the printed origin. Record browser outcomes separately from Node results.
- [ ] Commit as `feat(session-move): create a destination from the move dialog`. Verify the staged paths before each commit and leave unrelated files, including local probes, untouched.
