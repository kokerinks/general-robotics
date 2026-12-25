import pytest

from registry import HEARTBEAT_TIMEOUT, RobotRegistry


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def registry(clock: FakeClock) -> RobotRegistry:
    return RobotRegistry(clock)


def status(registry: RobotRegistry) -> str:
    [robot] = registry.list({"r1"})
    return robot["status"]


def test_connected_robot_is_online(registry):
    assert registry.connect("r1", "a")
    assert registry.list({"r1"}) == [
        {"robot_id": "r1", "status": "online", "seconds_since_heartbeat": 0.0}
    ]


def test_disconnected_robot_stays_listed_as_offline(registry, clock):
    registry.connect("r1", "a")
    registry.disconnect("r1", "a")
    clock.now += 42
    assert registry.list({"r1"}) == [
        {"robot_id": "r1", "status": "offline", "seconds_since_heartbeat": 42.0}
    ]


def test_robot_goes_offline_when_heartbeats_stop(registry, clock):
    registry.connect("r1", "a")
    clock.now += HEARTBEAT_TIMEOUT - 0.1
    assert status(registry) == "online"
    clock.now += 0.1
    assert status(registry) == "offline"


def test_heartbeat_keeps_robot_online(registry, clock):
    registry.connect("r1", "a")
    clock.now += HEARTBEAT_TIMEOUT - 1
    registry.heartbeat("r1", "a")
    clock.now += HEARTBEAT_TIMEOUT - 1
    assert status(registry) == "online"


def test_online_robot_cannot_be_displaced(registry):
    registry.connect("r1", "a")
    assert not registry.connect("r1", "b")
    assert registry.connection_id("r1") == "a"


def test_robot_can_reconnect_after_disconnecting(registry):
    registry.connect("r1", "a")
    registry.disconnect("r1", "a")
    assert registry.connect("r1", "b")
    assert status(registry) == "online"


def test_late_events_from_replaced_connection_are_ignored(registry, clock):
    registry.connect("r1", "a")
    clock.now += HEARTBEAT_TIMEOUT
    assert registry.connect("r1", "b")

    registry.disconnect("r1", "a")
    assert status(registry) == "online"

    clock.now += HEARTBEAT_TIMEOUT
    registry.heartbeat("r1", "a")
    assert status(registry) == "offline"


def test_robot_that_never_connected_is_offline(registry):
    registry.add("r1")
    assert registry.list({"r1"}) == [
        {"robot_id": "r1", "status": "offline", "seconds_since_heartbeat": None}
    ]


def test_list_only_includes_requested_robots(registry):
    registry.add("r1")
    registry.add("r2")
    assert [robot["robot_id"] for robot in registry.list({"r2"})] == ["r2"]
