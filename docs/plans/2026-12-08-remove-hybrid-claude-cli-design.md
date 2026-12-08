# Remove the Claude hybrid CLI mode — design

**Date:** 2026-12-08. **Branch:** `feature/remove-ephemeral-and-hybrid`. This design starts from the branch
head after the ephemeral removal (`fd9e742e8`; design `docs/plans/2026-12-07-remove-ephemeral-sessions-design.md`).
Line numbers below are at `fd9e742e8`. **Status:** design.

## 1. Goal

TwiCC removes the **Claude hybrid CLI mode** completely: the interactive `claude` CLI that TwiCC drove in
tmux (package `src/twicc/providers/claude_code/agent/hybrid/`), its switch, its terminal block, its
hooks, its settings and its texts. After the removal:

- No code path creates, launches, adopts, switches to, pastes into or displays a live hybrid session.
- Every Claude session runs through the Claude Agent SDK. Every other feature behaves exactly as before,
  including the generic code that hybrid shares today (attachments, title sync, approvals, integrated
  terminal, watcher, footer, session move, crons, auto-resume).
- A session that ran in hybrid mode before the upgrade keeps the behaviour it has today on a server
  where the mode is off: it stays readable, and it is never resumed (D1). Two hint texts that describe
  the removed terminal disappear from it (D1, deliberate change).
- Leftover live state of the mode is cleaned without user action: on the backend at every startup
  (idempotent, D4), in the browser by the existing settings and draft mechanisms (D4 browser side).

**Why:** the mode exists to bill Claude usage on the subscription quota instead of the API bucket
(owner memory, 2026-06-14). It has stayed gated off by default since its first release: `v1.8.3`
contains both `bcc1e244c` (the first hybrid feature commit, `Session.hybrid`) and `87ee1404f` (the
gate). It costs a second agent implementation, a TUI screen parser, a tmux socket, a hook protocol and
many special cases in shared code.

### Non-goals

- The **integrated terminal** (Terminal panel, tmux socket `twicc<suffix>`, `tmux_cleanup_task.py`,
  `terminalUseTmux`, `terminalTmuxConfigPath`). It stays. Only its hybrid branches go (`h:` contexts,
  the hybrid socket, `attach_only`).
- The **read side of old transcripts**: string user contents, the CLI paste wrapper, the attachment
  manifests with `@` references, their thumbnails. It stays, under neutral names (D2).
- **Timeline history**: rows already stored with hybrid values keep their rendering (D3).
- No compute version bump (§5.3). No migration (D1).

## 2. What the feature is today

- **Gate:** Django setting `CLAUDE_HYBRID_ENABLED` (`src/twicc/settings.py:514`), from env
  `TWICC_CLAUDE_HYBRID_ENABLED`, default OFF. The bootstrap sends `claudeHybridEnabled` to the frontend
  (`src/twicc/views.py:4588`). The frontend mounts the live hybrid surfaces only when it is true:
  composer toggle and dialog, terminal block, shortcuts, palette commands, provider setting, app
  announcement dialog (`App.vue:969`).
- **Model:** `Session.hybrid` (`BooleanField`, migration `0107_session_hybrid.py`), one-way: a session
  can start hybrid or switch to hybrid, never back.
- **Runtime:** `HybridClaudeAgent` (`hybrid/agent.py`) drives `claude` in tmux socket
  `twicc-hybrid<suffix>` (`HYBRID_TMUX_SOCKET_NAME`, `src/twicc/terminal.py:84`), sessions
  `twicc-hybrid-<id>`. Approvals go through a PermissionRequest hook that drops files in
  `<data>/hybrid-hooks/` (`hybrid/hooks_watcher.py`). Turn completion comes from a JSONL bridge in the
  Claude watcher (`CompletionObservation`). Attachments are copied to `<data>/hybrid/<id>/` and pasted as
  `@` paths. At startup the manager adopts live panes (`adopt_running_hybrid_sessions`).
- **Frontend:** the composer toggle and dialog (`MessageInput.vue`), the footer terminal block
  (`HybridTerminalBlock.vue`), the explainer (`HybridModeExplainer.vue`), the app announcement
  (`HybridAnnouncementDialog.vue`), the provider setting "Hybrid mode by default", shortcuts
  `Alt+Shift+H` / `Alt+Shift+T`, palette commands, synced settings `claudeHybridExplainerSeen` and
  `claudeHybridDefault`.
- **Flag OFF today, on a `hybrid=True` row:**
  - Backend: send and resume refuse (`ClaudeCodeAgentManager._create_agent`, `manager.py:1278-1286`,
    key `backend.claude.hybrid_disabled`); move refuses (`session_move_targets.py:115-116`, code
    `session_hybrid`); crons do not restart (`cron_restart.py:398-403`); auto-resume clears the series
    (`auto_resume.py:525-527`, see D1). Move recovery (`move_recovery.py:161-171`, `reconcile()` at
    `:109-131`): a `held` record reaches `_send_saved_content` and raises `move_changed`
    (`manager.py:513`); an unconfirmed `withdrawing` record raises `move_send_uncertain` (no live
    agent); a confirmed one completes without a send.
  - Frontend surfaces NOT gated by the flag: the footer notice `session.history.hybridDisabled`
    (`SessionItemsList.vue:2965-2975`, above the composer, which stays rendered); the disabled move
    entry (`SessionListItem.vue:1142`, `:1156-1159`; `SessionMoveDialog.vue:31`;
    `useSessionMove.js:13`); the agent-settings popover callout `session.agentSettings.popover.hybridHint`
    (`AgentSettingsPopover.vue:613-616`); the `permission_mode` help `agentSettings.claude.hybridPermission`
    (`AgentSettingsPopover.vue:191` → `providers/claude_code/helpers.js:627-633`); the `!session?.hybrid`
    term of the mid-turn `noLineExpected` rule in `stores/data.js:4993-4995` (no visible effect).

## 3. Decisions

### D1. Former hybrid sessions stay read-only: today's flag-OFF behaviour, frozen

A `Session.hybrid=True` row keeps what it gets today on a server with the flag OFF:

- It stays listed and readable (history, timeline, attachments, thumbnails).
- Every path that would start an agent on it refuses: send, resume, cron restart, auto-resume,
  move-recovery replay. The refusal message changes wording (D9): it no longer says "disabled on this
  server", it says the mode was removed.
- The boot cron collection deletes its dead process run with crons (INFO line), as for an archived row:
  its crons can never run again, so a refusal at every boot would only log a WARNING forever.
- It cannot move to another project (`session_hybrid` stays).
- The footer shows a read-only banner with the new wording. It replaces the composer, like the banner of
  a stale session. (Amended after the browser smoke test: the earlier rule kept the composer, as with
  the flag OFF. A send was then refused after the click, and its optimistic state un-archived an
  archived row. The mode can no longer come back, so the composer has no use.) A send through the CLI
  or MCP still fails with the refusal.
- The column `Session.hybrid` stays. **No migration.** No new code writes `True` to it.

**Deliberate change:** the agent-settings popover drops the `hybridHint` callout and the hybrid
`permission_mode` help on these rows. Both describe the removed terminal.

**The D1 helper.** One sync function `is_legacy_hybrid_session(session_id: str) -> bool` in the new
module `src/twicc/legacy_hybrid.py`. It reads the `Session` row only:
`Session.objects.filter(pk=session_id).values_list("hybrid", flat=True).first()`, and returns `False`
when no row exists. This equals today's flag-OFF behaviour: a fresh creation is never hybrid (creation
refuses `hybrid` with the flag OFF), so the pending-attributes fallback of `read_hybrid_flag` adds
nothing. Every backend D1 guard that needs the flag by session id calls it (async callers through
`asyncio.to_thread`): `_create_agent` and `cron_restart.py:398` (through one manager wrapper). Guards
that already hold the row read `session.hybrid` directly. `read_hybrid_flag` and
`PendingSessionAttributes.hybrid` go.

**Auto-resume.** Today `_db_checks` (`auto_resume.py:497-516`) returns `"hybrid"`, and the skip happens
in `_agent_verdict` (`:525-527`): `agent is None or DEAD` → `"clear"` when `db_verdict == "hybrid"`.
After the removal no live hybrid agent exists. Decision: `_db_checks` returns `"clear"` directly for a
`hybrid=True` row; the `"hybrid"` verdict value and the `db_verdict` branch of `_agent_verdict` go. The
series of a D1 row is cleared, as today. A D1 row can carry a stored series from the flag-ON era.

