"""
Provider-agnostic file watcher for JSONL session files.

Each provider stores session files under a native directory layout below its
own ``projects_dir`` (e.g. Claude Code uses ``<claude home>/projects/``, resolved
from ``twicc.provider_homes``). A provider-specific subclass of
:class:`BaseSessionsWatcher` plugs that layout in by overriding
:meth:`BaseSessionsWatcher.parse_session_file` and setting the ``projects_dir``
instance attribute in its ``__init__``. The base class owns the watchfiles loop,
ORM updates, WebSocket broadcasts, full-text search indexing, and the
projects-dir polling phase — all generic across providers.

The watcher does not maintain a registry: each provider's orchestrator
instantiates and starts its own subclass directly (typically via a
provider-local ``get_watcher()`` singleton helper). The compute object
returned by :meth:`BaseSessionsWatcher.get_compute` carries both
``provider`` and ``compute_version``, so the watcher does not need to inject
those separately.
"""
from __future__ import annotations

import asyncio
import copy
import logging
import time
from collections.abc import Callable, Mapping
from contextvars import copy_context
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NamedTuple

from asgiref.sync import sync_to_async
from django.conf import settings
from channels.layers import get_channel_layer
from django.db import transaction
from django.utils import timezone
from watchfiles import Change

from twicc import search
from twicc.core.content_storage.readers import load_current
from twicc.core.content_storage.state import NATIVE_METADATA_FIELDS, native_metadata_row
from twicc.core.agent_runs import late_tree_rule_payloads
from twicc.core.models import Project, Session, SessionItem, SessionType
from twicc.core.services.session_rehome import has_pending_rehome, start_pending_rehome_effects
from twicc.core.session_queries import SpawnRef, spawn_display_names
from twicc.core.session_availability import session_unavailable_reason
from twicc.core.serializers import (
    serialize_project,
    serialize_session,
    serialize_live_session_items,
    serialize_session_item,
    serialize_session_items_metadata,
    session_compute_ready,
    session_items_metadata,
)
from twicc.core.prepared_models import prepared_first_only, prepared_get, prepared_refresh, prepared_reload
from twicc.logging_context import current_provider
from twicc.projectless import is_projectless
from twicc.projects import (
    announce_registered_project,
    ensure_worktree_link,
    load_project_directories,
    load_project_git_roots,
    counts_in_project,
    register_project,
    register_project_db_only,
    update_project_metadata as _update_project_metadata_sync,
    update_project_metadata_after_slice,
)
from twicc.providers.compute_executor import run_compute_sync
from twicc.providers.live_sync import LiveSyncLimits, LiveSyncResult, LiveSyncUpdates, SearchMessage, read_live_slice
from twicc.providers.session_change_queue import MigrationRelease, PathDrainTarget, SessionChangeQueue
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.db_connections import close_if_broken
from twicc.shared_file_watch import watch_directory
from twicc.sync_diagnostics import log_slow, sync_timing_context
from twicc.thread_lanes import ThreadLane, close_thread_lane, open_thread_lane, spawn_in_thread_lane
from twicc.providers.helpers import AgentSettings, get_provider_helpers
from twicc.providers.subagent_roots import resolve_flat_parent_id
from twicc.workspaces import auto_add_project_to_workspaces

if TYPE_CHECKING:
    from twicc.providers.compute_base import AgentStoppedUpdate, BaseSessionCompute, ToolResultUpdate

logger = logging.getLogger(__name__)


def _sync_live_session_items(
    compute: BaseSessionCompute, session_id: str, path: Path, limits: LiveSyncLimits, timeline_since=None,
    verified_final_refs=None,
    get_input_origins=None,
    read_path: Path | None = None,
    *,
    session: Session | None = None,
    parent_metadata: dict | None = None,
):
    """Apply one live batch on the compute worker. ``session`` and ``parent_metadata``: the rows
    the caller read under the same lease (:meth:`BaseSessionCompute.sync_session_slice`); without
    ``session``, the slice loads the ORM row itself."""
    rows = {"session": session} if session is not None else {}
    if parent_metadata is not None:
        rows["parent_metadata"] = parent_metadata
    return compute.sync_session_slice(
        session_id, read_path if read_path is not None else path, limits=limits, timeline_since=timeline_since,
        verified_final_refs=verified_final_refs, get_input_origins=get_input_origins, **rows,
    )


# The content prefetch skips a backlog larger than this. Its cost grows with the bytes (read, decode,
# hash: about 6 ms per MiB, a 17.7 MB Codex line costs ~100 ms on the change's thread, most of it
# holding the GIL), its gain with the index pages it warms: one per new line, a few milliseconds of
# lock at most. Live slices carry a few KiB; at 1 MiB the prefetch still costs no more than it saves.
PREFETCH_MAX_BYTES = 1024 * 1024


def _prefetch_new_line_digests(provider: str, path: Path, offset: int, size: int | None, line_limit: int) -> int:
    """Warm the content digest index for the lines the next slice of ``path`` stores. Pure performance.

    Runs before the DB write lock, on the change's own thread. Reads the lines the slice will read
    (from ``offset``, bounded the same way), takes their source texts as the slice stores them
    (:meth:`~twicc.providers.helpers.BaseProviderHelpers.source_line`), and runs their digest
    lookup (:func:`~twicc.core.content_storage.references.prefetch_content_ids`). The slice then
    finds the index pages in the OS cache. A wrong guess (other lines, a text the slice rewrites)
    costs one useless read; the result is never used. ``size`` is the source size when the caller
    read it (``None``: read here). Nothing is read when the source has no new bytes or more than
    :data:`PREFETCH_MAX_BYTES` of them. Returns the number of texts looked up.
    """
    from twicc.core.content_storage.references import prefetch_content_ids

    pending = (path.stat().st_size if size is None else size) - offset
    if pending <= 0 or pending > PREFETCH_MAX_BYTES:
        return 0
    source_line = get_provider_helpers(provider).source_line
    texts = set()
    limits = LiveSyncLimits(line_limit, PREFETCH_MAX_BYTES)
    for record in read_live_slice(path, offset=offset, limits=limits).records:
        line = record.decode('utf-8', errors='replace').strip()
        if line:
            texts.add(source_line(line))
    if texts:
        prefetch_content_ids(texts)
    return len(texts)


class SessionChangeResult(NamedTuple):
    """Queue disposition is independent of whether search needs an update."""
    disposition: Literal['drained', 'ready', 'deferred', 'failed']
    source_generation: object | None = None
    end_offset: int = 0
    indexing: IndexingRequest | None = None


class _SourceSnapshot(NamedTuple):
    identity: tuple[int, int]
    size: int
    prefix: bytes
    suffix: bytes
    end_offset: int


class _SourceObservation(NamedTuple):
    snapshot: _SourceSnapshot
    replaced: bool


class _PendingSourceRelease(NamedTuple):
    release: MigrationRelease
    event_token: int


def _read_source_snapshot(
    path: Path, previous: _SourceSnapshot | None, *, identity: tuple[int, int] | None = None,
) -> _SourceObservation:
    """Capture a watermark and compare bounded evidence from the same file handle.

    Metadata-only changes do not establish replacement. Compare the previous
    suffix at its original offset, so appends preserve the source generation.
    This samples append-only history; it cannot detect arbitrary interior edits.
    A prepared source supplies its physical identity instead of a temporary inode.
    """
    import os
    with path.open('rb') as source:
        stat = os.fstat(source.fileno())
        size = stat.st_size
        prefix = source.read(min(size, 4096))
        source.seek(max(0, size - 4096))
        suffix = source.read(min(size, 4096))
        if identity is None:
            identity = (stat.st_dev, stat.st_ino)
        replaced = previous is not None and (
            previous.identity != identity or size < previous.size
            or not prefix.startswith(previous.prefix)
        )
        if previous is not None and not replaced:
            if size == previous.size:
                previous_suffix = suffix
            else:
                source.seek(previous.size - len(previous.suffix))
                previous_suffix = source.read(len(previous.suffix))
            replaced = previous_suffix != previous.suffix
        end = size
        while end:
            start = max(0, end - 65536)
            source.seek(start)
            block = source.read(end - start)
            newline = block.rfind(b'\n')
            if newline >= 0:
                end = start + newline + 1
                break
            end = start
        return _SourceObservation(_SourceSnapshot(identity, size, prefix, suffix, end), replaced)


# Polling intervals (seconds) for the "waiting for projects dir" phase.
PROJECTS_DIR_POLL_INTERVAL = 30
PROJECTS_DIR_POLL_INTERVAL_FAST = 5
# How long fast-polling stays engaged after a request.
FAST_POLL_DURATION = 30


class ParsedSessionFile:
    """Identity of a session file as recognized by a provider.

    Built by :meth:`BaseSessionsWatcher.parse_session_file`, which may
    inspect both the path and (optionally) the file content. Codex for
    instance reads the first JSONL line to recover ``project_id`` from
    the session's ``cwd``, since the file path itself does not encode it.

    ``title`` is an optional initial title supplied by the provider's
    parse step (e.g. read from Codex's state DB) — used only when the
    session is created for the first time, ignored on later events.

    ``projectless_folder`` is the session folder of a projectless session
    (``twicc.projectless``), None otherwise. ``row_ready`` False means the
    event must not create a session row yet: the file does not say its
    project (a Claude Code transcript with header lines and no ``cwd``).
    """
    __slots__ = (
        'compute_ready_on_create',
        'file_path',
        'parent_session_id',
        'project_id',
        'projectless_folder',
        'row_ready',
        'session_id',
        'title',
        'type',
    )

    def __init__(
        self,
        project_id: str,
        session_id: str,
        type: SessionType,
        file_path: str,
        parent_session_id: str | None = None,
        title: str | None = None,
        compute_ready_on_create: bool = True,
        projectless_folder: str | None = None,
        row_ready: bool = True,
    ):
        self.project_id = project_id
        self.session_id = session_id
        self.type = type
        self.parent_session_id = parent_session_id
        # Provider-relative path (relative to the watcher's ``projects_dir``).
        self.file_path = file_path
        self.title = title
        self.compute_ready_on_create = compute_ready_on_create
        self.projectless_folder = projectless_folder
        self.row_ready = row_ready


class IndexingRequest(NamedTuple):
    """Side-effect payload returned by :meth:`BaseSessionsWatcher.sync_and_broadcast`.

    Describes a Tantivy full-text indexing pass the caller should run AFTER
    releasing the DB write lock. Tantivy I/O is unrelated to the SQLite DB
    we serialise with the lock, so holding the lock across the indexing
    call would block every other DB writer for nothing (and the index
    pass on a long session can take several hundred ms — `reindex_session`
    rewrites the whole session). Returning the request lets the watcher
    main loop schedule the work outside the lock.
    """
    session_id: str
    new_line_nums: list[int]
    title_changed: bool
    # One of the new lines is a user message: a title check may be due.
    new_user_messages: bool = False
    # The new chat messages to index, from the slice itself (no read back).
    search_messages: tuple[SearchMessage, ...] = ()


