# Remove ephemeral sessions — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for
> tracking.

**Goal:** remove the ephemeral session feature completely, with no change to any other behaviour.

**Architecture:** the removal runs from the tests inward. First the generic tests are moved out of the
feature files and the convenience tests switch to normal agents, so that the kept behaviour has a
test before any code goes. Then the frontend goes (it is the only producer of interface-path
ephemeral sends), then the backend surfaces, the creation path, the runtime branches, and last the
creation-claim registry is reduced and renamed. Every task leaves both suites green.

**Tech stack:** Django 6 ASGI, Channels, pytest; Vue 3, Pinia, `node --test`; Typer CLI; IndexedDB.

**Spec:** `docs/plans/2026-12-07-remove-ephemeral-sessions-design.md` (cited as "spec §N" / "spec Dn").
Read it before any task. It holds the decisions, the regression contract (spec §6) and the test rules
(spec §7). This plan does not repeat them.

## Global constraints

- Checkout: `/home/twidi/dev/twicc-poc/.worktrees/feature-remove-ephemeral-and-hybrid`. Prefix every
  command with `cd <checkout> && `. Never touch the main checkout.
- Heavy commands run under a memory cap:
  `timeout -k 5 <seconds> systemd-run --user --scope --quiet -p MemoryMax=4G -p MemorySwapMax=0 -- <command>`;
  only the full backend suite uses `MemoryMax=6G` (the baseline run needs it). No large regex
  repetition (`{0,N}` with a big N) on a big corpus. Never `assert.deepEqual` on DOM nodes, Vue
  instances or stores.
- Backend suite: `uv run pytest -q` (about 11 minutes; use a 1300 s timeout). Frontend suite:
  `cd frontend && npm test`.
- Baseline on `cf69e3302`: backend 20013 passed / 186 skipped; frontend 7013 passed. Every drop in the
  pass count must be a deleted feature-only test or a test that moved (spec §10.2). Each task reports
  its counts.
- Python: `uv run …` only; `orjson`, never `json`; lint with `uvx ruff check .`.
- Never edit `docs/plans/` (except this plan and the spec), `docs/archives/`, `frontend/public/whats-new/`
  or a dated CHANGELOG section. No CHANGELOG entry.
- Git: `git add` file by file (never `-A` / `.`); Conventional Commit, lowercase summary, a body, and the
  trailer `Co-Authored-By: Claude <model name> <noreply@anthropic.com>`. Never `git stash`,
  `git checkout -- <path>`, `git restore`, `git reset --hard`, `git clean`.
- Do not run `npm install`/`npm ci`, `migrate`, or `uv add`. Do not restart the main servers.
- i18n: every key change touches the 5 catalogs `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`;
  translations follow `docs/i18n-glossary.md` ("ephemeral session" = éphémère / efímera / flüchtig /
  efêmera).
- i18n keys: each task deletes, in the 5 catalogs, every key whose last reader it removes (reader check
  with `git grep -n "<key>" -- src frontend/src ':!frontend/src/i18n/locales/*'`), never before. The tasks name the known keys.
- After any catalog change: `cd frontend && npm run lint:i18n && npm run i18n:android:check` must pass
  (only the keys selected in `android/i18n/messages.json` are fingerprinted for Android).
- The registry default is `ephemeral=True` (`Admission.ephemeral`, `reserve(...)` in
  `src/twicc/agent/ephemeral.py`) until Task 13b flips it to `False`. Until then, every `reserve(...)`
  call that creates a normal claim keeps its explicit `ephemeral=False`.
- Non-HMR bundles: after an edit under `frontend/src/share-session/` (or the other bundles listed in
  `CLAUDE.md`), run `cd frontend && npm run build`.
- Hybrid stays fully functional (spec §9). Do not touch `PlanTarget.hybrid`,
  `PendingSessionAttributes.hybrid`, `allow_hybrid`, `payload.hybrid` or any `hybrid/` file.

## Review focus

Conditions no task's own tests exercise by default, most likely first. Each line names the task that
adds its test.

1. A browser that upgrades with an unsent ephemeral draft whose last send failed: after reload the
   draft is a normal draft, its failed bubble and text are still there, and a Retry payload has no
   `ephemeral` key (Task 8, test `a kept draft keeps its flagged failed send`).
2. `--wait-reply` on a normal creation after the wait-loop rewrite: the poll loop sleeps between polls
   and still returns `replied` (Task 10, test `test_wait_loop_sleeps_between_polls`).
3. A stale tab sends `send_message` with `ephemeral: true` for a draft id: refused with
   `ephemeral_removed`, and no claim, stash, folder or row is left (Task 11, test
   `test_ws_ephemeral_send_is_refused_before_any_reservation`).
4. A Codex creation after the runtime collapse: the thread starts non-ephemeral, MCP config is not
   stripped, stderr logging is attached (Task 13, covered by the rewritten opt-in runtime test of
   Task 2, run again in Task 13).
5. `twicc settings set ephemeralExplainerSeen true` and a stale tab patch with that key: both refused or
   dropped, `settings.json` never regains it (Task 9).

---

### Task 1: Salvage the generic tests of the feature-only backend files

Move every generic test out of the files that later tasks delete, so that spec §6 keeps its tests. The
tests still run against today's code (the registry is still `twicc.agent.ephemeral`).

**Files:**
- Create: `tests/test_creation_claims.py` (registry contract, spec §6.1-§6.4)
- Create: `tests/test_hidden_constraints.py` (§6.5; today only ephemeral files test
  `validate_hidden_constraints`), `tests/test_clamped_permission_docs.py` (§6.15),
  `tests/test_codex_factory_transport.py` (§6.17)
- Modify: `tests/test_projectless_creation.py` (§6.6, §6.7, §6.16), `tests/test_codex_ws_responses.py`
  (§6.8), `tests/test_cli_session_wait.py` (§6.9 cursor validation), `tests/test_cli_stop_batch.py`
  (§6.9 found-session stop).

Sources (line numbers on `cf69e3302`; re-find by test name):

