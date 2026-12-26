"""Sets up and ends sessions between a user, a robot and a player."""

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import socketio

from cloud_service.player_launcher import PlayerLauncher

SETUP_TIMEOUT = 15.0  # seconds for everyone to connect to each other
ROBOTS = "/"
USERS = "/user"

log = logging.getLogger("sessions")


class SessionError(Exception):
    """A session could not start. The message is shown to the user."""


@dataclass
class Session:
    robot_id: str
    robot_sid: str
    user_id: str
    user_sid: str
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
        for other in self._sessions:
            if other.robot_id == robot_id:
                raise SessionError(f"{robot_id} is already in use")
            if other.user_sid == user_sid:
                raise SessionError("each session needs its own connection")
        session = Session(robot_id, robot_sid, user_id, user_sid)
        self._sessions.append(session)
        session.setup = asyncio.create_task(self._set_up(session))
        await asyncio.wait({session.setup}, timeout=SETUP_TIMEOUT)
        if not session.setup.done():
            await self._end(session, "setting up the session took too long")
        elif not session.setup.cancelled() and (error := session.setup.exception()):
            log.error("session for %s failed", robot_id, exc_info=error)
            await self._end(session, "the session could not be set up")
        if session.end_reason:
            raise SessionError(session.end_reason)
        log.info("session started: %s and %s", user_id, robot_id)
        self._sio.start_background_task(self._end_when_player_exits, session)

    async def end_for(self, sid: str, reason: str) -> None:
        """End the session that this connection belongs to, if any."""
        for session in self._sessions:
            if sid in (session.robot_sid, session.user_sid):
                await self._end(session, reason)
                return

    async def _end_when_player_exits(self, session: Session) -> None:
        await session.player.wait_for_exit()
        await self._end(session, "the player stopped unexpectedly")

    async def _set_up(self, session: Session) -> None:
        session.player = await PlayerLauncher.start(session.robot_id)
        details = {
            "robot_id": session.robot_id,
            "user_id": session.user_id,
            "player": session.player.address,
        }
        robot_address, user_address = await asyncio.gather(
            self._call_robot(session, "open_pubsub", details),
            self._call_user(session, "open_pubsub", details),
        )
        await asyncio.gather(
            session.player.connect([robot_address, user_address]),
            self._call_robot(session, "connect_peer", user_address),
            self._call_user(session, "connect_peer", robot_address),
        )
        await self._tell_both(session, "session_ready", session.robot_id)

    async def _end(self, session: Session, reason: str) -> None:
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
            "session ended: %s and %s: %s", session.user_id, session.robot_id, reason
        )

    async def _call_robot(self, session: Session, event: str, data: Any) -> Any:
        return await self._sio.call(
            event, data, to=session.robot_sid, namespace=ROBOTS, timeout=SETUP_TIMEOUT
        )

    async def _call_user(self, session: Session, event: str, data: Any) -> Any:
        return await self._sio.call(
            event, data, to=session.user_sid, namespace=USERS, timeout=SETUP_TIMEOUT
        )

    async def _tell_both(self, session: Session, event: str, data: Any) -> None:
        await self._sio.emit(event, data, to=session.robot_sid, namespace=ROBOTS)
        await self._sio.emit(event, data, to=session.user_sid, namespace=USERS)
