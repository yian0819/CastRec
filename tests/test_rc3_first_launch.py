import os
from dataclasses import fields

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from twitcasting_recorder.desktop import DesktopWindow, Settings
from twitcasting_recorder.gui_controller import GuiConfigStore


@pytest.mark.parametrize("explicit_quality", [False, True])
def test_first_launch_config_matches_saved_config(tmp_path, explicit_quality, monkeypatch):
    payload = {
        "paths": {"data_dir": str(tmp_path / "data"), "recordings_dir": str(tmp_path / "recordings")},
        "monitor": {"poll_interval_seconds": 30},
        "media": {"keep_original_segments": True, "target_container": "mkv"},
        "ui": {"theme": "dark", "language": "en-US"},
        "streamers": [],
    }
    if explicit_quality:
        payload["recorder"] = {"default_quality_preference": ["720p"]}
    store = GuiConfigStore(tmp_path / "config.json")
    monkeypatch.setattr("twitcasting_recorder.gui_controller.default_config_payload", lambda: payload)
    initial, _ = store.load()
    assert not store.path.exists()
    saved, _ = store.save(payload)
    for field in fields(initial):
        assert getattr(initial, field.name) == getattr(saved, field.name), field.name
    assert initial.default_quality == (("720p",) if explicit_quality else ("best",))
    app = QApplication.instance() or QApplication([])
    dialog = Settings(initial, payload, "en-US")
    assert tuple(dialog.quality.currentData()) == initial.default_quality
    assert dialog.container.currentText() == "mkv"
    dialog.close()


def test_settings_dialog_keeps_current_page_selected(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = GuiConfigStore(tmp_path / "config.json")
    store.save({"paths": {"data_dir": str(tmp_path / "data")},
                "monitor": {"poll_interval_seconds": 30}, "streamers": []})
    from twitcasting_recorder.gui_controller import GuiController
    controller = GuiController(store.path)
    window = DesktopWindow(controller)
    window.page = "logs"
    settings_item = next(window.nav.item(i) for i in range(window.nav.count())
                         if window.nav.item(i).data(Qt.ItemDataRole.UserRole) == "settings")
    window.nav.setCurrentItem(settings_item)
    seen = []
    monkeypatch.setattr(window, "settings", lambda: seen.append(window.nav.currentItem().data(Qt.ItemDataRole.UserRole)))
    window.navigate(settings_item)
    assert seen == ["logs"]
    assert window.page == "logs"
    controller.shutdown()
    window.deleteLater()
