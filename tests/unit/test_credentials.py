import stat
from pathlib import Path

import pytest

from cloud_service.credentials import Credentials


@pytest.fixture
def path(tmp_path) -> Path:
    return tmp_path / "cloud.db"


@pytest.fixture
def credentials(path) -> Credentials:
    credentials = Credentials(path)
    credentials.add_user("alice")
    credentials.add_user("bob")
    return credentials


def test_robot_token_only_works_for_that_robot(credentials):
    token = credentials.add_robot("r1", owner="alice")
    other_token = credentials.add_robot("r2", owner="alice")
    assert credentials.verify_robot("r1", token)
    assert not credentials.verify_robot("r1", other_token)
    assert not credentials.verify_robot("unknown", token)


def test_user_is_found_by_token(credentials):
    token = credentials.add_user("carol")
    assert credentials.find_user(token) == "carol"
    assert credentials.find_user("wrong") is None


def test_robots_belong_to_their_owner(credentials):
    credentials.add_robot("r1", owner="alice")
    credentials.add_robot("r2", owner="bob")
    assert credentials.robots_owned_by("alice") == ["r1"]


def test_duplicates_and_unknown_owners_are_rejected(credentials):
    credentials.add_robot("r1", owner="alice")
    with pytest.raises(ValueError):
        credentials.add_user("alice")
    with pytest.raises(ValueError):
        credentials.add_robot("r1", owner="bob")
    with pytest.raises(ValueError):
        credentials.add_robot("r2", owner="nobody")


def test_database_is_private_and_has_no_tokens(credentials, path):
    token = credentials.add_robot("r1", owner="alice")
    assert token.encode() not in path.read_bytes()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_new_robot_is_visible_to_a_running_cloud(credentials, path):
    cloud = Credentials(path)
    assert cloud.robots_owned_by("alice") == []
    token = credentials.add_robot("r1", owner="alice")
    assert cloud.verify_robot("r1", token)
    assert cloud.robots_owned_by("alice") == ["r1"]
