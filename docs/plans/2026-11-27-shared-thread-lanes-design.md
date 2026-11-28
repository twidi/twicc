# Thread lanes: move work off asgiref's shared thread

Status: implemented on branch feature/thread-lanes (not merged).

"Thread lane" is the term of this document. It is not a send lane (`agent/send_lanes.py`).

## 1. Problem

Outside an HTTP request, every `sync_to_async(f)` with the default `thread_sensitive=True` runs `f` on one
process-wide thread, asgiref's `SyncToAsync.single_thread_executor` (the "shared thread"). Async Django ORM
calls (`aget`, `afirst`, `aupdate`, `asave`, ...) go through the same path. Channels 4.3 opens no
`ThreadSensitiveContext`; Django's `ASGIHandler` opens one per HTTP request
(`django/core/handlers/asgi.py:172`), so HTTP views already run on a per-request thread.

So WebSocket handlers, the raw-ASGI `/mcp` endpoint, the watchers, the compute coordinators, the agents and
about 30 background tasks share one thread. One slow call delays all the others.

Live measure, 2026-11-27 16:09-18:24 (135 min, local runtime diagnostic):

| Measure | Value |
|---|---|
| Shared thread busy | 629 ms/min mean, p90 1,662, max 3,830 |
| Queue wait of the callers | 310 ms/min mean, p90 833, max 9,169 |
| Longest single wait | 2,644 ms |

Long calls (blockers), from slow events since 2026-11-26 18:33:

- title automation `get_title_messages`: 1.25 s per call, up to 2.3 s;
- usage `_build_usage_message_sync`: up to 1.7 s;
- share exports reconcile, commit, lease: about 1 s each;
- content `readers.load_current`: up to 2 s;
- search indexing `remove_obsolete_session_documents`: up to 1 s.

Callers that wait behind them:

- WebSocket frame handlers (`record_report` for `telemetry_activity`: 2.5 s of wait in total), the `/ws/` connect
  reads (presets 472 ms, snippets 371 ms), tool approvals, share and terminal connects;
- the Android TTS socket: every command, `ping` included, first awaits `authorize_scope`
  (`tts/native_consumer.py:74`), a Django session read on the shared thread; without a pong for 75 s
  (`HEARTBEAT_TTL`) the native session closes;
- work that already holds the DB writer lock: `mutate` waited 2 × 2.3 s, `aupdate` 410 ms,
  `resolve_flat_parent_id` 383 ms. Every write of the process waits meanwhile.

Inventory: `sync_to_async` appears at 480 call sites; 351 can land on the shared thread (129 run inside HTTP
requests).

## 2. Goals and non-goals

Goals:

- A WebSocket client, an `/mcp` request, an agent and the writer path never wait for unrelated work.
- A blocker delays only its own root.
- No change at the 480 call sites.
- One switch puts everything back on the shared thread.

Non-goals:

- Less CPU. The work stays the same; the gain is latency and writer-lock hold time.
- Faster individual calls (separate items, section 10).
- `thread_sensitive=False` at call sites. It sends work to the default executor, which `openai_codex` already
  holds for up to ~29 s per call.

## 3. Mechanism (asgiref 3.12.1)

`SyncToAsync.__call__` (`asgiref/sync.py:457-489`) picks the executor of a thread-sensitive call in this
order:

1. `AsyncToSync.executors.current`: the sync thread that called `async_to_sync`, if any;
2. the `ThreadSensitiveContext` stored in the contextvar `SyncToAsync.thread_sensitive_context`: one executor
   per context object, kept in `SyncToAsync.context_to_thread_executor` (a `WeakKeyDictionary`), created on
   first use;
3. `AsyncToSync.loop_thread_executors[loop]`, when the loop itself was started by `async_to_sync` (not the
   case in TwiCC);
4. else the shared thread.

Facts that shape the design:

- `async with ThreadSensitiveContext()` is re-entrant (`:133-139`): when the contextvar is already set
  (inherited), it does nothing. An inner root cannot get its own thread that way. Setting the contextvar
  directly works: verified by experiment (a child root gets its own thread; its parent keeps its own).
- A task created with `asyncio.create_task` copies the creator's context, so it uses the creator's thread.
  A coroutine scheduled with `run_coroutine_threadsafe` from an `asyncio.to_thread` worker also inherits it;
  from a plain thread or `run_in_executor` it falls back to the shared thread.
