"""The ``subagents_changed`` light frame (statistics refresh traffic design 2026-11-28, section 4.5 item 1).

``broadcast_session_updated`` pushes only visible root rows with a user message. A subagent row it used to
skip in silence now joins a coalesced ``subagents_changed {session_ids}`` frame, so an open subagent tab
re-reads its row.
"""

import asyncio
import logging
from types import SimpleNamespace

import pytest

from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.providers import db_writer, subagents_signal

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def reset_signal():
    subagents_signal.stop_subagents_signal()
    yield
    subagents_signal.stop_subagents_signal()


@pytest.fixture
def short_window(monkeypatch):
    """The window of notes made on the loop: only the wait of ``settle`` has to outlast it."""
    monkeypatch.setattr(subagents_signal, "COALESCE_SECONDS", 0.002)
    return 0.002


@pytest.fixture
def thread_window(monkeypatch):
    """A window that stays open while a worker thread starts and adds its note."""
    monkeypatch.setattr(subagents_signal, "COALESCE_SECONDS", 0.05)
    return 0.05


@pytest.fixture
def sent(monkeypatch):
    """Every message sent to a group, by ``broadcast_session_updated`` or by the light frame."""
    messages = []

    async def group_send(group, message):
        messages.append((group, message))

    layer = SimpleNamespace(group_send=group_send)
    monkeypatch.setattr(subagents_signal, "get_channel_layer", lambda: layer)
    monkeypatch.setattr(db_writer, "get_channel_layer", lambda: layer)
    return messages


@pytest.fixture
def project():
    return Project.objects.create(id="-subagents-signal", directory="/tmp/subagents-signal")


def make_session(project, session_id, **fields):
    return Session.objects.create(
        id=session_id, file_path=f"{session_id}.jsonl", project=project, provider=Provider.CLAUDE_CODE, **fields,
    )


def run_loop(scenario):
    """Run ``scenario`` on a fresh loop with the signal started on it."""
    async def runner():
        subagents_signal.start_subagents_signal(asyncio.get_running_loop())
        try:
            return await scenario()
        finally:
            subagents_signal.stop_subagents_signal()

    return asyncio.run(runner())


async def settle(window, windows=4):
    """Wait past the window, then for the flush tasks it started."""
    # A note arms its window on the loop's next turn. Starting this wait after that turn
    # makes the loop end the window first, however late the process is scheduled.
    await asyncio.sleep(0)
    await asyncio.sleep(window * windows)
    await asyncio.gather(*subagents_signal._flushes)


@pytest.fixture
def signal_logs(caplog, monkeypatch):
    """The module's records (the test settings disable existing loggers)."""
    monkeypatch.setattr(subagents_signal.logger, "disabled", False)
    caplog.set_level(logging.DEBUG, logger=subagents_signal.__name__)
    return caplog


def frames(sent, message_type):
    return [message["data"] for group, message in sent if group == "updates" and message["data"]["type"] == message_type]


def test_skipped_subagent_joins_the_light_frame(project, sent, short_window):
    make_session(project, "root")
    make_session(project, "agent-a", type=SessionType.SUBAGENT, parent_session_id="root", user_message_count=3)
    make_session(project, "agent-b", type=SessionType.SUBAGENT, parent_session_id="root", user_message_count=0)

    async def scenario():
        await db_writer.broadcast_session_updated("agent-a")
        await settle(short_window)
        await db_writer.broadcast_session_updated("agent-b")
        await settle(short_window)

    run_loop(scenario)
    assert frames(sent, "session_updated") == []
    assert frames(sent, subagents_signal.MESSAGE_TYPE) == [
        {"type": "subagents_changed", "session_ids": ["agent-a"]},
        {"type": "subagents_changed", "session_ids": ["agent-b"]},
    ]


def test_a_hidden_subagent_sends_nothing(project, sent, short_window):
    make_session(project, "root")
    make_session(project, "agent-h", type=SessionType.SUBAGENT, parent_session_id="root", hidden=True)

    async def scenario():
        await db_writer.broadcast_session_updated("agent-h")
        await settle(short_window)

    run_loop(scenario)
    assert sent == []


