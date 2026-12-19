import json
import logging
import os
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QLineEdit

from twitcasting_recorder.api_client import ApiCredentials, LiveResult, LiveStatus
from twitcasting_recorder.application import RecorderService
from twitcasting_recorder.config import AppConfig, StreamerConfig
from twitcasting_recorder.gui import CredentialDialog, HistoryDialog, MainWindow, SettingsDialog, StreamerDialog
from twitcasting_recorder.gui_controller import GuiConfigStore, GuiController, redact_log_text


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def spin_until(qapp, predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return predicate()


def write_config(path, data_dir, streamers=None):
    payload = {
        "timezone": "Asia/Kuala_Lumpur",
        "paths": {"data_dir": str(data_dir)},
        "monitor": {"poll_interval_seconds": 5},
        "media": {"minimum_free_space_gb": 1, "low_disk_action": "STOP_SAFELY"},
        "streamers": streamers or [],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def load_window(qapp, config_path):
    controller = GuiController(config_path)
    window = MainWindow(controller)
    assert spin_until(qapp, lambda: window._loaded)
    return controller, window


def test_dashboard_displays_all_configured_streamers_and_states(tmp_path, qapp):
    config_path = tmp_path / "config.json"
    write_config(config_path, tmp_path / "data", [
        {"screen_id": "alpha", "enabled": True, "quality_preference": ["live"]},
        {"screen_id": "bravo", "enabled": False, "quality_preference": []},
    ])
    controller, window = load_window(qapp, config_path)
    window.show()
    qapp.processEvents()

    assert window.table.rowCount() == 2
    assert {window.table.item(row, 0).text() for row in range(2)} == {"alpha", "bravo"}
    assert {window.table.item(row, 2).text() for row in range(2)} == {"UNKNOWN"}
    assert window.table.item(0, 1).text() == "Enabled"
    window._snapshot_updated({"monitoring": True, "streamers": {
        "alpha": {"enabled": True, "live_status": "LIVE", "message": "live",
                  "session": {"status": "RECORDING", "output_path": "C:/recording.ts",
                              "error": None}, "recording_seconds": 65},
        "bravo": {"enabled": False, "live_status": "ERROR", "message": "mock API failure",
                  "session": {"status": "ERROR", "output_path": "", "error": "mock reader failure"},
                  "recording_seconds": 0},
    }})
    assert window.table.item(0, 2).text() == "LIVE"
    assert window.table.item(0, 3).text() == "RECORDING"
    assert window.table.item(0, 4).text() == "00:01:05"
    assert window.table.item(1, 2).text() == "ERROR"
    assert window.table.item(1, 6).text() == "mock reader failure"
    window.close()


def test_gui_uses_persisted_sqlite_streamer_list_as_authority(tmp_path, qapp):
    from twitcasting_recorder.config import StreamerConfig
    from twitcasting_recorder.persistence import SQLiteStore

    config_path = tmp_path / "config.json"
    data_dir = tmp_path / "data"
    write_config(config_path, data_dir, [{"screen_id": "json_only", "enabled": True}])
    SQLiteStore(data_dir).replace_streamers([StreamerConfig("database_only", False, ("720p",))])

    controller, window = load_window(qapp, config_path)

    assert tuple(item.screen_id for item in controller.config.streamers) == ("database_only",)
    assert controller.config.streamers[0].enabled is False
    assert controller.payload["streamers"][0]["screen_id"] == "database_only"
    window.close()


def test_streamer_dialog_validates_and_returns_quality_preferences(qapp):
    dialog = StreamerDialog()
    dialog.screen_id.setText("valid_user_12")
    dialog.qualities.setText("live, high")
    value = dialog.value()

    assert value.screen_id == "valid_user_12"
    assert value.quality_preference == ("live", "high")
    assert value.enabled is True
    dialog.close()


def test_client_secret_input_is_hidden(qapp):
    dialog = CredentialDialog()
    assert dialog.client_secret.echoMode() == QLineEdit.EchoMode.Password
    dialog.close()


def test_settings_dialog_updates_supported_settings(tmp_path, qapp):
    config = AppConfig(tmp_path / "old", "Asia/Kuala_Lumpur", 30,
                       (StreamerConfig("alpha", True, ("live",)),), 2 * 1024**3, "WARN_ONLY")
    dialog = SettingsDialog(config)
    dialog.data_dir.setText(str(tmp_path / "new-recordings"))
    dialog.poll_interval.setValue(45)
    dialog.minimum_gb.setValue(3.5)
    dialog.low_disk_action.setCurrentText("STOP_SAFELY")
    payload = {"paths": {}, "monitor": {}, "media": {}, "streamers": []}
    result = dialog.apply_to(payload)

    assert result["paths"]["data_dir"] == str(tmp_path / "new-recordings")
    assert result["monitor"]["poll_interval_seconds"] == 45
    assert result["media"]["minimum_free_space_gb"] == 3.5
    assert result["media"]["low_disk_action"] == "STOP_SAFELY"
    dialog.close()


def test_config_store_validates_and_atomically_persists_streamer_settings(tmp_path):
    config_path = tmp_path / "config.json"
    payload = write_config(config_path, tmp_path / "data")
    payload["streamers"] = [{"screen_id": "new_user", "enabled": True,
                             "quality_preference": ["live"]}]
    config, saved = GuiConfigStore(config_path).save(payload)

    assert config.enabled_streamers[0].screen_id == "new_user"
    assert json.loads(config_path.read_text(encoding="utf-8")) == saved
    assert not list(tmp_path.glob("*.tmp"))


def test_streamer_management_actions_save_add_edit_delete(tmp_path, qapp, monkeypatch):
    import twitcasting_recorder.gui as gui

    config_path = tmp_path / "config.json"
    write_config(config_path, tmp_path / "data", [
        {"screen_id": "alpha", "enabled": True, "quality_preference": ["live"]},
    ])
    controller, window = load_window(qapp, config_path)

    class DialogStub:
        calls = 0

        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return gui.QDialog.DialogCode.Accepted

        def value(self):
            DialogStub.calls += 1
            name = "bravo" if DialogStub.calls == 1 else "charlie"
            return StreamerConfig(name, True, ("high",))

    monkeypatch.setattr(gui, "StreamerDialog", DialogStub)
    window._add_streamer()
    assert spin_until(qapp, lambda: len(controller.config.streamers) == 2)
    assert {item.screen_id for item in controller.config.streamers} == {"alpha", "bravo"}

    window.table.selectRow(0)
    window._edit_streamer()
    assert spin_until(qapp, lambda: any(item.screen_id == "charlie" for item in controller.config.streamers))
    monkeypatch.setattr(gui.QMessageBox, "question",
                        lambda *args, **kwargs: gui.QMessageBox.StandardButton.Yes)
    window.table.selectRow(0)
    window._delete_streamer()
    assert spin_until(qapp, lambda: len(controller.config.streamers) == 1)
    assert {item.screen_id for item in controller.config.streamers} == {"bravo"}
    window.close()


def test_runtime_enable_disable_persists_individual_streamer(tmp_path, qapp):
    config_path = tmp_path / "config.json"
    write_config(config_path, tmp_path / "data", [
        {"screen_id": "alpha", "enabled": False, "quality_preference": []},
    ])
    controller, window = load_window(qapp, config_path)
    window._config = controller.config
    window._payload = controller.payload

    window.table.selectRow(0)
    window._toggle_streamer()
    assert spin_until(qapp, lambda: controller.config.enabled_streamers)
    assert spin_until(qapp, lambda: window._config.enabled_streamers)
    assert controller.config.enabled_streamers[0].screen_id == "alpha"
    assert json.loads(config_path.read_text(encoding="utf-8"))["streamers"][0]["enabled"] is True

    window.table.selectRow(0)
    window._toggle_streamer()
    assert spin_until(qapp, lambda: not controller.config.enabled_streamers)
    assert spin_until(qapp, lambda: not window._config.enabled_streamers)
    assert json.loads(config_path.read_text(encoding="utf-8"))["streamers"][0]["enabled"] is False
    window.close()


def test_invalid_config_save_preserves_existing_file(tmp_path):
    config_path = tmp_path / "config.json"
    payload = write_config(config_path, tmp_path / "data")
    original = config_path.read_text(encoding="utf-8")
    payload["monitor"]["poll_interval_seconds"] = 1

    with pytest.raises(Exception):
        GuiConfigStore(config_path).save(payload)

    assert config_path.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob("*.tmp"))


def test_logs_are_redacted_before_display():
    text = "Authorization: Basic dGVzdDpzZWNyZXQ client_secret=abc access_token=def"
    redacted = redact_log_text(text)

    assert "dGVzdDpzZWNyZXQ" not in redacted
    assert "abc" not in redacted
    assert "def" not in redacted
    assert "<redacted>" in redacted


def test_dashboard_redacts_session_errors_before_display(tmp_path, qapp):
    config_path = tmp_path / "config.json"
    write_config(config_path, tmp_path / "data", [{"screen_id": "alpha", "enabled": True}])
    _controller, window = load_window(qapp, config_path)
    window._render_snapshot({"monitoring": True, "streamers": {
        "alpha": {"enabled": True, "live_status": "ERROR", "message": "client_secret=secret_gui",
                  "session": {"status": "ERROR", "output_path": "", "error":
                              "access_token=token_gui Authorization: Basic dXNlcjpndWk="},
                  "recording_seconds": 0},
    }})

    displayed = window.table.item(0, 6).text()
    assert "secret_gui" not in displayed
    assert "token_gui" not in displayed
    assert "dXNlcjpndWk=" not in displayed
    assert "<redacted>" in displayed
    window.close()

    history = HistoryDialog([{"streamer": "alpha", "modified": "now", "outcome": "Error",
                              "path": "C:/recordings/recording.ts",
                              "error": "client_secret=secret_history access_token=token_history"}])
    history_error = history.table.item(0, 4).text()
    assert "secret_history" not in history_error
    assert "token_history" not in history_error
    assert "<redacted>" in history_error
    history.close()


def test_history_opens_selected_recording_folder(qapp, monkeypatch):
    opened = []
    monkeypatch.setattr("twitcasting_recorder.gui.QDesktopServices.openUrl",
                        lambda url: opened.append(url.toLocalFile()) or True)
    entry = {"streamer": "alpha", "modified": "today", "outcome": "Completed",
             "path": r"C:\TwitCastingData\recordings\alpha\movie\recording.ts"}
    dialog = HistoryDialog([entry])
    dialog.table.selectRow(0)

    dialog.open_selected_folder()

    assert len(opened) == 1
    assert Path(opened[0]) == Path(entry["path"]).parent
    dialog.close()


def test_m5_d_settings_and_segment_history(qapp, monkeypatch, tmp_path):
    import twitcasting_recorder.gui as gui
    config = AppConfig(tmp_path / "data", "UTC", 30, ())
    settings = SettingsDialog(config)
    settings.retries.setValue(3)
    settings.retry_delay.setValue(20)
    settings.container.setCurrentText("mkv")
    settings.tolerance.setValue(1.5)
    payload = settings.apply_to({})
    assert payload["recorder"] == {"max_reconnect_attempts": 3, "reconnect_delay_seconds": 20}
    assert payload["media"]["target_container"] == "mkv"
    assert payload["media"]["duration_tolerance_seconds"] == 1.5
    settings.close()
    shown = []
    monkeypatch.setattr(gui.QMessageBox, "information", lambda _parent, _title, text: shown.append(text))
    dialog = HistoryDialog([{"streamer": "alpha", "modified": "now", "outcome": "Completed",
                             "path": "final.mp4", "segments": [
                                 {"number": 1, "status": "VALIDATED", "path": "segment_001.ts"}]}])
    dialog.table.selectRow(0)
    dialog.show_segments()
    assert "segment_001.ts" in shown[0]
    assert "1 segments" in dialog.table.item(0, 2).text()
    dialog.close()


def test_history_lists_completed_and_incomplete_files_and_logs_run_off_ui_thread(tmp_path, qapp, monkeypatch):
    import twitcasting_recorder.gui as gui
    import twitcasting_recorder.media as media
    from twitcasting_recorder.media import MediaValidation
    from twitcasting_recorder.persistence import SQLiteStore

    class DialogStub:
        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return 0

    monkeypatch.setattr(gui, "HistoryDialog", DialogStub)
    monkeypatch.setattr(gui, "LogsDialog", DialogStub)
    config_path = tmp_path / "config.json"
    data_dir = tmp_path / "data"
    write_config(config_path, data_dir, [{"screen_id": "alpha", "enabled": True}])
    completed = data_dir / "recordings" / "alpha" / "day_movie" / "recording.ts"
    incomplete = completed.with_name("recording.ts.part")
    completed.parent.mkdir(parents=True)
    completed.write_bytes(b"x" * 188)
    incomplete.write_bytes(b"partial")
    monkeypatch.setattr(media, "validate_transport_stream",
                        lambda path: MediaValidation(True, "test fixture"))
    store = SQLiteStore(data_dir)
    store.save_session({"session_id": "s-complete", "screen_id": "alpha", "broadcast_id": "movie-1",
                        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": "2026-12-16T10:01:00+00:00",
                        "status": "COMPLETED", "error": None, "output_path": str(completed)})
    controller, window = load_window(qapp, config_path)
    log_file = data_dir / "logs" / "recorder.log"
    log_file.parent.mkdir(parents=True)
    log_file.write_text("client_secret=very-secret\nrecording failed", encoding="utf-8")
    main_thread = threading.get_ident()
    workers = {"history": None, "logs": None}
    original_open = Path.open
    original_list_history = SQLiteStore.list_history

    def observed_list_history(database):
        workers["history"] = threading.get_ident()
        return original_list_history(database)

    def observed_open(path, *args, **kwargs):
        if path.name == "recorder.log":
            workers["logs"] = threading.get_ident()
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(SQLiteStore, "list_history", observed_list_history)
    monkeypatch.setattr(Path, "open", observed_open)
    results = []
    controller.task_result.connect(lambda name, result: results.append((name, result)))

    controller.read_history()
    assert spin_until(qapp, lambda: any(name == "history" for name, *_ in results))
    entries = next(result for name, result in results if name == "history")
    assert {entry["outcome"] for entry in entries} == {"Completed", "Needs Review"}
    assert any(entry["path"] == str(incomplete) for entry in entries)
    assert workers["history"] != main_thread

    controller.read_logs()
    assert spin_until(qapp, lambda: any(name == "logs" for name, *_ in results))
    log_text = next(result for name, result in results if name == "logs")
    assert workers["logs"] != main_thread
    assert "very-secret" not in log_text
    assert "<redacted>" in log_text
    window.close()


class FakeService:
    def __init__(self, config, credentials):
        self.config = config
        self.thread_ids = {}
        self.monitoring = False
        self._snapshot = {"monitoring": False, "streamers": {}, "active_sessions": []}

    def start_monitoring(self):
        self.thread_ids["start"] = threading.get_ident()
        self.monitoring = True
        self._snapshot["monitoring"] = True

    def stop_monitoring(self, timeout=30):
        self.thread_ids["stop"] = threading.get_ident()
        time.sleep(0.05)
        self.monitoring = False
        self._snapshot["monitoring"] = False
        return True

    def snapshot(self):
        return self._snapshot

    def enable_streamer(self, screen_id):
        self.thread_ids["enable"] = threading.get_ident()

    def disable_streamer(self, screen_id, timeout=30):
        self.thread_ids["disable"] = threading.get_ident()
        return True


def test_monitor_operations_run_in_background_and_close_waits_for_safe_stop(tmp_path, qapp):
    config_path = tmp_path / "config.json"
    write_config(config_path, tmp_path / "data", [{"screen_id": "alpha", "enabled": True}])
    made = []

    def factory(config, credentials):
        service = FakeService(config, credentials)
        made.append(service)
        return service

    controller = GuiController(config_path, service_factory=factory)
    window = MainWindow(controller, credential_provider=lambda: ApiCredentials("test-id", "test-secret"))
    window.show()
    assert spin_until(qapp, lambda: window._loaded)
    main_thread = threading.get_ident()
    window._start_monitoring()
    assert spin_until(qapp, lambda: bool(made) and made[0].monitoring)
    assert made[0].thread_ids["start"] != main_thread

    window.close()
    assert spin_until(qapp, lambda: not window.isVisible())
    assert made[0].thread_ids["stop"] != main_thread
    assert not window._close_pending


def test_window_remains_open_when_service_cannot_confirm_safe_stop(tmp_path, qapp, monkeypatch):
    import twitcasting_recorder.gui as gui

    config_path = tmp_path / "config.json"
    write_config(config_path, tmp_path / "data", [{"screen_id": "alpha", "enabled": True}])

    class StuckService(FakeService):
        def stop_monitoring(self, timeout=30):
            self.thread_ids["stop"] = threading.get_ident()
            return False

    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *args, **kwargs: None)
    controller = GuiController(config_path, service_factory=StuckService)
    window = MainWindow(controller, credential_provider=lambda: ApiCredentials("mock", "secret"))
    window.show()
    assert spin_until(qapp, lambda: window._loaded)
    window._start_monitoring()
    assert spin_until(qapp, lambda: controller.current_service is not None and
                      controller.current_service.monitoring)

    # Wait for the queued start result before testing the stop result.
    assert spin_until(qapp, lambda: not window._service_starting)
    window.close()
    assert spin_until(qapp, lambda: not window._close_pending)

    assert window.isVisible()
    assert window.status_label.text() == "Stop is still in progress"
    controller.close_executor()
    window._allow_close = True
    window.close()
