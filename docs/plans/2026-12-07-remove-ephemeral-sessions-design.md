# Remove ephemeral sessions — design

**Date:** 2026-12-07. **Branch:** `feature/remove-ephemeral-and-hybrid` (from `main` at `cf69e3302`).
**Status:** design. A later, separate design removes the Claude hybrid CLI mode on the same branch.

## 1. Goal

TwiCC removes the **ephemeral session** feature completely. After the removal:

- No code path creates, runs, waits for, stops or displays an ephemeral session.
- Every other feature behaves exactly as before. This includes the generic code that lives today under
  ephemeral names (creation claims, draft serialization, send failures, creation payload).
- Users who upgrade from a released version keep no ephemeral leftover that changes behaviour or keeps
  private text, except the accepted limits of §11: installs of unreleased `main` may keep temporary
  folders, and an in-flight record that the purge does not reach keeps its prompt text until the
  normal 7-day TTL.
- Old callers that still ask for an ephemeral session get a clear refusal. They never get a recorded
  session by surprise.

**Why:** projectless sessions and Archive cover the "quick question" use case. Ephemeral runs had cut
rights (no MCP, no TwiCC tools), two storage models (browser IndexedDB and backend memory), and the
agent-created variant duplicates native subagents and `--hidden` sessions.

### Non-goals

- The Claude hybrid mode. It stays fully functional in this step. Only the code that makes ephemeral
  and hybrid exclusive goes (§9).
- Projectless sessions, Archive and `--hidden` sessions. They stay. Only their ephemeral branches go.
- The Codex SDK `ephemeral` thread flag used by hermetic calls (titles, auth probe, catalog probe).
  It is a different concept and stays (§5).
- Historical documents (§8.2).
- The CHANGELOG. It changes only on an explicit request from the owner.

## 2. What the feature is today

Release status, verified with `git tag --contains`:

| Piece | First commit | Released |
|---|---|---|
| Interface path: composer ghost switch, launched entries in IndexedDB, `ephemeralControls` store, Discard bar, WS frames `ephemeral_result` / `ephemeral_admission_failed`, `active_processes.ephemeral_starting`, `process_state.extra.ephemeral*`, synced setting `ephemeralExplainerSeen` | `54b294edc` | **Yes**, since `v1.94.2` |
| Projectless sessions (the replacement) | `70112763e` | No |
| Ephemeral projectless variant and temporary folders (`projectless-temporary.json`) | `b00357814` | No |
| Agent path: `create-session --ephemeral`, MCP/RPC `ephemeral`, drop kind `ephemeral:wait`, 1-hour result store, `TWICC_EPHEMERAL_RUN` CLI refusal, skill topic `ephemeral.md` | `96fc06adf`, `f03cab318` | No |

Consequence: released users can hold only browser leftovers and the synced setting. Only users of
unreleased `main` can hold temporary folders or scripts that pass `--ephemeral`.

## 3. Decisions

### D1. Scope: the whole feature

The removal covers the interface path, the projectless variant, the agent path and the temporary
folders. Nothing of the feature stays dormant.

### D2. Generic code under ephemeral names stays, renamed

Three pieces carry ephemeral names but serve every session. They stay, reduced to their generic part,
under neutral names:

| Today | After | Generic role |
|---|---|---|
| `src/twicc/agent/ephemeral.py` (imported `as ephemeral_runs`) | `src/twicc/agent/creation_claims.py` | Creation-claim registry of **every** creation (`reserve`, `settle`, `release`, `agent_ended`, `clear`, `mark_registered`, `bind`). It refuses a creation on a pending or active creation id, and a send on a pending one (`agent_starting`, `backend.agent.creationIdOwned`). A send to an active, registered agent passes and takes no new claim. `bind` aliases the Codex canonical id to the draft's send lane (`bind_send_lane`). |
| `BaseAgentManager._check_ephemeral_readonly` and every `ephemeral_admission` parameter (managers, `session_creation`, `asgi`) | `_check_creation_claim` and `admission` | The claim check on every send and create path of both managers. |
| `frontend/src/utils/ephemeralSessions.js` | `serializeDraftSession` moves to `frontend/src/utils/draftSessions.js`; `createSendFailureActions` moves to `frontend/src/utils/sendFailureActions.js`; `applyCreationSendMode` becomes a plain action of `stores/data.js` | `serializeDraftSession` writes every draft record. `createSendFailureActions` handles every send failure (mid-turn, async questions, session move). `applyCreationSendMode` puts `hybrid`, `layout`, `title`, `projectless_folder` on every creation payload (`MessageInput.vue`, `FailedSendBanner.vue`). |

The registry loses everything ephemeral: `Admission.ephemeral`, `Admission.agent_created`, the
tombstone set `_known` and `is_known`, `is_registered` (its only user is the ephemeral
`_end_failed_run`), `pending_snapshot`, `drain_buffers`, the `ephemeral_readonly` refusal, the
`ephemeral_admission_failed` broadcast in `finish`. `finish` reduces to `settle`. `is_active_normal`
becomes `is_active`. `check_readonly` becomes `check_claim` and keeps only the `agent_starting` refusal.

Other ephemeral-only pieces with generic-looking names also go: the `allow_ephemeral` and
`agent_creation` parameters of `session_creation` (`agent_creation` is read only by ephemeral rules),
`asgi._visible_active_agents` (it only hides agent-created runs), `BaseAgentManager.is_ephemeral_id`
(already dead), and `MAX_SESSION_IDS` with the result store.

The pieces that look generic but serve only the feature are **deleted**, not renamed (§4.2).

### D3. Old callers get a clear refusal: code `ephemeral_removed`

