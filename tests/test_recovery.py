import asyncio
import shutil
import signal

import pytest
from helpers import Cloud, stop, until

from cloud_service import server, sessions
from user.client import RefusedError

TRUE = shutil.which("true")


def test_session_ends_when_the_player_crashes(run_cloud):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        server.sessions._sessions[0].player._process.kill()
        assert await user == "the player stopped unexpectedly"
        await until(lambda: not server.sessions._sessions)
        await cloud.start_session("r1")

    run_cloud(check)


def test_player_that_does_not_stop_is_killed(run_cloud, monkeypatch):
    monkeypatch.setattr("cloud_service.player_launcher.STOP_TIMEOUT", 0.3)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        process = server.sessions._sessions[0].player._process
        process.send_signal(signal.SIGSTOP)
        await stop(user)
        await until(lambda: not server.sessions._sessions)
        assert process.returncode == -signal.SIGKILL

    run_cloud(check)


def test_player_that_dies_at_startup_is_reported(run_cloud, monkeypatch):
    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        with monkeypatch.context() as patch:
            # "true" ignores its arguments and exits without printing an address.
            patch.setattr("cloud_service.player_launcher.sys.executable", TRUE)
            with pytest.raises(RefusedError, match="could not be set up"):
                await cloud.connect(cloud.alice, "r1")
        assert not server.sessions._sessions

    run_cloud(check)


def test_slow_setup_is_given_up(run_cloud, monkeypatch):
    async def never_connect(self, addresses: list[str]) -> None:
        await asyncio.sleep(60)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        with monkeypatch.context() as patch:
            patch.setattr(sessions, "SETUP_TIMEOUT", 1)
            patch.setattr(sessions.PlayerLauncher, "connect", never_connect)
            with pytest.raises(RefusedError, match="took too long"):
                await cloud.connect(cloud.alice, "r1")
        assert not server.sessions._sessions
        await cloud.start_session("r1")

    run_cloud(check)