| Source test | Contract | Adaptation |
|---|---|---|
| `test_ephemeral_lifecycle.py` `test_registry_owns_ids_until_shutdown_and_releases_persistent_collision` | §6.1 | Keep the claim part with `ephemeral=False` admissions; drop `is_known` asserts. New asserts: a second `reserve` of a pending id raises `agent_starting`; `bind` refuses a canonical id owned by another pending admission; `settle` of an unregistered normal admission releases it (a new `reserve` of the same id succeeds); `release` of a provisional collision frees both the draft id and the canonical id. |
| `test_ephemeral_lifecycle.py` `test_start_failure_drains_buffers_and_settles_admission` (`factory`, `bind`, `start`, `cancel`) | §6.1 | Normal admissions. At each stage: `_claims` is empty after the failure, and a new `reserve` of the draft id succeeds. Keep the pending-buffer drain assert only for the normal path. |
| `test_ephemeral_lifecycle.py` `test_shutdown_drains_ephemeral_tasks_and_clears_only_its_provider` | §6.1 | Normal claims on two providers; `clear("claude_code")` keeps the Codex claim. |
| `test_ephemeral_providers.py` `test_provider_send_refuses_ephemeral_before_runtime_work` | §6.1 | Both managers: `send_to_session` on a pending normal creation id raises `agent_starting` before any runtime work (no agent built, no attachment commit). |
| `test_ephemeral_lifecycle.py` `test_normal_running_claim_blocks_creation_but_allows_followup_until_dead` | §6.1 | Drop the final `second.ephemeral` assert; a re-reservation after `agent_ended` succeeds. |
| `test_ephemeral_lifecycle.py` `test_direct_normal_factory_claim_blocks_other_provider_ephemeral_start` | §6.1 | The second start is a normal start on the other provider; still `agent_starting`. |
| `test_ephemeral_creation.py` `test_normal_creation_claim_prevents_ephemeral_factory_and_buffer_collision` | §6.1 (stash unchanged) | Second payload is a normal Codex creation. |
| `test_ephemeral_ws.py` `test_ws_reserves_before_lookup_and_settles_failed_validation` | §6.3 | Normal payload; assert the claim is in `_claims` during lookup, gone after. |
| `test_ephemeral_ws.py` `test_snapshot_refreshes_agents_and_includes_unbound_admission` | §6.4 | Keep agents and `active_crons` asserts; drop `extra.ephemeral` and `ephemeral_starting`. |
| `test_ephemeral_ws.py` `test_ws_normal_followup_does_not_conflict_with_registered_normal_claim` | §6.1 | As is. |
| `test_ephemeral_providers.py` `test_codex_normal_command_forwards_its_admission` | §6.1 | Drop the `_check_ephemeral_readonly` patch. |
| `test_ephemeral_providers.py` `test_codex_factory_cancellation_closes_initialized_transport` | §6.17 | Use a normal factory; cancel at an awaited request after `initialize` that the normal path makes (find it in `providers/codex/agent/manager.py` factory). Also a failure variant. |
| `test_ephemeral_agent_runs.py` `test_hidden_rule_messages_follow_the_flag` (`--hidden` case) | §6.5 | `--hidden` case only, exact messages and codes. |
| `test_ephemeral_immediate_requests.py` `test_ws_safe_default_keeps_cancel` | §6.8 | Only the request kinds not already in `test_codex_ws_responses.py`. |
| `test_cli_ephemeral_create.py` `test_an_invalid_cursor_combination_is_still_refused_for_any_id`, `test_session_stop_on_a_found_session_submits_once` | §6.9 | As is. |
| `test_cli_ephemeral_create.py` `test_every_clamped_permission_alias_is_documented` | §6.15 | Drop `twicc-create-session/ephemeral.md` from its document list. |
| `test_projectless_ephemeral_creation.py` `test_refusal_of_a_non_string_folder` | §6.7 | Normal payload. |
| `test_projectless_ephemeral_creation.py` `test_folder_reservation_reads_the_db_through_sync_to_async` | §6.6 | Normal new-folder payload. |
| `test_projectless_ephemeral_creation.py` / `test_cli_ephemeral_create.py` case B tests | §6.16 | External caller and normal non-projectless caller each get a new folder. |
| `test_projectless_temporary_folders.py` `test_reserve_skips_rows_sessions_and_listed_names` | §6.6 | Rows and sessions part; drop the listed-name part. Add a disk-name case. |
| `tests/test_agent_ui_messages.py` (kept): `test_ephemeral_guards_keep_english_and_stable_codes_with_descriptors` | §6.1 | Split now: the creation-claim half becomes `test_creation_claim_refusal_keeps_english_and_code`. |

- [ ] **Step 1:** add each salvaged test to its target file with a neutral name. Do not delete the
  sources yet (later tasks delete whole files).
- [ ] **Step 2:** run the target files: `uv run pytest -q tests/test_creation_claims.py <other targets>`.
  Expected: all pass on today's code.
- [ ] **Step 3:** run the backend suite. Expected: baseline count plus the added tests, 0 failed.
- [ ] **Step 4:** commit `test: move the generic tests out of the ephemeral test files`.

### Task 2: Rewrite the opt-in runtime tests as normal-agent tests

Spec §6.14 and §7 first bullet.

**Files:**
- Rename + rewrite: `tests/test_ephemeral_codex_runtime.py` → `tests/test_codex_agent_runtime_integration.py`
- Rename + rewrite: `tests/test_claude_ephemeral_scenarios.py` → `tests/test_claude_agent_runtime_scenarios.py`
- Modify: `CLAUDE.md`, `AGENTS.md` (Codex real-binary list), `docs/codex-vendoring.md` (test command and the
  "ephemeral transcript boundary" sentence)

- [ ] **Step 1:** `git mv` both files; rewrite them to start **normal** agents (a real session row, a
  transcript is expected). Keep every control-path check of spec §6.14: Codex approval bridge
  (`resolve_pending_request`), image attachment that reaches the model, stop through
  `interrupt_or_kill`, error path, native subagent hold, delayed ending confirmation; Claude image,
  approval, stop, error. Drop the ephemeral-only checks (no rollout / no transcript, inherited MCP
  transports disabled). Keep the opt-in gates `TWICC_CODEX_INTEGRATION=1` / `TWICC_CLAUDE_INTEGRATION=1`
  and the local model endpoints (no account, no remote call).
- [ ] **Step 2:** run `TWICC_CODEX_INTEGRATION=1 uv run pytest -q tests/test_codex_agent_runtime_integration.py`
  and `TWICC_CLAUDE_INTEGRATION=1 uv run pytest -q tests/test_claude_agent_runtime_scenarios.py`.
  Expected: all pass. A skip is a failure of this step.
- [ ] **Step 3:** replace `tests/test_ephemeral_codex_runtime.py` in `CLAUDE.md`, `AGENTS.md` and
  `docs/codex-vendoring.md`; remove only "the ephemeral transcript boundary" from the vendoring text.
- [ ] **Step 4:** commit `test: run the real-runtime control paths on normal agents`.

### Task 3: Switch the convenience tests to normal agents (backend)

Spec §7, "Tests that build ephemeral agents only for convenience". Tests whose assertion **is**
ephemeral behaviour are not touched here (later tasks delete them with their code).

**Files:**
- Modify: `tests/test_codex_completion.py` (`make_agent(*, ephemeral=False)`: the default becomes a
  normal agent), `tests/test_claude_completion.py` (`make_agent(*, ephemeral=False)`: new keyword, default
  normal), the feature-only files that relied on the old defaults (`tests/test_ephemeral_providers.py`
  passes `ephemeral=True` explicitly until Task 13 deletes it; the parameter itself goes in Task 13b),
  and every
  kept test file that then fails or that passes `ephemeral=True` / sets `agent.ephemeral = True` for
  convenience. Sweep: `git grep -n -E "ephemeral\s*=\s*True|\.ephemeral\s*=" tests`.

