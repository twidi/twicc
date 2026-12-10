from datetime import date, datetime, timedelta, UTC
from decimal import Decimal
from functools import cached_property
from typing import ClassVar, TypeAlias

from django.core.validators import MinLengthValidator
from django.db import models

import logging

from django.db.models import Q
from django.db.models.functions import Coalesce

from twicc.agent.states import AgentState
from twicc.core.enums import ItemKind, Provider, ShareKind

# Django ``choices`` derived from :class:`AgentState` so the runtime enum and
# the DB column stay in lockstep without redeclaring the values here. Labels
# match what Django's :class:`models.TextChoices` would auto-generate ("STARTING"
# → "Starting", "ASSISTANT_TURN" → "Assistant Turn", ...).
_AGENT_STATE_CHOICES = [
    (state.value, state.name.replace('_', ' ').title())
    for state in AgentState
]

logger = logging.getLogger(__name__)


def mcp_event_data_dir():
    """Bind new subscriptions to this instance's resolved data directory."""
    from twicc.paths import get_data_dir

    return str(get_data_dir().resolve())


def cron_occurrences(cron_expr: str, from_dt: datetime):
    """Iterate cron occurrences from a given datetime.

    CronSim expects local time (cron expressions are in local time), so this function
    converts the input datetime from UTC to local time before passing it to CronSim,
    then converts each result back to UTC.

    Args:
        cron_expr: A 5-field cron expression (e.g., "0 9 * * *")
        from_dt: Start datetime (UTC). Occurrences will be after this time.

    Yields:
        datetime objects in UTC for each cron occurrence.
    """
    from cronsim import CronSim

    local_from = from_dt.astimezone()  # Convert UTC → local
    for occurrence in CronSim(cron_expr, local_from):
        yield occurrence.astimezone(UTC)

DateType: TypeAlias = date


class SessionType(models.TextChoices):
    """Type of session entry."""
    SESSION = "session", "Session"
    SUBAGENT = "subagent", "Subagent"


class HistoryFactKind(models.TextChoices):
    """Historical evidence computed from provider session items."""

    TOOL_CALL = "tool_call", "Tool call"
    PROCESS_START = "process_start", "Process start"
    CODE_CELL = "code_cell", "Code cell"
    AGENT_SPAWN = "agent_spawn", "Agent spawn"
    TURN_START = "turn_start", "Turn start"
    CODE_EXEC_TARGET = "code_exec_target", "Code exec target"
    TURN_CONTEXT = "turn_context", "Turn context"
    PLAN_MARKER = "plan_marker", "Plan marker"
    GOAL_CONTEXT = "goal_context", "Goal context"
    GOAL_UPDATE = "goal_update", "Goal update"
    TOKEN_USAGE = "token_usage", "Token usage"


class PinMode(models.TextChoices):
    """Pin visibility scope for a session."""
    PROJECT = "project", "Project"
    WORKSPACE = "workspace", "Workspace"
    ALL = "all", "All projects"


class Project(models.Model):
    """A project corresponds to a working directory.

    The ``id`` is derived from the directory path via
    :func:`twicc.paths.path_to_project_id` — a convention inherited from
    Claude Code but reused as the cross-provider TwiCC project key.
    Multiple providers can run inside the same project, sharing this ID.
    """

    id = models.CharField(max_length=255, primary_key=True)
    directory = models.CharField(max_length=500, null=True, blank=True)  # Actual filesystem path (from session cwd)
    git_root = models.CharField(max_length=500, null=True, blank=True)  # Resolved git root directory (walking up from directory)
    sessions_count = models.PositiveIntegerField(default=0)
    mtime = models.FloatField(default=0)
    stale = models.BooleanField(default=False)  # True if folder/file no longer exists on disk
    name = models.CharField(max_length=25, null=True, blank=True, unique=True)  # User-defined display name
    color = models.CharField(max_length=50, null=True, blank=True)  # CSS color value (hex, hsl, etc.)
    archived = models.BooleanField(default=False)  # User can archive projects to hide from default list
    total_cost = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)  # Sum of all sessions total_cost in USD
    # Non-null => this project is a git worktree; the link points at its main
    # repository's project. Set explicitly at registration when the caller
    # knows the parent (worktree-creation endpoint), otherwise detected by
    # twicc.projects.ensure_worktree_link right after a project's workspace
    # auto-add, and backfilled for pre-existing rows by the
    # backfill_worktree_links management command.
    worktree_of = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="worktrees",
    )
    # ---- Cross-provider trust ---------------------------------------
    # The DB is the source of truth; the provider configs (~/.claude.json,
    # ~/.codex/config.toml, or their equivalents under the configured provider
    # homes) are a write-mostly projection. The effective trust
    # of a NULL (inherited) project is always computed live, never stored.
    # See docs/archives/plans/2026-06-09-project-trust-design.md.
    #
    # True = trusted (explicit decision), False = untrusted (explicit decision),
    # NULL = no own decision → inherited from an ancestor / worktree main repo,
    # or asked at the session gate.
    trust = models.BooleanField(null=True, blank=True, default=None)
    # Whether an explicit trust decision cascades to NULL descendants. The
    # default is set at decision time (= "project is under git"); the column
    # default is False. Meaningful only when ``trust`` is non-NULL.
    trust_propagation = models.BooleanField(default=False)
    # Bookkeeping: True once TwiCC has handled this project's trust at least once
    # at the gate (resolved / imported / decided / materialized). Once True, the
    # provider config is never re-read for this project — the DB is authoritative.
    # This is what prevents a materialized provider entry from being re-adopted
    # as a fresh decision after an inheritance change.
    trust_imported = models.BooleanField(default=False)
    # ---- Per-project agent settings defaults ------------------------
    # Optional defaults that seed a NEW session's agent settings, inherited UP
    # the project hierarchy (worktree_of main repo first, else nearest path
    # ancestor, recursively). These are a CREATION-TIME concern only: the
    # chain is resolved when a session is being created and materialized into
    # concrete values frozen onto the session at launch. A launched session is
    # a snapshot — changing a project (or global) default never affects it.
    # The chain resolution lives in frontend/src/utils/projectAgentDefaults.js
    # (draft pre-fill) and its backend mirror twicc/project_agent_defaults.py
    # (CLI create-session); it is NEVER wired into the per-turn resolution
    # sites. (resolve_agent_settings still falls a NULL column back to the
    # global synced default, but that only fires for legacy sessions created
    # before the snapshot model.) There is no propagation flag (unlike trust).
    #
    # Which provider a NEW session in this project defaults to. NULL =
    # inherit from the chain, ultimately the global defaultProvider. Only
    # consumed where a provider is picked (the frontend new-session flow and
    # CLI create-session without --provider); an explicit provider always wins.
    default_provider = models.CharField(max_length=50, null=True, blank=True, default=None)
    # Per-provider partial agent-settings bundles:
    #   { "<provider>": { "<AgentSettings field>": value | null, ... }, ... }
    # A field that is NULL/absent inherits from the parent chain. Storing one
    # bundle PER provider (not just default_provider's) lets a session created
    # with a non-default provider still pick up that provider's project bundle.
    default_agent_settings = models.JSONField(null=True, blank=True, default=None)
    # Per-project default dockable layout for new sessions: the id of a named
    # layout (from layouts.json) or the synthetic "single-pane". NULL = inherit
    # (walk the worktree/path chain, then the global settings.json default).
    # Resolved at session creation only — a later change never touches an
    # existing session. See docs/archives/plans/2026-06-19-layout-persistence-impl-plan.md.
    default_layout_id = models.CharField(max_length=64, null=True, blank=True, default=None)
    # Per-project saved URLs for the session Browser pane (an unsandboxed
    # iframe showing e.g. the project's dev server): a list of
    # {url, label?, default?} entries — URLs unique, at most one flagged
    # default (the Home target; consumers fall back to the first entry).
    # [] = inherit: the pane walks the worktree/path chain, then falls back to
    # the first containing workspace's browserUrls (workspaces.json). Resolved
    # LIVE on the frontend every time the pane opens — unlike the
    # agent-settings bundle it is never materialized onto sessions. http(s)
    # only, shape enforced by workspaces.normalize_browser_url_entries.
    browser_urls = models.JSONField(default=list, blank=True)
    # ---- Worktree creation ------------------------------------------
    # Absolute base directory under which new git worktrees of this project
    # are created from the UI. Free-form and intentionally unconstrained: a
    # user may keep worktrees anywhere, not necessarily under git_root.
    # NULL/empty = no project-level choice, so the worktree-create dialog
    # falls back to the global ``worktreeDirectoryTemplate`` synced setting,
    # expanded against this project. Editable from the web dialog
    # and the CLI (`update-project --worktree-directory`); worktree creation
    # itself remains web-UI only.
    worktree_directory = models.CharField(max_length=500, null=True, blank=True)
    # ---- Project icon (optional; falls back to the color dot) -------
    # A project may show an icon image instead of the generated color dot.
    # The icon belongs to a git REPOSITORY (keyed by git root on disk, see
    # twicc.project_icons), shared by every project under that root; a single
    # project may override. This column is the per-project state, a closed set:
    #   "inherit" (default) -> follow the repo icon of the anchor git root
    #   "none"              -> user refuses an icon here (color dot)
    #   "<token>"           -> per-project override; the stored filename under
    #                          the project's proj-<hash> bucket
    # ``null`` is deliberately unused: a non-null "inherit" default means an
    # unset row inherits naturally (existing rows after migration, new
    # subprojects). Auto-discovery NEVER writes this column — only explicit
    # user action does. See docs/archives/plans/2026-07-17-project-icons-design.md.
    icon = models.CharField(max_length=100, default="inherit")
    # The git root whose repo icon this project inherits, WHEN it differs from
    # this project's own ``git_root``. NULL -> use ``git_root``. Set at
    # discovery for: a worktree (-> its main repository's git root, so it shares
    # the main repo's icon like it shares its color) and an "umbrella" project
    # whose own dir is above the git root (git lives one/two levels down, found
    # by a bounded downward scan). ``git_root`` itself is never touched.
    icon_anchor = models.CharField(max_length=500, null=True, blank=True)

    class Meta:
        ordering = ["-mtime"]


    def __str__(self):
        return self.id


class PeriodicActivity(models.Model):
    """Pre-computed periodic activity metrics, per project / provider, and global.

    Each row stores the data for a given date (Monday for week, for example),
    scoped to one backend ``provider``. ``project=NULL`` means global (all
    projects combined). The unique key ``(project, date, provider)`` lets
    several providers share the same project/date without colliding.
    """

    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="%(class)s_set",
        null=True,
        blank=True,  # NULL = global (all projects)
    )
    provider = models.CharField(max_length=50)  # Backend provider (see Provider enum)
    date = models.DateField()
    user_message_count = models.PositiveIntegerField(default=0)
    session_count = models.PositiveIntegerField(default=0)
    cost = models.DecimalField(max_digits=12, decimal_places=6, default=0)

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(
                fields=["project", "date", "provider"],
                name="uniq_pdp_%(class)s",
            ),
        ]

    @classmethod
    def date_range(cls, activity_date: DateType) -> tuple[datetime, datetime]:
        """Return the (start, end) datetime range for the given activity date.

        Must be overridden by subclasses to define the period length.
        """
        raise NotImplementedError

    @classmethod
    def recalculate(
        cls, project_id: str | None, activity_date: DateType, provider: Provider,
    ) -> None:
        """Recalculate activity counters for ``(project, date, provider)`` from the DB.

        Queries SessionItem and Session (filtered by ``provider``) to
        compute accurate values, then sets them via update_or_create
        (idempotent).

        Args:
            project_id: The project ID, or None for global (all projects).
            activity_date: The date (day for DailyActivity, Monday for WeeklyActivity).
            provider: Backend provider enum value. Bounds the aggregation
                to the rows produced by that provider, so each
                ``(project, date, provider)`` triple lives in its own row.
        """
        from django.db.models import Q, Sum

        from twicc.core.enums import ItemKind

        date_start, date_end = cls.date_range(activity_date)

        # Project filter for items (via session FK) and sessions
        item_project_filter = Q(session__project_id=project_id) if project_id is not None else Q()
        session_project_filter = Q(project_id=project_id) if project_id is not None else Q()

        # user_message_count: only from type=SESSION sessions, hidden excluded
        user_message_count = SessionItem.objects.filter(
            item_project_filter,
            session__provider=provider.value,
            kind=ItemKind.USER_MESSAGE,
            timestamp__gte=date_start,
            timestamp__lt=date_end,
            session__type=SessionType.SESSION,
            session__hidden=False,
        ).count()

        # cost: from ALL session types
        cost = SessionItem.objects.filter(
            item_project_filter,
            session__provider=provider.value,
            cost__isnull=False,
            timestamp__gte=date_start,
            timestamp__lt=date_end,
        ).aggregate(total=Sum("cost"))["total"] or Decimal(0)

        # session_count: only type=SESSION sessions with at least one user message, hidden excluded
        session_count = Session.objects.filter(
            session_project_filter,
            provider=provider.value,
            type=SessionType.SESSION,
            created_at__gte=date_start,
            created_at__lt=date_end,
            user_message_count__gt=0,
            hidden=False,
        ).count()

        # If all values are zero, delete the row to keep the table clean
        if user_message_count == 0 and cost == 0 and session_count == 0:
            cls.objects.filter(
                project_id=project_id, date=activity_date, provider=provider.value,
            ).delete()
            return

        cls.objects.update_or_create(
            project_id=project_id,
            date=activity_date,
            provider=provider.value,
            defaults={
                "user_message_count": user_message_count,
                "session_count": session_count,
                "cost": cost,
            },
        )

    @staticmethod
    def recalculate_for_days(
        project_id: str, days: set, provider: Provider, do_global: bool = True,
    ) -> None:
        """Recalculate daily and weekly activity for ``provider`` over ``days``.

        Deduces which weeks (Mondays) are affected from the days, then
        recalculates both project-specific and global rows for the given
        provider by querying SessionItem and Session from the database.

        Args:
            project_id: The project ID.
            days: Set of date objects representing affected days.
            provider: Backend provider enum value.
            do_global: Whether to recalculate global rows.
        """
        if not days:
            return
        mondays = {day - timedelta(days=day.weekday()) for day in days}
        for day in days:
            DailyActivity.recalculate(project_id, day, provider)
            if do_global:
                DailyActivity.recalculate(None, day, provider)
        for monday in mondays:
            WeeklyActivity.recalculate(project_id, monday, provider)
            if do_global:
                WeeklyActivity.recalculate(None, monday, provider)

    def __str__(self):
        label = self.project_id or "global"
        return f"{label}[{self.provider}] / {self.date} = {self.user_message_count}"


