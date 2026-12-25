"""User client: one-shot commands against the cloud service."""

import argparse
import json
import sys
import urllib.request


def list_robots(url: str) -> None:
    with urllib.request.urlopen(f"{url}/robots", timeout=5) as response:
        robots = json.load(response)
    if not robots:
        print("No robots have connected.")
        return
    print(f"{'ROBOT ID':<20} {'STATUS':<8} LAST HEARTBEAT")
    for robot in robots:
        print(
            f"{robot['robot_id']:<20} {robot['status']:<8} "
            f"{robot['seconds_since_heartbeat']}s ago"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list robots and their status")
    args = parser.parse_args()

    try:
        if args.command == "list":
            list_robots(args.url)
    except OSError as error:
        sys.exit(f"error: cannot reach cloud service: {error}")


if __name__ == "__main__":
    main()
