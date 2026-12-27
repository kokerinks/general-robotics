import pytest

from robot.simulated_robot import JetBot, SimulatedRobot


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
    jetbot = JetBot()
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
        getattr(robot, command)()
        robot.advance(1)
        assert robot.distance == distance


@pytest.mark.parametrize(
    "turn, seconds, heading, distance",
    [
        ("left", 1, 270, 25.5),  # west, along the wall
        ("right", 1, 90, 25.5),  # east, along the wall
        ("left", 2, 180, 27.5),  # south, away from the wall
        ("left", 4, 0, 23.5),  # a full circle, so towards the wall again
    ],
)
def test_robot_drives_the_way_it_faces(turn, seconds, heading, distance):
    robot = SimulatedRobot()
    getattr(robot, turn)()
    robot.advance(seconds)
    assert (robot.heading, robot.distance) == (heading, 25.5)
    robot.forward()
    robot.advance(1)
    assert robot.distance == distance
    robot.reset()
    assert (robot.heading, robot.distance) == (0, 25.5)


def test_robot_locks_when_too_close_until_reset():
    robot = SimulatedRobot()
    robot.forward()
    robot.advance(10)
    assert (robot.distance, robot.locked) == (5.5, False)
    robot.advance(1)
    assert (robot.distance, robot.locked) == (5, True)
    assert not robot.moving
    robot.reset()
    robot.advance(1)
    assert (robot.distance, robot.locked) == (25.5, False)
