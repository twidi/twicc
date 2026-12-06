"""The kind-driven page of a family filter (spec ``docs/plans/2026-11-21-timeline-feed-performance-spec.md`` 3.3).

A family filter page reads a plain ``kind IN`` on a forced kind index: one statement in the global scope, two in a
project scope. The rows, their order and ``has_more`` follow the pure rules of the feed: this file compares the paged
feed with a reference built in Python from those rules, never from the queries. The range reader
(``native_timeline._read_range``) keeps the scope-driven shapes.
"""

from types import SimpleNamespace

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.shared_rows import shared_rows
from tests.test_timeline_api import T0, make_event, make_instance_event, make_session, plan_of
from tests.test_timeline_filters import as_mapping
from twicc.core.models import Project, Session, TimelineEvent, TimelineKind
from twicc.core.services import timeline_feed
from twicc.core.services.timeline_feed import format_occurred_at, parse_request
from twicc.core.services.timeline_filters import (
    FAMILIES, PEER_WAITS_VIEW_KINDS, PROBLEM_REASONS, PROBLEM_WORKFLOW_STATUSES, author_of, view_kinds,
)
from twicc.tts import native_timeline

pytestmark = pytest.mark.django_db

A, B, C = "-tl-kind-a", "-tl-kind-b", "-tl-kind-c"
GHOSTS = [f"-tl-kind-ghost-{number:03d}" for number in range(300)]
SCOPES = {
    "global": None,
    "one": A,
    "several": f"{A},{B}",
    "many": ",".join([B, C, *GHOSTS]),
}
FAMILY_CASES = [
    *FAMILIES,
    "sessions,turns,messages",
    ",".join(family for family in FAMILIES if family != "twicc"),
    "turns,organization,compactions,peers,waits",
    "compactions,workflows,peers",
    "twicc,turns",
]
EXTRAS = [
    {}, {"provider": "codex"}, {"authors": "you"}, {"authors": "peer,you"}, {"view": "messages"},
    {"view": "waits_problems"}, {"include_muted": "1"}, {"include_muted": "1", "include_hidden_received": "1"},
]
AUTHOR_PAIRS = [("agent", None), ("user", "ui"), ("system", None), ("agent", "cli")]
SESSION_KINDS = [
    kind for kind in TimelineKind.values if kind not in FAMILIES["twicc"] and kind not in FAMILIES["workflows"]
]


@pytest.fixture(scope="module")
def corpus(django_db_setup, django_db_blocker):
    """The rows of the module, built once: no test writes them (see ``tests/shared_rows.py``)."""
    with shared_rows(django_db_blocker, build_corpus) as rows:
        yield rows


