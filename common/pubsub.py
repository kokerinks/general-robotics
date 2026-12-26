"""A pub/sub server that talks to its peers directly, without a broker."""

import json
import logging

import zmq
import zmq.asyncio

HOST = "127.0.0.1"
SUBSCRIPTIONS = {
    "robot": ["command", "status"],
    "player": ["sensor", "status"],
    "user": ["sensor", "processed", "status"],
}
CONTENT = {  # topic -> the field that every message must have, and its type
    "sensor": ("state", int | float),
    "processed": ("state", int | float),
    "command": ("command", str),
    "status": ("status", str),
}

log = logging.getLogger("received")


class PubSub:
    def __init__(self, role: str, robot_id: str, name: str) -> None:
        self._role = role
        self._robot_id = robot_id
        self._name = name
        self.heard: set[str] = set()  # topics received since this was last cleared
        self._context = zmq.asyncio.Context()
        # XPUB is a PUB socket that also reports each new subscriber.
        self._publisher = self._context.socket(zmq.XPUB)
        self._publisher.setsockopt(zmq.XPUB_VERBOSE, 1)
        port = self._publisher.bind_to_random_port(f"tcp://{HOST}")
        self.address = f"tcp://{HOST}:{port}"
        self._subscriber = self._context.socket(zmq.SUB)
        for topic in SUBSCRIPTIONS[role]:
            self._subscriber.subscribe(self._full_topic(topic))

    def connect(self, address: str) -> None:
        """Subscribe to a peer."""
        self._subscriber.connect(address)

    async def wait_for_peers(self) -> None:
        """Wait until both peers have subscribed to all of their topics."""
        # Messages sent before a peer has subscribed are lost, so wait for them.
        missing = [
            b"\x01" + self._full_topic(topic)
            for role, topics in SUBSCRIPTIONS.items()
            if role != self._role
            for topic in topics
        ]
        while missing:
            subscription = await self._publisher.recv()
            if subscription in missing:
                missing.remove(subscription)

    async def publish(self, topic: str, message: dict) -> None:
        await self._publisher.send_multipart(
            [self._full_topic(topic), json.dumps(message).encode()]
        )

    async def publish_status(self, status: str, repeat: bool = False) -> None:
        """Tell everyone what we are doing now. Repeats are not printed."""
        message = {"from": self._name, "status": status}
        if repeat:
            message["repeat"] = True
        await self.publish("status", message)

    async def receive(self) -> tuple[str, dict]:
        """Wait for the next message, print it, and return its topic and content."""
        while True:
            frames = await self._subscriber.recv_multipart()
            try:
                topic, message = parse(frames)
                break
            except ValueError as error:
                log.warning("ignored a malformed message: %s", error)
        self.heard.add(topic)
        if not message.get("repeat"):
            log.info("%-9s %s", topic, json.dumps(message))
        return topic, message

    def close(self) -> None:
        self._context.destroy(linger=0)

    def _full_topic(self, topic: str) -> bytes:
        return f"robot/{self._robot_id}/{topic}".encode()


def parse(frames: list[bytes]) -> tuple[str, dict]:
    """Return a message's topic and content. Raise ValueError if it is malformed."""
    full_topic, content = frames
    topic = full_topic.decode().rpartition("/")[2]
    message = json.loads(content)
    if topic not in CONTENT:
        raise ValueError(f"unknown topic {topic!r}")
    field, expected_type = CONTENT[topic]
    if not isinstance(message, dict) or not isinstance(
        message.get(field), expected_type
    ):
        raise ValueError(f"{topic} needs a {field!r} field of the right type")
    return topic, message
