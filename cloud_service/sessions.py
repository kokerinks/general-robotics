"""Sets up and ends sessions between a user, a robot and a player."""

import asyncio
import logging
import secrets
from dataclasses import dataclass, field
from typing import Any

import socketio

from cloud_service.player_launcher import PlayerLauncher
from common.session_member import RECONNECT_TIMEOUT, SILENCE_TIMEOUT

SETUP_TIMEOUT = 15.0  # seconds for everyone to connect to each other
ROBOTS = "/"
USERS = "/user"

log = logging.getLogger("sessions")


class SessionError(Exception):
    """A session could not start. The message is shown to the user."""


@dataclass
class Member:
    """The robot or user in a session."""

    name: str
    namespace: str
    sid: str | None  # its connection to the cloud, or None while that is lost
    timeout: asyncio.TimerHandle | None = None  # ends the session if it stays lost


@dataclass
class Session:
    robot: Member
    user: Member
    id: str = field(default_factory=secrets.token_hex)
    player: PlayerLauncher | None = None
    setup: asyncio.Task | None = None
    end_reason: str | None = None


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
        self._sio.start_background_task(self._end_when_player_exits, session)

    async def quit(self, sid: str) -> None:
        """End the session that this connection belongs to, if any."""
        session, member = self._find(sid)
        if session:
            await self._end_session(session, f"{member.name} disconnected")

    async def connection_lost(self, sid: str) -> None:
        """Give a robot or user some time to reconnect before ending its session."""
        session, member = self._find(sid)
        if not session:
            return
        if not session.setup.done():
            await self._end_session(session, f"{member.name} disconnected")
            return
        member.sid = None
        member.timeout = asyncio.get_running_loop().call_later(
            RECONNECT_TIMEOUT,
            self._sio.start_background_task,
            self._end_session,
            session,
            f"{member.name} lost the cloud and could not reconnect "
            f"within {RECONNECT_TIMEOUT:g} seconds",
        )
        log.info("%s lost the cloud, waiting for it to reconnect", member.name)

    async def peer_lost(self, sid: str, peer: object) -> None:
        """End a session because one member no longer hears from another."""
        session, member = self._find(sid)
        if session and peer in ("user", "robot", "player"):
            reason = (
                f"{member.name} lost the {peer} and could not reconnect "
                f"within {SILENCE_TIMEOUT:g} seconds"
            )
            await self._end_session(session, reason)

    async def resume_robot(self, robot_id: str, sid: str, session_id: object) -> bool:
        for session in list(self._sessions):
            if session.robot.name != robot_id:
                continue
            if session.id == session_id:
                return self._resume(session, session.robot, sid)
            if session.robot.sid != sid:
                await self._end_session(session, f"{robot_id} restarted")
        return False

    async def resume_user(self, user_id: str, sid: str, session_id: object) -> bool:
        for session in self._sessions:
            if session.user.name == user_id and session.id == session_id:
                return self._resume(session, session.user, sid)
        return False

    def _resume(self, session: Session, member: Member, sid: str) -> bool:
        if session.end_reason:
            return False
        if member.timeout:
            member.timeout.cancel()
        member.sid = sid
        log.info("%s is back in its session", member.name)
        return True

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

    async def _end_when_player_exits(self, session: Session) -> None:
        await session.player.wait_for_exit()
        await self._end_session(session, "the player stopped unexpectedly")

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
        for member in (session.robot, session.user):
            if member.timeout:
                member.timeout.cancel()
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
