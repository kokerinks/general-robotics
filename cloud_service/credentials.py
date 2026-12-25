"""Stores who may connect. Only token hashes are kept, never the tokens."""

import hashlib
import hmac
import secrets
import sqlite3
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("cloud.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id      TEXT PRIMARY KEY,
    token_sha256 TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS robots (
    robot_id     TEXT PRIMARY KEY,
    owner        TEXT NOT NULL REFERENCES users (user_id),
    token_sha256 TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS robots_by_owner ON robots (owner);
"""


def hash_token(token: str) -> str:
    # surrogatepass: hash malformed text too, so it is refused like any wrong token.
    return hashlib.sha256(token.encode(errors="surrogatepass")).hexdigest()


class Credentials:
    def __init__(self, path: Path) -> None:
        path.touch(mode=0o600)  # only this account may read it
        self._db = sqlite3.connect(path)
        self._db.execute("PRAGMA foreign_keys = ON")  # SQLite ignores them by default
        self._db.executescript(SCHEMA)

    def add_user(self, user_id: str) -> str:
        """Add a user and return their token."""
        token = secrets.token_urlsafe(32)
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO users (user_id, token_sha256) VALUES (?, ?)",
                    (user_id, hash_token(token)),
                )
        except sqlite3.IntegrityError:
            raise ValueError(f"user {user_id!r} already exists") from None
        return token

    def add_robot(self, robot_id: str, owner: str) -> str:
        """Add a robot and return its token."""
        token = secrets.token_urlsafe(32)
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO robots (robot_id, owner, token_sha256)"
                    " VALUES (?, ?, ?)",
                    (robot_id, owner, hash_token(token)),
                )
        except sqlite3.IntegrityError as error:
            if error.sqlite_errorname == "SQLITE_CONSTRAINT_FOREIGNKEY":
                raise ValueError(f"user {owner!r} does not exist") from None
            raise ValueError(f"robot {robot_id!r} already exists") from None
        return token

    def has_robot(self, robot_id: str) -> bool:
        return self._robot_token_hash(robot_id) is not None

    def verify_robot(self, robot_id: str, token: str) -> bool:
        stored_hash = self._robot_token_hash(robot_id)
        return stored_hash is not None and hmac.compare_digest(
            stored_hash, hash_token(token)
        )

    def find_user(self, token: str) -> str | None:
        row = self._db.execute(
            "SELECT user_id FROM users WHERE token_sha256 = ?", (hash_token(token),)
        ).fetchone()
        return row[0] if row else None

    def robots_owned_by(self, user_id: str) -> list[str]:
        rows = self._db.execute(
            "SELECT robot_id FROM robots WHERE owner = ? ORDER BY robot_id", (user_id,)
        )
        return [robot_id for (robot_id,) in rows]

    def _robot_token_hash(self, robot_id: str) -> str | None:
        try:
            row = self._db.execute(
                "SELECT token_sha256 FROM robots WHERE robot_id = ?", (robot_id,)
            ).fetchone()
        except UnicodeEncodeError:  # malformed text cannot be a registered ID
            return None
        return row[0] if row else None
