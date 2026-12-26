"""Measures how long messages take between the robot, user and player.

Runs the real cloud and players, and a process for each robot and user, all on
this computer.
"""

import argparse
import json
import os
import platform
import socket
import statistics
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from cloud_service.credentials import Credentials

ROOT = Path(__file__).parent.parent
WARM_UP = 0.1  # share of the messages to ignore at the start
STOP_TIMEOUT = 10.0
ROUTES = {
    "command": "user -> robot",
    "sensor": "robot -> user",
    "processed": "robot -> player -> user",
}


class Benchmark:
    def __init__(self, folder: Path, messages: int, rate: float) -> None:
        self._folder = folder
        self._messages = messages
        self._rate = rate
        self._processes: list[subprocess.Popen] = []
        self._log = open(folder / "log", "w")
        with socket.create_server(("127.0.0.1", 0)) as free:
            self._port = free.getsockname()[1]
        self._cert, self._key = folder / "cert.pem", folder / "key.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes"]
            + ["-days", "1", "-subj", "/CN=localhost"]
            + ["-addext", "subjectAltName=IP:127.0.0.1"]
            + ["-keyout", self._key, "-out", self._cert],
            check=True,
            capture_output=True,
        )

    def run(self, sessions: int) -> tuple[list[float], dict[str, list[float]]]:
        """Return each session's setup time, and all latencies by topic, in ms."""
        database = self._folder / "cloud.db"
        credentials = Credentials(database)
        self._start(
            ["cloud_service.server"],
            {
                "CLOUD_PORT": str(self._port),
                "CLOUD_DATABASE": str(database),
                "CLOUD_CERT": str(self._cert),
                "CLOUD_KEY": str(self._key),
            },
        )
        robots, users = [], []
        for number in range(sessions):
            user_id, robot_id = f"user-{number}", f"robot-{number}"
            user_token = credentials.add_user(user_id)
            robot_token = credentials.add_robot(robot_id, user_id)
            robots.append(self._start_member("robot", robot_id, robot_token))
            users.append(self._start_member("user", robot_id, user_token))
        for member in robots + users:
            self._read(member)  # connected to the cloud

        self._continue(users)
        setup_times = [self._read(user)["setup_ms"] for user in users]

        self._continue(robots + users)
        latencies = defaultdict(list)
        for member in robots + users:
            for topic, values in self._read(member)["latencies"].items():
                if len(values) < self._messages:
                    sys.exit(f"error: lost {self._messages - len(values)} {topic}")
                latencies[topic] += values[int(len(values) * WARM_UP) :]
        return setup_times, latencies

    def close(self) -> None:
        for process in reversed(self._processes):  # the cloud last
            process.terminate()
        for process in self._processes:
            try:
                process.wait(STOP_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        self._log.close()

    def _start_member(self, role: str, robot_id: str, token: str) -> subprocess.Popen:
        url = f"https://127.0.0.1:{self._port}"
        return self._start(
            ["benchmark.member", role, robot_id, url, self._messages, self._rate],
            {"TOKEN": token, "SSL_CERT_FILE": str(self._cert)},
        )

    def _start(
        self, module: list, environment: dict[str, str] | None = None
    ) -> subprocess.Popen:
        process = subprocess.Popen(
            [sys.executable, "-m", *map(str, module)],
            cwd=ROOT,
            env={**os.environ, "PYTHON_DOTENV_DISABLED": "1", **(environment or {})},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
            text=True,
        )
        self._processes.append(process)
        return process

    def _continue(self, members: list[subprocess.Popen]) -> None:
        for member in members:
            member.stdin.write("\n")
            member.stdin.flush()

    def _read(self, member: subprocess.Popen) -> dict:
        line = member.stdout.readline()
        if not line:
            lines = (self._folder / "log").read_text().splitlines()
            sys.exit("error: a program stopped early\n" + "\n".join(lines[-20:]))
        return json.loads(line)


def print_row(sessions: int, name: str, values: list[float]) -> None:
    percentiles = statistics.quantiles(values, n=100, method="inclusive")
    p50, p99 = percentiles[49], percentiles[98]
    print(f"| {sessions} | {name} | {p50:.2f} | {p99:.2f} | {max(values):.2f} |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions", type=int, nargs="+", default=[1, 5, 10])
    parser.add_argument("--messages", type=int, default=1000, help="per route")
    parser.add_argument("--rate", type=float, default=100, help="messages per second")
    args = parser.parse_args()

    print(f"{platform.platform()}, {os.cpu_count()} cores")
    print(f"Python {platform.python_version()}")
    print(f"{args.messages} messages per route, {args.rate:g} per second\n")
    print("| Sessions | Route | p50 (ms) | p99 (ms) | Max (ms) |")
    print("|---|---|---|---|---|")
    setup_times = {}
    for sessions in args.sessions:
        with tempfile.TemporaryDirectory() as folder:
            benchmark = Benchmark(Path(folder), args.messages, args.rate)
            try:
                setup_times[sessions], latencies = benchmark.run(sessions)
            finally:
                benchmark.close()
        for topic, route in ROUTES.items():
            print_row(sessions, route, latencies[topic])

    print("\n| Sessions started at once | Slowest to be ready (ms) |\n|---|---|")
    for sessions, times in setup_times.items():
        print(f"| {sessions} | {max(times):.0f} |")


if __name__ == "__main__":
    main()