| Caller | Behaviour after removal |
|---|---|
| CLI `twicc create-session --ephemeral …` | The option stays as a **hidden** option (precedent: retired `--slim` / `--paginated`). The command body refuses it first, before any server contact, with the JSON validation-error shape, code `ephemeral_removed`, exit `1`. The English message says that ephemeral sessions were removed and names `--hidden`, `--projectless` and Archive. With `--remote`, `main()` forwards the command before parsing: the remote command body gives the same refusal. |
| MCP `create_session` / RPC `POST /rpc/create-session` with `ephemeral` | `ephemeral` joins the retired-flag allowlist of `src/twicc/rpc/schema.py` (`{"slim", "paginated"}` today): validation accepts it, discovery (`json_schema`, MCP `input_schema`, `--help`) does not list it. The command body then gives the same `ephemeral_removed` refusal. |
| Drop request `session:create` with a truthy `ephemeral` (old drop file, forged payload) | `session_creation` refuses it with `ephemeral_removed` **before** any reservation, stash, folder or row. |
| WS `send_message` with a truthy `ephemeral` (browser tab still running the old SPA) | `asgi` refuses it with `ephemeral_removed` **before** any reservation or stash. The error carries the UI-message key `backend.sessions.ephemeral_removed` (new key, 5 locales) with its English text. Only an old bundle sends the field, and its catalog lacks the key: that tab shows the English fallback (`docs/internationalization.md`, backend messages). The reload prompted by the version change then loads the new catalog. |
| Drop kind `ephemeral:wait` | Removed. An old CLI gets the generic `Unknown payload kind` failure. Accepted: the CLI ships with the backend. |
| `session <id> wait-reply`, `sessions wait-reply`, `session <id> stop`, `sessions stop` on an id with no session | See D4. |

A falsy `ephemeral` key (`false`, absent) is ignored everywhere, as any other unknown-but-harmless key
is today.

### D4. CLI: unknown ids fail locally again

`f03cab318` made `session wait-reply`, `sessions wait-reply`, `session stop` and `sessions stop` submit
an id with no session to the backend, because it could be an agent-created run. That behaviour goes.
The four commands return to their behaviour before `f03cab318` (check with
`git show f03cab318^:<path>`):

- `session <id> wait-reply`: `session '<id>' not found`, exit `1`, nothing submitted.
- `sessions wait-reply`: the id gets `outcome: unknown_session`, nothing submitted.
- `session <id> stop`: the lookup error is reported, exit `1`, nothing submitted.
- `sessions stop`: the id gets `skipped_unknown`, nothing submitted.

The shared wait loop (`src/twicc/cli/_wait_reply.py`, `wait_for_replies`) returns to its form before
`f03cab318`: no ephemeral waiters, an **unconditional** poll sleep, `cut_short` / `gone` / loop exit on
`waiting` only. Every `--wait-reply` user runs this loop: it is the highest-risk CLI edit.

`create-session` always returns `wait_token` and `last_line` (it already does for every non-ephemeral
creation). `--wait-reply` help text and the MCP description lose their ephemeral sentences.

### D5. Browser leftovers are cleaned at the first load

| Leftover | Treatment |
|---|---|
| **Launched entries** in the `draftSessions` store (`ephemeral: true` and `draft: false`, or `ephemeralPhase` set). They hold the private prompt and answer text. | `hydrateDraftSessions` deletes each one and every local record keyed by its id or by its `ephemeralDraftId`: the draft session record, draft message, draft medias, attachment records and pending-request drafts (the stores today's ephemeral `clearContent` sweeps). It forgets staged attachments and never releases them: the backend reaper drops them, as for the corrupted-entry path of `cleanupOrphanDraftSessions`. The entry never reaches the store. Exception: a stored draft (`draft: true`) is never purged, even when its key is a launched entry's `ephemeralDraftId` (another tab can write that draft after the launch); its records are kept. |
| **Unsent ephemeral drafts** (`draft: true` and `ephemeral: true`). | Hydration keeps them as normal drafts: the `ephemeral` field is ignored, and the next write drops it. The typed text is never lost. The next send creates a normal, recorded session, like any draft. |
| IndexedDB object store `ephemeralControls`. | `DB_VERSION` goes from 11 to 12. The upgrade deletes the store when present. The store is no longer created. The schema tests (`draftSchemaUpgrade.test.js`, `draftStorage.test.js`) move to version 12 and allow exactly this deletion: a list of retired stores, every other deletion still fails. An old tab that blocks the upgrade goes through the existing blocked-storage path. |
| Stored `inflightSends` records with `ephemeral: true` (they hold the prompt text). Two cases: the record belongs to a launched entry, or it belongs to an unsent ephemeral draft. The second case exists today: a failed ephemeral send turns its launched entry back into a draft (`recoverEphemeralDraft`), and `_rekeyEphemeralInflight` moves the failed record to that draft's id. Its failed bubble keeps Retry, Edit and Delete, and the composer was cleared at send. | `hydrateDraftSessions` keeps, for the current load only, the set of ids it purged (each launched entry's id and its `ephemeralDraftId`). `hydrateInflightSends` runs after it (`main.js` awaits both in order). It resolves each record's session id through `draftAliases`, then deletes the record from IndexedDB when that id is in the purged set. Every other record, flagged or not, is a normal in-flight or failed send: its `ephemeral` field is ignored and stays until the record is deleted (record writes merge and copy every field; no reader is left). So a failed message on a kept draft keeps its bubble and its text. This replaces today's `isEphemeralDiscarded` skip and the `!entry?.ephemeral` term of the `shared` condition. |
| localStorage copy of `ephemeralExplainerSeen`. | Removed automatically when the key leaves the settings schema (existing mechanism of `stores/settings.js`). |

`cleanupOrphanDraftSessions` loses its `if (data?.ephemeral) continue` skip, after the hydration purge
exists.

### D6. Synced setting `ephemeralExplainerSeen`

