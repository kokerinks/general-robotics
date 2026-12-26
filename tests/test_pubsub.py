import asyncio
from contextlib import asynccontextmanager

import pytest

from common.pubsub import PubSub, parse


@asynccontextmanager
async def open_nodes():
    nodes = [PubSub(role, "r1", name=role) for role in ("robot", "player", "user")]
    try:
        yield nodes
    finally:
        for node in nodes:
            node.close()


def test_waits_until_every_peer_has_subscribed():
    async def check() -> None:
        async with open_nodes() as (robot, player, user):
            player.connect(robot.address)
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(robot.wait_for_peers(), 0.3)
        async with open_nodes() as (robot, player, user):
            player.connect(robot.address)
            user.connect(robot.address)
            await asyncio.wait_for(robot.wait_for_peers(), 5)

    asyncio.run(check())


def test_each_topic_reaches_only_its_subscribers():
    async def check() -> None:
        async with open_nodes() as nodes:
            for node in nodes:
                for peer in nodes:
                    if peer is not node:
                        node.connect(peer.address)
            async with asyncio.timeout(5):
                await asyncio.gather(*(node.wait_for_peers() for node in nodes))
                robot, player, user = nodes
                await robot.publish("sensor", {"state": 1})
                await player.publish("processed", {"state": 2})
                await user.publish("command", {"command": "stop"})
                for node in nodes:
                    await node.publish_status("done")
                assert await topics_until_done(robot) == ["command"]
                assert await topics_until_done(player) == ["sensor"]
                assert await topics_until_done(user) == ["processed", "sensor"]

    asyncio.run(check())


async def topics_until_done(node: PubSub) -> list[str]:
    """Read until both peers report "done", and return the other topics received."""
    topics = []
    while topics.count("status") < 2:
        topic, _ = await node.receive()
        topics.append(topic)
    return sorted(topic for topic in topics if topic != "status")


@pytest.mark.parametrize(
    "frames",
    [
        [b"robot/r1/command"],
        [b"robot/r1/command", b"not json"],
        [b"robot/r1/command", b"[]"],
        [b"robot/r1/command", b"{}"],
        [b"robot/r1/command", b'{"command": ["stop"]}'],
        [b"robot/r1/sensor", b'{"state": "far"}'],
        [b"robot/r1/status-2", b'{"status": "ready"}'],
        [b"robot/r1/status", b'{"status": "\xff"}'],
    ],
)
def test_malformed_messages_are_rejected(frames):
    with pytest.raises(ValueError):
        parse(frames)


def test_malformed_messages_are_skipped(caplog):
    async def check() -> None:
        async with open_nodes() as (robot, player, user):
            for peer in (player, user):
                robot.connect(peer.address)
                peer.connect(robot.address)
            player.connect(user.address)
            async with asyncio.timeout(5):
                await user.wait_for_peers()
                await user.publish("command", {})
                await user.publish("command", {"command": "stop"})
                assert await robot.receive() == ("command", {"command": "stop"})
        assert "ignored a malformed message" in caplog.text

    asyncio.run(check())