**Why not convert them to SDK sessions:** the hybrid design records, as a user-verified behaviour, that
"a session resumed by the CLI is no longer usable through the SDK (the SDK-driven claude does not see the
CLI-era messages)" (`docs/archives/plans/2026-06-10-hybrid-claude-cli-mode-design.md` §2.1). An SDK
resume would answer without the CLI-era turns, silently. Freezing today's flag-OFF behaviour changes
nothing for most users: the flag is off by default, so these rows are already read-only for everyone who
did not set the env var, and they become read-only for those who did.

**Cost:** a small legacy surface keeps the word "hybrid". §4.6 lists it. Each kept item carries a
comment that names it as legacy.

### D2. The read side of old transcripts stays, under neutral names

Old hybrid user lines are strings (not content arrays), may wrap a multi-line paste in
`<pasted_content>`, and carry a `<twicc:attachments>` manifest whose entries end with `@<path>`
references into `<data>/hybrid/<id>/`. Ingest unwraps them (`context_injection.py`,
`compute_base.py` `_extract_attachments`), stores a `reference` key per manifest entry
(`context_injection.py:394`), and the frontend shows thumbnails through
`GET api/projects/<p>/sessions/<s>/items/<line>/attachments/<reference>` (`views.hybrid_attachment_image`,
`urls.py:138`), which reads the base64 `attachment` record of the JSONL.

All of it stays, because:

- the rows of D1 still render through it;
- a DB rebuild re-ingests raw JSONL (`README.md`, data rebuild), so the parser must still understand
  these lines;
- the paste unwrap also cleans multi-line pastes of plain `claude` CLI sessions the user runs outside
  TwiCC (fixture `tests/fixtures/claude_code_mode/bypass_files_shell.jsonl`, `"entrypoint": "cli"`);
- the string-content branch of `buildAttachmentStrip` also renders SDK `queued_command` string prompts
  (`attachmentStrip.js:384` `queuedAttachmentDisplay`, `UnknownEntry.vue:44`).

Renames (code names and comments only; no stored value changes):

| Today | After |
|---|---|
| `context_injection._HYBRID_FORMAT = "hybrid"` (in-memory only) and `UserTextSlot.format` value `"hybrid"` | `"string"` |
| `context_injection._HYBRID_REFERENCE_RE` | `_LEGACY_CLI_REFERENCE_RE` |
| `manifest.INLINE_LINE_HYBRID` | `INLINE_LINE_REFERENCE` |
| `ParsedManifest.hybrid_paths`, `ParsedManifest.hybrid` | `reference_paths`, `has_references` |
| `views.hybrid_attachment_image`, its sync helper `views._hybrid_attachment_image` (`views.py:1945`) and its private constants `_HYBRID_ATTACHMENT_*` | `legacy_attachment_image`, `_legacy_attachment_image`, `_LEGACY_ATTACHMENT_*`; the URL pattern (`urls.py:138`, no route name) stays byte-identical |
| frontend `HYBRID_REFERENCE`, `hybridAttachmentImageUrl`, option `hybrid` of `buildAttachmentStrip` / `messageAttachmentLayout`, `Message.vue` `hybridImageUrl` | `REFERENCE_PATTERN`, `referenceAttachmentImageUrl`, option `stringContent`, `referenceImageUrl` |

The stored `reference` key of `twicc_attachments.entries[]` keeps its name (stored data).

The **write side** goes: `build_manifest(..., hybrid_paths=...)` loses the parameter (its only caller is
`hybrid/agent.py`).

### D3. Timeline history keeps its rendering; nothing writes hybrid values any more

Stored `TimelineEvent` rows may hold `process.started.data.hybrid`, `process.ended.data.hybrid`, kill
reason `switch-hybrid` or `cli-exit`, settings reason `switch-hybrid`, and `awaiting_input.started` rows
with `data.request_type == "hybrid_terminal"`.

- **Writers go:** `ProcessStartedData.hybrid` and `ProcessEndedData.hybrid` (`src/twicc/core/timeline.py`)
  are deleted, and `timeline_hooks.py` stops writing the key. `validate_data` runs on writes only
  (`session_timeline.py:213`, `:395`; `timeline_backfill.py:47`) and `inherit_started_fields` copies
  declared fields only (`core/timeline.py:289-304`), so stored rows stay valid.
- **Readers stay:** `frontend/src/utils/timeline/describeEvent.js` (incl. `AUTOMATIC_SETTINGS_REASONS`
  `'switch-hybrid'`), `settingsDiff.js`, `waitSpeech.js` keep their branches for these values, with a
  "historical rows" comment, and their six i18n keys stay: `session.timeline.cliExited`,
  `session.timeline.hybridCli`, `session.timeline.settings.hybrid`, `session.timeline.switchHybrid`,
  `session.timeline.terminalHandled`, `session.timeline.waitingTerminal`.
- The backend TTS filter `_UNREAD_REQUEST_TYPE = "hybrid_terminal"` (`src/twicc/tts/wait_speech.py`)
  stays. Its comment says "no row carries it today"; keeping the filter is harmless. The comment states
  that the request type is legacy.

### D4. Startup cleanup of live leftovers

`src/twicc/legacy_hybrid.py` (the D1 module) also exposes `cleanup_legacy_hybrid_state() -> None`.

**Anchor.** `cli/run.py` calls it at every backend startup (idempotent), off the event loop
(`asyncio.to_thread`), **right after `cleanup_stale_process_runs()`** (`run.py:385-391`), so before
`start_shared_watch`, `recover_dispatched_moves()` / `restore_move_inputs()` (`run.py:468-470`) and
`orchestrators.start_all(...)` (`run.py:471`). The order has no functional weight (separate tmux
socket); the anchor is chosen for clarity. It never raises; it logs what it removed at INFO and failures
at WARNING.

Steps, in order:

1. Kill the legacy tmux server `"twicc-hybrid" + tmux_socket_suffix()` (name inlined in the module as a
   legacy constant):
   - Skip the step, with no subprocess, when the socket file
     `${TMUX_TMPDIR:-/tmp}/tmux-<uid>/twicc-hybrid<suffix>` does not exist. This is the normal case: no
     subprocess at boot for users who never enabled the mode.
   - Skip the step when no `tmux` binary is found.
   - Else run `tmux -L twicc-hybrid<suffix> kill-server` with a 5-second timeout. "No server running"
     is success. A timeout or another failure logs a WARNING.
   - After a successful kill or a "no server running" result, unlink the socket file (best-effort).
     tmux keeps the file after its server exits; without the unlink, D4 would spawn tmux at the next
     boot again. After a timeout or another failure, the file stays: the server may be alive.
   - This stops orphan `claude` processes of the old mode.
2. Remove `<data>/hybrid-hooks/` recursively (drop files, `.tmp`, `.status.json`) when it exists. After
   step 1 no hook command polls it any more.

`<data>/hybrid/<id>/` stays on disk: it holds copies of files the user attached (D1 rows). It is user
data; TwiCC does not delete it on its own. `.gitignore` keeps both its `/hybrid/` and `/hybrid-hooks/`
patterns, with a "legacy" comment: worktree data dirs created before the upgrade may still hold them.

`devctl.py kill-tmux` kills the terminal socket and, always, the legacy `twicc-hybrid<suffix>` socket
(cheap, idempotent). `devctl.py status` prints the terminal socket only. One test pins the D4 legacy
socket name to devctl's legacy name, for the default and a suffixed data dir.

**Browser side** (no new code; existing mechanisms):

- localStorage `twicc-settings`: `loadSettings` keeps schema keys only (`settings.js:333-345`);
  `initSettings` rewrites the stored object once when a stored key is not collected
  (`settings.js:1514-1528`). Removing both keys from the schema removes them from storage.
- IndexedDB draft records: hydration builds a fixed field list (`data.js:8058-8079`), and
  `serializeDraftSession` writes a fixed list (`frontend/src/utils/draftSessions.js:14-22`). A stored
  `hybrid` key is ignored and disappears at the next save.
