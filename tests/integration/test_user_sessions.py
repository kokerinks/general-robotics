import asyncio
import logging

import pytest
from helpers import Cloud, stop, until

from cloud_service.sessions import user_session
from cloud_service.sessions.session_registry import SessionError
from robot import client as robot_client
from user.client import StartError


def test_user_robot_and_player_connect_until_the_user_quits(run_cloud):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        player = cloud.server.sessions._sessions[0].player._process
        assert player.returncode is None

        await stop(user)
        await until(lambda: not cloud.server.sessions._sessions)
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
        cloud.server.credentials.add_robot("off", owner="alice")
        await cloud.start_robot("r1")
        await cloud.start_robot("r2")
        await cloud.start_robot("bobs", owner="bob")
        for robot_id, message in [
            ("unknown", "robot not found"),
            ("bobs", "robot not found"),
            ("off", "off is offline"),
        ]:
            with pytest.raises(StartError, match=message):
                await cloud.connect(cloud.alice, robot_id)

        await cloud.start_session("r1")
        with pytest.raises(StartError, match="r1 is already in use"):
            await cloud.connect(cloud.alice, "r1")
        user_sid = cloud.server.sessions._sessions[0].user.connection_id
        with pytest.raises(SessionError, match="needs its own connection"):
            await cloud.server.sessions.start("r2", "r2-sid", "alice", user_sid)

    run_cloud(check)


def test_user_can_control_several_robots_at_once(run_cloud):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        await cloud.start_robot("r2")
        first = await cloud.start_session("r1")
        second = cloud.connect(cloud.alice, "r2")
        await until(lambda: len(cloud.server.sessions._sessions) == 2)
        await until(lambda: cloud.server.sessions._sessions[1].is_set_up)

        await stop(first)
        await until(lambda: len(cloud.server.sessions._sessions) == 1)
        assert cloud.server.sessions._sessions[0].robot.name == "r2"
        assert not second.done()

    run_cloud(check)


def test_failed_setup_leaves_nothing_behind(run_cloud, monkeypatch):
    async def fail(robot_id: str) -> None:
        raise OSError("cannot start a process")

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        with monkeypatch.context() as patch:
            patch.setattr(user_session.PlayerLauncher, "start", fail)
            with pytest.raises(StartError, match="the session could not be set up"):
                await cloud.connect(cloud.alice, "r1")
        await until(lambda: not cloud.server.sessions._sessions)
        await cloud.start_session("r1")

    run_cloud(check)


def test_readings_and_commands_flow_between_everyone(
    run_cloud, monkeypatch, caplog, capfd, timings
):
    caplog.set_level(logging.INFO)
    timings["sensor_interval"] = 0.02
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
        await received('{"from": "r1", "status": "moving forward, facing 0 degrees"}')
        await received('{"from": "r1", "status": "emergency stop: too close"}')
        await received('processed {"state": 5.0, "status": "too close"}')

        cloud.typed.put_nowait("backward")
        await received('{"from": "r1", "status": "locked: only reset is accepted"}')
        caplog.clear()
        cloud.typed.put_nowait("reset")
        await received('{"from": "r1", "status": "reset, facing 0 degrees"}')
        await received('processed {"state": 25.5, "status": "normal"}')
        await stop(user)

    run_cloud(check)
    player_output = capfd.readouterr().err
    assert 'player r1: status    {"from": "alice", "status": "ready"}' in player_output
    assert 'player r1: sensor    {"state": 25.5}' in player_output


def test_robot_reports_its_direction_while_turning(
    run_cloud, monkeypatch, caplog, timings
):
    caplog.set_level(logging.INFO)
    timings["sensor_interval"] = 0.1
    monkeypatch.setattr("robot.simulated_robot.TURN_SPEED", 900.0)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        await cloud.start_session("r1")
        cloud.typed.put_nowait("right")
        for heading in (90, 180, 270, 0):
            status = f'{{"from": "r1", "status": "facing {heading} degrees"}}'
            await until(lambda: status in caplog.text)

        cloud.typed.put_nowait("stop")
        await until(lambda: '"status": "stopped, ' in caplog.text)
        await asyncio.sleep(0.2)
        caplog.clear()
        await asyncio.sleep(0.5)
        assert "sensor" in caplog.text and "facing" not in caplog.text

    run_cloud(check)


def test_robot_stops_when_it_no_longer_hears_from_the_user(
    run_cloud, monkeypatch, caplog, timings
):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(robot_client, "USER_TIMEOUT", 0.4)
    timings["status_interval"] = 0.05

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        await cloud.start_session("r1")
        cloud.typed.put_nowait("forward")
        await until(lambda: "moving forward" in caplog.text)
        await asyncio.sleep(1)
        assert "lost the user" not in caplog.text

        cloud.typed.put_nowait("starve")
        await until(lambda: '"status": "stopped: lost the user"' in caplog.text)
        assert cloud.session_is_ready()  # the session goes on

        caplog.clear()
        cloud.typed.put_nowait("feed")
        cloud.typed.put_nowait("forward")
        await until(lambda: '"status": "moving forward, ' in caplog.text)
        await asyncio.sleep(1)
        assert "lost the user" not in caplog.text
        assert "starve" not in caplog.text and "feed" not in caplog.text

    run_cloud(check)
