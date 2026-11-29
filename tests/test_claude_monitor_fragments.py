"""Monitor event ticks are linked to their Monitor call, whatever their line shape.

The CLI writes a Monitor tick (``<task-notification>`` with ``<task-id>`` and
``<event>``, no ``<tool-use-id>``) either as a ``user`` message or as a
``queued_command`` attachment (``commandMode: "task-notification"``),
depending on when it arrives. Both shapes become a ``tool_result`` row on the
Monitor call, found through the ``taskId`` of the Monitor's own result.
"""

from __future__ import annotations

import orjson
import pytest

from twicc.core.enums import ItemKind
from twicc.providers.claude_code.compute import get_compute
from tests.test_claude_code_mode_compute import compute_batch, compute_live

pytestmark = pytest.mark.usefixtures("metadata_rows", "fresh_live_maps")


@pytest.fixture
def fresh_live_maps():
    """The live compute is a process singleton: no test sees another one's maps."""
    compute = get_compute()
    for name in compute.live_state_maps:
        getattr(compute, name).clear()
    yield
    for name in compute.live_state_maps:
        getattr(compute, name).clear()

SESSION = "monitor-fragments"
MONITOR_ID = "toolu_monitor_1"
TASK_ID = "bfa7ck0o1"


def _notification(event: str, task_id: str = TASK_ID) -> str:
    return (
        f"<task-notification>\n<task-id>{task_id}</task-id>\n"
        f"<summary>Monitor event: \"watch the suite\"</summary>\n<event>{event}</event>\n</task-notification>"
    )


def _attachment_tick(uuid: str, event: str, src_line: int, task_id: str = TASK_ID) -> dict:
    """Shape of a real CLI tick written as an attachment (fields trimmed)."""
    return {
        "parentUuid": "parent", "isSidechain": False, "type": "attachment", "uuid": uuid,
        "sessionId": SESSION, "timestamp": "2026-11-21T15:48:24.289Z",
        "attachment": {
            "type": "queued_command", "prompt": _notification(event, task_id),
            "source_uuid": f"src-{uuid}", "commandMode": "task-notification",
            "origin": {"kind": "task-notification", "producer": "session-task"},
        },
        "_srcLine": src_line,
    }


def _records() -> list[dict]:
    return [
        {"type": "assistant", "uuid": "a1", "sessionId": SESSION, "_srcLine": 1, "message": {
            "role": "assistant", "id": "msg_1", "model": "claude-sonnet-5-5", "content": [
                {"type": "tool_use", "id": MONITOR_ID, "name": "Monitor",
                 "input": {"command": "pytest", "description": "watch the suite"}},
            ]}},
        {"type": "user", "uuid": "u1", "sessionId": SESSION, "_srcLine": 2,
         "toolUseResult": {"taskId": TASK_ID, "timeoutMs": 600000, "persistent": False},
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": MONITOR_ID,
              "content": f"Monitor started (task {TASK_ID}, timeout 600000ms)."},
         ]}},
        _attachment_tick("t1", "tick 1", 3),
        {"type": "user", "uuid": "t2", "sessionId": SESSION, "_srcLine": 4,
         "message": {"role": "user", "content": _notification("tick 2")}},
        _attachment_tick("t3", "tick 3", 5),
        _attachment_tick("t4", "other monitor", 6, task_id="unknown-task"),
    ]


def _assert_linked(computed) -> None:
    assert [link.tool_result_line_num for link in computed.links(MONITOR_ID)] == [2, 3, 4, 5]
    for src_line, event in ((3, "tick 1"), (5, "tick 3")):
        assert computed.item(src_line).kind == ItemKind.CONTENT_ITEMS
        current = computed.current(src_line)
        assert current["type"] == "user" and "attachment" not in current
        assert current["message"]["content"] == [{"type": "tool_result", "tool_use_id": MONITOR_ID, "content": event}]
        original = orjson.loads(current["twiccOriginalEntry"])
        assert original["type"] == "attachment"
        assert original["attachment"]["prompt"] == _notification(event)


