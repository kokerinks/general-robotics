"""Sets up sessions between a user, a robot and a player, and keeps checking them.

A session stays on only while every check passes: see Sessions._failed_check().
"""

import asyncio
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import socketio

from cloud_service.player_launcher import PlayerLauncher
from common.session_member import EXPECTED_TOPICS, SESSION_TIMEOUT

SETUP_TIMEOUT = 15.0  # seconds for everyone to connect to each other
ROBOTS = "/"
USERS = "/user"
CHECK_INTERVAL = 1.0
LINKS = [  # (who, must keep hearing from)
    ("robot", "cloud"),
    ("user", "cloud"),
    *((role, peer) for role, peers in EXPECTED_TOPICS.items() for peer in peers),
]

log = logging.getLogger("sessions")


class SessionError(Exception):
    """A session could not start. The message is shown to the user."""


@dataclass
class Member:
    """The robot or user in a session."""

    name: str
    namespace: str
    sid: str | None  # its connection to the cloud, or None while that is lost


@dataclass
class Session:
    robot: Member
    user: Member
    id: str = field(default_factory=secrets.token_hex)
    player: PlayerLauncher | None = None
    setup: asyncio.Task | None = None
    end_reason: str | None = None
    last_heard: dict[tuple[str, str], float] = field(default_factory=dict)  # by link

    def member(self, role: str) -> Member:
        return self.robot if role == "robot" else self.user


class Sessions:
    def __init__(self, sio: socketio.AsyncServer) -> None:
        self._sio = sio
        self._sessions: list[Session] = []

    async def start(
        self, robot_id: str, robot_sid: str, user_id: str, user_sid: str
    ) -> None:
        await self._end_abandoned(robot_id, user_id)
        for other in self._sessions:
            if other.robot.name == robot_id:
                raise SessionError(f"{robot_id} is already in use")
            if other.user.sid == user_sid:
                raise SessionError("each session needs its own connection")
        session = Session(
            robot=Member(robot_id, ROBOTS, robot_sid),
            user=Member(user_id, USERS, user_sid),
        )
        self._sessions.append(session)
        session.setup = asyncio.create_task(self._set_up(session))
        await asyncio.wait({session.setup}, timeout=SETUP_TIMEOUT)
        if not session.setup.done():
            await self._end_session(session, "setting up the session took too long")
        elif not session.setup.cancelled() and (error := session.setup.exception()):
            log.error("session for %s failed", robot_id, exc_info=error)
            await self._end_session(session, "the session could not be set up")
        if session.end_reason:
            raise SessionError(session.end_reason)
        log.info("session started: %s and %s", user_id, robot_id)
        self._sio.start_background_task(self._keep_checking, session)

    async def quit(self, sid: str) -> None:
        """End the session that this connection belongs to, if any."""
        session, member = self._find(sid)
        if session:
            await self._end_session(session, f"{member.name} disconnected")

    async def connection_lost(self, sid: str) -> None:
        """Note that a member is gone. The checks end the session if it stays away."""
        session, member = self._find(sid)
        if session and not session.setup.done():
            await self._end_session(session, f"{member.name} disconnected")
        elif session:
            member.sid = None
            log.info("%s lost the cloud, waiting for it to reconnect", member.name)

    def heartbeat(self, role: str, name: str, sid: str, data: object) -> bool:
        """Record who a robot or user can hear. Return whether its session is on."""
        match data:
            case {"session_id": str(session_id), "hears": list(hears)}:
                pass
            case _:
                session_id, hears = None, []
        for session in self._sessions:
            member = session.member(role)
            if member.name != name:
                continue
            if session.id == session_id:
                if member.sid != sid:
                    member.sid = sid
                    log.info("%s is back in its session", name)
                for peer in ["cloud", *hears]:
                    if (role, peer) in LINKS:
                        session.last_heard[role, peer] = time.monotonic()
                return True
            if role == "robot" and member.sid != sid:
                # In the background, so that the robot gets its reply in time.
                self._sio.start_background_task(
                    self._end_session, session, f"{name} restarted"
                )
        return False

    async def _keep_checking(self, session: Session) -> None:
        session.last_heard = dict.fromkeys(LINKS, time.monotonic())
        while not session.end_reason:
            await asyncio.sleep(CHECK_INTERVAL)
            if reason := self._failed_check(session):
                await self._end_session(session, reason)

    def _failed_check(self, session: Session) -> str | None:
        """Return why the session must end, or None if every check passes."""
        if session.player.has_exited:
            return "the player stopped unexpectedly"
        for role, peer in LINKS:
            silence = time.monotonic() - session.last_heard[role, peer]
            if silence >= SESSION_TIMEOUT:
                return (
                    f"{session.member(role).name} lost the {peer} and could not "
                    f"reconnect within {SESSION_TIMEOUT:g} seconds"
                )
        return None

    def _find(self, sid: str) -> tuple[Session, Member] | tuple[None, None]:
        for session in self._sessions:
            for member in (session.robot, session.user):
                if member.sid == sid:
                    return session, member
        return None, None

    async def _end_abandoned(self, robot_id: str, user_id: str) -> None:
        """Let a user whose program crashed straight back in."""
        for session in list(self._sessions):
            if (session.robot.name, session.user.name) == (robot_id, user_id):
                if session.user.sid is None:
                    await self._end_session(session, f"{user_id} started a new session")

    async def _set_up(self, session: Session) -> None:
        session.player = await PlayerLauncher.start(session.robot.name)
        details = {
            "session_id": session.id,
            "robot_id": session.robot.name,
            "user_id": session.user.name,
            "player": session.player.address,
        }
        robot_address, user_address = await asyncio.gather(
            self._call(session.robot, "open_pubsub", details),
            self._call(session.user, "open_pubsub", details),
        )
        await asyncio.gather(
            session.player.connect([robot_address, user_address]),
            self._call(session.robot, "connect_peer", user_address),
            self._call(session.user, "connect_peer", robot_address),
        )
        await self._tell_both(session, "session_ready", session.robot.name)

    async def _end_session(self, session: Session, reason: str) -> None:
        if session.end_reason:
            return
        session.end_reason = reason
        session.setup.cancel()
        await asyncio.wait({session.setup})
        await self._tell_both(session, "session_end", reason)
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
            timeout=SETUP_TIMEOUT,
        )

    async def _tell_both(self, session: Session, event: str, data: Any) -> None:
        for member in (session.robot, session.user):
            if member.sid:
                await self._sio.emit(
                    event, data, to=member.sid, namespace=member.namespace
                )
