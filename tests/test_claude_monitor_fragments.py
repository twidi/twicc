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

pytestmark = pytest.mark.usefixtures("metadata_rows")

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
