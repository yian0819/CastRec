import os
import time
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from twitcasting_recorder.api_client import ApiCredentials, StreamerProfile
from twitcasting_recorder.desktop import DesktopWindow, Settings
from twitcasting_recorder.gui_controller import GuiConfigStore, GuiController
from twitcasting_recorder.config import StreamerConfig
from twitcasting_recorder.persistence import SQLiteStore


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def until(app, predicate, seconds=10):
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert predicate()


def test_add_duplicate_and_persist_then_dynamic_language(app, tmp_path):
    store = GuiConfigStore(tmp_path / "config.json")
    store.save({"paths": {"data_dir": str(tmp_path / "data")}, "monitor": {"poll_interval_seconds": 5},
                "streamers": []})
    controller = GuiController(store.path)
    errors, results = [], []
    controller.task_error.connect(lambda *args: errors.append(args))
    controller.task_result.connect(lambda *args: results.append(args))
    window = DesktopWindow(controller)
    window.warn = lambda key: None
    controller.task_error.disconnect(window.error)
    window.show()
    until(app, lambda: window.config is not None)
    controller._credentials = ApiCredentials("test", "secret")
    controller._client = MagicMock()
    controller._client.profile.return_value = StreamerProfile("42", "sample", "日本語")
    controller.lookup_profile("@sample", add=True)
    until(app, lambda: any(n == "profile_add" for n, _ in results))
    assert controller.config.streamers[0].screen_id == "sample"
    assert controller.profiles()["sample"]["name"] == "日本語"
    # Check the duplicate using a different alias for the same stable user ID.
    controller._client.profile.return_value = StreamerProfile("42", "sample", "日本語")
    controller.lookup_profile("42", add=True)
    until(app, lambda: bool(errors))
    assert errors[-1][1] == "Account already added"
    service = MagicMock()
    service.snapshot.return_value = {"monitoring": True, "streamers": {}, "active_sessions": []}
    service.close.return_value = True
    controller._service = service
    window.languages.setCurrentIndex(window.languages.findData("ja-JP"))
    until(app, lambda: any(n == "language" for n, _ in results))
    assert window.language == "ja-JP"
    assert store.load()[0].language == "ja-JP"
    service.close.assert_not_called()
    window.close()
    until(app, lambda: any(n == "shutdown" for n, _ in results))
    service.close.assert_called_once()


def test_settings_preserve_unknown_fields_and_cancel(app, tmp_path):
    store = GuiConfigStore(tmp_path / "config.json")
    config, payload = store.save({"paths": {"data_dir": str(tmp_path / "data")},
        "monitor": {"poll_interval_seconds": 30}, "streamers": [], "extra": {"keep": True}})
    dialog = Settings(config, payload, "zh-CN")
    dialog.retries.setValue(2)
    dialog.container.setCurrentText("mkv")
    value = dialog.value()
    assert value["recorder"]["max_reconnect_attempts"] == 2
    assert value["media"]["target_container"] == "mkv"
    assert value["extra"] == {"keep": True}
    dialog.reject()
    assert store.load()[0].max_reconnect_attempts == 0


def test_recording_root_and_orphan_scan(app, tmp_path):
    store = GuiConfigStore(tmp_path / "config.json")
    root = tmp_path / "独立 recordings"
    config, _ = store.save({"paths": {"data_dir": str(tmp_path / "data"), "recordings_dir": str(root)},
                            "monitor": {"poll_interval_seconds": 30}, "streamers": []})
    assert config.recording_root == root
    root.mkdir()
    part = root / "orphan.ts.part"
    part.write_bytes(b"unfinished")
    events = SQLiteStore(config.data_dir).recover_startup(config.recordings_dir)
    assert any(e["path"] == str(part) and e["result"] == "NEEDS_REVIEW" for e in events)
    assert part.read_bytes() == b"unfinished"


def test_default_quality_applies_to_existing_streamer(tmp_path, monkeypatch):
    from twitcasting_recorder.application import RecorderService
    from twitcasting_recorder.config import AppConfig
    config = AppConfig(tmp_path, "Asia/Tokyo", 5, (StreamerConfig("sample", True, ()),),
                       default_quality=("720p",))
    session = MagicMock()
    factory = MagicMock(return_value=session)
    monkeypatch.setattr("twitcasting_recorder.application.RecordingSession", factory)
    service = RecorderService(config, ApiCredentials("test", "secret"),
                              api_client=MagicMock(), engine=MagicMock(), segmented=False)
    try:
        service._start_session(config.streamers[0], "broadcast")
        assert factory.call_args.kwargs["quality_preference"] == ("720p",)
    finally:
        service.close()


def test_legacy_configuration_defaults_to_best_quality(tmp_path):
    store = GuiConfigStore(tmp_path / "config.json")
    config, _ = store.save({"paths": {"data_dir": str(tmp_path / "data")},
                            "monitor": {"poll_interval_seconds": 30}, "streamers": []})
    assert config.default_quality == ("best",)


def test_switching_data_directory_preserves_existing_streamers(app, tmp_path):
    store = GuiConfigStore(tmp_path / "config.json")
    first, second = tmp_path / "first", tmp_path / "second"
    store.save({"paths": {"data_dir": str(first)}, "monitor": {"poll_interval_seconds": 30},
                "streamers": [{"screen_id": "first", "enabled": True}]})
    db = SQLiteStore(second)
    db.replace_streamers((StreamerConfig("existing", True, ()),))
    controller = GuiController(store.path)
    controller.load_configuration()
    until(app, lambda: controller.config is not None)
    payload = controller.payload
    payload["paths"]["data_dir"] = str(second)
    config, _ = controller._persist_gui_config(payload)
    assert config.streamers[0].screen_id == "existing"
    assert db.list_streamers()[0]["screen_id"] == "existing"
    controller.close_executor()


def test_scaled_desktop_layout_in_separate_qt_process():
    root = Path(__file__).resolve().parents[1]
    code = """
import runpy
from PySide6.QtWidgets import QApplication
app = QApplication([])
showcase = runpy.run_path('scripts/m5_f_ui_showcase.py')['Showcase']()
from twitcasting_recorder.desktop import DesktopWindow
w = DesktopWindow(showcase)
w.resize(760, 480)
w.show()
app.processEvents()
assert w.devicePixelRatioF() >= 2
assert w.scroll.widget() is not None and w.list.count() == 3
w.resize(1500, 900)
app.processEvents()
assert w.start_btn.isVisible()
assert [w.nav.item(i).data(256) for i in range(w.nav.count())] == ["overview", "streamers", "history", "logs", "settings"]
w._allow_close = True
w.close()
"""
    env = dict(os.environ, QT_SCALE_FACTOR="2", QT_QPA_PLATFORM="offscreen",
               PYTHONPATH=str(root / "src"))
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True, timeout=30)


def test_switch_from_recording_detail_to_idle_detail(app):
    import runpy
    root = Path(__file__).resolve().parents[1]
    showcase = runpy.run_path(str(root / "scripts/m5_f_ui_showcase.py"))["Showcase"]()
    from twitcasting_recorder.desktop import DesktopWindow
    window = DesktopWindow(showcase)
    window.show_detail("sora_demo")
    window.show_detail("mori_demo")
    window.render()
    window.updated(showcase.snap)
    assert window.selected == "mori_demo"
    window._allow_close = True
    window.close()
