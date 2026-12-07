"""
CLI entry point for the TWICC application.

Handles Django setup, migrations, and starts the server. Each provider's
own background tasks (sync, watcher, compute, auth, usage, ...) are
owned by its :class:`BaseOrchestrator` subclass; the CLI just iterates
the :class:`OrchestratorRegistry` to start, signal, and shut them down.

The CLI itself owns the cross-provider tasks:
- PyPI version check
- OpenRouter price sync (one fetch shared across every provider that
  has declared an ``OPENROUTER_MODEL_PREFIX``)
- Tantivy search index lifecycle (``init_search_index`` /
  ``shutdown_search_index``) and the startup search-indexing task,
  gated on every provider's initial-sync / compute completion via the
  events on :class:`BaseOrchestrator`.

Used by:
- ``uvx twicc`` / ``pip install twicc && twicc``  (via project.scripts)
- ``python -m twicc``  (via __main__.py)
- ``uv run run.py``  (dev wrapper at repo root)
"""

import asyncio
import logging
import os
import sys

from twicc.paths import ensure_env_loaded, get_env_load_warnings

# Load .env from the data directory (~/.twicc/.env or $TWICC_DATA_DIR/.env).
# Already done by the ``twicc.cli`` package import; idempotent, kept so the boot
# order of this module stays explicit.
ensure_env_loaded()

# Configure Django before any Django imports
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "twicc.settings")

import django  # noqa: E402

django.setup()

# Clean up provider-specific environment variables that may have been
# inherited from a parent process (e.g. ``CLAUDE_CODE_*`` when TwiCC is
# launched from within Claude Code). These would make subprocesses we
# spawn (login shell, tmux, the provider CLI itself) think they are
# already inside an SDK session. Each provider's helper purges its own
# markers; ordering after ``django.setup()`` is required because the
# helpers registry instantiates provider helpers that touch Django
# models on import. None of the variables we strip influence anything
# Django reads at startup, so the move is benign.
from twicc.providers.helpers import get_provider_helpers_registry  # noqa: E402
from twicc.server_env import strip_django_settings_env, strip_own_python_env  # noqa: E402

get_provider_helpers_registry().purge_env_vars(os.environ)

# Strip our own ``DJANGO_SETTINGS_MODULE`` from the environment the server
# process passes on to everything it spawns. Like the provider markers above,
# every agent / terminal / subprocess inherits this server's ``os.environ``;
# leaving ``DJANGO_SETTINGS_MODULE=twicc.settings`` in it would override the
# settings module of *another* Django project an agent might be working on
# (e.g. its ``manage.py`` would load twicc's settings instead of its own).
#
# Safe to drop here: ``django.setup()`` above has already cached the settings
# for this process, and in-process uvicorn never re-reads the env var.
# The migration child selects settings with --settings. The compute worker
# (multiprocessing "spawn") — sets it itself before its own ``django.setup()``
# (see ``twicc.providers.background_compute_task.compute_worker_main``), so it
# no longer relies on inheriting it from here.
#
# This only cleans the boot environment: in-process CLI commands (the MCP
# server runs them in this process) set the variable again, so every launch
# point strips it too (see ``twicc.server_env``).
strip_django_settings_env(os.environ)

# Strip TwiCC's own Python environment (``VIRTUAL_ENV``, its venv ``bin/`` on
# ``PATH``, ``UV_RUN_RECURSION_DEPTH``) for the same reason: an agent working on
# another project must run that project's tools, not TwiCC's. The SDKs copy
# ``os.environ`` and cannot unset an inherited key, so it goes here, once.
# Safe for the server: its interpreter is already set up, and its Python
# subprocesses use ``sys.executable``. After ``django.setup()``: the settings
# read ``UV_RUN_RECURSION_DEPTH`` to build ``TWICC_BIN``.
strip_own_python_env(os.environ)

# Logger must be created AFTER django.setup() so LOGGING config is applied
logger = logging.getLogger("twicc.run")

# Add a temporary console handler for startup messages (just the text, no timestamp/level).
# It will be removed once the server is about to start, so only the file handler remains.
_startup_console = logging.StreamHandler()
_startup_console.setFormatter(logging.Formatter("%(message)s"))
logging.getLogger("twicc").addHandler(_startup_console)

# Now we can import Django-dependent modules
from twicc.db.migration_process import run_migrations  # noqa: E402

