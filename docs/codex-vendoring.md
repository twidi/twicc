# Codex Python SDK — vendored

> Maintainer-level notes on how the Codex provider is bundled, and how to update it.

The Codex provider relies on OpenAI's Codex Python SDK (`openai_codex`) plus the Codex CLI binary it drives over JSON-RPC.

- The **SDK** is vendored from the `openai/codex` repository at tag [`rust-v0.180.0`](https://github.com/openai/codex/releases/tag/rust-v0.180.0). A PyPI release (`openai-codex`) exists but currently pins an older runtime version, so we stay on the vendored source to ride a known-good combination with the matching upstream tag.
- The **CLI binary** is downloaded at first launch from the matching GitHub Release (`openai-codex-cli-bin` wheel), extracted into a shared cache, and pointed at via `CodexConfig(codex_bin=…)`. It is no longer a PyPI dependency: OpenAI stopped publishing stable `openai-codex-cli-bin` wheels on PyPI after `0.136.0` (the wheel is ~122 MB, above practical PyPI quotas), but every tagged stable still ships the same manylinux / macOS wheels as GitHub Release assets. Provisioning lives in `src/twicc/providers/codex/runtime.py`; the download is triggered unconditionally in the background at startup (`OrchestratorRegistry.start_all`) and on demand by `make_codex_config`.

The cache is shared by every checkout on the machine, so bumping `CODEX_VERSION` in a worktree would prune the version the main instance is running on. `TWICC_NO_CODEX_RUNTIME_CLEANUP=1` (set by devctl in worktree mode) downloads without ever pruning, and provisioning re-checks the store on every call so a runtime deleted under a live process is downloaded again.

## Layout

| Path                                         | Origin                                                                              |
|----------------------------------------------|-------------------------------------------------------------------------------------|
| `src/openai_codex/`                          | Vendored SDK source. Treat as read-only — edits land upstream, then we re-sync — except the local patches listed below. |
| `src/twicc/providers/codex/runtime.py`       | Downloads + caches the Codex CLI binary wheel from the GitHub Release into `~/.cache/twicc/codex-runtime/<version>/` (honours `$XDG_CACHE_HOME`). Holds the pinned `CODEX_VERSION` / `CODEX_RELEASE_TAG` and the 4 wheel sha256. |
| `src/twicc/providers/codex/sdk_wrappers.py`  | TwiCC subclasses (`TwiccAsyncCodex`, `TwiccAsyncThread`) that expose `*_with_policy` methods so we can keep our 5 fine-grained presets — the upstream SDK now only exposes the coarse `ApprovalMode`. |
| `src/twicc/providers/codex/bin.py`           | Single entry point: `resolve_bundled_binary()` (sync, non-downloading) + `make_codex_config()` (async, ensures the runtime and builds a `CodexConfig` that also puts `rg` on PATH). |

The extracted tree is the whole `codex_cli_bin/` package (not just the `codex` binary), so its sibling resources ship too: `codex-resources/bwrap` (Linux sandbox helper) and `codex-resources/zsh` are found by `codex` relative to its own path, and `codex-path/rg` (ripgrep) is put on PATH by `make_codex_config` (the SDK only does that itself when `codex_bin` is auto-resolved, which is never our case).

## Interactive question catalogue

Interactive agents pass `disable_async_questions=True` to `make_codex_config`.
`interactive_catalog.py` extracts the pinned binary's catalogue with
`codex debug models --bundled`. It removes only `request_user_input_async` and
its legacy name `send_user_message_async` from each model's
`experimental_supported_tools`. Synchronous question widgets retain their
existing `question_widget` configuration.

Since Codex 0.176, a model that can discover tools no longer receives
`request_user_input` in its initial tool list: Codex lists the deferred
`message_user` namespace ("Ask the user questions") and loads the tool on
demand. The tool is still registered only when
`tools.experimental_request_user_input` is enabled, and the question still
reaches TwiCC through the `item/tool/requestUserInput` server request, so
the widget does not depend on the tool name. The goal tools moved to the
`goals` namespace in the same release: the frontend compares goal tool
names through `providers/codex/goalTools.js`.

The generated file lives under `<data_dir>/cache/interactive-codex-catalog-*.json`.
Its name includes the CLI version, filtered content hash, and transformation
version. Writes are atomic; missing or damaged cache files regenerate on launch.
Unknown model fields are preserved. An incompatible tools schema fails startup
instead of silently restoring async questions.

Each catalogue check also removes unused older interactive catalogue files and
their `.lease` sidecars. A backend holds a shared OS file lock for every catalogue
it uses until it exits. Cleanup takes a nonblocking exclusive lock and skips
catalogues retained by any running backend, including idle agents. A directory
lock serializes lease acquisition, atomic writes, and cleanup across processes.
Interactive cleanup leaves hermetic catalogues and other cache files untouched. After an older
backend exits, its files become eligible for cleanup on the next agent launch.

Hermetic calls use the same lease and cleanup implementation in `catalog_cache.py`,
with a separate directory lock and the `hermetic-codex-catalog-*` filename family.
Each call checks the cache and removes unused hermetic files and orphan `.lease`
sidecars, including when it reuses a valid cached catalogue. Every model and
variant used by a running backend remains protected until that backend exits.
The next hermetic call can then remove those files. Interactive files are untouched.

The process-level `model_catalog_json` override applies to new and resumed
interactive agents and their native subagents. It does not modify provider
configuration, provider caches, standalone CLI invocations, or hermetic calls.
This catalogue is static: remote model additions and instruction changes take
effect only after a binary update. A new binary version regenerates the file
automatically. Restart existing agent processes to load a new catalogue.
This is intentional: the catalogue follows the pinned runtime. Do not refresh
it from remote APIs independently of a runtime update.

On each Codex update, verify that the catalogue names still control async tool
registration and synchronous `request_user_input` remains independent. Run
`tests/test_codex_interactive_catalog.py` and the thread configuration tests.
Run `TWICC_CODEX_INTEGRATION=1 uv run pytest tests/test_codex_interactive_catalog_integration.py`
with the runtime already downloaded. The local Responses endpoint verifies
new threads, app-server restarts with durable thread resume, native subagents,
and every bundled model advertising async questions, without any remote model call.

On each Codex update, also run the other real-binary tests with the same opt-in:

```bash
TWICC_CODEX_INTEGRATION=1 uv run pytest tests/test_codex_migration_integration.py \
  tests/test_codex_agent_runtime_integration.py tests/test_codex_goal_steering_integration.py
```

They check the rollout migration, the approval bridge, attachments, native
subagent holds, goal follow-ups and the confirmed turn completion. They run in
temporary homes, without any remote model call.

## Local patches

Deliberate divergences from the pristine upstream tree. Re-apply them after every re-vendor (a `diff -rq <pristine> src/openai_codex` against the current version's pristine tree finds them all), and drop each one once upstream ships the fix.

**None right now.** The `SubAgentActivityKind` patch carried from 2026-08-27 was dropped at the `rust-v0.155.1` re-vendor: upstream now declares `completed` itself. The vendored tree is identical to the pristine one, so the `diff -rq` above must come back empty.

## Updating to a newer Codex version

Assumes the new version is published as a `rust-vX.Y.Z` GitHub tag/Release with the `openai-codex-cli-bin` wheels attached (they still are, even though PyPI stopped receiving stable ones).

1. Pick the release tag matching the upstream version you want, e.g. `rust-v0.180.0`. Verify that `sdk/python/src/openai_codex/` exists at that tag and the GitHub Release carries the 4 platform wheels.
2. Re-vendor the SDK source (extract the `openai_codex` package from the tarball):
   ```bash
   rm -rf src/openai_codex
   mkdir -p /tmp/codex-sdk
   curl -sL "https://codeload.github.com/openai/codex/tar.gz/refs/tags/<new_tag>" -o /tmp/codex.tar.gz
   tar -xzf /tmp/codex.tar.gz -C /tmp/codex-sdk "codex-<new_tag>/sdk/python/src/openai_codex"
   mv /tmp/codex-sdk/codex-<new_tag>/sdk/python/src/openai_codex src/openai_codex
   ```
   Then re-apply the [local patches](#local-patches) still needed at the new tag.
3. Bump `CODEX_VERSION` and `CODEX_RELEASE_TAG` in `src/twicc/providers/codex/runtime.py`, and recompute the 4 wheel sha256:
   ```bash
   TAG=rust-vX.Y.Z; V=X.Y.Z
   for w in manylinux_2_17_x86_64 manylinux_2_17_aarch64 macosx_11_0_arm64 macosx_10_9_x86_64; do
     f=openai_codex_cli_bin-$V-py3-none-$w.whl
     echo "$f  $(curl -sL https://github.com/openai/codex/releases/download/$TAG/$f | sha256sum | cut -d' ' -f1)"
   done
   ```
   Paste the digests into `_WHEELS`.
4. Diff the new SDK's `pyproject.toml` against ours — copy any new **runtime** dependency over (today only `pydantic>=2.12` is shared; the SDK's own `openai-codex-cli-bin` pin is deliberately ignored — that's the whole point of the runtime download).
5. Run the checklist from the `reference_codex_sdk_update_procedure.md` memory: verify the monkey-patch path `_client._sync._approval_handler`, that `ThreadStartParams`/`TurnStartParams` still accept `approval_policy`/`approvals_reviewer`/`sandbox(_policy)`, that the SDK subclassing in `sdk_wrappers.py` still compiles, that the `_inputs._normalize_run_input` / `_to_wire_input` helpers still exist, etc. Note the lazy `from codex_cli_bin import bundled_codex_path` in `client.py` is fine to leave — it's only reached when `codex_bin` is `None`, which we never do, and it degrades to a `FileNotFoundError` if the package is absent.

   Also check the router memory measures in `sdk_wrappers.py` (module doc, "MEMORY"). They rely on private SDK internals:
   - `TwiccAsyncThread.turn_with_policy` calls `AsyncCodexClient._start_turn(..., for_handle=True)` and passes the returned subscription to `AsyncTurnHandle(..., _subscription=...)`, as `AsyncThread.turn` in `api.py` does. Never go back to the low-level `turn_start()`: its hidden turn consumer is never read, so the router keeps every event of the turn for the client's life.
   - `install_router_hygiene` replaces `MessageRouter._global_notifications` (a `queue.Queue` read only by `next_notification()`) with a non-blocking `deque(maxlen=...)` queue, and wraps `MessageRouter.fail_all` to clear the tracebacks of the transport failure. Without that, a turn subscription alive at close (its `weakref.finalize` entry holds its `_TurnState`) keeps the closed client alive through the exception's traceback.
   - `release_router_state` (run by `TwiccAsyncCodex.close`) reads `MessageRouter._lock`, `_turn_notifications`, `_turn_states` and `_TurnState.completed`.

   Re-check these names and semantics after every SDK update. `tests/test_codex_router_memory.py` drives the real SDK client with a fake app-server process and fails if a measure stops working.

   Also check the waits that `sdk_wrappers.py` keeps off asyncio's default executor (module doc, "WAITS"). The SDK's async classes run every blocking wait through `asyncio.to_thread`: a turn stream would hold one default-executor thread for the whole turn, and enough Codex work at once would queue every other `to_thread` job of TwiCC.
   - `install_router_hygiene` replaces `MessageRouter._turn_condition` with a `threading.Condition` subclass on the same `_lock` that also resolves asyncio futures. Every SDK use of that condition must still look it up as an attribute at call time (`_TurnSubscription.next`, `close`, `route_notification`, `fail_all`) and notify it under the lock at every change a reader waits for.
   - `TwiccAsyncTurnHandle.stream` copies `AsyncTurnHandle.stream` without its `asyncio.to_thread`. `next_turn_event` reads `_TurnSubscription._router`, `_state`, `_cursor`, `_closed` and `_TurnState.next_event` / `completed`, and repeats the exact blocking condition of `_TurnSubscription.next` (cursor at the end, subscription open, turn not completed). It suspends once (`asyncio.sleep(0)`) before it takes an event already buffered, so a backlog never drains in one loop slice. `TwiccAsyncThread.turn` (and so `run`) wraps the SDK handle in a `TwiccAsyncTurnHandle`. If `next`, `stream` or `turn` changes, port the change.
   - `GoalContinuation` builds its `_GoalOperationState` route with its own `_notifications` queue (a `queue.Queue` subclass that wakes the asyncio reader in `_put`). `_GoalOperationState` must keep `_notifications` as an init field, fed only through `put`.
   - `TwiccAsyncCodexClient` overrides `AsyncCodexClient._call_sync`, the single helper of every other blocking call, to run on the dedicated `CODEX_WAITS` pool (`src/twicc/blocking_waits.py`). `TwiccAsyncCodex.__init__` replaces the `_client` that `AsyncCodex.__init__` builds. A new SDK method that calls `asyncio.to_thread` directly (as `AsyncTurnHandle.stream` and `AsyncCodexClient.stream_text` do) bypasses it: route it the same way before TwiCC uses it.

   `tests/test_codex_waits_off_default_executor.py` drives the real SDK client and fails if a Codex wait lands on the default executor again.

   Also check the stdout reader. `TwiccCodexClient` (`sdk_wrappers.py`) overrides `CodexClient._read_message`: binary `readline` and `orjson`, with the stdlib parser as fallback, so the results and errors stay the SDK's. `TwiccAsyncCodexClient.__init__` replaces the `_sync` that `AsyncCodexClient.__init__` builds. `tests/test_codex_stdout_reader.py` compares both readers on real streams, and pins the source of `CodexClient._read_message` and `AsyncCodexClient.__init__`. If the pin fails, port the upstream change into the override, then update the pin. The binary read is safe only while `_read_message` stays the only reader of the process stdout: the same test checks it.

   Also check the turn exclusion on every `thread/resume` (`resume_excluding_turns` in `sdk_wrappers.py`, used by `thread_resume_with_policy` and `rollout_migration.register_thread_with_codex`). Without it the app-server sends the whole thread history in one line, and TwiCC decodes hundreds of MB for nothing. `ThreadResumeParams.exclude_turns` must still exist, serialize as `excludeTurns`, and still drop only `thread.turns` from the response (model context unchanged). `AsyncCodex.thread_resume(include_turns=False)` must still map to it. The old-runtime fallback matches the SDK's client-side runtime gate in `CodexClient.request` (a bare `CodexError` chained from a `ValueError`, message naming `excludeTurns`): if the gate changes shape, update `_runtime_rejects_exclude_turns`. `tests/test_codex_sdk_wrappers.py` and `tests/test_codex_rollout_migration.py` check the wire payload through the real SDK client.

   Also check the provider-retry reader (`src/twicc/providers/codex/sampling_retry.py`). It depends on internal Codex formats that no SDK type covers. It returns nothing on any surprise, and its tests use fixtures, so an upstream change breaks the "waiting to retry" status line silently. Compare these between the two upstream tags:
   - the log database name (`LOGS_DB_FILENAME` in `codex-rs/state/src`, `logs_<N>.sqlite`);
   - the `logs` table (`codex-rs/state/logs_migrations/`): `id`, `ts`, `ts_nanos`, `target`, `thread_id`, `feedback_log_body`, and the `(thread_id, ts)` index;
   - the warning of `log_retry` in `codex-rs/core/src/responses_retry.rs`: its module path is the log target `codex_core::responses_retry`, its message is `retrying response stream`, and its fields `retries`, `max_retries`, `delay` (a `Duration` in debug form) and `http_status_code` keep their names (the message comes first, then the fields as `name=value`);
   - the `Reconnecting... N/M` message of the `error` notification sent with `willRetry`.
6. Re-verify the TwiCC MCP server's per-thread config keys (`src/twicc/providers/codex/agent/manager.py`, `_twicc_mcp_server_config`): `url`, `http_headers`, `default_tools_approval_mode`, `tool_timeout_sec`, `startup_timeout_sec` against `codex-rs/config/src/mcp_types.rs`; that the streamable-HTTP MCP client stays un-gated (`codex-rs/codex-mcp/src/connection_manager.rs`); and the `tool_search_always_defer_mcp_tools` feature key (`codex-rs/features/src/lib.rs`) — `Stage::Removed` with `default_enabled: true` since at least 0.144.6, so Codex silently ignores the key and always defers. `_apply_codex_mcp_context_mode` is therefore a harmless no-op: flip `TWICC_MCP_CODEX_DEFER=False` in `src/twicc/mcp/__init__.py` (eager fallback) only if deferral itself regresses, not because the flag disappeared.

   Also check the process-level `--config` keys. Since 0.178, `codex --config … app-server` refuses any key outside Codex's legacy list ("unknown configuration field … for -c/--config") and the app-server does not start. TwiCC passes `model_catalog_json` (`bin.py`), `features.plugins` (`agent/manager.py`), the hermetic keys of `process_overrides` (`hermetic.py`) and the diagnostic's own keys (`scripts/diagnose_hermetic_llm.py`). Run the new binary once with all of them, for example `codex --config KEY=VALUE … app-server --listen stdio:// </dev/null` in a throwaway `CODEX_HOME`, and check that it exits without that error.

   Also check two feature defaults with `codex features list` in a throwaway `CODEX_HOME`:
   - `rollout_image_blobs` must stay off. When it is on, Codex stores images outside the rollout, and the JSONL keeps an "Image unavailable" picture with a reference. TwiCC does not resolve these references.
   - `statsig_gates` is on by default since 0.180: OpenAI can switch some options remotely. Hermetic calls turn it off (`FEATURES_OFF` in `hermetic.py`). List the gates the new tag reads (`codex_statsig::Gate::new` in `codex-rs/`). None may change the rollout format.
7. Run `uv lock`, then `./scripts/build-release.sh` and check the resulting single `py3-none-any` wheel installs and runs locally (first launch downloads the runtime).
8. Run the hermetic diagnostic: `uv run python scripts/diagnose_hermetic_llm.py --provider all --live --yes`. Do not ship on a `FAIL` or `INCONCLUSIVE`.
9. After verification, update the local upstream source checkout at
   `/home/twidi/dev/codex`. Keep it at the exact tag in `CODEX_RELEASE_TAG`
   so source investigations use the same release as TwiCC. Run this on the
   machine that owns the checkout. If it has local changes, resolve them
   before switching. Replace `rust-vX.Y.Z` with the pinned tag.

   ```bash
   tag=rust-vX.Y.Z
   if test -z "$(git -C /home/twidi/dev/codex status --porcelain=v1)"; then
       git -C /home/twidi/dev/codex fetch --no-tags origin "refs/tags/$tag:refs/tags/$tag" &&
           git -C /home/twidi/dev/codex switch --detach "refs/tags/$tag" &&
           git -C /home/twidi/dev/codex describe --tags --exact-match HEAD
   else
       git -C /home/twidi/dev/codex status --short
   fi
   ```

## Why we still vendor the SDK

The PyPI package `openai-codex` exists but currently pins an older runtime than the wheel we want to ship, and TwiCC reaches into private SDK attributes:

- `_client._sync._approval_handler` for the approval bridge (`CodexAgent.__init__`)
- `_client._sync._proc` for the subprocess PID (`CodexAgent.get_pid`)
- `_inputs._normalize_run_input` / `_inputs._to_wire_input` for the `*_with_policy` wrappers
- `AsyncCodexClient._start_turn` and `AsyncTurnHandle(_subscription=...)` for `turn_with_policy`, and the `MessageRouter` internals (`_global_notifications`, `fail_all`, `_turn_states`, `_turn_notifications`) for the router memory measures (step 5 above)
- `MessageRouter._turn_condition`, the `_TurnSubscription` / `_TurnState` cursor fields, `_GoalOperationState._notifications` and `AsyncCodexClient._call_sync` for the waits kept off the default executor (step 5 above)

Vendoring keeps the SDK pinned to the same commit as the binary we depend on, and makes any upstream refactor of those private attributes visible in the diff (during the next vendor refresh) rather than as a runtime `AttributeError`.

If/when the PyPI SDK catches up and TwiCC migrates off those private attributes (e.g. when OpenAI exposes a public approval-handler hook), we can drop the vendoring entirely and depend on `openai-codex` from PyPI like any other library.
