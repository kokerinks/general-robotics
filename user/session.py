"""Connects a user to a robot and sends typed commands until the session ends."""

import asyncio
import os
import sys
import threading

from common.cloud_connection import CloudConnection
from common.pubsub import PubSub
from common.session_member import SessionMember

STATUS_INTERVAL = 1.0  # seconds; the robot stops if it does not hear from us


class RefusedError(Exception):
    """The cloud refused to start a session."""


async def connect_to_robot(url: str, token: str, robot_id: str) -> str:
    """Run a session with a robot and return the reason it ended."""
    cloud = CloudConnection(url, {"token": token}, namespace="/user")
    member = SessionMember(cloud, "user", work)
    try:
        await cloud.connect()
        if error := await cloud.call("start_session", robot_id):
            raise RefusedError(error)
        return await member.wait_for_end()
    finally:
        await cloud.close()


async def work(pubsub: PubSub) -> None:
    """Send typed commands and print everything received."""
    await pubsub.publish_status("ready")
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(send_commands(pubsub))
        tasks.create_task(print_messages(pubsub))
        tasks.create_task(repeat_status(pubsub))


async def send_commands(pubsub: PubSub) -> None:
    async for line in read_input():
        if command := line.decode(errors="replace").strip():
            await pubsub.publish("command", {"command": command})


async def print_messages(pubsub: PubSub) -> None:
    while True:
        await pubsub.receive()  # prints the message


async def repeat_status(pubsub: PubSub) -> None:
    """Keep telling the robot that we are still here."""
    while True:
        await asyncio.sleep(STATUS_INTERVAL)
        await pubsub.publish_status("ready", repeat=True)


def read_input() -> asyncio.StreamReader:
    """Return a reader for the terminal that does not block the event loop."""
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()

    def forward_input() -> None:
        while data := os.read(sys.stdin.fileno(), 1024):
            loop.call_soon_threadsafe(reader.feed_data, data)
        loop.call_soon_threadsafe(reader.feed_eof)

    # A daemon thread, so that waiting for input cannot keep the program running.
    threading.Thread(target=forward_input, daemon=True).start()
    return reader
