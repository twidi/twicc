"""
ASGI application configuration with WebSocket routing.

Provides HTTP and WebSocket protocol routing, with the UpdatesConsumer
handling real-time updates on the /ws/ endpoint. Also handles agent-related
messages for sending messages to agent sessions (any provider).
"""

import asyncio
import logging
import re
from collections import deque
from time import perf_counter
from datetime import datetime
from urllib.parse import parse_qs

from asgiref.sync import sync_to_async
from packaging.version import InvalidVersion, Version
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.layers import get_channel_layer
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.sessions import SessionMiddlewareStack
from django.conf import settings
from django.core.asgi import get_asgi_application
from django.urls import path
from django.utils import timezone

from twicc.core.ui_messages import ui_message_text
from twicc.db_connections import KeptConnectionConsumerMixin
from twicc.sync_diagnostics import log_slow
from twicc.thread_lanes import close_thread_lane, enter_thread_lane, open_thread_lane, thread_lane_task
from twicc.frontend_static import FrontendStaticFiles
from twicc.http_streams import DownloadCleanupMiddleware
from twicc.agent import AgentInfo, AgentState, serialize_agent_info
from twicc.auth.local_access import scope_remote_access_blocked
from twicc.auth.access import scope_allowed
from twicc.auth.session_auth import SESSION_AUTH_KEY, SESSION_FINGERPRINT_KEY
from twicc.agent.registry import get_agent_manager_registry
from twicc.agent_settings_presets import (
    RESERVED_PRESET_NAMES,
    read_agent_settings_presets,
    write_agent_settings_presets,
)
from twicc.core.enums import Provider
from twicc.projectless import PROJECTLESS_DISPLAY_NAME, is_projectless, is_projectless_root
from twicc.core.services.attachments import lifecycle as attachment_lifecycle
from twicc.core.services.attachments import planner as attachment_planner
from twicc.core.services.attachments.staging import AttachmentError
from twicc.core.services.attachments.target import resolve_existing_session_plan_target
from twicc.core.services.attachments.types import AttachmentRef
from twicc.core.services.projectless_folders import project_read_only_message
from twicc.core.services.session_creation import create_session_from_payload
from twicc.core.services.title_suggestion import requested_title_model, suggest_title
from twicc.agent import ephemeral as ephemeral_runs
from twicc.agent.exceptions import AgentStartError, SendDeliveryError, SessionUnavailableError
from twicc.core.session_availability import (
    SESSION_UNAVAILABLE,
    aensure_session_id_available,
    session_unavailable_reason,
    unavailable_message,
)
from twicc.agent import session_move_gate
from twicc.agent.send_lanes import wait_for_send_barrier
from twicc.share.consumer import ShareConsumer
from twicc.paths import is_first_run
from twicc.request_origin import UI_ORIGIN, origin_scope
from twicc.providers.claude_code.ws import ClaudeCodeWSHandler
from twicc.providers.codex.ws import CodexWSHandler
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.providers.state import (
    ProviderDisabledError,
    ensure_provider_running,
    is_provider_enabled,
)
from twicc.providers.helpers import (
    AGENT_SETTINGS_HIDDEN_FROM_FRONTEND,
    AgentSettings,
    agent_settings_kwargs_from_frontend_payload,
    get_provider_helpers,
    get_provider_helpers_registry,
)
from twicc.external_notifications import note_agent_state, notify_agent_event
from twicc.title_transcript import clip_message, has_title_content
from twicc.synced_settings import _settings_lock, prepare_settings_for_client, read_synced_settings, write_synced_settings
from twicc.workspaces import read_workspaces
from twicc.homes import read_homes_config, sanitize_homes_config
from twicc.layouts import read_layouts
from twicc.message_snippets import read_message_snippets_config, write_message_snippets_config
from twicc.tts.native_consumer import NativeTtsConsumer
from twicc.tts.config import read_tts_config, tts_client_payload, write_client_tts_config
from twicc.help_manifest import manifest_to_dict as help_manifest_to_dict
from twicc.seen_help import read_seen_help, write_seen_help
from twicc.seen_tips import read_seen_tips, write_seen_tips
from twicc.providers_status import acknowledge_incident, broadcast_providers_status, build_providers_status_message
from twicc.tips_manifest import manifest_to_dict
from twicc.terminal_config import read_terminal_config, write_terminal_config
from twicc.terminal import terminal_application
from twicc.websocket_transport import HeartbeatTransport

logger = logging.getLogger(__name__)

# WebSocket close code for authentication failure.
# 4000-4999 range is reserved for application use by the WebSocket spec.
WS_CLOSE_AUTH_FAILURE = 4001


def _exception_message(exception: Exception, fallback: str | None = None) -> str:
    """Keep a shared error's browser identity without changing its English text."""
    message = str(exception) if fallback is None else fallback
    descriptor = getattr(exception, "ui_message", None)
    if descriptor is None and exception.args:
        descriptor = getattr(exception.args[0], "ui_message", None)
    if descriptor is None:
        return message
    return ui_message_text(
        message, descriptor["key"], descriptor.get("params"), count=descriptor.get("count"),
    )


def _ws_ui_messages(content: dict) -> dict:
    """Publish shared message metadata at this browser transport boundary."""
    result = dict(content)
    for field in ("message", "error", "detail"):
        descriptor = getattr(content.get(field), "ui_message", None)
        if descriptor is not None:
            metadata_field = "detail_ui_message" if field == "detail" else "ui_message"
            result.setdefault(metadata_field, descriptor)
    if isinstance(content.get("errors"), list):
        result["errors"] = [_ws_ui_messages(error) if isinstance(error, dict) else error for error in content["errors"]]
    return result


def _apply_ui_stop(root_id: str, agent_id: str, ended_at: datetime):
    """Write the Stop-button ``ui_stopped`` row and run the stop step; ``(project_id, StopStepResult)``.

    ``None`` when the root row is gone (nothing to attach the row to).
    """
    from twicc.core.agent_runs import record_ui_stop
    from twicc.core.models import Session

    project_id = Session.objects.filter(id=root_id).values_list("project_id", flat=True).first()
    if project_id is None:
        return None
    return project_id, record_ui_stop(root_id, agent_id, ended_at)


@sync_to_async
def get_project_directory(project_id: str) -> str | None:
    """Get the directory for a project from the database.

    Returns None if project not found or has no directory set.
    """
    from twicc.core.models import Project

    try:
        project = Project.objects.get(id=project_id)
        return project.directory
    except Project.DoesNotExist:
        return None


@sync_to_async
def get_session_provider(session_id: str) -> str | None:
    """Return the session's provider, if the session exists."""
    from twicc.core.models import Session

    return Session.objects.filter(id=session_id).values_list("provider", flat=True).first()


@sync_to_async
def get_session_provider_and_project_id(session_id: str) -> tuple[str, str] | None:
    """Read the session's provider and project together at send admission."""
    from twicc.core.models import Session

    return Session.objects.filter(id=session_id).values_list("provider", "project_id").first()


@sync_to_async
def get_session_projectless_folder(session_id: str) -> str | None:
    """Return the session folder of a projectless session (``None`` when it has none)."""
    from twicc.core.models import Session

    return Session.objects.filter(id=session_id).values_list("projectless_folder", flat=True).first()


def _without_projectless(workspace):
    """Return a workspace definition without the projectless project in its ``projectIds``."""
    if not isinstance(workspace, dict):
        return workspace
    project_ids = workspace.get("projectIds")
    if not isinstance(project_ids, list) or not any(is_projectless(pid) for pid in project_ids):
        return workspace
    return {**workspace, "projectIds": [pid for pid in project_ids if not is_projectless(pid)]}


def get_session_project_id(session_id: str) -> str | None:
    """Return the project that owns the session, if the session exists."""
    from twicc.core.models import Session

    return Session.objects.filter(id=session_id).values_list("project_id", flat=True).first()


def _get_project_display_name(project) -> str:
    """Compute a human-readable display name for a project.

    Mirrors the frontend logic in getProjectDisplayName (stores/data.js):
    1. User-defined name (project.name) takes priority
    2. Last component of the directory path
    3. Last component of the project ID (after dashes)

    The projectless project always shows its fixed English name: it has no
    directory, and its ``name`` column is never used.
    """
    if is_projectless(project.id):
        return PROJECTLESS_DISPLAY_NAME
    if project.name:
        return project.name
    if project.directory:
        parts = project.directory.rstrip("/").split("/")
        return parts[-1] if parts[-1] else project.directory
    parts = project.id.split("-")
    return parts[-1] if parts[-1] else project.id


@sync_to_async
def get_session_and_project_display(
    session_id: str, project_id: str
) -> tuple[str | None, str | None, str | None]:
    """Get session title and project display names from the database.

    Uses select_related to fetch session + project (and the project's main
    repository, when the project is a git worktree) in a single query. Falls
    back to a separate Project query if the session doesn't exist.

    Returns:
        (session_title, project_display_name, parent_project_display_name) —
        any may be None if not found. The parent name is set only when the
        project is a git worktree (``worktree_of``).
    """
    from twicc.core.models import Project, Session

    session_title = None
    project = None

    try:
        session = Session.objects.select_related("project", "project__worktree_of").get(id=session_id)
        session_title = session.title
        project = session.project
    except Session.DoesNotExist:
        # Session not in DB yet (e.g. just created) — try project alone
        try:
            project = Project.objects.select_related("worktree_of").get(id=project_id)
        except Project.DoesNotExist:
            project = None

    project_name = _get_project_display_name(project) if project else None
    parent_name = (
        _get_project_display_name(project.worktree_of)
        if project and project.worktree_of_id
        else None
    )

    return session_title, project_name, parent_name


@sync_to_async
def get_bulk_session_and_project_display(
    process_infos: list[dict],
) -> dict[str, tuple[str | None, str | None, str | None]]:
    """Batch-fetch session titles and project display names for multiple processes.

    Args:
        process_infos: List of serialized process info dicts (with session_id and project_id).

    Returns:
        Dict mapping session_id → (session_title, project_display_name,
        parent_project_display_name). The parent name is set only when the
        project is a git worktree (``worktree_of``).
    """
    from twicc.core.models import Project, Session

    session_ids = [p["session_id"] for p in process_infos]
    project_ids = list({p["project_id"] for p in process_infos})

    # Batch fetch sessions with their projects (and each project's main repo,
    # when it is a worktree)
    sessions_by_id = {
        s.id: s
        for s in Session.objects.select_related("project", "project__worktree_of").filter(id__in=session_ids)
    }

    # Batch fetch projects (for sessions not yet in DB)
    projects_by_id = {
        p.id: p
        for p in Project.objects.select_related("worktree_of").filter(id__in=project_ids)
    }

    def _project_names(project) -> tuple[str | None, str | None]:
        """(display_name, parent_display_name) for a project, or (None, None)."""
        if not project:
            return None, None
        parent = _get_project_display_name(project.worktree_of) if project.worktree_of_id else None
        return _get_project_display_name(project), parent

    result = {}
    for p in process_infos:
        sid = p["session_id"]
        pid = p["project_id"]
        session = sessions_by_id.get(sid)
        if session:
            name, parent = _project_names(session.project)
            result[sid] = (session.title, name, parent)
        else:
            name, parent = _project_names(projects_by_id.get(pid))
            result[sid] = (None, name, parent)

    return result


def _visible_active_agents(registry) -> list[AgentInfo]:
    """The active agents the interface shows: every one but the agent-created ephemeral runs."""
    return [info for info in registry.get_active_agents() if not (info.extra and info.extra.get("agent_created"))]


async def broadcast_process_state(info: AgentInfo, *, resync: bool = False) -> None:
    """Broadcast a process state change to all connected clients.

    This is the callback registered with the agent manager to handle
    state change notifications.

    ``resync`` re-states a live agent's current state that is NOT a
    transition — a session made visible again mid-run, whose state the
    clients dropped when it was hidden. The message carries ``resync: true``
    so the frontend restores the state without any notification, and the
    external notifications only move their baseline.
    """
    if info.extra and info.extra.get("agent_created"):
        # The interface does not show an ephemeral run created by an agent (CLI or MCP).
        return
    if info.extra and info.extra.get("ephemeral"):
        message = serialize_agent_info(info)
        message["type"] = "process_state"
        message["mute_on_user_turn"] = False
        await get_channel_layer().group_send("updates", {"type": "broadcast", "data": message})
        return

    # Root work can resume while the enrichment below awaits the database.
    # Keep the same identity/revision guard used by completion publication.
    completion_agent = None
    if info.state == AgentState.USER_TURN:
        manager = get_agent_manager_registry().get(info.provider)
        completion_agent = manager.get_live_agent(info.session_id)
        if completion_agent is not None:
            completion_guard = manager._completion_lifecycle_guard(completion_agent)

    # Hidden sessions never produce a process_state event. This is the
    # broadcast that drives toast / sound / browser notifications on the
    # frontend (via notifyProcessStateChange) and hydrates the
    # "active processes" cross-filter; a hidden session must produce
    # none of those even mid-flight. A session created hidden is hidden
    # before its row exists too (the flag waits in the pending attributes).
    from twicc.core.spawn_ancestors import get_spawn_ancestors
    from twicc.pending_session_attributes import read_session_visibility_flags
    flags = await sync_to_async(read_session_visibility_flags)(info.session_id)
    if flags.hidden:
        return
    mute_on_user_turn = flags.mute_on_user_turn

    channel_layer = get_channel_layer()
    message = serialize_agent_info(info)
    message["type"] = "process_state"
    message["mute_on_user_turn"] = mute_on_user_turn is True
    if resync:
        message["resync"] = True
    # Who spawned this session, up to the spawn root: lets the frontend tell
    # which live processes sit under a given session (Orchestration tab).
    spawn_ancestors = await sync_to_async(get_spawn_ancestors)(info.session_id)
    if spawn_ancestors:
        message["spawn_ancestors"] = list(spawn_ancestors)

    # Let the provider attach any state it owns (e.g. Claude Code's
    # ``active_crons``). Each provider routes its own keys via its helper.
    await get_provider_helpers(info.provider).enrich_agent_state(message, info.session_id)

    # Enrich with human-readable session title and project name
    # so the frontend can display notifications without needing
    # session data in its local store.
    session_title, project_name, project_parent_name = await get_session_and_project_display(
        info.session_id, info.project_id
    )
    if session_title is not None:
        message["session_title"] = session_title
    if project_name is not None:
        message["project_name"] = project_name
    if project_parent_name is not None:
        message["project_parent_name"] = project_parent_name

    # The awaits above leave a window for a hide to land (its ``session_removed``
    # would then precede this frame, and the client would re-create a state
    # nothing could tell is hidden): look once more, right before sending.
    if (await sync_to_async(read_session_visibility_flags)(info.session_id)).hidden:
        return

    if completion_agent is not None and not manager._completion_lifecycle_is_current(
        completion_agent, completion_guard,
    ):
        return

    # External notifications (Apprise) mirror the browser notifications this
    # broadcast drives in the frontend; the hook sits after the hidden-session
    # early-return so hidden sessions never notify. Fire-and-forget inside.
    # A resync is no event: only the baseline moves.
    if resync:
        note_agent_state(info)
    else:
        notify_agent_event(
            info,
            session_title,
            project_name,
            project_parent_name,
            mute_on_user_turn is True,
        )

    await channel_layer.group_send(
        "updates",
        {
            "type": "broadcast",
            "data": message,
        },
    )