def test_a_burst_coalesces_into_one_frame(sent, thread_window):
    ids = [f"agent-{i}" for i in range(300)]

    async def scenario():
        for session_id in ids:
            subagents_signal.note_subagent_changed(session_id)
        # A repeated id stays one entry.
        subagents_signal.note_subagent_changed(ids[0])
        # A note from a worker thread joins the same window.
        await asyncio.to_thread(subagents_signal.note_subagent_changed, "agent-from-thread")
        # The window is open since the first note: one window from here ends after it.
        await settle(thread_window, windows=1)

    run_loop(scenario)
    assert len(sent) == 1
    group, message = sent[0]
    assert group == "updates" and message["type"] == "broadcast"
    assert message["data"]["type"] == "subagents_changed"
    assert message["data"]["session_ids"] == [*ids, "agent-from-thread"]


def test_a_note_after_the_window_opens_the_next_frame(sent, short_window):
    async def scenario():
        subagents_signal.note_subagent_changed("a")
        await settle(short_window)
        subagents_signal.note_subagent_changed("b")
        await settle(short_window)

    run_loop(scenario)
    assert [data["session_ids"] for data in frames(sent, "subagents_changed")] == [["a"], ["b"]]


def test_roots_keep_todays_frame(project, sent, short_window):
    make_session(project, "visible", user_message_count=1)
    make_session(project, "hidden", user_message_count=1, hidden=True)
    make_session(project, "empty", user_message_count=0)

    async def scenario():
        for session_id in ("visible", "hidden", "empty"):
            await db_writer.broadcast_session_updated(session_id)
        await settle(short_window)

    run_loop(scenario)
    updated = frames(sent, "session_updated")
    assert [data["session"]["id"] for data in updated] == ["visible"]
    assert frames(sent, "subagents_changed") == []
    assert len(sent) == 1


def assert_idle():
    assert subagents_signal._pending_ids == {}
    assert subagents_signal._timer is None


def test_no_loop_is_a_no_op_and_a_closed_loop_is_caught(signal_logs):
    caplog = signal_logs

    subagents_signal.note_subagent_changed("a")
    assert_idle()
    assert caplog.records == []

    loop = asyncio.new_event_loop()
    subagents_signal.start_subagents_signal(loop)
    loop.close()
    subagents_signal.note_subagent_changed("a")
    assert_idle()
    assert [record.getMessage() for record in caplog.records] == [
        "Subagents signal dropped: the event loop is closed",
    ]
    assert caplog.records[0].levelno == logging.DEBUG

    subagents_signal.stop_subagents_signal()
    assert_idle()
    subagents_signal.stop_subagents_signal()
    assert_idle()


def test_a_failed_send_is_logged_and_the_next_window_still_works(monkeypatch, short_window, signal_logs):
    caplog = signal_logs
    sent = []
    calls = 0

    async def group_send(group, message):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("channel layer down")
        sent.append((group, message))

    monkeypatch.setattr(subagents_signal, "get_channel_layer", lambda: SimpleNamespace(group_send=group_send))

    async def scenario():
        subagents_signal.note_subagent_changed("lost")
        await settle(short_window)
        subagents_signal.note_subagent_changed("next")
        await settle(short_window)

    run_loop(scenario)
    errors = [record for record in caplog.records if record.name == subagents_signal.__name__]
    assert [record.getMessage() for record in errors] == ["Subagents signal could not be sent"]
    assert errors[0].levelno == logging.ERROR and errors[0].exc_info[0] is RuntimeError
    assert sent == [("updates", {"type": "broadcast", "data": {"type": "subagents_changed", "session_ids": ["next"]}})]


def test_stop_drops_the_pending_ids(sent, short_window):
    async def scenario():
        subagents_signal.note_subagent_changed("dropped")
        await asyncio.sleep(0)  # Let the arming callback run.
        subagents_signal.stop_subagents_signal()
        subagents_signal.start_subagents_signal(asyncio.get_running_loop())
        subagents_signal.note_subagent_changed("kept")
        await settle(short_window)

    run_loop(scenario)
    assert [data["session_ids"] for data in frames(sent, "subagents_changed")] == [["kept"]]
