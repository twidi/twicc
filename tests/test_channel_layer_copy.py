"""TwiccChannelLayer copies each queued message with a JSON-tree copy, not ``copy.deepcopy``.

A group send queues one copy per channel (one per open browser tab), once per
stream delta while a session streams. ``deepcopy`` keeps a memo and dispatches
per type: most of the cost of a group send. Broadcast payloads are JSON trees
(dicts, lists, strings, numbers, booleans, None): those are copied directly;
any other value still goes through ``deepcopy``.
"""

import asyncio
import copy
from datetime import datetime, UTC

import pytest

from twicc.channel_layer import TwiccChannelLayer


@pytest.fixture
def deepcopies(monkeypatch):
    """Values passed to ``copy.deepcopy`` (from the layer or from the library)."""
    seen = []
    original = copy.deepcopy

    def counting(value, *args, **kwargs):
        seen.append(value)
        return original(value, *args, **kwargs)

    monkeypatch.setattr(copy, "deepcopy", counting)
    monkeypatch.setattr("channels.layers.deepcopy", counting)
    return seen


async def _layer(channels):
    layer = TwiccChannelLayer(capacity=100)
    names = [await layer.new_channel() for _ in range(channels)]
    for name in names:
        await layer.group_add("updates", name)
    return layer, names


def _delta():
    return {"type": "broadcast", "data": {
        "type": "stream_block_delta", "session_id": "s", "message_id": "m", "block_index": 2,
        "block_type": "text", "text": "word ", "ratio": 0.5, "final": False, "uuid": None,
        "items": [{"line": 1, "tags": ["a", "b"]}],
    }}


def test_a_json_broadcast_reaches_every_channel_without_deepcopy(deepcopies):
    async def scenario():
        layer, names = await _layer(3)
        message = _delta()
        await layer.group_send("updates", message)
        return message, [await layer.receive(name) for name in names]

    message, received = asyncio.run(scenario())
    assert deepcopies == []
    assert received == [_delta()] * 3
    # Every mutable level is a copy: neither the producer nor another channel shares it.
    for got in received:
        assert got is not message
        assert got["data"] is not message["data"]
        assert got["data"]["items"] is not message["data"]["items"]
        assert got["data"]["items"][0]["tags"] is not message["data"]["items"][0]["tags"]
    assert received[0]["data"]["items"] is not received[1]["data"]["items"]


def test_a_direct_send_copies_the_same_way(deepcopies):
    async def scenario():
        layer, names = await _layer(1)
        message = _delta()
        await layer.send(names[0], message)
        message["data"]["items"][0]["tags"].append("mutated")
        return await layer.receive(names[0])

    assert asyncio.run(scenario()) == _delta()
    assert deepcopies == []


def test_other_values_are_still_deep_copied(deepcopies):
    when = datetime(2026, 12, 1, tzinfo=UTC)
    pair = (1, [2])

    async def scenario():
        layer, names = await _layer(1)
        await layer.group_send("updates", {"type": "broadcast", "data": {"when": when, "pair": pair}})
        return await layer.receive(names[0])

    received = asyncio.run(scenario())
    assert received == {"type": "broadcast", "data": {"when": when, "pair": pair}}
    assert received["data"]["pair"][1] is not pair[1]
    assert deepcopies == [when, pair]


def test_a_too_deep_message_falls_back_to_deepcopy(deepcopies, monkeypatch):
    nested = {"type": "broadcast", "data": {"level": {"level": {"level": {}}}}}
    monkeypatch.setattr("twicc.channel_layer._copy_tree", _raise_recursion)

    async def scenario():
        layer, names = await _layer(1)
        await layer.group_send("updates", nested)
        return await layer.receive(names[0])

    assert asyncio.run(scenario()) == nested
    assert deepcopies == [nested]


def _raise_recursion(value):
    raise RecursionError


def test_a_group_send_queues_each_channel_without_a_per_channel_send():
    """Channel names were validated when they joined the group: no ``send`` (and name check) per channel."""
    async def scenario():
        layer, names = await _layer(3)
        calls = []
        original = layer.send

        async def counting_send(channel, message):
            calls.append(channel)
            await original(channel, message)

        layer.send = counting_send
        await layer.group_send("updates", _delta())
        return calls, [layer.channels[name].qsize() for name in names]

    calls, sizes = asyncio.run(scenario())
    assert calls == []
    assert sizes == [1, 1, 1]
