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


def test_robot_cannot_drive_through_the_wall():
    robot = SimulatedRobot()
    robot.forward()
    robot.advance(60)
    assert robot.distance == 0
