"""Daily telemetry snapshot, derived from the DB at send time (design §3/§5.2).

Counters, booleans, enums, buckets and coarse metadata — never content,
titles, paths, or client identifiers. The configured OpenRouter TTS model
is explicitly sent verbatim. Sync code: run it in a thread from the task.
"""

from __future__ import annotations

import platform
import sys
from datetime import date, datetime, time, timedelta, UTC
from decimal import Decimal
from functools import cache

from django.conf import settings
from django.db.models import Sum

from twicc.core.models import (
    ArtifactBookmark,
    DailyActivity,
    McpConnection,
    McpOperation,
    Peer,
    PeerMessage,
    PeerState,
    Project,
    Session,
    SessionCron,
    SessionType,
    Share,
    Workflow,
)
from twicc.core.services.peer_messages import PEER_MESSAGE_AUTHORS
from twicc.core.services.peer_tokens import peer_base_url
from twicc.core.services.public_origin import usable_public_origin
from twicc.homes import ARTIFACTS_BOARD_HOME_ID, OFFICIAL_HOME_IDS, WIDGET_MODULE_TYPE, read_homes_config, resolve_default_home_id
from twicc.layouts import read_layouts
from twicc.message_snippets import read_message_snippets_config
from twicc.mcp.oauth.config import base_url as external_mcp_base_url
from twicc.providers.helpers import get_provider_helpers
from twicc.providers.state import get_enabled_providers
from twicc.synced_settings import read_synced_settings
from twicc.telemetry.install_method import detect_install_method
from twicc.telemetry.state import MAX_DAY_ENTRIES
from twicc.telemetry.activity import METRICS, client_payload
from twicc.telemetry.configuration import build_configuration_block
from twicc.terminal_config import read_terminal_config
from twicc.workspaces import read_workspaces

SCHEMA_VERSION = 1

USAGE_BUCKETS = ((0, '0'), (2, '1'), (6, '2-5'), (21, '6-20'),
                 (51, '21-50'), (101, '51-100'), (None, '101+'))

# Buckets are part of the public schema (the collector's transparency page
# lists the exact edges) — do not change edges without a schema bump.
#
# (upper_bound_exclusive, label); None = catch-all, always last.
COST_BUCKETS: tuple[tuple[int | None, str], ...] = (
    (0, "0"),
    (1, "<1"),
    (10, "1-10"),
    (50, "10-50"),
    (100, "50-100"),
    (250, "100-250"),
    (500, "250-500"),
    (1000, "500-1000"),
    (None, "1000+"),
)
# Integer counts: upper bound EXCLUSIVE, so 1 -> "1", 5 -> "2-5", 20 -> "6-20".
WORKSPACE_BUCKETS: tuple[tuple[int | None, str], ...] = (
    (0, "0"),
    (2, "1"),
    (6, "2-5"),
    (21, "6-20"),
    (None, "21+"),
)
PROJECT_BUCKETS: tuple[tuple[int | None, str], ...] = (
    (0, "0"),
    (2, "1"),
    (6, "2-5"),
    (21, "6-20"),
    (51, "21-50"),
    (101, "51-100"),
    (None, "101+"),
)
# People have few homes: the small counts stay apart.
HOME_BUCKETS: tuple[tuple[int | None, str], ...] = (
    (0, "0"),
    (2, "1"),
    (3, "2"),
    (4, "3"),
    (6, "4-5"),
    (11, "6-10"),
    (None, "11+"),
)
WIDGET_BUCKETS: tuple[tuple[int | None, str], ...] = (
    (0, "0"),
    (2, "1"),
    (4, "2-3"),
    (6, "4-5"),
    (11, "6-10"),
    (21, "11-20"),
    (51, "21-50"),
    (101, "51-100"),
    (None, "101+"),
)
PRESENCE_BUCKETS: tuple[tuple[int | None, str], ...] = (
    (0, "0"),
    (30, "<30"),
    (120, "30-120"),
    (360, "120-360"),
    (720, "360-720"),
    (None, "720+"),
)

