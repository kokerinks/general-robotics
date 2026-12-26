"""Timings that the cloud, robot and user must agree on, in seconds.

The cloud chooses them and sends them to each robot and user that connects.
"""

from dataclasses import dataclass

# Robots stop moving after this long without hearing from their user. This is a
# safety rule, so it is fixed here and no setting can change it.
USER_TIMEOUT = 2.0


@dataclass(frozen=True)
class Timings:
    heartbeat_interval: float  # between heartbeats to the cloud
    heartbeat_reply_timeout: float  # without a reply before reconnecting
    status_interval: float  # between the user's updates to the robot
    sensor_interval: float  # between the robot's readings
    session_timeout: float  # that a link can stay silent before the session ends
    setup_timeout: float  # for everyone in a session to connect to each other
    offline_timeout: float  # without a heartbeat before a robot is offline
