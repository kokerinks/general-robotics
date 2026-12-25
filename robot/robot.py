"""Robot simulator: connects to the cloud service and sends heartbeats."""

import argparse
import asyncio
import logging
import sys

import socketio

CONNECT_TIMEOUT = 30.0  # total seconds to keep trying the first connection
HANDSHAKE_TIMEOUT = 5.0  # seconds for the cloud to accept or refuse us
REFUSED_RETRY_DELAY = 1.0  # seconds between tries when the cloud refuses us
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


async def connect_to_cloud(robot_id: str, url: str) -> None:
    while True:
        try:
            await sio.connect(
                url,
                auth={"robot_id": robot_id},
                transports=["websocket"],
                wait_timeout=HANDSHAKE_TIMEOUT,
                retry=True,
            )
            return
        except socketio.exceptions.ConnectionError:
            # After a crash, the cloud may still hold our previous connection.
            # It accepts us once that connection's heartbeats are overdue.
            await asyncio.sleep(REFUSED_RETRY_DELAY)


async def run(robot_id: str, url: str) -> None:
    heartbeats = asyncio.create_task(send_heartbeats())
    try:
        while True:
            async with asyncio.timeout(CONNECT_TIMEOUT):
                await connect_to_cloud(robot_id, url)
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
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    try:
        asyncio.run(run(args.robot_id, args.url))
    except KeyboardInterrupt:
        pass
    except TimeoutError:
        sys.exit(f"error: could not connect to cloud within {CONNECT_TIMEOUT:.0f}s")


if __name__ == "__main__":
    main()
