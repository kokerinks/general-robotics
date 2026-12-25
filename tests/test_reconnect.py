import asyncio
import importlib

import pytest
import socketio
from aiohttp import web

import robot
import server
from credentials import Credentials
from registry import RobotRegistry


@pytest.mark.parametrize("old_loses_network", [False, True])
def test_replaced_robot_stops_and_stays_out(monkeypatch, tmp_path, old_loses_network):
    importlib.reload(robot)  # a Socket.IO client cannot be reused after it stops
    monkeypatch.setattr(server, "registry", RobotRegistry())
    monkeypatch.setattr(server, "robot_ids", {})
    credentials = Credentials()
    credentials.add_user("alice")
    token = credentials.add_robot("r1", owner="alice")
    credentials.save(tmp_path / "credentials.json")
    app = server.create_app(tmp_path / "credentials.json")
    asyncio.run(asyncio.wait_for(check_replacement(app, token, old_loses_network), timeout=10))


async def check_replacement(
    app: web.Application, token: str, old_loses_network: bool
) -> None:
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    url = f"http://127.0.0.1:{runner.addresses[0][1]}"

    old = asyncio.create_task(robot.run("r1", token, url))
    new = socketio.AsyncClient()
    try:
        while not robot.sio.connected:
            await asyncio.sleep(0.01)
        if old_loses_network:
            await robot.sio.eio.ws.close()
        await new.connect(
            url,
            auth={"robot_id": "r1", "token": token, "instance_id": "new"},
            transports=["websocket"],
        )
        # The replaced robot stops by itself instead of taking over again.
        await old
        assert list(server.robot_ids.values()) == ["r1"]
        [listed] = server.registry.list({"r1"})
        assert listed["status"] == "online"
        assert new.connected
    finally:
        old.cancel()
        await new.disconnect()
        await runner.cleanup()
