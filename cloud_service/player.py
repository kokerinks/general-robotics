"""The player: the cloud's pub/sub server for one session.

It runs as its own process. The cloud talks to it in JSON lines over stdin and
stdout, and closing stdin tells it to stop.
"""

import argparse
import asyncio
import json
import logging
import sys

from common.pubsub import PubSub

log = logging.getLogger("player")


def reply(message: object) -> None:
    print(json.dumps(message), flush=True)


async def run(robot_id: str) -> None:
    pubsub = PubSub(robot_id)
    connecting: asyncio.Task | None = None
    try:
        log.info("pub/sub server started at %s", pubsub.address)
        reply(pubsub.address)
        while line := await asyncio.to_thread(sys.stdin.readline):
            for address in json.loads(line):
                pubsub.connect(address)
            connecting = asyncio.create_task(confirm_connected(pubsub))
    finally:
        if connecting:
            connecting.cancel()
        pubsub.close()
        log.info("stopped")


async def confirm_connected(pubsub: PubSub) -> None:
    await pubsub.wait_for_subscribers(2)
    log.info("connected to the robot and user")
    reply(True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("robot_id")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    asyncio.run(run(args.robot_id))


if __name__ == "__main__":
    main()
