import asyncio

import socketio
from aiohttp import web

import registry
import robot
import server


def test_refused_robot_gets_in_once_old_connection_is_stale(monkeypatch):
    monkeypatch.setattr(registry, "HEARTBEAT_TIMEOUT", 1.0)
    monkeypatch.setattr(robot, "REFUSED_RETRY_DELAY", 0.1)
    asyncio.run(asyncio.wait_for(check_refused_robot_gets_in(), timeout=15))


async def check_refused_robot_gets_in() -> None:
    runner = web.AppRunner(server.create_app(), shutdown_timeout=1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = f"http://127.0.0.1:{runner.addresses[0][1]}"

    # Stays connected but never sends a heartbeat, like a hung robot.
    hung = socketio.AsyncClient(reconnection=False)
    restarted = None
    try:
        await hung.connect(url, auth={"robot_id": "r1"}, transports=["websocket"])
        old_sid = server.registry.connection_id("r1")

        restarted = asyncio.create_task(robot.run("r1", url))
        await asyncio.sleep(0.5)
        assert server.registry.connection_id("r1") == old_sid

        while server.registry.connection_id("r1") == old_sid:
            await asyncio.sleep(0.05)
        await hung.wait()

        [listed] = server.registry.list()
        assert listed["status"] == "online"
    finally:
        if restarted:
            restarted.cancel()
            await asyncio.gather(restarted, return_exceptions=True)
        await hung.disconnect()
        await runner.cleanup()
