"""``POST /api/sessions/rows/`` reads the rows of given root sessions in one request.

After a WebSocket outage (or a kept ``resync_required``), the frontend reads again the root rows the
reconciliation did not read: their frames may be lost. One request for all of them, not one per row,
and not the whole session list of every project.
"""

import asyncio

import orjson
import pytest
from django.test import RequestFactory

from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.views import SESSION_ROWS_MAX_IDS, session_rows

pytestmark = pytest.mark.django_db(transaction=True)


def _post(body):
    request = RequestFactory().post(
        "/api/sessions/rows/", data=orjson.dumps(body) if body is not None else b"not json",
        content_type="application/json")
    return asyncio.run(session_rows(request))


@pytest.fixture
def rows():
    project = Project.objects.create(id="rows-project", directory="/tmp/rows")
    other = Project.objects.create(id="rows-other", directory="/tmp/rows-other")
    root = Session.objects.create(id="root-a", file_path="root-a", project=project, provider=Provider.CLAUDE_CODE,
                                  title="A", user_message_count=1, last_line=12)
    Session.objects.create(id="root-b", file_path="root-b", project=other, provider=Provider.CODEX, title="B")
    Session.objects.create(id="hidden", file_path="hidden", project=project, provider=Provider.CLAUDE_CODE, hidden=True)
    Session.objects.create(id="child", file_path="child", project=project, provider=Provider.CLAUDE_CODE,
                           type=SessionType.SUBAGENT, parent_session=root)
    return project


def test_returns_the_visible_root_rows_of_the_given_ids(rows):
    response = _post({"ids": ["root-b", "root-a", "hidden", "child", "unknown"]})

    assert response.status_code == 200
    sessions = orjson.loads(response.content)["sessions"]
    # Hidden rows, subagents and unknown ids are left out; any project.
    assert sorted(session["id"] for session in sessions) == ["root-a", "root-b"]
    by_id = {session["id"]: session for session in sessions}
    assert by_id["root-a"]["last_line"] == 12
    assert by_id["root-a"]["title"] == "A"
    assert by_id["root-b"]["project_id"] == "rows-other"


def test_project_lookup_only_returns_ids_and_projects_of_visible_roots(rows):
    response = _post({"ids": ["root-a", "hidden", "child", "unknown"], "projects_only": True})
    assert orjson.loads(response.content) == {"sessions": [{"id": "root-a", "project_id": rows.id}]}


@pytest.mark.parametrize("body", [
    {},
    {"ids": []},
    {"ids": "root-a"},
    {"ids": ["root-a", 3]},
    {"ids": ["root-a", ""]},
    {"ids": [f"id-{index}" for index in range(SESSION_ROWS_MAX_IDS + 1)]},
    None,
])
def test_rejects_a_bad_body(rows, body):
    assert _post(body).status_code == 400


def test_accepts_the_maximum_number_of_ids(rows):
    ids = ["root-a", *(f"id-{index}" for index in range(SESSION_ROWS_MAX_IDS - 1))]
    response = _post({"ids": ids})
    assert response.status_code == 200
    assert [session["id"] for session in orjson.loads(response.content)["sessions"]] == ["root-a"]


def test_only_post(rows):
    assert asyncio.run(session_rows(RequestFactory().get("/api/sessions/rows/"))).status_code == 405


def test_the_route_is_matched_before_the_session_id_catch_all():
    from django.urls import resolve

    from twicc import views
    # ``api/sessions/<str:session_id>/`` would also match: ``rows`` must not reach ``session_by_id``.
    assert resolve("/api/sessions/rows/").func is views.session_rows
