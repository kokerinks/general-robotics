"""Robot simulator: connects to the cloud service and sends heartbeats."""

import argparse
import asyncio
import logging
import os
import sys

import socketio

CONNECT_TIMEOUT = 30.0  # total seconds to keep trying the first connection
HANDSHAKE_TIMEOUT = 5.0  # seconds for the cloud to accept or refuse us
CONNECT_ATTEMPTS = 3  # tries before giving up when the cloud refuses us
REFUSED_RETRY_DELAY = 4.0  # seconds between those tries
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


async def connect_to_cloud(robot_id: str, token: str, url: str) -> None:
    for attempt in range(1, CONNECT_ATTEMPTS + 1):
        try:
            await sio.connect(
                url,
                auth={"robot_id": robot_id, "token": token},
                transports=["websocket"],
                wait_timeout=HANDSHAKE_TIMEOUT,
                retry=True,
            )
            return
        except socketio.exceptions.ConnectionError:
            if attempt == CONNECT_ATTEMPTS:
                raise
            # After a crash, the cloud may still hold our previous connection.
            # The attempts must outlast its heartbeat timeout (6s).
            await asyncio.sleep(REFUSED_RETRY_DELAY)


async def run(robot_id: str, token: str, url: str) -> None:
    heartbeats = asyncio.create_task(send_heartbeats())
    try:
        while True:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                await connect_to_cloud(robot_id, token, url)
            # Socket.IO reconnects by itself after a network failure, but not
            # when the cloud closes the connection. wait() returns in that
            # case, so we loop round and connect again.
            await sio.wait()
    finally:
        heartbeats.cancel()
        await sio.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("robot_id")
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    args = parser.parse_args()
    token = os.environ.get("ROBOT_TOKEN")
    if not token:
        sys.exit("error: set ROBOT_TOKEN to this robot's token")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    try:
        asyncio.run(run(args.robot_id, token, args.url))
    except KeyboardInterrupt:
        pass
    except socketio.exceptions.ConnectionError:
        sys.exit("error: the cloud refused this robot; see the reason above")
    except TimeoutError:
        sys.exit(f"error: could not connect to cloud within {CONNECT_TIMEOUT:.0f}s")


if __name__ == "__main__":
    main()
