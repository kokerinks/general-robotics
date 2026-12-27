import asyncio
import logging
import shutil
import signal
from dataclasses import replace

import pytest
from helpers import Cloud, stop, until

from cloud_service.sessions import session_registry, user_session
from robot import client as robot_client
from user.client import StartError

ROBOTS = session_registry.ROBOTS
USERS = session_registry.USERS
TRUE = shutil.which("true")


@pytest.fixture(autouse=True)
def short_timeouts(monkeypatch, caplog, timings):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(user_session, "CHECK_INTERVAL", 0.1)
    timings.update(
        session_timeout=3, heartbeat_interval=0.1, heartbeat_reply_timeout=0.5
    )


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
        session = cloud.server.sessions._sessions[0]
        await until(lambda: caplog.text.count("session ready: ") == 2)
        await drop(cloud, namespace)
        await until(lambda: "is back in its session" in caplog.text)

        await asyncio.sleep(3.2)  # longer than the time allowed to reconnect
        assert cloud.server.sessions._sessions == [session]
        cloud.typed.put_nowait("forward")
        await until(lambda: '"status": "moving forward, ' in caplog.text)
        assert not user.done()

    run_cloud(check)


@pytest.mark.parametrize("namespace", [ROBOTS, USERS])
def test_session_starts_despite_a_drop_as_it_becomes_ready(
    run_cloud, monkeypatch, caplog, namespace
):
    async def check(cloud: Cloud) -> None:
        emit = cloud.server.sio.emit
        drops = []

        async def drop_once_set_up() -> None:
            await until(lambda: cloud.server.sessions._sessions[0].is_set_up)
            await drop(cloud, namespace)

        async def lose_first_ready(event: str, *args, **kwargs) -> None:
            if event == "session_ready" and kwargs["namespace"] == namespace:
                if not drops:
                    drops.append(asyncio.create_task(drop_once_set_up()))
                    return
            await emit(event, *args, **kwargs)

        monkeypatch.setattr(cloud.server.sio, "emit", lose_first_ready)
        await cloud.start_robot("r1")
        user = cloud.connect(cloud.alice, "r1")
        await until(lambda: caplog.text.count("session ready: ") == 2)
        cloud.typed.put_nowait("forward")
        await until(lambda: '"status": "moving forward, ' in caplog.text)
        assert drops and not user.done()
        await asyncio.sleep(0.3)  # several heartbeats
        assert caplog.text.count("session ready: ") == 2  # nobody starts twice

    run_cloud(check)


def test_user_that_drops_during_setup_is_told(run_cloud, monkeypatch):
    async def never_start(robot_id: str) -> None:
        await asyncio.sleep(60)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        with monkeypatch.context() as patch:
            patch.setattr(user_session.PlayerLauncher, "start", never_start)
            user = cloud.connect(cloud.alice, "r1")
            await until(lambda: cloud.user_member and cloud.user_member._session_id)
            await drop(cloud, USERS)
            with pytest.raises(StartError, match="ended while we were disconnected"):
                await user
        await cloud.start_session("r1")

    run_cloud(check)


@pytest.mark.parametrize(
    "namespace, reason",
    [
        (ROBOTS, "r1 lost the cloud and could not reconnect within 0.3 seconds"),
        (USERS, "lost the cloud and could not reconnect within 0.3 seconds"),
    ],
)
def test_session_ends_after_a_long_drop(run_cloud, timings, namespace, reason):
    timings.update(session_timeout=0.3, status_interval=0.05, sensor_interval=0.05)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        await drop(cloud, namespace, reconnect=False)
        assert await user == reason
        await until(lambda: not cloud.server.sessions._sessions)

    run_cloud(check)


def test_returning_after_the_session_ended_closes_it(run_cloud):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        session = cloud.server.sessions._sessions[0]
        await drop(cloud, USERS)
        await until(lambda: session.user.connection_id is None)
        session.checks._session_timeout = 0
        assert await user == "the session ended while we were disconnected"

    run_cloud(check)


