import asyncio
from contextlib import asynccontextmanager

import pytest
import zmq

from common.pubsub import PubSub, parse


@asynccontextmanager
async def open_nodes():
    nodes = [PubSub(role, "r1", name=role) for role in ("robot", "player", "user")]
    try:
        yield nodes
    finally:
        for node in nodes:
            await node.close()


def test_waits_until_every_peer_has_subscribed():
    async def check() -> None:
        async with open_nodes() as (robot, player, user):
            robot.connect(player.endpoint)
            robot.connect(user.endpoint)
            player.connect(robot.endpoint)
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(robot.wait_for_peers(), 0.3)
        async with open_nodes() as (robot, player, user):
            player.connect(robot.endpoint)
            user.connect(robot.endpoint)
            await asyncio.sleep(0.3)  # the robot does not know their keys yet
            robot.connect(player.endpoint)
            robot.connect(user.endpoint)
            await asyncio.wait_for(robot.wait_for_peers(), 5)

    asyncio.run(check())


def test_each_topic_reaches_only_its_subscribers():
    async def check() -> None:
        async with open_nodes() as nodes:
            for node in nodes:
                for peer in nodes:
                    if peer is not node:
                        node.connect(peer.endpoint)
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
                robot.connect(peer.endpoint)
                peer.connect(robot.endpoint)
            player.connect(user.endpoint)
            user.connect(player.endpoint)
            async with asyncio.timeout(5):
                await user.wait_for_peers()
                await user.publish("command", {})
                await user.publish("command", {"command": "stop"})
                assert await robot.receive() == ("command", {"command": "stop"})
        assert "ignored a malformed message" in caplog.text

    asyncio.run(check())


@asynccontextmanager
async def open_session():
    """The three programs of a session, all connected."""
    async with open_nodes() as nodes:
        for node in nodes:
            for peer in nodes:
                if peer is not node:
                    node.connect(peer.endpoint)
        async with asyncio.timeout(5):
            await asyncio.gather(*(node.wait_for_peers() for node in nodes))
        yield nodes


def test_can_reopen_straight_after_closing():
    async def check() -> None:
        for _ in range(5):
            async with open_session():
                pass

    asyncio.run(check())


async def hears_robot(robot: PubSub, subscriber: zmq.asyncio.Socket) -> bool:
    subscriber.linger = 0
    subscriber.subscribe(b"")
    subscriber.connect(robot.address)
    for _ in range(20):
        await robot.publish("sensor", {"state": 1})
        if await subscriber.poll(50):
            return True
    return False


@pytest.mark.parametrize("stranger", ["own key", "stolen public key", "no encryption"])
def test_strangers_cannot_listen(stranger):
    async def check() -> None:
        async with open_session() as (robot, _, user):
            with zmq.asyncio.Context() as context:
                subscriber = context.socket(zmq.SUB)
                if stranger != "no encryption":
                    public_key, secret_key = zmq.curve_keypair()
                    if stranger == "stolen public key":
                        public_key = user.endpoint["public_key"].encode()
                    subscriber.curve_publickey = public_key
                    subscriber.curve_secretkey = secret_key
                    subscriber.curve_serverkey = robot.endpoint["public_key"].encode()
                assert not await hears_robot(robot, subscriber)
                subscriber.close()

    asyncio.run(check())


def test_a_fake_user_cannot_send_commands():
    async def check() -> None:
        async with open_nodes() as (robot, player, user):
            fake = PubSub("user", "r1", name="user")
            try:
                # The fake has taken over the address, but not the secret key.
                robot.connect({**user.endpoint, "address": fake.address})
                robot.connect(player.endpoint)
                fake.connect(robot.endpoint)
                fake.connect(player.endpoint)
                receiving = asyncio.create_task(robot.receive())
                for _ in range(20):
                    await fake.publish("command", {"command": "forward"})
                    await asyncio.sleep(0.05)
                assert not receiving.done()
                receiving.cancel()
                await asyncio.wait({receiving})
            finally:
                await fake.close()

    asyncio.run(check())
