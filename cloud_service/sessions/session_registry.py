"""Keeps track of every session that is on."""

import logging

import socketio

from cloud_service.sessions.user_session import Member, UserSession
from common.timings import Timings

ROBOTS = "/"
USERS = "/user"

log = logging.getLogger("sessions")


class SessionError(Exception):
    """A session is not allowed. The message is shown to the user."""


class SessionRegistry:
    """Starts sessions, and passes heartbeats and disconnects to the right one."""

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
        session, member = self._find_session_by_connection(connection_id)
        if not session:
            return
        if session.is_set_up:
            # The checks end the session if they stay away.
            member.connection_id = None
            log.info("%s lost the cloud, waiting for it to reconnect", member.name)
        else:
            # Setup cannot finish without them.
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