def build_corpus():
    projects = {pid: Project.objects.create(id=pid, directory=f"/tmp/{pid}") for pid in (A, B, C)}
    a, b = projects[A], projects[B]
    make_session(a, "s-a1", provider="codex")
    make_session(a, "s-a2", provider="claude_code")
    make_session(b, "s-b1", provider="codex")
    make_session(a, "s-hid", hidden=True)
    make_session(b, "s-mut", mute_on_user_turn=True)
    clock = iter(range(10_000))

    def at():
        return next(clock)

    rows = SimpleNamespace()
    # One row of every kind (but TwiCC and workflows) per visible session, with authors spread over four pairs.
    for session_id, project, provider in (("s-a1", a, "codex"), ("s-a2", a, "claude_code"), ("s-b1", b, "codex")):
        for index, kind in enumerate(SESSION_KINDS):
            actor, via = AUTHOR_PAIRS[index % len(AUTHOR_PAIRS)]
            row_provider = None if session_id == "s-a1" and index % 9 == 0 else provider
            make_event(kind, project=project, session_id=session_id, at=at(), provider=row_provider, actor=actor,
                       via=via)
    # Workflows only in project a: the scope ``b,c`` has none.
    make_event("workflow.started", project=a, session_id="s-a1", at=at(), data={"task_id": "t"})
    make_event("workflow.ended", project=a, session_id="s-a1", at=at(), data={"task_id": "t", "status": "failed"})
    make_event("workflow.ended", project=a, session_id="s-a2", at=at(), provider="claude_code",
               data={"task_id": "t", "status": "completed"})
    # Problem rows.
    make_event("process.ended", project=a, session_id="s-a1", at=at(), reason="error")
    make_event("turn.ended", project=b, session_id="s-b1", at=at(), reason="error", data={"stop_error": "limit"})
    # Peer kinds: project rows (a project, no session) and instance rows, by a peer and by you.
    rows.project_a = [
        make_event("peer_message.received", project=a, session_id=None, at=at(), provider=None, actor="external",
                   via="peer"),
        make_event("peer_message.sent", project=a, session_id=None, at=at(), provider=None, actor="user", via="ui"),
    ]
    rows.project_a_with_provider = make_event(
        "peer_message.done", project=a, session_id=None, at=at(), provider="claude_code", actor="external", via="peer")
    rows.project_a.append(rows.project_a_with_provider)
    rows.project_b = [
        make_event("peer_request.received", project=b, session_id=None, at=at(), provider=None, actor="external",
                   via="peer"),
    ]
    rows.instance_peers = [
        make_event("peer_request.received", project=None, session_id=None, at=at(), provider=None,
                   actor="external", via="peer"),
        make_event("peer.accepted", project=None, session_id=None, at=at(), provider=None, actor="user", via="ui"),
    ]
    # An instance row of a non-peer kind.
    rows.instance_settings = make_event(
        "settings.changed", project=None, session_id=None, at=at(), provider=None, actor="user", via="ui")
    # Rows of a hidden and of a muted session.
    rows.hidden_received = make_event("peer_message.received", project=a, session_id="s-hid", at=at(),
                                      actor="external", via="peer")
    make_event("turn.started", project=a, session_id="s-hid", at=at())
    make_event("peer_message.sent", project=a, session_id="s-hid", at=at(), actor="user", via="ui")
    make_event("turn.started", project=b, session_id="s-mut", at=at())
    make_event("peer_message.received", project=b, session_id="s-mut", at=at(), actor="external", via="peer")
    # TwiCC instance rows, one of them an unclean end (a problem).
    make_instance_event(at=at())
    make_instance_event(at=at(), kind="backend.ended", reason="")
    make_event("backend.ended", project=None, session_id=None, at=at(), provider=None, actor="system",
               data={"clean": False})
    # A session row without a project: out of every project scope, in the global scope.
    rows.session_without_project = make_event("turn.started", project=None, session_id="s-a1", at=at())
    # A session id with no ``Session`` row: no rule hides it.
    make_event("turn.started", project=a, session_id="s-ghost", at=at())
    make_event("peer_message.sent", project=a, session_id="s-ghost", at=at(), actor="user", via="ui")
    # Two equal timestamps: the id breaks the tie.
    tie = at()
    make_event("turn.started", project=a, session_id="s-a1", at=tie)
    make_event("turn.ended", project=a, session_id="s-a1", at=tie)
    # What the reference reads: the saved rows, and the sessions the feed hides.
    rows.events = list(TimelineEvent.objects.all())
    rows.hidden = set(Session.objects.filter(hidden=True).values_list("id", flat=True))
    rows.muted = set(Session.objects.filter(mute_on_user_turn=True).values_list("id", flat=True))
    return rows


def _keys(params, name):
    return {key for key in (params.get(name) or "").split(",") if key}


def is_problem(row) -> bool:
    """Python mirror of ``problem_q``."""
    data = row.data if isinstance(row.data, dict) else {}
    if row.kind == "process.ended":
        return row.reason in PROBLEM_REASONS
    if row.kind == "backend.ended":
        return data.get("clean") is False
    if row.kind == "workflow.ended":
        return data.get("status") in PROBLEM_WORKFLOW_STATUSES
    if row.kind == "turn.ended":
        return row.reason != "" and "stop_error" in data
    return False


def reference_rows(corpus, params) -> list[TimelineEvent]:
    """The rows of the request by the pure rules, newest first by ``(occurred_at, id)``."""
    project_ids = _keys(params, "project_ids")
    providers = _keys(params, "provider")
    families = _keys(params, "families")
    authors = _keys(params, "authors")
    view = params.get("view") or "all"
    include_muted = params.get("include_muted") == "1"
    include_hidden_received = params.get("include_hidden_received") == "1"
    family_kinds = {kind for family in families for kind in FAMILIES[family]}
    hidden, muted = corpus.hidden, corpus.muted
    waits = set(FAMILIES["waits"]) | set(PEER_WAITS_VIEW_KINDS)
    shown_kinds = None if view == "waits_problems" else view_kinds(view)

    def keep(row) -> bool:
        if project_ids and not (
            row.project_id in project_ids or (row.session_id is None and row.project_id is None)
        ):
            return False
        if providers and not (row.provider in providers or row.provider is None or row.session_id is None):
            return False
        if view == "waits_problems":
            if not (row.kind in waits or is_problem(row)):
                return False
        elif row.kind not in shown_kinds:
            return False
        if families and row.kind not in family_kinds:
            return False
        if authors and author_of(as_mapping(row)) not in authors:
            return False
        if row.session_id in hidden:
            return include_hidden_received and row.kind == TimelineKind.PEER_MESSAGE_RECEIVED
        return not (row.session_id in muted and not include_muted)

    rows = [row for row in corpus.events if keep(row)]
    return sorted(rows, key=lambda row: (row.occurred_at, row.id), reverse=True)


