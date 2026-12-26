import pytest

from robot.fake_jetbot import Robot
from robot.simulated_robot import SimulatedRobot


@pytest.mark.parametrize(
    "command, motors",
    [
        ("forward", (0.5, 0.5)),
        ("backward", (-0.5, -0.5)),
        ("left", (-0.5, 0.5)),
        ("right", (0.5, -0.5)),
    ],
)
def test_jetbot_methods_set_the_motors(command, motors):
    jetbot = Robot()
    getattr(jetbot, command)(speed=0.5)
    assert (jetbot.left_motor.value, jetbot.right_motor.value) == motors
    jetbot.stop()
    assert (jetbot.left_motor.value, jetbot.right_motor.value) == (0, 0)


def test_distance_follows_the_movement():
    robot = SimulatedRobot()
    for command, distance in [
        ("stop", 25.5),
        ("forward", 23.5),
        ("left", 23.5),
        ("right", 23.5),
        ("backward", 25.5),
        ("stop", 25.5),
    ]:
        robot.move(command)
        robot.advance(1)
        assert robot.distance == distance


def test_robot_locks_when_too_close_until_reset():
    robot = SimulatedRobot()
    robot.move("forward")
    robot.advance(10)
    assert (robot.distance, robot.locked) == (5.5, False)
    robot.advance(1)
    assert (robot.distance, robot.locked) == (5, True)
    assert robot.movement == "stopped"
    robot.reset()
    robot.advance(1)
    assert (robot.distance, robot.locked) == (25.5, False)