def _assert_unknown_task_untouched(computed) -> None:
    current = computed.current(6)
    assert current["type"] == "attachment" and "twiccOriginalEntry" not in current
    assert computed.item(6).kind == ItemKind.SYSTEM


@pytest.mark.parametrize("times", [1, 2])
def test_attachment_ticks_join_the_monitor_card_in_batch(db, times):
    computed = compute_batch(_records(), session_id=SESSION, times=times)
    _assert_linked(computed)
    _assert_unknown_task_untouched(computed)


def test_attachment_ticks_join_the_monitor_card_live(db, tmp_path):
    computed = compute_live(_records(), tmp_path, session_id=SESSION)
    _assert_linked(computed)
    _assert_unknown_task_untouched(computed)


def test_attachment_tick_before_the_monitor_result_stays_unlinked(db):
    """No ``taskId`` indexed yet: the tick keeps its attachment shape."""
    records = _records()
    records = [records[0], records[2], records[1]]
    computed = compute_batch(records, session_id=SESSION)
    assert [link.tool_result_line_num for link in computed.links(MONITOR_ID)] == [3]
    assert computed.current(3)["type"] == "attachment"


# ---------------------------------------------------------------------------
# Subagent files: the Monitor result has no ``toolUseResult``, its lines carry
# the parent's ``sessionId``; the task id is read from the result text.
# ---------------------------------------------------------------------------

SUBAGENT = "agent-a8ad061d75f5dd7ef"
PARENT = "parent-session"


def _subagent_records(result_content) -> list[dict]:
    records = []
    for record in _records():
        record = {**record, "sessionId": PARENT, "isSidechain": True}
        record.pop("toolUseResult", None)
        records.append(record)
    records[1]["message"]["content"][0]["content"] = result_content
    return records


SUBAGENT_STARTED = (
    f"Monitor started (task {TASK_ID}, expires in 30m unless the source ends first; "
    "you get one notice at expiry — re-arm if you still need the watch). You will be notified on each event."
)


@pytest.mark.parametrize("result_content", [
    SUBAGENT_STARTED,
    [{"type": "text", "text": SUBAGENT_STARTED}],
], ids=["string", "text-blocks"])
def test_subagent_ticks_join_the_monitor_card_in_batch(db, result_content):
    computed = compute_batch(_subagent_records(result_content), session_id=SUBAGENT)
    _assert_linked(computed)
    _assert_unknown_task_untouched(computed)


def test_subagent_ticks_join_the_monitor_card_live(db, tmp_path):
    computed = compute_live(_subagent_records(SUBAGENT_STARTED), tmp_path, session_id=SUBAGENT)
    _assert_linked(computed)
    # Keyed by the TwiCC session computed, never by the lines' (parent) ``sessionId``.
    task_map = get_compute()._monitor_task_to_tool_use_id
    assert PARENT not in task_map
    assert task_map[SUBAGENT] == {TASK_ID: MONITOR_ID}


def test_a_later_text_echo_does_not_steal_the_ticks(db):
    records = _subagent_records(SUBAGENT_STARTED)
    echo = {"type": "user", "uuid": "echo", "sessionId": PARENT, "isSidechain": True, "_srcLine": 20,
            "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "toolu_bash_echo", "content": SUBAGENT_STARTED},
            ]}}
    records.insert(2, echo)
    computed = compute_batch(records, session_id=SUBAGENT)
    assert [link.tool_result_line_num for link in computed.links(MONITOR_ID)] == [2, 4, 5, 6]


def test_error_result_naming_a_task_is_not_indexed(db):
    records = _subagent_records(SUBAGENT_STARTED)
    records[1]["message"]["content"][0]["is_error"] = True
    computed = compute_batch(records, session_id=SUBAGENT)
    assert [link.tool_result_line_num for link in computed.links(MONITOR_ID)] == [2]
    assert computed.current(3)["type"] == "attachment"


