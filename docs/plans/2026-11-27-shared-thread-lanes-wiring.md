# Thread lanes: wiring points (enumeration against the current tree)

Source design: `docs/plans/2026-11-27-shared-thread-lanes-design.md` (sections 4.1-4.3).
All paths are relative to `src/twicc/`. Every line was checked in the working tree on 2026-11-27.
The enclosing function comes from an AST walk (`Class.method`, nested functions joined with `.`).

Legend for section A:

| Code | Meaning |
|---|---|
| (a) | agent-owned task: goes through `self._spawn` (agent code) or `agent._spawn` (manager code) |
| (b) | race or helper task awaited inside one call: exempt, stays on the caller's lane |
| (c) | process-wide (monitor, watcher): `thread_lane_task` at its start; its children inherit |
| (d) | new root after a death: `thread_lane_task` |
| (e) | `call_later` / `call_soon` whose callback creates a task: the task inside the callback is (a) |
| (f) | NEW, not in the design: a task started from a foreign thread with an empty context |

---

## Findings that change or correct the design

1. **Codex approval bridge runs on no lane (f).** `providers/codex/agent/agent.py:3956`
   (`CodexAgent._sync_approval_handler_impl`) calls `asyncio.run_coroutine_threadsafe(coro, self._loop)` from the
   Codex SDK reader thread. That thread is a plain `threading.Thread` (`openai_codex/client.py:860`,
   `_start_reader_thread`; it calls the handler through `_reader_loop` -> `_handle_server_request`,
   `client.py:891`). Python is 3.13.14: a new thread starts with an empty context. So the approval task gets an
   empty context, no lane, and runs its sync parts on the shared thread. It must be routed explicitly, for
   example `self._loop.call_soon_threadsafe(...)` with a callback that calls `self._spawn(...)` and chains the
   result into a `concurrent.futures.Future`. A lane-aware `run_coroutine_threadsafe` helper also works.
   The docstring at `:3920` says "via `asyncio.to_thread`". That is wrong for the current vendored SDK: the
   handler runs on the reader thread.
2. **`base_agent.py:1511` creates no task.** The `call_later` callback is `_check_auto_deny` itself
   (`base_agent.py:1466`). It only calls `future.set_result(...)` or re-arms the timer. The design lists it under
   "also when created from a `call_later` callback". No `self._spawn` is needed there. The two real (e) cases are
   `base_agent.py:868` and `claude_code/agent/agent.py:2408`.