- [ ] **Step 1:** change both `make_agent` helpers to build normal agents by default.
- [ ] **Step 2:** run the files of spec §7's convenience list plus every importer of the two helpers
  (`git grep -l -E "test_(codex|claude)_completion import" tests`). For each failure: the test now hits
  the persistent path; adapt it (DB fixture, `django_db` mark, mocks of persistence calls) so that it
  keeps its assertion. Never weaken the assertion.
- [ ] **Step 3:** convert every other convenience `ephemeral=True` / `agent.ephemeral = True` the sweep
  finds; drop `ephemeral=False` arguments of agent constructors and test helpers only where the code
  accepts their absence today. Never drop `ephemeral=False` from a registry `reserve(...)` call (see
  Global constraints).
- [ ] **Step 4:** run the backend suite. Expected: same count as after Task 1, 0 failed.
- [ ] **Step 5:** commit `test: build normal agents in tests that never needed ephemeral ones`.

### Task 4: Move the generic frontend helpers out of `ephemeralSessions.js`

Spec D2 (frontend row). Pure move; behaviour unchanged.

**Files:**
- Create: `frontend/src/utils/draftSessions.js` (`export function ephemeralFields(session)` moved
  unchanged for now, `export function serializeDraftSession(session)`; this module imports nothing from
  `ephemeralSessions.js`), `frontend/src/utils/sendFailureActions.js` (`export function createSendFailureActions(...)`,
  same signature, `dropDiscardedSendFailure` still included for now)
- Create tests: `frontend/src/utils/draftSessions.test.js`, `frontend/src/utils/sendFailureActions.test.js`,
  `frontend/src/stores/creationSendMode.test.js` (slices `applyCreationSendMode(` out of `data.js`, as
  `peerDraftLinks.test.js` slices its actions)
- Modify: `frontend/src/utils/ephemeralSessions.js` (imports from the new modules; keeps only
  ephemeral-only code), `frontend/src/stores/data.js` (`applyCreationSendMode(payload)` becomes a store
  action with the same body; `MessageInput.vue` and `FailedSendBanner.vue` already call
  `store.applyCreationSendMode` and need no edit), every importer (`git grep -n "ephemeralSessions" frontend/src`,
  including `peerDraftLinks.test.js`).

- [ ] **Step 1:** move the generic tests of `ephemeralSessions.test.js`:
  - to `draftSessions.test.js`: a reduced "writer field list survives JSON" (spec §6.11 fields:
    `projectId`, `title`, `provider`, `hybrid`, `layout`, `peerMessageIds`, agent-settings fields);
  - to `sendFailureActions.test.js`: the send-failure tests that are not about discarded ephemeral runs,
    including the late-ack tests of spec §6.12;
  - to `creationSendMode.test.js`: "a creation frame keeps the folder of a projectless draft", plus a
    new test that the payload carries `hybrid` and `title` of the draft.
  Delete now the `ephemeralSessions.test.js` tests that call `store.applyCreationSendMode` on the
  `createEphemeralActions` fixture to check ephemeral payloads; they test ephemeral behaviour only.
- [ ] **Step 2:** create the modules, re-point importers.
- [ ] **Step 3:** `cd frontend && npm test && npm run build`. Expected: 0 failed, build OK.
- [ ] **Step 4:** commit `refactor(frontend): move draft serialization and send failures to neutral modules`.

### Task 5: Remove the ephemeral interface entry points and texts

Spec D9 (texts), §4.2 (`joinsFolder`, `panel-card`), §9 (guards). After this task no UI action starts
an ephemeral run or shows its controls; the store code stays (Task 7 removes it).

**Files:**
- Delete: `frontend/src/components/session/detail/EphemeralActionsBar.vue`,
  `frontend/src/components/message/ephemeralProjectlessSwitch.test.js`,
  `frontend/src/components/session/detail/ephemeralProjectlessNotice.test.js`,
  `frontend/src/i18n/ephemeralProjectlessKeys.test.js`
- Modify: `components/message/MessageInput.vue` (ghost switch, explainer, `joinsFolder`),
  `views/SessionView.vue` (ephemeral main-pane branch, `panel-card` on `<SessionItemsList>`; the next
  `v-else-if` becomes `v-if`; the `session.toggle-hybrid` guard `!isLaunchedEphemeral(s)`),
  `components/session/detail/SessionItemsList.vue` (ephemeral footer branch,
  `.session-items-list.panel-card` rule; next `v-else-if` becomes `v-if`), `SessionHeader.vue`,
  `SessionRenameDialog.vue`, `App.vue` (Alt+Shift+H ephemeral term, the `stopEphemeralSession` stop
  path), `commands/staticCommands.js` (the ephemeral term of `toolTabsSessionId`), the 5 help pages
  `frontend/public/help/**/projectless.md`, `settings.projectless.trustByDefault.hint` in the 5
  catalogs, and the tests that read them: `i18n/trustWording.test.js`, `components/settings/projectlessSettings.test.js`,
  `utils/attachmentRecovery.test.js` (source regexes on `discardEphemeralSession`), and the source-regex
  tests of the edited components.

- [ ] **Step 1:** restore the 5 help pages and the 5 hint values from `907460e05^`
  (`git show 907460e05^:<path>`); no later commit changed the help pages, so the restore is exact.
- [ ] **Step 2:** remove the entry points and the explainer; delete each i18n key whose last reader goes
  (reader check of the Global constraints).
- [ ] **Step 3:** update the tests listed above.
- [ ] **Step 4:** `cd frontend && npm test && npm run lint:i18n && npm run i18n:android:check && npm run build`.
  Expected: 0 failed, lint clean, check OK, build OK.
- [ ] **Step 5:** commit `refactor(frontend): remove the ephemeral composer switch and run views`.

### Task 6: Remove ephemeral rows from lists, sidebar and notifications

Spec §4.2 (sort rule 0, `n-ephemeral`), §4.3 utils list, §7 sidebar fixture, D9 Android selections.

**Files:**
- Modify: `utils/{sessionSort,sidebarSessions,sessionTree,treeRootWindows,homeSessionRows,orchestrationActivity,processStateNotifications,rootRowsReread,sessionMoveEligibility,sessions,chatBlocks}.js`,
  `utils/chatEvents/{historyActions,placement}.js`, `components/session/list/{SessionList,SessionListItem,SessionSelectionBar}.vue`,
  `components/app/SessionSwitcher.vue`, `components/timeline/TimelineSessionMention.vue`,
  `styles/session-state-icons.css`, `composables/useWebSocket.js` (only its notification branch for
  ephemeral runs, the readers of `session.notifications.ephemeral*`, and the `ephemeral` option it passes
  to `processStateNotifications.js`), `frontend/tests/helpers/sidebarFixture.js` and the tests named in
  spec §7 (sidebar bullet), `android/i18n/messages.json` (the two `session.notifications.ephemeral*`
  selections), the generated Android outputs (`android/app/src/main/assets/i18n/messages.json`,
  `android/app/src/main/assets/i18n/sources.sha256`, `android/app/src/test/resources/i18n/render-cases.json`,
  `android/app/src/androidTest/generated/`), and the source-slice tests of the edited code:
  `composables/wsAgentDispatch.test.js`, `utils/processStateNotifications.test.js`,
  `utils/attachmentRecovery.test.js` (the `discardEphemeralSession` asserts on `SessionListItem.vue` /
  `SessionSelectionBar.vue`), `SessionListItem.{tree,unread,sessionLink}.test.js`,
  `SessionList.inkClasses.test.js`, `styles/session-state-icons.test.js`.
