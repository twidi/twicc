"""Tests for the pagination envelope shared by every listing command.

The payload is ``{"items": [...], "pagination": {...}}`` carrying the same four
keys on every command, so a caller never has to probe for the next page.
``--paginated`` is an accepted no-op, so the commands under test take no flag.
"""

from __future__ import annotations

from datetime import timedelta

import orjson
import pytest
import typer
from django.utils import timezone

from tests.content_storage_helpers import prepare_plaintext_search
from twicc.cli import projects as cli_projects
from twicc.cli import session as cli_session
from twicc.cli import sessions as cli_sessions
from twicc.cli import share as cli_share
from twicc.core.enums import ItemKind
from twicc.core.models import Project, Session, SessionItem, SessionType, Share


@pytest.fixture
def project(db):
    return Project.objects.create(
        id="-tmp-twicc-pagination", directory="/tmp/twicc-pagination",
    )


def make_sessions(project, count):
    now = timezone.now()
    return Session.objects.bulk_create([
        Session(
            id=f"pg-sess-{i}",
            project=project,
            provider="claude_code",
            file_path=f"pg-sess-{i}.jsonl",
            type=SessionType.SESSION,
            created_at=now + timedelta(minutes=i),
            mtime=1000 + i,
            last_line=1,
            user_message_count=1,
        )
        for i in range(count)
    ])


def read(capsysbinary):
    return orjson.loads(capsysbinary.readouterr().out)


def items_of(capsysbinary):
    return read(capsysbinary)["items"]


# --- The envelope ------------------------------------------------------------


def test_envelope_reports_the_window_and_the_total(project, capsysbinary):
    make_sessions(project, 5)
    cli_sessions.main(project=project.id, limit=2)
    payload = read(capsysbinary)
    assert len(payload["items"]) == 2
    assert payload["pagination"] == {
        "limit": 2, "offset": 0, "total": 5, "has_more": True,
    }


def test_has_more_is_false_on_the_last_page(project, capsysbinary):
    make_sessions(project, 5)
    cli_sessions.main(project=project.id, limit=2, offset=4)
    payload = read(capsysbinary)
    assert len(payload["items"]) == 1
    assert payload["pagination"]["has_more"] is False


def test_an_offset_past_the_end_yields_an_empty_page_not_an_error(project, capsysbinary):
    make_sessions(project, 3)
    cli_sessions.main(project=project.id, limit=2, offset=99)
    payload = read(capsysbinary)
    assert payload["items"] == []
    assert payload["pagination"] == {
        "limit": 2, "offset": 99, "total": 3, "has_more": False,
    }


def test_every_listing_carries_the_same_four_pagination_keys(project, capsysbinary):
    make_sessions(project, 2)
    expected = {"limit", "offset", "total", "has_more"}
    for call in (
        lambda: cli_sessions.main(project=project.id, limit=1),
        lambda: cli_projects.main(limit=1),
    ):
        call()
        assert set(read(capsysbinary)["pagination"]) == expected


# --- session messages: the two branches window different things --------------


def make_messages(session, count, *, empty_from=None):
    """``count`` user messages; those from ``empty_from`` on extract to nothing."""
    items = []
    for i in range(count):
        blank = empty_from is not None and i >= empty_from
        content = {
            "type": "user",
            "message": {"role": "user", "content": [] if blank else [
                {"type": "text", "text": f"message {i} django"},
            ]},
        }
        items.append(SessionItem(
            session=session,
            line_num=i + 1,
            kind=ItemKind.USER_MESSAGE,
            content=orjson.dumps(content).decode(),
        ))
    SessionItem.objects.bulk_create(items)




