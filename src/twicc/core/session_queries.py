"""Shared query/aggregation helpers over a session's items and tool-result links.

Both the owner REST views (``twicc.views``) and the public share views
(``twicc.share.session_views``) read the same underlying data; keeping the range
parsing, the tool-state aggregation and the subagent-link shaping here means the
two surfaces can never drift apart. Unlike ``core.serializers`` (pure, no DB),
the aggregation and slug-resolution helpers here run queries, so async callers
must wrap them in ``sync_to_async``.
"""

from __future__ import annotations


from typing import NamedTuple

import orjson

from django.db.models import Count, Max, Min, Q

from twicc.core.content_storage.readers import load_current
from twicc.core.enums import ItemKind, Provider

# The four aggregates that define a tool call's completion state, in SQL
# (``aggregate_tool_state`` aggregates one call with them). The live compute broadcast
# (``providers.compute_base``, through ``tool_state_of_rows``) and the ``tool-states``
# views, owner and share (through ``aggregate_tool_states``), compute the same values in
# Python from the rows they read: ``tests/test_tool_states_aggregate.py`` and
# ``tests/test_tool_result_link_fast_path.py`` check that the paths agree. ``Max`` on
# ``extra``/``error`` keeps the richest value regardless of arrival order (Codex emits
# several links per ``tool_use_id``).
TOOL_STATE_ANNOTATIONS = {
    "result_count": Count("id"),
    "completed_at": Max("tool_result_at"),
    "extra": Max("extra"),
    "error": Max("error"),
}


def ordinary_turns(normal, rows, high):
    """Annotate each row with the next user and the last assistant strictly
    between them. A candidate assistant is final if no later assistant exists.
    Keep the search independent of the requested page or line range.
    """
    from django.db.models import OuterRef, Subquery
    from django.db.models.functions import Coalesce

    following = normal.filter(kind=ItemKind.USER_MESSAGE, line_num__gt=OuterRef('line_num')).order_by('line_num')
    turns = rows.annotate(next_user=Coalesce(Subquery(following.values('line_num')[:1]), high + 1))
    visible = normal.filter(line_num__gt=OuterRef('line_num'), line_num__lt=OuterRef('next_user'))
    assistants = visible.filter(kind=ItemKind.ASSISTANT_MESSAGE).order_by('-line_num')
    return turns.annotate(last_assistant=Subquery(assistants.values('line_num')[:1])), visible


def _correlated_error_extra(extra: str | None, error_extra: str | None) -> str | None:
    """Keep the existing richest extra, with provenance from the selected error's row only."""
    if error_extra is None and (not extra or ("error_ui_message" not in extra and "\\u" not in extra)):
        # No selected error, and no provenance key in the extra (not even an
        # escaped one): nothing to rewrite, so the JSON is not decoded.
        return extra
    try:
        data = orjson.loads(extra) if extra else {}
    except orjson.JSONDecodeError:
        return extra
    if not isinstance(data, dict):
        return extra
    try:
        selected = orjson.loads(error_extra) if error_extra else {}
    except orjson.JSONDecodeError:
        selected = {}
    metadata = selected.get("error_ui_message") if isinstance(selected, dict) else None
    if metadata == data.get("error_ui_message"):
        return extra
    data.pop("error_ui_message", None)
    if metadata is not None:
        data["error_ui_message"] = metadata
    return orjson.dumps(data).decode() if data else None


def aggregate_tool_state(links_qs) -> dict:
    """Aggregate one live call, keeping error text and its provenance on the same source row."""
    aggregated = links_qs.aggregate(**TOOL_STATE_ANNOTATIONS)
    selected = None
    if aggregated["error"] is not None:
        selected = (links_qs.filter(error=aggregated["error"]).order_by("id")
                    .values_list("extra", flat=True).first())
    aggregated["extra"] = _correlated_error_extra(aggregated["extra"], selected)
    return aggregated


