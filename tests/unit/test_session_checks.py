import pytest

from cloud_service.sessions.session_checks import SessionChecks
from common.expected_topics import find_peers_heard_from


class Setup:
    def __init__(self) -> None:
        self.now = 0.0
        self.checks = SessionChecks(
            {"robot": "r1", "user": "alice"},
            session_timeout=10,
            clock=lambda: self.now,
        )


@pytest.fixture
def setup():
    return Setup()


def test_passes_while_every_link_is_heard(setup):
    for _ in range(5):
        setup.now += 9
        setup.checks.record_heard_peers("robot", ["user"])
        setup.checks.record_heard_peers("user", ["robot", "player"])
        assert setup.checks.find_failure_reason(player_has_exited=False) is None


@pytest.mark.parametrize(
    "robot_hears, user_hears, reason",
    [
        ([], ["robot", "player"], "r1 lost the user"),
        (["user"], ["player"], "alice lost the robot"),
        (["user"], ["robot"], "alice lost the player"),
        (None, ["robot", "player"], "r1 lost the cloud"),
        (["user"], None, "alice lost the cloud"),
    ],
)
def test_fails_when_one_link_is_silent(setup, robot_hears, user_hears, reason):
    setup.now = 10
    if robot_hears is not None:
        setup.checks.record_heard_peers("robot", robot_hears)
    if user_hears is not None:
        setup.checks.record_heard_peers("user", user_hears)
    assert setup.checks.find_failure_reason(player_has_exited=False) == (
        f"{reason} and could not reconnect within 10 seconds"
    )


def test_fails_at_once_when_the_player_exits(setup):
    assert setup.checks.find_failure_reason(player_has_exited=True) == "the player stopped unexpectedly"


def test_ignores_peers_it_does_not_expect(setup):
    setup.checks.record_heard_peers("robot", ["player", "stranger", 5, None])
    setup.now = 10
    assert setup.checks.find_failure_reason(player_has_exited=False).startswith("r1 lost the")


def test_find_peers_heard_from():
    assert find_peers_heard_from("robot", {"command"}) == ["user"]
    assert find_peers_heard_from("user", {"sensor", "processed"}) == ["robot", "player"]
    assert find_peers_heard_from("user", {"status"}) == []
