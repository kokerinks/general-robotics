"""Cloud service: tracks robots and connects users to them."""

import argparse
import asyncio
import logging
import os
import ssl
import sys
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from pathlib import Path

import socketio
from aiohttp import web
from dotenv import load_dotenv

from cloud_service.credentials import DEFAULT_PATH, Credentials
from cloud_service.robot_registry import ReplacedError, RobotRegistry
from cloud_service.sessions.session_registry import (
    ROBOTS,
    USERS,
    SessionError,
    SessionRegistry,
)
from cloud_service.settings import read_safe_distance, read_timings
from common.timings import Timings

# Socket.IO pings each robot to clean up dead connections. Robot status comes
# from heartbeats instead; see robot_registry.py.
PING_INTERVAL = 2
PING_TIMEOUT = 4
LOGIN_TIMEOUT = 5.0  # seconds to log in before the connection is closed
SHUTDOWN_TIMEOUT = 1.0  # seconds to wait for open connections when stopping

HERE = Path(__file__).parent
LOGIN_TIMER = web.RequestKey("LOGIN_TIMER", asyncio.TimerHandle)
log = logging.getLogger("cloud")


@web.middleware
async def require_login(
    request: web.Request,
    handler: Callable[[web.Request], Awaitable[web.StreamResponse]],
) -> web.StreamResponse:
    """Close a connection that does not log in, so that it cannot block others."""

    def close() -> None:
        log.warning("closed a connection that did not log in")
        request.transport.abort()

    timer = asyncio.get_running_loop().call_later(LOGIN_TIMEOUT, close)
    request[LOGIN_TIMER] = timer
    try:
        return await handler(request)  # for a WebSocket, returns once it closes
    finally:
        timer.cancel()


def cancel_login_timer(environ: dict) -> None:
    environ["aiohttp.request"][LOGIN_TIMER].cancel()


def unauthorized_robot_error() -> socketio.exceptions.ConnectionRefusedError:
    # Deliberately vague, so outsiders cannot find out which robot IDs exist.
    return socketio.exceptions.ConnectionRefusedError(
        "invalid robot ID or token", "unauthorized"
    )


