"""Capture real CastRec Qt widgets using isolated synthetic presentation data."""
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from twitcasting_recorder.desktop import DesktopWindow, Settings
from twitcasting_recorder.local_m5i_diagnostics import ShowcaseController


def avatar(initials, color):
    image = QPixmap(128, 128)
    image.fill(QColor(color))
    painter = QPainter(image)
    painter.setPen(QColor("white"))
    painter.setFont(QFont("Segoe UI", 36, QFont.Weight.DemiBold))
    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, initials)
    painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


class DemoController(ShowcaseController):
    def profiles(self):
        return {"demo_sora": {"name": "Sora Studio"}, "demo_mori": {"name": "Mori Radio"}}

    def read_history(self):
        self.task_result.emit("history", [
            {"streamer": "demo_sora", "status": "COMPLETED", "modified": "2026-12-18 20:15",
             "path": "C:/Recordings/Sora/session_01/final.mp4", "retries": 0,
             "segments": [{"path": "C:/Recordings/Sora/session_01/segment_001.ts"}]},
            {"streamer": "demo_mori", "status": "COMPLETED", "modified": "2026-12-17 18:40",
             "path": "C:/Recordings/Mori/session_02/final.mkv", "retries": 1,
             "segments": [{"path": "C:/Recordings/Mori/session_02/segment_001.ts"},
                          {"path": "C:/Recordings/Mori/session_02/segment_002.ts"}]}])


def main():
    output = Path(sys.argv[1]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    with tempfile.TemporaryDirectory(prefix="castrec-screens-") as temp:
        controller = DemoController(Path(temp))
        controller.config = replace(controller.config, language="en-US", theme="light",
            data_dir=Path("C:/CastRecDemo/data"), recordings_dir=Path("C:/CastRecDemo/Recordings"))
        controller.payload = {"paths": {"data_dir": "C:/CastRecDemo/data",
                                        "recordings_dir": "C:/CastRecDemo/Recordings"},
                              "monitor": {"poll_interval_seconds": 30}, "streamers": []}
        window = DesktopWindow(controller)
        window.resize(1180, 760)
        window.avatars = {"demo_sora": avatar("SS", "#4877bc"), "demo_mori": avatar("MR", "#548b74")}
        window.show()
        def capture(widget, name):
            from PySide6.QtTest import QTest
            widget.raise_()
            QTest.qWait(600)
            for _ in range(4):
                app.processEvents()
            if not widget.grab().save(str(output / (name + ".png"))):
                raise RuntimeError("Screenshot capture failed")
        snapshot = {"monitoring": True, "free_gib": 100, "active_sessions": [{"status": "RECORDING"}],
            "streamers": {"demo_sora": {"enabled": True, "live_status": "LIVE",
                "recording_seconds": 754, "session": {"status": "RECORDING", "phase": "RECORDING",
                "actual_quality": "720p60", "output_path": "C:/Recordings/Sora/final.mp4"}},
                "demo_mori": {"enabled": True, "live_status": "OFFLINE"}}}
        window.updated(snapshot)
        capture(window, "overview")
        window.show_detail("demo_sora")
        capture(window, "recording-detail")
        def navigate(key):
            item = next(window.nav.item(i) for i in range(window.nav.count())
                        if window.nav.item(i).data(Qt.ItemDataRole.UserRole) == key)
            window.nav.setCurrentItem(item)
            window.navigate(item)
        navigate("streamers")
        capture(window, "streamer-management")
        navigate("history")
        capture(window, "history")
        settings = Settings(controller.config, controller.payload, "en-US", window)
        settings.show()
        capture(settings, "settings")
        settings.close()
        controller.config = replace(controller.config, theme="dark")
        window.loaded(controller.config, controller.payload)
        navigate("overview")
        window.updated(snapshot)
        capture(window, "dark-overview")
        window._allow_close = True
        window.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
