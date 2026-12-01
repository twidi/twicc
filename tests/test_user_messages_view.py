"""``user-messages/``: the composer history reads its messages' content in pages, not one by one."""

import orjson
import pytest
from asgiref.sync import async_to_sync
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext

from twicc import views
from twicc.core.enums import ItemKind
from twicc.core.models import Project, Session, SessionItem

# Committed rows: the content dictionaries are cached only outside a transaction, as in production.
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def session():
    project = Project.objects.create(id="-user-messages", directory="/tmp/user-messages")
    return Session.objects.create(id="user-messages", project=project, file_path="user-messages.jsonl",
                                  provider="claude_code")


def add_messages(session, content_row_factory, indexes):
    for index in indexes:
        record = orjson.dumps({"type": "user", "message": {"role": "user", "content": f"prompt {index}"}}).decode()
        stored = {"current_content": content_row_factory(record, index % 2 == 0, "claude_code")} if index % 3 else {
            "content": record}
        SessionItem.objects.create(session=session, line_num=index + 1, kind=ItemKind.USER_MESSAGE, **stored)


def fetch(session):
    request = RequestFactory().get(f"/api/projects/{session.project_id}/sessions/{session.id}/user-messages/")
    # async_to_sync from this thread runs the view's sync parts here, on this connection.
    with CaptureQueriesContext(connection) as captured:
        response = async_to_sync(views.user_messages)(request, session.project_id, session.id)
    assert response.status_code == 200
    return orjson.loads(response.content)["messages"], len(captured.captured_queries)


def test_the_statement_count_does_not_grow_with_the_messages(session, content_row_factory):
    add_messages(session, content_row_factory, range(3))
    fetch(session)  # Warm the process-wide compression dictionary cache.
    _, few = fetch(session)
    add_messages(session, content_row_factory, range(3, 30))
    messages, many = fetch(session)
    assert [message["text"] for message in messages] == [f"prompt {index}" for index in range(30)]
    assert [message["line_num"] for message in messages] == list(range(1, 31))
    assert many == few