class WeeklyActivity(PeriodicActivity):
    """Pre-computed weekly activity metrics (messages, sessions, costs), per project and global."""

    @classmethod
    def recalculate_from_daily(cls, project_id: str | None, monday: DateType, provider: Provider) -> None:
        """Sum seven UTC day rows inside the caller's serialized transaction."""
        from django.db import connection
        from django.db.models import Sum

        if not connection.in_atomic_block:
            raise RuntimeError('Weekly publication requires the caller writer transaction')
        if monday.weekday() != 0:
            raise ValueError('Weekly activity date must be Monday')
        values = DailyActivity.objects.filter(
            project_id=project_id, provider=provider.value,
            date__gte=monday, date__lt=monday + timedelta(days=7),
        ).aggregate(cost=Sum('cost'), user_message_count=Sum('user_message_count'), session_count=Sum('session_count'))
        values = {key: value or (Decimal(0) if key == 'cost' else 0) for key, value in values.items()}
        if not any(values.values()):
            cls.objects.filter(project_id=project_id, provider=provider.value, date=monday).delete()
            return
        cls.objects.update_or_create(project_id=project_id, provider=provider.value, date=monday, defaults=values)

    @classmethod
    def date_range(cls, activity_date: DateType) -> tuple[datetime, datetime]:
        """Weekly range: Monday 00:00 UTC to next Monday 00:00 UTC."""
        date_start = datetime.combine(activity_date, datetime.min.time(), tzinfo=UTC)
        return date_start, date_start + timedelta(days=7)


class DailyActivity(PeriodicActivity):
    """Pre-computed daily activity metrics (messages, sessions, costs), per project and global."""

    @classmethod
    def date_range(cls, activity_date: DateType) -> tuple[datetime, datetime]:
        """Daily range: day 00:00 UTC to next day 00:00 UTC."""
        date_start = datetime.combine(activity_date, datetime.min.time(), tzinfo=UTC)
        return date_start, date_start + timedelta(days=1)




class Session(models.Model):
    """A session corresponds to a *.jsonl file, or a subagent file in {session_id}/subagents/"""

    id = models.CharField(max_length=255, primary_key=True)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="sessions",
    )
    provider = models.CharField(max_length=50, db_index=True)  # Backend provider (see Provider enum)
    # Provider-relative path to the JSONL file (relative to the provider's data root,
    # e.g. ~/.claude/projects/ for claude_code, ~/.codex/sessions/ for codex — or the
    # same subfolder of a configured provider home, see twicc.provider_homes). The file
    # path is stored explicitly because it cannot always be derived from the session id
    # alone (e.g. codex files are organised by date, not by project). Unique because
    # one JSONL file maps to exactly one session — the unique constraint also covers
    # the path-based lookups done by initial sync and the file watcher.
    file_path = models.CharField(max_length=500, unique=True)
    content_storage_version = models.IntegerField(null=True)
    content_state_epoch = models.IntegerField(null=True)
    plaintext_verified_epoch = models.IntegerField(null=True)
    storage_incarnation = models.CharField(max_length=36, null=True)
    history_epoch = models.PositiveIntegerField(default=0)
    last_offset = models.PositiveBigIntegerField(default=0)
    last_line = models.PositiveIntegerField(default=0)
    mtime = models.FloatField(default=0)
    # Size of a fully imported compressed rollout; NULL requires validation.
    compressed_size = models.PositiveBigIntegerField(null=True)
    stale = models.BooleanField(default=False)  # True if folder/file no longer exists on disk
    compute_version = models.PositiveIntegerField(null=True, blank=True)  # NULL = never computed
    search_version = models.PositiveIntegerField(null=True, blank=True)
    # Why TwiCC cannot show this session's history, or NULL when it can. Set
    # by the Codex rollout-migration coordinator when the source rollout is
    # gone from disk or Codex itself refuses to read/convert it (its own
    # ``migrate-rollouts`` failure reason, e.g. ``invalid_session_metadata``).
    # The compute_version stays stale (one retry per backend start); the
    # frontend shows the reason instead of the "metadata pending" hint.
    # Cleared whenever the history is successfully rebuilt.
    unavailable_reason = models.CharField(max_length=100, null=True, blank=True)
    title = models.CharField(max_length=250, null=True, blank=True)  # Session title (from first user message or custom-title)
    # Legacy/unknown and user titles stay frozen; automatic titles can be revised.
    title_origin = models.CharField(max_length=8, default="", blank=True)
    # Relevant messages at the last successful check. Only set or not matters: a first title is done.
    # The cadence counts the relevant messages after ``title_checked_at`` (``twicc.title_cadence``).
    title_check_count = models.PositiveIntegerField(null=True, blank=True)
    title_checked_at = models.DateTimeField(null=True, blank=True)  # Last attempt, successful or not
    user_message_count = models.PositiveIntegerField(default=0)  # Number of user messages (message turns)

    # Cost and context usage fields (computed from items)
    context_usage = models.PositiveIntegerField(null=True, blank=True)  # Current context usage (last known value in tokens)
    self_cost = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)  # Own items cost in USD
    subagents_cost = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)  # Sum of subagents total_cost
    total_cost = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)  # self_cost + subagents_cost

    # Subagent-related fields
    type = models.CharField(
        max_length=20,
        choices=SessionType.choices,
        default=SessionType.SESSION,
        db_index=True,
    )
    parent_session = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='subagents',
    )

    # Runtime environment fields (last known values from JSONL)
    stated_cwd = models.CharField(max_length=500, null=True, blank=True)
    cwd = models.CharField(max_length=500, null=True, blank=True)  # Current working directory
    # Absolute session folder (``<data_dir>/projectless/<name>``) of a session of
    # the projectless project, NULL for any other session. Derived from the
    # provider files (``twicc.projectless``). No index: always read with its row.
    projectless_folder = models.CharField(max_length=500, null=True, blank=True)
    cwd_git_branch = models.CharField(max_length=255, null=True, blank=True)  # Git branch from cwd (unreliable for worktrees)
    model = models.CharField(max_length=100, null=True, blank=True)  # Last model identifier seen on the session (provider-specific format, e.g. "claude-opus-4-5-20251101" for Claude Code)
    slug = models.CharField(max_length=255, null=True, blank=True)  # Last session slug (e.g., "gleaming-marinating-twilight")

    # Session creation timestamp (from first JSONL item with a timestamp)
    created_at = models.DateTimeField(null=True, blank=True)

    # Resolved git directory and branch (from filesystem analysis of tool_use paths)
    git_directory = models.CharField(max_length=500, null=True, blank=True)  # Resolved git root directory
    git_branch = models.CharField(max_length=255, null=True, blank=True)  # Resolved branch name (or commit hash for detached HEAD)

    # Lifecycle timestamps (datetime, unlike mtime which is a raw float for the JSONL file)
    last_started_at = models.DateTimeField(null=True, blank=True)  # Last time the session was started or resumed
    items_cost_computed_through_at = models.DateTimeField(null=True, blank=True)
    last_updated_at = models.DateTimeField(null=True, blank=True)  # Last time meaningful content was added
    last_stopped_at = models.DateTimeField(null=True, blank=True)  # Last time the session process stopped (our processes only)

    # Content tracking (for "unread" detection)
    last_new_content_at = models.DateTimeField(null=True, blank=True)  # Last time an assistant message was synced
    last_viewed_at = models.DateTimeField(null=True, blank=True)  # Last time the user viewed this session

    # User-controlled fields
    archived = models.BooleanField(default=False)  # User can archive sessions to hide them from default list
    # User can pin sessions: NULL = not pinned, string = pin mode (scope/workspace/always).
    # Any truthy value means the session is pinned; mode controls cross-filter visibility.
    pinned = models.CharField(max_length=16, choices=PinMode.choices, null=True, blank=True, default=None)
    # Hidden sessions are top-level (type=SESSION) sessions invisible to
    # the user — they exist, consume API costs (counted in aggregates),
    # but are absent from every list, search result, count, and broadcast.
    # Set by the CLI `twicc create-session --hidden`; mutable through
    # `twicc update-session <ID> hide / unhide`. Implies a non-interactive
    # permission_mode (bypassPermissions/dontAsk for Claude Code; yolo/strict
    # for Codex) and question_widget=False — both enforced at create / flip
    # time by `validate_hidden_constraints`. Subagent sessions
    # (`type=SUBAGENT`) ignore this flag entirely: they are already invisible
    # everywhere via the `type=SESSION` filter.
    # Indexed only where True (idx_session_hidden below): most sessions are
    # visible, so a full index would be picked for `hidden=False` filters and
    # beat the selective project indexes.
    hidden = models.BooleanField(default=False)
    # Suppress this session's finished-working notification family AND its
    # unread state (the row's eye, the project/workspace badges, the favicon,
    # the sidebar's cross-filter promotion). Questions, approvals, failures,
    # usage alerts, and process-state broadcasts remain active. Nothing is
    # erased: last_new_content_at / last_viewed_at keep being written, so
    # unmuting restores the accumulated unread state. The unread half is a
    # pure display gate — applied by `frontend/src/utils/sessions.js` and by
    # the sticky `unread_only` filter in `views._get_sessions_page`, never by
    # a write path. This is TwiCC UI behavior, not an AgentSettings field.
    mute_on_user_turn = models.BooleanField(default=False)
    # Detach the session from its spawner for the sidebar and archive cascade.
    tree_detached = models.BooleanField(default=False)
    # A manual sidebar parent takes precedence over the normal spawn placement.
    sidebar_parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="sidebar_children",
    )
    # Show the session at the root if deleting its manual parent makes the
    # normal spawn placement unsafe.
    sidebar_tree_root = models.BooleanField(default=False)
    tree_placement_revision = models.PositiveBigIntegerField(default=0)
    # Auto-resume series after a provider error (rate limit, quota, 5xx), null
    # when none: ``{"phase", "due_at", "attempt", "first_failure_at",
    # "category", "reason", "anchor_event_id"}``. Written in the ``turn.ended``
    # transaction and by ``twicc.agent.auto_resume``. Design:
    # docs/plans/2026-12-02-provider-error-auto-resume-design.md. Not an
    # AgentSettings field.
    auto_resume = models.JSONField(null=True, blank=True, default=None)
    # Trace of the session that invoked the CLI to create this one
    # (filiation). Set automatically by `twicc create-session` via PID
    # ancestry (cf. `twicc whoami`); not exposed as a CLI flag. Independent
    # of `hidden`: a visible session can also have spawned_by set. Immutable
    # after creation (no UI / CLI mutates it). `on_delete=SET_NULL` so child
    # sessions survive deletion of the parent (no cascade).
    spawned_by = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        default=None,
        on_delete=models.SET_NULL,
        related_name="spawned_sessions",
        db_index=True,
    )
    # Root session for this spawned-session tree. Set on sessions created via
    # ``twicc create-session`` from another session; ordinary UI/manual sessions
    # keep it null until they spawn their first child, then point to themselves.
    # Denormalized to fetch an orchestration tree in one query while
    # ``spawned_by`` remains the direct parent edge.
    spawn_root = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        default=None,
        on_delete=models.SET_NULL,
        related_name="spawn_tree_sessions",
        db_index=True,
    )
    # Free-form agent-facing data attached at session creation time. The core
    # does not interpret it and the UI does not expose editing controls for it.
    annotations = models.JSONField(default=dict, blank=True)
    # Per-session dockable-layout intention (user UI state): tab->dock assignment,
    # minimized docks, resize fractions, tab order, active-tab-per-region memory, etc. ``{}``
    # means single pane (no docks). Seeded at creation from the resolved
    # global/project default layout, then freely mutated and persisted by the
    # frontend (debounced ``PATCH /api/projects/<id>/sessions/<id>/``). Excludes the
    # transient ``maximized`` view state, which is never persisted.
    layout = models.JSONField(default=dict, blank=True)
    # Last URL the session's Browser pane was pointed at (user UI state, like
    # ``layout``): read once when the tab is first activated after a page
    # reload — it wins over the resolved project/workspace default. NULL =
    # never navigated. Persisted from the frontend via a debounced
    # ``PATCH /api/projects/<id>/sessions/<id>/``; http(s) only, enforced at
    # the endpoint.
    browser_url = models.CharField(max_length=2000, null=True, blank=True, default=None)
    # Latest complete task/todo/plan snapshot for the session, in the
    # cross-provider common shape, refreshed by the compute pipeline on every
    # task-bearing JSONL line (Claude Code ``TodoWrite`` / ``Task*``, Codex
    # ``update_plan``). ``{}`` means no task state was ever seen. Every
    # task-bearing line carries the FULL list — a full replacement for
    # ``TodoWrite`` / ``update_plan``, or a full ``twiccTasksData`` snapshot
    # for Claude's incremental ``Task*`` tools — so the latest such line is
    # the complete current state. Shape: ``{provider, source, line,
    # updated_at, explanation, items: [{status, content?, activeForm?}]}``.
    # Written by both compute paths (watcher live sync + background recompute)
    # and synced to the frontend in ``serialize_session`` like ``layout``.
    # Codex SDK turn/plan/updated snapshots have line=None and turn_id.
    # Both compute paths preserve these unless JSONL supplies newer state.
    tasks = models.JSONField(default=dict, blank=True)
    # Canonical finalized assistant publications; native subagents always keep {}.
    # Full compute rebuilds all occurrences; live compute merges source identities.
    # Optional source_messages maps finalized Claude UUIDs to first publication
    # lines. It deduplicates history replay and stays outside wire descriptors.
    inline_artifacts = models.JSONField(default=dict, blank=True)
    # Plan-like documents this session touched (plans, specs, handoffs, design
    # notes...), append-ordered — the frontend sorts by ``updated_at``. Each
    # entry: ``{path, exists, created_at, updated_at, source}`` where ``path``
    # is POSIX-relative to the session's project directory when the file lives
    # under it (portable across worktree removal — resolution falls back to
    # the ``worktree_of`` parent project), absolute otherwise (e.g. the native
    # Claude plan under ~/.claude/plans/ or the configured home). ``exists`` is the last probed
    # existence (refreshed by both compute paths and the plans watcher);
    # ``created_at``/``updated_at`` are ISO timestamps of the first/last JSONL
    # line that touched the file. ``source`` is ``"claude_plan"`` for the
    # native plan-mode file, ``"detected"`` for pattern-matched writes
    # (``providers/plan_docs.py``), or ``"subagent"`` for docs written by a
    # subagent (folded into the top-level session's list by the subagent's
    # own compute passes; subagent rows keep the default ``[]``). Fed by both
    # compute paths like ``tasks`` (authoritative on full recompute — with
    # ``claude_plan``/``subagent`` entries preserved via ``FOLDED_SOURCES`` —
    # merged on live sync) and latched live by the Claude plans watcher for
    # the native plan. ``[]`` = none.
    plan_paths = models.JSONField(default=list, blank=True)
    # Goal lifecycle history for the session, in a cross-provider shape, folded
    # from the JSONL by the compute pipeline (Claude Code ``goal_status``
    # attachments / ``/goal clear``; Codex ``thread_goal_updated`` / injected
    # ``/goal clear``). ``[]`` means no goal was ever set. One entry per goal,
    # newest last; a goal stays open until completed or cleared, and an
    # objective restated while it is open is appended to that entry's
    # ``objectives`` array (a new entry opens only once the previous goal
    # closed). Shape: ``[{objectives: [str], state: active|completed, cleared:
    # bool, raw_state, created_at, updated_at, dismissed?: bool}]``. Written by
    # both compute paths (watcher live sync + background recompute) and synced
    # to the frontend in ``serialize_session`` like ``tasks`` / ``layout``.
    # Rendered by the footer goal bar (``GoalBlock.vue``); ``dismissed`` is the
    # one UI-owned key — set by the PATCH endpoint when the user dismisses a
    # closed goal's bar, re-ported by both compute paths when they rewrite the
    # list (``preserve_dismissed_flags``). Reduction logic in
    # ``providers/goals.py``.
    goals = models.JSONField(default=list, blank=True)
    # TwiCC system-prompt addendum frozen at session creation time. Composed by
    # ``core.services.session_creation`` and stashed via
    # ``pending_session_attributes``; the watcher copies it here when it
    # creates the row from the first JSONL line. NEVER mutated after creation:
    # the Anthropic / OpenAI prompt cache requires byte-for-byte stability of
    # the system prompt across every turn of the session, including across
    # resumes that follow a TwiCC restart. ``twicc-whoami`` is the canonical
    # source for the *live* values that this snapshot froze. NULL for sessions
    # created before this column existed; the agent code passes the SDK no
    # addendum in that case (preserving their cache prefix).
    system_prompt_addendum = models.TextField(null=True, blank=True, default=None)

    # Per-session permission mode. Values are provider-specific (e.g. "default",
    # "acceptEdits", "plan", "bypassPermissions" for Claude Code). NULL = use global default.
    permission_mode = models.CharField(max_length=30, null=True, default=None)
    # Per-session selected model identifier. Values are provider-specific
    # (e.g. "opus" / "sonnet" / "haiku" for Claude Code). NULL = use global default.
    selected_model = models.CharField(max_length=30, null=True, default=None)
    # Effort level for thinking depth (e.g., "low", "medium", "high", "max")
    effort = models.CharField(max_length=10, null=True, default=None)
    # Whether extended thinking is enabled (True=adaptive, False=disabled)
    thinking_enabled = models.BooleanField(null=True, default=None)
    # Whether the built-in Chrome MCP (Claude in Chrome) is activated for this session.
    # NULL = use global default, explicit value = forced for this session.
    #
    # Deliberately Claude Code-specific by name and meaning, but kept on the
    # generic ``Session`` row alongside the other ``AgentSettings`` fields.
    # The ``AgentSettings`` NamedTuple is the closed bundle every provider
    # receives via :meth:`BaseProviderHelpers.resolve_agent_settings`; each
    # provider ignores the fields it doesn't use. Splitting this column off
    # into a per-provider side table — or generalising the name —
    # would ripple through serializers, the WS payload, the synced settings
    # mapping, and the front store, which is not worth the churn for a
    # single flag. New provider-specific session-level flags should follow
    # the same pattern: add a column here, classify it in the owning
    # provider's ``AGENT_SETTINGS_CATEGORIES`` / ``AGENT_SETTINGS_FIELDS_MAPPING``,
    # and let the others ignore it.
    claude_in_chrome = models.BooleanField(null=True, default=None)
    # Whether the provider's fast mode is enabled for this session. NULL = use
    # global default, explicit value = forced for this session. Only valid on
    # supported Opus models; the helpers clamp it to ``False`` for any other
    # model. Claude Code-specific like ``claude_in_chrome``; see the comment
    # above for the closed-bundle rationale.
    fast_mode = models.BooleanField(null=True, default=None)
    # Maximum context window size in tokens (200_000 = default 200K, 1_000_000 = extended 1M)
    # NULL = use global default, explicit value = forced for this session
    context_max = models.PositiveIntegerField(null=True, default=None)
    # Whether interactive question widgets are enabled for this session. When
    # True (or NULL = use default), the agent may use those UI tools to prompt
    # the user; when False, the provider drops its widget tool at process start,
    # forcing the agent to ask questions as plain text instead. Useful for CLI
    # workflows where the user wants to read and answer questions textually
    # without going through the TwiCC UI.
    #
    # Intentionally generic by name (not tied to a specific provider tool).
    # Each provider maps it to its own widget: Claude Code adds
    # ``AskUserQuestion`` to ``disallowed_tools``; Codex turns off the
    # ``request_user_input`` tool and its Default-mode feature flag in the
    # per-thread config. Hidden from the frontend via the global
    # ``AGENT_SETTINGS_HIDDEN_FROM_FRONTEND`` set; settable only via the CLI
    # flag ``--no-question-widget``. See the ``claude_in_chrome`` comment above
    # for the closed-bundle rationale.
    question_widget = models.BooleanField(null=True, default=None)

    # Whether the session's context has been compacted at least once
    compacted = models.BooleanField(default=False)

    # Whether this Claude Code session has at least one workflow run: a file
    # named ``wf_*.json`` at the root of its ``<session_id>/workflows/`` folder
    # (the folder sitting next to the session's JSONL). Monotonic / one-way —
    # once True it never flips back to False (a workflow's artifacts may later
    # be cleaned up, but the session stays "a workflow session"). Filled by the
    # background compute (a filesystem probe in ``extra_session_fields``) and
    # latched live by the watcher when such a file appears. Claude-Code-specific
    # by meaning; other providers leave it at the default False.
    has_workflows = models.BooleanField(default=False)

    class Meta:
        ordering = ["-mtime"]
        indexes = [
            models.Index(
                fields=["provider", "-mtime", "compute_version"], name="idx_session_compute_root",
                condition=models.Q(type="session", parent_session__isnull=True),
            ),
            models.Index(fields=["parent_session"], name="idx_session_parent_cost",
                         condition=models.Q(self_cost__isnull=False)),
            # Covers all "list sessions by project+type" queries (listing + count + sync), and the
            # statistics project cost (sum of the roots' ``total_cost``) without a table lookup.
            models.Index(fields=["project", "type", "-mtime", "total_cost"], name="idx_session_project_type_cost"),
            # Covers API session listing and project sessions_count (most frequent queries)
            models.Index(
                fields=["project", "-mtime"],
                name="idx_session_visible",
                condition=models.Q(
                    user_message_count__gt=0,
                    type="session",
                    created_at__isnull=False,
                    hidden=False,
                ),
            ),
            # Lists the few hidden sessions (WebSocket connect, `--only-hidden`).
            models.Index(fields=["hidden"], name="idx_session_hidden", condition=models.Q(hidden=True)),
            # The sessions a daily activity row counts: created that day (statistics ``prepare_daily``).
            models.Index(
                fields=["provider", "created_at"], name="idx_session_daily_created",
                condition=models.Q(type="session", hidden=False, user_message_count__gt=0),
            ),
            # Lists the few muted sessions (the visibility subquery of every timeline feed query).
            models.Index(
                fields=["mute_on_user_turn"], name="idx_session_muted", condition=models.Q(mute_on_user_turn=True),
            ),
            # Lists the few sessions whose history is unavailable (every search excludes them).
            models.Index(
                fields=["unavailable_reason"], name="idx_session_unavailable",
                condition=models.Q(unavailable_reason__isnull=False),
            ),
        ]

    @property
    def is_cold_for_content(self) -> bool:
        """Inspect this session's loaded lifecycle and activity without database queries."""
        from django.utils import timezone

        from twicc.core.content_storage.lifecycle import active_session_ids
        from twicc.core.content_storage.session_policy import content_decision_from_fields

        return content_decision_from_fields(
            self.__dict__.get('id'), self.__dict__, timezone.now(), active_session_ids.get(),
        ).is_cold

    @property
    def is_cold_for_scratch(self) -> bool:
        """Apply scratch expiry to cached native ancestry without database queries."""
        from django.utils import timezone

        from twicc.core.content_storage.policy import cold_from_loaded_session

        return cold_from_loaded_session(self, timezone.now(), for_scratch=True)

    @property
    def cutoff(self) -> datetime | None:
        """The most recent lifecycle boundary: max of last_started_at and last_stopped_at."""
        if self.last_stopped_at is None:
            return self.last_started_at
        if self.last_started_at is None:
            return self.last_stopped_at
        return max(self.last_started_at, self.last_stopped_at)


    def __str__(self):
        return self.id


