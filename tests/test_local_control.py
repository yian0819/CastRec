import json
import socket
import threading

from twitcasting_recorder.local_control import CONTROL_FILE, ControlServer, request_stop
from twitcasting_recorder.runtime import default_config_path, media_executable
from twitcasting_recorder.worker_process import worker_command


def test_stop_control_authentication_and_completion(tmp_path):
    calls = []
    server = ControlServer(tmp_path, lambda timeout: calls.append(timeout) or True)
    server.start()
    try:
        descriptor = json.loads((tmp_path / CONTROL_FILE).read_text())
        with socket.create_connection(("127.0.0.1", descriptor["port"])) as sock:
            with sock.makefile("rwb") as stream:
                stream.write(json.dumps({"command": "STOP", "instance": "stale",
                                         "token": descriptor["token"]}).encode() + b"\n")
                stream.flush()
                assert json.loads(stream.readline())["state"] == "REJECTED"
        assert not calls
        assert request_stop(tmp_path, 2) == "STOPPED"
        assert calls == [2]
    finally:
        server.close()
    assert request_stop(tmp_path) == "NOT_RUNNING"


def test_stop_timeout_is_not_success(tmp_path):
    server = ControlServer(tmp_path, lambda timeout: False)
    server.start()
    try:
        assert request_stop(tmp_path, 1) == "TIMEOUT"
    finally:
        server.close()


def test_frozen_worker_uses_console_sibling(monkeypatch, tmp_path):
    import sys
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "TwitCastingRecorder.exe"))
    assert worker_command() == [str(tmp_path / "CastRecCLI.exe"), "--recording-worker"]
    from twitcasting_recorder import product
    monkeypatch.setattr(product, "known_folder", lambda _: tmp_path)
    assert default_config_path() == tmp_path / "TwitCastingRecorder" / "config.json"


def test_explicit_media_directory_does_not_fall_back_to_path(monkeypatch, tmp_path):
    from twitcasting_recorder.runtime import configure_tools
    configure_tools(str(tmp_path))
    try:
        assert media_executable("ffmpeg") is None
    finally:
        configure_tools(None)


def test_monitoring_rejects_missing_media_tools(monkeypatch, tmp_path):
    import pytest
    import twitcasting_recorder.application as application
    from twitcasting_recorder.api_client import ApiCredentials
    from twitcasting_recorder.config import AppConfig, StreamerConfig
    monkeypatch.setattr(application, "media_executable", lambda _: None)
    config = AppConfig(tmp_path / "data", "Asia/Kuala_Lumpur", 5, (StreamerConfig("alpha", True, ()),))
    service = application.RecorderService(config, ApiCredentials("test", "test"))
    try:
        with pytest.raises(application.ApplicationError, match="FFmpeg|ffmpeg"):
            service.start_monitoring()
        assert not service.snapshot()["monitoring"]
    finally:
        service.close()


def test_local_diagnostic_requires_opt_in_and_new_directory(tmp_path):
    import pytest
    from twitcasting_recorder.cli import main
    from twitcasting_recorder.local_diagnostics import run_local
    with pytest.raises(SystemExit) as exc:
        main(["diagnose-local", "--hls-port", "1234", "--data-dir", str(tmp_path / "new")])
    assert exc.value.code == 2
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "keep.txt"
    marker.write_text("preserve")
    with pytest.raises(FileExistsError):
        run_local(1234, existing, 1)
    assert marker.read_text() == "preserve"
    with pytest.raises(ValueError):
        run_local(0, tmp_path / "invalid", 1)
    assert not (tmp_path / "invalid").exists()


def test_gui_diagnostic_requires_explicit_opt_in(tmp_path):
    import pytest
    from twitcasting_recorder.local_gui_diagnostics import main
    directory = tmp_path / "new"
    with pytest.raises(SystemExit) as exc:
        main(["--hls-port", "1234", "--data-dir", str(directory)])
    assert exc.value.code == 2 and not directory.exists()
    assert main(["--allow-local-test", "--hls-port", "0", "--data-dir", str(directory)]) == 2
    assert not directory.exists()
