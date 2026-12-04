"""The subagent run model: whether an agent runs, computed from its run evidence.

A **run** is a spawn (``AgentLink``) or an ``AgentInteraction`` with
``opens_run = true`` that passes the tree rule: a control call that resumed
the agent, or a turn a Claude subagent started in its own file (kind
``wake``: the CLI woke it because one of its own background tasks finished;
no call of the tree exists for that turn). :func:`agent_run_states` is the
only place that decides whether an agent runs; the stop step, the Codex live
process and the ``/subagents/`` snapshot all read its output. Design:
``docs/plans/2026-09-26-subagent-runs-and-control-tools-design.md`` §5.1
(tree rule), §5.4 (runs, close rules, ``frozen_at_line``, ``exclude``) and
§5.5 (explicit stops).

The reads are bounded by the requested ``agent_ids`` (a tree reaches hundreds
of links and 15 000+ ``ToolResultLink`` rows on the root), never by the whole
tree — except on the frozen path (share snapshots), which needs every link of
the tree to know which owners were visible at the freeze.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import TYPE_CHECKING, NamedTuple

from django.db.models import Max, Q, QuerySet

from twicc.core.enums import Provider

if TYPE_CHECKING:
    from twicc.core.models import AgentLink, Session
    from twicc.providers.compute_base import AgentStoppedUpdate

# The end of a turn a Claude subagent started in its own file (a ``wake``
# interaction that opens a run). Its other turn ends (status ``turn_end``)
# are boundaries only and close nothing: see
# ``providers/claude_code/agent_runs.py``.
WAKE_TURN_END_STATUS = "wake_turn_end"

# Agent-level end statuses read by rule 5 (``tool_use_id == ""``): the Codex
# child's own turn end, the Claude child's user-interrupt marker (§5.2) and
# the end of a turn a Claude child started itself.
AGENT_LEVEL_END_STATUSES = frozenset({"turn_complete", "interrupted", WAKE_TURN_END_STATUS})


class RunInfo(NamedTuple):
    """One run of an agent: a spawn, or an interaction that opened a run."""

    owner_session_id: str
    tool_use_id: str
    started_at: datetime | None
    open: bool
    closed_at: datetime | None
    background: bool  # spawn: link.is_background; interaction run: True


class AgentRunState(NamedTuple):
    """Whether one agent runs, and the runs that decide it (design §5.4)."""

    known: bool  # at least one run (spawn link or run interaction)
    running: bool
    run_started_at: datetime | None  # newest open run; None when not running
    run_background: bool | None  # newest open run; None when not running
    stopped_at: datetime | None  # max non-null closed_at over closed runs
    runs: tuple[RunInfo, ...]  # sorted by (started_at, nulls first), owner, tool_use_id


class RunStateExclude(NamedTuple):
    """Rows the stop step's "before" call treats as absent (design §5.4 ``exclude``).

    Runs and stop records are identified by their natural key ``(owner
    session id, tool_use_id)``; evidence rows by their primary key.
    """

    # (owner session id, tool_use_id) of AgentLink rows CREATED in the batch
    agent_links: frozenset[tuple[str, str]] = frozenset()
    # (session id, tool_use_id): created, or opens_run turned true, in the batch
    run_interactions: frozenset[tuple[str, str]] = frozenset()
    # stop interactions that became stop records in the batch
    stop_records: frozenset[tuple[str, str]] = frozenset()
    tool_result_link_ids: frozenset[int] = frozenset()
    # transcript rows written in the batch, and a ui row
    run_end_ids: frozenset[int] = frozenset()


NO_EXCLUDE = RunStateExclude()

UNKNOWN_STATE = AgentRunState(
    known=False, running=False, run_started_at=None, run_background=None, stopped_at=None, runs=(),
)


class _Run(NamedTuple):
    """A run candidate with the facts the close rules need."""

    owner_session_id: str
    tool_use_id: str
    started_at: datetime | None
    background: bool
    required: int  # rule 1 result count
    is_interaction: bool
    opening_line: int | None  # rule 2 tie-break; None for a spawn


class _Stop(NamedTuple):
    """An explicit stop record (design §5.5)."""

    owner_session_id: str
    at: datetime | None
    first_line: int | None  # first non-error result line; None for a ui row
    is_interaction: bool


class _Result(NamedTuple):
    line: int
    at: datetime | None
    error: str | None


def owner_filter(root_id: str) -> Q:
    """Owned by the root or by a session whose parent is the root (the tree rule's owner scope, design §5.1).

    The one owner scope of the run state and of the snapshot's ``interactions``.
    """
    return Q(session_id=root_id) | Q(session__parent_session_id=root_id)


def tree_links_to(root_id: str, agent_ids: Iterable[str]) -> QuerySet[AgentLink]:
    """The ``AgentLink`` rows of the root's tree that spawn one of ``agent_ids`` (the tree rule's target scope).

    Owned inside the tree (:func:`owner_filter`), never targeting the root.
    An interaction counts only when its target has such a link (design §5.1).
    """
    from twicc.core.models import AgentLink

    return AgentLink.objects.filter(owner_filter(root_id), agent_id__in=agent_ids).exclude(agent_id=root_id)


def _frozen_links(root: Session, frozen_at_line: int) -> tuple[list, set[str]]:
    """The tree's links visible at the freeze, and the visible agent ids (the snapshot's filter)."""
    from twicc.core.session_queries import frozen_tree_links, tree_agent_links

    return frozen_tree_links(root, tree_agent_links(root), frozen_at_line)


def _freeze_time(root: Session, frozen_at_line: int) -> datetime | None:
    """Newest non-null item timestamp of the root at or before the frozen line."""
    from twicc.core.models import SessionItem

    return SessionItem.objects.filter(
        session_id=root.id, line_num__lte=frozen_at_line, timestamp__isnull=False,
    ).aggregate(at=Max("timestamp"))["at"]


def _result_count_close(results: list[_Result], required: int) -> tuple[bool, datetime | None]:
    """Rule 1: closed when the number of distinct ``tool_result_at`` values reaches ``required``.

    Compaction copies a result with its original timestamp, so rows are never
    counted, values are. The close time is the ``required``-th smallest
    distinct non-null timestamp (``None`` when the count is reached only
    through a null value).
    """
    values = {result.at for result in results}
    if len(values) < required:
        return False, None
    timed = sorted(value for value in values if value is not None)
    return True, timed[required - 1] if len(timed) >= required else None


def _stop_closes(stop: _Stop, run: _Run) -> bool:
    """Rule 2, with its same-time line-order tie-break (§5.4 rule 2, §5.5)."""
    if run.started_at is None:
        return True
    if stop.at is None:
        return False
    if stop.at > run.started_at:
        return True
    if stop.at < run.started_at:
        return False
    # Same time: line order decides only between an interaction stop and an
    # interaction run in the same owner file.
    keeps_open = (
        stop.is_interaction and run.is_interaction
        and stop.owner_session_id == run.owner_session_id
        and stop.first_line is not None and run.opening_line is not None
        and stop.first_line < run.opening_line
    )
    return not keeps_open


def deciding_line(interaction, first_result_line: int | None, *, is_codex: bool) -> int | None:
    """The line that decided an interaction's ``opens_run`` (design §5.4).

    Codex: its ``event_line_num`` (the ``interacted`` line). Claude: the
    call's first ``ToolResultLink`` line in the owner file, given by the
    caller (``None`` when the call has no result).
    """
    return interaction.event_line_num if is_codex else first_result_line


def opens_run_at_freeze(interaction, decided_at: int | None, *, root_id: str, frozen_at_line: int | None) -> bool:
    """Whether an interaction opens a run as a share frozen at ``frozen_at_line`` sees it (design §5.4, §7.2).

    A root-owned run interaction opens a run only when its call line and
    the line that decided ``opens_run`` (``decided_at``, from
    :func:`deciding_line`) are both at or before the freeze. Interactions
    owned by an agent, and every interaction when nothing is frozen, keep
    their stored ``opens_run``. The one predicate of :func:`agent_run_states`
    and the snapshot's ``interactions``, so the list and the state agree.
    """
    if not interaction.opens_run:
        return False
    if frozen_at_line is None or interaction.session_id != root_id:
        return True
    return (
        interaction.tool_use_line_num <= frozen_at_line
        and decided_at is not None and decided_at <= frozen_at_line
    )


def _sort_key(run: RunInfo):
    return (run.started_at is not None, run.started_at or datetime.min, run.owner_session_id, run.tool_use_id)


def agent_run_states(
    root: Session,
    agent_ids: Iterable[str],
    frozen_at_line: int | None = None,
    exclude: RunStateExclude | None = None,
    *,
    frozen_links: tuple[list, set[str]] | None = None,
    live_tree_links: list[AgentLink] | None = None,
) -> dict[str, AgentRunState]:
    """Compute the run state of each requested agent of ``root``'s tree.

    Returns an entry for every requested id; an id with no run (a shell
    ``task_id``, ``"main"``, a Monitor id, the root itself) is ``known=False``.
    ``frozen_at_line`` limits the root's evidence and runs to a share's freeze;
    ``exclude`` (stop step only) treats this batch's rows as absent.
    ``frozen_links`` (snapshot only) is the ``(links, visible)`` pair the
    caller already built with ``frozen_tree_links`` for the same freeze, so
    the tree links are read once; omitted, the frozen path reads them.
    ``live_tree_links`` (snapshot only, not frozen) is the same for the live path:
    every link of the tree (``session_queries.tree_agent_links``), already read
    by the caller.
    """
    from twicc.core.models import (
        AgentInteraction,
        AgentInteractionKind,
        AgentRunEnd,
        AgentRunEndSource,
        ToolResultLink,
    )

    agent_ids = set(agent_ids)
    states = dict.fromkeys(agent_ids, UNKNOWN_STATE)
    exclude = exclude or NO_EXCLUDE
    frozen = frozen_at_line is not None
    root_id = root.id
    is_codex = root.provider == Provider.CODEX
    agent_ids.discard(root_id)
    if not agent_ids:
        return states

    # 1. Spawn links. The frozen path reads the whole tree once (owner visibility).
    visible: set[str] = set()
    if frozen:
        tree_links, visible = frozen_links if frozen_links is not None else _frozen_links(root, frozen_at_line)
        links = [link for link in tree_links if link.agent_id in agent_ids]
    elif live_tree_links is not None:
        links = [link for link in live_tree_links if link.agent_id in agent_ids]
    else:
        links = list(tree_links_to(root_id, agent_ids))
    # Removing the links created in the batch BEFORE the tree rule is the "late
    # tree rule" of §5.4: a target whose only links are new has no run yet.
    links = [link for link in links if (link.session_id, link.tool_use_id) not in exclude.agent_links]
    linked = {link.agent_id for link in links}
    if not linked:
        return states

    def owner_visible(owner_id: str) -> bool:
        return not frozen or owner_id == root_id or owner_id in visible

    # Frozen path: the freeze time, read once and only when a row needs it.
    freeze_times: list[datetime | None] = []

    def after_freeze(at: datetime | None) -> bool:
        """Whether a timed row with no root line is outside a frozen share (a null time is outside)."""
        if not frozen:
            return False
        if not freeze_times:
            freeze_times.append(_freeze_time(root, frozen_at_line))
        return freeze_times[0] is None or at is None or at > freeze_times[0]

    # 2. Interactions targeting a linked agent, owned inside the tree.
    interactions = [
        row for row in AgentInteraction.objects.filter(owner_filter(root_id), agent_id__in=linked)
        if owner_visible(row.session_id)
    ]

    # 3. Results of the spawn and interaction calls, filtered to exact pairs.
    pairs = {(link.session_id, link.tool_use_id) for link in links}
    pairs |= {(row.session_id, row.tool_use_id) for row in interactions}
    results: dict[tuple[str, str], list[_Result]] = {}
    if pairs:
        rows = ToolResultLink.objects.filter(
            session_id__in={owner for owner, _ in pairs}, tool_use_id__in={tool for _, tool in pairs},
        )
        if frozen:
            rows = rows.filter(~Q(session_id=root_id) | Q(tool_result_line_num__lte=frozen_at_line))
        for row in rows.values_list("id", "session_id", "tool_use_id", "tool_result_line_num",
                                    "tool_result_at", "error"):
            row_id, owner, tool_use_id, line, at, error = row
            if (owner, tool_use_id) not in pairs or row_id in exclude.tool_result_link_ids:
                continue
            results.setdefault((owner, tool_use_id), []).append(_Result(line, at, error))

    # 4. Ends, selected by agent in any session (rule 4 needs the root-file end
    # of a subagent's call); ui rows only on this root.
    ends = AgentRunEnd.objects.filter(agent_id__in=linked)
    if frozen:
        ends = ends.filter(
            ~Q(session_id=root_id) | Q(source=AgentRunEndSource.UI) | Q(line_num__lte=frozen_at_line)
        )
    call_ends: dict[tuple[str, str], list[datetime | None]] = {}
    agent_level_ends: dict[str, list[datetime]] = {}
    ui_rows: list[tuple[str, datetime | None]] = []
    for end in ends.values_list("id", "session_id", "source", "agent_id", "tool_use_id", "ended_at", "status"):
        end_id, session_id, source, agent_id, tool_use_id, ended_at, status = end
        if end_id in exclude.run_end_ids:
            continue
        if source == AgentRunEndSource.UI:
            if session_id == root_id:
                ui_rows.append((agent_id, ended_at))
        elif tool_use_id:
            call_ends.setdefault((agent_id, tool_use_id), []).append(ended_at)
        elif status in AGENT_LEVEL_END_STATUSES and ended_at is not None:
            # A self-started turn lives in the child's file only: the freeze
            # bounds its end by time, as it bounds its start below.
            if status == WAKE_TURN_END_STATUS and after_freeze(ended_at):
                continue
            agent_level_ends.setdefault(agent_id, []).append(ended_at)

    # 5. Frozen path: a root ui row counts when it is at or before the freeze time.
    if frozen and ui_rows:
        ui_rows = [(agent_id, at) for agent_id, at in ui_rows if not after_freeze(at)]

    # Runs.
    runs: dict[str, list[_Run]] = {}
    for link in links:
        runs.setdefault(link.agent_id, []).append(_Run(
            owner_session_id=link.session_id, tool_use_id=link.tool_use_id,
            started_at=link.started_at, background=link.is_background,
            required=2 if link.is_background else 1, is_interaction=False, opening_line=None,
        ))
    stops: dict[str, list[_Stop]] = {}
    for row in interactions:
        key = (row.session_id, row.tool_use_id)
        call_results = results.get(key, [])
        if row.kind == AgentInteractionKind.WAKE and (not row.opens_run or after_freeze(row.started_at)):
            # A turn boundary that opens no run, or a self-started turn after the freeze.
            continue
        if row.opens_run and key not in exclude.run_interactions:
            opening_line = deciding_line(
                row, min((result.line for result in call_results), default=None), is_codex=is_codex,
            )
            if not opens_run_at_freeze(row, opening_line, root_id=root_id, frozen_at_line=frozen_at_line):
                continue
            runs.setdefault(row.agent_id, []).append(_Run(
                owner_session_id=row.session_id, tool_use_id=row.tool_use_id,
                started_at=row.started_at, background=True, required=2, is_interaction=True,
                opening_line=opening_line,
            ))
        elif row.kind == AgentInteractionKind.STOP and key not in exclude.stop_records:
            ok = [result for result in call_results if result.error is None]
            if not ok:
                continue
            first_line = min(result.line for result in ok)
            if frozen and row.session_id == root_id and row.event_line_num > frozen_at_line:
                continue  # its non-error result line is already bounded by the result filter
            times = [result.at for result in ok if result.at is not None]
            stops.setdefault(row.agent_id, []).append(_Stop(
                owner_session_id=row.session_id, at=min(times) if times else None,
                first_line=first_line, is_interaction=True,
            ))
    for agent_id, at in ui_rows:
        stops.setdefault(agent_id, []).append(_Stop(
            owner_session_id=root_id, at=at, first_line=None, is_interaction=False,
        ))

    cutoff = root.cutoff
    for agent_id, agent_runs in runs.items():
        infos = []
        for run in agent_runs:
            # The time of every piece of evidence that closes the run (None when untimed).
            pieces: list[datetime | None] = []
            # Rule 1: distinct result timestamps reach the required count.
            reached, at = _result_count_close(results.get((run.owner_session_id, run.tool_use_id), []),
                                              run.required)
            if reached:
                pieces.append(at)
            # Rule 2: explicit stops.
            pieces.extend(stop.at for stop in stops.get(agent_id, ()) if _stop_closes(stop, run))
            # Rule 3: started before the root's cutoff.
            if cutoff is not None and (run.started_at is None or run.started_at < cutoff):
                pieces.append(cutoff)
            # Rule 4: an end row for this call, whatever the session holding it.
            pieces.extend(call_ends.get((agent_id, run.tool_use_id), ()))
            # Rule 5: an agent-level turn end after the run's start.
            if run.started_at is not None:
                pieces.extend(ended_at for ended_at in agent_level_ends.get(agent_id, ())
                              if ended_at > run.started_at)
            timed = [at for at in pieces if at is not None]

            infos.append(RunInfo(
                owner_session_id=run.owner_session_id, tool_use_id=run.tool_use_id,
                started_at=run.started_at, open=not pieces,
                closed_at=min(timed) if timed else None, background=run.background,
            ))

        infos.sort(key=_sort_key)
        open_runs = [info for info in infos if info.open]
        newest_open = open_runs[-1] if open_runs else None
        closed_times = [info.closed_at for info in infos if not info.open and info.closed_at is not None]
        states[agent_id] = AgentRunState(
            known=True,
            running=newest_open is not None,
            run_started_at=newest_open.started_at if newest_open else None,
            run_background=newest_open.background if newest_open else None,
            stopped_at=max(closed_times) if closed_times else None,
            runs=tuple(infos),
        )
    return states


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def serialize_runs(state: AgentRunState) -> list[dict]:
    """The ``runs`` list of the snapshot and the ``agent_run_state`` payload."""
    return [
        {
            "owner_session_id": run.owner_session_id,
            "tool_use_id": run.tool_use_id,
            "started_at": _iso(run.started_at),
            "open": run.open,
            "closed_at": _iso(run.closed_at),
        }
        for run in state.runs
    ]


def serialize_run_state(root_id: str, agent_id: str, state: AgentRunState) -> dict:
    """The design §7.3 ``agent_run_state`` payload, minus ``project_id`` (added by the broadcaster)."""
    return {
        "root_session_id": root_id,
        "agent_session_id": agent_id,
        "running": state.running,
        "run_started_at": _iso(state.run_started_at),
        "run_background": state.run_background,
        "runs": serialize_runs(state),
    }


def serialize_interaction(root_id: str, interaction) -> dict:
    """The design §7.3 ``agent_interaction`` payload, minus ``project_id`` (added by the broadcaster)."""
    return {
        "root_session_id": root_id,
        "owner_session_id": interaction.session_id,
        "agent_session_id": interaction.agent_id,
        "tool_use_id": interaction.tool_use_id,
        "tool_use_line_num": interaction.tool_use_line_num,
        "kind": interaction.kind,
        "opens_run": interaction.opens_run,
        "started_at": _iso(interaction.started_at),
    }


def _tree_rule_payloads(root_id: str, rows: list) -> list[dict]:
    """Serialize the rows (already owned inside the tree) whose target has a tree link (design §5.1).

    Control calls only: a ``wake`` row (a turn the agent started itself) has
    no call and no card; its run reaches the client in the run state.
    """
    from twicc.core.models import AgentInteractionKind

    rows = [row for row in rows if row.kind != AgentInteractionKind.WAKE]
    if not rows:
        return []
    linked = set(tree_links_to(root_id, {row.agent_id for row in rows}).values_list("agent_id", flat=True))
    return [serialize_interaction(root_id, row) for row in rows if row.agent_id in linked]


def interaction_payloads(root_id: str, keys: Iterable[tuple[str, str]]) -> list[dict]:
    """The ``agent_interaction`` payloads of the given ``(session id, tool_use_id)`` rows that pass the tree rule.

    One per key, in the keys' first-seen order; a key with no row, or whose
    row fails the tree rule, is skipped. Built by the live pass for the
    interactions its batch created or whose ``opens_run`` changed (design §7.3).
    """
    from twicc.core.models import AgentInteraction

    keys = list(dict.fromkeys(keys))
    if not keys:
        return []
    rows = {
        (row.session_id, row.tool_use_id): row
        for row in AgentInteraction.objects.filter(
            owner_filter(root_id),
            session_id__in={session_id for session_id, _ in keys},
            tool_use_id__in={tool_use_id for _, tool_use_id in keys},
        )
    }
    return _tree_rule_payloads(root_id, [rows[key] for key in keys if key in rows])


def late_tree_rule_payloads(root_id: str, agent_id: str) -> list[dict]:
    """The ``agent_interaction`` payloads the watcher re-sends after ``agent_link_created`` for ``agent_id``.

    The interactions **targeting** the agent (they failed the tree rule
    until its link existed), then those **owned** by it (the share relay
    dropped them while the agent was not a known descendant), each passing
    the tree rule (design §7.3 "Late tree rule"). Two indexed queries: on
    ``agent_id``, and on ``session_id``.
    """
    from twicc.core.models import AgentInteraction

    order = ("session_id", "tool_use_line_num", "tool_use_id")
    targeting = list(AgentInteraction.objects.filter(owner_filter(root_id), agent_id=agent_id).order_by(*order))
    owned = list(AgentInteraction.objects.filter(owner_filter(root_id), session_id=agent_id).order_by(*order))
    return _tree_rule_payloads(root_id, targeting + owned)


class StopStepResult(NamedTuple):
    """Output of :func:`run_stop_step`, broadcast by ``sessions_watcher.broadcast_agent_run_outcome``."""

    # ``serialize_run_state`` payloads of the affected agents that are ``known``
    run_state_payloads: list[dict]
    # one per agent the batch stopped, stamped or not
    stopped: list[AgentStoppedUpdate]


def run_stop_step(root_id: str, affected_agent_ids: Iterable[str], exclude: RunStateExclude) -> StopStepResult:
    """Turn one batch's run evidence into stamps (design §6.3).

    Two :func:`agent_run_states` calls on the affected agents: without the
    batch's rows (``exclude``, the state before it) and in full (after it).
    A run is **closed by the batch** when it is closed after and open or
    absent before — so two closing pieces of one run in one batch close it
    once, a run created already closed (late tree rule, ``opens_run`` flip)
    closes, and a run already closed before is never closed again.

    For each agent with such a run that no longer runs, the stop time is the
    max non-null ``closed_at`` of those runs. A null time stamps nothing; a
    time goes through the monotonic guard: a resumable agent whose own file
    already recorded newer activity is not re-frozen as stopped by an older
    signal. The update is returned in both cases, even when the guard
    refuses: the stop hook must fire for every agent this batch stopped.
    Runs under the caller's transaction, after the synced session's save.
    """
    from twicc.core.models import Session
    from twicc.providers.compute_base import AgentStoppedUpdate

    agent_ids = sorted(set(affected_agent_ids) - {root_id})
    if not agent_ids:
        return StopStepResult([], [])
    root = Session.objects.filter(id=root_id).first()
    if root is None:
        return StopStepResult([], [])

    before = agent_run_states(root, agent_ids, exclude=exclude)
    after = agent_run_states(root, agent_ids)

    payloads: list[dict] = []
    stopped: list[AgentStoppedUpdate] = []
    for agent_id in agent_ids:
        state = after[agent_id]
        if not state.known:
            continue
        payloads.append(serialize_run_state(root_id, agent_id, state))
        if state.running:
            continue
        closed_before = {
            (run.owner_session_id, run.tool_use_id) for run in before[agent_id].runs if not run.open
        }
        closed_now = [
            run for run in state.runs
            if not run.open and (run.owner_session_id, run.tool_use_id) not in closed_before
        ]
        if not closed_now:
            continue
        times = [run.closed_at for run in closed_now if run.closed_at is not None]
        if not times:
            stopped.append(AgentStoppedUpdate(agent_id, None, stamped=False))
            continue
        stopped_at = max(times)
        from twicc.core.content_storage.lifecycle import update_lifecycle

        rows = update_lifecycle(Session.objects.filter(id=agent_id).exclude(
            last_updated_at__gt=stopped_at,
        ), last_stopped_at=stopped_at, last_updated_at=stopped_at)
        stopped.append(AgentStoppedUpdate(agent_id, stopped_at, stamped=rows > 0))
    return StopStepResult(payloads, stopped)


def record_ui_stop(root_id: str, agent_id: str, ended_at: datetime) -> StopStepResult:
    """Record a successful Stop-button stop as run evidence, then run the stop step (design §5.2, §6.3).

    Writes one ``ui`` ``AgentRunEnd`` on the root (``status = "ui_stopped"``,
    no line, no call id): a stop record whose time is ``ended_at``, the time
    the handler sent the stop request (rule 2 closes the runs started at or
    before it; a run resumed later stays open). The stop step then compares
    the agent's state without and with that row. One transaction, committed
    on return; the caller broadcasts the result under the same DB write lock.
    """
    from django.db import transaction

    from twicc.core.models import AgentRunEnd, AgentRunEndSource

    with transaction.atomic():
        row = AgentRunEnd.objects.create(
            session_id=root_id,
            line_num=None,
            source=AgentRunEndSource.UI,
            agent_id=agent_id,
            tool_use_id="",
            status="ui_stopped",
            ended_at=ended_at,
        )
        return run_stop_step(root_id, [agent_id], RunStateExclude(run_end_ids=frozenset({row.id})))
