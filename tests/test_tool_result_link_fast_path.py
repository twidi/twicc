"""A live tool-result link: one read of its call's links and one insert, the same outcome as before.

``_link_tool_result_live`` stored the link with ``get_or_create`` (a savepoint, a read and an
insert, each built by the ORM) and then aggregated the call in SQL (two more reads). The fast path
reads the call's links once (prepared), inserts the new one (prepared), and aggregates in Python.
The stored row and the broadcast state must equal what the SQL aggregation (``aggregate_tool_state``,
the live path before) and the REST view (``aggregate_tool_states``) give for the same rows.
"""

import random
from datetime import UTC, datetime, timedelta, timezone

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from twicc.core.models import Project, Session, SessionItem, ToolResultLink
from twicc.core.session_queries import aggregate_tool_state, aggregate_tool_states
from twicc.providers.claude_code.compute import get_compute

pytestmark = pytest.mark.django_db

T0 = datetime(2026, 11, 3, 9, 30, tzinfo=UTC)
COLUMNS = ("session_id", "tool_use_line_num", "tool_result_line_num", "tool_use_id", "tool_name", "tool_result_at",
           "extra", "error")


@pytest.fixture
def session():
    project = Project.objects.create(id="fast-links", directory="/tmp/fast-links")
    return Session.objects.create(id="fast-links-session", project=project, file_path="fast-links.jsonl",
                                  provider="claude_code")


def _link(session, tool, use_line, line, *, at=None, error=None, extra=None):
    return ToolResultLink.objects.create(session=session, tool_use_id=tool, tool_use_line_num=use_line,
                                         tool_result_line_num=line, tool_result_at=at, error=error, extra=extra)


def _fast(session, tool, use_line, line, *, at=None, error=None, extra=None, name="Bash"):
    item = SessionItem(session=session, line_num=line, timestamp=at)
    return get_compute()._create_tool_result_link_fast(session.id, use_line, item, tool, name, extra, error)


def _expected(session, tool):
    """The state the live path computed before: SQL aggregates after the insert."""
    links = ToolResultLink.objects.filter(session_id=session.id, tool_use_id=tool)
    aggregated = aggregate_tool_state(links)
    return {
        "result_count": aggregated["result_count"],
        "completed_at": aggregated["completed_at"],
        "extra": aggregated["extra"],
        "error": aggregated["error"],
        "tool_result_line_nums": tuple(links.order_by("tool_result_line_num")
                                       .values_list("tool_result_line_num", flat=True)),
    }


def _state(update):
    return {"result_count": update.result_count, "completed_at": update.completed_at, "extra": update.extra,
            "error": update.error, "tool_result_line_nums": update.tool_result_line_nums}


def test_a_new_link_costs_one_read_and_one_insert(session):
    _link(session, "call", 4, 5, at=T0, extra='{"a": 1}')
    with CaptureQueriesContext(connection) as queries:
        update = _fast(session, "call", 4, 9, at=T0 + timedelta(seconds=2), error="boom", extra='{"b": 2}')
    statements = [query["sql"].split()[0] for query in queries.captured_queries]
    assert statements == ["SELECT", "INSERT"]
    row = ToolResultLink.objects.get(id=update.link_id)
    assert (row.session_id, row.tool_use_line_num, row.tool_result_line_num, row.tool_use_id, row.tool_name,
            row.tool_result_at, row.extra, row.error) == (
        session.id, 4, 9, "call", "Bash", T0 + timedelta(seconds=2), '{"b": 2}', "boom")
    assert _state(update) == _expected(session, "call")
    assert update.tool_result_line_nums == (5, 9)
    assert (update.session_id, update.tool_use_id, update.tool_name) == (session.id, "call", "Bash")


def test_an_existing_link_is_kept_and_reports_nothing(session):
    _link(session, "call", 4, 5)
    with CaptureQueriesContext(connection) as queries:
        assert _fast(session, "call", 4, 5, at=T0, error="new") is None
    assert len(queries.captured_queries) == 1
    assert ToolResultLink.objects.filter(session=session).count() == 1
    # The same lines under another call, or the same call from another line, are other links.
    assert _fast(session, "other", 4, 5) is not None
    assert _fast(session, "call", 3, 5) is not None
    assert ToolResultLink.objects.filter(session=session).count() == 3