- `localState.stagedHybrid` is memory-only (`data.js:993`).
- Not cleaned, harmless (§11): `disabledShortcuts` ids `toggleHybrid` / `toggleHybridInput`; in-flight
  and failed-send snapshots with `switchToHybrid: true`.

### D5. `AgentInfo.extra` is deleted

After the ephemeral removal, the hybrid agent is the only producer of `AgentInfo.extra`
(`hybrid/agent.py:180`, `{"mode": "hybrid", "terminal_blocked": ...}`). The field, its serialization
(`serialize_agent_info`, `src/twicc/agent/states.py:178`, `extra` at `:222-223`), and the frontend
passthroughs go:

- `frontend/src/composables/useWebSocket.js:1667` (`extra: msg.extra`, `process_state` handler);
- `frontend/src/stores/data.js:6777-6780` (`setProcessState`) and `:6929-6932` (initial snapshot).

`FailedSendBanner.vue` loses its `terminal_blocked` branch (`:55`). Do not confuse with unrelated
`extra` that stays: `toolStates[...].extra` (`data.js:854-855`, `:6276-6280`, `:6326`),
`useWebSocket.js:1796` (`tool_state`), `useWebSocket.js:1014-1075` (usage alert props),
`ToolResultLink.extra`.

### D6. Old clients: hybrid fields are ignored, never an error

- WS `set_session_hybrid`: the dispatch entry goes. The message falls to the existing "Unknown WebSocket
  message type" warning (`asgi.py:1139`), no reply. A stale tab reloads on the next frontend version
  check.
- `send_message.switch_to_hybrid` and creation `send_message.hybrid`: ignored. The send proceeds as a
  normal SDK send or creation. `create_session_from_payload` loses `allow_hybrid`.
- CLI/MCP and drop requests never accepted a hybrid flag (human-only switch). Nothing changes there.
- Synced settings `claudeHybridExplainerSeen` and `claudeHybridDefault` join
  `_GENERIC_OBSOLETE_SYNCED_SETTINGS_KEYS` (`src/twicc/synced_settings.py:243-255`): the frontend owns
  them as generic synced settings (`constants.js:194`, `:197`), and the ephemeral precedent
  (`ephemeralExplainerSeen`) uses this list. Dropped on read and from incoming patches.
- The env var `TWICC_CLAUDE_HYBRID_ENABLED` is no longer read. A leftover value is a no-op.
- A stale tab that opens `/ws/terminal/` with a `name=h:<id>` context: accepted limit (§11).

### D7. `devctl.py` keeps `seed_fresh_claude_config`

It seeds `hasCompletedOnboarding` / `theme` in a fresh worktree Claude home (`devctl.py:732`). Its
docstring says it exists for the interactive CLI of hybrid mode, but the integrated terminal also runs
`claude` by hand in such a home. It stays. Its docstring and the `setup_fresh_provider_homes` docstring
(`devctl.py:786`) drop the hybrid reason.

### D8. Diagnostics follow the SDK only

- `scripts/diagnose_claude_sdk.py`: O4 checks the SDK launch path only (no hybrid launch path left). O6
  stays: the SDK also answers AskUserQuestion with `updated_input={"questions": …, "answers": …}`
  (`src/twicc/providers/claude_code/pending_question.py:161`). Targets: the "NOT covered" hybrid bullet
  (`:30-33`) goes; texts at `:13`, `:15-17`, `:174`, `:197`, `:202` drop "hybrid"; probe code at `:147`,
  `:152`, `:167` drops the hybrid label.
- `scripts/diagnose_claude_title_sync.py`: the hybrid probe (`verify_hybrid_evidence`,
  `cleanup_hybrid_server`, `hybrid_probe`), the `--hybrid` flag, its NOT_RUN filter and the docstring
  sentence about tmux sessions (`:5`) go. The SDK checks stay green (CLAUDE.md requires this script
  after SDK updates).
- `scripts/diagnose_frontend_startup.py`: the mocked bootstrap drops `claudeHybridEnabled`.
- `docs/claude-sdk-updates.md`: the "Hybrid evidence" section (`:47-68`) and the tmux sentences
  (`:92-93`) go.

### D9. Texts

- Texts of removed surfaces go, with their keys, in all five locales (`en`, `fr`, `de`, `es`, `pt-BR`).
  §4.5 lists the exact keys.
- The D1 legacy texts get a new wording (same keys, all locales):
  - `session.history.hybridDisabled`: "This session ran in the hybrid Claude CLI mode, which was removed.
    You can read it, but it can't be resumed."
  - `backend.claude.hybrid_disabled`: "The hybrid Claude CLI mode was removed: this session can't be
    resumed." The backend default English text (`manager.py:1284-1286`, `ui_message_text(...)`) changes
    to the same wording.
  - `session.move.hybrid`: unchanged ("Hybrid sessions cannot move to another project.").
  - CLI/MCP move text `session_move_command.py:27` ("A hybrid session cannot be moved."): becomes "A
    session that ran in the removed hybrid CLI mode cannot be moved." The code `session_hybrid` stays.
- Shared texts that mention hybrid next to other cases drop the hybrid part only (example:
  `settings.shortcuts.goPendingHybrid` goes and the row always uses `settings.shortcuts.goPending`).
- `docs/i18n-glossary.md`: the "hybrid mode" row stays (the legacy and timeline keys still use the term);
  the hybrid examples in other rows go.
- `android/i18n/messages.json` holds no hybrid key: no Android regeneration.

### D10. Skills and living docs

- `twicc-send-message/SKILL.md`: `attachments_with_command` is Codex only.
- `twicc-session/move.md`: reworded as "Sessions that ran in the removed hybrid CLI mode, and subagents,
  cannot move." (D1 keeps the guard).
- `twicc-session/questions.md:40`: drops the `out_of_scope_reason` value `terminal_only`.
- `twicc-sessions/list.md`: checked, unchanged (the example payload keeps `"hybrid": false`; the field
  stays, D1).
- Plugin `version` **minor** bump (CLAUDE.md rule: a removal is minor; D10 removes the documented
  value `terminal_only` and a case of `attachments_with_command`) in `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` (covers
  `SKILL.md`, `move.md`, `questions.md`).
- `SKILLS-AND-CLI.md:273`: drops `terminal_only`.
- `README.md`: the billing paragraph drops the hybrid-mode sentences.
- `docs/tmux-probe-recipe.md`: the intro drops the hybrid claims; the recipe stays (generic CLI probing).

## 4. What goes

### 4.1 Files deleted

- `src/twicc/providers/claude_code/agent/hybrid/` (whole package: `__init__.py`, `agent.py`, `tmux.py`,
  `launch.py`, `hooks_watcher.py`, `signals.py`, `responses.py`).
- `frontend/src/components/message/HybridTerminalBlock.vue`, `HybridModeExplainer.vue`,
  `frontend/src/components/app/HybridAnnouncementDialog.vue`.
- Tests whose every case tests a removed behaviour: `tests/test_hybrid_code_mode_tracking.py`,
  `test_hybrid_completion.py`, `test_hybrid_composer_ready.py`, `test_hybrid_launch_bypass_dialog.py`,
  `test_hybrid_launch_chrome_onboarding.py`, `test_hybrid_pending_tool_input.py`,
  `test_hybrid_start_failure.py`, `test_hybrid_switch_hidden_gate.py`, `test_hybrid_switch_send_lane.py`,
  `test_hybrid_title_confirmation.py`. `tests/test_hybrid_attachment_delivery.py` and
  `tests/test_hybrid_completion.py` are deleted after their generic cases move (§7).
  `tests/test_hybrid_attachment_image_view.py` stays, renamed (D2, §7).

**Never deleted:** `src/twicc/core/migrations/0107_session_hybrid.py` (history; `0108` depends on it;
D1 keeps the column).

### 4.2 Backend runtime and wiring

