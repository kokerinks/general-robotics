"""Connects a user to a robot and sends typed commands until the session ends."""

import asyncio
import logging
import signal

from prompt_toolkit import PromptSession

from common.cloud_connection import CloudConnection
from common.pubsub import PubSub
from common.session_member import SessionMember

START_MARGIN = 5.0  # extra seconds for the cloud to tell us that setup failed

log = logging.getLogger("user")


class RefusedError(Exception):
    """The cloud refused to start a session."""


async def connect_to_robot(url: str, token: str, robot_id: str) -> str:
    """Run a session with a robot and return the reason it ended."""
    cloud = CloudConnection(url, {"token": token}, namespace="/user")

    async def work_in_session(pubsub: PubSub) -> None:
        await work(pubsub, (await cloud.timings()).status_interval)

    member = SessionMember(cloud, "user", work_in_session)
    try:
        await cloud.connect()
        timings = await cloud.timings()
        timeout = timings.setup_timeout + START_MARGIN
        await start_session(cloud, member, robot_id, timeout)
        return await cloud.wait_for(member.wait_for_end())
    finally:
        await member.close("you quit")
        await cloud.close()


async def start_session(
    cloud: CloudConnection, member: SessionMember, robot_id: str, timeout: float
) -> None:
    """Ask for a session and wait until it is ready, even if the reply gets lost."""
    reply = asyncio.create_task(
        cloud.call("start_session", robot_id, timeout=timeout)
    )
    ready = asyncio.create_task(member.wait_until_ready())
    end = asyncio.create_task(member.wait_for_end())
    tasks = {reply, ready, end}
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if ready.done():
            return
        if error := end.result() if end.done() else reply.result():
            raise RefusedError(error)
    finally:
        for task in tasks:
            task.cancel()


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
