"""Tracks the status of each robot, independent of how it connects."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field


class ReplacedError(Exception):
    """This robot program was replaced by a newer one and may not return."""


@dataclass
class Robot:
    connection_id: str | None = None
    last_heartbeat: float | None = None  # None if never connected
    instance_id: str | None = None  # changes each time the robot program starts
    replaced_instances: set[str] = field(default_factory=set)


class RobotRegistry:
    def __init__(
        self, offline_timeout: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._offline_timeout = offline_timeout
        self._clock = clock
        self._robots: dict[str, Robot] = {}

    def connect(
        self, robot_id: str, connection_id: str, instance_id: str
    ) -> str | None:
        """Record a connection and return the one it replaces, if any."""
        robot = self._robots.setdefault(robot_id, Robot())
        if instance_id in robot.replaced_instances:
            raise ReplacedError
        if robot.instance_id is not None and robot.instance_id != instance_id:
            robot.replaced_instances.add(robot.instance_id)
        old_connection_id = robot.connection_id
        robot.connection_id = connection_id
        robot.instance_id = instance_id
        robot.last_heartbeat = self._clock()
        return old_connection_id

    def online_connection(self, robot_id: str) -> str | None:
        """Return the robot's connection, or None if it is offline."""
        robot = self._robots.get(robot_id, Robot())
        online = self._status(robot, self._clock()) == "online"
        return robot.connection_id if online else None

    def heartbeat(self, robot_id: str, connection_id: str) -> None:
        robot = self._robots.get(robot_id)
        if robot and robot.connection_id == connection_id:
            robot.last_heartbeat = self._clock()

    def disconnect(self, robot_id: str, connection_id: str) -> None:
        # A replaced connection can close late; it must not affect the new one.
        robot = self._robots.get(robot_id)
        if robot and robot.connection_id == connection_id:
            robot.connection_id = None

    def list(self, robot_ids: list[str]) -> list[dict]:
        now = self._clock()
        never_connected = Robot()
        robots = {
            robot_id: self._robots.get(robot_id, never_connected)
            for robot_id in robot_ids
        }
        return [
            {
                "robot_id": robot_id,
                "status": self._status(robot, now),
                "seconds_since_heartbeat": (
                    None
                    if robot.last_heartbeat is None
                    else round(now - robot.last_heartbeat, 1)
                ),
            }
            for robot_id, robot in robots.items()
        ]

    def _status(self, robot: Robot, now: float) -> str:
        if robot.connection_id is None or robot.last_heartbeat is None:
            return "offline"
        recent = now - robot.last_heartbeat < self._offline_timeout
        return "online" if recent else "offline"
