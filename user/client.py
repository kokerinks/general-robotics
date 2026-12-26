"""Connects a user to a robot and sends typed commands until the session ends."""

import asyncio
import signal

from prompt_toolkit import PromptSession

from common.cloud_connection import CloudConnection
from common.pubsub import PubSub
from common.session_member import SessionMember

START_TIMEOUT = 20.0  # seconds; longer than the cloud takes to set up or give up
STATUS_INTERVAL = 1.0  # seconds; the robot stops if it does not hear from us


class RefusedError(Exception):
    """The cloud refused to start a session."""


async def connect_to_robot(url: str, token: str, robot_id: str) -> str:
    """Run a session with a robot and return the reason it ended."""
    cloud = CloudConnection(url, {"token": token}, namespace="/user")
    member = SessionMember(cloud, "user", work)
    try:
        await cloud.connect()
        if error := await cloud.call(
            "start_session", robot_id, timeout=START_TIMEOUT
        ):
            raise RefusedError(error)
        return await member.wait_for_end()
    finally:
        await member.close("you quit")
        await cloud.close()


async def work(pubsub: PubSub) -> None:
    """Send typed commands and print everything received."""
    await pubsub.publish_status("ready")
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(send_commands(pubsub))
        tasks.create_task(print_messages(pubsub))
        tasks.create_task(repeat_status(pubsub))


async def send_commands(pubsub: PubSub) -> None:
    prompt = PromptSession("> ")
    while True:
        try:
            command = (await prompt.prompt_async(handle_sigint=False)).strip()
        except (KeyboardInterrupt, EOFError):
            # The prompt catches Ctrl-C and Ctrl-D, so pass them on to end the program.
            signal.raise_signal(signal.SIGINT)
            return
        if command:
            await pubsub.publish("command", {"command": command})


async def print_messages(pubsub: PubSub) -> None:
    while True:
        await pubsub.receive()  # prints the message


async def repeat_status(pubsub: PubSub) -> None:
    """Keep telling the robot that we are still here."""
    while True:
        await asyncio.sleep(STATUS_INTERVAL)
        await pubsub.publish_status("ready", repeat=True)