def test_crashed_user_can_connect_again_straight_away(run_cloud):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        await cloud.start_session("r1")
        old = cloud.server.sessions._sessions[0]
        await drop(cloud, USERS, reconnect=False)
        await until(lambda: old.user.connection_id is None)

        with pytest.raises(StartError, match="robot not found"):
            await cloud.connect(cloud.bob, "r1")
        cloud.connect(cloud.alice, "r1")
        await until(lambda: old not in cloud.server.sessions._sessions)
        assert old.end_reason == "alice started a new session"
        await until(lambda: cloud.server.sessions._sessions)
        await until(lambda: cloud.server.sessions._sessions[0].is_set_up)

    run_cloud(check)


def test_restarted_robot_ends_its_old_session(run_cloud):
    async def check(cloud: Cloud) -> None:
        token = cloud.server.credentials.add_robot("r1", "alice")
        cloud._start(robot_client.run("r1", token, cloud.url))
        await until(lambda: cloud.server.registry.online_connection("r1"))
        user = await cloud.start_session("r1")
        await drop(cloud, ROBOTS, reconnect=False)
        cloud._start(robot_client.run("r1", token, cloud.url))
        assert await user == "r1 restarted"
        await until(lambda: not cloud.server.sessions._sessions)
        await cloud.start_session("r1")

    run_cloud(check)


def test_session_ends_when_the_player_crashes(run_cloud):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        cloud.server.sessions._sessions[0].player._process.kill()
        assert await user == "the player stopped unexpectedly"
        await until(lambda: not cloud.server.sessions._sessions)
        await cloud.start_session("r1")

    run_cloud(check)


def test_player_that_does_not_stop_is_killed(run_cloud, monkeypatch):
    monkeypatch.setattr("cloud_service.sessions.player_launcher.STOP_TIMEOUT", 0.3)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        process = cloud.server.sessions._sessions[0].player._process
        process.send_signal(signal.SIGSTOP)
        await stop(user)
        await until(lambda: not cloud.server.sessions._sessions)
        assert process.returncode == -signal.SIGKILL

    run_cloud(check)


def test_player_that_dies_at_startup_is_reported(run_cloud, monkeypatch):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        with monkeypatch.context() as patch:
            # "true" ignores its arguments and exits without printing an address.
            patch.setattr("cloud_service.sessions.player_launcher.sys.executable", TRUE)
            with pytest.raises(StartError, match="the session could not be set up"):
                await cloud.connect(cloud.alice, "r1")
        await until(lambda: not cloud.server.sessions._sessions)

    run_cloud(check)


def test_slow_setup_is_given_up(run_cloud, monkeypatch):
    async def never_connect(self, addresses: list[str]) -> None:
        await asyncio.sleep(60)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        with monkeypatch.context() as patch:
            shorter = replace(cloud.server.timings, setup_timeout=1)
            patch.setattr(cloud.server.sessions, "_timings", shorter)
            patch.setattr(user_session.PlayerLauncher, "connect", never_connect)
            with pytest.raises(StartError, match="took too long"):
                await cloud.connect(cloud.alice, "r1")
        await until(lambda: not cloud.server.sessions._sessions)
        await cloud.start_session("r1")

    run_cloud(check)


@pytest.fixture
def short_silence(monkeypatch, timings):
    timings.update(session_timeout=0.6, status_interval=0.05, sensor_interval=0.05)
    monkeypatch.setattr("cloud_service.sessions.player_launcher.STOP_TIMEOUT", 0.3)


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
    publish = robot_client.PubSub.publish

    async def publish_no_readings(self, topic: str, *args, **kwargs) -> None:
        if topic != "sensor":
            await publish(self, topic, *args, **kwargs)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        await asyncio.sleep(1.5)
        assert not user.done()  # nobody is silent yet

        if silent == "user":
            cloud.typed.put_nowait("starve")
        elif silent == "robot":
            monkeypatch.setattr(robot_client.PubSub, "publish", publish_no_readings)
        else:
            process = cloud.server.sessions._sessions[0].player._process
            process.send_signal(signal.SIGSTOP)
        assert await user == f"{reason} and could not reconnect within 0.6 seconds"
        await until(lambda: not cloud.server.sessions._sessions)

    run_cloud(check)
