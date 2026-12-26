import io
import json

import pytest

from user import cli

ONLINE = {"robot_id": "r1", "status": "online", "seconds_since_heartbeat": 1.0}
OFFLINE = {"robot_id": "r2", "status": "offline", "seconds_since_heartbeat": 9.0}
NEVER = {"robot_id": "r3", "status": "offline", "seconds_since_heartbeat": None}


@pytest.mark.parametrize(
    "robots, flags, expected, hidden",
    [
        ([ONLINE, OFFLINE, NEVER], [], ["r1"], ["r2", "r3"]),
        ([ONLINE, OFFLINE, NEVER], ["--all"], ["r1", "r2", "r3", "never"], []),
        ([OFFLINE], [], ["No robots connected"], ["r2"]),
        ([], [], ["no registered robots"], []),
        ([], ["--all"], ["no registered robots"], []),
    ],
)
def test_list(monkeypatch, capsys, robots, flags, expected, hidden):
    monkeypatch.setenv("USER_TOKEN", "token")
    monkeypatch.setattr("sys.argv", ["cli.py", "list", *flags])
    monkeypatch.setattr(
        cli.urllib.request,
        "urlopen",
        lambda request, timeout: io.BytesIO(json.dumps(robots).encode()),
    )
    cli.main()
    output = capsys.readouterr().out
    assert all(text in output for text in expected)
    assert not any(text in output for text in hidden)