from twicc.instance_lock import InstanceAlreadyRunning, InstanceLock  # noqa: E402
from twicc.log_retention import log_trim_enabled, trim_log_file  # noqa: E402
from twicc.orchestrator import get_orchestrator_registry  # noqa: E402
from twicc.paths import get_backend_log_path, get_data_dir  # noqa: E402
from twicc.pricing_task import start_price_sync_task, sync_all_providers  # noqa: E402
from twicc.logical_turn_cleanup_task import start_logical_turn_cleanup_task  # noqa: E402
from twicc.quota_wakeup_task import start_quota_wakeup_task  # noqa: E402
from twicc.content_maintenance_task import start_content_maintenance_task  # noqa: E402
from twicc.peer_purge_task import start_peer_purge_task  # noqa: E402
from twicc.tmux_cleanup_task import start_tmux_cleanup_task  # noqa: E402
from twicc.upload_cleanup_task import start_upload_cleanup_task  # noqa: E402
from twicc.composer_attachments_cleanup_task import start_composer_attachments_cleanup_task  # noqa: E402
from twicc.auth.tokens import start_last_used_flush_task  # noqa: E402
from twicc.share.view_tracking import start_share_view_flush_task  # noqa: E402
from twicc.artifacts.denial_tracking import start_denial_flush_task  # noqa: E402
from twicc.telemetry import start_telemetry_task  # noqa: E402
from twicc.startup_heap import freeze_startup_heap  # noqa: E402
from twicc.search import SearchIndexLockedError, init_search_index, shutdown_search_index  # noqa: E402
from twicc.search_indexing_task import (  # noqa: E402
    get_active_indexing_tasks,
    kick_off_search_indexing,
    remove_obsolete_session_documents,
    start_pending_session_reindexes,
    stop_search_index_task,
)
from twicc.version_check_task import start_version_check_task, stop_version_check_task  # noqa: E402
from twicc.tips_manifest import init_manifest, start_tips_watcher_task  # noqa: E402
from twicc.help_manifest import init_manifest as init_help_manifest, start_help_watcher_task  # noqa: E402
from twicc.title_auto_task import start_title_auto_task  # noqa: E402
from twicc.thread_lanes import thread_lane_task  # noqa: E402
from twicc.core.services.timeline_signal import start_timeline_signal, stop_timeline_signal  # noqa: E402
from twicc.providers.subagents_signal import start_subagents_signal, stop_subagents_signal  # noqa: E402


def _shared_watch_directories() -> list:
    """The directories watched for the whole run, as each watcher names its own.

    Creates, as their watchers would a moment later, the directories they create themselves
    (otherwise a first run would leave them out); one that cannot be created is left to its
    watcher, as before. A directory missing here, or still missing at startup, still gets its
    watcher: its own ``awatch``.

    Small directories first: after a failure of the shared watch, the watchers rebuild their own
    watch in this order, so the one-directory watchers get their inotify watches before the trees.
    """
    from pathlib import Path

    from django.conf import settings

    from twicc.core.enums import Provider
    from twicc.paths import get_artifacts_dir, get_drop_requests_dir, get_hybrid_hooks_dir
    from twicc.provider_homes import claude_plans_dir, claude_projects_dir, codex_sessions_dir
    from twicc.providers.state import get_enabled_providers

    enabled = get_enabled_providers()
    claude = Provider.CLAUDE_CODE in enabled
    # Created by their watchers' start() otherwise.
    created = [get_drop_requests_dir(), *([claude_plans_dir()] if claude else []), Path(get_artifacts_dir())]
    directories = [
        get_drop_requests_dir(),
        *([get_hybrid_hooks_dir()] if settings.CLAUDE_HYBRID_ENABLED else []),
        *([claude_plans_dir(), claude_projects_dir()] if claude else []),
        *([codex_sessions_dir()] if Provider.CODEX in enabled else []),
        Path(get_artifacts_dir()),  # one subdirectory per session: the largest tree
    ]
    for directory in created:
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError:
            logger.warning("Cannot create %s before the shared file watch", directory, exc_info=True)
    return directories


async def _cancel_task(task: asyncio.Task | None, name: str) -> None:
    """Cancel an asyncio task and wait for it to finish."""
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    logger.info("%s stopped", name)


async def _orchestrate_global_search(
    orchestrators,
    shutdown_event: asyncio.Event,
    search_index_ready: asyncio.Event,
    request_shutdown,
) -> None:
    """Coordinate the cross-provider parts of the search lifecycle.

    Initializes the global Tantivy index once every provider's initial
    sync has reported completion, then signals ``search_index_ready``
    so provider watchers can start writing to it. After every
    provider's background compute has reported completion, fires the
    global search-indexing task via :func:`kick_off_search_indexing`,
    which also registers the task handle into the module-level list
    consulted by the shutdown path.

    Hot-toggle re-triggers happen separately from this coroutine: the
    orchestrator registry schedules its own ``kick_off_search_indexing``
    after each ``start_one`` once the provider's ``compute_done`` fires,
    and the run lock inside the indexing module serializes those runs
    against this boot pass.

    ``shutdown_event`` short-circuits both gates so a server stopping
    mid-startup doesn't leave dangling work. ``request_shutdown`` is the
    callback used to stop the server when initialization fails fatally
    (currently: Tantivy writer lock already held by another process).
    """
    await orchestrators.wait_initial_sync_done()
    if shutdown_event.is_set():
        return

    try:
        await asyncio.to_thread(init_search_index)
    except SearchIndexLockedError as exc:
        logger.error(
            "Cannot start TwiCC: the search index writer lock at %s is already held.\n"
            "This usually means a previous TwiCC process did not shut down cleanly and a\n"
            "subprocess (typically the background compute worker) is still running.\n"
            "Run `pkill -f twicc` to clean up stale processes, then start TwiCC again.\n"
            "If the issue persists, identify the holder with:\n"
            "  lsof %s/.tantivy-writer.lock",
            exc.search_dir, exc.search_dir,
        )
        request_shutdown()
        return

    removed = await remove_obsolete_session_documents()
    if removed:
        logger.info("Search index removed %d obsolete session(s)", removed)
    logger.info("Search index initialized (after every provider's initial sync)")
    search_index_ready.set()
    start_pending_session_reindexes()

    await orchestrators.wait_compute_done()
    if shutdown_event.is_set():
        return

    await kick_off_search_indexing()
    logger.info("Background search indexing started (after every provider's compute)")
    # The startup work is over: keep its heap out of every later full collection.
    freeze_startup_heap()