def test_duplicated_links_raise_as_get_or_create_did(session):
    # No unique constraint: duplicates can exist; ``get_or_create`` raised on them.
    _link(session, "call", 4, 5)
    _link(session, "call", 4, 5)
    with pytest.raises(ToolResultLink.MultipleObjectsReturned):
        _fast(session, "call", 4, 5)
    assert ToolResultLink.objects.filter(session=session).count() == 2


def test_a_date_in_another_zone_reports_its_stored_utc_value(session):
    paris = timezone(timedelta(hours=2))
    update = _fast(session, "call", 1, 2, at=datetime(2026, 11, 3, 11, 30, 0, 250, tzinfo=paris))
    assert update.completed_at == _expected(session, "call")["completed_at"]
    assert update.completed_at.isoformat() == "2026-11-03T09:30:00.000250+00:00"


def test_the_fast_path_matches_the_sql_and_rest_aggregations(session):
    rng = random.Random(11)
    errors = [None, None, None, "", "boom", "Boom", "é", "zzz"]
    extras = [None, None, "", "{}", "[1]", "{not json", '{"x":1}', '{"error_ui_message": null}',
              '{"error_ui_message": {"k": "a"}}', '{"error_ui_m\\u0065ssage": {"k": "esc"}}',
              '{"error_ui_message": {"k": "b"}, "z": 2}', '"str"', "null", '{"is_terminated": true}']
    zones = [UTC, timezone(timedelta(hours=2)), timezone(timedelta(hours=-7, minutes=-30))]
    tools = ["a", "B", "é", "😀", "call_10", "call_9", "", "a\x00b"]
    taken = set()
    # Each draw costs three aggregate reads. With this seed, the 26 distinct (error, extra)
    # states of the sequence are all reached by the 214th draw, existing links included.
    for _ in range(240):
        tool = rng.choice(tools)
        use_line, line = rng.randint(1, 6), rng.randint(1, 40)
        at = rng.choice([
            None,
            (T0 + timedelta(seconds=rng.randint(0, 50))).astimezone(rng.choice(zones)),
            (T0 + timedelta(seconds=rng.randint(0, 50), microseconds=rng.randint(1, 999_999))).astimezone(
                rng.choice(zones)),
        ])
        update = _fast(session, tool, use_line, line, at=at, error=rng.choice(errors), extra=rng.choice(extras))
        key = (tool, use_line, line)
        if key in taken:
            assert update is None
            continue
        taken.add(key)
        expected = _expected(session, tool)
        assert _state(update) == expected, key
        assert (update.completed_at.isoformat() if update.completed_at else None) == (
            expected["completed_at"].isoformat() if expected["completed_at"] else None)
        rest = aggregate_tool_states(ToolResultLink.objects.filter(session=session, tool_use_id=tool))[tool]
        assert rest == {**_state(update), "completed_at": update.completed_at.isoformat() if update.completed_at
                        else None, "tool_result_line_nums": list(update.tool_result_line_nums)}, key
    assert ToolResultLink.objects.filter(session=session).count() == len(taken)


def test_the_live_link_stores_what_get_or_create_stored(session):
    """Stored row by row: the fast path's rows equal the rows ``get_or_create`` writes for the same values."""
    other = Session.objects.create(id="fast-links-orm", project=session.project, file_path="orm.jsonl",
                                   provider="claude_code")
    paris = timezone(timedelta(hours=2))
    cases = [
        ("call", 1, 2, T0, None, None),
        ("call", 1, 3, datetime(2026, 11, 3, 11, 30, 5, 7, tzinfo=paris), "err", '{"a": 1}'),
        ("x", 2, 4, None, "", ""),
    ]
    for tool, use_line, line, at, error, extra in cases:
        _fast(session, tool, use_line, line, at=at, error=error, extra=extra)
        ToolResultLink.objects.get_or_create(
            session_id=other.id, tool_use_line_num=use_line, tool_result_line_num=line, tool_use_id=tool,
            defaults={"tool_name": "Bash", "tool_result_at": at, "extra": extra, "error": error})
    with connection.cursor() as cursor:
        def stored(session_id):
            cursor.execute(f"SELECT {', '.join(COLUMNS[1:])} FROM core_toolresultlink WHERE session_id = %s "
                           "ORDER BY id", [session_id])
            return cursor.fetchall()
        assert stored(session.id) == stored(other.id)


