"""
Simple JSON serializers for core models.

Note: These serializers only access model attributes that are already loaded
in memory (no lazy-loaded relationships, no database queries). This makes them
safe to call from async contexts without sync_to_async wrapping, as long as
the model instance was already fetched from the database.
"""


from collections.abc import Mapping

from twicc.core.content_storage.readers import effective_current
from twicc.core.models import SessionItem
from twicc.core.prepared_queries import PreparedList, PreparedValues
from twicc.core.session_availability import row_unavailable_reason
from twicc.inline_artifacts.publications import latest_publications
from twicc.project_icons import project_own_icon_url, project_repo_icon_url
from twicc.projectless import is_projectless, projectless_root
from twicc.providers.helpers import AGENT_SETTINGS_HIDDEN_FROM_FRONTEND, AgentSettings, get_provider_helpers


def session_compute_ready(session) -> bool:
    """Return whether a session uses its provider's current compute rules."""

    return session.compute_version == get_provider_helpers(session.provider).current_compute_version


def serialize_project(project):
    """Serialize a Project model to a dictionary."""
    return {
        "id": project.id,
        "directory": project.directory,
        "git_root": project.git_root,
        "sessions_count": project.sessions_count,
        "mtime": project.mtime,
        "stale": project.stale,
        "name": project.name,
        "color": project.color,
        "archived": project.archived,
        "total_cost": float(project.total_cost) if project.total_cost else None,
        # Non-null => this project is a git worktree; the value is the id of its
        # main repository's project (or None when it is not a worktree). We read
        # the raw FK id (``worktree_of_id``) rather than ``worktree_of`` to avoid
        # the lazy relationship load — keeping this serializer query-free and
        # safe to call from async contexts (see module docstring).
        "worktree_of": project.worktree_of_id,
        # Cross-provider trust: True/False = explicit decision, None = no own
        # decision (the front resolves the effective value by walking ancestors
        # / the worktree_of link). ``trust_imported`` is internal bookkeeping
        # and intentionally not exposed.
        "trust": project.trust,
        "trust_propagation": project.trust_propagation,
        # Per-project agent settings defaults (optional). default_provider is
        # the provider a new session defaults to (None = inherit). The front
        # resolves both by walking the project chain (worktree_of / path
        # ancestors); see frontend/src/utils/projectAgentDefaults.js.
        "default_provider": project.default_provider,
        "default_agent_settings": project.default_agent_settings,
        # Per-project default layout id (named-layout id / "single-pane" / None=inherit).
        "default_layout_id": project.default_layout_id,
        # Per-project Browser-pane default URL (None = inherit; see models.py).
        "browser_urls": project.browser_urls or [],
        # Absolute base directory for new git worktrees of this project (None =
        # inherit the global worktreeDirectoryTemplate expanded against the project).
        "worktree_directory": project.worktree_directory,
        # Project icon — two independent bricks; the EFFECTIVE icon is resolved
        # CLIENT-SIDE by walking the project chain so a manual override cascades
        # to descendants (utils/projectIcon.js), keeping this serializer
        # query-free. ``icon`` is the per-project state ("inherit"/"none"/token);
        # ``icon_override_url`` is this project's OWN manual icon (or null);
        # ``repo_icon_url`` is the auto-discovered repo icon for its anchor (the
        # socle, shared by the repo). See docs/archives/plans/2026-07-17-project-icons-design.md.
        "icon": project.icon,
        "icon_override_url": project_own_icon_url(project),
        "repo_icon_url": project_repo_icon_url(project),
        # The git root feeding ``repo_icon_url`` when it differs from ``git_root``
        # (worktree main repo / umbrella).
        "icon_anchor": project.icon_anchor,
        # The special project of projectless sessions (it has no directory).
        "projectless": is_projectless(project.id),
        # An ordinary project whose directory is the projectless root itself:
        # read-only, never a new-session target nor a move destination.
        "projectless_root": project.directory is not None and project.directory == projectless_root(),
    }


def serialize_artifact_bookmark(bookmark):
    """Serialize an ArtifactBookmark to a dict. Pure: no DB queries — FK ids via
    *_id, root computed from the session id (no relationship access)."""
    import os
    from twicc.paths import get_session_artifacts_dir

    rel = bookmark.relative_path
    return {
        "id": bookmark.id,
        "name": bookmark.name,
        "scope": bookmark.scope,
        "session_id": bookmark.session_id,
        "project_id": bookmark.project_id,
        "relative_path": rel,
        "root": str(get_session_artifacts_dir(bookmark.session_id)),
        "file_ext": os.path.splitext(rel)[1].lstrip(".").lower(),
        "allowed_hosts": bookmark.allowed_hosts,
        "denied_hosts": bookmark.denied_hosts,
        "created_at": bookmark.created_at.isoformat() if bookmark.created_at else None,
        "updated_at": bookmark.updated_at.isoformat() if bookmark.updated_at else None,
    }


