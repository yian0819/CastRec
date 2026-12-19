"""Frozen-test-only visual state exercise. Excluded from the product entry."""
import copy
import sys
from pathlib import Path


def main(argv):
    if len(argv) != 2 or argv[0] != "--allow-local-test":
        return 2
    from PySide6.QtCore import QObject, Signal, QCoreApplication, QEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton
    from twitcasting_recorder.config import AppConfig, StreamerConfig
    from twitcasting_recorder.desktop import DesktopWindow

    output = Path(argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=False)

    class Controller(QObject):
        config_ready = Signal(object, object)
        snapshot_ready = Signal(object)
        task_result = Signal(str, object)
        task_error = Signal(str, str)
        auth_info = {"mode": "token", "expiry": None}
        payload = {}
        config = AppConfig(output / "data", "Asia/Tokyo", 30,
                           (StreamerConfig("demo_streamer", True, ()),))

        def profiles(self):
            return {"demo_streamer": {"name": "配信者 Demo"}}

        def load_configuration(self):
            self.config_ready.emit(self.config, self.payload)

        def request_snapshot(self):
            pass

        def refresh_missing_profiles(self):
            pass

        def read_history(self):
            pass

    app = QApplication([])
    controller = Controller()
    window = DesktopWindow(controller)
    window.show()
    window.show_detail("demo_streamer")
    states = [
        ("idle", False, "UNKNOWN", None), ("monitoring", True, "UNKNOWN", None),
        ("offline", True, "OFFLINE", None), ("live", True, "LIVE", None),
        ("connecting", True, "LIVE", {"status": "STARTING", "phase": "CONNECTING"}),
        ("recording", True, "LIVE", {"status": "RECORDING", "phase": "RECORDING"}),
        ("failed", True, "LIVE", {"status": "NEEDS_REVIEW", "phase": "NEEDS_REVIEW",
            "error": "UNSUPPORTED_FORMAT; stage=packet_write; exit=17"}),
        ("waiting", True, "LIVE", {"status": "RECONNECTING", "phase": "WAITING", "retry_number": 1}),
        ("reconnecting", True, "LIVE", {"status": "STARTING", "phase": "RECONNECTING"}),
        ("processing", True, "LIVE", {"status": "FINALIZING", "phase": "MEDIA_PROCESSING"}),
        ("completed", True, "OFFLINE", {"status": "COMPLETED", "phase": "COMPLETED"}),
        ("stopped", False, "UNKNOWN", None),
    ]
    count = 0
    for language in ("zh-CN", "ja-JP", "en-US"):
        window.language = language
        window.retranslate()
        for width, height in ((1180, 760), (800, 520), (1500, 900)):
            window.resize(width, height)
            QTest.qWait(200)
            for name, monitoring, live, session in states:
                window.updated({"monitoring": monitoring, "active_sessions": [],
                    "streamers": {"demo_streamer": {"enabled": True, "live_status": live,
                        "session": copy.deepcopy(session), "check": {
                            "last_result": live, "last_checked_at": "2026-12-19T09:15:23+00:00"}}}})
                app.processEvents()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                buttons = [b.text() for b in window.scroll.widget().findChildren(QPushButton)]
                assert all(window.t(k) in buttons for k in ("open_folder", "record_start", "record_stop", "remove"))
                assert window.list.currentItem() is not None and window.nav.currentRow() == -1
                if (width, height) == (1180, 760) and name in ("idle", "recording", "failed", "waiting"):
                    window.scroll.verticalScrollBar().setValue(0)
                    QTest.qWait(200)
                    window.scroll.verticalScrollBar().setValue(0)
                    assert window.grab().save(str(output / f"{language}-{name}.png"))
                count += 1
    window._allow_close = True
    window.close()
    (output / "result.txt").write_text(f"{count} frozen Qt state combinations passed\n", encoding="utf-8")
    return 0
