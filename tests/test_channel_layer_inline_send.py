"""TwiccChannelLayer.group_send queues inline: no suspension unless a consumer falls behind."""

import asyncio

from twicc.channel_layer import TwiccChannelLayer


def _frame(n):
    return {"type": "broadcast", "data": {"type": "session_updated", "n": n}}


async def _layer(channels=3, capacity=1000):
    layer = TwiccChannelLayer(capacity=capacity)
    names = [await layer.new_channel() for _ in range(channels)]
    for name in names:
        await layer.group_add("updates", name)
    return layer, names


async def _ran_during(send):
    """Whether another ready task got to run while ``send`` was awaited."""
    ran = []

    async def mark():  # Completes at its first step: any suspension of ``send`` lets it run.
        ran.append(True)

    other = asyncio.create_task(mark())
    await send()
    during = bool(ran)
    await other
    return during


def test_a_group_send_does_not_let_other_tasks_run():
    async def scenario():
        layer, names = await _layer()
        during = await _ran_during(lambda: layer.group_send("updates", _frame(1)))
        return during, [layer.channels[name].qsize() for name in names]

    during, sizes = asyncio.run(scenario())
    assert during is False
    # Already queued for every channel when the call returns.
    assert sizes == [1, 1, 1]


def test_a_queue_falling_behind_makes_the_send_yield():
    async def scenario():
        layer, names = await _layer(channels=2)
        for i in range(TwiccChannelLayer.BURST_THRESHOLD - 1):
            await layer.group_send("updates", _frame(i))
        # Up to the threshold, nothing else runs; past it, the send yields once.
        at_threshold = await _ran_during(lambda: layer.group_send("updates", _frame(-1)))
        past_it = await _ran_during(lambda: layer.group_send("updates", _frame(-2)))
        return at_threshold, past_it

    assert asyncio.run(scenario()) == (False, True)


def test_each_channel_gets_its_own_copy_in_order():
    async def scenario():
        layer, names = await _layer(channels=2)
        for i in range(3):
            await layer.group_send("updates", _frame(i))
        first = [await layer.receive(names[0]) for _ in range(3)]
        first[0]["data"]["n"] = "mutated"
        second = [await layer.receive(names[1]) for _ in range(3)]
        return [m["data"]["n"] for m in second]

    assert asyncio.run(scenario()) == [0, 1, 2]


def test_a_full_channel_breaks_without_stopping_the_others():
    async def scenario():
        layer, names = await _layer(channels=2, capacity=2)
        for i in range(2):
            await layer.group_send("updates", _frame(i))
        # Only the second consumer keeps up.
        await layer.receive(names[1])
        await layer.receive(names[1])
        await layer.group_send("updates", _frame(2))
        return (
            names[0] in layer._broken,
            [item[1]["data"]["type"] for item in layer.channels[names[0]]._queue],
            (await layer.receive(names[1]))["data"]["n"],
        )

    broken, first, second = asyncio.run(scenario())
    assert broken is True
    assert first == [TwiccChannelLayer.RESYNC_MESSAGE_TYPE]
    assert second == 2
