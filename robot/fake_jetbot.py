"""A fake JetBot with the same methods as the real one, but no hardware.

See https://github.com/NVIDIA-AI-IOT/jetbot/blob/master/jetbot/robot.py
"""


class Motor:
    def __init__(self) -> None:
        self.value = 0.0  # from -1 (full speed backward) to 1 (full speed forward)


class Robot:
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
