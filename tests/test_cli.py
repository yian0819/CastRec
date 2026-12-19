import pytest

from twitcasting_recorder import cli


def test_check_env_passes_with_supported_python_and_media_tools():
    output = []
    available = {"ffmpeg": "C:/tools/ffmpeg.exe", "ffprobe": "C:/tools/ffprobe.exe"}

    result = cli.check_env(
        output=output.append,
        executable_lookup=available.get,
        python_version=(3, 12, 4),
        pointer_bits=64,
    )

    assert result == 0
    assert any("Python 3.12.4 (64-bit)" in line for line in output)
    assert "[OK] FFmpeg: C:/tools/ffmpeg.exe" in output
    assert "[OK] FFprobe: C:/tools/ffprobe.exe" in output
    assert output[-1] == "Environment check passed."


def test_check_env_fails_for_unsupported_python_and_missing_ffprobe():
    output = []

    result = cli.check_env(
        output=output.append,
        executable_lookup={"ffmpeg": "C:/tools/ffmpeg.exe"}.get,
        python_version=(3, 13, 0),
        pointer_bits=64,
    )

    assert result == 1
    assert any(line.startswith("[UNSUPPORTED] Python 3.13.0") for line in output)
    assert "[MISSING] FFprobe" in output
    assert output[-1].startswith("Environment check failed.")


def test_frozen_help_hides_local_test_controls(monkeypatch, tmp_path):
    import sys
    import twitcasting_recorder.cli as cli

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(cli, "default_config_path", lambda: tmp_path / "config.json")
    help_text = cli.build_parser().format_help()
    assert "diagnose-local" not in help_text and "--allow-local-test" not in help_text
    with pytest.raises(SystemExit) as rejected:
        cli.build_parser().parse_args(["diagnose-local"])
    assert rejected.value.code != 0


def test_help_lists_m1_diagnostic_and_service_commands(capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["--help"])

    assert exit_info.value.code == 0
    help_text = capsys.readouterr().out
    for command in ("check-env", "check-config", "probe", "run"):
        assert command in help_text
    assert "diagnostic and automation CLI" in help_text


def test_default_command_prints_setup_guidance(capsys):
    result = cli.main([])

    assert result == 0
    assert "CastRec" in capsys.readouterr().out


def test_check_config_command_validates_file(tmp_path, capsys):
    import json

    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "timezone": "Asia/Kuala_Lumpur",
        "paths": {"data_dir": str(tmp_path / "data")},
        "monitor": {"poll_interval_seconds": 30},
        "streamers": [{"screen_id": "example_user", "enabled": False,
                       "quality_preference": []}],
    }), encoding="utf-8")

    result = cli.main(["check-config", "--config", str(config)])

    assert result == 0
    output = capsys.readouterr().out
    assert "Configuration valid" in output
    assert "enabled: 0" in output


def test_check_config_reports_sqlite_streamers_when_json_disagrees(tmp_path, capsys):
    import json

    from twitcasting_recorder.config import StreamerConfig
    from twitcasting_recorder.persistence import SQLiteStore

    data_dir = tmp_path / "data"
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "paths": {"data_dir": str(data_dir)},
        "monitor": {"poll_interval_seconds": 30},
        "streamers": [{"screen_id": "json_owner", "enabled": True}],
    }), encoding="utf-8")
    SQLiteStore(data_dir).replace_streamers([StreamerConfig("sqlite_owner", False, ("720p",))])

    result = cli.main(["check-config", "--config", str(config)])

    assert result == 0
    output = capsys.readouterr().out
    assert "Configured streamers: 1; enabled: 0" in output
    assert "json_owner" not in output


def test_check_config_rejects_existing_incomplete_database_instead_of_using_json(tmp_path, capsys):
    import json

    data_dir = tmp_path / "data"
    database = data_dir / "database" / "recorder.sqlite3"
    database.parent.mkdir(parents=True)
    database.write_bytes(b"")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "paths": {"data_dir": str(data_dir)},
        "monitor": {"poll_interval_seconds": 30},
        "streamers": [{"screen_id": "json_owner", "enabled": True}],
    }), encoding="utf-8")

    result = cli.main(["check-config", "--config", str(config)])

    assert result == 2
    assert "Persisted database schema is incomplete" in capsys.readouterr().err


