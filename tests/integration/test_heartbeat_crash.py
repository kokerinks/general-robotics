import asyncio

import pytest
from helpers import Cloud, until

from cloud_service import server
from common import cloud_connection


class HeartbeatError(Exception):
    pass


def crash() -> None:
    raise HeartbeatError


@pytest.fixture(autouse=True)
def fast_heartbeats(monkeypatch):
    monkeypatch.setattr(cloud_connection, "HEARTBEAT_INTERVAL", 0.05)


def test_robot_stops_when_its_heartbeats_crash(run_cloud, caplog):
    async def check(cloud: Cloud) -> None:
        robot = await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        cloud.connections["/"].heartbeat_data = crash
        with pytest.raises(HeartbeatError):
            await robot
        assert await user == "r1 disconnected"
        await until(lambda: not server.registry.online_connection("r1"))
        assert "sending heartbeats failed" in caplog.text

    run_cloud(check)


def test_user_stops_when_their_heartbeats_crash(run_cloud):
    async def check(cloud: Cloud) -> None:
        robot = await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        cloud.connections["/user"].heartbeat_data = crash
        with pytest.raises(HeartbeatError):
            await user
        assert not robot.done()
        await until(lambda: not server.sessions._sessions)

    run_cloud(check)


def test_heartbeats_survive_losing_the_connection_while_sending(run_cloud):
    async def check(cloud: Cloud) -> None:
        robot = await cloud.start_robot("r1")
        connection = cloud.connections["/"]
        namespaces = connection._sio.namespaces
        connection._sio.namespaces = {}
        await asyncio.sleep(0.2)
        assert not robot.done()
        connection._sio.namespaces = namespaces
        recovered = asyncio.Event()
        connection.on_heartbeat_reply = lambda *_: asyncio.sleep(0, recovered.set())
        await asyncio.wait_for(recovered.wait(), 2)

    run_cloud(check)
