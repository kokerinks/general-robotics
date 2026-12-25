import asyncio
import importlib

import socketio
from aiohttp import web

import robot


def test_robot_reconnects_when_heartbeats_get_no_reply(monkeypatch):
    importlib.reload(robot)  # a Socket.IO client cannot be reused after it stops
    monkeypatch.setattr(robot, "HEARTBEAT_INTERVAL", 0.1)
    monkeypatch.setattr(robot, "HEARTBEAT_REPLY_TIMEOUT", 0.2)
    asyncio.run(asyncio.wait_for(check_reconnect(), timeout=10))


async def check_reconnect() -> None:
    cloud = socketio.AsyncServer(async_mode="aiohttp")
    connections = []
    replied = asyncio.Event()

    @cloud.event
    async def connect(sid, environ, auth) -> None:
        connections.append(auth["instance_id"])

    @cloud.event
    async def heartbeat(sid) -> None:
        if len(connections) == 1:
            await asyncio.sleep(60)  # the first connection never replies
        replied.set()

    app = web.Application()
    cloud.attach(app)
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    url = f"http://127.0.0.1:{runner.addresses[0][1]}"

    running = asyncio.create_task(robot.run("r1", "token", url))
    try:
        await replied.wait()
        first, second = connections
        assert first == second  # a reconnect, not a restart
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
        await runner.cleanup()