def test_two_monitors_keep_their_own_ticks(db):
    other_id, other_task = "toolu_monitor_2", "b9uk442vv"
    records = _records()[:2] + [
        {"type": "assistant", "uuid": "a2", "sessionId": SESSION, "_srcLine": 10, "message": {
            "role": "assistant", "id": "msg_2", "model": "claude-sonnet-5-5", "content": [
                {"type": "tool_use", "id": other_id, "name": "Monitor", "input": {"command": "tail"}},
            ]}},
        {"type": "user", "uuid": "u2", "sessionId": SESSION, "_srcLine": 11,
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": other_id,
              "content": f"Monitor started (task {other_task}, timeout 600000ms)."},
         ]}},
        _attachment_tick("t5", "other 1", 12, task_id=other_task),
        _attachment_tick("t6", "first 1", 13),
    ]
    computed = compute_batch(records, session_id=SESSION)
    assert [link.tool_result_line_num for link in computed.links(MONITOR_ID)] == [2, 6]
    assert [link.tool_result_line_num for link in computed.links(other_id)] == [4, 5]


def test_unresolved_tick_does_not_look_for_an_agent_sidecar(db, monkeypatch):
    """A Monitor tick (it has an ``<event>``) is never an agent stop: no lookup."""
    import twicc.providers.claude_code.compute as compute_module

    calls = []
    monkeypatch.setattr(compute_module, "_agent_launch_tool_use_id_from_sidecar",
                        lambda *args: calls.append(args))
    user_tick = {"type": "user", "uuid": "t7", "sessionId": SESSION, "_srcLine": 7,
                 "message": {"role": "user", "content": _notification("x", task_id="unknown-task")}}
    compute_batch(_records() + [user_tick], session_id=SESSION)
    assert calls == []


# ---------------------------------------------------------------------------
# Terminal notifications: the stream's last event can ride on them
# ---------------------------------------------------------------------------


def _terminal_xml(status: str, event: str | None) -> str:
    event_tag = f"<event>{event}</event>\n" if event is not None else ""
    return (
        f"<task-notification>\n<task-id>{TASK_ID}</task-id>\n<tool-use-id>{MONITOR_ID}</tool-use-id>\n"
        f"<status>{status}</status>\n<summary>Monitor \"watch the suite\" stream ended</summary>\n"
        f"{event_tag}</task-notification>"
    )


def _terminal(shape: str, status: str, event: str | None) -> dict:
    if shape == "attachment":
        record = _attachment_tick("end", "unused", 9)
        record["attachment"]["prompt"] = _terminal_xml(status, event)
        return record
    return {"type": "user", "uuid": "end", "sessionId": SESSION, "_srcLine": 9,
            "message": {"role": "user", "content": _terminal_xml(status, event)}}


@pytest.mark.parametrize("shape", ["attachment", "user"])
@pytest.mark.parametrize("status,event,is_error", [
    ("completed", "both idle", False),
    ("failed", "ERROR: JAVA_HOME is not set", True),
    ("completed", None, False),
])
def test_terminal_keeps_its_last_event(db, shape, status, event, is_error):
    computed = compute_batch(_records()[:2] + [_terminal(shape, status, event)], session_id=SESSION)
    block = computed.current(9)["message"]["content"][0]
    assert block["content"] == status and block["is_error"] is is_error
    assert block["twiccMonitorTerminal"] is True
    if event is None:
        assert "twiccMonitorEvent" not in block
    else:
        assert block["twiccMonitorEvent"] == event
    links = computed.links(MONITOR_ID)
    assert [link.tool_result_line_num for link in links] == [2, 3]
    assert links[-1].extra == '{"is_terminated":true}'
    # The error text stays the status, never the event.
    assert links[-1].error == (status if is_error else None)


def _stored_pre_patch_terminal(shape: str, xml: str) -> dict:
    """A terminal row as stored before ``twiccMonitorEvent`` existed."""
    row = {"type": "user", "uuid": "end", "sessionId": SESSION, "_srcLine": 9, "twiccMonitorTerminal": True,
           "message": {"role": "user", "content": [{
               "type": "tool_result", "tool_use_id": MONITOR_ID, "content": "completed",
               "is_error": False, "twiccMonitorTerminal": True,
           }]}}
    if shape == "attachment":
        original = _attachment_tick("end", "unused", 9)
        original["attachment"]["prompt"] = xml
        original.pop("_srcLine")
        row["twiccOriginalEntry"] = orjson.dumps(original).decode()
    else:
        row["twiccOriginalContent"] = xml
    return row