class SessionMoveIntent(models.Model):
    """One dispatched session move, until its provider result and observed transition meet."""

    session = models.OneToOneField(Session, primary_key=True, on_delete=models.CASCADE)
    source_id = models.CharField(max_length=255)
    destination_id = models.CharField(max_length=255)
    origin = models.JSONField(default=dict)
    awaiting_reply = models.BooleanField(default=True)
    observed_at = models.DateTimeField(null=True)


class ProjectlessFolder(models.Model):
    """The trust decision of one projectless session folder.

    One row per session folder (``<data_dir>/projectless/<name>``). Every
    session of the folder uses ``trusted``. The ``projected_*`` flags record
    the provider trust entries TwiCC wrote for the folder. Design:
    docs/plans/2026-12-05-projectless-sessions-design.md.
    """

    path = models.CharField(max_length=500, primary_key=True)  # absolute session folder path
    trusted = models.BooleanField()
    projected_claude = models.BooleanField(default=False)  # Claude Code entry written by TwiCC
    projected_codex = models.BooleanField(default=False)  # Codex entry written by TwiCC
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.path


class ArtifactBookmark(models.Model):
    """A user-saved pointer to one rendered artifact file, with a display name
    and a visibility scope. Scope reuses PinMode and mirrors session pinning:
    'project' stays local, 'workspace' surfaces in workspace views, 'all' in the
    global view. "Not bookmarked" = no row."""

    session = models.ForeignKey(
        Session, on_delete=models.CASCADE, related_name="artifact_bookmarks",
    )
    # Denormalised from session.project so scope filtering needs no join.
    # Intentionally the RAW project: for a worktree session this is the worktree
    # project, NOT the main repo. The worktree -> main-repo mapping happens at
    # scope-resolution time on the frontend (see the design doc, §5).
    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="artifact_bookmarks",
    )
    # Path relative to the session's artifacts dir, e.g. "demo/index.html".
    relative_path = models.TextField()
    name = models.CharField(max_length=255)
    scope = models.CharField(max_length=16, choices=PinMode.choices)
    # Network-broker allowlist (design 2026-06-18, §10): a dict keyed by the
    # normalized "scheme://host:port", value {"kind": "public"|"loopback"|"lan"}.
    # Empty = nothing approved. Mutated only via the browser host (human
    # consent) — never agent/CLI-facing, so there is no drop-request kind for it.
    allowed_hosts = models.JSONField(default=dict, blank=True)
    # Explicit owner "deny" decisions, symmetric to allowed_hosts: {host_key: {kind}}.
    # A denied host is auto-refused (no prompt) in the owner preview and stays
    # refused for viewers; its ArtifactNetworkDenial rows are kept (provenance).
    # Mutually exclusive with allowed_hosts (the services enforce it). Human-only,
    # same as allowed_hosts. Design: 2026-07-10-artifact-network-access-design.md.
    denied_hosts = models.JSONField(default=dict, blank=True)
    # Link-opening consent (design 2026-12-10-artifact-link-opening-design.md):
    # hosts this artifact may open in a new browser tab, {host_key: {}}. A
    # separate pair from the network lists above: allowing a link host never
    # allows fetch() to it, and the reverse. No DNS kind (the browser opens the
    # link, not the server). Mutually exclusive, human-only, like the fetch pair.
    link_allowed_hosts = models.JSONField(default=dict, blank=True)
    link_denied_hosts = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "relative_path"],
                name="uniq_artifact_bookmark_session_path",
            ),
        ]
        indexes = [
            models.Index(fields=["project"], name="idx_artifactbookmark_project"),
        ]


class AsyncQuestionState(models.Model):
    """Schema-2 question state of one Codex question session (design 2026-11-24 §5.2)."""

    session = models.OneToOneField(Session, on_delete=models.CASCADE, related_name="async_question_state")
    state = models.JSONField(default=dict)


class ContentDictionary(models.Model):
    """Immutable public dictionary identity and exact release bytes."""

    id = models.BigAutoField(primary_key=True)
    provider = models.CharField(max_length=50)
    version = models.PositiveIntegerField()
    format = models.CharField(max_length=16)
    sha256 = models.BinaryField(max_length=32, unique=True, validators=[MinLengthValidator(32)])
    payload = models.BinaryField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["provider", "version"], name="content_dictionary_provider_version")]


class ContentCompressionSweep(models.Model):
    """The last completed periodic content maintenance pass, on a single row (``id`` 1).

    ``completed_at`` schedules the next pass across restarts. A plaintext row can only become
    compressible once its last hot owner turns cold, so a pass reads only the content of the sessions
    cold now and not in ``cold_session_ids`` (cold when the previous pass started). A full pass reads
    every plaintext row and probes every hot session: once ``full_completed_at`` is older than the full
    pass interval, or when a provider's compression policy changed (``policy_versions``). It catches
    what an incremental pass cannot see: a plain row written into a session already cold, an owner
    removed without turning cold, a session hot only between two passes.

    The two ``compaction_repair_*`` columns belong to the Codex compaction history repair stage
    (``twicc.core.content_storage.compaction_repair``): ``compaction_repair_after`` is the restart hint
    (the last Codex session id of a fully handled page of the current walk, NULL to start from the first
    page) and ``compaction_repair_done_at`` the done marker, set after a confirmation walk and never
    cleared. Each writer saves only its own columns.
    """

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    completed_at = models.DateTimeField()
    full_completed_at = models.DateTimeField(null=True)
    cold_session_ids = models.JSONField(default=list)
    policy_versions = models.JSONField(default=dict)
    compaction_repair_after = models.CharField(max_length=255, null=True)
    compaction_repair_done_at = models.DateTimeField(null=True)


class SessionItemContent(models.Model):
    """Exact logical bytes with mutable storage representation and ownership."""

    id = models.BigAutoField(primary_key=True)
    sha256 = models.BinaryField(max_length=32, unique=True, validators=[MinLengthValidator(32)])
    payload = models.BinaryField()
    codec = models.CharField(max_length=8, choices=[("plain", "Plain"), ("zstd", "Zstd")], default="plain")
    dictionary = models.ForeignKey(ContentDictionary, null=True, on_delete=models.PROTECT)
    raw_size = models.PositiveBigIntegerField()
    session_ids = models.JSONField(default=list)
    dictionary_provider = models.CharField(max_length=50, default="")
    compression_attempt_version = models.CharField(max_length=255, null=True)
    compression_no_gain = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=['id'], name='idx_content_plain_id', condition=Q(codec='plain'))]


