"""Robot simulator: connects to the cloud service and sends heartbeats."""

import argparse
import asyncio
import logging
import os
import sys

import socketio

CONNECT_TIMEOUT = 30.0  # total seconds to keep trying the first connection
HANDSHAKE_TIMEOUT = 5.0  # seconds for the cloud to accept or refuse us
HEARTBEAT_INTERVAL = 2.0  # seconds between heartbeats

log = logging.getLogger("robot")

# Retries use exponential backoff with jitter: about 0.5s, 1s, 2s, 4s, then 5s.
sio = socketio.AsyncClient(
    reconnection_delay=0.5,
    reconnection_delay_max=5,
    randomization_factor=0.25,
    handle_sigint=False,  # let asyncio.run handle Ctrl-C
)


@sio.event
async def connect() -> None:
    log.info("connected to cloud")


@sio.event
async def connect_error(reason: object) -> None:
    log.warning("connection failed: %s", reason)


@sio.event
async def disconnect(reason: str) -> None:
    log.warning("disconnected: %s", reason)


async def send_heartbeats() -> None:
    while True:
        # Skip beats while disconnected; they resume after reconnecting.
        if sio.connected:
            await sio.emit("heartbeat")
        await asyncio.sleep(HEARTBEAT_INTERVAL)


async def run(robot_id: str, token: str, url: str) -> None:
    """Stay connected until the cloud closes the connection."""
    heartbeats = asyncio.create_task(send_heartbeats())
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT):
            await sio.connect(
                url,
                auth={"robot_id": robot_id, "token": token},
                transports=["websocket"],
                wait_timeout=HANDSHAKE_TIMEOUT,
                retry=True,
            )
        # Socket.IO reconnects by itself after a network failure. wait() only
        # returns when the cloud replaces us with a newer connection.
        await sio.wait()
    finally:
        heartbeats.cancel()
        await sio.disconnect()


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
        sys.exit("error: another robot connected with this ID")
    except KeyboardInterrupt:
        pass
    except (TimeoutError, socketio.exceptions.ConnectionError):
        sys.exit(
            "error: could not connect to the cloud; see the reason above, "
            "and check that its certificate is trusted"
        )


if __name__ == "__main__":
    main()