def serialize_network_denial(denial):
    """Serialize an ArtifactNetworkDenial. Callers must select_related("share")
    (pure-serializer convention: no queries here)."""
    share = denial.share
    return {
        "host_key": denial.host_key,
        "kind": denial.kind,
        "share": {"id": share.id, "label": share.label or "", "status": share.status()} if share else None,
        "ip": denial.ip,
        "user_agent": denial.user_agent,
        "count": denial.count,
        "first_at": denial.first_at.isoformat() if denial.first_at else None,
        "last_at": denial.last_at.isoformat() if denial.last_at else None,
    }


#: The reduced projection that ``sessions``, ``sessions get``, ``session agents``,
#: ``session <id>`` and ``whoami`` return by default (``--full`` returns the
#: full payload). Lives next to the serializer on purpose: a new field
#: gets classified the moment it is added, instead of silently landing in the
#: full payload and never being reconsidered.
#:
#: The rule: everything except what is verbose or of no use to a caller — the
#: per-session blobs (``tasks``, ``plan_paths``, ``goals``, ``layout``), the
#: redundant timestamps ``last_new_content_at`` already answers for (``mtime``,
#: ``last_started_at``, ``last_updated_at``, ``last_stopped_at``,
#: ``last_viewed_at``), the cost breakdown (``self_cost``, ``subagents_cost``),
#: ``slug``, ``browser_url`` and ``compute_version_up_to_date``.
#:
#: Distinct from ``TOPOLOGY_SESSION_FIELDS`` (``twicc/cli/topology.py``) and
#: deliberately so: a tree carries no visibility state, a flat listing needs
#: it. Merging them would make every topology node carry listing-only fields.
SESSION_LISTING_FIELDS = (
    # Identity, filiation included: ``parent_session_id`` is what tells a
    # subagent apart from a session — including in the ``process`` block the
    # CLI joins on top, whose ``null`` means exactly "subagent".
    "id", "project_id", "provider", "title", "title_origin", "annotations",
    "parent_session_id", "spawned_by", "spawn_root",
    # Position in time and budget
    "created_at", "last_new_content_at",
    "context_usage", "context_max", "total_cost",
    "user_message_count", "model", "git_branch",
    # State a caller may have filtered on, and needs to read back
    "archived", "hidden", "pinned", "stale", "unavailable_reason",
    "mute_on_user_turn", "tree_detached",
    # A pending auto-resume after a provider error (null when none): a caller
    # that waits on a failed session needs to know TwiCC will resume it.
    "auto_resume",
    # "there is more here" — each replaces a payload the caller can fetch
    "has_artifacts", "has_plan", "has_workflows", "has_tasks", "has_goals",
    # Detail a caller acts on: where the session runs and writes, and the
    # agent settings it runs with. Four of these (project_directory,
    # scratch_dir, orchestration_scratch_dir, question_widget) come from the
    # CLI enrichment (twicc/cli/_session_payload.py), which runs before this
    # projection.
    "last_line", "cwd", "projectless_folder", "git_directory", "project_directory", "artifacts_dir",
    # ``hybrid``: legacy of the removed hybrid CLI mode (see models.Session.hybrid).
    "scratch_dir", "orchestration_scratch_dir", "compacted", "hybrid",
    "permission_mode", "selected_model", "effort", "thinking_enabled",
    "claude_in_chrome", "fast_mode", "question_widget",
)


def slim_session(serialized: dict) -> dict:
    """Project a serialized session down to :data:`SESSION_LISTING_FIELDS`."""
    return {field: serialized[field] for field in SESSION_LISTING_FIELDS if field in serialized}


