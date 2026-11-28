# Claude Code "Code Mode" display — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Render Claude Code Code Mode sessions coherently in TwiCC (nested tools with real results, one readable REPL card, hidden plumbing), keep the hybrid live tracking right, and let TwiCC resume Code Mode sessions.

**Architecture:** The CLI already persists every nested tool call as a synthetic `tool_use`/`tool_result` pair; the backend rebuilds their empty results, rewrites the script-outcome carriers into results of their REPL call, and classifies the plumbing lines as SYSTEM. Two generic, opt-in hooks are added to `BaseSessionCompute` (several result refs per line; results that land before their call). The frontend gets a REPL card renderer and reuses the Codex liveness rule.

**Tech Stack:** Python 3.13 / Django 6 (`src/twicc/providers/`), pytest; Vue 3 + Vitest (`frontend/src/providers/claude_code/`).

**Spec:** `docs/plans/2026-11-28-claude-code-mode-display-design.md` (read it first; section numbers below refer to it).

## Global Constraints

- Run every command from `/home/twidi/dev/twicc-poc/.worktrees/claude-code-mode` (`cd` first). Never touch the main checkout.
- Python: `uv run pytest …`, `uvx ruff check .`; `orjson`, never `json`; `NamedTuple` for immutable data.
- Frontend tests: `cd frontend && npm test -- <file>`. After changing a component reachable from the share-session bundle, run `cd frontend && npm run build`.
- Every UI string goes through i18n, in every catalog of `frontend/src/i18n/locales/` (`docs/internationalization.md`).
- Detection is shape-based only (§8): tool names `REPL` / `Poll`, id prefixes `repl_`, `toolu_cc_`, `repl-error-`, `isVirtual: true`, line types `repl-mode`, `data-flow-records`, `host-row`. No version or model gating.
- Every parser degrades to "no rewrite" on an unknown shape and never raises.
- Per-session maps are keyed by the compute hooks' `session_id` parameter, never by `parsed_json['sessionId']` (§5).
- Every rewrite keeps the original (`twiccOriginalContent` / `twiccOriginalEntry`) and a marker, and is idempotent on recompute.
- No commit without the user's explicit "commit": the "Commit" steps below are checkpoints (`git add` of the listed files only, no `git commit` until the user says so).
- Do not run `migrate`, restart the main dev servers, or install packages. The worktree servers (`uv run ./devctl.py …` in this worktree) may be restarted for the live check (stop, wait, start — never `restart`).

## Review Focus

1. A script that keeps running after it launched an async Agent: the agent's completion notification lands before the synthetic `Agent` call; the Agent card must still get its result (Task 6 test `test_early_result_linked_when_call_lands_later`).
2. An interrupt during a script: the synthetic lines written after `[Request interrupted by user]` must not put the hybrid session back in ASSISTANT_TURN (Task 7 test `test_synthetic_lines_after_interrupt_do_not_reopen_turn`).
3. Two scripts in flight in bypass mode, one waiting on a nested AskUserQuestion: the other script's outcome must not wipe the GUI prompt (Task 7 test `test_poll_result_reaps_only_named_tools`).
4. A session resumed after a VM restart reuses eval `#1`: the outcome must attach to the newest REPL that dispatched `#1`, not the first one (Task 4 test `test_eval_id_reuse_after_resume_binds_newest_dispatch`).
5. A subagent file (parent `sessionId` in its lines): maps and fact lookups use the subagent's own TwiCC session id (Task 4 test `test_subagent_lines_use_compute_session_id`).

---

### Task 1: Code Mode helpers module and fixtures

**Files:**
- Create: `src/twicc/providers/claude_code/code_mode.py`
- Create: `tests/fixtures/claude_code_mode/` (trimmed real JSONL lines, one file per scenario)
- Create: `tests/test_claude_code_mode_helpers.py`