The key leaves the defaults (`src/twicc/synced_settings.py`), the CLI settings schema
(`src/twicc/cli/settings/_keys.py`), `SYNCED_SETTINGS_KEYS` (`frontend/src/constants.js`) and the
settings store. It joins `_GENERIC_OBSOLETE_SYNCED_SETTINGS_KEYS`: dropped from `settings.json` on read
and from incoming patches, so a stale tab cannot write it back. `twicc settings get/set` then refuses it
as an unknown key.

### D7. Temporary folders: no runtime cleanup

Temporary folders and `<data_dir>/projectless-temporary.json` exist only on unreleased `main` installs.
TwiCC adds no cleanup code for them:

- `temporary_folders.py`, `temporary_folder_cleanup.py`, `get_projectless_temporary_path`,
  `claude_code/trust.py::remove_project_entries_under` and every startup / shutdown hook in `cli/run.py`
  go.
- A listed folder that still exists stays on disk with no row: invisible, harmless.
  `reserve_session_folder` still sees it on disk (`os.path.lexists`) and never reuses its name.
- The other `reserve_session_folder` checks (disk, Claude project dir, `ProjectlessFolder` row,
  `Session.projectless_folder`) stay: they protect every projectless creation.
- The `get_projectless_root` docstring returns to the projectless rule: TwiCC never deletes a session
  folder.

### D8. Agent runtime returns to the normal path everywhere

Every `if ephemeral` / `agent_created` branch collapses to the normal path. In particular:

- Agents always persist `ProcessRun`, stopped-at, completion journal, titles, timeline, turn triggers,
  background work, crons, async questions, plan snapshots, approval logs.
- Claude: MCP and the TwiCC plugin always on (subject to `mcp_enabled()`); `strict_mcp_config` is no
  longer passed (SDK default `False`, verified in `claude_agent_sdk/types.py`); no
  `no-session-persistence`; work dirs, Code Mode, cron hooks, file-original capture, SDK debug log and
  client logging always on. `CLAUDE_CODE_DISABLE_AUTO_MEMORY` is no longer set by the agent (the
  hermetic env keeps its own).
- Codex: no `config/read` MCP stripping, no `features.plugins=false`, no shell-environment policy for
  the marker, no `ephemeral=True` thread start, stderr logging (`attach_stderr_logging`), work dirs /
  sandbox roots / context injection / draft alias always on. `thread/tokenUsage/updated` is ignored again (it fed only the ephemeral cost).
  `build_codex_thread_config` loses its `ephemeral` parameter; `codex/session_move.py` never passed it.
- Approvals: the immediate approve/decline path of agent-created runs goes (`AutoResolution.IMMEDIATE`,
  `IMMEDIATE_DENY_MESSAGE`, `_immediate_decline` overrides). Timer and answered paths stay.
- Logging: every ephemeral redaction branch goes (`twicc.ephemeral.suppressed` logger, stderr, crash and
  send-log short forms). Logs keep their full normal detail.
- System prompt: the ephemeral addendum text and the `ephemeral` dynamic-block branch go.
- Start failures: `ephemeral` parameters and `backend.agent.ephemeralStartFailed` go; generic
  classification stays.
- `TWICC_EPHEMERAL_RUN` goes from `paths.py` (`ENV_ONLY_KEYS` keeps `TWICC_DATA_DIR`), the agents' env
  and the CLI entry point.
- `PendingSessionAttributes.ephemeral` and `PlanTarget.ephemeral` go. `PlanTarget` is positional: every
  construction changes in the same commit. `attachment_requires_artifacts` goes (only an ephemeral
  target raised it); generic attachment errors with names stay.
- Process stop: the agent-created branch of `process_kill` goes.
- Kill reason `ephemeral-done`, drop kind `ephemeral:wait` and its quiet-log set go.

### D9. Texts return to their pre-feature wording

- `settings.projectless.trustByDefault.hint` (5 locales) and the 5 `frontend/public/help/**/projectless.md`
  pages return to their wording before `907460e05`.
- The draft-delete texts that `54b294edc` changed ("Discard", "Discard N local session(s)?", palette
  "Discard") return to "Delete draft(s)", "Delete N draft(s)?" and "Delete Draft". Their keys are
  `session.actions.deleteDraft`, `session.selection.deleteDraftsConfirmation` and
  `commands.context.deleteDraft` (5 locales).
- Every ephemeral-only i18n key goes, in the 5 locales, in the same commit as its last reader. This
  includes keys whose names do not say "ephemeral": `session.history.durationSeconds`,
  `session.messages.attachmentFile`, `session.messages.attachmentSummary`,
  `session.messages.attachmentUnknownType`, `backend.sessions.projectless_folder_temporary`.
  Each must be checked for other readers before deletion.
- New key: `backend.sessions.ephemeral_removed` (D3), 5 locales.
- Android: remove the two `session.notifications.ephemeral*` selections from `android/i18n/messages.json`
  before the keys go, then regenerate (`cd frontend && npm run i18n:android:generate`, then
  `npm run i18n:android:check` and `npm run lint:i18n:android`). The generator also rebuilds the
  bundled test adapters in `android/app/src/androidTest/generated/` (`generate-android-i18n.mjs` calls
  `generateAndroidTestFixtures`) and `sources.sha256`; every generated output is committed.

### D10. Skills and living docs

- Skills: delete `twicc-create-session/ephemeral.md`; remove every ephemeral mention from the
  create-session, session and sessions skills; **minor** bump of `plugin.json` (`0.124.4` → `0.125.0`).
- `SKILLS-AND-CLI.md`, `CLAUDE.md` and `AGENTS.md` (Codex real-binary test list), `docs/codex-vendoring.md`:
  remove ephemeral content (§8.1). `docs/i18n-glossary.md` keeps its "ephemeral session" row (§8.1).

## 4. What goes

### 4.1 Files deleted