def serialize_session(session, *, artifacts_root=None):
    """
    Serialize a Session model to a dictionary.

    ``artifacts_root`` is the artifacts directory (``paths.get_artifacts_dir()``)
    when the caller already resolved it: a list serializes hundreds of sessions,
    and resolving the data dir costs a ``realpath`` each time. See
    :func:`serialize_sessions`.

    Includes ``compute_version_up_to_date`` boolean to indicate if the session's
    metadata has been computed with the current version of rules. The reference
    version comes from the owning provider's ``current_compute_version`` so
    bumping one provider's compute does not invalidate sessions of another;
    for providers without a compute pipeline (``current_compute_version=None``)
    sessions match their default ``compute_version=NULL`` and are reported
    up-to-date.

    Works for both regular sessions and subagents. For subagents,
    parent_session_id will be set; for regular sessions it will be None.

    For the title field, pending titles take priority over the database value.
    This ensures that when a session is created with a custom title, the title
    is immediately visible even before it's written to the JSONL file.
    """
    from twicc.core.models import SessionType
    from twicc.pending_titles import get_pending_title
    from twicc.artifacts_watcher import session_has_artifacts
    from twicc.paths import get_artifacts_dir

    if artifacts_root is None:
        artifacts_root = get_artifacts_dir()

    # Use pending title if available, otherwise use the stored title
    pending_title = get_pending_title(session.id)
    title = pending_title or session.title

    # O(1) in-memory read of the ArtifactsWatcher set (no I/O — safe here per
    # the module docstring's "no DB / no I/O" contract).
    has_artifacts = session_has_artifacts(session.id)

    provider_helpers = get_provider_helpers(session.provider)

    # A session whose history is unavailable keeps its metadata, not the blobs
    # extracted from its content (tasks, goals, plans, inline artifacts, the
    # workflow flag): see ``twicc.core.session_availability``. Emptied here, so
    # every consumer of the payload (tabs, goal bar, CLI ``--full``) loses them.
    content_hidden = row_unavailable_reason(session) is not None

    return {
        "id": session.id,
        "project_id": session.project_id,
        "provider": session.provider,  # Backend provider (see Provider enum)
        "type": session.type,  # Authoritative regular/native identity for frontend publication gates
        "parent_session_id": session.parent_session_id,  # None for regular sessions, set for subagents
        "last_line": session.last_line,
        "mtime": session.mtime,
        "created_at": session.created_at.isoformat() if session.created_at else None,
        "last_started_at": session.last_started_at.isoformat() if session.last_started_at else None,
        "last_updated_at": session.last_updated_at.isoformat() if session.last_updated_at else None,
        "last_stopped_at": session.last_stopped_at.isoformat() if session.last_stopped_at else None,
        "last_new_content_at": session.last_new_content_at.isoformat() if session.last_new_content_at else None,
        "last_viewed_at": session.last_viewed_at.isoformat() if session.last_viewed_at else None,
        "stale": session.stale,
        "title": title,  # Session title (from pending, first user message, or custom-title)
        "title_origin": session.title_origin,
        "has_pending_title": pending_title is not None,
        # Provider-supplied short identifier — Codex stores the agent_nickname
        # of a subagent here (e.g. "Bohr"), the frontend uses it for the
        # subagent tab labels and the SessionHeader name.
        "slug": session.slug,
        "user_message_count": session.user_message_count,  # Number of user messages (message turns)
        # Boolean indicating if session metadata is up-to-date for the owning provider
        "compute_version_up_to_date": session_compute_ready(session),
        # Why the history cannot be shown (Codex rollout gone or refused by
        # Codex's migration), or None. See ``Session.unavailable_reason``.
        "unavailable_reason": session.unavailable_reason,
        # Cost and context usage fields
        "context_usage": session.context_usage,  # Current context usage in tokens
        "self_cost": float(session.self_cost) if session.self_cost else None,  # Own items cost in USD
        "subagents_cost": float(session.subagents_cost) if session.subagents_cost else None,  # Sum of subagents cost
        "total_cost": float(session.total_cost) if session.total_cost else None,  # Total cost in USD
        # Runtime environment fields
        "cwd": session.cwd,  # Current working directory
        # Session folder of a projectless session (where it runs), None otherwise
        "projectless_folder": session.projectless_folder,
        "git_branch": session.git_branch or (session.cwd_git_branch if session.git_directory else None),  # Resolved branch, fallback to cwd
        "git_directory": session.git_directory,  # Resolved git root directory
        "model": provider_helpers.serialize_model(session.model),  # Model info object
        # User-controlled fields
        "archived": session.archived,  # Whether the session is archived
        "pinned": session.pinned,  # Whether the session is pinned
        "mute_on_user_turn": session.mute_on_user_turn,
        "tree_detached": session.tree_detached,
        "sidebar_parent_id": session.sidebar_parent_id,
        "sidebar_tree_root": session.sidebar_tree_root,
        "tree_placement_revision": session.tree_placement_revision,
        # Auto-resume series after a provider error, or None. Shape and
        # transitions: ``twicc.agent.auto_resume`` (design
        # docs/plans/2026-12-02-provider-error-auto-resume-design.md, §4.2).
        "auto_resume": session.auto_resume,
        "layout": session.layout,  # Per-session dockable-layout intention (UI state; {} = single pane)
        "browser_url": session.browser_url,  # Browser-pane last URL (UI state; None = use the resolved default)
        "inline_artifacts": (
            latest_publications(session.inline_artifacts)
            if session.type == SessionType.SESSION and not content_hidden else {}
        ),
        "tasks": {} if content_hidden else session.tasks,  # Latest task/todo/plan snapshot (common shape; {} = none). Not consumed by the UI yet
        # Plan-like documents touched by the session (list; [] = none) —
        # emitted verbatim, honoring this serializer's query-free contract:
        # relative entries are resolved client-side against the project
        # directory (with the ``worktree_of`` parent as fallback). Drives the
        # Plan tab; see ``Session.plan_paths``.
        "plan_paths": [] if content_hidden else session.plan_paths,
        "goals": [] if content_hidden else session.goals,  # Goal lifecycle history (list; [] = none). Last entry drives the footer goal bar

        "hybrid": session.hybrid,  # Legacy of the removed hybrid CLI mode (see models.Session.hybrid)
        # Closed AgentSettings bundle (cross-provider). Fields listed in
        # ``AGENT_SETTINGS_HIDDEN_FROM_FRONTEND`` are filtered out so they
        # never leak to the frontend.
        **{
            field: getattr(session, field)
            for field in AgentSettings._fields
            if field not in AGENT_SETTINGS_HIDDEN_FROM_FRONTEND
        },
        # Whether the session has been compacted at least once
        "compacted": session.compacted,
        # Whether the session has at least one Claude Code workflow run
        # (``wf_*.json`` in its ``<session_id>/workflows/`` folder). Monotonic /
        # one-way; latched live by the watcher and backfilled by the background
        # compute. See ``Session.has_workflows``.
        "has_workflows": session.has_workflows and not content_hidden,
        # Companion flags to the ``tasks`` / ``goals`` blobs above, in the same
        # family as ``has_workflows`` / ``has_artifacts`` / ``has_plan``: they
        # say whether there is anything to fetch without carrying the payload,
        # which is what makes the slim listing projection usable — drop the blob,
        # keep the signal.
        "has_tasks": bool(session.tasks) and not content_hidden,
        "has_goals": bool(session.goals) and not content_hidden,
        # Per-session artifacts (files under <data_dir>/artifacts/<id>/). The
        # Artifacts tab is always present and mounts on ``artifacts_dir``, which
        # is therefore always sent — the folder may not exist on disk yet (the
        # backend creates it on the first write into it). ``has_artifacts`` says
        # whether anything was ever seen in it: monotonic, flips false->true
        # live via the ``artifacts_available`` WS message.
        "has_artifacts": has_artifacts,
        "artifacts_dir": str(artifacts_root / session.id),  # == paths.get_session_artifacts_dir(session.id)
        # Provider plan file (Claude Code: ``<claude home>/plans/<slug>.md``). The
        # frontend shows a read-only Plan tab when ``has_plan`` is true and
        # fetches the markdown from ``/api/sessions/<id>/plan/``. Provider-
        # agnostic: ``session_has_plan`` reads each provider's live plans-watcher
        # set in the server (O(1)); off the server (CLI, background compute) it
        # falls back to an on-disk check so the flag stays accurate there too — a
        # read, within the serializer's no-write contract. NOT monotonic — flips
        # both ways live via the ``plan_available`` / ``plan_gone`` WS messages.
        "has_plan": not content_hidden and provider_helpers.session_has_plan(session),
        # Hidden + spawned tree links (cf. hidden-sessions design spec). The
        # frontend never sees a hidden session via REST (filtered server
        # side); the CLI uses these fields when it explicitly opts into
        # hidden listings via --include-hidden / --only-hidden.
        "hidden": session.hidden,
        "spawned_by": session.spawned_by_id,
        "spawn_root": session.spawn_root_id,
        "annotations": session.annotations,
    }


