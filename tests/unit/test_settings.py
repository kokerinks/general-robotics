import os

import pytest

from robot import client


@pytest.fixture
def start_robot(monkeypatch, tmp_path):
    """Run the robot's main() with a .env file, and return what it connects with."""
    (tmp_path / ".env").write_text(
        "ROBOT_ID=from-file\nROBOT_TOKEN=secret\nCLOUD_URL=https://from-file\n"
    )
    monkeypatch.setattr(client, "__file__", str(tmp_path / "client.py"))
    started_with = []

    async def run(*args) -> None:
        started_with.extend(args)

    monkeypatch.setattr(client, "run", run)

    def start(**environment: str) -> list[str]:
        monkeypatch.setattr(os, "environ", environment)
        monkeypatch.setattr("sys.argv", ["robot"])
        with pytest.raises(SystemExit, match="stopped by the cloud"):
            client.main()
        return started_with

    return start


def test_settings_come_from_the_env_file(start_robot):
    assert start_robot() == ["from-file", "secret", "https://from-file"]


def test_environment_variables_replace_the_env_file(start_robot):
    settings = start_robot(ROBOT_ID="from-environment")
    assert settings == ["from-environment", "secret", "https://from-file"]


def test_robot_needs_an_id_and_token(monkeypatch):
    monkeypatch.setattr(os, "environ", {"PYTHON_DOTENV_DISABLED": "1"})
    monkeypatch.setattr("sys.argv", ["robot"])
    with pytest.raises(SystemExit, match="set ROBOT_ID and ROBOT_TOKEN"):
        client.main()