class SessionItem(models.Model):
    """A session item corresponds to a single line in a JSONL file"""

    id = models.BigAutoField(primary_key=True)
    session = models.ForeignKey(
        Session,
        on_delete=models.CASCADE,
        related_name="items",
    )
    line_num = models.PositiveIntegerField()  # 1-based (first line = 1)
    content = models.TextField()
    current_content = models.ForeignKey(
        SessionItemContent, null=True, db_index=False, on_delete=models.PROTECT, related_name="current_items",
    )
    original_content = models.ForeignKey(
        SessionItemContent, null=True, db_index=False, on_delete=models.PROTECT, related_name="original_items",
    )

    # Display metadata fields
    display_level = models.PositiveSmallIntegerField(null=True, blank=True)  # ItemDisplayLevel enum value
    group_head = models.PositiveIntegerField(null=True, blank=True, db_index=True)  # line_num of group start
    group_tail = models.PositiveIntegerField(null=True, blank=True)  # line_num of group end
    kind = models.CharField(max_length=50, null=True, blank=True)  # Item category/type

    # Cost and usage fields (from API response)
    message_id = models.CharField(max_length=100, null=True, blank=True, db_index=True)  # API message ID for deduplication
    cost = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)  # Line cost in USD (null if no usage or duplicate message_id)
    context_usage = models.PositiveIntegerField(null=True, blank=True)  # Total tokens at this point (null if no usage)

    # Timestamp from JSONL line (stored as datetime in UTC)
    timestamp = models.DateTimeField(null=True, blank=True)

    # Resolved git directory and branch (from filesystem analysis of tool_use paths)
    git_directory = models.CharField(max_length=500, null=True, blank=True)  # Resolved git root directory
    git_branch = models.CharField(max_length=255, null=True, blank=True)  # Resolved branch name (or commit hash for detached HEAD)

    class Meta:
        ordering = ["line_num"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "line_num"],
                name="unique_session_line",
            )
        ]
        indexes = [
            models.Index(
                fields=["session", "kind", "line_num"],
                name="idx_session_kind_line",
            ),
            # used to recompute activity
            models.Index(
                fields=["session", "timestamp"],
                name="idx_item_user_session",
                condition=Q(kind=ItemKind.USER_MESSAGE.value)
            ),
            models.Index(
                fields=["timestamp"],
                name="idx_item_user_all",
                condition=Q(kind=ItemKind.USER_MESSAGE.value)
            ),
            models.Index(
                fields=["session", "timestamp"],
                name="idx_item_cost_session",
                condition=Q(cost__isnull=False)
            ),
            models.Index(
                fields=["timestamp"],
                name="idx_item_cost_all",
                condition=Q(cost__isnull=False)
            ),
        ]

    def __str__(self):
        return f"{self.session_id}:{self.line_num}"


class SessionHistoryFact(models.Model):
    """Compact historical evidence, keyed by its exact source occurrence."""

    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="history_facts", db_index=False)
    line_num = models.PositiveIntegerField()
    kind = models.CharField(max_length=32, choices=HistoryFactKind.choices)
    key = models.TextField()
    data = models.JSONField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(line_num__gte=1), name="history_fact_positive_line"),
            models.UniqueConstraint(
                fields=["session", "kind", "key", "line_num"],
                name="uniq_history_fact_source",
            ),
        ]


class ToolResultLink(models.Model):
    """Links one tool_use to one tool_result within a session.

    App-centric and provider-agnostic: every backend that exposes tool
    calls (Claude Code, future Codex, …) is expected to populate this
    table from its own JSONL parsing as part of building
    :class:`SessionItem` rows. The table is not scoped by ``provider``
    directly — the parent :class:`Session` already carries that scope,
    and the join enforces it. Concrete ``tool_name`` values (``Bash``,
    ``Edit``, ``apply_patch``, …) are whatever each provider emits;
    ``extra`` carries provider-specific structured payloads (e.g. diff
    stats for Edit-style tools).
    """

    session = models.ForeignKey(
        Session,
        on_delete=models.CASCADE,
        related_name="tool_result_links",
    )
    tool_use_line_num = models.PositiveIntegerField()  # Line containing the tool_use
    tool_result_line_num = models.PositiveIntegerField()  # Line containing the tool_result
    tool_use_id = models.CharField(max_length=255)  # The tool_use ID
    tool_name = models.CharField(max_length=255, default="")  # Provider-emitted tool name (free-form)
    tool_result_at = models.DateTimeField(null=True, blank=True)  # Timestamp of the tool_result item
    extra = models.TextField(null=True, blank=True)  # Optional provider-specific extra data
    error = models.TextField(null=True, blank=True)  # Error message from tool_result (None = no error)

    class Meta:
        indexes = [
            models.Index(
                fields=["session", "tool_use_line_num", "tool_use_id"],
                name="idx_tool_result_link_lookup",
            ),
            models.Index(
                fields=["session", "tool_name"],
                name="idx_tool_result_link_by_name",
            ),
            models.Index(
                fields=["session", "tool_use_id"],
                name="idx_tool_result_link_by_tool",
            ),
        ]

    def __str__(self):
        return f"{self.session_id}:{self.tool_use_line_num}->{self.tool_result_line_num} ({self.tool_use_id})"


class AgentLink(models.Model):
    """Links a tool_use that spawns a subagent to that subagent's session.

    App-centric and provider-agnostic: any provider whose CLI exposes a
    "spawn an agent" tool (Claude Code's ``Task``, a hypothetical
    Codex ``delegate``, …) is expected to populate this table as it
    parses its JSONL into :class:`SessionItem` rows. The table is not
    scoped by ``provider`` directly — the parent :class:`Session`
    already carries that scope, and the join enforces it. The shape
    fits any spawn-an-agent tool: ``tool_use_id`` identifies the call,
    ``agent_id`` the spawned session, ``is_background`` whether the
    parent waits for the child synchronously or not.
    """

    session = models.ForeignKey(
        Session,
        on_delete=models.CASCADE,
        related_name="agent_links",
    )
    tool_use_line_num = models.PositiveIntegerField()  # Line containing the assistant message with the spawning tool_use
    tool_use_id = models.CharField(max_length=255)  # ID of the spawning tool_use
    agent_id = models.CharField(max_length=255)  # The subagent ID
    is_background = models.BooleanField(default=False)  # True when the parent does not wait synchronously
    started_at = models.DateTimeField(null=True, blank=True)  # Timestamp of the spawning tool_use item

    class Meta:
        indexes = [
            models.Index(
                fields=["session", "tool_use_id"],
                name="idx_agent_link_lookup",
            ),
            models.Index(
                fields=["agent_id"],
                name="idx_agent_link_agent",
            ),
        ]

    def __str__(self):
        return f"{self.session_id}:{self.tool_use_line_num} -> agent {self.agent_id} ({self.tool_use_id})"


class AgentInteractionKind(models.TextChoices):
    """Action a control-tool call performs on a targeted agent.

    ``WAKE`` is no tool call: it is a turn a Claude subagent starts in its
    own file (see ``AgentInteraction``).
    """
    MESSAGE = "message"
    RESUME = "resume"
    STOP = "stop"
    OUTPUT = "output"
    WAKE = "wake"


class AgentInteraction(models.Model):
    """One control-tool call that targets one agent.

    App-centric and provider-agnostic: Claude's ``SendMessage`` /
    ``TaskStop`` / ``TaskOutput`` and Codex's ``interacted`` /
    ``interrupted`` events both populate this table as calls that message,
    resume, stop, or read the output of a subagent. See design
    ``docs/plans/2026-09-26-subagent-runs-and-control-tools-design.md`` §5.1
    for the full write-time and read-time rules (duplicates, the tree rule,
    ``opens_run``/``started_at`` semantics).

    One kind is not a call: a ``wake`` row is a turn a Claude subagent starts
    in its own file after a turn end (``providers/claude_code/agent_runs.py``,
    ``turn_start``). Its ``session`` and its ``agent_id`` are that subagent,
    its two line fields are the line that starts the turn, and its
    ``tool_use_id`` is a key built from that line (``wake:…``). It opens a
    run unless a coordinator message started the turn: the sender's call is
    then the run. It is never listed with the control calls.
    """

    session = models.ForeignKey(
        Session,
        on_delete=models.CASCADE,
        related_name="agent_interactions",
    )
    tool_use_line_num = models.PositiveIntegerField()  # Line of the call
    event_line_num = models.PositiveIntegerField()  # Line where the row is decided (see design §5.1)
    tool_use_id = models.CharField(max_length=255)  # The call id
    agent_id = models.CharField(max_length=255)  # The targeted session id
    kind = models.CharField(max_length=20, choices=AgentInteractionKind.choices)
    opens_run = models.BooleanField(default=False)  # True when the call started a new run of the agent
    started_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session", "tool_use_id"],
                name="uniq_agent_interaction_call",
            ),
        ]
        indexes = [
            models.Index(
                fields=["agent_id"],
                name="idx_agent_interaction_agent",
            ),
        ]

    def __str__(self):
        return f"{self.session_id}:{self.tool_use_line_num} -> agent {self.agent_id} ({self.kind})"


class AgentRunEndSource(models.TextChoices):
    """Where an ``AgentRunEnd`` row came from."""
    TRANSCRIPT = "transcript"
    UI = "ui"


class AgentRunEnd(models.Model):
    """One run-end signal that must not, or cannot, become a `ToolResultLink`.

    App-centric and provider-agnostic: Claude `<task-notification>` forms,
    Claude agent-level interrupts, the TwiCC Stop button, Codex
    `SubAgentActivity` completions, Codex agent-level turn ends, and Codex
    owner-turn aborts all populate this table. See design
    ``docs/plans/2026-09-26-subagent-runs-and-control-tools-design.md`` §5.2
    for the full write-time rules per signal kind and the meaning of each
    field per case.

    A Claude subagent's file also writes one agent-level row per turn end
    (``providers/claude_code/agent_runs.py``, ``is_turn_end``): status
    ``wake_turn_end`` closes the run of a turn the agent started itself (a
    ``wake`` ``AgentInteraction``), status ``turn_end`` is a boundary that
    closes nothing.
    """

    session = models.ForeignKey(
        Session,
        on_delete=models.CASCADE,
        related_name="agent_run_ends",
    )
    line_num = models.PositiveIntegerField(null=True, blank=True)  # null for a ui row
    source = models.CharField(
        max_length=20, choices=AgentRunEndSource.choices, default=AgentRunEndSource.TRANSCRIPT,
    )
    agent_id = models.CharField(max_length=255)
    tool_use_id = models.CharField(max_length=255, default="")
    ended_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=32, null=True, blank=True)  # free-form, see design §5.2

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session", "line_num", "tool_use_id"],
                condition=Q(source=AgentRunEndSource.TRANSCRIPT),
                name="uniq_agent_run_end_transcript",
            ),
        ]
        indexes = [
            models.Index(
                fields=["agent_id", "tool_use_id"],
                name="idx_agent_run_end_agent_tool",
            ),
        ]

    def __str__(self):
        return f"{self.session_id}:{self.line_num} -> agent {self.agent_id} ({self.status})"


class Workflow(models.Model):
    """A single Claude Code workflow run, persisted from its ``wf_*.json``.

    One row per run. The runtime writes a ``wf_*.json`` file at the root of a
    session's ``workflows/`` folder and rewrites it on every progress tick; we
    mirror it verbatim in ``raw_json``. That file is an **undocumented,
    version-evolving** internal schema (fields get added across CLI versions),
    so we deliberately keep the whole envelope rather than normalising columns
    that may come and go — everything the UI needs is extracted from
    ``raw_json`` at read time. Only the two access keys are promoted: the
    ``session`` FK (list a session's runs) and ``run_id`` (upsert / identify).

    Survives the session being sublimated: Claude Code prunes old session
    folders, but the row (and the workflow subagents' own :class:`Session`
    rows) stay, so a finished run remains inspectable after its files vanish.
    Claude-Code-specific by meaning; other providers have no equivalent yet.

    The in-chat "View Workflow" link (tool_use_id ↔ run_id) is NOT stored here:
    it is derived on demand from the launching ``Workflow`` tool_result
    (``toolUseResult.runId``) — see ``views.workflow_links`` — and pushed live
    via the ``workflow_link_created`` WS event. So this table stays just the
    run envelope.

    **``raw_json`` has three states** (the running view feeds off them):

    - **STATE 0 — minimalist.** ``{runId, script, status:"pending",
      synthetic:true}``. Written at LAUNCH, when the workflow ``scripts/*.js``
      file first appears (before any ``wf_*.json``). The front's cue to
      (re)generate templates from ``script``.
    - **STATE 1 — synthesized.** The common view format (phases + agents tagged
      with ``phaseTitle``), still ``status:"pending"``, ``synthetic:true``.
      Built by the back from ``synthesis`` + the run's live ``journal.jsonl``.
    - **STATE 2 — real.** The actual ``wf_*.json`` envelope, ``status:"completed"``,
      no ``synthetic`` key. Supersedes any synthesized state at completion.

    ``synthetic`` truthiness is the discriminator: STATE 0/1 carry it, STATE 2
    never does (so a late script write never downgrades a completed row).
    """

    session = models.ForeignKey(
        Session,
        on_delete=models.CASCADE,
        related_name="workflows",
    )
    run_id = models.CharField(max_length=255, unique=True)  # e.g. "wf_cd590ff1-f54" — filename stem, resume handle
    raw_json = models.TextField()  # The view envelope (3 states above), verbatim (parse with orjson at the edges)
    # sha256 of the launch script text — cache key for ``synthesis``; reset when the script changes mid-run.
    # Empty for STATE 2 rows backfilled straight from a ``wf_*.json`` (no synthesis ever generated).
    script_hash = models.CharField(max_length=64, blank=True, default="")
    # {meta, templates} POSTed by a viewing front; the back builds STATE 1 from it.
    # Purged (set to None) when the script changes (hash differs) or the real envelope lands.
    synthesis = models.JSONField(null=True, blank=True, default=None)
    # Total cost = sum of the run's agent sessions' total_cost in USD (see
    # ``compute_costs``). Recomputed at each row write (STATE 1 rebuild, STATE 2).
    cost = models.DecimalField(max_digits=12, decimal_places=6, default=0)
    # Per-phase cost breakdown ``{phaseIndex(str): cost(float)}`` — agents grouped
    # by their 1-based phaseIndex. Recomputed alongside ``cost`` at each row write.
    phases_cost = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.run_id} ({self.session_id})"

    @staticmethod
    def compute_costs(run_id: str, envelope: dict, costs: dict | None = None) -> tuple[Decimal, dict]:
        """Sum disjoint workflow regions and retain each region's phase.

        Every run-prefixed session owns its launcher subtree until the next
        run-prefixed session. Nonlisted descendants retain their owner's phase.
        Repeated envelope entries use the first non-null phase deterministically.
        Orphan agents contribute to the total without phase attribution.

        ``costs``: the ``{id: total_cost}`` of the run-prefixed sessions (the rows the read below
        selects), when the caller already read them (``statistics_prepare.prepare_workflow_costs``);
        read here otherwise.
        """
        prefix = f"{run_id}:"
        if costs is None:
            costs = dict(Session.objects.filter(id__startswith=prefix).values_list("id", "total_cost"))
        if not costs:
            return Decimal(0), {}
        # Links may pass through non-workflow intermediates. Follow the complete
        # persisted launcher graph to find the nearest owning workflow boundary.
        parents = {}
        frontier = set(costs)
        visited_links = set()
        while frontier:
            links = dict(AgentLink.objects.filter(agent_id__in=frontier).values_list('agent_id', 'session_id'))
            parents.update(links)
            visited_links.update(frontier)
            frontier = set(links.values()) - visited_links
        regions = {sid: cost or Decimal(0) for sid, cost in costs.items()}
        for sid, cost in costs.items():
            visited = {sid}
            parent = parents.get(sid)
            while parent is not None and parent not in visited:
                if parent in costs:
                    regions[parent] -= cost or Decimal(0)
                    break
                visited.add(parent)
                parent = parents.get(parent)
        phases_by_agent = {}
        for entry in (envelope or {}).get('workflowProgress', []):
            if entry.get('type') == 'workflow_agent' and entry.get('phaseIndex') is not None:
                phases_by_agent.setdefault(prefix + str(entry.get('agentId')), str(entry['phaseIndex']))
        phases: dict[str, Decimal] = {}
        for sid, cost in regions.items():
            if sid in phases_by_agent and costs[sid] is not None:
                phase = phases_by_agent[sid]
                phases[phase] = phases.get(phase, Decimal(0)) + cost
        return sum(regions.values(), Decimal(0)), {key: float(value) for key, value in phases.items()}



