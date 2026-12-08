# Remove the leftovers of the ephemeral and hybrid removals — design and plan

Date: 2026-12-08. Branch: `feature/remove-ephemeral-and-hybrid`.

This document amends two earlier specs on the same branch:

- `docs/plans/2026-12-07-remove-ephemeral-sessions-design.md` (ephemeral sessions);
- `docs/plans/2026-12-08-remove-hybrid-claude-cli-design.md` (Claude hybrid CLI mode).

Those specs kept code that handles data left by the old features (legacy read side, startup
cleanups, purges, a dedicated refusal), and they added tests that check the features are gone. The
owner rejected both. This document removes them. Where it disagrees with the two earlier specs, this
document wins.

## 1. The rule

A removed feature leaves **no trace** in the living code base:

- no doc, skill, README, glossary row, comment, docstring, CLI or MCP help, log line or UI text names
  it, even to say it "was removed", "no longer exists", is "legacy" or "former";
- no test checks that it is gone, that it no longer works, or that an old flag or field is ignored or
  refused;
- no code acts on data or requests left by it.

Only these places may still name either feature:

- dated design, plan and spec files under `docs/plans/` and `docs/archives/`;
- the dated sections of `CHANGELOG.md` (a future entry may say once that it was removed: only on the
  owner's explicit request);
- the Django migration history under `src/twicc/core/migrations/` (immutable; e.g. `0107_session_hybrid.py`,
  and the new `0195`, see R1), and the test of `0195`'s data step,
  `tests/test_migration_0195_session_column.py` (it must name the migration and the field it drops; it
  checks a data step, not an absence);
- the false positives of §5 (the same words with another meaning).

## 2. Why the owner accepts the loss

- **Hybrid mode** was never offered to users: only an environment variable enabled it, and only the
  owner used it. Its leftovers exist only on the owner's machines. The owner cleans them by hand after
  the merge, outside TwiCC (not part of this branch).
- **Ephemeral sessions**: the owner assumes no browser holds leftovers worth a purge. Simplest code wins.
- **Old callers** of `--ephemeral` / `ephemeral: true` get the generic behaviour of an unknown option or
  field.

## 3. Decisions

### R1. `Session.hybrid` goes, with a migration

- New migration `0195_remove_session_hybrid.py`, in this order:
  1. `RunPython` (reverse: `RunPython.noop`), with `apps.get_model` only (no app import): for the ids
     of `Session` rows with `hybrid=True`, delete their `SessionCron` rows and their `ProcessRun` rows
     (both keyed by `session_id`), and set their `auto_resume` to `None`. Reason: after the column goes,
     nothing marks these rows, and the first boot of the new code would restart their crons and
     auto-resume them through the SDK (the guards are gone). A migration is history (§1), runs once,
     and runs before the first boot (`devctl.py start` and the CLI migrate before serving).
  2. `RemoveField("session", "hybrid")`: a SQLite `ALTER TABLE … DROP COLUMN` (no index, constraint
     or trigger on it).

  Generate the `RemoveField` part with
  `cd <worktree> && TWICC_DATA_DIR=$PWD uv run python -m django makemigrations core --name remove_session_hybrid --settings=twicc.settings`,
  then add the `RunPython` step before it by hand. `devctl.py start` applies it in the worktree; on main,
  `migrate` is reserved to the owner. Test the data step with a migration test (migrate to `0194`, seed a
  hybrid row with a `ProcessRun`, a `SessionCron` and an `auto_resume` value plus a normal row with the
  same, migrate to `0195`, assert only the hybrid row's data went). Use the `historical_migration_database`
  fixture (`tests/migration_templates.py`) with `@pytest.mark.django_db(transaction=True)` and
  `@pytest.mark.parametrize("historical_migration_database", [("core", "0194_projectless")], indirect=True)`,
  as in `tests/test_peer_message_attachments_migration.py`. Never roll back the shared test database.
- Delete every reader and every guard: `src/twicc/legacy_hybrid.py` (whole module, both functions), the
  agent-start refusal, `_session_is_hybrid` and the held-input replay check `if session.hybrid:` in
  `_send_saved_content` (`providers/claude_code/agent/manager.py`), the cron boot
  drop and restart refusal (`providers/claude_code/cron_restart.py`), the auto-resume skip
  (`agent/auto_resume.py`), the move refusal and its code `session_hybrid` (`core/services/session_move*.py`,
  CLI/MCP texts), the serializer field (`core/serializers.py`), the frontend read-only banner
  (`SessionItemsList.vue`), the disabled move entry (`SessionListItem.vue`, including its
  `move-disabled` reason element, `aria-describedby` and `.move-disabled` CSS that exist only for it;
  `SessionMoveDialog.vue`, `useSessionMove.js`, `utils/sessionMoveEligibility.js`), the i18n keys `session.history.hybridDisabled`,
  `backend.claude.hybrid_disabled`, `session.move.hybrid` (5 locales), the `"hybrid": false` sample of
  the `twicc-sessions/list.md` skill.
- Effect: a former hybrid row becomes a normal Claude session, with no cron and no pending auto-resume.
  A later user send resumes it through the SDK, which does not see its CLI-era turns. Accepted (§2).

### R2. No cleanup of hybrid leftovers

- Delete the boot cleanup (`cleanup_legacy_hybrid_state`, its call in `cli/run.py`) and its stubs in
  other tests.
- `devctl.py`: `kill-tmux` and `status` handle the `twicc<suffix>` socket only. `tmux_socket_names()`
  becomes a single-name helper (rename to `tmux_socket_name()` and adapt every caller: `devctl.py`
  kill loop and status, `tests/test_devctl_provider_homes.py`, `tests/test_tmux_socket_names.py`).
- `src/twicc/paths.py` `tmux_socket_suffix` docstring: only the terminal server.
- `.gitignore`: drop the `/hybrid/` and `/hybrid-hooks/` block.

### R3. No legacy attachment read side

The string-slot attachment path looks generic because the first removal renamed it, but it is hybrid
code: a plain Claude CLI run never writes a `<twicc:attachments>` block (history: `c58233c41`
`_HYBRID_FORMAT`, `978b64fed`, `571e172b3` renames). It goes. The paste-wrapper unwrap stays, because
plain CLI lines also carry it.

**Delete:**

- `src/twicc/context_injection.py`: `_LEGACY_CLI_REFERENCE_RE`, `_locate_in_string`, the string branch
  of `extract_attachments_block` (string dispatch, the references loop, the `"reference"` key, its
  docstring part), and their comments. **Keep** the `'string'` branch of `_slot_texts`: plain CLI string
  records go through it (without it they raise `KeyError`).
- `src/twicc/core/services/attachments/manifest.py`: `INLINE_LINE_REFERENCE`, the `: @…` group of
  `_ENTRY_RE`, the `has_references` / `paths` handling, the module-docstring sentence about the variant.
- `src/twicc/core/services/attachments/types.py`: `reference_paths`, `has_references`, and every caller.
- `src/twicc/views.py`: `_legacy_attachment_image` and `legacy_attachment_image`; `src/twicc/urls.py`:
  its route.
- `frontend/src/utils/attachmentStrip.js`: `REFERENCE_PATTERN`, `referenceAttachmentImageUrl`, the
  `stringContent` / `imageUrl` options of `buildAttachmentStrip` and `messageAttachmentLayout`, the
  `typeof prompt === 'string'` branch of `queuedAttachmentDisplay`.
- `frontend/src/components/session/detail/items/claude_code/Message.vue`: `referenceImageUrl` and the
  `stringContent` / `imageUrl` options, with their comment.
- Their tests: the `legacy_cli` and reference-variant tests of `tests/test_attachment_manifest_ingestion.py`
  and `tests/test_composer_attachment_manifest.py`; `tests/test_content_consumers.py` import of
  `_legacy_attachment_image` and its test; `tests/test_legacy_attachment_image_view.py`; the
  reference / string-content tests of `frontend/src/utils/attachmentStrip.test.js`.

**Keep:** `unwrap_cli_paste_in_slots`, `_PASTE_WRAPPER_RE`, and the `'string'` slot that
`ClaudeCodeSessionCompute.user_text_slots` returns (`providers/claude_code/compute.py`). Reword their
comments and docstrings without the feature. Keep the paste-unwrap tests whose input has no manifest
(e.g. `test_a_paste_wrapper_goes_even_without_any_manifest`), with neutral names. Also keep, rewritten
with a plain text payload, `test_a_wrapper_without_the_paste_id_is_also_unwrapped` and
`test_text_outside_the_paste_wrapper_is_not_unwrapped` (the only tests of those two unwrap rules);
delete `test_wrapped_block_with_a_wrong_owner_loses_the_wrapper_but_keeps_the_text`.

**Effect:** a string message now takes the array path with one text block: inline entries render as
chips without a thumbnail. Old computed rows (with `reference` keys) render as chips. An old queued
string prompt with a manifest renders through the unknown-entry fallback (raw JSON), and a full
recompute of such a transcript leaves its attachments block as text. Accepted (§2; no such record in
the owner's corpus). No compute version bump.

**Fixture:** `tests/fixtures/claude_code_mode/hybrid_session.jsonl` is a real CLI transcript with no
manifest and no `/hybrid/` path. Its other user is the REPL parsing test
(`tests/test_claude_code_mode_helpers.py`, which reads line 42). Rename it to `cli_session.jsonl` and
replace every occurrence of "Hybrid code mode test" (custom title, agent name, last prompt, user
content) with "Code mode test". Keep the line count and order. Its `ephemeral_*_input_tokens` usage
fields are prompt-cache fields (§5 false positive): keep them.

### R4. No historical timeline readers

- Delete the labels and branches for `process.ended` reasons `switch-hybrid` / `cli-exit`, the
  `settings.changed` reason `switch-hybrid`, the `data.hybrid` tag of `process.started/ended`, and the
  `wait.*` request type `hybrid_terminal` (frontend `utils/timeline/describeEvent.js`, `settingsDiff.js`,
  `waitSpeech.js`; backend `tts/wait_speech.py`, `core/timeline.py` comments, the reason set mirrored by
  `tests/test_timeline_filters.py`), and their i18n keys in 5 locales: `session.timeline.cliExited`,
  `session.timeline.hybridCli`, `session.timeline.settings.hybrid`, `session.timeline.switchHybrid`, and
  `session.timeline.waitingTerminal` / `session.timeline.terminalHandled` if `hybrid_terminal` is their
  only user (check first).
- Old rows render through the generic fallback for an unknown reason or type. Accepted (§2).
- Timeline `SCHEMA_VERSION`: bump only if the schema contract or its tests require it after the
  change; say which in the report.

### R5. No purge of obsolete synced-settings keys of these features

- Remove `ephemeralExplainerSeen`, `claudeHybridExplainerSeen`, `claudeHybridDefault` and their comments
  from `_GENERIC_OBSOLETE_SYNCED_SETTINGS_KEYS` (`src/twicc/synced_settings.py`). Keep the mechanism and
  its other entries. Delete their tests.
- Effect: a stale value stays in `settings.json` as an unknown key, handled by the generic unknown-key
  path. The owner removes his own by hand.

### R6. No browser purge of ephemeral leftovers

- Delete the classifier `isLaunchedEphemeralRecord` (`utils/draftSessions.js`), the hydration and
  in-flight purges (`stores/data.js`), the boot-order comment (`main.js`), `RETIRED_STORES` and the
  store deletion (`utils/draftStorage.js`), and the ephemeral part of `scripts/diagnose_frontend_startup.py`
  (keep the rest of the diagnostic working).
- IndexedDB `DB_VERSION` **stays 12**: `main` is at 11, but a browser that ran this branch is at 12 and
  cannot open a lower version (`VersionError`). The upgrade handler keeps its earlier steps and deletes
  no store. The version comment says only "v12 changes no store". A v11 browser keeps any extra store
  it has; no code lists or opens all stores.
- Tests: `frontend/src/stores/peerDraftLinks.test.js` drops the `isLaunchedEphemeralRecord` import and
  injection, and its classifier-boundary test; `frontend/src/utils/draftStorage.test.js` and
  `frontend/src/utils/draftSchemaUpgrade.test.js` drop `ephemeralControls` from their fixtures and
  assert that no upgrade deletes any store (keep `unknownDrafts` as the generic unknown store).
- `scripts/diagnose_frontend_startup.py`: seed a v11 database with no ephemeral store and no ephemeral
  record; assert that the authenticated start upgrades it to 12 and keeps every store and record. Drop
  the purge seed, wait condition and asserts, and the docstring part about them.
- Delete `frontend/src/stores/ephemeralLeftovers.test.js` after moving out any generic test it holds
  (a test is generic when its title and asserts make sense without the feature; rename it then).

### R7. No `ephemeral_removed` refusal

- Delete the hidden `--ephemeral` option and its refusal (`cli/create_session/command.py`),
  `EPHEMERAL_REMOVED_MESSAGE` (`cli/_drop_request/validation.py`), the WS refusal (`asgi.py`), the drop
  refusal (`core/services/session_creation.py`), the i18n key `backend.sessions.ephemeral_removed`.
- `rpc/schema.py`: restore `main`'s text: the set `{"slim", "paginated"}` and the comment "Only these
  retired flags remain part of the API contract. Other hidden CLI options stay local-only." Do not
  touch `rpc/generator.py` (its retired-options support predates this branch and serves `slim` /
  `paginated`).
- Effect: CLI → generic "No such option"; RPC/MCP → rejected as an unknown property
  (`additionalProperties: false`); WS / drop `ephemeral: true` → ignored, a normal session. Accepted (§2).

### R8. No mention, no absence test (everything else)

- Delete every test, test case or assert whose purpose is that a feature is gone or ignored (source
  `doesNotMatch` guards, "no X button / field / key / shortcut / branch", "old flag ignored", "unknown
  WS type for the old frame", "no longer"). Whole files: `MessageInput.hybridRemoved.test.js`,
  `AgentSettingsPopover.hybridRemoved.test.js`, `tests/test_legacy_hybrid_sessions.py`,
  `tests/test_legacy_hybrid_cleanup.py`, `tests/test_legacy_attachment_image_view.py`.
- A test that proves a **generic** behaviour (e.g. an unknown WS message type, an unknown settings
  key, an unknown drop kind) stays only if the generic behaviour is not already covered elsewhere;
  then it uses a neutral sample value, not a name of the removed features, and its title and comments
  do not name them.
- Tests that pass a dead value (`switch-hybrid`, `cli-exit`, `"hybrid"` ids) as sample data: replace by
  a live value, or delete the parametrize row.
- Leftovers renamed by the first removal, without a feature word: e.g. `manager.py` "the legacy refusal
  below covers them all", `attachments/types.py` "Legacy read side (old CLI transcripts)",
  `draftStorage.js` "retired stores" / "Stores of removed features", `tests/test_agent_ui_messages.py`
  "(spec D5)", `tests/test_tmux_socket_names.py` "The D4 startup cleanup". The second grep of §5 finds
  them.
- Comments and docstrings in code and tests that cite the removal specs (`spec 2026-12-07 …`,
  `spec 2026-12-08 … D1-D10`) or name the features: reword without them, or delete.
- Docs: `docs/i18n-glossary.md` rows "ephemeral session" and "hybrid mode" go (no key uses them any
  more); `skills/twicc-session/move.md` hybrid sentence goes. Sweep every file listed in §6.
- Plugin: `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` `version` **0.126.0 → 0.127.0**
  (minor: a field of the documented list output and a refusal are removed).

### R9. Out of scope

- The owner's own leftover files (tmux servers `twicc-hybrid<suffix>`, `hybrid-hooks/`, `hybrid/`,
  settings keys, `projectless-temporary.json`): cleaned by hand after the merge. They are inert for
  the new code, except one: a hybrid CLI still alive in a `twicc-hybrid<suffix>` tmux server keeps
  firing its own crons. The owner kills these servers right before the first start of the merged
  backend. The DB part (crons, process runs, auto-resume of former hybrid rows) is done by
  migration `0195` (R1), so the first boot is safe.
- Other features already removed before this branch (e.g. `waTheme`, `waBrand` in the obsolete-keys
  list): not touched.

## 4. Tasks

Each task: tests updated with the code, both suites green at the end of the task, one or more commits.

1. **Backend** — R1 (backend part + migration), R2, R3 (backend), R4 (backend), R5, R7, R8 for `src/`,
   `tests/`, `devctl.py`, `.gitignore`, skills + plugin bump.
2. **Frontend** — R1 (frontend part), R3 (frontend), R4 (frontend), R6, R8 for `frontend/src/` and
   `scripts/diagnose_frontend_startup.py`; i18n keys removed in all 5 locales.
   Cross-task tests: Task 1 deletes the `"hybrid"` case and assert of
   `tests/test_timeline_wait_speech_sync.py` together with the Python special case, and removes
   `switch-hybrid` / `cli-exit` from `FRONTEND_REASONS` in `tests/test_timeline_filters.py`. Parity stays
   green until Task 2 removes the matching frontend code.
3. **Docs and final sweep** — R8 for `docs/` (outside §1 allowed places), `CLAUDE.md`, `AGENTS.md`,
   `README*`; then the §5 acceptance check on the whole tree.

## 5. Acceptance

1. Backend suite and frontend suite: 0 failed. `npm run build`: OK. `uvx ruff check` on touched files:
   no new finding. `cd <worktree> && TWICC_DATA_DIR=$PWD uv run python -m django makemigrations --check --dry-run --settings=twicc.settings`:
   no changes. The 5 locales keep the same key set.
2. The grep below returns **no line** outside the allowed places:

   ```bash
   git grep -n -i -E 'ephemeral|éphémère|hybrid|projectless-temporary|cli-exit' -- . \
     ':!docs/plans/' ':!docs/archives/' ':!CHANGELOG.md' ':!src/twicc/core/migrations/' \
     ':!tests/test_migration_0195_session_column.py'
   ```

   except these false positives, each checked by meaning:

   - `uvx` "ephemeral" environment (`CLAUDE.md`, `AGENTS.md`, `server_env.py`, `settings.py`,
     `stores/settings.js`);
   - the plain adjective "ephemeral" for transient in-memory UI or process state (e.g.
     `ContributionGraphs.vue`, `FilePane.vue`, `MessageInput.vue`, `SessionItemsList.vue`,
     `stores/data.js`, `presence.py`, `compute_base.py`);
   - Anthropic prompt-cache usage fields `ephemeral_5m_input_tokens` / `ephemeral_1h_input_tokens`,
     `Ephemeral5mInputTokens` / `Ephemeral1hInputTokens`, and the prose about them (pricing code,
     `scripts/content_dictionary_policy.json`, JSONL fixtures);
   - the Codex SDK "ephemeral thread" (`src/openai_codex/`, `providers/codex/`, Codex tests and
     helpers, `scripts/diagnose_hermetic_llm.py`);
   - "hybrid" in another sense: touch/mouse device (`SidebarRail.touch.test.js`), detection strategy
     (`telemetry/install_method.py`), plain English (`twicc-orchestration/examples/architecture-decision.md`).

   A second grep catches leftovers renamed without a feature word, and the translated words:

   ```bash
   git grep -n -i -E 'legacy.?cli|legacy (refusal|read side|socket)|_legacy_attachment|reference_paths|has_references|INLINE_LINE_REFERENCE|referenceAttachmentImageUrl|REFERENCE_PATTERN|stringContent|move-disabled|RETIRED_STORES|retired stores?|removed features?|_purgedLaunchedIds|isLaunched|2026-12-0[78]|remove-(ephemeral|hybrid)|D4 startup|spec D[0-9]|híbrid|efímer|efêmer|flüchtig' -- . \
     ':!docs/plans/' ':!docs/archives/' ':!CHANGELOG.md' ':!src/twicc/core/migrations/'
   ```

   Expected false positives of the second grep: date literals `2026-12-07` / `2026-12-08` in test data
   (`activityInsights.test.js`, `activityPeriods.test.js`, `homeMenuStats.test.js`).

   File names: `git ls-files | grep -i -E 'ephemeral|hybrid|legacy_attachment' | grep -v -E '^(docs/(plans|archives)/|src/twicc/core/migrations/)'`
   returns nothing.

   The final report lists every remaining hit of the three checks with its false-positive class.
3. `CHANGELOG.md` `[Unreleased]`: unchanged by this work.

## 6. Inventory

The pre-work inventory (every hit with its category) was taken on `a57ba8465`. Its classes:

- **A** (texts): `docs/i18n-glossary.md:33,57`; `skills/twicc-session/move.md:15`;
  `tests/test_agent_settings_classification.py:3-4`; `tests/test_mcp_events_catalog.py:300`;
  `tests/test_timeline_origin_process.py:80,258`; `tests/test_title_check_triggers.py:207-208`;
  `frontend/src/stores/draftCreationSettings.test.js:1`.
- **B** (absence tests, 39 rows) in: `AgentSettingsPopover.hybridRemoved.test.js`,
  `MessageInput.hybridRemoved.test.js`, `useTerminal.contextKey.test.js`, `footer-motion.test.js`,
  `shortcutRegistry.test.js`, `settingsPersistence.test.js`, `draftCreationSettings.test.js`,
  `draftSessions.test.js`, `sendFailureActions.test.js`, `ephemeralLeftovers.test.js`,
  `useSessionMove.test.js`, `processSnapshots.test.js`, `tests/test_legacy_hybrid_sessions.py`,
  `test_composer_attachment_send.py`, `test_attachment_drop_requests.py`,
  `test_composer_attachment_target.py`, `test_claude_title_diagnostic.py`,
  `test_legacy_attachment_image_view.py`, `test_timeline_model.py`, `test_timeline_process_hooks.py`,
  `test_agent_ui_messages.py`, `test_agent_settings_classification.py`, `test_devctl_provider_homes.py`,
  `test_tmux_socket_names.py`, `test_drop_transport.py`, `test_projectless_cli.py`, `test_settings_cli.py`,
  `test_projectless_folders.py`.
- **C** (legacy handling, 9 mechanisms): R1-R7 above.

The inventory is a starting point, not the scope: the §5 grep is the acceptance test.
