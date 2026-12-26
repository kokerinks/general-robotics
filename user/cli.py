"""User client: lists robots and connects to them."""

import argparse
import asyncio
import json
import logging
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import socketio
from dotenv import load_dotenv
from prompt_toolkit.patch_stdout import patch_stdout

from user.client import RefusedError, connect_to_robot

LIST_TIMEOUT = 5.0  # seconds for the cloud to reply with the list of robots


def list_robots(url: str, token: str, show_all: bool) -> None:
    request = urllib.request.Request(
        f"{url}/robots", headers={"Authorization": f"Bearer {token}"}
    )
    with urllib.request.urlopen(request, timeout=LIST_TIMEOUT) as response:
        robots = json.load(response)
    if not robots:
        print("You have no registered robots.")
        return
    if not show_all:
        robots = [robot for robot in robots if robot["status"] == "online"]
    if not robots:
        print("No robots connected. Use --all to see every registered robot.")
        return
    print(f"{'ROBOT ID':<20} {'STATUS':<8} LAST HEARTBEAT")
    for robot in robots:
        seconds = robot["seconds_since_heartbeat"]
        last_heartbeat = "never" if seconds is None else f"{seconds}s ago"
        print(f"{robot['robot_id']:<20} {robot['status']:<8} {last_heartbeat}")


def connect(url: str, token: str, robot_id: str) -> None:
    try:
        with patch_stdout():  # print messages above the line being typed
            logging.basicConfig(
                level=logging.INFO, format="%(asctime)s %(name)s: %(message)s"
            )
            asyncio.run(connect_to_robot(url, token, robot_id))
    except KeyboardInterrupt:
        pass
    except RefusedError as error:
        sys.exit(f"error: {error}")
    except (TimeoutError, socketio.exceptions.SocketIOError):
        sys.exit("error: could not connect to the cloud; see the reason above")


def main() -> None:
    load_dotenv(Path(__file__).with_name(".env"))
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    list_command = commands.add_parser("list", help="list your connected robots")
    list_command.add_argument(
        "--all", action="store_true", help="include registered robots that are offline"
    )
    connect_command = commands.add_parser("connect", help="connect to a robot")
    connect_command.add_argument("robot_id")
    args = parser.parse_args()
    token = os.environ.get("USER_TOKEN")
    if not token:
        sys.exit("error: set USER_TOKEN in user/.env")
    url = os.environ.get("CLOUD_URL", "https://127.0.0.1:8080")
    if not url.startswith("https://"):
        sys.exit("error: CLOUD_URL must start with https://, to encrypt the token")

    try:
        if args.command == "list":
            list_robots(url, token, args.all)
        else:
            connect(url, token, args.robot_id)
    except urllib.error.HTTPError as error:
        if error.code == 401:
            sys.exit("error: the cloud rejected your token")
        sys.exit(f"error: cloud service returned HTTP {error.code}")
    except OSError as error:
        sys.exit(f"error: cannot reach cloud service: {error}")


if __name__ == "__main__":
    main()
