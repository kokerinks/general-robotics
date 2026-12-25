"""Tracks the status of each robot, independent of how it connects."""

import time
from collections.abc import Callable
from dataclasses import dataclass

HEARTBEAT_TIMEOUT = 6.0  # seconds without a heartbeat before a robot is offline


@dataclass
class Robot:
    connection_id: str | None
    last_heartbeat: float | None  # None if never connected


class RobotRegistry:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._robots: dict[str, Robot] = {}

    def connect(self, robot_id: str, connection_id: str) -> str | None:
        """Record a connection and return the one it replaces, if any."""
        old = self._robots.get(robot_id)
        self._robots[robot_id] = Robot(connection_id, self._clock())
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

    def list(self, robot_ids: list[str]) -> list[dict]:
        now = self._clock()
        never_connected = Robot(None, None)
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
        recent = now - robot.last_heartbeat < HEARTBEAT_TIMEOUT
        return "online" if recent else "offline"
