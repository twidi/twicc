# Remove the Claude hybrid CLI mode — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for
> tracking.

**Goal:** remove the Claude hybrid CLI mode completely, keep former hybrid rows read-only, and change no
other behaviour.

**Architecture:** the removal runs from the tests inward. Task 1 saves the generic tests held by hybrid
test files and fills the SDK coverage holes. Then the frontend goes, from the entry points to the store
(Tasks 2-5). Then the backend: first the entry points and the D1 helper (Task 6), then the runtime
(Task 7), the startup cleanup (Task 8), and the dead plumbing that the runtime leaves (Tasks 9-12). Last
come diagnostics and docs (Task 13), the comment sweep and residual greps (Task 14), and the full
verification (Task 15). Every task leaves both suites green.

**Tech stack:** Django 6 ASGI, Channels, pytest; Vue 3, Pinia, `node --test`; Typer CLI; tmux.

**Spec:** `docs/plans/2026-12-08-remove-hybrid-claude-cli-design.md` (cited as "spec §N" / "spec Dn").
Read it before any task. It holds the decisions, the exact lists (files, keys, comments, legacy surface),
the regression contract (spec §6) and the test rules (spec §7). This plan does not repeat those lists:
each task names the spec bullets it implements. Line numbers in the spec and here are at `fd9e742e8`;
re-find by name.

## Global constraints

- Checkout: `/home/twidi/dev/twicc-poc/.worktrees/feature-remove-ephemeral-and-hybrid`. Prefix every
  command with `cd <checkout> && `. Never touch the main checkout.
- Heavy commands run under a memory cap:
  `timeout -k 5 <seconds> systemd-run --user --scope --quiet -p MemoryMax=4G -p MemorySwapMax=0 -- <command>`;
  only the full backend suite uses `MemoryMax=6G`. No large regex repetition (`{0,N}` with a big N) on a
  big corpus. Never `assert.deepEqual` on DOM nodes, Vue instances or stores.
- Backend suite: `uv run pytest -q` (about 11 minutes; use a 1300 s timeout). Frontend suite:
  `cd frontend && npm test`.
- Baseline on `fd9e742e8`: backend 19657 passed / 144 skipped; frontend 6977 passed. Every drop in the
  pass count must be a deleted hybrid-only test or a test that moved. Each task reports its counts and
  lists the tests it deleted.
- Python: `uv run …` only; `orjson`, never `json`; lint changed files with `uvx ruff check <files>`.
- Never edit `docs/archives/`, dated files of `docs/plans/` other than the spec and this plan,
  `frontend/public/whats-new/`, or a dated CHANGELOG section. No CHANGELOG entry.
- Never edit or delete `src/twicc/core/migrations/0107_session_hybrid.py`. No new migration.
- Git: `git add` file by file (never `-A` / `.`); Conventional Commit, lowercase summary, a body, and the
  trailer `Co-Authored-By: Claude <model name> <noreply@anthropic.com>`. Never `git stash`,
  `git checkout -- <path>`, `git restore`, `git reset --hard`, `git clean`.
- Do not run `npm install`/`npm ci`, `migrate`, or `uv add`. Do not restart the main servers.
- i18n: every key change touches the 5 catalogs `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`.
  Each task deletes, in the 5 catalogs, the keys of spec §4.5 that the task names; before deleting, the
  reader check `git grep -n "<key>" -- src frontend/src ':!frontend/src/i18n/locales/*'` must be empty.
  Translations of new wording follow `docs/i18n-glossary.md` ("hybrid mode" row).
