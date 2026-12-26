"""Reads the cloud's settings that need checking before it starts."""

from collections.abc import Mapping
from dataclasses import asdict
from math import inf

from common.timings import USER_TIMEOUT, Timings

DEFAULT_TIMINGS = Timings(
    heartbeat_interval=2.0,
    heartbeat_reply_timeout=2.0,
    status_interval=1.0,
    sensor_interval=1.0,
    session_timeout=10.0,
    setup_timeout=15.0,
    offline_timeout=6.0,
)
DEFAULT_SAFE_DISTANCE = 10.0  # cm; anything closer risks a collision


def read_timings(settings: Mapping[str, str]) -> Timings:
    """Raise ValueError if a timing is not usable."""
    timings = Timings(
        **{
            name: _read_number(settings, name.upper(), default)
            for name, default in asdict(DEFAULT_TIMINGS).items()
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
    for name in ("status_interval", "sensor_interval"):
        if timings.session_timeout <= longest_gap + getattr(timings, name):
            raise ValueError(
                "SESSION_TIMEOUT must be more than "
                f"HEARTBEAT_INTERVAL + HEARTBEAT_REPLY_TIMEOUT + {name.upper()}"
            )
    return timings


def read_safe_distance(settings: Mapping[str, str]) -> float:
    return _read_number(settings, "SAFE_DISTANCE", DEFAULT_SAFE_DISTANCE)


def _read_number(settings: Mapping[str, str], name: str, default: float) -> float:
    value = settings.get(name, default)
    try:
        number = float(value)
    except ValueError:
        number = 0.0
    if not 0 < number < inf:
        raise ValueError(f"{name} must be a number above 0, not {value!r}")
    return number