def _stop_aware_server(config):
    """Return a ``uvicorn.Server`` that flags the backend stop as soon as a stop signal arrives.

    uvicorn's ``capture_signals`` replaces TwiCC's signal handler during
    ``serve()``, and the provider processes get the same signal (same process
    group). ``handle_exit`` sets the flag first, so an agent that sees its
    provider process die classifies the death as an external stop, not a crash.

    The subclass is built at call time, from the ``uvicorn.Server`` found then:
    tests replace that class with a fake.
    """
    import time

    import uvicorn

    from twicc.backend_stop import mark_backend_stop_requested

    class StopAwareServer(uvicorn.Server):
        # (loop, event) of the running ``main_loop``: a stop request sets the event.
        _main_loop_wakeup = None

        @property
        def should_exit(self):
            return self._should_exit

        @should_exit.setter
        def should_exit(self, value):
            # Every stop request sets this flag: ``handle_exit`` (signals) and
            # ``request_shutdown`` (TwiCC's own fatal errors).
            self._should_exit = value
            wakeup = self._main_loop_wakeup
            if value and wakeup is not None:
                loop, event = wakeup
                # Safe from a ``signal.signal`` handler and from any thread; the
                # write to the loop's self-pipe wakes its selector at once.
                try:
                    loop.call_soon_threadsafe(event.set)
                except RuntimeError:
                    pass  # The loop is closed: ``main_loop`` has returned.

        def handle_exit(self, sig, frame):
            mark_backend_stop_requested()
            super().handle_exit(sig, frame)

        async def main_loop(self):
            """uvicorn's ``main_loop``, woken by a stop request instead of polling it 10 times a second.

            uvicorn polls ``should_exit`` every 100 ms and refreshes the ``date``
            header in ``on_tick`` every 10th poll: 600 wakeups a minute of an
            idle event loop. Here ``on_tick`` runs once per second, just after
            each second boundary, so the date header always shows the current
            second; a stop request wakes the loop at once. ``on_tick`` also
            checks ``limit_max_requests`` (unused by TwiCC): once per second.
            A signal delivered to another thread than the main one runs its
            Python handler only when the main thread wakes: up to one second
            later (Linux sends ``kill(pid)`` signals to the main thread).
            """
            event = asyncio.Event()
            self._main_loop_wakeup = (asyncio.get_running_loop(), event)
            try:
                counter = 0
                should_exit = await self.on_tick(counter)
                while not should_exit:
                    # A multiple of 10: every tick refreshes the date header.
                    counter = (counter + 10) % 864000
                    try:
                        await asyncio.wait_for(event.wait(), timeout=1.001 - time.time() % 1)
                    except TimeoutError:
                        pass
                    event.clear()
                    should_exit = await self.on_tick(counter)
            finally:
                self._main_loop_wakeup = None

    return StopAwareServer(config)


