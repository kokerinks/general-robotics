"""One robot or user for latency.py: sends timestamped messages and times others.

It joins a real session, then talks to latency.py in JSON lines over stdin and
stdout. Everything runs on one computer, so every process reads the same clock.
"""

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from collections import defaultdict

from common.cloud_connection import CloudConnection
from common.pubsub import PubSub
from common.session_member import SessionMember

MESSAGES = {  # role -> what it sends
    "robot": ("sensor", {"state": 25.5}),
    "user": ("command", {"command": "stop"}),
}
RECEIVES = {"robot": {"command"}, "user": {"sensor", "processed"}}
START_TIMEOUT = 60.0  # seconds for the cloud to set up a session
RECEIVE_TIMEOUT = 10.0  # extra seconds to wait for the last messages


def report(result: dict) -> None:
    print(json.dumps(result), flush=True)


async def join_session(args: argparse.Namespace, token: str) -> None:
    """Take part in one session until latency.py stops this process."""
    joined = asyncio.Event()

    async def work(pubsub: PubSub) -> None:
        joined.set()
        await asyncio.to_thread(sys.stdin.readline)  # wait for every session
        report(await measure(args.role, pubsub, args.messages, args.rate))
        await asyncio.Event().wait()

    if args.role == "robot":
        auth = {"robot_id": args.robot_id, "token": token, "instance_id": "benchmark"}
        cloud = CloudConnection(args.url, auth)
    else:
        cloud = CloudConnection(args.url, {"token": token}, namespace="/user")
    member = SessionMember(cloud, args.role, work)
    try:
        await cloud.connect()
        report({"connected": True})
        if args.role == "user":
            await asyncio.to_thread(sys.stdin.readline)  # wait for every robot
            started = time.monotonic()
            reply = await cloud.call(
                "start_session", args.robot_id, timeout=START_TIMEOUT
            )
            if "error" in reply:
                sys.exit(f"error: {reply['error']}")
            await asyncio.wait_for(joined.wait(), START_TIMEOUT)
            report({"setup_ms": (time.monotonic() - started) * 1000})
        reason = await member.wait_for_end()
        sys.exit(f"error: the session ended early: {reason}")
    finally:
        await member.end_session("the benchmark is over")
        await cloud.close()


async def measure(role: str, pubsub: PubSub, count: int, rate: float) -> dict:
    """Send messages, and return the latencies in ms of those received, by topic."""
    latencies: dict[str, list[float]] = defaultdict(list)

    async def receive() -> None:
        while any(len(latencies[topic]) < count for topic in RECEIVES[role]):
            topic, message = await pubsub.receive()
            if topic in RECEIVES[role]:
                latency = time.monotonic_ns() - message["sent_at"]
                latencies[topic].append(latency / 1e6)

    receiving = asyncio.create_task(receive())
    topic, content = MESSAGES[role]
    for _ in range(count):
        # The player copies extra fields, so its messages keep the robot's time.
        await pubsub.publish(topic, {**content, "sent_at": time.monotonic_ns()})
        await asyncio.sleep(1 / rate)
    await asyncio.wait({receiving}, timeout=RECEIVE_TIMEOUT)
    if receiving.done():
        receiving.result()
    receiving.cancel()
    return {"latencies": latencies}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=["robot", "user"])
    parser.add_argument("robot_id")
    parser.add_argument("url")
    parser.add_argument("messages", type=int)
    parser.add_argument("rate", type=float)
    args = parser.parse_args()
    # Print received messages like the real programs do. This goes to a log file.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    asyncio.run(join_session(args, os.environ["TOKEN"]))


if __name__ == "__main__":
    main()
