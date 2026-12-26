"""The player: the cloud's pub/sub server for one session.

It runs as its own process. The cloud talks to it in JSON lines over stdin and
stdout, and closing stdin tells it to stop.
"""

import argparse
import asyncio
import json
import logging
import os
import sys

from cloud_service.settings import read_safe_distance
from common.pubsub import PubSub

log = logging.getLogger("player")


def reply(message: object) -> None:
    print(json.dumps(message), flush=True)


async def run(robot_id: str, safe_distance: float) -> None:
    pubsub = PubSub("player", robot_id, name="player")
    working: asyncio.Task | None = None
    try:
        log.info("pub/sub server started at %s", pubsub.address)
        reply(pubsub.endpoint)
        while line := await asyncio.to_thread(sys.stdin.readline):
            for endpoint in json.loads(line):
                pubsub.connect(endpoint)
            working = asyncio.create_task(work(pubsub, safe_distance))
    finally:
        if working:
            working.cancel()
        await pubsub.close()
        log.info("stopped")


async def work(pubsub: PubSub, safe_distance: float) -> None:
    try:
        await pubsub.wait_for_peers()
        log.info("connected to the robot and user")
        reply(True)
        await pubsub.publish_status("ready")
        while True:
            topic, message = await pubsub.receive()
            if topic == "sensor":
                await pubsub.publish("processed", process(message, safe_distance))
    except Exception:
        log.exception("stopped working because of an error")


def process(reading: dict, safe_distance: float) -> dict:
    status = "too close" if reading["state"] < safe_distance else "normal"
    return {**reading, "status": status}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("robot_id")
    args = parser.parse_args()
    # Players share the cloud's terminal, so label each line with the robot.
    label = f"player {args.robot_id}".replace("%", "%%")
    logging.basicConfig(level=logging.INFO, format=f"%(asctime)s {label}: %(message)s")
    asyncio.run(run(args.robot_id, read_safe_distance(os.environ)))


if __name__ == "__main__":
    main()