- `settings.CLAUDE_HYBRID_ENABLED` and every reader; bootstrap key `claudeHybridEnabled`.
- `ClaudeCodeAgentManager` (`manager.py`): `read_hybrid_flag`, `_hybrid_signal_tasks`,
  `adopt_running_hybrid_sessions`, `handle_hybrid_hook`, `handle_hybrid_jsonl_signals`,
  `observe_hybrid_jsonl_signals` and its helpers, `_hybrid_trust_clamped`, `_settings_categories_for`,
  the `adopt` start branch, every `getattr(agent, "is_hybrid", False)` test, the `"!"` command rule for
  hybrid, the `on_delivered` forwarding to `start()`. `_create_agent` always builds `ClaudeCodeAgent`,
  after the D1 refusal. `_session_is_hybrid` becomes a thin async wrapper of `is_legacy_hybrid_session`
  (D1), used by `_create_agent` and `cron_restart.py:398`.
- `base_manager.py:271` `update_rehomed_agent`: the `is_hybrid` test.
- `ClaudeCodeAgent` (`agent.py`): the never-invoked `on_delivered` start parameter.
- `HYBRID_AGENT_SETTINGS_CATEGORIES` (`claude_code/constants.py`) and the `categories` parameter of
  `classify_agent_settings_changes` (`providers/helpers.py`).
- `AgentInfo.extra` (D5).
- WS (`asgi.py`): `set_session_hybrid` dispatch, `_handle_set_session_hybrid`, `_needs_hybrid_switch`,
  `_run_switch_hybrid`, `_switch_hybrid_in_lane`, every `switch_to_hybrid` use, the creation passthrough
  `"hybrid"`, `allow_hybrid=True`, the `"hybrid_switch"` gate origin. The detached interrupt spawn stays
  (its comment loses the hybrid reason only).
- Creation (`core/services/session_creation.py`): `allow_hybrid`, the `hybrid` payload read, the
  `backend.sessions.hybrid_disabled` refusal, `hybrid=` to `resolve_plan_target` and to
  `set_pending_session_attributes`. `PendingSessionAttributes.hybrid` and its watcher use
  (`providers/sessions_watcher.py` `create_session_sync`).
- `cli/run.py`: the hooks dir in the shared watch list, adoption (`run.py:597-604`), the hooks watcher
  lane and its shutdown cancel. The D4 call is added (D4 anchor).
- `terminal.py`: `HYBRID_TMUX_SOCKET_NAME`, the `h:` branch of `tmux_session_name`, `tmux_socket_for`
  (call sites use `TMUX_SOCKET_NAME`), `attach_only` in `_tmux_client_argv` / `spawn_tmux_pty`, the
  `hybrid_attach` block of the terminal WS, the imports it alone used.
- `paths.py`: `get_hybrid_dir`, `get_session_hybrid_dir`, `get_hybrid_hooks_dir` (D4 inlines the one
  path it needs).
- `provider_homes.provider_home_mismatches`; `pending_agent_settings.replace_pending_agent_settings`;
  `claude_code/trust.ensure_own_dirs_trusted`.
- Attachments: `PlanTarget.hybrid`, `resolve_session_hybrid` / `_read_session_hybrid`, the `hybrid`
  parameter of `resolve_plan_target` / `_resolve`, `is_hybrid_command` (Claude never refuses a command;
  the Codex refusal stays), `AttachmentPolicy.hybrid_native_kinds` and its Codex value
  (`codex/helpers.py:122`) and Claude value (`claude_code/helpers.py:118`), `build_manifest(hybrid_paths=)`.
- Watcher and compute: `ClaudeCodeSessionsWatcher._after_live_slice_committed` and its no-op
  `_after_compaction_synced` override; the base `_after_live_slice_committed` hook with its
  `committed` / `hook_errors` plumbing and `_locked_slice(committed=)`;
  `extract_completion_observations` (base and Claude), `completion_observations`,
  `LiveSyncUpdates.completion_observations`, `CompletionObservation`, `_code_mode_progress_tools`.
  The two positional `LiveSyncUpdates(...)` constructions in `src/` switch to keyword arguments
  (`compute_base.py:5691-5705`, `live_sync.py:151-163`): removing a field shifts `workflow_signals`.
- `providers/stop_errors.py`: `claude_stop_error`'s `api_error` parameter goes (its only caller is
  `claude_code/compute.py:3634`, inside `extract_completion_observations`), with the branch that needs
  it, its constants `_CLAUDE_CONTEXT_ERROR` / `_CLAUDE_CONTEXT_API_ERROR` (`:76-77`), and the docstring
  lines (`:12-13`, `:94-96`). SDK results never carried `api_error`, so SDK
  categories do not change. `CONTEXT` stays (Codex produces it, `:140`).
- Title: `ActiveTitleProcess.hybrid`, the hybrid branch of `TitlePublicationWorker._publish`, the
  `hybrid=` of `attach_claude_process_locked` / `TitleSyncCoordinator.attach_process`, `_Session.hybrid`
  and `_Session.hazard`, the hybrid wake in `_notify_title_evidence_after_commit`, the live-hybrid block
  of `title_automation` (`title_automation.py:51-55`).
- Pending requests: the `hybrid_terminal` → `terminal_only` branch of `providers/pending_question.py`;
  `hybrid_terminal` in the MCP event catalog description.
- Session move: the `is_hybrid` agent test in `session_move.py`.
- Timeline writers (D3).
- `auto_resume`: the `"hybrid"` verdict value and the `db_verdict` branch of `_agent_verdict` (D1).
- **Comments and docstrings** that describe hybrid behaviour in files that stay are reworded to the
  SDK-only behaviour (or deleted when they only described hybrid). Known spots: `base_agent.py:1861`,
  `exceptions.py:12`, `:18`, `stop_origin.py:9`, `turn_triggers.py:118`, `session_availability.py:9`,
  `mcp/identity.py:8`, `mcp/wiring.py:3`, `permissions.py:3-12`, `:48`, `:91`, `:156`,
  `workflow_synthesis.py:573`, `shared_file_watch.py:10`, `tmux_cleanup_task.py:21-22`, `:66-67`,
  `paths.py:220-222`, `sessions_watcher.py:862` (`_after_new_lines_synced` docstring names a Claude
  override that does not exist), `models.py:667` (becomes the legacy comment of D1).

### 4.3 Frontend

- `MessageInput.vue`: the hybrid toggle, dialog, staged switch, props `terminalAttention` /
  `terminalVisible`, emit `open-terminal`, `hybridToggle` in `defineExpose`, the `hasStagedHybrid`
  send spots, the collapsed-bar `#trailing` hybrid button (`:2190-2206`), CSS.
- `SessionItemsList.vue`: the terminal block, its refs and accordion panel `'terminal'`, `gotoTerminal`,
  `toggleTerminal`, `toggleHybrid`, their window listeners, the `gotoPendingRequest` no-pending →
  terminal fallback (`:546-552`), the terminal branches of `applyOpenBlock` (`:415`) and `focusBlock`
  (`:435`), the `hybrid_terminal` filter of `hasAnswerablePendingRequest`, the flag-ON footer-motion
  source (the `capturePin` watch keeps 3 sources), the CSS rule
  `.session-footer:has(.hybrid-terminal-block.maximized)` (`:3200`). The D1 notice stays, gated on
  `isHybridSession && !parentSessionId` only, with its CSS `.hybrid-disabled-notice` (`:3214`).
  (Amended: D1 now replaces the notice and the composer with a read-only banner, and the `capturePin`
  watch keeps 2 sources.)
- `App.vue`: `HybridAnnouncementDialog`, the `Alt+Shift+T` and `Alt+Shift+H` handlers, the hybrid
  fallback of `Alt+Shift+PageUp` and its `hybrid_terminal` filter (`:489`; after:
  `hasPending = !!head`).
- `SessionView.vue`: palette commands `session.focus-terminal`, `session.toggle-hybrid` (objects at
  `:2023-2057` and ids at `:1817-1818`); the `hybrid_terminal` filter of `session.focus-pending`.
- `stores/data.js`: `hybridAnnouncementActive`, `localState.stagedHybrid`, `isHybridStaged`,
  `setStagedHybrid`, `setDraftHybrid`, the `hybrid` field of `_resolveDraftFields` and its re-resolve in
  `setDraftProvider` / `moveDraftToProject`, the `!session?.hybrid` term of the mid-turn
  `noLineExpected` rule (`:4994`, the only mid-turn rule that reads `hybrid`), the `switchToHybrid`
  snapshot field,
  `extra` passthroughs (D5), draft hydration of `hybrid`.
