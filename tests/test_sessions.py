import asyncio
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp import web

from cloud_service import server, sessions
from cloud_service.registry import RobotRegistry
from cloud_service.sessions import SessionError, Sessions
from robot import client as robot_client
from user import client as user_client
from user.client import RefusedError, connect_to_robot


class Cloud:
    """A running cloud, with helpers to start robots and users against it."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.tasks: list[asyncio.Task] = []
        self.typed: asyncio.Queue[str] = asyncio.Queue()  # commands for the user
        for user_id in ("alice", "bob"):
            setattr(self, user_id, server.credentials.add_user(user_id))

    async def start_robot(self, robot_id: str, owner: str = "alice") -> asyncio.Task:
        token = server.credentials.add_robot(robot_id, owner)
        task = self._start(robot_client.run(robot_id, token, self.url))
        await until(lambda: server.registry.online_connection(robot_id))
        return task

    def connect(self, token: str, robot_id: str) -> asyncio.Task:
        return self._start(connect_to_robot(self.url, token, robot_id))

    async def start_session(self, robot_id: str) -> asyncio.Task:
        user = self.connect(self.alice, robot_id)
        await until(lambda: user.done() or is_ready())
        assert not user.done(), user.exception()
        return user

    def _start(self, coroutine) -> asyncio.Task:
        self.tasks.append(asyncio.create_task(coroutine))
        return self.tasks[-1]


def is_ready() -> bool:
    active = server.sessions._sessions
    return bool(active) and active[0].setup.done()


async def until(condition) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


async def stop(task: asyncio.Task) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.fixture
def run_cloud(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "registry", RobotRegistry())
    monkeypatch.setattr(server, "robot_ids", {})
    monkeypatch.setattr(server, "user_ids", {})
    monkeypatch.setattr(server, "sessions", Sessions(server.sio))

    @asynccontextmanager
    async def cloud():
        app = server.create_app(tmp_path / "cloud.db")
        runner = web.AppRunner(app, shutdown_timeout=1)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        running = Cloud(f"http://127.0.0.1:{runner.addresses[0][1]}")
        prompt = SimpleNamespace(prompt_async=lambda **_: running.typed.get())
        monkeypatch.setattr(user_client, "PromptSession", lambda text: prompt)
        try:
            yield running
        finally:
            for task in running.tasks:
                await stop(task)
            await until(lambda: not server.sessions._sessions)
            await runner.cleanup()

    def run(check) -> None:
        async def main() -> None:
            async with asyncio.timeout(30), cloud() as running:
                await check(running)

        asyncio.run(main())

    return run


def test_user_robot_and_player_connect_until_the_user_quits(run_cloud):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        player = server.sessions._sessions[0].player._process
        assert player.returncode is None

        await stop(user)
        await until(lambda: not server.sessions._sessions)
        assert player.returncode == 0

        await cloud.start_session("r1")  # the robot is free again

    run_cloud(check)


def test_user_is_told_when_the_robot_leaves(run_cloud):
    async def check(cloud: Cloud) -> None:
        robot_task = await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        await stop(robot_task)
        assert await user == "r1 disconnected"

    run_cloud(check)


def test_sessions_that_are_not_allowed_are_refused(run_cloud):
    async def check(cloud: Cloud) -> None:
        server.credentials.add_robot("off", owner="alice")
        await cloud.start_robot("r1")
        await cloud.start_robot("r2")
        await cloud.start_robot("bobs", owner="bob")
        for robot_id, message in [
            ("unknown", "robot not found"),
            ("bobs", "robot not found"),
            ("off", "off is offline"),
        ]:
            with pytest.raises(RefusedError, match=message):
                await cloud.connect(cloud.alice, robot_id)

        await cloud.start_session("r1")
        with pytest.raises(RefusedError, match="r1 is already in use"):
            await cloud.connect(cloud.alice, "r1")
        user_sid = server.sessions._sessions[0].user_sid
        with pytest.raises(SessionError, match="needs its own connection"):
            await server.sessions.start("r2", "r2-sid", "alice", user_sid)

    run_cloud(check)


def test_user_can_control_several_robots_at_once(run_cloud):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        await cloud.start_robot("r2")
        first = await cloud.start_session("r1")
        second = cloud.connect(cloud.alice, "r2")
        await until(lambda: len(server.sessions._sessions) == 2)
        await until(lambda: server.sessions._sessions[1].setup.done())

        await stop(first)
        await until(lambda: len(server.sessions._sessions) == 1)
        assert server.sessions._sessions[0].robot_id == "r2"
        assert not second.done()

    run_cloud(check)


def test_failed_setup_leaves_nothing_behind(run_cloud, monkeypatch):
    async def fail(robot_id: str) -> None:
        raise OSError("cannot start a process")

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        with monkeypatch.context() as patch:
            patch.setattr(sessions.PlayerLauncher, "start", fail)
            with pytest.raises(RefusedError, match="could not be set up"):
                await cloud.connect(cloud.alice, "r1")
        assert not server.sessions._sessions
        await cloud.start_session("r1")

    run_cloud(check)


def test_readings_and_commands_flow_between_everyone(
    run_cloud, monkeypatch, caplog, capfd
):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(robot_client, "SENSOR_INTERVAL", 0.02)
    monkeypatch.setattr("robot.simulated_robot.FULL_SPEED", 100.0)

    async def received(message: str) -> None:
        await until(lambda: message in caplog.text)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        await received('processed {"state": 25.5, "status": "normal"}')
        await received('status    {"from": "alice", "status": "ready"}')

        cloud.typed.put_nowait("fly")
        cloud.typed.put_nowait("forward")
        await received('{"from": "r1", "status": "unknown command: fly"}')
        await received('command   {"command": "forward"}')
        await received('{"from": "r1", "status": "moving forward"}')
        await received('{"from": "r1", "status": "emergency stop: too close"}')
        await received('processed {"state": 5.0, "status": "too close"}')

        cloud.typed.put_nowait("backward")
        await received('{"from": "r1", "status": "locked: only reset is accepted"}')
        caplog.clear()
        cloud.typed.put_nowait("reset")
        await received('{"from": "r1", "status": "reset"}')
        await received('processed {"state": 25.5, "status": "normal"}')
        await stop(user)

    run_cloud(check)
    player_output = capfd.readouterr().err
    assert 'player r1: status    {"from": "alice", "status": "ready"}' in player_output
    assert 'player r1: sensor    {"state": 25.5}' in player_output


def test_robot_stops_when_it_no_longer_hears_from_the_user(
    run_cloud, monkeypatch, caplog
):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(robot_client, "USER_TIMEOUT", 0.4)
    monkeypatch.setattr(user_client, "STATUS_INTERVAL", 0.05)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        await cloud.start_session("r1")
        cloud.typed.put_nowait("forward")
        await until(lambda: "moving forward" in caplog.text)
        await asyncio.sleep(1)
        assert "lost the user" not in caplog.text

        monkeypatch.setattr(user_client, "STATUS_INTERVAL", 60)
        await until(lambda: "stopped: lost the user" in caplog.text)
        assert is_ready()  # the session goes on

        caplog.clear()
        cloud.typed.put_nowait("forward")
        await until(lambda: '"status": "moving forward"' in caplog.text)

    run_cloud(check)
