import asyncio
from dataclasses import asdict, replace

import socketio
from aiohttp import web

from cloud_service.settings import DEFAULT_TIMINGS
from robot import client


def test_robot_reconnects_when_heartbeats_get_no_reply():
    asyncio.run(asyncio.wait_for(check_reconnect(), timeout=10))


async def check_reconnect() -> None:
    cloud = socketio.AsyncServer(async_mode="aiohttp")
    connections = []
    replied = asyncio.Event()
    timings = replace(DEFAULT_TIMINGS, heartbeat_interval=0.1, heartbeat_reply_timeout=0.2)
    timings_sent = 0

    @cloud.event
    async def connect(sid, environ, auth) -> None:
        connections.append(auth["instance_id"])

    @cloud.event
    async def get_timings(sid) -> dict:
        nonlocal timings_sent
        timings_sent += 1
        return asdict(timings)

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

    running = asyncio.create_task(client.run("r1", "token", url))
    try:
        await replied.wait()
        first, second = connections
        assert first == second  # a reconnect, not a restart
        assert timings_sent == 2  # in case they changed in between
    finally:
        running.cancel()
        await asyncio.gather(running, return_exceptions=True)
        await runner.cleanup()
