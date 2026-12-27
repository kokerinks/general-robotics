"""Runs the real cloud, robot or user as its own process, with short time limits.

Used by test_failures.py, which cannot change the limits inside another process.
"""

import asyncio
import logging
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web

from cloud_service import server
from cloud_service.sessions import player_launcher, user_session
from cloud_service.settings import DEFAULT_TIMINGS
from common import cloud_connection
from robot import client as robot_client
from user import client as user_client

TIMINGS = replace(
    DEFAULT_TIMINGS,
    heartbeat_interval=0.2,
    heartbeat_reply_timeout=0.5,
    status_interval=0.1,
    sensor_interval=0.1,
    session_timeout=1.0,
)


def shorten_limits() -> None:
    user_session.CHECK_INTERVAL = 0.1
    cloud_connection.HANDSHAKE_TIMEOUT = 0.5
    robot_client.USER_TIMEOUT = 0.5
    player_launcher.STOP_TIMEOUT = 0.3
    server.PING_INTERVAL = 0.2
    server.PING_TIMEOUT = 0.5


async def run_user(url: str, token: str, robot_id: str) -> None:
    lines = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(lines), sys.stdin
    )

    async def read_line(**_) -> str:
        return (await lines.readline()).decode()

    # The real prompt needs a terminal.
    user_client.PromptSession = lambda _: SimpleNamespace(prompt_async=read_line)
    await user_client.connect_to_robot(url, token, robot_id)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    shorten_limits()
    match sys.argv[1:]:
        case ["cloud", database, port]:
            app = server.CloudServer(Path(database), TIMINGS).app
            web.run_app(app, host="127.0.0.1", port=int(port), print=None)
        case ["robot", url, token, robot_id]:
            asyncio.run(robot_client.run(robot_id, token, url))
        case ["user", url, token, robot_id]:
            asyncio.run(run_user(url, token, robot_id))
