import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_m5_c3_worker import local_hls

from twitcasting_recorder.config import ConfigurationError
from twitcasting_recorder.gui_controller import GuiConfigStore
from twitcasting_recorder.path_policy import (
    PathPolicyError, check_destinations, cloud_sync_path, validate_paths,
)


def payload(root, recordings):
    return {"paths": {"data_dir": str(root / "app-data"), "recordings_dir": str(recordings)},
            "monitor": {"poll_interval_seconds": 30}, "streamers": [],
            "media": {"minimum_free_space_gb": 0.001}}


@pytest.mark.parametrize("folder", ["Desktop", "Documents", "Downloads", "Videos",
                                    "OneDrive - Personal", "Google Drive", "中文 空格"])
def test_save_and_reload_user_folders(tmp_path, folder):
    destination = tmp_path / folder / "Recordings"
    store = GuiConfigStore(tmp_path / "settings.json")
    config, _ = store.save(payload(tmp_path, destination))
    assert config.recording_root == destination
    assert store.load()[0].recording_root == destination
    assert not destination.exists()  # validation never creates or changes user folders


def test_cloud_warning_is_nonblocking(tmp_path):
    cloud = tmp_path / "OneDrive - Personal" / "Videos"
    assert cloud_sync_path(cloud)
    assert not cloud_sync_path(tmp_path / "OneDriveTools")
    assert validate_paths(tmp_path / "data", cloud)[1] == cloud


def test_invalid_selection_preserves_previous_config(tmp_path, monkeypatch):
    store = GuiConfigStore(tmp_path / "config.json")
    store.save(payload(tmp_path, tmp_path / "valid"))
    before = store.path.read_bytes()
    def denied(*args):
        raise PathPolicyError("path_access")
    monkeypatch.setattr("twitcasting_recorder.gui_controller.check_destinations", denied)
    with pytest.raises(PathPolicyError, match="path_access"):
        store.save(payload(tmp_path, tmp_path / "denied"))
    assert store.path.read_bytes() == before


def test_reject_internal_overlap_and_invalid_paths(tmp_path):
    data = tmp_path / "app-data"
    for destination in (data, data / "database"):
        with pytest.raises(PathPolicyError, match="path_overlap"):
            validate_paths(data, destination)
    assert validate_paths(data, data / "recordings")[1] == data / "recordings"
    assert validate_paths(data, tmp_path)[1] == tmp_path
    with pytest.raises(PathPolicyError, match="path_invalid"):
        validate_paths(Path("relative"), tmp_path / "recordings")
    with pytest.raises(PathPolicyError, match="path_invalid"):
        validate_paths(data, Path("relative"))


def test_frozen_runtime_is_not_the_project_root(tmp_path, monkeypatch):
    app = tmp_path / "portable"
    internal = app / "_internal"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    monkeypatch.setattr(sys, "executable", str(app / "CastRec.exe"))
    monkeypatch.setattr("twitcasting_recorder.runtime.default_config_path",
                        lambda: tmp_path / "config-dir" / "config.json")
    assert validate_paths(tmp_path / "data", app / "my-recordings")[1] == app / "my-recordings"
    for destination, code in ((app, "path_runtime"), (internal / "media", "path_runtime"),
                              (tmp_path / "config-dir" / "logs", "path_overlap")):
        with pytest.raises(PathPolicyError, match=code):
            validate_paths(tmp_path / "data", destination)


def test_drive_root_allowed_if_writable(tmp_path):
    root = Path(tmp_path.anchor)
    assert validate_paths(tmp_path / "data", root)[1] == root


def test_permissions_space_and_unavailable(tmp_path, monkeypatch):
    data, target = tmp_path / "data", tmp_path / "recordings"
    monkeypatch.setattr("twitcasting_recorder.path_policy.shutil.disk_usage",
                        lambda _: SimpleNamespace(free=5))
    with pytest.raises(PathPolicyError, match="path_space"):
        check_destinations(data, target, 10, "STOP_SAFELY")
    check_destinations(data, target, 10, "WARN_ONLY")
    def deny(*args, **kwargs):
        raise PermissionError("denied")
    monkeypatch.setattr("twitcasting_recorder.path_policy._probe_writable", deny)
    with pytest.raises(PathPolicyError, match="path_access"):
        check_destinations(data, target, 0, "STOP_SAFELY")
    monkeypatch.setattr("twitcasting_recorder.path_policy.shutil.disk_usage",
                        lambda _: (_ for _ in ()).throw(OSError("disconnected")))
    monkeypatch.undo()
    monkeypatch.setattr("twitcasting_recorder.path_policy.shutil.disk_usage",
                        lambda _: (_ for _ in ()).throw(OSError("disconnected")))
    with pytest.raises(PathPolicyError, match="path_unavailable"):
        check_destinations(data, target, 0, "STOP_SAFELY")


