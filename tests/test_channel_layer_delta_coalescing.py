"""TwiccChannelLayer merges the stream deltas of a token burst into one frame.

A streaming session broadcasts one ``stream_block_delta`` per token. The CLI and
the Codex app-server emit tokens in bursts, under a millisecond apart. Each frame
costs the event loop a wake-up, an encode and a socket write per open tab, and
the browser a parse and a store update. So the layer merges the deltas of one
block that arrive within a short window:

- the first delta of a block goes out at once (first-token latency),
- a later delta opens a window; every delta of the same block that arrives in it
  joins the same frame (concatenated ``text``, same fields otherwise),
- the frame goes out when the window ends, or before any other message: no other
  frame ever overtakes a pending delta.
"""

import asyncio

import pytest

from twicc.channel_layer import TwiccChannelLayer

# A group send never suspends below the layer's burst threshold, so a timer cannot fire
# between the sends of a scenario and its snapshot: the window only sets how long a
# scenario waits for it.
WINDOW = 0.002
# For a scenario that hands the loop to other code while a delta is held.
LONG_WINDOW = 0.05


def _delta(text, session="s1", message="m1", index=0, block_type="text"):
    return {"type": "broadcast", "data": {
        "type": "stream_block_delta", "session_id": session, "message_id": message,
        "block_index": index, "block_type": block_type, "text": text,
    }}


def _other(kind, session="s1"):
    data = {"type": kind}
    if session is not None:
        data["session_id"] = session
    return {"type": "broadcast", "data": data}


def _queued(layer, channel):
    """Data of every frame queued for ``channel``, oldest first."""
    queue = layer.channels.get(channel)
    return [] if queue is None else [item[1]["data"] for item in list(queue._queue)]


def _texts(frames):
    return [(f["type"], f.get("session_id"), f.get("text")) for f in frames]


async def _layer(window=WINDOW, channels=1):
    layer = TwiccChannelLayer(capacity=1000, stream_delta_window=window)
    names = [await layer.new_channel() for _ in range(channels)]
    for name in names:
        await layer.group_add("updates", name)
    return layer, names


async def _wait_window(window=WINDOW):
    await asyncio.sleep(window * 2)


def test_a_burst_becomes_the_first_delta_then_one_merged_frame():
    async def scenario():
        layer, [channel] = await _layer()
        for i in range(10):
            await layer.group_send("updates", _delta(f"t{i} "))
        before = _queued(layer, channel)
        await _wait_window()
        return before, _queued(layer, channel)

    before, after = asyncio.run(scenario())
    # Leading edge: the first delta is queued at once, the others wait.
    assert _texts(before) == [("stream_block_delta", "s1", "t0 ")]
    assert _texts(after) == [
        ("stream_block_delta", "s1", "t0 "),
        ("stream_block_delta", "s1", "".join(f"t{i} " for i in range(1, 10))),
    ]
    # Same contract: every field but the text is the one of the merged deltas.
    assert after[1] == {**_delta("")["data"], "text": after[1]["text"]}


def test_every_channel_gets_the_same_merged_frames():
    async def scenario():
        layer, names = await _layer(channels=3)
        for text in ("a", "b", "c"):
            await layer.group_send("updates", _delta(text))
        await _wait_window()
        return [_texts(_queued(layer, name)) for name in names]

    frames = asyncio.run(scenario())
    assert frames == [[("stream_block_delta", "s1", "a"), ("stream_block_delta", "s1", "bc")]] * 3


def test_each_window_sends_one_frame_and_the_next_delta_opens_a_new_window():
    async def scenario():
        layer, [channel] = await _layer()
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _delta("b"))
        await _wait_window()
        await layer.group_send("updates", _delta("c"))
        await layer.group_send("updates", _delta("d"))
        middle = _queued(layer, channel)
        await _wait_window()
        return middle, _queued(layer, channel)

    middle, after = asyncio.run(scenario())
    # Not the first delta of the block any more: "c" waits for its window.
    assert [f["text"] for f in middle] == ["a", "b"]
    assert [f["text"] for f in after] == ["a", "b", "cd"]


def test_the_extra_latency_is_bounded_by_the_window():
    async def scenario():
        layer, [channel] = await _layer(window=0.02)
        loop = asyncio.get_running_loop()
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _delta("b"))
        sent_at = loop.time()
        while len(_queued(layer, channel)) < 2:
            await asyncio.sleep(0.001)
        return loop.time() - sent_at

    assert asyncio.run(scenario()) < 0.02 + 0.05  # window + scheduling slack


