"""Admin tool: registers a user or robot and prints its token once."""

import argparse
import sys
from pathlib import Path

from credentials import DEFAULT_PATH, Credentials


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credentials", type=Path, default=DEFAULT_PATH)
    commands = parser.add_subparsers(dest="command", required=True)
    user = commands.add_parser("user", help="register a user")
    user.add_argument("user_id")
    robot = commands.add_parser("robot", help="register a robot")
    robot.add_argument("robot_id")
    robot.add_argument("--owner", required=True, help="user who can see this robot")
    args = parser.parse_args()

    credentials = Credentials()
    if args.credentials.exists():
        credentials.load(args.credentials)
    try:
        if args.command == "user":
            token = credentials.add_user(args.user_id)
        else:
            token = credentials.add_robot(args.robot_id, args.owner)
    except ValueError as error:
        sys.exit(f"error: {error}")
    credentials.save(args.credentials)
    print(token)


if __name__ == "__main__":
    main()
