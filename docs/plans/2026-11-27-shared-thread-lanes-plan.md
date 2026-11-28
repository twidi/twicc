# Thread lanes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the sync work of WebSocket connections, `/mcp` requests, agents, the writer path and background tasks off asgiref's single shared thread, onto one thread lane per root, behind a switch.

**Architecture:** A new module `twicc/thread_lanes.py` sets asgiref's `SyncToAsync.thread_sensitive_context` contextvar to a `ThreadLane` (a `ThreadSensitiveContext` with its own measured single-thread executor) at each root. The 480 `sync_to_async` call sites do not change. Lanes have explicit owners that close them; an agent owns one lane for its life.

**Tech Stack:** Python 3.13, Django 6.1, Channels 4.3, asgiref 3.12.1, SQLite WAL, pytest, pytest-asyncio, `websockets` 17.

**Spec:** `docs/plans/2026-11-27-shared-thread-lanes-design.md` ("spec §x"). **Wiring inventory:** `docs/plans/2026-11-27-shared-thread-lanes-wiring.md` ("wiring A.x / B.x / C / D / E"; its paths are relative to `src/twicc/`; its line numbers are those of 2026-11-27 and move as tasks edit files: locate by function name).

## Global Constraints

- Every command runs in the checkout that executes this plan (a worktree if the owner asks for one). Prefix with `cd <checkout> && `. Never use the main checkout's paths for execution.
- Tests: `cd <checkout> && uv run pytest ...`. Never add `TWICC_DATA_DIR=` to a pytest command. Lint: `uvx ruff check .`.
- Scripted loops (mutants): `timeout -k 5 <s> <command>`, `ulimit -v`; no regex with `{0,N}` repetition on large inputs.
- The real database (`~/.twicc/db/data.sqlite`) is opened only through `file:...?mode=ro` URIs, by Task 5. Never write to it. Never start a server or a script on the main data dir: scripts run with `TWICC_DATA_DIR=<tmp dir>`.
- No restart, no `migrate` on any real data dir, no package installation (owner operations). No migration is added.
- `orjson`, never `json`. English for code, comments, docs. No new index on `SessionItem` / `SessionItemContent`.
- The local runtime diagnostic (`src/twicc/runtime_diagnostics.py`, `tests/test_runtime_diagnostics.py`, a `README.md` line, a `src/twicc/cli/run.py` hunk) is NOT part of this work: never stage it. When a task edits `cli/run.py`, stage only its own hunks (`git add -p` is interactive and not available: build the staged blob from `git show HEAD:<path>` plus the task's hunks, `git hash-object -w`, `git update-index --cacheinfo`).
- Commit per task: `git add` file by file, Conventional Commit, body, trailer `Co-Authored-By: Claude <exact model name> <noreply@anthropic.com>`. Commit only when the owner has authorized commits for the execution.
- Lanes are off in tests (`THREAD_LANES_ENABLED = False` in `settings_test.py`). Every lane test uses the `lane_db` fixture of Task 4 (WAL file DB, lanes on, leak check).
- Known flaky tests (pass alone, fail only under full-suite load; list kept in the session scratch `HANDOFF.md` of session `92e63f03-c1a1-4610-bf00-f67434fc01a2`, section "TO CHECK AFTER THE RETURN" item 5): `test_dev_manifest_watchers`, `test_tts_simple_text` stay_fast, `test_data_backups_watcher`, `test_claude_title_sync`, `test_timeline_triggers_writer::test_record_turn_trigger_skips_a_cause_without_source`.

## Phases and the owner

Spec §8 asks for a measure after each phase. The owner asked for no active testing on his side. So: Tasks 1-9 are the phases (1-4 prerequisites and module, 6 connections, 7a-7b agents, 8a orchestrator and writer path, 8b background roots); each phase is measured offline (Task 5 bench) and end to end (Task 10, worktree A/B). The owner restarts once at the end; `TWICC_NO_THREAD_LANES=1` in the data-dir `.env` is the rollback. Do not deploy between Task 6 and Task 7b: agents started from a connection would run on its lanes, then as orphans.

## Review Focus

1. The `lane_db` fixture (Task 4): only lane threads open the WAL file (the main and shared threads, and the shared settings dict, are never touched), every lane is closed and joined at teardown, no test depends on order. Test `test_lane_db_fixture_isolation`.
2. Lanes off must give exactly today's behaviour, including `_register_and_start` (`await agent.start(...)` in the caller's task): Task 4 `test_lanes_off_runs_on_the_shared_thread`, Task 7a `test_lanes_off_start_runs_in_the_callers_task`.
3. An agent lane must close exactly once on every agent end (death from its message loop, kill, failed start, failed adoption, Codex manager failure, agents built with `__new__`) and never deadlock; tasks the SDK creates itself are untracked and become orphans after a failed start: Task 7a tests.
4. A task that outlives its root keeps working after the root's lane closes and shows as an orphan: Task 4 `test_child_alive_after_close_keeps_working_and_counts_as_orphan`.
5. Tests that cannot fail or cannot pass (barriers, timing thresholds): every concurrency test uses barriers with a timeout and swallows `BrokenBarrierError` where the fix serializes the threads; no wall-clock threshold below 1 s; event-based assertions instead.

