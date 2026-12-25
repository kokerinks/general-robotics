import asyncio

import socketio
from aiohttp import web

import robot
import server


def test_restarted_robot_replaces_its_old_connection(tmp_path):
    app = server.create_app(tmp_path / "cloud.db")
    server.credentials.add_user("alice")
    token = server.credentials.add_robot("r1", owner="alice")
    asyncio.run(asyncio.wait_for(check_replacement(app, token), timeout=10))


async def check_replacement(app: web.Application, token: str) -> None:
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    url = f"http://127.0.0.1:{runner.addresses[0][1]}"

    old = asyncio.create_task(robot.run("r1", token, url))
    new = socketio.AsyncClient()
    try:
        while not server.robot_ids:
            await asyncio.sleep(0.01)
        await new.connect(
            url, auth={"robot_id": "r1", "token": token}, transports=["websocket"]
        )
        # The replaced robot stops by itself instead of fighting to reconnect.
        await old
        assert list(server.robot_ids.values()) == ["r1"]
        [listed] = server.registry.list(["r1"])
        assert listed["status"] == "online"
        assert new.connected
    finally:
        old.cancel()
        await new.disconnect()
        await runner.cleanup()