| Area | Files |
|---|---|
| Backend | `src/twicc/agent/ephemeral_results.py`, `src/twicc/core/services/ephemeral_wait.py`, `src/twicc/core/services/temporary_folders.py`, `src/twicc/core/services/temporary_folder_cleanup.py` |
| Skill | `src/twicc/agent/plugin/twicc/skills/twicc-create-session/ephemeral.md` |
| Frontend | `frontend/src/utils/ephemeralStorage.js`, `frontend/src/providers/ephemeralContent.js`, `frontend/src/components/session/detail/EphemeralActionsBar.vue`, `frontend/src/composables/useAutoApplyTitle.js` (ephemeral-only despite its name) |
| Split, then deleted | `frontend/src/utils/ephemeralSessions.js` (D2) |
| Renamed | `src/twicc/agent/ephemeral.py` → `src/twicc/agent/creation_claims.py` (D2) |

### 4.2 Ephemeral-only code with generic names (deleted)

These pieces have no reader outside the feature. They are deleted, with their tests:

| Area | Piece |
|---|---|
| Backend | `temporary_folders`, `temporary_folder_cleanup`, `remove_project_entries_under`, `AutoResolution.IMMEDIATE`, `IMMEDIATE_DENY_MESSAGE`, `_immediate_decline`, Codex `_record_ephemeral_cost`, Codex `_ephemeral_shell_policy`, `ERROR_REQUIRES_ARTIFACTS` (`attachment_requires_artifacts`), `drop_requests_watcher._QUIET_KINDS`, `_stop_batch.rejected_as_not_found`, `validate_hidden_constraints(flag=…)`, `PendingSessionAttributes.ephemeral`, `PlanTarget.ephemeral`, kill reason `ephemeral-done`, logger `twicc.ephemeral.suppressed` |
| Frontend drafts | `draftStorage.rekeyDraftSession` (its only user is the ephemeral action set) |
| Frontend attachments | `composerAttachments.createAttachmentRefCollector` and `data.js _collectAttachmentRefs` (only the ephemeral Discard uses them) |
| Frontend titles | the client-side automatic title for drafts: `utils/sessionTitle.shouldRequestAutomaticTitle` (true only for `session.ephemeral`), the request branch of `composables/draftTitleRequest.handleDraftNeedsTitle`, `localState.pendingTitleAutoApply` with `registerPendingTitleAutoApply` / `clearPendingTitleAutoApply`, and `composables/useAutoApplyTitle.js`. Drafts keep the contextual rename dialog; real sessions keep backend titles. |
| Frontend sends | `dropDiscardedSendFailure` inside `createSendFailureActions` (the module moves without it); `failInflightSend` applies the failure directly |
| Frontend rendering | `data.js refreshLocalizedSyntheticContent` (it rebuilds only ephemeral prompt bubbles), `baseHelpers.buildEphemeralUserMessageContent`, the providers' `buildEphemeralResultContent`, `SYNTHETIC_ITEM.EPHEMERAL_RESULT`, the `.session-items-list.panel-card` rule (only the ephemeral single-pane view sets `panel-card`), `MessageInput.vue joinsFolder`, the `n-ephemeral` sidebar section, sort rule 0 of `sessionSortComparator` (launched entries first), the `ephemeral` option of `useAssistantTextFollow` |
| i18n | ephemeral-only keys, including the ones whose names do not say so (D9) |

### 4.3 Ephemeral-only code in shared files

Backend runtime (every file listed is edited, the generic path stays):
`agent/base_manager.py`, `agent/base_agent.py`, `agent/auto_deny.py`, `agent/start_failure.py`,
`agent/system_prompt.py`, `agent/timeline_hooks.py`, `agent/exceptions.py` (docstring),
`core/services/session_creation.py`, `core/services/attachments/{types,target,planner,drop}.py`,
`core/services/process_kill.py`, `core/services/projectless_folders.py`, `core/services/send_message.py`,
`core/services/logical_turns.py` (docstring), `pending_session_attributes.py`, `drop_requests_watcher.py`,
`asgi.py`, `paths.py`, `synced_settings.py`, `title_ownership.py`,
`providers/claude_code/agent/{agent,manager}.py`, `providers/claude_code/trust.py`,
`providers/codex/agent/{agent,manager,approvals}.py`.

CLI / MCP / RPC: `cli/__init__.py` (marker refusal), `cli/create_session/command.py`,
`cli/_drop_request/validation.py` (`--ephemeral` hidden-rule keys; `validate_hidden_constraints` keeps
the `--hidden` rule byte-identical and loses its `flag` parameter), `cli/_wait_reply.py`,
`cli/session.py`, `cli/sessions_wait_reply.py`, `cli/session_stop.py`, `cli/_stop_batch.py`,
`cli/run.py`, `cli/settings/_keys.py`, `mcp/descriptions.py`, `rpc/schema.py` (allowlist, D3).

Frontend: `stores/data.js`, `stores/settings.js`, `composables/useWebSocket.js`,
`composables/draftTitleRequest.js`, `composables/useAssistantTextFollow.js`, `composables/reconcileSweep.js`,
`components/message/MessageInput.vue`, `components/session/detail/{SessionItemsList,SessionHeader,SessionRenameDialog}.vue`,
`components/session/list/{SessionListItem,SessionSelectionBar,SessionList}.vue`,
`components/app/SessionSwitcher.vue`, `components/timeline/TimelineSessionMention.vue`, `views/SessionView.vue`,
`App.vue`, `main.js`, `constants.js` (`SYNTHETIC_ITEM.EPHEMERAL_RESULT`, settings key),
`commands/staticCommands.js`, `providers/{baseHelpers,claude_code/helpers,codex/helpers}.js`,
`utils/{draftStorage,sessionTitle,chatBlocks,composerAttachments,homeSessionRows,orchestrationActivity,processStateNotifications,rootRowsReread,sessionMoveEligibility,sessions,sessionSort,sessionTree,sidebarSessions,treeRootWindows}.js`,
`utils/chatEvents/{historyActions,placement}.js`, `styles/session-state-icons.css`, the 5 locale catalogs.