def test_messages_tail_reports_its_window_and_points_backwards(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_messages(session, 10)
    cli_session.messages(session.id, tail=3)
    payload = read(capsysbinary)
    assert len(payload["items"]) == 3
    # The window covers the last three; ``has_more`` means "seven remain before".
    assert payload["pagination"] == {
        "limit": 3, "offset": 7, "total": 10, "has_more": True,
    }


def test_messages_tail_covering_everything_has_nothing_before_it(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_messages(session, 2)
    cli_session.messages(session.id, tail=5)
    assert read(capsysbinary)["pagination"]["has_more"] is False


def test_messages_contains_counts_extracted_messages_exactly(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_messages(session, 5, empty_from=3)
    prepare_plaintext_search(session)
    cli_session.messages(session.id, contains=["django"], limit=2)
    payload = read(capsysbinary)
    # The window sits on the extracted messages: the two dropped ones are not
    # counted, and a full page is really full.
    assert len(payload["items"]) == 2
    assert payload["pagination"]["total"] == 3
    assert payload["pagination"]["has_more"] is True


def test_messages_without_contains_counts_raw_items(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_messages(session, 5, empty_from=3)
    cli_session.messages(session.id, limit=4)
    payload = read(capsysbinary)
    # The window sits on raw items, so the page shrinks on extraction and the
    # total counts the two items that yield no text. Documented, and only ever
    # over-reporting: no message can hide behind a ``has_more: false``.
    assert len(payload["items"]) == 3
    assert payload["pagination"]["total"] == 5
    assert payload["pagination"]["has_more"] is True


# --- share list: the revoked filter belongs to the query ---------------------


def make_shares(session, count, *, revoked_from=None):
    now = timezone.now()
    for i in range(count):
        Share.objects.create(
            kind="session",
            session=session,
            token=f"pg-token-{i}",
            created_at=now + timedelta(minutes=i),
            revoked_at=(
                now if revoked_from is not None and i >= revoked_from else None
            ),
        )


def test_share_pages_are_full_even_when_rows_are_revoked(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_shares(session, 6, revoked_from=2)
    cli_share.list_main(limit=2)
    payload = read(capsysbinary)
    # Four rows are revoked; only the two live ones exist, and the page says so
    # rather than silently shrinking after the window was applied.
    assert len(payload["items"]) == 2
    assert payload["pagination"]["total"] == 2
    assert payload["pagination"]["has_more"] is False


def test_share_include_revoked_widens_the_total(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_shares(session, 6, revoked_from=2)
    cli_share.list_main(limit=2, include_revoked=True)
    payload = read(capsysbinary)
    assert payload["pagination"]["total"] == 6
    assert payload["pagination"]["has_more"] is True


# --- session content: a window on top of the range ---------------------------


def make_items(session, count, *, needle="django"):
    """``count`` raw items; the even ones carry ``needle``."""
    SessionItem.objects.bulk_create([
        SessionItem(
            session=session,
            line_num=i + 1,
            kind=ItemKind.USER_MESSAGE,
            content=orjson.dumps(
                {"type": "user", "note": f"item {i}" + (f" {needle}" if i % 2 == 0 else "")},
            ).decode(),
        )
        for i in range(count)
    ])




def test_content_accepts_a_window_as_the_only_selector(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_items(session, 10)
    cli_session.content(session.id, limit=3)
    assert len(items_of(capsysbinary)) == 3


def test_content_range_and_window_stack(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_items(session, 20)
    cli_session.content(session.id, range_str="5-14", limit=3, offset=2)
    rows = items_of(capsysbinary)
    # The range picks lines 5..14, then the window takes the 3rd, 4th and 5th.
    assert [r["line_num"] for r in rows] == [7, 8, 9]


def test_content_window_ranks_matches_not_lines(project, capsysbinary):
    """The range is an address in the JSONL; the window is a rank in the matches."""
    session = make_sessions(project, 1)[0]
    make_items(session, 20)
    prepare_plaintext_search(session)
    cli_session.content(session.id, contains=["django"], limit=3)
    rows = items_of(capsysbinary)
    # Every other item matches, so three matches span six lines.
    assert [r["line_num"] for r in rows] == [1, 3, 5]


def test_content_no_match_is_an_empty_list_not_an_error(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_items(session, 4)
    prepare_plaintext_search(session)
    cli_session.content(session.id, contains=["nothing-matches-this"])
    assert items_of(capsysbinary) == []


def test_content_envelope_counts_the_matches(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_items(session, 20)
    prepare_plaintext_search(session)
    cli_session.content(session.id, contains=["django"], limit=4)
    payload = read(capsysbinary)
    assert len(payload["items"]) == 4
    assert payload["pagination"] == {
        "limit": 4, "offset": 0, "total": 10, "has_more": True,
    }


def test_content_envelope_past_the_end_is_an_empty_page(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_items(session, 6)
    cli_session.content(session.id, limit=2, offset=99)
    payload = read(capsysbinary)
    assert payload["items"] == []
    assert payload["pagination"]["has_more"] is False


# --- the default page size ---------------------------------------------------


def test_messages_page_at_the_default_size(project, capsysbinary):
    """``messages`` and ``content`` page at the default size; a page that is
    not bounded would make ``has_more`` a vacuous ``false``."""
    session = make_sessions(project, 1)[0]
    make_messages(session, 60)
    cli_session.messages(session.id)
    payload = read(capsysbinary)
    assert len(payload["items"]) == 20
    assert payload["pagination"] == {
        "limit": 20, "offset": 0, "total": 60, "has_more": True,
    }


def test_an_explicit_limit_always_wins(project, capsysbinary):
    make_sessions(project, 60)
    cli_sessions.main(project=project.id, limit=3)
    payload = read(capsysbinary)
    assert len(payload["items"]) == 3
    assert payload["pagination"]["limit"] == 3


def test_tail_keeps_its_own_window(project, capsysbinary):
    """``--tail`` sizes the window itself; the default page size must not replace it."""
    session = make_sessions(project, 1)[0]
    make_messages(session, 60)
    cli_session.messages(session.id, tail=3)
    assert read(capsysbinary)["pagination"]["limit"] == 3


def test_tail_and_limit_stay_mutually_exclusive(project):
    session = make_sessions(project, 1)[0]
    make_messages(session, 10)
    with pytest.raises(typer.Exit):
        cli_session.messages(session.id, tail=3, limit=5)




# --- session content: --tail reaches the end without knowing where it is -----


def test_content_tail_returns_the_last_matches(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_items(session, 20)
    cli_session.content(session.id, tail=3)
    assert [r["line_num"] for r in items_of(capsysbinary)] == [18, 19, 20]


def test_content_tail_works_on_a_filtered_result(project, capsysbinary):
    """The point of --tail: the end of a filtered result has no line address."""
    session = make_sessions(project, 1)[0]
    make_items(session, 20)
    prepare_plaintext_search(session)
    cli_session.content(session.id, contains=["django"], tail=3)
    payload = read(capsysbinary)
    # Every other item matches, so the last three matches are lines 15, 17, 19.
    assert [r["line_num"] for r in payload["items"]] == [15, 17, 19]
    assert payload["pagination"] == {
        "limit": 3, "offset": 7, "total": 10, "has_more": True,
    }


def test_content_tail_covering_everything_has_nothing_before_it(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_items(session, 4)
    cli_session.content(session.id, tail=50)
    payload = read(capsysbinary)
    assert len(payload["items"]) == 4
    assert payload["pagination"]["offset"] == 0
    assert payload["pagination"]["has_more"] is False


def test_content_tail_is_exclusive_with_the_window(project):
    session = make_sessions(project, 1)[0]
    make_items(session, 10)
    with pytest.raises(typer.Exit):
        cli_session.content(session.id, tail=3, limit=5)
    with pytest.raises(typer.Exit):
        cli_session.content(session.id, tail=3, offset=2)


def test_content_tail_must_be_positive(project):
    session = make_sessions(project, 1)[0]
    make_items(session, 10)
    with pytest.raises(typer.Exit):
        cli_session.content(session.id, tail=0)


def test_content_tail_is_a_selector_on_its_own(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_items(session, 10)
    cli_session.content(session.id, tail=2)
    assert len(items_of(capsysbinary)) == 2




# --- the reduced listing projection -----------------------------------------


def test_the_reduced_projection_keeps_only_the_listing_fields(project, capsysbinary):
    from twicc.core.serializers import SESSION_LISTING_FIELDS

    make_sessions(project, 1)
    cli_sessions.main(project=project.id)
    row = items_of(capsysbinary)[0]
    # ``process`` is joined on top of the projection, not part of it — it comes
    # from ProcessRun, which the query-free serializer cannot read.
    assert set(row) == set(SESSION_LISTING_FIELDS) | {"process"}


def test_full_returns_the_whole_payload(project, capsysbinary):
    make_sessions(project, 1)
    cli_sessions.main(project=project.id, full=True)
    row = items_of(capsysbinary)[0]
    assert "layout" in row and "tasks" in row, "the full payload is untouched"


def test_the_reduced_projection_drops_the_payloads_a_caller_can_fetch(project, capsysbinary):
    """Each dropped blob leaves a `has_*` flag behind, so nothing becomes
    invisible — only deferred."""
    make_sessions(project, 1)
    cli_sessions.main(project=project.id)
    row = items_of(capsysbinary)[0]
    for dropped, flag in (("tasks", "has_tasks"), ("goals", "has_goals"),
                          ("plan_paths", "has_plan")):
        assert dropped not in row
        assert flag in row
    assert "layout" not in row


def test_the_reduced_projection_keeps_the_state_a_caller_filtered_on(project, capsysbinary):
    """`--include-archived` would be useless if the rows could not say which
    ones are archived."""
    sessions = make_sessions(project, 2)
    sessions[0].archived = True
    sessions[0].save(update_fields=["archived"])
    cli_sessions.main(project=project.id, archived=True)
    rows = items_of(capsysbinary)
    assert {r["archived"] for r in rows} == {True, False}


def test_the_reduced_projection_rides_in_the_envelope(project, capsysbinary):
    make_sessions(project, 3)
    cli_sessions.main(project=project.id, limit=2)
    payload = read(capsysbinary)
    assert payload["pagination"]["total"] == 3
    assert all("layout" not in item for item in payload["items"])


def test_the_reduced_projection_applies_to_the_subagent_listing(project, capsysbinary):
    parent, child = make_sessions(project, 2)
    child.parent_session = parent
    child.type = SessionType.SUBAGENT
    child.save(update_fields=["parent_session", "type"])
    cli_session.agents(parent.id)
    rows = items_of(capsysbinary)
    assert len(rows) == 1
    assert "layout" not in rows[0]


def test_the_has_flags_report_the_blobs_they_stand_for(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    session.tasks = {"provider": "claude_code", "items": [{"status": "pending"}]}
    session.goals = [{"text": "ship it"}]
    session.save(update_fields=["tasks", "goals"])
    cli_sessions.main(project=project.id)
    row = items_of(capsysbinary)[0]
    assert row["has_tasks"] is True
    assert row["has_goals"] is True


def test_the_has_flags_are_present_in_the_full_payload_too(project, capsysbinary):
    """They are serializer fields, not an invention of the reduced projection."""
    make_sessions(project, 1)
    cli_sessions.main(project=project.id, full=True)
    row = items_of(capsysbinary)[0]
    assert row["has_tasks"] is False
    assert row["has_goals"] is False


# --- session workflows: the trace is opt-in ---------------------------------


def make_workflow(session, run_id, *, agents=40):
    """A run whose envelope carries the runtime's full shape, trace included."""
    from twicc.core.models import Workflow

    raw = {
        "runId": run_id,
        "workflowName": "probe",
        "summary": "a probe run",
        "status": "completed",
        "statusKind": "completed",
        "timestamp": "2026-06-28T21:47:53.744Z",
        "startTime": 1782683197579,
        "durationMs": 76164,
        "agentCount": agents,
        "totalTokens": 192319,
        "totalToolCalls": 18,
        "defaultModel": "claude-opus-5",
        "scriptPath": "/tmp/probe.js",
        "taskId": "wcb46mokl",
        "phases": [{"title": "One", "detail": "d"}],
        "phaseCompletion": {"total": 1, "completed": 1, "allCompleted": True},
        "error": None,
        # The five heavy ones.
        "result": {"answer": "x" * 2000},
        "script": "y" * 4000,
        "logs": ["z" * 100] * 20,
        "args": "a" * 500,
        "workflowProgress": [
            {"type": "workflow_agent", "agentId": f"a{i}", "state": "completed",
             "promptPreview": "p" * 1500, "resultPreview": {"out": "r" * 2500}}
            for i in range(agents)
        ],
    }
    return Workflow.objects.create(
        session=session, run_id=run_id, raw_json=orjson.dumps(raw).decode(),
    )


def test_workflows_omit_the_trace_by_default(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_workflow(session, "wf_probe")
    cli_session.workflows(session.id)
    row = items_of(capsysbinary)[0]
    for heavy in ("workflowProgress", "script", "logs", "args", "result"):
        assert heavy not in row


def test_workflows_keep_everything_needed_to_choose_a_run(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_workflow(session, "wf_probe")
    cli_session.workflows(session.id)
    row = items_of(capsysbinary)[0]
    for kept in ("id", "workflowName", "summary", "status", "statusKind", "durationMs",
                 "agentCount", "totalTokens", "totalToolCalls", "phases",
                 "phaseCompletion", "scriptPath", "defaultModel"):
        assert kept in row, kept


def test_workflows_keep_an_unknown_key_by_default(project, capsysbinary):
    """A denylist, not an allowlist: the envelope's shape is the Claude Code
    runtime's, so a key it adds later is most likely general info and belongs in
    the listing rather than silently disappearing from it."""
    from twicc.core.models import Workflow

    session = make_sessions(project, 1)[0]
    Workflow.objects.create(
        session=session, run_id="wf_new",
        raw_json=orjson.dumps({"runId": "wf_new", "retryCount": 3}).decode(),
    )
    cli_session.workflows(session.id)
    row = items_of(capsysbinary)[0]
    assert row["retryCount"] == 3


def test_workflows_result_flag_adds_only_the_result(project, capsysbinary):
    session = make_sessions(project, 1)[0]
    make_workflow(session, "wf_probe")
    cli_session.workflows(session.id, result=True)
    row = items_of(capsysbinary)[0]
    assert "result" in row
    assert "workflowProgress" not in row


def test_workflows_full_flag_reproduces_the_envelope_verbatim(project, capsysbinary):
    """`--full` is also the compatibility path for anyone reading the old shape."""
    session = make_sessions(project, 1)[0]
    make_workflow(session, "wf_probe")
    cli_session.workflows(session.id, full=True)
    row = items_of(capsysbinary)[0]
    for heavy in ("workflowProgress", "script", "logs", "args", "result"):
        assert heavy in row
    assert len(row["workflowProgress"]) == 40


def test_the_default_listing_stays_small(project, capsysbinary):
    """The guard the denylist needs: if a future runtime key is a blob, this
    fails instead of the default quietly growing back to megabytes."""
    session = make_sessions(project, 1)[0]
    for i in range(20):
        make_workflow(session, f"wf_{i}")
    cli_session.workflows(session.id, limit=20)
    payload = capsysbinary.readouterr().out
    assert len(payload) < 20 * 4096, f"{len(payload)} bytes for 20 runs"


# --- sessions get: the same projection, placeholders included ---------------


def test_batch_lookup_takes_the_same_projection(project, capsysbinary):
    from twicc.cli import sessions_get as cli_sessions_get
    from twicc.core.serializers import SESSION_LISTING_FIELDS

    session = make_sessions(project, 1)[0]
    cli_sessions_get.main([session.id])
    row = items_of(capsysbinary)[0]
    assert set(row) == set(SESSION_LISTING_FIELDS) | {"known", "process"}


def test_batch_lookup_projects_its_placeholders_too(project, capsysbinary):
    """A batch whose rows changed shape depending on whether the id resolved
    would be worse than no projection at all."""
    from twicc.cli import sessions_get as cli_sessions_get

    session = make_sessions(project, 1)[0]
    cli_sessions_get.main([session.id, "no-such-session"])
    found, missing = items_of(capsysbinary)
    assert found["known"] is True and missing["known"] is False
    assert set(found) == set(missing)
    assert missing["id"] == "no-such-session"


def test_batch_lookup_full_returns_the_whole_payload(project, capsysbinary):
    from twicc.cli import sessions_get as cli_sessions_get

    session = make_sessions(project, 1)[0]
    cli_sessions_get.main([session.id], full=True)
    assert "layout" in items_of(capsysbinary)[0]