# Version constants for changelog migration.
# These represent the versions before we introduced each tracking field,
# used to bootstrap the values for users upgrading from older releases.
VERSION_BEFORE_LAST_CHANGELOG_VERSION_SEEN = "1.2.1"
VERSION_BEFORE_PREVIOUS_LAST_CHANGELOG_VERSION_SEEN = "1.3.0"


def _resolve_changelog_versions() -> tuple[str, str, bool]:
    """Resolve changelog tracking versions and determine if forced changelog should be shown.

    Normalizes ``lastChangelogVersionSeen`` and ``previousLastChangelogVersionSeen`` in
    settings.json, handles migration from older installs, and detects upgrades.

    Both keys absent means one of two things, and they need opposite answers: a
    first install (announce nothing) or an install from ≤ 1.2.1, before the keys
    existed (announce everything since). ``paths.is_first_run()`` tells them
    apart — the launch-time absence of the database. Nothing in settings.json
    can: the file always reads back non-empty (``SYNCED_SETTINGS_DEFAULTS`` is
    merged in), and ``disabledProviders`` post-dates 1.2.1, so a genuine 1.2.1
    upgrader lacks it too.

    Returns:
        A tuple of (previous_last_changelog_version_seen, last_changelog_version_seen, show_forced).
        ``show_forced`` is True when the user should be presented with the changelog dialog.
    """
    with _settings_lock:
        all_settings = read_synced_settings()
        last = all_settings.get("lastChangelogVersionSeen")
        previous = all_settings.get("previousLastChangelogVersionSeen")

        # --- Step 1: Normalize / initialize the two variables ---

        if last is None and previous is None:
            if is_first_run():
                # First install ever → nothing happened before this version.
                last = settings.APP_VERSION
                previous = settings.APP_VERSION
            else:
                # Existing install with no changelog tracking → user was on ≤ 1.2.1
                last = VERSION_BEFORE_LAST_CHANGELOG_VERSION_SEEN
                previous = VERSION_BEFORE_LAST_CHANGELOG_VERSION_SEEN
        elif last is not None and previous is None:
            # last exists but no previous → user was on 1.3.0 (first version with lastChangelogVersionSeen)
            previous = VERSION_BEFORE_PREVIOUS_LAST_CHANGELOG_VERSION_SEEN
        elif previous is not None and last is None:
            # Bad manual edit → force last = previous
            last = previous

        # --- Step 2: Update previous based on upgrade detection ---

        if last == previous:
            # Historical / first-install case → no change to previous
            pass
        elif last == settings.APP_VERSION:
            # No upgrade → no change to previous
            pass
        else:
            # New upgrade: previous != last AND last != currentVersion
            previous = last

        # --- Persist (only if values actually changed) ---

        if last != all_settings.get("lastChangelogVersionSeen") or previous != all_settings.get("previousLastChangelogVersionSeen"):
            all_settings["lastChangelogVersionSeen"] = last
            all_settings["previousLastChangelogVersionSeen"] = previous
            all_settings["_version"] = all_settings.get("_version", 0) + 1
            write_synced_settings(all_settings)

    # --- Determine if forced show is needed ---

    show_forced = False
    try:
        if Version(settings.APP_VERSION) > Version(last):
            show_forced = True
    except InvalidVersion:
        pass

    return previous, last, show_forced


# Detached background tasks spawned from the WS consumer (sends, and agent stops,
# which hold the manager grace window for up to ~30s in ``interrupt_or_kill``).
# Awaiting such an operation inline in ``receive_json`` would freeze the consumer:
# Channels dispatches a connection's events serially (``await_many_dispatch``), so
# a blocked handler stalls that connection's other business frames and its
# outgoing broadcasts until the operation returns, and the transport stops reading
# once ``MAX_QUEUED_EVENTS`` events are queued. (Heartbeat pings are answered
# earlier, by ``websocket_transport.HeartbeatTransport``, so they keep flowing.)
# Running detached keeps the receive loop free.
#
# The set lives at module scope, not on the consumer, on purpose: a stop or an
# admitted send must run to completion even if the spawning connection goes away
# first (connection cleanup never cancels these tasks). asyncio keeps only a weak
# reference to a running task, so without a strong ref here the GC could destroy
# one mid-flight.
#
# Each operation runs in its own thread lane (``ws-detached:<label>``), closed
# when it ends: it outlives the connection's ``ws`` lane, and its sync calls must
# not queue behind the connection's handlers (thread-lanes design §4.2).
_DETACHED_TASKS: set[asyncio.Task] = set()


def _spawn_detached(coro, *, label: str) -> asyncio.Task:
    """Run ``coro`` detached from the consumer's serial receive loop, in its own thread lane.

    Keeps a strong reference until completion and logs any exception (a bare
    ``create_task`` would let both the reference and the error escape silently).
    """
    task = thread_lane_task(f"ws-detached:{label}", coro)
    _DETACHED_TASKS.add(task)

    def _on_done(t: asyncio.Task) -> None:
        _DETACHED_TASKS.discard(t)
        if not t.cancelled() and (exc := t.exception()) is not None:
            logger.error("Detached WS task %s failed", label, exc_info=exc)

    task.add_done_callback(_on_done)
    return task