Vue `v-if` chains that start with the ephemeral branch (`SessionItemsList.vue` footer,
`SessionView.vue` main pane) must turn their next `v-else-if` into `v-if`.

Other: `scripts/diagnose_frontend_startup.py`, Android i18n selection and generated files (D9).
The startup diagnostic is the only harness that starts the real app in Chromium on a seeded database.
Its seed stays at version 11 and gains the leftovers of D5 (a launched entry with its draft message
and a flagged in-flight send, an unsent ephemeral draft with a flagged failed in-flight send, an
`ephemeralControls` record). Hydration and the upgrade run only after a successful bootstrap, so the
assertions depend on the mode:
- `authenticated` with a seed: the version-12 result (store gone, launched entry and its records and
  its in-flight record gone, draft kept as a normal draft with its failed send). The assertion
  `after["draftMessages"] == before["draftMessages"]` becomes "every draft message except the purged
  entry's is unchanged".
- `login`, `denied`, `bootstrap-failure`: the database stays at version 11 with its leftovers; the
  unchanged-store assertions keep their meaning.

Its snapshot step stops opening the database at a fixed version 11 (it opens the current version).
Its mocked bootstrap keeps `claudeHybridEnabled` (hybrid stays).

### 4.4 Public surfaces removed

| Kind | Removed |
|---|---|
| CLI | `--ephemeral` (kept hidden as a refusal stub, D3); `TWICC_EPHEMERAL_RUN` refusal |
| MCP / RPC | `ephemeral` parameter in discovery (validation keeps it for the refusal, D3) |
| Drop requests | kind `ephemeral:wait`; `session:create` key `ephemeral` (refused, D3); agent-created branch of `process:stop` |
| WS server → client | `ephemeral_result`, `ephemeral_admission_failed`, `active_processes.ephemeral_starting`, `extra.ephemeral`, `extra.ephemeral_draft_id`, `extra.agent_created` (the `extra` field stays for hybrid) |
| WS client → server | `send_message.ephemeral` (refused, D3) |
| Error codes | `ephemeral_readonly`, `ephemeral_existing_session`, `ephemeral_option_unsupported`, `ephemeral_hybrid_conflict`, `ephemeral_worktree_unsupported`, `ephemeral_join_unsupported`, `ephemeral_spawn_unsupported`, `ephemeral_command_unsupported`, `ephemeral_project_unregistered`, `ephemeral_caller_unsupported`, `projectless_folder_temporary`, `attachment_requires_artifacts`. New: `ephemeral_removed`. |
| Env | `TWICC_EPHEMERAL_RUN` |
| Settings | `ephemeralExplainerSeen` (obsolete key, D6) |
| Data dir | `projectless-temporary.json` is no longer read or written (D7) |

## 5. What stays (look-alikes and shared behaviour)

| Item | Why it stays |
|---|---|
| Creation claims, `_check_creation_claim`, `admission` parameters (D2) | Guard every creation and send; Codex send-lane alias. |
| `serializeDraftSession`, `createSendFailureActions`, `applyCreationSendMode` (D2) | Every draft, send failure and creation payload. |
| Vendored Codex SDK `ephemeral` thread fields (`src/openai_codex/**`), `sdk_wrappers.thread_start_with_policy(ephemeral=…)`, `providers/codex/hermetic.py`, `title_suggest.py`, `credentials.py`, `providers/codex/helpers.py` auth probe, `scripts/diagnose_hermetic_llm.py`, `tests/codex_wire_helpers.py`, `tests/test_codex_interactive_catalog_integration.py`, `tests/test_hermetic_codex_run.py` | Hermetic one-shot Codex threads (titles, auth, catalog probe). Not the feature. |
| `providers/claude_code/hermetic.py` (`no-session-persistence`, `CLAUDE_CODE_DISABLE_AUTO_MEMORY`) | Hermetic Claude calls. |
| Anthropic cache usage keys `ephemeral_5m_input_tokens` / `ephemeral_1h_input_tokens` (pricing, fixtures, content dictionary policy) | API prompt-cache fields. |
| Plain-English "ephemeral" (transient UI state, `uvx` environment, presence state, compute classification) | Unrelated sense. |
| Normal draft Discard (`deleteDraftSession(…, { releaseAttachments: true })`, `session.delete-draft`, `delete-drafts` batch, `session.actions.deleteDraft`, `session.selection.deleteDraftsConfirmation`, `commands.context.deleteDraft`), `discardVirtualDraft`, failed-send Dismiss, git discard | Other features. |
| `rebindDraftAttachments`, `draftAliases`, `pendingDraftBindings`, `bindDraftSession`, `session_bound` | Codex draft → canonical id binding. |
| `decline_response_for_tool` (Codex approvals) | Used by `providers/codex/ws.py` safe defaults. |
| `--hidden` rule and `backend.hidden.*` keys | Hidden sessions. Behaviour byte-identical. |
| `ResolvedProject.exists`, `lookup.live` / `live_unindexed` | Predate the feature; normal sessions. |
| `--projectless`, `projectless_folder`, `projectless_folder_not_found`, `caller_folder` | Projectless sessions. |
| Title suggestions (`requestTitleSuggestion`, `suggest_title`, rename-dialog suggestions) | Drafts and real sessions. Only the client-side auto-apply for ephemeral entries goes. |

## 6. Behaviour to preserve (regression contract)

The removal must not change these behaviours. Each has (or gets, when it was tested only through an
ephemeral test file) a test in a kept file:

1. Creation claims, across providers: a creation on a pending or active creation id is refused with
   `agent_starting` (`backend.agent.creationIdOwned`); a send on a pending id is refused the same way;
   a send to an active, registered agent passes and takes no new claim. The claim is freed when the
   agent ends, when a start fails at any stage (factory, bind, start, cancellation), and when a
   creation finds an existing session row (its reservation is released). After a freed claim the
   draft can be sent again. A refused second creation leaves the first creation's pending-attributes
   stash unchanged. Both managers run the claim check in `send_to_session` before any runtime work;
   a claim refusal comes before any attachment commit.
   A Codex creation that starts with a command forwards its admission. At manager shutdown,
   `clear(provider)` releases only that provider's claims.