def serialize_sessions(sessions) -> list[dict]:
    """Serialize several sessions with :func:`serialize_session`, resolving their shared inputs once."""
    from twicc.paths import get_artifacts_dir

    artifacts_root = get_artifacts_dir()
    return [serialize_session(session, artifacts_root=artifacts_root) for session in sessions]


def serialize_usage_snapshot(snapshot, period_costs=None, references=None):
    """
    Serialize a UsageSnapshot model to a dictionary.

    Sends raw stored data — the frontend computes derived values
    (temporal %, burn rate, levels).

    Args:
        snapshot: UsageSnapshot model instance.
        period_costs: Optional dict with "five_hour" and "seven_day" cost data
            from compute_period_costs(). Each contains spent, estimated_period,
            estimated_monthly.
        references: Optional dict with historical reference snapshots for
            recent burn rate computation (keys: "one_hour", "one_day").
    """
    def _fmt_dt(dt):
        return dt.isoformat() if dt else None

    data = {
        "provider": snapshot.provider,
        "fetched_at": _fmt_dt(snapshot.fetched_at),
        # Five-hour quota
        "five_hour_utilization": snapshot.five_hour_utilization,
        "five_hour_resets_at": _fmt_dt(snapshot.five_hour_resets_at),
        # Seven-day global quota
        "seven_day_utilization": snapshot.seven_day_utilization,
        "seven_day_resets_at": _fmt_dt(snapshot.seven_day_resets_at),
        # Extra usage
        "extra_usage_is_enabled": snapshot.extra_usage_is_enabled,
        "extra_usage_monthly_limit": snapshot.extra_usage_monthly_limit,
        "extra_usage_used_credits": snapshot.extra_usage_used_credits,
        "extra_usage_utilization": snapshot.extra_usage_utilization,
        "extra_usage_remaining_credits": snapshot.extra_usage_remaining_credits,
        "extra_usage_currency": snapshot.extra_usage_currency,
        "extra_usage_decimal_places": snapshot.extra_usage_decimal_places,
    }

    # Period cost data (spent, estimated_period, estimated_monthly)
    if period_costs:
        data["period_costs"] = period_costs

    # Reference snapshots for recent burn rate computation
    if references:
        data["references"] = references

    return data


