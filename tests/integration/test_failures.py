"""One test for each way that a program or connection can fail during a session."""

import asyncio
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from helpers import Cloud, until

from cloud_service import server, user_sessions
from cloud_service.credentials import Credentials
from common import cloud_connection, session_checks, session_member
from common.pubsub import PubSub
from robot import client as robot_client
from user import client as user_client

ROOT = Path(__file__).parents[2]
CRASH = signal.SIGKILL
FREEZE = signal.SIGSTOP


class Programs:
    """The cloud, robot and user, each running as its own process."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._processes: dict[str, subprocess.Popen] = {}
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        database = folder / "cloud.db"
        credentials = Credentials(database)
        url = f"http://127.0.0.1:{port}"
        self._arguments = {
            "cloud": [database, port],
            "user": [url, credentials.add_user("alice"), "r1"],
            "robot": [url, credentials.add_robot("r1", "alice"), "r1"],
        }

    def start(self, name: str) -> None:
        with open(self._folder / name, "w") as output:
            self._processes[name] = subprocess.Popen(
                [sys.executable, "-m", "tests.integration.programs", name]
                + [str(argument) for argument in self._arguments[name]],
                cwd=ROOT,
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=output,
            )

    def start_session(self) -> None:
        self.start("user")
        self.wait_for("user", "session ready")

    def type(self, command: str) -> None:
        self._processes["user"].stdin.write(f"{command}\n".encode())
        self._processes["user"].stdin.flush()

    def fail(self, name: str, how: signal.Signals) -> None:
        os.kill(self.player_pid() if name == "player" else self.pid(name), how)

    def pid(self, name: str) -> int:
        return self._processes[name].pid

    def player_pid(self) -> int:
        command = ["pgrep", "-P", str(self.pid("cloud")), "-f", "cloud_service.player"]
        return int(subprocess.check_output(command))

    def wait_for(self, name: str, text: str, count: int = 1) -> str:
        """Wait until a program has printed this, and return the last such line."""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            output = (self._folder / name).read_text()
            lines = [line for line in output.splitlines() if text in line]
            if len(lines) >= count:
                return lines[-1]
            time.sleep(0.02)
        pytest.fail(f"{name} did not print {text!r}:\n{output}")

    def kill(self, name: str) -> None:
        self._processes[name].kill()
        self._processes[name].wait()

    def kill_all(self) -> None:
        for name in self._processes:
            self.kill(name)


@pytest.fixture
def programs(tmp_path):
    """All programs in a session, with the robot moving."""
    running = Programs(tmp_path)
    try:
        running.start("cloud")
        running.start("robot")
        running.wait_for("cloud", "r1 connected")
        running.start_session()
        running.type("forward")
        running.wait_for("robot", "robot: moving forward")
        yield running
    finally:
        running.kill_all()


@pytest.mark.parametrize("how", [CRASH, FREEZE])
def test_user_fails(programs, how):
    programs.fail("user", how)
    programs.wait_for("robot", "robot: stopped: lost the user")
    programs.wait_for("robot", "session ended: ")
    programs.wait_for("cloud", "session ended: ")
    programs.kill("user")
    programs.start_session()


@pytest.mark.parametrize("how", [CRASH, FREEZE])
def test_robot_fails(programs, how):
    programs.fail("robot", how)
    ending = programs.wait_for("user", "session ended: ")
    assert re.search("(r1 lost the cloud|alice lost the robot) and could not", ending)
    programs.wait_for("cloud", "session ended: ")
    programs.kill("robot")
    programs.start("robot")
    programs.wait_for("cloud", "r1 connected", count=2)
    programs.start_session()


@pytest.mark.parametrize(
    "how, reason",
    [
        (CRASH, "the player stopped unexpectedly"),
        (FREEZE, "alice lost the player and could not reconnect within 1 seconds"),
    ],
)
def test_player_fails(programs, how, reason):
    programs.fail("player", how)
    programs.wait_for("user", f"session ended: {reason}")
    programs.wait_for("robot", f"session ended: {reason}")
    programs.wait_for("cloud", "session ended: ")
    programs.start_session()


@pytest.mark.parametrize("how", [CRASH, FREEZE])
def test_cloud_fails(programs, how):
    programs.fail("cloud", how)
    for name in ("user", "robot"):
        programs.wait_for(name, "session ended: lost the cloud and could not reconnect")
    programs.kill("cloud")
    programs.start("cloud")
    programs.wait_for("cloud", "r1 connected")
    programs.start_session()


class Relay:
    """Forwards one direct connection between two programs, until it is cut."""

    def __init__(self, address: str) -> None:
        self._target = address.removeprefix("tcp://").split(":")
        listener = socket.create_server(("127.0.0.1", 0))
        self.address = f"tcp://127.0.0.1:{listener.getsockname()[1]}"
        self._writers: list[asyncio.StreamWriter] = []
        self._is_cut = False
        self._server = asyncio.create_task(
            asyncio.start_server(self._forward, sock=listener)
        )

    def cut(self) -> None:
        self._is_cut = True
        for writer in self._writers:
            writer.close()

    async def _forward(self, reader, writer) -> None:
        self._writers.append(writer)
        if self._is_cut:
            writer.close()
            return
        target_reader, target_writer = await asyncio.open_connection(*self._target)
        self._writers.append(target_writer)
        await asyncio.gather(
            self._copy(reader, target_writer), self._copy(target_reader, writer)
        )

    async def _copy(self, reader, writer) -> None:
        try:
            while data := await reader.read(65536):
                writer.write(data)
        except OSError:
            pass
        writer.close()


@pytest.fixture
def links(monkeypatch):
    """Relays for the direct links, by (sender, receiver)."""
    relays: dict[tuple[str, str], Relay] = {}
    connect, connect_player = PubSub.connect, user_sessions.PlayerLauncher.connect

    def relay(sender: str, receiver: str, endpoint: dict) -> dict:
        relays[sender, receiver] = Relay(endpoint["address"])
        return {**endpoint, "address": relays[sender, receiver].address}

    def connect_through_relay(self: PubSub, endpoint: dict) -> None:
        # The robot and user connect to the player first, then to each other.
        other = {"robot": "user", "user": "robot"}[self._role]
        sender = other if ("player", self._role) in relays else "player"
        connect(self, relay(sender, self._role, endpoint))

    async def connect_player_through_relays(self, endpoints: list[dict]) -> None:
        senders = zip(("robot", "user"), endpoints, strict=True)
        relayed = [relay(sender, "player", endpoint) for sender, endpoint in senders]
        await connect_player(self, relayed)

    monkeypatch.setattr(PubSub, "connect", connect_through_relay)
    monkeypatch.setattr(
        user_sessions.PlayerLauncher, "connect", connect_player_through_relays
    )
    for module in (session_member, session_checks):
        monkeypatch.setattr(module, "SESSION_TIMEOUT", 1.0)
    monkeypatch.setattr(user_sessions, "CHECK_INTERVAL", 0.1)
    monkeypatch.setattr(cloud_connection, "HEARTBEAT_INTERVAL", 0.2)
    monkeypatch.setattr(robot_client, "SENSOR_INTERVAL", 0.1)
    monkeypatch.setattr(robot_client, "USER_TIMEOUT", 0.5)
    monkeypatch.setattr(user_client, "STATUS_INTERVAL", 0.1)
    return relays


@pytest.mark.parametrize(
    "sender, receiver, reason",
    [
        ("user", "robot", "r1 lost the user"),
        ("robot", "user", "alice lost the robot"),
        ("robot", "player", "alice lost the player"),
        ("player", "user", "alice lost the player"),
    ],
)
def test_direct_link_breaks(run_cloud, links, caplog, sender, receiver, reason):
    caplog.set_level(logging.INFO)

    async def check(cloud: Cloud) -> None:
        await cloud.start_robot("r1")
        user = await cloud.start_session("r1")
        cloud.typed.put_nowait("forward")
        await until(lambda: robot_said("moving forward"))
        await asyncio.sleep(1.2)
        assert not user.done()  # nothing is broken yet

        links[sender, receiver].cut()
        if (sender, receiver) == ("user", "robot"):
            await until(lambda: "stopped: lost the user" in caplog.text)
        else:
            cloud.typed.put_nowait("stop")  # the user is still in control
            await until(lambda: robot_said("stopped"))
            assert "lost the user" not in caplog.text
        assert await user == f"{reason} and could not reconnect within 1 seconds"
        await until(lambda: not server.sessions._sessions)

    def robot_said(message: str) -> bool:
        return ("robot", logging.INFO, message) in caplog.record_tuples

    run_cloud(check)
