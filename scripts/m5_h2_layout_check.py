"""Render real Qt widgets with synthetic state transitions, without network I/O."""
import argparse
import copy
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QPushButton
from twitcasting_recorder.desktop import DesktopWindow


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--before", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    app = QApplication.instance() or QApplication([])
    controller = runpy.run_path(str(ROOT / "scripts/m5_f_ui_showcase.py"))["Showcase"]()
    window = DesktopWindow(controller)
    window.show()
    window.show_detail("sora_demo")
    app.processEvents()
    window.grab().save(str(args.output / "idle.png"))
    if args.before:
        snap = copy.deepcopy(controller.snap)
        snap["monitoring"] = True
        snap["streamers"]["sora_demo"]["check"] = {
            "last_checked_at": "2026-12-19T09:15:23+00:00",
            "last_success_at": "2026-12-19T09:15:23+00:00", "last_result": "LIVE"}
        snap["streamers"]["sora_demo"]["session"] = {
            "status": "NEEDS_REVIEW", "phase": "NEEDS_REVIEW",
            "error": "UNSUPPORTED_FORMAT; stage=packet_write; exception=UnsupportedMediaFormatError; exit=17",
            "output_path": "C:/Recordings/" + "long-folder-" * 12 + "/segment_001.ts.part"}
        try:
            window.updated(snap)
        except Exception as exc:
            print("pre-fix render exception:", type(exc).__name__, str(exc))
        app.processEvents()
        window.grab().save(str(args.output / "monitoring-error.png"))
        print("before scroll:", window.scroll.viewport().size(), window.scroll.widget().size(),
              "minimum hint:", window.scroll.widget().minimumSizeHint())
    else:
        states = [
            ("idle", False, "UNKNOWN", None),
            ("monitoring", True, "UNKNOWN", None),
            ("offline", True, "OFFLINE", None),
            ("live", True, "LIVE", None),
            ("connecting", True, "LIVE", {"status": "STARTING", "phase": "CONNECTING"}),
            ("recording", True, "LIVE", {"status": "RECORDING", "phase": "RECORDING"}),
            ("failed", True, "LIVE", {"status": "NEEDS_REVIEW", "phase": "NEEDS_REVIEW",
                "error": "UNSUPPORTED_FORMAT; stage=packet_write; exception=UnsupportedMediaFormatError; exit=17"}),
            ("waiting", True, "LIVE", {"status": "RECONNECTING", "phase": "WAITING", "retry_number": 1}),
            ("reconnecting", True, "LIVE", {"status": "STARTING", "phase": "RECONNECTING", "retry_number": 1}),
            ("processing", True, "LIVE", {"status": "FINALIZING", "phase": "MEDIA_PROCESSING"}),
            ("completed", True, "OFFLINE", {"status": "COMPLETED", "phase": "COMPLETED"}),
            ("stopped", False, "UNKNOWN", None),
        ]
        for language in ("zh-CN", "ja-JP", "en-US"):
            window.language = language
            window.retranslate()
            for width, height in ((1180, 760), (800, 520), (1500, 900)):
                window.resize(width, height)
                for name, monitoring, live, session in states:
                    snap = copy.deepcopy(controller.snap)
                    snap["monitoring"] = monitoring
                    snap["active_sessions"] = [session] if session and session["status"] == "RECORDING" else []
                    snap["streamers"]["sora_demo"] = {
                        "enabled": True, "live_status": live, "recording_seconds": 42,
                        "check": {"last_checked_at": "2026-12-19T09:15:23+00:00",
                                  "last_success_at": "2026-12-19T09:15:23+00:00", "last_result": live},
                        "session": session}
                    window.updated(snap)
                    app.processEvents()
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    buttons = [b.text() for b in window.scroll.widget().findChildren(QPushButton)]
                    for key in ("open_folder", "record_start", "record_stop", "remove"):
                        assert window.t(key) in buttons, (language, name, key)
                    assert window.selected == "sora_demo" and window.list.currentItem() is not None
                    assert window.scroll.widgetResizable()
                    if (width, height) == (1180, 760) and name in ("idle", "recording", "failed", "waiting"):
                        window.scroll.verticalScrollBar().setValue(0)
                        app.processEvents()
                        assert window.grab().save(str(args.output / f"{language}-{name}.png"))
        print("Qt layout transitions passed:", len(states) * 3 * 3)
    window._allow_close = True
    window.close()


if __name__ == "__main__":
    main()