def reference_ids(corpus, params) -> list[int]:
    return [row.id for row in reference_rows(corpus, params)]


#: The page sizes of ``paged``. The first pages are small: a cursor falls on every fifth row, a page can end exactly
#: full, and the newest rows (the project, instance, hidden, muted and tied rows of the corpus) spread over several
#: pages. The next pages have the largest size of the feed: they read the rest in few statements.
SMALL_PAGES, SMALL_LIMIT, LARGE_LIMIT = 3, 5, timeline_feed.MAX_LIMIT


def read_page(request):
    """One page of the feed as ``(ids, has_more, cursor of its last row)``: the page alone, without the side tables
    of the response body (``test_the_feed_serves_the_kind_driven_page`` pins that the body is this page)."""
    events, has_more = timeline_feed._fetch_page(request)
    cursor = f"{format_occurred_at(events[-1].occurred_at)},{events[-1].id}" if events else None
    return [event.id for event in events], has_more, cursor


def paged(params):
    """Every page of the feed as ``(ids, has_more)`` (bounded: a broken cursor would loop forever)."""
    pages, cursor = [], None
    for number in range(300):
        query = {**params, "limit": str(SMALL_LIMIT if number < SMALL_PAGES else LARGE_LIMIT)}
        if cursor:
            query["before"] = cursor
        ids, has_more, cursor = read_page(parse_request(query))
        pages.append((ids, has_more))
        if not has_more:
            return pages
    pytest.fail(f"the paging never reached the end: {params}")


def paged_ids(params) -> list[int]:
    return [row_id for page, _ in paged(params) for row_id in page]


def scope_params(scope) -> dict:
    return {"project_ids": SCOPES[scope]} if SCOPES[scope] else {}


# -- Rows ------------------------------------------------------------------------------------------------------