def test_check_config_returns_two_for_invalid_file(tmp_path, capsys):
    config = tmp_path / "config.json"
    config.write_text("{bad json", encoding="utf-8")

    result = cli.main(["check-config", "--config", str(config)])

    assert result == 2
    assert "Configuration error" in capsys.readouterr().err


def test_probe_command_uses_application_service_and_exit_mapping(monkeypatch, tmp_path, capsys):
    import json

    from twitcasting_recorder.api_client import LiveResult, LiveStatus
    from twitcasting_recorder.application import ProbeReport
    from twitcasting_recorder.config import AppConfig, StreamerConfig
    from twitcasting_recorder.engine import ProbeResult

    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "timezone": "Asia/Kuala_Lumpur",
        "paths": {"data_dir": str(tmp_path / "data")},
        "monitor": {"poll_interval_seconds": 30},
        "streamers": [{"screen_id": "example_user", "enabled": True,
                       "quality_preference": ["high"]}],
    }), encoding="utf-8")
    monkeypatch.setattr(cli, "_prompt_credentials", lambda: object())

    class FakeService:
        def __init__(self, config, credentials):
            assert config.enabled_streamers[0].screen_id == "example_user"
            assert credentials is not None
            self.enabled_streamer_ids = ("example_user",)

        def probe(self):
            return ProbeReport(LiveResult(LiveStatus.LIVE, "example_user", "movie-1"),
                               ProbeResult(("high", "low")))

    monkeypatch.setattr(cli, "RecorderService", FakeService)

    result = cli.main(["probe", "--config", str(config_path)])

    assert result == 0
    output = capsys.readouterr().out
    assert "State: LIVE" in output
    assert "Streamlink streams: high, low" in output


def test_probe_unknown_returns_two_and_never_claims_offline(monkeypatch, tmp_path, capsys):
    import json

    from twitcasting_recorder.api_client import LiveResult, LiveStatus
    from twitcasting_recorder.application import ProbeReport

    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "paths": {"data_dir": str(tmp_path / "data")},
        "monitor": {"poll_interval_seconds": 30},
        "streamers": [{"screen_id": "example_user", "enabled": True}],
    }), encoding="utf-8")
    monkeypatch.setattr(cli, "_prompt_credentials", lambda: object())

    class FakeService:
        def __init__(self, *args):
            self.enabled_streamer_ids = ("example_user",)

        def probe(self):
            return ProbeReport(LiveResult(LiveStatus.UNKNOWN, "example_user", message="HTTP 404"))

    monkeypatch.setattr(cli, "RecorderService", FakeService)

    result = cli.main(["probe", "--config", str(config_path)])

    assert result == 2
    assert "State: UNKNOWN" in capsys.readouterr().out


@pytest.mark.parametrize("stop_ok, expected", [(True, 0), (False, 1)])
def test_run_cli_requests_service_stop_on_keyboard_interrupt(monkeypatch, tmp_path, capsys,
                                                            stop_ok, expected):
    import json

    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({
        "paths": {"data_dir": str(tmp_path / "data")},
        "monitor": {"poll_interval_seconds": 30},
        "streamers": [{"screen_id": "example_user", "enabled": True}],
    }), encoding="utf-8")
    monkeypatch.setattr(cli, "_prompt_credentials", lambda: object())

    class FakeService:
        def __init__(self, *args):
            self.stop_calls = 0

        def run_forever(self):
            raise KeyboardInterrupt

        def stop_monitoring(self):
            self.stop_calls += 1
            return stop_ok

        def snapshot(self):
            return {"session": None, "live_status": "OFFLINE", "message": "test"}

    monkeypatch.setattr(cli, "RecorderService", FakeService)

    result = cli.main(["run", "--config", str(config_path)])

    assert result == expected
    if stop_ok:
        assert "stopped" in capsys.readouterr().out
    else:
        assert "timed out" in capsys.readouterr().err
