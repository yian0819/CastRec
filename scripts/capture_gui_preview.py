"""Capture a local mock-state UI preview; performs no API or media calls."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from twitcasting_recorder.gui import MainWindow
from twitcasting_recorder.gui_controller import GuiController


def main() -> int:
    font_path = Path(r"C:\Windows\Fonts\segoeui.ttf")
    app = QApplication.instance() or QApplication([])
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))
    temporary = Path(tempfile.mkdtemp(prefix="twitcasting-gui-preview-"))
    config_path = temporary / "config.json"
    payload = {
        "timezone": "Asia/Kuala_Lumpur",
        "paths": {"data_dir": r"C:\TwitCastingData"},
        "monitor": {"poll_interval_seconds": 30},
        "media": {"minimum_free_space_gb": 10, "low_disk_action": "STOP_SAFELY"},
        "streamers": [
            {"screen_id": "tokyo_live", "enabled": True, "quality_preference": ["live"]},
            {"screen_id": "sample_offline", "enabled": True, "quality_preference": ["live"]},
            {"screen_id": "unknown_user", "enabled": True, "quality_preference": ["live"]},
        ],
    }
    config_path.write_text(json.dumps(payload), encoding="utf-8")
    app.setFont(QFont("Segoe UI", 10))
    controller = GuiController(config_path)
    window = MainWindow(controller)
    window.resize(1260, 760)
    window.show()
    deadline = time.monotonic() + 3
    while not window._loaded and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    window._snapshot_updated({
        "monitoring": True,
        "streamers": {
            "tokyo_live": {
                "enabled": True, "live_status": "LIVE", "message": "API confirmed LIVE",
                "session": {"status": "RECORDING", "broadcast_id": "demo-001",
                            "output_path": r"C:\TwitCastingData\recordings\tokyo_live\20261216_demo\recording.ts.part",
                            "error": None}, "recording_seconds": 754,
            },
            "sample_offline": {"enabled": True, "live_status": "OFFLINE",
                                "message": "API confirmed OFFLINE", "session": None,
                                "recording_seconds": 0},
            "unknown_user": {"enabled": True, "live_status": "UNKNOWN", "message": "API timeout",
                             "session": None, "recording_seconds": 0},
        },
        "active_sessions": [],
    })
    app.processEvents()
    time.sleep(0.2)
    app.processEvents()
    screenshot_path = Path(__file__).resolve().parents[1] / "docs" / "M4_GUI_SCREENSHOT.png"
    if not window.grab().save(str(screenshot_path)):
        raise RuntimeError("Could not save the GUI preview image")
    print(screenshot_path)
    window._allow_close = True
    window.close()
    controller.close_executor()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
