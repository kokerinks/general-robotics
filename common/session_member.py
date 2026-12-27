"""The robot's and user's side of a session, set up by the cloud."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from common.cloud_connection import CloudConnection
from common.expected_topics import find_peers_heard_from
from common.pubsub import PubSub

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
        self._work_task: asyncio.Task | None = None
        self._session_id: str | None = None
        self._pubsub: PubSub | None = None
        self._session_timeout = 0.0  # seconds; set when a session starts
        self._session_timer: asyncio.TimerHandle | None = None
        self._ending: asyncio.Task | None = None
        self._ended = asyncio.Event()
        self.was_ready = False  # whether the last session got as far as being ready
        self._end_reason = ""
        cloud.on("open_pubsub", self._open_pubsub)
        cloud.on("connect_peer", self._connect_peer)
        cloud.on("session_ready", self._session_ready)
        cloud.on("session_end", self._session_end)
        cloud.heartbeat_data = self._heartbeat_data
        cloud.on_heartbeat_reply = self._heartbeat_reply

    async def join_session(self, session_id: str) -> None:
        """Follow a session until it ends, starting before it has been set up."""
        if session_id == self._session_id:
            return
        await self.end_session("replaced by a new session")
        self._session_timeout = (await self._cloud.timings()).session_timeout
        self._session_id = session_id
        self._restart_session_timer()

    async def _open_pubsub(self, data: dict) -> dict:
        """Start our pub/sub server and return its endpoint."""
        await self.join_session(data["session_id"])
        self._pubsub = PubSub(
            self._role, data["robot_id"], name=data[f"{self._role}_id"]
        )
        self._pubsub.connect(data["player"])
        log.info("pub/sub server started at %s", self._pubsub.address)
        return self._pubsub.endpoint

    async def _connect_peer(self, endpoint: dict) -> bool:
        """Connect to the last peer. Reply once both peers are connected to us."""
        self._pubsub.connect(endpoint)
        await self._pubsub.wait_for_peers()
        return True

    async def _session_ready(self, robot_id: str) -> None:
        """Start working. The cloud repeats this until our heartbeats say we are."""
        if not self._pubsub or self._work_task:
            return
        log.info("session ready: user, %s and player are connected", robot_id)
        self._work_task = asyncio.create_task(self._run_work(self._pubsub))

    async def _run_work(self, pubsub: PubSub) -> None:
        try:
            await self._work(pubsub)
        except Exception:
            log.exception("stopped working because of an error")

    def _heartbeat_data(self) -> dict | None:
        """Tell the cloud which session we are in, and which peers we can hear."""
        if not self._session_id:
            return None
        topics = set()
        if self._pubsub:
            topics, self._pubsub.heard = self._pubsub.heard, set()
        return {
            "session_id": self._session_id,
            "hears": find_peers_heard_from(self._role, topics),
            "working": self._work_task is not None,
        }

    async def _heartbeat_reply(self, sent: dict | None, session_is_on: bool) -> None:
        if sent is None or sent["session_id"] != self._session_id:
            return  # about an earlier session, or none
        if session_is_on:
            self._restart_session_timer()
        else:
            await self.end_session("the session ended while we were disconnected")

    def _restart_session_timer(self) -> None:
        """End our side if the cloud does not confirm the session again in time."""
        if self._session_timer:
            self._session_timer.cancel()
        self._session_timer = asyncio.get_running_loop().call_later(
            self._session_timeout, self._end_after_losing_cloud
        )

    def _end_after_losing_cloud(self) -> None:
        reason = (
            "lost the cloud and could not reconnect "
            f"within {self._session_timeout:g} seconds"
        )
        self._ending = asyncio.create_task(self.end_session(reason))

    async def _session_end(self, data: dict) -> None:
        # Setup can fail before we have joined, and we still need the reason.
        await self.join_session(data["session_id"])
        await self.end_session(data["reason"])

    async def end_session(self, reason: str) -> None:
        """End our side of the session, if there is one."""
        if not self._session_id:
            return
        self._session_id = None
        self._session_timer.cancel()
        pubsub, self._pubsub = self._pubsub, None
        work_task, self._work_task = self._work_task, None
        if work_task:
            # Let the work stop first, so it never uses a closed connection.
            work_task.cancel()
            await asyncio.wait({work_task})
        if pubsub:
            await pubsub.close()
        self.was_ready = work_task is not None
        outcome = "session ended" if self.was_ready else "session could not start"
        log.info("%s: %s", outcome, reason)
        self._end_reason = reason
        self._ended.set()

    async def wait_for_end(self) -> str:
        """Wait until the session ends and return the reason."""
        await self._ended.wait()
        return self._end_reason
