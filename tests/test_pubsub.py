import asyncio

import pytest

from common.pubsub import PubSub


def test_waits_until_every_peer_has_subscribed():
    asyncio.run(check_waiting())


async def check_waiting() -> None:
    nodes = [PubSub("r1") for _ in range(3)]
    try:
        first, second, third = nodes
        second.connect(first.address)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(first.wait_for_subscribers(2), 0.3)
        third.connect(first.address)
        await asyncio.wait_for(first.wait_for_subscribers(1), 5)
    finally:
        for node in nodes:
            node.close()
