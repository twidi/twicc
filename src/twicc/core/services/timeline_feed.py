"""Read side of the timeline: the feed behind ``GET /api/timeline/``.

Design: ``docs/plans/2026-10-15-timeline-display-design.md`` section 7. Everything here is sync and
read-only; the view runs it in a worker thread.

Two query shapes matter for speed (measured on SQLite, no ANALYZE as in production):

* ``before`` and the first page use a ROW-VALUE keyset ``(occurred_at, id) < (cursor)``. The expanded
  ``OR`` form turns a multi-project ``IN`` into a multi-index OR plus a sort of the whole scope.
* ``after_id`` reads a primary-key range. The scope columns carry a unary plus (``+project_id``) so the
  planner cannot pick a project or provider index, which would read every event of the scope for a
  handful of new rows.

Scope (peer events spec ``docs/plans/2026-11-20-timeline-peer-events-spec.md`` sections 5.2 and 9): a row with a
session is a session row; a row with a project and no session is a project row; a row with neither is an instance
row. A project scope shows its session rows and its project rows; every scope shows the instance rows. The global
scope shows every row. A session filter shows the rows of that session only.

Filters (design ``docs/plans/2026-10-26-timeline-filters-design.md`` sections 4.5, 6 and 7): the providers
and the session filter are scope columns, the view, families and authors are one predicate
(``timeline_filters.match_q``). A scope-driven query has ONE plain scope column, the most selective (the session,
else the projects, else the providers); the other scope columns carry a unary plus, because two plain ones
make SQLite pick the wrong index (225 ms against 0.1 ms for a session and a provider on a million rows).
Three exceptions, described below: the instance-family shape reads the instance rows only
(``session_id IS NULL``, no project or provider column); the external-author shape makes the plain ``actor`` and
``via`` of each author its scope columns; the Peers-family shape makes a plain ``kind`` its scope column.
``match_q`` is a plain predicate on top: every ``kind`` comparison in it carries a unary plus, so it never
drives an index and the query keeps walking its index in order, stopping at ``limit + 1`` matching rows.
A project scope or a provider filter excludes from the main query rows it must keep: the rows without a session
(no provider; an instance row also has no project). The sessionless query reads them on the session index
(``session_id IS NULL``), with ``(+project_id IS NULL OR +project_id IN (...))`` for a project scope: the unary
plus keeps the session index. A provider filter keeps every row without a provider: the rows without a session,
read by the sessionless query, and the session rows no source could name, read by a third query on the provider
index (``provider IS NULL``). The ``after_id`` fetch reads the scope range first (``truncated`` speaks of the
range), then applies ``match_q`` to the ids of that range. Its scope keeps the instance rows with
``OR (+session_id IS NULL AND +project_id IS NULL)``: a project row follows the project scope.

Kind-driven page (spec ``docs/plans/2026-11-21-timeline-feed-performance-spec.md`` section 3.3). A page with a family
filter, no session filter, authors other than the external authors alone, families other than the instance families
alone, and a filter that can match (:func:`_kind_driven`) does not walk its scope: a rare or absent family would read
the whole scope before the page fills (up to 435 ms on disk on a million rows). It reads a PLAIN ``kind IN (<the
possible kinds>)`` (``timeline_filters.possible_kinds``) instead, which drives a kind index (:func:`_page_walks`):

* With ``ORDER BY occurred_at DESC, id DESC LIMIT n`` on an index whose next columns give that order, SQLite reads at
  most ``n`` rows per value of the ``IN`` list and merges them: each kind stops early. ``EXPLAIN QUERY PLAN`` still
  prints ``USE TEMP B-TREE FOR ORDER BY``, but the sort only merges those rows (measured, global workflows: 62-69 ms
  with ``+kind IN``, 0.04-0.1 ms with a plain ``kind IN``).
* The global scope is one statement on ``idx_timeline_kind`` (``kind, occurred_at``). It returns every row of these
  kinds: session, project and instance rows.
* A project scope is two statements on ``idx_timeline_kind_project`` (``kind, project_id, occurred_at``): ``kind IN
  (...) AND project_id IN (<the scope>)`` for the session rows and the project rows of the scope, and ``kind IN (...)
  AND project_id IS NULL AND +session_id IS NULL`` for the instance rows (an ``IS NULL`` is a search on the index
  column, so each kind still stops early).
* Both indexes are forced with ``INDEXED BY`` (``query_hints.with_index``): with one project or a ``before`` cursor,
  the planner picks ``idx_timeline_project`` to avoid the sort and walks the whole project (workflows of a 100k-row
  project: 48-56 ms). A missing index is then an SQL error, never a silent slow plan.
* Every statement keeps the cursor and ``match_q``. A provider filter adds ``(+provider IN (...) OR +provider IS NULL
  OR +session_id IS NULL)`` (design 4.5 keeps the rows without a provider; every row without a session stays), and
  :func:`visible_sessions_q` is the last term, on every statement but the instance one: its rows have no session, so
  they always pass both terms.
* The project-scope statement seeks every (kind, project) pair: its cost grows with ``len(kinds) ×
  len(project_ids)``, about 1-3 µs a pair (16.9-21.3 ms for 43 kinds over 100 projects, against 9.6-12.0 ms for the
  scope walk). The kind index with the scope inline is faster for many pairs, but a kind with few or no rows in the
  scope makes it walk that kind in the whole table (25 empty projects: 2,849 ms). The pair index is the only shape
  whose cost does not depend on the data.

The other filters that select few rows keep scope-driven shapes, the first that fits wins, in this order (after the
session filter). They also serve the readers of a time range (``native_timeline._read_range``,
:func:`fetch_click_boundary`), which keep every shape below, the Peers-family one included: their reads are bounded
by ``occurred_at > boundary``, which the scope index already serves.

* An author filter on external authors alone (``EXTERNAL_AUTHORS``): one query per checked author. Each query keeps
  the cursor, the view and the families of ``match_q``, and only that author's own author condition. Its plain
  ``actor`` and ``via`` comparisons drive the partial index of the external authors (``idx_timeline_external``,
  ``actor = 'external' AND via IS NOT NULL``): an author walks only the rows of the external authors, never the
  messages read from a session file without a TwiCC send (``external`` with no ``via``). The scope is
  inline, every column with a unary plus: ``(+project_id IN (...) OR (+session_id IS NULL AND +project_id IS
  NULL))`` for a project scope, ``(+provider IN (...) OR +provider IS NULL)`` for a provider filter. The inline
  scope already keeps the rows without a session and the rows without a provider: no sessionless query, no
  null-provider query.
* A family filter on the Peers family alone (``families=peers``), for the range readers only (a page is
  kind-driven): one query per peer kind the view leaves possible (``timeline_filters.possible_kinds``). A plain
  ``kind = <kind>`` drives ``idx_timeline_kind``, walked in order; the scope is inline as in the external-author
  shape. The reader merges the walks.
* A family filter on instance families alone (``INSTANCE_FAMILIES``, ``twicc``): only instance rows carry
  those kinds, so the page is the instance query alone (session index, ``session_id IS NULL``).

Hidden sessions: every read leaves out the rows of a session hidden NOW (``Session.hidden`` at read time, not at
the time of the event). The page queries carry :func:`visible_sessions_q`, an uncorrelated subquery on the partial
index ``idx_session_hidden`` under a ``NOT`` and as the last ``WHERE`` term (the kind-driven instance walk
excepted: its rows have no session, so they always pass the exclusion), so it never drives the index choice
and is only probed for the rows every other term kept. The ``after_id`` fetch drops those
rows from its range in Python and names the sessions hidden or shown again inside the range (``hidden_sessions``,
``shown_sessions``), so an open list drops or merges them in place. Project rows and instance rows always stay; a
visible row that only cites a hidden session (``actor_ref``, ``data.spawned_by``) stays too.

``include_hidden_received=1`` (speech peer events spec ``docs/plans/2026-11-20-timeline-speech-peer-events-spec.md``
section 7) is a mode only the speech readers use, and only with ``include_muted=1``: every read also keeps the
``peer_message.received`` rows of a hidden session, and nothing else of that session. On the pages the exclusion
term becomes ``+kind IN (...) OR <the exclusion>``, still the last term, so the index choice does not change; the
``after_id`` fetch keeps those rows in Python. The display feed never sends it and keeps its exclusion.

Muted sessions follow the same visibility mechanism unless ``include_muted=1``.
The existing visibility lists then also describe ``muted.started`` and ``muted.ended`` changes.
Session references include ``mute_on_user_turn`` for consumers such as automatic speech.

A filter that can never match (``timeline_filters.can_match``: the view and the checked families leave no kind) reads
no page: its queries would walk the whole scope for nothing. Its ``after_id`` fetch still reads the range, for
``truncated`` and the two session lists.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import NamedTuple

from twicc.core.ui_messages import ui_message_text
from django.db import connection
from django.db.models import BooleanField, Q, QuerySet
from django.db.models.expressions import RawSQL
from django.db.models.lookups import In, IsNull

from twicc.core.enums import Provider
from twicc.core.models import Session, TimelineActor, TimelineEvent, TimelineKind
from twicc.core.query_hints import with_index
from twicc.core.services.timeline_filters import (
    AUTHORS,
    EXTERNAL_AUTHORS,
    FAMILIES,
    INSTANCE_FAMILIES,
    VIEWS,
    TimelineFilter,
    can_match,
    kind_in,
    match_q,
    possible_kinds,
    unindexed,
)

DEFAULT_LIMIT = 50
MAX_LIMIT = 100
AFTER_ID_CAP = 500
#: The largest id SQLite can bind (a signed 64-bit integer): a bigger one is a 400, not a 500.
MAX_EVENT_ID = 2**63 - 1
#: Session ids per ``IN`` of the side-table lookup (an ``after_id`` page can cite more than 1000 ids).
SESSION_LOOKUP_CHUNK = 500

_INTEGER = re.compile(r"[+-]?\d+")
_MAX_INTEGER_TEXT = 24
_PROVIDERS = tuple(provider.value for provider in Provider)


class FeedError(ValueError):
    """A bad request parameter with browser presentation metadata."""

    def __init__(self, message: str):
        super().__init__(message)
        self.ui_message = getattr(message, "ui_message", None)


class FeedRequest(NamedTuple):
    project_ids: tuple[str, ...]  # empty = the global scope
    limit: int
    before: tuple[datetime, int] | None  # (occurred_at in UTC, id)
    after_id: int | None
    filter: TimelineFilter = TimelineFilter()
    include_muted: bool = False
    #: Speech only: also the ``peer_message.received`` rows of hidden sessions (requires ``include_muted``).
    include_hidden_received: bool = False
    #: Pages only: also answer ``turns_below`` (the browser sends it when it draws the turn rail).
    turns_below: bool = False


def format_occurred_at(value: datetime) -> str:
    """UTC, always six fractional digits, always ``Z``: ``2026-10-14T10:00:00.123456Z``.

    One fixed format: the string orders like the time, and the cursor round-trips without loss.
    """
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _integer(name: str, text: str) -> int:
    text = text.strip()
    # Longer than any id (2**63 - 1 has 19 digits): also keeps ``int()`` away from Python's limit on huge
    # digit strings, which raises a plain ValueError and would turn a 400 into a 500.
    if len(text) > _MAX_INTEGER_TEXT or not _INTEGER.fullmatch(text):
        raise FeedError(ui_message_text(f"{name} must be an integer, got {text[:40]!r}.", 'backend.timeline.integer', {"name": name, "value": repr(text[:40])}))
    return int(text)


def parse_cursor(text: str) -> tuple[datetime, int]:
    """Parse ``<occurred_at>,<id>`` (the timestamp is the exact string the server returned)."""
    timestamp, separator, raw_id = text.rpartition(",")
    if not separator:
        raise FeedError(ui_message_text("before must be '<occurred_at>,<id>'.", 'backend.timeline.cursor_format'))
    try:
        occurred_at = datetime.fromisoformat(timestamp)
    except ValueError:
        raise FeedError(ui_message_text(f"before has an unreadable timestamp: {timestamp!r}.", 'backend.timeline.cursor_timestamp', {"timestamp": repr(timestamp)})) from None
    if occurred_at.tzinfo is None:
        raise FeedError(ui_message_text("before must carry a UTC offset or Z.", 'backend.timeline.cursor_timezone'))
    try:
        occurred_at = occurred_at.astimezone(UTC)
    except OverflowError:
        raise FeedError(ui_message_text(f"before has a timestamp out of range: {timestamp!r}.", 'backend.timeline.cursor_range', {"timestamp": repr(timestamp)})) from None
    event_id = _integer("before id", raw_id)
    if not 0 <= event_id <= MAX_EVENT_ID:
        raise FeedError(ui_message_text("before id is out of range.", 'backend.timeline.cursor_id_range'))
    return occurred_at, event_id


def _items(params: Mapping[str, str], name: str) -> tuple[str, ...]:
    """A comma list: items stripped, empty ones dropped, duplicates collapsed, order kept."""
    return tuple(dict.fromkeys(item.strip() for item in (params.get(name) or "").split(",") if item.strip()))


def _keys(params: Mapping[str, str], name: str, allowed: tuple[str, ...]) -> tuple[str, ...]:
    """A comma list of keys of ``allowed``; every key of ``allowed`` is the same as none (``()``, design 4.5)."""
    keys = _items(params, name)
    if unknown := [key for key in keys if key not in allowed]:
        raise FeedError(ui_message_text(f"Unknown {name}: {', '.join(repr(key[:40]) for key in unknown[:5])}.", 'backend.timeline.unknown_filter', {"name": name, "values": ", ".join(repr(key[:40]) for key in unknown[:5])}))
    if set(keys) >= set(allowed):
        return ()
    return keys


def _parse_filter(params: Mapping[str, str]) -> TimelineFilter:
    view = (params.get("view") or "").strip() or "all"
    if view not in VIEWS:
        raise FeedError(ui_message_text(f"Unknown view: {view[:40]!r}.", 'backend.timeline.unknown_view', {"view": repr(view[:40])}))
    return TimelineFilter(
        view=view,
        families=_keys(params, "families", tuple(FAMILIES)),
        authors=_keys(params, "authors", AUTHORS),
        providers=_keys(params, "provider", _PROVIDERS),
        session_id=(params.get("session") or "").strip() or None,
    )


def parse_request(params: Mapping[str, str]) -> FeedRequest:
    """Validate the query string. Raises :class:`FeedError` (HTTP 400)."""
    project_ids = _items(params, "project_ids")
    flt = _parse_filter(params)
    limit = DEFAULT_LIMIT
    if "limit" in params:
        limit = _integer("limit", params["limit"])
        if limit < 1:
            raise FeedError(ui_message_text("limit must be at least 1.", 'backend.timeline.limit_minimum'))
        limit = min(limit, MAX_LIMIT)
    if "before" in params and "after_id" in params:
        raise FeedError(ui_message_text("before and after_id are mutually exclusive.", 'backend.timeline.cursor_conflict'))
    before = parse_cursor(params["before"]) if "before" in params else None
    after_id = None
    if "after_id" in params:
        after_id = _integer("after_id", params["after_id"])
        if not 0 <= after_id <= MAX_EVENT_ID:
            raise FeedError(ui_message_text("after_id must be between 0 and 2**63 - 1.", 'backend.timeline.after_range'))
    include_muted = params.get("include_muted", "0")
    if include_muted not in ("0", "1"):
        raise FeedError(ui_message_text("include_muted must be 0 or 1.", 'backend.timeline.include_muted'))
    include_hidden_received = params.get("include_hidden_received", "0")
    if include_hidden_received not in ("0", "1"):
        raise FeedError(ui_message_text(
            "include_hidden_received must be 0 or 1.", 'backend.timeline.include_hidden_received'))
    if include_hidden_received == "1" and include_muted != "1":
        raise FeedError(ui_message_text(
            "include_hidden_received=1 requires include_muted=1.", 'backend.timeline.include_hidden_received_muted'))
    turns_below = params.get("turns_below", "0")
    if turns_below not in ("0", "1"):
        raise FeedError(ui_message_text("turns_below must be 0 or 1.", 'backend.timeline.turns_below'))
    return FeedRequest(
        project_ids, limit, before, after_id, flt, include_muted == "1", include_hidden_received == "1",
        turns_below == "1")


def before_condition(before: tuple[datetime, int]) -> RawSQL:
    occurred_at, event_id = before
    return RawSQL(
        "(occurred_at, id) < (%s, %s)",
        [connection.ops.adapt_datetimefield_value(occurred_at), event_id],
        output_field=BooleanField(),
    )


def visible_sessions_q(*, include_muted: bool = False, include_hidden_received: bool = False) -> Q:
    """Exclude hidden sessions and, by default, muted sessions by their current state.

    One uncorrelated subquery, read once through the partial index ``idx_session_hidden``. Django guards the
    nullable column (``NOT (session_id IN (...) AND session_id IS NOT NULL)``): an instance row (``session_id IS
    NULL``) survives, where a bare ``NOT IN`` would be NULL for it as soon as one session is hidden. The comparison
    sits under a ``NOT``, so it never drives an index: each page query keeps its own index choice.
    A second uncorrelated subquery excludes muted sessions unless explicitly included. It reads once through its own
    partial index ``idx_session_muted`` (``mute_on_user_turn = True``); with ``include_muted`` it is absent.
    ``include_hidden_received`` (speech only, requires ``include_muted``) keeps the ``peer_message.received`` rows of
    hidden sessions: the only term is ``+kind IN (...) OR <the hidden exclusion>``. Its OR stays inside this last
    term and its ``kind`` carries a unary plus, so it never drives an index either.
    """
    visible = ~Q(session_id__in=Session.objects.filter(hidden=True).values("id"))
    if include_hidden_received:
        if not include_muted:
            raise ValueError("include_hidden_received requires include_muted")
        return kind_in(TimelineKind.PEER_MESSAGE_RECEIVED) | visible
    if include_muted:
        return visible
    # Keep hidden exclusion last so its indexed lookup follows the other page predicates.
    return ~Q(session_id__in=Session.objects.filter(mute_on_user_turn=True).values("id")) & visible


def _page_querysets(request: FeedRequest) -> list:
    """The scope-driven queries of a request, each without the rows of the hidden sessions.

    They serve the readers of a time range (``native_timeline._read_range``, :func:`fetch_click_boundary`) and the
    pages that are not kind-driven (:func:`_page_walks`). The exclusion is the LAST term of each ``WHERE``: SQLite
    tests the terms in their order, so the scope, the cursor and the filters reject a row before its subquery probe.
    As the first term, it added about half to the long scan of a filter that matches few rows; as the last one,
    nothing measurable.
    """
    return [
        queryset.filter(visible_sessions_q(
            include_muted=request.include_muted, include_hidden_received=request.include_hidden_received))
        for queryset in _scoped_querysets(request)
    ]


def sessionless_query(ordered, common: list, project_ids: tuple[str, ...]):
    """The rows without a session of a scope: the instance rows, and the project rows of the scope.

    The plain ``session_id IS NULL`` drives the session index, walked in order. The project condition carries a unary
    plus: it filters without stealing the index choice. The global scope has no project condition: it keeps every
    project row. The CLI/MCP listing (``timeline_listing``) reads its rows without a session with it too.
    """
    query = ordered.filter(*common, session_id__isnull=True)
    if project_ids:
        project = unindexed("project_id")
        query = query.filter(Q(IsNull(project, True)) | Q(In(project, project_ids)))
    return query


def _inline_scope(request: FeedRequest) -> list[Q]:
    """The scope of the two rare shapes, every column with a unary plus (see the module doc).

    A project scope keeps its rows and the instance rows; a provider filter keeps its rows and the rows without a
    provider. One query reads them all: no sessionless query, no null-provider query.
    """
    scope = []
    if request.project_ids:
        project = unindexed("project_id")
        scope.append(
            Q(In(project, request.project_ids))
            | (Q(IsNull(unindexed("session_id"), True)) & Q(IsNull(project, True)))
        )
    if request.filter.providers:
        provider = unindexed("provider")
        scope.append(Q(In(provider, request.filter.providers)) | Q(IsNull(provider, True)))
    return scope


def _scoped_querysets(request: FeedRequest) -> list:
    """The scope-driven queries of a request before the hidden-session exclusion (see the module doc).

    They serve the readers of a time range and the pages that are not kind-driven (:func:`_page_walks`). The first
    shape that fits wins, in this order. With a session filter: one query on the session index. With an
    author filter on external authors alone: one query per checked author, on its own partial index. With a family
    filter on the Peers family alone: one query per possible peer kind, on the kind index. With a family filter on
    instance families alone: the instance query alone. Otherwise the main query, the sessionless query when the scope
    or a provider filter excludes those rows from the main one, and the query of the session rows without a provider
    when a provider filter is set.
    """
    flt = request.filter
    ordered = TimelineEvent.objects.order_by("-occurred_at", "-id")
    cursor = [before_condition(request.before)] if request.before else []
    common = list(cursor)
    if (match := match_q(flt)) is not None:
        common.append(match)
    unindexed_projects = [Q(In(unindexed("project_id"), request.project_ids))] if request.project_ids else []
    if flt.session_id is not None:
        query = ordered.filter(*common, *unindexed_projects, session_id=flt.session_id)
        if flt.providers:
            provider = unindexed("provider")
            query = query.filter(Q(In(provider, flt.providers)) | Q(IsNull(provider, True)))
        return [query]
    if flt.authors and set(flt.authors) <= EXTERNAL_AUTHORS:
        # The plain ``actor`` and ``via`` of each author drive its own partial index; the scope is inline.
        scope = _inline_scope(request)
        return [
            ordered.filter(*cursor, match_q(flt._replace(authors=(author,))), *scope)
            for author in AUTHORS if author in flt.authors
        ]
    if flt.families == ("peers",):
        # Only the range readers reach this shape (a page is kind-driven). A plain ``kind`` per query drives the kind
        # index; the reader merges the walks.
        scope = _inline_scope(request)
        kinds = possible_kinds(flt)
        return [ordered.filter(*common, *scope, kind=kind) for kind in FAMILIES["peers"] if kind in kinds]
    if flt.families and set(flt.families) <= INSTANCE_FAMILIES:
        # Instance rows are in every scope and under every provider filter (design 4.5).
        return [ordered.filter(*common, session_id__isnull=True)]
    main = ordered.filter(*common)
    # The plain scope column: the projects, else the providers.
    if request.project_ids:
        main = main.filter(project_id__in=request.project_ids)
    if flt.providers:
        if request.project_ids:
            main = main.filter(In(unindexed("provider"), flt.providers))
        else:
            main = main.filter(provider__in=flt.providers)
    queries = [main]
    if request.project_ids or flt.providers:
        # Rows without a session have no provider, and an instance row has no project: the filters above exclude them.
        queries.append(sessionless_query(ordered, common, request.project_ids))
    if flt.providers:
        # Session rows no source could name a provider for: a provider filter keeps them (design 4.5).
        queries.append(ordered.filter(*common, *unindexed_projects, provider__isnull=True, session_id__isnull=False))
    return queries


#: The index of a kind-driven page in the global scope: ``(kind, occurred_at)``.
KIND_INDEX = "idx_timeline_kind"
#: The index of a kind-driven page in a project scope: ``(kind, project_id, occurred_at)``.
KIND_PROJECT_INDEX = "idx_timeline_kind_project"


class PageWalk(NamedTuple):
    """One statement of a page: an unsliced queryset ordered ``-occurred_at, -id``, and the index to force."""

    queryset: QuerySet
    index: str | None  # the name of the index to force (``INDEXED BY``), or ``None`` for the planner's choice


def _kind_driven(request: FeedRequest) -> bool:
    """Whether the page of ``request`` is kind-driven (see the module doc): a family filter without a session filter,
    other than the external authors alone and the instance families alone, that can match."""
    flt = request.filter
    return bool(
        flt.families
        and flt.session_id is None
        and not (flt.authors and set(flt.authors) <= EXTERNAL_AUTHORS)
        and not set(flt.families) <= INSTANCE_FAMILIES
        and can_match(flt)
    )


def _kind_walks(request: FeedRequest) -> list[PageWalk]:
    """The kind-driven walks of a page: a plain ``kind IN`` on a forced kind index (see the module doc).

    Every walk has the cursor and ``match_q`` first. The walks that can hold session rows then have the provider term
    (with a provider filter), the plain kind and scope columns, and the hidden-session exclusion as their LAST term.
    The instance walk of a project scope reads only rows without a session: they always pass the provider term and
    the exclusion, so it carries neither.
    """
    flt = request.filter
    ordered = TimelineEvent.objects.order_by("-occurred_at", "-id")
    common = [before_condition(request.before)] if request.before else []
    if (match := match_q(flt)) is not None:
        common.append(match)
    provider_terms = []
    if flt.providers:
        # Design 4.5 keeps the rows without a provider; every row without a session stays, whatever its provider.
        provider = unindexed("provider")
        provider_terms.append(
            Q(In(provider, flt.providers)) | Q(IsNull(provider, True)) | Q(IsNull(unindexed("session_id"), True))
        )
    visible = visible_sessions_q(
        include_muted=request.include_muted, include_hidden_received=request.include_hidden_received)
    kind = Q(kind__in=sorted(possible_kinds(flt)))
    if not request.project_ids:
        # The global scope shows every row of these kinds: session, project and instance rows.
        return [PageWalk(ordered.filter(*common, *provider_terms, kind).filter(visible), KIND_INDEX)]
    main = ordered.filter(*common, *provider_terms, kind, Q(project_id__in=request.project_ids)).filter(visible)
    instance = ordered.filter(*common, kind, Q(project_id__isnull=True), Q(IsNull(unindexed("session_id"), True)))
    return [PageWalk(main, KIND_PROJECT_INDEX), PageWalk(instance, KIND_PROJECT_INDEX)]


def _page_walks(request: FeedRequest) -> list[PageWalk]:
    """The statements of one page: the kind-driven walks when :func:`_kind_driven`, else the scope-driven queries of
    :func:`_page_querysets` with no forced index."""
    if _kind_driven(request):
        return _kind_walks(request)
    return [PageWalk(queryset, None) for queryset in _page_querysets(request)]


def _fetch_page(request: FeedRequest) -> tuple[list[TimelineEvent], bool]:
    """Newest-first events of one page and ``has_more`` (one extra row is read, as the sessions page does).

    A filter that can never match (:func:`can_match`) reads nothing: its queries would walk the whole scope.
    """
    if not can_match(request.filter):
        return [], False
    wanted = request.limit + 1
    merged: dict[int, TimelineEvent] = {}
    for walk in _page_walks(request):
        sliced = walk.queryset[:wanted]
        for event in (with_index(sliced, walk.index) if walk.index else sliced):
            merged[event.id] = event
    rows = sorted(merged.values(), key=lambda event: (event.occurred_at, event.id), reverse=True)[:wanted]
    return rows[: request.limit], len(rows) > request.limit


def _placeholders(values: tuple[str, ...]) -> str:
    return ", ".join(["%s"] * len(values))


def _after_scope(request: FeedRequest) -> RawSQL | None:
    """Scope of an ``after_id`` fetch, with unary-plus columns (see the module doc).

    Instance rows are included, unless a session filter is set (it hides them, design 4.5). A project row follows
    the project scope like a session row: only a row with no session and no project is an instance row.
    """
    flt = request.filter
    clauses: list[str] = []
    params: list[str] = []
    if request.project_ids:
        clauses.append(f"+project_id IN ({_placeholders(request.project_ids)})")
        params.extend(request.project_ids)
    if flt.providers:
        clauses.append(f"(+provider IN ({_placeholders(flt.providers)}) OR +provider IS NULL)")
        params.extend(flt.providers)
    if flt.session_id is not None:
        clauses.append("+session_id = %s")
        params.append(flt.session_id)
        return RawSQL(f"({' AND '.join(clauses)})", params, output_field=BooleanField())
    if not clauses:
        return None
    return RawSQL(
        f"(({' AND '.join(clauses)}) OR (+session_id IS NULL AND +project_id IS NULL))", params,
        output_field=BooleanField(),
    )


def _after_queryset(request: FeedRequest):
    """The ``after_id`` query: one extra row is read to know whether the cap was exceeded."""
    queryset = TimelineEvent.objects.filter(id__gt=request.after_id)
    scope = _after_scope(request)
    if scope is not None:
        queryset = queryset.filter(scope)
    return queryset.order_by("id")[: AFTER_ID_CAP + 1]


def excluded_session_ids(session_ids: set[str], *, include_muted: bool) -> set[str]:
    """Sessions excluded now: always hidden, and muted unless explicitly included."""
    hidden: set[str] = set()
    ordered = sorted(session_ids)
    for start in range(0, len(ordered), SESSION_LOOKUP_CHUNK):
        hidden.update(
            Session.objects.filter(
                Q(hidden=True) if include_muted else Q(hidden=True) | Q(mute_on_user_turn=True),
                id__in=ordered[start:start + SESSION_LOOKUP_CHUNK],
            )
            .order_by().values_list("id", flat=True)
        )
    return hidden


class AfterResult(NamedTuple):
    events: list[TimelineEvent]
    truncated: bool
    hidden_sessions: list[str]  # an excluded session with a visibility-start row in the range
    shown_sessions: list[str]  # an included session with a visibility-end row in the range


def _fetch_after(request: FeedRequest) -> AfterResult:
    """Events with an id above ``after_id``, id ascending, ``truncated`` and the sessions hidden or shown.

    The cap applies to the scope range, before the view, families and authors and before the hidden sessions:
    ``truncated`` says the range holds more than :data:`AFTER_ID_CAP` rows, even when fewer of them are returned,
    so the client reloads. The rows of a session hidden now are left out (as on every page), and the range names
    the sessions whose visibility changed inside it, by their state NOW: a session hidden then shown again in the
    same range is only shown. These two lists ignore the view, families and authors: a filtered list still holds
    the rows of such a session, which it must drop or merge in place. With ``include_hidden_received`` the
    ``peer_message.received`` rows of a hidden session stay, with no extra query.
    """
    match = match_q(request.filter)
    queryset = _after_queryset(request)
    # With a filter the range is only read for its ids (and what the visibility needs): the rows come after.
    rows = list(queryset if match is None else queryset.values_list("id", "session_id", "kind", named=True))
    truncated = len(rows) > AFTER_ID_CAP
    rows = rows[:AFTER_ID_CAP]
    hidden = excluded_session_ids({row.session_id for row in rows if row.session_id}, include_muted=request.include_muted)
    hide_kinds = {TimelineKind.HIDDEN_STARTED}
    show_kinds = {TimelineKind.HIDDEN_ENDED}
    if not request.include_muted:
        hide_kinds.add(TimelineKind.MUTED_STARTED)
        show_kinds.add(TimelineKind.MUTED_ENDED)
    # Reuse the feed's existing remove/backfill lists for mute visibility changes too.
    hidden_sessions = sorted({
        row.session_id for row in rows if row.kind in hide_kinds and row.session_id in hidden
    })
    shown_sessions = sorted({
        row.session_id for row in rows
        if row.kind in show_kinds and row.session_id and row.session_id not in hidden
    })
    # The speech mode keeps the received messages of the excluded sessions (only hidden ones: it includes muted).
    rows = [
        row for row in rows
        if row.session_id not in hidden
        or (request.include_hidden_received and row.kind == TimelineKind.PEER_MESSAGE_RECEIVED)
    ]
    if not can_match(request.filter):
        # The range is still read: ``truncated`` and the two session lists speak of it, whatever the filters.
        rows = []
    elif match is not None:
        rows = list(TimelineEvent.objects.filter(match, id__in=[row.id for row in rows]).order_by("id"))
    return AfterResult(rows, truncated, hidden_sessions, shown_sessions)


def cited_session_ids(events: list[TimelineEvent]) -> set[str]:
    cited: set[str] = set()
    for event in events:
        if event.session_id:
            cited.add(event.session_id)
        if event.actor == TimelineActor.AGENT and event.actor_ref:
            cited.add(event.actor_ref)
        if event.kind == TimelineKind.SESSION_CREATED and isinstance(event.data, dict):
            spawned_by = event.data.get("spawned_by")
            if isinstance(spawned_by, str) and spawned_by:
                cited.add(spawned_by)
        if event.kind == TimelineKind.AWAITING_INPUT_ENDED and isinstance(event.data, dict):
            cited.update(_answerer_session_ids(event.data.get("answers")))
    return cited


def _answerer_session_ids(answers) -> list[str]:
    """The sessions that answered a question from the CLI, read defensively off a row."""
    if not isinstance(answers, list):
        return []
    return [
        record["answerer"]["session_id"]
        for record in answers
        if isinstance(record, dict)
        and isinstance(record.get("answerer"), dict)
        and isinstance(record["answerer"].get("session_id"), str)
        and record["answerer"]["session_id"]
    ]


def build_sessions_table(session_ids: set[str]) -> dict[str, dict]:
    """The side table: one slim entry per session that has a row. An id with no row gets no entry."""
    from twicc.pending_titles import get_pending_title

    table: dict[str, dict] = {}
    ordered = sorted(session_ids)
    for start in range(0, len(ordered), SESSION_LOOKUP_CHUNK):
        # ``order_by()``: the table is a dict; nobody reads the ``-mtime`` sort of ``Session.Meta.ordering``.
        rows = Session.objects.filter(id__in=ordered[start:start + SESSION_LOOKUP_CHUNK]).order_by().values(
            "id", "title", "project_id", "provider", "hidden", "archived", "mute_on_user_turn", "pinned",
        )
        for row in rows:
            table[row["id"]] = {
                "title": get_pending_title(row["id"]) or row["title"] or None,
                "project_id": row["project_id"],
                "provider": row["provider"],
                "hidden": bool(row["hidden"]),
                "archived": bool(row["archived"]),
                "mute_on_user_turn": bool(row["mute_on_user_turn"]),
                "pinned": row["pinned"],
            }
    return table


def serialize_event(event: TimelineEvent, *, include_ui_messages: bool = False) -> dict:
    """Serialize an event; browser readers explicitly include presentation metadata.

    ``recorded_at``, ``dedupe_key`` and ``caused_by`` are not sent. The default
    preserves the CLI/RPC/MCP projection and its original English error text.
    """
    data = event.data
    if not include_ui_messages and event.kind == TimelineKind.PROCESS_ENDED and "error_ui_message" in data:
        data = {name: value for name, value in data.items() if name != "error_ui_message"}
    return {
        "id": event.id,
        "kind": event.kind,
        "occurred_at": format_occurred_at(event.occurred_at),
        "precision": event.precision,
        "actor": event.actor,
        "via": event.via,
        "actor_ref": event.actor_ref,
        "actor_name": event.actor_name,
        "reason": event.reason,
        "data": data,
        "session_id": event.session_id,
        "project_id": event.project_id,
        "provider": event.provider,
    }


_TURN_BOUNDARIES = (TimelineKind.TURN_STARTED, TimelineKind.TURN_ENDED)

#: The most members of one ``turns_below`` statement (SQLite's compound limit is 500; a page needs at most 100).
TURNS_BELOW_CHUNK = 400

# One member per session: the session index, walked newest first from the page edge, stops at the first boundary
# (the ``kind`` comparison carries a unary plus so it never drives another index).
_TURNS_BELOW_MEMBER = (
    "SELECT * FROM ("
    "SELECT session_id, kind, occurred_at FROM core_timelineevent "
    "WHERE session_id = %s AND +kind IN (%s, %s) AND (occurred_at, id) < (%s, %s) "
    "ORDER BY occurred_at DESC, id DESC LIMIT 1)"
)


def build_turns_below(events: list[TimelineEvent], has_more: bool) -> dict[str, str]:
    """The turns the bottom of a page continues: ``{session_id: occurred_at of the turn.started}``.

    The browser draws a turn as a rail from the rows of the page. A page is cut in time, so a turn can start
    below it, and a session with rows on the page but no turn boundary there cannot tell whether it is in a turn.
    This is what the page cannot know: for each session of the page, the nearest turn boundary OLDER than the
    oldest row of the page, kept when it is a ``turn.started`` (the turn was open at the bottom edge of the page).
    It gives the start of a turn whose end is on the page (its duration) and the start of a turn with no boundary
    on the page (a turn that runs, or ran across the whole page).

    A session needs the lookup only when its OLDEST boundary on the page is a ``turn.ended`` or when it has none: an
    oldest ``turn.started`` is the start. The last page (``has_more`` false) has nothing below it. One statement per
    page: a ``UNION ALL`` of one sliced member per session that needs it, each an indexed read of the session index
    that stops at the first boundary. It is raw SQL because Django cannot compose sliced compound members on
    SQLite. A page has at most ``MAX_LIMIT`` (100) sessions; the members still go in chunks of at most
    ``TURNS_BELOW_CHUNK`` (SQLite's compound limit is 500). No session needs a member: no statement.
    """
    if not has_more or not events:
        return {}
    oldest_boundary: dict[str, str] = {}
    sessions: set[str] = set()
    for event in events:  # newest first: the last boundary seen of a session is its oldest
        if event.session_id is None:
            continue
        sessions.add(event.session_id)
        if event.kind in _TURN_BOUNDARIES:
            oldest_boundary[event.session_id] = event.kind
    wanted = [
        session_id for session_id in sorted(sessions)
        if oldest_boundary.get(session_id) != TimelineKind.TURN_STARTED
    ]
    if not wanted:
        return {}
    edge = events[-1]
    edge_params = [connection.ops.adapt_datetimefield_value(edge.occurred_at), edge.id]
    chunk_size = TURNS_BELOW_CHUNK
    below: dict[str, str] = {}
    with connection.cursor() as cursor:
        for start in range(0, len(wanted), chunk_size):
            chunk = wanted[start:start + chunk_size]
            params: list = []
            for session_id in chunk:
                params += [session_id, *_TURN_BOUNDARIES, *edge_params]
            cursor.execute(" UNION ALL ".join([_TURNS_BELOW_MEMBER] * len(chunk)), params)
            for session_id, kind, occurred_at in cursor.fetchall():
                if kind == TimelineKind.TURN_STARTED:
                    value = connection.ops.convert_datetimefield_value(occurred_at, None, connection)
                    below[session_id] = format_occurred_at(value)
    return below


def latest_event_id() -> int | None:
    """The highest id of the whole table, whatever the scope."""
    return TimelineEvent.objects.order_by("-id").values_list("id", flat=True).first()


def fetch_feed(request: FeedRequest) -> dict:
    """The response body of ``GET /api/timeline/``.

    ``request.turns_below`` adds ``turns_below`` to a page (:func:`build_turns_below`), never to an ``after_id``
    response: the Timeline panel asks for it when it draws the turn rail. Without it, no turn-boundary lookup runs.

    ``latest_id`` is read FIRST (display design 7.2): a row committed afterwards may appear in
    ``events`` with a higher id, which is harmless; a row can never be below ``latest_id`` and missing
    from a result that claims it.
    """
    latest_id = latest_event_id()
    visibility = {}
    if request.after_id is not None:
        after = _fetch_after(request)
        events, has_more, truncated = after.events, False, after.truncated
        visibility = {"hidden_sessions": after.hidden_sessions, "shown_sessions": after.shown_sessions}
    else:
        events, has_more = _fetch_page(request)
        truncated = False
        if request.turns_below:
            visibility = {"turns_below": build_turns_below(events, has_more)}
    return {
        "events": [serialize_event(event, include_ui_messages=True) for event in events],
        "has_more": has_more,
        "truncated": truncated,
        "latest_id": latest_id,
        "sessions": build_sessions_table(cited_session_ids(events)),
        **visibility,
    }


def fetch_click_boundary(request: FeedRequest, boundary: str) -> dict:
    """Read only click-new rows through a captured high-water ID.

    The boundary bounds bootstrap by message date, not display history. Capture
    the ID before reading snapshots. Incremental refresh then covers commits
    during bootstrap, including late dates, with the ordinary after-ID cap.
    """
    high_water = latest_event_id() or 0
    page_request = request._replace(before=None, after_id=None)
    merged = {}
    for queryset in _page_querysets(page_request):
        rows = queryset.filter(occurred_at__gt=datetime.fromisoformat(boundary), id__lte=high_water)
        for event in rows.iterator(chunk_size=MAX_LIMIT):
            merged[event.id] = event
    events = sorted(merged.values(), key=lambda event: (event.occurred_at, event.id))
    return {'events': [serialize_event(event, include_ui_messages=True) for event in events], 'latest_id': high_water,
            'sessions': build_sessions_table(cited_session_ids(events)), 'truncated': False, 'has_more': False}
