"""Stores who may connect. Only token hashes are kept, never the tokens."""

import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("credentials.json")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Credentials:
    def __init__(self) -> None:
        self.users: dict[str, dict] = {}
        self.robots: dict[str, dict] = {}

    def load(self, path: Path) -> None:
        data = json.loads(path.read_text())
        self.users = data["users"]
        self.robots = data["robots"]

    def save(self, path: Path) -> None:
        # Write a new file and swap it in, so a crash cannot corrupt the old one.
        temporary = path.with_suffix(".tmp")
        temporary.touch(mode=0o600)
        temporary.write_text(
            json.dumps({"users": self.users, "robots": self.robots}, indent=2)
        )
        os.replace(temporary, path)

    def add_user(self, user_id: str) -> str:
        """Add a user and return their token."""
        if user_id in self.users:
            raise ValueError(f"user {user_id!r} already exists")
        token = secrets.token_urlsafe(32)
        self.users[user_id] = {"token_sha256": hash_token(token)}
        return token

    def add_robot(self, robot_id: str, owner: str) -> str:
        """Add a robot and return its token."""
        if robot_id in self.robots:
            raise ValueError(f"robot {robot_id!r} already exists")
        if owner not in self.users:
            raise ValueError(f"user {owner!r} does not exist")
        token = secrets.token_urlsafe(32)
        self.robots[robot_id] = {"owner": owner, "token_sha256": hash_token(token)}
        return token

    def verify_robot(self, robot_id: str, token: str) -> bool:
        robot = self.robots.get(robot_id)
        return robot is not None and hmac.compare_digest(
            robot["token_sha256"], hash_token(token)
        )

    def find_user(self, token: str) -> str | None:
        token_hash = hash_token(token)
        for user_id, user in self.users.items():
            if hmac.compare_digest(user["token_sha256"], token_hash):
                return user_id
        return None

    def robots_owned_by(self, user_id: str) -> set[str]:
        return {
            robot_id
            for robot_id, robot in self.robots.items()
            if robot["owner"] == user_id
        }