- i18n keys deleted here (last readers in this task): `session.notifications.ephemeral*`,
  `session.status.ephemeral`, `session.list.sections.ephemeral`.

- [ ] **Step 1:** drop the launched ephemeral root from `sidebarFixture.js`; update expected orders and
  counts in `sidebarBlocks.test.js`, `sessionLists.test.js`, `frontend/tests/helpers/sidebarFixture.test.js`,
  `railActiveSessions.test.js`.
- [ ] **Step 2:** remove sort rule 0, the `n-ephemeral` section and every `session.ephemeral` branch of
  the listed files; remove the Android selections, then the keys.
- [ ] **Step 3:** `cd frontend && npm run i18n:android:generate && npm run i18n:android:check && npm run lint:i18n:android && npm run lint:i18n`.
  Expected: all pass; commit every generated file.
- [ ] **Step 4:** `cd frontend && npm test && npm run build`. Expected: 0 failed (every consumer of the
  fixture green), build OK.
- [ ] **Step 5:** commit `refactor(frontend): drop ephemeral rows from session lists and notifications`.

### Task 7: Remove the ephemeral store, storage, WS handlers and rendering

Spec §4.1 (frontend files), §4.2 (frontend rows), §9 (`setDraftHybrid`, `moveDraftToProject`,
`noLineExpected`), §6.11, §6.12.

**Files:**
- Delete: `frontend/src/utils/ephemeralStorage.js`, `frontend/src/utils/ephemeralSessions.js`,
  `frontend/src/utils/ephemeralSessions.test.js`, `frontend/src/providers/ephemeralContent.js`,
  `frontend/src/providers/ephemeralContent.test.js`, `frontend/src/composables/useAutoApplyTitle.js`
- Modify:
  - `utils/draftSessions.js`: `ephemeralFields` goes; `serializeDraftSession` writes `draft: true` and no
    `ephemeral*` field.
  - `stores/data.js`: hydration sets `draft: true` explicitly instead of spreading `ephemeralFields`;
    the ephemeral actions; `_collectAttachmentRefs`; `refreshLocalizedSyntheticContent` and its locale
    watch; `pendingTitleAutoApply`; `_rekeyEphemeralInflight`; `_clearEphemeralInflight`;
    `isLaunchedEphemeral`; **every** `isEphemeralDiscarded` call site, the `hydrateInflightSends` skip
    included (Task 8 adds the replacement purge); `setDraftHybrid` ephemeral line;
    `setDraftProjectlessFolder` ephemeral line (and its case in `projectlessStore.test.js`);
    `moveDraftToProject` ephemeral line (`cf69e3302`) and its test; `registerOutgoingSend`
    `noLineExpected` = `provider === 'claude_code' && !hybrid && state === ASSISTANT_TURN`, written with
    explicit parentheses; the `ephemeral` field of the in-flight record.
  - `utils/sendFailureActions.js` (drop `dropDiscardedSendFailure`; `failInflightSend` applies the
    failure directly), `utils/draftStorage.js` (`rekeyDraftSession`), `utils/composerAttachments.js`
    (`createAttachmentRefCollector`), `utils/sessionTitle.js` (`shouldRequestAutomaticTitle`),
    `composables/draftTitleRequest.js` (request branch), `composables/useWebSocket.js`
    (`ephemeral_result`, `ephemeral_admission_failed`, `active_processes.ephemeral_starting`,
    `extra.ephemeral*`), `composables/useAssistantTextFollow.js` (`ephemeral` option),
    `composables/reconcileSweep.js`, `providers/{baseHelpers,claude_code/helpers,codex/helpers}.js`,
    `constants.js` (`SYNTHETIC_ITEM.EPHEMERAL_RESULT`), `main.js` (`useAutoApplyTitle`).
  - i18n keys whose last reader goes here, after a reader check: the remaining frontend ephemeral keys,
    `session.history.durationSeconds`, `session.messages.attachmentFile`,
    `session.messages.attachmentSummary`, `session.messages.attachmentUnknownType`.
  - Tests that stub or slice the removed functions (`git grep -n -E "isEphemeralDiscarded|isLaunchedEphemeral|ephemeralFields|EphemeralInflight|discardEphemeralSession|useAutoApplyTitle|shouldRequestAutomaticTitle|PendingTitleAutoApply|createAttachmentRefCollector|rekeyDraftSession" frontend/src frontend/tests`),
    including `attachmentRecovery.test.js`, `peerDraftLinks.test.js` and `sessionTitle.test.js` (it reads
    `useAutoApplyTitle.js` at load).

- [ ] **Step 1:** write the regression tests that must stay green:
  - In `midTurnStore.test.js` (it runs the real `registerOutgoingSend`): `noLineExpected` truth table:
    Claude SDK in turn → true; hybrid → false; Codex → false; Claude not in turn → false.
  - `creationSendMode.test.js`: the draft layout is always sent; the payload has no `ephemeral` key.
  - `draftSessions.test.js`: a serialized record has `draft: true` and no `ephemeral` key.
  - `peerDraftLinks.test.js` (it runs `hydrateDraftSessions` with stubs): a hydrated record without
    `draft` gets `draft: true`.
  - `sessionTitle.test.js` (it runs `handleDraftNeedsTitle`): a draft opens the rename dialog when
    automatic titles are off and returns when they are on.
  - The late-ack tests of spec §6.12 in `sendFailureActions.test.js` stay, without the discarded-run cases.
- [ ] **Step 2:** delete the files and remove the code above. Between this commit and Task 8 a leftover
  in-flight record is not purged at load: no test covers that gap, and no user runs that commit.
- [ ] **Step 3:** sweep `git grep -n -i ephemeral frontend/src frontend/tests` and remove every remaining
  reader that is not D5 / D6 compatibility code or a plain-English use.
- [ ] **Step 4:** `cd frontend && npm test && npm run lint:i18n && npm run i18n:android:check && npm run build`.
  Expected: 0 failed, lint clean, check OK, build OK.
- [ ] **Step 5:** commit `refactor(frontend): remove the ephemeral session store and rendering`.

### Task 8: Clean the browser leftovers at the first load (D5)

Spec D5, §4.3 (diagnostic), §11.

**Files:**
- Modify: `frontend/src/utils/draftStorage.js` (`DB_VERSION = 12`; the upgrade deletes
  `ephemeralControls` when present; the store is no longer created), `frontend/src/stores/data.js`
  (`hydrateDraftSessions`, `hydrateInflightSends`, `cleanupOrphanDraftSessions`),
  `frontend/src/utils/draftSchemaUpgrade.test.js`, `frontend/src/utils/draftStorage.test.js`,
  `scripts/diagnose_frontend_startup.py`
