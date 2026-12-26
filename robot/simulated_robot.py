"""Drives a fake JetBot towards or away from a wall, and stops it before it crashes."""

from robot.fake_jetbot import Robot

START_DISTANCE = 25.5  # cm
LOCK_DISTANCE = 5.0  # cm; the robot stops here and locks until it is reset
FULL_SPEED = 2.0  # cm per second
MOVEMENTS = {
    "forward": "moving forward",
    "backward": "moving backward",
    "left": "turning left",
    "right": "turning right",
    "stop": "stopped",
}


class SimulatedRobot:
    def __init__(self) -> None:
        self.distance = START_DISTANCE
        self.movement = "stopped"
        self._jetbot = Robot()

    @property
    def locked(self) -> bool:
        return self.distance <= LOCK_DISTANCE

    def move(self, command: str) -> None:
        """Call the JetBot method with this name. It must be one of MOVEMENTS."""
        getattr(self._jetbot, command)()
        self.movement = MOVEMENTS[command]

    def stop(self) -> None:
        self.move("stop")

    def reset(self) -> None:
        """Go back to the start, which also unlocks the robot."""
        self.stop()
        self.distance = START_DISTANCE

    def advance(self, seconds: float) -> None:
        """Move for this long, but never closer than the lock distance."""
        # When turning on the spot, the motors cancel out and the distance is unchanged.
        motors = self._jetbot.left_motor.value + self._jetbot.right_motor.value
        speed = motors / 2 * FULL_SPEED
        self.distance = max(LOCK_DISTANCE, round(self.distance - speed * seconds, 1))
        if self.locked:
            self.stop()