def tool_state_of_rows(rows) -> dict:
    """:func:`aggregate_tool_state` of one call, computed from its rows instead of in SQL.

    ``rows`` are the call's ``(tool_result_line_num, tool_result_at, error, extra, id)``, in any
    order, as the database returns them (``tool_result_at`` converted by Django). The same values
    as the SQL aggregates (see :func:`aggregate_tool_states`, which computes them the same way for
    every call), plus ``tool_result_line_nums``: the line of each row in ``(line, id)`` order.
    """
    result_count, completed_at, extra, selected = 0, None, None, None
    ordered = sorted(rows, key=lambda row: (row[0], row[4]))
    for _line_num, result_at, error, row_extra, row_id in ordered:
        result_count += 1
        if result_at is not None and (completed_at is None or result_at > completed_at):
            completed_at = result_at
        if row_extra is not None and (extra is None or row_extra > extra):
            extra = row_extra
        if error is not None and (selected is None or error > selected[0]
                                  or (error == selected[0] and row_id < selected[1])):
            selected = (error, row_id, row_extra)
    return {
        "result_count": result_count,
        "completed_at": completed_at,
        "error": selected[0] if selected else None,
        "extra": _correlated_error_extra(extra, selected[2] if selected else None),
        "tool_result_line_nums": tuple(row[0] for row in ordered),
    }


def message_items(session_id: str, message_id: str, *, below: int | None = None, through: int | None = None):
    """The items of one provider message (``SessionItem.message_id``) in one session, as a queryset.

    ``below`` keeps ``line_num < below``, ``through`` keeps ``line_num <= through``.
    TwiCC runs no ``ANALYZE``: without statistics, SQLite plans ``session_id`` and
    ``message_id`` with a ``line_num`` bound or order through ``(session_id, line_num)``,
    or breaks the tie between the single-column indexes toward ``session_id``, and
    reads the whole session or its prefix. Here ``session_id`` compares unindexed
    (``+session_id``): only the ``message_id`` index can serve, and a message has a
    few rows across all sessions. Never add a plain ``session_id`` comparison to the
    result: it would bring the session read back.
    """
    from django.db.models.lookups import Exact

    from twicc.core.models import SessionItem
    from twicc.core.query_hints import unindexed

    query = SessionItem.objects.filter(Exact(unindexed('session_id'), session_id), message_id=message_id)
    if below is not None:
        query = query.filter(line_num__lt=below)
    if through is not None:
        query = query.filter(line_num__lte=through)
    return query


def parse_line_ranges(raw_ranges) -> Q | None:
    """Parse repeated ``range`` query values into a combined OR ``Q`` on ``line_num``.

    Each value is one of ``N`` (exact line), ``lo:hi`` (inclusive), ``lo:`` (from
    ``lo`` onward) or ``:hi`` (up to ``hi``). Malformed values are skipped. Returns
    ``None`` when nothing valid was parsed — callers turn that into their own
    400 / error response.
    """
    combined = None
    for r in raw_ranges:
        try:
            if ":" not in r:
                cond = Q(line_num=int(r))
            else:
                lo_str, hi_str = r.split(":", 1)
                lo = int(lo_str) if lo_str else None
                hi = int(hi_str) if hi_str else None
                if lo is not None and hi is not None:
                    cond = Q(line_num__gte=lo, line_num__lte=hi)
                elif lo is not None:
                    cond = Q(line_num__gte=lo)
                elif hi is not None:
                    cond = Q(line_num__lte=hi)
                else:
                    continue  # both bounds empty = invalid
        except ValueError:
            continue
        combined = cond if combined is None else (combined | cond)
    return combined


def aggregate_tool_states(links_qs) -> dict:
    """Summarize a ``ToolResultLink`` queryset into the per-tool state payload the
    frontend consumes: ``{tool_use_id: {result_count, completed_at, error, extra,
    tool_result_line_nums}}``.

    ``links_qs`` may be the full session set (owner view) or a
    visibility/ceiling-restricted subset (share view); the aggregation is identical
    either way. A tool with multiple links (Codex ``apply_patch`` / MCP / exec chains)
    exposes every ``tool_result_line_num``, not just the max. Synchronous — async
    callers wrap it in ``sync_to_async``.

    One ordered read of the rows, aggregated here: the same values as
    ``TOOL_STATE_ANNOTATIONS`` (``Max`` of a string is the greatest string,
    UTF-8 byte order and code point order agree; ``tool_result_at`` is stored as
    Django's naive UTC text, ``YYYY-MM-DD HH:MM:SS`` with an optional
    ``.ffffff``, so its text order is its time order), in the ``GROUP BY`` order of
    ``tool_use_id``. A session holds thousands of rows: a second, grouped scan of
    them doubled the cost.
    """
    # tool_use_id -> [result_count, completed_at, extra, line_nums, selected error (error, row id, extra)].
    # A list, not a slots dataclass: measured about 25 % faster on this loop.
    states: dict[str, list] = {}
    for tool_use_id, line_num, result_at, error, extra, row_id in (
        links_qs.order_by("tool_result_line_num", "id").values_list(
            "tool_use_id", "tool_result_line_num", "tool_result_at", "error", "extra", "id",
        )
    ):
        state = states.get(tool_use_id)
        if state is None:
            state = states[tool_use_id] = [0, None, None, [], None]
        state[0] += 1
        if result_at is not None and (state[1] is None or result_at > state[1]):
            state[1] = result_at
        if extra is not None and (state[2] is None or extra > state[2]):
            state[2] = extra
        state[3].append(line_num)
        selected = state[4]
        if error is not None and (selected is None or error > selected[0]
                                  or (error == selected[0] and row_id < selected[1])):
            state[4] = (error, row_id, extra)
    result = {}
    for tool_use_id in sorted(states):
        result_count, completed_at, extra, line_nums, selected = states[tool_use_id]
        result[tool_use_id] = {
            "result_count": result_count,
            "completed_at": completed_at.isoformat() if completed_at else None,
            "error": selected[0] if selected else None,
            "extra": _correlated_error_extra(extra, selected[2] if selected else None),
            "tool_result_line_nums": line_nums,
        }
    return result