- Test: `frontend/src/stores/ephemeralLeftovers.test.js` (new). Node has no IndexedDB here and no
  package may be installed: use the repo pattern of source slices plus stubbed storage functions
  (`peerDraftLinks.test.js`, `midTurnStore.test.js`).

**Interfaces:**
- `hydrateDraftSessions()` deletes the purged records and **awaits** these deletions before it returns
  (`main.js` runs `hydrateAttachments` / `hydrateDraftMessages` right after, and they read every
  record). It stores the purged ids in a load-scoped `Set` on the store instance,
  `this._purgedLaunchedIds`.
- `hydrateInflightSends()` reads `this._purgedLaunchedIds?.has(id)` (optional chaining: tests call it
  without `hydrateDraftSessions`), then clears the set.
- A launched entry is a stored draft-session record with `ephemeral === true && draft === false`, or
  with `ephemeralPhase` set. Its purged ids are its `id` and its `ephemeralDraftId`.

- [ ] **Step 1: tests** in `ephemeralLeftovers.test.js`:
  - `a launched entry and all its keyed records are purged at hydration`: a launched entry with a draft
    message, draft medias, attachment records and a pending-request draft keyed by its id and by its
    `ephemeralDraftId`; after `hydrateDraftSessions()` every delete function was called for both ids,
    the entry is not in the store, and no attachment release request is sent.
  - `an unsent ephemeral draft becomes a normal draft`: `draft: true, ephemeral: true` with text; after
    hydration the draft is in the store with `draft: true`, its text is intact, and the next saved record
    has no `ephemeral` field.
  - `a kept draft keeps its flagged failed send`: the draft above plus a stored in-flight record with
    `ephemeral: true` and a `failed` field keyed to the draft id; after `hydrateInflightSends()` the
    record is not deleted, its failed bubble is in `failedSends`, and `applyCreationSendMode` on a Retry
    payload of that draft gives no `ephemeral` key.
  - `an in-flight record of a purged entry is deleted`: flagged records keyed to a launched entry id
    and to its `ephemeralDraftId` are deleted.
  - `cleanupOrphanDraftSessions no longer skips ephemeral drafts`.
- [ ] **Step 2:** update `draftSchemaUpgrade.test.js` and `draftStorage.test.js` to version 12: a
  `RETIRED_STORES = ['ephemeralControls']` list may disappear in the upgrade; any other store deletion
  still fails. Add an upgrade test from a v11 schema that holds `ephemeralControls`.
- [ ] **Step 3:** implement; remove the `!entry?.ephemeral` term of the `shared` condition.
- [ ] **Step 4:** update `scripts/diagnose_frontend_startup.py` as spec §4.3 says. The seeds that are not
  `empty` gain three leftover groups: a launched entry with its draft message and a flagged in-flight
  send; an unsent ephemeral draft with a flagged failed in-flight send; an `ephemeralControls` record.
  Per-mode assertions and the snapshot at the current version, as in the spec.
- [ ] **Step 5:** `cd frontend && npm test && npm run build`, then the diagnostic (command from its
  docstring):
  `cd frontend && npx vite build --outDir <absolute scratch dir>`, then
  `cd <checkout> && uvx --with playwright python scripts/diagnose_frontend_startup.py --build-dir <absolute scratch dir> --browser <chromium executable>`.
  Expected: 0 failed; the diagnostic passes in every mode. Delete the scratch build after.
- [ ] **Step 6:** commit `feat(frontend): purge ephemeral leftovers from browser storage at load`.

### Task 9: Retire the synced setting `ephemeralExplainerSeen` (D6)

**Files:**
- Modify: `src/twicc/synced_settings.py` (remove the default; add the key to
  `_GENERIC_OBSOLETE_SYNCED_SETTINGS_KEYS` with a one-line comment), `src/twicc/cli/settings/_keys.py`,
  `frontend/src/constants.js` (`SYNCED_SETTINGS_KEYS`), `frontend/src/stores/settings.js`
- Test: `tests/test_public_origin.py` (next to `test_migration_drops_fixed_theme_and_accent_keys`),
  `tests/test_settings_mutation.py`, `tests/test_settings_cli.py`, the frontend settings-store tests.

- [ ] **Step 1: tests:** reading a `settings.json` that holds `ephemeralExplainerSeen` drops it; an
  incoming patch with it is dropped; `twicc settings get ephemeralExplainerSeen` and `set` refuse it as an
  unknown key; the frontend schema no longer lists it and its localStorage copy is removed by the
  existing mechanism.
- [ ] **Step 2:** implement.
- [ ] **Step 3:** run the touched test files, then both suites and `cd frontend && npm run build`
  (`constants.js` is in the share-session bundle). Expected: 0 failed, build OK.
- [ ] **Step 4:** commit `refactor(settings): retire the ephemeral explainer setting`.

### Task 10: Remove the agent path from the CLI, MCP, RPC and drop requests (D3 CLI/RPC, D4)

**Files:**
- Delete: `src/twicc/core/services/ephemeral_wait.py`, `tests/test_cli_ephemeral_create.py`,
  `tests/test_ephemeral_agent_runs.py`, `tests/test_ephemeral_caller_refusal.py`. The result store
  `src/twicc/agent/ephemeral_results.py` stays until Task 13a: `base_manager.py` and
  `session_creation.py` still import it. This task removes its CLI and `process_kill` readers
  (`_wait_reply.py` imports `MAX_SESSION_IDS` from it).
- Modify: `src/twicc/cli/_drop_request/validation.py` (add `EPHEMERAL_REMOVED_MESSAGE`, see Interfaces;
  do **not** touch `validate_hidden_constraints` or its `"--ephemeral"` keys here: `session_creation.py`
  still calls it with `flag="--ephemeral"` until Task 11), `src/twicc/cli/create_session/command.py`
  (`--ephemeral` becomes `typer.Option(False, "--ephemeral", hidden=True)`; the body refuses it first,
  before any server contact:
  `emit_validation_errors([ValidationError("--ephemeral", "ephemeral_removed", EPHEMERAL_REMOVED_MESSAGE)])`;
  every other ephemeral branch goes, including the `flag="--ephemeral"` argument; the result always
  carries `wait_token` and `last_line`; help texts lose their ephemeral sentences),
  `src/twicc/rpc/schema.py` (allowlist `{"slim", "paginated", "ephemeral"}`), `src/twicc/mcp/descriptions.py`,
  `src/twicc/cli/__init__.py` (marker refusal), `src/twicc/cli/_wait_reply.py`, `src/twicc/cli/session.py`,
  `src/twicc/cli/sessions_wait_reply.py`, `src/twicc/cli/session_stop.py`, `src/twicc/cli/_stop_batch.py`
  (`rejected_as_not_found`), `src/twicc/drop_requests_watcher.py` (`ephemeral:wait`, `_QUIET_KINDS`),
  `src/twicc/core/services/process_kill.py` (agent-created branch with `_stop_agent_created_run`, and its
  `ephemeral_results` import), the mixed CLI tests of spec §7 and every other kept test that mentions
  ephemeral runs of these modules (`git grep -l -i ephemeral tests/test_cli_* tests/test_wait_reply.py tests/test_*stop*`;
  for example `tests/test_cli_stop_batch.py` `test_sessions_stop_on_an_ephemeral_id` and its module
  docstring).

