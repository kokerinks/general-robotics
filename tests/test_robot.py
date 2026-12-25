import asyncio

import pytest
from socketio.exceptions import ConnectionError

import robot


@pytest.mark.parametrize("refusals, gives_up", [(2, False), (3, True)])
def test_robot_gives_up_after_three_refusals(monkeypatch, refusals, gives_up):
    calls = 0

    async def fake_connect(*args, **kwargs) -> None:
        nonlocal calls
        calls += 1
        if calls <= refusals:
            raise ConnectionError("refused")

    monkeypatch.setattr(robot.sio, "connect", fake_connect)
    monkeypatch.setattr(robot, "REFUSED_RETRY_DELAY", 0)
    connecting = robot.connect_to_cloud("r1", "token", "http://cloud")
    if gives_up:
        with pytest.raises(ConnectionError):
            asyncio.run(connecting)
    else:
        asyncio.run(connecting)
    assert calls == 3
