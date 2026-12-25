import asyncio

import pytest
from socketio.exceptions import ConnectionRefusedError

import server


@pytest.mark.parametrize(
    "auth", [None, "r1", [], {}, {"robot_id": None}, {"robot_id": 1}, {"robot_id": ""}]
)
def test_connection_without_valid_robot_id_is_refused(auth):
    with pytest.raises(ConnectionRefusedError, match="robot_id is required"):
        asyncio.run(server.connect("sid", {}, auth))
    assert "sid" not in server.robot_ids
