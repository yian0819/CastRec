"""Local-only frozen GUI acceptance runner; excluded from the product launcher."""
import json
import time
from pathlib import Path


def main(argv):
    if len(argv) != 3 or argv[0] != "--allow-local-test":
        return 2
    port = int(argv[1])
    if not 1 <= port <= 65535:
        return 2
    root = Path(argv[2]).resolve()
    root.mkdir(parents=True, exist_ok=False)
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QPushButton
    from twitcasting_recorder.api_client import ApiCredentials, LiveResult, LiveStatus
    from twitcasting_recorder.application import RecorderService
    from twitcasting_recorder.desktop import DesktopWindow
    from twitcasting_recorder.gui_controller import GuiConfigStore, GuiController

    class LocalApi:
        def inspect(self, sid):
            return LiveResult(LiveStatus.LIVE, sid, "local-broadcast", "Local test")

    store = GuiConfigStore(root / "config.json")
    store.save({"paths": {"data_dir": str(root / "data"), "recordings_dir": str(root / "recordings")},
                "monitor": {"poll_interval_seconds": 5}, "media": {"minimum_free_space_gb": .001},
                "ui": {"language": "en-US"}, "streamers": [
                    {"screen_id": "demo", "enabled": True, "quality_preference": ["best"]}]})
    def factory(config, credentials):
        service = RecorderService(config, credentials, api_client=LocalApi())
        service._stream_url = lambda _: f"hls://http://127.0.0.1:{port}/index.m3u8"
        return service
    app = QApplication([])
    controller = GuiController(store.path, service_factory=factory)
    credentials = ApiCredentials("local", "local")
    controller._credentials = credentials
    controller._client = LocalApi()
    window = DesktopWindow(controller)
    window.show()
    state = {"step": 0, "checks": [], "start": time.monotonic()}
    timer = QTimer(window)
    timer.setInterval(200)
    def click(key):
        next(b for b in window.scroll.widget().findChildren(QPushButton) if b.text() == window.t(key)).click()
    def modal_quality():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QDialog):
            combo = dialog.findChild(QComboBox)
            if combo:
                combo.setCurrentIndex(combo.findText(window.t("quality_worst")))
                dialog.accept()
    def modal_error():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QDialog):
            copy = next(b for b in dialog.findChildren(QPushButton) if b.text() == window.t("copy_error"))
            copy.click()
            assert "secret-test" not in app.clipboard().text()
            dialog.accept()
    def finish(error=None):
        timer.stop()
        state.pop("start", None)
        state["error"] = error
        (root / "result.json").write_text(json.dumps(state), encoding="utf-8")
        window.close()
    def tick():
        try:
            if time.monotonic() - state["start"] > 100:
                finish("timeout")
                return
            stream = window.snapshot.get("streamers", {}).get("demo", {})
            session = stream.get("session") or {}
            step = state["step"]
            if step == 0 and window.config:
                window.show_detail("demo")
                controller.start_monitoring(credentials)
                state["step"] = 1
            elif step == 1 and session.get("status") == "RECORDING":
                click("record_stop")
                state["step"] = 2
            elif step == 2 and session.get("status") == "COMPLETED":
                state["checks"].append("first_completed")
                QTimer.singleShot(100, modal_quality)
                window.quality()
                state["step"] = 3
            elif step == 3 and controller.config.streamers[0].quality_preference == ("worst",):
                click("record_start")
                state["step"] = 4
            elif step == 4 and session.get("status") == "RECORDING":
                click("record_stop")
                state["step"] = 5
            elif step == 5 and session.get("status") == "COMPLETED":
                state["checks"].append("second_completed")
                QTimer.singleShot(100, modal_error)
                window.error("test", "access_token=secret-test")
                state["checks"].append("redacted_copy")
                state["step"] = 6
                controller.stop_monitoring()
            elif step == 6 and not window.snapshot.get("monitoring"):
                finish()
        except Exception as exc:
            finish(type(exc).__name__)
    timer.timeout.connect(tick)
    timer.start()
    return app.exec()
