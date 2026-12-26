"""Connects a user to a robot and stays connected until the session ends."""

from common.cloud_connection import CloudConnection
from common.session_member import SessionMember


class RefusedError(Exception):
    """The cloud refused to start a session."""


async def connect_to_robot(url: str, token: str, robot_id: str) -> str:
    """Run a session with a robot and return the reason it ended."""
    cloud = CloudConnection(url, {"token": token}, namespace="/user")
    member = SessionMember(cloud)
    try:
        await cloud.connect()
        if error := await cloud.call("start_session", robot_id):
            raise RefusedError(error)
        return await member.wait_for_end()
    finally:
        await cloud.close()