class WSConsumer(KeptConnectionConsumerMixin, AsyncJsonWebsocketConsumer):
    """
    WebSocket consumer for broadcasting real-time updates.

    All connected clients join the "updates" group and receive broadcasts
    about project, session, session item changes, and process state changes.

    Handles incoming messages:
    - ping: heartbeat, responds with pong
    - send_message: send a message to an agent session

    Provider-specific inbound messages use a ``"<provider_key>:<action>"``
    type prefix (e.g. ``claude_code:pending_request_response``) and are
    routed to the matching handler in ``_provider_handlers``. Each
    connection instantiates its own handler instances, with this consumer
    passed in so handlers can call ``send_json``, access the channel
    layer, etc.
    """

    PROVIDER_HANDLERS: dict[Provider, type] = {
        Provider.CLAUDE_CODE: ClaudeCodeWSHandler,
        Provider.CODEX: CodexWSHandler,
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._move_socket = None
        self._browser_sender = None
        self._move_send_notices = deque()
        self._move_send_writer = None
        self._provider_handlers: dict[Provider, object] = {
            key: cls(self) for key, cls in self.PROVIDER_HANDLERS.items()
        }

    async def __call__(self, scope, receive, send):
        self._heartbeat_transport = HeartbeatTransport(receive, send, self.encode_json)
        self._connection_cleanup_task = None
        consumer_call = super().__call__

        async def application(transport_receive, transport_send):
            try:
                await consumer_call(scope, transport_receive, transport_send)
            finally:
                await self._cleanup_connection()

        await self._heartbeat_transport.run(application)

    async def _cleanup_connection(self) -> None:
        """Remove group membership once, including partial connect and cancellation."""
        if self._move_socket is not None:
            self._move_socket.close()
            self._move_socket = None
        transport = getattr(self, "_heartbeat_transport", None)
        if transport is not None:
            transport.disable_heartbeat()
        layer = getattr(self, "channel_layer", None)
        channel_name = getattr(self, "channel_name", None)
        if layer is None or channel_name is None:
            return
        task = getattr(self, "_connection_cleanup_task", None)
        if task is None:
            task = self._connection_cleanup_task = asyncio.create_task(
                layer.group_discard("updates", channel_name), name="websocket-group-cleanup",
            )
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        task.result()
        if cancelled:
            raise asyncio.CancelledError

    async def connect(self):
        """Accept connection, add to updates group, and send active processes.

        If password protection is enabled, rejects unauthenticated WebSocket
        connections. The session is populated by SessionMiddlewareStack from
        the browser's session cookie (sent during the HTTP upgrade handshake).

        Supports an optional ``subscribe`` query parameter to filter outgoing
        messages by type. Example: ``?subscribe=process_state,active_processes``
        When set, only messages whose ``type`` matches the list are sent.
        When absent, all messages are sent (backward compatible).
        """
        handshake_started = perf_counter()
        # Unprotected instance (no password): refuse non-local connections —
        # there's nothing to authenticate against. No-op when a password is
        # configured or the operator opted out (see twicc.auth.local_access).
        if scope_remote_access_blocked(self.scope):
            logger.warning("WebSocket connection rejected: remote access requires a password")
            await self.accept()
            await self.send_json({"type": "auth_failure"})
            await self.close(code=WS_CLOSE_AUTH_FAILURE)
            return

        # Check authentication if password protection is enabled.
        # A session bound to an older password hash (rotated since login)
        # is rejected the same way as an unauthenticated one.
        if settings.TWICC_PASSWORD_HASH:
            session = self.scope.get("session", {})
            # Session.get() triggers a synchronous DB load, so we must
            # wrap it with sync_to_async in this async consumer.
            session_auth, session_fp = await sync_to_async(
                lambda: (session.get(SESSION_AUTH_KEY), session.get(SESSION_FINGERPRINT_KEY))
            )()
            if not scope_allowed(self.scope, session_auth, session_fp):
                logger.warning("WebSocket connection rejected: not authenticated")
                # Accept first so we can send a message and a close code.
                # Closing before accept causes the close code to be lost
                # (the WebSocket handshake is never completed).
                await self.accept()
                # Send an auth_failure message as a fallback: some proxies
                # (notably Vite's dev proxy via node-http-proxy) may strip
                # the WebSocket close code, delivering 1006 instead of 4001.
                # The client handles both the message and the close code.
                await self.send_json({"type": "auth_failure"})
                await self.close(code=WS_CLOSE_AUTH_FAILURE)
                return

        # Parse optional subscribe filter from query string
        query_string = self.scope.get("query_string", b"").decode()
        params = parse_qs(query_string)
        subscribe_values = params.get("subscribe")
        if subscribe_values:
            # parse_qs returns a list of values; split each on comma and flatten
            self._subscribe_filter: set[str] | None = {
                t for value in subscribe_values for t in value.split(",") if t
            }
        else:
            self._subscribe_filter = None

        await self.channel_layer.group_add("updates", self.channel_name)
        await self.accept()
        if self._subscribe_filter is None:
            from twicc.core.services.session_move_socket import MoveSocket
            self._move_socket = MoveSocket(self.send_json)
        self._heartbeat_transport.enable_heartbeat()
        log_slow('websocket_handshake', (perf_counter() - handshake_started) * 1000,
                 threshold_ms=1000, connection=id(self))

        # Send server version to the client (used for auto-reload on version change)
        if self._should_send("server_version"):
            msg = {"type": "server_version", "version": settings.APP_VERSION}
            previous, last, show_forced = await sync_to_async(_resolve_changelog_versions)()
            msg["previous_last_changelog_version_seen"] = previous
            msg["last_changelog_version_seen"] = last
            if show_forced:
                msg["show_changelog_for_version"] = settings.APP_VERSION
            await self.send_json(msg)

        # Set up broadcast callback on every provider's agent manager
        # (idempotent, safe to call multiple times)
        registry = get_agent_manager_registry()
        registry.set_broadcast_callback(broadcast_process_state)

        # Hidden sessions. Read once for the two consumers below: filtering the
        # active-process list, and telling the client which rows to drop.
        hidden_session_ids: set[str] = set()
        if self._should_send("active_processes") or self._should_send("hidden_sessions"):
            from twicc.core.models import Session
            hidden_session_ids = await sync_to_async(
                lambda: set(Session.objects.filter(hidden=True).values_list("id", flat=True))
            )()

        # Send current active processes to the connecting client,
        # enriched with session titles, project names, and active crons.
        if self._should_send("active_processes"):
            from twicc.core.spawn_ancestors import get_spawn_ancestors
            from twicc.pending_session_attributes import is_pending_hidden

            def is_hidden(session_id: str) -> bool:
                # A session created hidden has no row yet: its flag is pending.
                return session_id in hidden_session_ids or is_pending_hidden(session_id)

            processes = _visible_active_agents(registry)
            serialized = [serialize_agent_info(p) for p in processes if not is_hidden(p.session_id)]
            if serialized:
                display_info = await get_bulk_session_and_project_display(serialized)
                for proc in serialized:
                    session_title, project_name, project_parent_name = display_info.get(
                        proc["session_id"], (None, None, None)
                    )
                    if session_title is not None:
                        proc["session_title"] = session_title
                    if project_name is not None:
                        proc["project_name"] = project_name
                    if project_parent_name is not None:
                        proc["project_parent_name"] = project_parent_name
                    # Let the provider attach any state it owns
                    if not proc.get("extra", {}).get("ephemeral"):
                        await get_provider_helpers(
                            Provider(proc["provider"])
                        ).enrich_agent_state(proc, proc["session_id"])
            enriched = {proc["session_id"]: proc for proc in serialized}
            starting = ephemeral_runs.pending_snapshot()

            def final_snapshot(infos):
                # The hidden cut is re-done here, in one sync call: during the
                # awaits above, a session may have been hidden, or a session
                # created hidden may have got its row. read_hidden_session_ids
                # reads rows and pending entries in an order that cannot miss
                # both while the watcher creates a row.
                from twicc.pending_session_attributes import read_hidden_session_ids

                hidden_now = read_hidden_session_ids(info.session_id for info in infos)
                kept = [info for info in infos if info.session_id not in hidden_now]
                # Same field as the process_state broadcast (Orchestration tab).
                ancestors = {
                    info.session_id: get_spawn_ancestors(info.session_id)
                    for info in kept
                    if not (info.extra and info.extra.get("ephemeral"))
                }
                return kept, ancestors

            current, spawn_ancestors_by_id = await sync_to_async(final_snapshot)(_visible_active_agents(registry))
            serialized = []
            for info in current:
                proc = serialize_agent_info(info)
                old = enriched.get(info.session_id, {})
                for key in ("session_title", "project_name", "project_parent_name", "active_crons"):
                    if key in old:
                        proc[key] = old[key]
                if spawn_ancestors_by_id.get(info.session_id):
                    proc["spawn_ancestors"] = list(spawn_ancestors_by_id[info.session_id])
                serialized.append(proc)
            await self.send_json({
                "type": "active_processes", "processes": serialized,
                "ephemeral_starting": starting,
            })

        # Tell the client which sessions it must drop.
        #
        # Hiding a session emits one ``session_removed`` frame and nothing else
        # ever again: the archive broadcast, the process states and the watcher
        # all fall silent for a hidden session, and no REST listing returns one.
        # So a client that missed that single frame — a full WebSocket queue, a
        # dropped connection — keeps the row forever. Reconciliation cannot help
        # either: it merges what the API returns and never removes what it
        # omits, and "absent from a listing" means a dozen things besides
        # hidden (a subagent, a draft, a session with no user message yet, the
        # next page…).
        #
        # Stating the fact positively removes all of that reasoning: these are
        # hidden, drop them. Sent on every connect, so a reload or any
        # reconnection heals the row.
        if self._should_send("hidden_sessions"):
            await self.send_json(
                {
                    "type": "hidden_sessions",
                    "session_ids": sorted(hidden_session_ids),
                }
            )

        # Send synced settings to the connecting client
        if self._should_send("synced_settings_updated"):
            raw_settings = await sync_to_async(read_synced_settings)()
            clean_settings, version = prepare_settings_for_client(raw_settings)
            from twicc.telemetry.activity import client_epoch
            epoch = await sync_to_async(client_epoch)()
            await self.send_json({"type": "synced_settings_updated", "settings": clean_settings, "version": version,
                                  "telemetry_epoch": epoch})

        # Send agent settings presets for every registered provider (cross-provider:
        # the on-disk format is identical, only the file path differs per provider).
        # Necessary on every WS connect — including reconnects after the initial
        # /api/bootstrap/ — so the client store stays in sync without re-fetching
        # the bootstrap payload.
        if self._should_send("agent_settings_presets_updated"):
            # The registry is not a dict — it exposes get/items/values, no keys().
            for provider, _ in get_provider_helpers_registry().items():  # noqa: PERF102
                presets = await sync_to_async(read_agent_settings_presets)(provider)
                await self.send_json({
                    "type": "agent_settings_presets_updated",
                    "provider": provider.value,
                    "config": presets,
                })

        if self._should_send("terminal_config_updated"):
            terminal_config = await sync_to_async(read_terminal_config)()
            await self.send_json({"type": "terminal_config_updated", "config": terminal_config})

        if self._should_send("message_snippets_updated"):
            message_snippets = await sync_to_async(read_message_snippets_config)()
            await self.send_json({"type": "message_snippets_updated", "config": message_snippets})

        if self._should_send("tts_config_updated"):
            tts_config = await sync_to_async(read_tts_config)()
            await self.send_json({"type": "tts_config_updated", **tts_client_payload(tts_config)})

        if self._should_send("workspaces_updated"):
            workspaces = await sync_to_async(read_workspaces)()
            await self.send_json({"type": "workspaces_updated", "workspaces": workspaces.get("workspaces", [])})

        if self._should_send("layouts_updated"):
            layouts = await sync_to_async(read_layouts)()
            await self.send_json({"type": "layouts_updated", "layouts": layouts.get("layouts", [])})

        if self._should_send("homes_updated"):
            homes_config = await sync_to_async(read_homes_config)()
            await self.send_json({"type": "homes_updated", "config": homes_config})

        # Re-push the full artifact-bookmark set on every WS connect (including
        # reconnects) so the client store stays in sync without re-fetching, the
        # same way workspaces/settings/presets do above. Bookmarks are a small
        # global set, so a full snapshot is cheap and the client replaces its dict
        # wholesale — catching creations/edits/removals missed while disconnected
        # (the incremental artifact_bookmark_updated/_removed events cover the
        # connected case). Larger, per-project data (sessions/items) is handled by
        # client-side reconciliation instead.
        if self._should_send("artifact_bookmarks_updated"):
            from twicc.core.models import ArtifactBookmark
            from twicc.core.serializers import serialize_artifact_bookmark
            artifact_bookmarks = await sync_to_async(list)(ArtifactBookmark.objects.all())
            await self.send_json({
                "type": "artifact_bookmarks_updated",
                "bookmarks": [serialize_artifact_bookmark(b) for b in artifact_bookmarks],
            })

        if self._should_send("shares_updated"):
            from twicc.core.models import Share
            from twicc.core.serializers import serialize_share
            shares = await sync_to_async(list)(
                Share.objects.select_related(
                    "session", "artifact_bookmark", "created_by_session",
                ).all()
            )
            await self.send_json({
                "type": "shares_updated",
                "shares": [serialize_share(s) for s in shares],
            })

        if self._should_send("peers_updated"):
            from twicc.core.models import Peer
            from twicc.core.serializers import serialize_peer
            peers = await sync_to_async(list)(Peer.objects.all())
            await self.send_json({
                "type": "peers_updated",
                "peers": [serialize_peer(p) for p in peers],
            })

        if self._should_send("peer_messages_updated"):
            from twicc.core.models import PeerMessage, PeerMessageDirection, PeerMessageStatus, PeerState
            from twicc.core.serializers import serialize_peer_message
            from twicc.core.services.peer_messages import peer_message_projects_map, peer_message_summary_queryset

            def _peer_messages_snapshot():
                # The serializer reads each message's local session titles: one
                # JOIN, not one query per row. `replies` (the "answered by"
                # line) is one extra query for the whole snapshot.
                rows = peer_message_summary_queryset(
                    PeerMessage.objects.exclude(peer__state=PeerState.REVOKED),
                )
                pending = list(rows.filter(
                    direction=PeerMessageDirection.IN, status=PeerMessageStatus.PENDING,
                ))
                recent = list(rows.exclude(
                    direction=PeerMessageDirection.IN, status=PeerMessageStatus.PENDING,
                )[:50])
                # Each row's effective project may be inherited from a
                # thread row outside this page: resolved over every row.
                return pending + recent, peer_message_projects_map(rows)

            peer_messages, projects = await sync_to_async(_peer_messages_snapshot)()
            await self.send_json({
                "type": "peer_messages_updated",
                "messages": [
                    serialize_peer_message(m, effective_project=projects.get(m.pk), include_ui_messages=True) for m in peer_messages
                ],
            })

        if self._should_send("tips_manifest_pushed"):
            await self.send_json({
                "type": "tips_manifest_pushed",
                "manifest": manifest_to_dict(),
            })

        if self._should_send("seen_tips_updated"):
            seen_tips = await sync_to_async(read_seen_tips)()
            await self.send_json({"type": "seen_tips_updated", "seen_tips": seen_tips})

        # Upstream status of every provider (current status, incident,
        # acknowledgment) — the whole file, every connect and reconnect. The
        # client derives the status toasts from it alone; disabled providers
        # are filtered on the client side, which knows the enabled set.
        if self._should_send("providers_status_updated"):
            await self.send_json(await sync_to_async(build_providers_status_message)())

        if self._should_send("help_manifest_pushed"):
            await self.send_json({
                "type": "help_manifest_pushed",
                "manifest": help_manifest_to_dict(),
            })

        if self._should_send("seen_help_updated"):
            seen_help = await sync_to_async(read_seen_help)()
            await self.send_json({"type": "seen_help_updated", "seen_help": seen_help})

        # Send current startup progress (if any phase is still active)
        if self._should_send("startup_progress"):
            from twicc.startup_progress import get_startup_progress
            for progress_msg in get_startup_progress():
                await self.send_json(progress_msg)

        # Send update available notification if a newer version is known
        if self._should_send("update_available"):
            from twicc.version_check_task import get_update_available_message
            update_msg = get_update_available_message()
            if update_msg:
                await self.send_json(update_msg)

        # Provider-specific on-connect messages (e.g. claude_code:auth_updated,
        # claude_code:settings_presets_updated).
        # Each handler yields fully-formed messages with their type already prefixed.
        # Disabled providers are skipped: their orchestrator isn't running, so any
        # state we'd push (auth, usage, statuspage) is either stale or about to
        # be computed inline (e.g. ``codex login status``) for nothing.
        for provider, handler in self._provider_handlers.items():
            if not is_provider_enabled(provider):
                continue
            async for msg in handler.get_connect_messages():
                if self._should_send(msg.get("type", "")):
                    await self.send_json(msg)

    async def disconnect(self, close_code):
        """Remove from the updates group on disconnect."""
        await self._cleanup_connection()

    async def receive_json(self, content, **kwargs):
        """Handle one client frame with the web UI origin held (design 2026-10-14, sections 5-6).

        The scope covers the whole dispatch. Detached tasks the handlers spawn (sends, stops, title
        suggestions) are created inside it, so they inherit the origin; the carrier is restored when
        the frame is done.
        """
        with origin_scope(UI_ORIGIN):
            await self._receive_frame(content, **kwargs)

    async def _receive_frame(self, content, **kwargs):
        """Handle incoming messages from clients.

        Provider-specific message types use a ``"<provider_key>:<action>"``
        prefix (e.g. ``claude_code:pending_request_response``) and are
        routed to the matching provider handler.

        Supported message types:
        - ping: heartbeat, responds with pong
        - presence: human-presence heartbeat (gates away-only external notifications)
        - send_message: send a message to an agent session (creates new or resumes existing)
        - kill_process: kill a running agent process
        - stop_subagent: gracefully stop a running subagent (Task)
        - interrupt_session: interrupt the current turn, keeping the session alive
        - suggest_title: request a title suggestion for a session
        - update_synced_settings: update synced settings and broadcast to all clients
        - update_homes: replace the home-pages configuration and broadcast it to all clients
        - session_viewed: mark a session as viewed by the user (updates last_viewed_at)
        - mark_session_read_state: explicitly mark a session as read or unread
        - list_terminals: list active tmux terminal indices for a terminal context
        - kill_terminal: kill a secondary terminal's tmux session and broadcast
        - validate_usage_dump_path: validate a usage dump file path (write mode) and return result
        - validate_tmux_config_path: validate a tmux config file path and return result
        - get_telemetry_payload: return the last-sent telemetry payload, or a live preview
        - reset_telemetry_instance_id: rotate the anonymous telemetry instance id
        - changelog_seen: acknowledge that the user has seen the changelog for a version
        """
        msg_type = content.get("type")

        if msg_type == "ping":
            await self.send_json({"type": "pong"})

        elif msg_type == "resume_browser_sends":
            if self._move_socket is None:
                return
            # A fresh page chooses its own proof. Only that page keeps it across
            # reconnects. Never include it in a URL, a broadcast or a move result.
            sender = content.get("sender")
            if self._browser_sender is None and isinstance(sender, str) and re.fullmatch(r"[a-f0-9]{32}", sender):
                self._browser_sender = sender
                sends = session_move_gate.resume_browser_sends(sender, self._notify_move_send_retained, self.send_json)
                await self.send_json({"type": "browser_sends_resumed", "sends": sends})

        elif isinstance(msg_type, str) and msg_type.startswith("session_move_"):
            if self._move_socket is not None:
                await self._move_socket.handle(content)

        elif msg_type == "telemetry_activity":
            from twicc.telemetry.activity import record_report
            await sync_to_async(record_report)(content)

        elif msg_type == "presence":
            # Lightweight human-presence heartbeat (no reply). Gates "away-only"
            # external notifications so they aren't pushed while the user is at a
            # TwiCC client (see twicc.presence), and wakes the paused usage sync
            # loops so quota data refreshes promptly when the user comes back.
            from twicc.presence import touch
            from twicc.usage_task import note_activity
            touch(content.get("device_class"), content.get("client_kind"), self.channel_name)
            note_activity()

        elif msg_type == "send_message":
            await self._handle_send_message(content)

        elif msg_type == "codex_dismiss_async_question":
            await self._provider_handlers[Provider.CODEX].dispatch("dismiss_async_question", content)

        elif msg_type == "kill_process":
            await self._handle_kill_process(content)

        elif msg_type == "set_session_hybrid":
            await self._handle_set_session_hybrid(content)

        elif msg_type == "stop_subagent":
            await self._handle_stop_subagent(content)

        elif msg_type == "interrupt_session":
            await self._handle_interrupt_session(content)

        elif msg_type == "user_draft_updated":
            await self._handle_user_draft_updated(content)

        elif msg_type == "suggest_title":
            # Detached: title generation involves an SDK call with retries that
            # can take many seconds. Running it as a background task avoids
            # blocking the consumer — so send_message (which typically follows
            # immediately) is processed without delay. Detached and not bare,
            # because the handler owes the client exactly one reply: a task the
            # GC could drop mid-flight, or whose failure vanishes unlogged,
            # would leave the rename dialog spinning with nothing in the log.
            _spawn_detached(
                self._handle_suggest_title(content),
                label=f"suggest_title({content.get('sessionId')})",
            )

        elif msg_type == "update_synced_settings":
            await self._handle_update_synced_settings(content)

        elif msg_type == "update_workspaces":
            await self._handle_update_workspaces(content)

        elif msg_type == "update_layouts":
            await self._handle_update_layouts(content)

        elif msg_type == "update_homes":
            await self._handle_update_homes(content)

        elif msg_type == "update_terminal_config":
            await self._handle_update_terminal_config(content)

        elif msg_type == "update_message_snippets":
            await self._handle_update_message_snippets(content)

        elif msg_type == "update_tts_config":
            await self._handle_update_tts_config(content)

        elif msg_type == "update_agent_settings_presets":
            await self._handle_update_agent_settings_presets(content)

        elif msg_type == "update_seen_tips":
            await self._handle_update_seen_tips(content)

        elif msg_type == "acknowledge_provider_status":
            await self._handle_acknowledge_provider_status(content)

        elif msg_type == "update_seen_help":
            await self._handle_update_seen_help(content)

        elif msg_type == "session_viewed":
            await self._handle_session_viewed(content)

        elif msg_type == "mark_session_read_state":
            await self._handle_mark_session_read_state(content)

        elif msg_type == "list_terminals":
            await self._handle_list_terminals(content)

        elif msg_type == "kill_terminal":
            await self._handle_kill_terminal(content)

        elif msg_type == "rename_terminal":
            await self._handle_rename_terminal(content)

        elif msg_type == "set_terminal_autoattach":
            await self._handle_set_terminal_autoattach(content)

        elif msg_type == "validate_usage_dump_path":
            await self._handle_validate_usage_dump_path(content)

        elif msg_type == "validate_usage_file":
            await self._handle_validate_usage_file(content)

        elif msg_type == "validate_tmux_config_path":
            await self._handle_validate_tmux_config_path(content)

        elif msg_type == "get_telemetry_payload":
            await self._handle_get_telemetry_payload(content)

        elif msg_type == "reset_telemetry_instance_id":
            await self._handle_reset_telemetry_instance_id(content)

        elif msg_type == "changelog_seen":
            await self._handle_changelog_seen(content)

        elif isinstance(msg_type, str) and ":" in msg_type:
            await self._dispatch_provider_message(msg_type, content)

        else:
            logger.warning("Unknown WebSocket message type: %r", msg_type)

    async def _dispatch_provider_message(self, msg_type: str, content: dict) -> None:
        """Route a prefixed message ``"<provider_key>:<action>"`` to the matching handler."""
        provider_key, _, action = msg_type.partition(":")
        try:
            provider = Provider(provider_key)
        except ValueError:
            logger.warning("Unknown provider key %r in message type %r", provider_key, msg_type)
            return

        handler = self._provider_handlers.get(provider)
        if handler is None:
            logger.warning("No provider handler registered for %r", provider)
            return

        handled = await handler.dispatch(action, content)
        if not handled:
            logger.warning(
                "Provider %r did not handle action %r",
                provider, action,
            )

    def _notify_move_send_retained(self, session_id, request_id):
        self._move_send_notices.append({
            "type": "session_move_send_status", "code": "move_send_retained",
            "session_id": session_id, "request_id": request_id,
        })
        if self._move_send_writer is None:
            self._move_send_writer = _spawn_detached(self._write_move_send_notices(), label="move-send-status")

    async def _write_move_send_notices(self):
        try:
            while self._move_send_notices:
                await self._write_json(self._move_send_notices.popleft())
        finally:
            self._move_send_writer = None

    async def send_json(self, content, close=False):
        if content.get("type") in ("send_ack", "error") and content.get("request_id"):
            ticket = session_move_gate.current_ticket(content.get("session_id"))
            if (ticket and ticket.request_id == content["request_id"] and ticket.reconnected_reply
                    and ticket.reconnected_reply != self.send_json):
                return await ticket.reconnected_reply(content)
        # A released message can produce the same chat line as a retained sibling.
        # Protect this sender's snapshots before any later ACK or broadcast reaches it.
        if self._move_send_writer is not None:
            await asyncio.shield(self._move_send_writer)
        await self._write_json(content, close=close)

    async def _write_json(self, content, close=False):
        from uvicorn.protocols.utils import ClientDisconnected

        from twicc.websocket_transport import TransportClosedError

        try:
            await super().send_json(_ws_ui_messages(content), close=close)
        except (ClientDisconnected, TransportClosedError) as exc:
            # The client left (tab closed, phone asleep, network change): a normal end, not an error.
            logger.debug("WebSocket send skipped, client gone: %s", exc)
        except Exception as exc:
            logger.exception("Error sending JSON message: %s", exc)

    async def _handle_send_message(self, content: dict) -> None:
        """Check the frame shape inline, then run the send detached on its lane.

        Only the shape checks run in the receive loop, so a slow send never
        stalls this connection's other frames or broadcasts. The admitted send
        runs in a detached task on the session's ordered lane
        (``twicc.agent.send_lanes``), shared by every connection: two sends to
        one session keep their arrival order, and a queued send never meets
        the pending admission claim of the send ahead of it.
        """
        session_id = content.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            frame = {
                "type": "error",
                "code": "invalid_request",
                "message": ui_message_text("send_message requires session_id and project_id", 'backend.websocket.send_fields_required'),
            }
            if request_id := content.get("request_id"):
                frame["request_id"] = request_id
            logger.warning("send_message missing or invalid session_id: %r", session_id)
            await self.send_json(frame)
            return
        # Composer refs: shape only (no disk access), answered at once (spec §6.6, §8).
        try:
            attachment_refs = attachment_planner.validate_attachment_frame(content)
        except AttachmentError as exc:
            frame = {"type": "error", "code": exc.code, "message": _exception_message(exc), "session_id": session_id}
            if request_id := content.get("request_id"):
                frame["request_id"] = request_id
            logger.warning("send_message for %s rejected: %s", session_id, exc)
            await self.send_json(frame)
            return
        # Question answers: shape only too (their content is validated in the lane,
        # against the durable snapshot). Same error family, same request id.
        if content.get("async_questions") is not None and not isinstance(content["async_questions"], dict):
            frame = {
                "type": "error", "code": "async_questions_invalid",
                "message": ui_message_text("async_questions must be an object", 'backend.websocket.questions_object_required'), "session_id": session_id,
            }
            if request_id := content.get("request_id"):
                frame["request_id"] = request_id
            logger.warning("send_message for %s rejected: async_questions is not an object", session_id)
            await self.send_json(frame)
            return
        _spawn_detached(
            self._run_send_message(session_id, content, attachment_refs),
            label=f"send_message({session_id})",
        )

    def _run_send_message(self, session_id: str, content: dict, attachment_refs: tuple[AttachmentRef, ...]):
        """Run one admitted send while holding the session's lane."""
        request_id = content.get("request_id")
        if session_move_gate.browser_acknowledged(session_id, request_id):
            return self.send_json({"type": "send_ack", "session_id": session_id, "request_id": request_id})
        try:
            return session_move_gate.dispatch(
                session_id, lambda: self._send_message_in_lane(session_id, content, attachment_refs),
                origin="browser", request_id=request_id, text=content.get("text"),
                refs=attachment_refs,
                on_retained=self._notify_move_send_retained,
                browser_sender=self._browser_sender,
            )
        except session_move_gate.GateError as exc:
            if exc.code == "move_location_unconfirmed":
                return self.send_json({
                    "type": "error", "code": exc.code, "session_id": session_id, "request_id": request_id,
                    "message": ui_message_text("Confirm the session location before sending again.",
                                               "backend.websocket.moveLocationUnconfirmed"),
                })
            return self.send_json({
                "type": "session_move_send_status", "code": exc.code,
                "session_id": session_id, "request_id": request_id,
            })

    async def _send_message_in_lane(
        self, session_id: str, content: dict, attachment_refs: tuple[AttachmentRef, ...],
    ) -> None:
        """Reserve ephemeral admission before the first asynchronous lookup."""
        admission = None
        try:
            ephemeral_runs.check_readonly(session_id)
            if content.get("ephemeral") or not ephemeral_runs.is_active_normal(session_id):
                admission = ephemeral_runs.reserve(
                    session_id, str(content.get("provider") or ""), str(content.get("project_id") or ""),
                    ephemeral=bool(content.get("ephemeral")),
                )
        except SendDeliveryError as exc:
            await self.send_json({
                "type": "error", "code": exc.code, "message": _exception_message(exc),
                "session_id": session_id, "request_id": content.get("request_id"),
            })
            return
        delivered = False
        try:
            delivered = await self._handle_send_message_admitted(content, attachment_refs, ephemeral_admission=admission)
        finally:
            await ephemeral_runs.finish(admission, failed=not delivered)

    async def _handle_send_message_admitted(
        self, content: dict, attachment_refs: tuple[AttachmentRef, ...], *, ephemeral_admission=None,
    ) -> bool | None:
        """Handle send_message request from client.

        Expected content format:
        {
            "type": "send_message",
            "session_id": "sess-xxx",
            "project_id": "proj-xyz",
            "text": "The message text",       // May be empty for settings-only updates
            "title": "Optional session title",  // Only for new sessions
            "images": [...],  // Optional: array of SDK ImageBlockParam objects
            "documents": [...],  // Optional: array of SDK DocumentBlockParam objects
            "attachments": [{"bucket": ..., "id": ...}, ...]  // Optional: composer refs,
                                                               // exclusive with images/documents
        }

        This handles both new sessions and existing sessions:
        - If session exists in database: resume the session
        - If session doesn't exist: create a new session with the provided session_id

        The optional title field is only used for new sessions (drafts becoming real).
        If provided, it will be stored as a pending title and written to JSONL
        when the process becomes safe.

        The optional images and documents fields contain attachments in SDK format.

        Text may be empty for settings-only updates (changing model or permission mode
        on a live process). In that case, the SDK methods are called but no query is sent.
        """
        session_id = content.get("session_id")
        project_id = content.get("project_id")
        text = content.get("text", "")  # May be empty for settings-only updates
        title = content.get("title")  # Optional, only for new sessions
        images = content.get("images")  # Optional: SDK ImageBlockParam list
        documents = content.get("documents")  # Optional: SDK DocumentBlockParam list
        # Client-generated correlation id, echoed in every reply frame so the
        # frontend can match an error to the exact send it made (and run its
        # recovery flow: restore the draft, drop the optimistic message).
        request_id = content.get("request_id")

        async def send_error(message: str, *, code: str, **extra) -> None:
            frame: dict = {"type": "error", "code": code, "message": message, **extra}
            if request_id:
                frame["request_id"] = request_id
            if session_id:
                frame["session_id"] = session_id
            await self.send_json(frame)

        # Validate required fields (text is allowed to be empty for settings-only updates)
        if not session_id or not project_id:
            logger.warning(
                "send_message missing required fields: session_id=%s, project_id=%s",
                session_id,
                project_id,
            )
            await send_error(
                ui_message_text("send_message requires session_id and project_id", 'backend.websocket.send_fields_required'),
                code="invalid_request",
            )
            return

        switch_to_hybrid = content.get("switch_to_hybrid") is True
        ticket = session_move_gate.current_ticket(session_id)
        release_project = ticket.expected_project if ticket else None
        session_row = await get_session_provider_and_project_id(session_id)
        exists = session_row is not None
        if switch_to_hybrid and not exists:
            await send_error(ui_message_text(f"Session {session_id} not found", "backend.websocket.session_missing",
                                             {"session_id": session_id}), code="session_not_found")
            return
        if exists and ephemeral_admission is not None and ephemeral_admission.ephemeral:
            try:
                await ephemeral_runs.finish(ephemeral_admission, failed=True)
            finally:
                ephemeral_runs.release(ephemeral_admission)
            await send_error(ui_message_text("An existing session cannot become ephemeral.", 'backend.websocket.existing_ephemeral'), code="ephemeral_existing_session")
            return
        if exists:
            if ephemeral_admission is not None:
                ephemeral_runs.release(ephemeral_admission)
            existing_provider, project_id = session_row
            if switch_to_hybrid and release_project and project_id != release_project:
                await send_error(ui_message_text("The session location changed.", "backend.sessionMove.changed"),
                                 code="move_changed")
                return
            try:
                await aensure_session_id_available(session_id)
            except SessionUnavailableError as e:
                await send_error(_exception_message(e), code=e.code)
                return
            try:
                provider = Provider(existing_provider)
            except ValueError:
                logger.error(
                    "send_message: session %s has unknown provider %r",
                    session_id, existing_provider,
                )
                await send_error(
                    ui_message_text(f"Session {session_id} has an unknown provider", 'backend.websocket.session_unknown_provider', {"session_id": session_id}),
                    code="unknown_provider",
                )
                return
        else:
            provider_value = content.get("provider")
            if not provider_value:
                logger.warning(
                    "send_message: missing 'provider' for new session %s",
                    session_id,
                )
                await send_error(
                    ui_message_text("send_message for a new session requires a 'provider' field", 'backend.websocket.provider_required'),
                    code="invalid_request",
                )
                return
            try:
                provider = Provider(provider_value)
            except ValueError:
                logger.warning(
                    "send_message: unknown provider %r for new session %s",
                    provider_value, session_id,
                )
                await send_error(
                    ui_message_text(f"Unknown provider: {provider_value!r}", 'backend.websocket.unknown_provider', {"provider": repr(provider_value)}),
                    code="unknown_provider",
                )
                return

        if "async_questions" in content and (not exists or provider != Provider.CODEX):
            await send_error(ui_message_text("Question answers require an existing Codex session", 'backend.websocket.questions_require_codex'), code="async_questions_invalid")
            return

        try:
            ensure_provider_running(provider)
        except ProviderDisabledError as e:
            await send_error(_exception_message(e), code="provider_disabled", provider=e.provider.value)
            return

        helpers = get_provider_helpers(provider)

        # Validate title if provided
        if title is not None:
            title_result = helpers.validate_title(title)
            if title_result.error:
                logger.warning(
                    "send_message: invalid title for session %s: %s",
                    session_id,
                    title_result.error,
                )
                frame = {
                    "type": "invalid_title",
                    "session_id": session_id,
                    "title": title,
                    "error": title_result.error,
                }
                if request_id:
                    frame["request_id"] = request_id
                await self.send_json(frame)
                return
            title = title_result.title

        # The session directory: the session folder of an existing projectless
        # session (one more query, for this project only), else the project directory.
        # A new projectless session has none yet: the creation service allocates it.
        new_projectless = not exists and is_projectless(project_id)
        if exists and is_projectless(project_id):
            cwd = await get_session_projectless_folder(session_id)
            if not cwd:
                logger.warning("send_message: projectless session %s has no session folder", session_id)
                await send_error(
                    ui_message_text("This session has no session folder", 'backend.sessions.no_session_folder'),
                    code="no_session_folder",
                )
                return
        elif new_projectless:
            cwd = None
        else:
            cwd = await get_project_directory(project_id)
        if not cwd and not new_projectless:
            logger.warning(
                "send_message: project %s not found or has no directory", project_id
            )
            await send_error(
                ui_message_text(f"Project {project_id} not found or has no directory configured", 'backend.websocket.project_directory_missing', {"project_id": project_id}),
                code="project_not_found",
            )
            return
        if is_projectless_root(cwd):
            await send_error(project_read_only_message(), code="project_read_only")
            return

        manager = get_agent_manager_registry().get(provider)
        # Per-session settings: ``None`` means "use global default", any
        # explicit value means "forced for this session". The bundle of
        # field names is the cross-provider :class:`AgentSettings`.
        # Fields listed in ``AGENT_SETTINGS_HIDDEN_FROM_FRONTEND`` are dropped
        # here (defense in depth — the frontend does not know they exist).
        agent_settings = AgentSettings(**agent_settings_kwargs_from_frontend_payload(content))
        # Whether the backend accepted the message for delivery to the agent.
        # A positive ack is emitted after the try/except when True; failures
        # leave it False (and have already surfaced via an error frame).
        delivered = False
        try:
            if exists:
                session_move_gate.before_provider_admission(session_id)
                if switch_to_hybrid and await self._needs_hybrid_switch(session_id, project_id):
                    session_move_gate.before_provider_admission(session_id)
                    # The kill starts the paired operation. A later move must wait through its send.
                    if ticket:
                        ticket.retryable = False
                    await self._switch_hybrid_in_lane(session_id, project_id)
                # Save all session settings to DB in one query.
                # Values are null (use global default) or explicit (forced).
                from twicc.core.models import Session
                from twicc.core.serializers import serialize_session
                from twicc.core.services.session_update import persist_session_settings

                # Hidden fields are never in the frontend payload: leave their stored
                # value alone instead of resetting it to "use global default".
                await run_under_db_write_lock(
                    lambda: sync_to_async(persist_session_settings)(
                        session_id,
                        {
                            field: value for field, value in agent_settings._asdict().items()
                            if field not in AGENT_SETTINGS_HIDDEN_FROM_FRONTEND
                        },
                    )
                )
                # Broadcast session update so all clients see the new settings
                session_obj = await sync_to_async(Session.objects.filter(id=session_id).first)()
                # The agent gets the stored value of the hidden fields, not the missing one.
                if session_obj:
                    agent_settings = agent_settings._replace(**{
                        field: getattr(session_obj, field) for field in AGENT_SETTINGS_HIDDEN_FROM_FRONTEND
                    })
                if session_obj and not session_obj.hidden:
                    await self.channel_layer.group_send(
                        "updates",
                        {
                            "type": "broadcast",
                            "data": {
                                "type": "session_updated",
                                "session": serialize_session(session_obj),
                            },
                        },
                    )

                # If no text/attachments and no process is running, we're done:
                # settings are saved to DB and broadcast, nothing to send.
                has_content = (
                    bool(text) or bool(images) or bool(documents) or bool(attachment_refs)
                    or (
                        provider == Provider.CODEX and isinstance(content.get("async_questions"), dict)
                        and bool(content["async_questions"].get("answers"))
                    )
                )
                has_process = manager.get_agent_info(session_id) is not None
                if not has_content and not has_process:
                    return

                # Resolve effective values for the process manager (null →
                # global synced default, so the process gets concrete values)
                effective_agent_settings = helpers.resolve_agent_settings(agent_settings)

                # Auto-upgrade retired models + enforce provider capability rules
                # (single safety net — front should have corrected, but just in case)
                effective_agent_settings = helpers.enforce_agent_settings_consistency(effective_agent_settings)

                # Composer attachments: planned off the loop once the settings
                # are resolved (spec §6.6); passed only when there are refs, so
                # a legacy send keeps its exact manager call.
                plan_kwargs = {}
                if attachment_refs:
                    plan_kwargs["attachment_plan"] = await self._plan_existing_session_attachments(
                        manager, session_id, provider, effective_agent_settings, cwd, text, attachment_refs,
                    )

                if switch_to_hybrid and await sync_to_async(get_session_project_id)(session_id) != project_id:
                    raise SendDeliveryError(ui_message_text("The session location changed.", "backend.sessionMove.changed"),
                                            code="move_changed")
                # Session exists: send message to it
                session_move_gate.before_provider_admission(session_id)
                delivered = await manager.send_to_session(
                    session_id, project_id, cwd, text,
                    settings=effective_agent_settings,
                    images=images, documents=documents,
                    **plan_kwargs,
                    **({"async_questions": content.get("async_questions"), "request_id": request_id,
                        "send_origin": "human"} if provider == Provider.CODEX else {}),
                )
                # A /compact is in the timeline as soon as it is delivered (see timeline_compactions.py).
                from twicc.core.services.timeline_compactions import record_compaction_request_sent
                await record_compaction_request_sent(session_id=session_id, project_id=project_id, provider=provider,
                                                     text=text)
            else:
                # New session: delegate to the shared service so the WS path
                # and the CLI watcher path stay byte-for-byte aligned.
                # Hidden agent-settings fields are stripped here so they
                # cannot enter the create-session payload from a frontend
                # source. The CLI path bypasses this filter on purpose.
                payload = {
                    "session_id": session_id,
                    "project_id": project_id,
                    "provider": content.get("provider"),
                    "text": content.get("text") or "",
                    "title": content.get("title"),
                    "images": content.get("images") or [],
                    "documents": content.get("documents") or [],
                    # Dockable-layout intention the web UI draft carries, frozen onto the new
                    # ``Session.layout`` (the user's customized draft layout — not the project/global
                    # default the service would otherwise resolve when this is absent).
                    "layout": content.get("layout"),
                    # Hybrid CLI mode for drafts. Honored ONLY because this is
                    # the trusted human path (web UI): allow_hybrid below is
                    # what lets the service read it — every other caller
                    # (drop-request files, CLI) keeps the default False.
                    "hybrid": bool(content.get("hybrid")),
                    "ephemeral": bool(content.get("ephemeral")),
                    # Session folder to join (projectless only); the service validates it.
                    "projectless_folder": content.get("projectless_folder"),
                    **agent_settings_kwargs_from_frontend_payload(content),
                }

                result = await create_session_from_payload(
                    payload, allow_hybrid=True, allow_ephemeral=True,
                    ephemeral_admission=ephemeral_admission, validated_attachment_refs=attachment_refs,
                )
                if not result.success:
                    # Translate the first error to the WS-specific error frame shape.
                    # The frontend already understands the error codes the service emits
                    # (provider_disabled, project_not_found, etc.).
                    first = result.errors[0]
                    extra = {"names": list(result.error_names)} if result.error_names else {}
                    if first.reason:
                        extra["reason"] = first.reason
                    await send_error(first.message, code=first.code, **extra)
                    return
                # Success: the new agent started with the first message as its
                # opening prompt. Mark it delivered so the ack below confirms
                # it; the usual broadcasts from the agent manager + watcher
                # still flow.
                delivered = True
        except RuntimeError as e:
            # Process busy or other expected delivery errors. SendDeliveryError
            # carries a specific code (agent_starting, hybrid_composer_busy, …);
            # plain RuntimeErrors fall back to the generic send_failed.
            # An AgentStartError is already logged where it was built. Its ``reason``
            # is read only here: SessionUnavailableError has that attribute too.
            start_failed = isinstance(e, AgentStartError)
            if not start_failed:
                logger.warning("send_message failed: %s", type(e).__name__ if ephemeral_admission and ephemeral_admission.ephemeral else e)
            names = getattr(e, "names", ())
            await send_error(
                _exception_message(e), code=getattr(e, "code", None) or "send_failed",
                **({"names": list(names)} if names else {}),
                **({"reason": e.reason} if start_failed else {}),
            )
        except Exception as e:
            # Unexpected errors - log full traceback
            if ephemeral_admission and ephemeral_admission.ephemeral:
                logger.error("Unexpected error in ephemeral send_message (%s)", type(e).__name__)
            else:
                logger.exception("Unexpected error in send_message")
            await send_error(
                _exception_message(e, ui_message_text(f"Failed to send message: {e}", 'backend.websocket.send_failed', {"detail": str(e)})),
                code="send_failed",
            )

        # Positive delivery acknowledgement: the message reached the agent, so
        # the frontend can drop its in-flight send snapshot. This is the only
        # delivery confirmation for messages Claude Code accepts mid-turn —
        # those are folded into the running turn and never get their own
        # user_message line in the JSONL.
        #
        # Then the server release of the delivered composer refs (spec
        # §6.1.4): a detached, best-effort task started AFTER the ack attempt
        # whatever its outcome (a closed socket, a frame without request_id),
        # since a delivered send is never retried.
        try:
            if delivered and request_id:
                session_move_gate.remember_browser_ack(session_id, request_id)
                await self.send_json({
                    "type": "send_ack",
                    "request_id": request_id,
                    "session_id": session_id,
                })
        finally:
            if delivered and attachment_refs:
                attachment_lifecycle.delivery_release(attachment_refs)()

        return delivered

    async def _plan_existing_session_attachments(
        self, manager, session_id: str, provider: Provider, effective_settings: AgentSettings, cwd: str,
        text: str, refs: tuple,
    ):
        """Plan the composer *refs* of a message to the existing *session_id* (spec §6.6).

        Runs after the settings are resolved and enforced; the plan itself runs
        off the event loop. A staging or plan error is raised as
        ``SendDeliveryError`` (with the ``names`` of the entries concerned), so
        it goes through the usual error frame with the ``request_id``.
        """
        try:
            target = await resolve_existing_session_plan_target(
                session_id=session_id,
                provider=provider.value,
                effective_settings=effective_settings,
                directory=cwd,
                # A follow-up never targets an ephemeral run: those accept one message only.
                ephemeral=False,
                live_agent=manager.get_live_agent(session_id),
            )
            return await attachment_planner.plan_attachments_off_loop(refs, target, text=text)
        except AttachmentError as exc:
            code, message, names = attachment_planner.describe_attachment_error(exc)
            error = SendDeliveryError(message, code=code)
            error.names = names
            raise error from exc

    async def _handle_set_session_hybrid(self, content: dict) -> None:
        """Apply the standalone UI switch. A paired switch runs inside its message's admission."""
        session_id = content.get("session_id")
        try:
            if not await self._needs_hybrid_switch(session_id):
                return
            ticket = session_move_gate.new_ticket(session_id, "hybrid_switch")
        except session_move_gate.GateError as exc:
            await self.send_json({
                "type": "error", "code": exc.code, "session_id": session_id, "request_id": content.get("request_id"),
                "message": ui_message_text("Confirm the session location before sending again.",
                                           "backend.websocket.moveLocationUnconfirmed"),
            })
            return
        except SendDeliveryError as exc:
            await self.send_json({"type": "error", "code": exc.code, "session_id": session_id,
                                  "request_id": content.get("request_id"), "message": _exception_message(exc)})
            return
        _spawn_detached(self._run_switch_hybrid(session_id, ticket), label=f"switch_hybrid({session_id})")

    @staticmethod
    async def _needs_hybrid_switch(session_id, expected_project=None):
        from twicc.core.models import Session, SessionType

        if not settings.CLAUDE_HYBRID_ENABLED:
            raise SendDeliveryError(ui_message_text("Hybrid mode is disabled on this server",
                                                    "backend.websocket.hybrid_disabled"))
        if not session_id:
            raise SendDeliveryError(ui_message_text("set_session_hybrid requires session_id",
                                                    "backend.websocket.hybrid_session_required"))
        session = await sync_to_async(Session.objects.filter(id=session_id).first)()
        if session is None:
            raise SendDeliveryError(ui_message_text(f"Session {session_id} not found", "backend.websocket.session_missing",
                                                    {"session_id": session_id}))
        if expected_project and (session.project_id != expected_project or session.stale):
            raise SendDeliveryError(ui_message_text("The session location changed.", "backend.sessionMove.changed"),
                                    code="move_changed")
        if session.provider != Provider.CLAUDE_CODE.value or session.type != SessionType.SESSION or session.hidden:
            raise SendDeliveryError(ui_message_text("Hybrid mode is only available for visible top-level Claude Code sessions",
                                                    "backend.websocket.hybrid_visible_session"))
        if (reason := session_unavailable_reason(session)) is not None:
            raise SendDeliveryError(unavailable_message(session_id, reason), code=SESSION_UNAVAILABLE)
        return not session.hybrid

    async def _run_switch_hybrid(self, session_id: str, ticket=None) -> None:
        """Serialize a standalone switch with sends from all callers."""
        async with session_move_gate.send_admission(session_id, origin="hybrid_switch", ticket=ticket):
            await self._switch_hybrid_in_lane(session_id)

    @staticmethod
    async def _switch_hybrid_in_lane(session_id, expected_project=None):
        from twicc.core.models import Session
        from twicc.core.services.session_update import broadcast_session_row

        manager = get_agent_manager_registry().get(Provider.CLAUDE_CODE)
        await manager.kill_agent(session_id, reason="switch-hybrid")
        rows = Session.objects.filter(id=session_id)
        if expected_project:
            rows = rows.filter(project_id=expected_project, stale=False, hidden=False)
        updated = await run_under_db_write_lock(lambda: rows.aupdate(hybrid=True))
        if expected_project and not updated:
            raise SendDeliveryError(ui_message_text("The session location changed.", "backend.sessionMove.changed"),
                                    code="move_changed")
        logger.info("Session %s switched to hybrid CLI mode", session_id)
        await broadcast_session_row(session_id)

    async def _handle_kill_process(self, content: dict) -> None:
        """Handle kill_process request from client.

        Expected content format:
        {
            "type": "kill_process",
            "session_id": "sess-xxx"
        }

        Only processes in STARTING or ASSISTANT_TURN state can be killed.
        The state change to DEAD will be broadcast via process_state message.
        """
        session_id = content.get("session_id")

        if not session_id:
            logger.warning("kill_process missing session_id")
            await self.send_json(
                {
                    "type": "error",
                    "message": ui_message_text("kill_process requires session_id", 'backend.websocket.kill_session_required'),
                }
            )
            return

        provider_value = await get_session_provider(session_id)
        if provider_value is not None:
            try:
                provider = Provider(provider_value)
                ensure_provider_running(provider)
            except ProviderDisabledError as e:
                await self.send_json({
                    "type": "error",
                    "code": "provider_disabled",
                    "provider": e.provider.value,
                    "message": _exception_message(e),
                })
                return
            except ValueError:
                pass  # Unknown provider value — let the registry handle it

        # Detached: a soft stop holds the manager grace window for up to ~30s
        # (``interrupt_or_kill`` interrupts, waits, then force-kills), and first
        # waits behind the sends queued on the session's lane. Awaiting it here
        # would freeze this consumer's serial receive loop for that whole time —
        # no other business frame handled, no broadcasts flushed. Nothing here
        # needs the result: the stop reports itself via broadcasts (``stopping``
        # then the DEAD ``process_state``). ``hard_kill_agent`` is fast but
        # detached too, for uniformity.
        _spawn_detached(
            self._run_kill_process(session_id, force=bool(content.get("force"))),
            label=f"kill_process({session_id})",
        )

    async def _run_kill_process(self, session_id: str, *, force: bool) -> None:
        """Stop an agent off the receive loop. See ``_handle_kill_process``."""
        # ``force`` escalates to a hard kill: SIGKILL the current process tree
        # now, bypassing both the send lane and the manager lock a soft stop
        # may hold (no grace window). It does not cancel a send still queued or
        # planning: that send may start a process afterwards.
        if force:
            killed = await get_agent_manager_registry().hard_kill_agent(session_id)
        else:
            # A soft stop runs after the sends queued before it, without
            # holding the lane during its grace window.
            if isinstance(session_id, str):
                await wait_for_send_barrier(session_id)
            killed = await get_agent_manager_registry().kill_agent(session_id, reason="manual")
        if not killed:
            # Process not found or not in killable state — not an error, just log.
            logger.debug(
                "kill_process: session %s not killed (not found or not active)",
                session_id,
            )

    async def _handle_stop_subagent(self, content: dict) -> None:
        """Handle stop_subagent request from client.

        Expected content format:
        {
            "type": "stop_subagent",
            "session_id": "sess-xxx",
            "subagent_id": "a6c7d21"
        }

        Routes the request to the manager that owns ``session_id`` (we
        have a process running, hence we know its provider) and asks
        it to gracefully stop the subagent.
        """
        session_id = content.get("session_id")
        subagent_id = content.get("subagent_id")

        if not session_id or not subagent_id:
            logger.warning("stop_subagent missing session_id or subagent_id")
            await self.send_json(
                {
                    "type": "error",
                    "message": ui_message_text("stop_subagent requires session_id and subagent_id", 'backend.websocket.stop_subagent_fields_required'),
                }
            )
            return

        provider_value = await get_session_provider(session_id)
        if provider_value is not None:
            try:
                provider = Provider(provider_value)
                ensure_provider_running(provider)
            except ProviderDisabledError as e:
                await self.send_json({
                    "type": "error",
                    "code": "provider_disabled",
                    "provider": e.provider.value,
                    "message": _exception_message(e),
                })
                return
            except ValueError:
                pass  # Unknown provider value — let the registry handle it

        manager = get_agent_manager_registry().find_manager_for_session(session_id)
        if manager is None:
            logger.debug(
                "stop_subagent: session %s has no active manager (not found or dead)",
                session_id,
            )
            return

        # Read before the request, outside any lock: a resume whose ack lands
        # during the stop round trip or the lock wait starts after it, so the
        # ui row does not close it (design §5.2).
        ended_at = timezone.now()
        stopped = await manager.stop_subagent(session_id, subagent_id)
        if not stopped:
            logger.error(
                "stop_subagent: subagent %s in session %s not stopped (not found or parent process not active)",
                subagent_id,
                session_id,
            )
            return

        # ``session_id`` is the tree root (the manager checks the subagent's
        # parent is that session). The row, the stop step and its broadcasts
        # share one critical section, so no watcher batch can send a newer
        # ``agent_run_state`` in between.
        try:
            await run_under_db_write_lock(
                lambda: self._record_and_broadcast_ui_stop(session_id, subagent_id, ended_at)
            )
        except Exception:
            logger.exception(
                "stop_subagent: could not record the stop of subagent %s in session %s", subagent_id, session_id,
            )

    async def _record_and_broadcast_ui_stop(self, root_id: str, agent_id: str, ended_at: datetime) -> None:
        """Record a Stop-button stop as run evidence, then broadcast the stop step's outcome.

        Runs under the DB write lock: the transaction commits before the
        broadcasts. No ``_after_agents_stopped`` hook: it is a watcher method,
        and only Claude has a Stop button, whose hook is the base no-op.
        """
        from twicc.providers.sessions_watcher import broadcast_agent_run_outcome

        applied = await sync_to_async(_apply_ui_stop)(root_id, agent_id, ended_at)
        if applied is None:
            return
        project_id, outcome = applied
        await broadcast_agent_run_outcome(
            self.channel_layer,
            root_session_id=root_id,
            project_id=project_id,
            run_state_payloads=outcome.run_state_payloads,
            stopped_updates=outcome.stopped,
        )

    async def _handle_interrupt_session(self, content: dict) -> None:
        """Handle interrupt_session request from client.

        Expected content format:
        {
            "type": "interrupt_session",
            "session_id": "sess-xxx"
        }

        Interrupts the session's current turn while keeping the process alive
        (back to USER_TURN), routed to the manager that owns ``session_id``.
        Only meaningful in ASSISTANT_TURN; a no-op otherwise or for runtimes
        that can't interrupt in place. The resulting state change is reported
        via the normal ``process_state`` broadcast.
        """
        session_id = content.get("session_id")

        if not session_id:
            logger.warning("interrupt_session missing session_id")
            await self.send_json(
                {
                    "type": "error",
                    "message": ui_message_text("interrupt_session requires session_id", 'backend.websocket.interrupt_session_required'),
                }
            )
            return

        provider_value = await get_session_provider(session_id)
        if provider_value is not None:
            try:
                provider = Provider(provider_value)
                ensure_provider_running(provider)
            except ProviderDisabledError as e:
                await self.send_json({
                    "type": "error",
                    "code": "provider_disabled",
                    "provider": e.provider.value,
                    "message": _exception_message(e),
                })
                return
            except ValueError:
                pass  # Unknown provider value — let the registry handle it

        # Detached: the hybrid-Claude interrupt presses Escape and polls the TUI
        # composer for up to ~15s, and every interrupt first waits behind the
        # sends queued on the session's lane, so awaiting it on this serial
        # receive loop would stall this connection's other frames and its
        # broadcasts. The outcome surfaces via the normal ``process_state``
        # broadcast (USER_TURN), not a return value, so nothing here needs to
        # await it.
        _spawn_detached(
            self._run_interrupt_session(session_id),
            label=f"interrupt_session({session_id})",
        )

    async def _run_interrupt_session(self, session_id: str) -> None:
        """Interrupt a session's turn off the receive loop. See ``_handle_interrupt_session``."""
        # Run after the sends queued before this frame, without holding the
        # lane while the interrupt executes.
        if isinstance(session_id, str):
            await wait_for_send_barrier(session_id)
        interrupted = await get_agent_manager_registry().interrupt_agent(session_id)
        if not interrupted:
            # Not found, not in ASSISTANT_TURN, or the runtime can't interrupt —
            # not an error, just log.
            logger.debug(
                "interrupt_session: session %s not interrupted (no active "
                "manager, not in ASSISTANT_TURN, or runtime can't interrupt)",
                session_id,
            )

    async def _handle_user_draft_updated(self, content: dict) -> None:
        """Handle user_draft_updated notification from client.

        Expected content format:
        {
            "type": "user_draft_updated",
            "session_id": "sess-xxx"
        }

        This is sent (debounced) when the user is actively preparing a message
        (typing text, adding images, etc.). It updates the process's last_activity
        timestamp to prevent auto-stop due to inactivity timeout.
        """
        session_id = content.get("session_id")

        if not session_id:
            # Silent ignore - this is a fire-and-forget notification
            return

        get_agent_manager_registry().touch_agent_activity(session_id)

    async def _handle_suggest_title(self, content: dict) -> None:
        """Handle title suggestion request.

        Expected content format:
        {
            "type": "suggest_title",
            "sessionId": "...",
            "provider": "claude_code" | "codex",
            "titleSuggestionModel": "provider" | "haiku" | "luna" | "openrouter",
            "systemPrompt": "System prompt with {text} placeholder",
            "prompt": "optional prompt text for draft/new sessions",
            "noFallback": true  // optional: only try the requested provider
        }

        Requires systemPrompt and provider from the frontend (no fallback).
        ``provider`` travels in the payload because draft sessions don't exist
        in the DB yet — the backend can't resolve them via ``Session.provider``.
        A missing or unknown ``titleSuggestionModel`` keeps the legacy behavior
        and generates through the session provider; so does ``"openrouter"``
        without the OpenRouter key. With the key, ``"openrouter"`` tries the
        OpenRouter text model first, then the agents from the session provider
        (see ``suggest_title``).
        The reply names the model asked for (``requestedModel``) and the model
        that made the title (``titleModel``, None when none did).

        Modes:
        - prompt provided: Use prompt directly (draft/new session), clipped to
          the per-message bound
        - sessionId only (existing session): Build the source from the user
          messages of the whole conversation in the DB (beginning and end of a
          long one, see ``title_transcript``)

        **Provider fallback.** Unless the request says ``"noFallback": true``, the
        requested provider is only a preference: when
        it is not running (disabled, or mid ``starting``/``stopping``) or when
        its generation fails for any reason (quota, timeout, empty or oversized
        answer), the other title-capable providers are tried in turn. The UI
        mirrors this — the settings form greys a forced choice whose provider is
        disabled and shows the effective one — but the fallback lives here
        because runtime failures are only visible backend-side, and because
        non-UI callers must get the same behavior.

        **One request, one reply.** Any well-formed request answers with a
        single ``title_suggested`` frame, failures included (``error`` says
        why); only a malformed payload returns silently, which no client can
        produce. A silent return would leave the rename dialog spinning forever
        and the auto-apply intent pending for the lifetime of the tab, so
        provider work is wrapped: a provider that *raises* counts as a provider
        that failed, and the next one is tried.

        Always returns the prompt used for generation, so the frontend can
        regenerate.
        """
        session_id = content.get("sessionId")
        provider_key = content.get("provider")
        title_model = content.get("titleSuggestionModel")
        system_prompt = content.get("systemPrompt")
        prompt = content.get("prompt")
        no_fallback = content.get("noFallback") is True

        if not session_id or not system_prompt or not provider_key:
            return
        if "{text}" not in system_prompt:
            return

        try:
            provider = Provider(provider_key)
        except ValueError:
            logger.warning("suggest_title: unknown provider %r", provider_key)
            return

        # The source text belongs to the SESSION's provider (a DB read that
        # needs no running provider), never to the provider that generates the
        # title. Resolved before any availability check so "this session has no
        # user message" answers straight away instead of failing on a provider
        # gate that has nothing to do with it. ``prompt`` stays what the client
        # sent (echoed back as ``sourcePrompt``, which a draft compares with its
        # current message); ``source`` is what the model summarizes.
        if prompt:
            # A client prompt with nothing to summarize ("..." or only symbols)
            # is answered ``no_prompt`` like an empty one: the model is not asked.
            source = clip_message(prompt) if has_title_content(prompt) else None
        else:
            try:
                source_helpers = get_provider_helpers(provider)
                source = await sync_to_async(source_helpers.get_title_source)(session_id)
            except SessionUnavailableError:
                # The session's history is unavailable: nothing may read it, so
                # the model is not asked. Still one reply, as for every failure.
                await self.send_json({
                    "type": "title_suggested",
                    "sessionId": session_id,
                    "suggestion": None,
                    "sourcePrompt": None,
                    "requestedProvider": provider.value,
                    "titleProvider": None,
                    "requestedModel": requested_title_model(title_model, provider),
                    "titleModel": None,
                    "error": SESSION_UNAVAILABLE,
                })
                return
            except Exception:
                # Degrades to "no prompt available": there is nothing to
                # summarize and nothing to retry with, which is exactly what
                # ``no_prompt`` means to the client. The reply still goes out.
                logger.exception("suggest_title: reading the user messages of %s failed", session_id)
                source = None
            prompt = source

        result = await suggest_title(
            source, system_prompt, provider, title_model=title_model, no_fallback=no_fallback,
        )

        await self.send_json({
            "type": "title_suggested",
            "sessionId": session_id,
            "suggestion": result.suggestion,  # Can be None
            "sourcePrompt": prompt,    # Always included for regeneration
            "requestedProvider": result.requested_provider.value,
            "titleProvider": result.title_provider.value if result.title_provider else None,
            "requestedModel": result.requested_model,
            "titleModel": result.title_model,
            "error": result.error,     # None on success
        })

    async def _handle_update_synced_settings(self, content: dict) -> None:
        """Handle update_synced_settings request from client.

        Thin WS wrapper over the shared ``update_synced_settings`` service
        (the single rich write path, also used by the drop-request CLI). The
        service performs the merge under the settings lock — optimistic
        concurrency, per-provider consistency, the ``disabledProviders`` safety
        rules (self-healing on live agents + transition guard), the
        ``defaultProvider`` rebind and the ``_version`` bump — then, on
        acceptance, applies the orchestrator transitions and broadcasts
        ``synced_settings_updated`` to every client.

        This wrapper adds the WS-specific result path. A rejected write first
        resyncs this client. A request with a correlation ID then receives one
        direct result after the accepted broadcast or rejected resync.
        """
        synced_settings = content.get("settings")
        if not isinstance(synced_settings, dict):
            return
        base_version = content.get("baseVersion")  # None for old clients
        request_id = content.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            request_id = None

        # The service broadcasts every accepted write. This wrapper sends a
        # rejected resync and one direct result for a correlated request.
        from twicc.core.services.settings_mutation import update_synced_settings

        result = await update_synced_settings(synced_settings, base_version=base_version)
        if result.status == "rejected":
            # Resync this client before its direct verdict. The request ID makes
            # the result independent of this frame order.
            await self.send_json({
                "type": "synced_settings_updated",
                "settings": result.clean,
                "version": result.version,
            })
        if request_id:
            await self.send_json({
                "type": "synced_settings_result",
                "request_id": request_id,
                "status": result.status,
                "settings": {key: result.clean.get(key) for key in synced_settings},
                "version": result.version,
                "errors": [error._asdict() for error in result.errors],
            })
            return
        if result.errors:
            # Keep the existing fallback for old clients without correlation.
            await self.send_json({
                "type": "error",
                "code": "invalid_synced_settings",
                "message": result.errors[0].message,
                "errors": [error._asdict() for error in result.errors],
            })

    async def _handle_validate_usage_dump_path(self, content: dict) -> None:
        """Validate a usage dump file path and return the result to the client.

        Intentionally provider-agnostic: this validates a *write* target (the
        directory exists and is writable). Unlike a *read* file — whose content
        must match a provider-specific shape and goes through
        :meth:`_handle_validate_usage_file` — a dump only writes the raw
        payload back, so the check has no provider-specific content to
        verify. Do not move this into a provider handler.
        """
        file_path = content.get("file_path", "")
        if not isinstance(file_path, str) or not file_path.strip():
            await self.send_json({"type": "usage_dump_path_validated", "valid": False, "message": ui_message_text("No file path provided", 'backend.websocket.path_required')})
            return

        from twicc.usage import validate_usage_dump_path

        valid, message = await sync_to_async(validate_usage_dump_path)(file_path.strip())
        await self.send_json({"type": "usage_dump_path_validated", "valid": valid, "message": message})

    async def _handle_validate_usage_file(self, content: dict) -> None:
        """Validate a usage *read* file path for a given provider and reply.

        Cross-provider envelope: file existence + JSON parsing happens
        in :func:`twicc.usage.validate_usage_file`, then format checking
        is delegated to the provider's
        :meth:`BaseProviderHelpers.validate_usage_file_payload`.
        """
        provider_value = content.get("provider")
        file_path = content.get("file_path", "")

        if not provider_value:
            await self.send_json({
                "type": "usage_file_validated",
                "provider": None,
                "valid": False,
                "message": ui_message_text("Missing provider", 'backend.websocket.missing_provider'),
            })
            return
        try:
            provider = Provider(provider_value)
        except ValueError:
            await self.send_json({
                "type": "usage_file_validated",
                "provider": provider_value,
                "valid": False,
                "message": ui_message_text(f"Unknown provider: {provider_value!r}", 'backend.websocket.unknown_provider', {"provider": repr(provider_value)}),
            })
            return

        if not isinstance(file_path, str) or not file_path.strip():
            await self.send_json({
                "type": "usage_file_validated",
                "provider": provider.value,
                "valid": False,
                "message": ui_message_text("No file path provided", 'backend.websocket.path_required'),
            })
            return

        from twicc.usage import validate_usage_file

        valid, message = await sync_to_async(validate_usage_file)(provider, file_path.strip())
        await self.send_json({
            "type": "usage_file_validated",
            "provider": provider.value,
            "valid": valid,
            "message": message,
        })

    async def _handle_validate_tmux_config_path(self, content: dict) -> None:
        """Validate a tmux config file path and return the result to the client."""
        file_path = content.get("file_path", "")
        if not isinstance(file_path, str) or not file_path.strip():
            await self.send_json({"type": "tmux_config_path_validated", "valid": False, "message": ui_message_text("No file path provided", 'backend.websocket.path_required')})
            return

        from twicc.terminal import validate_tmux_config_path

        valid, message = await sync_to_async(validate_tmux_config_path)(file_path.strip())
        await self.send_json({"type": "tmux_config_path_validated", "valid": valid, "message": message})

    async def _handle_get_telemetry_payload(self, content: dict) -> None:
        """Reply with the last-sent telemetry payload, or a live preview if none was sent yet."""

        def _read():
            from twicc.telemetry.snapshot import build_payload
            from twicc.telemetry.state import ensure_state

            state = ensure_state()
            if state.get("last_payload") is not None:
                return state["last_payload"], state.get("last_sent_at"), False
            return build_payload(state), state.get("last_sent_at"), True

        payload, sent_at, is_preview = await sync_to_async(_read)()
        await self.send_json({
            "type": "telemetry_payload",
            "payload": payload,
            "sent_at": sent_at,
            "preview": is_preview,
        })

    async def _handle_reset_telemetry_instance_id(self, content: dict) -> None:
        """Rotate the anonymous telemetry instance id and reply with the new one."""
        from twicc.telemetry.state import reset_instance_id

        new_id = await sync_to_async(reset_instance_id)()
        await self.send_json({"type": "telemetry_instance_id_reset", "instance_id": new_id})
        from twicc.telemetry.activity import client_epoch
        await self.channel_layer.group_send('updates', {'type': 'broadcast', 'data': {
            'type': 'telemetry_collection_updated', 'telemetry_epoch': await sync_to_async(client_epoch)(),
        }})

    async def _handle_update_workspaces(self, content: dict) -> None:
        """Handle workspace definitions update from a client."""
        workspaces = content.get("workspaces")
        if not isinstance(workspaces, list):
            return

        from twicc.atomic_json import atomic_write_json, file_lock
        from twicc.paths import get_workspaces_path

        # The projectless project never belongs to a workspace.
        workspaces = [_without_projectless(workspace) for workspace in workspaces]

        def _write():
            # Whole-blob overwrite under the same cross-process lock the atomic
            # read-modify-write ops take (via ``locked_json_file``), so a
            # concurrent ``auto_add_project_to_workspaces`` (watcher / views) or
            # a CLI workspace op doesn't read a stale snapshot, append a
            # project, and overwrite this update.
            with file_lock(get_workspaces_path()):
                atomic_write_json(get_workspaces_path(), {"workspaces": workspaces})

        await sync_to_async(_write)()

        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {"type": "workspaces_updated", "workspaces": workspaces},
            },
        )

    async def _handle_update_layouts(self, content: dict) -> None:
        """Handle the named-layouts catalog update from a client (whole-blob).

        The catalog is small, user-global config; the frontend sends the full
        list and we overwrite ``layouts.json`` wholesale (under the cross-process
        file lock), then broadcast it back so every client converges.
        """
        layouts = content.get("layouts")
        if not isinstance(layouts, list):
            return

        from twicc.atomic_json import atomic_write_json, file_lock
        from twicc.paths import get_layouts_path

        def _write():
            with file_lock(get_layouts_path()):
                atomic_write_json(get_layouts_path(), {"layouts": layouts})

        await sync_to_async(_write)()

        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {"type": "layouts_updated", "layouts": layouts},
            },
        )

    async def _handle_update_homes(self, content: dict) -> None:
        """Handle the home-pages configuration update from a client (whole-blob).

        The frontend sends the full configuration (custom homes, default home,
        hidden homes, order). It is sanitized, written to ``homes.json`` under
        the cross-process file lock, then broadcast so every client converges.
        """
        config = content.get("config")
        if not isinstance(config, dict):
            return

        from twicc.atomic_json import atomic_write_json, file_lock
        from twicc.paths import get_homes_path

        clean = sanitize_homes_config(config)

        def _write():
            with file_lock(get_homes_path()):
                atomic_write_json(get_homes_path(), clean)

        await sync_to_async(_write)()

        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {"type": "homes_updated", "config": clean},
            },
        )

    async def _handle_update_terminal_config(self, content: dict) -> None:
        """Handle terminal config update from client."""
        config = content.get("config")
        if not isinstance(config, dict):
            logger.warning("Invalid terminal config update: config is not a dict")
            return

        await sync_to_async(write_terminal_config)(config)

        # Broadcast to all connected clients
        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {
                    "type": "terminal_config_updated",
                    "config": config,
                },
            },
        )

    async def _handle_update_message_snippets(self, content: dict) -> None:
        """Handle message snippets config update from client."""
        config = content.get("config")
        if not isinstance(config, dict):
            logger.warning("Invalid message snippets update: config is not a dict")
            return

        await sync_to_async(write_message_snippets_config)(config)

        # Broadcast to all connected clients
        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {
                    "type": "message_snippets_updated",
                    "config": config,
                },
            },
        )

    async def _handle_update_tts_config(self, content: dict) -> None:
        """Handle text-to-speech configs update from client."""
        config = content.get("config")
        if not isinstance(config, dict):
            logger.warning("Invalid TTS config update: config is not a dict")
            return

        normalized = await sync_to_async(write_client_tts_config)(config)

        # Broadcast the normalized configs to all connected clients
        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {
                    "type": "tts_config_updated",
                    **tts_client_payload(normalized),
                },
            },
        )

    async def _handle_update_agent_settings_presets(self, content: dict) -> None:
        """Persist a provider's agent settings presets and broadcast the change.

        Expected payload:
        ``{"type": "update_agent_settings_presets", "provider": "<key>", "config": {"presets": [...]}}``

        Cross-provider: the on-disk format is identical for every provider —
        the ``provider`` field selects the file. Mirrors the way
        ``usage_updated`` carries its provider in the payload.
        """
        provider_value = content.get("provider")
        config = content.get("config")
        if not provider_value or not isinstance(config, dict):
            logger.warning("Invalid update_agent_settings_presets: provider=%r, config=%r", provider_value, config)
            return
        try:
            provider = Provider(provider_value)
        except ValueError:
            logger.warning("update_agent_settings_presets: unknown provider %r", provider_value)
            return

        # Defense in depth: strip hidden agent-settings fields from each preset
        # so they cannot be persisted via a frontend-authored payload. The
        # frontend does not know these fields exist (filtered from bootstrap),
        # but a stale or misbehaving client could still emit them. Stripping
        # them after persistence would let the rebroadcast leak them.
        presets = config.get("presets")
        if isinstance(presets, list):
            # Reject presets whose name is in RESERVED_PRESET_NAMES — these
            # slots are owned by ``twicc info presets`` (e.g. ``__defaults__``)
            # and must not be shadowed by a stored preset, even from a
            # hand-edited payload.
            config["presets"] = [
                p for p in presets
                if not (isinstance(p, dict) and p.get("name") in RESERVED_PRESET_NAMES)
            ]
            for preset in config["presets"]:
                if isinstance(preset, dict):
                    for hidden in AGENT_SETTINGS_HIDDEN_FROM_FRONTEND:
                        preset.pop(hidden, None)

        await sync_to_async(write_agent_settings_presets)(provider, config)

        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {
                    "type": "agent_settings_presets_updated",
                    "provider": provider.value,
                    "config": config,
                },
            },
        )

    async def _handle_update_seen_tips(self, content: dict) -> None:
        """Persist the seen-tips state and broadcast the change.

        Expected payload:
        ``{"type": "update_seen_tips", "seen_tips": {<key>: <iso_timestamp>, ...}}``

        Last-write-wins : no version / clock. Acceptable given the rarity
        of concurrent updates for this state.
        """
        state = content.get("seen_tips", {})
        if not isinstance(state, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in state.items()
        ):
            logger.warning("Invalid update_seen_tips payload, ignoring: %r", state)
            return

        await sync_to_async(write_seen_tips)(state)

        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {
                    "type": "seen_tips_updated",
                    "seen_tips": state,
                },
            },
        )

    async def _handle_acknowledge_provider_status(self, content: dict) -> None:
        """Record the user's dismissal of a provider-status toast and broadcast it.

        Expected payload::

            {"type": "acknowledge_provider_status",
             "provider": "<key>",
             "episode": {"started_at": "<iso>", "status": "<level> | operational"}}

        The write is refused silently — like the file module does — for an
        unknown provider, a malformed episode, or one that belongs to another
        incident than the current one; nothing is broadcast then. One
        acknowledgment settles the toast on every tab and device: they all
        receive the updated file and clear their copy.
        """
        state = await sync_to_async(acknowledge_incident)(content.get("provider"), content.get("episode"))
        if state is None:
            return
        await broadcast_providers_status(state)

    async def _handle_update_seen_help(self, content: dict) -> None:
        """Persist the seen-help state and broadcast the change.

        Mirrors :meth:`_handle_update_seen_tips`. Expected payload:
        ``{"type": "update_seen_help", "seen_help": {<key>: <iso_timestamp>, ...}}``
        Last-write-wins.
        """
        state = content.get("seen_help", {})
        if not isinstance(state, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in state.items()
        ):
            logger.warning("Invalid update_seen_help payload, ignoring: %r", state)
            return

        await sync_to_async(write_seen_help)(state)

        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {
                    "type": "seen_help_updated",
                    "seen_help": state,
                },
            },
        )

    async def _handle_session_viewed(self, content: dict) -> None:
        """Handle session_viewed notification from client.

        Expected content format:
        {
            "type": "session_viewed",
            "session_id": "sess-xxx",
            "viewed_at": "2026-04-13T20:53:05.123Z",  // client timestamp
            "reason": "deactivated"                     // why this was sent
        }

        Updates the session's last_viewed_at timestamp and broadcasts the change
        to all connected clients (for multi-device sync).
        """
        session_id = content.get("session_id")
        if not session_id:
            return

        from django.utils import timezone

        from twicc.core.models import Session
        from twicc.core.serializers import serialize_session

        now = timezone.now()

        rows = await run_under_db_write_lock(
            lambda: Session.objects.filter(id=session_id).aupdate(last_viewed_at=now)
        )
        if not rows:
            return

        from twicc.android_push.delivery import dismiss_sessions

        # Use the read timestamp so a delayed write preserves newer notifications.
        dismiss_sessions([session_id], sent_at=now.isoformat())

        session = await sync_to_async(Session.objects.filter(id=session_id).first)()
        if session and not session.hidden:
            await self.channel_layer.group_send(
                "updates",
                {
                    "type": "broadcast",
                    "data": {
                        "type": "session_updated",
                        "session": serialize_session(session),
                    },
                },
            )

    async def _handle_mark_session_read_state(self, content: dict) -> None:
        """Handle mark_session_read_state request from client.

        Expected content format:
        {
            "type": "mark_session_read_state",
            "session_id": "sess-xxx",
            "unread": true/false
        }

        Mark as read: sets last_viewed_at = now().
        Mark as unread: clears last_viewed_at. If last_new_content_at is null
        (old sessions without backfill), sets it to now() so the unread
        comparison works.
        """
        session_id = content.get("session_id")
        unread = content.get("unread")
        if not session_id or unread is None:
            return

        from django.utils import timezone

        from twicc.core.models import Session
        from twicc.core.serializers import serialize_session

        from django.db.models import Case, F, Value, When

        now = timezone.now()
        if unread:
            # Clear last_viewed_at; only set last_new_content_at if it was null
            rows = await run_under_db_write_lock(
                lambda: Session.objects.filter(id=session_id).aupdate(
                    last_viewed_at=None,
                    last_new_content_at=Case(
                        When(last_new_content_at__isnull=True, then=Value(now)),
                        default=F('last_new_content_at'),
                    ),
                )
            )
        else:
            rows = await run_under_db_write_lock(
                lambda: Session.objects.filter(id=session_id).aupdate(last_viewed_at=now)
            )
        if not rows:
            return

        if not unread:
            from twicc.android_push.delivery import dismiss_sessions

            dismiss_sessions([session_id], sent_at=now.isoformat())

        session = await sync_to_async(Session.objects.filter(id=session_id).first)()
        if session and not session.hidden:
            await self.channel_layer.group_send(
                "updates",
                {
                    "type": "broadcast",
                    "data": {
                        "type": "session_updated",
                        "session": serialize_session(session),
                    },
                },
            )

    async def _handle_changelog_seen(self, content: dict) -> None:
        """Persist that the user has seen the changelog for the given version."""
        version = content.get("version")
        if not version:
            return

        def _persist():
            from twicc.synced_settings import _settings_lock, read_synced_settings, write_synced_settings

            with _settings_lock:
                all_settings = read_synced_settings()
                all_settings["lastChangelogVersionSeen"] = version
                all_settings["_version"] = all_settings.get("_version", 0) + 1
                write_synced_settings(all_settings)

        await sync_to_async(_persist)()

    async def _handle_list_terminals(self, data):
        """Handle list_terminals request: return active tmux terminal indices (with labels) for a terminal context."""
        terminal_context = data.get("terminal_context")
        if not terminal_context:
            await self.send_json({"type": "error", "message": ui_message_text("Missing terminal_context", 'backend.websocket.terminal_context_required')})
            return

        from twicc.terminal import list_tmux_terminals

        terminals = await asyncio.to_thread(list_tmux_terminals, terminal_context)

        await self.send_json({
            "type": "terminal_list",
            "terminal_context": terminal_context,
            "terminals": [t.index for t in terminals],
            "labels": {str(t.index): t.label for t in terminals if t.label},
            "autoAttach": {str(t.index): True for t in terminals if t.auto_attach},
        })

    async def _handle_kill_terminal(self, data):
        """Handle kill_terminal request: kill a secondary terminal's tmux session and broadcast."""
        terminal_context = data.get("terminal_context")
        terminal_index = data.get("terminal_index")
        if not terminal_context or terminal_index is None:
            await self.send_json({"type": "error", "message": ui_message_text("Missing terminal_context or terminal_index", 'backend.websocket.terminal_fields_required')})
            return

        # Safety: never kill the main terminal via this handler
        if terminal_index == 0:
            await self.send_json({"type": "error", "message": ui_message_text("Cannot kill main terminal", 'backend.websocket.main_terminal_protected')})
            return

        from twicc.terminal import kill_tmux_terminal

        await asyncio.to_thread(kill_tmux_terminal, terminal_context, terminal_index)

        # Broadcast to all clients
        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {
                    "type": "terminal_killed",
                    "terminal_context": terminal_context,
                    "terminal_index": terminal_index,
                },
            },
        )

    async def _handle_rename_terminal(self, data):
        """Handle rename_terminal request: set a display label on a terminal's tmux session.

        For tmux terminals, the label is stored as a tmux user option and
        persists across reconnections. The rename is broadcast to all clients
        for cross-device sync.
        """
        terminal_context = data.get("terminal_context")
        terminal_index = data.get("terminal_index")
        label = data.get("label", "")
        if not terminal_context or terminal_index is None:
            await self.send_json({"type": "error", "message": ui_message_text("Missing terminal_context or terminal_index", 'backend.websocket.terminal_fields_required')})
            return

        from twicc.terminal import TERMINAL_LABEL_MAX_LENGTH, set_tmux_terminal_label

        # Sanitize: trim and truncate
        label = label.strip()[:TERMINAL_LABEL_MAX_LENGTH]

        await asyncio.to_thread(set_tmux_terminal_label, terminal_context, terminal_index, label)

        # Broadcast to all clients (including the sender, for confirmation)
        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {
                    "type": "terminal_renamed",
                    "terminal_context": terminal_context,
                    "terminal_index": terminal_index,
                    "label": label,
                },
            },
        )

    async def _handle_set_terminal_autoattach(self, data):
        """Handle set_terminal_autoattach: set/clear the auto-attach-into-children flag.

        The flag is stored as a tmux user option (persists across reconnections) and
        broadcast to all clients for cross-device sync. tmux-only by construction.
        """
        terminal_context = data.get("terminal_context")
        terminal_index = data.get("terminal_index")
        enabled = bool(data.get("enabled"))
        if not terminal_context or terminal_index is None:
            await self.send_json({"type": "error", "message": ui_message_text("Missing terminal_context or terminal_index", 'backend.websocket.terminal_fields_required')})
            return

        from twicc.terminal import set_tmux_terminal_autoattach

        await asyncio.to_thread(set_tmux_terminal_autoattach, terminal_context, terminal_index, enabled)

        # Broadcast to all clients (including the sender, for confirmation)
        await self.channel_layer.group_send(
            "updates",
            {
                "type": "broadcast",
                "data": {
                    "type": "terminal_autoattach_changed",
                    "terminal_context": terminal_context,
                    "terminal_index": terminal_index,
                    "enabled": enabled,
                },
            },
        )

    def _should_send(self, msg_type: str) -> bool:
        """Check if a message type should be sent to this client.

        Returns True if no subscribe filter is set (all messages pass)
        or if the given type is in the filter.
        """
        return not self._subscribe_filter or msg_type in self._subscribe_filter

    async def broadcast(self, event):
        """Handle broadcast events by sending data to the client.

        If the client connected with a ``subscribe`` filter, only messages
        whose type is in the filter are forwarded. Otherwise all messages
        are sent (default behavior for the TwiCC web UI).
        """
        data = event["data"]
        if not self._should_send(data.get("type", "")):
            return
        if data.get('type') == 'synced_settings_updated':
            from twicc.telemetry.activity import client_epoch
            data = {**data, 'telemetry_epoch': await sync_to_async(client_epoch)()}
        await self.send_json(data)