- Draft serializer `serializeDraftSession` (`frontend/src/utils/draftSessions.js:14-22`, `hybrid` at
  `:17`) and `applyCreationSendMode` (`stores/data.js:1930-1940`, `payload.hybrid` at `:1933`, JSDoc at
  `:1924`): the `hybrid` field.
- `composables/useWebSocket.js:1667`: `extra` passthrough (D5).
- `stores/settings.js` + `constants.js`: `claudeHybridExplainerSeen`, `claudeHybridDefault`,
  `_claudeHybridEnabled` and their getters, setters, validators, `applyDefaultSettings` param, synced
  collection.
- `main.js`: `claudeHybridEnabled` bootstrap read.
- `shortcutRegistry.js`: `TOGGLE_HYBRID_INPUT`, `TOGGLE_HYBRID`, the `hybridEnabled` parameter.
- `SettingsPopover.vue`: `hybridEnabled` (`:365-370`), the `hybridAnnouncementActive` changelog gate
  (`:1340-1355`; the telemetry and provider-activation holds stay).
- `ProviderSettingsSection.vue`: the "Hybrid mode" group.
- `AgentSettingsPopover.vue`: `isHybrid` context and the `hybridHint` callout (D1 deliberate change).
- `providers/claude_code/helpers.js`: the `isHybrid` permission help branch (D1 deliberate change).
- `FailedSendBanner.vue`: `composerReadyAgain`, the `terminal_blocked` branch (D5), `switchToHybrid`
  retry/edit spots (`:142`, `:166`, `:189`).
- `WorkingAssistantMessage.vue`: `hybrid_terminal` pending key.
- `useTerminal.js`: `HYBRID_MIN_COLS`, `HYBRID_MIN_FONT_SIZE`, the `h:` branches of `shouldUseTmux`,
  `getWsUrl`, `scrollByLines`, `fitTerminal`.
- `TerminalInstance.vue`: the inline (non-pooled) fallback, i.e. the
  `inject('registerTerminal')` / `inject('unregisterTerminal')` branches (`:106-107`, `:139-147`). Its
  only provider was `HybridTerminalBlock.vue:98-99`. `poolKey` becomes required (no `default: null`);
  the only other user, `TerminalPool.vue:22`, always passes it.
- `PlanImplementationBody.vue:132`: `hybrid: false` in its creation frame.
- `share-session/shims/settingsStoreShim.js`: `isClaudeHybridEnabled`.
- `utils/focusChat.js:27`, `:32`: JSDoc names `Alt+Shift+T` and `'twicc:goto-terminal'`.
- **Comments** that describe hybrid behaviour in files that stay are reworded to the SDK-only behaviour.
  Known spots: `GoalBlock.vue:7`, `PendingRequestForm.vue:96`, `:144`, `SessionItem.vue:1164`,
  `ApiError.vue:155`, `SessionHeader.vue:128`, `:394`, `:418`, `TelemetryNoticeDialog.vue:4`, `:22`,
  `:54`, `TerminalPool.vue:8-9`, `TerminalInstance.vue:32`, `:104`, `useFooterMotion.js:5`,
  `useSessionAgentSettings.js:658`, `useTerminal.js:1532`, `pendingRequestDraftStorage.js:10`,
  `providers/claude_code/helpers.js:199`, `stores/data.js:744-752`, `:1281`, `:1322`, `:4988`, `:7975`,
  `SessionItemsList.vue:262`, `:383-387`, `:402`, `:2826`, `:2929-2932`, `:2978-2980`,
  `PendingRequestBody.vue:453-457`, `MessageInput.vue:92-93` (the `hasPanelAbove` prop stays),
  `:2622`, `WorkingAssistantMessage.vue:68`, `App.vue:464-467`, `:485-487` (the `Alt+Shift+PageUp`
  handler stays), `stores/data.js:2250`, `:2310` (JSDoc of `_resolveDraftFields` and
  `moveDraftToProject`). `SessionItemsList.vue:509` ("or the hybrid notice appears") is a D1 legacy
  reference and may stay.
- **Rebuild:** `cd frontend && npm run build`. Two reasons: the shim above, and the D2 rename (the share
  bundle compiles `claude_code/Message.vue`, `attachmentStrip.js`, `WorkingAssistantMessage.vue`,
  `vite.config.share.js:19-24`). Build output is not tracked.
- Unchanged for D1 rows: `SessionListItem.vue`, `SessionMoveDialog.vue`, `useSessionMove.js` (the move
  entry stays disabled with `session.move.hybrid`; `session_hybrid` stays known).
- i18n: the keys of §4.5.

### 4.4 Public surfaces removed

| Surface | Item |
|---|---|
| Env var | `TWICC_CLAUDE_HYBRID_ENABLED` (no-op) |
| REST bootstrap | `claudeHybridEnabled` |
| WS client→server | `set_session_hybrid`; `send_message.switch_to_hybrid`; creation `send_message.hybrid` (D6) |
| WS server→client | process field `extra` (D5) |
| Pending request type | `hybrid_terminal` (live); CLI/MCP `out_of_scope_reason` value `terminal_only` |
| Error codes | `hybrid_composer_busy` |
| Error i18n keys | `backend.sessions.hybrid_disabled`; `backend.websocket.hybrid_*`; the `backend.claude.*` hybrid launch/paste keys of §4.5 |
| tmux | socket `twicc-hybrid<suffix>` (killed by D4), sessions `twicc-hybrid-<id>`, terminal context `h:` |
| Synced settings | `claudeHybridExplainerSeen`, `claudeHybridDefault` (obsolete, D6) |
| Shortcuts | `toggleHybrid` (`Alt+Shift+H`), `toggleHybridInput` (`Alt+Shift+T`) |
| Palette | `session.focus-terminal`, `session.toggle-hybrid` |
| Window events | `twicc:toggle-hybrid`, `twicc:toggle-terminal`, `twicc:goto-terminal` |
| Settings panel | Claude "Hybrid mode" group |
| Script flag | `diagnose_claude_title_sync.py --hybrid` |

**Kept:** the Codex error code `attachments_with_command` (`ERROR_WITH_COMMAND`), its key
`backend.codex.attachmentsWithCommand` and the planner key `backend.attachments.with_command`. Only the
hybrid-only key `backend.claude.attachments_with_command` goes. Also kept (D1, D2, D3): session field
`hybrid` (row and CLI/MCP projection), move code `session_hybrid`, the 9 keys of §4.5 "Kept", the legacy
image endpoint, `backend.claude.native_manifest_mismatch` (SDK).

### 4.5 i18n keys

Today all five locales hold the same 5091 keys. **82 keys are deleted, in all five locales:**

| Prefix | Keys |
|---|---|
| `agentSettings.claude.` | `hybridPermission` |
| `commands.context.` | `openClaudeTerminal`, `toggleHybrid` |
| `composer.hybrid.` (10) | `draftTooltip`, `enableTooltip`, `permanentTooltip`, `stagedTooltip`, `startAction`, `startIntro`, `startTitle`, `switchAction`, `switchIntro`, `switchTitle` |
| `hybrid.announcement.` (5) | `dontShowAgain`, `intro`, `mode`, `ok`, `title` |
| `session.agentSettings.popover.` | `hybridHint` |
| `composer.sendConfirmation.` | `dontShowAgain` (only reader: the hybrid dialog, `MessageInput.vue:2576`) |
| `session.failedSend.` | `readyAgain` |
| `session.hybridExplainer.` (32) | `activation`, `activationLead`, `activationTitle`, `automatic`, `automaticLead`, `change`, `changeDate`, `changeLead`, `changeTitle`, `input`, `inputLead`, `maintenance`, `maintenanceLead`, `need`, `oneWay`, `oneWayLead`, `orchestration`, `orchestrationLead`, `plan`, `planLead`, `preserved`, `preservedLead`, `streaming`, `streamingLead`, `summary`, `summaryNew`, `terminal`, `terminalLead`, `thinking`, `twiccTitle`, `warning`, `warningLead` |
| `session.working.` | `waitingTerminal` |
| `settings.providers.` | `hybridDefault`, `hybridMode` |
| `settings.shortcuts.` | `goPendingHybrid`, `toggleHybrid`, `toggleHybridInput` |
| `terminal.hybrid.` (10) | `answerTerminal`, `answerUi`, `blocked`, `blockedOpen`, `hide`, `maximize`, `placeholder`, `refresh`, `restore`, `title` |
| `backend.claude.` (9) | `first_paste_failed`, `hybrid_stopped_before_delivery`, `hybrid_composer_busy`, `attachments_with_command`, `attachment_path_whitespace`, `hybrid_tmux_required`, `tmux_create_failed`, `tmux_load_failed`, `tmux_paste_failed` |
| `backend.sessions.` | `hybrid_disabled` |
| `backend.websocket.` (3) | `hybrid_disabled`, `hybrid_session_required`, `hybrid_visible_session` |