@pytest.mark.parametrize("shape", ["attachment", "user"])
@pytest.mark.parametrize("times", [1, 2])
def test_recompute_backfills_the_event_of_a_stored_terminal(db, shape, times):
    row = _stored_pre_patch_terminal(shape, _terminal_xml("completed", "both idle"))
    computed = compute_batch(_records()[:2] + [row], session_id=SESSION, times=times)
    current = computed.current(9)
    assert current["message"]["content"][0]["twiccMonitorEvent"] == "both idle"
    assert current["message"]["content"][0]["content"] == "completed"
    assert current["twiccMonitorTerminal"] is True
    assert [link.tool_result_line_num for link in computed.links(MONITOR_ID)] == [2, 3]


@pytest.mark.parametrize("shape", ["attachment", "user"])
def test_recompute_leaves_a_stored_terminal_without_event_alone(db, shape):
    row = _stored_pre_patch_terminal(shape, _terminal_xml("completed", None))
    computed = compute_batch(_records()[:2] + [row], session_id=SESSION)
    assert "twiccMonitorEvent" not in computed.current(9)["message"]["content"][0]


@pytest.mark.parametrize("shape", ["attachment", "user"])
def test_recompute_still_restores_a_misrouted_task_result(db, shape):
    """An agent completion once stored as a Monitor terminal becomes its task result again."""
    xml = (
        "<task-notification>\n<task-id>agent-1</task-id>\n<tool-use-id>toolu_agent</tool-use-id>\n"
        "<status>completed</status>\n<summary>Agent done</summary>\n<result>the report</result>\n"
        "</task-notification>"
    )
    row = _stored_pre_patch_terminal(shape, xml)
    row["message"]["content"][0]["tool_use_id"] = "toolu_agent"
    computed = compute_batch([row], session_id=SESSION)
    current = computed.current(9)
    assert "twiccMonitorTerminal" not in current
    block = current["message"]["content"][0]
    assert block["tool_use_id"] == "toolu_agent" and block["content"] == "the report"
    assert "twiccMonitorEvent" not in block


# ---------------------------------------------------------------------------
# Live after a backend restart: the in-memory task map is empty, the Monitor
# start is read back from the stored links (spec of _resolve_monitor_task)
# ---------------------------------------------------------------------------


def _restart_then_append(tmp_path, records, later, session_id=SESSION):
    """Ingest ``records`` live, forget the in-memory maps (a restart), then ingest ``later``."""
    from tests.live_sync_helpers import drain_live_sync
    from tests.test_claude_code_mode_compute import Computed

    from django.conf import settings

    from twicc.core.models import Session

    computed = compute_live(records, tmp_path, session_id=session_id)
    # A session the live process knows is computed at the current version.
    Session.objects.filter(id=session_id).update(compute_version=settings.CLAUDE_CODE_COMPUTE_VERSION)
    compute = get_compute()
    compute._monitor_task_to_tool_use_id.pop(session_id, None)
    compute._monitor_task_misses.pop(session_id, None)
    path = tmp_path / f"{session_id}.jsonl"
    with path.open("ab") as fh:
        fh.write(b"".join(orjson.dumps(record) + b"\n" for record in later))
    drain_live_sync(compute, computed.session, path)
    return Computed(computed.session, records + later)


def test_ticks_after_a_restart_find_their_monitor(db, tmp_path):
    records = _records()
    computed = _restart_then_append(tmp_path, records[:2], records[2:5])
    assert [link.tool_result_line_num for link in computed.links(MONITOR_ID)] == [2, 3, 4, 5]
    assert computed.current(3)["message"]["content"][0]["tool_use_id"] == MONITOR_ID


def test_subagent_ticks_after_a_restart_find_their_monitor(db, tmp_path):
    records = _subagent_records(SUBAGENT_STARTED)
    computed = _restart_then_append(tmp_path, records[:2], records[2:5], session_id=SUBAGENT)
    assert [link.tool_result_line_num for link in computed.links(MONITOR_ID)] == [2, 3, 4, 5]