**Interfaces:**
- Produces (all in `code_mode.py`):
  - constants `REPL_TOOL_NAME = "REPL"`, `POLL_TOOL_NAME = "Poll"`, `NESTED_ID_PREFIXES = ("repl_", "toolu_cc_")`, `REPL_ERROR_ID_PREFIX = "repl-error-"`, `SYNTHETIC_MODEL = "<synthetic>"`, `CODE_MODE_ENV_VAR = "CLAUDE_CODE_EXPERIMENTAL_CODE_MODE"`, `NOT_SAVED_PLACEHOLDER = "This call finished. Its result was not saved."`
  - `is_synthetic_line(parsed: dict) -> bool` (`isVirtual is True`)
  - `is_nested_id(tool_use_id: object) -> bool`
  - `guess_nested_tool_name(tool_use_result: object) -> str | None` (shape table of spec §5.3)
  - `rebuild_nested_result_content(tool_name: str | None, tool_use_result: object) -> str | None` (table of spec §5.3; `None` = leave as is)
  - `class ReplEvent(NamedTuple)`: `kind: str`, `eval_id: int | None`, `ms: int | None`, `logs: tuple[str, ...]`, `result: str | None`, `error: str | None`
  - `parse_repl_events(text: str) -> list[ReplEvent]` (every `<event …>` element of a Poll content or an envelope; bodies unescaped `&lt;`/`&gt;`/`&amp;`)
  - `parse_repl_output(text: str) -> ReplEvent | None` (sync `<repl-output>`, `kind="repl-eval"`, `eval_id=None`)
  - `repl_outcome_block(repl_tool_use_id: str, event: ReplEvent, tools_used: list[str], images: list[dict]) -> dict` (block shape of spec §5.4; `content` is the text when `images` is empty, else `[{"type":"text",…}, *images]`)
  - `dispatch_eval(parsed: dict) -> tuple[int, str] | None` (`(evalId, repl_tool_use_id)` of an async dispatch result line)

- [ ] **Step 1: Build the fixtures.** Copy real lines from the probe sessions listed in spec §14 into `tests/fixtures/claude_code_mode/*.jsonl`, trimming long strings (keep every key the code reads). Scenarios: `bypass_files_shell.jsonl` (c187 lines 34-63, 119-127, 144-155, 163-169, 177-185), `default_sync.jsonl` (672c lines 32-41, 55-59, 64-69, 76-97), `agent_web_monitor_image.jsonl` (4d0e lines 34-47, 71-78, 111-119, 137-152, 219-229), `parallel_timeout_interrupt.jsonl` (a435 lines 32-35, 50-52, 61-65, 76-92), `sdk_resume.jsonl` (c187 tail from line 199: `host-row`, `toolu_cc_`), `metadata.jsonl` (`repl-mode` at line 1 and re-appended, `data-flow-records` shapes of spec §3.1, a subagent line with the parent `sessionId`). Add `two_evals_carrier.jsonl`: one `poll_events` attachment whose `envelopes` hold the two real events of a435 (evals 1 and 2).

- [ ] **Step 2: Write the failing tests** in `tests/test_claude_code_mode_helpers.py`:
  - `test_parse_poll_content_returns_eval_and_status_events` — a435 line 50 envelopes → `[ReplEvent(kind="repl-eval", eval_id=1, ms=30025, logs=(), result=None, error=<starts with "Error: REPL execution timed out">), ReplEvent(kind="repl-status", eval_id=None, …)]`
  - `test_parse_events_unescapes_bodies` — `<result>a &lt; b &amp;&amp; c &gt; d</result>` → `result == "a < b && c > d"`
  - `test_parse_repl_output_with_tools_used_and_logs` — 672c line 91 content → `logs == ('"""Tiny calculator…', )` (first log), `result` starts with `"{\n  plan:"`
  - `test_parse_garbage_returns_empty` — `parse_repl_events("not xml")` → `[]`; `parse_repl_output("x")` → `None`
  - one test per row of the spec §5.3 table, e.g. `test_rebuild_bash` (`{"stdout":"a","stderr":"b"}` → `"a\nb"`), `test_rebuild_read_text_numbers_lines` (`startLine=3`, content `"x\ny\n"` → `"3\tx\n4\ty"`), `test_rebuild_grep_files` (`"Found 1 files\nsrc/util.py"`), `test_rebuild_glob_empty` (`"No files found"`), `test_rebuild_edit` (`"The file /p has been updated successfully."`), `test_rebuild_write_create`, `test_rebuild_ask_user_question` (`'The user answered: "Continue?"="Yes"'`), `test_rebuild_exit_plan_mode_returns_plan`, `test_rebuild_agent_async_ack`, `test_rebuild_monitor`, `test_rebuild_read_image_dimensions` (`"[image image/png, 16×16]"`), `test_rebuild_unknown_dict_is_json`
  - `test_guess_tool_name_shapes` — one assert per shape of the spec table
  - `test_dispatch_eval` — c187 line 35 → `(2, "toolu_01U4NYYiEbGNUC1iyWmrPW9w")`; a sync REPL result → `None`
  - `test_repl_outcome_block_with_images` — content is a list `[text, image]`, `twiccRepl.evalId == 6`