# External MCP calls are reported per family, not per tool: the surface is 73
# tools over 29 registry roots, which no daily block can carry readably, and
# the family is what maps to a development decision — do they only read, do
# they really drive agents, do they organise, publish, or relay to peers.
#
# Keys are RPC registry roots (the tool name is the root plus a subcommand),
# so classifying is a one-line edit. `test_every_mcp_root_has_a_telemetry_group`
# fails as soon as a new command adds an unclassified root, which is what keeps
# the "other" catch-all empty instead of silently swallowing new surface.
MCP_TOOL_GROUPS: dict[str, str] = {
    # Consulting TwiCC from the outside.
    "session": "read",
    "sessions": "read",
    "project": "read",
    "projects": "read",
    "workspace": "read",
    "workspaces": "read",
    "topology": "read",
    "search": "read",
    "timeline": "read",
    "status": "read",
    "info": "read",
    "usage": "read",
    "whoami": "read",
    # Driving agents — the promise of the external surface.
    "create-session": "drive",
    "send-message": "drive",
    "send-messages": "drive",
    # Organising what already exists.
    "update-session": "manage",
    "update-sessions": "manage",
    "update-project": "manage",
    "update-workspace": "manage",
    "create-project": "manage",
    "create-workspace": "manage",
    "delete-workspace": "manage",
    # Publishing (public links and the artifacts they point at).
    "share": "publish",
    "artifacts": "publish",
    # Cross-instance messaging.
    "peers": "peer",
    "peer-send": "peer",
    "peer-message": "peer",
    "peer-retry": "peer",
}


@cache
def mcp_group_by_tool() -> dict[str, str]:
    """MCP tool name -> telemetry group, derived from the RPC registry.

    Imported lazily: the registry walks the whole Click tree, and telemetry
    must not pay for that at import time.
    """
    from twicc.mcp.tools import build_mcp_registry, tool_name_for

    return {
        tool_name_for(path): MCP_TOOL_GROUPS.get(path.split("/")[0], "other")
        for path in build_mcp_registry()
    }


def bucket(value: int | Decimal, edges: tuple[tuple[int | None, str], ...]) -> str:
    """Map ``value`` to the label of its bucket.

    Edges are upper bounds, exclusive, in ascending order, ``None`` marking
    the catch-all last bucket. The very first (zero) edge is the sole
    exception and uses ``<=`` so a value of exactly 0 lands in the "0"
    bucket instead of falling through to the next one.
    """
    for upper, label in edges:
        if upper is None:
            return label
        if upper == 0:
            if value <= upper:
                return label
            continue
        if value < upper:
            return label
    return edges[-1][1]


def model_family_version(
    provider: str, selected_model: str | None, raw_model: str | None = None
) -> tuple[str, str]:
    """Resolve a session's model to its ``(family, version)`` couple
    (e.g. ``("opus", "4.8")``) — versions of one family are distinct signals
    and must never be mixed.

    ``selected_model`` is the agent-settings alias, only present on sessions
    created through TwiCC. Sessions merely synced from the provider's files
    (external CLI runs, benchmarks, ...) have it NULL but usually carry
    ``raw_model`` — ``Session.model``, the last SDK model id seen in the JSONL
    (e.g. ``"claude-opus-4-8"``). Anything unresolvable collapses to
    ``("unknown", "unknown")``.
    """
    try:
        helpers = get_provider_helpers(provider)
    except Exception:
        return ("unknown", "unknown")
    for identifier in (selected_model, raw_model):
        if not identifier:
            continue
        try:
            mv = helpers.find_model(identifier)
        except Exception:
            continue
        if not mv:
            # find_model resolves alias forms; raw SDK ids need a full-name
            # match (some provider overrides don't fall back to it themselves).
            mv = next((c for c in helpers.MODEL_VERSIONS if c.full_name == identifier), None)
        if mv:
            return (mv.model, mv.version)
    return ("unknown", "unknown")