**Kept (9):** `backend.claude.hybrid_disabled`, `session.history.hybridDisabled`, `session.move.hybrid`,
and the six timeline keys of D3. After the deletion the five locales hold the same 5009 keys. No test
catches an unused key (`frontend/src/i18n/index.test.js` checks parity and that `.vue` files reference
existing keys), so the plan verifies the list by grep.

### 4.6 Legacy D1 surface (kept, commented as legacy)

Backend:

- `Session.hybrid` column (`models.py:667-673`) and its serializer field (`serializers.py:167`, `:293`).
- `src/twicc/legacy_hybrid.py`: `is_legacy_hybrid_session` (D1) and `cleanup_legacy_hybrid_state` (D4).
- `ClaudeCodeAgentManager._create_agent` refusal (`backend.claude.hybrid_disabled`, new wording) and
  the `_session_is_hybrid` wrapper.
- `cron_restart.py:398-403` refusal.
- `manager.py:513` `_send_saved_content`: a `held` move-recovery record of a D1 row raises
  `move_changed` (other phases: §2).
- `auto_resume._db_checks`: `"clear"` for a D1 row.
- `session_move_targets.py:115-116` (code `session_hybrid`); `session_move_command.py:27` text (D9).
- `session_move.py:170` `_apply_edit` and `session_move_socket.py:438` filters `hybrid=False`.
- `.gitignore` patterns `/hybrid/` and `/hybrid-hooks/`; `devctl.py` legacy socket in `kill-tmux`.

Frontend:

- Footer read-only banner (amended D1: it replaces the composer, like a stale session; it replaces the
  notice at `SessionItemsList.vue:2965-2975` and its CSS `:3214`), key `session.history.hybridDisabled`.
- Move entry disabled (`SessionListItem.vue:757`, `:1142`, `:1156-1159`), `SessionMoveDialog.vue:31`,
  `useSessionMove.js:13`, `utils/sessionMoveEligibility.js:1` (comment), key `session.move.hybrid`.

## 5. What stays (look-alikes and shared behaviour)

### 5.1 Backend

- `ProviderHelpersRegistry.purge_env_vars` and the boot `CLAUDE_CODE*` purge (SDK and terminals).
- `FORCED_CLI_SETTINGS`, `FORCED_CLI_ENV`, `MCP_CLI_ENV` (SDK launch, `agent.py:64`, `:1411-1413`).
- Integrated terminal: `TMUX_SOCKET_NAME`, `tmux_socket_suffix`, `tmux_cleanup_task.py`,
  `purge_tmux_global_env`, `sanitize_terminal_env`.
- `permissions.py` (all its functions; the SDK agent imports them), `code_mode` helpers,
  `claude_global_config_path`, the project-trust read/write of `claude_code/trust.py` (`_mutate_trust`,
  `write_trust`, `clear_trust`).
- `pending["on_delivered"]` release of parked attachments (SDK).
- `session_move_gate` tickets (only the `"hybrid_switch"` origin string disappears from writers).
- Deterministic MCP tokens (`mcp/identity.py`).
- `is_interruption_marker` and its SYSTEM classification; `agent-name` / `agent-color` SYSTEM types;
  `is_command_message`; `<local-command-stdout>` handling; `extract_title_observations`;
  `TitleSyncCoordinator` / `TitlePublicationWorker` SDK path; `_after_tool_result_broadcast`;
  `_after_new_lines_synced` hooks; `_overrides_hook` (`sessions_watcher.py:2096`).
- `ERROR_WITH_COMMAND` / `attachments_with_command` for Codex; `backend.attachments.with_command`.
- `stop_errors.claude_stop_error` / `claude_resume_blocked` (SDK), without `api_error` (§4.2).
- Unrelated senses of "hybrid": `src/twicc/telemetry/install_method.py`,
  `twicc-orchestration/examples/architecture-decision.md`.

### 5.2 Frontend

- Integrated terminal tmux code in `useTerminal.js`, `terminalUseTmux`, `terminalTmuxConfigPath`,
  terminal shortcuts.
- `restoreIfMinimized` (`PendingRequestForm.vue`), used by the footer accordion.
- `buildAttachmentStrip` string-content branch (renamed, D2).
- Timeline renderers (D3).
- `SessionHeader.vue` 17-second interrupt safety net (generic; comments reworded).
- `TelemetryNoticeDialog.vue` and `telemetryNoticeActive` (comments reworded, §4.3).
- `PendingRequestBody.vue` `modeOptions` fallback (harmless; comment reworded).
- Unrelated sense of "hybrid": `frontend/src/components/sidebar/SidebarRail.touch.test.js:115`, `:136`
  ("hybrid touch": touch plus mouse input).

### 5.3 No compute version bump

The two hybrid-era classification changes that bumped `CLAUDE_CODE_COMPUTE_VERSION` (`223f19f58`,
`4c9e12332`) serve every Claude session and stay. `extract_completion_observations` fed an in-memory live
signal only. The paste unwrap is ingest-time and stays.

## 6. Behaviour to preserve (regression contract)

1. **Claude SDK sessions:** create, send, mid-turn send, stop, interrupt, resume, settings changes (live,
   idle, startup categories), approvals, AskUserQuestion, code mode, attachments (native kinds,
   manifests), title sync and publication, crons, auto-resume, move, move recovery, stop categories.
2. **Codex sessions:** unchanged, including the attachment command refusal and its native kinds.
3. **Integrated terminal:** session, project, workspace and global terminals, with and without tmux; the
   reaper; `devctl.py kill-tmux`.
4. **D1 rows:** listed, readable, thumbnails shown; send refused with the new message; no move, no cron
   restart, no auto-resume (series cleared, with no live agent), no move-recovery replay; footer notice
   shown; the agent-settings popover shows no hybrid text (deliberate change).
5. **Old transcripts:** a re-ingest of a hybrid JSONL line yields the same stored content as today
   (unwrapped paste, manifest entries with `reference`); a plain external CLI multi-line paste is still
   unwrapped.
6. **Timeline:** old rows with hybrid values render as today; new rows carry no `hybrid` key.
7. **Footer:** pending form, goal bar, composer, accordion, footer motion; `Alt+Shift+PageUp` goes to the
   pending request when one exists.
8. **Watcher:** live slices, compaction, tool-result broadcasts, Codex hooks, one-hop slice ordering,
   workflow signals.
9. **Startup:** D4 runs right after the ProcessRun cleanup, before move recovery and the orchestrators;
   a missing tmux binary, a missing socket file or a missing directory is not an error; with no socket
   file, D4 spawns no subprocess.
10. **Settings:** obsolete synced keys are dropped; other synced settings unchanged.
11. **User Claude config:** project-trust writes keep every other key of `~/.claude.json`; an unreadable
    file is never rewritten.

## 7. Tests

### 7.1 Backend

- **Rule.** Every test file that matches the command below is classified by the plan, file by file:
  delete the file, delete cases, adapt cases, or keep (allowlisted). No match may stay unclassified.

  ```bash
  git grep -l -E 'agent\.hybrid|HybridClaudeAgent|is_hybrid|hybrid=|hybrid_paths|CLAUDE_HYBRID_ENABLED|_session_is_hybrid|read_hybrid_flag|completion_observations|_after_live_slice_committed|attach_only|HYBRID_TMUX|terminal_only|hybrid_terminal|ActiveTitleProcess\(|PlanTarget\(|LiveSyncUpdates\(|_locked_slice|api_error=' -- tests
  ```

  The plan also classifies every hit of `git grep -l -i hybrid -- tests`.