def serialize_session_item(item):
    """
    Serialize a SessionItem model to a dictionary with full content.

    Used by:
    - GET /api/.../items/?range=... endpoint
    - WebSocket item_created messages
    """
    return {
        "line_num": item.line_num,
        "content": effective_current(item),
        # Display metadata fields
        "display_level": item.display_level,
        "group_head": item.group_head,
        "group_tail": item.group_tail,
        "kind": item.kind,
        # Item timestamp (ISO 8601, UTC) — the moment the provider wrote this
        # JSONL line. Surfaced so the frontend can place per-block day separators
        # without parsing the raw content (and even before content is loaded).
        "timestamp": item.timestamp.isoformat() if item.timestamp else None,
    }


SESSION_ITEM_METADATA_FIELDS = ("line_num", "display_level", "group_head", "group_tail", "kind", "timestamp")


def serialize_session_items_metadata(queryset):
    """
    Serialize the SessionItems of a queryset to dictionaries WITHOUT content, ordered by line_num.

    Used by:
    - GET /api/.../items/metadata/ endpoint
    - GET share/<token>/api/items/metadata/ endpoints
    - WebSocket session_items_added messages (updated_metadata)

    Callers only filter the queryset: this function picks the fields. Reading
    them with ``.values()`` skips building one model instance per row, the main
    cost on sessions with tens of thousands of items.
    """
    rows = list(queryset.order_by("line_num").values(*SESSION_ITEM_METADATA_FIELDS))
    for row in rows:
        # Item timestamp (ISO 8601, UTC) — surfaced at the metadata level so the
        # frontend has it for every item up front (content stays lazy-loaded),
        # which is what per-block day separators need.
        timestamp = row["timestamp"]
        row["timestamp"] = timestamp.isoformat() if timestamp else None
    return rows


# The metadata the watcher sends after every live slice, compiled once per list length
# (``twicc.core.prepared_queries``).
_LINE_METADATA = PreparedValues(
    lambda session_id, lines: SessionItem.objects.filter(session_id=session_id, line_num__in=lines)
    .order_by("line_num").values_list(*SESSION_ITEM_METADATA_FIELDS),
    session_id="\0prepared-session", lines=PreparedList(int),
)


def session_items_metadata(session_id: str, line_nums) -> list[dict]:
    """:func:`serialize_session_items_metadata` of the session's items at ``line_nums``."""
    rows = []
    for values in _LINE_METADATA(session_id=session_id, lines=line_nums):
        row = dict(zip(SESSION_ITEM_METADATA_FIELDS, values, strict=True))
        timestamp = row["timestamp"]
        row["timestamp"] = timestamp.isoformat() if timestamp else None
        rows.append(row)
    return rows


def serialize_live_session_items(session_id: str, line_nums, contents: Mapping[int, str]) -> list[dict]:
    """The items a live slice just stored, as :func:`serialize_session_item` gives them, ordered by line_num.

    The metadata come fresh from the database (a later line of the slice can move an earlier
    one's group); the content is the text the slice stored (``contents``, by line), never read back.
    """
    return [{
        "line_num": row["line_num"],
        "content": contents[row["line_num"]],
        "display_level": row["display_level"],
        "group_head": row["group_head"],
        "group_tail": row["group_tail"],
        "kind": row["kind"],
        "timestamp": row["timestamp"],
    } for row in session_items_metadata(session_id, line_nums)]


_PRIVATE_SHARE_OPTION_KEYS = frozenset({"_codex_rollout_migration_anchor"})


def _serialize_share_options(options: dict | None) -> dict:
    return {
        key: value
        for key, value in (options or {}).items()
        if key not in _PRIVATE_SHARE_OPTION_KEYS
    }