def test_the_newest_matching_monitor_wins_and_others_are_not_confused(db, tmp_path):
    other_id, other_task = "toolu_monitor_2", "b9uk442vv"
    records = _records()[:2] + [
        {"type": "assistant", "uuid": "a2", "sessionId": SESSION, "_srcLine": 10, "message": {
            "role": "assistant", "id": "msg_2", "model": "claude-sonnet-5-5", "content": [
                {"type": "tool_use", "id": other_id, "name": "Monitor", "input": {"command": "tail"}},
            ]}},
        {"type": "user", "uuid": "u2", "sessionId": SESSION, "_srcLine": 11,
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": other_id,
              "content": f"Monitor started (task {other_task}, timeout 600000ms)."},
         ]}},
    ]
    later = [_attachment_tick("t5", "first 1", 12), _attachment_tick("t6", "other 1", 13, task_id=other_task)]
    computed = _restart_then_append(tmp_path, records, later)
    assert [link.tool_result_line_num for link in computed.links(MONITOR_ID)] == [2, 5]
    assert [link.tool_result_line_num for link in computed.links(other_id)] == [4, 6]


def test_an_unknown_task_is_looked_up_once(db, tmp_path, monkeypatch):
    import twicc.providers.claude_code.compute as compute_module

    calls = []
    real = compute_module._stored_monitor_start
    monkeypatch.setattr(compute_module, "_stored_monitor_start",
                        lambda *args: calls.append(args) or real(*args))
    later = [_attachment_tick("x1", "a", 20, task_id="ghost"), _attachment_tick("x2", "b", 21, task_id="ghost")]
    computed = _restart_then_append(tmp_path, _records()[:2], later)
    assert len(calls) == 1
    assert computed.current(20)["type"] == "attachment" and computed.current(21)["type"] == "attachment"


def test_batch_never_reads_stored_starts(db, monkeypatch):
    """Batch replays the whole session: its map is complete, a miss is final."""
    import twicc.providers.claude_code.compute as compute_module

    def forbidden(*args):
        raise AssertionError("batch must not read stored Monitor starts")

    monkeypatch.setattr(compute_module, "_stored_monitor_start", forbidden)
    records = _records()
    compute_batch([records[0], records[2], records[1]], session_id=SESSION)


def test_a_miss_on_a_session_not_computed_yet_is_not_remembered(db, tmp_path):
    """Lines ingested raw at startup have no links until the batch computes them: retry later."""
    from tests.live_sync_helpers import drain_live_sync
    from twicc.core.models import Session, ToolResultLink

    records = _records()
    computed = compute_live(records[:2], tmp_path, session_id=SESSION)
    compute = get_compute()
    compute._monitor_task_to_tool_use_id.pop(SESSION, None)
    links = list(ToolResultLink.objects.filter(session_id=SESSION).values())
    ToolResultLink.objects.filter(session_id=SESSION).delete()
    Session.objects.filter(id=SESSION).update(compute_version=None)
    path = tmp_path / f"{SESSION}.jsonl"

    def append(record):
        with path.open("ab") as fh:
            fh.write(orjson.dumps(record) + b"\n")
        drain_live_sync(compute, computed.session, path)

    from tests.test_claude_code_mode_compute import Computed

    append(records[2])
    assert Computed(computed.session, records[:3]).current(3)["type"] == "attachment"
    assert TASK_ID not in compute._monitor_task_misses.get(SESSION, ())
    # The background batch then links the start and makes the session current.
    ToolResultLink.objects.bulk_create(ToolResultLink(**row) for row in links)
    from django.conf import settings

    Session.objects.filter(id=SESSION).update(compute_version=settings.CLAUDE_CODE_COMPUTE_VERSION)
    append(_attachment_tick("t9", "tick 9", 9))
    later = Computed(computed.session, records[:3] + [_attachment_tick("t9", "tick 9", 9)])
    assert later.current(9)["message"]["content"][0]["tool_use_id"] == MONITOR_ID


