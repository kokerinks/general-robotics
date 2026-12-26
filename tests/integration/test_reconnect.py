import asyncio

import pytest
import socketio
from aiohttp import web

from cloud_service import server
from cloud_service.robot_registry import RobotRegistry
from common.cloud_connection import CloudConnection
from robot import client


@pytest.mark.parametrize("old_loses_network", [False, True])
def test_replaced_robot_stops_and_stays_out(monkeypatch, tmp_path, old_loses_network):
    connections = []

    def create_connection(*args) -> CloudConnection:
        connections.append(CloudConnection(*args))
        return connections[-1]

    monkeypatch.setattr(client, "CloudConnection", create_connection)
    monkeypatch.setattr(server, "registry", RobotRegistry())
    monkeypatch.setattr(server, "robot_ids", {})
    app = server.create_app(tmp_path / "cloud.db")
    server.credentials.add_user("alice")
    token = server.credentials.add_robot("r1", owner="alice")
    asyncio.run(asyncio.wait_for(check_replacement(app, token, connections, old_loses_network), 10))


async def check_replacement(
    app: web.Application, token: str, connections: list, old_loses_network: bool
) -> None:
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    url = f"http://127.0.0.1:{runner.addresses[0][1]}"

    old = asyncio.create_task(client.run("r1", token, url))
    new = socketio.AsyncClient()
    try:
        while not (connections and connections[0]._sio.connected):
            await asyncio.sleep(0.01)
        if old_loses_network:
            await connections[0]._sio.eio.ws.close()
        await new.connect(
            url,
            auth={"robot_id": "r1", "token": token, "instance_id": "new"},
            transports=["websocket"],
        )
        # The replaced robot stops by itself instead of taking over again.
        await old
        assert list(server.robot_ids.values()) == ["r1"]
        [listed] = server.registry.list(["r1"])
        assert listed["status"] == "online"
        assert new.connected
    finally:
        old.cancel()
        await new.disconnect()
        await runner.cleanup()