3. **31 tests build agents with `__new__`** (bypassing `BaseAgent.__init__`). Examples:
   `tests/test_background_work.py`, `tests/test_shell_notice_codex.py`, `tests/test_claude_monitor_liveness.py`,
   `tests/test_codex_approvals_helpers.py`. Count: `grep -rn '__new__(\(ClaudeCodeAgent\|CodexAgent\|HybridClaudeAgent\|BaseAgent\)' tests | wc -l` = 31.
   `self._spawn` must tolerate a missing `_thread_lane` / `_lane_tasks` / `_lane_close_requested`
   (`getattr` defaults, like the existing `_init_shell_notice_state` pattern at `base_agent.py` "Separate so
   test stubs built with `__new__` can call it"), or these tests need a helper.
4. **Codex `_create_agent` can drop a constructed agent.** `providers/codex/agent/manager.py:1359` builds
   `CodexAgent(...)`. Then `:1384` `await agent._seed_context_baseline(pending_id=session_id)` can raise. The
   `except BaseException` at `:1386` closes `codex` and re-raises. The agent is never returned, so
   `_start_agent_with_admission` never sees it. With the lane opened in `BaseAgent.__init__`, that lane is never
   closed: it stays in `context_to_thread_executor` (no thread, but a registry entry and a leak in
   `thread_lane_report()`). Fix options: request the close in that `except`, or open the lane lazily on the first
   `_spawn` / `run_in_thread_lane`.
5. **`TWICC_NO_MCP` is not parsed in `settings.py`.** It is read at call time in `mcp/__init__.py:23`
   (`mcp_enabled()`). The `settings.py:422-445` range holds `TWICC_NO_CRON_RESTART` (`:422`),
   `TWICC_NO_CODEX_PLUGIN` (`:430`), `TWICC_NO_SESSION_DIRS_CLEANUP` (`:437`), `TWICC_NO_TMUX_CLEANUP` (`:445`).
6. **Hot-toggle provider tasks inherit the caller's lane.** `OrchestratorRegistry._provider_context`
   (`orchestrator.py:578-597`) is `contextvars.copy_context()` plus the provider tag, not a fresh context. So
   `schedule_finish_start` (`:426`), its `_kick_on_success` task (`:448`) and `schedule_finish_shutdown` (`:515`)
   run on the lane of the caller: a WS connection (`asgi.py:2089` -> `core/services/settings_mutation.py:371-373`)
   or an `/mcp` request (`mcp/owner_views.py:65`, `:76`). They outlive it. See section C.
7. **The DB writer task is a process root missing from the design table.** `providers/db_writer.py:742`
   (`start_db_writer`, called at `cli/run.py:301`) creates `_db_writer_loop()`. It applies async jobs and compute
   results with `sync_to_async` (for example `broadcast_session_updated`, `db_writer.py:2921`/`:2935`, called from
   `_complete_compute_result`, `:2798`). Today it runs on the shared thread. Decide: `thread_lane_task("db-writer", ...)`
   or stay on the shared thread on purpose. The statistics consumer starts inside it (B.3).
8. **Fresh-context spawns need a lane variant.** Three sites create tasks in an empty `contextvars.Context()` on
   purpose: `uploads/locks.py:146` (`run_guarded`), `providers/claude_code/title_publication.py:128`
   (`TitlePublicationWorker.request_publication`), and `core/services/question_live_set.py:366`
   (`call_soon_threadsafe(schedule_removal, ..., context=contextvars.Context())`, task at `:378`).
   `spawn_in_thread_lane` as designed uses `copy_context()`, which would bring back the request's contextvars
   (writer lease, origin). These sites need `spawn_in_thread_lane(lane, coro, context=contextvars.Context())`
   or an equivalent "fresh base context" option.
9. **Usage and statuspage tasks are already orchestrator tasks.** They start through `BaseOrchestrator._create_task`
   (`providers/claude_code/orchestrator.py:191-192`, `providers/codex/orchestrator.py:172-173`). The `_create_task`
   change covers them. No separate wiring point.
10. **Lazily re-created long-lived tasks in watchers.** `BaseSessionsWatcher._ensure_consumer`
    (`providers/sessions_watcher.py:1537-1539`) creates `session-change-consumer` in the caller's context when the
    consumer is absent or done. Callers outside the watcher's own task exist:
    `ClaudeCodeAgentManager._ingest_title_available` -> `get_watcher().process_path(path)`
    (`claude_code/agent/manager.py:242`, `sessions_watcher.py:1630` -> `_enqueue` `:1549`), and
    `request_selected_source_catch_up` (`providers/codex/source_binding.py:187`, reached from the DB writer at
    `db_writer.py:3058`). See section C.

---

## A. Agent tasks (`agent/`, `providers/claude_code/agent/` incl. `hybrid/`, `providers/codex/agent/`)

No anyio `start_soon`, no `TaskGroup`, no `call_soon`/`call_at` in these directories.
`asyncio.gather(...)` of coroutines (implicit tasks) and `asyncio.wait_for` (3.13: no task) are awaited in the
call: exempt. `asyncio.to_thread` / `run_in_executor` run in the default executor, outside every lane.

### A.1 `agent/base_agent.py`

| Line | Enclosing function | Call | What it runs | Class | Note |
|---|---|---|---|---|---|
| 868 | `BaseAgent._completion_schedule_delivery_wait` | `loop.call_later` | callback `_completion_reconsider_if_settled` (`:872`, no-op in base). Overrides: `claude_code/agent/agent.py:1912`, `codex/agent/agent.py:1879` -> `_completion_reconsider_after_delivery` (`:875`) -> `_completion_refresh` (`:941`) | (e) | tasks it creates: `:916`, `:969`, `:985`. Mark those as `self._spawn`. |
| 916 | `BaseAgent._completion_own_task` | `asyncio.create_task` | completion publication coroutine (`completion-<sid>`), kept in `_completion_tasks` | (a) `self._spawn` | `_notify_state_change` gathers `_completion_tasks` at DEAD (`:1116`) |
| 969 | `BaseAgent._completion_refresh` | `asyncio.create_task` | `_completion_wait(candidate)` (`completion-timer-<sid>`) | (a) `self._spawn` | |
| 985 | `BaseAgent._completion_schedule_retry` | `asyncio.create_task` | `_completion_retry_wait(snapshot, delay)` (`completion-retry-<sid>`) | (a) `self._spawn` | |
| 1164 | `BaseAgent._transition_to_dead` | `asyncio.create_task` | `_notify_state_change()` (`dead-notify-<sid>`) | (b) | shield-looped until done (`:1178-1221`). Done before the `finally`. Stays on the caller's lane (design (3)). Optional `self._spawn`: it is done before `_maybe_close_lane()` runs. |
| 1511 | `BaseAgent._check_auto_deny` | `loop.call_later` | re-arms `_check_auto_deny` itself (`:1466`) | none | the callback creates no task (finding 2) |
| 1803 | `BaseAgent._schedule_background_work_refresh` | `loop.create_task` | `_run_background_work_refresh()` | (a) `self._spawn` | sync method, reached from many sync helpers and from `:2408`'s callback |
| 1894 | `BaseAgent._race_force` | `asyncio.ensure_future` | the raced `coro` | (b) | cancelled and awaited in `finally` |
| 1895 | `BaseAgent._race_force` | `asyncio.ensure_future` | `self._force_kill.wait()` | (b) | idem |
| 2338 | `BaseAgent` kill helper | `loop.run_in_executor(None, _do_kill)` | process kill | none | default executor |

Lifecycle points in `base_agent.py`:

| Item | Line |
|---|---|
| `BaseAgent.__init__` (signature) | 112-120 |
| `self._dead_callback_done_event = asyncio.Event()` (in `__init__`) | 188 |
| `async def _transition_to_dead` | 1124 |
| `notify_task = asyncio.create_task(...)` | 1164 |
| `try:` (shield loop) / `finally:` | 1178 / 1222 |
| `self._turn_trigger_discard(...)` inside the `finally` | 1233 |
| `self._dead_callback_done_event.set()` | 1236 (last line of the `finally`) |
| `async def start` (base) | 2216 |
| `async def interrupt_or_kill` (base) | 2252 |

Insertion point for the design: after `:1236`, still inside the `finally` (`:1222`), set
`self._lane_close_requested = True` and call `self._maybe_close_lane()`.

### A.2 `agent/base_manager.py`

| Line | Enclosing function | Call | What it runs | Class | Note |
|---|---|---|---|---|---|
| 392 | `BaseAgentManager.shutdown` (inner list) | `asyncio.create_task` | `stop_for_shutdown(agent)` (`shutdown-<sid>`) | (b) | awaited with `asyncio.wait(..., timeout)` at `:398`, pending ones cancelled |
| 464 | `BaseAgentManager._prepare_attachment_plan` | `asyncio.ensure_future` | `asyncio.to_thread(committer.prepare_attachments, ...)` | (b) | shielded (`:468`); default executor, no lane |
| 1642 | `BaseAgentManager._complete_ephemeral` | `asyncio.create_task` | `self.kill_agent(agent.session_id, reason="ephemeral-done")` | (a) `agent._spawn` | kept in `_ephemeral_cleanup_tasks`, drained by `shutdown` (`:439-441`). The task ends after the death, so its done callback closes the lane. |
| 1688 | `BaseAgentManager._flush_pending_title` | `asyncio.create_task` | `_retry_flush_pending_title(agent, pending)` (`pending-title-retry-<sid>`) | (a) `agent._spawn` | cancelled in the DEAD callback (`:1581`) |
| 1809 | `BaseAgentManager._on_flush_success` | `asyncio.create_task` | `_verify_pending_title_after_delay(...)` (`pending-title-verify-<sid>`) | (a) `agent._spawn` | cancelled in the DEAD callback (`:1582`) |
| 2191 | `BaseAgentManager._ensure_timeout_monitor_running` (def `:2186`) | `asyncio.create_task` | `_run_timeout_monitor()` (`agent-timeout-monitor`) | (c) `thread_lane_task` | started lazily from `_register_and_start` (`:818`), i.e. from the first starter's lane. `self._stop_event = asyncio.Event()` at `:2190`; `_start_extra_monitors()` at `:2197` |
| 2309 | `BaseAgentManager._shell_notice_step` (def `:2267`) | `asyncio.create_task` | `send_shell_notice(agent, now, reminder=...)` (`shell-notice-<sid>`), stored in `agent._shell_notice_task` | (a) `agent._spawn` | called from the timeout monitor (`:2241`) |

Start path in `base_manager.py`:

| Item | Line |
|---|---|
| `async def _start_agent` | 502 |
| `async def _start_agent_with_admission` | 550 |
| `agent = await self._create_agent(...)` | 608 |
| `except Exception as exc:` around `_create_agent` (no agent object yet) | 612-618 |
| `await self._register_and_start(agent, text, resume=resume, **start_kwargs)` | 683 |
| **start-failure path**: `except BaseException as exc:` | 684-711 (`note_interrupt_requested` `:696`, `interrupt_or_kill(reason=kill_reason)` `:697`, registry pop `:706-708`, `raise failure from exc` `:710`, `raise` `:711`) |
| failure recorded inside `start` (agent already DEAD): `failure = getattr(agent, "start_failure", None)` | 714-716 |
| `return agent.session_id` | 717 |
| `async def _register_and_start` | 719 |
| `await self._on_state_change(agent)` (initial STARTING broadcast) | 814 |
| **`await agent.start(text, self._on_state_change, resume=resume, **start_kwargs)`** | **816** |
| `self._ensure_timeout_monitor_running()` | 818 |
| base `async def _create_agent` (abstract) | 2450 |
| base `def _start_extra_monitors` (no-op) | 2499 |

The close request on start failure belongs in the `except BaseException` at `:684` (after `interrupt_or_kill`), and
for the `:714` case (DEAD recorded inside `start`, which already ran `_transition_to_dead`, so already requested).

Override: `ClaudeCodeAgentManager._register_and_start` (`claude_code/agent/manager.py:362`) wraps the base
(`:364` ephemeral, `:384` normal). It runs title-process bookkeeping before and after; only the base call reaches
`agent.start`.

### A.3 `providers/claude_code/agent/agent.py` (`ClaudeCodeAgent`)

| Line | Enclosing function | Call | What it runs | Class | Note |
|---|---|---|---|---|---|
| 1480 | `ClaudeCodeAgent.start` (def `:1116`) | `asyncio.create_task` | `_run_message_loop()` (`claude_code-process-<sid>`) | (a) `self._spawn` | created inside `start`, so it inherits the lane anyway; `_spawn` is for `_lane_tasks` tracking |
| 2408 | `ClaudeCodeAgent._arm_wakeup_refresh` | `loop.call_later` | callback `_completion_wakeup_due` (`:2412`) -> `_completion_holds_changed` (`base_agent.py:557` -> `_completion_refresh`) and `_schedule_background_work_refresh` (`base_agent.py:1803`) | (e) | tasks covered by `:916`/`:969`/`:985`/`:1803` |
| 3113 | `ClaudeCodeAgent` disconnect path | `asyncio.shield(client.disconnect())` | | (b) | awaited |

SDK connection: `ClaudeSDKClient(options=options)` at `:1437`, `await self._client.connect()` at `:1450`, both inside
`start` (`:1116`). The SDK reader, control-request handlers, stderr reader and MCP bridge are created there and
inherit the lane of `run_in_thread_lane(agent._thread_lane, agent.start(...))`.

### A.4 `providers/claude_code/agent/hybrid/agent.py` (`HybridClaudeAgent`)

| Line | Enclosing function | Call | What it runs | Class |
|---|---|---|---|---|
| 351 | `HybridClaudeAgent.start` (def `:190`) | `asyncio.create_task` | `_first_paste(...)` (`hybrid-first-paste-<sid>`) | (a) `self._spawn` |
| 599 | `HybridClaudeAgent._start_block_poll` | `asyncio.create_task` | `_poll_until_unblocked()` (`hybrid-block-poll-<sid>`) | (a) `self._spawn` |
| 1038 | `HybridClaudeAgent.resolve_pending_request` | `asyncio.create_task` | `_finalize_gui_answer(pending, response)` (`hybrid-gui-answer-<sid>`), untracked | (a) `self._spawn` |
| 1098 | `HybridClaudeAgent._clear_all_pendings` | `asyncio.ensure_future` | `_janitor_files(cleared, reap=...)`, untracked, can run after death | (a) `self._spawn` |
| 1132 | `HybridClaudeAgent._schedule_gui_expiry` | `asyncio.create_task` | nested `_expire()` (`hybrid-gui-expiry-<sid>`) | (a) `self._spawn` |
| 1148 | `HybridClaudeAgent._start_liveness_monitor` | `asyncio.create_task` | `_liveness_loop()` (`hybrid-liveness-<sid>`) | (a) `self._spawn` |
| 1379 | `HybridClaudeAgent._spawn_auto_paste` | `asyncio.create_task` | `_run_auto_paste(commands)` (`hybrid-auto-paste-<purpose>-<sid>`) | (a) `self._spawn` |

`super().__init__` at `:106`. `interrupt_or_kill` at `:1285`.

### A.5 `providers/claude_code/agent/hybrid/hooks_watcher.py` (process-wide)

| Line | Enclosing function | Call | What it runs | Class |
|---|---|---|---|---|
| 57 | `HybridHooksWatcher.start` | `asyncio.ensure_future` | `_watch_loop()` | (c) inherits the watcher root (`cli/run.py:529`) |
| 84 | `HybridHooksWatcher._watch_loop` | `asyncio.ensure_future` | `_process_file(path)` -> `handle_hybrid_hook(...)` | (c) inherits; short per event |
| 103 | `HybridHooksWatcher._scan_existing` | `asyncio.ensure_future` | `_process_file(path)` | (c) inherits |

### A.6 `providers/claude_code/agent/manager.py` (`ClaudeCodeAgentManager`)

| Line | Enclosing function | Call | What it runs | Class | Note |
|---|---|---|---|---|---|
| 447 | `_reconcile_inactive_title` | `asyncio.create_task` | `asyncio.to_thread(rename_session_in_jsonl, ...)` | (b) | shield-looped; default executor |
| 1079 | `observe_hybrid_jsonl_signals` | `asyncio.create_task` | `_publish_hybrid_observations(agent, guard, terminal)` (`hybrid-observations-<sid>`), in `_hybrid_signal_tasks` | (a) `agent._spawn` | must stay out of `_completion_tasks` (comment `:1076-1077`); `_lane_tasks` is a separate set, so this holds. Caller: the watcher lane. |
| 1184 | `_start_extra_monitors` (def `:1177`) | `asyncio.create_task` | `_run_cron_expiry_monitor()` (`cron-expiry-monitor`) | (c) `thread_lane_task` | lazily, from `base_manager.py:2197` |
| 1482 | `_on_state_change` | `asyncio.create_task` | `_restart_crons_for_session(sid)` (`cron-restart-<sid>`, def `:1620`), in `_cron_restart_tasks` (`:1486`) | (d) `thread_lane_task` | after DEAD |
| 1876 | `_after_background_work_change` | `asyncio.create_task` | nested `_apply()` (`deferred-settings-<sid>-<id>`) | (a) `agent._spawn` | can restart the agent: the new agent gets its own lane through `_register_and_start` |

Agent construction (all call `BaseAgent.__init__` through `super().__init__`):

| Site | Line | Enclosing function |
|---|---|---|
| `HybridClaudeAgent(...)` (boot adoption) | 1003 | `ClaudeCodeAgentManager.adopt_running_hybrid_sessions` |
| `await self._register_and_start(agent, "", resume=True, adopt=True)` (adoption start) | 1011 | idem (called from `cli/run.py:527`) |
| `HybridClaudeAgent(...)` | 1156 | `ClaudeCodeAgentManager._create_agent` (def `:1121`) |
| `ClaudeCodeAgent(...)` | 1162 | idem |
| `super().__init__` in `ClaudeCodeAgent` | `claude_code/agent/agent.py:290` | `ClaudeCodeAgent.__init__` |

### A.7 `providers/codex/agent/agent.py` (`CodexAgent`)

| Line | Enclosing function | Call | What it runs | Class | Note |
|---|---|---|---|---|---|
| 1152 | `_deliver_after_rejected_steer` | `asyncio.create_task` | `_run_turn("", None, turn_handle=...)` (`codex-turn-<sid>`) | (a) `self._spawn` | |
| 1171 | `_schedule_turn` | `asyncio.create_task` | `_run_turn(text, images, ...)` (`codex-turn-<sid>`) | (a) `self._spawn` | |
| 2106 | `_try_arm_subagent_hold` | `asyncio.create_task` | `_watch_ephemeral_subagents()` (`ephemeral-children-<sid>`) | (a) `self._spawn` | |
| 2185 | `_apply_subagents_stopped` | `asyncio.create_task` | `_retry_subagents_stopped(tracked)` (`subagents-stopped-retry-<sid>`) | (a) `self._spawn` | not in the design's list |
| 2348 | `compact` | `asyncio.create_task` | `_compaction_safety_timeout()` (`codex-compact-timeout-<sid>`) | (a) `self._spawn` | |
| 2500 | `_apply_goal_command` | `asyncio.create_task` | `_run_goal_continuation(self._goal_monitor)` (no name) | (a) `self._spawn` | |
| 3047 | `interrupt_or_kill` (def `:2976`) | `asyncio.ensure_future` | `self._force_kill.wait()` | (b) | raced with `_turn_task` |
| 3956 | `_sync_approval_handler_impl` (def `:3919`) | `asyncio.run_coroutine_threadsafe` | `_async_approval_handler(method, params)` | **(f)** | runs on the SDK reader thread, empty context (finding 1) |
| 4100 | `_handle_auto_deny` | `loop.create_task` | `_send_auto_deny_reason(thread_id)`, in `_auto_deny_inject_tasks` | (a) `self._spawn` | |

`super().__init__` at `:532`. `self._loop = asyncio.get_running_loop()` at `:884` (in `start`, def `:816`).
The SDK default handler is replaced at `:746-752`.

### A.8 `providers/codex/agent/manager.py` (`CodexAgentManager`)

| Line | Enclosing function | Call | What it runs | Class |
|---|---|---|---|---|
| 200 | `_reassert_codex_title_after_resume` (def `:165`) | `asyncio.create_task` | `_repush_codex_title_after_delay(sid)` (`codex-resume-title-reassert-<sid>`), in `_pending_title_verify_tasks` (cancelled at DEAD, `base_manager.py:1582`) | (a) `agent._spawn` |

Agent construction: `CodexAgent(...)` at `:1359` in `CodexAgentManager._create_agent` (def `:1090`).
Risk window `:1384` -> `:1386` (finding 4).

### A.9 Other agent modules

`agent/auto_deny.py`, `completion.py`, `send_lanes.py`, `shell_notice.py`, `ephemeral.py`, `work_dirs.py`,
`claude_code/agent/permissions.py`, `elicitation.py`, `raw_stream.py`, `codex/agent/approvals.py`,
`goal_continuation.py`, `active_tools.py`: no task creation. `codex/agent/sdk_logger.py:220` starts a
`threading.Thread` (stderr drain): no asyncio task, no lane impact.

---

## B. Process roots

### B.1 `cli/run.py` startup tasks (all in `_run_server`, def `:279`)

Suggested lane / task name in the right column.

| Line | Task | Lane name |
|---|---|---|
| 301 | `start_db_writer()` -> task at `providers/db_writer.py:742` (not a `create_task` in run.py) | `db-writer` (finding 7) |
| 387 | `start_title_auto_task(shutdown_event)` | `title-auto` |
| 388 | `start_logical_turn_cleanup_task(shutdown_event)` | `logical-turn-cleanup` |
| 392 | `run_data_backups_watcher()` | `data-backups` |
| 396 | `start_timeline_decision_task(shutdown_event)` | `timeline-decision` |
| 403 | `await inline_exports.start()` (inline, not a task; worker task at `inline_artifacts/share_exports.py:777`) | `inline-export-coordinator` (B.3) |
| 413 | `await start_shared_watch(shared_directories)` (inline; task at `shared_file_watch.py:115`) | `shared-file-watch` (not in the design list) |
| 414 | `await orchestrators.start_all(...)` (inline; tasks at `orchestrator.py:260`, `:271`) | B.2 |
| 449 | `_orchestrate_global_search(...)` | `search-orchestrator` |
| 454 | `start_price_sync_task(shutdown_event)` | `price-sync` |
| 455 | `start_quota_wakeup_task(shutdown_event)` | `quota-wakeup` |
| 456 | `start_content_maintenance_task(shutdown_event, compute_work=...)` | `content-maintenance` |
| 459 | `start_peer_purge_task(shutdown_event)` | `peer-purge` |
| 460 | `start_tmux_cleanup_task(shutdown_event)` | `tmux-cleanup` |
| 461 | `start_upload_cleanup_task(shutdown_event)` | `upload-cleanup` |
| 462 | `start_composer_attachments_cleanup_task(shutdown_event)` | `composer-attachments-cleanup` |
| 465 | `start_last_used_flush_task(shutdown_event)` | `last-used-flush` |
| 466 | `start_share_view_flush_task(shutdown_event)` | `share-view-flush` |
| 467 | `start_denial_flush_task(shutdown_event)` | `denial-flush` |
| 468 | `start_telemetry_task(shutdown_event)` | `telemetry` |
| 469 | `start_version_check_task()` | `version-check` |
| 476 | `backfill_unimported_trust()` | `trust-backfill` |
| 482 | `discover_all_project_icons()` | `icon-discovery` |
| 486 | `start_tips_watcher_task(shutdown_event)` | `tips-watcher` |
| 487 | `start_help_watcher_task(shutdown_event)` | `help-watcher` |
| 493 | `heartbeat_loop()` | `heartbeat` |
| 494 | `get_drop_requests_watcher().start()` | `drop-watcher` |
| 499 | `start_mcp_task(shutdown_event)` | `mcp-task` |
| 505 | `get_artifacts_watcher().start()` | `artifacts-watcher` |
| 527 | `await ...adopt_running_hybrid_sessions()` (inline; agents start through `_register_and_start`) | agent lanes |
| 529 | `get_hybrid_hooks_watcher().start()` | `hybrid-hooks-watcher` |
| 544 | `check_shared_thread_connection(shutdown_event)` | **stays plain** `asyncio.create_task` (checks the shared thread's own connection) |

Other startup work in `run.py`: `start_runtime_diagnostics()` at `:271` (`run_server`, def `:263`) creates
`runtime_diagnostics.py:1302` (`RuntimeDiagnostics.start`, `twicc-runtime-loop-beat`). `runtime_diagnostics.py` is
an uncommitted file in the checkout. `start_pending_session_reindexes()` at `:230` (`_orchestrate_global_search`)
and `kick_off_search_indexing()` at `:236` create tasks at `search_indexing_task.py:326` and `:287`, inheriting the
`search-orchestrator` lane (see C for other callers).

### B.2 `orchestrator.py`

| Line | Enclosing function | What | Wiring |
|---|---|---|---|
| 130-154 | `BaseOrchestrator._create_task` | `ctx = contextvars.copy_context()` `:151`, `ctx.run(current_provider.set, ...)` `:152`, `asyncio.create_task(coro, name=name, context=ctx)` `:154` | replace `:154` by `ctx.run(thread_lane_task, name, coro, task_name=name)` (design). `name` is `None` at every current call site (see below): a lane name must be derived (for example from `coro.__qualname__`). |
| 260 | `OrchestratorRegistry.start_all` | `_predownload_codex_runtime()` (`codex-runtime-predownload`) | `thread_lane_task` (not in the design list) |
| 271 | `OrchestratorRegistry.start_all` | `_start_with_state(provider)` per provider, gathered `:276` | (b) awaited in `start_all`; inherits run root |
| 361 | `OrchestratorRegistry.begin_start` | `set_provider_state(STARTING)` | (b) awaited |
| 426 | `OrchestratorRegistry.schedule_finish_start` | `finish_start(provider)` | C (own lane) |
| 448 | `OrchestratorRegistry.schedule_finish_start._kick_on_success` | `_kick_search_after_compute(provider)` | C (own lane) |
| 483 | `OrchestratorRegistry.begin_shutdown` | `set_provider_state(STOPPING)` | (b) awaited |
| 515 | `OrchestratorRegistry.schedule_finish_shutdown` | `finish_shutdown(provider)` | C (own lane) |
| 578-597 | `OrchestratorRegistry._provider_context` | `copy_context()` + tag | finding 6 |
| 758 | `OrchestratorRegistry.shutdown_all` | `_shutdown_with_state(provider)` | (b) gathered |

`_create_task` call sites (all `name=None`): `providers/claude_code/orchestrator.py:189` (initial sync), `:190`
(dependency orchestrator), `:191` (usage sync), `:192` (statuspage), `:193` (commands), `:194` (original file cache
cleanup), `:195` (model retirement), `:199` (plans watcher), `:525` (compute), `:539` (cron restart), `:548`
(sessions watcher); `providers/codex/orchestrator.py:170`, `:171`, `:172` (usage), `:173` (statuspage), `:174`,
`:175`, `:178`, `:542` (compute), `:553` (watcher). Also `providers/claude_code/orchestrator.py:408` and
`providers/codex/orchestrator.py:376` (`asyncio.ensure_future` of the initial-sync thread future, in
`_run_initial_sync`) and `:395` / `:363` (`run_coroutine_threadsafe` from the sync thread, `on_session_progress`):
these run inside the initial-sync task; the thread callbacks get the thread's context (the sync thread is started
by the orchestrator; check whether it copies the context before relying on it).

### B.3 Other process-wide starts named in the design

| Root | Start point (line, function) | Task creation (line, function) | Note |
|---|---|---|---|
| Statistics consumer | `providers/db_writer.py:2552` `_statistics_consumer.start()` in `_db_writer_loop` (after `_db_writer_ready.set_result` `:2547`, gated by `TWICC_STATISTICS_CONSUMER_AUTOSTART` `:2549`) | `providers/statistics_runtime.py:65` `StatisticsConsumer.start` (`self._task = asyncio.create_task(self._run())`); close task `:137` `StatisticsConsumer.close` | its reads use its own `ThreadPoolExecutor` (`:58`, `statistics-reader`), not `sync_to_async`; a lane matters only for other sync parts. Inherits the DB writer task's context today. |
| Share exports coordinator | `cli/run.py:403` `await inline_exports.start()` | `inline_artifacts/share_exports.py:777` `InlineExportCoordinator.start` (`inline-export-coordinator`) | `start()` itself awaits `reconcile_inline_exports()` and `_load_live_shares()` inline on the run root. Per-share tasks `:954` (`schedule_public_reconcile`, `inline-public-<id>`) come from an HTTP view (`share/inline_artifact_views.py:63`): no lane. |
| Usage task | via `_create_task`: `claude_code/orchestrator.py:191`, `codex/orchestrator.py:172` | `claude_code/usage_task.py:45`, `codex/usage_task.py:49` | finding 9 |
| Statuspage task | via `_create_task`: `claude_code/orchestrator.py:192`, `codex/orchestrator.py:173` | `providers/statuspage_task.py:97` | finding 9 |
| Trust projection | `core/services/trust.py:31` `_schedule_projection` | `:48` `asyncio.create_task(_run())`, kept in `_projection_tasks` (`:28`) | callers: `resolve_project_trust` (`:339`, `:370`), `decide_project_trust` (`:417`, `:433`). Reached from HTTP views (`views.py:935`, `:971`), `/mcp` and CLI through `core/services/project_mutation.py:539`, the drop watcher (`drop_requests_watcher.py:145`), the backfill (`trust.py:467`). Wire `thread_lane_task("trust-projection", ...)` at `:48`. |
| Native TTS sessions | `tts/native_sessions.py:425` `NativeSessionRegistry.open` (called from `tts/native_consumer.py:83`); closed in `NativeSession.close` `:392` (also via `registry.expire` `:438`, `registry.shutdown` `:446`, called at `cli/run.py:550`) | see table below | lane `tts-native`, opened in `NativeSession.__init__` (`:29`) or `open` (`:425`), closed at the end of `close` (`:392-413`) |
| TTS refresh loop | `tts/native_timeline.py:418` `self._refresh_task = self._spawn(self._refresh_loop())` in `TimelineListener.invalidate` | `_spawn` at `:215-220` (`asyncio.create_task(coroutine, name='native-timeline')` `:216`) | `TimelineListener` is built in `NativeSession.__init__` (`native_sessions.py:39`) |

Native TTS task and timer sites:

| Line | Enclosing function | Call | What | Wiring |
|---|---|---|---|---|
| `native_sessions.py:105` | `NativeSession.heartbeat` | `loop.call_later(HEARTBEAT_TTL, self._heartbeat_expired)` | callback -> `disconnect()` -> arms `:122` | (e) chain: the timer captures the WS lane context |
| `native_sessions.py:122-123` | `NativeSession.disconnect` | `loop.call_later(DISCONNECT_TTL, lambda: asyncio.create_task(self.registry.expire()))` | registry-wide expiry; closes sessions | the task inside the lambda: `spawn_in_thread_lane(<session lane>, ...)` or `thread_lane_task("tts-native-expire", ...)` (it closes the session that owns the lane) |
| `native_sessions.py:171` | `NativeSession._reserve` | `asyncio.create_task(self._prepare(...), name='native-tts-prepare')` | speech preparation; calls `open_speech` -> `tts/streams.py:410` | `spawn_in_thread_lane(<session lane>, ...)` |
| `native_timeline.py:216` | `TimelineListener._spawn` | `asyncio.create_task(coroutine, name='native-timeline')` | callers `:266` (`_initialize`), `:279` (`select`), `:418` (`_refresh_loop`), `:779` (`_observe_summary`) | `spawn_in_thread_lane(<session lane>, ...)` |
| `native_timeline.py:380` | `TimelineListener._subscribe` | `asyncio.create_task(self._watch(layer, channel), name='native-timeline-updates')` | channel-layer watcher | `spawn_in_thread_lane(<session lane>, ...)` |
| `native_consumer.py:111` | `NativeTtsConsumer.receive_json` | `asyncio.create_task(self._send_frames(), name='native-tts-websocket-writer')` | per-connection writer, cancelled in `disconnect` (`:135-140`) | inherits the `ws` lane: fine |

### B.4 HTTP / WebSocket / MCP roots

| Item | File:line | Function | Note |
|---|---|---|---|
| `_DETACHED_TASKS` | `asgi.py:480` | module | |
| `_spawn_detached` | `asgi.py:483-497` (`asyncio.create_task(coro)` at `:489`) | `_spawn_detached` | callers: `:1000` (`WSConsumer._receive_frame`, suggest_title), `:1148` (`_handle_send_message`), `:1631` (`_handle_set_session_hybrid`), `:1720` (`_handle_kill_process`), `:1894` (`_handle_interrupt_session`). The `label` is available for the lane name. |
| `WSConsumer.__call__` | `asgi.py:531-559` (`HeartbeatTransport(...)` `:532`, inner `application` `:536`, `await self._heartbeat_transport.run(application)` `:542`) | | |
| connection cleanup task | `asgi.py:555` | `WSConsumer._cleanup_connection` | `layer.group_discard`, shield-looped: inherits `ws` lane, fine |
| `HeartbeatTransport.run` | `websocket_transport.py:87-90` (reader `:89`, consumer `:90`) | | inherits `ws` lane |
| `websocket_urlpatterns` | `asgi.py:2748-2759` | | `NativeTtsConsumer` `:2749`, `terminal_application` `:2751`/`:2753`/`:2755`, `ShareConsumer` `:2757`, `WSConsumer` `:2758` |
| `http_router` | `asgi.py:2765-2778` (`handle_mcp` `:2776`, Django `:2778`) | | |
| **`"websocket"` branch** | `asgi.py:2787-2789` (`ProtocolTypeRouter` `:2784-2791`) | module | wrap here: `"websocket": <lane wrapper>(SessionMiddlewareStack(URLRouter(websocket_urlpatterns)))`. `application` is then wrapped by `FrontendStaticFiles` (`:2798`) and `PublicOriginGate(application, ShareOnlyApp(application))` (`:2808`). `ShareOnlyApp` wraps the same router, so `ws/share/` goes through the branch too. `PublicOriginGate.__call__` (`origin_gate.py:118`) calls `read_routing_settings()` (`:137`) synchronously on the loop before the branch: no `sync_to_async`, so no lane issue. |
| `handle_mcp` | `mcp/endpoint.py:68` | | external path `:127` (`get_external_session_manager().handle_request`), local path `:151` (`get_session_manager().handle_request`). Both managers are `stateless=True` (`mcp/server.py:317`, `:380`): the SDK runs each server task through `self._task_group.start(run_stateless_server)` (`mcp/server/streamable_http_manager.py:255`). anyio's `_spawn` calls `loop.create_task(...)` without `context`, so the server task copies the request's context and inherits the `mcp` lane. Tool calls run CLI commands with `asyncio.to_thread(_run_invoke, argv)` (`mcp/server.py:103`), which copies the lane contextvar into the worker thread. |
| `origin_gate.py` MCP call | `origin_gate.py:155-156` | `PublicOriginGate.__call__` | `handle_mcp({**scope, "twicc_external_mcp": True}, ...)` |
| `origin_gate.py` OAuth app | `origin_gate.py:157-158` | `PublicOriginGate.__call__` | `oauth_application(scope, receive, send)` |
| `uploads/locks.py` `run_guarded` | def `:138`, `asyncio.create_task(coro, context=contextvars.Context())` `:146`, docstring `:12-16` | `run_guarded` | finding 8 |

### B.5 Lazily started process-wide tasks in managers and services

| Task | Line | Function | Wiring |
|---|---|---|---|
| agent timeout monitor | `agent/base_manager.py:2191` | `_ensure_timeout_monitor_running` | `thread_lane_task("agent-timeout-monitor", ...)` |
| Claude cron expiry monitor | `claude_code/agent/manager.py:1184` | `_start_extra_monitors` | `thread_lane_task("cron-expiry-monitor", ...)` |
| Claude cron restart (post-death root) | `claude_code/agent/manager.py:1482` | `_on_state_change` | `thread_lane_task("cron-restart:<id8>", ...)` |
| Claude title publication worker, one task per session | `providers/claude_code/title_publication.py:128` (`context=Context()`) | `TitlePublicationWorker.request_publication`; worker configured lazily by `ClaudeCodeAgentManager._ensure_title_publications` (`claude_code/agent/manager.py:196`) via `configure_publications` (`title_publication.py:354`) | today: no lane (empty context) -> shared thread. Needs its own lane with a fresh base context (finding 8). Its hooks run `_title_lane` (`manager.py:218`, `sync_to_async` under the DB write lock). |
| session-change consumer | `providers/sessions_watcher.py:1539` | `BaseSessionsWatcher._ensure_consumer` | finding 10; `thread_lane_task("session-change-consumer:<provider>", ...)` |
| MCP events writer (re-created) | `mcp/events/runtime.py:221` | `EventsRuntime._ensure_writer` (also from `_write_barrier` `:223`) | first start inherits `mcp-task`; a re-creation from a request lane would outlive it |
| MCP events supervisor | `mcp/events/runtime.py:205` | `EventsRuntime.start` | inherits `mcp-task` |
| MCP event delivery | `mcp/events/runtime.py:730` | `EventsRuntime._start_delivery`, scheduled by `call_soon_threadsafe` from the `mcp-events-worker` thread (`:721`, thread `:212`) | empty context today -> no lane; give it the `mcp-task` lane or its own |
| search indexing | `search_indexing_task.py:287` | `kick_off_search_indexing` | `thread_lane_task("search-indexing", ...)` (callers: `cli/run.py:236`, `orchestrator.py:672`) |
| per-session reindex | `search_indexing_task.py:326` | `request_session_reindex` | `thread_lane_task("search-reindex", ...)` (callers: `core/services/title_automation.py:143`, `providers/background_compute_task.py:802`, `providers/codex/background_compute.py:1018`, `search_indexing_task.py:336`, `:349`) |

---

## C. Other long-lived tasks created from a context that is a lane under the design

Verdict column: "inherit" = fine on the creator's lane; "own lane" = outlives its creator or is shared work.

| File:line | Function | Created from (lane under the design) | What | Outlives creator? | Verdict |
|---|---|---|---|---|---|
| `orchestrator.py:426` | `schedule_finish_start` | WS (`settings_mutation.py:373` <- `asgi.py:2089`) or `/mcp` (`mcp/owner_views.py:65`, `:76`) | `finish_start` -> `orch.start()` (sync work such as `ensure_twicc_plugin_installed`) | yes | own lane (`provider-start:<p>`) |
| `orchestrator.py:448` | `schedule_finish_start._kick_on_success` | done callback, context of the scheduler (WS or `/mcp`) | `_kick_search_after_compute` -> `kick_off_search_indexing` | yes (waits for `compute_done`) | own lane |
| `orchestrator.py:515` | `schedule_finish_shutdown` | WS or `/mcp` | `finish_shutdown` -> `orch.shutdown()` (drains agents, seconds) | yes | own lane (`provider-stop:<p>`) |
| `core/services/trust.py:48` | `_schedule_projection` | `/mcp`, drop watcher, HTTP | provider-config projection (can spawn a Codex app-server) | yes | own lane (design B) |
| `search_indexing_task.py:326` | `request_session_reindex` | title-auto, compute coordinators | coalescing reindex runner | yes, shared | own lane |
| `search_indexing_task.py:144` | `_MarkIndexedBuffer.add` | the indexing runner | `_delayed_flush` | no (drained by `buffer.drain()`) | inherit |
| `summaries/service.py:442` | `acquire_summary` | native TTS lane (`tts/native_timeline.py:770`), HTTP (`summaries/views.py`), speech (`tts/service.py:358` via `retain_summary_for_speech` `:569`) | `run.generate()` (`message-summary`), shared by key in `_runs` | yes, shared between requesters | own lane (`summary`) |
| `summaries/service.py:322` | `_SummaryRun.generate` | the summary run | save under the DB write lock | no | inherit |
| `summaries/service.py:373-374`, `:389` | `SummaryHandle.__init__` timers -> `_expire` | creator of the handle | `release_summary` | short | inherit |
| `tts/streams.py:410` | `start_stream` | native prepare task (`native_sessions.py:171`) or HTTP speech view (`tts/views.py`) via `tts/service.py:411` (`_open_speech`) | audio pump; `on_end` -> `_record_last_test` (`tts/service.py:551`) | ends with the stream; native session close releases its audio | inherit |
| `tts/streams.py:281`, `:306` | `AudioStream.touch`, `_arm_unclaimed_timer` | stream owner | `call_later` safety/unclaimed timers | timers only | inherit |
| `tts/openrouter.py:369` | `schedule_cost_log` | stream task | cost fetch then `on_cost` -> `_record_last_test` | can outlive a closed native session | inherit (rare short orphan) |
| `tts/adapt.py:263`, `tts/script.py:290/345/346/525` | stream internals | stream task | | no | inherit |
| `android_push/delivery.py:30` | `dismiss_sessions` | WS (`asgi.py:2513`, `:2577`), agent lane via `external_notifications.py:145`, HTTP (`views.py:1594`), `core/services/session_visibility.py:187` | push dismissals (`asyncio.to_thread` only) | short | inherit (lane-irrelevant) |
| `android_push/delivery.py:73` | `dispatch` | agent / notification paths | push send; `Session.objects...aexists()` (`:66`, `sync_to_async`) | short | inherit (possible short orphan) |
| `external_notifications.py:460` | `_spawn` | agent lane (`_detect_and_send` `:221-229`), usage task (`_send_extra_usage_started` `:308-313`), peer events (`_send_peer_event` `:450-455`) | Apprise send; `_deferred_send` sleeps until presence expires (`:478`) | yes | inherit: no `sync_to_async` in the module (Apprise `async_notify` `:498`) |
| `core/services/attachments/lifecycle.py:271` | `delivery_release._release` | agent delivery callback | `_release_delivered` (`asyncio.to_thread`, `settle_entry_uploads`) | yes, short | inherit (lane-irrelevant except `settle_entry_uploads`) |
| `core/services/question_live_set.py:378` | `schedule_removal` (scheduled at `:366` with `context=contextvars.Context()`) | DB commit callback | `removal_task` -> `run_under_db_write_lock(sync_to_async(...))` | yes | today no lane -> shared thread. Own lane needs a fresh-context spawn (finding 8). |
| `core/services/timeline_signal.py:94`, `:106` | `_arm`, `_fire` (scheduled by `call_soon_threadsafe` `:78` from the committing thread) | lane thread context (asgiref copies the context into the lane thread) | `_flush` (`asyncio.to_thread` only) | yes | inherit (lane-irrelevant) |
| `mcp/batch.py:74`, `:131` | `BatchRuntime.run`, `_launch` | `/mcp` request lane | batch coordinator and children | children can finish after a cancelled request | inherit (short orphans after cancel); children serialize their sync parts on the request lane, as today on the shared thread |
| `mcp/events/delivery.py:247` | `VerificationService.verify` | `/mcp` | webhook verification, shield-awaited | no | inherit |
| `cli/_drop_request/transport.py:141` | `submit` (backend mode) | worker thread of `mcp/server.py:103` (`asyncio.to_thread`, lane contextvar copied) | `execute_drop_payload` | awaited by the request (`future.result()`) | inherit |
| `drop_requests_watcher.py:335`, `:358` | `_watch_loop`, `_scan_existing` | drop-watcher lane | `_process_file` -> `execute_drop_payload` (CLI commands, `wait-reply` up to 300 s) | no | inherit; all CLI drop requests share one lane, as today. Optional per-request lane (`drop-request`). |
| `providers/sessions_watcher.py:1539` | `_ensure_consumer` | watcher lane; also Claude title worker (`claude_code/agent/manager.py:242`), DB writer (`codex/source_binding.py:187`) | `session-change-consumer` | yes | own lane (finding 10) |
| `providers/sessions_watcher.py:1270` | `_enqueue_launcher_lookups` | consumer task | `launcher-history-resolver` | no | inherit |
| `providers/codex/sessions_watcher.py:791`, `:815`, `:836`, `:865` | `_after_agents_resumed`, `_after_agents_stopped`, `_after_new_lines_synced`, `_after_any_new_lines_synced` | watcher lane | relays to agents (`subagents-*-relay`, `goal-continuation-check`, `shell-events-relay`) | short | inherit |
| `providers/codex/sessions_watcher.py:198`, `:436`, `:635` | `_start_preparations`, `process_path`, `_wake_after_gate` | watcher lane | | no | inherit |
| `terminal.py:1166`, `:1234`, `:1239` | `terminal_application` | `ws` lane | PTY sender, receive loop, tmux pane monitor | no (cancelled in the `finally` after `asyncio.wait`) | inherit |
| `tts/native_consumer.py:111` | `NativeTtsConsumer.receive_json` | `ws` lane | frame writer | no | inherit |
| `share/consumer.py` | | `ws` lane | no task creation in the module | | |
| `asgi.py:555` | `WSConsumer._cleanup_connection` | `ws` lane | group discard | no | inherit |
| `views.py:1624` | `bulk_archive_sessions` | HTTP view (no lane) | `post_archive_work` | yes | out of scope (HTTP is not a lane root) |
| `inline_artifacts/share_exports.py:954` | `schedule_public_reconcile` | HTTP view (`share/inline_artifact_views.py:63`) | per-share reconcile | yes | out of scope (HTTP) |
| `inline_artifacts/share_exports.py:203`, `:703` | `prepare_inline_exports`, `_refresh_data_locked` | any | `asyncio.to_thread` wrappers | | lane-irrelevant |
| `inline_artifacts/share_exports.py:278` | `_settle_inline_exports` | any | shield-looped | no | inherit |
| `providers/db_writer.py:1436` | `spawn_isolated_db_write_task` | any (`copy_context`, lease reset) | sub-writer | awaited by the caller after release | inherit |
| `providers/db_writer.py:1494` | `_drive_inner_under_held_lock` | caller of `run_under_db_write_lock` | the admitted factory | awaited | inherit |

Not listed: tasks inside the process roots of B (title-auto workers `title_auto_task.py:78`, timeline decision
`timeline_decision_task.py:685/774/795/819-821`, content maintenance `:932/1076-1078/1476`, background compute
`providers/background_compute_task.py:149/567/715/735-737/983`, Codex compute `providers/codex/background_compute.py:383/875/1145/1175/1478/1479`,
`launcher_lookup.py:97/132/137`, `migration_gate.py:149-150`, `usage_task.py:122-123`, `shared_file_watch.py:110/115/189/190`,
`data_backups_watcher.py:69`, `artifacts_watcher.py:83`, `drop_requests_watcher.py:309`,
`providers/claude_code/plans_watcher.py:92`, `compute_executor.py:72/152`, `db_writer.py:767/824/858/1192/2177/2230/2260/2586`).
They inherit their root's lane and end with it.

Thread-to-loop callbacks that only set events or enqueue (no task): `mcp/events/methods.py:277`, `:309`,
`mcp/oauth/storage.py:230`, `mcp/events/delivery.py:52`, `providers/claude_code/title_publication.py:87`, `:105`,
`:716`, `:742`, `content_maintenance_task.py:1049`, `providers/compute_ipc.py:122`, `providers/writer_signals.py:38`,
`providers/statistics_queue.py:39`, `providers/compute_work.py:44`, `timeline_decision_task.py:588-589`,
`mcp/events/runtime.py:228`, `:745`, `http_streams.py:219`. Caveat: a callback scheduled from a lane thread runs in
a copy of that thread's context, which holds the lane contextvar; any task it creates inherits that lane.

---

## D. Prerequisites

### P2: `tts.json` read-modify-write (`tts/config.py`)

| Item | Line |
|---|---|
| `from twicc.atomic_json import atomic_write_json` | `tts/config.py:15` |
| `def read_tts_config()` (FileNotFoundError / JSONDecodeError -> `empty_tts_config()`) | `:209-215` |
| `def write_tts_config(config)` -> `atomic_write_json(get_tts_config_path(), normalized)` | `:218-222` (write `:221`) |
| `def keep_last_tests(config, current)` | `:253-260` |
| `def write_client_tts_config(config)` = `write_tts_config(keep_last_tests(normalize_tts_config(config), read_tts_config()))` | `:263-265` |
| `def record_last_test(config_id, update)`: read `:275`, merge `:276-284`, `return write_tts_config(config)` `:285` | `:268-285` |
| `stored_script_config` (read only) | `:225-231` |
| path | `paths.py:346` `get_tts_config_path()` |

Callers:

| Caller | Line | Function |
|---|---|---|
| WS write: `normalized = await sync_to_async(write_client_tts_config)(config)` | `asgi.py:2334` | `WSConsumer._handle_update_tts_config` (def `:2327`) |
| WS read on connect | `asgi.py:779` | `WSConsumer.connect` |
| speech stream end: `await _record_last_test(config_id, {...})` | `tts/service.py:519` | `_end_steps.on_end` |
| cost update | `tts/service.py:541` | `_end_steps.on_end.on_cost` |
| `config = await sync_to_async(record_last_test)(config_id, update)` | `tts/service.py:553` | `_record_last_test` (def `:551`) |
| other readers | `views.py:4108` (`asyncio.to_thread`), `telemetry/configuration.py:22`, `tts/native_timeline.py:91`, `tts/service.py:454` | |

`atomic_json` API:

| Item | Line | Signature |
|---|---|---|
| `atomic_write_json` | `atomic_json.py:46` | `atomic_write_json(path: Path, data: object) -> None` |
| `JsonFileTxn` | `:70-88` | `.data`, `.write(new_data: object \| None = None)`, `.written` |
| `file_lock` | `:91-109` (`@contextmanager` `:91`, def `:92`) | `file_lock(path: Path) -> Iterator[None]`; sidecar `<name>.lock`, `fcntl.flock(LOCK_EX)` `:105` |
| `locked_json_file` | `:112-128` (`@contextmanager` `:112`, def `:113`) | `locked_json_file(path: Path, *, default: dict) -> Iterator[JsonFileTxn]` |
| `_read_json_object` | `:131-144` | raises `CorruptConfigError` on invalid JSON or non-object |

Caveats for the fix:

- `file_lock` opens a new file descriptor per call and takes `flock`: a nested `file_lock` on the same path in the
  same process blocks (flock conflicts between open file descriptions). Inside the lock, write with `txn.write(...)`
  or `atomic_write_json`, never through a function that takes the lock again.
- `locked_json_file` raises `CorruptConfigError` on invalid JSON. `read_tts_config` returns the empty config instead.
  Wrapping both writers with `locked_json_file` changes behaviour on a corrupt file. `file_lock` + `read_tts_config`
  + `atomic_write_json` keeps today's tolerance.

### P3: `usage_task._extra_usage_prev_active`

| Item | Line |
|---|---|
| `_extra_usage_prev_active: dict[str, bool] = {}` | `usage_task.py:138` |
| `@sync_to_async` decorator | `:397` |
| `def _evaluate_extra_usage_start(provider, snapshot)` | `:398` |
| `prev = _extra_usage_prev_active.get(provider.value)` | `:415` |
| `_extra_usage_prev_active[provider.value] = active` | `:416` |
| caller `settings = await _evaluate_extra_usage_start(provider, snapshot)` | `:453` in `_maybe_notify_extra_usage_started` (def `:443`) |
| `await _maybe_notify_extra_usage_started(provider, snapshot)` | `:498` in `broadcast_usage_updated` |
| `import threading` | absent (imports `:13-26`) |

### P4: `projects.py` caches

| Item | Line | Function |
|---|---|---|
| `_project_directories: dict[str, str \| None] = {}` | `projects.py:78` | module |
| `_project_git_roots: dict[str, str \| None] = {}` | `:80` | module |
| `def load_project_directories()`: `.clear()` `:89`, `.update(...)` `:90-92` | `:83-92` | |
| `def load_project_git_roots()`: `.clear()` `:101`, `.update(...)` `:102-104` | `:95-104` | |
| reader `_project_directories.get(project_id)` | `:109` | `get_project_directory` |
| reader (key membership) `_project_directories[project_id]` | `:126` | `project_directories_cached` |
| **single-key fill** `_project_directories[project_id] = directory` | `:131` | `project_directories_cached` |
| reader / fill check `if project_id not in _project_directories` | `:175` | `ensure_project_directory` |
| **single-key fill** `_project_directories[project_id] = directory` | `:181` | `ensure_project_directory` |
| reader `_project_directories[project_id] == cwd` | `:184` | `ensure_project_directory` |
| **on_commit** `lambda: _project_directories.update({project_id: cwd})` | `:195` | `ensure_project_directory` |
| reader `_project_directories.get(project_id)` | `:223` | `ensure_project_git_root` |
| reader `_project_git_roots.get(project_id) == git_root` | `:236` | `ensure_project_git_root` |
| **on_commit** `lambda: _project_git_roots.update({project_id: git_root})` | `:244` | `ensure_project_git_root` |
| reader `_project_git_roots.get(project_id)` | `:145` | `get_project_git_root` |
| **on_commit** `lambda: _project_directories.update({project_id: directory})` | `:450` | `_create_or_get_project` |
| **on_commit** `lambda: _project_directories.update({project_id: directory})` | `:490` | `_adopt_directory_sync` |
| `import threading` | absent (imports `:14-30`) | |

Reload callers: `providers/sessions_watcher.py:1490-1491` (`sync_to_async`), `providers/background_compute_task.py:760-761`
(`query(...)`), `providers/codex/background_compute.py:1448-1449` (`sync_to_async`). No module imports the dicts
directly (only comments in `project_icons.py:20`, `:415`). A rebind needs `global` in the two `load_*` functions;
the `on_commit` lambdas and readers look the global up at call time, so they follow the rebind.

---

## E. Settings

`settings.py` (482 lines). Env flags are parsed inline as module constants; there is no helper function.

| Item | Line |
|---|---|
| `ensure_env_loaded()` (data-dir `.env` load, before the flags) | `settings.py:121` |
| `DEBUG = ... in ("1", "true", "yes")` | `:147` |
| `TWICC_STATISTICS_CONSUMER_AUTOSTART = True` (plain constant, comment `:205`) | `:206` |
| `CRON_AUTO_RESTART = os.environ.get("TWICC_NO_CRON_RESTART", "").strip().lower() not in ("1", "true", "yes")` | `:422` (comment `:419-421`) |
| `CODEX_PLUGIN_INSTALL_ENABLED` (`TWICC_NO_CODEX_PLUGIN`) | `:430` |
| `SESSION_DIRS_CLEANUP_ENABLED` (`TWICC_NO_SESSION_DIRS_CLEANUP`) | `:437` |
| `TMUX_CLEANUP_ENABLED` (`TWICC_NO_TMUX_CLEANUP`) | `:445` (comment `:439-444`) |
| `AUTO_ENABLE_PROVIDERS` (positive flag) | `:465` |
| `TIPS_DEFAULT_ENABLED` | `:472` |
| `CLAUDE_HYBRID_ENABLED` (`TWICC_CLAUDE_HYBRID_ENABLED`, positive flag; last line) | `:482` |
| `TWICC_NO_MCP` | not in `settings.py`: `mcp/__init__.py:23`, read at call time by `mcp_enabled()` (finding 5) |

Suggested line for the new flag: after `:445`, same shape:
`THREAD_LANES_ENABLED = os.environ.get("TWICC_NO_THREAD_LANES", "").strip().lower() not in ("1", "true", "yes")`.

`settings_test.py` (118 lines), structure:

| Block | Lines |
|---|---|
| docstring, imports | 1-15 |
| `_TEST_ROOT` (mkdtemp + atexit) | 17-20 |
| step 1 `paths._forbid_data_dirs(...)` | 33-36 |
| step 2 `paths._undo_env_load()` | 39 |
| step 3 `_TEST_SWITCHES` and removal of every other `TWICC_*` env var | 45-50 |
| step 4 `TEST_DATA_DIR`, `os.environ[paths.TWICC_DATA_DIR_ENV]` | 55-57 |
| `from twicc.settings import *` | 59 |
| provider homes isolation | 61-79 |
| `DATABASES` (`"NAME": ":memory:"`) | 82-87 |
| `SECRET_KEY` | 91 |
| `TWICC_PASSWORD_HASH = ""` | 96 |
| `TWICC_DEV_LOCAL_BYPASS = False` | 101 |
| `TWICC_STATISTICS_CONSUMER_AUTOSTART = False` (comment `:103-106`, same "shared-cache memory DB, table is locked" reason) | 107 |
| `LOGGING` | 110-115 |
| `CLAUDE_CODE_COMPUTE_VERSION = 99` | 118 |

Step 3 deletes `TWICC_NO_THREAD_LANES` from the environment before the star-import, so the base setting is `True`
in tests unless `settings_test.py` overrides it. Add `THREAD_LANES_ENABLED = False` next to `:107`.
In-memory check helper to reuse: `timeline_decision_task.py:57` `_in_memory_database()` ->
`connections['default'].is_in_memory_db()`.
