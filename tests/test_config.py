import json

import pytest

from twitcasting_recorder.config import ConfigurationError, load_config


def valid_config(tmp_path, **updates):
    data = {
        "timezone": "Asia/Kuala_Lumpur",
        "paths": {"data_dir": str(tmp_path / "data")},
        "monitor": {"poll_interval_seconds": 30},
        "streamers": [{"screen_id": "example_user", "enabled": True,
                       "quality_preference": ["live"]}],
    }
    data.update(updates)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_loads_valid_config_and_streamer(tmp_path):
    config = load_config(valid_config(tmp_path))

    assert config.data_dir == tmp_path / "data"
    assert config.timezone == "Asia/Kuala_Lumpur"
    assert config.poll_interval_seconds == 30
    assert config.enabled_streamers[0].screen_id == "example_user"
    assert config.enabled_streamers[0].quality_preference == ("live",)
    assert config.minimum_free_space_bytes == 10 * 1024**3
    assert config.low_disk_action == "STOP_SAFELY"
    assert config.max_reconnect_attempts == 0
    assert config.reconnect_delay_seconds == 15


def test_accepts_reconnect_settings_and_legacy_config_defaults(tmp_path):
    legacy = load_config(valid_config(tmp_path))
    assert legacy.max_reconnect_attempts == 0
    assert legacy.reconnect_delay_seconds == 15

    path = valid_config(tmp_path, recorder={"max_reconnect_attempts": 3,
                                            "reconnect_delay_seconds": 42})
    configured = load_config(path)
    assert configured.max_reconnect_attempts == 3
    assert configured.reconnect_delay_seconds == 42


@pytest.mark.parametrize("value", [True, -1, 1.0, "1", None])
def test_rejects_invalid_max_reconnect_attempts(tmp_path, value):
    path = valid_config(tmp_path, recorder={"max_reconnect_attempts": value})
    with pytest.raises(ConfigurationError, match="max_reconnect_attempts"):
        load_config(path)


@pytest.mark.parametrize("value", [True, 0, -1, 3601, 1.5, "15", None])
def test_rejects_invalid_reconnect_delay(tmp_path, value):
    path = valid_config(tmp_path, recorder={"reconnect_delay_seconds": value})
    with pytest.raises(ConfigurationError, match="reconnect_delay_seconds"):
        load_config(path)


@pytest.mark.parametrize("value", [[], "invalid", None])
def test_rejects_non_object_recorder_configuration(tmp_path, value):
    path = valid_config(tmp_path, recorder=value)
    with pytest.raises(ConfigurationError, match="recorder must be an object"):
        load_config(path)


@pytest.mark.parametrize("media", [
    {"minimum_free_space_gb": 0},
    {"minimum_free_space_gb": True},
    {"minimum_free_space_gb": "10"},
    {"low_disk_action": "DELETE_OLDEST"},
])
def test_rejects_invalid_disk_policy(tmp_path, media):
    path = valid_config(tmp_path, media=media)
    with pytest.raises(ConfigurationError, match="media"):
        load_config(path)


@pytest.mark.parametrize("screen_id", ["", "../user", "a/b", "white space", "a\nadmin", "x" * 101])
def test_rejects_invalid_screen_id(tmp_path, screen_id):
    path = valid_config(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["streamers"][0]["screen_id"] = screen_id
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ConfigurationError, match="screen_id"):
        load_config(path)


@pytest.mark.parametrize("interval", [True, 0, 4, 3601, "30"])
def test_rejects_invalid_poll_interval(tmp_path, interval):
    path = valid_config(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["monitor"]["poll_interval_seconds"] = interval
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ConfigurationError, match="poll_interval_seconds"):
        load_config(path)


def test_rejects_duplicate_streamers_and_quality_preference(tmp_path):
    path = valid_config(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["streamers"].append(data["streamers"][0])
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Duplicate"):
        load_config(path)

    data["streamers"] = [{"screen_id": "example_user", "quality_preference": ["live", "live"]}]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ConfigurationError, match="duplicates"):
        load_config(path)


def test_rejects_data_directory_inside_project(tmp_path):
    from pathlib import Path
    import twitcasting_recorder.config as config_module

    project_path = Path(config_module.__file__).resolve().parents[2]
    path = valid_config(tmp_path, paths={"data_dir": str(project_path / "recordings")})

    with pytest.raises(ConfigurationError, match="outside the project"):
        load_config(path)


def test_rejects_onedrive_data_directory(tmp_path):
    cloud_path = tmp_path / "OneDrive - Personal" / "Recordings"
    path = valid_config(tmp_path, paths={"data_dir": str(cloud_path)})

    with pytest.raises(ConfigurationError, match="OneDrive"):
        load_config(path)
