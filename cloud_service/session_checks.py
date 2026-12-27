"""The checks that must all pass for a session to stay on.

Robots and users report who they can hear, and the cloud does the checking.
"""

import time
from collections.abc import Callable, Iterable

from common.heard_peers import EXPECTED_TOPICS


class SessionChecks:
    def __init__(
        self,
        names: dict[str, str],
        player_has_exited: Callable[[], bool],
        session_timeout: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """names: the name of the robot and of the user, by role."""
        self._names = names
        self._player_has_exited = player_has_exited
        self._session_timeout = session_timeout
        self._clock = clock
        self._last_heard = {
            (role, peer): clock()
            for role, peers in EXPECTED_TOPICS.items()
            for peer in ["cloud", *peers]
        }

    def record_heard_peers(self, role: str, heard: Iterable[object]) -> None:
        """Note a heartbeat from a robot or user, and the peers it says it heard."""
        for peer in ["cloud", *heard]:
            if (role, peer) in self._last_heard:
                self._last_heard[role, peer] = self._clock()

    def find_failure_reason(self) -> str | None:
        """Return why the session must end, or None if every check passes."""
        if self._player_has_exited():
            return "the player stopped unexpectedly"
        for (role, peer), last_heard in self._last_heard.items():
            if self._clock() - last_heard >= self._session_timeout:
                return (
                    f"{self._names[role]} lost the {peer} and could not "
                    f"reconnect within {self._session_timeout:g} seconds"
                )
        return None