- After any catalog change: `cd frontend && npm run lint:i18n && npm run i18n:android:check` pass.
- Share bundle (not HMR'd): after an edit of a file reachable from `frontend/src/share-session/main.js`
  (incl. `claude_code/Message.vue`, `utils/attachmentStrip.js`, `WorkingAssistantMessage.vue`, the
  shims), run `cd frontend && npm run build`.
- Tests: each task handles exactly the test files and cases that the "Test classification" section
  gives to it. A test file that a task breaks but that is not in its rows is a plan defect: report it
  (DONE_WITH_CONCERNS), fix it in the task, and name it in the report. Never weaken a kept assertion.
- Tests marked **pin** below pass before and after the change. Write them, run them, keep them; do not
  try to make them fail first.
- Comments: when a task removes a hybrid branch, it rewords the comments next to that code in the same
  change (spec §4.2 / §4.3 rule). Task 14 sweeps the rest.
- The D1 legacy surface of spec §4.6 stays. Every kept item gets a one-line comment that names it as
  legacy of the removed hybrid CLI mode.

## Review focus

Conditions no task's own tests exercise by default, most likely first. Each line names the task that
adds its test.

1. A stale browser tab sends `send_message` with `switch_to_hybrid: true` and two attachments on an SDK
   session: a normal send, both attachments delivered once, no refusal (Task 6, test
   `test_switch_to_hybrid_flag_is_ignored_with_attachments`).
2. A D1 row carries an `auto_resume` series stored in the flag-ON era, and the backend restarts: the
   series is cleared at the first check, no send is attempted, no refusal is logged (Task 6, pin
   `test_boot_recovered_series_of_a_legacy_hybrid_row_is_cleared`).
3. The backend boots with a stale `twicc-hybrid<suffix>` socket file and no server: the first boot
   unlinks it, the second boot spawns no subprocess (Task 8, test
   `test_stale_socket_file_is_unlinked_then_skipped`).
4. A browser upgrades with a failed-send record whose snapshot holds `switchToHybrid: true`: Retry sends
   a frame with no `switch_to_hybrid` key (Task 4, test `a legacy failed send retries without the hybrid
   switch`, in `composables/useSessionMove.test.js`).
5. A live Claude slice with a workflow start, after the `LiveSyncUpdates` field removal: its `workflow.*`
   timeline row is still recorded (Task 9, pin `test_workflow_signals_still_record_their_timeline_row`).

## Test classification (spec §7.1 rule)

The union of the two commands below has **97 files** at `fd9e742e8`. Each row gives the owning task and
the action. "keep" rows stay unchanged and are allowlisted (see next section). A file with two owners
lists the cases of each.

```bash
git grep -l -E 'agent\.hybrid|HybridClaudeAgent|is_hybrid|hybrid=|hybrid_paths|CLAUDE_HYBRID_ENABLED|_session_is_hybrid|read_hybrid_flag|completion_observations|_after_live_slice_committed|attach_only|HYBRID_TMUX|terminal_only|hybrid_terminal|ActiveTitleProcess\(|PlanTarget\(|LiveSyncUpdates\(|_locked_slice|api_error=' -- tests
git grep -l -i hybrid -- tests
```

| File | Task | Action |
|---|---|---|
| `tests/fixtures/claude_code_mode/hybrid_session.jsonl` | — | keep (real CLI transcript, spec §7.1) |
| `tests/test_agent_rehome.py` | 7 | adapt: drop the `hybrid` parameter and row of `test_rehome_reaction`; drop `agent.is_hybrid = False` lines |
| `tests/test_agent_start_failure.py` | 6, 7 | 6: adapt `:86-92` to the new wording of `backend.claude.hybrid_disabled`; 7: delete `:324-:484` (`make_hybrid_agent`, `run_hybrid_start_with_real_kill` and the 8 hybrid cases `:348`, `:358`, `:368`, `:385`, `:415`, `:437`, `:454`, `:473`); keep `:486` `test_status_file_has_reason_only_when_set` |
| `tests/test_approval_interrupt_reporting.py` | 7 | adapt: drop `is_hybrid` attribute (`:170`) |
| `tests/test_attachment_drop_requests.py` | 6, 11 | 6: drop `allow_hybrid=True` (`:459`, `:470`); 11: drop `hybrid` from the target stub (`:110-112`), the `target_call["hybrid"]` element (`:216`), positional `PlanTarget` (`:385-387`), the hybrid rows and params of `:397-423` (keep the Codex command row) |
| `tests/test_attachment_manifest_ingestion.py` | 11 | adapt: D2 renames only; keep every case (legacy read side) |
| `tests/test_attachment_only_messages.py` | 11 | adapt: keyword `PlanTarget` (`:185`) |
| `tests/test_attachment_pipeline_roundtrip.py` | 11 | adapt: keyword `PlanTarget` (`:43-44`) |
| `tests/test_auto_resume.py` | 6 | adapt: `test_a_dead_hybrid_cli_is_never_relaunched` becomes the D1 pin (no live agent, `_db_checks` returns `"clear"`) |
| `tests/test_claude_attachment_delivery.py` | 7, 11 | 7: drop `FakeAgent.is_hybrid` (`:281`); in `test_start_uses_the_content_and_never_invokes_on_delivered` (`:215-249`) drop the `on_delivered` kwarg and its assertion, keep the content assertions, rename the test; 11: keyword `PlanTarget` (`:256`) |
| `tests/test_claude_code_mode_helpers.py` | — | keep (uses the fixture) |
| `tests/test_claude_code_mode_resume.py` | 7 | delete the hybrid cases (`:45-47`, `:103-138`), the module imports (`:13-14`) and `_argv`; keep the SDK cases |
| `tests/test_claude_forced_cli_env.py` | 1, 7 | 1: add `test_sdk_options_carry_the_forced_cli_env`; 7: delete `test_hybrid_launch_carries_the_forced_env`, the import (`:10`); reword the docstring |
| `tests/test_claude_forced_cli_settings.py` | 7 | delete the 2 hybrid cases and the module-level import (`:14`) |
| `tests/test_claude_own_dirs_trust.py` | 1, 7 | 1: add the 2 `write_trust` rewrites; 7: delete the `ensure_own_dirs_trusted` cases and the module-level import (`:15`); `git mv` to `tests/test_claude_trust_config_writes.py` with a new docstring |
| `tests/test_claude_permission_updates.py` | 7 | delete the "Hybrid hook output" section (`:106`+) and the import (`:16`) |
| `tests/test_claude_rehome_watcher.py` | 7 | adapt: drop `is_hybrid` attribute |
| `tests/test_claude_title_decisions.py` | 7, 10 | 7: delete the case that imports the package (`:97`); 10: drop `hybrid=False` (`:128`) |
| `tests/test_claude_title_diagnostic.py` | 10 | delete the hybrid probe cases |
| `tests/test_claude_title_observations.py` | 10 | adapt: keyword `ActiveTitleProcess`, drop `hybrid=` (delete hybrid-only cases) |
| `tests/test_claude_title_publication.py` | 7, 10 | 7: delete the 2 cases that import `test_hybrid_title_confirmation` (`:156-189`, `:344-365`); 10: keyword `ActiveTitleProcess`, drop `hybrid=`, delete hybrid-only cases |
| `tests/test_claude_title_sync.py` | 10 | adapt: drop `hybrid=` arguments; delete `test_..._hybrid_outcomes_do_not_clear_delivery_hazard` and other hybrid-only cases |
| `tests/test_claude_title_sync_integration.py` | 7, 10 | 7: delete the case that imports the package (`:626`); 10: delete the remaining hybrid cases |
| `tests/test_claude_turn_trigger_stream.py` | 7 | delete the hybrid cases and the module-level import (`:23`); in `test_sdk_agent_tracks_lifecycles_and_hybrid_does_not` (`:125-128`) keep the SDK assertion (`:126`) and rename the test |
| `tests/test_claude_ui_messages.py` | 7, 10 | 7: delete the hybrid cases `:159-196` and `:378`, the `"hybrid"` value and branch of the `:346` parametrize, and the hybrid imports; keep the `"sdk"` value of `:346` and `:363` (`backend.claude.native_manifest_mismatch` stays, spec §4.4); 10: drop `hybrid=False` (`:323`) |
| `tests/test_claude_ws_question_responses.py` | 12 | delete `test_a_degraded_hybrid_question_still_resolves_without_record` (`:305`) |
| `tests/test_codex_attachment_delivery.py` | 11 | adapt: keyword `PlanTarget` (`:56`) |
| `tests/test_completion_wait_tokens.py` | 7 | delete `test_hybrid_initial_paste_waits_for_native_ingress_and_durable_receipt` (`:451`) |
| `tests/test_composer_attachment_commit.py` | 11 | adapt: keyword `PlanTarget` (`:33`) |
| `tests/test_composer_attachment_images.py` | 11 | delete the `claude_hybrid` target (`:33`) and its parametrize entries and cases (`:208`, `:392`, `:511`, `:515`) |
| `tests/test_composer_attachment_manifest.py` | 11 | delete only the builder cases (`:262-271` and the build half of `:88`); keep every parse assertion (`:88` parse half `:106-107`, `:118-133`, `:236-239`, `:249-256`), with the input written as literal manifest text and the renamed symbols (D2 read side) |
| `tests/test_composer_attachment_planner.py` | 1, 11 | 1: add the moved `!text` case; 11: delete `CLAUDE_HYBRID` (`:32`) and its uses (`:34`, `:236`, `:286`, `:392`), the `hybrid_native_kinds` asserts (`:132`, `:142`), the refusal cases `:458-476`; keep the Codex refusal |
| `tests/test_composer_attachment_send.py` | 6, 7, 11 | 6: delete `test_creation_hybrid_flag_shapes_the_target` (`:711`); 7: delete `test_startup_change_to_a_hybrid_agent_defers_the_release_to_the_first_paste` (`:892`), drop the `hybrid` parameter of `FakeAgent` (`:795-798`), the `:855` event flag and the hybrid rows of `:990-1003`; `:1014` asserts `"on_delivered" not in manager._start_kwargs` (the release stays asserted through `parked.released`); 11: delete `test_the_session_hybrid_flag_reaches_the_plan_target` (`:482`), drop `hybrid` from `:612` and `:665` |
| `tests/test_composer_attachment_target.py` | 1, 11 | 1: add the moved resolver case; 11: drop the `hybrid` parameter of `resolve` (`:80-87`), delete the hybrid case (`:106`), add `test_existing_session_target_has_no_hybrid_field` |
| `tests/test_compute_shutdown.py` | — | keep (`_session_is_hybrid` mock; wrapper stays; no boot harness) |
| `tests/test_content_consumers.py` | 11 | adapt: `hybrid_attachment_image` → `legacy_attachment_image` |
| `tests/test_core_ui_messages.py` | 12 | adapt: drop `'hybrid': None` from the `ProcessEndedData` shape (`:188`) |
| `tests/test_cron_resume_restore.py` | — | keep (`_session_is_hybrid` mock; wrapper stays) |
| `tests/test_cron_stop_reasons.py` | 6 | adapt: drop the `"switch-hybrid"` parametrize value (`:98`) |
| `tests/test_devctl_provider_homes.py` | 8 | rewrite the 2 kill-tmux cases (`:153-181`): both sockets always, the `.env` value is ignored; add a `status` case |
| `tests/test_hybrid_attachment_delivery.py` | 7 | delete file (Task 1 moved its 2 generic cases; the third is rewritten in Task 11) |
| `tests/test_hybrid_attachment_image_view.py` | 11 | `git mv` → `tests/test_legacy_attachment_image_view.py`; D2 renames |
| `tests/test_hybrid_code_mode_tracking.py` | 7 | delete file |
| `tests/test_hybrid_completion.py` | 7 | delete file (Task 1 moved its generic case) |
| `tests/test_hybrid_composer_ready.py` | 7 | delete file |
| `tests/test_hybrid_launch_bypass_dialog.py` | 7 | delete file |
| `tests/test_hybrid_launch_chrome_onboarding.py` | 7 | delete file |
| `tests/test_hybrid_pending_tool_input.py` | 7 | delete file |
| `tests/test_hybrid_start_failure.py` | 7 | delete file |
| `tests/test_hybrid_switch_hidden_gate.py` | 6 | delete file |
| `tests/test_hybrid_switch_send_lane.py` | 6 | delete file |
| `tests/test_hybrid_title_confirmation.py` | 7 | delete file |
| `tests/test_inline_artifact_compute.py` | 14 | adapt: rename the session and project ids `'hybrid'` / `'hybrid-p'` (`:416-419`) to neutral ids |
| `tests/test_mcp_events_commands.py` | 9 | delete `test_hybrid_observations_preserve_prompt_command_and_interruption_signals` |
| `tests/test_mcp_events_turns.py` | 14 | rename `test_hybrid_late_transition_answer_does_not_emit_empty_end` (`:270`) to a neutral name (body is generic) |
| `tests/test_native_tts_timeline.py` | — | keep (D3 TTS filter) |
| `tests/test_pending_question.py` | 12 | delete the `hybrid_terminal` case |
| `tests/test_pending_session_attributes_race.py` | 6 | delete the `read_hybrid_flag` and hybrid addendum cases (`:158-197`); drop `hybrid=` (`:64`) |
| `tests/test_projectless_launch.py` | 7 | delete the hybrid adoption case (`:212-228`) |
| `tests/test_projectless_trust_reads.py` | 7 | delete the `_hybrid_trust_clamped` cases |
| `tests/test_provider_home_propagation.py` | 7 | delete the hybrid cases (`:76-81`, `:102-113`, `:166-169`) and the `attach_only=True` case (`:125-130`); keep the new-session case `:115-123` without its `attach_only=False` kwarg |
| `tests/test_question_answers.py` | 12 | delete the `hybrid_terminal` parametrize row (`:343`) |
| `tests/test_send_message_row_project.py` | 7 | adapt: drop `is_hybrid` attribute |
| `tests/test_server_env.py` | 7 | delete `test_hybrid_launch_command_unsets_it` and the import (`:11`) |
| `tests/test_session_availability.py` | 6, 7 | 6: delete `test_the_hybrid_switch_is_refused` (`:272`), drop `CLAUDE_HYBRID_ENABLED`; 7: delete `test_the_hybrid_terminal_is_refused` (`:572`) |
| `tests/test_session_move_targets.py` | — | keep (pin of D1 `session_hybrid`, `:211`) |
| `tests/test_session_projection.py` | — | keep (`hybrid` field stays, D1) |
| `tests/test_session_rehome_effects.py` | 7 | adapt: drop `is_hybrid` attribute |
| `tests/test_shared_file_watch.py` | 6 | adapt the 5 startup tests `:388`, `:411`, `:424`, `:445`, `:466`: drop `settings.CLAUDE_HYBRID_ENABLED`, drop `HybridHooksWatcher().directory` and `get_hybrid_hooks_dir()` from the expected sets and lists; delete nothing |
| `tests/test_shell_notice_claude.py` | 7 | delete `test_hybrid_agents_keep_the_default_hooks` and the import (`:16`) |
| `tests/test_slice_session_row_reads.py` | 9 | adapt: drop the hook argument of `_locked_slice` (`:342-344`) and the `hooked` assertions (`:388`, `:417`); keep the row-read assertions |
| `tests/test_stop_errors.py` | 9 | delete the `api_error` case (`:20-23`); `invalid_request` → `refused` stays covered at `:13` |
| `tests/test_thread_lanes_agents.py` | 7 | delete the "Hybrid boot adoption" block (`:278`-end of block); in `test_every_agent_task_goes_through_spawn` drop the `hybrid/agent.py` membership assert (`:844`) and the `_EXEMPT_FILES` subset assert (`:845`), and empty `_EXEMPT_FILES` (`:785`) |
| `tests/test_thread_lanes_process_roots.py` | 6 | drop `"hybrid-hooks-watcher"` from the lane list (`:629`); the `run.py` AST scan (`:642`) is unaffected (D4 runs through `asyncio.to_thread`) |
| `tests/test_timeline_boot.py` | 12 | adapt: the process rows no longer inherit `hybrid` (`:94-97`) |
| `tests/test_timeline_filters.py` | — | keep (`"switch-hybrid"` is a stored historical reason, D3) |
| `tests/test_timeline_message_associations.py` | 7 | delete the 3 cases that import `tests.test_hybrid_completion` (`:354`, `:391`, `:469`) |
| `tests/test_timeline_model.py` | 12 | adapt: drop `hybrid` from the declared shapes (`:24-26`, `:43`) |
| `tests/test_timeline_origin_markers.py` | 7 | delete the boot adoption case (`:246`, `:256`); keep the `_session_is_hybrid` mocks |
| `tests/test_timeline_origin_process.py` | 7 | delete the hybrid switch and liveness cases (`:137`), drop `is_hybrid` attributes |
| `tests/test_timeline_origin_titles_creation.py` | 6 | adapt: drop `hybrid=True` from `set_pending_session_attributes` (`:180`) |
| `tests/test_timeline_process_hooks.py` | 12 | delete `test_..._hybrid_agent_records_hybrid_true`; drop `is_hybrid` attributes |
| `tests/test_timeline_provider.py` | 12 | adapt: drop `is_hybrid` attributes |
| `tests/test_timeline_question_answers.py` | 7 | remove the module-level import (`:28`); delete `test_hybrid_gui_answer_is_recorded_and_a_terminal_reap_is_not` |
| `tests/test_timeline_service.py` | 12 | adapt: drop `hybrid` from the declared shapes (`:78-94`, `:134`) |
| `tests/test_timeline_title_settings.py` | 7 | delete the 2 hybrid Chrome cases (`:249`) |
| `tests/test_timeline_wait_speech_sync.py` | — | keep (D3 historical `hybrid_terminal` wait) |
| `tests/test_title_auto_task.py` | 6, 8 | 6: delete the `adoption-cancel` startup phase and `CLAUDE_HYBRID_ENABLED` (`:510`, `:608`); 8: add the D4 call to the boot harness noop list (`:594-635`) |
| `tests/test_title_automation.py` | 10 | delete `test_live_hybrid_only_allows_first_check` and the `non-hybrid-agent` / `hybrid` race values (`:274-297`, `:438-461`) |
| `tests/test_title_check_triggers.py` | — | keep (`"switch-hybrid"` historical reason, D3) |
| `tests/test_title_compute_apply.py` | 10 | adapt: drop the `hybrid` parameter of `attach_ordered` (`:305-309`); `test_manual_old_title_after_own_echo_is_preserved` (`:345-360`): run it without `hybrid=True`; if it passes, keep it (the manual-title rule on the SDK path); if it fails, it tested the hybrid hazard: delete it and name it in the report |
| `tests/test_tmux_socket_names.py` | 7, 8 | 7: delete line `:76` only (`HYBRID_TMUX_SOCKET_NAME`); 8: the mirror test pins the D4 legacy name to devctl's |
| `tests/test_tts_wait_speech.py` | — | keep (D3 TTS filter) |
| `tests/test_watcher_one_hop_slice.py` | 9 | drop the `_after_live_slice_committed` monkeypatches; keep the ordering cases |
| `tests/test_watcher_parent_frame.py` | — | keep (comment mention of `_locked_slice`) |
| `tests/test_watcher_session_reads.py` | — | keep (comment mention of `_locked_slice`) |
| `tests/test_work_dir_autoapprove.py` | 14 | adapt: docstring (`:11`) drops "hybrid" |

Files outside the two greps that tasks also touch: `tests/test_live_sync_slices.py` (1),
`tests/test_provider_homes.py` (7: `provider_home_mismatches` cases), `tests/test_public_origin.py` and
`tests/test_settings_mutation.py` (2), `tests/test_question_live_set.py` (8: boot harness noop list),
`tests/test_legacy_hybrid_cleanup.py` (8, new).

## Residual-grep allowlist (spec §10.5)

After Task 14, the first two greps of spec §10.5 may hit only these. Any other hit is a defect. Never
rewrite an absence assertion to avoid the word: allowlist it under the tests row instead. A
comment that describes removed behaviour is never allowed.

| Path | Allowed content | Reason |
|---|---|---|
| `src/twicc/core/models.py` | `hybrid` field and its legacy comment | D1 |
| `src/twicc/core/migrations/0107_session_hybrid.py`, `0108_artifact_bookmark.py` (dependency line) | whole file / one line | history |
| `src/twicc/core/serializers.py` | `"hybrid"` field list entry and `"hybrid": session.hybrid` | D1 |
| `src/twicc/legacy_hybrid.py` | whole module | D1, D4 |
| `src/twicc/cli/run.py` | the D4 import, call and comment | D4 |
| `src/twicc/providers/claude_code/agent/manager.py` | `_session_is_hybrid`, the `_create_agent` refusal and key, the `_send_saved_content` guard, their legacy comments | D1 |
| `src/twicc/providers/claude_code/cron_restart.py` | the `_session_is_hybrid` refusal | D1 |
| `src/twicc/agent/auto_resume.py` | `_db_checks` reading `hybrid` | D1 |
| `src/twicc/core/services/session_move_targets.py`, `session_move_command.py`, `session_move.py`, `session_move_socket.py` | `session_hybrid` guard and text; `hybrid=False` filters | D1 |
| `src/twicc/context_injection.py`, `src/twicc/providers/compute_base.py`, `src/twicc/providers/claude_code/compute.py`, `src/twicc/core/services/attachments/manifest.py`, `src/twicc/views.py`, `src/twicc/urls.py` | comments that name lines written by the former hybrid CLI as the source of the legacy read side | D2 |
| `src/twicc/tts/wait_speech.py` | `_UNREAD_REQUEST_TYPE = "hybrid_terminal"` and its legacy comment | D3 |
| `src/twicc/synced_settings.py` | `claudeHybridExplainerSeen`, `claudeHybridDefault` in the obsolete list | D6 |
| `src/twicc/telemetry/install_method.py` | "hybrid" install method | unrelated sense |
| `src/twicc/agent/plugin/twicc/skills/twicc-orchestration/examples/architecture-decision.md` | "hybrid" | unrelated sense |
| `src/twicc/agent/plugin/twicc/skills/twicc-session/move.md` | the D10 sentence | D1 |
| `src/twicc/agent/plugin/twicc/skills/twicc-sessions/list.md` | `"hybrid": false` | D1 |
| `devctl.py` | the legacy socket name in `tmux_socket_names` / `kill-tmux` and its comment | D4 |
| `.gitignore` | `/hybrid/`, `/hybrid-hooks/` and the legacy comment | D4 |
| `docs/i18n-glossary.md` | the "hybrid mode" row | D9 |
| `frontend/src/i18n/locales/*.json` | the 9 kept keys of spec §4.5 and their texts (incl. `session.timeline.cliExited`) | D1, D3 |
| `frontend/src/components/session/detail/SessionItemsList.vue` | `isHybridSession`, the notice block, `.hybrid-disabled-notice` CSS, the comment near `:509`, legacy comments | D1 |
| `frontend/src/components/session/list/SessionListItem.vue`, `frontend/src/components/session/SessionMoveDialog.vue`, `frontend/src/composables/useSessionMove.js`, `frontend/src/utils/sessionMoveEligibility.js` | the disabled move entry, `session_hybrid`, legacy comments | D1 |
| `frontend/src/utils/attachmentStrip.js`, `frontend/src/components/session/detail/items/claude_code/Message.vue` | comments that name lines written by the former hybrid CLI as the source of the legacy read side | D2 |
| `frontend/src/utils/timeline/describeEvent.js`, `settingsDiff.js`, `waitSpeech.js` | historical-value branches, `'hybrid_terminal'`, "historical rows" comments | D3 |
| tests | the "keep" rows of the test classification; every test case that Tasks 1-14 add or adapt to assert the absence or the legacy handling of a hybrid value (incl. `frontend/src/components/message/MessageInput.hybridRemoved.test.js`, `frontend/src/components/message/AgentSettingsPopover.hybridRemoved.test.js`, `frontend/src/composables/useTerminal.contextKey.test.js`, the `shortcutRegistry.test.js` and `settingsPersistence.test.js` absence assertions, the Task 4 "no `hybrid`" assertions, the Review focus 4 case and `:280` of `useSessionMove.test.js`, `tests/test_legacy_hybrid_cleanup.py`, the D1/D6 backend tests of Tasks 2 and 6); `tests/test_auto_resume.py` (D1 pin `hybrid=True`); `tests/test_agent_start_failure.py` (`backend.claude.hybrid_disabled`); the `_session_is_hybrid` mocks of `tests/test_compute_shutdown.py:261` and `tests/test_timeline_origin_markers.py:219`; `tests/test_tmux_socket_names.py` and `tests/test_devctl_provider_homes.py` (D4 legacy socket name); `tests/test_timeline_boot.py`, `tests/test_timeline_model.py`, `tests/test_timeline_service.py` (stored D3 rows with `hybrid`); `tests/test_attachment_drop_requests.py` (`hybrid=` on a stored row, if kept); `frontend/src/components/session/SessionMoveDialog.flow.test.js:222-229`; `frontend/src/composables/useSessionMove.test.js` (`:270` legacy entry, `:751`); the D1 notice assertions of `frontend/src/styles/footer-motion.test.js`; the timeline frontend tests of spec §7.2; `frontend/src/components/sidebar/SidebarRail.touch.test.js:115`, `:136` (unrelated sense); `frontend/src/stores/settingsPersistence.test.js` mirror (asserts absence); `tests/test_attachment_manifest_ingestion.py` and `tests/test_legacy_attachment_image_view.py` helper names for legacy lines | D1-D6 |

The third grep of spec §10.5 has no allowlist: it returns no hit.

---

### Task 1: Save the generic tests and fill the SDK coverage holes

Spec §7.1 "Move", "Rewrite before delete", "Coverage that only hybrid tests held". The tests run on
today's code; no production change.

**Files:**
- Modify: `tests/test_composer_attachment_planner.py`, `tests/test_composer_attachment_target.py`,
  `tests/test_live_sync_slices.py`, `tests/test_claude_own_dirs_trust.py`,
  `tests/test_claude_forced_cli_env.py`.

| Source | Target | Adaptation |
|---|---|---|
| `tests/test_hybrid_attachment_delivery.py` `test_sdk_bang_text_with_attachments_is_not_a_command` | `test_composer_attachment_planner.py` | As is (Claude SDK target). |
| `tests/test_hybrid_attachment_delivery.py` `test_asgi_uses_the_shared_plan_target_resolver` | `test_composer_attachment_target.py` | As is. |
| `tests/test_hybrid_completion.py` `test_completion_transport_import_does_not_load_agent_runtime` | `test_live_sync_slices.py` | Keep the import-hygiene assertion on `twicc.providers.live_sync`; do not name `CompletionObservation`. |
| `tests/test_claude_own_dirs_trust.py:30-46` | same file | Rewrite against `write_trust`: every other key of the user config (`hasCompletedOnboarding`, other `projects` entries, `allowedTools`) is kept. |
| `tests/test_claude_own_dirs_trust.py:68-72` | same file | Rewrite against `write_trust`: an unparseable config file is never rewritten (bytes unchanged). |

Coverage holes (spec §7.1), checked at plan time:

| Behaviour | Existing coverage | Action |
|---|---|---|
| `FORCED_CLI_ENV` / `MCP_CLI_ENV` reach the SDK process (`agent.py:1411-1413`, `env_option`) | none on the SDK path (`tests/test_claude_forced_cli_env.py:14` checks the table only) | add `test_sdk_options_carry_the_forced_cli_env` (parametrized on `mcp_enabled`) to `tests/test_claude_forced_cli_env.py` |
| `TWICC_OPENROUTER_API_KEY` never reaches the SDK process | `tests/test_env_loader.py:158-178` (the key never enters `os.environ`) | none |
| A failed start closes its agent lane | `tests/test_thread_lanes_agents.py:224` `test_failed_start_closes_the_lane_after_the_cleanup` | none |
| Markerless Claude candidate final | not reachable on the SDK path: the candidate comes from `observe_jsonl_observations`, fed only by the hybrid JSONL pipeline (`extract_completion_observations`, removed in Task 9); the Codex cases of `tests/test_timeline_message_associations.py` stay | none |

- [ ] **Step 1:** add the moved and rewritten tests with neutral names. Do not delete the sources (later
  tasks delete whole files).
- [ ] **Step 2:** add `test_sdk_options_carry_the_forced_cli_env` (**pin**).
- [ ] **Step 3:** run the touched files. Expected: all pass on today's code.
- [ ] **Step 4:** run the backend suite. Expected: baseline plus the added tests, 0 failed.
- [ ] **Step 5:** commit `test: move the generic tests out of the hybrid test files`.

### Task 2: Remove the hybrid entry points of the interface (frontend)

Spec §4.3 bullets for: `MessageInput.vue` (toggle button, dialog, `handleHybridClick`,
`isHybridAvailable`, `hybridToggle` in `defineExpose`, collapsed-bar `#trailing` button, their CSS),
`HybridModeExplainer.vue`, `HybridAnnouncementDialog.vue` and its `App.vue` mount,
`stores/data.js` `hybridAnnouncementActive` and `setHybridAnnouncementActive` (their only callers go
here), the `Alt+Shift+T` / `Alt+Shift+H` handlers, `SessionView.vue` palette commands and ids,
`shortcutRegistry.js`, `SettingsPopover.vue`, `ProviderSettingsSection.vue`, `stores/settings.js` +
`constants.js`, `main.js`, `share-session/shims/settingsStoreShim.js`, `utils/focusChat.js` JSDoc.
Backend half of D6: the two keys join `_GENERIC_OBSOLETE_SYNCED_SETTINGS_KEYS`
(`src/twicc/synced_settings.py`).

`MessageInput.vue` split with Task 4: Task 2 **keeps** `isHybrid`, `isHybridCommitted`, `isHybridStaged`
(`:283-287`) and every reader of them outside the toggle (`hasUnappliedChanges` `:586-588`,
`handleSend` `:1695`, `:1733-1736`, `:1772`, `:1813`, `:1836`, `:1848`). Task 4 removes them.

Readers of `isClaudeHybridEnabled` left in `SessionItemsList.vue`, `App.vue` (Task 3) and `stores/data.js`
(Task 4) stay here: after the getter goes, Pinia returns `undefined`, which keeps today's flag-OFF
behaviour. Do not edit those files in this task.

**Files:**
- Delete: `frontend/src/components/message/HybridModeExplainer.vue`,
  `frontend/src/components/app/HybridAnnouncementDialog.vue`
- Modify: the files above; `src/twicc/synced_settings.py`; the i18n catalogs.
- Tests: `frontend/src/stores/settingsPersistence.test.js`, `frontend/src/utils/shortcutRegistry.test.js`,
  `frontend/src/utils/shortcutDrift.test.js:78`, `frontend/src/stores/peerDraftLinks.test.js:35`,
  `frontend/src/stores/ephemeralLeftovers.test.js:57`, a new
  `frontend/src/components/message/MessageInput.hybridRemoved.test.js`; backend
  `tests/test_public_origin.py` (read drop, next to `:456-468`) and `tests/test_settings_mutation.py`
  (patch drop, next to `:576`).

- [ ] **Step 1:** write the failing tests:
  - `settingsPersistence.test.js`: mirror `:53-62` for `claudeHybridExplainerSeen` and
    `claudeHybridDefault` (not in `SYNCED_SETTINGS_KEYS`, not in the schema, not collected; the stored
    localStorage object loses them after `initSettings`), plus "no reader left":
    `assert.doesNotMatch(settingsSource, /claudeHybrid|ClaudeHybrid/)`;
  - `shortcutRegistry.test.js`: delete the hybrid case (`:71-80`); add, with `ctx()` unchanged, that the
    `goPending` row uses `settings.shortcuts.goPending` and that no row id contains `Hybrid`;
  - `MessageInput.hybridRemoved.test.js` (source scan): no `.hybrid-toggle-button`, no
    `wa-dialog.hybrid-dialog`, no `#trailing` slot on `CollapsedBar`, no `isHybridAvailable`, no
    `handleHybridClick`, no `hybridToggle` in `defineExpose`;
  - backend: both keys are in `get_obsolete_synced_settings_keys()`, dropped on read and from an
    incoming patch.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** remove the entry points listed above; clean `shortcutRegistry.test.js:13` and
  `shortcutDrift.test.js:78` (`hybridEnabled`). `useSessionMove.js`, `SessionListItem.vue`,
  `SessionMoveDialog.vue` stay unchanged (D1).
- [ ] **Step 4:** delete these keys: `composer.hybrid.*` (10), `composer.sendConfirmation.dontShowAgain`,
  `hybrid.announcement.*` (5), `session.hybridExplainer.*` (32), `settings.providers.hybridDefault`,
  `settings.providers.hybridMode`, `settings.shortcuts.goPendingHybrid`,
  `settings.shortcuts.toggleHybrid`, `settings.shortcuts.toggleHybridInput`,
  `commands.context.toggleHybrid`, `commands.context.openClaudeTerminal`.
- [ ] **Step 5:** run `cd frontend && npm test`, `npm run lint:i18n`, `npm run i18n:android:check`,
  `npm run build`; run `tests/test_public_origin.py` and `tests/test_settings_mutation.py`. Expected: all
  pass.
- [ ] **Step 6:** commit `refactor(frontend): remove the hybrid mode entry points and settings`.

### Task 3: Remove the footer terminal block and the terminal `h:` contexts (frontend)

Spec §4.3 bullets for: `SessionItemsList.vue` (block, refs, accordion panel `'terminal'`, `gotoTerminal`,
`toggleTerminal`, `toggleHybrid`, window listeners `twicc:goto-terminal` / `twicc:toggle-terminal` /
`twicc:toggle-hybrid`, `gotoPendingRequest` fallback, `applyOpenBlock` / `focusBlock` terminal branches,
`hasAnswerablePendingRequest` filter, footer-motion source, CSS rule, the `isClaudeHybridEnabled`
readers), `MessageInput.vue` props `terminalAttention` / `terminalVisible` and emit `open-terminal`,
`App.vue` `Alt+Shift+PageUp` fallback, filter and `isClaudeHybridEnabled` reader, `SessionView.vue`
`session.focus-pending` filter, `WorkingAssistantMessage.vue`, `TerminalInstance.vue` (inline fallback;
`poolKey` required), `useTerminal.js` (`HYBRID_MIN_*`, `enforcedMinCols`, `h:` branches),
`AgentSettingsPopover.vue` callout and `providers/claude_code/helpers.js` permission help (D1 deliberate
change). The D1 notice stays, gated on `isHybridSession && !parentSessionId`.

**Files:**
- Delete: `frontend/src/components/message/HybridTerminalBlock.vue`
- Modify: the files above; i18n catalogs.
- Tests: `frontend/src/styles/footer-motion.test.js`, `frontend/src/styles/hasGuard.test.js:50`, new
  `frontend/src/composables/useTerminal.contextKey.test.js`, new
  `frontend/src/components/message/AgentSettingsPopover.hybridRemoved.test.js`.

- [ ] **Step 1:** write the failing tests:
  - `footer-motion.test.js` adaptations of spec §7.2, incl. the notice `v-if` reads
    `isHybridSession && !parentSessionId` and no `isClaudeHybridEnabled`;
  - `useTerminal.contextKey.test.js`: extract `shouldUseTmux` with `runInNewContext` (pattern of
    `frontend/src/utils/terminalClipboardDiagnostics.test.js:8-11`); `h:abc` with
    `isTerminalUseTmux: false` returns `false`; source scan: no `startsWith('h:')`, no `HYBRID_MIN_COLS`,
    no `HYBRID_MIN_FONT_SIZE`, no `enforcedMinCols` (grep 3 of spec §10.5 skips `*.test.js`);
  - `AgentSettingsPopover.hybridRemoved.test.js` (source scan, spec §6.4): `AgentSettingsPopover.vue`
    has no `hybridHint` and no `isHybrid`; `providers/claude_code/helpers.js` has no `isHybrid` branch.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** remove the code listed above.
- [ ] **Step 4:** delete these keys: `terminal.hybrid.*` (10), `session.working.waitingTerminal`,
  `session.agentSettings.popover.hybridHint`, `agentSettings.claude.hybridPermission`.
- [ ] **Step 5:** run `npm test`, `lint:i18n`, `i18n:android:check`, `npm run build`. Expected: pass.
- [ ] **Step 6:** commit `refactor(frontend): remove the hybrid terminal block and h: terminal contexts`.

### Task 4: Remove the hybrid store state, draft fields, snapshots and `extra` (frontend)

Spec §4.3 bullets for `stores/data.js` (staged hybrid, draft fields, `isClaudeHybridEnabled` readers
`:2276`, `:2448`, `:8072`, mid-turn term, snapshot field, `extra`), `serializeDraftSession`,
`applyCreationSendMode`, `useWebSocket.js:1667`, `PlanImplementationBody.vue:132`, `FailedSendBanner.vue`
(`composerReadyAgain`, `terminal_blocked`, `switchToHybrid` in `retry()` and the `setStagedHybrid` call in
`edit()`), `MessageInput.vue` (`isHybrid`, `isHybridCommitted`, `isHybridStaged` and all their readers,
see Task 2); spec D5 frontend; spec D4 browser side.

**Files:**
- Modify: `frontend/src/stores/data.js`, `frontend/src/utils/draftSessions.js`,
  `frontend/src/composables/useWebSocket.js`,
  `frontend/src/components/session/detail/items/codex/PlanImplementationBody.vue`,
  `frontend/src/components/session/detail/items/FailedSendBanner.vue`,
  `frontend/src/components/message/MessageInput.vue`, i18n catalogs.
- Tests: spec §7.2 rows `creationSendMode.test.js`, `ephemeralLeftovers.test.js:314`,
  `draftSessions.test.js`, `moveDraftToProject.test.js`, `midTurnStore.test.js`, `processSnapshots.test.js`,
  `asyncQuestionSendRecovery.test.js` (adapt, not delete), `useSessionMove.test.js:270`, `:280`,
  `MessageInput.selectionSend.test.js:38`, `sessionNotificationErrors.test.js:60`.

- [ ] **Step 1:** write the failing tests:
  - `stores/processSnapshots.test.js`: `setProcessState` stores no `extra`; and `setActiveProcesses`
    (`data.js:6868`, driven as in `stores/nestedAgentState.test.js:169-187`) stores no `extra`;
  - `stores/creationSendMode.test.js` and `utils/draftSessions.test.js`: `applyCreationSendMode` and
    `serializeDraftSession` write no `hybrid`;
  - `stores/ephemeralLeftovers.test.js` (next to `hydrateDraftSessions`, `:150-160`): a stored record
    with `hybrid: true` hydrates to a draft where `'hybrid' in draft === false` (today `stores/data.js:8072`
    writes the key: FAIL before Step 3);
  - `composables/useSessionMove.test.js` `a legacy failed send retries without the hybrid switch`
    (Review focus 4): keep `switchToHybrid: true` in the entry (`:270`); assert
    `'switch_to_hybrid' in frames[0] === false` (`:280`) and no `switchToHybrid` in the snapshot given to
    `registerOutgoingSend`;
  - `composables/useSessionMove.test.js`, next to the Retry case: slice `FailedSendBanner.vue` `edit()`
    from the source as `:266-282` does; the entry holds `switchToHybrid: true`; stub `document` (`edit()`
    calls `document.querySelector`, `FailedSendBanner.vue:198-200`); with a store stub that has no
    `setStagedHybrid`, the action completes without `toast.error`.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** remove the code listed above; adapt the §7.2 rows.
- [ ] **Step 4:** delete the key `session.failedSend.readyAgain`.
- [ ] **Step 5:** run `npm test`, `lint:i18n`, `i18n:android:check`, `npm run build`. Expected: pass.
- [ ] **Step 6:** commit `refactor(frontend): remove hybrid draft, snapshot and process fields`.

### Task 5: Rename the frontend read side and finish the frontend sweep

Spec D2 frontend row, spec §4.3 "Comments" bullet, spec §4.6 frontend legacy comments, spec §10.5 greps
and key check (frontend part).

**Files:**
- Modify: `frontend/src/utils/attachmentStrip.js` (incl. `queuedAttachmentDisplay` `:384`),
  `frontend/src/components/session/detail/items/claude_code/Message.vue` (`:6`, `:118`, `:127`, `:129`),
  the comment files of spec §4.3, the D1 files of spec §4.6 (legacy comments).
- Tests: `frontend/src/utils/attachmentStrip.test.js` (spec §7.2 row; the source scan at `:569-570` also
  reads `share-session/ShareItemsList.vue`, which holds no renamed symbol and is not modified).

- [ ] **Step 1:** rename in `attachmentStrip.test.js` first (imports, option name, source scan). Run it.
  Expected: FAIL (import error).
- [ ] **Step 2:** rename `HYBRID_REFERENCE` → `REFERENCE_PATTERN`, `hybridAttachmentImageUrl` →
  `referenceAttachmentImageUrl`, option `hybrid` → `stringContent` (of `buildAttachmentStrip` and
  `messageAttachmentLayout`), `hybridImageUrl` → `referenceImageUrl`. The URL string stays byte-identical.
- [ ] **Step 3:** reword or delete the comments of spec §4.3; add the legacy comments of spec §4.6
  (frontend). In `attachmentStrip.js`, `Message.vue` and `attachmentStrip.test.js`, rename every `hybrid`
  word of test titles, locals and comments; a comment that names the former hybrid CLI as the writer of
  legacy lines may stay (allowlist D2 row).
- [ ] **Step 4:** run the three greps of spec §10.5 restricted to `frontend/src`. Expected: grep 3 has no
  hit; greps 1-2 hit only the frontend rows of the allowlist. Run the key check (`node -e` over the five
  catalogs): none of the 82 keys of spec §4.5 outside the `backend.*` prefix is left; the 9 kept keys are
  present. (The `backend.*` keys go in Tasks 6-7.)
- [ ] **Step 5:** run `npm test`, `lint:i18n`, `npm run build`. Expected: pass.
- [ ] **Step 6:** commit `refactor(frontend): neutral names for the legacy attachment read side`.

### Task 6: Cut the backend entry points; add the D1 helper

Spec D1 (helper, auto-resume, guards), D6 (WS, creation, env var), D9 (new wording), spec §4.2 bullets
"settings", "WS", "Creation", and the `cli/run.py` adoption call, hooks-watcher lane, its shutdown cancel
and the hooks dir of the shared watch (they read the removed setting). The runtime package stays
importable until Task 7, but nothing reaches it. `devctl.py` still reads `TWICC_CLAUDE_HYBRID_ENABLED`
from the `.env` until Task 8: leave devctl and `tests/test_devctl_provider_homes.py` for Task 8.

**Files:**
- Create: `src/twicc/legacy_hybrid.py` with `is_legacy_hybrid_session(session_id: str) -> bool`
  (row only: `Session.objects.filter(pk=session_id).values_list("hybrid", flat=True).first()`, `False`
  without a row). Module docstring: legacy of the removed hybrid CLI mode (spec D1, D4).
- Modify: `src/twicc/settings.py`, `src/twicc/views.py` (bootstrap), `src/twicc/asgi.py`,
  `src/twicc/core/services/session_creation.py` (drop `allow_hybrid`, the payload read, the refusal, the
  pending attribute; pass `hybrid=False` to `resolve_plan_target` until Task 11 removes the parameter),
  `src/twicc/pending_session_attributes.py`, `src/twicc/providers/sessions_watcher.py`
  (`create_session_sync`), `src/twicc/cli/run.py`, `src/twicc/providers/claude_code/agent/manager.py`
  (`read_hybrid_flag` goes; `_session_is_hybrid` wraps the helper with `asyncio.to_thread`; `_create_agent`
  raises the refusal for every D1 row and never builds `HybridClaudeAgent`; new default English text),
  `src/twicc/providers/claude_code/cron_restart.py` (legacy comment only),
  `src/twicc/agent/auto_resume.py` (`_db_checks` returns `"clear"` for a D1 row; the `"hybrid"` value and
  the `db_verdict` branch of `_agent_verdict` go), `src/twicc/core/services/session_move_command.py`
  (text, spec D9), `scripts/diagnose_frontend_startup.py` (bootstrap mock), i18n catalogs (D9 wording of
  `backend.claude.hybrid_disabled` and `session.history.hybridDisabled`; delete
  `backend.sessions.hybrid_disabled`, `backend.websocket.hybrid_disabled`,
  `backend.websocket.hybrid_session_required`, `backend.websocket.hybrid_visible_session`).
- Tests: the Task 6 rows of the test classification.

- [ ] **Step 1:** write the tests (spec §7.1 "Add" D1 and D6, Review focus 1 and 2):
  - `test_legacy_hybrid_row_refuses_send_with_the_new_wording` (message equals the new `en` text and key
    `backend.claude.hybrid_disabled`);
  - `test_is_legacy_hybrid_session_is_false_without_a_row`;
  - `test_switch_to_hybrid_flag_is_ignored_with_attachments`; creation with `hybrid: true` makes a normal
    SDK session (`Session.hybrid` stays `False`); `set_session_hybrid` gets no reply and changes nothing;
  - `test_bootstrap_has_no_hybrid_key`;
  - **pins**: `test_boot_recovered_series_of_a_legacy_hybrid_row_is_cleared` (adapted from
    `test_auto_resume.py:435`, no live agent); cron restart refuses a D1 row; a `held` move-recovery
    record of a D1 row raises `move_changed`; `tests/test_session_move_targets.py:211` (move refusal) and
    an SDK row unaffected.
- [ ] **Step 2:** run them. Expected: the non-pin tests FAIL.
- [ ] **Step 3:** implement. The legacy items of spec §4.6 touched here get their legacy comment.
- [ ] **Step 4:** handle the Task 6 rows; run the touched test files, then the backend suite. Expected:
  0 failed. A test file of spec §4.1 that fails only because its code became unreachable here is deleted
  in this task instead of Task 7; list it in the report.
- [ ] **Step 5:** run `npm run lint:i18n` and `i18n:android:check` (catalog change).
- [ ] **Step 6:** commit `refactor(claude): cut every entry point of the hybrid mode`.

### Task 7: Delete the hybrid runtime

Spec §4.1 backend files, spec §4.2 bullets "ClaudeCodeAgentManager" (all listed members), `base_manager`,
`ClaudeCodeAgent.on_delivered`, `HYBRID_AGENT_SETTINGS_CATEGORIES` and the `categories` parameter,
`AgentInfo.extra` (D5 backend), `terminal.py`, `paths.py`, `provider_homes.provider_home_mismatches`,
`pending_agent_settings.replace_pending_agent_settings`, `trust.ensure_own_dirs_trusted`, the Claude
watcher `_after_live_slice_committed` override and its no-op `_after_compaction_synced` override (their
only target was the manager), `session_move.py` `is_hybrid` test, the error code `hybrid_composer_busy`
(`agent/exceptions.py` docstring). Also the O4 probe code of `scripts/diagnose_claude_sdk.py` (`:147` imports
`hybrid.launch`; `:152` builds the hybrid hooks settings; `:167`, `:174` loop over `("sdk", "hybrid")`):
it checks the SDK launch path only from now on.

Title arguments stay for Task 10: `manager.py:221-222` (positional `ActiveTitleProcess` argument) and
`:321` (`hybrid=` of `attach_claude_process_locked`) pass `False` instead of
`getattr(agent, "is_hybrid", False)`.

**Files:**
- Delete: `src/twicc/providers/claude_code/agent/hybrid/` (whole package) and the test files of the
  Task 7 rows.
- Modify: the production files above; `scripts/diagnose_claude_sdk.py` (O4 probe code only); i18n
  catalogs (delete the 9 `backend.claude.*` keys of spec §4.5).
- Rename: `tests/test_claude_own_dirs_trust.py` → `tests/test_claude_trust_config_writes.py` (`git mv`,
  new docstring).
- Tests: the Task 7 rows of the test classification.

- [ ] **Step 1:** write the failing tests: `serialize_agent_info` output has no `extra` key (D5);
  `terminal.tmux_session_name("h:abc")` follows the generic branch; `classify_agent_settings_changes` has
  no `categories` parameter (signature test).
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** delete and edit. Import check: `uv run python -c "import twicc.asgi, twicc.cli.run"`.
- [ ] **Step 4:** handle the Task 7 rows; run the touched files, then the backend suite. Expected: 0
  failed; the pass-count drop equals the deleted cases (list them).
- [ ] **Step 5:** run `npm run lint:i18n` and `i18n:android:check`.
- [ ] **Step 6:** commit `refactor(claude): delete the hybrid cli runtime`.

### Task 8: Startup cleanup of the legacy hybrid state (D4)

Spec D4 (all steps, anchor; the browser side needs no code), D7, spec §6.9, spec §7.1 "Add" D4.

**Files:**
- Modify: `src/twicc/legacy_hybrid.py` (add `cleanup_legacy_hybrid_state() -> None` and the legacy socket
  constant), `src/twicc/cli/run.py` (call right after `cleanup_stale_process_runs()`, through
  `asyncio.to_thread`), `devctl.py` (delete `hybrid_enabled()`; `kill-tmux` always kills both sockets;
  `status` prints the terminal socket only; docstrings of `seed_fresh_claude_config` and
  `setup_fresh_provider_homes`, D7), `.gitignore` (legacy comment on `/hybrid/` and `/hybrid-hooks/`).
- Create: `tests/test_legacy_hybrid_cleanup.py`.
- Tests: the Task 8 rows; the two boot harnesses that run the boot sequence with each step patched to
  a no-op (`tests/test_question_live_set.py:180-260` `record_startup_calls` / `run_until_uvicorn`, and
  `tests/test_title_auto_task.py:594-635`) add `twicc.legacy_hybrid.cleanup_legacy_hybrid_state` to
  their no-op list. `run.py` imports it locally inside the boot function, as it does for
  `cleanup_stale_process_runs`, so the patch on the module attribute takes effect. Do not add it to the
  shared recorded `order` of `record_startup_calls`
  (`test_live_set_load_failure_stops_the_startup` asserts that exact list): the new boot-order test
  records its own order.

- [ ] **Step 1:** write the failing tests (fake tmux binary on `PATH`, fake `TMUX_TMPDIR`):
  - kills the legacy server when the socket file exists; removes `<data>/hybrid-hooks/`; keeps
    `<data>/hybrid/`;
  - `test_stale_socket_file_is_unlinked_then_skipped` (Review focus 3): fake tmux prints "no server
    running"; the file is unlinked; a second call spawns nothing;
  - no subprocess without a socket file; no error with no tmux binary, no dir, a failing kill, a kill
    that exceeds the 5-second timeout (patch the timeout value);
  - boot order, in the recorded runtime `order` of `run_until_uvicorn`: the call sits after
    `cleanup_stale_process_runs` and before `restore_move_inputs` and `orchestrators.start_all`;
  - `tests/test_tmux_socket_names.py` mirror: the D4 legacy name equals devctl's legacy name, default and
    suffixed data dir;
  - `tests/test_devctl_provider_homes.py`: `kill-tmux` targets both sockets whatever the `.env` holds;
    `status` prints the terminal socket only.
- [ ] **Step 2:** run them. Expected: FAIL.
- [ ] **Step 3:** implement. INFO log for each removed item; WARNING for failures; never raise.
- [ ] **Step 4:** run the touched files, then the backend suite. Expected: 0 failed.
- [ ] **Step 5:** commit `feat(startup): clean the leftover state of the removed hybrid mode`.

### Task 9: Remove the completion-observation plumbing and `api_error`

Spec §4.2 bullets "Watcher and compute" and `providers/stop_errors.py`.

**Files:**
- Modify: `src/twicc/providers/sessions_watcher.py` (base `_after_live_slice_committed`, `committed` /
  `hook_errors` plumbing, `_locked_slice(committed=)`), `src/twicc/providers/compute_base.py`,
  `src/twicc/providers/claude_code/compute.py`, `src/twicc/providers/live_sync.py`,
  `src/twicc/providers/stop_errors.py` (incl. the constants `:76-77`).
- Tests: the Task 9 rows.

- [ ] **Step 1:** switch the two positional `LiveSyncUpdates(...)` constructions of `src/`
  (`compute_base.py:5691-5705`, `live_sync.py:151-163`) to keyword arguments. No test builds
  `LiveSyncUpdates(...)`; `LiveSyncUpdates.empty()` (`live_sync.py:105`) stops before the removed field
  and stays. Run the backend suite. Expected: 0 failed (pure refactor).
- [ ] **Step 2:** add the **pin** `test_workflow_signals_still_record_their_timeline_row` (Review focus 5):
  drive a Claude live slice with a workflow start through `compute_base` (the production path at
  `:5691-5705`) and assert that `record_workflow_signals` receives the signals (`compute_base.py:4942-4944`)
  or that the `workflow.*` timeline row exists. `merge_live_updates` has no production caller; it is not
  part of this test.
- [ ] **Step 3:** remove the plumbing and `api_error` (spec §4.2).
- [ ] **Step 4:** handle the Task 9 rows; run the touched files, then the backend suite. Expected: 0
  failed.
- [ ] **Step 5:** commit `refactor(watcher): remove the hybrid completion-observation plumbing`.

### Task 10: Remove the hybrid branches of title sync

Spec §4.2 bullet "Title". Also the hybrid probe of `scripts/diagnose_claude_title_sync.py`
(`verify_hybrid_evidence`, `cleanup_hybrid_server`, `hybrid_probe`, the `--hybrid` flag, its NOT_RUN
filter, the docstring sentence `:5`; it calls `attach_process(hybrid=True)` at `:201`), spec D8.

**Files:**
- Modify: `src/twicc/providers/claude_code/title_sync.py`, `title_publication.py`,
  `src/twicc/core/services/title_automation.py`, `src/twicc/providers/claude_code/agent/manager.py`
  (`:221-222`, `:321`), `scripts/diagnose_claude_title_sync.py`.
- Tests: the Task 10 rows.

- [ ] **Step 1:** switch every `ActiveTitleProcess(...)` construction (`src` and tests) to keyword
  arguments. Run the title tests. Expected: pass.
- [ ] **Step 2:** remove the hybrid branches and parameters, and the hybrid probe of the script.
- [ ] **Step 3:** handle the Task 10 rows; run the title test files and
  `uv run python scripts/diagnose_claude_title_sync.py --help` (no `--hybrid`), then the backend suite.
  Expected: 0 failed.
- [ ] **Step 4:** commit `refactor(title): remove the hybrid title branches`.

### Task 11: Remove the hybrid attachment write side; rename the read side (backend)

Spec D2 backend rows, spec §4.2 bullet "Attachments".

**Files:**
- Modify: `src/twicc/providers/claude_code/compute.py` (the `UserTextSlot(container, key, 'hybrid')` format
  literal `:962` follows the D2 rename of the format value; its read-side comments `:934`, `:1575`),
  `src/twicc/core/services/attachments/{types,target,planner,manifest}.py` (incl. the `types.py:5`
  docstring list of format values, and the positional
  `PlanTarget` constructions of `target.py:141`, `:143`), `src/twicc/providers/claude_code/helpers.py`,
  `src/twicc/providers/codex/helpers.py`, `src/twicc/context_injection.py`, `src/twicc/views.py`,
  `src/twicc/urls.py` (view name only; pattern byte-identical), `src/twicc/asgi.py` (target resolution
  call), `src/twicc/core/services/session_creation.py` (drop the `hybrid=False` of Task 6).
- Rename: `tests/test_hybrid_attachment_image_view.py` → `tests/test_legacy_attachment_image_view.py`
  (`git mv`).
- Tests: the Task 11 rows.

- [ ] **Step 1:** switch every `PlanTarget(...)` construction (`src` and the Task 11 rows) to keyword
  arguments. Run the attachment tests. Expected: pass.
- [ ] **Step 2:** write the tests:
  - `test_existing_session_target_has_no_hybrid_field` (`resolve_existing_session_plan_target` calls
    `resolve_plan_target` without `hybrid`; FAIL before Step 3);
  - **pin** D2: capture, on today's code, the stored content that re-ingest gives for the hybrid lines of
    `tests/fixtures/claude_code_mode/hybrid_session.jsonl` and for a hybrid manifest line; assert it is
    byte-identical after the rename.
- [ ] **Step 3:** remove `PlanTarget.hybrid`, `resolve_session_hybrid` / `_read_session_hybrid`, the
  `hybrid` parameter of `resolve_plan_target` / `_resolve`, `is_hybrid_command`,
  `AttachmentPolicy.hybrid_native_kinds` and both provider values, `build_manifest(hybrid_paths=)`;
  apply the D2 renames.
- [ ] **Step 4:** handle the Task 11 rows; run the attachment files, the renamed view test, then the
  backend suite. Expected: 0 failed.
- [ ] **Step 5:** commit `refactor(attachments): drop the hybrid write side, neutral names for the read side`.

### Task 12: Stop the timeline writers; remove `terminal_only` and the MCP catalog mention

Spec D3, spec §4.2 bullets "Pending requests" and "Timeline writers".

**Files:**
- Modify: `src/twicc/core/timeline.py`, `src/twicc/agent/timeline_hooks.py`,
  `src/twicc/providers/pending_question.py`, `src/twicc/mcp/events/catalog.py`,
  `src/twicc/tts/wait_speech.py` (legacy comment only), frontend timeline readers (comment "historical
  rows" only: `frontend/src/utils/timeline/describeEvent.js`, `settingsDiff.js`, `waitSpeech.js`).
- Tests: the Task 12 rows.

- [ ] **Step 1:** write the failing tests: a new `process.started` / `process.ended` row has no `hybrid`
  key; a stored row with `hybrid: true` still loads through the read paths (serializer, describe).
- [ ] **Step 2:** run them. Expected: the "no `hybrid` key" tests FAIL.
- [ ] **Step 3:** implement.
- [ ] **Step 4:** handle the Task 12 rows; run the touched files, then the backend suite and `npm test`.
  Expected: 0 failed.
- [ ] **Step 5:** commit `refactor(timeline): stop writing hybrid process fields`.

### Task 13: Diagnostics texts, skills and living docs

Spec D8 (`diagnose_claude_sdk.py` texts), D10, §8.1.

**Files:**
- Modify: `scripts/diagnose_claude_sdk.py` (docstrings and messages only: the "NOT covered" bullet
  `:30-33` and the texts `:13`, `:15-17`, `:197`, `:202`; the probe code is Task 7's), `docs/claude-sdk-updates.md` (`:47-68`, `:92-93`),
  `docs/tmux-probe-recipe.md`, `docs/i18n-glossary.md`, `README.md`, `SKILLS-AND-CLI.md:273`,
  `src/twicc/agent/plugin/twicc/skills/twicc-send-message/SKILL.md`,
  `.../twicc-session/move.md`, `.../twicc-session/questions.md:40`,
  `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` (minor bump: `0.125.0` → `0.126.0`). Check
  `.../twicc-sessions/list.md`: unchanged (D10).

- [ ] **Step 1:** edit the script texts; run `uv run python scripts/diagnose_claude_sdk.py --help`.
  Expected: no "hybrid" text.
- [ ] **Step 2:** edit the docs and skills; bump the plugin version.
- [ ] **Step 3:** run the plugin and skill tests (`git grep -l "plugin.json" -- tests`). Expected: pass.
- [ ] **Step 4:** commit `docs: remove the hybrid mode from diagnostics, skills and docs`.

### Task 14: Comment sweep, legacy comments and residual greps

Spec §4.2 "Comments and docstrings" bullet (every listed spot), spec §4.6 backend legacy comments, the
Task 14 rows of the test classification.

- [ ] **Step 1:** reword or delete each listed comment and docstring; add the legacy comment to each spec
  §4.6 backend item that does not have one yet; handle the Task 14 test rows.
- [ ] **Step 2:** run the three greps of spec §10.5 (whole scope). Expected: greps 1-2 hit only the
  allowlist; grep 3 has no hit. Report each remaining hit with its allowlist row.
- [ ] **Step 3:** run the key check (`node -e` over the five catalogs): none of the 82 keys of spec §4.5
  is left; each locale holds 5009 keys.
- [ ] **Step 4:** run `uvx ruff check` on the changed files, the backend suite and `npm test`. Expected:
  0 failed, no new ruff finding.
- [ ] **Step 5:** commit `docs(code): reword comments of the removed hybrid mode`.

### Task 15: Full verification

Spec §10, all items.

- [ ] **Step 1:** backend suite and frontend suite. Expected: 0 failed. Report the counts against the
  baseline and the list of deleted tests.
- [ ] **Step 2:** `cd frontend && npm run build`. Expected: success.
- [ ] **Step 3:** `uv run python scripts/diagnose_claude_title_sync.py --live --yes --json` and
  `uv run python scripts/diagnose_claude_sdk.py --live --yes`. Expected: no FAIL, no INCONCLUSIVE.
- [ ] **Step 4:** frontend startup diagnostic, as its docstring says:
  `cd frontend && npx vite build --outDir /dev/shm/hybrid-diag-build`, then
  `uvx --with playwright python scripts/diagnose_frontend_startup.py --build-dir /dev/shm/hybrid-diag-build --browser /home/twidi/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`.
  Expected: pass. A failure that also happens on `fd9e742e8` is reported, not fixed. Delete the build dir
  after.
- [ ] **Step 5:** the three greps and the key check of spec §10.5; the §7.1 grep union on `tests`: every
  hit is in the test classification. Expected: only allowlisted hits.
- [ ] **Step 6:** manual smoke test of spec §10.6 in the worktree (restart of the worktree servers is
  allowed): SDK session create/send/stop; integrated terminal with tmux; a D1 row (set `hybrid=True` on a
  worktree test row through the worktree DB, never the main DB) shows the notice and refuses a send; a
  fake `twicc-hybrid<suffix>` tmux server and a `hybrid-hooks/` dir are cleaned at startup.
- [ ] **Step 7:** commit nothing unless a fix was needed (each fix: its own commit and a re-run of the
  failing item).