- `ThreadSensitiveContext.__aexit__` (`:140-163`) pops the executor and joins it in a dedicated thread. A task
  that outlives the context and calls `sync_to_async` again gets a new, unmanaged executor
  (`:472-478`). Django's per-request contexts already behave this way, for tasks spawned from HTTP views.
- Rule 1 wins over rule 2: code inside a coroutine run by `async_to_sync` from a lane thread goes back to that
  thread, whatever lane it sets. One `async_to_sync` exists in `src` (`codex/question_snapshots.py:20`).
- Django keeps one DB connection per thread (`ConnectionHandler.thread_critical = True`,
  `django/db/utils.py:148`). A new thread opens its own SQLite connection with the `init_command` PRAGMAs and
  `cache_size=2000` pages (`settings.py:323-330`; 8 MB at most, page size 4 KB).

## 4. Design

A thread lane is one worker thread with its own DB connection. The code of its tasks runs its sync parts on the
lane's thread, in order, as today on the shared thread. Different lanes run at the same time.

### 4.1 `twicc/thread_lanes.py`

- `class ThreadLane(ThreadSensitiveContext)`, with a `name` (not unique: `ws`, `agent:claude_code:<id8>`,
  `mcp`, `title-auto`, ...). Its counters (calls, queue and run totals and maxima) live in a separate
  `ThreadLaneStats` object.
- `ThreadLaneExecutor(ThreadPoolExecutor)`, `max_workers=1`, thread name `twicc-lane-<name>`. It references its
  `ThreadLaneStats`, never its `ThreadLane`. Around each call:
  - `log_slow('lane_queue', ...)` and `log_slow('lane_run', ...)` (`twicc/sync_diagnostics.py`), with the lane
    name and the provider tag (`current_provider`) of the submitting task, read at submit time: these logs run on
    the lane thread outside the call's own context;
  - `close_if_broken()` after the call (`twicc/db_connections.py`): a connection left inside a transaction is
    closed, as in `compute_executor.run_compute_sync`. No code keeps a transaction open across two
    `sync_to_async` calls (inventory, H3).
- `open_thread_lane(name) -> ThreadLane | None`: create a lane and register its executor in
  `SyncToAsync.context_to_thread_executor`.
- `enter_thread_lane(lane)`: set the contextvar to `lane` in the current task's context. The task and every task
  it creates afterwards use the lane. Only in a task that is the root's own body and ends with the root (a
  connection, a request): the context is not reset.
- `spawn_in_thread_lane(lane, coroutine, *, name=None, fresh=False) -> asyncio.Task`: run `coroutine` as a task
  in a fresh `contextvars.copy_context()` (or, with `fresh=True`, an empty `contextvars.Context()`, for the sites
  that already start from an empty context on purpose) where the contextvar is set to `lane`. One fresh copy per task: a shared
  `Context` would leak other contextvars (writer lease, request origin) between tasks. Same shape as
  `BaseOrchestrator._create_task` (`orchestrator.py:130-154`).
- `run_in_thread_lane(lane, coroutine)`: `await` that task, with the semantics of a direct `await`: a
  cancellation of the caller cancels the task and waits for it; its result or exception is the caller's.
- `close_thread_lane(lane)` (section 4.3). Idempotent. On the loop thread only: asgiref writes
  `context_to_thread_executor` on the loop.
- `spawn_in_thread_lane` on a closed lane logs a warning and runs the task in a new lane of the same name, closed
  when the task ends: a new root, not an orphan.
- `thread_lane_task(name, coroutine, *, task_name=None, fresh=False)`: open a lane, spawn `coroutine` in it,
  close the lane when the coroutine ends. `name=None` takes the coroutine's `__qualname__`
  (`coroutine.cr_code.co_qualname`).
- `thread_lane_report()`: `{"lanes": [...], "orphans": [...]}`: the open lanes with name, age, calls, queue and run
  totals and maxima, and the names of the orphans (section 4.3). For tests, leak checks and the local
  diagnostic; read on the loop thread (another thread takes a snapshot through the loop: the weak containers
  change while the loop runs).