# ---- @sync_to_async helpers (stateless, no provider coupling) ----

@sync_to_async
def update_project_metadata(project: Project) -> None:
    """Update project sessions_count, mtime, and total_cost from its sessions."""
    _update_project_metadata_sync(project.id)


# The point reads below run for every watcher event (a session up to three times): each one is a
# prepared statement (``twicc.core.prepared_models``), the row ``Model.objects.get(id=...)`` loads,
# without building and compiling the QuerySet again.


@sync_to_async
def get_project_by_id(project_id: str) -> Project | None:
    """Get a project by ID, or None if not found."""
    try:
        return prepared_get(Project, project_id)
    except Project.DoesNotExist:
        return None


@sync_to_async
def get_session_by_id(session_id: str) -> Session | None:
    """Get a session by ID, or None if not found."""
    try:
        return prepared_get(Session, session_id)
    except Session.DoesNotExist:
        return None


@sync_to_async
def check_file_has_content_async(file_path: Path) -> bool:
    """Check if a JSONL file has any valid lines (async wrapper).

    Decoded with ``errors="replace"`` so invalid UTF-8 can't raise
    ``UnicodeDecodeError`` (a ``ValueError``, not an ``OSError``); mirrors
    :func:`twicc.sync_helpers.check_file_has_content`.
    """
    if not file_path.exists():
        return False

    with open(file_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.strip():
                return True
    return False


@sync_to_async
def get_session_items(session: Session, line_nums: list[int]) -> list[dict]:
    """Get full session items (with content) by line_nums."""
    if not line_nums:
        return []
    items = SessionItem.objects.filter(
        session=session,
        line_num__in=line_nums,
    ).order_by("line_num")
    items = list(items)
    load_current(items)
    return [serialize_session_item(item) for item in items]


@sync_to_async
def get_items_metadata(session: Session, line_nums: list[int]) -> list[dict]:
    """Get metadata (without content) for specific items by line_nums."""
    if not line_nums:
        return []
    return serialize_session_items_metadata(SessionItem.objects.filter(
        session=session,
        line_num__in=line_nums,
    ))


@sync_to_async
def refresh_session(session: Session) -> Session:
    """Refresh session from database."""
    prepared_refresh(session)
    return session


@sync_to_async
def refresh_project(project: Project) -> Project:
    """Refresh project from database."""
    prepared_refresh(project)
    return project


class SliceReads(NamedTuple):
    """What the broadcasts after a live slice read back, in one pass (:func:`read_after_slice`)."""
    new_items: list[dict]  # serialized new items, when the session's content is pushed
    updated_metadata: list[dict]  # metadata of the modified items, sent with the new ones
    moved_project: Project | None = None


def _read_after_slice(session: Session, project: Project, parent_session: Session | None,
                      new_line_nums: list[int], modified_line_nums: list[int], is_subagent: bool,
                      new_contents: Mapping[int, str] | None = None, *, refresh_parent: bool = False) -> SliceReads:
    """Refresh ``session`` (and, for fresh lines of a published session, ``project``, then
    updated, and with ``refresh_parent`` the parent of a subagent), and read the items the
    broadcasts send. Updates the given rows in place. ``new_contents`` holds the text the slice
    stored for its new lines (``LiveSyncUpdates.new_contents``): only their metadata are read
    back. The caller sets ``refresh_parent`` from :func:`parent_changed_by_slice`: the parent row
    is then read again, every field (it may be the narrow row of :func:`_locked_slice`). Without
    it, ``parent_session`` stays as passed: only the availability gate reads it (its ``id`` and
    ``unavailable_reason``)."""
    # ``session`` still holds the row as it was before the slice.
    counted_before = counts_in_project(session)
    # Each refresh is one prepared statement (``twicc.core.prepared_models``): the slice runs it every time.
    prepared_refresh(session)
    moved_project = None
    if project.pk != session.project_id:
        moved_project = project = prepared_get(Project, session.project_id)
    if not new_line_nums or not (session.user_message_count > 0 or is_subagent):
        return SliceReads([], [], moved_project)
    new_items = updated_metadata = []
    if not session.hidden and session_unavailable_reason(session, parent=parent_session) is None:
        if new_contents is not None and set(new_line_nums) <= new_contents.keys():
            new_items = serialize_live_session_items(session.id, new_line_nums, new_contents)
        else:
            items = list(SessionItem.objects.filter(session=session, line_num__in=new_line_nums).order_by("line_num"))
            load_current(items)
            new_items = [serialize_session_item(item) for item in items]
        if new_items and modified_line_nums:
            updated_metadata = session_items_metadata(session.id, modified_line_nums)
    if is_subagent and parent_session and refresh_parent:
        # Every field, the deferred ones of a narrow row included (a refresh reloads the loaded ones only).
        prepared_reload(parent_session)
    if moved_project is None:
        prepared_refresh(project)
    # A subagent never counts in its project's sessions or date: no recount for it.
    if not is_subagent:
        update_project_metadata_after_slice(project, recount=counted_before != counts_in_project(session))
    return SliceReads(new_items, updated_metadata, moved_project)


async def read_after_slice(*args, **kwargs) -> SliceReads:
    """:func:`_read_after_slice` on the writer's own worker, under the lease the slice holds.

    One hop instead of one shared-thread call per read: each of those queued behind the shared
    thread's other work while the write lock stayed held.
    """
    return await run_compute_sync(_read_after_slice, *args, **kwargs)


def parent_changed_by_slice(parent_session: Session | None, updates: LiveSyncUpdates) -> bool:
    """Whether a subagent's slice changed its parent's row: a plan doc folded into its
    ``plan_paths``, or a title directive aimed at it. A live slice writes no other field of the
    parent (its costs go out with ``statistics_updated``): only then is the parent read and sent."""
    return parent_session is not None and (
        updates.folded_ancestor_id == parent_session.id
        or parent_session.id in updates.title_updated_session_ids
    )


# The columns of a subagent's parent that a live slice uses before its reads after the slice: the
# availability gate (``unavailable_reason``), the parent frame's gate (``hidden``, read again with
# the row when the frame is sent) and the slice's ancestry (its native metadata row).
PARENT_ROW_FIELDS = tuple(dict.fromkeys((*NATIVE_METADATA_FIELDS, "unavailable_reason", "hidden")))

ParentFailure = Literal["unresolved", "missing"]


def _read_slice_parent(parent_session_id: str | None) -> tuple[str | None, Session | None]:
    """A subagent's root id (:func:`resolve_flat_parent_id`, ``None`` for an unresolved ancestry)
    and its narrow row (:data:`PARENT_ROW_FIELDS`, other fields deferred; ``None`` when it is gone).

    Prepared statements (``twicc.core.prepared_models``): one per ancestor for the root lookup,
    one for the row. Never read a deferred field of the row: each one costs a query.
    """
    root_id = resolve_flat_parent_id(parent_session_id)
    if root_id is None:
        return None, None
    return root_id, prepared_first_only(Session, root_id, PARENT_ROW_FIELDS)


def _log_parent_failure(parsed: ParsedSessionFile, failure: ParentFailure) -> None:
    if failure == "unresolved":
        logger.debug("Skipping subagent %s: unresolved root ancestry", parsed.session_id)
    else:
        # Parent session not yet synced, skip for now
        logger.debug(
            f"Skipping subagent {parsed.session_id}: "
            f"parent session {parsed.parent_session_id} not found"
        )


class LockedSlice(NamedTuple):
    """What :func:`_locked_slice` did, in order. A step that did not run leaves its fields at their default."""
    # ``None``: the session has no row yet, or its parent failed (``parent_failure``); nothing else ran
    session: Session | None
    project: Project | None = None
    # The project row was just created: the slice did not run, the caller announces the project first.
    project_created: bool = False
    project_had_no_directory: bool = False
    old_title: str | None = None
    bounded: bool = False
    limit: int = 500
    result: LiveSyncResult | None = None
    reads: SliceReads | None = None
    # Raised by the reads after the slice: the caller raises it after the slice's committed steps.
    read_error: BaseException | None = None
    # A subagent's parent, read first: its resolved root id (``None``: unresolved ancestry) and its
    # row. The narrow row (``PARENT_ROW_FIELDS``) once the session row is found, every field for the
    # creation path (the new row links to it).
    parent_root_id: str | None = None
    parent_session: Session | None = None
    # Why a subagent's slice stopped before its session read: no resolved root, or no root row.
    parent_failure: ParentFailure | None = None


def _waits_for_directory(project: Project) -> bool:
    """Whether a session event may still set the project directory.

    Never for the projectless project: it has no directory, and every event
    of its sessions would refresh the project row for nothing.
    """
    return not project.directory and not is_projectless(project.id)


def _locked_slice(
    compute: BaseSessionCompute, session_id: str, project_id: str, path: Path, line_limit: int,
    timeline_since, verified_final_refs, get_input_origins, read_path: Path | None,
    parent_session_id: str | None, is_subagent: bool,
    committed: Callable[[Session, LiveSyncResult], None],
) -> LockedSlice:
    """The locked database work of a live slice, in one call on the writer's worker.

    In order: for a subagent, its root's resolution and row (from ``parent_session_id``, the
    parent its file names); the session read, the project registration (its database half), the
    slice and the reads after it (:func:`_read_after_slice`). Each was its own hop from the event
    loop to a thread and back (about 1.4 ms each, writer lock held). It stops after a step whose
    outcome needs the event loop before the next one: a subagent without a resolved root or a
    root row (before any write), no session row (the creation path), or a project row just
    created (announced before the slice). ``committed`` gets the slice's session (as it was
    before the slice) and result as soon as the slice committed, before the reads: it records the
    committed provider facts on the event loop, which a slow read cannot delay. A failed read is
    returned, not raised: the slice committed, its follow-up runs first.

    The slice gets the session row read here (a copy: this one stays the row before the slice)
    and the parent's native metadata row: nothing writes either between their read and the slice
    start, under the same lease.
    """
    parent = root_id = None
    if is_subagent:
        root_id, parent = _read_slice_parent(parent_session_id)
        if root_id is None:
            return LockedSlice(None, parent_failure="unresolved")
        if parent is None:
            return LockedSlice(None, parent_root_id=root_id, parent_failure="missing")
    try:
        session = prepared_get(Session, session_id)
    except Session.DoesNotExist:
        # The creation path links the new row to its parent: the whole row, as a full read gave it.
        return LockedSlice(None, parent_root_id=root_id,
                           parent_session=None if parent is None else prepared_get(Session, parent.pk))
    project, project_created, _adopted = register_project_db_only(session.project_id)
    project_had_no_directory = _waits_for_directory(project)
    if project_created:
        return LockedSlice(session, project, True, project_had_no_directory,
                           parent_root_id=root_id, parent_session=parent)
    old_title = session.title
    bounded = session.compute_version == compute.compute_version
    limit = line_limit if bounded else 500
    result = _sync_live_session_items(compute, session.id, path, LiveSyncLimits(limit), timeline_since,
                                      verified_final_refs, get_input_origins,
                                      **({"read_path": read_path} if read_path is not None else {}),
                                      session=copy.copy(session),
                                      parent_metadata=None if parent is None else native_metadata_row(parent))
    # The reads below refresh ``session`` in place: the hook gets the row as it was before the slice.
    committed(copy.copy(session), result)
    # As between two hops: never read inside a transaction the slice left open.
    close_if_broken()
    updates = result.updates
    try:
        reads = _read_after_slice(session, project, parent, updates.new_line_nums,
                                  updates.modified_line_nums, is_subagent, dict(updates.new_contents),
                                  refresh_parent=parent_changed_by_slice(parent, updates))
    except BaseException as error:  # noqa: BLE001 - raised by the caller, after the committed steps
        return LockedSlice(session, project, False, project_had_no_directory, old_title, bounded, limit, result,
                           read_error=error, parent_root_id=root_id, parent_session=parent)
    return LockedSlice(session, project, False, project_had_no_directory, old_title, bounded, limit, result, reads,
                       parent_root_id=root_id, parent_session=parent)


def _ensure_projectless_folder(folder: str | None) -> None:
    """Give the session folder of a new projectless row its trust row, in the row's transaction."""
    if folder is not None:
        from twicc.core.services.projectless_folders import ensure_folder_sync

        ensure_folder_sync(folder)


async def broadcast_message(channel_layer, message: dict) -> None:
    """Broadcast a message to all connected WebSocket clients."""
    await channel_layer.group_send(
        "updates",
        {
            "type": "broadcast",
            "data": message,
        },
    )


async def broadcast_agent_run_outcome(
    channel_layer,
    *,
    root_session_id: str,
    project_id: str,
    run_state_payloads: list[dict],
    stopped_updates: list[AgentStoppedUpdate],
) -> None:
    """Broadcast the output of one stop step (design §6.3).

    ``agent_run_state`` for each payload, always; then, for each stopped
    agent whose ``last_stopped_at`` was stamped, the child's
    ``session_updated`` (unless hidden) and ``agent_stopped``. An unstamped
    update (guard refusal, null stop time) changed nothing to broadcast.
    The caller fires the stop hook itself when it needs it (the watcher
    does, the Stop-button handler does not). Sends through this module's
    ``broadcast_message``, looked up at call time.
    """
    for payload in run_state_payloads:
        await broadcast_message(channel_layer, {**payload, "type": "agent_run_state", "project_id": project_id})
    for stopped in stopped_updates:
        if not stopped.stamped:
            continue
        stopped_session = await get_session_by_id(stopped.agent_session_id)
        if stopped_session and not stopped_session.hidden:
            await broadcast_message(channel_layer, {
                "type": "session_updated",
                "session": serialize_session(stopped_session),
            })
        await broadcast_message(channel_layer, {
            "type": "agent_stopped",
            "agent_session_id": stopped.agent_session_id,
            "stopped_at": stopped.stopped_at.isoformat(),
            "root_session_id": root_session_id,
        })


async def broadcast_agent_link_updates(agent_link_updates, session, project_id, channel_layer, sent_interactions=None):
    """Broadcast committed links and newly visible interactions through one shared path."""
    if sent_interactions is None:
        sent_interactions = set()
    if not agent_link_updates:
        return
    root_session_id = session.parent_session_id or session.id
    slugs_by_id = await sync_to_async(
        lambda ids: dict(
            Session.objects.filter(id__in=ids).values_list("id", "slug")
        )
    )([update.agent_id for update in agent_link_updates])
    # ``display_name`` is the launcher's own name for the agent
    # (see utils/agentLabel.js). Resolved here too, so a live
    # agent's tab and tree node read the same as after a reload
    # instead of falling back to its id until the next fetch.
    display_names = await sync_to_async(spawn_display_names)(
        [
            SpawnRef(update.parent_session_id, update.tool_use_line_num, update.tool_use_id)
            for update in agent_link_updates
        ],
        get_provider_helpers(session.provider),
    )
    for update in agent_link_updates:
        await broadcast_message(channel_layer, {
            "type": "agent_link_created",
            "parent_session_id": update.parent_session_id,
            "root_session_id": root_session_id,
            "agent_session_id": update.agent_id,
            "agent_slug": slugs_by_id.get(update.agent_id),
            "display_name": display_names.get(
                (update.parent_session_id, update.tool_use_id)
            ),
            "tool_use_id": update.tool_use_id,
            "tool_use_line_num": update.tool_use_line_num,
            "is_background": update.is_background,
            "started_at": update.started_at.isoformat() if update.started_at else None,
            "project_id": project_id,
        })
        late_payloads = await sync_to_async(late_tree_rule_payloads)(
            root_session_id, update.agent_id,
        )
        for payload in late_payloads:
            key = (payload["owner_session_id"], payload["tool_use_id"])
            if key in sent_interactions:
                continue
            sent_interactions.add(key)
            await broadcast_message(channel_layer, {
                **payload, "type": "agent_interaction", "project_id": project_id,
            })



class BaseSessionsWatcher:
    """Provider-agnostic file watcher for JSONL session files.

    Subclasses set :attr:`projects_dir` and implement :meth:`parse_session_file`
    and :meth:`get_compute`. The base orchestrates everything else:
    incremental sync via the compute object, broadcast of session/project
    updates, full-text search indexing, and the projects-dir polling phase
    used while the directory does not yet exist.

    :meth:`request_fast_poll` and :meth:`stop_watcher` use per-instance
    events so multiple providers can run watchers in parallel without
    stepping on each other.
    """

    # Set by each subclass's ``__init__`` from ``twicc.provider_homes`` — an
    # instance attribute resolved at instantiation, never a class-level constant
    # evaluated at import (the provider home is configurable per instance).
    projects_dir: Path

    # The consumer's lane name. Each provider subclass adds its provider:
    # ``session-change-consumer:<provider>``.
    consumer_lane_name = 'session-change-consumer'

    def __init__(self) -> None:
        self.timeline_since = timezone.now()
        self._stop_event: asyncio.Event | None = None
        self._boost_event: asyncio.Event | None = None
        self._fast_poll_until: float = 0.0
        # Serialises the live event loop with out-of-band replays
        # (:meth:`process_path`): one file event is processed at a time.
        self._change_lock = asyncio.Lock()
        self._channel_layer = None
        self._queue = SessionChangeQueue()
        self._consumer_task: asyncio.Task | None = None
        # One lane per lifecycle for every consumer pass (see ``_ensure_consumer``).
        self._consumer_lane: ThreadLane | None = None
        self._wake_tasks: set[asyncio.Task] = set()
        from twicc.providers.launcher_lookup import LauncherLookupResolver
        self._launcher_resolver = LauncherLookupResolver(on_resolved=self._broadcast_resolved_launcher_links)
        self._launcher_resolver_task: asyncio.Task | None = None
        self._pending_launcher_lookups = []
        self._source_lock = asyncio.Lock()
        self._sources: dict[Path, _SourceSnapshot] = {}
        self._replaced_paths: set[Path] = set()
        self._parsed_paths: dict[Path, ParsedSessionFile] = {}
        self._deleted_parsed_paths: dict[Path, ParsedSessionFile] = {}
        self._pending_source_releases: dict[Path, dict[str, _PendingSourceRelease]] = {}
        self._line_limits: dict[Path, int] = {}

    # ------------------------------------------------------------------
    # Provider extension surface — overridden by each subclass
    # ------------------------------------------------------------------

    async def parse_session_file(self, path: Path) -> ParsedSessionFile | None:
        """Identify a JSONL file as a provider-recognized session.

        Returns ``None`` if ``path`` does not match any known layout for
        this provider (the watcher silently skips such paths). The
        returned ``file_path`` must be the path relative to
        :attr:`projects_dir`.

        Implementations may need to read the file (e.g. Codex extracts
        ``project_id`` from the first JSONL line); they should offload
        any blocking I/O via :func:`asyncio.to_thread`.
        """
        raise NotImplementedError

    def get_compute(self) -> BaseSessionCompute:
        """Return the provider's compute singleton.

        Used for:

        - new-line ingestion via
          :meth:`~twicc.providers.compute_base.BaseSessionCompute.sync_session_slice`,
        - reading provider metadata (:attr:`provider`,
          :attr:`compute_version`) when creating fresh ``Session`` rows
          and when looking up the matching helpers for search indexing.
        """
        raise NotImplementedError

    async def _fetch_initial_title(self, parsed: ParsedSessionFile) -> str | None:
        """Optional hook : fetch an initial title for a newly-discovered session.

        Called by :meth:`sync_and_broadcast` exactly once per new session
        (never on subsequent JSONL modify events). Subclasses that have
        an out-of-band title source (e.g. the Codex state DB) override
        this. Default returns ``None`` — no out-of-band title.
        """
        return None

    async def defer_session_change(self, parsed: ParsedSessionFile) -> bool:
        """Whether to skip this file event for now (provider hook, default: never).

        A provider that rewrites a session's history under a lock (Codex's
        rollout migration) answers ``True`` while that session is being
        rebuilt: the event is dropped instead of queueing the whole watcher
        behind the lock, and the provider replays the file through
        :meth:`process_path` once the session is released.
        """

        return False

    async def _after_tool_result_broadcast(self, update: ToolResultUpdate) -> None:
        """Hook fired right after a ``tool_state`` broadcast.

        Default implementation is a no-op. Claude Code overrides this to
        clean up the agent manager's ``_active_tools`` registry when a
        ``tool_result`` appears in JSONL but no PostToolUse hook ever
        fired (e.g. CLI-side validation rejection).
        """
        return

    async def _after_compaction_synced(self, session_id: str) -> None:
        """Hook fired once per live batch that ingested a COMPACT_SUMMARY line.

        Default implementation is a no-op. Codex overrides this to notify
        its agent manager that a compaction landed, so a live agent that
        triggered a manual ``/compact`` can leave its ``ASSISTANT_TURN``.
        Fires only on the live incremental-sync path (never on the
        background recompute), so the signal is never replayed.
        """
        return

    async def _after_agents_stopped(
        self, session_id: str, stopped_agent_ids: list[str],
    ) -> None:
        """Hook fired when a live batch stopped subagents of the tree rooted at ``session_id``.

        ``session_id`` is the tree root's id, whatever file was synced (only
        the root has a live process; a rule-5 stop comes from the child's own
        file). ``stopped_agent_ids`` are the agents for which the batch's
        stop step (``run_stop_step``) closed a run and that no longer run —
        whether or not their ``last_stopped_at`` was stamped. Default
        implementation is a no-op. Codex overrides this to drop the children
        from a live root's set of running subagents and release its subagent
        hold. Live incremental-sync path only; implementations must never
        block the ingest path on agent locks (fire-and-forget a task
        instead).
        """
        return

    async def _after_agents_resumed(
        self, session_id: str, agents: list[tuple[str, str]],
    ) -> None:
        """Hook fired when a live batch resumed subagents of the tree rooted at ``session_id``.

        ``session_id`` is the tree root's id, whatever file was synced (only
        the root has a live process). ``agents`` are the ``(agent_id,
        agent_path)`` pairs of the interactions the batch created with
        ``opens_run`` (a Codex ``followup_task`` on an idle agent). Fired in
        the broadcast block before :meth:`_after_agents_stopped`. Default
        implementation is a no-op. Codex overrides this so a live root puts
        a resumed child back in its set of running subagents. Live
        incremental-sync path only; implementations must never block the
        ingest path on agent locks (fire-and-forget a task instead).
        """
        return

    def _after_live_slice_committed(self, session: Session, result: LiveSyncResult) -> None:
        """Record committed provider facts synchronously before any later await."""
        return

    def _overrides_hook(self, name: str) -> bool:
        """Whether this watcher replaces the base no-op hook ``name`` (its class, or the instance itself)."""
        return name in vars(self) or getattr(type(self), name) is not getattr(BaseSessionsWatcher, name)

    async def _after_new_lines_synced(
        self,
        session: Session,
        new_line_nums: list[int],
        tool_result_updates: list[ToolResultUpdate],
    ) -> None:
        """Hook fired once per live batch that ingested fresh JSONL lines.

        Default implementation is a no-op. Claude Code overrides this to
        derive hybrid-session state signals (user message → assistant turn,
        ``turn_duration`` → user turn, tool results → pending cleared) from
        the just-computed items. Live incremental-sync path only, like
        :meth:`_after_compaction_synced`. Implementations must never block
        the ingest path on agent locks (fire-and-forget a task instead).
        """
        return

    async def _after_any_new_lines_synced(
        self,
        session: Session,
        new_line_nums: list[int],
        shell_records: tuple = (),
    ) -> None:
        """Hook fired once per live batch of fresh lines, subagent files included.

        ``shell_records`` are the batch's own ``(line_num, parsed)`` records that can announce a
        background shell (``LiveSyncUpdates.shell_records``), so the hook reads no line back.

        Unlike :meth:`_after_new_lines_synced` (top-level files only), this
        one also sees subagent transcripts — for signals whose owner is a live
        agent whatever file carries them (Codex: a subagent's background
        shell exiting, written to the subagent's own rollout). Default:
        no-op. Same rules: live path only, never block the ingest path.
        """
        return

    async def maybe_handle_special_change(
        self,
        path: Path,
        change_type: Change,
        channel_layer,
    ) -> bool:
        """Hook for provider-specific path patterns that aren't ``.jsonl`` files.

        Called for every change before the default ``.jsonl`` handling.
        Returning ``True`` consumes the event (default loop ``continue``);
        returning ``False`` lets the base watcher proceed with its normal
        dispatch (skip non-jsonl, parse session file, sync, broadcast).

        Default implementation is a no-op that returns ``False``. Claude
        Code overrides this to detect direct children of
        :attr:`projects_dir` as project directories and broadcast their
        creation/deletion as ``project_*`` events.
        """
        return False

    # ------------------------------------------------------------------
    # Per-instance event accessors
    # ------------------------------------------------------------------

    def get_stop_event(self) -> asyncio.Event:
        """Get or create the stop event for this watcher instance."""
        if self._stop_event is None:
            self._stop_event = asyncio.Event()
        return self._stop_event

    def get_boost_event(self) -> asyncio.Event:
        """Get or create the boost event used to wake the polling loop."""
        if self._boost_event is None:
            self._boost_event = asyncio.Event()
        return self._boost_event

    def request_fast_poll(self, duration: float = FAST_POLL_DURATION) -> None:
        """
        Shorten the projects-dir poll interval for ``duration`` seconds.

        Called when something likely to create the watcher's
        :attr:`projects_dir` is about to happen (e.g. starting a Claude
        Code SDK session). Cheap no-op when the watcher is already past
        the polling phase — the boost event is consumed only by that
        phase's wait loop.
        """
        deadline = time.monotonic() + duration
        self._fast_poll_until = max(self._fast_poll_until, deadline)
        self.get_boost_event().set()

    def stop_watcher(self) -> None:
        """Signal this watcher instance to stop."""
        if self._stop_event is not None:
            self._stop_event.set()
        self._queue.close(cancel_pending=self._consumer_task is None)
        for task in self._wake_tasks:
            task.cancel()
        # Wake the polling loop if it's currently sleeping.
        if self._boost_event is not None:
            self._boost_event.set()

    # ------------------------------------------------------------------
    # Session creation (uses provider/compute_version from the compute)
    # ------------------------------------------------------------------

    @transaction.atomic
    def create_session_sync(
        self,
        parsed: ParsedSessionFile,
        project: Project,
        parent_session: Session | None = None,
        agent_settings: AgentSettings | None = None,
    ) -> Session:
        """Create a session or subagent in the database (sync).

        Wrap with :func:`sync_to_async` at the call site. ``provider`` and
        ``compute_version`` are read from the compute singleton, so the
        owning provider stays in one place.
        """
        from twicc.pending_session_attributes import (
            get_pending_session_attributes,
            pop_pending_session_attributes,
        )

        from twicc.core.content_storage.ingestion import initialize_ingestion_session
        from twicc.core.content_storage.policy import CONTENT_STORAGE_VERSION

        from twicc.providers.live_aggregates import apply_contribution_changes, session_contribution

        compute = self.get_compute()
        # A provider can give the row another project than the parsed one (Claude Code: the
        # parent's): the row stores a session folder only when its project is projectless.
        projectless_folder = parsed.projectless_folder if is_projectless(project.id) else None
        if parsed.type == SessionType.SUBAGENT:
            if parent_session is None:
                raise ValueError("parent_session is required for subagents")
            session = Session.objects.create(
                id=parsed.session_id,
                project=project,
                provider=compute.provider,
                file_path=parsed.file_path,
                type=SessionType.SUBAGENT,
                parent_session=parent_session,
                projectless_folder=projectless_folder,
                content_storage_version=CONTENT_STORAGE_VERSION,
                compute_version=(
                    compute.compute_version if parsed.compute_ready_on_create else None
                ),
            )
            _ensure_projectless_folder(projectless_folder)
            initialize_ingestion_session(session, invalidate=True, invalidate_mappings=True)
            apply_contribution_changes([], [], before_sessions=[], after_sessions=[session_contribution(session)])
            return session
        kwargs: dict = {
            'content_storage_version': CONTENT_STORAGE_VERSION,
            'id': parsed.session_id,
            'project': project,
            'provider': compute.provider,
            'file_path': parsed.file_path,
            'compute_version': (
                compute.compute_version if parsed.compute_ready_on_create else None
            ),
        }
        if parsed.title:
            kwargs["title"] = parsed.title
            kwargs["title_origin"] = "auto"
        if projectless_folder is not None:
            kwargs["projectless_folder"] = projectless_folder
        if agent_settings is not None:
            for field, value in agent_settings._asdict().items():
                if value is not None:
                    kwargs[field] = value
        pending = get_pending_session_attributes(parsed.session_id)
        if pending is not None:
            # The entry stays until the row is committed (the outermost commit
            # when a caller holds its own atomic block): before that, a reader
            # on another connection does not see the row and must still find
            # the entry. A failed creation keeps it for the next attempt.
            session_id = parsed.session_id
            transaction.on_commit(lambda: pop_pending_session_attributes(session_id))
            kwargs["hidden"] = pending.hidden
            kwargs["mute_on_user_turn"] = pending.mute_on_user_turn
            kwargs["tree_detached"] = pending.tree_detached
            if pending.spawned_by_id is not None:
                kwargs["spawned_by_id"] = pending.spawned_by_id
            if pending.spawn_root_id is not None:
                kwargs["spawn_root_id"] = pending.spawn_root_id
            if pending.annotations:
                kwargs["annotations"] = pending.annotations
            if pending.system_prompt_addendum is not None:
                kwargs["system_prompt_addendum"] = pending.system_prompt_addendum
            if pending.hybrid:
                kwargs["hybrid"] = True
            if pending.layout:
                kwargs["layout"] = pending.layout
        session = Session.objects.create(**kwargs)
        _ensure_projectless_folder(projectless_folder)
        initialize_ingestion_session(session, invalidate=True, invalidate_mappings=True)
        apply_contribution_changes([], [], before_sessions=[], after_sessions=[session_contribution(session)])
        from twicc.core.models import ProcessRun
        from twicc.core.services.session_timeline import record_session_created

        origin = "twicc" if ProcessRun.objects.filter(session_id=session.id).exists() else "external"
        # The only live writer of a creation row: sessions found by an initial sync get theirs from the compute.
        # The creating request travels with the pending attributes: this runs long after it.
        record_session_created(session, origin=origin, creator=pending.origin if pending is not None else None)
        return session

    # ------------------------------------------------------------------
    # Full-text search indexing
    # ------------------------------------------------------------------

    async def _index_messages_for_search(self, session: Session, messages: tuple[SearchMessage, ...]) -> None:
        """Index a slice's new chat messages for full-text search, then commit.

        The messages come from the slice itself: nothing is read back from the
        database. Errors are caught and logged to never crash the watcher. A
        failure resets the session's ``search_version``: the messages it missed
        would otherwise never be indexed. Its next message then rebuilds it, or
        the startup sweep does.
        """
        def write():
            for message in messages:
                search.index_document(
                    session.id, session.project_id, message.line_num, message.text, message.from_role,
                    message.timestamp, session.archived, hidden=session.hidden,
                    spawned_by_id=session.spawned_by_id, spawn_root_id=session.spawn_root_id,
                )
            search.commit()

        try:
            if not search.is_initialized():
                return
            await asyncio.to_thread(write)
        except Exception:
            logger.exception(
                "Error indexing session items for search (session=%s)", session.id
            )
            try:
                await search.invalidate_sessions_search_version([session.id])
            except Exception:
                logger.exception("Error marking session %s for a search rebuild", session.id)

    # ------------------------------------------------------------------
    # Change handlers
    # ------------------------------------------------------------------

    async def sync_and_broadcast(
        self,
        path: Path,
        parsed: ParsedSessionFile,
        change_type: Change,
        channel_layer,
        *,
        read_path: Path | None = None,
    ) -> SessionChangeResult:
        """
        Handle a session or subagent file change.

        Synchronizes with the database and broadcasts updates via WebSocket.
        Empty files (0 lines) are ignored and not created in the database.

        Returns the committed disposition and checkpoint independently of
        the optional IndexingRequest. Tantivy runs after the DB write lock
        is released, including when this slice leaves ready backlog.

        Callers MUST resolve ``parsed.title`` for brand-new sessions
        (out-of-band title fetches like Codex's state DB read) BEFORE
        entering the lock and calling this method — see
        :meth:`start_watcher`. The method itself does NOT call
        :meth:`_fetch_initial_title`.
        """
        compute = self.get_compute()
        is_subagent = parsed.type == SessionType.SUBAGENT
        indexing_request: IndexingRequest | None = None
        # The parent row went out in this slice's frames: the title broadcasts below skip it.
        parent_sent = False

        # For subagents, verify parent session exists. A live slice reads it in its locked hop
        # (``_locked_slice``), before anything else; a deleted file in two hops of its own.
        parent_session: Session | None = None

        if change_type == Change.deleted:
            if is_subagent:
                root_id = await sync_to_async(resolve_flat_parent_id)(parsed.parent_session_id)
                if root_id is None:
                    _log_parent_failure(parsed, "unresolved")
                    return SessionChangeResult('failed')
                parsed.parent_session_id = root_id
                parent_session = await get_session_by_id(parsed.parent_session_id)
                if parent_session is None:
                    _log_parent_failure(parsed, "missing")
                    return SessionChangeResult('failed')
            # File deleted - mark as stale
            session = await get_session_by_id(parsed.session_id)
            if session and self._ignores_delete(session, parsed):
                return SessionChangeResult('drained')
            if session and not session.stale:
                session.stale = True
                await sync_to_async(session.save)(update_fields=["stale"])
                if not session.hidden:
                    await broadcast_message(channel_layer, {
                        "type": "session_updated",
                        "session": serialize_session(session),
                    })
                # Update project metadata (includes total_cost which changes for subagents too)
                project = await get_project_by_id(session.project_id)
                if project:
                    await update_project_metadata(project)
                    project = await refresh_project(project)
                    await broadcast_message(channel_layer, {
                        "type": "project_updated",
                        "project": serialize_project(project),
                    })
            return SessionChangeResult('drained')

        # A known session's slice runs its locked database work in one hop to the writer's worker
        # (``_locked_slice``): the session read, the project registration, the slice and the reads
        # after it. It stops early, with the same steps left to the paths below, for a session
        # without a row (created here) or a project row it just created (announced first).
        from twicc.agent.registry import get_agent_manager_registry

        manager = get_agent_manager_registry().get(compute.provider)
        loop = asyncio.get_running_loop()
        hook_errors: list[BaseException] = []

        def record_committed(committed_session: Session, committed_result: LiveSyncResult) -> None:
            try:
                self._after_live_slice_committed(committed_session, committed_result)
            except BaseException as error:  # noqa: BLE001 - raised below, where the hook ran before
                hook_errors.append(error)

        # The base hook does nothing: no loop callback then (each one writes to the loop's wake-up pipe).
        hooked = self._overrides_hook('_after_live_slice_committed')

        def committed(committed_session: Session, committed_result: LiveSyncResult) -> None:
            # Called on the worker once the slice committed. The hook runs on the event loop before
            # the hop returns (the loop runs it first), in a copy of the worker's context: a copy of
            # this coroutine's context at the hop. It reads the same context variables; a variable
            # it sets stays in that copy and no longer reaches this coroutine.
            if hooked:
                loop.call_soon_threadsafe(record_committed, committed_session, committed_result,
                                          context=copy_context())

        with sync_timing_context(compute.provider, parsed.session_id):
            locked = await run_compute_sync(
                _locked_slice, compute, parsed.session_id, parsed.project_id, path, self._line_limits.get(path, 500),
                self.timeline_since, manager.timeline_verified_message_refs(parsed.session_id),
                lambda: manager.timeline_input_origins(parsed.session_id), read_path,
                parsed.parent_session_id if is_subagent else None, is_subagent, committed,
            )
        if is_subagent:
            if locked.parent_root_id is not None:
                parsed.parent_session_id = locked.parent_root_id
            if locked.parent_failure is not None:
                _log_parent_failure(parsed, locked.parent_failure)
                return SessionChangeResult('failed')
            parent_session = locked.parent_session
        session = locked.session

        if session is None:
            # The file does not say its project yet (a Claude Code transcript with header lines
            # only): no row, as for an empty file. The next event of the file resolves again.
            if not parsed.row_ready:
                return SessionChangeResult('failed')
            row_project_id = await self._new_row_project_id(parsed, parent_session)
            if row_project_id is None:
                return self._discard_source(path)
            # For new sessions, check that the file has content BEFORE creating
            # the Project row, so an empty-file event doesn't leave a project
            # (and later a session) row with nothing behind it.
            has_content = await check_file_has_content_async(read_path if read_path is not None else path)
            if not has_content:
                return SessionChangeResult('failed')

            # Ensure project exists. ``register_project`` broadcasts
            # ``project_added`` on creation. Auto-add is deferred until after
            # ``sync_session_slice`` has resolved the directory from
            # the JSONL body — see the explicit call at the end of this method.
            project, project_created = await register_project(row_project_id)

            # The directory may not be resolvable on THIS event: recent Claude
            # CLI session files open with header lines (``last-prompt``, ``mode``,
            # ``permission-mode``) that carry no ``cwd`` — the first cwd-bearing
            # line lands on a later event. Track the directory-less state so the
            # workspace auto-add at the end of this method retries on every event
            # until the directory is known, not just on the creation event.
            project_had_no_directory = _waits_for_directory(project)
        else:
            # ``_locked_slice`` registered the project (its database half) and read its
            # directory before the slice, as above.
            project, project_created = locked.project, locked.project_created
            project_had_no_directory = locked.project_had_no_directory
            if project_created:
                await announce_registered_project(project, True, False)

        # Track whether this session was just created via TwiCC (had pending settings).
        # Used below to broadcast an early session_updated even before the user message
        # appears in the JSONL, so the frontend can drop the draft flag immediately.
        pending_agent_settings: AgentSettings | None = None

        created = session is None
        if session is None:
            # ``parsed.title`` was resolved by the caller before entering
            # the lock (see ``start_watcher``) — out-of-band title fetches
            # (e.g. Codex SDK state DB read) MUST stay outside the lock.
            # Whatever the caller left here is used as the initial title.

            # Create session (regular or subagent)
            # Pop any pending settings set by the WS handler for new sessions
            from twicc.pending_agent_settings import pop_pending_agent_settings

            pending_agent_settings = pop_pending_agent_settings(parsed.session_id)
            session = await sync_to_async(self.create_session_sync)(
                parsed, project, parent_session, pending_agent_settings,
            )

        if locked.result is None:
            old_title = session.title
            bounded = session.compute_version == compute.compute_version
            limit = self._line_limits.get(path, 500) if bounded else 500
            verified_final_refs = manager.timeline_verified_message_refs(session.id)
            with sync_timing_context(compute.provider, session.id):
                try:
                    result = await run_compute_sync(_sync_live_session_items, compute, session.id, path,
                                                    LiveSyncLimits(limit), self.timeline_since, verified_final_refs,
                                                    lambda: manager.timeline_input_origins(session.id),
                                                    **({"read_path": read_path} if read_path is not None else {}))
                except Exception:
                    if created and session.compute_version is None:
                        # The notification below never comes, and a file that never changes again would
                        # leave this new row to the background compute's idle backstop (minutes).
                        from twicc.providers.compute_work import notify_committed_source_changed
                        notify_committed_source_changed(compute.provider, session.id)
                    raise
                self._after_live_slice_committed(session, result)
                log_slow('slice', result.elapsed_ms, lines=result.lines_processed,
                         bytes=result.bytes_consumed, backlog=result.has_more)
        else:
            old_title, bounded, limit, result = locked.old_title, locked.bounded, locked.limit, locked.result
            with sync_timing_context(compute.provider, session.id):
                # The hook already ran (``committed``); its failure stops here, as when it ran here.
                if hook_errors:
                    raise hook_errors[0]
                log_slow('slice', result.elapsed_ms, lines=result.lines_processed,
                         bytes=result.bytes_consumed, backlog=result.has_more)
        from twicc.providers.compute_work import notify_committed_source_changed
        notify_committed_source_changed(compute.provider, session.id)
        from twicc.inline_artifacts.share_exports import get_inline_export_coordinator
        get_inline_export_coordinator().publication_changed(session.id)
        updates = result.updates
        self._pending_launcher_lookups.extend(updates.unresolved_launcher_lookups)
        if bounded and result.has_more:
            if result.elapsed_ms > 100:
                self._line_limits[path] = max(1, limit // 2)
            elif result.elapsed_ms < 50:
                self._line_limits[path] = min(500, limit * 2)
        else:
            self._line_limits.pop(path, None)
        new_line_nums = updates.new_line_nums
        modified_line_nums = updates.modified_line_nums
        agent_link_updates = updates.agent_link_updates
        workflow_link_updates = updates.workflow_link_updates
        tool_result_updates = updates.tool_result_updates
        agent_stopped_updates = updates.agent_stopped_updates
        found_compact_summary = updates.found_compact_summary
        agent_interaction_updates = updates.agent_interaction_updates
        agent_run_state_updates = updates.agent_run_state_updates
        agents_resumed = updates.agents_resumed
        parent_changed = parent_changed_by_slice(parent_session, updates)
        if locked.result is None:
            reads = await read_after_slice(session, project, parent_session, new_line_nums, modified_line_nums,
                                           is_subagent, dict(updates.new_contents), refresh_parent=parent_changed)
        elif locked.read_error is not None:
            # The reads ran in ``_locked_slice``, right after the slice: their failure surfaces here,
            # after the committed steps above, where their own hop raised it.
            raise locked.read_error
        else:
            reads = locked.reads
        parsed.project_id = session.project_id
        project = reads.moved_project or project
        title_changed = session.title != old_title

        # Live-only signal: a freshly-ingested COMPACT_SUMMARY line means a
        # compaction just landed for this session. Hand it to the provider
        # hook (Codex relays it to the agent manager so a manually-triggered
        # ``/compact`` can end the agent's ASSISTANT_TURN). This is the live
        # path exclusively — the background recompute goes through
        # ``compute_session_metadata``, never here — so the signal can never
        # be replayed on a metadata recompute.
        if found_compact_summary:
            await self._after_compaction_synced(session.id)

        if new_line_nums:
            # New JSONL lines were just appended → this session is producing
            # output even if its agent's SDK message loop has gone quiet (e.g.
            # a background Bash the CLI keeps draining into the file while the
            # agent sits in USER_TURN). Reset the idle-timeout countdown so the
            # timeout monitor (see ``BaseAgentManager._state_based_timeout``)
            # doesn't auto-kill the agent — and its still-running background
            # work — mid-flight. A subagent JSONL has no live agent of its own
            # in the manager, so the activity belongs to its parent (whose
            # process owns the subagent's work); for a top-level session it's
            # the session itself — never both. ``touch_agent_activity`` is a
            # no-op unless a live agent in USER_TURN/ASSISTANT_TURN owns the id,
            # so this is free for the overwhelmingly common non-live event.
            # Local import: crosses the providers→agent layer; keeping the
            # registry's manager stack out of this module's import graph.
            from twicc.agent.registry import get_agent_manager_registry

            activity_session_id = (
                parsed.parent_session_id if is_subagent else parsed.session_id
            )
            get_agent_manager_registry().touch_agent_activity(activity_session_id)

            # Provider hook for batch-level signals derived from the fresh
            # lines (hybrid state bridge). Subagent lines never carry the
            # parent's turn markers, so only top-level files feed it.
            if not is_subagent:
                await self._after_new_lines_synced(
                    session, list(new_line_nums), list(tool_result_updates),
                )
            # Signals that may come from any transcript, a subagent's
            # included (Codex background shells).
            await self._after_any_new_lines_synced(session, list(new_line_nums), updates.shell_records)

            # Only broadcast if session has user messages — empty sessions (e.g. just
            # system/metadata lines) stay silent in DB until a user message arrives.
            # Exception: TwiCC-initiated sessions (identified by having had pending
            # settings) get an early session_updated so the frontend drops the draft
            # flag immediately, without waiting for the user message to appear in JSONL.
            #
            # Subagents bypass the gate entirely: the "wait for a user message"
            # rule exists to keep *listed* sessions out of the UI until they
            # carry something a human wrote, and a subagent is never listed —
            # it is only ever reached through its parent's tool card. Some
            # never own a user message at all (Codex multi-agent v2 hands the
            # task over as an encrypted inter-agent message), so gating them
            # froze their open tab on whatever the first fetch returned: no
            # live items, and no ``last_stopped_at`` update to retire the
            # "running" indicator.
            broadcast_session = (
                session.user_message_count > 0 or is_subagent or pending_agent_settings is not None
            )
            if not session.hidden and broadcast_session:
                await broadcast_message(channel_layer, {
                    "type": "session_updated",
                    "session": serialize_session(session),
                })

            if session.user_message_count > 0 or is_subagent:
                # No push of the content of a session whose history is unavailable.
                # Broadcast new items (with updated metadata of pre-existing items if any).
                # Empty when the session's content is not pushed (hidden, unavailable).
                if reads.new_items:
                    message = {
                        "type": "session_items_added",
                        "session_id": parsed.session_id,
                        "project_id": parsed.project_id,
                        "parent_session_id": parsed.parent_session_id,
                        "items": reads.new_items,
                    }
                    if reads.updated_metadata:
                        message["updated_metadata"] = reads.updated_metadata
                    await broadcast_message(channel_layer, message)

                # For subagents, the parent row, refreshed by ``read_after_slice``, only when the
                # slice changed it (a folded plan doc, a title): no other field of the parent moves
                # in a live slice, and its costs go out with ``statistics_updated``.
                if is_subagent and parent_changed and not parent_session.hidden:
                    await broadcast_message(channel_layer, {
                        "type": "session_updated",
                        "session": serialize_session(parent_session),
                    })
                    parent_sent = True

                # Project metadata (recounted by ``read_after_slice``; total_cost changes for subagents too)
                await broadcast_message(channel_layer, {
                    "type": "project_updated",
                    "project": serialize_project(project),
                })

                # Late tree rule (design §7.3): each ``agent_link_created`` is
                # followed by the interactions targeting or owned by its agent,
                # which failed the tree rule (or the share relay's descendant
                # filter) until now. Keys of this batch's own updates, sent
                # right after, and keys already re-sent are skipped.
                root_session_id = session.parent_session_id or session.id
                sent_interactions = {
                    (payload["owner_session_id"], payload["tool_use_id"]) for payload in agent_interaction_updates
                }

                # Broadcast agent link state changes (subagent linked).
                # ``agent_slug`` carries the spawned subagent's nickname
                # (Codex's ``agent_nickname`` persisted as
                # ``Session.slug``) so the frontend can label the tool
                # card / agent tab without separately hydrating the
                # subagent Session row. Stays ``None`` when the subagent
                # file hasn't been parsed yet (the AgentLink and the
                # subagent Session are created by independent watcher
                # passes — race expected); the next ``subagents_state``
                # fetch re-resolves it.
                await broadcast_agent_link_updates(
                    agent_link_updates, session, parsed.project_id, channel_layer, sent_interactions,
                )

                # Interactions this batch created or whose ``opens_run`` changed.
                for payload in agent_interaction_updates:
                    await broadcast_message(channel_layer, {
                        **payload, "type": "agent_interaction", "project_id": parsed.project_id,
                    })

                # Broadcast workflow tool-link state changes (a Workflow tool_use
                # paired with its run via toolUseResult.runId). Powers the in-chat
                # "View Workflow" button, mirroring agent_link_created.
                for update in workflow_link_updates:
                    await broadcast_message(channel_layer, {
                        "type": "workflow_link_created",
                        "session_id": update.session_id,
                        "tool_use_id": update.tool_use_id,
                        "run_id": update.run_id,
                        "project_id": parsed.project_id,
                    })

                # Broadcast tool result state changes
                for update in tool_result_updates:
                    await broadcast_message(channel_layer, {
                        "type": "tool_state",
                        "session_id": update.session_id,
                        "tool_use_id": update.tool_use_id,
                        "result_count": update.result_count,
                        "completed_at": update.completed_at.isoformat() if update.completed_at else None,
                        "extra": update.extra,
                        "error": update.error,
                        "tool_result_line_nums": list(update.tool_result_line_nums),
                    })
                    await self._after_tool_result_broadcast(update)

                # The stop step's outcome: run states, then the stamped stops.
                # The hooks get the tree root id (only the root has a live
                # process): the resume hook the agents a run-opening
                # interaction resumed, then the stop hook every agent the
                # batch stopped, stamped or not (resume before stop, so a
                # resume and its end in one batch settle on the end).
                await broadcast_agent_run_outcome(
                    channel_layer,
                    root_session_id=root_session_id,
                    project_id=parsed.project_id,
                    run_state_payloads=agent_run_state_updates,
                    stopped_updates=agent_stopped_updates,
                )
                if agents_resumed:
                    await self._after_agents_resumed(root_session_id, list(agents_resumed))
                if agent_stopped_updates:
                    await self._after_agents_stopped(
                        root_session_id,
                        [u.agent_session_id for u in agent_stopped_updates],
                    )

                # Full-text search indexing (sessions only, not subagents):
                # build the indexing request — the actual Tantivy I/O runs
                # OUTSIDE this lock. Tantivy writes touch the search-index
                # directory, NOT the SQLite DB the lock protects, so
                # holding it across the indexing call would block every
                # other DB writer for nothing (a full ``reindex_session``
                # on a long session can take several hundred ms). Only a
                # full rebuild marks ``search_version`` current, after its
                # Tantivy commit (``search.areindex_session``): a
                # cancellation before it leaves the row outdated, and the
                # startup sweep retries.
                if not is_subagent:
                    indexing_request = IndexingRequest(
                        session_id=session.id,
                        new_line_nums=list(new_line_nums),
                        title_changed=title_changed,
                        new_user_messages=updates.new_user_messages,
                        search_messages=updates.search_messages,
                    )

        elif session.stale:
            # File reappeared - unstale
            session.stale = False
            await sync_to_async(session.save)(update_fields=["stale"])
            if not session.hidden:
                await broadcast_message(channel_layer, {
                    "type": "session_updated",
                    "session": serialize_session(session),
                })

        # A provider directive can target another session, including when
        # this source is hidden. Apply each target's normal visibility gate.
        broadcast_ids = {session.id}
        if parent_sent:
            broadcast_ids.add(parent_session.id)
        for target_id in updates.title_updated_session_ids:
            if target_id in broadcast_ids:
                continue
            broadcast_ids.add(target_id)
            target = await get_session_by_id(target_id)
            if target is not None and not target.hidden and (
                target.user_message_count > 0 or target.type == SessionType.SUBAGENT
            ):
                await broadcast_message(channel_layer, {
                    "type": "session_updated",
                    "session": serialize_session(target),
                })

        # Auto-add the project to workspaces whose patterns match its
        # directory. Deferred to here (rather than into ``register_project``
        # above) because the directory is only resolved by
        # ``sync_session_slice`` — at creation time the watcher
        # only knows ``project_id``, not the cwd. Gated on the directory
        # having been unknown BEFORE this sync (not on ``project_created``):
        # the event that creates the project often syncs only cwd-less header
        # lines, so the directory is resolved by a LATER event — that event
        # must run the auto-add, or the project never joins its workspaces.
        # Idempotent, and a no-op refresh+check for the (rare) directory-less
        # project until the cwd shows up; projects with a known directory
        # skip it entirely.
        if project_created or project_had_no_directory:
            project = await refresh_project(project)
            if project.directory:
                await auto_add_project_to_workspaces(project.id, project.directory)
                from twicc.agent.registry import get_agent_manager_registry

                get_agent_manager_registry().set_project_directory(project.id, project.directory)
                await ensure_worktree_link(project.id, project.directory)

        return SessionChangeResult(
            'ready' if result.has_more else 'drained',
            self._queue.source_generation(path), session.last_offset, indexing_request,
        )

    def _enqueue_launcher_lookups(self) -> None:
        """Launch detached fallback after the consumer releases its change lock."""
        if self._queue.closed:
            self._pending_launcher_lookups.clear()
            return
        if not self._pending_launcher_lookups:
            return
        self._launcher_resolver.enqueue(self._pending_launcher_lookups)
        self._pending_launcher_lookups.clear()
        if self._launcher_resolver_task is None or self._launcher_resolver_task.done():
            self._launcher_resolver_task = asyncio.create_task(
                self._launcher_resolver.run(self.get_stop_event()), name='launcher-history-resolver',
            )

    async def _broadcast_resolved_launcher_links(self, updates) -> None:
        for owner_id in dict.fromkeys(update.parent_session_id for update in updates):
            session = await get_session_by_id(owner_id)
            if session is not None and not session.hidden:
                await broadcast_agent_link_updates(
                    [update for update in updates if update.parent_session_id == owner_id],
                    session, session.project_id, self._channel_layer or get_channel_layer(), set(),
                )

    def _ignores_delete(self, session: Session, parsed: ParsedSessionFile) -> bool:
        return False

    async def _new_row_project_id(self, parsed: ParsedSessionFile, parent_session: Session | None) -> str | None:
        return parsed.project_id

    def _discard_source(self, path: Path) -> SessionChangeResult:
        self._replaced_paths.discard(path)
        snapshot = self._sources.get(path)
        if snapshot is None:
            return SessionChangeResult('drained')
        return SessionChangeResult('drained', self._queue.source_generation(path), snapshot.end_offset)

    def _ignores_source(self, path: Path) -> bool:
        """Whether the provider identified this path as unrelated to the stored transcript."""
        return False

    async def _existing_session(self, path: Path, parsed: ParsedSessionFile) -> Session | None:
        """The stored session of a change, read before the DB write lock (``None`` when absent).

        A provider that already read it for the same event returns that read instead.
        """
        return await get_session_by_id(parsed.session_id)

    def _source_size_read_with(self, path: Path, session: Session, stat_path: Path) -> int | None:
        """The size of ``stat_path`` a provider already read for this event, after reading ``session``.

        ``session`` is the read :meth:`_existing_session` just returned. ``None``: no such read, so
        the caller reads the size itself.
        """
        return None

    async def _prefetch_slice_contents(
        self, session: Session, path: Path, read_path: Path | None, size: int | None,
    ) -> None:
        """:func:`_prefetch_new_line_digests` for the coming slice of ``session``, before the DB write lock.

        ``size`` is the source size already read, or ``None``. Never fails the change: any error
        only loses the prefetch.
        """
        try:
            compute = self.get_compute()
            bounded = session.compute_version == compute.compute_version
            await sync_to_async(_prefetch_new_line_digests)(
                compute.provider, read_path if read_path is not None else path, session.last_offset, size,
                self._line_limits.get(path, 500) if bounded else 500,
            )
        except Exception:
            logger.debug("Content prefetch failed for %s", path, exc_info=True)

    async def _process_parsed_session_change(
        self,
        path: Path,
        parsed: ParsedSessionFile,
        change_type: Change,
        channel_layer,
        *,
        read_path: Path | None = None,
    ) -> SessionChangeResult:
        """Run one complete callback after a provider identifies its session."""

        # One read before the lock serves both checks below; the slice reads it again under the lock.
        session = None
        size = None
        if change_type != Change.deleted:
            session = await self._existing_session(path, parsed)
            if self._ignores_source(path):
                return self._discard_source(path)
            if session is not None and session.last_offset:
                stat_path = read_path if read_path is not None else path
                size = self._source_size_read_with(path, session, stat_path)
                if size is None:
                    size = (await asyncio.to_thread(stat_path.stat)).st_size
                if path in self._replaced_paths or size < session.last_offset:
                    if path not in self._replaced_paths:
                        # Initial sync can precede the watcher's first snapshot.
                        # Its committed checkpoint still detects truncation.
                        self._replaced_paths.add(path)
                        self._queue.observe_source(path, object())
                    logger.error('Session source replaced without a provider rebuild handler: %s', path)
                    return SessionChangeResult('failed')
            self._replaced_paths.discard(path)
            # With the size read above, an unchanged source costs no prefetch call (nor open). A
            # session still at offset 0 has no size yet: the prefetch reads it (rare, first slices).
            if session is not None and (size is None or 0 < size - session.last_offset <= PREFETCH_MAX_BYTES):
                await self._prefetch_slice_contents(session, path, read_path, size)

        # Out-of-band initial-title fetch runs outside the DB write lock but
        # inside the provider's complete callback context.
        if (
            change_type != Change.deleted
            and parsed.type == SessionType.SESSION
            and parsed.title is None
            and session is None
            and await check_file_has_content_async(read_path if read_path is not None else path)
        ):
            parsed.title = await self._fetch_initial_title(parsed)

        with sync_timing_context(getattr(session, "provider", None), parsed.session_id):
            result = await run_under_db_write_lock(
                lambda: self.sync_and_broadcast(path, parsed, change_type, channel_layer,
                                                **({"read_path": read_path} if read_path is not None else {})),
                content_activity=True,
            )

        if has_pending_rehome():
            start_pending_rehome_effects()

        indexing = result.indexing

        # Tantivy work stays outside the DB write lock. The provider callback
        # context remains active so migration cannot replace history midway.
        if indexing is None:
            return result

        indexed_session = await get_session_by_id(indexing.session_id)
        if indexed_session is None:
            return result
        if indexed_session.type != SessionType.SESSION or not session_compute_ready(indexed_session):
            if search.is_initialized():
                # Every slice of such a session comes here until its compute is current. The marker read
                # above (after the slice's lease) already says no retry intent is missing, and a known
                # empty session needs no delete and no index commit (an fsync each).
                if indexed_session.search_version is not None:
                    await search.invalidate_sessions_search_version([indexing.session_id])
                if not search.session_documents_absent(indexing.session_id):
                    await asyncio.to_thread(search.delete_session_documents, indexing.session_id)
                    await asyncio.to_thread(search.commit)
            return result

        if indexing.new_user_messages and indexed_session.type != SessionType.SUBAGENT:
            from twicc.title_auto_task import request_title_check

            request_title_check(indexing.session_id)

        # Only chat messages and the title are indexed: a slice of tool calls, reasoning or
        # metadata has nothing to add, and an outdated session waits for its next message (or
        # for the startup sweep) to be rebuilt.
        if not (indexing.title_changed or indexing.search_messages):
            return result
        try:
            # An outdated session is rebuilt, and marked current once committed. A current one
            # only gains its new messages: its version stays as it is, never rewritten here, so an
            # invalidation landing meanwhile (archive, compute rollback) is not undone.
            if indexing.title_changed or indexed_session.search_version != settings.CURRENT_SEARCH_VERSION:
                await search.areindex_session(indexing.session_id)
                return result
            await self._index_messages_for_search(indexed_session, indexing.search_messages)
        except Exception:
            logger.exception(
                "Error indexing session for search (session=%s, title_changed=%s)",
                indexing.session_id,
                indexing.title_changed,
            )

        return result

    # ------------------------------------------------------------------
    # Polling phase + entry point
    # ------------------------------------------------------------------

    async def _wait_for_projects_dir(self) -> bool:
        """
        Poll until :attr:`projects_dir` exists or shutdown is requested.

        The interval is normally :data:`PROJECTS_DIR_POLL_INTERVAL` seconds,
        but drops to :data:`PROJECTS_DIR_POLL_INTERVAL_FAST` while a
        fast-poll request is active (typically right after a session start
        signal from the owning provider).

        Returns True if the directory appeared, False if shutdown was signaled.
        """
        stop_event = self.get_stop_event()
        boost_event = self.get_boost_event()
        while not self.projects_dir.exists():
            boost_event.clear()
            fast = time.monotonic() < self._fast_poll_until
            timeout = PROJECTS_DIR_POLL_INTERVAL_FAST if fast else PROJECTS_DIR_POLL_INTERVAL

            waiters = [
                asyncio.create_task(stop_event.wait()),
                asyncio.create_task(boost_event.wait()),
            ]
            try:
                await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED, timeout=timeout)
            finally:
                for w in waiters:
                    w.cancel()
                for w in waiters:
                    try:
                        await w
                    except (asyncio.CancelledError, Exception):
                        pass

            if stop_event.is_set():
                return False
        return True

    def prepare_start(self) -> None:
        """Open the next lifecycle before its coordinator can publish releases.

        The previous lifecycle must have drained. Preparation admits pending
        notifications without starting a consumer before search is ready.
        Calling this again at watcher startup preserves those notifications.

        It also opens the lifecycle's consumer lane, closed by
        :meth:`_drain_changes` once the consumer has drained.
        """
        if self._consumer_lane is None or self._consumer_lane.closed:
            self._consumer_lane = open_thread_lane(self.consumer_lane_name)
        if not self._queue.closed:
            return
        if (not self._queue.idle or self._channel_layer is not None
                or (self._consumer_task is not None and not self._consumer_task.done())
                or (self._launcher_resolver_task is not None and not self._launcher_resolver_task.done())
                or any(not task.done() for task in self._wake_tasks)):
            raise RuntimeError('Cannot prepare watcher before shutdown drains')
        self.timeline_since = timezone.now()
        self._queue = SessionChangeQueue()
        self._consumer_task = None
        self._sources.clear()
        self._replaced_paths.clear()
        self._parsed_paths.clear()
        self._deleted_parsed_paths.clear()
        self._pending_source_releases.clear()
        self._line_limits.clear()

    async def start_watcher(self) -> None:
        """
        Start the file watcher for this provider's :attr:`projects_dir`.

        Monitors all changes recursively and dispatches to appropriate handlers.
        If the projects directory doesn't exist yet, polls until it appears
        (e.g. user hasn't used the provider yet). The poll interval drops from
        :data:`PROJECTS_DIR_POLL_INTERVAL` to
        :data:`PROJECTS_DIR_POLL_INTERVAL_FAST` after :meth:`request_fast_poll`
        is called — typically right before a session-start that's about to
        create the directory.
        """
        # Tag every log emitted from this watcher task with the provider —
        # the orchestrator's ``_create_task`` already sets the same tag on
        # the task's context, but doing it here too keeps a direct call
        # (e.g. a future helper that does not go through the orchestrator)
        # from leaking the watcher's logs into the global tag. The ContextVar
        # set is scoped to the asyncio.Task that runs this coroutine, so
        # it cannot leak into sibling tasks.
        current_provider.set(self.get_compute().provider.value)

        self.prepare_start()
        try:
            channel_layer = get_channel_layer()
            self._channel_layer = channel_layer
            projects_dir = self.projects_dir
            stop_event = self.get_stop_event()
            # Reset the stop event so a hot-restart (provider toggled off then
            # back on) doesn't see the leftover ``set()`` from the previous
            # ``stop_watcher()`` call and exit on the first ``is_set()`` check.
            stop_event.clear()

            catch_up = False
            if not projects_dir.exists():
                logger.info(
                    "Projects directory does not exist yet: %s — waiting for it to appear",
                    projects_dir,
                )
                appeared = await self._wait_for_projects_dir()
                if not appeared:
                    logger.info("Watcher stopped while waiting for projects directory")
                    return
                logger.info("Projects directory appeared: %s", projects_dir)
                catch_up = True

            # Load project caches at startup
            await sync_to_async(load_project_directories)()
            await sync_to_async(load_project_git_roots)()

            logger.info(f"Starting file watcher on: {projects_dir}")

            if not self._queue.idle:
                self._ensure_consumer()
            if catch_up:
                await self._catch_up_existing_files(channel_layer)
            async for changes in watch_directory(projects_dir, stop_event=stop_event):
                # Deletions invalidate the previous source before recreation.
                for change_type, path_str in sorted(changes, key=lambda change: change[0] != Change.deleted):
                    self._enqueue(Path(path_str), change_type)
        finally:
            self.stop_watcher()
            try:
                await self._drain_changes()
            finally:
                self._channel_layer = None

    async def _drain_changes(self) -> None:
        """Shield admitted callbacks from repeated producer cancellation.

        Closes the consumer lane once the consumer has drained (see
        :meth:`_close_consumer_lane`).
        """
        for task in self._wake_tasks:
            task.cancel()
        tasks = list(self._wake_tasks)
        if self._launcher_resolver_task is not None:
            self._launcher_resolver_task.cancel()
            tasks.append(self._launcher_resolver_task)
        if self._consumer_task is not None:
            tasks.append(self._consumer_task)
        if not tasks:
            self._pending_source_releases.clear()
            self._close_consumer_lane()
            return
        drain = asyncio.gather(*tasks, return_exceptions=True)
        cancelled = False
        while not drain.done():
            try:
                await asyncio.shield(drain)
            except asyncio.CancelledError:
                cancelled = True
        drain.result()
        self._close_consumer_lane()
        self._pending_source_releases.clear()
        self._pending_launcher_lookups.clear()
        self._launcher_resolver_task = None
        if cancelled:
            raise asyncio.CancelledError

    def _close_consumer_lane(self) -> None:
        """Close the consumer lane now, or when the consumer that runs on it ends.

        A release can schedule a path on the closed queue during the drain
        and start a consumer pass the drain did not wait for: that pass keeps
        the lane until it ends. Once closed, the lane is forgotten: a consumer
        pass after that opens a fresh lane in :meth:`_ensure_consumer`, closed
        by the next drain.
        """
        self._forget_consumer_lane(self._consumer_lane)

    def _forget_consumer_lane(self, lane: ThreadLane | None) -> None:
        """Close ``lane`` once no consumer runs on it, then drop it unless a later lane replaced it."""
        consumer = self._consumer_task
        if (lane is not None and self._consumer_lane is lane
                and consumer is not None and not consumer.done()):
            # Also a pass started on this lane between the end of the previous
            # pass and this deferred close: it keeps the lane until it ends.
            consumer.add_done_callback(lambda _task: self._forget_consumer_lane(lane))
            return
        close_thread_lane(lane)
        if self._consumer_lane is lane:
            self._consumer_lane = None

    def _ensure_consumer(self) -> None:
        if self._consumer_task is None or self._consumer_task.done():
            # The consumer ends when its queue is idle and restarts at the next
            # change: every pass of a lifecycle runs on the same lane. A consumer
            # started without an open lane (``process_path`` on a watcher never
            # started, or a pass after a drain) opens one here; the next drain
            # closes it.
            if self._consumer_lane is None:
                self._consumer_lane = open_thread_lane(self.consumer_lane_name)
            self._consumer_task = spawn_in_thread_lane(
                self._consumer_lane, self._consume_changes(), name='session-change-consumer',
            )

    def _enqueue(self, path: Path, change: Change) -> None:
        self._queue.enqueue(path, change)
        if change == Change.deleted:
            self._invalidate_parsed_path(path)
            if path in self._sources:
                self._replaced_paths.add(path)
            self._sources.pop(path, None)
            self._line_limits.pop(path, None)
        self._ensure_consumer()

    def _invalidate_parsed_path(self, path: Path) -> None:
        parsed = self._parsed_paths.pop(path, None)
        if parsed is not None:
            # A deleted turn still needs the old identity to mark it stale.
            # This metadata must never drive a recreated source's exclusion.
            self._deleted_parsed_paths[path] = parsed

    async def _observe_source(self, path: Path) -> PathDrainTarget:
        async with self._source_lock:
            previous = self._sources.get(path)
            snapshot, replaced = await asyncio.to_thread(_read_source_snapshot, path, previous)
            if previous is None or replaced:
                if previous is not None:
                    self._replaced_paths.add(path)
                self._invalidate_parsed_path(path)
                self._queue.observe_source(path, object())
                self._line_limits.pop(path, None)
            self._sources[path] = snapshot
            return PathDrainTarget(self._queue.source_generation(path), snapshot.end_offset)

    async def _consume_changes(self) -> None:
        while not self._queue.idle:
            turn = await self._queue.next_change()
            async with self._change_lock:
                result = await self._process_change(
                    turn.change, str(turn.path), self._channel_layer or get_channel_layer(),
                )
            self._enqueue_launcher_lookups()
            if result.source_generation is not None:
                self._queue.committed(turn.path, PathDrainTarget(result.source_generation, result.end_offset))
            self._queue.finish(turn, has_more=result.disposition == 'ready',
                               deferred=result.disposition == 'deferred', failed=result.disposition == 'failed')
            if result.disposition != 'ready':
                self._line_limits.pop(turn.path, None)
            # Also yield when a no-op callback performed no asynchronous work.
            await asyncio.sleep(0)

    def notify_migration_released(self, release: MigrationRelease, *, event_token: int | None = None) -> None:
        if release.path is None or release.release_token <= self._queue.release_token(release.path):
            return
        parsed = self._parsed_paths.get(release.path)
        if parsed is not None and parsed.session_id != release.session_id:
            # A recreated path can belong to a different session entirely.
            return
        if (parsed is None and self._queue.has_pending_change(release.path)
                and self._queue.current_change(release.path) != Change.deleted):
            # First observation and recreation can both await identification.
            # Keep the admitted event until parsing can attribute its outcome.
            # Closing admission still drains that identification and must apply
            # its terminal outcome before any checkpoint can settle waiters.
            pending = self._pending_source_releases.setdefault(release.path, {})
            previous = pending.get(release.session_id)
            if previous is None or release.release_token > previous.release.release_token:
                pending[release.session_id] = _PendingSourceRelease(
                    release, self._queue.event_token(release.path) if event_token is None else event_token,
                )
                self._queue.resume_pending_change(release.path)
                if self._channel_layer is not None or self._consumer_task is not None:
                    self._ensure_consumer()
            return
        if not self._queue.notify_migration_released(release, event_token=event_token):
            return
        if release.outcome == 'ready' and release.replay and release.path is not None:
            # Replacement owns a fresh byte coordinate system. A replay captures
            # its own target instead of comparing the old target to this source.
            self._sources.pop(release.path, None)
            self._replaced_paths.discard(release.path)
            self._queue.observe_source(release.path, object())
        if not self._queue.idle and (self._channel_layer is not None or self._consumer_task is not None):
            self._ensure_consumer()

    async def process_path(self, path: Path) -> None:
        """Wait for the complete records present at admission, independently of later appends."""
        try:
            target = await self._observe_source(path)
        except OSError:
            logger.exception('Error capturing watcher drain target for %s', path)
            self._queue.observe_source(path, object())
            return
        self._enqueue(path, Change.modified)
        await self._queue.wait_drained(path, target=target)

    def enumerate_session_files(self, projects_dir: Path) -> list[Path]:
        """List provider session sources in one inventory traversal."""
        return sorted(path for path in projects_dir.rglob("*.jsonl") if path.is_file())

    async def _catch_up_existing_files(self, channel_layer) -> None:
        """Process every session file already present under :attr:`projects_dir`.

        Only when the directory appeared *after* the watcher started waiting
        for it (a brand-new provider home — e.g. a relocated ``CLAUDE_CONFIG_DIR``
        / ``CODEX_HOME`` — or a first install): the provider creates the
        directory and writes the first session in one go, so by the time
        ``awatch`` is armed that file already exists and would only be seen at
        the next boot's initial sync (or at its next append: ``sync_and_broadcast``
        reads from ``last_offset``, so a later ``modified`` heals a missed
        ``added``). Each file goes through the regular ``added`` path.
        """
        projects_dir = self.projects_dir
        existing = await asyncio.to_thread(
            self.enumerate_session_files, projects_dir
        )
        if not existing:
            return
        logger.info("Catching up %d existing session file(s) under %s", len(existing), projects_dir)
        for path in existing:
            self._enqueue(path, Change.added)

    async def _process_change(self, change_type: Change, path_str: str, channel_layer) -> SessionChangeResult:
        """Handle one filesystem change (the body of the watch loop; errors are logged, never raised)."""
        try:
            path = Path(path_str)

            # Provider-specific path patterns (e.g. project directory
            # creation/deletion for Claude Code). An override runs under
            # the DB write lock, so any hook that writes is serialised
            # with every other DB writer. The base hook (Codex) writes
            # nothing and returns False: no lease for it on every change.
            if self._overrides_hook('maybe_handle_special_change'):
                handled = await run_under_db_write_lock(
                    lambda p=path, ct=change_type, cl=channel_layer:
                        self.maybe_handle_special_change(p, ct, cl)
                )
                if handled:
                    return SessionChangeResult('failed')

            # Skip non-jsonl files
            if not path_str.endswith(".jsonl"):
                return SessionChangeResult('failed')

            # Parse path to determine type (session or subagent).
            # Read-only (FS only, no DB) — runs outside the lock.
            if change_type != Change.deleted:
                await self._observe_source(path)
                cached = self._parsed_paths.get(path)
                if cached is not None and await self.defer_session_change(cached):
                    return SessionChangeResult('deferred')
                parsed = await self.parse_session_file(path)
            else:
                parsed = (self._deleted_parsed_paths.get(path) or self._parsed_paths.pop(path, None)
                          or await self.parse_session_file(path))
            if parsed is None:
                # Invalid path — silently skip
                return SessionChangeResult('failed')

            if change_type != Change.deleted:
                self._parsed_paths[path] = parsed
                self._deleted_parsed_paths.pop(path, None)
                pending = self._pending_source_releases.pop(path, {})
                selected = pending.get(parsed.session_id)
                if selected is not None:
                    self.notify_migration_released(selected.release, event_token=selected.event_token)
                    if selected.release.outcome != 'ready':
                        return SessionChangeResult('deferred')
            if await self.defer_session_change(parsed):
                logger.debug(
                    "Watcher: deferring %s on %s (session %s is being rebuilt)",
                    change_type, path_str, parsed.session_id,
                )
                return SessionChangeResult('deferred')

            generation = self._queue.source_generation(path)
            result = await self._process_parsed_session_change(
                path, parsed, change_type, channel_layer,
            )
            if change_type == Change.deleted and result.disposition != 'deferred':
                self._deleted_parsed_paths.pop(path, None)
            self._enqueue_launcher_lookups()
            if result.source_generation is not None:
                result = result._replace(source_generation=generation)
            return result
        except Exception:
            logger.exception("Error processing watcher change %s on %s", change_type, path_str)
            return SessionChangeResult('failed')
