"""The robot's and user's side of a session, set up by the cloud."""

import asyncio
import logging

from common.cloud_connection import CloudConnection
from common.pubsub import PubSub

log = logging.getLogger("session")


class SessionMember:
    def __init__(self, cloud: CloudConnection) -> None:
        self._pubsub: PubSub | None = None
        self._ended = asyncio.Event()
        self._end_reason = ""
        cloud.on("open_pubsub", self._open_pubsub)
        cloud.on("connect_peer", self._connect_peer)
        cloud.on("session_ready", self._session_ready)
        cloud.on("session_end", self._session_end)
        cloud.on_disconnect = lambda: self._close("disconnected from the cloud")

    async def wait_for_end(self) -> str:
        """Wait until the session ends and return the reason."""
        await self._ended.wait()
        return self._end_reason

    async def _open_pubsub(self, data: dict) -> str:
        """Start our pub/sub server and return its address."""
        self._pubsub = PubSub(data["robot_id"])
        self._pubsub.connect(data["player"])
        log.info("pub/sub server started at %s", self._pubsub.address)
        return self._pubsub.address

    async def _connect_peer(self, address: str) -> bool:
        """Connect to the last peer. Reply once both peers are connected to us."""
        self._pubsub.connect(address)
        await self._pubsub.wait_for_subscribers(2)
        return True

    async def _session_ready(self, robot_id: str) -> None:
        log.info("session ready: user, %s and player are connected", robot_id)

    async def _session_end(self, reason: str) -> None:
        self._close(reason)

    def _close(self, reason: str) -> None:
        if self._pubsub:
            self._pubsub.close()
            self._pubsub = None
            log.info("session ended: %s", reason)
            self._end_reason = reason
            self._ended.set()