@pytest.mark.parametrize("other", [
    _other("stream_block_stop"),
    _other("process_state"),
    _other("session_items_added"),
    _other("session_updated", session="another"),
    _other("usage_updated", session=None),
])
def test_a_pending_delta_goes_out_before_any_other_message(other):
    async def scenario():
        layer, [channel] = await _layer()
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _delta("b"))
        await layer.group_send("updates", _delta("c"))
        await layer.group_send("updates", other)
        frames = _queued(layer, channel)
        await _wait_window()
        return frames, _queued(layer, channel)

    at_once, after = asyncio.run(scenario())
    assert _texts(at_once) == [
        ("stream_block_delta", "s1", "a"),
        ("stream_block_delta", "s1", "bc"),
        (other["data"]["type"], other["data"].get("session_id"), None),
    ]
    assert after == at_once  # nothing left behind for the timer


def test_a_pending_delta_goes_out_before_a_direct_send():
    async def scenario():
        layer, [channel] = await _layer()
        for text in ("a", "b"):
            await layer.group_send("updates", _delta(text))
        await layer.send(channel, _other("pong"))
        return _queued(layer, channel)

    assert _texts(asyncio.run(scenario())) == [
        ("stream_block_delta", "s1", "a"), ("stream_block_delta", "s1", "b"), ("pong", "s1", None),
    ]


@pytest.mark.parametrize("session", [None, "s2"])
def test_a_pending_delta_goes_out_before_a_direct_send_of_another_or_no_session(session):
    async def scenario():
        layer, [channel] = await _layer()
        for text in ("a", "b"):
            await layer.group_send("updates", _delta(text))
        await layer.send(channel, _other("pong", session=session))
        return _queued(layer, channel)

    assert _texts(asyncio.run(scenario())) == [
        ("stream_block_delta", "s1", "a"), ("stream_block_delta", "s1", "b"), ("pong", session, None),
    ]


def test_a_pending_delta_goes_out_before_a_send_to_another_group():
    async def scenario():
        layer, [channel] = await _layer()
        other = await layer.new_channel()
        await layer.group_add("elsewhere", other)
        for text in ("a", "b"):
            await layer.group_send("updates", _delta(text))
        await layer.group_send("elsewhere", _other("x"))
        return _queued(layer, channel)

    assert [f["text"] for f in asyncio.run(scenario())] == ["a", "b"]


@pytest.mark.parametrize("change", [
    {"message": "m2"}, {"index": 1}, {"block_type": "thinking"},
])
def test_deltas_of_another_block_never_merge(change):
    async def scenario():
        layer, [channel] = await _layer()
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _delta("b"))
        await layer.group_send("updates", _delta("X", **change))
        await layer.group_send("updates", _delta("Y", **change))
        at_once = _queued(layer, channel)
        await _wait_window()
        return at_once, _queued(layer, channel)

    at_once, after = asyncio.run(scenario())
    # The pending "b" goes out before the new block, whose first delta is a leading edge.
    assert [f["text"] for f in at_once] == ["a", "b", "X"]
    assert [f["text"] for f in after] == ["a", "b", "X", "Y"]
    assert all(f["message_id"] == "m1" and f["block_index"] == 0 and f["block_type"] == "text"
               for f in after[:2])


def test_sessions_never_merge_and_each_has_its_own_leading_edge():
    async def scenario():
        layer, [channel] = await _layer()
        for text in ("a1", "b1", "a2", "b2", "a3", "b3"):
            await layer.group_send("updates", _delta(text, session=f"s{text[0]}"))
        at_once = _queued(layer, channel)
        await _wait_window()
        return at_once, _queued(layer, channel)

    at_once, after = asyncio.run(scenario())
    assert _texts(at_once) == [("stream_block_delta", "sa", "a1"), ("stream_block_delta", "sb", "b1")]
    per_session = {}
    for frame in after:
        per_session.setdefault(frame["session_id"], []).append(frame["text"])
    assert per_session == {"sa": ["a1", "a2a3"], "sb": ["b1", "b2b3"]}


def test_a_message_of_the_session_ends_its_block_state():
    """The next delta after another message of the session is a leading edge again."""
    async def scenario():
        layer, [channel] = await _layer()
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _other("stream_block_stop"))
        await layer.group_send("updates", _delta("b"))
        return _queued(layer, channel), dict(layer._delta_streams)

    frames, streams = asyncio.run(scenario())
    assert [f.get("text") for f in frames] == ["a", None, "b"]
    assert list(streams) == ["s1"]


