import pytest

from cloud_service.sessions.player import process


@pytest.mark.parametrize(
    "distance, status", [(25.5, "normal"), (10, "normal"), (9.9, "too close")]
)
def test_player_warns_when_the_robot_is_too_close(distance, status):
    processed = process({"state": distance}, safe_distance=10)
    assert processed == {"state": distance, "status": status}
