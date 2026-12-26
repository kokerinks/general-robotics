import pytest

from cloud_service.settings import DEFAULT_TIMINGS, read_safe_distance, read_timings


def test_timings_come_from_the_settings_or_defaults():
    assert read_timings({}) == DEFAULT_TIMINGS
    assert read_timings({"SESSION_TIMEOUT": "7.5"}).session_timeout == 7.5


@pytest.mark.parametrize(
    "settings, message",
    [
        ({"SETUP_TIMEOUT": "soon"}, "SETUP_TIMEOUT must be a number above 0"),
        ({"SETUP_TIMEOUT": ""}, "SETUP_TIMEOUT must be a number above 0"),
        ({"SETUP_TIMEOUT": "0"}, "SETUP_TIMEOUT must be a number above 0"),
        ({"SETUP_TIMEOUT": "nan"}, "SETUP_TIMEOUT must be a number above 0"),
        ({"STATUS_INTERVAL": "2"}, "STATUS_INTERVAL must be less than 2"),
        ({"HEARTBEAT_INTERVAL": "4"}, "OFFLINE_TIMEOUT must be more than"),
        ({"SESSION_TIMEOUT": "5"}, "SESSION_TIMEOUT must be more than"),
        ({"SENSOR_INTERVAL": "6"}, "SESSION_TIMEOUT must be .* SENSOR_INTERVAL"),
    ],
)
def test_timings_that_do_not_work_are_refused(settings, message):
    with pytest.raises(ValueError, match=message):
        read_timings(settings)


def test_safe_distance_comes_from_the_settings_or_default():
    assert read_safe_distance({}) == 10
    assert read_safe_distance({"SAFE_DISTANCE": "12.5"}) == 12.5
    with pytest.raises(ValueError, match="SAFE_DISTANCE must be a number above 0"):
        read_safe_distance({"SAFE_DISTANCE": "near"})
