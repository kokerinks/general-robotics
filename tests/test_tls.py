import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from cloud_service.credentials import Credentials

ROOT = Path(__file__).parent.parent


def make_certificate(folder: Path) -> tuple[Path, Path]:
    cert, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1"]
        + ["-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1"]
        + ["-keyout", key, "-out", cert],
        check=True,
        capture_output=True,
    )
    return cert, key


@pytest.fixture(scope="module")
def cloud(tmp_path_factory):
    folder = tmp_path_factory.mktemp("cloud")
    cert, key = make_certificate(folder)
    credentials = Credentials(folder / "cloud.db")
    tokens = {
        "USER_TOKEN": credentials.add_user("alice"),
        "ROBOT_TOKEN": credentials.add_robot("r1", owner="alice"),
    }
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-m", "cloud_service.server", "--port", str(port)]
        + ["--database", folder / "cloud.db", "--cert", cert, "--key", key],
        cwd=ROOT,
    )
    try:
        wait_until(lambda: socket.create_connection(("127.0.0.1", port)).close())
        yield {"address": f"127.0.0.1:{port}", "cert": cert, "tokens": tokens}
    finally:
        process.terminate()
        process.wait()


def wait_until(check) -> None:
    deadline = time.monotonic() + 10
    while True:
        try:
            return check()
        except (OSError, AssertionError):
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def command(cloud: dict, module: str, *args: str, cert: Path, scheme="https") -> dict:
    return {
        "args": [sys.executable, "-m", module, "--url"]
        + [f"{scheme}://{cloud['address']}", *args],
        "env": {**os.environ, **cloud["tokens"], "SSL_CERT_FILE": str(cert)},
        "text": True,
        "cwd": ROOT,
    }


def list_robots(cloud: dict, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(
        **command(cloud, "user.cli", "list", **kwargs), capture_output=True
    )


def test_robot_and_user_connect_with_trusted_certificate(cloud):
    robot = subprocess.Popen(
        **command(cloud, "robot.client", "r1", cert=cloud["cert"])
    )

    def robot_is_online() -> None:
        result = list_robots(cloud, cert=cloud["cert"])
        assert result.returncode == 0, result.stderr
        assert "r1" in result.stdout

    try:
        wait_until(robot_is_online)
    finally:
        robot.terminate()
        robot.wait()


def test_untrusted_certificate_is_refused(cloud, tmp_path):
    other_cert, _ = make_certificate(tmp_path)
    result = list_robots(cloud, cert=other_cert)
    assert result.returncode == 1
    assert "certificate verify failed" in result.stderr


def test_cloud_does_not_answer_plain_http(cloud):
    with pytest.raises((urllib.error.URLError, OSError)):
        urllib.request.urlopen(f"http://{cloud['address']}/robots", timeout=5)


@pytest.mark.parametrize(
    "module, argument", [("robot.client", "r1"), ("user.cli", "list")]
)
def test_clients_refuse_to_send_tokens_unencrypted(cloud, module, argument):
    result = subprocess.run(
        **command(cloud, module, argument, cert=cloud["cert"], scheme="http"),
        capture_output=True,
    )
    assert result.returncode == 2
    assert "must start with https://" in result.stderr
