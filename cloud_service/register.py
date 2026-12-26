"""Admin tool: registers a user or robot and prints its token once."""

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from cloud_service.credentials import DEFAULT_PATH, Credentials


def main() -> None:
    load_dotenv(Path(__file__).with_name(".env"))
    parser = argparse.ArgumentParser(description=__doc__)
    database = os.environ.get("CLOUD_DATABASE", DEFAULT_PATH)
    parser.add_argument("--database", type=Path, default=database)
    commands = parser.add_subparsers(dest="command", required=True)
    user = commands.add_parser("user", help="register a user")
    user.add_argument("user_id")
    robot = commands.add_parser("robot", help="register a robot")
    robot.add_argument("robot_id")
    robot.add_argument("--owner", required=True, help="user who can see this robot")
    args = parser.parse_args()

    credentials = Credentials(args.database)
    try:
        if args.command == "user":
            token = credentials.add_user(args.user_id)
        else:
            token = credentials.add_robot(args.robot_id, args.owner)
    except ValueError as error:
        sys.exit(f"error: {error}")
    print(token)


if __name__ == "__main__":
    main()