def test_no_state_outlives_the_messages_that_end_it():
    async def scenario():
        layer, _ = await _layer()
        for session in ("s1", "s2"):
            await layer.group_send("updates", _delta("a", session=session))
            await layer.group_send("updates", _delta("b", session=session))
            await layer.group_send("updates", _other("stream_block_end", session=session))
        await _wait_window()
        return dict(layer._delta_streams), dict(layer._pending)

    assert asyncio.run(scenario()) == ({}, {})


def test_an_idle_block_state_is_pruned():
    """A block whose session never sends another message is forgotten, not kept forever."""
    async def scenario():
        layer, _ = await _layer()
        layer.STREAM_STATE_IDLE_SECONDS = 0.005
        await layer.group_send("updates", _delta("a", session="gone"))
        await asyncio.sleep(0.01)
        await layer.group_send("updates", _delta("a", session="alive"))
        return sorted(layer._delta_streams)

    assert asyncio.run(scenario()) == ["alive"]


def test_flush_cancels_the_pending_window():
    async def scenario():
        layer, [channel] = await _layer()
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _delta("b"))
        await layer.flush()
        await _wait_window()
        return layer._delta_streams, layer._pending, layer.channels.get(channel)

    streams, pending, queue = asyncio.run(scenario())
    assert streams == pending == {}
    assert queue is None


def test_a_state_left_by_a_closed_loop_is_dropped():
    """A layer outlives an event loop in the test suite: its timers never fire."""
    layer, [channel] = asyncio.run(_layer())

    async def first_loop():
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _delta("lost with its loop"))

    async def second_loop():
        await layer.group_send("updates", _delta("b"))
        return _queued(layer, channel)

    asyncio.run(first_loop())
    frames = asyncio.run(second_loop())
    assert [f["text"] for f in frames] == ["a", "b"]


def test_a_delta_to_another_group_never_merges_with_a_pending_one():
    async def scenario():
        layer, [channel] = await _layer()
        other = await layer.new_channel()
        await layer.group_add("elsewhere", other)
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _delta("b"))
        await layer.group_send("elsewhere", _delta("c"))
        at_once = (_queued(layer, channel), _queued(layer, other))
        await _wait_window()
        return at_once, (_queued(layer, channel), _queued(layer, other))

    at_once, after = asyncio.run(scenario())
    # The pending "b" goes to its own group first; "c" is the leading edge of the other group.
    assert [[f["text"] for f in frames] for frames in at_once] == [["a", "b"], ["c"]]
    assert after == at_once


def test_an_envelope_with_extra_keys_is_sent_as_is():
    """Only the exact envelope the agents build is merged: an extra key could carry anything."""
    async def scenario():
        layer, [channel] = await _layer()
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _delta("b"))
        await layer.group_send("updates", {**_delta("c"), "extra": True})
        queue = layer.channels[channel]
        return [(item[1]["data"]["text"], "extra" in item[1]) for item in list(queue._queue)]

    assert asyncio.run(scenario()) == [("a", False), ("b", False), ("c", True)]


def test_a_message_from_another_running_loop_leaves_the_held_deltas_alone():
    """Documented scope: the order holds on one loop. Another loop never touches this loop's timers.

    TwiCC sends everything from the server loop; a plain thread with its own loop
    is the only way to get here. Its message goes out at once, and the held delta
    follows at the end of its window instead of before it.
    """
    import threading

    async def scenario():
        layer, [channel] = await _layer(window=LONG_WINDOW)
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _delta("b"))
        done = threading.Event()

        def foreign():
            asyncio.run(layer.group_send("updates", _other("stream_block_stop")))
            done.set()

        threading.Thread(target=foreign).start()
        while not done.is_set():
            await asyncio.sleep(0.001)
        at_once = _queued(layer, channel)
        async with asyncio.timeout(LONG_WINDOW * 2):
            while layer._pending:  # until the window of the held delta ends
                await asyncio.sleep(0.001)
        return at_once, _queued(layer, channel), layer._delta_streams

    at_once, after, streams = asyncio.run(scenario())
    assert [f.get("text") for f in at_once] == ["a", None]
    assert [f.get("text") for f in after] == ["a", None, "b"]
    assert list(streams) == ["s1"]  # the foreign message did not end the server loop's block state


def test_a_zero_window_turns_coalescing_off():
    async def scenario():
        layer, [channel] = await _layer(window=0)
        for text in ("a", "b", "c"):
            await layer.group_send("updates", _delta(text))
        return _queued(layer, channel), layer._delta_streams

    frames, streams = asyncio.run(scenario())
    assert [f["text"] for f in frames] == ["a", "b", "c"]
    assert streams == {}