async def run_server(port: int):
    """Run the ASGI server with all background tasks."""
    import signal

    import uvicorn

    from twicc.asgi import application
    from twicc.backend_stop import mark_backend_stop_requested

    # Set up signal handlers to ensure clean shutdown
    shutdown_event = asyncio.Event()

    # Start the DB writer FIRST, before any producer that writes to
    # the DB. Every periodic task that lands a write — initial price sync
    # below, commands_task / usage_task / model_retirement_task spawned by
    # the orchestrators, and the per-provider initial sync + compute they
    # drive — routes its writes through this DB writer's queues. Standing it
    # up before any of them guarantees the DB writer always exists by the
    # time a producer tries to submit. ``stop_db_writer`` is used at
    # the very end of this function's shutdown path, after every producer
    # has shut down.
    from twicc.providers.db_writer import start_db_writer, stop_db_writer, wait_db_writer_ready
    start_db_writer()
    try:
        await wait_db_writer_ready()
    except BaseException:
        await stop_db_writer()
        raise

    # Run even with TWICC_NO_MCP: restoring the password still requires manual
    # reactivation of external access. This precedes all request handling.
    from twicc.mcp.oauth.storage import enforce_password_requirement
    if await enforce_password_requirement():
        logger.warning("External MCP disabled: a TwiCC password is required. Existing authorizations are preserved.")

    # Cross-provider initial price sync runs *before* per-provider orchestrators
    # so they can rely on prices being in DB by the time their compute paths run.
    # A single OpenRouter fetch covers every provider that has declared an
    # ``OPENROUTER_MODEL_PREFIX``; failure here is logged and non-fatal. The
    # actual ``ModelPrice`` inserts flow through the DB writer started
    # just above.
    await sync_all_providers()
    init_manifest()
    init_help_manifest()

    # When ``TWICC_AUTO_ENABLE_PROVIDERS=1`` (devctl worktree mode) seeds the
    # initial ``disabledProviders=[]`` choice if the file lacks one, so the
    # orchestrators below see every provider as enabled instead of the empty
    # set that gates the activation dialog. No-op once the user has made a
    # choice — toggles from Settings keep working normally.
    from twicc.providers.state import apply_auto_enable_providers_bootstrap
    apply_auto_enable_providers_bootstrap()

    # Initialize the user setting before clients connect. The environment
    # opt-out is a one-time default, so users can enable telemetry afterwards.
    from twicc.telemetry.state import apply_telemetry_settings_bootstrap
    await asyncio.to_thread(apply_telemetry_settings_bootstrap)

    # Cross-provider boot cleanup of stale ProcessRun rows from a previous
    # TwiCC instance. Runs after the DB writer is up but before any
    # provider orchestrator starts, so no live agent's freshly-created
    # row can be misclassified as stale and rewritten to DEAD. The
    # cleanup is idempotent (a re-run after a clean shutdown is a no-op).
    from twicc.agent.process_run_cleanup import cleanup_stale_process_runs
    try:
        await cleanup_stale_process_runs()
    except Exception as exc:
        logger.error(
            "Boot ProcessRun cleanup failed: %s", exc, exc_info=True,
        )

    # Cross-provider boot sweep of ``Project.stale``: re-stat every known
    # project directory. Runs after the DB writer is up but before any provider
    # orchestrator starts, so the flag is already correct when the first project
    # syncs, and no session's cwd write races it. Provider-agnostic on purpose —
    # it used to live inside claude_code's sync_all, which left a Codex-only
    # TwiCC with a flag that never refreshed.
    from twicc.projects import refresh_all_project_directory_states
    try:
        refreshed = await refresh_all_project_directory_states()
        if refreshed:
            logger.info("Boot directory sweep: %d project(s) changed stale state", refreshed)
    except Exception as exc:
        logger.error(
            "Boot project directory sweep failed: %s", exc, exc_info=True,
        )

    # The projectless project row always exists before any client connects
    # (design 2026-12-05-projectless-sessions §4.1). No broadcast: no client yet.
    from asgiref.sync import sync_to_async

    from twicc.projects import ensure_projectless_project_sync
    from twicc.providers.db_writer import run_under_db_write_lock
    try:
        await run_under_db_write_lock(lambda: sync_to_async(ensure_projectless_project_sync)())
    except Exception as exc:
        logger.error("Boot projectless project creation failed: %s", exc, exc_info=True)
    # The temporary folders listed before this startup: the startup pass decides on them
    # (design 2026-12-06-projectless-ephemeral-sessions §4.2). Before any run can start.
    from twicc.core.services import temporary_folder_cleanup, temporary_folders
    await asyncio.to_thread(temporary_folders.load_previous)

    # The in-memory question live set (design 2026-11-24-codex-question-state §5.4): built
    # before the watcher, the initial sync and the timeline tasks start, so the first source
    # line already finds every question session and pending structured send. No fallback: a
    # load failure stops the startup. The loop is bound first: the load schedules the removal
    # of the structured sends that ended (§5.5).
    from twicc.core.services import question_live_set
    question_live_set.bind_event_loop(asyncio.get_running_loop())
    await asyncio.to_thread(question_live_set.load_live_set)

    # Cross-provider search lifecycle event: set once ``init_search_index()``
    # has returned, so provider watchers know they can write into the
    # index. Created here, owned by ``_orchestrate_global_search``,
    # awaited by every ``BaseOrchestrator.start`` that owns a watcher.
    search_index_ready = asyncio.Event()

    # Per-provider orchestrators (started in parallel; each one is
    # responsible for its own task graph and dependency ordering).
    orchestrators = get_orchestrator_registry()

    # Start before provider watchers can submit live requests. The runner owns
    # no boot scan; initial sync does not request automatic title checks.
    # Each startup task is a process root: it runs its sync calls on its own
    # thread lane (twicc.thread_lanes), not on the shared thread.
    title_auto_task = thread_lane_task("title-auto", start_title_auto_task(shutdown_event))
    logical_turn_cleanup_task = thread_lane_task("logical-turn-cleanup", start_logical_turn_cleanup_task(shutdown_event))
    # Back up the data dir root files on each change. Its catch-up scan covers
    # the startup writes made since the startup scan of ``main()``.
    from twicc.data_backups_watcher import run_data_backups_watcher
    data_backups_task = thread_lane_task("data-backups", run_data_backups_watcher())
    # The signal needs the loop before any writer (compute, watcher, hooks) can request one.
    start_timeline_signal(asyncio.get_running_loop())
    start_subagents_signal(asyncio.get_running_loop())
    from twicc.timeline_decision_task import start_timeline_decision_task
    timeline_decision_task = thread_lane_task("timeline-decision", start_timeline_decision_task(shutdown_event))
    # Install the synchronous decision wakeup before provider ingress starts.
    await asyncio.sleep(0)
    inline_exports = None
    auto_resume_task = None
    try:
        from twicc.inline_artifacts.share_exports import get_inline_export_coordinator
        inline_exports = get_inline_export_coordinator()
        await inline_exports.start()
        # One file watch for every directory watched all the time (twicc.shared_file_watch):
        # started before the first of those watchers (the Claude plans watcher starts with its
        # orchestrator), so each one finds it armed. The outer ``finally`` stops it.
        from twicc.shared_file_watch import start_shared_watch
        try:
            shared_directories = _shared_watch_directories()
        except Exception:
            logger.exception("No shared file watch: each watcher uses its own")
            shared_directories = []
        await start_shared_watch(shared_directories)
        from twicc.providers.claude_code.agent.move_recovery import restore as restore_move_inputs
        from twicc.core.services.session_move_attribution import recover_dispatched_moves
        await recover_dispatched_moves()
        await restore_move_inputs()
        await orchestrators.start_all(shutdown_event, search_index_ready)

        # Configure uvicorn
        # log_config=None prevents Uvicorn from installing its own StreamHandlers;
        # uvicorn loggers are handled by Django's LOGGING config instead.
        # The server is created up front so the search-lifecycle coordinator can
        # request a graceful shutdown via ``request_shutdown`` if it fails fatally
        # (e.g. another process holds the Tantivy writer lock).
        config = uvicorn.Config(
            application,
            host="0.0.0.0",
            port=port,
            log_level="info",
            log_config=None,
        )
        server = _stop_aware_server(config)

        def request_shutdown() -> None:
            """Trigger a graceful shutdown of every component.

            Used both by the OS signal handler and by background coroutines
            that encounter a non-recoverable startup error.
            """
            mark_backend_stop_requested()
            # Cooperative stop for any provider's blocking sync threads
            # (async tasks listen for ``shutdown_event`` directly).
            orchestrators.request_thread_stop_all()
            shutdown_event.set()
            server.should_exit = True

        # Cross-provider search-lifecycle coordinator. Runs in parallel to
        # the server so ``init_search_index`` doesn't gate uvicorn startup.
        # The background search-indexing task it spawns (and any hot-toggle
        # re-trigger) is tracked via ``get_active_indexing_tasks`` so we
        # can stop every live run cleanly below.
        search_orchestrator_task = thread_lane_task(
            "search-orchestrator",
            _orchestrate_global_search(orchestrators, shutdown_event, search_index_ready, request_shutdown)
        )
        # Decides on the temporary folders of the previous run once the initial sync is done.
        temporary_folders_startup_task = thread_lane_task(
            "temporary-folders-startup",
            temporary_folder_cleanup.temporary_folders_startup_pass(orchestrators, shutdown_event),
        )

        # Cross-provider periodic tasks
        price_sync_task = thread_lane_task("price-sync", start_price_sync_task(shutdown_event))
        quota_wakeup_task = thread_lane_task("quota-wakeup", start_quota_wakeup_task(shutdown_event))
        content_maintenance_task = thread_lane_task(
            "content-maintenance",
            start_content_maintenance_task(shutdown_event, compute_work=orchestrators.compute_work)
        )
        peer_purge_task = thread_lane_task("peer-purge", start_peer_purge_task(shutdown_event))
        tmux_cleanup_task = thread_lane_task("tmux-cleanup", start_tmux_cleanup_task(shutdown_event))
        upload_cleanup_task = thread_lane_task("upload-cleanup", start_upload_cleanup_task(shutdown_event))
        composer_attachments_cleanup_task = thread_lane_task(
            "composer-attachments-cleanup", start_composer_attachments_cleanup_task(shutdown_event)
        )
        last_used_flush_task = thread_lane_task("last-used-flush", start_last_used_flush_task(shutdown_event))
        share_view_flush_task = thread_lane_task("share-view-flush", start_share_view_flush_task(shutdown_event))
        denial_flush_task = thread_lane_task("denial-flush", start_denial_flush_task(shutdown_event))
        telemetry_task = thread_lane_task("telemetry", start_telemetry_task(shutdown_event))

        # Auto-resume after provider errors (docs/plans/2026-12-02-provider-error-auto-resume-design.md):
        # binds the loop now (turn ends hand their transitions to it), and recovers the
        # stored series once every provider finished its initial sync.
        from twicc.agent.auto_resume import start_auto_resume_task

        async def _providers_ready() -> None:
            await search_index_ready.wait()
            await asyncio.gather(*(o.initial_sync_done.wait() for o in orchestrators.values()))

        auto_resume_task = thread_lane_task("auto-resume", start_auto_resume_task(shutdown_event, _providers_ready))
        version_check_task = thread_lane_task("version-check", start_version_check_task())

        # One-shot trust backfill: settle every not-yet-imported project's trust
        # from the provider configs (seed + projection + broadcast). Runs in the
        # server loop (NOT blocking boot) because each settled project may spawn
        # a short-lived Codex app-server for the config projection.
        from twicc.core.services.trust import backfill_unimported_trust
        trust_backfill_task = thread_lane_task("trust-backfill", backfill_unimported_trust())
        # One-shot project-icon discovery sweep (the "initial sync" of icons): every
        # project's anchor + repo favicon/logo, applied silently and broadcast live.
        # Runs in the server loop (not blocking boot) — icons appearing a moment
        # after startup is fine. Cheap after the first run (manifests short-circuit).
        from twicc.project_icons import discover_all_project_icons
        icon_discovery_task = thread_lane_task("icon-discovery", discover_all_project_icons())
        # Dev-only: re-scan the tips dir every 10 s and broadcast on change.
        # The task short-circuits to a no-op outside TWICC_DEBUG so this is a
        # zero-cost coroutine in production.
        tips_watcher_task = thread_lane_task("tips-watcher", start_tips_watcher_task(shutdown_event))
        help_watcher_task = thread_lane_task("help-watcher", start_help_watcher_task(shutdown_event))

        # CLI drop-request plumbing (cf. docs/archives/superpowers/specs/2026-05-17-cli-session-create-design.md)
        from twicc.heartbeat import heartbeat_loop
        from twicc.drop_requests_watcher import get_drop_requests_watcher

        heartbeat_task = thread_lane_task("heartbeat", heartbeat_loop())
        drop_watcher_task = thread_lane_task("drop-watcher", get_drop_requests_watcher().start())

        # TwiCC's own MCP server (/mcp): keeps the streamable-HTTP session manager
        # alive until shutdown. Disabled by TWICC_NO_MCP (the task returns early).
        from twicc.mcp.endpoint import start_mcp_task
        mcp_task = thread_lane_task("mcp-task", start_mcp_task(shutdown_event))

        # Per-session artifacts presence tracking (powers the session's Artifacts
        # tab). Filesystem-only, so it starts immediately like the drop watcher —
        # no dependency on the initial JSONL sync.
        from twicc.artifacts_watcher import get_artifacts_watcher
        artifacts_watcher_task = thread_lane_task("artifacts-watcher", get_artifacts_watcher().start())

        # Hybrid CLI sessions: adopt tmux survivors FIRST (their claude outlives
        # TwiCC restarts), then start the hook-events watcher — its boot scan
        # must find the adopted agents so a leftover PermissionRequest of a
        # still-pending prompt reaches them (events for long-gone sessions are
        # dropped harmlessly).
        from django.conf import settings
        from twicc.agent.registry import get_agent_manager_registry
        from twicc.core.enums import Provider
        from twicc.providers.claude_code.agent.hybrid.hooks_watcher import (
            get_hybrid_hooks_watcher,
        )

        # Hybrid CLI mode is gated behind TWICC_CLAUDE_HYBRID_ENABLED (default OFF).
        # While off, neither the boot adoption nor the hooks watcher run, and the
        # backend refuses to create or resume any hybrid session (see the guards in
        # the agent factory and the session-creation service).
        hybrid_hooks_watcher_task = None
        if settings.CLAUDE_HYBRID_ENABLED:
            try:
                await get_agent_manager_registry().get(Provider.CLAUDE_CODE).adopt_running_hybrid_sessions()
            except Exception:
                logger.exception("Hybrid boot adoption failed")
            hybrid_hooks_watcher_task = thread_lane_task("hybrid-hooks-watcher", get_hybrid_hooks_watcher().start())

        def handle_signal(signum, frame):
            logger.info("Received signal %s, initiating shutdown...", signum)
            request_shutdown()

        signal.signal(signal.SIGTERM, handle_signal)
        signal.signal(signal.SIGINT, handle_signal)

        # The WebSocket consumers no longer close the shared thread's connection
        # before each message: check it periodically instead. Created here, under
        # the shutdown sequence that stops it, whatever ends the server. A plain
        # task, not a thread lane: it checks the shared thread's own connection.
        from twicc.db_connections import check_shared_thread_connection
        shared_connection_check_task = None
        try:
            shared_connection_check_task = asyncio.create_task(check_shared_thread_connection(shutdown_event))
            await server.serve()
        finally:
            logger.info("Server shutdown initiated...")
            from twicc.agent.session_move_gate import shutdown as shutdown_move_gate
            shutdown_move_gate()

            from twicc.tts.native_sessions import registry as native_tts_registry
            await native_tts_registry.shutdown()

            # Finish cancellation of checks and provider pushes before provider or
            # database infrastructure is torn down.
            await _cancel_task(title_auto_task, "Automatic title task")
            stop_timeline_signal()
            stop_subagents_signal()
            await _cancel_task(logical_turn_cleanup_task, "Logical turn cleanup task")

            # Stop cross-provider tasks first. The price sync loop watches
            # ``shutdown_event`` directly (set above by the signal handler),
            # so we just wait for it to finish.
            logger.info("Stopping price sync task...")
            await _cancel_task(price_sync_task, "Price sync task")

            logger.info("Stopping quota warm-up task...")
            await _cancel_task(quota_wakeup_task, "Quota warm-up task")

            # Drain content maintenance before compute and writer teardown.
            # Directory cleanup disablement does not disable content maintenance.
            logger.info("Stopping content maintenance task...")
            await _cancel_task(content_maintenance_task, "Content maintenance task")
            await _cancel_task(peer_purge_task, "Peer attachment purge task")

            logger.info("Stopping tmux reaper task...")
            await _cancel_task(tmux_cleanup_task, "tmux reaper task")

            logger.info("Stopping upload cleanup task...")
            await _cancel_task(upload_cleanup_task, "Upload cleanup task")

            logger.info("Stopping composer attachments cleanup task...")
            await _cancel_task(composer_attachments_cleanup_task, "Composer attachments cleanup task")

            logger.info("Stopping token last-used flush task...")
            await _cancel_task(last_used_flush_task, "Token last-used flush task")

            logger.info("Stopping share view flush task...")
            await _cancel_task(share_view_flush_task, "Share view flush task")

            logger.info("Stopping artifact denial flush task...")
            await _cancel_task(denial_flush_task, "Artifact denial flush task")

            logger.info("Stopping telemetry task...")
            await _cancel_task(telemetry_task, "Telemetry task")

            logger.info("Stopping auto-resume task...")
            await _cancel_task(auto_resume_task, "Auto-resume task")

            logger.info("Stopping shared thread connection check...")
            if shared_connection_check_task is not None:
                await _cancel_task(shared_connection_check_task, "Shared thread connection check")

            logger.info("Stopping version check task...")
            stop_version_check_task()
            await _cancel_task(version_check_task, "Version check task")

            # One-shot; usually already finished — cancel covers an early shutdown.
            await _cancel_task(trust_backfill_task, "Trust backfill task")
            await _cancel_task(icon_discovery_task, "Project icon discovery task")

            # Tips watcher exits cleanly when shutdown_event fires (set above),
            # but we still cancel it explicitly to cover the no-op TWICC_DEBUG=
            # off path (coroutine already returned) and any awaited wait_for.
            logger.info("Stopping tips watcher task...")
            await _cancel_task(tips_watcher_task, "Tips watcher task")

            logger.info("Stopping help watcher task...")
            await _cancel_task(help_watcher_task, "Help watcher task")

            logger.info("Stopping heartbeat task...")
            await _cancel_task(heartbeat_task, "Heartbeat task")

            logger.info("Stopping drop-requests watcher task...")
            await _cancel_task(drop_watcher_task, "Drop-requests watcher task")

            logger.info("Stopping MCP server task...")
            await _cancel_task(mcp_task, "MCP server task")

            logger.info("Stopping artifacts watcher task...")
            await _cancel_task(artifacts_watcher_task, "Artifacts watcher task")

            # Only when the gated feature actually started it: a disabled feature
            # must leave no trace in the logs.
            if hybrid_hooks_watcher_task is not None:
                logger.info("Stopping hybrid-hooks watcher task...")
                await _cancel_task(hybrid_hooks_watcher_task, "Hybrid-hooks watcher task")

            # Stop the global search-indexing task(s) (if any ever started)
            # and the coordinator that gated them. Order matters: cancel the
            # coordinator first so it doesn't spawn a new search task after
            # we've already stopped the running ones. The active list covers
            # both the boot pass and any hot-toggle re-trigger queued behind
            # it on the run lock.
            await _cancel_task(search_orchestrator_task, "Search lifecycle coordinator")
            await _cancel_task(temporary_folders_startup_task, "Temporary folders startup pass")
            stop_search_index_task()
            active_indexing_tasks = get_active_indexing_tasks()
            if active_indexing_tasks:
                logger.info(
                    "Stopping search index task(s) (%d active)...",
                    len(active_indexing_tasks),
                )
                for idx, task in enumerate(active_indexing_tasks, start=1):
                    await _cancel_task(task, f"Search index task #{idx}")
            else:
                logger.info("Search index task was not started, skipping")

            # Then let every provider tear down its own tasks (in parallel).
            await _cancel_task(timeline_decision_task, "Semantic decision task")
            await orchestrators.shutdown_all()
            # No agent can end after this point; a decision may still hold the DB
            # write lock, so this runs before the DB writer stops.
            await temporary_folder_cleanup.cancel_all()
            # Every watcher on it has stopped: the providers' ones just above, the others before.
            from twicc.shared_file_watch import stop_shared_watch
            await stop_shared_watch()

            from twicc.core.services.timeline_boot import record_backend_ended_clean
            try:
                await record_backend_ended_clean()
            except Exception:
                logger.exception("Could not record the clean backend end")

            # Stop the DB writer. Done after every orchestrator has shut
            # down — their blocking shutdown() guarantees no producer thread or
            # subprocess is still alive, so nothing is left pushing onto the
            # shared queues.
            await inline_exports.stop()
            inline_exports = None
            await stop_db_writer()

            # Finally tear down the search index itself. Done after the
            # providers' watchers are stopped so no late write races us.
            logger.info("Shutting down search index...")
            await asyncio.to_thread(shutdown_search_index)

            logger.info("Server shutdown complete")
    finally:
        # Own partial coordinator startup and provider/configuration failures too.
        try:
            stop_timeline_signal()
            stop_subagents_signal()
            if not timeline_decision_task.done():
                await _cancel_task(timeline_decision_task, "Semantic decision task")
            if not logical_turn_cleanup_task.done():
                await _cancel_task(logical_turn_cleanup_task, "Logical turn cleanup task")
            if not data_backups_task.done():
                await _cancel_task(data_backups_task, "Data backups watcher")
            if auto_resume_task is not None and not auto_resume_task.done():
                await _cancel_task(auto_resume_task, "Auto-resume task")
            # A startup that failed after it started (hybrid adoption, ...) never reached the
            # normal shutdown above; after a normal shutdown this is a no-op.
            from twicc.shared_file_watch import stop_shared_watch
            await stop_shared_watch()
        finally:
            try:
                if not title_auto_task.done():
                    await _cancel_task(title_auto_task, "Automatic title task")
            finally:
                if inline_exports is not None:
                    await inline_exports.stop()


