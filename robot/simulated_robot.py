"""A pretend robot that drives towards or away from a wall."""

START_DISTANCE = 25.5  # cm
SPEED = 2.0  # cm per second


class SimulatedRobot:
    def __init__(self) -> None:
        self.distance = START_DISTANCE
        self.movement = "stopped"
        self._speed = 0.0

    def forward(self) -> None:
        self._speed = -SPEED
        self.movement = "moving forward"

    def backward(self) -> None:
        self._speed = SPEED
        self.movement = "moving backward"

    def stop(self) -> None:
        self._speed = 0.0
        self.movement = "stopped"

    def advance(self, seconds: float) -> None:
        """Move for this long. The wall is at 0."""
        self.distance = max(0.0, round(self.distance + self._speed * seconds, 1))
