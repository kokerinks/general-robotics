"""Robot simulator: connects to the cloud service and joins user sessions."""

import argparse
import asyncio
import logging
import os
import sys
import uuid
from pathlib import Path

import socketio
from dotenv import load_dotenv

from common.cloud_connection import CloudConnection
from common.pubsub import PubSub
from common.session_member import SessionMember
from robot.simulated_robot import SimulatedRobot

SENSOR_INTERVAL = 1.0  # seconds between readings
USER_TIMEOUT = 2.0  # seconds without hearing from the user before stopping
COMMANDS = {  # command -> status to report
    "forward": "moving forward",
    "backward": "moving backward",
    "left": "turning left",
    "right": "turning right",
    "stop": "stopped",
    "reset": "reset",
}

log = logging.getLogger("robot")


async def run(robot_id: str, token: str, url: str) -> None:
    """Stay connected until the cloud replaces or refuses us."""
    auth = {
        "robot_id": robot_id,
        "token": token,
        "instance_id": uuid.uuid4().hex,  # tells a restart from a reconnect
    }
    cloud = CloudConnection(url, auth)
    robot = SimulatedRobot()
    member = SessionMember(cloud, "robot", lambda pubsub: work(robot, pubsub))
    try:
        await cloud.connect()
        await cloud.wait_until_closed()
    finally:
        await member.close("the robot stopped")
        await cloud.close()


async def work(robot: SimulatedRobot, pubsub: PubSub) -> None:
    """Send readings and follow commands until the session ends."""
    try:
        await pubsub.publish_status("ready")
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(send_readings(robot, pubsub))
            tasks.create_task(follow_commands(robot, pubsub))
    finally:
        robot.stop()


async def send_readings(robot: SimulatedRobot, pubsub: PubSub) -> None:
    while True:
        await pubsub.publish("sensor", {"state": robot.distance})
        await asyncio.sleep(SENSOR_INTERVAL)
        was_locked = robot.locked
        robot.advance(SENSOR_INTERVAL)
        if robot.locked and not was_locked:
            log.warning("emergency stop: too close")
            await pubsub.publish_status("emergency stop: too close")


async def follow_commands(robot: SimulatedRobot, pubsub: PubSub) -> None:
    while True:
        try:
            # Only the user sends regularly, so silence means the user is gone.
            async with asyncio.timeout(USER_TIMEOUT):
                topic, message = await pubsub.receive()
        except TimeoutError:
            if robot.moving:
                robot.stop()
                log.warning("stopped: lost the user")
                await pubsub.publish_status("stopped: lost the user")
            continue
        if topic != "command":
            continue
        command = message["command"]
        if command not in COMMANDS:
            status = f"unknown command: {command}"
        elif robot.locked and command != "reset":
            status = "locked: only reset is accepted"
        else:
            getattr(robot, command)()
            status = COMMANDS[command]
        log.info(status)
        await pubsub.publish_status(status)


def main() -> None:
    load_dotenv(Path(__file__).with_name(".env"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("robot_id", nargs="?", default=os.environ.get("ROBOT_ID"))
    url = os.environ.get("CLOUD_URL", "https://127.0.0.1:8080")
    parser.add_argument("--url", default=url)
    args = parser.parse_args()
    if not args.robot_id:
        parser.error("give a robot ID, or set ROBOT_ID")
    if not args.url.startswith("https://"):
        parser.error("--url must start with https://, so the token is encrypted")
    token = os.environ.get("ROBOT_TOKEN")
    if not token:
        sys.exit("error: set ROBOT_TOKEN to this robot's token")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    try:
        asyncio.run(run(args.robot_id, token, args.url))
        sys.exit("error: stopped by the cloud; is another copy of this robot running?")
    except KeyboardInterrupt:
        pass
    except (TimeoutError, socketio.exceptions.ConnectionError):
        sys.exit(
            "error: could not connect to the cloud; see the reason above, "
            "and check that its certificate is trusted"
        )


if __name__ == "__main__":
    main()
