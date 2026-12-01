"""``aggregate_tool_states``: the per-call state payload of the ``tool-states`` views (owner and share).

Each call reports its result count, its latest result time, its greatest error
and extra (the SQL ``MAX`` of the stored strings), the extra's error provenance
taken from the row of the selected error, and every result line in
``(line, row id)`` order. Calls come in ``tool_use_id`` order. The whole
payload is read in one statement, whatever the number of calls.
"""

from datetime import UTC, datetime, timedelta

import orjson
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from twicc.core.models import Project, Session, ToolResultLink
from twicc.core.session_queries import aggregate_tool_states

pytestmark = pytest.mark.django_db

T0 = datetime(2026, 11, 3, 9, 30, tzinfo=UTC)


@pytest.fixture
def session():
    project = Project.objects.create(id="tool-states", directory="/tmp/tool-states")
    return Session.objects.create(id="tool-states-session", project=project, file_path="tool-states.jsonl",
                                  provider="codex")


def link(session, tool, line, *, at=None, error=None, extra=None, use_line=1):
    return ToolResultLink.objects.create(session=session, tool_use_id=tool, tool_use_line_num=use_line,
                                         tool_result_line_num=line, tool_result_at=at, error=error, extra=extra)


def test_each_call_reports_its_aggregates_in_tool_use_id_order(session):
    link(session, "call_b", 12, at=T0 + timedelta(seconds=5), extra='{"lines": 3}')
    link(session, "call_b", 10, at=T0 + timedelta(seconds=7, microseconds=250), extra='{"lines": 9}')
    link(session, "call_b", 10, at=None, extra=None)
    link(session, "call_a", 4, at=T0, error="boom", extra='{"exit": 1}')
    link(session, "call_c", 2)  # the first result line: still listed last
    tools = aggregate_tool_states(ToolResultLink.objects.filter(session=session))
    assert list(tools) == ["call_a", "call_b", "call_c"]
    assert tools["call_a"] == {
        "result_count": 1, "completed_at": T0.isoformat(), "error": "boom", "extra": '{"exit": 1}',
        "tool_result_line_nums": [4],
    }
    assert tools["call_b"] == {
        "result_count": 3, "completed_at": (T0 + timedelta(seconds=7, microseconds=250)).isoformat(),
        "error": None, "extra": '{"lines": 9}',  # the greatest string, not the latest row
        "tool_result_line_nums": [10, 10, 12],
    }
    assert tools["call_c"] == {
        "result_count": 1, "completed_at": None, "error": None, "extra": None, "tool_result_line_nums": [2],
    }


def test_the_greatest_error_keeps_the_provenance_of_its_own_row(session):
    chosen = {"kind": "chosen"}
    link(session, "call", 3, error="b-error", extra=orjson.dumps({"z": 1, "error_ui_message": chosen}).decode())
    link(session, "call", 2, error="a-error", extra=orjson.dumps({"zz": 1, "error_ui_message": {"kind": "no"}}).decode())
    link(session, "call", 1, error="b-error", extra=orjson.dumps({"a": 1, "error_ui_message": {"kind": "later id"}}).decode())
    tools = aggregate_tool_states(ToolResultLink.objects.filter(session=session))
    assert tools["call"]["error"] == "b-error"
    # The richest extra (greatest string) keeps the provenance of the selected
    # error: the greatest error, and among equal errors the smallest row id.
    assert orjson.loads(tools["call"]["extra"]) == {"zz": 1, "error_ui_message": chosen}
    assert tools["call"]["tool_result_line_nums"] == [1, 2, 3]


def test_an_extra_without_an_error_drops_a_stale_provenance(session):
    link(session, "call", 1, extra=orjson.dumps({"a": 1, "error_ui_message": {"kind": "stale"}}).decode())
    link(session, "plain", 2, extra='{"b": 2}')
    link(session, "list", 3, extra="[1, 2]")
    link(session, "broken", 4, extra="{not json")
    link(session, "escaped", 5, extra='{"a": 1, "error_ui_m\\u0065ssage": {"kind": "stale"}}')
    tools = aggregate_tool_states(ToolResultLink.objects.filter(session=session))
    assert orjson.loads(tools["call"]["extra"]) == {"a": 1}
    assert tools["plain"]["extra"] == '{"b": 2}'
    assert tools["list"]["extra"] == "[1, 2]"
    assert tools["broken"]["extra"] == "{not json"
    assert orjson.loads(tools["escaped"]["extra"]) == {"a": 1}


