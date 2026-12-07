"""Create a new agent session from a generic payload.

Called by both ``WSConsumer._handle_send_message`` (when the front-end sends
``send_message``) and, through :func:`create_session_from_drop_payload`, the
drop-request watcher and the in-backend transport of the RPC and the MCP
(``kind="session:create"``). Centralises validation,
project resolution, pending-settings stashing, and agent-manager
invocation so both entry points stay in sync.

The function does NOT raise for business-rule errors (missing project,
disabled provider, etc.); it returns a :class:`SessionCreationResult` with
``success=False`` and a list of structured error dicts. Unexpected
exceptions propagate normally and are the caller's responsibility to
translate (e.g. to ``status: failed`` in the watcher).
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, UTC
from collections.abc import Callable
from typing import NamedTuple
from uuid import uuid4

from twicc.core.ui_messages import ui_message_text
import orjson
from asgiref.sync import sync_to_async

from twicc.agent.system_prompt import compose_addendum
from twicc.agent import ephemeral as ephemeral_runs
from twicc.agent import ephemeral_results
from twicc.agent.exceptions import AgentStartError, SendDeliveryError
from twicc.agent.send_lanes import send_lane
from twicc.core.services.attachments import drop as attachment_drop
from twicc.core.services.attachments import lifecycle as attachment_lifecycle
from twicc.core.services.attachments import planner as attachment_planner
from twicc.core.services.attachments import target as plan_target
from twicc.core.services.attachments.staging import AttachmentError
from twicc.core.services.attachments.types import AttachmentRef
from twicc.core.enums import Provider
from twicc.core.services import temporary_folder_cleanup, temporary_folders
from twicc.pending_agent_settings import set_pending_agent_settings
from twicc.pending_session_attributes import set_pending_session_attributes
from twicc.pending_titles import set_pending_title
from twicc.core.services.projectless_folders import (
    create_session_folder,
    ensure_folder_projected,
    project_read_only_message,
    projectless_directory_message,
    reserve_session_folder,
)
from twicc.projectless import is_at_or_inside_root, is_projectless, is_projectless_root, session_folder_of
from twicc.projects import ensure_projectless_project_sync, register_project
from twicc.request_origin import capture_origin
from twicc.providers.db_writer import run_under_db_write_lock
from twicc.providers.helpers import AgentSettings, get_provider_helpers
from twicc.providers.state import (
    ProviderDisabledError,
    ensure_provider_running,
)


class SessionCreationError(NamedTuple):
    field: str
    code: str
    message: str
    reason: str | None = None


class SessionCreationResult(NamedTuple):
    success: bool
    session_id: str | None
    provider: str | None
    project_id: str | None
    errors: list[SessionCreationError] | None
    # File names of the composer attachments an error concerns (``attachment_requires_artifacts``),
    # for the WS error frame. Kept out of ``SessionCreationError`` so the drop-request status
    # payload (``errors`` as dicts) keeps its shape.
    error_names: tuple[str, ...] = ()
    status_extra: dict = {}


async def create_session_from_drop_payload(payload: dict) -> SessionCreationResult:
    """Drop-request handler for ``kind="session:create"`` (phase 2 design §4.5.1).

    Takes the send lane of the new session id (the request uuid): a send that arrives right
    after the row appears queues behind the creation instead of meeting its pending admission.
    The backend owns the refs of the payload from here and releases them on every outcome (D14).
    A creation of this path is an agent creation: it can be ephemeral, with the rules of
    docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.4.
    """
    if attachment_drop.has_legacy_fields(payload):
        attachment_lifecycle.delivery_release(attachment_drop.refs_to_release(payload))()
        return SessionCreationResult(False, None, None, None, [SessionCreationError(
            "attachments", attachment_planner.ERROR_INVALID_ATTACHMENTS, attachment_drop.LEGACY_FIELDS_MESSAGE,
        )])
    session_id = payload.get("session_id")
    if session_id is None or session_id == "":
        # Reported as ``missing`` with the other field errors; no session, so no lane.
        return await create_session_from_payload(
            payload, release_refs_on_outcome=True, allow_ephemeral=True, agent_creation=True,
        )
    if not isinstance(session_id, str):
        # Refused here: the lane is keyed by a string, and a creation must never skip it.
        attachment_lifecycle.delivery_release(attachment_drop.refs_to_release(payload))()
        return SessionCreationResult(False, None, None, None, [SessionCreationError(
            "session_id", "invalid", ui_message_text("session_id must be a string", 'backend.sessions.id_string'),
        )])
    async with send_lane(session_id):
        return await create_session_from_payload(
            payload, release_refs_on_outcome=True, allow_ephemeral=True, agent_creation=True,
        )


async def create_session_from_payload(
    payload: dict, *, allow_hybrid: bool = False, allow_ephemeral: bool = False,
    ephemeral_admission=None, release_refs_on_outcome: bool = False,
    validated_attachment_refs: tuple[AttachmentRef, ...] | None = None,
    agent_creation: bool = False,
) -> SessionCreationResult:
    """Create a session; with ``release_refs_on_outcome`` (drop-request callers), release the refs.

    The WS handler never passes ``release_refs_on_outcome``: it owns its refs with the phase 1
    rules (release on delivery only, so the browser can retry a failure). It passes
    the references validated at frame receipt separately from the raw payload.

    ``agent_creation`` marks a creation requested by an agent (the drop path). Only such a
    creation can be ephemeral in an existing session folder (case C of the design). An
    ephemeral agent creation follows the rules of an agent-created run: no meaningless
    option, a registered project, a non-interactive mode, and a result kept in memory.
    """
    owned_refs = ()
    if release_refs_on_outcome:
        owned_refs = (validated_attachment_refs if validated_attachment_refs is not None
                      else attachment_drop.refs_to_release(payload))
    try:
        return await _admit_and_create(
            payload, allow_hybrid=allow_hybrid, allow_ephemeral=allow_ephemeral,
            ephemeral_admission=ephemeral_admission, validated_attachment_refs=validated_attachment_refs,
            agent_creation=agent_creation,
        )
    finally:
        if owned_refs:
            attachment_lifecycle.delivery_release(owned_refs)()


async def _admit_and_create(
    payload: dict, *, allow_hybrid: bool, allow_ephemeral: bool, ephemeral_admission,
    validated_attachment_refs: tuple[AttachmentRef, ...] | None, agent_creation: bool = False,
) -> SessionCreationResult:
    """Admit ephemeral creation before any asynchronous operation or buffer write.

    An ephemeral creation that fails after its temporary folder exists ends its
    run here, unless an agent got registered: the manager hooks then own the run end.
    """
    session_id = payload.get("session_id")
    ephemeral = allow_ephemeral and bool(payload.get("ephemeral"))
    try:
        ephemeral_runs.check_readonly(session_id, ephemeral_admission, creation=True)
    except SendDeliveryError as exc:
        return SessionCreationResult(False, None, None, None, [SessionCreationError("session", exc.code, attachment_drop.message_with_names(exc))])
    if ephemeral_admission is None and isinstance(session_id, str) and session_id:
        ephemeral_admission = ephemeral_runs.reserve(
            session_id, str(payload.get("provider") or ""), str(payload.get("project_id") or ""), ephemeral=ephemeral,
            agent_created=ephemeral and agent_creation,
        )
    result = None
    try:
        if ephemeral and session_id:
            from twicc.core.models import Session
            if await sync_to_async(Session.objects.filter(pk=session_id).exists)():
                if ephemeral_admission is not None:
                    try:
                        await ephemeral_runs.finish(ephemeral_admission, failed=True)
                    finally:
                        ephemeral_runs.release(ephemeral_admission)
                return SessionCreationResult(False, None, None, None, [SessionCreationError(
                    "session", "ephemeral_existing_session", ui_message_text("An existing session cannot become ephemeral.", 'backend.sessions.ephemeral_existing_session'),
                )])
        result = await _create_session_from_payload(
            payload, allow_hybrid=allow_hybrid, ephemeral=ephemeral, ephemeral_admission=ephemeral_admission,
            attachment_refs=validated_attachment_refs, agent_creation=agent_creation,
        )
        return result
    finally:
        if ephemeral:
            if isinstance(session_id, str):
                ephemeral_runs.drain_buffers(session_id)
            if result is None or not result.success:
                _end_failed_run(session_id, ephemeral_admission)
        await ephemeral_runs.finish(ephemeral_admission, failed=result is None or not result.success)


def _end_failed_run(session_id: object, admission) -> None:
    """Schedule the run end of a failed ephemeral creation that owns a live temporary folder.

    A creation refused before its folder exists is not a run end. Once an agent
    is registered for the run, the manager hooks own its end: a cancellation or
    an error after the registration never marks a live run ended. Never awaits.
    """
    if not isinstance(session_id, str) or ephemeral_runs.is_registered(admission):
        return
    entry = temporary_folders.get_by_run(session_id)
    if entry is not None and entry.live:
        temporary_folder_cleanup.schedule_run_ended(session_id)


async def _create_session_from_payload(
    payload: dict, *, allow_hybrid: bool = False, ephemeral: bool = False, ephemeral_admission=None,
    attachment_refs: tuple[AttachmentRef, ...] | None, agent_creation: bool = False,
) -> SessionCreationResult:
    """Create a new session from a normalised payload.

    ``allow_hybrid`` is a TRUSTED keyword-only switch: only the WS handler
    (human web UI) passes ``True``. This service is also the entry point for
    ``session:create`` drop-request files, which any agent can write — a
    ``"hybrid": true`` key in the raw payload is therefore ignored unless the
    caller is trusted (hybrid mode is human-only, like project trust).

    Expected keys in ``payload``:
    - ``session_id``: client-supplied UUID (used as Claude Code session id;
      Codex mints its own and the canonical id is returned).
    - ``project_id``: project identifier (must exist in DB unless
      ``directory`` is also provided — see next entry). ``"projectless"``
      runs the session in a session folder: a new one, or the existing one
      named by ``projectless_folder``. No worktree. An ephemeral session gets
      a new temporary folder (deleted after the run unless a recorded session
      uses it); only an agent creation (``agent_creation``) can run an
      ephemeral session in an existing folder.
    - ``projectless_folder``: optional, projectless only. An existing session
      folder (a direct child of the projectless root) the session joins.
      A temporary folder is refused, for every creation.
    - ``directory``: optional. When present (CLI flow), the server creates
      the Project here via :func:`twicc.projects.register_project` if it
      doesn't exist yet (refused at or inside the projectless root; ignored
      for the projectless id). This is what makes ``project_added`` and
      ``workspaces_updated`` broadcasts originate from the main process,
      where they can reach connected UI clients live (the CLI runs in a
      separate process and can't broadcast itself). UI flow omits this
      key — the Project is then required to exist already.
    - ``provider``: string value of ``Provider`` enum.
    - ``text``: non-empty for new sessions.
    - ``title``: optional, max 200 chars.
    - ``images``, ``documents``: lists of SDK block dicts (already validated
      by the caller — the service does not re-validate attachments).
    - ``attachments``: staged refs ``[{bucket, id}, ...]`` (the WS composer,
      the CLI, the RPC, the MCP). They are planned once the settings are
      resolved and enforced, BEFORE any ``set_pending_*`` stash, so a plan
      error leaves no stash behind.
    - ``worktree_branch``, ``worktree_path``, ``worktree_start_from``:
      optional (CLI only). When ``worktree_branch`` is set, a new git
      worktree of the source project is created at ``worktree_path`` and the
      session is retargeted at it (``project_id``/``directory`` then name the
      source repo). ``worktree_start_from`` defaults to the source HEAD.
    - Plus all six ``AgentSettings`` fields (``None`` = use synced default).
    """
    # --- payload extraction (defensive, no schema validation) ----
    session_id = payload.get("session_id")
    project_id = payload.get("project_id")
    directory_hint = payload.get("directory")
    provider_str = payload.get("provider")
    text = (payload.get("text") or "").strip()
    title = payload.get("title")
    images = payload.get("images") or []
    documents = payload.get("documents") or []
    hidden = bool(payload.get("hidden", False))
    mute_on_user_turn = payload.get("mute_on_user_turn") is True
    tree_detached = payload.get("tree_detached") is True
    hybrid = bool(payload.get("hybrid")) if allow_hybrid else False
    agent_run = ephemeral and agent_creation
    if ephemeral:
        conflict = None
        if agent_run and (option := _meaningless_ephemeral_option(payload)) is not None:
            return SessionCreationResult(False, None, None, None, [SessionCreationError(
                option.field, "ephemeral_option_unsupported",
                ui_message_text(f"--ephemeral cannot be combined with {option.flag}.",
                                'backend.sessions.ephemeral_option_unsupported', {"option": option.flag}),
            )])
        if payload.get("hybrid"):
            conflict = ("ephemeral_hybrid_conflict", ui_message_text("Ephemeral sessions cannot use hybrid mode.", 'backend.sessions.ephemeral_hybrid_conflict'))
        elif payload.get("worktree_branch") or payload.get("worktree_path"):
            conflict = ("ephemeral_worktree_unsupported", ui_message_text("Create the project worktree before starting an ephemeral session.", 'backend.sessions.ephemeral_worktree_unsupported'))
        elif not agent_creation and payload.get("projectless_folder") is not None:
            conflict = ("ephemeral_join_unsupported", ui_message_text("An ephemeral session cannot join the folder of another session.", 'backend.sessions.ephemeral_join_unsupported'))
        elif payload.get("spawned_by_session_id") is not None:
            conflict = ("ephemeral_spawn_unsupported", ui_message_text("Ephemeral sessions cannot be spawned sessions.", 'backend.sessions.ephemeral_spawn_unsupported'))
        elif provider_str == Provider.CODEX.value:
            from twicc.providers.codex.agent.hardcoded_commands import parse_hardcoded_command
            if parse_hardcoded_command(text) is not None:
                conflict = ("ephemeral_command_unsupported", ui_message_text("An ephemeral Codex session requires a plain prompt.", 'backend.sessions.ephemeral_command_unsupported'))
        if conflict is not None:
            return SessionCreationResult(False, None, None, None, [SessionCreationError("ephemeral", *conflict)])
    if hybrid:
        # Hybrid mode is a feature-flagged capability (default OFF). Refuse to
        # mint a new already-hybrid session when the flag is unset — the agent
        # factory would refuse to launch it anyway (see ClaudeCodeAgentManager.
        # _create_agent), so reject early with a clear error.
        from django.conf import settings as django_settings

        if not django_settings.CLAUDE_HYBRID_ENABLED:
            return SessionCreationResult(
                False, None, None, None,
                [SessionCreationError("hybrid", "hybrid_disabled", ui_message_text("Hybrid mode is disabled on this server", 'backend.sessions.hybrid_disabled'))],
            )
    spawned_by_session_id = payload.get("spawned_by_session_id")  # str | None
    annotations = payload.get("annotations", {})
    if annotations is None:
        annotations = {}
    # Dockable-layout intention to freeze onto the new row. The web UI draft
    # carries its resolved/seeded layout here; a CLI session omits it, and we
    # resolve the project/global default below (just before stashing).
    layout = payload.get("layout")

    errors: list[SessionCreationError] = []
    if attachment_refs is None:
        try:
            attachment_refs = attachment_planner.validate_attachment_frame(payload)
        except AttachmentError as e:
            return SessionCreationResult(False, None, None, None, [SessionCreationError("attachments", e.code, attachment_drop.message_with_names(e))])
    if not session_id:
        errors.append(SessionCreationError("session_id", "missing", ui_message_text("session_id is required", 'backend.sessions.id_required')))
    if not project_id:
        errors.append(SessionCreationError("project_id", "missing", ui_message_text("project_id is required", 'backend.sessions.project_required')))
    if not provider_str:
        errors.append(SessionCreationError("provider", "missing", ui_message_text("provider is required", 'backend.sessions.provider_required')))
    if not text:
        errors.append(SessionCreationError("text", "empty_text", ui_message_text("text is required for a new session", 'backend.sessions.new_text_required')))
    annotations_error = _validate_annotations(annotations)
    if annotations_error is not None:
        errors.append(annotations_error)
    if errors:
        return SessionCreationResult(False, None, None, None, errors)

    # --- provider resolution ---------------------------------------
    try:
        provider = Provider(provider_str)
    except ValueError:
        return SessionCreationResult(False, None, None, None, [
            SessionCreationError("provider", "unknown_provider", ui_message_text(f"Unknown provider: {provider_str}", 'backend.sessions.unknown_provider', {"provider": provider_str}))
        ])

    # --- runtime gate ----------------------------------------------
    try:
        ensure_provider_running(provider)
    except ProviderDisabledError as e:
        return SessionCreationResult(False, None, None, None, [
            SessionCreationError("provider", "provider_disabled", attachment_drop.message_with_names(e))
        ])

    # --- project resolution / creation ---------------------------
    # CLI flow (``directory`` provided): get-or-create the Project here so
    # ``project_added`` + workspace auto-add broadcasts fire from the main
    # process. ``register_project`` also adopts the directory if the row
    # existed but had none yet (typical of claude_code/initial_sync rows
    # before background compute filled in the cwd).
    #
    # UI flow (no ``directory`` in payload): the Project is expected to
    # exist in DB already (created via ``POST /api/projects/`` or detected
    # by the sessions watcher).
    from twicc.core.models import Project

    # Worktree flow (CLI ``create-session``): land the session in a worktree of
    # the source project — either a NEW one (``--worktree-branch``, created
    # first) or an EXISTING one adopted in place (``--worktree-path`` alone) —
    # then retarget the session at the resulting worktree project. Only the CLI
    # sends these keys; the UI uses ``POST /api/projects/<id>/worktrees/`` (or
    # ``.../adopt``) and opens a draft against the result. The worktree inherits
    # the source's agent defaults / trust through ``worktree_of``, so the
    # settings the CLI resolved against the source still apply.
    worktree_branch = (payload.get("worktree_branch") or "").strip()
    worktree_path = (payload.get("worktree_path") or "").strip()
    # Projectless flow: the session runs in a session folder, new (reserved
    # here, created just before the first stash) or joined (it must exist).
    # The ``directory`` hint is ignored: the folder is the session directory.
    # An ephemeral session in a new folder gets a temporary folder (§4.2 of
    # docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md).
    projectless_folder: str | None = None
    reserved_folder = False
    temporary_folder = False
    if is_projectless(project_id):
        refusal = _projectless_refusal(payload)
        if refusal is not None:
            return SessionCreationResult(False, None, None, None, [refusal])
        joined = payload.get("projectless_folder")
        if joined is None:
            # ORM queries: through ``sync_to_async`` (the caller's thread lane), never the default executor.
            projectless_folder = await sync_to_async(reserve_session_folder)()
            reserved_folder = True
            temporary_folder = ephemeral
        elif isinstance(joined, str) and temporary_folders.is_temporary(joined):
            return SessionCreationResult(False, None, None, None, [SessionCreationError(
                "project_id", "projectless_folder_temporary",
                ui_message_text(f"Session folder {joined!r} is temporary: no session can join it.",
                                'backend.sessions.projectless_folder_temporary', {"path": repr(joined)}),
            )])
        elif await asyncio.to_thread(_is_session_folder_on_disk, joined):
            projectless_folder = joined
        else:
            return SessionCreationResult(False, None, None, None, [SessionCreationError(
                "project_id", "projectless_folder_not_found",
                ui_message_text(f"Session folder {joined!r} not found", 'backend.sessions.projectless_folder_not_found',
                                {"path": repr(joined)}),
            )])
        project = await run_under_db_write_lock(lambda: sync_to_async(ensure_projectless_project_sync)())
        directory_hint = None
    elif directory_hint and is_at_or_inside_root(directory_hint):
        # A forged payload must not register an ordinary project inside the root.
        return SessionCreationResult(False, None, None, None, [SessionCreationError(
            "project_id", "invalid_project", projectless_directory_message(),
        )])
    elif worktree_branch or worktree_path:
        from twicc.core.services.worktree_creation import (
            adopt_existing_worktree,
            create_worktree_from_source,
        )
        if worktree_branch:
            wt_result = await create_worktree_from_source(
                source_project_id=project_id,
                source_directory=directory_hint,
                path=worktree_path,
                branch=worktree_branch,
                start_from=payload.get("worktree_start_from"),
            )
        else:
            wt_result = await adopt_existing_worktree(
                source_project_id=project_id,
                source_directory=directory_hint,
                path=worktree_path,
            )
        if not wt_result.success:
            return SessionCreationResult(False, None, None, None, [
                SessionCreationError(e.field, e.code, e.message)
                for e in (wt_result.errors or [])
            ])
        project = wt_result.project
        project_id = wt_result.project_id
    elif directory_hint:
        if agent_run and not await sync_to_async(Project.objects.filter(id=project_id).exists)():
            # An ephemeral session never registers a project (spec §4.4).
            return SessionCreationResult(False, None, None, None, [SessionCreationError(
                "project_id", "ephemeral_project_unregistered",
                ui_message_text(f"{directory_hint!r} is not a registered project. An ephemeral session never registers one.",
                                'backend.sessions.ephemeral_project_unregistered', {"directory": repr(directory_hint)}),
            )])
        # ``register_project`` is the only direct DB write in this
        # service before the manager handoff — everything else here is
        # reads or in-memory caches. (``manager.create_session`` below
        # does perform DB writes itself, e.g. ``ProcessRun`` creation
        # and session-row updates inside ``BaseAgentManager._register_
        # and_start``; those will be wired separately in WIRE#3.) Wrap
        # it under
        # the DB write lock so the project create/adopt + the
        # ``project_added`` / workspace-auto-add broadcasts that follow
        # serialise FIFO with every other DB writer (watcher, DB-writer
        # consumer, etc.). The lock is NOT held across
        # ``manager.create_session`` below — that call boots the SDK
        # and can take seconds; holding the lock through it would
        # stall every other writer. Reentrance (LOCK#2) makes this
        # safe even if a future caller of the service wraps it under
        # the lock too.
        project, _ = await run_under_db_write_lock(
            lambda pid=project_id, d=directory_hint: register_project(pid, directory=d)
        )
    else:
        try:
            project = await sync_to_async(Project.objects.get)(id=project_id)
        except Project.DoesNotExist:
            return SessionCreationResult(False, None, None, None, [
                SessionCreationError("project_id", "project_not_found",
                                      ui_message_text(f"Project {project_id!r} not found", 'backend.sessions.project_not_found', {"project_id": repr(project_id)}))
            ])

    cwd = projectless_folder if projectless_folder is not None else project.directory
    if not cwd:
        return SessionCreationResult(False, None, None, None, [
            SessionCreationError("project_id", "project_no_directory",
                                  ui_message_text(f"Project {project_id!r} has no directory set", 'backend.sessions.project_no_directory', {"project_id": repr(project_id)}))
        ])
    if is_projectless_root(cwd):
        return SessionCreationResult(False, None, None, None, [
            SessionCreationError("project_id", "project_read_only", project_read_only_message())
        ])

    # --- spawned tree validation ---------------------------------
    # A forged or stale ID would later raise IntegrityError on the FK
    # constraint when the watcher creates the Session row. Fail loudly
    # now with a clear error rather than a downstream stack trace. When a
    # normal top-level session spawns its first child, initialize its own
    # spawn_root to itself so the whole tree can be queried by one indexed FK.
    spawn_root_session_id = None
    if spawned_by_session_id is not None:
        spawn_root_session_id = await run_under_db_write_lock(
            lambda: sync_to_async(_resolve_or_initialize_spawn_root_session_id)(
                spawned_by_session_id
            )
        )
        if spawn_root_session_id is None:
            return SessionCreationResult(False, None, None, None, [
                SessionCreationError(
                    "spawned_by_session_id", "invalid_spawned_by",
                    ui_message_text(f"spawned_by session {spawned_by_session_id!r} does not exist", 'backend.sessions.invalid_spawned_by', {"session_id": repr(spawned_by_session_id)}),
                )
            ])

    # --- build agent settings from the closed bundle --------------
    # NOTE: this reads every AgentSettings field — including those listed in
    # ``AGENT_SETTINGS_HIDDEN_FROM_FRONTEND`` — because this service is also
    # the CLI drop-file entry point, and the CLI is a legitimate backend-side
    # source that can set hidden fields (e.g. ``--no-question-widget``). The
    # WS path strips hidden fields upstream via
    # ``agent_settings_kwargs_from_frontend_payload`` before calling here.
    agent_settings = AgentSettings(**{
        field: payload.get(field) for field in AgentSettings._fields
    })
    if agent_run and agent_settings.question_widget is not True:
        # Nobody can answer a question of an agent-created run: the widget is off
        # by force, as the CLI does for ``--hidden``. An explicit ``True`` is refused below.
        agent_settings = agent_settings._replace(question_widget=False)

    # --- resolve provider helpers (needed for title validation and
    #     agent-settings resolution below) -------------------------
    helpers = get_provider_helpers(provider)

    # --- title --------------------------------------------------------
    if title is not None:
        title_result = helpers.validate_title(title)
        if title_result.error:
            return SessionCreationResult(False, None, None, None, [
                SessionCreationError("title", "invalid_title", title_result.error)
            ])
        title = title_result.title

    # --- resolve to effective settings: None -> global synced default --
    effective = helpers.resolve_agent_settings(agent_settings)
    # enforce_agent_settings_consistency RETURNS an AgentSettings (may be
    # the same instance if no demotion was needed, or a fresh one via
    # _replace). Capture it.
    effective = helpers.enforce_agent_settings_consistency(effective)

    # --- hidden constraints (defence in depth) -------------------
    # The CLI validates these before writing the drop-file; we re-validate
    # from the payload because the drop-file is a trust boundary (forged
    # or version-skewed callers can submit invalid combinations).
    from twicc.cli._drop_request.validation import validate_hidden_constraints
    if agent_run:
        # Nobody answers a request of an agent-created run: the hidden-session rule applies
        # to the mode the run starts with, after the clamp of an untrusted folder (spec §4.3).
        if await _ephemeral_run_untrusted(project_id, cwd, projectless_folder, temporary_folder):
            from twicc.core.services.trust import clamp_permission_mode_for_untrusted

            effective = effective._replace(
                permission_mode=clamp_permission_mode_for_untrusted(provider, effective.permission_mode),
            )
        hidden_errors = validate_hidden_constraints(provider.value, effective, hidden=True, flag="--ephemeral")
    else:
        hidden_errors = validate_hidden_constraints(
            provider.value, effective, hidden=hidden,
        )
    if hidden_errors:
        return SessionCreationResult(False, None, None, None, [
            SessionCreationError(e.field, e.code, e.message) for e in hidden_errors
        ])

    # --- composer attachments: plan BEFORE any stash (spec §6.6) ------
    # Needs the resolved model and context, so it runs after the settings
    # above; off the event loop (image decode). A plan error leaves no
    # ``set_pending_*`` stash behind.
    attachment_plan = None
    if attachment_refs:
        try:
            target = await plan_target.resolve_plan_target(
                provider=provider.value, effective_settings=effective, directory=cwd,
                hybrid=hybrid, ephemeral=ephemeral, live_agent=None,
            )
            attachment_plan = await attachment_planner.plan_attachments_off_loop(attachment_refs, target, text=text)
        except AttachmentError as e:
            code, message, names = attachment_planner.describe_attachment_error(e)
            return SessionCreationResult(
                False, None, None, None, [SessionCreationError("attachments", code, message)], error_names=names,
            )

    # --- session folder: created after the last validation, before the
    #     first stash, so a refused creation leaves no folder behind. The
    #     projection runs here, outside the agent manager lock: a Codex
    #     write starts a process and must block no other session. A
    #     temporary folder gets no row and no projection: either one would
    #     make it a normal folder. ---------------------------------------
    if projectless_folder is not None:
        if reserved_folder:
            try:
                if temporary_folder:
                    await temporary_folders.create_temporary_folder(projectless_folder, run_id=session_id)
                else:
                    await create_session_folder(projectless_folder)
            except FileExistsError:
                return SessionCreationResult(False, None, None, None, [SessionCreationError(
                    "project_id", "projectless_folder_conflict",
                    ui_message_text(f"Session folder {projectless_folder!r} already exists", 'backend.sessions.projectless_folder_conflict',
                                    {"path": repr(projectless_folder)}),
                )])
        if not temporary_folder:
            await ensure_folder_projected(projectless_folder, provider)

    # --- stash title and agent settings (consumed by the watcher when it
    #     creates the Session row from the JSONL) ----------------------
    if title is not None and not ephemeral:
        set_pending_title(session_id, title, origin=capture_origin())
    set_pending_agent_settings(session_id, agent_settings)

    # --- compose the TwiCC system-prompt addendum --------------------
    # Frozen at creation time and persisted on the row by the watcher.
    # See ``Session.system_prompt_addendum``: the cache key on Anthropic /
    # OpenAI requires the system prompt to be byte-stable across resumes,
    # so this snapshot is what every subsequent ``--append-system-prompt``
    # / ``developer_instructions`` replay will use verbatim.
    addendum_session_id = session_id if provider == Provider.CLAUDE_CODE else None

    def _build_addendum() -> str:
        from twicc.core.models import Session as SessionModel

        spawned_by_project_id: str | None = None
        spawned_by_title: str | None = None
        if spawned_by_session_id:
            parent = (
                SessionModel.objects
                .filter(id=spawned_by_session_id)
                .only("project_id", "title")
                .first()
            )
            if parent is not None:
                spawned_by_project_id = parent.project_id
                # May still be None: a parent spawned moments ago has no title
                # yet (it is derived from its own first user message).
                spawned_by_title = parent.title

        return compose_addendum(
            provider=provider.value,
            project_id=project_id,
            resolved_settings=effective,
            session_id=addendum_session_id,
            started_at=datetime.now(UTC),
            spawned_by_id=spawned_by_session_id,
            spawned_by_title=spawned_by_title,
            spawned_by_project_id=spawned_by_project_id,
            hidden=hidden,
            annotations=annotations,
            projectless_folder=projectless_folder,
            **({"ephemeral": True, "ephemeral_temporary_folder": temporary_folder} if ephemeral else {}),
        )

    system_prompt_addendum = await sync_to_async(_build_addendum)()

    # No layout in the payload (CLI path) → resolve the inherited project/global default to freeze.
    if ephemeral:
        layout = {}
    elif not isinstance(layout, dict):
        from twicc.project_layout_default import resolve_project_layout_default
        layout = await sync_to_async(resolve_project_layout_default)(project_id, directory=directory_hint)

    set_pending_session_attributes(
        session_id,
        hidden=hidden,
        mute_on_user_turn=mute_on_user_turn,
        tree_detached=tree_detached,
        spawned_by_id=spawned_by_session_id,
        spawn_root_id=spawn_root_session_id,
        annotations=annotations,
        system_prompt_addendum=system_prompt_addendum,
        hybrid=hybrid,
        layout=layout,
        ephemeral=ephemeral,
        origin=capture_origin(),
        projectless_folder=projectless_folder,
    )

    # --- invoke the agent manager --------------------------------
    from twicc.agent.registry import get_agent_manager_registry
    manager = get_agent_manager_registry().get(provider)
    completion_token = str(uuid4())
    if agent_run:
        # Opened before the start: a run can end, and record, before the call returns.
        ephemeral_results.begin(session_id, provider=provider.value, project_id=project_id)
    try:
        try:
            canonical_id = await manager.create_session(
                session_id, project_id, cwd, text,
                settings=effective, images=images, documents=documents,
                ephemeral_admission=ephemeral_admission,
                **({"completion_token": completion_token, "completion_cursor": 0} if not ephemeral else {}),
                **({"ephemeral": True} if ephemeral else {}),
                **({"agent_created": True} if agent_run else {}),
                **({"attachment_plan": attachment_plan} if attachment_plan is not None else {}),
            )
        except BaseException:
            if agent_run:
                # The caller gets no id to wait on: nothing stays, whatever the run end recorded.
                ephemeral_results.forget(session_id)
            raise
    except RuntimeError as e:
        code = getattr(e, "code", "manager_busy")
        if attachment_drop.is_attachment_code(code):
            names = tuple(getattr(e, "names", ()) or ())
            return SessionCreationResult(
                False, None, None, None,
                [SessionCreationError("attachments", code, attachment_drop.message_with_names(e))],
                error_names=names,
            )
        return SessionCreationResult(False, None, None, None, [
            SessionCreationError(
                "session", code, attachment_drop.message_with_names(e),
                reason=e.reason if isinstance(e, AgentStartError) else None,
            )
        ])

    if agent_run:
        if ephemeral_results.state(session_id) is None:
            # The entry went away during the start (a provider stop forgets its live runs):
            # the caller could neither wait on nor stop the run. Stop it and report a failure.
            await manager.kill_agent(canonical_id, reason="startup-failed")
            return SessionCreationResult(False, None, None, None, [SessionCreationError(
                "session", "agent_start_failed",
                ui_message_text("The ephemeral run could not start.", 'backend.agent.ephemeralStartFailed'),
            )])
        ephemeral_results.bind(session_id, canonical_id)
    status_extra = {}
    if not ephemeral:
        from twicc.agent.base_manager import BaseAgentManager

        status_extra["last_line"] = 0
        if isinstance(manager, BaseAgentManager):
            try:
                receipt = await manager.wait_for_completion_input(completion_token)
            except RuntimeError as exc:
                return SessionCreationResult(False, None, None, None, [
                    SessionCreationError(
                        "session", getattr(exc, "code", "send_uncertain"), attachment_drop.message_with_names(exc),
                        reason=exc.reason if isinstance(exc, AgentStartError) else None,
                    ),
                ])
            if receipt is not None:
                status_extra["wait_token"] = completion_token

    return SessionCreationResult(
        success=True,
        session_id=canonical_id,
        provider=provider.value,
        project_id=project_id,
        errors=None,
        status_extra=status_extra,
    )


class _EphemeralOption(NamedTuple):
    """An option with no meaning for an agent-created ephemeral run (spec §4.4)."""
    field: str  # payload key
    flag: str  # CLI flag named in the refusal
    is_set: Callable[[object], bool]  # whether the payload value sets it (read as the service reads it)


_MEANINGLESS_EPHEMERAL_OPTIONS: tuple[_EphemeralOption, ...] = (
    _EphemeralOption("hidden", "--hidden", bool),
    _EphemeralOption("mute_on_user_turn", "--mute-on-user-turn", lambda value: value is True),
    _EphemeralOption("tree_detached", "--tree-detached", lambda value: value is True),
    _EphemeralOption("title", "--title", lambda value: value is not None),
    _EphemeralOption("annotations", "--annotation", bool),
)


def _meaningless_ephemeral_option(payload: dict) -> _EphemeralOption | None:
    """Return the first option an agent-created ephemeral run cannot have."""
    for option in _MEANINGLESS_EPHEMERAL_OPTIONS:
        if option.is_set(payload.get(option.field)):
            return option
    return None


async def _ephemeral_run_untrusted(
    project_id: str, cwd: str, projectless_folder: str | None, temporary_folder: bool,
) -> bool:
    """Return whether an agent-created run starts untrusted (spec §4.3).

    A temporary folder has no row: it reads the global setting at each check.
    A joined session folder has its own decision. Else the project decides.
    """
    from twicc.core.services.projectless_folders import default_folder_trust, folder_trusted
    from twicc.core.services.trust import project_is_untrusted

    if temporary_folder:
        return not await sync_to_async(default_folder_trust)()
    if projectless_folder is not None:
        return not await sync_to_async(folder_trusted)(projectless_folder)
    return await sync_to_async(project_is_untrusted)(project_id, directory=cwd)


def _projectless_refusal(payload: dict) -> SessionCreationError | None:
    """Refuse the creation options a projectless session cannot have."""
    if payload.get("worktree_branch") or payload.get("worktree_path"):
        return SessionCreationError("project_id", "invalid_project", ui_message_text(
            "A projectless session cannot run in a worktree.", 'backend.sessions.projectless_worktree'))
    return None


def _is_session_folder_on_disk(path: object) -> bool:
    """Return whether ``path`` is an existing session folder (not the root, not a subdirectory)."""
    return isinstance(path, str) and session_folder_of(path) == path and os.path.isdir(path)


def _validate_annotations(annotations: object) -> SessionCreationError | None:
    if not isinstance(annotations, dict):
        return SessionCreationError(
            "annotations",
            "invalid_annotations",
            ui_message_text("annotations must be a JSON object.", 'backend.sessions.annotations_object'),
        )
    try:
        orjson.dumps(annotations)
    except TypeError as e:
        return SessionCreationError(
            "annotations",
            "invalid_annotations",
            ui_message_text(f"annotations must be JSON-serializable: {e}", 'backend.sessions.annotations_serializable', {"detail": str(e)}),
        )
    return None


def _resolve_or_initialize_spawn_root_session_id(spawned_by_session_id: str) -> str | None:
    """Return the spawner's root id and initialize it when absent.

    Synchronous by design; async callers must run this through
    ``sync_to_async``. The helper writes the spawner row when it becomes
    the root of a spawned-session tree, so callers should hold the DB
    write lock.
    """
    from twicc.core.models import Session

    spawned_by_session = (
        Session.objects
        .filter(pk=spawned_by_session_id)
        .values("id", "spawn_root_id")
        .first()
    )
    if spawned_by_session is None:
        return None

    root_id = spawned_by_session["spawn_root_id"] or spawned_by_session["id"]
    if spawned_by_session["spawn_root_id"] is None:
        Session.objects.filter(
            pk=spawned_by_session["id"],
            spawn_root__isnull=True,
        ).update(spawn_root_id=spawned_by_session["id"])
    return root_id
