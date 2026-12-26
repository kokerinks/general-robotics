"""A pub/sub server that talks to its peers directly, without a broker."""

import zmq
import zmq.asyncio

HOST = "127.0.0.1"


class PubSub:
    def __init__(self, robot_id: str) -> None:
        self._status_topic = f"robot/{robot_id}/status".encode()
        self._context = zmq.asyncio.Context()
        # XPUB is a PUB socket that also reports each new subscriber.
        self._publisher = self._context.socket(zmq.XPUB)
        self._publisher.setsockopt(zmq.XPUB_VERBOSE, 1)
        port = self._publisher.bind_to_random_port(f"tcp://{HOST}")
        self.address = f"tcp://{HOST}:{port}"
        self._subscriber = self._context.socket(zmq.SUB)
        self._subscriber.subscribe(self._status_topic)

    def connect(self, address: str) -> None:
        """Subscribe to a peer."""
        self._subscriber.connect(address)

    async def wait_for_subscribers(self, count: int) -> None:
        # Messages sent before a peer has subscribed are lost, so wait for them.
        while count:
            if await self._publisher.recv() == b"\x01" + self._status_topic:
                count -= 1

    def close(self) -> None:
        self._context.destroy(linger=0)
