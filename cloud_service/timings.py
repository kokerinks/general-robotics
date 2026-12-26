"""Reads the timings from the cloud's settings, and checks that they fit together."""

from collections.abc import Mapping
from dataclasses import asdict
from math import inf

from common.timings import USER_TIMEOUT, Timings

DEFAULTS = Timings(
    heartbeat_interval=2.0,
    heartbeat_reply_timeout=2.0,
    status_interval=1.0,
    session_timeout=10.0,
    setup_timeout=15.0,
    offline_timeout=6.0,
)


def read_timings(settings: Mapping[str, str]) -> Timings:
    """Raise ValueError if a timing is not usable."""
    timings = Timings(
        **{
            name: _seconds(name.upper(), settings.get(name.upper(), default))
            for name, default in asdict(DEFAULTS).items()
        }
    )
    if timings.status_interval >= USER_TIMEOUT:
        raise ValueError(
            f"STATUS_INTERVAL must be less than {USER_TIMEOUT:g}, "
            "because robots stop after that long without an update"
        )
    longest_gap = timings.heartbeat_interval + timings.heartbeat_reply_timeout
    if timings.offline_timeout <= longest_gap:
        raise ValueError(
            "OFFLINE_TIMEOUT must be more than "
            "HEARTBEAT_INTERVAL + HEARTBEAT_REPLY_TIMEOUT"
        )
    if timings.session_timeout <= longest_gap + timings.status_interval:
        raise ValueError(
            "SESSION_TIMEOUT must be more than "
            "HEARTBEAT_INTERVAL + HEARTBEAT_REPLY_TIMEOUT + STATUS_INTERVAL"
        )
    return timings


def _seconds(name: str, value: str | float) -> float:
    try:
        seconds = float(value)
    except ValueError:
        seconds = 0.0
    if not 0 < seconds < inf:
        raise ValueError(f"{name} must be a number of seconds above 0, not {value!r}")
    return seconds
