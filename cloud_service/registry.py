"""Tracks the status of each robot, independent of how it connects."""

import time
from collections.abc import Callable
from dataclasses import dataclass

HEARTBEAT_TIMEOUT = 6.0  # seconds without a heartbeat before a robot is offline


@dataclass
class Robot:
    robot_id: str
    connection_id: str | None
    last_heartbeat: float | None  # None if never connected


class RobotRegistry:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._robots: dict[str, Robot] = {}

    def add(self, robot_id: str) -> None:
        """List a robot as offline until it first connects."""
        self._robots.setdefault(robot_id, Robot(robot_id, None, None))

    def connect(self, robot_id: str, connection_id: str) -> str | None:
        """Record a connection and return the one it replaces, if any."""
        old = self._robots.get(robot_id)
        self._robots[robot_id] = Robot(robot_id, connection_id, self._clock())
        return old.connection_id if old else None

    def heartbeat(self, robot_id: str, connection_id: str) -> None:
        robot = self._robots.get(robot_id)
        if robot and robot.connection_id == connection_id:
            robot.last_heartbeat = self._clock()

    def disconnect(self, robot_id: str, connection_id: str) -> None:
        # A replaced connection can close late; it must not affect the new one.
        robot = self._robots.get(robot_id)
        if robot and robot.connection_id == connection_id:
            robot.connection_id = None

    def list(self, robot_ids: set[str]) -> list[dict]:
        now = self._clock()
        return [
            {
                "robot_id": robot.robot_id,
                "status": self._status(robot, now),
                "seconds_since_heartbeat": (
                    None
                    if robot.last_heartbeat is None
                    else round(now - robot.last_heartbeat, 1)
                ),
            }
            for robot in self._robots.values()
            if robot.robot_id in robot_ids
        ]

    def _status(self, robot: Robot, now: float) -> str:
        if robot.connection_id is None or robot.last_heartbeat is None:
            return "offline"
        recent = now - robot.last_heartbeat < HEARTBEAT_TIMEOUT
        return "online" if recent else "offline"
