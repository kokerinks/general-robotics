import asyncio

import aiohttp
import pytest
from helpers import Cloud

from cloud_service import server


@pytest.mark.parametrize(
    "message", [None, '40{"token":"wrong"}', '40/user,{"token":"wrong"}']
)
def test_connection_that_does_not_log_in_is_closed(run_cloud, monkeypatch, message):
    monkeypatch.setattr(server, "LOGIN_TIMEOUT", 0.3)

    async def check(cloud: Cloud) -> None:
        url = f"{cloud.url}/socket.io/?EIO=4&transport=websocket"
        async with (
            aiohttp.ClientSession() as http,
            http.ws_connect(url) as connection,
            asyncio.timeout(1),  # less than the ping timeout
        ):
            if message:
                await connection.send_str(message)
            while not connection.closed:
                await connection.receive()

    run_cloud(check)


def test_robot_and_user_stay_connected_after_logging_in(run_cloud, monkeypatch):
    monkeypatch.setattr(server, "LOGIN_TIMEOUT", 0.3)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        connections = list(cloud.server.robot_ids), list(cloud.server.user_ids)
        await asyncio.sleep(0.6)
        assert not user.done()
        assert connections == (list(cloud.server.robot_ids), list(cloud.server.user_ids))

    run_cloud(check)