def _close_log_file_handlers() -> None:
    """Close the ``FileHandler``s of the file-logging loggers.

    A closed ``FileHandler`` (mode ``a``) reopens its path at the next record,
    so any stream opened before the log trim is dropped in favour of the
    trimmed file.
    """
    for name in ("twicc", "uvicorn"):
        for handler in logging.getLogger(name).handlers:
            if isinstance(handler, logging.FileHandler):
                handler.close()


def main():
    # Acquire the per-data-dir instance lock before doing anything that
    # touches state shared by every TwiCC process (DB migrations, Tantivy
    # writer, ports). The lock is a POSIX flock on <data_dir>/twicc.lock,
    # released automatically by the kernel on any kind of process death
    # (including SIGKILL or crash) — no stale-lock cleanup needed.
    instance_lock = InstanceLock(get_data_dir())
    try:
        instance_lock.acquire()
    except InstanceAlreadyRunning as exc:
        logger.error("%s", exc)
        sys.exit(1)

    try:
        # Trim backend.log to its retention window. Under the instance lock
        # (no other TwiCC process of this data dir appends to the file) and
        # before this process logs anything: the file handler is ``delay``ed
        # (settings.LOGGING) so no descriptor is open on the old inode yet;
        # closing the handlers afterwards makes sure of it — the next record
        # reopens the path, i.e. the new file.
        if log_trim_enabled():
            trim = trim_log_file(get_backend_log_path())
            _close_log_file_handlers()
            if trim.error:
                logger.warning("backend.log trim failed, file left as is: %s", trim.error)
            elif trim.trimmed:
                logger.info(
                    "Trimmed backend.log: dropped %.0f MB of entries before %s",
                    trim.dropped_bytes / 1_000_000, trim.cut_date,
                )

        # Back up the data dir root files as left on disk, before any backend
        # write to them (the first ones run in ``run_server()``: MCP password
        # enforcement, provider auto-enable, telemetry bootstrap, then the
        # legacy-key rewrite of the first settings read and the changelog
        # bookkeeping). After the log trim: the scan logs, which opens the
        # delayed file handler.
        from twicc.data_backups import scan_all
        scan_all()

        logger.info("TWICC starting...")
        logger.info("Environment loaded")
        # Provider homes: what the .env dropped (already printed to stderr by
        # ``cli.main()``; repeated here so it lands in backend.log), then one
        # line per resolved location. Validation already passed in ``cli.main()``.
        from twicc.provider_homes import describe_provider_homes, ensure_codex_home

        for warning in get_env_load_warnings():
            logger.warning("%s", warning)
        for line in describe_provider_homes():
            logger.info("%s", line)
        # Codex refuses to start on a missing CODEX_HOME; create a configured one.
        ensure_codex_home()

        from django.conf import settings
        logger.info("TwiCC launch prefix: %s", settings.TWICC_LAUNCH_PREFIX)

        # Capture the "first install ever" verdict BEFORE migrate: the signal
        # is the absence of the database file, and migrate creates it. Read
        # back anywhere in the process through ``paths.is_first_run()``.
        from twicc.paths import probe_first_run
        if probe_first_run():
            logger.info("First run in this data dir: no database yet")

        # Migrations auto
        run_migrations()
        logger.info("Migrations applied")

        # Backfill Project.worktree_of from strong filesystem signals. Must run
        # AFTER migrate (the column ships in a migration) and is idempotent —
        # only projects without a link are considered. Each newly-created link is
        # logged by the helper (via logger.info); see twicc.worktree_backfill.
        from twicc.worktree_backfill import backfill_worktree_links
        _, _wt_linked, _wt_unresolved = asyncio.run(backfill_worktree_links())
        if _wt_linked or _wt_unresolved:
            logger.info(
                "Worktree backfill: %d link(s) created, %d look like a worktree but unlinked",
                _wt_linked, len(_wt_unresolved),
            )

        # Each provider tracks CLI authentication state — established on client
        # connect, flipped to "not authenticated" by a real auth error, and
        # re-confirmed via the UI "Check again" button — and broadcasts it to
        # connected clients. Sending messages is disabled in the UI when the
        # owning provider is not authenticated.

        # Parse port
        port = os.environ.get("TWICC_PORT", "3500")
        try:
            port_int = int(port)
            if not (1 <= port_int <= 65535):
                raise ValueError()
        except ValueError:
            logger.error("Invalid port '%s'. Must be a number between 1 and 65535.", port)
            sys.exit(1)

        logger.info("Open http://localhost:%d in your browser.", port_int)
        logger.info("\nPress Ctrl+C to stop TwiCC.")

        # Now that the port is known, write the sidecar info file so a second
        # ``twicc`` invocation can show a helpful "Holder: PID X, port Y" line.
        instance_lock.write_info(port=port_int)

        # Remove the startup console handler -- from now on, only the file handler remains
        logging.getLogger("twicc").removeHandler(_startup_console)

        # Run async server (initial sync runs as an async task inside run_server)
        asyncio.run(run_server(port_int))
    finally:
        instance_lock.release()
