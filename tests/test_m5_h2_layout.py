import copy
import runpy
from pathlib import Path

from PySide6.QtWidgets import QApplication, QPushButton
from twitcasting_recorder.desktop import DesktopWindow


def test_error_render_keeps_controls_and_updates_check_in_place():
    app = QApplication.instance() or QApplication([])
    root = Path(__file__).resolve().parents[1]
    controller = runpy.run_path(str(root / "scripts/m5_f_ui_showcase.py"))["Showcase"]()
    window = DesktopWindow(controller)
    window.show()
    window.show_detail("sora_demo")
    try:
        snap = copy.deepcopy(controller.snap)
        stream = snap["streamers"]["sora_demo"]
        stream["check"] = {"last_checked_at": "2026-12-19T09:00:00+00:00", "last_result": "LIVE"}
        stream["session"] = {"status": "NEEDS_REVIEW", "phase": "NEEDS_REVIEW",
                             "error": "UNSUPPORTED_FORMAT; stage=packet_write; exit=17"}
        window.updated(snap)
        app.processEvents()
        buttons = [b.text() for b in window.scroll.widget().findChildren(QPushButton)]
        assert all(window.t(key) in buttons for key in ("open_folder", "record_start", "record_stop", "remove"))
        body = window.scroll.widget()
        stream["check"]["last_checked_at"] = "2026-12-19T09:01:00+00:00"
        window.updated(snap)
        assert window.scroll.widget() is body
        assert window.list.currentItem() is not None
        assert window.nav.currentRow() == -1
    finally:
        window._allow_close = True
        window.close()