def count_grouped_entries(entries: list) -> int:
    """Count saved snippets or combos, excluding their group containers."""
    if not isinstance(entries, list):
        return 0
    count = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") == "group":
            count += count_grouped_entries(entry.get("items", []))
        else:
            count += 1
    return count


def count_scoped_snippets(config: dict) -> int:
    """Count each stored entry once, rather than its appearances across views."""
    scopes = config.get("snippets", {}) if isinstance(config, dict) else {}
    if not isinstance(scopes, dict):
        return 0
    return sum(count_grouped_entries(entries) for entries in scopes.values())


def build_homes_block(config: dict) -> dict:
    """Homes and artifact widgets, from the sanitized ``homes.json``: no id, name or module.

    The default home is the one the home page opens (official kind, or ``custom``).
    A widget is its ``(bookmarkId, path)`` target, counted once over every stored
    home and the artifacts board. The frontend drops the widgets of a deleted
    bookmark only at its next write to that home, so a target counts only while
    its bookmark exists.
    """
    default_home = resolve_default_home_id(config)
    targets = {
        (module["widget"]["bookmarkId"], module["widget"]["path"])
        for home in config["homes"]
        for module in home["modules"]
        if module["type"] == WIDGET_MODULE_TYPE
    }
    widgets = 0
    if targets:
        existing = set(ArtifactBookmark.objects.filter(
            id__in={bookmark_id for bookmark_id, _ in targets},
        ).values_list("id", flat=True))
        widgets = sum(1 for bookmark_id, _ in targets if bookmark_id in existing)
    return {
        "default_home": default_home if default_home in OFFICIAL_HOME_IDS else "custom",
        "custom_homes_bucket": bucket(
            sum(1 for home in config["homes"] if home["id"] != ARTIFACTS_BOARD_HOME_ID), HOME_BUCKETS,
        ),
        "placed_widgets_bucket": bucket(widgets, WIDGET_BUCKETS),
    }


def build_instance_block() -> dict:
    workspaces = read_workspaces().get("workspaces", [])
    preferences = read_synced_settings()
    terminal = read_terminal_config()
    layouts = read_layouts().get("layouts", [])
    targets = preferences.get("externalNotificationTargets", [])
    return {
        **build_configuration_block(preferences, layouts),
        **build_homes_block(read_homes_config()),
        "twicc_version": settings.APP_VERSION,
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "os": {"win32": "windows"}.get(sys.platform, sys.platform),
        "arch": platform.machine(),
        "providers": sorted(p.value for p in get_enabled_providers()),
        "install": detect_install_method(),
        "projects_bucket": bucket(Project.objects.count(), PROJECT_BUCKETS),
        "workspaces_bucket": bucket(len(workspaces), WORKSPACE_BUCKETS),
        "remote_access": bool(settings.TWICC_PASSWORD_HASH),
        # Configuration snapshots only: no new activity counters or content.
        "message_snippets_bucket": bucket(count_scoped_snippets(read_message_snippets_config()), WORKSPACE_BUCKETS),
        "terminal_snippets_bucket": bucket(count_scoped_snippets(terminal), WORKSPACE_BUCKETS),
        "terminal_combos_bucket": bucket(count_grouped_entries(terminal.get("combos", [])), WORKSPACE_BUCKETS),
        "saved_layouts_bucket": bucket(len(layouts), WORKSPACE_BUCKETS),
        "external_notifications_bucket": bucket(
            sum(1 for target in targets if isinstance(target, dict) and target.get("enabled") is True),
            WORKSPACE_BUCKETS,
        ),
        "sharing_configured": bool(usable_public_origin(preferences.get("shareBaseUrl"))),
        "title_generation_enabled": preferences.get("titleGenerationEnabled", True) is True,
        "title_auto_apply": preferences.get("titleAutoApply", True) is True,
        "title_auto_update": preferences.get("titleAutoUpdate", True) is True,
        # Peer messaging adoption, in two steps: an empty `peerBaseUrl` keeps
        # the whole feature off, so the boolean is the configuration gate and
        # the bucket the scale actually reached. Only ACTIVE relationships
        # count — pending, broken and revoked ones are not usage.
        "peer_messaging": bool(peer_base_url()),
        "peers_active_bucket": bucket(
            Peer.objects.filter(state=PeerState.ACTIVE).count(), WORKSPACE_BUCKETS
        ),
        # External MCP adoption, same two steps. `base_url()` is the honest
        # gate: it returns "" unless the whole surface is really live (MCP not
        # killed, a password set, the setting on, a valid dedicated HTTPS
        # origin), so a half-configured instance is not counted as adoption.
        # Only connections that completed the OAuth exchange and are not
        # revoked count — an approved-but-never-established grant is not usage.
        "external_mcp": bool(external_mcp_base_url()),
        "mcp_connections_bucket": bucket(
            McpConnection.objects.filter(
                established_at__isnull=False, revoked_at__isnull=True
            ).count(),
            WORKSPACE_BUCKETS,
        ),
    }


