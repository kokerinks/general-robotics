"""Cloud service: tracks connected robots and lists them for users."""

import argparse
import logging
import sys
from pathlib import Path

import socketio
from aiohttp import web

from credentials import DEFAULT_PATH, Credentials
from registry import ReplacedError, RobotRegistry

# Socket.IO pings each robot to clean up dead connections. Robot status comes
# from heartbeats instead; see registry.py.
PING_INTERVAL = 2
PING_TIMEOUT = 4
SHUTDOWN_TIMEOUT = 1.0  # seconds to wait for open connections when stopping

log = logging.getLogger("cloud")


sio = socketio.AsyncServer(
    async_mode="aiohttp", ping_interval=PING_INTERVAL, ping_timeout=PING_TIMEOUT
)
credentials = Credentials()
registry = RobotRegistry()
robot_ids: dict[str, str] = {}  # sid (Socket.IO's ID for one connection) -> robot_id


def unauthorized() -> socketio.exceptions.ConnectionRefusedError:
    # Deliberately vague, so outsiders cannot find out which robot IDs exist.
    return socketio.exceptions.ConnectionRefusedError(
        "invalid robot ID or token", "unauthorized"
    )


@sio.event
async def connect(sid: str, environ: dict, auth: dict | None) -> None:
    """Accept a robot, or refuse it by raising."""
    match auth:
        case {"robot_id": str(robot_id), "token": str(token)} if (
            credentials.verify_robot(robot_id, token)
        ):
            pass
        case {"robot_id": str(robot_id)}:
            reason = "wrong token" if robot_id in credentials.robots else "unknown ID"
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


@sio.event
async def heartbeat(sid: str) -> None:
    if robot_id := robot_ids.get(sid):
        registry.heartbeat(robot_id, sid)


@sio.event
async def disconnect(sid: str, reason: str) -> None:
    if robot_id := robot_ids.pop(sid, None):
        registry.disconnect(robot_id, sid)
        log.info("%s disconnected: %s", robot_id, reason)


async def list_robots(request: web.Request) -> web.Response:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    user_id = credentials.find_user(token) if scheme.lower() == "bearer" else None
    if user_id is None:
        raise web.HTTPUnauthorized(headers={"WWW-Authenticate": "Bearer"})
    return web.json_response(registry.list(credentials.robots_owned_by(user_id)))


def create_app(credentials_path: Path) -> web.Application:
    credentials.load(credentials_path)
    for robot_id in credentials.robots:
        registry.add(robot_id)

    app = web.Application()
    app.add_routes([web.get("/robots", list_robots)])
    sio.attach(app)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--credentials", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args()
    if not args.credentials.exists():
        sys.exit(f"error: {args.credentials} not found; run register.py first")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    web.run_app(
        create_app(args.credentials),
        host=args.host,
        port=args.port,
        access_log=None,
        shutdown_timeout=SHUTDOWN_TIMEOUT,
    )


if __name__ == "__main__":
    main()