class CloudServer:
    def __init__(self, database_path: Path, timings: Timings) -> None:
        self.sio = socketio.AsyncServer(
            async_mode="aiohttp",
            transports=["websocket"],
            ping_interval=PING_INTERVAL,
            ping_timeout=PING_TIMEOUT,
        )
        self.timings = timings
        self.credentials = Credentials(database_path)
        self.registry = RobotRegistry(timings.offline_timeout)
        self.sessions = SessionRegistry(self.sio, timings)
        # By sid, Socket.IO's ID for one connection.
        self.robot_ids: dict[str, str] = {}
        self.user_ids: dict[str, str] = {}

        self.sio.on("connect", self.connect_robot, namespace=ROBOTS)
        self.sio.on("get_timings", self.get_timings, namespace=ROBOTS)
        self.sio.on("heartbeat", self.robot_heartbeat, namespace=ROBOTS)
        self.sio.on("disconnect", self.disconnect_robot, namespace=ROBOTS)

        self.sio.on("connect", self.connect_user, namespace=USERS)
        self.sio.on("get_timings", self.get_timings, namespace=USERS)
        self.sio.on("heartbeat", self.user_heartbeat, namespace=USERS)
        self.sio.on("start_session", self.start_session, namespace=USERS)
        self.sio.on("disconnect", self.disconnect_user, namespace=USERS)

        self.app = web.Application(middlewares=[require_login])
        self.app.add_routes([web.get("/robots", self.list_robots)])
        self.sio.attach(self.app)

    async def connect_robot(self, sid: str, environ: dict, auth: dict | None) -> None:
        """Accept a robot, or refuse it by raising."""
        match auth:
            case {"robot_id": str(robot_id), "token": str(token)} if (
                self.credentials.verify_robot(robot_id, token)
            ):
                pass
            case {"robot_id": str(robot_id)}:
                known = self.credentials.has_robot(robot_id)
                reason = "wrong token" if known else "unknown ID"
                log.warning("refused robot %.100r: %s", robot_id, reason)
                raise unauthorized_robot_error()
            case _:
                log.warning("refused a robot that sent no ID")
                raise unauthorized_robot_error()
        instance_id = auth.get("instance_id")
        if not isinstance(instance_id, str) or not instance_id:
            raise socketio.exceptions.ConnectionRefusedError("instance_id is required")
        try:
            old_sid = self.registry.connect(robot_id, sid, instance_id)
        except ReplacedError:
            log.warning("refused %s: replaced by a newer connection", robot_id)
            raise socketio.exceptions.ConnectionRefusedError(
                "replaced by a newer connection"
            ) from None
        cancel_login_timer(environ)
        self.robot_ids[sid] = robot_id
        log.info("%s connected", robot_id)
        if old_sid is not None:
            log.info("%s replaced its previous connection", robot_id)
            # In the background, so a dead connection cannot delay the new one.
            self.sio.start_background_task(self.sio.disconnect, old_sid)

    async def robot_heartbeat(self, sid: str, data: object = None) -> bool:
        """Return whether the session that the robot thinks it is in is still on."""
        robot_id = self.robot_ids.get(sid)
        if not robot_id:
            return False
        self.registry.heartbeat(robot_id, sid)
        return self.sessions.handle_heartbeat("robot", robot_id, sid, data)

    async def disconnect_robot(self, sid: str, reason: str) -> None:
        robot_id = self.robot_ids.pop(sid, None)
        if not robot_id:
            return
        self.registry.disconnect(robot_id, sid)
        log.info("%s disconnected: %s", robot_id, reason)
        await self.leave_session(sid, reason)

    async def connect_user(self, sid: str, environ: dict, auth: dict | None) -> None:
        """Accept a user, or refuse them by raising."""
        match auth:
            case {"token": str(token)} if user_id := self.credentials.find_user(token):
                cancel_login_timer(environ)
                self.user_ids[sid] = user_id
                log.info("user %s connected", user_id)
            case _:
                log.warning("refused a user with an invalid token")
                raise socketio.exceptions.ConnectionRefusedError("invalid token")

    async def user_heartbeat(self, sid: str, data: object = None) -> bool:
        """Return whether the session that the user thinks they are in is still on."""
        user_id = self.user_ids.get(sid)
        if not user_id:
            return False
        return self.sessions.handle_heartbeat("user", user_id, sid, data)

    async def start_session(self, sid: str, robot_id: object) -> dict[str, str]:
        """Reply straight away with the new session's ID, or an error if refused.

        The user hears separately when the session is ready, or why setup failed.
        """
        user_id = self.user_ids[sid]
        if robot_id not in self.credentials.robots_owned_by(user_id):
            return {"error": "robot not found"}
        robot_sid = self.registry.online_connection(robot_id)
        if robot_sid is None:
            return {"error": f"{robot_id} is offline"}
        try:
            session_id = await self.sessions.start(robot_id, robot_sid, user_id, sid)
        except SessionError as error:
            return {"error": str(error)}
        return {"session_id": session_id}

    async def disconnect_user(self, sid: str, reason: str) -> None:
        user_id = self.user_ids.pop(sid, None)
        if not user_id:
            return
        log.info("user %s disconnected: %s", user_id, reason)
        await self.leave_session(sid, reason)

    async def leave_session(self, sid: str, reason: str) -> None:
        if reason == self.sio.reason.CLIENT_DISCONNECT:
            await self.sessions.handle_member_quit(sid)
        else:
            await self.sessions.handle_member_connection_lost(sid)

    async def get_timings(self, sid: str) -> dict[str, float]:
        return asdict(self.timings)

    async def list_robots(self, request: web.Request) -> web.Response:
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        is_bearer = scheme.lower() == "bearer"
        user_id = self.credentials.find_user(token) if is_bearer else None
        if user_id is None:
            raise web.HTTPUnauthorized(headers={"WWW-Authenticate": "Bearer"})
        robot_ids = self.credentials.robots_owned_by(user_id)
        return web.json_response(self.registry.list(robot_ids))


def main() -> None:
    load_dotenv(Path(__file__).with_name(".env"))
    argparse.ArgumentParser(description=__doc__).parse_args()  # takes no options
    try:
        timings = read_timings(os.environ)
        read_safe_distance(os.environ)  # players use it, but a mistake should show now
    except ValueError as error:
        sys.exit(f"error: {error}")
    cert = os.environ.get("CLOUD_CERT", HERE / "cert.pem")
    key = os.environ.get("CLOUD_KEY", HERE / "key.pem")
    ssl_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    try:
        ssl_context.load_cert_chain(cert, key)
    except OSError as error:
        sys.exit(f"error: cannot load {cert} and {key}: {error}")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    database_path = Path(os.environ.get("CLOUD_DATABASE", DEFAULT_PATH))
    web.run_app(
        CloudServer(database_path, timings).app,
        host=os.environ.get("CLOUD_HOST", "127.0.0.1"),
        port=int(os.environ.get("CLOUD_PORT", 8080)),
        ssl_context=ssl_context,
        access_log=None,
        keepalive_timeout=LOGIN_TIMEOUT,  # closes connections that send nothing
        shutdown_timeout=SHUTDOWN_TIMEOUT,
    )


if __name__ == "__main__":
    main()