def serialize_share(share):
    """Owner-facing full serializer. Query-light: reads target refs via *_id and
    only touches the related row's already-loaded fields (callers select_related).
    Computes ``url_path`` and, for artifact shares, ``source_updated_at`` (outdated
    badge) — the latter walks the FS, so callers on a hot path may skip it by
    passing a pre-fetched share whose related bookmark is None."""
    from twicc.core.enums import ShareKind

    data = {
        "id": share.id,
        "token": share.token,  # plaintext (O2) — owner UI needs it to build the URL
        "kind": share.kind,
        "label": share.label,
        "has_password": bool(share.password_hash),
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "revoked_at": share.revoked_at.isoformat() if share.revoked_at else None,
        "status": share.status(),
        "options": _serialize_share_options(share.options),
        "view_count": share.view_count,
        "last_viewed_at": share.last_viewed_at.isoformat() if share.last_viewed_at else None,
        "notify_on_view": share.notify_on_view,
        "created_at": share.created_at.isoformat() if share.created_at else None,
        "updated_at": share.updated_at.isoformat() if share.updated_at else None,
        "url_path": f"/share/{share.token}/",
    }
    if share.kind == ShareKind.SESSION.value:
        data["options"].setdefault("include_inline_artifacts", True)
        state = share.inline_artifact_exports or {}
        data["inline_artifact_data_errors"] = [
            {"artifact_id": record["artifact_id"], "error": "export_failed"}
            for key, record in state.get("selected", {}).items()
            if state.get("artifacts", {}).get(key, {}).get("data_error")
        ]
        data["session_id"] = share.session_id
        sess = share.session if share.session_id else None
        data["project_id"] = sess.project_id if sess else None
        data["target_title"] = (sess.title if sess else None)
    else:
        data["bookmark_id"] = share.artifact_bookmark_id
        bm = share.artifact_bookmark if share.artifact_bookmark_id else None
        data["target_name"] = bm.name if bm else None
        # The bookmark's own (raw) project: a worktree stays a worktree, as for
        # a session share above. Lets the owner UI badge the project.
        data["project_id"] = bm.project_id if bm else None
        data["allowed_hosts"] = bm.allowed_hosts if bm else {}
        if bm is not None:
            from twicc.core.services.share_mutation import source_updated_at
            src = source_updated_at(bm)
            data["source_updated_at"] = src.isoformat() if src else None
    # Agent provenance (agent-sharing design §9). The created_by channel
    # follows the frontend hidden rule: a hidden creator serializes as
    # {"kind": "agent", "session": null} — never its id or title. The
    # share's own target fields are deliberately NOT subject to this rule
    # (a self-target share of a hidden session still shows session_id /
    # target_title: the transcript it publishes reveals far more).
    creator_id = share.created_by_session_id
    if creator_id is None:
        data["created_by"] = {"kind": "human_or_legacy", "session": None}
    else:
        creator = share.created_by_session
        if creator.hidden:
            data["created_by"] = {"kind": "agent", "session": None}
        else:
            data["created_by"] = {"kind": "agent", "session": {
                "id": creator.id,
                "title": creator.title,
                "project_id": creator.project_id,
            }}
    return data


def serialize_share_public_meta(share):
    """Viewer-facing meta (design §6.2). Never label, never counters, never real
    bookmark/project ids. Session id IS included (needed for media URL rewriting;
    grants nothing — every real route is gated). Title = the `display_title` override,
    else the real session title (per `show_title`) / bookmark name. Cost is never
    exposed to viewers."""
    from twicc.core.enums import ShareKind
    from twicc.core.models import SessionType

    opts = _serialize_share_options(share.options)
    if share.kind == ShareKind.SESSION.value:
        sess = share.session
        frozen = opts.get("frozen_at_line")
        last_line = sess.last_line if sess else 0
        if opts.get("mode") == "snapshot" and frozen is not None:
            last_line = min(last_line, frozen)
        data = {
            "kind": "session",
            "inline_artifacts_supported": bool(sess and sess.type == SessionType.SESSION),
            "ready": session_compute_ready(sess) if sess else False,
            "session_id": share.session_id,
            "provider": sess.provider if sess else None,
            "last_line": last_line,
            "mode": opts.get("mode", "live"),
            "max_display_mode": opts.get("max_display_mode", "normal"),
            "include_subagents": opts.get("include_subagents", True),
            "include_inline_artifacts": opts.get("include_inline_artifacts", True),
            "show_timestamps": opts.get("show_timestamps", True),
            # Drives the viewer's /compact reorder (compact_summary vs the /compact
            # command land in swapped JSONL order).
            "compacted": bool(sess.compacted) if sess else False,
            "created_at": sess.created_at.isoformat() if sess and sess.created_at else None,
            "last_updated_at": sess.last_updated_at.isoformat() if sess and sess.last_updated_at else None,
            # Root lifecycle ends every nested agent, including in an open live share.
            "last_started_at": sess.last_started_at.isoformat() if sess and sess.last_started_at else None,
            "last_stopped_at": sess.last_stopped_at.isoformat() if sess and sess.last_stopped_at else None,
        }
        # Public title: show_title is the master switch — off ⇒ no title at all (the
        # viewer sees the generic label). On ⇒ the owner's display_title override,
        # else the real session title.
        if opts.get("show_title", True):
            display_title = (opts.get("display_title") or "").strip()
            data["title"] = display_title or (sess.title if sess else None)
        return data
    # Artifact: show_title is the master switch (as for sessions) — off ⇒ no title
    # at all (the viewer sees the generic label). On ⇒ the owner's display_title
    # override, else the real bookmark name.
    bookmark = share.artifact_bookmark
    data = {
        "kind": "artifact",
        "snapshot_at": opts.get("snapshot_at"),
    }
    if opts.get("show_title", True):
        display_title = (opts.get("display_title") or "").strip()
        data["title"] = display_title or (bookmark.name if bookmark else None)
    return data


