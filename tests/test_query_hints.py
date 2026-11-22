"""``with_index``: force a timeline index by name on a sliced queryset."""

import pytest
from django.db import OperationalError

from tests.test_timeline_api import make_event
from twicc.core.models import Project, Session, TimelineEvent
from twicc.core.query_hints import with_index
from twicc.core.services.timeline_feed import visible_sessions_q

pytestmark = pytest.mark.django_db


def test_with_index_inserts_the_clause_once_after_the_table():
    for at in range(4):
        make_event("turn.started", at=at + 0.123456)
    make_event("turn.ended", at=10)
    queryset = TimelineEvent.objects.filter(kind__in=["turn.started"]).order_by("-occurred_at", "-id")[:5]

    raw = with_index(queryset, "idx_timeline_kind")

    assert raw.raw_query.count('INDEXED BY "idx_timeline_kind"') == 1
    assert 'FROM "core_timelineevent" INDEXED BY "idx_timeline_kind"' in raw.raw_query
    raw_rows = list(raw)
    orm_rows = list(queryset)
    assert [event.id for event in raw_rows] == [event.id for event in orm_rows]
    assert len(raw_rows) == 4
    assert raw_rows[0].occurred_at == orm_rows[0].occurred_at
    assert raw_rows[0].occurred_at.tzinfo is not None


def test_with_index_keeps_subqueries_on_other_tables():
    project = Project.objects.create(id="-qh-project", directory="/tmp/qh-project")
    Session.objects.create(id="hidden", file_path="hidden.jsonl", project=project, hidden=True)
    shown = make_event("turn.started", session_id="shown", at=1)
    make_event("turn.started", session_id="hidden", at=2)
    queryset = (
        TimelineEvent.objects.filter(kind__in=["turn.started"])
        .filter(visible_sessions_q())
        .order_by("-occurred_at", "-id")[:5]
    )

    raw = with_index(queryset, "idx_timeline_kind")

    assert 'FROM "core_session" "U0"' in raw.raw_query
    assert raw.raw_query.count('INDEXED BY "idx_timeline_kind"') == 1
    assert [event.id for event in raw] == [shown.id]


def test_with_index_refuses_a_query_without_the_timeline_table():
    with pytest.raises(ValueError):
        with_index(Session.objects.order_by()[:1], "idx_timeline_kind")


def test_with_index_refuses_a_repeated_timeline_table():
    queryset = TimelineEvent.objects.filter(id__in=TimelineEvent.objects.values("id"))[:1]
    with pytest.raises(ValueError):
        with_index(queryset, "idx_timeline_kind")


def test_a_missing_index_is_an_sql_error():
    make_event(at=0)
    with pytest.raises(OperationalError):
        list(with_index(TimelineEvent.objects.order_by("-id")[:1], "idx_nope"))


def test_with_index_refuses_another_model_with_a_timeline_subquery():
    queryset = Session.objects.filter(id__in=TimelineEvent.objects.values("session_id"))[:1]
    with pytest.raises(ValueError, match="TimelineEvent queryset"):
        with_index(queryset, "idx_timeline_kind")


@pytest.mark.parametrize("index_name", ['idx" OR 1', "idx_timeline_kind; DROP", "", "idx-kind"])
def test_with_index_refuses_an_index_name_that_is_not_an_identifier(index_name):
    with pytest.raises(ValueError, match="plain index name"):
        with_index(TimelineEvent.objects.order_by("-id")[:1], index_name)