@pytest.mark.parametrize("data", [
    {**_delta("")["data"], "text": None},
    {key: value for key, value in _delta("")["data"].items() if key != "text"},
])
def test_a_malformed_delta_is_sent_as_is(data):
    async def scenario():
        layer, [channel] = await _layer()
        await layer.group_send("updates", _delta("a"))
        await layer.group_send("updates", _delta("b"))
        await layer.group_send("updates", {"type": "broadcast", "data": data})
        return _queued(layer, channel)

    frames = asyncio.run(scenario())
    assert [f.get("text") for f in frames] == ["a", "b", data.get("text")]


def test_the_final_text_is_the_concatenation_of_every_delta():
    pieces = [f"w{i} " for i in range(300)]

    async def scenario():
        layer, [channel] = await _layer(window=0.0025)
        for i, piece in enumerate(pieces):
            await layer.group_send("updates", _delta(piece))
            if i % 7 == 0:
                await asyncio.sleep(0.002)  # some windows close mid-stream
        await layer.group_send("updates", _other("stream_block_stop"))
        return _queued(layer, channel)

    frames = asyncio.run(scenario())
    deltas = [f for f in frames if f["type"] == "stream_block_delta"]
    assert "".join(f["text"] for f in deltas) == "".join(pieces)
    assert len(deltas) < len(pieces) / 3
    assert frames[-1]["type"] == "stream_block_stop"


def test_the_default_window_is_the_module_constant_not_a_setting():
    from django.conf import settings

    from twicc.channel_layer import DEFAULT_STREAM_DELTA_WINDOW

    assert TwiccChannelLayer().stream_delta_window == DEFAULT_STREAM_DELTA_WINDOW
    assert "stream_delta_window" not in settings.CHANNEL_LAYERS["default"]["CONFIG"]
    assert 0 < DEFAULT_STREAM_DELTA_WINDOW <= 0.002


# ---------------------------------------------------------------------------
# Through a real agent: the Codex reasoning stream, from SDK notifications to queued frames
# ---------------------------------------------------------------------------


def test_a_codex_reasoning_stream_keeps_its_text_and_its_order():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    from twicc.providers.codex.agent.agent import CodexAgent
    from twicc.providers.helpers import AgentSettings

    session = "coalescing-parent"
    agent = CodexAgent(session, "project", "/tmp", AgentSettings(), AsyncMock(), AsyncMock(), work_dirs=[])
    agent.session_id = session
    agent._items_by_id = {}
    agent._active_tools = {}
    agent._reasoning_summary_indices = {}
    agent.set_hidden(False)

    def event(method, **payload):
        return SimpleNamespace(method=method, payload=SimpleNamespace(thread_id=session, item_id="rs", **payload))

    events = [event("item/reasoning/summaryPartAdded", summary_index=0)]
    events += [event("item/reasoning/summaryTextDelta", summary_index=0, delta=f"a{i} ") for i in range(20)]
    events += [event("item/reasoning/summaryPartAdded", summary_index=1)]
    events += [event("item/reasoning/summaryTextDelta", summary_index=1, delta=f"b{i} ") for i in range(20)]
    events += [SimpleNamespace(method="item/completed", payload=SimpleNamespace(
        thread_id=session, item=SimpleNamespace(type="reasoning", id="rs")))]

    async def scenario():
        layer, [channel] = await _layer(window=LONG_WINDOW)
        with patch("twicc.agent.base_agent.get_channel_layer", return_value=layer):
            for item in events:
                await agent._handle_stream_event(item)
        return _queued(layer, channel)

    frames = asyncio.run(scenario())
    types = [f["type"] for f in frames]
    assert types == ["stream_block_start", "stream_block_delta", "stream_block_delta",
                     "stream_block_stop", "stream_block_end"]
    expected = "".join(f"a{i} " for i in range(20)) + "\n\n" + "".join(f"b{i} " for i in range(20))
    assert "".join(f["text"] for f in frames if f["type"] == "stream_block_delta") == expected
    assert frames[1]["text"] == "a0 "  # the first delta of the block is not delayed


def test_a_group_without_channels_keeps_no_state_and_no_timer():
    """Nobody listens: merging would only add a timer per window."""
    async def scenario():
        layer = TwiccChannelLayer(capacity=1000, stream_delta_window=WINDOW)
        for text in ("a", "b", "c"):
            await layer.group_send("updates", _delta(text))
        return layer._delta_streams

    assert asyncio.run(scenario()) == {}