@pytest.mark.django_db(transaction=True)
def test_the_live_slice_broadcasts_the_fast_path_state(provider_home):
    """End to end: a Claude tool result in a live slice reports the call's aggregated state."""
    import orjson

    from twicc.providers.live_sync import LiveSyncLimits

    project = Project.objects.create(id="-tmp-fast", directory="/tmp/fast")
    compute = get_compute()
    live = Session.objects.create(id="fast-live", project=project, provider="claude_code",
                                  compute_version=compute.compute_version, file_path="-tmp-fast/fast-live.jsonl")
    path = provider_home.claude / "projects" / live.file_path
    path.parent.mkdir(parents=True)
    records = [
        {"type": "user", "uuid": "u1", "timestamp": "2026-10-04T12:00:00Z", "cwd": "/tmp/fast",
         "message": {"role": "user", "content": "Run"}},
        {"type": "assistant", "uuid": "a1", "timestamp": "2026-10-04T12:00:01Z", "message": {
            "id": "m1", "role": "assistant", "model": "claude-sonnet-4-5",
            "content": [{"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "ls"}}]}},
        {"type": "user", "uuid": "r1", "timestamp": "2026-10-04T12:00:02.5+02:00", "message": {"role": "user",
         "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "boom", "is_error": True}]}},
    ]
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    result = compute.sync_session_slice(live.id, path, limits=LiveSyncLimits(500))
    update, = result.updates.tool_result_updates
    assert _state(update) == _expected(live, "toolu_1")
    assert update.result_count == 1 and update.tool_result_line_nums == (3,)
    assert update.completed_at.isoformat() == "2026-10-04T10:00:02.500000+00:00"
    assert update.error
    assert update.link_id == ToolResultLink.objects.get(session=live).id



@pytest.mark.django_db(transaction=True)
def test_a_save_listener_keeps_the_orm_path(provider_home):
    """The raw insert stands for Django's plain one: a ``post_save`` listener still sees the live link."""
    import orjson
    from django.db.models.signals import post_save

    from twicc.providers import compute_base
    from twicc.providers.live_sync import LiveSyncLimits

    project = Project.objects.create(id="-tmp-listener", directory="/tmp/listener")
    compute = get_compute()
    live = Session.objects.create(id="listener-live", project=project, provider="claude_code",
                                  compute_version=compute.compute_version, file_path="-tmp-listener/live.jsonl")
    path = provider_home.claude / "projects" / live.file_path
    path.parent.mkdir(parents=True)
    records = [
        {"type": "assistant", "uuid": "a1", "timestamp": "2026-10-04T12:00:01Z", "message": {
            "id": "m1", "role": "assistant", "model": "claude-sonnet-4-5",
            "content": [{"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "ls"}}]}},
        {"type": "user", "uuid": "r1", "timestamp": "2026-10-04T12:00:02Z", "message": {"role": "user",
         "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}]}},
    ]
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    saved = []

    def listener(sender, instance, created, **kwargs):
        saved.append((instance.tool_use_id, instance.tool_result_line_num, created))

    assert compute_base._plain_link_insert()
    post_save.connect(listener, sender=ToolResultLink)
    try:
        assert not compute_base._plain_link_insert()
        result = compute.sync_session_slice(live.id, path, limits=LiveSyncLimits(500))
    finally:
        post_save.disconnect(listener, sender=ToolResultLink)
    assert compute_base._plain_link_insert()
    assert saved == [("toolu_1", 2, True)]
    update, = result.updates.tool_result_updates
    assert _state(update) == _expected(live, "toolu_1")