def build_day_block(day: date, day_state: dict, *, include_usage: bool = False,
                    include_homes_usage: bool = False) -> dict:
    start = datetime.combine(day, time.min, tzinfo=UTC)
    end = start + timedelta(days=1)

    # Nested counts: provider -> model family -> version -> effort -> count.
    # Each level is a real dimension (no composite string keys to re-parse
    # downstream — family names contain dashes and versions dots, so a flat
    # key would be ambiguous), versions of one family are never mixed, and
    # aggregating at any level is a subtree walk. A missing effort (external
    # sessions, providers without the field) reads "unknown", mirroring the
    # ("unknown", "unknown") model fallback.
    # Permission modes are provider-specific vocabularies (bypassPermissions
    # vs yolo, ...), so that breakdown is per provider too.
    sessions_by_model_effort: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    sessions_by_permission_mode: dict[str, dict[str, int]] = {}

    session_rows = Session.objects.filter(
        type=SessionType.SESSION, created_at__gte=start, created_at__lt=end,
    ).values_list("provider", "selected_model", "model", "effort", "permission_mode")

    for provider, selected_model, raw_model, effort, permission_mode in session_rows:
        family, version = model_family_version(provider, selected_model, raw_model)
        efforts = (
            sessions_by_model_effort.setdefault(provider, {}).setdefault(family, {}).setdefault(version, {})
        )
        effort_key = effort or "unknown"
        efforts[effort_key] = efforts.get(effort_key, 0) + 1
        if permission_mode:
            modes = sessions_by_permission_mode.setdefault(provider, {})
            modes[permission_mode] = modes.get(permission_mode, 0) + 1

    totals = DailyActivity.objects.filter(project__isnull=True, date=day).aggregate(
        messages=Sum("user_message_count"), cost=Sum("cost"),
    )
    messages_sent = totals["messages"] or 0
    total_cost = totals["cost"] or Decimal(0)

    subagents = Session.objects.filter(
        type=SessionType.SUBAGENT, created_at__gte=start, created_at__lt=end,
    ).count()
    sessions_spawned = Session.objects.filter(
        type=SessionType.SESSION, spawned_by__isnull=False, created_at__gte=start, created_at__lt=end,
    ).count()
    workflow_runs = Workflow.objects.filter(updated_at__gte=start, updated_at__lt=end).count()
    crons_created = SessionCron.objects.filter(created_at__gte=start, created_at__lt=end).count()
    shares_created = Share.objects.filter(created_at__gte=start, created_at__lt=end).count()
    bookmarks_created = ArtifactBookmark.objects.filter(created_at__gte=start, created_at__lt=end).count()

    # Peer messaging traffic: direction -> new/reply -> author. Three closed
    # vocabularies, so the counts stay sparse like sessions_by_model_effort —
    # an instance with no peer traffic sends {}. Direction is what makes the
    # fleet totals readable: one message is an "out" here and an "in" on the
    # other instance, which reports its own payload.
    # The author is a sender-declared hint, already whitelisted on receive;
    # re-clamping it here is the payload's own guarantee that no free-form
    # remote string can become a key (§3.3).
    peer_messages: dict[str, dict[str, dict[str, int]]] = {}
    peer_rows = PeerMessage.objects.filter(
        created_at__gte=start, created_at__lt=end,
    ).values_list("direction", "reply_to", "origin")

    for direction, reply_to, origin in peer_rows:
        author = origin.get("author") if isinstance(origin, dict) else None
        if author not in PEER_MESSAGE_AUTHORS:
            author = "unknown"
        authors = peer_messages.setdefault(direction, {}).setdefault("reply" if reply_to else "new", {})
        authors[author] = authors.get(author, 0) + 1

    # External MCP traffic, grouped (see MCP_TOOL_GROUPS). `McpOperation` holds
    # one row per external tool call for provenance, so this is a plain range
    # count — no instrumentation. Sparse like the peer counts: an instance with
    # no external client sends {}. A batch counts its children, not the batch.
    # Nothing but the group name reaches the payload: never the tool arguments,
    # the operation targets, or the connection name.
    mcp_calls_by_group: dict[str, int] = {}
    groups = mcp_group_by_tool()
    mcp_tools = McpOperation.objects.filter(
        created_at__gte=start, created_at__lt=end,
    ).values_list("tool", flat=True)

    for tool in mcp_tools:
        group = groups.get(tool, "other")
        mcp_calls_by_group[group] = mcp_calls_by_group.get(group, 0) + 1

    usage = {}
    if include_usage:
        usage = {f'{metric}_bucket': bucket(day_state.get('usage', {}).get(metric, 0), USAGE_BUCKETS)
                 for metric in sorted(METRICS)}
        usage.update(client_payload(day_state))
    if include_homes_usage:
        # Distinct homes shown that day: only the count of the salted digests leaves.
        usage["homes_viewed_bucket"] = bucket(len(day_state.get("homes", [])), HOME_BUCKETS)
    return {
        **usage,
        "date": day.isoformat(),
        "sessions_by_model_effort": sessions_by_model_effort,
        "sessions_by_permission_mode": sessions_by_permission_mode,
        "messages_sent": messages_sent,
        "subagents": subagents,
        "sessions_spawned": sessions_spawned,
        "workflow_runs": workflow_runs,
        "crons_created": crons_created,
        "shares_created": shares_created,
        "bookmarks_created": bookmarks_created,
        "peer_messages_by_direction_kind_author": peer_messages,
        "mcp_calls_by_group": mcp_calls_by_group,
        "cost_bucket": bucket(total_cost, COST_BUCKETS),
        "presence_bucket": bucket(day_state.get("presence_minutes", 0), PRESENCE_BUCKETS),
        "peak_agents": day_state.get("peak_agents", 0),
    }