class ModelPrice(models.Model):
    """Historical pricing for AI models, scoped per backend ``provider``.

    Each row is a snapshot of a single model's prices for a given
    ``effective_date`` — a new row is only inserted when the prices
    change, so historical lookups can find the right rate for an old
    message. The ``provider`` field bounds the namespace for ``model_id``
    so that two providers with overlapping naming (unlikely for
    OpenRouter today, but possible) do not collide.
    """

    # Backend provider that produced this price row (see Provider enum)
    provider = models.CharField(max_length=50)

    # OpenRouter model ID (e.g. "anthropic/claude-opus-4.5", "openai/gpt-5.4-mini")
    model_id = models.CharField(max_length=100)

    # Date from which this price is effective
    effective_date = models.DateField()

    # Prices in USD per million tokens
    input_price = models.DecimalField(max_digits=12, decimal_places=6)
    output_price = models.DecimalField(max_digits=12, decimal_places=6)
    cache_read_price = models.DecimalField(max_digits=12, decimal_places=6)
    cache_write_5m_price = models.DecimalField(max_digits=12, decimal_places=6)
    cache_write_1h_price = models.DecimalField(max_digits=12, decimal_places=6)

    # When this record was created
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            # The UniqueConstraint's implicit B-tree index on
            # ``(provider, model_id, effective_date ASC)`` is enough to
            # serve every read pattern we have here: SQLite reverse-scans
            # it for ``ORDER BY -effective_date LIMIT 1`` and range-scans
            # it for ``effective_date <= target_date`` lookups, and the
            # table is small (one row per price change). No separate
            # ``-effective_date`` index needed.
            models.UniqueConstraint(
                fields=["provider", "model_id", "effective_date"],
                name="uniq_mp_prov_mid_date",
            ),
        ]

    def __str__(self):
        return f"[{self.provider}] {self.model_id} ({self.effective_date})"

    # ── In-memory price cache ──────────────────────────────────────────
    # Lazily populated on first access, invalidated by invalidate_price_cache().
    # Nested by provider so each provider's family fallback stays scoped to its
    # own model_ids (no cross-provider bleed in the same-family search).

    _prices_by_model: ClassVar[dict[str, dict[str, list["ModelPrice"]]] | None] = None
    _models_by_family: ClassVar[dict[str, dict[str, list[str]]] | None] = None

    @classmethod
    def _ensure_price_cache(cls) -> None:
        """Load every :class:`ModelPrice` row into memory, indexed per provider."""
        if cls._prices_by_model is not None:
            return

        from collections import defaultdict

        from twicc.providers.helpers import get_provider_helpers_registry

        prices_by_model: dict[str, dict[str, list[ModelPrice]]] = defaultdict(
            lambda: defaultdict(list),
        )
        models_by_family: dict[str, dict[str, list[str]]] = defaultdict(
            lambda: defaultdict(list),
        )

        for price in cls.objects.all().order_by("provider", "model_id", "-effective_date"):
            prices_by_model[price.provider][price.model_id].append(price)

        registry = get_provider_helpers_registry()
        for provider_value, model_map in prices_by_model.items():
            try:
                helpers = registry.get(Provider(provider_value))
            except (KeyError, ValueError):
                continue
            for model_id in model_map:
                family, _ = helpers.extract_family_and_version(model_id)
                if family:
                    models_by_family[provider_value][family].append(model_id)

        cls._prices_by_model = {
            provider_value: dict(model_map)
            for provider_value, model_map in prices_by_model.items()
        }
        cls._models_by_family = {
            provider_value: dict(family_map)
            for provider_value, family_map in models_by_family.items()
        }

    @classmethod
    def invalidate_price_cache(cls) -> None:
        """Reset the in-memory price cache. Call after price data is updated."""
        cls._prices_by_model = None
        cls._models_by_family = None

    @classmethod
    def get_price_for_date(
        cls, provider: Provider, model_id: str, target_date: date,
    ) -> "ModelPrice | None":
        """Resolve the applicable price for ``(provider, model_id)`` at ``target_date``.

        Uses an in-memory cache (loaded lazily on first call) to avoid
        an SQL query on every invocation. The cache is invalidated via
        :meth:`invalidate_price_cache` when price data is updated.

        Fallback chain (each step scoped to the same ``provider``):

        1. exact ``model_id`` row with ``effective_date <= target_date``;
        2. exact ``model_id`` oldest known row (for messages older than
           any tracked price);
        3. same family, lower version (closest first);
        4. same family, higher version (closest first);
        5. ``None`` — caller should fall back to the helper's
           :attr:`DEFAULT_FAMILY_PRICES`.
        """
        cls._ensure_price_cache()
        assert cls._prices_by_model is not None
        assert cls._models_by_family is not None

        provider_value = provider.value
        prices_by_model = cls._prices_by_model.get(provider_value, {})

        # 1. Try to find price valid at target_date for exact model
        model_prices = prices_by_model.get(model_id)
        if model_prices:
            # List is sorted by effective_date descending
            for price in model_prices:
                if price.effective_date <= target_date:
                    return price
            # 2. Fallback: oldest known price for exact model (last in descending list)
            return model_prices[-1]

        # 3 & 4. Try other versions of the same family
        from twicc.providers.helpers import get_provider_helpers

        helpers = get_provider_helpers(provider)
        family, version = helpers.extract_family_and_version(model_id)
        if not family:
            return None

        family_model_ids = cls._models_by_family.get(provider_value, {}).get(family)
        if not family_model_ids:
            return None

        def extract_version_tuple(mid: str) -> tuple[int, ...]:
            """Extract a sortable version tuple from a sibling ``model_id``."""
            _, v = helpers.extract_family_and_version(mid)
            if not v:
                return (0,)
            try:
                return tuple(int(x) for x in v.split("."))
            except ValueError:
                return (0,)

        if version:
            try:
                target_version = tuple(int(x) for x in version.split("."))
            except ValueError:
                target_version = (0,)

            lower_versions = [
                m for m in family_model_ids if extract_version_tuple(m) < target_version
            ]
            higher_versions = [
                m for m in family_model_ids if extract_version_tuple(m) > target_version
            ]

            lower_versions.sort(key=extract_version_tuple, reverse=True)
            higher_versions.sort(key=extract_version_tuple)

            for fallback_model_id in lower_versions + higher_versions:
                fallback_prices = prices_by_model.get(fallback_model_id)
                if fallback_prices:
                    # Return most recent price for the fallback model
                    return fallback_prices[0]

        # 5. No price found at all
        return None


class UsageSnapshot(models.Model):
    """
    A point-in-time snapshot of a provider's usage quotas.

    Each row represents one fetch from the provider's usage source
    (e.g. the Anthropic OAuth usage API for Claude Code), storing both
    parsed fields and the raw response for investigation purposes.
    """

    # Backend provider that produced this snapshot (see Provider enum)
    provider = models.CharField(max_length=50)

    # When the API was called
    fetched_at = models.DateTimeField()

    # Raw JSON response for future-proofing and investigation
    raw_response = models.JSONField()

    # Five-hour rolling window quota (null if not yet used in this window)
    five_hour_utilization = models.FloatField(null=True, blank=True)
    five_hour_resets_at = models.DateTimeField(null=True, blank=True)

    # Seven-day rolling window quota - global (null if not yet used in this window)
    seven_day_utilization = models.FloatField(null=True, blank=True)
    seven_day_resets_at = models.DateTimeField(null=True, blank=True)

    # Extra usage (default False if the block is absent).
    #
    # Two display modes coexist on the same columns, selected by which fields
    # the producing provider populates:
    #
    # - Claude Code (Anthropic) reports a "credits used over a monthly limit"
    #   block: ``monthly_limit`` + ``used_credits`` + ``utilization`` (0-100)
    #   are set, ``remaining_credits`` stays null. The UI renders a percent ring.
    #
    # - Codex (ChatGPT) only reports a remaining balance with no enclosing
    #   limit, so ``remaining_credits`` is set and the three Anthropic-shape
    #   fields stay null. The UI renders an absolute "X credits" counter.
    #
    # ``currency`` + ``decimal_places`` turn the credit figures into money:
    # ``monthly_limit`` / ``used_credits`` are minor units, scaled down by
    # ``10 ** decimal_places``. Both null (Codex, and Anthropic snapshots taken
    # before the API carried them) means the figures stay bare credit counts.
    extra_usage_is_enabled = models.BooleanField(default=False)
    extra_usage_monthly_limit = models.IntegerField(null=True, blank=True)
    extra_usage_used_credits = models.FloatField(null=True, blank=True)
    extra_usage_utilization = models.FloatField(null=True, blank=True)
    extra_usage_remaining_credits = models.FloatField(null=True, blank=True)
    extra_usage_currency = models.CharField(max_length=8, null=True, blank=True)
    extra_usage_decimal_places = models.IntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-fetched_at"]
        indexes = [
            models.Index(
                fields=["provider", "-fetched_at"],
                name="idx_usage_snap_prov_fetch",
            ),
        ]

    def __str__(self):
        return f"UsageSnapshot[{self.provider}] {self.fetched_at.isoformat()}"

    # --- Computed properties ---

    @staticmethod
    def _temporal_pct(fetched_at: datetime, resets_at: datetime, window: timedelta) -> float:
        """Calculate how far through a time window we are, as a percentage (0-100)."""
        window_start = resets_at - window
        elapsed = (fetched_at - window_start).total_seconds()
        total = window.total_seconds()
        if total <= 0:
            return 0.0
        return max(0.0, min(100.0, (elapsed / total) * 100.0))

    @property
    def five_hour_temporal_pct(self) -> float | None:
        if self.five_hour_resets_at is None:
            return None
        return self._temporal_pct(self.fetched_at, self.five_hour_resets_at, timedelta(hours=5))

    @property
    def seven_day_temporal_pct(self) -> float | None:
        if self.seven_day_resets_at is None:
            return None
        return self._temporal_pct(self.fetched_at, self.seven_day_resets_at, timedelta(days=7))

    @staticmethod
    def _burn_rate(utilization: float | None, temporal_pct: float | None) -> float | None:
        """
        Ratio of utilization to temporal progress.

        > 1.0 means on track to exhaust quota before reset.
        """
        if utilization is None or temporal_pct is None or temporal_pct <= 0:
            return None
        return utilization / temporal_pct

    @property
    def five_hour_burn_rate(self) -> float | None:
        return self._burn_rate(self.five_hour_utilization, self.five_hour_temporal_pct)

    @property
    def seven_day_burn_rate(self) -> float | None:
        return self._burn_rate(self.seven_day_utilization, self.seven_day_temporal_pct)

    @property
    def five_hour_started_at(self) -> datetime | None:
        if self.five_hour_resets_at is None:
            return None
        return self.five_hour_resets_at - timedelta(hours=5)

    @property
    def seven_day_started_at(self) -> datetime | None:
        if self.seven_day_resets_at is None:
            return None
        return self.seven_day_resets_at - timedelta(days=7)


class MessageSummary(models.Model):
    """One successful result for a native message snapshot and generation policy."""

    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="message_summaries")
    source_key = models.CharField(max_length=100)
    source_hash = models.CharField(max_length=64)
    policy_key = models.CharField(max_length=100)
    requested_model = models.CharField(max_length=20)
    engine = models.CharField(max_length=50)
    text = models.TextField()
    metadata = models.JSONField(default=dict)
    completed_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["session", "source_key", "source_hash", "policy_key"], name="uniq_message_summary_source_policy",
        )]


class TimelineDecision(models.Model):
    """A frozen live candidate and its durable publication obligation."""

    id = models.UUIDField(primary_key=True)
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="timeline_decisions")
    provider = models.CharField(max_length=50)
    storage_incarnation = models.CharField(max_length=36, null=True)
    history_epoch = models.PositiveIntegerField(null=True)
    run_id = models.UUIDField(null=True)
    turn_id = models.UUIDField(null=True)
    kind = models.CharField(max_length=10, choices=[("message", "Message"), ("ending", "Ending")])
    identity_key = models.CharField(max_length=255)
    occurred_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    not_before = models.DateTimeField()
    expires_at = models.DateTimeField()
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=12, default="pending", choices=[
        ("pending", "Pending"), ("running", "Running"), ("accepted", "Accepted"),
        ("rejected", "Rejected"), ("canceled", "Canceled"), ("invalidated", "Invalidated"),
    ])
    reason = models.CharField(max_length=500, default="", blank=True)
    requested_route = models.CharField(max_length=20, default="provider")
    effective_route = models.CharField(max_length=20, null=True)
    resolved_at = models.DateTimeField(null=True)
    forced = models.BooleanField(default=False)
    published_event_id = models.BigIntegerField(null=True)
    applied_at = models.DateTimeField(null=True)
    force_pending = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(
            models.F("session"), models.F("provider"),
            Coalesce("storage_incarnation", models.Value("")),
            Coalesce("history_epoch", models.Value(-1)),
            models.F("kind"), models.F("identity_key"), name="uniq_timeline_decision_scope",
        )]
        indexes = [
            models.Index(fields=["status", "not_before"], name="idx_decision_ready"),
            models.Index(fields=["status", "expires_at"], name="idx_decision_expiry"),
            models.Index(fields=["session", "turn_id"], name="idx_decision_session_turn"),
        ]


