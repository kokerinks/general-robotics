"""Robot simulator: connects to the cloud service and joins user sessions."""

import argparse
import asyncio
import logging
import os
import sys
import uuid

import socketio

from common.cloud_connection import CloudConnection
from common.session_member import SessionMember


async def run(robot_id: str, token: str, url: str) -> None:
    """Stay connected until the cloud replaces or refuses us."""
    auth = {
        "robot_id": robot_id,
        "token": token,
        "instance_id": uuid.uuid4().hex,  # tells a restart from a reconnect
    }
    cloud = CloudConnection(url, auth)
    SessionMember(cloud)
    try:
        await cloud.connect()
        await cloud.wait()
    finally:
        await cloud.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("robot_id")
    parser.add_argument("--url", default="https://127.0.0.1:8080")
    args = parser.parse_args()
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
