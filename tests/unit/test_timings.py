import pytest

from cloud_service.timings import DEFAULTS, read_timings


def test_timings_come_from_the_settings_or_defaults():
    assert read_timings({}) == DEFAULTS
    assert read_timings({"SESSION_TIMEOUT": "7.5"}).session_timeout == 7.5


@pytest.mark.parametrize(
    "settings, message",
    [
        ({"SETUP_TIMEOUT": "soon"}, "SETUP_TIMEOUT must be a number of seconds"),
        ({"SETUP_TIMEOUT": ""}, "SETUP_TIMEOUT must be a number of seconds"),
        ({"SETUP_TIMEOUT": "0"}, "SETUP_TIMEOUT must be a number of seconds"),
        ({"SETUP_TIMEOUT": "nan"}, "SETUP_TIMEOUT must be a number of seconds"),
        ({"STATUS_INTERVAL": "2"}, "STATUS_INTERVAL must be less than 2"),
        ({"HEARTBEAT_INTERVAL": "4"}, "OFFLINE_TIMEOUT must be more than"),
        ({"SESSION_TIMEOUT": "5"}, "SESSION_TIMEOUT must be more than"),
    ],
)
def test_timings_that_do_not_work_are_refused(settings, message):
    with pytest.raises(ValueError, match=message):
        read_timings(settings)