2. A send on a Codex canonical id queues behind its creation (send-lane alias).
3. The WS reserves the creation claim before its first await, and settles it after a failed validation.
4. The `active_processes` snapshot is built after state enrichment (agents and `active_crons`).
5. `validate_hidden_constraints` for `--hidden`: `hidden_unsupported_provider`,
   `hidden_requires_non_interactive`, `hidden_incompatible_with_question_widget`, same messages.
6. `reserve_session_folder` avoids names taken on disk, by a Claude project dir, by a
   `ProjectlessFolder` row or by a `Session.projectless_folder`; it reads the DB off the event loop.
7. A non-string `projectless_folder` is refused with `projectless_folder_not_found`.
8. Codex WS safe defaults keep their cancel shapes for every request kind (`_safe_default_for`).
9. The CLI unknown-id outcomes of D4.
10. Attachment errors keep their code, names and request id end to end (tests use a generic named
    error instead of `attachment_requires_artifacts`).
11. Draft serialization writes `projectId`, `title`, `provider`, `hybrid`, `layout`, `peerMessageIds` and
    the agent-settings fields; the creation payload carries `hybrid`, `layout`, `title`,
    `projectless_folder`. The draft layout is now always sent (the ephemeral layout drop goes).
12. Late send acknowledgements (mid-turn rules): a late ack keeps a mid-turn message the agent did not
    take; it still removes any other failed send; an ack with a live in-flight entry confirms it, even
    beside a not-taken failure.
13. Completion, wait tokens, titles, timeline and turn triggers behave as today for recorded sessions.
14. Real-runtime control paths of a **normal** agent, against the real binary or SDK and a local model
    endpoint (opt-in integration tests): Codex approval bridge (`resolve_pending_request`), an image
    attachment that reaches the model, a stop through `interrupt_or_kill`, the error path, the native
    subagent hold and the delayed ending confirmation; Claude image, approval, stop and error. Today
    only `tests/test_ephemeral_codex_runtime.py` and `tests/test_claude_ephemeral_scenarios.py` cover
    them, through ephemeral agents.
15. The clamped-permission documentation guard (`PERMISSION_UNTRUSTED_HINT` and the clamp sentence
    present in every document that describes permission modes for agents).
16. MCP `create_session` with `project='projectless'`: an external caller and a normal non-projectless
    caller each get a new folder (projectless case B).
17. The Codex factory closes its initialized transport when it fails or is cancelled after
    initialization.

## 7. Tests

- **Two opt-in runtime files are rewritten, not deleted:** `tests/test_ephemeral_codex_runtime.py` and
  `tests/test_claude_ephemeral_scenarios.py` become normal-agent tests under neutral names (contract
  §6.14). Their ephemeral-only checks (no transcript, MCP transports disabled) go.
- **Feature-only test files are deleted** (backend: the other ephemeral / temporary-folder test files and
  `tests/ephemeral_projectless_helpers.py`, including the other opt-in integration files; frontend:
  `ephemeralProjectlessSwitch.test.js`, `ephemeralProjectlessNotice.test.js`,
  `ephemeralProjectlessKeys.test.js`, `ephemeralContent.test.js`, `ephemeralSessions.test.js`).
- **Generic tests inside those files are salvaged first** into kept files (contract of §6). Nothing
  generic loses its only test.
- **Mixed files keep their tests.** In them, every test, case or parameter whose assertion **is**
  ephemeral behaviour goes; ephemeral kwargs, stubs and fixture slots go. Known today (the list is not
  complete; the implementer sweeps every kept file for `ephemeral`):
  - `tests/test_turn_trigger_opening.py` `test_ephemeral_agent_tracks_nothing`;
  - `tests/test_claude_turn_trigger_stream.py` `test_ephemeral_agent_records_no_task_owner`;
  - `tests/test_background_work.py` `test_a_dead_or_ephemeral_agent_reports_nothing` and
    `tests/test_shell_notice_claude.py` `test_dead_or_ephemeral_agent_has_no_state`: the dead-agent
    half stays;
  - `tests/test_shell_notice_codex.py` (the `_ephemeral_finished_subagents` prune case);
  - `tests/test_timeline_question_answers.py` `test_an_ephemeral_agent_still_drains_when_its_wait_ends`;
  - `tests/test_agent_start_failure.py`: the `ephemeral=True` cases (`test_ephemeral_failures_stay_generic`,
    `test_an_ephemeral_directory_failure_stays_generic`,
    `test_an_ephemeral_create_failure_logs_only_the_exception_type`);
  - `tests/test_wait_reply.py` and `tests/test_cli_sessions_wait_reply.py`: their "Agent-created
    ephemeral runs" blocks;
  - `tests/test_codex_agent_runs_live_process.py`: class `TestEphemeralAgent`,
    `test_ephemeral_agent_ignores_the_relay` and the direct `_ephemeral_finished_subagents` calls;
  - `tests/test_codex_stream_retirement.py` `test_ephemeral_completion_remains_private`;
  - `tests/test_timeline_process_hooks.py` `test_ephemeral_agents_record_nothing`;
  - `tests/test_title_check_triggers.py` `test_ephemeral_dead_never_requests_title`;
  - `tests/test_session_availability.py` `test_create_report_flag_follows_ephemeral`: the ephemeral
    parameter goes, the normal case stays;
  - `tests/test_agent_ui_messages.py`: the ephemeral half of
    `test_ephemeral_guards_keep_english_and_stable_codes_with_descriptors` goes, the creation-claim
    half (`agent_starting`, `backend.agent.creationIdOwned`) stays under a neutral name;
    `test_failed_ephemeral_admission_broadcast_keeps_english_error` and
    `test_ephemeral_result_forwards_known_error_metadata_and_preserves_raw_result` go.
