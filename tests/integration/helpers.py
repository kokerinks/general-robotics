"""A running cloud for tests, with helpers to start robots and users against it."""

import asyncio

from cloud_service.server import CloudServer
from common.cloud_connection import CloudConnection
from common.session_member import SessionMember
from robot import client as robot_client
from user.client import connect_to_robot


class Cloud:
    def __init__(self, server: CloudServer, url: str) -> None:
        self.server = server
        self.url = url
        self.tasks: list[asyncio.Task] = []
        self.connections: dict[str, CloudConnection] = {}  # newest per namespace
        self.user_member: SessionMember | None = None  # the newest
        self.typed: asyncio.Queue[str] = asyncio.Queue()  # commands for the user
        for user_id in ("alice", "bob"):
            setattr(self, user_id, self.server.credentials.add_user(user_id))

    async def start_robot(self, robot_id: str, owner: str = "alice") -> asyncio.Task:
        token = self.server.credentials.add_robot(robot_id, owner)
        task = self._start(robot_client.run(robot_id, token, self.url))
        await until(lambda: self.server.registry.online_connection(robot_id))
        return task

    def connect(self, token: str, robot_id: str) -> asyncio.Task:
        return self._start(connect_to_robot(self.url, token, robot_id))

    async def start_session(self, robot_id: str) -> asyncio.Task:
        user = self.connect(self.alice, robot_id)
        await until(lambda: user.done() or self.session_is_ready())
        assert not user.done(), user.exception()
        # Tests may cut the connection next, so let the user start working first.
        await until(lambda: self.user_member._work_task)
        return user

    def session_is_ready(self) -> bool:
        active = self.server.sessions._sessions
        return bool(active) and active[0].is_set_up

    def _start(self, coroutine) -> asyncio.Task:
        self.tasks.append(asyncio.create_task(coroutine))
        return self.tasks[-1]


async def until(condition) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


async def stop(task: asyncio.Task) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