def test_write_probe_does_not_retry_permission_denial(tmp_path, monkeypatch):
    from twitcasting_recorder.path_policy import _probe_writable
    attempts = []
    def deny(*args, **kwargs):
        attempts.append(args)
        raise PermissionError("denied")
    monkeypatch.setattr("twitcasting_recorder.path_policy.os.open", deny)
    with pytest.raises(PermissionError):
        _probe_writable(tmp_path)
    assert len(attempts) == 1


def test_junction_or_symlink_cannot_redirect_recording(tmp_path):
    from twitcasting_recorder.file_manager import FileManagerError, create_broadcast_path
    root, outside = tmp_path / "recordings", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    try:
        (root / "alpha").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Creating directory symlinks requires Windows developer mode or privilege")
    with pytest.raises(FileManagerError, match="outside"):
        create_broadcast_path(tmp_path / "data", "alpha", "broadcast", "UTC", recordings_dir=root)
    assert not list(outside.iterdir())


def test_gui_cancel_and_cloud_warning(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QFileDialog
    from twitcasting_recorder.desktop import Settings
    app = QApplication.instance() or QApplication([])
    store = GuiConfigStore(tmp_path / "config.json")
    config, data = store.save(payload(tmp_path, tmp_path / "valid"))
    dialog = Settings(config, data, "en-US")
    original = dialog.recordings.text()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: "")
    # A cancelled picker returns an empty string; the path field must stay unchanged.
    from PySide6.QtWidgets import QPushButton
    buttons = [b for b in dialog.findChildren(QPushButton) if "Browse" in b.text()]
    buttons[1].click()
    assert dialog.recordings.text() == original
    dialog.recordings.setText(str(tmp_path / "OneDrive" / "Recordings"))
    assert not dialog.cloud_warning.isHidden()
    dialog.recordings.setText(original)
    assert dialog.cloud_warning.isHidden()
    dialog.reject()
    assert store.load()[0].recording_root == tmp_path / "valid"


def test_selected_unicode_folder_records_and_remuxes(local_hls, tmp_path, monkeypatch):
    import logging
    from twitcasting_recorder.api_client import LiveResult, LiveStatus
    from twitcasting_recorder.application import RecorderService
    from twitcasting_recorder.config import StreamerConfig
    from twitcasting_recorder.remux import probe_media
    from twitcasting_recorder.session import SessionStatus
    from test_m5_c3_worker import wait_for

    store = GuiConfigStore(tmp_path / "config.json")
    values = payload(tmp_path, tmp_path / "OneDrive - Personal" / "中文 日本語 Videos")
    values["streamers"] = [{"screen_id": "alpha", "enabled": True}]
    config, _ = store.save(values)
    config, _ = store.load()
    service = RecorderService(config, None, api_client=object(), segmented=True,
                              logger=logging.getLogger("test.rc4"))
    monkeypatch.setattr(service, "_stream_url", lambda _: local_hls)
    monkeypatch.setattr(service, "_inspect", lambda sid: LiveResult(LiveStatus.LIVE, sid, "one", "mock"))
    try:
        service.start_monitoring()
        def writing():
            session = service._sessions.get("alpha")
            return session and session.status == SessionStatus.RECORDING and any(
                p.stat().st_size > 18800 for p in session.output_path.parent.glob("*.ts.part"))
        wait_for(writing)
        session = service._sessions["alpha"]
        assert service.stop_recording("alpha", 25)
        assert session.status == SessionStatus.COMPLETED
        assert session.output_path.is_relative_to(config.recording_root)
        assert probe_media(session.output_path)["duration"] > 0
    finally:
        service.close()
