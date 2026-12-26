"""A pretend robot that drives towards or away from a wall."""

START_DISTANCE = 25.5  # cm
LOCK_DISTANCE = 5.0  # cm; the robot stops here and locks until it is reset
SPEED = 2.0  # cm per second


class SimulatedRobot:
    def __init__(self) -> None:
        self.distance = START_DISTANCE
        self.movement = "stopped"
        self._speed = 0.0

    @property
    def locked(self) -> bool:
        return self.distance <= LOCK_DISTANCE

    def forward(self) -> None:
        self._speed = -SPEED
        self.movement = "moving forward"

    def backward(self) -> None:
        self._speed = SPEED
        self.movement = "moving backward"

    def stop(self) -> None:
        self._speed = 0.0
        self.movement = "stopped"

    def reset(self) -> None:
        """Go back to the start, which also unlocks the robot."""
        self.stop()
        self.distance = START_DISTANCE

    def advance(self, seconds: float) -> None:
        """Move for this long, but never closer than the lock distance."""
        distance = round(self.distance + self._speed * seconds, 1)
        self.distance = max(LOCK_DISTANCE, distance)
        if self.locked:
            self.stop()
