import pytest

from cloud_service.robot_registry import ReplacedError, RobotRegistry

OFFLINE_TIMEOUT = 6.0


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
    return RobotRegistry(OFFLINE_TIMEOUT, clock)


def status(registry: RobotRegistry) -> str:
    [robot] = registry.list(["r1"])
    return robot["status"]


def test_connected_robot_is_online(registry):
    registry.connect("r1", "a", "first")
    assert registry.list(["r1"]) == [
        {"robot_id": "r1", "status": "online", "seconds_since_heartbeat": 0.0}
    ]


def test_disconnected_robot_stays_listed_as_offline(registry, clock):
    registry.connect("r1", "a", "first")
    registry.disconnect("r1", "a")
    clock.now += 42
    assert registry.list(["r1"]) == [
        {"robot_id": "r1", "status": "offline", "seconds_since_heartbeat": 42.0}
    ]


def test_robot_goes_offline_when_heartbeats_stop(registry, clock):
    registry.connect("r1", "a", "first")
    clock.now += OFFLINE_TIMEOUT - 0.1
    assert status(registry) == "online"
    clock.now += 0.1
    assert status(registry) == "offline"


def test_heartbeat_keeps_robot_online(registry, clock):
    registry.connect("r1", "a", "first")
    clock.now += OFFLINE_TIMEOUT - 1
    registry.heartbeat("r1", "a")
    clock.now += OFFLINE_TIMEOUT - 1
    assert status(registry) == "online"


def test_new_connection_replaces_the_old_one(registry):
    assert registry.connect("r1", "a", "first") is None
    assert registry.connect("r1", "b", "second") == "a"


def test_robot_can_reconnect_after_disconnecting(registry):
    registry.connect("r1", "a", "first")
    registry.disconnect("r1", "a")
    assert registry.connect("r1", "b", "second") is None
    assert status(registry) == "online"


def test_late_events_from_replaced_connection_are_ignored(registry, clock):
    registry.connect("r1", "a", "first")
    registry.connect("r1", "b", "second")

    registry.disconnect("r1", "a")
    assert status(registry) == "online"

    clock.now += OFFLINE_TIMEOUT
    registry.heartbeat("r1", "a")
    assert status(registry) == "offline"


def test_robot_that_never_connected_is_offline(registry):
    assert registry.list(["r1"]) == [
        {"robot_id": "r1", "status": "offline", "seconds_since_heartbeat": None}
    ]


def test_list_only_includes_requested_robots(registry):
    registry.connect("r1", "a", "first")
    registry.connect("r2", "b", "second")
    assert [robot["robot_id"] for robot in registry.list(["r2"])] == ["r2"]


def test_replaced_instance_cannot_take_over_again(registry):
    registry.connect("r1", "a", "first")
    registry.connect("r1", "b", "second")
    with pytest.raises(ReplacedError):
        registry.connect("r1", "c", "first")

    registry.disconnect("r1", "b")
    with pytest.raises(ReplacedError):
        registry.connect("r1", "c", "first")


def test_current_instance_can_reconnect(registry):
    registry.connect("r1", "a", "first")
    registry.connect("r1", "b", "second")
    assert registry.connect("r1", "c", "second") == "b"
    assert status(registry) == "online"