- **Tests that build ephemeral agents only for convenience** switch to normal agents. A test is in this
  group when its assertion is **not** about ephemeral behaviour and it passes `ephemeral=True` to an
  agent constructor or helper, sets `agent.ephemeral`, uses a helper whose default builds an ephemeral
  agent (`tests/test_codex_completion.py` `make_agent`, `tests/test_claude_completion.py` `make_agent`),
  or calls `tests/agent_start_helpers.py` `start_claude_agent(..., ephemeral=True)` (its `ephemeral`
  argument is required, not defaulted; the argument goes). A test whose assertion is ephemeral
  behaviour follows the mixed-files rule above. Known today (not complete; same sweep):
  `test_completion_integration.py` (it calls the `make_agent()` default, then sets
  `agent.ephemeral = False`), `test_claude_compacting_label.py`, `test_claude_streamed_tool_status.py`,
  `test_claude_attachment_delivery.py`, `test_completion_publication.py`,
  `test_codex_stream_retirement.py`, `test_codex_agent_runs_live_process.py`,
  `test_timeline_process_hooks.py`, `test_title_check_triggers.py` (these four files also hold mixed
  cases, listed below), `test_completion_wait_tokens.py`,
  `test_semantic_shell_completion.py`, `test_codex_shell_notice_held_ending.py`,
  `test_timeline_message_associations.py`, `test_claude_subagent_lifecycle.py`. The tests that then hit
  the persistent path are adapted (DB access, mocks) so that they keep their intent. This is the
  largest hidden test cost. Tests that set `ephemeral=False`, or pass an ephemeral-only kwarg (for
  example `test_timeline_decision_recovery.py`: `ephemeral_ids=[]` to `_start_agent_with_admission`),
  only drop the argument.
- Kept tests that import the registry module follow its rename (D2): for example
  `test_attachment_ws_ordering.py`, `test_composer_attachment_send.py`, `test_projectless_creation.py`,
  `test_hybrid_switch_send_lane.py`, `test_agent_ui_messages.py`. `pending_snapshot()` is deleted, not
  renamed: kept tests drop their `pending_snapshot() == []` asserts (`test_attachment_ws_ordering.py`,
  `test_composer_attachment_send.py`, `test_projectless_creation.py`); they only ever saw ephemeral
  admissions. Where a test needs a claim check, it reads the registry claims, as
  `test_attachment_ws_ordering.py` already does. Kept tests that monkeypatch
  `_check_ephemeral_readonly` follow its rename (for example `test_codex_structured_send_lifecycle.py`,
  which injects an `OSError` through it). The two tests
  `test_ephemeral_readonly_refusal_happens_before_any_commit` (`tests/test_claude_attachment_delivery.py`,
  `tests/test_codex_attachment_delivery.py`) raise the refusal code `ephemeral_readonly`; they get a
  neutral name, raise `agent_starting` instead, and keep their check (contract §6.1: a claim refusal
  comes before any attachment commit).
- `tests/conftest.py` stops resetting the deleted modules.
- The sidebar test fixture (`frontend/tests/helpers/sidebarFixture.js`) drops its launched ephemeral
  root. That root sorted above pinned and process roots (sort rule 0, `n-ephemeral` section), so no
  neutral root can keep its rank: the expected orders and counts change in the same commit
  (`sidebarBlocks.test.js` "pin change" and the drafts test, the sort oracle of `sessionLists.test.js`,
  `tests/helpers/sidebarFixture.test.js`; and, outside the fixture, `railActiveSessions.test.js`). Every
  consumer of the fixture (13 test files plus its own test) runs green after the change.
- Source-regex and slice-marker tests (`SessionItemsList.anchorMode`, `SessionListItem.tree`,
  `SessionListItem.unread`, `wsAgentDispatch`, `rootRowsReread*`, `nestedAgentState`, …) follow the source
  in the same commit.
- New tests: D3 refusals (CLI hidden option, MCP schema hides it while validation accepts it, drop
  payload, WS send), D4 outcomes, D5 hydration purge, draft strip and in-flight purge, D5 IndexedDB v12 upgrade, D6
  obsolete key.
- The Codex real-binary list in `CLAUDE.md` / `AGENTS.md` and the command in `docs/codex-vendoring.md`
  name the renamed runtime file instead of `tests/test_ephemeral_codex_runtime.py`. The vendoring
  description of what these tests check stays true (approval bridge, attachments, native subagent
  holds); only "the ephemeral transcript boundary" goes.

## 8. Docs

### 8.1 Living docs updated

`SKILLS-AND-CLI.md`; `CLAUDE.md` and `AGENTS.md` (Codex real-binary list); `docs/codex-vendoring.md`
(test command and its description); the skills (D10); the 5 projectless help pages (D9).
`docs/i18n-glossary.md` keeps its "ephemeral session" row: the new `backend.sessions.ephemeral_removed`
message still uses the term in the 5 locales. Its definition changes to the sense of that message:
"A former TwiCC session type, not saved as a local transcript. Removed; only the refusal message
still names it." The translations and the note column stay.

### 8.2 Historical docs untouched

Every file in `docs/plans/` and `docs/archives/` (including the five ephemeral designs and plans), the
dated CHANGELOG sections (`[1.94.2]` describes the feature) and `frontend/public/whats-new/`.

## 9. Coupling with hybrid

Hybrid stays fully functional in this step. This removal deletes only the code that makes the two modes
exclusive or that guards hybrid against ephemeral:

- `ephemeral_hybrid_conflict` (server) and its key.
- `setDraftHybrid`: `if (value) session.ephemeral = false`.
- `moveDraftToProject`: `if (session.ephemeral) fields.hybrid = false` (`cf69e3302`) and its test.
- Claude manager `_create_agent`: `if not ephemeral and await self._session_is_hybrid(…)` becomes
  `if await self._session_is_hybrid(…)`.
