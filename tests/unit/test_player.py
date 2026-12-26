import pytest

from cloud_service.player import process


@pytest.mark.parametrize(
    "distance, status", [(25.5, "normal"), (10, "normal"), (9.9, "too close")]
)
def test_player_warns_when_the_robot_is_too_close(distance, status):
    assert process({"state": distance}) == {"state": distance, "status": status}
