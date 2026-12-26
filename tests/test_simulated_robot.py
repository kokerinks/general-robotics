from robot.simulated_robot import SimulatedRobot


def test_robot_moves_until_stopped():
    robot = SimulatedRobot()
    robot.advance(1)
    assert robot.distance == 25.5
    robot.forward()
    robot.advance(1)
    assert robot.distance == 23.5
    robot.backward()
    robot.advance(2)
    assert robot.distance == 27.5
    robot.stop()
    robot.advance(1)
    assert robot.distance == 27.5


def test_robot_locks_when_too_close_until_reset():
    robot = SimulatedRobot()
    robot.forward()
    robot.advance(10)
    assert (robot.distance, robot.locked) == (5.5, False)
    robot.advance(1)
    assert (robot.distance, robot.locked) == (5, True)
    assert robot.movement == "stopped"
    robot.reset()
    robot.advance(1)
    assert (robot.distance, robot.locked) == (25.5, False)