- When lanes are off (section 4.5), `open_thread_lane` returns `None`; `enter_thread_lane(None)` and
  `close_thread_lane(None)` do nothing; `spawn_in_thread_lane(None, ...)` creates a plain task in a copy of the
  current context: everything stays where it runs today.
- An agent's `_spawn` works on an agent built without `BaseAgent.__init__` (tests use `__new__`): no lane
  attribute means a plain task.

### 4.2 Roots

| Root | Lane | Point |
|---|---|---|
| WebSocket connection: `WSConsumer`, `ShareConsumer`, `NativeTtsConsumer`, `terminal_application` | `ws`, one per connection | open and enter at the top of the `"websocket"` branch of `application` (`asgi.py`), before `SessionMiddlewareStack`; close in its `finally`. The consumer, `HeartbeatTransport` and its tasks (`websocket_transport.py:87-90`) and the connection cleanup run inside it. |
| Detached WebSocket operations (`asgi.py:_spawn_detached`: sends, kills; up to ~30 s) | `ws-detached`, one per operation | `_spawn_detached` uses `thread_lane_task`. They must outlive the connection (comment at `asgi.py:466-480`) and must not stall its handlers. |
| `/mcp` request, loopback and external | `mcp`, one per request | open, enter and close in `handle_mcp` (`mcp/endpoint.py:68`): one point for `http_router` (`asgi.py:2776`) and `origin_gate.py:156` |
| External-MCP OAuth app | `mcp-oauth`, one per request | around `oauth_application` (`origin_gate.py:158`) |
| Agent | `agent:<provider>:<id8>`, one per agent object | Opened in `BaseAgent.__init__` (`self._thread_lane`; no thread exists before the first call). Closed once, without any await: `self._spawn` keeps each agent task in `self._lane_tasks`, with a done callback that removes it and calls `_maybe_close_lane()`. The existing `finally` of `BaseAgent._transition_to_dead` (`base_agent.py:1124`), after `_dead_callback_done_event.set()`, sets `self._lane_close_requested` and calls `_maybe_close_lane()`; the start-failure path of `_start_agent_with_admission` the Codex manager's failure path after the agent object exists (`codex/agent/manager.py:1386`) and the hybrid boot adoption `except` (`adopt_running_hybrid_sessions`, only when the iteration's agent exists) set the same request. Tasks the provider SDK creates itself (`loop.create_task`, never `self._spawn`) are not in `_lane_tasks`: after a failed start the lane closes once the failure cleanup and its tasks end, and an SDK reader still alive becomes an orphan (from its next `sync_to_async` call) until the kill path ends it. `_maybe_close_lane()` closes the lane when the request is set and `_lane_tasks` is empty: the last agent task to finish closes it from its done callback, on the loop. Agent tasks still running at death are cancelled by the provider's kill path, as today; one that never ends keeps the lane open (a leak, visible in `thread_lane_report()`, not a deadlock). Work that starts after a death is a new root: the Claude cron restart (`claude_code/agent/manager.py:1482`) uses `thread_lane_task`. After the close, each later `self._spawn` gets its own new lane (rare: such tasks then run in parallel, not in order). (1) `_register_and_start` runs `agent.start(...)` as an agent task (`self._spawn`, awaited with direct-await semantics; a plain `await` when lanes are off), tracked in `_lane_tasks` (a death recorded inside `start` closes the lane only when `start` returns) (`base_manager.py:816`; adoption at `claude_code/agent/manager.py:1011` goes through it): the tasks the provider SDK creates while it connects (Claude SDK reader, control-request handlers that run tool approvals and hooks, stderr reader, MCP bridge, transcript mirror) inherit the agent lane. (2) Every task the agent or its manager creates for that agent (message loop, turn tasks, completion tasks and timers, background-work refresh, shell notice, deferred settings, Codex title tasks, hybrid paste, poll, liveness, GUI expiry and janitor tasks, Codex ephemeral subagent, subagents-stopped retry, compaction timeout, goal continuation, auto-deny) goes through `self._spawn(coroutine, name=...)` = `spawn_in_thread_lane(self._thread_lane, ...)`, also when created from a `call_later` callback (`base_agent.py:868`, `claude_code/agent/agent.py:2408`). The plan lists each `create_task` / `ensure_future` / `call_later` of `agent/` and `providers/*/agent/`; races awaited inside one call (`base_agent.py:1894-1895`, `codex/agent/agent.py:3047`) stay on the caller's lane. (3) Calls a caller awaits directly (a send, an approval answer) run on the caller's lane. (4) With lanes on, contextvars set inside `start` no longer reach the caller of `_register_and_start`; it reads only agent attributes afterwards (`start_failure`, `handoff_attempted`). |
| Process-wide monitors started lazily by a caller: the manager timeout monitor (`base_manager.py:2186-2195`), the Claude cron expiry monitor (`claude_code/agent/manager.py:1184`) | one each | `thread_lane_task` at their start, so they never run on the lane of the first caller |
| Native TTS sessions: session tasks and timers (`tts/native_sessions.py:123`, `:171`) and the refresh loop | `tts-native`, one per native session | opened with the native session, closed when it ends; its tasks through `spawn_in_thread_lane`. They survive reconnects. |
| Startup tasks in `cli/run.py` (title auto, logical turn cleanup, data backups, timeline decision, search orchestrator, price sync, quota wakeup, content maintenance, peer purge, tmux cleanup, upload cleanup, composer attachments cleanup, last-used flush, share view flush, denial flush, telemetry, version check, trust backfill, icon discovery, tips and help watchers, heartbeat, drop watcher, MCP task, artifacts watcher, hybrid hooks watcher) | one each | `asyncio.create_task(...)` becomes `thread_lane_task(name, ...)` |
| Provider orchestrator tasks (sessions watchers, compute coordinators, ...) | `<provider>:<coroutine qualified name>`, one per task | `BaseOrchestrator._create_task` calls `thread_lane_task` inside `ctx.run(...)` of its provider-tagged context: the task's `copy_context()` then copies the tag |
| Share exports coordinator (`inline_exports.start()`), trust projection tasks (`core/services/trust.py:48`) | one each | `thread_lane_task` at their start. The usage and statuspage tasks start through `BaseOrchestrator._create_task` (row above). |
| DB writer task (`providers/db_writer.py:742`) | `db-writer` | `thread_lane_task`. The statistics consumer it starts (`:2552`) gets its own lane (`statistics`). |
| Provider hot toggles: `OrchestratorRegistry.schedule_finish_start` (`orchestrator.py:426`), its search kick (`:448`), `schedule_finish_shutdown` (`:515`) | `provider-start:<p>`, `provider-kick:<p>`, `provider-stop:<p>` | `thread_lane_task` called inside `ctx.run(...)` of `_provider_context()` (keeps the provider log tag): started from a WebSocket or `/mcp` caller, they outlive it |
| Session-change consumer (`BaseSessionsWatcher._ensure_consumer`, restarted from the Claude title worker and from the DB writer) | `session-change-consumer:<provider>`, one per watcher lifecycle | The consumer ends when its queue is idle and restarts at the next change: every pass of a lifecycle uses the watcher's `_consumer_lane`. `prepare_start` opens it; a never-started watcher (`process_path`) or a pass after a drain opens it at its first `_ensure_consumer`. Each pass runs through `spawn_in_thread_lane`. `_drain_changes` closes it, or, when a pass started during the drain still runs, the end of that pass closes it. A closed lane is dropped (`_consumer_lane = None`): the next pass opens a fresh lane, closed by the next drain. |
| Search indexing sweep (`search_indexing_task.py` `kick_off_search_indexing`), summary runs (`summaries/service.py`) | `search-indexing` per call, one per summary run | `thread_lane_task`: shared, lock-serialized work that outlives its callers |
| Search reindex runner (`search_indexing_task.request_session_reindex`) | `search-reindex`, one persistent module lane (`_reindex_lane`) | Opened on first use (`_reindex_runner_lane`); every runner runs on it through `spawn_in_thread_lane`. `stop_search_index_task` closes it, or the end of the runner that still runs closes it; the module drops it first, so a later runner opens a fresh lane. The test reset closes it too. |
| MCP events delivery (`mcp/events/runtime.py` `EventsRuntime`) | `mcp-events-delivery`, one per runtime | `start` opens it; each delivery runs on it through `spawn_in_thread_lane`. `close` closes it after it cancels and awaits the deliveries: no delivery starts after the stop request. The writer's re-creation (`_ensure_writer`, also from a request) uses `thread_lane_task("mcp-events-writer", ...)`: it outlives that request's lane. |
| Claude title publication workers (`claude_code/title_publication.py:128`), question live set task (`core/services/question_live_set.py:378`) | one each | `thread_lane_task(..., fresh=True)`: they start from an empty context on purpose |
| Codex approval bridge: `run_coroutine_threadsafe` from the SDK reader thread (`codex/agent/agent.py:3956`) | the agent's lane | that plain thread has an empty context (it would fall back to the shared thread): the scheduled coroutine wraps the handler in `run_in_thread_lane(self._thread_lane, ...)` |
| Uploads (`uploads/locks.py:run_guarded`) | `uploads`, one process-wide lane, never closed | `run_guarded` already runs its task in a fresh `contextvars.Context()` on purpose (docstring at the top of `uploads/locks.py`): it uses `spawn_in_thread_lane(uploads_lane(), ..., fresh=True)` instead, still detached from the request. The sync parts of all uploads run in order on it, as today on the shared thread. |