---

### Task 1: P2, lock the `tts.json` read-modify-writes

**Files:**
- Modify: `src/twicc/tts/config.py` (`write_client_tts_config`, `record_last_test`; wiring D/P2)
- Test: `tests/test_tts_config_concurrency.py` (new)

**Interfaces:**
- No signature change. Both functions hold `atomic_json.file_lock(get_tts_config_path())` from before their `read_tts_config()` until after their write, and write with `atomic_write_json(get_tts_config_path(), normalized)` (the body of `write_tts_config`, called inside the lock; `write_tts_config` itself takes no lock and stays as is). `read_tts_config` keeps its tolerance of a missing or corrupt file (do not use `locked_json_file`, which raises `CorruptConfigError`; wiring D caveat). Never nest `file_lock` on the same path (it blocks).

- [ ] **Step 1: Write the failing tests:**
  - `test_concurrent_client_write_and_last_test_lose_nothing`: a config with one entry; patch `read_tts_config` with a wrapper that reads, then waits on a shared `threading.Barrier(2, timeout=0.5)` and swallows `BrokenBarrierError`; thread A runs `write_client_tts_config(new_config)` (one changed field), thread B `record_last_test(id, {"at": "...", "generation_id": "g"})`; join both. Assert the file has both the changed field and the `last_test`. Before the fix both read first: one update is lost. After the fix B waits on the lock, the barrier breaks after 0.5 s, B reads A's write.
  - `test_corrupt_file_still_reads_as_empty_under_the_lock`: invalid JSON in the file; `write_client_tts_config(valid)` succeeds and writes `valid`.
- [ ] **Step 2:** `uv run pytest tests/test_tts_config_concurrency.py -v`. Expected: the first test FAILS.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the new file and `uv run pytest tests/ -k "tts and config"`. Expected: PASS.
- [ ] **Step 5:** Commit `fix(tts): serialize the tts.json read-modify-writes across threads`.

### Task 2: P3, the extra-usage rising edge

**Files:**
- Modify: `src/twicc/usage_task.py` (`_evaluate_extra_usage_start`; wiring D/P3)
- Test: `tests/test_usage_extra_usage_edge.py` (new)

**Interfaces:**
- `_extra_usage_lock = threading.Lock()` (add `import threading`). Only the `prev = ...get(...)` and the assignment run under it; the DB and settings reads stay outside.

- [ ] **Step 1:** `test_two_concurrent_evaluations_fire_the_alert_once`: patch `usage_task._find_extra_usage_ref` (returns a sentinel) and `_extra_usage_recently_active` (returns `True`) and `read_synced_settings` (returns `{}`); replace `_extra_usage_prev_active` with a `dict` subclass seeded `{p: False}` whose `get` reads the value, then waits on `threading.Barrier(2, timeout=0.5)` and swallows `BrokenBarrierError`; snapshot = `SimpleNamespace(extra_usage_is_enabled=True)`; call `usage_task._evaluate_extra_usage_start.func(provider, snapshot)` (the sync function under `@sync_to_async`) from two threads. Assert exactly one non-`None` result.
- [ ] **Step 2:** Run. Expected: FAIL (two results).
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run it and `uv run pytest tests/ -k usage`. Expected: PASS.
- [ ] **Step 5:** Commit `fix(usage): detect the extra-usage rising edge once across threads`.

### Task 3: P4, project caches without an empty window

**Files:**
- Modify: `src/twicc/projects.py` (`load_project_directories`, `load_project_git_roots`, the four `on_commit` lambdas, `ensure_project_directory`; wiring D/P4)
- Test: `tests/test_project_caches_concurrency.py` (new)

**Interfaces:**
- `_cache_lock = threading.Lock()`. New helpers `_project_directory_rows() -> list[tuple[str, str | None]]` and `_project_git_root_rows() -> list[tuple[str, str | None]]` hold the two inline queries.
- `load_project_directories()` / `load_project_git_roots()`: `global` rebind; hold `_cache_lock` from before the rows read until after the rebind; build a new dict from the rows.
- The four `on_commit` lambdas become `_set_cached_directory(project_id, directory)` / `_set_cached_git_root(project_id, git_root)`, which take `_cache_lock` and set one key on the current dict.
- Readers and the single-key fills (`project_directories_cached`, `ensure_project_directory`) stay lock-free. `ensure_project_directory` compares with the value it just read or filled (a local), not with a second lookup in the global (a rebind between them gives a `KeyError` today).

- [ ] **Step 1:** Tests (`transactional_db`):
  - `test_reader_never_sees_an_empty_map_during_reload`: projects in the DB; patch `_project_directory_rows` to sleep 1 ms then return the rows; a reader thread loops `get_project_directory(p)` while the main thread calls `load_project_directories()` 200 times; assert the reader never got `None` for a known project.
  - `test_on_commit_update_during_reload_is_kept`: patch `_project_directory_rows` to set `in_read` then wait on `release` (`threading.Event`s, 5 s timeouts); start the reload in thread R; wait `in_read`; start thread U running `_set_cached_directory("new", "/new")` (do not join it yet); `U.join(0.2)` (U blocks on the lock after the fix, runs before the rebind without it); set `release`; join R, then U. Assert `get_project_directory("new") == "/new"`.
