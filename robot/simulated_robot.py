"""A fake JetBot that drives and turns in front of a wall to its north."""

import math

START_DISTANCE = 25.5  # cm
LOCK_DISTANCE = 5.0  # cm; the robot stops here and locks until it is reset
FULL_SPEED = 2.0  # cm per second
TURN_SPEED = 90.0  # degrees per second


class Motor:
    def __init__(self) -> None:
        self.value = 0.0  # from -1 (full speed backward) to 1 (full speed forward)


class JetBot:
    """The same methods as the real JetBot, without the hardware.

    See https://github.com/NVIDIA-AI-IOT/jetbot/blob/master/jetbot/robot.py
    """

    def __init__(self) -> None:
        self.left_motor = Motor()
        self.right_motor = Motor()

    def set_motors(self, left_speed: float, right_speed: float) -> None:
        self.left_motor.value = left_speed
        self.right_motor.value = right_speed

    def forward(self, speed: float = 1.0) -> None:
        self.set_motors(speed, speed)

    def backward(self, speed: float = 1.0) -> None:
        self.set_motors(-speed, -speed)

    def left(self, speed: float = 1.0) -> None:
        self.set_motors(-speed, speed)

    def right(self, speed: float = 1.0) -> None:
        self.set_motors(speed, -speed)

    def stop(self) -> None:
        self.set_motors(0, 0)


class SimulatedRobot(JetBot):
    """Adds a distance sensor, and a lock that stops the robot before it crashes.

    The sensor always measures the distance to the wall, whichever way the robot faces.
    """

    def __init__(self) -> None:
        super().__init__()
        self.distance = START_DISTANCE
        self.heading = 0.0  # degrees clockwise from north, where the wall is

    @property
    def moving(self) -> bool:
        return self.left_motor.value != 0 or self.right_motor.value != 0

    @property
    def locked(self) -> bool:
        return self.distance <= LOCK_DISTANCE

    def reset(self) -> None:
        """Go back to the start, which also unlocks the robot."""
        self.stop()
        self.distance = START_DISTANCE
        self.heading = 0.0

    def advance(self, seconds: float) -> None:
        """Move for this long, but never closer than the lock distance."""
        speed = (self.left_motor.value + self.right_motor.value) / 2 * FULL_SPEED
        turn_speed = (self.left_motor.value - self.right_motor.value) / 2 * TURN_SPEED
        self.heading = (self.heading + turn_speed * seconds) % 360
        speed_north = speed * math.cos(math.radians(self.heading))
        distance = round(self.distance - speed_north * seconds, 1)
        self.distance = max(LOCK_DISTANCE, distance)
        if self.locked:
            self.stop()