def tool_results_payload(session, line_num, tool_id, max_line=None) -> dict:
    """Resolve the tool_result content(s) for one ``tool_use`` into
    ``{"results": [...]}``.

    Finds the linked tool_result line(s) via ``ToolResultLink``, loads those items —
    optionally clamped to ``max_line`` so a frozen share snapshot never leaks a
    post-freeze result — and runs the provider's ``get_tool_results`` extractor.
    Shared by the owner ``tool_results`` view and the share equivalent. Runs queries;
    async callers wrap it in ``sync_to_async``.
    """
    from twicc.core.models import SessionItem, ToolResultLink
    from twicc.providers.helpers import get_provider_helpers

    link_lines = list(
        ToolResultLink.objects.filter(
            session=session, tool_use_line_num=line_num, tool_use_id=tool_id
        ).values_list("tool_result_line_num", flat=True)
    )
    if not link_lines:
        return {"results": []}
    qs = SessionItem.objects.filter(session=session, line_num__in=link_lines)
    if max_line is not None:
        qs = qs.filter(line_num__lte=max_line)
    items = list(qs.order_by("line_num"))
    load_current(items)
    results = get_provider_helpers(session.provider).get_tool_results(items, tool_id)
    return {"results": results}


def visible_tree_agent_ids(root_id, links, allowed_root_ids):
    """Expand snapshot-visible root spawns through launcher ownership, without a depth cap."""
    parents = {}
    for link in links:
        parents.setdefault(link.agent_id, set()).add(link.session_id)
    visibility = {}
    for agent_id in parents:
        if agent_id == root_id:
            continue
        path = []
        seen = set()
        node = agent_id
        allowed = False
        while node not in visibility and node not in seen:
            seen.add(node)
            path.append(node)
            owners = parents.get(node, set())
            if len(owners) != 1:
                break
            owner = next(iter(owners))
            if owner == root_id:
                allowed = node in allowed_root_ids
                break
            node = owner
        else:
            allowed = visibility.get(node, False)
        for node_id in path:
            visibility[node_id] = allowed
    return {agent_id for agent_id, allowed in visibility.items() if allowed and agent_id != root_id}



def tree_agent_links(root):
    """Read every launcher's links; flat parenthood includes cross-project agents."""
    from twicc.core.models import AgentLink, Session

    owners = Session.objects.filter(parent_session_id=root.id).values("id")
    return list(AgentLink.objects.filter(Q(session_id=root.id) | Q(session_id__in=owners)).exclude(agent_id=root.id).order_by("id"))


def frozen_tree_links(root, links, frozen_at_line):
    """Keep the tree links visible at a share's freeze, and return the visible agent ids.

    A root-owned link counts when its call line is at or before the freeze; a
    link owned by an agent counts when that agent is visible. The snapshot and
    the run model (``core.agent_runs``) share this one filter.
    """
    allowed = {link.agent_id for link in links
               if link.session_id == root.id and link.tool_use_line_num <= frozen_at_line}
    visible = visible_tree_agent_ids(root.id, links, allowed)
    links = [link for link in links if link.agent_id in visible and (
        (link.session_id in visible) if link.session_id != root.id
        else link.tool_use_line_num <= frozen_at_line
    )]
    return links, visible


class SpawnRef(NamedTuple):
    """The three fields :func:`spawn_display_names` needs of a link.

    ``AgentLink`` rows already have them; the watcher's live updates carry the
    same data under different names and wrap themselves in this.
    """

    session_id: str
    tool_use_line_num: int
    tool_use_id: str


