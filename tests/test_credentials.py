import stat

import pytest

from credentials import Credentials


@pytest.fixture
def credentials() -> Credentials:
    credentials = Credentials()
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
    assert credentials.robots_owned_by("alice") == {"r1"}


def test_duplicates_and_unknown_owners_are_rejected(credentials):
    credentials.add_robot("r1", owner="alice")
    with pytest.raises(ValueError):
        credentials.add_user("alice")
    with pytest.raises(ValueError):
        credentials.add_robot("r1", owner="bob")
    with pytest.raises(ValueError):
        credentials.add_robot("r2", owner="nobody")


def test_saved_file_is_private_and_has_no_tokens(credentials, tmp_path):
    path = tmp_path / "credentials.json"
    token = credentials.add_robot("r1", owner="alice")
    credentials.save(path)
    assert token not in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    loaded = Credentials()
    loaded.load(path)
    assert loaded.verify_robot("r1", token)