- `App.vue` Alt+Shift+H guard, `session.toggle-hybrid` command guard: the ephemeral terms go.
- `registerOutgoingSend`: `noLineExpected` keeps only its Claude SDK mid-turn term
  (`provider === 'claude_code' && !hybrid && state === ASSISTANT_TURN`); mind the operator precedence.

`PlanTarget.hybrid`, `PendingSessionAttributes.hybrid`, `allow_hybrid`, `payload.hybrid`,
`process_state.extra` for hybrid and every hybrid file stay untouched until the hybrid removal.

## 10. Verification

The removal is done when all of these hold:

1. `git grep -n -i ephemeral -- src frontend/src frontend/public frontend/tests tests scripts android CLAUDE.md AGENTS.md SKILLS-AND-CLI.md docs/*.md`
   returns only the look-alikes of §5, the D3 / D5 / D6 compatibility code (CLI hidden option and its
   refusal, retired allowlist entry, drop and WS refusal with code `ephemeral_removed`, i18n key
   `backend.sessions.ephemeral_removed` in 5 locales and its glossary row, obsolete settings key,
   IndexedDB retired store, hydration purge, in-flight purge) and their tests. The grep does not see the
   translated words: the 5 `frontend/public/help/**/projectless.md` pages and the 5
   `settings.projectless.trustByDefault.hint` values are checked against `907460e05^` instead.
   The generic-named tokens of §4.2 and D2 return nothing: `rekeyDraftSession`,
   `createAttachmentRefCollector`, `_collectAttachmentRefs`, `dropDiscardedSendFailure`,
   `refreshLocalizedSyntheticContent`, `shouldRequestAutomaticTitle`, `n-ephemeral`, `joinsFolder`, `IMMEDIATE_DENY_MESSAGE`,
   `_immediate_decline`, `AutoResolution.IMMEDIATE`, `_QUIET_KINDS`, `rejected_as_not_found`,
   `ERROR_REQUIRES_ARTIFACTS`, `attachment_requires_artifacts`, `allow_ephemeral`, `agent_creation`,
   `_visible_active_agents`, `is_ephemeral_id`, `MAX_SESSION_IDS`, `is_registered(`, `pending_snapshot(`,
   `drain_buffers(` (with the parenthesis: `_completion_pending_snapshots` stays), `TWICC_EPHEMERAL_RUN`;
   the agent-created path (D8): `agent_created`, `_record_agent_created_result`,
   `_stop_agent_created_run`; the temporary folders (D7): `temporary_folders`,
   `temporary_folder_cleanup`, `remove_project_entries_under`, `get_projectless_temporary_path`,
   `projectless-temporary`, `projectless_folder_temporary`. Removed members of kept symbols (the `flag` parameter of
   `validate_hidden_constraints`, `PlanTarget.ephemeral`, `PendingSessionAttributes.ephemeral`, the
   `ephemeral` option of `useAssistantTextFollow`), sort rule 0, the `.session-items-list.panel-card`
   rule of `SessionItemsList.vue` and the `panel-card` class on `<SessionItemsList>` in
   `SessionView.vue` are checked by reading, not by grep (the generic `empty-state panel-card` divs
   of `SessionView.vue` stay).
   Three test spots may still match the grep. `tests/test_projectless_folders.py` writes an old
   `projectless-temporary.json` in the D7 test that proves a listed name is reusable.
   `tests/test_composer_attachment_send.py` and `tests/test_attachment_drop_requests.py` each keep
   `assert "ephemeral" not in target_call`, a guard against a re-added `ephemeral` kwarg. These tests stay.
2. Backend suite and frontend suite are green. Compared with the baseline taken before the change
   on `cf69e3302` (backend: 20013 passed, 186 skipped; frontend: 7013 passed), every missing test is a deleted
   feature-only test or a salvaged test that moved.
3. `uvx ruff check .` is clean; `cd frontend && npm run build` passes (share-session bundle included).
4. Opt-in runtime tests pass:
   - `TWICC_CODEX_INTEGRATION=1` on the four files of the `CLAUDE.md` list (with the renamed runtime
     file) and on `tests/test_codex_session_move_integration.py` (it runs `build_codex_thread_config`,
     whose signature changes);
   - `TWICC_CLAUDE_INTEGRATION=1` on the renamed Claude runtime file,
     `tests/test_claude_session_move_integration.py` and `tests/test_nested_subagents_runtime.py`.
5. Android i18n check passes after regeneration of the catalogs and of the Android test fixtures.
6. `scripts/diagnose_frontend_startup.py` passes on its version-11 seed with the D5 leftovers (§4.3).
7. A manual smoke test in the worktree: Claude and Codex sessions created from a draft (normal and
   projectless), a send on a running session (Claude SDK mid-turn send included), a stop, a draft
   discard, attachments, the CLI `create-session --wait-reply`, `session wait-reply` / `stop` on an
   unknown id, and `create-session --ephemeral` refused. Hybrid, with `TWICC_CLAUDE_HYBRID_ENABLED=1`
   in the worktree `.env`: a hybrid draft creation, the hybrid toggle (button, Alt+Shift+H, palette
   command), and a draft moved to another project from the home composer.

## 11. Accepted limits

- An old CLI that sends `ephemeral:wait` gets a generic `Unknown payload kind` failure.
- Temporary folders left by an unreleased `main` install stay on disk with no row, with the files the
  run wrote; `<data_dir>/projectless-temporary.json` also stays, unread (D7).
- An unsent ephemeral draft becomes a normal draft; its next send is recorded (D5).
- In-flight records that the purge does not reach keep the normal 7-day TTL (`INFLIGHT_SEND_TTL_MS`).
- `--ephemeral` stays accepted by validation as a hidden refusal stub; no removal date is set.