- **Delete** the files of §4.1. Known hybrid-only cases inside mixed files: title sync / publication /
  integration / observations / automation hybrid cases, `tests/test_completion_wait_tokens.py`
  (`test_hybrid_initial_paste_waits_for_native_ingress_and_durable_receipt`),
  `tests/test_timeline_message_associations.py` (cases that import `tests.test_hybrid_completion`),
  `tests/test_mcp_events_commands.py` (`test_hybrid_observations_preserve_prompt_command_and_interruption_signals`),
  `hybrid_terminal` cases in `tests/test_pending_question.py`, `tests/test_provider_homes.py`
  `provider_home_mismatches` cases, `build_manifest(hybrid_paths=)` cases of
  `tests/test_composer_attachment_manifest.py`, watcher hook monkeypatches in
  `tests/test_watcher_one_hop_slice.py` (keep its ordering cases that do not need the hook), the hybrid
  socket test of `tests/test_tmux_socket_names.py` (`:71-76`; terminal cases stay), the `api_error`
  case of `tests/test_stop_errors.py` (`:20-23`; `invalid_request` → `refused` stays covered by the
  parametrized case at `:13`).
- **Rewrite before delete:** `tests/test_claude_own_dirs_trust.py:30-46` (every other key of the user
  config is kept) and `:68-72` (an unreadable file is never rewritten) are rewritten against
  `write_trust`. Then the `ensure_own_dirs_trusted` cases are deleted.
- **Known mixed files** (not exhaustive; the rule above is): `tests/test_claude_turn_trigger_stream.py`,
  `test_agent_start_failure.py` (also uses `backend.claude.hybrid_disabled` as sample data at `:87-91`:
  check its assertions against the new wording), `test_thread_lanes_agents.py`,
  `test_claude_forced_cli_env.py`, `test_claude_forced_cli_settings.py`, `test_server_env.py`,
  `test_provider_home_propagation.py`, `test_shared_file_watch.py`, `test_shell_notice_claude.py`,
  `test_claude_code_mode_resume.py`, `test_claude_permission_updates.py`, `test_claude_ui_messages.py`,
  `test_claude_title_diagnostic.py`, `test_claude_title_decisions.py`, `test_projectless_launch.py`,
  `test_pending_session_attributes_race.py`, `test_mcp_events_turns.py`, `test_timeline_origin_markers.py`,
  `test_timeline_origin_process.py`, `test_timeline_question_answers.py`, `test_timeline_title_settings.py`,
  `test_core_ui_messages.py`, `test_timeline_model.py`, `test_timeline_process_hooks.py`,
  `test_timeline_provider.py`, `test_claude_title_observations.py`, `test_claude_title_publication.py`,
  `test_attachment_drop_requests.py`, `test_composer_attachment_send.py`, `test_session_availability.py`,
  `test_cron_resume_restore.py`, `test_compute_shutdown.py`, `test_title_auto_task.py`,
  `test_auto_resume.py`, `test_tts_wait_speech.py`, `test_devctl_provider_homes.py`,
  `test_send_message_row_project.py`, `test_claude_rehome_watcher.py`, `test_session_rehome_effects.py`,
  `test_slice_session_row_reads.py` (`:342-344` passes the hook to `_locked_slice` positionally: drop
  the hook argument and the `hooked` assertions at `:388`, `:417`; keep the row-read assertions), and
  the files with positional `PlanTarget(...)`: `test_attachment_only_messages.py:185`,
  `test_attachment_pipeline_roundtrip.py:43-44`, `test_codex_attachment_delivery.py:56`,
  `test_composer_attachment_commit.py:33`.
- **Adapt:** drop hybrid kwargs or attributes; switch `PlanTarget(...)`, `LiveSyncUpdates(...)` and
  `ActiveTitleProcess(...)` constructions to keyword arguments; rename D2 symbols; replace mocks of
  `_session_is_hybrid` / `read_hybrid_flag` by the D1 helper; drop `CLAUDE_HYBRID_ENABLED` overrides.
- **Keep, renamed:** `tests/test_hybrid_attachment_image_view.py` → `tests/test_legacy_attachment_image_view.py`;
  `tests/fixtures/claude_code_mode/hybrid_session.jsonl` stays (real interactive-CLI transcript, used by
  `tests/test_claude_code_mode_helpers.py:105`).
- **Move** the generic cases of `tests/test_hybrid_attachment_delivery.py` (two relocations and one
  rewrite) and the one generic case of `tests/test_hybrid_completion.py` before deleting those files.
  The plan names them.
- **Add:**
  - D1: a `hybrid=True` row refuses send/resume with `backend.claude.hybrid_disabled` (new wording);
    keeps `session_hybrid` on move; has its auto-resume series cleared with **no live agent**; is
    refused by cron restart; a `held` move-recovery record raises `move_changed`. An SDK row is
    unaffected.
    `is_legacy_hybrid_session` returns `False` without a row.
  - D4: `cleanup_legacy_hybrid_state` kills the legacy socket (fake tmux), removes `hybrid-hooks/`,
    keeps `hybrid/`; spawns no subprocess when the socket file is absent; survives a missing tmux, a
    missing dir, a failing kill and a kill timeout; unlinks a stale socket file after "no server
    running", so the next run spawns nothing. `cli/run.py` calls it after
    `cleanup_stale_process_runs` and before `restore_move_inputs` and `orchestrators.start_all`. The
    legacy socket name equals devctl's legacy name (default and suffixed data dir).
  - D6: a creation frame with `hybrid: true` creates a normal SDK session; a send with
    `switch_to_hybrid: true` is a normal send; `set_session_hybrid` gets no reply and changes nothing;
    the two synced keys are dropped as obsolete.
  - D3: a new `process.started` row has no `hybrid` key; a stored row with `hybrid: true` still
    validates on read paths and renders.
  - D5: process-state payloads carry no `extra`.
  - D2: renamed symbols keep the re-ingest result of a hybrid fixture line byte-identical.
- **Coverage that only hybrid tests held** and that still matters for the SDK: SDK forced env,
  OpenRouter key purge for the SDK, lane cleanup on a failed start, markerless Claude candidate final,
  user-config key preservation (rewrite above). The plan checks each against existing SDK tests and
  adds the missing ones.

### 7.2 Frontend

| Test file | Action |
|---|---|
| `styles/footer-motion.test.js` | ADAPT: drop `TERMINAL` (`:128`); the Transition list loses `['HybridTerminalBlock']`; the notice `v-if` is `isHybridSession && !parentSessionId`; the `capturePin` watch keeps 3 sources; the selector list loses the terminal rule |
| `styles/hasGuard.test.js:50` | ADAPT: drop the `.hybrid-terminal-block.maximized` row |
| `stores/creationSendMode.test.js:33-45`, `:51` | ADAPT: assert `'hybrid' in payload === false` |
| `stores/ephemeralLeftovers.test.js:57`, `:314` | ADAPT: drop the store stub field and the `payload.hybrid` assertion |
| `utils/draftSessions.test.js:7`, `:18` | ADAPT: assert the record has no `hybrid` key |
| `stores/moveDraftToProject.test.js:26-43` | ADAPT: drop `hybrid`, keep the provider assertion |
| `stores/midTurnStore.test.js:262-270` | ADAPT: drop the `'Claude hybrid in turn'` case and the `hybrid` field |
| `stores/processSnapshots.test.js:34`, `:41`, `:45`, `:94` | ADAPT: drop `extra` and the `bag` assertions |
| `utils/asyncQuestionSendRecovery.test.js:324-381` | ADAPT, **not delete**: keep the generic coverage (answers and attachment refs in one frame, post-send typing kept, only the sent record forgotten); drop `switch_to_hybrid` (`:375`) and the `setStagedHybrid` / `isHybridStaged` stubs (`:332`, `:359`, `:386`, `:395`, `:480`) |
| `composables/useSessionMove.test.js:270`, `:280` | ADAPT: keep `switchToHybrid: true` in the legacy retry entry (`:270`); `:280` asserts that the frame has no `switch_to_hybrid` key; keep `:751` (`session_hybrid`, D1) |
| `utils/shortcutRegistry.test.js:13`, `:71-80` | DELETE the hybrid case; ADD one assertion that the `goPending` row uses `settings.shortcuts.goPending` |
| `utils/shortcutDrift.test.js:78` | ADAPT: drop `hybridEnabled: true` |
| `utils/attachmentStrip.test.js` | ADAPT: rename to `referenceAttachmentImageUrl` / `stringContent` (`:10`, `:124-172`, `:238-246`, `:344`, `:396`), the source scan at `:569-570` uses the new name; keep every case |
| `components/message/MessageInput.selectionSend.test.js:38` | ADAPT: drop the `isHybridStaged` stub |
| `i18n/sessionNotificationErrors.test.js:60` | ADAPT: drop `composerReadyAgain` |
| `stores/peerDraftLinks.test.js:35` | ADAPT: drop `isClaudeHybridEnabled` from the stub |
| `stores/timelineSpeech.test.js:1832-1834`, `utils/timeline/waitSpeech.test.js:32-34`, `utils/timeline/describeEvent.test.js`, `utils/timeline/settingsDiff.test.js:61`, `components/timeline/TimelineEventRow.test.js` | KEEP (D3, allowlist) |
| `components/session/SessionMoveDialog.flow.test.js:222-229` | KEEP (D1, allowlist) |
| `components/sidebar/SidebarRail.touch.test.js:115`, `:136` | KEEP (unrelated sense, allowlist) |

