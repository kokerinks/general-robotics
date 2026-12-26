"""The robot's and user's side of a session, set up by the cloud."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

import socketio

from common.cloud_connection import CloudConnection
from common.pubsub import PubSub

RECONNECT_TIMEOUT = 10.0  # seconds to reconnect to the cloud before a session ends
RESUME_REPLY_TIMEOUT = 5.0

log = logging.getLogger("session")


class SessionMember:
    def __init__(
        self,
        cloud: CloudConnection,
        role: str,
        work: Callable[[PubSub], Awaitable[None]],
    ) -> None:
        """Run work(pubsub) from when a session is ready until it ends."""
        self._cloud = cloud
        self._role = role
        self._work = work
        self._working: asyncio.Task | None = None
        self._session_id: str | None = None
        self._pubsub: PubSub | None = None
        self._timeout: asyncio.TimerHandle | None = None
        self._giving_up: asyncio.Task | None = None
        self._ended = asyncio.Event()
        self._end_reason = ""
        cloud.on("open_pubsub", self._open_pubsub)
        cloud.on("connect_peer", self._connect_peer)
        cloud.on("session_ready", self._session_ready)
        cloud.on("session_end", self.close)
        cloud.on_connect = self._resume
        cloud.on_disconnect = self._connection_lost

    async def wait_for_end(self) -> str:
        """Wait until the session ends and return the reason."""
        await self._ended.wait()
        return self._end_reason

    async def close(self, reason: str) -> None:
        """End our side of the session, if there is one."""
        self._cancel_timeout()
        pubsub, self._pubsub = self._pubsub, None
        working, self._working = self._working, None
        if pubsub:
            self._session_id = None
            if working:
                # Let the work stop first, so it never uses a closed connection.
                working.cancel()
                await asyncio.wait({working})
            pubsub.close()
            log.info("session ended: %s", reason)
            self._end_reason = reason
            self._ended.set()

    async def _open_pubsub(self, data: dict) -> str:
        """Start our pub/sub server and return its address."""
        await self.close("replaced by a new session")
        self._session_id = data["session_id"]
        self._pubsub = PubSub(
            self._role, data["robot_id"], name=data[f"{self._role}_id"]
        )
        self._pubsub.connect(data["player"])
        log.info("pub/sub server started at %s", self._pubsub.address)
        return self._pubsub.address

    async def _connect_peer(self, address: str) -> bool:
        """Connect to the last peer. Reply once both peers are connected to us."""
        self._pubsub.connect(address)
        await self._pubsub.wait_for_peers()
        return True

    async def _session_ready(self, robot_id: str) -> None:
        log.info("session ready: user, %s and player are connected", robot_id)
        self._working = asyncio.create_task(self._run_work(self._pubsub))

    async def _run_work(self, pubsub: PubSub) -> None:
        try:
            await self._work(pubsub)
        except Exception:
            log.exception("stopped working because of an error")

    async def _connection_lost(self) -> None:
        """Keep the session for a while. Its direct connections still work."""
        self._cancel_timeout()
        if self._pubsub:
            log.info("keeping the session for %gs", RECONNECT_TIMEOUT)
            self._timeout = asyncio.get_running_loop().call_later(
                RECONNECT_TIMEOUT, self._give_up
            )

    def _give_up(self) -> None:
        reason = "could not reconnect to the cloud in time"
        self._giving_up = asyncio.create_task(self.close(reason))

    def _cancel_timeout(self) -> None:
        if self._timeout:
            self._timeout.cancel()
            self._timeout = None

    async def _resume(self) -> None:
        """Ask the cloud whether our session is still on.

        Robots also do this without a session, to tell the cloud they restarted.
        """
        session_id = self._session_id
        try:
            resumed = await self._cloud.call(
                "resume_session", session_id, timeout=RESUME_REPLY_TIMEOUT
            )
        except socketio.exceptions.SocketIOError:
            return  # the connection dropped again; the next one will retry
        if session_id is None or session_id != self._session_id:
            return
        if resumed:
            self._cancel_timeout()
            log.info("back in the session")
        else:
            await self.close("it ended while we were disconnected")
