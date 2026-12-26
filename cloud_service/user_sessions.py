"""Runs sessions between a user, a robot and a player.

UserSession runs one session from start to end. UserSessions keeps track of them all.
"""

import asyncio
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import socketio

from cloud_service.player_launcher import PlayerLauncher
from common.session_checks import SessionChecks
from common.timings import Timings

ROBOTS = "/"
USERS = "/user"
CHECK_INTERVAL = 1.0

log = logging.getLogger("sessions")


class SessionError(Exception):
    """A session is not allowed. The message is shown to the user."""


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


class UserSessions:
    """Every session that is on. Passes heartbeats and disconnects to the right one."""

    def __init__(self, sio: socketio.AsyncServer, timings: Timings) -> None:
        self._sio = sio
        self._timings = timings
        self._sessions: list[UserSession] = []

    async def start(
        self,
        robot_id: str,
        robot_connection_id: str,
        user_id: str,
        user_connection_id: str,
    ) -> str:
        """Begin setting up a session and return its ID, or raise SessionError."""
        await self._end_abandoned_session(robot_id, user_id)
        for other in self._sessions:
            if other.robot.name == robot_id:
                raise SessionError(f"{robot_id} is already in use")
            if other.user.connection_id == user_connection_id:
                raise SessionError("each session needs its own connection")
        session = UserSession(
            self._sio,
            self._timings,
            robot=Member(robot_id, ROBOTS, robot_connection_id),
            user=Member(user_id, USERS, user_connection_id),
        )
        self._sessions.append(session)
        session.start(on_end=lambda: self._sessions.remove(session))
        return session.id

    async def handle_member_quit(self, connection_id: str) -> None:
        """End the session that this connection belongs to, if any."""
        session, member = self._find_session_by_connection(connection_id)
        if session:
            await session.end(f"{member.name} disconnected")

    async def handle_member_connection_lost(self, connection_id: str) -> None:
        """Note that a member is gone. The checks end the session if it stays away."""
        session, member = self._find_session_by_connection(connection_id)
        if session and session.is_set_up:
            member.connection_id = None
            log.info("%s lost the cloud, waiting for it to reconnect", member.name)
        elif session:
            await session.end(f"{member.name} disconnected")

    def handle_heartbeat(
        self, role: str, name: str, connection_id: str, data: object
    ) -> bool:
        """Return whether the session that a robot or user says it is in is still on."""
        match data:
            case {
                "session_id": str(session_id),
                "hears": list(hears),
                "working": bool(working),
            }:
                session = self._find_session_by_id(role, name, session_id)
            case _:
                session = None
        if session:
            session.handle_heartbeat(role, connection_id, hears, working)
        elif role == "robot":
            self._end_session_if_robot_restarted(name, connection_id)
        return session is not None

    def _find_session_by_connection(
        self, connection_id: str
    ) -> tuple[UserSession, Member] | tuple[None, None]:
        for session in self._sessions:
            for member in (session.robot, session.user):
                if member.connection_id == connection_id:
                    return session, member
        return None, None

    def _find_session_by_id(
        self, role: str, name: str, session_id: str
    ) -> UserSession | None:
        """Find a session by its ID, but only if this robot or user is part of it."""
        for session in self._sessions:
            if session.id == session_id and session.member(role).name == name:
                return session
        return None

    def _end_session_if_robot_restarted(
        self, robot_id: str, connection_id: str
    ) -> None:
        """End the session that a robot was in before its program restarted."""
        for session in self._sessions:
            robot = session.robot
            if robot.name == robot_id and robot.connection_id != connection_id:
                # In the background, so that the robot gets its reply in time.
                self._sio.start_background_task(session.end, f"{robot_id} restarted")

    async def _end_abandoned_session(self, robot_id: str, user_id: str) -> None:
        """Let a user whose program crashed straight back in."""
        for session in list(self._sessions):
            if (session.robot.name, session.user.name) == (robot_id, user_id):
                if session.user.connection_id is None:
                    await session.end(f"{user_id} started a new session")
