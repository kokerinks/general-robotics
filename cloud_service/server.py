"""Cloud service: tracks robots and connects users to them."""

import argparse
import logging
import ssl
import sys
from pathlib import Path

import socketio
from aiohttp import web

from cloud_service.credentials import DEFAULT_PATH, Credentials
from cloud_service.registry import ReplacedError, RobotRegistry
from cloud_service.sessions import ROBOTS, USERS, SessionError, Sessions

# Socket.IO pings each robot to clean up dead connections. Robot status comes
# from heartbeats instead; see registry.py.
PING_INTERVAL = 2
PING_TIMEOUT = 4
SHUTDOWN_TIMEOUT = 1.0  # seconds to wait for open connections when stopping

HERE = Path(__file__).parent
log = logging.getLogger("cloud")


sio = socketio.AsyncServer(
    async_mode="aiohttp", ping_interval=PING_INTERVAL, ping_timeout=PING_TIMEOUT
)
credentials: Credentials  # opened by create_app()
registry = RobotRegistry()
sessions = Sessions(sio)
robot_ids: dict[str, str] = {}  # sid (Socket.IO's ID for one connection) -> robot_id
user_ids: dict[str, str] = {}  # sid -> user_id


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
    robot_ids[sid] = robot_id
    log.info("%s connected", robot_id)
    if old_sid is not None:
        log.info("%s replaced its previous connection", robot_id)
        # In the background, so a dead connection cannot delay the new one.
        sio.start_background_task(sio.disconnect, old_sid)


@sio.on("heartbeat", namespace=ROBOTS)
async def robot_heartbeat(sid: str) -> None:
    if robot_id := robot_ids.get(sid):
        registry.heartbeat(robot_id, sid)


@sio.on("resume_session", namespace=ROBOTS)
async def resume_robot_session(sid: str, session_id: object = None) -> bool:
    """Put a reconnected robot back in its session. Return False if it is over."""
    robot_id = robot_ids.get(sid)
    return bool(robot_id) and await sessions.resume_robot(robot_id, sid, session_id)


@sio.on("peer_lost", namespace=ROBOTS)
@sio.on("peer_lost", namespace=USERS)
async def peer_lost(sid: str, peer: object = None) -> None:
    # In the background, because ending a session can take a few seconds.
    sio.start_background_task(sessions.peer_lost, sid, peer)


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
            user_ids[sid] = user_id
            log.info("user %s connected", user_id)
        case _:
            log.warning("refused a user with an invalid token")
            raise socketio.exceptions.ConnectionRefusedError("invalid token")


@sio.on("heartbeat", namespace=USERS)
async def user_heartbeat(sid: str) -> None:
    """Socket.IO replies by itself, which tells the user we are still here."""


@sio.on("resume_session", namespace=USERS)
async def resume_user_session(sid: str, session_id: object = None) -> bool:
    """Put a reconnected user back in their session. Return False if it is over."""
    user_id = user_ids.get(sid)
    return bool(user_id) and await sessions.resume_user(user_id, sid, session_id)


@sio.on("start_session", namespace=USERS)
async def start_session(sid: str, robot_id: object) -> str | None:
    """Connect a user to a robot. Return an error message if that fails."""
    user_id = user_ids[sid]
    if robot_id not in credentials.robots_owned_by(user_id):
        return "robot not found"
    robot_sid = registry.online_connection(robot_id)
    if robot_sid is None:
        return f"{robot_id} is offline"
    try:
        await sessions.start(robot_id, robot_sid, user_id, sid)
    except SessionError as error:
        return str(error)
    return None


@sio.on("disconnect", namespace=USERS)
async def disconnect_user(sid: str, reason: str) -> None:
    if user_id := user_ids.pop(sid, None):
        log.info("user %s disconnected: %s", user_id, reason)
        await leave_session(sid, reason)


async def leave_session(sid: str, reason: str) -> None:
    if reason == sio.reason.CLIENT_DISCONNECT:
        await sessions.quit(sid)
    else:
        await sessions.connection_lost(sid)


async def list_robots(request: web.Request) -> web.Response:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    user_id = credentials.find_user(token) if scheme.lower() == "bearer" else None
    if user_id is None:
        raise web.HTTPUnauthorized(headers={"WWW-Authenticate": "Bearer"})
    return web.json_response(registry.list(credentials.robots_owned_by(user_id)))


def create_app(database_path: Path) -> web.Application:
    global credentials
    credentials = Credentials(database_path)
    app = web.Application()
    app.add_routes([web.get("/robots", list_robots)])
    sio.attach(app)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--database", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--cert", type=Path, default=HERE / "cert.pem")
    parser.add_argument("--key", type=Path, default=HERE / "key.pem")
    args = parser.parse_args()
    ssl_context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    try:
        ssl_context.load_cert_chain(args.cert, args.key)
    except OSError as error:
        sys.exit(f"error: cannot load {args.cert} and {args.key}: {error}")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    web.run_app(
        create_app(args.database),
        host=args.host,
        port=args.port,
        ssl_context=ssl_context,
        access_log=None,
        shutdown_timeout=SHUTDOWN_TIMEOUT,
    )


if __name__ == "__main__":
    main()