- [ ] **Step 3: Run** `uv run pytest tests/test_claude_code_mode_helpers.py -q` → FAIL (module missing).

- [ ] **Step 4: Implement `code_mode.py`.** Event parsing with `re` on the fixed grammar of spec §3.3 (attributes read individually, children `<log>`/`<result>`/`<error>` in order); no XML library (bodies are not well-formed XML).

- [ ] **Step 5: Run** the same command → PASS. `uvx ruff check src/twicc/providers/claude_code/code_mode.py tests/test_claude_code_mode_helpers.py` → clean.

- [ ] **Step 6: Checkpoint** — `git add src/twicc/providers/claude_code/code_mode.py tests/test_claude_code_mode_helpers.py tests/fixtures/claude_code_mode/`

### Task 2: Classification, synthetic model, compute version

**Files:**
- Modify: `src/twicc/providers/claude_code/compute.py` (`compute_item_kind`, `extract_runtime_fields`)
- Modify: `src/twicc/settings.py` (`CLAUDE_CODE_COMPUTE_VERSION = 118`, comment `118: Code Mode lines, nested results and REPL outcomes`)
- Test: `tests/test_claude_code_mode_compute.py` (new; shared helper `_compute(lines) -> dict` that loads fixture lines into a Claude session and runs `compute_session_metadata`, copied from the pattern of `tests/test_claude_task_dedup.py`)

**Interfaces:**
- Consumes: Task 1 constants.

- [ ] **Step 1: Failing tests:**
  - `test_plumbing_line_types_are_system` — `repl-mode`, `data-flow-records`, `host-row` → `ItemKind.SYSTEM`
  - `test_poll_and_repl_error_calls_are_system` — c187 line 57 (Poll) and line 184 (`repl-error-…`) → SYSTEM; line 55 (REPL) → `CONTENT_ITEMS`
  - `test_synthetic_model_ignored` — `extract_runtime_fields` of c187 line 60 has no `model` key; of line 55 → `"claude-sonnet-5-5"`
  - `test_non_code_mode_session_unchanged` — a plain session fixture (no Code Mode lines) computes to the same kinds as before (snapshot of kinds per line).
- [ ] **Step 2: Run** `uv run pytest tests/test_claude_code_mode_compute.py -q` → FAIL.
- [ ] **Step 3: Implement** the three type names in the SYSTEM tuple; the Poll / `repl-error-` rule in the `assistant` branch (all `tool_use` blocks match → SYSTEM); skip `SYNTHETIC_MODEL` in `extract_runtime_fields`; bump the version.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint** — `git add` the three files.

### Task 3: Nested result content rewrite

**Files:**
- Modify: `src/twicc/providers/claude_code/compute.py` (`live_state_maps`, `__init__`, `begin_session_compute`, `end_session_compute`, `_transform_inline_provider`)
- Test: `tests/test_claude_code_mode_compute.py`