@pytest.mark.parametrize("shape", ["attachment", "user"])
def test_a_tick_after_the_terminal_stays_unlinked_live_as_in_batch(db, tmp_path, shape):
    """The late tick lands in a later slice, once the start's links are stored."""
    from tests.live_sync_helpers import drain_live_sync
    from tests.test_claude_code_mode_compute import Computed

    records = _records()[:3] + [_terminal(shape, "completed", None), _attachment_tick("late", "late", 10)]
    first = compute_live(records[:4], tmp_path, session_id=SESSION)
    path = tmp_path / f"{SESSION}.jsonl"
    with path.open("ab") as fh:
        fh.write(orjson.dumps(records[4]) + b"\n")
    drain_live_sync(get_compute(), first.session, path)
    live = Computed(first.session, records)
    assert live.current(10)["type"] == "attachment"
    live_links = [link.tool_result_line_num for link in live.links(MONITOR_ID)]
    get_compute()._monitor_task_misses.clear()
    from twicc.core.models import Session

    Session.objects.filter(id=SESSION).delete()
    batch = compute_batch(records, session_id=SESSION)
    assert batch.current(10)["type"] == "attachment"
    assert live_links == [link.tool_result_line_num for link in batch.links(MONITOR_ID)] == [2, 3, 4]


def test_remembered_misses_are_bounded_per_session():
    compute = get_compute()
    for index in range(compute._MONITOR_MISSES_CAP + 1):
        compute._remember_monitor_miss("bounded", f"task-{index}")
    assert len(compute._monitor_task_misses["bounded"]) == 1


def test_a_background_command_terminal_remembers_nothing(db, tmp_path):
    """Far more frequent than Monitor ends: no entry to forget, no miss recorded (copied every slice)."""
    bash_end = {
        "type": "user", "uuid": "bash-end", "sessionId": SESSION, "_srcLine": 3,
        "message": {"role": "user", "content": (
            "<task-notification>\n<task-id>bgbash1</task-id>\n<tool-use-id>toolu_bash</tool-use-id>\n"
            "<status>completed</status>\n<summary>Background command \"build\" completed</summary>\n"
            "</task-notification>"
        )},
    }
    compute_live(_records()[:2] + [bash_end], tmp_path, session_id=SESSION)
    assert not get_compute()._monitor_task_misses.get(SESSION)


def test_a_session_not_computed_yet_is_not_looked_up_again_until_it_is(db, tmp_path, monkeypatch):
    from django.conf import settings

    import twicc.providers.claude_code.compute as compute_module
    from tests.live_sync_helpers import drain_live_sync
    from twicc.core.models import Session, ToolResultLink

    records = _records()
    computed = compute_live(records[:2], tmp_path, session_id=SESSION)
    compute = get_compute()
    compute._monitor_task_to_tool_use_id.pop(SESSION, None)
    links = list(ToolResultLink.objects.filter(session_id=SESSION).values())
    ToolResultLink.objects.filter(session_id=SESSION).delete()
    Session.objects.filter(id=SESSION).update(compute_version=None)
    calls = []
    real = compute_module._stored_monitor_start
    monkeypatch.setattr(compute_module, "_stored_monitor_start", lambda *args: calls.append(args) or real(*args))
    path = tmp_path / f"{SESSION}.jsonl"

    def append(record):
        with path.open("ab") as fh:
            fh.write(orjson.dumps(record) + b"\n")
        drain_live_sync(compute, computed.session, path)

    append(_attachment_tick("s1", "one", 3))
    append(_attachment_tick("s2", "two", 4))
    assert len(calls) == 1
    ToolResultLink.objects.bulk_create(ToolResultLink(**row) for row in links)
    Session.objects.filter(id=SESSION).update(compute_version=settings.CLAUDE_CODE_COMPUTE_VERSION)
    append(_attachment_tick("s3", "three", 5))
    assert len(calls) == 2
    assert not compute._monitor_task_stale_misses.get(SESSION)
    assert compute._monitor_task_to_tool_use_id[SESSION][TASK_ID] == MONITOR_ID