websocket_urlpatterns = [
    path("ws/tts/", NativeTtsConsumer.as_asgi()),
    # Terminal with session context
    path("ws/terminal/<str:project_id>/<str:session_id>/<int:terminal_index>/", terminal_application),
    # Terminal with project context only (no session)
    path("ws/terminal/<str:project_id>/<int:terminal_index>/", terminal_application),
    # Terminal with no project (global/workspace context)
    path("ws/terminal/<int:terminal_index>/", terminal_application),
    # Public live share stream (design §10, O4). Before ws/ so it isn't shadowed.
    path("ws/share/<str:token>/", ShareConsumer.as_asgi()),
    path("ws/", WSConsumer.as_asgi()),
]

# Django ASGI application for HTTP requests
django_asgi_app = DownloadCleanupMiddleware(get_asgi_application())


async def http_router(scope, receive, send):
    """Route ``/mcp`` to the raw-ASGI MCP endpoint; everything else to Django.

    The MCP endpoint is intentionally mounted *in front of* Django (no
    middleware, no urls.py, no SPA catch-all): it speaks its own streamable-HTTP
    protocol with its own token auth.
    """
    path = scope.get("path", "")
    if path in ("/mcp", "/mcp/"):
        from twicc.mcp.endpoint import handle_mcp

        await handle_mcp(scope, receive, send)
        return
    await django_asgi_app(scope, receive, send)


