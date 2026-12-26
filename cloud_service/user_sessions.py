"""Sets up and ends sessions between a user, a robot and a player.

A session stays on only while every check in common/session_checks.py passes.
"""

import asyncio
import logging
import secrets
from dataclasses import dataclass, field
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
    sid: str | None  # its connection to the cloud, or None while that is lost


@dataclass
class UserSession:
    robot: Member
    user: Member
    id: str = field(default_factory=secrets.token_hex)
    player: PlayerLauncher | None = None
    setup: asyncio.Task | None = None
    end_reason: str | None = None
    checks: SessionChecks | None = None  # once it is set up

    def member(self, role: str) -> Member:
        return self.robot if role == "robot" else self.user


class UserSessions:
    def __init__(self, sio: socketio.AsyncServer, timings: Timings) -> None:
        self._sio = sio
        self._timings = timings
        self._sessions: list[UserSession] = []

    async def start(
        self, robot_id: str, robot_sid: str, user_id: str, user_sid: str
    ) -> str:
        """Begin setting up a session and return its ID, or raise SessionError."""
        await self._end_abandoned(robot_id, user_id)
        for other in self._sessions:
            if other.robot.name == robot_id:
                raise SessionError(f"{robot_id} is already in use")
            if other.user.sid == user_sid:
                raise SessionError("each session needs its own connection")
        session = UserSession(
            robot=Member(robot_id, ROBOTS, robot_sid),
            user=Member(user_id, USERS, user_sid),
        )
        self._sessions.append(session)
        session.setup = asyncio.create_task(self._set_up(session))
        self._sio.start_background_task(self._run_session, session)
        return session.id

    async def _run_session(self, session: UserSession) -> None:
        """See a session through its setup, then keep checking it until it ends."""
        robot_id, user_id = session.robot.name, session.user.name
        await asyncio.wait({session.setup}, timeout=self._timings.setup_timeout)
        if not session.setup.done():
            await self._end_session(session, "setting up the session took too long")
        elif not session.setup.cancelled() and (error := session.setup.exception()):
            log.error("session for %s failed", robot_id, exc_info=error)
            await self._end_session(session, "the session could not be set up")
        if session.end_reason:
            return
        log.info("session started: %s and %s", user_id, robot_id)
        session.checks = SessionChecks(
            {"robot": robot_id, "user": user_id},
            player_has_exited=lambda: session.player.has_exited,
            session_timeout=self._timings.session_timeout,
        )
        await self._keep_checking(session)

    async def quit(self, sid: str) -> None:
        """End the session that this connection belongs to, if any."""
        session, member = self._find_session_by_connection(sid)
        if session:
            await self._end_session(session, f"{member.name} disconnected")

    async def connection_lost(self, sid: str) -> None:
        """Note that a member is gone. The checks end the session if it stays away."""
        session, member = self._find_session_by_connection(sid)
        if session and not session.setup.done():
            await self._end_session(session, f"{member.name} disconnected")
        elif session:
            member.sid = None
            log.info("%s lost the cloud, waiting for it to reconnect", member.name)

    def heartbeat(self, role: str, name: str, sid: str, data: object) -> bool:
        """Record who a robot or user can hear. Return whether its session is on."""
        match data:
            case {
                "session_id": str(session_id),
                "hears": list(hears),
                "working": bool(working),
            }:
                session = self._find_session_by_id(role, name, session_id)
            case _:
                session = None
        if not session:
            if role == "robot":
                self._end_if_restarted(name, sid)
            return False

        member = session.member(role)
        if member.sid != sid:
            member.sid = sid
            log.info("%s is back in its session", name)
        if session.checks:
            session.checks.record(role, hears)
            if not working:
                self._repeat_ready(session, member)
        return True

    async def _keep_checking(self, session: UserSession) -> None:
        while not session.end_reason:
            await asyncio.sleep(CHECK_INTERVAL)
            if reason := session.checks.failure():
                await self._end_session(session, reason)

    def _find_session_by_connection(
        self, sid: str
    ) -> tuple[UserSession, Member] | tuple[None, None]:
        for session in self._sessions:
            for member in (session.robot, session.user):
                if member.sid == sid:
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

    def _end_if_restarted(self, robot_id: str, sid: str) -> None:
        """End the session that a robot was in before its program restarted."""
        for session in self._sessions:
            if session.robot.name == robot_id and session.robot.sid != sid:
                # In the background, so that the robot gets its reply in time.
                self._sio.start_background_task(
                    self._end_session, session, f"{robot_id} restarted"
                )

    def _repeat_ready(self, session: UserSession, member: Member) -> None:
        """Tell a robot or user again that the session is ready, as it missed that."""
        self._sio.start_background_task(self._tell_ready, session, member)

    async def _end_abandoned(self, robot_id: str, user_id: str) -> None:
        """Let a user whose program crashed straight back in."""
        for session in list(self._sessions):
            if (session.robot.name, session.user.name) == (robot_id, user_id):
                if session.user.sid is None:
                    await self._end_session(session, f"{user_id} started a new session")

    async def _set_up(self, session: UserSession) -> None:
        session.player = await PlayerLauncher.start(session.robot.name)
        details = {
            "session_id": session.id,
            "robot_id": session.robot.name,
            "user_id": session.user.name,
            "player": session.player.endpoint,
        }
        robot_endpoint, user_endpoint = await asyncio.gather(
            self._call(session.robot, "open_pubsub", details),
            self._call(session.user, "open_pubsub", details),
        )
        await asyncio.gather(
            session.player.connect([robot_endpoint, user_endpoint]),
            self._call(session.robot, "connect_peer", user_endpoint),
            self._call(session.user, "connect_peer", robot_endpoint),
        )
        for member in (session.robot, session.user):
            await self._tell_ready(session, member)

    async def _end_session(self, session: UserSession, reason: str) -> None:
        if session.end_reason:
            return
        session.end_reason = reason
        session.setup.cancel()
        await asyncio.wait({session.setup})
        for member in (session.robot, session.user):
            await self._tell(
                member, "session_end", {"session_id": session.id, "reason": reason}
            )
        if session.player:
            await session.player.stop()
        self._sessions.remove(session)
        log.info(
            "session ended: %s and %s: %s",
            session.user.name,
            session.robot.name,
            reason,
        )

    async def _call(self, member: Member, event: str, data: Any) -> Any:
        return await self._sio.call(
            event,
            data,
            to=member.sid,
            namespace=member.namespace,
            timeout=self._timings.setup_timeout,
        )

    async def _tell_ready(self, session: UserSession, member: Member) -> None:
        await self._tell(member, "session_ready", session.robot.name)

    async def _tell(self, member: Member, event: str, data: Any) -> None:
        if member.sid:
            await self._sio.emit(event, data, to=member.sid, namespace=member.namespace)