**Interfaces:**
- Produces: `EPHEMERAL_REMOVED_MESSAGE: str` in `src/twicc/cli/_drop_request/validation.py` (a light
  module that the CLI and `session_creation.py` both import already; Task 11 reuses it):
  `"Ephemeral sessions were removed. Use a projectless session (--projectless), a hidden session (--hidden), or archive the session after use."`

- [ ] **Step 1: tests** (new, in the kept CLI test files):
  - `test_create_session_ephemeral_is_refused_before_any_contact`: exit 1, JSON validation error with
    code `ephemeral_removed`, no drop file, no RPC call.
  - `test_rpc_create_session_ephemeral_is_refused`: RPC/MCP validation accepts `ephemeral`; the command
    body refuses with `ephemeral_removed`; `json_schema` and the MCP `input_schema` do not list it; `--help`
    does not show it.
  - D4 outcomes, each with "nothing submitted": `session <id> wait-reply` → `session '<id>' not found`,
    exit 1; `sessions wait-reply` → `outcome: unknown_session`; `session <id> stop` → lookup error, exit 1;
    `sessions stop` → `skipped_unknown`. Compare with `git show f03cab318^:<path>` for the exact shapes.
  - `test_unknown_drop_kind_ephemeral_wait_fails_generic`: a drop file of kind `ephemeral:wait` gets the
    generic `Unknown payload kind` failure.
  - `test_wait_loop_sleeps_between_polls` (regression guard, passes today too): a normal `--wait-reply`
    polls with a sleep between polls (patch the sleep, count calls) and returns `replied`.
- [ ] **Step 2:** run them. Expected: every test FAILS except `test_wait_loop_sleeps_between_polls`,
  which passes.
- [ ] **Step 3:** implement. `_wait_reply.wait_for_replies` returns to its `f03cab318^` form
  (unconditional sleep; exits on `waiting` only); keep later unrelated changes (diff against
  `f03cab318^` and re-apply only non-ephemeral changes).
- [ ] **Step 4:** delete the feature-only files; remove the "Agent-created ephemeral runs" blocks of
  `tests/test_wait_reply.py` and `tests/test_cli_sessions_wait_reply.py`.
- [ ] **Step 5:** backend suite. Expected: 0 failed.
- [ ] **Step 6:** commit `refactor(cli): remove ephemeral runs from the CLI, MCP and drop requests`.

### Task 11: Remove the ephemeral creation path (session creation, WS, attachments)

Spec D3 (drop and WS rows), §4.2, §9 (`ephemeral_hybrid_conflict`). The agent runtime still holds its
ephemeral branches until Task 13; this task only stops creating ephemeral runs.

**Files:**
- Delete: `tests/test_ephemeral_creation.py`, `tests/test_ephemeral_ws.py`,
  `tests/test_projectless_ephemeral_creation.py`, `tests/test_claude_ephemeral_integration.py`,
  `tests/test_claude_ephemeral_projectless_integration.py`,
  `tests/test_codex_ephemeral_projectless_integration.py`, `tests/ephemeral_projectless_helpers.py`
- Modify:
  - Every `reserve(...)` call this task edits (`asgi.py`, `session_creation.py`) keeps its explicit
    `ephemeral=False` (the default flips only in Task 13b).
  - `src/twicc/core/services/session_creation.py`: `allow_ephemeral`, `agent_creation`, every
    ephemeral rule and error code of spec §4.4, the ephemeral projectless variant and its
    temporary-folder calls, its `ephemeral_results` and `temporary_folders` / `temporary_folder_cleanup`
    uses, `_end_failed_run` ephemeral part, the `flag="--ephemeral"` call; a truthy `ephemeral` key is
    refused with `ephemeral_removed` before any reservation, stash, folder or row, with
    `ui_message_text(EPHEMERAL_REMOVED_MESSAGE, "backend.sessions.ephemeral_removed")`.
  - `src/twicc/cli/_drop_request/validation.py`: `validate_hidden_constraints` loses `flag` (the
    `--hidden` rule stays byte-identical); the `"--ephemeral"` entry of the hidden-rule keys goes.
  - `src/twicc/asgi.py`: WS `send_message.ephemeral` refused the same way before any reservation;
    `active_processes.ephemeral_starting`, `_visible_active_agents`, the `existing_ephemeral` refusal.
    (The `ephemeral_result` broadcast lives in `base_manager.py`, Task 13b; `ephemeral_admission_failed`
    lives in the registry `finish`, Task 14.)
  - `src/twicc/core/services/attachments/{types,target,planner,drop}.py`: `PlanTarget.ephemeral` (every
    positional construction in `src` and `tests` changes in this commit), `ERROR_REQUIRES_ARTIFACTS`, the
    ephemeral branches of `message_with_names` and `describe_attachment_error`.
  - `src/twicc/core/services/send_message.py`.
  - `src/twicc/pending_session_attributes.py`: **not here** (Task 13b), because
    `tests/test_ephemeral_lifecycle.py` still sets the field until then; `session_creation.py` just
    stops passing it.
  - Tests (sweep `git grep -n -i -E "ephemeral|temporary_folder|requires_artifacts" tests` and fix every
    hit tied to code removed here). Known hits: `tests/test_projectless_creation.py`,
    `tests/test_composer_attachment_target.py`, `tests/test_composer_attachment_planner.py`,
    `tests/test_core_ui_messages.py`, `tests/test_attachment_drop_requests.py`,
    `tests/test_composer_attachment_send.py` (its named-error test uses a test-built
    `AttachmentPlanError("attachment_missing", ..., names=(...))`, because no production error carries
    `names` any more).

- [ ] **Step 1: tests:**
  - `test_drop_create_with_ephemeral_is_refused_before_any_reservation`: `session:create` payload with
    `ephemeral: true` → code `ephemeral_removed`; no claim in the registry, no pending-attributes stash,
    no folder, no row.
  - `test_ws_ephemeral_send_is_refused_before_any_reservation`: WS `send_message` with `ephemeral: true`
    for a draft id → error with code `ephemeral_removed` and `ui_message.key == "backend.sessions.ephemeral_removed"`;
    nothing reserved or stashed.
  - `test_falsy_ephemeral_is_ignored`: `ephemeral: false` creates a normal session.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** implement; delete the feature-only test files listed above (their generic tests moved
  in Task 1). i18n: add `backend.sessions.ephemeral_removed`; delete the keys whose last reader goes
  here: `backend.sessions.ephemeral_*`, `backend.sessions.projectless_folder_temporary`,
  `backend.ephemeral.*`, `backend.websocket.existing_ephemeral`, `backend.attachments.ephemeral_native_only`,
  `backend.attachments.ephemeral_native_names` (reader check for each).