class LogicalTurn(models.Model):
    """Durable assistant interval, independent of disposable process and session rows."""

    id = models.UUIDField(primary_key=True)
    session_id = models.CharField(max_length=255, db_index=True)
    provider = models.CharField(max_length=50)
    run_id = models.UUIDField()
    process_run_id = models.BigIntegerField(null=True)
    ordinal = models.PositiveIntegerField()
    position = models.PositiveBigIntegerField()
    revision = models.PositiveBigIntegerField(default=0)
    storage_incarnation = models.CharField(max_length=36, null=True)
    history_epoch = models.PositiveIntegerField(null=True)
    source_floor = models.PositiveIntegerField()
    first_ref = models.JSONField(null=True)
    final_refs = models.JSONField(default=list)
    opened_at = models.DateTimeField()
    closed_at = models.DateTimeField(null=True)
    outcome = models.CharField(max_length=20, null=True, choices=[
        ("normal", "Normal"), ("ended", "Ended"), ("provider_error", "Provider error"),
    ])

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run_id", "ordinal"], name="uniq_logical_turn_run"),
            models.UniqueConstraint(fields=["session_id", "position"], name="uniq_logical_turn_position"),
            models.CheckConstraint(condition=Q(ordinal__gte=1), name="logical_turn_positive_ordinal"),
            models.CheckConstraint(condition=Q(position__gte=1), name="logical_turn_positive_position"),
        ]
        indexes = [models.Index(fields=["session_id", "opened_at"], name="idx_logical_turn_session_open")]


class LogicalTurnInput(models.Model):
    """Opaque input token and its immutable pre-delivery transcript boundary."""

    id = models.UUIDField(primary_key=True)
    turn = models.ForeignKey(LogicalTurn, on_delete=models.CASCADE, related_name="inputs")
    admission_cursor = models.PositiveIntegerField()
    status = models.CharField(max_length=12, choices=[
        ("pending", "Pending"), ("accepted", "Accepted"),
        ("rejected", "Rejected"), ("uncertain", "Uncertain"),
    ])


class ProcessRun(models.Model):
    """Persistent record of an agent run, used to surface live/recent state.

    A row is created when an agent is registered with its manager and updated
    on every state transition (:attr:`state` + :attr:`last_state_change_at`).
    Rows with a non-``DEAD`` :attr:`state` represent an agent the in-memory
    registry currently considers alive; ``DEAD`` rows survive only when a
    provider explicitly chooses to keep them post-mortem (see
    ``BaseProviderHelpers.should_keep_dead_process_run``) — e.g. Claude Code
    keeps DEAD rows that still have :class:`SessionCron` rows attached so the
    boot-time cron restart can pick them up.

    The :attr:`state` column reuses :class:`twicc.agent.states.AgentState`'s
    values directly (no DB-side duplicate enum); see ``_AGENT_STATE_CHOICES``
    above for the derived ``choices`` list.

    Uses a plain CharField for session_id (not a FK) because new sessions may
    not exist in the Session table yet when the process starts — the Session
    row is created asynchronously by the file watcher when the JSONL file
    appears.
    """

    provider = models.CharField(max_length=50)  # Backend provider (see Provider enum)
    session_id = models.CharField(max_length=200)
    started_at = models.DateTimeField()
    state = models.CharField(
        max_length=20,
        choices=_AGENT_STATE_CHOICES,
        default=AgentState.STARTING.value,
    )
    last_state_change_at = models.DateTimeField()
    # OS PIDs captured at row creation, for external introspection. Both are
    # nullable: ``twicc_pid`` is unknown for rows imported from older schemas;
    # ``agent_pid`` is also unset when the provider's subprocess has not been
    # started yet (the typical state at ``ProcessRun.objects.create`` time —
    # ``agent.start()`` runs right after). No write site updates either field
    # past creation today; external tooling that needs to match a PID against
    # the live TwiCC instance reads ``twicc.info.json`` to find the current
    # process and filters rows accordingly.
    twicc_pid = models.IntegerField(null=True, blank=True)
    agent_pid = models.IntegerField(null=True, blank=True)
    # ``True`` while the agent is blocked on a user click (tool approval,
    # AskUserQuestion, Codex approval). Orthogonal to ``state`` because the
    # runtime stays in ``ASSISTANT_TURN`` while waiting: the SDK's
    # ``can_use_tool`` callback simply blocks until the user resolves the
    # request, so an external observer reading just ``state`` cannot tell
    # "currently generating" from "blocked on user click". This column
    # disambiguates. Maintained by :meth:`BaseAgentManager._persist_process_run_transition`
    # via ``bool(agent.pending_requests)``, forced to ``False`` on ``DEAD``.
    awaiting_user_input = models.BooleanField(default=False)
    # What still runs behind the agent, whatever ``state`` says — live
    # subagents, background shells, Monitors, a pending scheduled wake-up, a
    # Codex ``/goal`` continuation — as built by
    # :func:`twicc.agent.states.build_background_work`. ``None`` when nothing
    # does. Orthogonal to ``state``: a background shell keeps running in
    # ``USER_TURN``. Written on every state transition by
    # :meth:`BaseAgentManager._persist_process_run_transition` and between
    # transitions by :meth:`BaseAgentManager._persist_background_work`;
    # forced to ``None`` on ``DEAD``.
    background_work_in_progress = models.JSONField(null=True, blank=True, default=None)

    class Meta:
        indexes = [
            models.Index(fields=["session_id"], name="idx_processrun_session"),
        ]

    def __str__(self):
        return f"ProcessRun[{self.provider}] {self.pk} for session {self.session_id}"


class SessionCron(models.Model):
    """Persisted cron job created by a Claude Code session via the CLI's cron tool.

    Today this table is **Claude Code-specific**: every callsite outside
    of :mod:`twicc.asgi` lives in :mod:`twicc.providers.claude_code`,
    and every field on the row encodes a Claude CLI behaviour:

    - ``CronCreate`` / ``CronDelete`` are the Claude SDK PostToolUse
      hooks that drive insert/delete (see
      ``providers/claude_code/agent/manager.py``).
    - The auto-expiry rule, the jitter model, and the per-row
      :attr:`expires_at` lifetime all match the Claude CLI semantics — they
      are *not* generic cron semantics.
    - The ``last_fire`` / ``expired_at`` cached properties exist to
      mirror the CLI's own auto-deletion timer.

    The :attr:`provider` column is kept (defaulting to
    :attr:`Provider.CLAUDE_CODE`) so that a future provider exposing an
    equivalent surface can reuse the table — but it would need to share
    the same expiry semantics or replace them via a per-provider hook.
    Until that happens, treat any addition here as Claude Code-only.

    Uses a plain CharField for ``session_id`` (not a FK) for the same
    reason as :class:`ProcessRun`: new sessions may not exist in the
    :class:`Session` table yet when a cron row is created.
    """

    CLAUDE_LEGACY_RECURRING_MAX_AGE = timedelta(days=7)
    """Lifetime of a recurring job whose ``CronCreate`` result names none.

    Since CLI 2.1.330 the result carries ``maxAgeMs`` (30 days by default) and
    the CLI keeps that value with the job. A job without it — created by an
    older CLI — keeps the CLI's former 7-day limit, on resume too.
    """

    CLAUDE_RECURRING_JITTER_FRACTION = 0.5
    CLAUDE_RECURRING_JITTER_CAP = timedelta(minutes=30)
    """The CLI delays each recurring fire by up to this fraction of the cron period, capped."""

    provider = models.CharField(max_length=50)  # Backend provider (see Provider enum)
    cron_id = models.CharField(max_length=100, unique=True)
    session_id = models.CharField(max_length=200)
    process_run = models.ForeignKey(ProcessRun, on_delete=models.CASCADE, related_name="crons", null=True, blank=True)
    cron_expr = models.CharField(max_length=100)
    recurring = models.BooleanField()
    prompt = models.TextField()
    created_at = models.DateTimeField()
    next_fire = models.DateTimeField()
    # Recurring only: ``created_at`` plus the lifetime the CLI reported for the
    # job (see :meth:`recurring_expires_at`). The first fire at or after it is
    # the job's last. NULL on a one-shot, and on a recurring job the CLI never
    # ends (``maxAgeMs`` of 0).
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["session_id"], name="idx_sessioncron_session"),
        ]

    def __str__(self):
        kind = "recurring" if self.recurring else "one-shot"
        return f"Cron[{self.provider}] {self.cron_id} ({kind}) on session {self.session_id}"

    def serialize(self) -> dict:
        """Serialize for WebSocket transmission (matches the format expected by the frontend).

        ``next_fire`` is the UPCOMING run: the stored column is the first fire,
        written at creation and never moved forward, so for a recurring cron
        the next occurrence after now is computed here.
        """
        next_fire = self.next_fire
        if self.recurring:
            try:
                next_fire = next(cron_occurrences(self.cron_expr, datetime.now(UTC)))
            except Exception:
                # Same leniency as ``last_fire``: an unparsable expression
                # keeps the stored first fire.
                pass
        return {
            "id": self.cron_id,
            "cron_expr": self.cron_expr,
            "recurring": self.recurring,
            "prompt": self.prompt,
            "created_at": self.created_at.timestamp(),
            "next_fire": next_fire.timestamp(),
        }

    JITTER_SAFETY_MARGIN = timedelta(minutes=1)
    """Margin added after the CLI's jitter to ensure the last fire has completed (Claude CLI-specific)."""

    @classmethod
    def recurring_expires_at(cls, created_at: datetime, max_age_ms: object) -> datetime | None:
        """The ``expires_at`` of a recurring job, from the ``maxAgeMs`` its ``CronCreate`` result reported.

        Mirrors the CLI: a number is the job's lifetime and ``0`` means the job
        never ends; no number (a CLI before 2.1.330) means the former 7-day
        limit, which the CLI still applies to such a job.
        """
        if isinstance(max_age_ms, bool) or not isinstance(max_age_ms, int | float) or max_age_ms < 0:
            return created_at + cls.CLAUDE_LEGACY_RECURRING_MAX_AGE
        if max_age_ms == 0:
            return None
        return created_at + timedelta(milliseconds=max_age_ms)

    @cached_property
    def last_fire(self) -> datetime | None:
        """Timestamp at which the Claude CLI will fire this cron for the last time before auto-deleting it.

        Only meaningful for recurring crons. Returns the first cron
        occurrence that falls at or after :attr:`expires_at`. The CLI
        checks the job's age at each fire and deletes it at the first fire
        at or past its lifetime. Tied to Claude CLI behaviour — another
        provider would need its own equivalent.

        Returns ``None`` for non-recurring crons, for a job the CLI never
        ends, or if the cron expression is unparseable.
        """
        if not self.recurring or self.expires_at is None:
            return None
        try:
            for occurrence in cron_occurrences(self.cron_expr, self.created_at):
                if occurrence >= self.expires_at:
                    return occurrence
        except Exception:
            pass
        return None

    @cached_property
    def expired_at(self) -> datetime | None:
        """Timestamp after which this recurring cron has certainly finished its last fire.

        Computed as: ``last_fire + jitter_max + safety_margin``. The
        Claude CLI delays each recurring fire by up to
        :attr:`CLAUDE_RECURRING_JITTER_FRACTION` of the cron period, capped
        at :attr:`CLAUDE_RECURRING_JITTER_CAP`; we add
        :attr:`JITTER_SAFETY_MARGIN` on top. Tied to Claude CLI
        behaviour.

        Returns ``None`` when :attr:`last_fire` is ``None``.
        """
        if self.last_fire is None:
            return None
        # Compute period from two consecutive occurrences
        try:
            it = cron_occurrences(self.cron_expr, self.created_at)
            first = next(it)
            second = next(it)
            period = second - first
        except Exception:
            # Can't compute the period: assume the largest jitter.
            period = self.CLAUDE_RECURRING_JITTER_CAP / self.CLAUDE_RECURRING_JITTER_FRACTION
        jitter_max = min(period * self.CLAUDE_RECURRING_JITTER_FRACTION, self.CLAUDE_RECURRING_JITTER_CAP)
        return self.last_fire + jitter_max + self.JITTER_SAFETY_MARGIN

    def is_restored_on_resume(self, now: datetime | None = None) -> bool:
        """Whether the Claude CLI re-arms this cron by itself when the session is resumed.

        Since CLI 2.1.110 (``--resume``/``--continue`` "resurrects unexpired
        scheduled tasks"), resuming replays the transcript's ``CronCreate``
        calls and re-arms every job that is not expired yet, keeping its
        original id, ``created_at`` **and** lifetime — so the window is *not*
        extended. Jobs past :attr:`expires_at` are dropped and only Claude can
        bring them back (which is what :func:`~twicc.providers.claude_code.cron_restart._build_restart_message`
        asks for).

        Same predicate as :meth:`active_q`, evaluated on one row.
        """
        if now is None:
            now = datetime.now(tz=UTC)
        if self.recurring:
            return self.expires_at is None or self.expires_at > now
        return self.next_fire > now

    @classmethod
    def active_q(cls, now: datetime) -> Q:
        """Return the filter that keeps the crons not expired at ``now``."""
        return (
            # Recurring: within the lifetime the CLI gave it, or without one
            Q(recurring=True, expires_at__isnull=True)
            | Q(recurring=True, expires_at__gt=now)
            # One-shot: fire time not yet passed
            | Q(recurring=False, next_fire__gt=now)
        )

    @classmethod
    def has_active_for_session(cls, session_id: str, provider: Provider) -> bool:
        """Check if ``session_id`` has any non-expired cron jobs for ``provider``.

        Recurring crons expire at :attr:`expires_at` (the lifetime the CLI gave them).
        One-shot crons expire after their fire time passes.
        """
        now = datetime.now(tz=UTC)
        return cls.objects.filter(
            session_id=session_id,
            provider=provider.value,
        ).filter(cls.active_q(now)).exists()

    @classmethod
    def active_for_session(cls, session_id: str, provider: Provider) -> models.QuerySet:
        """Return the queryset of non-expired crons for ``(session_id, provider)``."""
        now = datetime.now(tz=UTC)
        return cls.objects.filter(
            session_id=session_id,
            provider=provider.value,
        ).filter(cls.active_q(now))


