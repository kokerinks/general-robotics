"""Runs one session between a user, a robot and a player, from start to end."""

import asyncio
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import socketio

from cloud_service.player_launcher import PlayerLauncher
from cloud_service.session_checks import SessionChecks
from common.timings import Timings

CHECK_INTERVAL = 1.0  # seconds

log = logging.getLogger("sessions")


@dataclass
class Member:
    """The robot or user in a session."""

    name: str
    namespace: str
    connection_id: str | None  # to the cloud, or None while the connection is lost


class UserSession:
    """One session. It stays on while every check in session_checks.py passes."""

    def __init__(
        self,
        sio: socketio.AsyncServer,
        timings: Timings,
        robot: Member,
        user: Member,
    ) -> None:
        self.id = secrets.token_hex()
        self.robot = robot
        self.user = user
        self.player: PlayerLauncher | None = None
        self.checks: SessionChecks | None = None  # once it is set up
        self.end_reason: str | None = None
        self._sio = sio
        self._timings = timings
        self._activity: asyncio.Task[str] | None = None
        self._running: asyncio.Task[None] | None = None

    @property
    def is_set_up(self) -> bool:
        return self.checks is not None

    def member(self, role: str) -> Member:
        return self.robot if role == "robot" else self.user

    def start(self, on_end: Callable[[], None]) -> None:
        self._activity = asyncio.create_task(self._set_up_and_keep_checking())
        self._running = asyncio.create_task(self._run_until_end(on_end))

    async def end(self, reason: str) -> None:
        """End the session early, and wait until it has cleaned up."""
        if not self.end_reason:
            self.end_reason = reason
            self._activity.cancel()
        await asyncio.wait({self._running})

    def handle_heartbeat(
        self, role: str, connection_id: str, hears: list, working: bool
    ) -> None:
        member = self.member(role)
        if member.connection_id != connection_id:
            member.connection_id = connection_id
            log.info("%s is back in its session", member.name)
        if self.is_set_up:
            self.checks.record_heard_peers(role, hears)
            if not working:  # it missed the message that the session is ready
                self._sio.start_background_task(self._send_session_ready, member)

    async def _run_until_end(self, on_end: Callable[[], None]) -> None:
        await asyncio.wait({self._activity})
        if not self.end_reason:
            self.end_reason = self._activity.result()
        ending = {"session_id": self.id, "reason": self.end_reason}
        for member in (self.robot, self.user):
            await self._send_to_member(member, "session_end", ending)
        if self.player:
            await self.player.stop()
        log.info(
            "session ended: %s and %s: %s",
            self.user.name,
            self.robot.name,
            self.end_reason,
        )
        on_end()

    async def _set_up_and_keep_checking(self) -> str:
        """Return the reason that the session has to end."""
        try:
            async with asyncio.timeout(self._timings.setup_timeout):
                await self._connect_everyone()
        except TimeoutError:
            return "setting up the session took too long"
        except Exception:
            log.exception("session for %s failed", self.robot.name)
            return "the session could not be set up"

        log.info("session started: %s and %s", self.user.name, self.robot.name)
        self.checks = SessionChecks(
            {"robot": self.robot.name, "user": self.user.name},
            player_has_exited=lambda: self.player.has_exited,
            session_timeout=self._timings.session_timeout,
        )
        for member in (self.robot, self.user):
            await self._send_session_ready(member)
        while not (reason := self.checks.find_failure_reason()):
            await asyncio.sleep(CHECK_INTERVAL)
        return reason

    async def _connect_everyone(self) -> None:
        """Start a player, then connect it, the robot and the user to each other."""
        self.player = await PlayerLauncher.start(self.robot.name)
        details = {
            "session_id": self.id,
            "robot_id": self.robot.name,
            "user_id": self.user.name,
            "player": self.player.endpoint,
        }
        robot_endpoint, user_endpoint = await asyncio.gather(
            self._send_and_wait_for_reply(self.robot, "open_pubsub", details),
            self._send_and_wait_for_reply(self.user, "open_pubsub", details),
        )
        await asyncio.gather(
            self.player.connect([robot_endpoint, user_endpoint]),
            self._send_and_wait_for_reply(self.robot, "connect_peer", user_endpoint),
            self._send_and_wait_for_reply(self.user, "connect_peer", robot_endpoint),
        )

    async def _send_session_ready(self, member: Member) -> None:
        await self._send_to_member(member, "session_ready", self.robot.name)

    async def _send_to_member(self, member: Member, event: str, data: Any) -> None:
        if member.connection_id:
            await self._sio.emit(
                event, data, to=member.connection_id, namespace=member.namespace
            )

    async def _send_and_wait_for_reply(
        self, member: Member, event: str, data: Any
    ) -> Any:
        return await self._sio.call(
            event,
            data,
            to=member.connection_id,
            namespace=member.namespace,
            timeout=self._timings.setup_timeout,
        )