def serialize_peer(peer):
    """Owner-facing peer serializer. NO tokens, EVER (token_ours/token_theirs are
    bearer secrets). ``verification_code`` is included ONLY on pending_received
    rows — the owner UI must display it (design §4.2 step 2); every other state
    serializes "" to shrink exposure. It never reaches the agent surface (the
    CLI's peers output is a separate hand-built dict).

    SECURITY INVARIANT: peer broadcasts ride the shared "updates" channel group,
    which share viewers also join; ShareConsumer.broadcast (share/consumer.py)
    is a strict whitelist that silently drops all peer_* types — that is what
    keeps codes away from share links. Never add a peer type to that whitelist.
    """
    from twicc.core.models import PeerState

    return {
        "id": peer.id,
        "name": peer.name,
        "remote_display_name": peer.remote_display_name,
        "base_url": peer.base_url,
        "state": peer.state,
        "broken_reason": peer.broken_reason,
        "reconnect_direction": peer.reconnect_direction,
        # Crossed handshake marker (design §4.2): a pending_received row that
        # also carries OUR outbound leg (both users added each other). The UI
        # must offer the code entry on it — verification applies symmetrically.
        # Only token EXISTENCE is exposed, never the token.
        "crossed": peer.state == PeerState.PENDING_RECEIVED and peer.token_ours is not None,
        "verification_code": peer.verification_code if (
            peer.state == PeerState.PENDING_RECEIVED or peer.reconnect_direction == "received"
        ) else "",
        "verified_at": peer.verified_at.isoformat() if peer.verified_at else None,
        "code_confirmed_at": peer.code_confirmed_at.isoformat() if peer.code_confirmed_at else None,
        "remote_accepted_at": peer.remote_accepted_at.isoformat() if peer.remote_accepted_at else None,
        "created_at": peer.created_at.isoformat() if peer.created_at else None,
        "accepted_at": peer.accepted_at.isoformat() if peer.accepted_at else None,
        "last_contact_at": peer.last_contact_at.isoformat() if peer.last_contact_at else None,
    }


def peer_message_session_ref(session):
    """A peer message's local session, as the UI needs it: ``{id, title,
    project_id}`` or ``None``.

    The title is read LIVE from the session row, never stored on the message:
    a session gets renamed (by its user or by the title generator), and the
    inbox must show the name the user knows today. It is also the reason the
    UI never has to fall back on an id — the one thing a human cannot place.

    Callers in an async context MUST have loaded the relation
    (``select_related``); the broadcast helpers do it for every push, the REST
    views for every list. Sync callers (CLI) may let it lazy-load.
    """
    if session is None:
        return None
    return {"id": session.id, "title": session.title, "project_id": session.project_id}


def peer_message_own_project(message):
    """The message's OWN ``EffectiveContext``: its local session's project,
    else the hand-attached one, else none. No query: the session FKs are
    select_related by every caller. The thread fallback needs the other
    rows — see ``peer_messages.peer_message_projects_map``."""
    from twicc.core.services.peer_messages import (
        PROJECT_SOURCE_ATTACHED, PROJECT_SOURCE_SESSION, EffectiveContext,
    )

    session = message.origin_session if message.origin_session_id else (
        message.delivered_to_session if message.delivered_to_session_id else None
    )
    if session is not None and session.project_id:
        return EffectiveContext(session.project_id, PROJECT_SOURCE_SESSION)
    if message.project_id:
        return EffectiveContext(message.project_id, PROJECT_SOURCE_ATTACHED)
    return EffectiveContext(None, None)


def peer_message_text(message) -> str:
    """The text of a peer message.

    A summary row carries it as the ``payload_text`` annotation and its ``payload`` is deferred
    (``peer_messages.peer_message_summary_queryset``): ``payload`` is never touched then.
    """
    if hasattr(message, "payload_text"):
        return message.payload_text or ""
    return (message.payload or {}).get("text", "") or ""