class Command(models.Model):
    """One command discovered for a given backend provider.

    Each provider runs its own discovery / sync task — typically scanning
    user-level, project-level, and plugin sources on disk — and writes
    its findings here. Rows scope to ``provider`` so two providers can
    expose the same ``name`` without colliding, and so each provider's
    task only touches its own subset.

    The ``activation_char`` field captures the prefix the user types to
    invoke the command (e.g. ``/`` for Claude Code; Codex supports both
    ``/`` and ``$``).

    Commands with ``project=None`` are global (available for all projects
    of that provider).
    """

    provider = models.CharField(max_length=50)  # Backend provider (see Provider enum)
    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name="commands",
        null=True,
        blank=True,  # NULL = global (available for all projects)
    )
    name = models.CharField(max_length=200)  # e.g. "commit", "superpowers:brainstorming"
    activation_char = models.CharField(max_length=1)  # Prefix character used to invoke the command (e.g. "/" or "$")
    plugin_name = models.CharField(max_length=100, null=True, blank=True)  # e.g. "superpowers" when shipped by a plugin
    # Product decision: discovered descriptions and their default labels stay verbatim.
    description = models.TextField()
    argument_hint = models.CharField(max_length=200, null=True, blank=True)  # e.g. "[review-aspects]"
    # Whether this row is a built-in command shipped by the provider's
    # runtime (e.g. Codex's ``System`` / ``Admin`` skills). Drives the
    # ``(built-in)`` tag in the picker. Claude Code's built-ins still
    # live in a frontend constant and never reach this table, so every
    # existing Claude row stays at the default ``False``.
    is_builtin = models.BooleanField(default=False)
    # Whether this row is a saved workflow (a Claude Code ``.js`` under a
    # ``.claude/workflows/`` directory — user, project, or plugin) rather
    # than a legacy command / skill. Drives the ``(workflow)`` tag in the
    # picker. Claude-Code-only for now; Codex rows always stay ``False``.
    is_workflow = models.BooleanField(default=False)

    class Meta:
        indexes = [
            # Leftmost-prefix on ``provider`` so the per-provider sync
            # task hits it on its own, and the API lookup also hits the
            # full triple ``(provider, activation_char, project)``.
            models.Index(fields=["provider", "activation_char", "project"], name="idx_command_prov_act_proj"),
        ]

    def __str__(self):
        scope = self.project_id or "global"
        return f"[{self.provider}] {self.activation_char}{self.name} ({scope})"


def generate_share_id() -> str:
    """Non-secret admin handle for a Share (CLI, logs, UI): ``shr_<hex8>``.

    Collision handling lives in the service (retry loop), not here — a
    ``default=`` callable can't retry against the DB cheaply.
    """
    import secrets
    return "shr_" + secrets.token_hex(4)


class Share(models.Model):
    """One capability URL targeting one object (session or artifact bookmark).

    The ``token`` is the URL secret (256-bit, plaintext — O2); ``id`` is a short
    non-secret handle. Exactly one of ``session`` / ``artifact_bookmark`` is set,
    matching ``kind`` (DB CheckConstraint). Revoking keeps the row + counters;
    deleting removes it (and its snapshot dir). CASCADE on the target: a share
    must not outlive what it exposes. See design §5.
    """

    id = models.CharField(max_length=16, primary_key=True, default=generate_share_id)
    token = models.CharField(max_length=64, unique=True, db_index=True)
    kind = models.CharField(max_length=16, choices=[(k.value, k.value) for k in ShareKind])
    session = models.ForeignKey(
        Session, on_delete=models.CASCADE, null=True, blank=True, related_name="shares",
    )
    artifact_bookmark = models.ForeignKey(
        ArtifactBookmark, on_delete=models.CASCADE, null=True, blank=True, related_name="shares",
    )
    label = models.CharField(max_length=255, blank=True, default="")
    # Per-link password (same PBKDF2 format as auth/hashers). Empty = none.
    password_hash = models.CharField(max_length=255, blank=True, default="")
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    # Kind-specific options (design §5.2). Validated by the service, never trusted raw.
    options = models.JSONField(default=dict, blank=True)
    # Server-owned inline export state, never part of writable share options.
    inline_artifact_exports = models.JSONField(default=dict, blank=True)
    view_count = models.PositiveIntegerField(default=0)
    last_viewed_at = models.DateTimeField(null=True, blank=True)
    notify_on_view = models.BooleanField(default=False)
    # Agent provenance (agent-sharing design §9): the session whose agent
    # created this share through the gated CLI/MCP surface. NULL = human-created
    # or legacy/unattributed — pre-gate rows are unknowable, and NULL fails the
    # §6 provenance test, so unattributed rows stay out of agent management
    # (except revoke, A7). SET_NULL: attribution is metadata, never a lifecycle
    # edge — a share must not die with its creator session.
    created_by_session = models.ForeignKey(
        Session, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="created_shares",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["kind"], name="idx_share_kind"),
        ]
        constraints = [
            models.CheckConstraint(
                name="share_target_matches_kind",
                condition=(
                    Q(kind="session", session__isnull=False, artifact_bookmark__isnull=True)
                    | Q(kind="artifact", artifact_bookmark__isnull=False, session__isnull=True)
                ),
            ),
        ]

    def status(self, now: datetime | None = None) -> str:
        """``active`` | ``revoked`` | ``expired`` (revoked wins over expired)."""
        if self.revoked_at is not None:
            return "revoked"
        now = now or datetime.now(tz=UTC)
        if self.expires_at is not None and self.expires_at <= now:
            return "expired"
        return "active"

    def is_active(self, now: datetime | None = None) -> bool:
        return self.status(now) == "active"

    def __str__(self):
        return f"Share[{self.kind}] {self.id} -> {self.session_id or self.artifact_bookmark_id}"


class ShareAccess(models.Model):
    """One row per share *page view* (design §13). Opportunistically pruned to the
    newest 500 rows per share on insert; ``Share.view_count`` / ``last_viewed_at``
    stay denormalised for cheap list display."""

    share = models.ForeignKey(Share, on_delete=models.CASCADE, related_name="accesses")
    at = models.DateTimeField(auto_now_add=True)
    ip = models.CharField(max_length=64, blank=True, default="")
    user_agent = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-at"]
        indexes = [
            models.Index(fields=["share", "-at"], name="idx_shareaccess_share_at"),
        ]

    def __str__(self):
        return f"ShareAccess {self.share_id} @ {self.at.isoformat()}"


class ArtifactNetworkDenial(models.Model):
    """One aggregated network-denial provenance: the broker refused ``host_key``
    for this bookmark, seen from one ``(share, ip, user_agent)`` origin. NULL
    ``share`` = the owner's own preview (prompt "Deny"; ip/ua left empty).
    App-level upsert with ``count`` (no DB unique constraint: SQLite treats NULL
    shares as distinct); pruned to the newest 500 rows per bookmark. Purged when
    the host is allowed; kept when it is explicitly denied."""

    bookmark = models.ForeignKey(ArtifactBookmark, on_delete=models.CASCADE, related_name="network_denials")
    share = models.ForeignKey(Share, on_delete=models.CASCADE, null=True, blank=True, related_name="network_denials")
    host_key = models.CharField(max_length=255)  # normalized scheme://host:port
    kind = models.CharField(max_length=16)  # public | loopback | lan (server-resolved)
    ip = models.CharField(max_length=64, blank=True, default="")
    user_agent = models.CharField(max_length=255, blank=True, default="")
    count = models.PositiveIntegerField(default=1)
    first_at = models.DateTimeField(auto_now_add=True)
    last_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-last_at"]
        indexes = [models.Index(fields=["bookmark", "-last_at"], name="idx_netdenial_bookmark_at")]


def generate_peer_id() -> str:
    """Non-secret admin handle for a Peer (UI, CLI, logs): ``peer_<hex8>``."""
    import secrets
    return "peer_" + secrets.token_hex(4)


class PeerState(models.TextChoices):
    """Lifecycle state of a peer relationship (local view only — no cross-instance sync)."""
    PENDING_SENT = "pending_sent", "Pending (sent)"
    PENDING_RECEIVED = "pending_received", "Pending (received)"
    ACTIVE = "active", "Active"
    BROKEN = "broken", "Broken"
    REVOKED = "revoked", "Revoked"


class PeerBrokenReason(models.TextChoices):
    REMOTE_CREDENTIAL_REJECTED = "remote_credential_rejected", "Remote credential rejected"
    LOCAL_ADDRESS_CHANGED = "local_address_changed", "Local address changed"
    LOCAL_ADDRESS_DISABLED = "local_address_disabled", "Local address disabled"


class PeerReconnectDirection(models.TextChoices):
    SENT = "sent", "Sent"
    RECEIVED = "received", "Received"


class PeerMessageDirection(models.TextChoices):
    """Direction of a peer message relative to this instance."""
    IN = "in", "Inbound"
    OUT = "out", "Outbound"


class PeerMessageStatus(models.TextChoices):
    """Delivery status of a peer message.

    For an inbound message the three resolutions are the receiving user's
    answer to the sender: DELIVERED (handed to one of their agents), DONE
    (read and dealt with by the user themselves — no agent received it),
    REFUSED. Every resolution can be changed later; the sender only learns
    the first one. FAILED is outbound-only.
    """
    PENDING = "pending", "Pending"
    DELIVERED = "delivered", "Delivered"
    DONE = "done", "Done"
    REFUSED = "refused", "Refused"
    FAILED = "failed", "Failed"


class Peer(models.Model):
    """One related TwiCC instance (peer messaging, design 2026-07-24).

    Local-state authority: the state that matters for an inbound send is THIS
    side's row, checked live per request. Revocation is a silent local state
    change that preserves this row and its message history.
    Per-direction bearer tokens: ``token_ours`` is the secret THEY present to
    call us; ``token_theirs`` the secret WE present to call them. Tokens must
    never appear in serializers, WS payloads, REST responses, CLI output or logs.
    """

    id = models.CharField(max_length=16, primary_key=True, default=generate_peer_id)
    # Local alias; empty until the acceptor names it (acceptor side) / set at creation (requester side).
    name = models.CharField(max_length=255, blank=True, default="")
    # The name the other instance claims in the handshake — a hint, never authoritative.
    remote_display_name = models.CharField(max_length=255, blank=True, default="")
    base_url = models.URLField(max_length=500)
    state = models.CharField(max_length=20, choices=PeerState.choices)
    broken_reason = models.CharField(max_length=32, choices=PeerBrokenReason.choices, blank=True, default="")
    reconnect_direction = models.CharField(
        max_length=8, choices=PeerReconnectDirection.choices, blank=True, default="",
    )
    paired_local_base_url = models.URLField(max_length=500, blank=True, default="")
    # unique=True with null=True: SQLite allows multiple NULLs.
    token_ours = models.CharField(max_length=64, null=True, blank=True, unique=True)
    # Indexed: handshake_verify looks rows up by the requester's token.
    token_theirs = models.CharField(max_length=64, null=True, blank=True, db_index=True)
    # 6-digit code shown to the local user on pending_received rows (design §4.2
    # step 2); the SOLE barrier against an attacker-requester (rate limit + regen
    # cap in the verify endpoint). NEVER on the agent surface.
    verification_code = models.CharField(max_length=6, blank=True, default="")
    verification_attempts = models.PositiveSmallIntegerField(default=0)
    # Code regenerations; the 3rd drops the pending request (hard guess ceiling).
    verification_regens = models.PositiveSmallIntegerField(default=0)
    # The requester echoed our code — unlocks Accept.
    verified_at = models.DateTimeField(null=True, blank=True)
    # Requester side: our own code submission was confirmed by the peer; required before activation.
    code_confirmed_at = models.DateTimeField(null=True, blank=True)
    # Requester side: accept callback held because code_confirmed_at was not yet set.
    remote_accepted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    last_contact_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name", "-created_at"]

    def __str__(self):
        return f"Peer {self.id} ({self.name or self.remote_display_name or self.base_url}) [{self.state}]"


class PeerMessage(models.Model):
    """One cross-instance message, both directions (peer messaging design §3.2).

    ``message_id`` is the wire handle, minted by the SENDER; the auto pk is the
    REST/admin handle. History survives relationship revocation; attachment
    bytes are purged 7 days after
    resolution (``purged_at``) while text + ``attachments_meta`` survive.
    """

    peer = models.ForeignKey(Peer, on_delete=models.PROTECT, related_name="messages")
    direction = models.CharField(max_length=3, choices=PeerMessageDirection.choices)
    message_id = models.CharField(max_length=40)
    # Verbatim wire handle of the answered message. Empty means thread root.
    reply_to = models.CharField(max_length=40, blank=True, default="")
    # Resolved once at row creation, within this peer relationship. SET_NULL
    # preserves a child if a single parent row is ever deleted independently.
    reply_to_message = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="replies",
    )
    # Local thread root. The complete key is always (peer_id, thread_id).
    thread_id = models.CharField(max_length=40)
    # Sender-written subject (required on every send since 2026-08-11; older
    # rows carry ""). A COLUMN, not a `payload` key: the payload is strictly
    # `{text, attachments?}` (the wire entries the delivery composer turns
    # into files), and the title — like `message_id` — is
    # message metadata that must survive the attachment purge untouched.
    # One flattened line, ≤ 100 chars (`peer_messages.PEER_MESSAGE_TITLE_MAX_CHARS`).
    title = models.CharField(max_length=100, blank=True, default="")
    # {text: str, attachments?: [{name, media_type, data}]} — the peer wire entries, base64 data
    # (phase 2 design §4.8.1). No key when there is no attachment.
    payload = models.JSONField(default=dict)
    # Computed at row creation: [{name, media_type, bytes}], one row per entry, in order; survives the purge.
    attachments_meta = models.JSONField(default=list)
    # Provenance: {sent_at: iso8601}, and nothing else — the ONLY thing the
    # wire carries besides the payload. No session id (design §3.2/§8) and no
    # session title (decision of 2026-08-10): it is an LLM summary of private
    # content its owner never agreed to disclose. Not stored for our own
    # outbound rows either — a copied title goes stale on the next rename; the
    # sending session is `origin_session` below, whose title is read live.
    origin = models.JSONField(default=dict)
    # LOCAL only, outbound rows: which local session sent it (peer threading design §7).
    origin_session = models.ForeignKey(
        Session, null=True, blank=True, on_delete=models.SET_NULL, related_name="peer_messages_sent",
    )
    status = models.CharField(max_length=12, choices=PeerMessageStatus.choices)
    error = models.CharField(max_length=255, blank=True, default="")
    # Local presentation metadata only; unknown historical and external errors keep null.
    error_ui_message = models.JSONField(null=True, blank=True, default=None)
    # Inbound rows: the note added at delivery time (design §6.2).
    recipient_note = models.TextField(blank=True, default="")
    delivered_to_session = models.ForeignKey(
        Session, null=True, blank=True, on_delete=models.SET_NULL, related_name="peer_messages_received",
    )
    # LOCAL only: the project the owner attached BY HAND to a message that no
    # session ties to one (read then done/refused, written directly, sent from
    # the CLI outside a session). Never derived — a session's project is read
    # off the FK above, and a session-less reply inherits its thread's — and
    # never copied: the effective project is resolved at read time
    # (`peer_messages.resolve_peer_message_projects`: session, else this,
    # else the nearest row of its thread that has one, ancestors first).
    project = models.ForeignKey(
        Project, null=True, blank=True, on_delete=models.SET_NULL, related_name="peer_messages",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    purged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["peer", "direction", "message_id"],
                name="uniq_peermessage_peer_direction_msgid",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "direction"], name="idx_peermessage_status"),
            models.Index(fields=["peer", "thread_id"], name="idx_peermessage_peer_thread"),
        ]

    def __str__(self):
        return f"PeerMessage {self.message_id} [{self.direction}/{self.status}] peer={self.peer_id}"