def test_a_restricted_queryset_aggregates_only_its_rows(session):
    link(session, "call", 1, at=T0, use_line=1)
    link(session, "call", 9, at=T0 + timedelta(hours=1), error="late", use_line=1)
    tools = aggregate_tool_states(ToolResultLink.objects.filter(session=session, tool_result_line_num__lte=5))
    assert tools == {"call": {"result_count": 1, "completed_at": T0.isoformat(), "error": None, "extra": None,
                              "tool_result_line_nums": [1]}}


def test_the_payload_is_read_in_one_statement(session):
    for index in range(30):
        link(session, f"call_{index:02d}", index, at=T0, error="e" if index % 7 == 0 else None)
    with CaptureQueriesContext(connection) as captured:
        tools = aggregate_tool_states(ToolResultLink.objects.filter(session=session))
    assert len(tools) == 30
    assert len(captured.captured_queries) == 1


def test_the_python_aggregation_matches_the_sql_aggregates(session):
    """``aggregate_tool_states`` (Python, the views) and ``TOOL_STATE_ANNOTATIONS``
    (SQL, the live broadcast's ``aggregate_tool_state``) must not drift apart."""
    import random

    from twicc.core.session_queries import TOOL_STATE_ANNOTATIONS, aggregate_tool_state

    rng = random.Random(7)
    tool_ids = ["a", "B", "b", "Z", "é", "é", "😀", "call_10", "call_9", "toolu_x", "", " ", "a\x00b"]
    errors = [None, None, None, "", "boom", "Boom", "é", "zzz"]
    extras = [None, None, "", "{}", "[1]", "{not json", '{"x":1}', '{"error_ui_message": null}',
              '{"error_ui_message": {"k": "a"}}', '{"error_ui_m\\u0065ssage": {"k": "esc"}}',
              '{"nested": {"error_ui_message": 1}}', '{"a": "error_ui_message"}',
              '{"error_ui_message": {"k": "b"}, "z": 2}', '"str"', "null"]
    rows = []
    for _ in range(1500):
        result_at = rng.choice([
            None,
            T0 + timedelta(seconds=rng.randint(0, 50)),  # stored without microseconds (19 chars)
            T0 + timedelta(seconds=rng.randint(0, 50), microseconds=rng.randint(1, 999_999)),  # 26 chars
        ])
        rows.append(ToolResultLink(session=session, tool_use_id=rng.choice(tool_ids),
                                   tool_use_line_num=rng.randint(1, 40), tool_result_line_num=rng.randint(1, 60),
                                   tool_result_at=result_at, error=rng.choice(errors), extra=rng.choice(extras)))
    ToolResultLink.objects.bulk_create(rows)
    for links in (
        ToolResultLink.objects.filter(session=session),
        ToolResultLink.objects.filter(session=session, tool_use_line_num__in=[1, 3, 5, 7, 9, 20, 33],
                                      tool_result_line_num__lte=30),
    ):
        tools = aggregate_tool_states(links)
        assert list(tools) == list(links.values("tool_use_id").annotate(**TOOL_STATE_ANNOTATIONS)
                                   .values_list("tool_use_id", flat=True))
        for tool_use_id, state in tools.items():
            expected = aggregate_tool_state(links.filter(tool_use_id=tool_use_id))
            completed_at = expected["completed_at"]
            assert state == {
                "result_count": expected["result_count"],
                "completed_at": completed_at.isoformat() if completed_at else None,
                "error": expected["error"],
                "extra": expected["extra"],
                "tool_result_line_nums": list(links.filter(tool_use_id=tool_use_id)
                                              .order_by("tool_result_line_num", "id")
                                              .values_list("tool_result_line_num", flat=True)),
            }, tool_use_id