def serialize_peer_message(message, *, include_payload=False, include_attachments=True, effective_project=None,
                           include_ui_messages=False):
    """Peer-message serializer. Summary form by default: base64 entries must never
    transit the channel layer, and a summary row has its payload deferred. Only
    the REST detail endpoint passes ``include_payload=True``.

    ``effective_project`` is the ``EffectiveContext`` resolved through the
    thread (``peer_messages.peer_message_projects_map``); callers that have
    the map pass it so a session-less reply reports the project — and the
    session — it inherits. Without it, only the message's own project is
    reported."""
    from twicc.core.models import PeerMessageDirection

    effective = effective_project or peer_message_own_project(message)

    reply_to_message = message.reply_to_message
    reply_to_ref = None
    reply_target = None
    if reply_to_message is not None:
        reply_to_ref = {
            # The local row id, so the UI can open the answered message: the
            # `message_id` is the peer-facing handle, not what the review
            # dialog and the REST detail endpoint are keyed on.
            "id": reply_to_message.pk,
            "message_id": reply_to_message.message_id,
            "title": reply_to_message.title,
            "direction": reply_to_message.direction,
            "status": reply_to_message.status,
            # The parent's authorship (`origin.author`, absent = agent): an
            # outbound parent written directly by the owner has no origin
            # session by construction, which the review dialog must not
            # report as a session that went missing.
            "author": (reply_to_message.origin or {}).get("author") or "agent",
        }
        reply_target = (
            reply_to_message.origin_session_id
            if reply_to_message.direction == PeerMessageDirection.OUT
            else reply_to_message.delivered_to_session_id
        )
    text = peer_message_text(message)
    # Who answered this message, if anyone: the authorship of its most recent
    # reply. Read from the prefetched reverse relation — `.all()` iterated in
    # Python, never `.filter()`/`.latest()`, which would query per row.
    # An absent author is the historical reading: agent.
    latest_reply_author = None
    latest_reply = max(message.replies.all(), key=lambda reply: reply.created_at, default=None)
    if latest_reply is not None:
        latest_reply_author = (latest_reply.origin or {}).get("author") or "agent"
    data = {
        "id": message.pk,
        "message_id": message.message_id,
        "thread_id": message.thread_id,
        "reply_to": message.reply_to,
        "reply_to_ref": reply_to_ref,
        "reply_target": reply_target,
        # "agent" | "human" | null — which side wrote the reply is the row's
        # own direction: replies to an outbound message are the peer's, to an
        # inbound one the owner's.
        "latest_reply_author": latest_reply_author,
        "peer_id": message.peer_id,
        "direction": message.direction,
        # Required on every send since 2026-08-11; "" on older rows — the UI
        # skips the line rather than inventing a subject.
        "title": message.title,
        "status": message.status,
        "error": message.error,
        "text_preview": text[:300],
        "text_bytes": len(text.encode("utf-8")),
        "attachments_meta": message.attachments_meta,
        "origin": message.origin,
        "recipient_note": message.recipient_note,
        # The two LOCAL endpoints, one per direction: where an outbound message
        # left from, where an inbound one landed. The inbox shows either as the
        # same "local session" column. The ids serve scripts; the refs carry
        # the live title + project the UI displays.
        "origin_session_id": message.origin_session_id,
        "delivered_to_session_id": message.delivered_to_session_id,
        "origin_session": peer_message_session_ref(message.origin_session),
        "delivered_to_session": peer_message_session_ref(message.delivered_to_session),
        # The project attached BY HAND (null = none). Distinct from the
        # effective one below, which it feeds only when no session does.
        "project_id": message.project_id,
        # `{id, source}` — source "session" | "attached" | "conversation" — or
        # null: the project the message counts under (the inbox filter, the
        # "In project" line). "conversation" = inherited from its thread (the
        # nearest ancestor of its reply chain that owns one, else the nearest
        # other row of the thread); the row itself names nothing.
        "effective_project": (
            {"id": effective.project_id, "source": effective.source} if effective.project_id else None
        ),
        # `{id, title, project_id}` or null: the session behind a
        # "conversation" project, when that thread row has one — the session
        # a session-less message is about. The row's own session is not
        # repeated here (see the two refs above).
        "effective_session": effective.session,
        "created_at": message.created_at.isoformat() if message.created_at else None,
        "resolved_at": message.resolved_at.isoformat() if message.resolved_at else None,
        "purged": message.purged_at is not None,
    }
    if include_ui_messages:
        data["error_ui_message"] = message.error_ui_message
    if include_payload:
        # Only a full row (``peer_message_full_queryset``) reaches the bytes branch.
        data["payload"] = (message.payload or {}) if include_attachments else {
            "text": text,
            "attachments": [],
        }
    return data
