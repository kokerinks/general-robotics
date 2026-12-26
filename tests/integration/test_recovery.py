import asyncio
import logging
import shutil
import signal

import pytest
from helpers import Cloud, stop, until

from cloud_service import server, user_sessions
from common import cloud_connection, session_checks, session_member
from robot import client as robot_client
from user import client as user_client
from user.client import RefusedError

ROBOTS = user_sessions.ROBOTS
USERS = user_sessions.USERS
TRUE = shutil.which("true")


@pytest.fixture(autouse=True)
def short_timeouts(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(session_checks, "SESSION_TIMEOUT", 3)
    monkeypatch.setattr(session_member, "SESSION_TIMEOUT", 3)
    monkeypatch.setattr(user_sessions, "CHECK_INTERVAL", 0.1)
    monkeypatch.setattr(cloud_connection, "HEARTBEAT_INTERVAL", 0.1)


async def drop(cloud: Cloud, namespace: str, reconnect: bool = True) -> None:
    """Cut a connection to the cloud without saying goodbye."""
    connection = cloud.connections[namespace]._sio
    connection.reconnection = reconnect
    await connection.eio.ws.close()


@pytest.mark.parametrize("namespace", [ROBOTS, USERS])
def test_session_survives_a_short_drop(run_cloud, caplog, namespace):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        session = server.sessions._sessions[0]
        await until(lambda: caplog.text.count("session ready: ") == 2)
        await drop(cloud, namespace)
        await until(lambda: "is back in its session" in caplog.text)

        await asyncio.sleep(3.2)  # longer than the time allowed to reconnect
        assert server.sessions._sessions == [session]
        cloud.typed.put_nowait("forward")
        await until(lambda: '"status": "moving forward"' in caplog.text)
        assert not user.done()

    run_cloud(check)


@pytest.mark.parametrize(
    "namespace, reason",
    [
        (ROBOTS, "r1 lost the cloud and could not reconnect within 0.3 seconds"),
        (USERS, "lost the cloud and could not reconnect within 0.3 seconds"),
    ],
)
def test_session_ends_after_a_long_drop(run_cloud, monkeypatch, namespace, reason):
    monkeypatch.setattr(session_checks, "SESSION_TIMEOUT", 0.3)
    monkeypatch.setattr(session_member, "SESSION_TIMEOUT", 0.3)
    monkeypatch.setattr(robot_client, "SENSOR_INTERVAL", 0.05)
    monkeypatch.setattr(user_client, "STATUS_INTERVAL", 0.05)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        await drop(cloud, namespace, reconnect=False)
        assert await user == reason
        await until(lambda: not server.sessions._sessions)

    run_cloud(check)


def test_returning_after_the_session_ended_closes_it(run_cloud, monkeypatch):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        session = server.sessions._sessions[0]
        await drop(cloud, USERS)
        await until(lambda: session.user.sid is None)
        monkeypatch.setattr(session_checks, "SESSION_TIMEOUT", 0)
        assert await user == "it ended while we were disconnected"

    run_cloud(check)


def test_crashed_user_can_connect_again_straight_away(run_cloud):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        await cloud.start_session("r1")
        old = server.sessions._sessions[0]
        await drop(cloud, USERS, reconnect=False)
        await until(lambda: old.user.sid is None)

        with pytest.raises(RefusedError, match="robot not found"):
            await cloud.connect(cloud.bob, "r1")
        cloud.connect(cloud.alice, "r1")
        await until(lambda: old not in server.sessions._sessions)
        assert old.end_reason == "alice started a new session"
        await until(lambda: server.sessions._sessions)
        await until(lambda: server.sessions._sessions[0].setup.done())

    run_cloud(check)


def test_restarted_robot_ends_its_old_session(run_cloud):
    async def check(cloud: Cloud) -> None:
        token = server.credentials.add_robot("r1", "alice")
        cloud._start(robot_client.run("r1", token, cloud.url))
        await until(lambda: server.registry.online_connection("r1"))
        user = await cloud.start_session("r1")
        await drop(cloud, ROBOTS, reconnect=False)
        cloud._start(robot_client.run("r1", token, cloud.url))
        assert await user == "r1 restarted"
        await until(lambda: not server.sessions._sessions)
        await cloud.start_session("r1")

    run_cloud(check)


def test_session_ends_when_the_player_crashes(run_cloud):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        server.sessions._sessions[0].player._process.kill()
        assert await user == "the player stopped unexpectedly"
        await until(lambda: not server.sessions._sessions)
        await cloud.start_session("r1")

    run_cloud(check)


def test_player_that_does_not_stop_is_killed(run_cloud, monkeypatch):
    monkeypatch.setattr("cloud_service.player_launcher.STOP_TIMEOUT", 0.3)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        process = server.sessions._sessions[0].player._process
        process.send_signal(signal.SIGSTOP)
        await stop(user)
        await until(lambda: not server.sessions._sessions)
        assert process.returncode == -signal.SIGKILL

    run_cloud(check)


def test_player_that_dies_at_startup_is_reported(run_cloud, monkeypatch):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        with monkeypatch.context() as patch:
            # "true" ignores its arguments and exits without printing an address.
            patch.setattr("cloud_service.player_launcher.sys.executable", TRUE)
            with pytest.raises(RefusedError, match="could not be set up"):
                await cloud.connect(cloud.alice, "r1")
        assert not server.sessions._sessions

    run_cloud(check)


def test_slow_setup_is_given_up(run_cloud, monkeypatch):
    async def never_connect(self, addresses: list[str]) -> None:
        await asyncio.sleep(60)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        with monkeypatch.context() as patch:
            patch.setattr(user_sessions, "SETUP_TIMEOUT", 1)
            patch.setattr(user_sessions.PlayerLauncher, "connect", never_connect)
            with pytest.raises(RefusedError, match="took too long"):
                await cloud.connect(cloud.alice, "r1")
        assert not server.sessions._sessions
        await cloud.start_session("r1")

    run_cloud(check)


@pytest.fixture
def short_silence(monkeypatch):
    monkeypatch.setattr(session_checks, "SESSION_TIMEOUT", 0.6)
    monkeypatch.setattr(session_member, "SESSION_TIMEOUT", 0.6)
    monkeypatch.setattr(robot_client, "SENSOR_INTERVAL", 0.05)
    monkeypatch.setattr(user_client, "STATUS_INTERVAL", 0.05)
    monkeypatch.setattr("cloud_service.player_launcher.STOP_TIMEOUT", 0.3)


@pytest.mark.parametrize(
    "silent, reason",
    [
        ("user", "r1 lost the user"),
        ("robot", "alice lost the robot"),
        ("player", "alice lost the player"),
    ],
)
def test_session_ends_when_a_peer_goes_silent(
    run_cloud, short_silence, monkeypatch, silent, reason
):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        await asyncio.sleep(1.5)
        assert not user.done()  # nobody is silent yet

        if silent == "user":
            cloud.typed.put_nowait("starve")
        elif silent == "robot":
            monkeypatch.setattr(robot_client, "SENSOR_INTERVAL", 60)
        else:
            process = server.sessions._sessions[0].player._process
            process.send_signal(signal.SIGSTOP)
        assert await user == f"{reason} and could not reconnect within 0.6 seconds"
        await until(lambda: not server.sessions._sessions)

    run_cloud(check)
