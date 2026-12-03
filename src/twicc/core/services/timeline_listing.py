"""Cursor-paginated event reads for the CLI and its generated RPC/MCP surfaces."""

from datetime import datetime

from django.db.models import Q, QuerySet
from django.db.models.lookups import In

from twicc.core.models import Project, Session, TimelineEvent
from twicc.core.query_hints import unindexed, with_index
from twicc.core.services.timeline_feed import (
    before_condition,
    cited_session_ids,
    format_occurred_at,
    serialize_event,
    sessionless_query,
)
from twicc.core.services.timeline_peer_redaction import redact_peer_items

# Up to this many selected sessions drive the listing through their own index (``fetch_timeline_page``).
LISTING_SESSION_IDS_MAX = 2000


def _reference_tables(
    events: list[TimelineEvent], *, known_projects: dict[str, Project] | None,
    known_sessions: dict[str, Session] | None, full: bool, process_rows: dict | None,
) -> tuple[dict, dict]:
    """Load page references in batches and reuse the existing public payloads."""
    from twicc.cli._process_state import attach_process_blocks, load_process_rows, resolve_listing_twicc_pid
    from twicc.cli._session_payload import cli_session_payloads
    from twicc.core.serializers import serialize_project, slim_session
    from twicc.project_icons import load_repo_icon_cache

    cited = cited_session_ids(events)
    sessions = {sid: row for sid, row in (known_sessions or {}).items() if sid in cited}
    sessions.update(Session.objects.in_bulk(cited - sessions.keys()))
    project_ids = {event.project_id for event in events if event.project_id}
    project_ids.update(row.project_id for row in sessions.values() if row.project_id)
    projects = {pid: row for pid, row in (known_projects or {}).items() if pid in project_ids}
    projects.update(Project.objects.in_bulk(project_ids - projects.keys()))

    payloads = cli_session_payloads(
        [sessions[sid] for sid in sorted(sessions)],
        project_directories={pid: row.directory for pid, row in projects.items()},
    )
    if not full:
        payloads = [slim_session(row) for row in payloads]
    if process_rows is None:
        roots = [row["id"] for row in payloads if row.get("parent_session_id") is None]
        process_rows = load_process_rows(roots, resolve_listing_twicc_pid()) if roots else {}
    attach_process_blocks(payloads, process_rows, slim=not full)
    if projects:
        load_repo_icon_cache()
    return (
        {row["id"]: row for row in payloads},
        {pid: serialize_project(projects[pid]) for pid in sorted(projects)},
    )


def fetch_timeline_page(
    *, project_ids: tuple[str, ...] | None, session_id: str | None,
    selected_sessions: QuerySet, require_session_metadata: bool,
    include_instance: bool, limit: int, before: tuple[datetime, int] | None,
    known_projects: dict[str, Project] | None = None, known_sessions: dict[str, Session] | None = None,
    workspace: dict | None = None, full: bool = False, process_rows: dict | None = None,
    after_id: int | None = None,
) -> dict:
    """Select eligible target events before applying the event page boundary.

    ``None`` project IDs mean global; an empty tuple means no events. Missing
    target metadata remains eligible only for baseline history reads. With
    ``include_instance``, the rows without a session follow the scope rule of the
    browser feed: every instance row (no session, no project), and the project
    rows of the scope (all of them when global). Peer rows are redacted
    (``timeline_peer_redaction``).
    """
    events: list[TimelineEvent] = []
    if project_ids != ():
        ordered = TimelineEvent.objects.order_by("-occurred_at", "-id")
        if before is not None:
            ordered = ordered.filter(before_condition(before))

        # A narrow session filter (``--spawned-by``, ``--annotation``, ...) drives the page by its sessions.
        # A plain ``project_id IN`` would drive, and walk the whole scope for a few sessions (3 sessions in a
        # 20-project workspace: 261 ms). Up to ``LISTING_SESSION_IDS_MAX`` ids are read first, compared with a
        # plain ``session_id IN``, and the scope gets a unary plus. ``INDEXED BY`` fixes the index: without
        # ANALYZE, the plan depends on the length of the ``IN`` list and on the schema (2,000 ids once picked
        # ``idx_timeline_session_kind``, which has no ``occurred_at`` order). 2,000 ids fit in one statement.
        # A broader selection keeps the query below: the scope index serves it well (13,939 sessions: 7.2 ms,
        # against 547 ms session-driven).
        selected_ids = None
        if after_id is None and require_session_metadata and session_id is None:
            selected_ids = list(
                selected_sessions.order_by().values_list("id", flat=True)[:LISTING_SESSION_IDS_MAX + 1]
            )
            if len(selected_ids) > LISTING_SESSION_IDS_MAX:
                selected_ids = None

        # Each branch reads at most one page plus lookahead, as the REST feed does.
        branches = []
        if selected_ids is not None:
            if selected_ids:
                targets = ordered.filter(session_id__in=selected_ids)
                if project_ids is not None:
                    targets = targets.filter(In(unindexed("project_id"), project_ids))
                branches.append(with_index(targets[:limit + 1], "idx_timeline_session"))
        else:
            targets = ordered.filter(session_id__isnull=False)
            if project_ids is not None:
                targets = targets.filter(project_id__in=project_ids)
            if session_id is not None:
                targets = targets.filter(session_id=session_id)

            eligible = Q(session_id__in=selected_sessions.order_by().values("id"))
            if not require_session_metadata:
                eligible |= ~Q(session_id__in=Session.objects.order_by().values("id"))
            targets = targets.filter(eligible)
            if after_id is not None:
                # One snapshot prevents a newer instance row from carrying the
                # cursor past a concurrent target insert between two reads.
                if include_instance:
                    targets |= sessionless_query(ordered, [], project_ids or ())
                events = list(targets.filter(id__gt=after_id).order_by("id")[:limit + 1])
            else:
                branches.append(targets[:limit + 1])

        if after_id is None:
            if include_instance:
                branches.append(sessionless_query(ordered, [], project_ids or ())[:limit + 1])
            merged = {event.id: event for branch in branches for event in branch}
            events = sorted(merged.values(), key=lambda event: (event.occurred_at, event.id), reverse=True)[:limit + 1]

    has_more = len(events) > limit
    events = events[:limit]
    next_cursor = None
    if has_more and after_id is None:
        last = events[-1]
        next_cursor = f"{format_occurred_at(last.occurred_at)},{last.id}"
    sessions, projects = _reference_tables(
        events, known_projects=known_projects, known_sessions=known_sessions, full=full, process_rows=process_rows,
    )
    result = {
        "items": redact_peer_items([serialize_event(event, include_ui_messages=False) for event in events]),
        "pagination": {"limit": limit, "has_more": has_more, "next_cursor": next_cursor},
        "sessions": sessions,
        "projects": projects,
    }
    if workspace is not None:
        result["workspace"] = workspace
    if after_id is not None:
        result["pagination"]["next_after_id"] = events[-1].id if events else after_id
    return result
