import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from aiohttp import web
from helpers import Cloud, stop, until

from cloud_service import server
from cloud_service.settings import DEFAULT_TIMINGS
from common.cloud_connection import CloudConnection
from robot import client as robot_client
from user import client as user_client


@pytest.fixture
def timings() -> dict[str, float]:
    """Timings for the cloud to use instead of its defaults."""
    return {}


@pytest.fixture
def run_cloud(monkeypatch, tmp_path, timings):
    monkeypatch.setattr(server, "robot_ids", {})
    monkeypatch.setattr(server, "user_ids", {})

    @asynccontextmanager
    async def cloud():
        app = server.create_app(tmp_path / "cloud.db", replace(DEFAULT_TIMINGS, **timings))
        runner = web.AppRunner(app, shutdown_timeout=1)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        running = Cloud(f"http://127.0.0.1:{runner.addresses[0][1]}")
        prompt = SimpleNamespace(prompt_async=lambda **_: running.typed.get())
        monkeypatch.setattr(user_client, "PromptSession", lambda text: prompt)

        def create_connection(*args, namespace: str = "/") -> CloudConnection:
            connection = CloudConnection(*args, namespace=namespace)
            call = connection.call

            async def recorded_call(event: str, *args, **kwargs) -> object:
                reply = await call(event, *args, **kwargs)
                running.replies.append(event)
                return reply

            connection.call = recorded_call
            running.connections[namespace] = connection
            return connection

        for client in (robot_client, user_client):
            monkeypatch.setattr(client, "CloudConnection", create_connection)
        try:
            yield running
        finally:
            for task in running.tasks:
                await stop(task)
            await until(lambda: not server.sessions._sessions)
            await runner.cleanup()

    def run(check) -> None:
        async def main() -> None:
            async with asyncio.timeout(30), cloud() as running:
                await check(running)

        asyncio.run(main())

    return run
