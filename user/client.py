"""Connects a user to a robot and sends typed commands until the session ends."""

import asyncio
import logging
import signal

from prompt_toolkit import PromptSession

from common.cloud_connection import CloudConnection
from common.pubsub import PubSub
from common.session_member import SessionMember

START_TIMEOUT = 10.0  # seconds for the cloud to accept or refuse a session

log = logging.getLogger("user")


class StartError(Exception):
    """A session was refused, or could not be set up."""


async def connect_to_robot(url: str, token: str, robot_id: str) -> str:
    """Run a session with a robot and return the reason it ended."""
    cloud = CloudConnection(url, {"token": token}, namespace="/user")

    async def work_in_session(pubsub: PubSub) -> None:
        await work(pubsub, (await cloud.timings()).status_interval)

    member = SessionMember(cloud, "user", work_in_session)
    try:
        await cloud.connect()
        reply = await cloud.call("start_session", robot_id, timeout=START_TIMEOUT)
        if "error" in reply:
            raise StartError(reply["error"])
        await member.join_session(reply["session_id"])
        reason = await cloud.wait_unless_heartbeats_crash(member.wait_for_end())
        if not member.was_ready:
            raise StartError(reason)
        return reason
    finally:
        await member.end_session("you quit")
        await cloud.close()


async def work(pubsub: PubSub, status_interval: float) -> None:
    """Send typed commands and print everything received."""
    await pubsub.publish_status("ready")
    updating = asyncio.Event()  # cleared by "starve", to test losing the user
    updating.set()
    async with asyncio.TaskGroup() as tasks:
        tasks.create_task(send_commands(pubsub, updating))
        tasks.create_task(print_messages(pubsub))
        tasks.create_task(repeat_status(pubsub, updating, status_interval))


async def send_commands(pubsub: PubSub, updating: asyncio.Event) -> None:
    prompt = PromptSession("> ")
    while True:
        try:
            command = (await prompt.prompt_async(handle_sigint=False)).strip()
        except (KeyboardInterrupt, EOFError):
            # The prompt catches Ctrl-C and Ctrl-D, so pass them on to end the program.
            signal.raise_signal(signal.SIGINT)
            return
        if command == "starve":
            updating.clear()
            log.info("stopped updating the robot")
        elif command == "feed":
            updating.set()
            log.info("updating the robot again")
        elif command:
            await pubsub.publish("command", {"command": command})


async def print_messages(pubsub: PubSub) -> None:
    while True:
        await pubsub.receive()  # prints the message


async def repeat_status(
    pubsub: PubSub, updating: asyncio.Event, interval: float
) -> None:
    """Keep telling the robot that we are still here."""
    while True:
        await asyncio.sleep(interval)
        await updating.wait()
        await pubsub.publish_status("ready", repeat=True)