def websocket_lane_app(app):
    """Wrap the WebSocket ASGI ``app``: each connection runs in its own thread lane (``ws``).

    The lane is opened and entered before ``app`` (the session middleware, the
    consumer, its transport tasks and its connection cleanup all run in it) and
    closed when the connection ends (thread-lanes design §4.2). The server runs
    each connection in its own task, which ends with it: the lane is never reset.
    Lanes off: ``open_thread_lane`` returns ``None`` and nothing changes.
    """

    async def websocket_lane(scope, receive, send):
        lane = open_thread_lane("ws")
        enter_thread_lane(lane)
        try:
            await app(scope, receive, send)
        finally:
            close_thread_lane(lane)

    return websocket_lane


# Protocol router for HTTP and WebSocket
# SessionMiddlewareStack reads the session cookie from the WebSocket
# HTTP upgrade request, making session data available in the consumer's scope.
application = ProtocolTypeRouter(
    {
        "http": http_router,
        "websocket": websocket_lane_app(SessionMiddlewareStack(URLRouter(websocket_urlpatterns))),
    }
)

# Serve static files via BlackNoise, refreshed after each frontend build.
# Only the content-hashed
# Vite output (`/static/assets/`) is cached as immutable: the `public/` files
# keep their name across builds, so they get a short cache and are
# cache-busted by `?v=` in `resolvePublicAssetUrl` (frontend/src/utils/publicAsset.js).
application = FrontendStaticFiles(application, settings.FRONTEND_DIST_DIR)

# Common public-origin gate (peer-origin-routing design §9-§11): routes the
# External, Share, and Peer addresses. /share/ is served ONLY on the configured
# Share hostname; /peer/ ONLY on the configured Peer authority; a dedicated Peer
# authority serves nothing else. The gate reads the active settings cache, so
# an Apply in Settings takes effect on the next request with no restart. Wrapped
# ABOVE BlackNoise so rejected authorities never reach the /static/ mount.
from twicc.origin_gate import PublicOriginGate, ShareOnlyApp  # noqa: E402

application = PublicOriginGate(application, ShareOnlyApp(application))