- [ ] **Step 4:** backend suite, `cd frontend && npm test && npm run lint:i18n && npm run i18n:android:check`.
  Expected: 0 failed.
- [ ] **Step 5:** commit `refactor(sessions): refuse ephemeral creations and remove their path`.

### Task 12: Remove the temporary folders (D7)

**Files:**
- Delete: `src/twicc/core/services/temporary_folders.py`, `src/twicc/core/services/temporary_folder_cleanup.py`,
  `tests/test_projectless_temporary_folders.py`
- Modify: `src/twicc/paths.py` (`get_projectless_temporary_path`), `src/twicc/cli/run.py` (startup /
  shutdown hooks), `src/twicc/providers/claude_code/trust.py` (`remove_project_entries_under`),
  `src/twicc/core/services/projectless_folders.py` (temporary-list checks; `get_projectless_root`
  docstring: TwiCC never deletes a session folder), the runtime call sites that remain after Task 11
  (`git grep -n -E "temporary_folder" src`: today the `agent/base_manager.py` import and its
  `schedule_run_ended` / `is_temporary` calls, `providers/claude_code/agent/agent.py` `is_temporary`),
  `tests/conftest.py` (two resets). The system-prompt text for a temporary folder
  (`agent/system_prompt.py`, `ephemeral_temporary_folder`) is part of the ephemeral addendum and stays
  until Task 13b; only its `temporary_folders` reader goes here if it has one.

- [ ] **Step 1:** confirm `reserve_session_folder` tests from Task 1 cover disk, Claude project dir,
  `ProjectlessFolder` row and `Session.projectless_folder` (spec §6.6); add the missing case.
- [ ] **Step 2:** delete and edit; sweep `git grep -n -i temporary_folder tests src` and fix every hit
  tied to the deleted modules (hits on `ephemeral_temporary_folder` and on local fixtures named
  `temporary_folder` belong to Task 13).
  A folder listed in an old `projectless-temporary.json` is never read.
- [ ] **Step 3:** backend suite. Expected: 0 failed.
- [ ] **Step 4:** commit `refactor(projectless): remove temporary session folders`.

### Task 13: Collapse the agent runtime to the normal path (D8)

Two commits: 13a (agent-created path), 13b (the `ephemeral` agent flag).

**Files:**
- Delete: `src/twicc/agent/ephemeral_results.py` (13a), `tests/test_ephemeral_immediate_requests.py`
  (13a), `tests/test_ephemeral_lifecycle.py` (13b), `tests/test_ephemeral_providers.py` (13b)
- Modify: `src/twicc/agent/{base_manager,base_agent,auto_deny,start_failure,system_prompt,timeline_hooks,exceptions}.py`,
  `src/twicc/title_ownership.py`, `src/twicc/paths.py` (`TWICC_EPHEMERAL_RUN`; `ENV_ONLY_KEYS` keeps
  `TWICC_DATA_DIR`), `src/twicc/core/services/logical_turns.py` (docstring),
  `src/twicc/pending_session_attributes.py` (13b: the `ephemeral` field and the
  `set_pending_session_attributes(..., ephemeral=…)` keyword),
  `src/twicc/providers/claude_code/agent/{agent,manager}.py`,
  `src/twicc/providers/codex/agent/{agent,manager,approvals}.py`, the mixed tests of spec §7 (list in
  the "Mixed files" bullet), `tests/agent_start_helpers.py` (13b: delete `ClaudeStart` and
  `start_claude_agent`, which have no kept importer after the deletions; keep `FakeCodex`, `FakeAgent`,
  `FakeThread`, `install_codex_factory_fakes`), `tests/test_codex_completion.py` and
  `tests/test_claude_completion.py` (13b: `make_agent` loses the `ephemeral` keyword added in Task 3).

- [ ] **Step 13a.1:** delete `src/twicc/agent/ephemeral_results.py` with its last readers in
  `base_manager.py` / `base_agent.py` and its reset in `tests/conftest.py`; remove `agent_created` and
  the immediate approval path: `AutoResolution.IMMEDIATE`, `IMMEDIATE_DENY_MESSAGE`,
  `_immediate_decline` overrides, `_record_agent_created_result`, the `agent_created` constructor
  parameter (`_stop_agent_created_run` already went in Task 10). Delete
  `tests/test_ephemeral_immediate_requests.py` (it imports `IMMEDIATE_DENY_MESSAGE` and passes
  `agent_created=`). Timer and answered approval paths unchanged (their tests stay green). Sweep
  `git grep -n -E "agent_created|ephemeral_results|IMMEDIATE_DENY|AutoResolution\.IMMEDIATE" src tests`
  and fix every hit tied to the agent-created run path (not
  `tests/test_timeline_origin_titles_creation.py` `test_an_agent_created_codex_session_keeps_its_origin_after_the_rekey`:
  a normal session spawned by an agent, unrelated).
- [ ] **Step 13a.2:** backend suite; commit `refactor(agent): remove the agent-created run path`.
- [ ] **Step 13b.1:** remove the `ephemeral` agent flag and every branch it guards (spec D8 list):
  persistence always on; Claude `strict_mcp_config` no longer passed, no `no-session-persistence`, no
  `CLAUDE_CODE_DISABLE_AUTO_MEMORY` from the agent, MCP/plugin/work dirs/Code Mode/cron hooks/file
  capture/SDK debug log/client logging always on; Codex no `config/read` stripping, no
  `features.plugins=false`, no shell policy for the marker, `thread_start` non-ephemeral,
  `attach_stderr_logging` always, `thread/tokenUsage/updated` ignored again, `_record_ephemeral_cost`
  and `_ephemeral_shell_policy` gone, `build_codex_thread_config` loses `ephemeral`; the
  `ephemeral_result` broadcast of `base_manager.py`; the `ephemeral_ids` parameter of
  `_start_agent_with_admission` and its buffer drain; logging redaction (`twicc.ephemeral.suppressed`);
  system-prompt addendum and dynamic-block branch (including the temporary-folder text); start-failure
  `ephemeral` parameters; kill reason `ephemeral-done`; `PendingSessionAttributes.ephemeral`; Claude
  `_create_agent` hybrid check becomes `if await self._session_is_hybrid(…)`. In
  `src/twicc/agent/ephemeral.py`, flip the defaults of `Admission.ephemeral` and `reserve(...)` to
  `False`, and drop the `ephemeral=` keyword of the runtime `reserve` call in `base_manager.py` (the
  fields themselves go in Task 14). Add `test_reserve_defaults_to_a_normal_claim` to
  `tests/test_creation_claims.py`: `reserve("x", "codex", "p")` then `settle` releases the claim (a new
  `reserve` of the same id succeeds).
- [ ] **Step 13b.2:** delete the mixed tests that assert ephemeral behaviour (spec §7 list) and the two
  feature-only files of 13b; sweep `git grep -n -i ephemeral tests` and fix every hit tied to code
  removed here (known: `tests/test_env_loader.py` marker tests, `tests/test_timeline_decision_recovery.py`
  `ephemeral_ids=[]`, `tests/test_session_availability.py` parametrize).