Stays on the shared thread: `check_shared_thread_connection` (it checks the shared thread's own connection),
startup code before the server, and any task started outside a lane.

### 4.3 Lane lifetime

Each lane has one owner that closes it: the root's coroutine (`finally`), `thread_lane_task`, the agent's
end, the native TTS session's end.

Persistent lanes serve many tasks in turn. Each one opens on first use (the setting and the in-memory-DB check
are read at call time, not at import):

| Lane | Holder | Closed by |
|---|---|---|
| `uploads` | `uploads_lane()` (`uploads/locks.py`) | never in production; the test reset |
| `session-change-consumer:<provider>` | the watcher's `_consumer_lane`, one per lifecycle | `_drain_changes`, or the end of a pass still running then; the lane is then dropped |
| `search-reindex` | `search_indexing_task._reindex_lane` | `stop_search_index_task`, or the end of the runner still running then; the module drops it at the stop. The test reset |
| `mcp-events-delivery` | `EventsRuntime.delivery_lane`, one per runtime | `EventsRuntime.close`, after the deliveries are cancelled |

`close_thread_lane(lane)`:

1. pops the lane's executor from `SyncToAsync.context_to_thread_executor` (on the loop, no lock taken);
2. a lane that ran no call has no thread (the executor starts it at the first submit): its executor shuts down
   inline, with no join thread. Most WebSocket and `/mcp` lanes close idle;
3. otherwise it hands the executor to a dedicated join thread, as `ThreadSensitiveContext.__aexit__` does
   (`asgiref/sync.py:140-163`): it submits `connections.close_all` (it runs after the calls already queued, on
   the lane thread), then `shutdown(wait=True)`. The loop never waits.

Tests: `wait_closed_lanes(timeout)` waits for the join threads. `register_test_reset(function)` registers a
function that closes a module lane (uploads, reindex) or cancels a lazy monitor; `run_test_resets()` runs them.
The `lane_db` fixture (`tests/thread_lanes_helpers.py`) runs the resets at teardown, fails the test on any other
lane left open, closes it, waits for the closes, and checks that no orphan is left.

A task of the lane that is still running after the close (a child that outlives its root) keeps working: its
next `sync_to_async` gets asgiref's own executor for the closed lane (`:472-478`), the fallback that tasks
spawned from HTTP views use today. That executor has no `close_if_broken` and no measures, and asgiref frees it
when the last context that references the lane goes. `thread_lane_report()` counts these orphans (an executor
in `context_to_thread_executor` keyed by a closed `ThreadLane`), with the lane names: each one is a child that
should have its own lane.

No garbage-collection callback, no `weakref.finalize`: a callback run inside a garbage collection triggered by
an executor's `submit` would take that executor module's non-reentrant lock again and freeze the thread (seen in
an experiment of the review).

### 4.4 What does not change

- The DB writer lock (`run_under_db_write_lock`) is an asyncio lock; it serializes writers whatever their thread.
  The write guard (`providers/write_guard.py`) logs every SQL write outside it ("SQL write outside the DB writer
  lock"; `django_session` exempt): none in `backend.log`. On the shared thread the only write outside it is the
  startup worktree backfill (`projects._set_worktree_of`), before the server starts.
- SQLite WAL lets readers on other connections read during a write.
- JSON config files written by TwiCC on the shared thread: whole-blob writes go through
  `atomic_json.atomic_write_json` (unique temp, `os.replace`); read-modify-writes take `flock` (`file_lock`,
  `locked_json_file`). One exception: section 5.
- `core/prepared_queries.py` keeps compiled statements per thread (`threading.local`): each lane compiles them
  once.

### 4.5 Switch

- Django setting `THREAD_LANES_ENABLED` (`settings.py`): `True` unless the environment variable
  `TWICC_NO_THREAD_LANES` is `1`, `true` or `yes`, the convention of the `TWICC_NO_*` flags of
  `settings.py:422-445` (cron restart, Codex plugin, session-dirs cleanup, tmux cleanup). The data-dir `.env` can set it; it applies at the next start.
- `settings_test.py`: `False`. The test DB is a shared-cache in-memory SQLite, where two threads get "database
  table is locked" (see `timeline_decision_task._in_memory_database`). Tests that exercise lanes turn the
  setting on (`settings` fixture) and use a WAL database file.
- `thread_lanes` reads the setting at call time, and stays off on an in-memory database whatever the setting.

## 5. Prerequisites (before any root moves)

Code that is correct today only because the shared thread serializes it:

| # | Item | Fix |
|---|---|---|
| P1 | Hidden-session creation attributes read between pop and commit | Done: `43eb27799` |
| P2 | `tts.json` read-modify-write without `flock`: `write_client_tts_config` (WebSocket, `asgi.py:2334`) and `record_last_test` (`tts/config.py:263-285`, from the speech stream task). Two lanes can lose a test record or revert a user edit, then broadcast it. Partly pre-existing: the HTTP speech view already runs on a request thread | `locked_json_file` / `file_lock` around both |
| P3 | `usage_task._extra_usage_prev_active` read then write (`usage_task.py:415-416`). The usage task and a WebSocket refresh of the same provider can both see the rising edge: alert and Apprise push sent twice | a `threading.Lock` around the two lines |
| P4 | `projects._project_directories` / `_project_git_roots` cleared, then refilled (`projects.py:83-104`). Already read concurrently today (compute workers, CLI threads): a reader can see an empty map. A plain rebind would lose an `on_commit` update (`projects.py:195`, `:244`, `:450`, `:490`) that lands between the read and the rebind | a module `threading.Lock`: the reload reads the rows, builds a new dict and rebinds it under the lock; the `on_commit` updates take the lock. Readers stay lock-free and see the old or the new dict. The single-key cache fills (`projects.py:131`, `:181`) stay lock-free: a fill lost by a rebind is a later cache miss |

No module-level dict, set or cache becomes a race only because of lanes (audit of 2026-11-27). Races that
exist today stay out of scope (section 10).

## 6. Connections and resources

- One SQLite connection per live lane, closed when its owner closes the lane (section 4.3). Expected lanes: about 30
  background tasks and monitors, one per open WebSocket (browser tabs, Android app), one per live agent, one per
  native TTS session, short ones for `/mcp` requests and detached operations.
- Page cache: 8 MB at most per connection, filled only by what the lane reads. `mmap` maps the same file; the OS
  shares those pages.
- A lane per `/mcp` request reopens a connection per request, like Django per HTTP request.

## 7. Tests

Unit tests of `thread_lanes.py`, WAL database file, lanes on:

- a call in a lane runs on a thread named `twicc-lane-<name>`; two lanes run at the same time (a barrier reached
  from both);
- `enter_thread_lane` inside an inherited lane gets its own thread and leaves the parent's lane unchanged;
- a task created inside a lane uses the lane's thread; a task from `spawn_in_thread_lane` uses the given lane;
- a call that leaves a transaction open: the next call on the lane gets a fresh connection;
- `close_thread_lane` closes the lane's connection on the lane thread after the queued calls, and stops the thread
  without blocking the loop; a child still running after the close keeps working and is counted as an orphan;
  a second close does nothing; `spawn_in_thread_lane` on a closed lane logs a warning and runs the task in a new
  lane of the same name;
- lanes off (setting, in-memory DB): calls run on `SyncToAsync.single_thread_executor`;
- the asgiref internals used here (contextvar, executor registry, lookup order): an asgiref upgrade that changes
  them fails these tests. asgiref comes through Django, not pinned by TwiCC; these tests are the guard.

Wiring tests, WAL database file, lanes on (precedent: `tests/test_background_compute_recovery.py:61-64`):

- a `WebsocketCommunicator` through `application`: the consumer's handlers, its heartbeat and its cleanup run on
  one `ws` lane; a blocked shared thread does not delay the `NativeTtsConsumer` `ping` → `pong`;
- a fake agent: its turn task, started from a `ws` lane, runs on the agent's lane, and keeps running after the
  WebSocket closes; a fake SDK client that creates a reader task in `connect()`: its callbacks run on the agent's
  lane; the message loop calls `_transition_to_dead` and the agent's lane closes after that loop task returns; a
  failed start closes the lane after its cleanup, and a live SDK reader that calls `sync_to_async` after the close
  shows as an orphan;
- `handle_mcp` runs on an `mcp` lane; `_spawn_detached` on a `ws-detached` lane; `run_guarded` on `uploads`;
  an orchestrator task on its own lane;
- P2, P3, P4: concurrent tests that fail before their fix.

The rest of the suite runs with lanes off, as today.

## 8. Measure and rollout

Phases, each measured offline (an A/B bench on the real database, read-only) and end to end (an A/B run of a
worktree backend); the owner restarts once at the end, with the switch as rollback:

1. Prerequisites P2-P4 and `thread_lanes.py`, no root moved.
2. WebSocket connections, detached operations, `/mcp`, agents and lazy monitors (agents started from a
   connection must not land on its lane).
3. Orchestrator tasks (watchers, compute coordinators), the writer path.
4. Background tasks, native TTS, uploads.

Measures: shared-thread busy and wait ms/min; per lane `lane_queue` / `lane_run`; writer-lock hold ms/min;
`loop_lag`; TTS `ping` → `pong` latency; `database is locked` count in `backend.log` (last on 2026-11-05).
The shared-thread and loop numbers come from the local runtime diagnostic (not committed). It replaces
`SyncToAsync.single_thread_executor`; it must also read `thread_lane_report()`. That update stays local.

## 9. Risks

| Risk | Answer |
|---|---|
| Two writers on different threads | The writer lock serializes them as today; the write guard reports any write outside it |
| A connection left inside a transaction on a lane | `close_if_broken` after each lane call |
| A child that outlives its root | it keeps working on asgiref's fallback executor; counted as an orphan in `thread_lane_report()` |
| Threading locks also taken on the event loop: `synced_settings._settings_lock` (through `read_synced_settings()`, e.g. `external_notifications.py:150`), `share_exports._guard` (`:101`, `:114`, `:201`, ...) | More lane threads can hold them: the loop can wait longer. Measured by `loop_lag`; a loop-side read can move to a lane |
| GIL contention | SQLite releases the GIL during queries; ORM row building and decoding hold it. Measured per lane and by `loop_lag` |
| asgiref internals change | unit tests (section 7); switch off |
| More threads and connections | tens, idle most of the time; closed with the lane |
| Unknown thread-affinity code | switch off; phases one by one |

## 10. Out of scope (separate items)

Waste on the shared thread, to fix in its own work (cost from the live measure):

- `share_exports._load_live_shares` reads the whole `Share` table on every coordinator wake (~1 per committed
  slice), even for a session without a share: 63 ms/min.
- `get_session_by_id` ~3 times per slice: 149 ms/min.
- Codex `recovery_roots` per coordinator pass: 121 ms/min, plus 52 ms/min for its two lambdas.
- `/ws/` connect: two `SUM(cost)` over `SessionItem` per provider (`usage_task.py:346`).
- `telemetry.activity.client_epoch` read once per connected client per broadcast (`asgi.py:2743-2744`).
- TTS `authorize_scope` reads the Django session on every command.
- `broadcast_process_state`: four reads per agent state change.

Pre-existing races (concurrent today, not caused by lanes): `ModelPrice` price cache (`core/models.py:1357`),
`presence._last_active` iterated while mutated (`presence.py:82`), `pending_titles` invariant over two dicts,
the shared Tantivy writer commit, the Claude and Codex credential refresh guards, `project_icons` repo icon
cache reloaded by CLI commands, the `AgentManagerRegistry` lazy singleton (`agent/registry.py:162-170`).
Pre-existing file writes outside `atomic_write_json`: `project_icons.py:158`, `mcp/wiring.py:36` (fixed `.tmp`
name).