class McpOAuthClient(models.Model):
    """Registered OAuth application; registration alone grants no access."""

    id = models.CharField(primary_key=True, max_length=2048)
    metadata = models.JSONField(default=dict)
    secret_hash = models.CharField(max_length=64, blank=True)
    source_hash = models.CharField(max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)


class McpConnection(models.Model):
    """One owner-approved external grant, independent of the OAuth client ID."""

    id = models.CharField(primary_key=True, max_length=64)
    client = models.ForeignKey(McpOAuthClient, on_delete=models.CASCADE)
    name = models.CharField(max_length=80, blank=True)
    resource = models.URLField(max_length=2048)
    established_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True)
    revoked_at = models.DateTimeField(null=True)


class McpOAuthRequest(models.Model):
    """Durable consent and single-use browser continuation."""

    id = models.CharField(primary_key=True, max_length=64)
    client = models.ForeignKey(McpOAuthClient, on_delete=models.CASCADE)
    connection = models.ForeignKey(McpConnection, null=True, on_delete=models.CASCADE)
    params = models.JSONField(default=dict)
    source_hash = models.CharField(max_length=64, blank=True, db_index=True)
    continuation_hash = models.CharField(max_length=64)
    verification_hash = models.CharField(max_length=64)
    attempts = models.PositiveSmallIntegerField(default=0)
    state = models.CharField(max_length=16, default="pending")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)


class McpOAuthCredential(models.Model):
    """Hashed code, access token, or rotating refresh token."""

    digest = models.CharField(primary_key=True, max_length=64)
    connection = models.ForeignKey(McpConnection, on_delete=models.CASCADE)
    kind = models.CharField(max_length=16)
    params = models.JSONField(default=dict)
    consumed = models.BooleanField(default=False)
    expires_at = models.DateTimeField(db_index=True)


class McpOperation(models.Model):
    """External provenance without impersonating a Session."""

    connection = models.ForeignKey(McpConnection, on_delete=models.PROTECT)
    name = models.CharField(max_length=80, blank=True)
    tool = models.CharField(max_length=120)
    # Indexed: the table only ever grows, and the daily telemetry snapshot
    # counts one UTC day of it.
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    targets = models.JSONField(default=dict)


class McpEventSubscription(models.Model):
    """Durable external callback state; secrets stay outside owner snapshots."""

    id = models.CharField(primary_key=True, max_length=40)
    connection = models.ForeignKey(McpConnection, on_delete=models.CASCADE)
    name = models.CharField(max_length=64)
    arguments = models.JSONField()
    # A live session can be subscribed to before the watcher creates its row.
    session_id = models.CharField(max_length=255, db_index=True)
    callback_url = models.URLField(max_length=2048)
    secret = models.CharField(max_length=128)
    previous_secret = models.CharField(max_length=128, blank=True)
    previous_secret_until = models.DateTimeField(null=True)
    cursor_line = models.PositiveIntegerField()
    cursor_at = models.FloatField()
    initial_last_line = models.PositiveIntegerField()
    turn_open = models.BooleanField()
    turn_started_at = models.FloatField(null=True)
    turn_opened_by = models.CharField(max_length=16, blank=True)
    turn_start_line = models.PositiveIntegerField()
    numbering = models.PositiveIntegerField(null=True)
    last_logical_turn_id = models.UUIDField(null=True)
    data_dir = models.CharField(max_length=4096, default=mcp_event_data_dir)
    refresh_before = models.DateTimeField(db_index=True)
    # Generation stays fixed on refresh; replacement creates a new generation.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


class TimelineSourceMiss(models.Model):
    """A message reference the timeline decision task searched for and did not find.

    ``watermark`` is the newest ``SessionItem`` id the search covered, between ``floor`` and
    ``ceiling`` (source lines), in the session's source scope. A later search, even after a
    restart, reads only newer items: a reference absent up to ``watermark`` stays absent there.

    ``found_line`` set: the reference was found at that line, in a group the timeline can never
    publish (no user or assistant message, no API message id a later line could extend). It is
    not searched again.
    """

    session_id = models.CharField(max_length=255)
    ref = models.CharField(max_length=600)  # ``kind:native_id:turn_id``
    floor = models.PositiveIntegerField()
    ceiling = models.PositiveIntegerField(null=True)
    watermark = models.BigIntegerField()
    found_line = models.PositiveIntegerField(null=True)
    storage_incarnation = models.CharField(max_length=36, null=True)
    history_epoch = models.PositiveIntegerField(null=True)
    recorded_at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["session_id", "ref"], name="uniq_timeline_source_miss")]


class StatisticsQueueEntry(models.Model):
    """Durable root invalidation; repeated roots retain distinct commit boundaries."""

    id = models.BigAutoField(primary_key=True)
    root_session_id = models.CharField(max_length=255)
    force_cost_session_ids = models.JSONField(default=list, null=True)
    # The daily activity keys ``[project_id, provider, "YYYY-MM-DD", [session ids]]`` this change can
    # affect, each with the sessions whose cost items changed that day (an entry without the session
    # list, the form of earlier versions, reads that day's costs in full), or null: every day of the
    # root's tree is recalculated.
    daily_keys = models.JSONField(null=True)
    former_project_ids = models.JSONField(null=True)


class TimelineKind(models.TextChoices):
    """Closed set of timeline event kinds, named ``subject.verb`` (timeline design §4).

    Intervals use ``<subject>.started`` / ``<subject>.ended``; point facts use
    ``<subject>.<past participle>``.
    """

    SESSION_CREATED = "session.created", "Session created"
    TITLE_CHANGED = "title.changed", "Title changed"
    SETTINGS_CHANGED = "settings.changed", "Settings changed"
    PROCESS_STARTED = "process.started", "Process started"
    PROCESS_ENDED = "process.ended", "Process ended"
    USER_MESSAGE_SENT = "user_message.sent", "User message sent"
    ASSISTANT_MESSAGE_SENT = "assistant_message.sent", "Assistant message sent"
    TURN_STARTED = "turn.started", "Turn started"
    TURN_ENDED = "turn.ended", "Turn ended"
    # A non-message cause opened a turn (spec 2026-11-27-timeline-turn-triggers).
    TURN_TRIGGER_RECEIVED = "turn_trigger.received", "Turn trigger received"
    COMPACTION_REQUESTED = "compaction.requested", "Compaction requested"
    COMPACTION_COMPLETED = "compaction.completed", "Compaction completed"
    AWAITING_INPUT_STARTED = "awaiting_input.started", "Awaiting input started"
    AWAITING_INPUT_ENDED = "awaiting_input.ended", "Awaiting input ended"
    ARCHIVED_STARTED = "archived.started", "Archived started"
    ARCHIVED_ENDED = "archived.ended", "Archived ended"
    HIDDEN_STARTED = "hidden.started", "Hidden started"
    HIDDEN_ENDED = "hidden.ended", "Hidden ended"
    MUTED_STARTED = "muted.started", "Muted started"
    MUTED_ENDED = "muted.ended", "Muted ended"
    TREE_DETACHED_STARTED = "tree_detached.started", "Tree detached started"
    TREE_DETACHED_ENDED = "tree_detached.ended", "Tree detached ended"
    PINNED_STARTED = "pinned.started", "Pinned started"
    PINNED_ENDED = "pinned.ended", "Pinned ended"
    WORKFLOW_STARTED = "workflow.started", "Workflow started"
    WORKFLOW_ENDED = "workflow.ended", "Workflow ended"
    BACKEND_STARTED = "backend.started", "Backend started"
    BACKEND_ENDED = "backend.ended", "Backend ended"
    # Peer messaging (spec 2026-11-20-timeline-peer-events).
    PEER_REQUEST_RECEIVED = "peer_request.received", "Peer request received"
    PEER_REQUEST_SENT = "peer_request.sent", "Peer request sent"
    PEER_REQUEST_VERIFIED = "peer_request.verified", "Peer request verified"
    PEER_REQUEST_REFUSED = "peer_request.refused", "Peer request refused"
    PEER_REQUEST_CANCELLED = "peer_request.cancelled", "Peer request cancelled"
    PEER_ACCEPTED = "peer.accepted", "Peer accepted"
    PEER_REVOKED = "peer.revoked", "Peer revoked"
    PEER_BROKEN = "peer.broken", "Peer broken"
    PEER_RENAMED = "peer.renamed", "Peer renamed"
    PEER_MESSAGE_RECEIVED = "peer_message.received", "Peer message received"
    PEER_MESSAGE_DELIVERED = "peer_message.delivered", "Peer message delivered"
    PEER_MESSAGE_DONE = "peer_message.done", "Peer message done"
    PEER_MESSAGE_REFUSED = "peer_message.refused", "Peer message refused"
    PEER_MESSAGE_SESSION_LINKED = "peer_message.session_linked", "Peer message session linked"
    PEER_MESSAGE_PROJECT_CHANGED = "peer_message.project_changed", "Peer message project changed"
    SESSION_PROJECT_CHANGED = "session.project_changed", "Session project changed"
    PEER_MESSAGE_SENT = "peer_message.sent", "Peer message sent"
    PEER_MESSAGE_FAILED = "peer_message.failed", "Peer message failed"
    PEER_MESSAGE_RESOLVED = "peer_message.resolved", "Peer message resolved"


class TimelinePrecision(models.TextChoices):
    """How much to trust ``TimelineEvent.occurred_at``."""

    EXACT = "exact", "Observed live"
    DERIVED = "derived", "Derived from a timestamped datum"
    ESTIMATED = "estimated", "Inferred, see data.upper_bound"


class TimelineActor(models.TextChoices):
    """Who caused a timeline event."""

    USER = "user", "User"
    AGENT = "agent", "Agent"
    SYSTEM = "system", "System"
    EXTERNAL = "external", "External"


class TimelineEvent(models.Model):
    """One append-only fact about a session (or about the backend instance).

    ``session_id`` is a plain CharField (like :class:`ProcessRun`): the Session
    row may not exist yet when the first process event is written, and rows must
    survive a purge. ``NULL`` ``session_id`` and ``project`` mean an instance
    event (``backend.*``). Design: ``docs/plans/2026-10-13-session-timeline-design.md``.
    """

    session_id = models.CharField(max_length=200, null=True, blank=True)
    project = models.ForeignKey(
        Project, null=True, blank=True, on_delete=models.PROTECT, related_name="timeline_events",
    )
    kind = models.CharField(max_length=40, choices=TimelineKind.choices)
    occurred_at = models.DateTimeField()
    recorded_at = models.DateTimeField(auto_now_add=True)
    precision = models.CharField(max_length=10, choices=TimelinePrecision.choices, default=TimelinePrecision.EXACT)
    actor = models.CharField(max_length=10, choices=TimelineActor.choices)
    # Origin of the request that caused the event (design 2026-10-14-timeline-actor-origin). All NULL for
    # an automatic or not-request-caused event and for every row written before this change. Plain
    # columns: ``actor_ref`` is not a foreign key (the referenced token or connection may be deleted),
    # ``actor_name`` is a snapshot. The widths mirror ``twicc.request_origin``; a test pins them.
    via = models.CharField(max_length=20, null=True, blank=True)
    actor_ref = models.CharField(max_length=255, null=True, blank=True)
    actor_name = models.CharField(max_length=80, null=True, blank=True)
    # Provider of the session (``Provider`` value), filled by the recording service
    # (``resolve_provider``). NULL for an instance event and for a row whose session no source could name.
    # Design: ``docs/plans/2026-10-15-timeline-display-design.md`` section 8.
    provider = models.CharField(max_length=50, null=True, blank=True)
    reason = models.CharField(max_length=30, blank=True, default="")
    caused_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="effects")
    data = models.JSONField(default=dict, blank=True)
    dedupe_key = models.CharField(max_length=100, null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["session_id", "occurred_at", "id"], name="idx_timeline_session"),
            models.Index(fields=["project", "occurred_at", "id"], name="idx_timeline_project"),
            models.Index(fields=["kind", "occurred_at"], name="idx_timeline_kind"),
            # The kind-driven page of a family filter in a project scope (``timeline_feed._page_walks``; timeline
            # feed performance spec 2026-11-21, section 3.4): it seeks each (kind, project) pair and stops each walk
            # at the page limit. The column order is a contract (spec section 1.2): never ``project`` first. A
            # project-first index makes today's ``project_id IN (...) AND +kind IN (...)`` plans switch to it and sort
            # every row of each project (0.60 -> 30.85 ms); kind first, no query without a kind can use it. Cost:
            # +0.03 ms per insert, about 65 bytes per row.
            models.Index(fields=["kind", "project", "occurred_at"], name="idx_timeline_kind_project"),
            models.Index(fields=["session_id", "kind"], name="idx_timeline_session_kind"),
            # The display feed (design 2026-10-15, section 8): the global feed and the provider filter.
            models.Index(fields=["occurred_at", "id"], name="idx_timeline_occurred"),
            models.Index(fields=["provider", "occurred_at", "id"], name="idx_timeline_provider"),
            # The external authors ("External MCP", "Peer"; design 2026-10-26-timeline-filters, section 7; peer events
            # spec, section 9.2): rows so rare that an ordered walk of any other index reads the whole scope. One
            # partial index for every external author with a known path: ``via IS NOT NULL`` leaves out the user
            # messages and compaction requests seen in a session file without a TwiCC send (``external`` with no
            # ``via``), which can be many. A query ``actor = 'external' AND via = '<path>'`` implies the condition, so
            # SQLite uses it. ``via`` leads (timeline feed performance spec 2026-11-21, section 3.4): the query
            # compares a plain ``via``, so it seeks its own path and walks it in ``(occurred_at, id)`` order, and an
            # author with no row reads nothing, not every external row of the other paths. Same rows as before (only
            # the external rows with a known path). Partial: no cost for the other rows.
            models.Index(
                fields=["via", "occurred_at", "id"], condition=models.Q(actor="external", via__isnull=False),
                name="idx_timeline_external",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["session_id", "dedupe_key"],
                condition=models.Q(dedupe_key__isnull=False),
                name="uniq_timeline_dedupe",
            ),
        ]
