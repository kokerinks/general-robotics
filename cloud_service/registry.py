"""Tracks the status of each robot, independent of how it connects."""

import time
from collections.abc import Callable
from dataclasses import dataclass

HEARTBEAT_TIMEOUT = 6.0  # seconds without a heartbeat before a robot is offline


@dataclass
class Robot:
    robot_id: str
    connection_id: str | None
    last_heartbeat: float


class RobotRegistry:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._robots: dict[str, Robot] = {}

    def connection_id(self, robot_id: str) -> str | None:
        robot = self._robots.get(robot_id)
        return robot.connection_id if robot else None

    def connect(self, robot_id: str, connection_id: str) -> bool:
        """Record a connection, or return False if the robot is already online."""
        now = self._clock()
        robot = self._robots.get(robot_id)
        if robot and self._status(robot, now) == "online":
            return False
        self._robots[robot_id] = Robot(robot_id, connection_id, now)
        return True

    def heartbeat(self, robot_id: str, connection_id: str) -> None:
        robot = self._robots.get(robot_id)
        if robot and robot.connection_id == connection_id:
            robot.last_heartbeat = self._clock()

    def disconnect(self, robot_id: str, connection_id: str) -> None:
        # A replaced connection can close late; it must not affect the new one.
        robot = self._robots.get(robot_id)
        if robot and robot.connection_id == connection_id:
            robot.connection_id = None

    def list(self) -> list[dict]:
        now = self._clock()
        return [
            {
                "robot_id": robot.robot_id,
                "status": self._status(robot, now),
                "seconds_since_heartbeat": round(now - robot.last_heartbeat, 1),
            }
            for robot in self._robots.values()
        ]

    def _status(self, robot: Robot, now: float) -> str:
        recent = now - robot.last_heartbeat < HEARTBEAT_TIMEOUT
        return "online" if robot.connection_id is not None and recent else "offline"
