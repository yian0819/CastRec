"""Render the actual desktop widgets with synthetic data, without network access.

Usage: python scripts/m5_f_ui_showcase.py NEW_OUTPUT_DIRECTORY
"""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QObject, Signal, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from twitcasting_recorder.config import AppConfig, StreamerConfig
from twitcasting_recorder.desktop import Authentication, DesktopWindow, Settings


def portrait(color, text):
    pix = QPixmap(96, 96)
    pix.fill(QColor(color))
    painter = QPainter(pix)
    painter.setPen(QColor("white"))
    painter.setFont(QFont("Segoe UI", 32, QFont.Weight.DemiBold))
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pix.save(buf, "PNG")
    return bytes(buf.data())


class Showcase(QObject):
    config_ready = Signal(object, object)
    snapshot_ready = Signal(object)
    task_result = Signal(str, object)
    task_error = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.config = AppConfig(Path("C:/Recordings"), "Asia/Tokyo", 30,
            tuple(StreamerConfig(s, True, ("best",)) for s in ("sora_demo", "mori_demo", "hana_demo")))
        self.payload = {"paths": {"data_dir": "C:/Recordings"}, "monitor": {"poll_interval_seconds": 30},
                        "streamers": []}
        self.auth_info = {"mode": "token", "account": "Demo account", "expiry": None}
        self.pics = {s: portrait(c, t) for s, c, t in (
            ("sora_demo", "#4979bc", "S"), ("mori_demo", "#489982", "M"), ("hana_demo", "#a56ab1", "H"))}
        self.data = {s: {"name": name, "image_url": "demo"} for s, name in
                     zip(self.pics, ("空そら", "森の音", "花の部屋"))}
        self.snap = {"monitoring": True, "free_gib": 128.4, "active_sessions": [{}], "streamers": {
            "sora_demo": {"enabled": True, "live_status": "LIVE", "recording_seconds": 754,
                          "session": {"status": "RECORDING", "output_path": "C:/Recordings/sora_demo/recording.mp4"}},
            "mori_demo": {"enabled": True, "live_status": "OFFLINE"},
            "hana_demo": {"enabled": True, "live_status": "UNKNOWN"}}}

    def load_configuration(self):
        self.config_ready.emit(self.config, self.payload)
        self.snapshot_ready.emit(self.snap)

    def profiles(self):
        return self.data

    def avatar(self, sid, url):
        self.task_result.emit("avatar", (sid, self.pics[sid]))

    def request_snapshot(self):
        pass

    def refresh_missing_profiles(self):
        pass

    def read_history(self):
        self.task_result.emit("history", [{"streamer": "sora_demo", "status": "COMPLETED",
            "modified": "2026-12-18 14:32", "path": "C:/Recordings/sora_demo/recording.mp4",
            "segments": [{"path": "C:/Recordings/sora_demo/segment_01.ts"},
                         {"path": "C:/Recordings/sora_demo/segment_02.ts"}]}])

    def set_language(self, code):
        pass


def main():
    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=False)
    app = QApplication.instance() or QApplication([])
    controller = Showcase()
    window = DesktopWindow(controller)
    window.show()
    def save(widget, name):
        app.processEvents()
        app.processEvents()
        if not widget.grab().save(str(output / (name + ".png"))):
            raise RuntimeError("Screenshot failed")
    save(window, "overview-zh-CN")
    window.show_detail("sora_demo")
    save(window, "detail-zh-CN")
    controller.read_history()
    window.page = "history"
    window.selected = None
    window._signature = None
    window.render()
    save(window, "history-zh-CN")
    settings = Settings(controller.config, controller.payload, "zh-CN", window)
    settings.show()
    save(settings, "settings-zh-CN")
    settings.hide()
    auth = Authentication("zh-CN", controller.auth_info, window)
    auth.show()
    save(auth, "authentication-zh-CN")
    auth.hide()
    for lang in ("ja-JP", "en-US"):
        window.language = lang
        window.page = "overview"
        window.retranslate()
        save(window, "overview-" + lang)
    window._allow_close = True
    window.close()


if __name__ == "__main__":
    main()