- [ ] **Step 2:** Run. Expected: both FAIL (the second: `_set_cached_directory` missing, then lost update after a naive rebind).
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the new file and `uv run pytest tests/ -k project`. Expected: PASS.
- [ ] **Step 5:** Commit `fix(projects): reload the directory caches without an empty window`.

### Task 4: the switch, `twicc/thread_lanes.py`, the lane test fixture

**Files:**
- Modify: `src/twicc/settings.py` (after the `TMUX_CLEANUP_ENABLED` line, wiring E), `src/twicc/settings_test.py` (next to `TWICC_STATISTICS_CONSUMER_AUTOSTART = False`), `src/twicc/sync_diagnostics.py` (`log_slow` key)
- Create: `src/twicc/thread_lanes.py`, `tests/thread_lanes_helpers.py`
- Test: `tests/test_thread_lanes.py` (new)

**Interfaces (spec §4.1, §4.3, §4.5):**
- `settings.THREAD_LANES_ENABLED = os.environ.get("TWICC_NO_THREAD_LANES", "").strip().lower() not in ("1", "true", "yes")`; `settings_test.THREAD_LANES_ENABLED = False`.
- `log_slow`: the dedup key becomes `(operation, provider, session, context.get("lane"))`, so each lane logs its own slow calls.
- `lanes_enabled() -> bool`: the setting first (read at call time); then `False` when `connections["default"].is_in_memory_db()`. Overridable in tests through `thread_lanes._in_memory_database` (a module function).
- `class ThreadLaneStats`: `calls`, `queue_ms`, `run_ms`, `max_queue_ms`, `max_run_ms`.
- `class ThreadLaneExecutor(ThreadPoolExecutor)`: `__init__(self, name: str, stats: ThreadLaneStats)`, `max_workers=1`, `thread_name_prefix=f"twicc-lane-{name}"`, `initializer=_run_lane_thread_initializer`, a module function that calls the module global `_lane_thread_initializer` at call time (a no-op; the test hook; never bound as a default argument). `submit(fn, *args, **kwargs)` wraps `fn`: queue and run times into `stats`, `log_slow("lane_queue", ms, lane=name)`, `log_slow("lane_run", ms, lane=name)`, `close_if_broken()` in `finally`. Never references the lane.
- `class ThreadLane(ThreadSensitiveContext)`: `name`, `stats`, `closed: bool`, `opened_at: float`.
- `open_thread_lane(name: str) -> ThreadLane | None`: `None` when lanes are off; else create the lane, register a `ThreadLaneExecutor` in `SyncToAsync.context_to_thread_executor`, add it to the open set.
- `enter_thread_lane(lane: ThreadLane | None) -> None`: `SyncToAsync.thread_sensitive_context.set(lane)` (no reset); `None` does nothing.
- `spawn_in_thread_lane(lane, coroutine, *, name=None, fresh=False) -> asyncio.Task`: `ctx = contextvars.Context() if fresh else contextvars.copy_context()`; if `lane` is not `None`, `ctx.run(SyncToAsync.thread_sensitive_context.set, lane)`; `asyncio.create_task(coroutine, name=name, context=ctx)`. A closed lane: `logger.warning`, then `thread_lane_task(lane.name, coroutine, task_name=name, fresh=fresh)`.
- `async await_like_direct(task: asyncio.Task) -> T`: `await task`; on `CancelledError` of the caller: `task.cancel()`, wait for the task to end, re-raise.
- `async run_in_thread_lane(lane, coroutine) -> T`: `None` lane → `return await coroutine`; else `await_like_direct(spawn_in_thread_lane(lane, coroutine))`.
- `close_thread_lane(lane: ThreadLane | None) -> None`: loop thread only; idempotent (`closed` flag); pop the executor from `context_to_thread_executor` and the open set; a daemon join thread (kept in a module set until it ends) runs `executor.submit(connections.close_all)` (skipped when `stats.calls == 0`) and `executor.shutdown(wait=True)`. Never blocks the loop.
- `wait_closed_lanes(timeout: float) -> bool`: join the pending join threads (tests, shutdown diagnostics).
- `thread_lane_task(name: str | None, coroutine, *, task_name=None, fresh=False) -> asyncio.Task`: `name or coroutine.cr_code.co_qualname`; open the lane, spawn the coroutine unchanged (`task.get_coro()` is the caller's coroutine), close the lane from a done callback.
- `thread_lane_report() -> dict`: `{"lanes": [{"name", "age_s", "calls", "queue_ms", "run_ms", "max_queue_ms", "max_run_ms"}], "orphans": [names of closed ThreadLane keys still in context_to_thread_executor]}`. Loop thread only.
- `tests/thread_lanes_helpers.py`: fixture `lane_db(transactional_db, tmp_path, settings, monkeypatch)`:
  1. back up the in-memory test DB to `tmp_path / "lanes.sqlite3"` (`connection.ensure_connection()`, `connection.connection.backup(...)`), `PRAGMA journal_mode=WAL`;
  2. never touch the main thread's connection, the shared thread's connection or the shared settings dict: they stay on the in-memory DB;
  3. `monkeypatch.setattr(thread_lanes, "_lane_thread_initializer", init)` where `init` sets `connections["default"].settings_dict = {**connections["default"].settings_dict, "NAME": str(path)}` on the new lane thread (the per-thread pattern of `tests/test_pending_session_attributes_race.py`), so only lane threads open the file;
  4. `settings.THREAD_LANES_ENABLED = True`; `monkeypatch.setattr(thread_lanes, "_in_memory_database", lambda: False)`;
  5. yield the path. Rule for tests: data a lane must read is created before the backup, or written through a lane (`await run_in_thread_lane(open_thread_lane("setup"), ...)`, then close that lane); threads that are not lanes (`asyncio.to_thread` workers such as `handle_mcp`'s authentication, Django request threads, orphan executors) read the in-memory DB: data they read must exist before the backup, and they never see data written through a lane;
  6. teardown: every test cancels and awaits its own tasks; the fixture closes every open lane, resets module lanes (`uploads_lane` cache, manager monitors), calls `wait_closed_lanes(10)`, `gc.collect()`, then asserts `thread_lane_report() == {"lanes": [], "orphans": []}`.

- [ ] **Step 1: Write the failing tests** (`lane_db` unless stated):
  - `test_lane_db_fixture_isolation` (a lane call sees the file DB; after the test the main connection still reads the in-memory DB)
  - `test_call_runs_on_named_lane_thread`
  - `test_two_lanes_run_at_the_same_time` (`threading.Barrier(2, timeout=5)` from a sync call in each lane: both pass)
  - `test_enter_inside_inherited_lane_gets_own_thread_and_leaves_parent`
  - `test_task_created_in_lane_inherits_it`, `test_spawn_in_thread_lane_uses_given_lane`
  - `test_each_spawn_gets_its_own_context_copy` (task A sets a contextvar; task B spawned from the same caller does not see it)
  - `test_fresh_spawn_starts_from_an_empty_context`
  - `test_open_transaction_is_closed_after_the_call` (a call runs `connection.set_autocommit(False)` and returns; the next call on the lane sees a closed-then-reopened connection with autocommit on)
  - `test_close_closes_connection_after_queued_calls_and_stops_thread`
  - `test_close_never_blocks_the_loop` (a lane call blocks on an `Event`; `close_thread_lane` returns while the event is unset; set it; the thread ends within 5 s)
  - `test_close_is_idempotent`
  - `test_child_alive_after_close_keeps_working_and_counts_as_orphan` (then the child ends; `del` the lane and task references, `gc.collect()`: the orphan list is empty)
  - `test_spawn_on_closed_lane_warns_and_uses_a_new_lane_of_same_name` (`caplog`)
  - `test_run_in_thread_lane_returns_and_raises_like_direct_await`, `test_run_in_thread_lane_cancellation_matches_direct_await`
  - `test_thread_lane_task_closes_its_lane_when_the_coroutine_ends`, `test_thread_lane_task_default_name_is_the_qualname`, `test_thread_lane_task_keeps_the_coroutine`
  - `test_lanes_off_runs_on_the_shared_thread` (no fixture: setting off; then `settings.THREAD_LANES_ENABLED = True` on the in-memory DB): the sync call runs on the thread of `SyncToAsync.single_thread_executor`, `open_thread_lane` returns `None`
  - `test_log_slow_dedups_per_lane` (two lanes, same operation within a minute: two warnings)
  - `test_asgiref_contract` (`SyncToAsync.thread_sensitive_context` is a `ContextVar`; `context_to_thread_executor` is a `WeakKeyDictionary`; a context set in the contextvar with an executor registered for it is used instead of the shared thread)
  - `test_settings_switch_reads_env` (`subprocess.run([sys.executable, "-c", "import twicc.settings as s; print(s.THREAD_LANES_ENABLED)"], env=..., timeout=60)` with `TWICC_DATA_DIR=<tmp_path>`, once with `TWICC_NO_THREAD_LANES=1` (`False`), once without (`True`); never `uv run` inside a test)
- [ ] **Step 2:** `uv run pytest tests/test_thread_lanes.py -v`. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the file 3 times; `uvx ruff check src/twicc/thread_lanes.py tests/test_thread_lanes.py tests/thread_lanes_helpers.py`; `uv run pytest tests/ -k sync_diagnostics`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(lanes): add thread lanes, off unless enabled`.

### Task 5: the offline A/B bench

**Files:**
- Create: `scripts/bench_thread_lanes.py`

**Interfaces:**
- CLI: `TWICC_DATA_DIR=<tmp> uv run python scripts/bench_thread_lanes.py --db <SQLite file> --mode off|on --seconds 60 --json <out>`. The script refuses to run when `TWICC_DATA_DIR` is unset or is the real data dir. It configures Django with `twicc.settings`, then overrides only `DATABASES["default"]["NAME"] = f"file:{db}?mode=ro"` and `OPTIONS["uri"] = True` (the `init_command` PRAGMAs work on a read-only WAL connection), and `THREAD_LANES_ENABLED = (mode == "on")`. Logs go to `<tmp>/logs`. It never writes to `--db`.
- `--self-check`: with `TWICC_DATA_DIR=<tmp>`, build `<tmp>/selfcheck.sqlite3` with `call_command("migrate", verbosity=0)` (192 migrations: allow minutes), assert the DB path is under `<tmp>`, insert a few rows, run 5 s per mode, print the JSON.
- Roots (`thread_lane_task(name, ...)` in `on`, plain tasks in `off`), real code on real data:
  - blocker `usage`: per provider, `snapshot = await _get_latest_usage_snapshot(p)` then `await _build_usage_message_sync(p, True, "sync", snapshot)`; sleep 0.5 s; loop;
  - blocker `titles`: session ids from `Session.objects.order_by("-last_line").values_list("id", flat=True)[:20]` (once); loop `await sync_to_async(get_provider_helpers(p).get_title_messages)(sid)`; sleep 0.5 s;
  - blocker `content`: each loop queries 500 fresh `SessionItem` objects of those sessions (new objects every time: `load_current` caches on the objects) and runs `await sync_to_async(load_current)(items)`; sleep 0.5 s;
  - probe `ws`: every 20 ms `await sync_to_async(read_session_visibility_flags)(sid)`; record latencies;
  - probe `writer-path`: every 200 ms, under an `asyncio.Lock`, one `sync_to_async` read `Session.objects.filter(pk=sid).values_list("id").first()`; record the lock hold.
- Output JSON: per probe p50/p95/p99/max ms and count; per blocker count and mean/max ms; mode; DB file size. The 20 ms figure in Step 3 is a report, not a gate.

- [ ] **Step 1:** Write the script.
- [ ] **Step 2:** `--self-check` in both modes. Expected: JSON, exit 0.
- [ ] **Step 3:** On the real DB (read-only URI), 60 s per run, `off`, `on`, `off`, `on`, in the background. Report a table (probe p95/p99/max, lock hold p95/max, blocker counts) per run.
- [ ] **Step 4:** Commit `test(lanes): add an offline A/B bench for thread lanes` (the script only).

### Task 6: connection roots

**Files:**
- Modify: `src/twicc/asgi.py` (`"websocket"` branch of `application`; `_spawn_detached`), `src/twicc/mcp/endpoint.py` (`handle_mcp`), `src/twicc/origin_gate.py` (OAuth app call)
- Test: `tests/test_thread_lanes_roots.py` (new)

**Interfaces:**
- `asgi.websocket_lane_app(app)`: ASGI wrapper; per connection `lane = open_thread_lane("ws")`, `enter_thread_lane(lane)`, `try: await app(scope, receive, send)` / `finally: close_thread_lane(lane)`. `"websocket": websocket_lane_app(SessionMiddlewareStack(URLRouter(websocket_urlpatterns)))`.
- `handle_mcp`: the same shape around its whole body, lane `mcp`. `origin_gate.py`: the OAuth call wrapped the same way, lane `mcp-oauth`.
- `_spawn_detached(coro, *, label)`: `task = thread_lane_task(f"ws-detached:{label}", coro)`, keeping `_DETACHED_TASKS` and the error logging.

- [ ] **Step 1:** Tests (`lane_db`):
  - `test_ws_consumer_frames_run_on_the_ws_lane`: `WebsocketCommunicator(application, "/ws/?subscribe=active_processes", headers=[(b"host", b"testserver")])`, `scope["client"] = ("127.0.0.1", 1)` (precedent `tests/test_native_tts_transport.py:250-262`); patch the `validate_usage_dump_path` handler's sync helper to record `threading.current_thread().name`; send the frame; assert a `twicc-lane-ws` name.
  - `test_ws_heartbeat_and_cleanup_tasks_carry_the_ws_lane`: while connected, find the pending task named `websocket-transport-reader` (`asyncio.all_tasks()`) and assert `task.get_context().get(SyncToAsync.thread_sensitive_context).name == "ws"`; for the cleanup, patch the channel layer's `group_discard` to record `SyncToAsync.thread_sensitive_context.get()` from inside itself, disconnect, assert the recorded lane is the `ws` lane.
  - `test_native_tts_ping_not_delayed_by_the_shared_thread`: set a password and create the session cookie through a lane (`run_in_thread_lane(open_thread_lane("setup"), authenticated_cookie(...))`, `tests/test_native_tts_transport.py:17`), so the file DB has it and `authorize_scope` reads it through `sync_to_async` on the `ws` lane; open a native session; start a blocker on the SHARED thread (a plain task in `contextvars.Context()` running a sync call that waits on an `Event`, 10 s timeout); send `ping`; assert the `pong` arrives while the event is still unset; then set it.
  - `test_handle_mcp_runs_on_an_mcp_lane`, `test_oauth_app_runs_on_an_mcp_oauth_lane`, `test_spawn_detached_runs_on_its_own_lane_and_survives_the_connection`, `test_ws_lane_closes_when_the_connection_ends` (`thread_lane_report()["lanes"]` has no `ws` lane after disconnect).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the new file, then `uv run pytest tests/ -k "websocket or ws_ or mcp or share or terminal or native_tts"`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(lanes): give each connection and mcp request its own thread lane`.

### Task 7a: the agent lane, lifecycle

**Files:**
- Modify: `src/twicc/agent/base_agent.py`, `src/twicc/agent/base_manager.py`, `src/twicc/providers/claude_code/agent/manager.py` (adoption, monitors, cron restart), `src/twicc/providers/codex/agent/manager.py` (failure path)
- Test: `tests/test_thread_lanes_agents.py` (new; fakes built on the existing subclasses of `tests/agent_helpers.py` and `tests/test_agent_start_failure.py`)

**Interfaces (spec §4.2 Agent row):**
- `BaseAgent.__init__`: `self._thread_lane = open_thread_lane(f"agent:{self.provider.value}:{self.session_id[:8]}")`, `self._lane_tasks: set[asyncio.Task] = set()`, `self._lane_close_requested = False`.
- `BaseAgent._spawn(self, coroutine, *, name=None) -> asyncio.Task`: `spawn_in_thread_lane(getattr(self, "_thread_lane", None), coroutine, name=name)`; when `_lane_tasks` exists: add, done callback removes and calls `_maybe_close_lane()`.
- `BaseAgent._request_lane_close(self) -> None` and `_maybe_close_lane(self) -> None`: `getattr` defaults (agents built with `__new__` have none of the attributes); close when requested and `_lane_tasks` is empty.
- `_transition_to_dead`: `self._request_lane_close()` in its `finally`, after `self._dead_callback_done_event.set()`.
- `BaseAgentManager._register_and_start`: exactly
  `if getattr(agent, "_thread_lane", None) is None: await agent.start(...)`
  `else: await await_like_direct(agent._spawn(agent.start(...), name=f"agent-start-{agent.session_id}"))`;
  no close request there (the callers' cleanup still spawns agent tasks).
- Close requests after the cleanup: `_start_agent_with_admission` failure path, in a `finally` after the existing cleanup block; Codex `_create_agent` failure after `CodexAgent(...)` (the `except BaseException` after `_seed_context_baseline`); the hybrid boot adoption `except` (`claude_code/agent/manager.py`, `adopt_running_hybrid_sessions`): set `agent = None` at the top of each loop iteration and request the close only when `agent is not None` (an earlier step of the iteration can fail before the agent exists; the previous iteration's agent is live). All idempotent.
- Monitors: `_ensure_timeout_monitor_running` → `thread_lane_task("agent-timeout-monitor", ...)`; Claude `_start_extra_monitors` → `thread_lane_task("cron-expiry-monitor", ...)`; Claude cron restart (`_on_state_change`) → `thread_lane_task(f"cron-restart:{sid[:8]}", ...)`. Reset hooks for the `lane_db` teardown.

- [ ] **Step 1:** Tests (`lane_db` unless stated):
  - `test_lane_closes_after_message_loop_returns` (the fake loop calls `_transition_to_dead`)
  - `test_failed_start_closes_the_lane_after_the_cleanup`: (1) the lane is still open when the start task ends; (2) it is closed after `_start_agent_with_admission` raises and its cleanup tasks end; (3) a fake SDK reader created with `loop.create_task` inside `start` makes a `sync_to_async` call after the close and appears in `orphans`; the test ends it before teardown
  - `test_failed_adoption_step_before_the_agent_exists_leaves_the_previous_agent_lane_open`
  - `test_failed_start_cleanup_spawns_no_closed_lane_warning` (`caplog`: the cleanup's `self._spawn` calls run on the still-open lane)
  - `test_failed_adoption_closes_the_lane`, `test_codex_create_agent_failure_after_construction_closes_the_lane` (patch `_seed_context_baseline` to raise)
  - `test_close_is_requested_once_and_idempotent`
  - `test_agent_built_with_new_spawns_a_plain_task_and_dies_cleanly` (no fixture)
  - `test_lanes_off_start_runs_in_the_callers_task` (no fixture: a contextvar set inside `start` is visible to the caller after `_register_and_start`; `asyncio.current_task()` inside `start` is the caller's task)
  - `test_timeout_monitor_and_cron_restart_get_their_own_lanes`
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the new file, then `uv run pytest tests/ -k "agent or manager or start_failure or adopt or cron or ephemeral"`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(lanes): give each agent its own thread lane`.

### Task 7b: the agent lane, provider task sites

**Files:**
- Modify: the sites of wiring A.1-A.8 in `src/twicc/agent/base_agent.py`, `src/twicc/agent/base_manager.py`, `src/twicc/providers/claude_code/agent/agent.py`, `src/twicc/providers/claude_code/agent/hybrid/agent.py`, `src/twicc/providers/claude_code/agent/manager.py`, `src/twicc/providers/codex/agent/agent.py`, `src/twicc/providers/codex/agent/manager.py`
- Test: `tests/test_thread_lanes_agents.py` (extend)

**Interfaces:**
- Every site classified (a) in wiring A becomes `self._spawn(...)` / `agent._spawn(...)`, keeping its task name and its storage (`_completion_tasks`, `_hybrid_signal_tasks`, `_cron_restart_tasks`, ...). `_schedule_background_work_refresh` keeps its `get_running_loop()` guard. (b) sites unchanged.
- Codex approval bridge (wiring A.7, `_sync_approval_handler_impl`): the coroutine given to `run_coroutine_threadsafe` becomes `run_in_thread_lane(self._thread_lane, self._async_approval_handler(method, params))`. Fix its docstring: the SDK calls it from its reader thread.

- [ ] **Step 1:** Tests (`lane_db`):
  - `test_turn_task_started_from_a_ws_lane_runs_on_the_agent_lane_and_survives_the_ws`
  - `test_sdk_reader_created_in_connect_runs_on_the_agent_lane` (a fake SDK client creates a reader task in `connect()`; its callback records the lane)
  - `test_codex_approval_from_a_plain_thread_runs_on_the_agent_lane`
  - `test_every_agent_task_goes_through_spawn` (AST scan of the seven files: every `create_task`, `ensure_future`, `loop.create_task` and `run_coroutine_threadsafe` call is inside `_spawn`, is a `thread_lane_task` / `run_in_thread_lane` call, or is in an explicit allowlist of (function name, call) pairs for the (b) sites of wiring A)
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the file, then `uv run pytest tests/ -k "agent or codex or claude or hybrid or completion or approval or goal"`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(lanes): run every agent task on its agent's lane`.

### Task 8a: orchestrator tasks and the writer path (spec §8 phase 3)

**Files:**
- Modify: `src/twicc/orchestrator.py` (`_create_task`, `start_all` predownload, `schedule_finish_start` and its kick, `schedule_finish_shutdown`), `src/twicc/providers/db_writer.py` (writer task, statistics consumer start), `src/twicc/providers/statistics_runtime.py` (`StatisticsConsumer.start`), `src/twicc/providers/sessions_watcher.py` (`_ensure_consumer`), `src/twicc/mcp/events/runtime.py` (writer re-creation `_ensure_writer`, delivery `_start_delivery`)
- Test: `tests/test_thread_lanes_process_roots.py` (new)

**Interfaces:**
- `BaseOrchestrator._create_task`: `return ctx.run(thread_lane_task, None, coro, task_name=name)` (the tag is set in `ctx` first; the qualname names the lane).
- Hot toggles and kick: `ctx.run(thread_lane_task, f"provider-start:{p}", ...)`, `provider-kick:{p}`, `provider-stop:{p}` inside the existing `_provider_context()` contexts. Predownload: `thread_lane_task("codex-runtime-predownload", ...)`.
- `db-writer`, `statistics`, `session-change-consumer:<provider>`, `mcp-events-writer`, `mcp-events-delivery`: `thread_lane_task(<name>, ...)`.

- [ ] **Step 1:** One table-driven test `test_root_runs_on_its_named_lane[...]`: for each root, call its entry point from inside a foreign lane (`spawn_in_thread_lane(open_thread_lane("foreign"), ...)`), with its body patched to record `threading.current_thread().name` through `sync_to_async`; assert the expected `twicc-lane-<name>` prefix. Plus `test_orchestrator_task_keeps_the_provider_tag`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the file, then `uv run pytest tests/ -k "orchestrator or writer or statistics or watcher or mcp_events"`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(lanes): run orchestrator tasks and the writer path on their own thread lanes`.

### Task 8b: background roots (spec §8 phase 4)

**Files:**
- Modify: `src/twicc/cli/run.py` (startup tasks of wiring B.1; own hunks only), `src/twicc/search_indexing_task.py` (`kick_off_search_indexing`, `request_session_reindex`), `src/twicc/summaries/service.py` (`acquire_summary`), `src/twicc/providers/claude_code/title_publication.py`, `src/twicc/core/services/question_live_set.py`, `src/twicc/core/services/trust.py` (`_schedule_projection`), `src/twicc/inline_artifacts/share_exports.py` (`InlineExportCoordinator.start` worker), `src/twicc/shared_file_watch.py`, `src/twicc/tts/native_sessions.py`, `src/twicc/tts/native_timeline.py`, `src/twicc/uploads/locks.py` (`run_guarded`)
- Test: `tests/test_thread_lanes_process_roots.py` (extend)

**Interfaces:**
- `cli/run.py`: each `asyncio.create_task(x(...))` of wiring B.1 becomes `thread_lane_task("<name from wiring B.1>", x(...))`, except `check_shared_thread_connection`.
- `search-indexing`, `search-reindex`, `message-summary`, `trust-projection`, `inline-export-coordinator`, `shared-file-watch`: `thread_lane_task(<name>, ...)`. Title publication workers (`claude-title-publication:<id8>`) and the question live set removal (`question-live-set`): `thread_lane_task(..., fresh=True)`.
- Native TTS: `NativeSession.__init__` opens `self._thread_lane = open_thread_lane("tts-native")` before it builds its `TimelineListener`; `_prepare`, `TimelineListener._spawn` and `_subscribe` tasks use `spawn_in_thread_lane(self._thread_lane, ...)` (the listener receives the lane from its session); the registry-wide expiry task inside the `call_later` lambda uses `thread_lane_task("tts-native-expire", ...)`; `NativeSession.close` closes the lane at its end.
- Uploads: `uploads_lane()` opens the process lane on first use and caches only a non-`None` lane; `run_guarded` uses `spawn_in_thread_lane(uploads_lane(), coro, fresh=True)`.

- [ ] **Step 1:** Extend the table-driven test with these roots; add `test_run_server_creates_no_plain_task_but_the_connection_check` (AST check of `_run_server`), `test_title_publication_and_question_live_set_start_from_an_empty_context`, `test_native_tts_session_tasks_share_the_session_lane_and_close_with_it`, `test_run_guarded_runs_on_the_uploads_lane_with_an_empty_context`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the file, then `uv run pytest tests/ -k "run or search or summary or trust or share or tts or upload or watch or question or title"`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(lanes): run each background root on its own thread lane`.

### Task 9: suite, mutants, bench

- [ ] **Step 1:** Full suite, lanes off, alone: `uv run pytest`. Expected: PASS except the known flaky tests (Global Constraints); name any failure.
- [ ] **Step 2:** The lane test files (Tasks 4, 6, 7a, 7b, 8a, 8b) 5 times. Expected: PASS each time.
- [ ] **Step 3: Mutants** in a copy (`cp -r src tests pyproject.toml <scratch>/tree`, `PYTHONPATH=<copy>/src`, `uv run --project <checkout> pytest <files>` from the copy; never mutate the checkout), on the test files of Tasks 1-8b. Each must be killed, each proven applied (anchor count 1): `close_if_broken` removed; `enter_thread_lane` not setting the contextvar; `spawn_in_thread_lane` sharing one `Context`; `fresh` ignored; `close_thread_lane` blocking on the loop; `_maybe_close_lane` ignoring `_lane_tasks`; `_register_and_start` awaiting `agent.start` directly with lanes on; the lanes-off branch of `_register_and_start` spawning a task; the websocket wrapper removed; `handle_mcp` without its lane; `_create_task` without `thread_lane_task`; the approval bridge without `run_in_thread_lane`; `log_slow` key without the lane; the P2, P3 and P4 locks removed.
- [ ] **Step 4:** Bench A/B (Task 5), real DB read-only, `off`/`on` twice. Report the table.

### Task 10: end-to-end A/B in a worktree backend

**Files:**
- Create: `scripts/probe_ws_latency.py`

**Interfaces:**
- `uv run python scripts/probe_ws_latency.py --url ws://127.0.0.1:<port> --seconds 600 --json <out>` (library `websockets`): 3 `/ws/` connections and one `/ws/tts/` connection. Native socket: the probe sends no session cookie, so `authorize_scope` reads no Django session (it reads one only when a cookie exists): the native `ping` then measures the loop and the consumer only (state this limit in the report). Each `/ws/` connection sends the heartbeat `{"type": "ping"}` every 1 s and `validate_usage_dump_path` every 2 s; the native socket sends `open` then `ping` every 1 s with an increasing `seq`. Measures: round trips, connect → first `active_processes` frame; p50/p95/p99/max.

- [ ] **Step 1:** Write the probe; smoke it against the worktree backend.
- [ ] **Step 2:** Owner authorization for a worktree is required. First start of the worktree backend: `devctl.py start` copies the DB (~30 GB). Stop it at once (`devctl.py stop all`, `kill-tmux`) and back up the worktree `db/` and search index directories to a scratch copy (so both runs start from the same state).
- [ ] **Step 3:** Run A (lanes on): restore the backup, start, run the probe 10 min during the startup load, collect the worktree `backend.log` lane slow logs and `loop_lag` (local diagnostic, if present in the worktree's runtime log), stop, `kill-tmux`.
- [ ] **Step 4:** Run B (lanes off): restore the backup, `TWICC_NO_THREAD_LANES=1` in the worktree `.env`, same as A.
- [ ] **Step 5:** Report the A/B table: probe percentiles, connect time, lane slow logs, `database is locked` count in both logs, writer-lock and shared-thread figures from the local diagnostic when present (its update to read `thread_lane_report()` is local work, never staged).
- [ ] **Step 6:** Commit `test(lanes): add an end-to-end websocket latency probe` (the script only).

### Final: whole-branch review

- [ ] Fresh reviewer, whole diff against the base, with the spec and this plan: every root, lane closes, no staged diagnostic file, commit hygiene. Fix, re-review until PASS.
- [ ] Report to the owner: bench and end-to-end tables, mutants, suite, one restart needed (no migration), rollback `TWICC_NO_THREAD_LANES=1`.
