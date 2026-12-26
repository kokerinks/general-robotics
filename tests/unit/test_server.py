import asyncio
from unittest.mock import MagicMock

import pytest
from aiohttp.test_utils import TestClient, TestServer
from socketio.exceptions import ConnectionRefusedError

from cloud_service.server import CloudServer
from cloud_service.settings import DEFAULT_TIMINGS


@pytest.fixture
def server(tmp_path) -> CloudServer:
    return CloudServer(tmp_path / "cloud.db", DEFAULT_TIMINGS)


@pytest.fixture
def tokens(server) -> dict[str, str]:
    credentials = server.credentials
    return {
        "alice": credentials.add_user("alice"),
        "bob": credentials.add_user("bob"),
        "r1": credentials.add_robot("r1", owner="alice"),
        "r2": credentials.add_robot("r2", owner="bob"),
    }


def get_robots(server: CloudServer, headers: dict) -> tuple[int, list | None]:
    async def request():
        async with TestClient(TestServer(server.app)) as client:
            response = await client.get("/robots", headers=headers)
            body = await response.json() if response.status == 200 else None
            return response.status, body

    return asyncio.run(request())


def test_robot_with_valid_token_is_accepted(server, tokens):
    auth = {"robot_id": "r1", "token": tokens["r1"], "instance_id": "first"}
    environ = {"aiohttp.request": MagicMock()}
    asyncio.run(server.connect_robot("sid", environ, auth))
    assert server.robot_ids == {"sid": "r1"}


@pytest.mark.parametrize(
    "auth",
    [
        None,
        "r1",
        {},
        {"robot_id": "r1"},
        {"robot_id": "r1", "token": None},
        {"robot_id": "r1", "token": "wrong"},
        {"robot_id": 1, "token": "wrong"},
        {"robot_id": "unknown", "token": "wrong"},
        {"robot_id": "r1", "token": "\ud800"},
        {"robot_id": "\ud800", "token": "wrong"},
    ],
)
def test_robot_without_valid_token_is_refused(server, tokens, auth):
    with pytest.raises(ConnectionRefusedError, match="invalid robot ID or token"):
        asyncio.run(server.connect_robot("sid", {}, auth))
    assert server.robot_ids == {}


def test_robot_cannot_use_another_robots_token(server, tokens):
    with pytest.raises(ConnectionRefusedError):
        asyncio.run(
            server.connect_robot("sid", {}, {"robot_id": "r1", "token": tokens["r2"]})
        )


@pytest.mark.parametrize(
    "robot_id, reason", [("r1", "wrong token"), ("unknown", "unknown ID")]
)
def test_refusal_reason_is_logged_but_not_sent(server, tokens, caplog, robot_id, reason):
    with pytest.raises(ConnectionRefusedError) as refusal:
        asyncio.run(server.connect_robot("sid", {}, {"robot_id": robot_id, "token": "bad!"}))
    assert f"refused robot '{robot_id}': {reason}" in caplog.text
    assert "bad!" not in caplog.text
    assert refusal.value.error_args == {
        "message": "invalid robot ID or token",
        "data": "unauthorized",
    }


@pytest.mark.parametrize("user, robot_id", [("alice", "r1"), ("bob", "r2")])
def test_users_only_see_their_own_robots(server, tokens, user, robot_id):
    status, robots = get_robots(server, {"Authorization": f"Bearer {tokens[user]}"})
    assert status == 200
    assert [robot["robot_id"] for robot in robots] == [robot_id]


@pytest.mark.parametrize("header", [None, "Bearer wrong", "Bearer ", "Basic abc", "Bearer \udcff"])
def test_list_without_valid_token_is_unauthorized(server, tokens, header):
    headers = {"Authorization": header} if header else {}
    assert get_robots(server, headers)[0] == 401


def test_robot_token_cannot_list_robots(server, tokens):
    assert get_robots(server, {"Authorization": f"Bearer {tokens['r1']}"})[0] == 401