def spawn_display_names(links, helpers) -> dict[tuple[str, str], str]:
    """Resolve every link's agent name from the call that spawned it.

    One query for the launchers' spawning items — the launcher may be the root
    or any agent below it, and its rows stay in the DB even after the provider
    prunes the transcript on disk — and one batched content read for all of
    them, so the cost does not grow with the number of links. Keyed by
    ``(owner session, tool_use id)``.
    """
    from twicc.core.models import SessionItem

    if not links:
        return {}
    # One condition per launcher (a handful), not per link (hundreds): the
    # same rows, without a huge OR tree to build and to plan.
    lines_by_owner: dict[str, set[int]] = {}
    for link in links:
        lines_by_owner.setdefault(link.session_id, set()).add(link.tool_use_line_num)
    condition = Q()
    for owner_id, lines in lines_by_owner.items():
        condition |= Q(session_id=owner_id, line_num__in=sorted(lines))
    items = {
        (item.session_id, item.line_num): item
        for item in SessionItem.objects.filter(condition).only("session_id", "line_num", "current_content")
    }
    load_current(list(items.values()))
    names = {}
    for link in links:
        item = items.get((link.session_id, link.tool_use_line_num))
        if item is None:
            continue
        name = helpers.get_spawn_display_name(item, link.tool_use_id)
        if name:
            names[(link.session_id, link.tool_use_id)] = name
    return names


def build_subagents_state(root, *, frozen_at_line=None, include_metrics=False, display_ceiling=None):
    """Build the shared owner/share tree payload: one entry per spawn link (design §7.2).

    Each entry carries its agent's run state (``core.agent_runs``) and the
    interactions targeting it that pass the tree rule. ``frozen_at_line``
    (frozen share) applies the link filter to links and interactions alike.
    ``display_ceiling`` (share only) drops the interactions whose call item
    is above it. ``include_metrics`` adds each agent's costs (total, own
    items, subagents), turns and context usage — owner surfaces only. A share
    link never carries them.
    """
    from twicc.core.agent_runs import agent_run_states
    from twicc.providers.helpers import get_provider_helpers

    links = tree_agent_links(root)
    visible = None
    frozen_links = None
    if frozen_at_line is not None:
        links, visible = frozen_links = frozen_tree_links(root, links, frozen_at_line)
    agent_ids = {link.agent_id for link in links}
    helpers = get_provider_helpers(root.provider)
    return serialize_agent_links(
        links,
        run_states=agent_run_states(
            root, agent_ids, frozen_at_line=frozen_at_line, frozen_links=frozen_links,
            live_tree_links=links if frozen_at_line is None else None,
        ),
        interactions=tree_interactions(
            root, agent_ids, frozen_at_line=frozen_at_line, visible=visible, display_ceiling=display_ceiling,
        ),
        root_session_id=root.id, include_metrics=include_metrics,
        display_names=spawn_display_names(links, helpers),
    )


def tree_interactions(root, agent_ids, *, frozen_at_line=None, visible=None, display_ceiling=None):
    """The interactions targeting ``agent_ids`` that pass the tree rule, grouped by target.

    Owned by the root or by a subagent of the tree (design §5.1), in one
    query. Frozen (``visible`` = the agents the link filter keeps): a
    root-owned interaction counts when its call line is at or before the
    freeze, one owned by a visible agent is kept, others are dropped; a kept
    root-owned run interaction decided after the freeze is listed with
    ``opens_run`` false (the predicate ``agent_run_states`` applies).
    """
    from twicc.core.agent_runs import deciding_line, opens_run_at_freeze, owner_filter
    from twicc.core.models import AgentInteraction, AgentInteractionKind, ToolResultLink

    if not agent_ids:
        return {}
    # Control calls only: a ``wake`` row is a turn the agent started itself, with no call and no card.
    rows = list(
        AgentInteraction.objects.filter(
            owner_filter(root.id), agent_id__in=agent_ids,
        ).exclude(kind=AgentInteractionKind.WAKE).order_by("session_id", "tool_use_line_num", "tool_use_id")
    )
    first_results = {}
    if frozen_at_line is not None:
        rows = [
            row for row in rows
            if (row.tool_use_line_num <= frozen_at_line if row.session_id == root.id else row.session_id in visible)
        ]
        root_runs = {row.tool_use_id for row in rows if row.session_id == root.id and row.opens_run}
        if root_runs:
            first_results = dict(
                ToolResultLink.objects.filter(session_id=root.id, tool_use_id__in=root_runs)
                .values("tool_use_id").annotate(line=Min("tool_result_line_num")).values_list("tool_use_id", "line")
            )
    if display_ceiling is not None and display_ceiling < 3:
        from twicc.share.display import visible_call_lines

        shown = visible_call_lines([(row.session_id, row.tool_use_line_num) for row in rows], display_ceiling)
        rows = [row for row in rows if (row.session_id, row.tool_use_line_num) in shown]
    is_codex = root.provider == Provider.CODEX
    grouped = {}
    for row in rows:
        decided_at = None
        if row.session_id == root.id:
            decided_at = deciding_line(row, first_results.get(row.tool_use_id), is_codex=is_codex)
        grouped.setdefault(row.agent_id, []).append({
            "owner_session_id": row.session_id,
            "tool_use_id": row.tool_use_id,
            "tool_use_line_num": row.tool_use_line_num,
            "kind": row.kind,
            "opens_run": opens_run_at_freeze(row, decided_at, root_id=root.id, frozen_at_line=frozen_at_line),
            "started_at": row.started_at.isoformat() if row.started_at else None,
        })
    return grouped