def extras_of(scope, case):
    """The extras that the family case number ``case`` reads in ``scope``.

    The page has two statement shapes: the global scope, and a project scope. ``global`` and ``several`` read every
    extra with every family case. ``one`` and ``many`` build the statements of ``several`` with other project ids:
    they read two extras, which change with the family case and differ between the two scopes. Each extra then
    meets each of these scopes with several family cases, and each family case meets four extras over the two.
    """
    if scope in ("global", "several"):
        return EXTRAS
    first = (case + (0 if scope == "one" else 2)) % len(EXTRAS)
    return [EXTRAS[first], EXTRAS[(first + len(EXTRAS) // 2) % len(EXTRAS)]]


@pytest.mark.parametrize("scope", list(SCOPES))
@pytest.mark.parametrize("case", range(len(FAMILY_CASES)), ids=FAMILY_CASES)
def test_the_kind_driven_page_matches_the_pure_rules(corpus, case, scope):
    for extra in extras_of(scope, case):
        params = {"families": FAMILY_CASES[case], **scope_params(scope), **extra}
        expected = reference_ids(corpus, params)
        seen = []
        for page, has_more in paged(params):
            seen += page
            assert has_more == (len(seen) < len(expected)), params
        assert seen == expected, params


def test_the_feed_serves_the_kind_driven_page(corpus):
    for scope in ("global", "one"):
        cursor = None
        for _ in range(3):
            query = {"families": "turns,peers", **scope_params(scope), "limit": str(SMALL_LIMIT)}
            if cursor:
                query["before"] = cursor
            request = parse_request(query)
            ids, has_more, cursor = read_page(request)
            body = timeline_feed.fetch_feed(request)
            assert ids and has_more, scope
            assert ([event["id"] for event in body["events"]], body["has_more"]) == (ids, has_more), scope
            last = body["events"][-1]
            assert f"{last['occurred_at']},{last['id']}" == cursor, scope


def test_peer_instance_and_project_rows_appear_in_a_project_scope(corpus):
    seen = set(paged_ids({"families": "peers", "project_ids": A}))
    assert {row.id for row in corpus.project_a + corpus.instance_peers} <= seen
    assert not {row.id for row in corpus.project_b} & seen


def test_a_session_row_without_a_project_stays_out_of_a_project_scope(corpus):
    row_id = corpus.session_without_project.id
    assert row_id in paged_ids({"families": "turns"})
    for scope in ("one", "several", "many"):
        assert row_id not in paged_ids({"families": "turns", **scope_params(scope)}), scope


def test_a_sessionless_instance_row_of_a_non_peer_kind_appears(corpus):
    assert corpus.instance_settings.id in paged_ids({"families": "settings", "project_ids": f"{A},{B}"})


def test_a_sessionless_row_with_a_provider_stays_under_a_provider_filter(corpus):
    # Spec 2: the general shape keeps such a row, the kind-driven page too (the old Peers shape dropped it).
    for scope in ({}, {"project_ids": A}):
        params = {"families": "peers", "provider": "codex", **scope}
        assert corpus.project_a_with_provider.id in paged_ids(params), params


def test_hidden_and_muted_sessions_stay_excluded(corpus):
    def session_rows(params):
        rows = TimelineEvent.objects.in_bulk(paged_ids({"families": "turns,peers", **params}))
        return {session: {row.id for row in rows.values() if row.session_id == session} for session in ("s-hid", "s-mut")}

    assert session_rows({}) == {"s-hid": set(), "s-mut": set()}
    with_muted = session_rows({"include_muted": "1"})
    assert with_muted["s-hid"] == set() and with_muted["s-mut"]
    speech = session_rows({"include_muted": "1", "include_hidden_received": "1"})
    assert speech["s-hid"] == {corpus.hidden_received.id} and speech["s-mut"]


def test_a_large_scope_with_a_family_filter_keeps_two_statements(corpus):
    # Review Focus 4: 300 project ids with no row and a family filter. The rows stay right, and the page stays at two
    # forced statements (the main one and the instance one), whatever the number of projects.
    params = {"families": "workflows", "project_ids": ",".join([A, *GHOSTS])}
    expected = reference_ids(corpus, params)
    assert expected and paged_ids(params) == expected
    request = parse_request({**params, "limit": "5"})
    with CaptureQueriesContext(connection) as captured:
        timeline_feed._fetch_page(request)
    reads = [query["sql"] for query in captured.captured_queries if '"core_timelineevent"' in query["sql"]]
    assert len(reads) == 2, reads
    assert all('INDEXED BY "idx_timeline_kind_project"' in sql for sql in reads), reads


# -- Shapes and plans ------------------------------------------------------------------------------------------


def walk_indexes(params):
    return [walk.index for walk in timeline_feed._page_walks(parse_request(params))]


def test_only_eligible_filters_take_the_kind_driven_shape(corpus):
    assert walk_indexes({"families": "turns"}) == [timeline_feed.KIND_INDEX]
    assert walk_indexes({"families": "turns", "project_ids": A}) == [timeline_feed.KIND_PROJECT_INDEX] * 2
    # A session filter, external authors alone, instance families alone and a view without a family keep their
    # scope-driven shapes.
    for params in ({"families": "turns", "session": "s-a1"}, {"families": "peers", "authors": "peer"},
                   {"families": "twicc"}, {"view": "messages"}):
        indexes = walk_indexes(params)
        assert indexes and set(indexes) == {None}, params
    # A filter that can never match reads nothing.
    assert timeline_feed._fetch_page(parse_request({"view": "without_turns", "families": "turns"})) == ([], False)


@pytest.mark.parametrize("scope", ["global", "one"])
def test_the_range_readers_keep_the_scope_driven_shapes(corpus, monkeypatch, scope):
    def refuse(request):
        raise AssertionError("a range reader must not read the kind-driven walks")

    monkeypatch.setattr(timeline_feed, "_page_walks", refuse)
    params = {"families": "turns", **scope_params(scope)}
    ordered = reference_rows(corpus, params)
    boundary_at = ordered[len(ordered) // 2].occurred_at
    boundary = format_occurred_at(boundary_at)
    expected = [row.id for row in reversed(ordered) if row.occurred_at > boundary_at]  # oldest first
    assert expected
    request = parse_request(params)
    native = native_timeline._read_range(request, boundary)
    assert [event["id"] for event in native["events"]] == expected
    main = timeline_feed._page_querysets(request)[0].filter(occurred_at__gt=T0)
    _, plan = plan_of(main)
    assert ("idx_timeline_project" if scope == "one" else "idx_timeline_occurred") in plan, plan
    assert "idx_timeline_kind_project" not in plan, plan