def build_payload(state: dict) -> dict | None:
    """Payload for all complete UTC days after ``state["last_sent_date"]``.

    Returns ``None`` when there is no complete unsent day. Capped at the 30
    most recent days. The "days" list is sorted ascending by date —
    ``send_cycle()`` relies on ``days[-1]["date"]`` being the most recent day
    covered.
    """
    last_sent = date.fromisoformat(state["last_sent_date"])
    today = datetime.now(UTC).date()

    complete_days = []
    day = last_sent + timedelta(days=1)
    while day < today:
        complete_days.append(day)
        day += timedelta(days=1)
    if not complete_days:
        return None
    complete_days = complete_days[-MAX_DAY_ENTRIES:]

    day_states = state.get("days", {})
    def started_before(marker: str, day: date) -> bool:
        # A metric starts with the first complete UTC day after its marker:
        # older blocks omit it instead of reporting false zeros.
        return bool(state.get(marker) and day.isoformat() > state[marker])

    day_blocks = [build_day_block(d, day_states.get(d.isoformat(), {}),
                                  include_usage=started_before('usage_started_date', d),
                                  include_homes_usage=started_before('homes_usage_started_date', d))
                  for d in complete_days]

    return {
        "schema": SCHEMA_VERSION,
        "instance_id": state["instance_id"],
        "instance": build_instance_block(),
        "days": day_blocks,
    }