def serialize_agent_links(
    links, *, run_states=None, interactions=None, root_session_id=None,
    include_metrics=False, display_names=None,
) -> list[dict]:
    """Serialize links with their agent's run state and interactions (design §7.2).

    ``run_states`` maps an agent id to its ``AgentRunState``
    (``core.agent_runs.agent_run_states``); an agent absent from it reads
    as not running, with no runs. ``interactions`` maps an agent id to its
    serialized interactions (:func:`tree_interactions`). ``agent_stopped_at``
    (the agent's ``last_stopped_at``) is a display value only.

    ``include_metrics`` adds the agent's costs (total, own items, subagents),
    turns and context usage, read from the same row this already loads for the
    slug. Off by default: the share view builds the very same payload and must
    not expose them.
    """
    from twicc.core.agent_runs import UNKNOWN_STATE, serialize_runs
    from twicc.core.models import Session
    from twicc.providers.helpers import get_provider_helpers

    links = list(links)
    run_states = run_states or {}
    interactions = interactions or {}
    display_names = display_names or {}
    subagents = {
        row[0]: row[1:]
        for row in Session.objects.filter(id__in=[link.agent_id for link in links])
        .values_list(
            "id", "slug", "last_stopped_at", "total_cost", "self_cost", "subagents_cost",
            "user_message_count", "context_usage", "model", "provider",
        )
    }
    result = []
    for link in links:
        (
            slug, agent_stopped, total_cost, self_cost, subagents_cost, turns, context_usage, model, provider,
        ) = subagents.get(link.agent_id, (None, None, None, None, None, 0, None, None, None))
        state = run_states.get(link.agent_id, UNKNOWN_STATE)
        metrics = {} if not include_metrics else {
            "total_cost": float(total_cost) if total_cost is not None else None,
            # The agent's own items, and its whole subtree below it.
            "self_cost": float(self_cost) if self_cost is not None else None,
            "subagents_cost": float(subagents_cost) if subagents_cost is not None else None,
            "user_message_count": turns,
            "context_usage": context_usage,
        }
        result.append({
            **metrics,
            "agent_id": link.agent_id,
            "agent_slug": slug,
            # The agent's last used model, as the session header shows it. A plain
            # field (not an owner-only metric): the Orchestration tab displays it.
            "model": get_provider_helpers(provider).serialize_model(model) if model and provider else None,
            # What the launcher called this agent. Not sensitive — the spawn
            # card already shows it — so a share carries it too.
            "display_name": display_names.get((link.session_id, link.tool_use_id)),
            "owner_session_id": link.session_id,
            "root_session_id": root_session_id,
            "agent_stopped_at": agent_stopped.isoformat() if agent_stopped else None,
            "stopped_at": state.stopped_at.isoformat() if state.stopped_at else None,
            "tool_use_id": link.tool_use_id,
            "tool_use_line_num": link.tool_use_line_num,
            "is_background": link.is_background,
            "started_at": link.started_at.isoformat() if link.started_at else None,
            "running": state.running,
            "run_started_at": state.run_started_at.isoformat() if state.run_started_at else None,
            "run_background": state.run_background,
            "runs": serialize_runs(state),
            "interactions": interactions.get(link.agent_id, []),
        })
    return result