**Interfaces:**
- Consumes: `is_synthetic_line`, `is_nested_id`, `guess_nested_tool_name`, `rebuild_nested_result_content`, `NOT_SAVED_PLACEHOLDER`.
- Produces: map `self._code_mode_tool_names: dict[str, dict[str, str]]`; line marker `twiccCodeModeContent: True`.

- [ ] **Step 1: Failing tests:**
  - `test_nested_bash_result_gets_stdout` — after compute, the stored current content of c187 line 61 has `content == "total 516\n…"` and `twiccCodeModeContent is True`, `twiccOriginalContent` holds the empty original
  - `test_nested_error_result_untouched` — c187 line 169 (`"Exit code 1"`) unchanged
  - `test_nested_result_name_from_map_and_guess` — with the synthetic assistant line removed, the Grep result is still rebuilt (`"Found 1 files\nsrc/util.py"`)
  - `test_rewrite_is_idempotent` — compute twice → identical stored content
  - `test_non_synthetic_empty_result_untouched` — a real Bash result with `content == ""` and no `isVirtual` stays empty
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** a new branch at the start of `_transform_inline_provider`, before the Monitor branches: feed the name map from synthetic assistant lines; rewrite synthetic user lines per spec §5.3. Use the `session_id` parameter (do not reuse the Monitor branches' local reassignment).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint.**

### Task 4: REPL outcome chaining (eval map, fact, carriers, link extra)

**Files:**
- Modify: `src/twicc/providers/claude_code/compute.py` (`_transform_inline_provider`, `compute_link_extra`, `extract_tool_result_info`, `analyze_content`, maps)
- Modify: `src/twicc/providers/claude_code/history_facts.py` (`extract_history_facts`)
- Test: `tests/test_claude_code_mode_compute.py`

**Interfaces:**
- Consumes: `dispatch_eval`, `parse_repl_events`, `parse_repl_output`, `repl_outcome_block`.
- Produces: map `self._repl_eval_to_tool_use_id: dict[str, dict[int, str]]`; line marker `twiccReplOutcome: True`; outcome blocks carrying `twiccRepl` (spec §5.4); `CODE_CELL` fact `key=str(evalId)`, `data={"call_id": repl_id}`; link extra `{"is_terminated": true}` on outcome blocks.

- [ ] **Step 1: Failing tests:**
  - `test_poll_result_becomes_repl_outcome` — c187 line 59 → stored content is a `user` line with one block `tool_use_id == "toolu_01U4NYYiEbGNUC1iyWmrPW9w"`, `twiccRepl.evalId == 2`; the REPL tool has two links (dispatch, outcome); outcome link extra `{"is_terminated": true}`
  - `test_poll_events_attachment_rewritten_without_media_copy` — 4d0e line 147 → `type == "user"`, the outcome block content is a list with one image block, `twiccOriginalEntry` has no `media` key
  - `test_sync_repl_output_rewritten_in_place` — 672c line 37 → same `tool_use_id`, `twiccRepl.result == "hi"`, extra `is_terminated`
  - `test_repl_error_outcome_sets_link_error` — c187 line 181 → link `error` starts with `"ShellError: Command failed with exit code 2:"`
  - `test_eval_id_reuse_after_resume_binds_newest_dispatch` — c187 full file: the eval `#1` of the resumed tail (line 24 of the tail) links to `toolu_019N3GrvGEuPhGtPMM7vv3r3`, not to `toolu_01QRkQstwPTuB9WWESb1L7GR`
  - `test_eval_resolved_through_fact_after_map_loss` — live path: clear `_repl_eval_to_tool_use_id` between the dispatch slice and the Poll slice → still linked (fact fallback)
  - `test_subagent_lines_use_compute_session_id` — subagent fixture line (parent `sessionId`) → map keyed by the subagent TwiCC session id
  - `test_unresolved_eval_leaves_line_untouched` — Poll result whose eval has no dispatch → content unchanged, no marker
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** per spec §5.4: map feed on dispatch lines; carrier rewrites; `CODE_CELL` fact; `compute_link_extra` selects the block by `tool_use_id`; error text from `twiccRepl.error` (first line). Fallback lookup: `iter_resolver_items(session_id, HistoryFactKind.CODE_CELL, str(eval_id), before_line=line_num)`, re-check `dispatch_eval` of the candidate.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint.**

### Task 5: Several result refs on one line (generic hook)

**Files:**
- Modify: `src/twicc/providers/compute_base.py` (new hook `extra_tool_result_infos`; batch pairing block extracted to a local function called per ref; `create_tool_result_link_live` split into a sibling `_link_tool_result_live(session_id, item, parsed_json, info: ToolResultInfo) -> ToolResultUpdate | None`; the live caller links every ref)
- Modify: `src/twicc/providers/claude_code/compute.py` (implements `extra_tool_result_infos`)
- Test: `tests/test_claude_code_mode_compute.py`, plus `tests/test_tool_result_multi_refs.py` (generic, with a stub provider)

**Interfaces:**
- Produces: `BaseSessionCompute.extra_tool_result_infos(self, parsed_json: dict) -> tuple[ToolResultInfo, ...]` (default `()`).

- [ ] **Step 1: Failing tests:**
  - `test_two_evals_in_one_carrier_link_both_repls` (batch and live variants) — `two_evals_carrier.jsonl` → each REPL has an outcome link
  - `test_default_hook_keeps_single_ref` (generic) — a stub provider line with two tool_result blocks links only the first, as today
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Claude returns `ToolResultInfo` for blocks after the first that carry `twiccRepl`.
- [ ] **Step 4: Run** → PASS, and run the existing link tests: `uv run pytest tests -q -k "tool_result or link" -x` → PASS.
- [ ] **Step 5: Checkpoint.**

### Task 6: Results that land before their call (generic hook)

**Files:**
- Modify: `src/twicc/providers/compute_base.py` (hook `accepts_early_result`; batch `early_results` replay when the ref enters `tool_use_map`; live: on a miss, `self.record_early_result(session_id, tool_use_id, line_num)`; after each created item with `tool_use` entries, `self.pop_early_results(session_id, tool_use_id) -> list[int]` and link each with `_link_tool_result_live(..., tool_use_line_num=<this item>)`)
- Modify: `src/twicc/providers/claude_code/compute.py` (implements the three hooks; `_early_results` in `live_state_maps`)
- Test: `tests/test_claude_code_mode_compute.py`

**Interfaces:**
- Produces: `accepts_early_result(self, tool_use_id: str) -> bool` (default `False`); `record_early_result(self, session_id: str, tool_use_id: str, line_num: int) -> None` and `pop_early_results(self, session_id: str, tool_use_id: str) -> list[int]` (defaults: no-op / `[]`).
- Consumes: `_link_tool_result_live` from Task 5 (add an optional `tool_use_line_num: int | None = None` parameter that skips the candidate search).

- [ ] **Step 1: Failing tests** (fixture built from 4d0e: the Agent task-notification line moved before the synthetic Agent pair):
  - `test_early_result_linked_when_call_lands_later` — batch and live: the `repl_3405…` Agent call gets its completion link
  - `test_early_result_ignored_for_regular_ids` — a non-nested orphan result stays unlinked (unchanged behaviour)
  - `test_live_early_results_are_bounded` — 300 recorded ids → 256 kept (oldest dropped); a `turn_duration` line drops the session entry
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS; `uv run pytest tests -q -k "agent_link or monitor or tool_result" -x` → PASS.
- [ ] **Step 5: Checkpoint.**

### Task 7: Hybrid live tracking (`tool_progress`)

**Files:**
- Modify: `src/twicc/providers/live_sync.py` (`CompletionObservation.tool_names: tuple[str, ...] = ()`)
- Modify: `src/twicc/providers/claude_code/compute.py` (`extract_completion_observations`)
- Modify: `src/twicc/providers/claude_code/agent/hybrid/agent.py` (observation consumer: `tool_progress` → `_clear_pendings_for_tools(names)`, no `_completion_activity`)
- Test: `tests/test_hybrid_code_mode_tracking.py`

**Interfaces:**
- Produces: observation kind `"tool_progress"`; `HybridClaudeAgent._clear_pendings_for_tools(self, tool_names: tuple[str, ...]) -> None` (same reap reason `"reap"` as `_clear_all_pendings`).

- [ ] **Step 1: Failing tests:**
  - `test_observations_for_code_mode_lines` — synthetic assistant → `tool_progress` with its names; synthetic user → `()`; REPL dispatch → `tool_progress(("REPL",))`; sync REPL result → `("REPL","Bash")`; Poll result → its `toolsUsed`; a regular tool_result → `progress` (unchanged)
  - `test_synthetic_lines_after_interrupt_do_not_reopen_turn` — feed a435 lines 76-92 observations to a hybrid agent stub → state stays USER_TURN after line 80
  - `test_poll_result_reaps_only_named_tools` — pendings `AskUserQuestion` and `Bash`; a Poll result with `toolsUsed == ["Bash"]` → only the Bash pending is cleared
  - `test_observation_shapes_are_raw` — the five raw shapes of spec §5.6 are recognised without any compute map (call `extract_completion_observations` on a fresh compute instance)
- [ ] **Step 2: Run** `uv run pytest tests/test_hybrid_code_mode_tracking.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS; `uv run pytest tests -q -k "hybrid or completion" -x` → PASS.
- [ ] **Step 5: Checkpoint.**

### Task 8: Resume of Code Mode sessions and refusal text

**Files:**
- Modify: `src/twicc/providers/claude_code/code_mode.py` (`session_uses_code_mode(jsonl_path: Path) -> bool`, `with_code_mode_env(settings_json: str) -> str`)
- Modify: `src/twicc/providers/claude_code/agent/agent.py` (resume: merge env when `session_uses_code_mode`; error branch: when `msg.result` is empty and `msg.errors` is a non-empty list, use `"\n".join(msg.errors)` as the diagnostic)
- Modify: `src/twicc/providers/claude_code/agent/hybrid/launch.py` (`build_argv`: merge env into the `--settings` JSON when `resume` is true)
- Test: `tests/test_claude_code_mode_resume.py`

**Interfaces:**
- Modify also: `src/twicc/providers/claude_code/agent/hybrid/agent.py` (CLI exit branch: capture the pane before `kill_session` when the state is `STARTING`, set `error` / `error_ui_message` from `backend.claude.hybrid_cli_refused` when it holds `can't be resumed` or `Code Mode`); `frontend/src/i18n/locales/*.json` for the new key (follow how `backend.claude.first_paste_failed` is declared).
- Produces: `session_uses_code_mode(jsonl_path: Path) -> bool` (spec §5.7: last `repl-mode` in the last 256 KiB, else head until the first `user`/`assistant` line; `replMode is True`; any error → `False`); `with_code_mode_env(settings_json: str) -> str` (adds `env.CLAUDE_CODE_EXPERIMENTAL_CODE_MODE = "1"`, keeps every other key and any existing `env` entries).

- [ ] **Step 1: Failing tests:**
  - `test_detects_code_mode_from_head`, `test_last_repl_mode_wins` (`replMode: true` then `false` → `False`), `test_no_repl_mode_is_false`, `test_missing_file_is_false`, `test_large_file_reads_tail_only` (a 5 MiB file with `repl-mode` near the end → `True`)
  - `test_with_code_mode_env_merges` — `{"fastMode":false,"env":{"A":"1"}}` → env has both keys
  - `test_sdk_resume_options_carry_env` — the SDK options built for a resume of a Code Mode session have the env in `settings`; a new session does not
  - `test_hybrid_resume_argv_carries_env` — same for the hybrid `--settings` value
  - `test_hybrid_refused_resume_sets_error` — fake pane text ending with `To resume it, run: CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude --resume x`, CLI exit during `STARTING` → `error_ui_message` key `backend.claude.hybrid_cli_refused`
  - `test_result_errors_surface_in_ui_message` — a `ResultMessage(subtype="error_during_execution", is_error=True, result=None, errors=["Failed to resume session: …"])` → the UI message diagnostic is that text
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** Resolve the path with `claude_projects_dir() / session.file_path`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Checkpoint.**

### Task 9: Hybrid composer border regex test

**Files:**
- Test: `tests/test_hybrid_composer_ready.py` (the fix is already in `src/twicc/providers/claude_code/agent/hybrid/tmux.py`, `_COMPOSER_BORDER_RE`)

- [ ] **Step 1: Write tests** with captured screens (monkeypatch `capture_pane`): `test_short_title_border_ready`, `test_cut_title_border_ready` (`" Hybrid code mode test. Step 1: … ─"` / `"❯\xa0"` / `"────…"`), `test_wrapped_title_tail_ready` (`"backend ──"`), `test_dialog_screens_not_ready` (the trust dialog, the Code Mode dialog, a permission prompt and an AskUserQuestion screen from spec §11 / probe captures).
- [ ] **Step 2: Run** `uv run pytest tests/test_hybrid_composer_ready.py -q` → PASS (and FAIL when the third regex alternative is removed — check once by hand).
- [ ] **Step 3: Checkpoint.**

### Task 10: Frontend REPL card

**Files:**
- Move: `frontend/src/providers/codex/execRunning.js` → `frontend/src/providers/utils/execRunning.js` (and its test); update the import in `frontend/src/providers/codex/toolHelpers.js`
- Create: `frontend/src/components/session/detail/items/claude_code/ReplResultContent.vue`
- Modify: `frontend/src/providers/claude_code/toolHelpers.js`
- Modify: `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` (keys `session.tools.repl.logs`, `session.tools.repl.value`, `session.tools.repl.error`)
- Modify: `frontend/src/providers/claude_code/toolHelpers.js` `aggregateMonitorOutput` (skip the row whose `content` starts with `Monitor started`, not index 0)
- Test: `frontend/src/providers/claude_code/toolHelpers.codeMode.test.js`

**Interfaces:**
- Consumes: the `twiccRepl` block shape (Task 4): `{evalId?, ms?, logs: string[], result: string|null, error: string|null, toolsUsed: string[]}`.
- Produces: `ReplResultContent` props `{ result: Object }` (the tool_result block).

- [ ] **Step 1: Failing tests:**
  - `getHeaderLabel('REPL')` → "Run code"
  - summary: `description` when present; else first non-empty code line (`"const a = 1"` from `"\n  const a = 1\nfoo()"`)
  - `getInputOverrides('REPL')` → `{ code: { valueType: 'string-code', language: 'javascript' } }`
  - `transformDisplayResult('REPL', [dispatch])` → `null`; `[dispatch, outcome]` → `outcome`
  - `isToolRunning('REPL', …)`: `extra.is_terminated` → false; USER_TURN → false; `awaiting_user_input` → true; null process state → true; error → false
  - `showsResultOnError('REPL')` → true
  - `computeToolSummary('describeTool', {name:'Monitor'})` inline → `"Monitor"`
  - `ReplResultContent` renders logs, value and error sections, and images.
  - `aggregateMonitorOutput` with rows `[terminal-early, "Monitor started (task t)", "tick 1"]` → body `"tick 1"`, terminated
- [ ] **Step 2: Run** `cd frontend && npm test -- src/providers/claude_code/toolHelpers.codeMode.test.js src/providers/utils/execRunning.test.js` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS; `cd frontend && npm test` → PASS; `cd frontend && npm run build` → success.
- [ ] **Step 5: Checkpoint.**

### Task 11: Live verification in the worktree

- [ ] **Step 1:** Stop then start the worktree backend (`uv run ./devctl.py stop back`, wait for the process to exit, `uv run ./devctl.py start back`); the compute version bump recomputes the probe sessions.
- [ ] **Step 2:** In the worktree UI (http://localhost:5174), open the probe sessions of spec §14 and check: no "Unhandled event", no Poll card, REPL cards titled "Run code" with code and outcome, nested cards with results (Bash output, Read text, Grep/Glob lists, AskUserQuestion answer, ExitPlanMode plan), Edit/Write diffs, the Agent card linked to its subagent.
- [ ] **Step 3:** New hybrid session (Sonnet 5.5, low effort, bypass mode): two parallel scripts, one with a nested AskUserQuestion answered from the GUI; then an interrupt during a 60 s script. Check spinners, the pending prompt, the turn state.
- [ ] **Step 4:** Turn the session to SDK mode is impossible (hybrid is one-way): resume a non-hybrid Code Mode probe session (`c187…`) from the UI in SDK mode and send one short message. Check it resumes in Code Mode (new `toolu_cc_` pairs render) and the live cards behave.
- [ ] **Step 5:** Report results; leave the servers running.

---

## Execution notes (plan review round 1 and implementation, 2026-11-28)

The plan review (FAIL, 8 major) and the implementation changed these points; the code is the reference:

- **Fixtures** (`tests/fixtures/claude_code_mode/`): `bypass_files_shell.jsonl` (c187 lines 1-198), `default_sync.jsonl`, `agent_web_monitor_image.jsonl`, `parallel_timeout_interrupt.jsonl`, `sdk_resume.jsonl` (c187 tail), `hybrid_session.jsonl` (507f), `subagent.jsonl`, `plain_non_code_mode.jsonl` (a CLI 2.1.332 run without Code Mode). Account ids, the user e-mail and local user names are stripped. The two-eval carrier and the early Agent notification are built in the tests from real lines. `*.jsonl` is git-ignored: stage them with `git add -f`.
- **Task 2 regression**: `test_non_code_mode_session_unchanged` (hand-built native session, batch and live: kinds, links, no `twicc*` key) and `test_plain_cli_2_1_332_session_lines_are_classified`.
- **Task 4**: the `CODE_CELL` fallback runs only in the live path (`live=in_memory_items is not None`): the batch map is complete and a stale session would scan raw pages. The eval entry is consumed (popped) when its outcome is linked; the name entry when its result is rewritten. `test_live_maps_empty_after_replay` pins it.
- **Task 5**: the primary ref keeps going through `create_tool_result_link_live` (Codex overrides it); extra refs go through `_link_tool_result_live` with their own `ToolResultInfo.error_text`; `result_tool_name` stays the primary ref's. The batch pairing code is one method, `_pair_batch_tool_result`, fed a `_BatchPairing` built once per run.
- **Task 6**: base hooks `accepts_early_result`, `record_early_result`, `pop_early_results`; batch keeps early lines in memory and replays them when the tool_use enters `tool_use_map`; live records the miss and `link_early_results_live` links them when the call's item is created.
- **Task 7**: `_clear_pendings_for_tools` mirrors the single-request resolution (`_completion_awaiting_changed(bool(self._pending_requests or self._completion_hook_checks))`, expiry cancel per request, reap janitor).
- **Task 8**: `session_needs_code_mode(session_id)` is async (short DB read through `sync_to_async`, file read through `asyncio.to_thread`, never on the shared asgiref thread); `build_argv(..., code_mode=False)` merges the env only when the caller found a Code Mode session; `result_error_diagnostic(msg)` (SDK agent) returns `result`, else the joined `errors`; `HybridClaudeAgent._record_start_refusal()` reads the dead pane on a CLI exit during `STARTING`. The first-run dialog guard was dropped (spec §12: the 60 s start timeout comes first).
- **Task 10**: the pure logic lives in `frontend/src/providers/claude_code/codeMode.js` (tested with `node --test`, which cannot load `.vue` files); `ReplResultContent.vue` reuses `codex/ViewImageResult.vue` for images.
- **Out of scope, found while testing**: Monitor ticks written as `queued_command` attachments (seen in non-Code-Mode subagents too) are not linked to their Monitor card; only user-message ticks are. Pre-existing, unrelated to Code Mode.