Paths are relative to `frontend/src/`. **Add:**

- D5: `setProcessState` and the initial snapshot store no `extra`.
- D6: mirror `stores/settingsPersistence.test.js:53-62`: both keys leave `SYNCED_SETTINGS_KEYS`, the
  schema and the collected set; no reader is left; the localStorage rewrite removes them.
- Drafts: `serializeDraftSession` and `applyCreationSendMode` write no `hybrid`; hydration of a stored
  record with `hybrid: true` yields a draft with no `hybrid` field.
- The composer has no hybrid control on Claude drafts and sessions; the footer of a D1 row shows the
  notice; `buildShortcutGroups` has no hybrid row; `shortcutDrift.test.js` passes.

## 8. Docs

### 8.1 Living docs updated

`README.md`, `docs/claude-sdk-updates.md`, `docs/tmux-probe-recipe.md`, `docs/i18n-glossary.md`,
`SKILLS-AND-CLI.md`, the skill files of D10 (`twicc-send-message/SKILL.md`, `twicc-session/move.md`,
`twicc-session/questions.md`) and the plugin version, `CLAUDE.md` / `AGENTS.md` only if they mention
hybrid (today: no hit). `RPC-API.md` is checked by the residual grep. `CHANGELOG.md` only on explicit
owner request.

### 8.2 Historical docs untouched

`docs/archives/`, every dated file in `docs/plans/` except this design and its plan, released
`CHANGELOG.md` sections.

## 9. Coupling with the ephemeral removal

The ephemeral removal ran first on the same branch (head `fd9e742e8`). What it left that this design
uses:

- `AgentInfo.extra` has one producer left (hybrid): D5 deletes it.
- `PlanTarget` lost `ephemeral`; it still has `hybrid`.
- The draft serializer is `frontend/src/utils/draftSessions.js` `serializeDraftSession`; the creation
  payload helper is `stores/data.js` `applyCreationSendMode` (§4.3).
- `ephemeralExplainerSeen` sits in `_GENERIC_OBSOLETE_SYNCED_SETTINGS_KEYS`; the two hybrid keys join
  it (D6).
- The frontend D5 purge of the ephemeral removal and IndexedDB v12: unchanged by this design. Draft
  records with a `hybrid` key are ignored at hydration (no purge needed, D4 browser side).

## 10. Verification

1. Backend suite and frontend suite green; `uvx ruff check` on changed files clean.
2. `cd frontend && npm run build` (non-HMR share bundle touched, §4.3).
3. `uv run python scripts/diagnose_claude_title_sync.py --live --yes --json` and
   `uv run python scripts/diagnose_claude_sdk.py --live --yes`: no FAIL, no INCONCLUSIVE.
4. `scripts/diagnose_frontend_startup.py` passes, run as its docstring says: build into a scratch
   directory outside the repo (`cd frontend && npx vite build --outDir <absolute-path>`), then
   `uvx --with playwright python scripts/diagnose_frontend_startup.py --build-dir <absolute-path> --browser <chromium-executable>`.
5. Residual grep. Both commands return only allowlisted hits:

   ```bash
   git grep -n -i hybrid -- src frontend/src scripts devctl.py tests ':(glob)docs/*.md' README.md SKILLS-AND-CLI.md RPC-API.md .gitignore
   git grep -n -E 'terminal_only|hybrid_terminal|is_hybrid|attach_only|completion_observations|claudeHybrid' -- src frontend/src scripts devctl.py tests ':(glob)docs/*.md' README.md SKILLS-AND-CLI.md RPC-API.md
   git grep -n -E "startsWith\('h:'\)|goto-terminal|toggle-terminal|focus-terminal|terminal_blocked|registerTerminal|composerReadyAgain|extra: (msg|p|extra)\.extra\b" -- frontend/src ':!*.test.js'
   ```

   The third grep catches frontend leftovers without the word "hybrid"; it must return no hit. It skips
   test files: an absence test names the pattern it asserts gone, and the suites prove that no test
   still relies on the removed code. A
   `node` one-liner over the five locale JSON files checks that none of the 82 keys of §4.5 is left
   and that each locale holds 5009 keys.

   Allowed: the §4.6 legacy surface and its texts (D9), D2 kept endpoint URL and `reference` key
   comments, D3 timeline readers, keys and the TTS filter (`hybrid_terminal` stays there), the D4
   module, `0107_session_hybrid.py` and `0108`'s dependency on it, the fixture `hybrid_session.jsonl`,
   the `docs/i18n-glossary.md` row, the `.gitignore` legacy patterns, this design and its plan,
   unrelated senses (§5.1, §5.2), the obsolete-key list (D6), and the tests of these. Comments that
   describe removed behaviour are never allowlisted (§4.2, §4.3). The plan lists the exact allowlist.
6. Manual smoke test in the worktree: Claude SDK session create/send/stop; integrated terminal with tmux;
   a D1 row (set `hybrid=True` on a worktree test row) shows the notice and refuses a send; startup with a
   fake `twicc-hybrid<suffix>` tmux server and a `hybrid-hooks/` dir cleans both.

## 11. Accepted limits

- D1 rows keep the word "hybrid" in a few user-visible texts and in the session payload.
- `<data>/hybrid/` stays on disk until the user deletes it.
- `~/.claude.json` trust entries that the mode wrote for TwiCC's own dirs stay (harmless; TwiCC does not
  edit the user's Claude config for cosmetics).
- A stale browser tab sending a hybrid frame gets no error; it behaves as an SDK tab after its reload.
- A stale tab that opens a terminal with an `h:<id>` context (flag-ON users only) gets a plain shell on
  the terminal socket (`terminal.py:976-994`, tmux session `twicc-h_<id>`, cwd `$HOME`). It never runs
  anything by itself. With `tmux=1` (`terminal.py:190-194`), a never-used, detached session is reaped
  after 7 days (`UNUSED_TMUX_MAX_AGE_SECONDS`), unless `TWICC_NO_TMUX_CLEANUP` is set. Without `tmux=1`
  it is a raw shell that ends with the WebSocket.
- A flag-ON user who upgrades with live hybrid sessions loses their in-flight turns: D4 kills the CLI.
- `disabledShortcuts` may keep the ids `toggleHybrid` / `toggleHybridInput` (the validator accepts any
  string, `settings.js:240`; the gate is a plain `includes`, `shortcutGate.js:12`). Harmless.
- IndexedDB in-flight and failed-send snapshots may keep `switchToHybrid: true`. Retry and edit ignore
  it, and the backend ignores `switch_to_hybrid` (D6).
- A persisted failed send that carries a deleted i18n key shows its stored English text:
  `toLocalMessageDescriptor` rejects a key unknown in `en` (`frontend/src/i18n/messageDescriptors.js:56`),
  `remoteUiMessage` falls back to the stored text (`remoteMessages.js:6-8`), and `FailedSendBanner.vue:61-64`
  checks `te(messageKey)`.
- A persisted move-recovery record whose ticket origin is `"hybrid_switch"` follows the normal
  recovery phases on an SDK row. On a D1 row it follows §2: `held` raises `move_changed`, unconfirmed
  `withdrawing` raises `move_send_uncertain`, confirmed completes without a send.
