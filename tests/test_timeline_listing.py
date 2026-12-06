"""Event selection must happen before cursor pagination."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.stored_row_copies import insert_copies
from tests.shared_rows import shared_rows
from tests.test_timeline_api import T0, make_event, make_instance_event
from twicc.core.models import Project, Session, TimelineEvent
from twicc.core.services.timeline_feed import parse_cursor
from twicc.core.services.timeline_listing import fetch_timeline_page
from twicc.pending_titles import pop_pending_title, set_pending_title

pytestmark = pytest.mark.django_db


def build_corpus():
    project = Project.objects.create(id="-timeline-listing", directory="/tmp/timeline-listing")
    for sid, fields in (
        ("visible", {}), ("hidden", {"hidden": True}),
        ("native", {"type": "subagent", "parent_session_id": "visible"}),
    ):
        Session.objects.create(id=sid, project=project, provider="codex", file_path=f"{sid}.jsonl", **fields)
    return project


@pytest.fixture
def corpus():
    return build_corpus()


def page(**kwargs):
    options = {
        "project_ids": None, "session_id": None, "selected_sessions": Session.objects.filter(hidden=False),
        "require_session_metadata": False, "include_instance": True, "limit": 20, "before": None,
    }
    options.update(kwargs)
    return fetch_timeline_page(**options)


def ids(body):
    return [row["id"] for row in body["items"]]


def test_empty_project_scope_never_means_global(corpus):
    make_instance_event()
    make_event(session_id="visible", project=corpus)
    assert page(project_ids=()) == {
        "items": [], "pagination": {"limit": 20, "has_more": False, "next_cursor": None},
        "sessions": {}, "projects": {},
    }


def test_keyset_ties_microseconds_and_insertions(corpus):
    rows = [make_event(session_id="visible", project=corpus, at=(i // 4) * 0.0001) for i in range(12)]
    first = page(limit=3)
    seen = ids(first)
    recent = make_event(session_id="visible", project=corpus, at=100)
    cursor = first["pagination"]["next_cursor"]
    for _ in range(5):
        body = page(limit=3, before=parse_cursor(cursor))
        seen.extend(ids(body))
        cursor = body["pagination"]["next_cursor"]
        if cursor is None:
            break
    assert seen == [r.id for r in reversed(rows)]
    assert recent.id not in seen
    assert len(set(seen)) == 12


def test_sparse_matches_fill_pages_before_lookahead(corpus):
    wanted = []
    for i in range(12):
        row = make_event(session_id="visible" if i % 3 == 0 else "hidden", project=corpus, at=i)
        if i % 3 == 0:
            wanted.append(row.id)
    first = page(limit=3)
    assert ids(first) == list(reversed(wanted))[:3]
    assert first["pagination"]["has_more"] is True
    second = page(limit=3, before=parse_cursor(first["pagination"]["next_cursor"]))
    assert ids(second) == wanted[:1]
    assert second["pagination"]["next_cursor"] is None


def test_instance_rows_merge_once_at_their_time_position(corpus):
    rows = [
        make_event(session_id="visible", project=corpus, at=0), make_instance_event(at=1),
        make_event(session_id="visible", project=corpus, at=2), make_instance_event(at=3),
    ]
    first = page(project_ids=(corpus.id,), limit=2)
    second = page(project_ids=(corpus.id,), limit=2, before=parse_cursor(first["pagination"]["next_cursor"]))
    assert ids(first) + ids(second) == [r.id for r in reversed(rows)]


def test_instance_rows_survive_without_eligible_session_history(corpus):
    make_event(session_id="hidden", project=corpus)
    instance = make_instance_event()
    assert ids(page(project_ids=(corpus.id,))) == [instance.id]


def test_missing_target_metadata_is_preserved_only_without_metadata_filters(corpus):
    orphan = make_event(session_id="missing", project=corpus)
    make_event(session_id="hidden", project=corpus)
    assert ids(page(project_ids=(corpus.id,))) == [orphan.id]
    assert ids(page(require_session_metadata=True, include_instance=False)) == []


def test_subagent_events_are_not_implicitly_dropped(corpus):
    row = make_event(session_id="native", project=corpus)
    assert ids(page()) == [row.id]


def test_target_visibility_does_not_filter_actor_references(corpus):
    row = make_event(session_id="visible", project=corpus, actor="agent", actor_ref="hidden")
    body = page()
    assert ids(body) == [row.id]
    assert body["sessions"]["hidden"]["hidden"] is True


def test_event_fields_and_side_table_match_existing_serialization(corpus):
    row = make_event(
        "session.created", session_id="visible", project=corpus, at=0.123456,
        data={"spawned_by": "hidden"},
    )
    set_pending_title("visible", "Pending timeline title")
    try:
        body = page()
        assert set(body["items"][0]) == {
            "id", "kind", "occurred_at", "precision", "actor", "via", "actor_ref", "actor_name", "reason",
            "data", "session_id", "project_id", "provider",
        }
        assert body["items"][0]["occurred_at"] == "2026-10-14T10:00:00.123456Z"
        assert body["items"][0]["id"] == row.id
        assert set(body["sessions"]) == {"visible", "hidden"}
        assert body["sessions"]["visible"]["title"] == "Pending timeline title"
    finally:
        pop_pending_title("visible")


def test_terminal_and_empty_pages_have_null_cursor(corpus):
    make_event(session_id="visible", project=corpus)
    assert page()["pagination"] == {"limit": 20, "has_more": False, "next_cursor": None}
    assert page(before=(T0 - timedelta(seconds=1), 0))["pagination"]["next_cursor"] is None


def test_cursor_survives_deleted_boundary_event(corpus):
    old = make_event(session_id="visible", project=corpus, at=0)
    newer = make_event(session_id="visible", project=corpus, at=1)
    cursor = page(limit=1)["pagination"]["next_cursor"]
    newer.delete()
    assert ids(page(before=parse_cursor(cursor))) == [old.id]


def test_listing_keeps_row_value_keyset(corpus, record_property):
    other = Project.objects.create(id="-timeline-other", directory="/tmp/timeline-other")
    make_event(session_id="visible", project=corpus)
    make_instance_event()
    with CaptureQueriesContext(connection) as captured:
        page(project_ids=(corpus.id, other.id), before=(T0 + timedelta(seconds=1), 100), limit=2)
    event_queries = [q["sql"] for q in captured if 'FROM "core_timelineevent"' in q["sql"]]
    assert len(event_queries) == 2
    for sql in event_queries:
        assert "(occurred_at, id) <" in sql
        assert "LIMIT 3" in sql
        with connection.cursor() as cursor:
            cursor.execute("EXPLAIN QUERY PLAN " + sql)
            record_property("listing_query_plan", str(cursor.fetchall()))


@pytest.fixture
def scoped(monkeypatch):
    main = Project.objects.create(id="-tl-rows-main", directory="/tmp/tl-rows-main")
    worktree = Project.objects.create(id="-tl-rows-wt", directory="/tmp/tl-rows-wt", worktree_of=main)
    other = Project.objects.create(id="-tl-rows-other", directory="/tmp/tl-rows-other")
    Session.objects.create(id="tl-rows-s", project=main, provider="codex", file_path="tl-rows-s.jsonl")
    rows = {
        "session": make_event(session_id="tl-rows-s", project=main, at=0),
        "main": make_event("peer_message.project_changed", session_id=None, project=main, provider=None, at=1),
        "worktree": make_event("peer_message.project_changed", session_id=None, project=worktree, provider=None, at=2),
        "other": make_event("peer_message.project_changed", session_id=None, project=other, provider=None, at=3),
        "instance": make_instance_event(at=4),
    }
    monkeypatch.setattr("twicc.workspaces.read_workspaces", lambda: {"workspaces": [
        {"id": "tl-rows-ws", "projectIds": [other.id]},
    ]})
    monkeypatch.setattr("twicc.cli._process_state.resolve_listing_twicc_pid", lambda: 4242)
    return {name: row.id for name, row in rows.items()}


def cli_rows(scoped, *args):
    from twicc.rpc.invoker import invoke

    response = invoke(["timeline", *args])
    assert response.exit_code == 0, response.error
    names = {row_id: name for name, row_id in scoped.items()}
    return {names[row["id"]] for row in response.result["items"]}


def test_cli_project_row_stays_in_its_project(scoped):
    assert cli_rows(scoped) == {"session", "main", "worktree", "other", "instance"}
    assert cli_rows(scoped, "--project=-tl-rows-main") == {"session", "main", "worktree", "instance"}
    assert cli_rows(scoped, "--project=-tl-rows-wt") == {"worktree", "instance"}
    assert cli_rows(scoped, "--workspace=tl-rows-ws") == {"other", "instance"}


def test_cli_session_filter_drops_project_rows(scoped):
    assert cli_rows(scoped, "--session=tl-rows-s") == {"session"}
    for flag in ("--provider=codex", "--annotation=team:not-exists", "--state=dead"):
        assert cli_rows(scoped, "--project=-tl-rows-main", flag) == {"session"}, flag


# -- A narrowing session selection (spec 3.6) -------------------------------------------------------------


def build_many_sessions():
    """The corpus, 2,001 more sessions with one event each, and one more event of ``ls-0005`` in another project."""
    corpus = build_corpus()
    other = Project.objects.create(id="-timeline-listing-other", directory="/tmp/timeline-listing-other")
    session_ids = [f"ls-{i:04d}" for i in range(2001)]
    first, others = session_ids[0], session_ids[1:]
    session = Session.objects.create(id=first, project=corpus, provider="codex", file_path=f"{first}.jsonl")
    insert_copies(session, ({"id": sid, "file_path": f"{sid}.jsonl"} for sid in others))
    event = TimelineEvent.objects.create(
        kind="turn.started", project=corpus, session_id=first, occurred_at=T0, provider="codex", actor="agent",
    )
    insert_copies(event, (
        {"session_id": sid, "occurred_at": T0 + timedelta(seconds=i)} for i, sid in enumerate(others, start=1)
    ))
    make_event(session_id="ls-0005", project=other, at=5000)
    return SimpleNamespace(corpus=corpus, session_ids=session_ids)


def event_statements(captured):
    return [q["sql"] for q in captured if 'FROM "core_timelineevent"' in q["sql"]]


@pytest.fixture(scope="class")
def many(django_db_setup, django_db_blocker):
    """The rows of ``build_many_sessions``, built once for ``TestManySessions`` (see ``tests/shared_rows.py``)."""
    with shared_rows(django_db_blocker, build_many_sessions) as rows:
        yield rows


class TestManySessions:
    """The tests that read the 2,001 sessions. They share the rows: no test here writes a row another one reads."""

    @pytest.mark.parametrize("size", [2000, 2001])
    def test_a_narrow_selection_returns_the_same_items(self, many, size):
        corpus, many_sessions = many.corpus, many.session_ids
        wanted_sessions = set(many_sessions[:size])
        selected = Session.objects.filter(id__in=many_sessions[:size])
        reference = [
            row.id
            for row in sorted(TimelineEvent.objects.all(), key=lambda row: (row.occurred_at, row.id), reverse=True)
            if row.session_id in wanted_sessions and row.project_id == corpus.id
        ]
        options = {
            "selected_sessions": selected, "require_session_metadata": True, "include_instance": False,
            "project_ids": (corpus.id,), "limit": 20,
        }
        first = page(**options)
        second = page(**options, before=parse_cursor(first["pagination"]["next_cursor"]))
        assert ids(first) == reference[:20]
        assert ids(second) == reference[20:40]

    @pytest.mark.parametrize("size", [2000, 2001])
    def test_a_narrow_selection_drives_the_session_index(self, many, size):
        corpus, many_sessions = many.corpus, many.session_ids
        with CaptureQueriesContext(connection) as captured:
            page(
                selected_sessions=Session.objects.filter(id__in=many_sessions[:size]), require_session_metadata=True,
                include_instance=False, project_ids=(corpus.id,),
            )
        [sql] = event_statements(captured)
        if size == 2000:
            assert 'INDEXED BY "idx_timeline_session"' in sql
            assert "IN (SELECT" not in sql
            with connection.cursor() as cursor:
                cursor.execute("EXPLAIN QUERY PLAN " + sql)
                plan = " | ".join(str(row[-1]) for row in cursor.fetchall())
            assert "USING INDEX idx_timeline_session (" in plan, plan
        else:
            assert "IN (SELECT" in sql
            assert "INDEXED BY" not in sql

    def test_a_narrow_selection_keeps_the_project_scope(self, many):
        corpus = many.corpus
        options = {
            "selected_sessions": Session.objects.filter(id="ls-0005"), "require_session_metadata": True,
            "include_instance": False,
        }
        rows = {row.project_id: row.id for row in TimelineEvent.objects.filter(session_id="ls-0005")}
        assert ids(page(**options, project_ids=(corpus.id,))) == [rows[corpus.id]]
        assert ids(page(**options, project_ids=None)) == [rows["-timeline-listing-other"], rows[corpus.id]]

    def test_the_selection_ids_are_read_without_a_sort(self, many):
        many_sessions = many.session_ids
        with CaptureQueriesContext(connection) as captured:
            page(
                selected_sessions=Session.objects.filter(id__in=many_sessions[:10]), require_session_metadata=True,
                include_instance=False,
            )
        [sql] = [q["sql"] for q in captured if 'FROM "core_session"' in q["sql"] and "LIMIT 2001" in q["sql"]]
        assert "ORDER BY" not in sql


def test_an_empty_narrow_selection_reads_no_events(corpus):
    make_event(session_id="visible", project=corpus)
    with CaptureQueriesContext(connection) as captured:
        body = page(
            selected_sessions=Session.objects.filter(id="none"), require_session_metadata=True,
            include_instance=False,
        )
    assert event_statements(captured) == []
    assert body["items"] == []
    assert body["pagination"] == {"limit": 20, "has_more": False, "next_cursor": None}


def test_an_empty_project_scope_reads_no_session_ids(corpus):
    with CaptureQueriesContext(connection) as captured:
        page(project_ids=(), require_session_metadata=True, include_instance=False)
    assert not [q["sql"] for q in captured if "LIMIT 2001" in q["sql"]]
