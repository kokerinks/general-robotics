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
from cloud_service.session_registry import ROBOTS, USERS, SessionError, SessionRegistry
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


sio = socketio.AsyncServer(
    async_mode="aiohttp",
    transports=["websocket"],
    ping_interval=PING_INTERVAL,
    ping_timeout=PING_TIMEOUT,
)
# Set by create_app():
timings: Timings
credentials: Credentials
registry: RobotRegistry
sessions: SessionRegistry

robot_ids: dict[str, str] = {}  # sid (Socket.IO's ID for one connection) -> robot_id
user_ids: dict[str, str] = {}  # sid -> user_id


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


def logged_in(environ: dict) -> None:
    environ["aiohttp.request"][LOGIN_TIMER].cancel()


def unauthorized() -> socketio.exceptions.ConnectionRefusedError:
    # Deliberately vague, so outsiders cannot find out which robot IDs exist.
    return socketio.exceptions.ConnectionRefusedError(
        "invalid robot ID or token", "unauthorized"
    )


@sio.on("connect", namespace=ROBOTS)
async def connect_robot(sid: str, environ: dict, auth: dict | None) -> None:
    """Accept a robot, or refuse it by raising."""
    match auth:
        case {"robot_id": str(robot_id), "token": str(token)} if (
            credentials.verify_robot(robot_id, token)
        ):
            pass
        case {"robot_id": str(robot_id)}:
            reason = "wrong token" if credentials.has_robot(robot_id) else "unknown ID"
            log.warning("refused robot %.100r: %s", robot_id, reason)
            raise unauthorized()
        case _:
            log.warning("refused a robot that sent no ID")
            raise unauthorized()
    instance_id = auth.get("instance_id")
    if not isinstance(instance_id, str) or not instance_id:
        raise socketio.exceptions.ConnectionRefusedError("instance_id is required")
    try:
        old_sid = registry.connect(robot_id, sid, instance_id)
    except ReplacedError:
        log.warning("refused %s: replaced by a newer connection", robot_id)
        raise socketio.exceptions.ConnectionRefusedError(
            "replaced by a newer connection"
        ) from None
    logged_in(environ)
    robot_ids[sid] = robot_id
    log.info("%s connected", robot_id)
    if old_sid is not None:
        log.info("%s replaced its previous connection", robot_id)
        # In the background, so a dead connection cannot delay the new one.
        sio.start_background_task(sio.disconnect, old_sid)


@sio.on("get_timings", namespace=ROBOTS)
@sio.on("get_timings", namespace=USERS)
async def get_timings(sid: str) -> dict[str, float]:
    return asdict(timings)


@sio.on("heartbeat", namespace=ROBOTS)
async def robot_heartbeat(sid: str, data: object = None) -> bool:
    """Return whether the session that the robot thinks it is in is still on."""
    if robot_id := robot_ids.get(sid):
        registry.heartbeat(robot_id, sid)
        return sessions.handle_heartbeat("robot", robot_id, sid, data)
    return False


@sio.on("disconnect", namespace=ROBOTS)
async def disconnect_robot(sid: str, reason: str) -> None:
    if robot_id := robot_ids.pop(sid, None):
        registry.disconnect(robot_id, sid)
        log.info("%s disconnected: %s", robot_id, reason)
        await leave_session(sid, reason)


@sio.on("connect", namespace=USERS)
async def connect_user(sid: str, environ: dict, auth: dict | None) -> None:
    """Accept a user, or refuse them by raising."""
    match auth:
        case {"token": str(token)} if user_id := credentials.find_user(token):
            logged_in(environ)
            user_ids[sid] = user_id
            log.info("user %s connected", user_id)
        case _:
            log.warning("refused a user with an invalid token")
            raise socketio.exceptions.ConnectionRefusedError("invalid token")


@sio.on("heartbeat", namespace=USERS)
async def user_heartbeat(sid: str, data: object = None) -> bool:
    if user_id := user_ids.get(sid):
        return sessions.handle_heartbeat("user", user_id, sid, data)
    return False


@sio.on("start_session", namespace=USERS)
async def start_session(sid: str, robot_id: object) -> dict[str, str]:
    """Reply straight away with the new session's ID, or an error if refused.

    The user hears separately when the session is ready, or why setup failed.
    """
    user_id = user_ids[sid]
    if robot_id not in credentials.robots_owned_by(user_id):
        return {"error": "robot not found"}
    robot_sid = registry.online_connection(robot_id)
    if robot_sid is None:
        return {"error": f"{robot_id} is offline"}
    try:
        return {"session_id": await sessions.start(robot_id, robot_sid, user_id, sid)}
    except SessionError as error:
        return {"error": str(error)}


@sio.on("disconnect", namespace=USERS)
async def disconnect_user(sid: str, reason: str) -> None:
    if user_id := user_ids.pop(sid, None):
        log.info("user %s disconnected: %s", user_id, reason)
        await leave_session(sid, reason)


async def leave_session(sid: str, reason: str) -> None:
    if reason == sio.reason.CLIENT_DISCONNECT:
        await sessions.handle_member_quit(sid)
    else:
        await sessions.handle_member_connection_lost(sid)


async def list_robots(request: web.Request) -> web.Response:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    user_id = credentials.find_user(token) if scheme.lower() == "bearer" else None
    if user_id is None:
        raise web.HTTPUnauthorized(headers={"WWW-Authenticate": "Bearer"})
    return web.json_response(registry.list(credentials.robots_owned_by(user_id)))


def create_app(database_path: Path, chosen_timings: Timings) -> web.Application:
    global timings, credentials, registry, sessions
    timings = chosen_timings
    credentials = Credentials(database_path)
    registry = RobotRegistry(timings.offline_timeout)
    sessions = SessionRegistry(sio, timings)
    app = web.Application(middlewares=[require_login])
    app.add_routes([web.get("/robots", list_robots)])
    sio.attach(app)
    return app


def main() -> None:
    load_dotenv(Path(__file__).with_name(".env"))
    argparse.ArgumentParser(description=__doc__).parse_args()  # takes no options
    try:
        chosen_timings = read_timings(os.environ)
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

    web.run_app(
        create_app(
            Path(os.environ.get("CLOUD_DATABASE", DEFAULT_PATH)), chosen_timings
        ),
        host=os.environ.get("CLOUD_HOST", "127.0.0.1"),
        port=int(os.environ.get("CLOUD_PORT", 8080)),
        ssl_context=ssl_context,
        access_log=None,
        keepalive_timeout=LOGIN_TIMEOUT,  # closes connections that send nothing
        shutdown_timeout=SHUTDOWN_TIMEOUT,
    )


if __name__ == "__main__":
    main()
