"""Starts and stops a player process."""

import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Self

ROOT = Path(__file__).parents[2]
STOP_TIMEOUT = 3.0  # seconds to let a player stop by itself before killing it


class PlayerLauncher:
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self._process = process
        self.endpoint: dict[str, str] = {}

    @classmethod
    async def start(cls, robot_id: str) -> Self:
        process = await asyncio.create_subprocess_exec(
            *(sys.executable, "-m", "cloud_service.sessions.player", "--", robot_id),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            cwd=ROOT,
            start_new_session=True,  # Ctrl-C in the cloud's terminal must not reach it
        )
        player = cls(process)
        try:
            player.endpoint = await player._read()
        except BaseException:
            await player.stop()
            raise
        return player

    async def connect(self, endpoints: list[dict]) -> None:
        """Connect to the robot and user, and wait until they connect back."""
        self._process.stdin.write(json.dumps(endpoints).encode() + b"\n")
        await self._read()

    @property
    def has_exited(self) -> bool:
        return self._process.returncode is not None

    async def stop(self) -> None:
        self._process.stdin.close()
        try:
            await asyncio.wait_for(self._process.wait(), STOP_TIMEOUT)
        except TimeoutError:
            self._process.kill()
            await self._process.wait()

    async def _read(self) -> Any:
        line = await self._process.stdout.readline()
        if not line:
            raise ChildProcessError("the player stopped unexpectedly")
        return json.loads(line)