- [ ] **Step 13b.3:** i18n: delete the keys whose last reader goes here:
  `backend.codex.ephemeralCommandUnsupported`, `backend.codex.ephemeralSubagentsUnavailable`. Keep
  `backend.agent.ephemeralStartFailed` and `backend.agent.ephemeralReadOnly` (the registry still reads
  both until Task 14). Reader check for each; then `cd frontend && npm run lint:i18n && npm run i18n:android:check`.
- [ ] **Step 13b.4:** backend suite; opt-in runs:
  `TWICC_CODEX_INTEGRATION=1 uv run pytest -q tests/test_codex_migration_integration.py tests/test_codex_interactive_catalog_integration.py tests/test_codex_agent_runtime_integration.py tests/test_codex_goal_steering_integration.py tests/test_codex_session_move_integration.py`
  and `TWICC_CLAUDE_INTEGRATION=1 uv run pytest -q tests/test_claude_agent_runtime_scenarios.py tests/test_claude_session_move_integration.py tests/test_nested_subagents_runtime.py`.
  Expected: 0 failed, no skip.
- [ ] **Step 13b.5:** commit `refactor(agent): run every agent on the persistent path`.

### Task 14: Reduce and rename the creation-claim registry (D2)

**Files:**
- Rename: `src/twicc/agent/ephemeral.py` → `src/twicc/agent/creation_claims.py` (`git mv`)
- Modify: every importer (`git grep -n -E "agent\.ephemeral\b|agent import ephemeral|ephemeral_runs" src tests`),
  `BaseAgentManager._check_ephemeral_readonly` → `_check_creation_claim`, every `ephemeral_admission`
  parameter → `admission`, the tests that monkeypatch or import them (spec §7 rename bullet; known:
  `tests/test_composer_attachment_send.py` monkeypatches `ephemeral.finish`),
  `tests/test_creation_claims.py`

**Interfaces (the whole module after this task):**

```python
class Admission(NamedTuple):
    draft_session_id: str
    provider: str
    project_id: str
    owner: object

def is_active(session_id: str) -> bool
def check_claim(session_id: str, admission: Admission | None = None, *, creation: bool = False) -> None
def reserve(session_id: str, provider: str, project_id: str) -> Admission
def bind(admission: Admission, canonical_id: str) -> None
def mark_registered(session_id: str) -> None
def agent_ended(session_id: str) -> None
def settle(admission: Admission) -> bool
def release(admission: Admission) -> None
def clear(provider: str | None = None) -> None
```

`check_claim` raises only `SendDeliveryError("A session already owns this creation id.", code="agent_starting", ui_message=ui_message("backend.agent.creationIdOwned"))`.
Gone: `_known`, `is_known`, `is_registered`, `pending_snapshot`, `drain_buffers`, `finish` with its
`ephemeral_admission_failed` broadcast (callers call `settle` when the admission is not `None`),
`is_active_normal`, `Admission.ephemeral`, `Admission.agent_created`, the `ephemeral_readonly` refusal,
`BaseAgentManager.is_ephemeral_id`, and the i18n keys `backend.agent.ephemeralReadOnly` and
`backend.agent.ephemeralStartFailed` (their last reader is this module).

- [ ] **Step 1:** rename and reduce; update callers and tests; kept tests drop their
  `pending_snapshot() == []` asserts; the two `test_ephemeral_readonly_refusal_happens_before_any_commit`
  tests become `test_claim_refusal_happens_before_any_commit` and raise `agent_starting`. Sweep
  `git grep -n -i -E "ephemeral" src/twicc/agent tests/test_creation_claims.py` and
  `git grep -n -E "reserve\([^)]*ephemeral" src tests` (known: `tests/test_attachment_ws_ordering.py`,
  the claim test of `tests/test_agent_ui_messages.py` from Task 1) and fix every hit tied to the
  registry. Then `cd frontend && npm run lint:i18n && npm run i18n:android:check`.
- [ ] **Step 2:** `uv run pytest -q tests/test_creation_claims.py` then the backend suite. Expected: 0 failed.
- [ ] **Step 3:** commit `refactor(agent): reduce the creation claims registry to its generic part`.

### Task 15: Skills and living docs (D10, spec §8.1)

**Files:**
- Delete: `src/twicc/agent/plugin/twicc/skills/twicc-create-session/ephemeral.md`
- Modify (every ephemeral mention): `twicc-create-session/{SKILL.md,session-behavior.md,wait-reply.md}`
  (including `projectless_folder_temporary` in `SKILL.md`), `twicc-session/{SKILL.md,stop.md,wait-reply.md}`,
  `twicc-sessions/{SKILL.md,stop.md,wait-reply.md}` (all under `src/twicc/agent/plugin/twicc/skills/`;
  sweep `git grep -n -i ephemeral src/twicc/agent/plugin`), `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json`
  (`0.124.4` → `0.125.0`), `SKILLS-AND-CLI.md`, `docs/i18n-glossary.md` (the "ephemeral session" row
  definition, spec §8.1 exact text)

- [ ] **Step 1:** edit; read `src/twicc/agent/plugin/README.md` first.
- [ ] **Step 2:** run the plugin/skill tests (`git grep -l -E "plugin.json|SKILL.md" tests`) and the
  documentation guard of Task 1 (`tests/test_clamped_permission_docs.py`, which also reads
  `session-behavior.md`). Expected: 0 failed.
- [ ] **Step 3:** commit `docs(skills): remove ephemeral sessions from the skills and living docs`.

### Task 16: Full verification (spec §10)

- [ ] **Step 1:** the grep of spec §10.1 with its token list and its reading checks. Record every
  remaining hit and its allowed category.
- [ ] **Step 2:** both suites; compare with the baseline (spec §10.2) and list every missing test with
  its reason (deleted feature-only test or moved).
- [ ] **Step 3:** `uvx ruff check .` and `cd frontend && npm run build`.
- [ ] **Step 4:** opt-in runs of spec §10.4 (`TWICC_CODEX_INTEGRATION=1` on the four files of the
  `CLAUDE.md` list and `tests/test_codex_session_move_integration.py`; `TWICC_CLAUDE_INTEGRATION=1` on
  `tests/test_claude_agent_runtime_scenarios.py`, `tests/test_claude_session_move_integration.py`,
  `tests/test_nested_subagents_runtime.py`).
- [ ] **Step 5:** Android check (spec §10.5) and the startup diagnostic (spec §10.6) with the commands of
  Task 8 Step 5.
- [ ] **Step 6:** manual smoke test of spec §10.7 in the worktree servers (`uv run ./devctl.py restart all`
  in the worktree; set `TWICC_CLAUDE_HYBRID_ENABLED=1` in the worktree `.env` for the hybrid steps, then
  restore it).
- [ ] **Step 7:** fix any finding in a new commit, then re-run the failed step.
