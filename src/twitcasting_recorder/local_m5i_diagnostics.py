"""Local-only frozen Qt presentation checks. Never imported by the product launcher."""
from dataclasses import replace
from pathlib import Path
import json

from PySide6.QtCore import QObject, Signal, QTimer
from PySide6.QtWidgets import QApplication

from twitcasting_recorder.config import AppConfig, StreamerConfig
from twitcasting_recorder.desktop import Authentication, DesktopWindow, Settings
from twitcasting_recorder.product_ui import FirstRun


class ShowcaseController(QObject):
    config_ready = Signal(object, object)
    snapshot_ready = Signal(object)
    task_result = Signal(str, object)
    task_error = Signal(str, str)

    def __init__(self, root):
        super().__init__()
        self.config = AppConfig(root / "data", "UTC", 30, (
            StreamerConfig("demo_sora", True, ("best",)),
            StreamerConfig("demo_mori", True, ("720p",)),
        ))
        self.payload = {"paths": {"data_dir": str(root / "data")},
                        "monitor": {"poll_interval_seconds": 30}, "streamers": []}
        self.auth_info = {"mode": "token", "account": "Demo account", "expiry": None}
        self.current_service = None

    def profiles(self):
        return {"demo_sora": {"name": "Sora / 空"}, "demo_mori": {"name": "Mori / 森"}}

    def load_configuration(self):
        self.config_ready.emit(self.config, self.payload)
        self.request_snapshot()

    def request_snapshot(self):
        pass

    def refresh_missing_profiles(self):
        pass

    def read_history(self):
        self.task_result.emit("history", [{"streamer": "demo_sora", "status": "COMPLETED",
            "modified": "2026-12-19 12:00", "path": "C:/Demo/final.mp4", "retries": 1,
            "segments": [{"path": "C:/Demo/segment_001.ts"}, {"path": "C:/Demo/segment_002.ts"}]}])

    def diagnostics(self):
        self.task_result.emit("diagnostics", {"version": "M5-I", "os": "Windows 11",
            "tools": {"ffmpeg": True, "ffprobe": True}, "active_session_count": 1,
            "free_bytes": 100 * 1024**3, "api_rate_remaining": 50,
            "logs": [{"time": "2026-12-19T12:00:00", "severity": "WARNING", "code": "TCR_NETWORK"}]})

    def shutdown(self):
        self.task_result.emit("shutdown", True)


def main(argv):
    if len(argv) == 4 and argv[:2] == ["--allow-local-test", "--close-recording"]:
        return close_recording(int(argv[2]), Path(argv[3]).resolve())
    if len(argv) != 2 or argv[0] != "--allow-local-test":
        return 2
    root = Path(argv[1]).resolve()
    root.mkdir(parents=True, exist_ok=False)
    app = QApplication([])
    controller = ShowcaseController(root)
    window = DesktopWindow(controller)
    window.show()

    def save(widget, name):
        app.processEvents()
        app.processEvents()
        if not widget.grab().save(str(root / (name + ".png"))):
            raise RuntimeError("Screenshot failed")

    snapshot = {"monitoring": True, "free_gib": 100, "active_sessions": [{"status": "RECORDING"}],
        "streamers": {"demo_sora": {"enabled": True, "live_status": "LIVE",
            "recording_seconds": 754, "session": {"status": "RECORDING", "phase": "RECORDING",
            "actual_quality": "720p60", "output_path": "C:/Demo/final.mp4"}},
            "demo_mori": {"enabled": True, "live_status": "OFFLINE"}}}
    for language, theme in (("zh-CN", "light"), ("ja-JP", "dark"), ("en-US", "light")):
        controller.config = replace(controller.config, language=language, theme=theme)
        window.loaded(controller.config, controller.payload)
        window.page, window.selected = "overview", None
        window._signature = None
        window.updated(snapshot)
        window.resize(1180, 760)
        save(window, language + "-" + theme + "-overview")
        window.show_detail("demo_sora")
        save(window, language + "-active-detail")
        if language == "en-US":
            guide = FirstRun(window)
            guide.show()
            save(guide, "first-run")
            guide.close()
            settings = Settings(controller.config, controller.payload, language, window)
            settings.show()
            save(settings, "settings")
            advanced = next(w for w in settings.findChildren(__import__("PySide6.QtWidgets", fromlist=["QToolButton"]).QToolButton)
                            if w.text() == window.t("advanced"))
            advanced.click()
            save(settings, "advanced-settings")
            settings.close()
            auth = Authentication(language, controller.auth_info, window)
            auth.show()
            save(auth, "authentication")
            auth.close()
            controller.read_history()
            window.page = "history"
            window._signature = None
            window.render()
            save(window, "history")
            window.page = "logs"
            controller.diagnostics()
            save(window, "diagnostics")
            def capture_error():
                dialog = app.activeModalWidget()
                if dialog:
                    save(dialog, "error-dialog")
                    dialog.accept()
            QTimer.singleShot(100, capture_error)
            window.error("record_control", "TCR_WORKER: Local synthetic worker stopped unexpectedly")
            window.resize(800, 520)
            window._signature = None
            window.render()
            save(window, "compact-window")
    window._allow_close = True
    window.close()
    (root / "result.json").write_text(json.dumps({"status": "passed", "mode": "synthetic UI"}), encoding="utf-8")
    return 0


def close_recording(port, root):
    """Exercise the real GUI shutdown path against loopback media and a fake API."""
    import time
    from twitcasting_recorder.api_client import ApiCredentials, LiveResult, LiveStatus
    from twitcasting_recorder.application import RecorderService
    from twitcasting_recorder.gui_controller import GuiConfigStore, GuiController
    from twitcasting_recorder.persistence import SQLiteStore
    if not 1 <= port <= 65535:
        return 2
    root.mkdir(parents=True, exist_ok=False)
    store = GuiConfigStore(root / "config.json")
    store.save({"paths": {"data_dir": str(root / "data"), "recordings_dir": str(root / "recordings")},
                "monitor": {"poll_interval_seconds": 5}, "media": {"minimum_free_space_gb": .001},
                "ui": {"language": "en-US"}, "streamers": [
                    {"screen_id": sid, "enabled": True} for sid in ("local_one", "local_two")]})

    class LocalApi:
        def inspect(self, sid):
            return LiveResult(LiveStatus.LIVE, sid, "synthetic-" + sid, "Local test")

    def factory(config, credentials):
        service = RecorderService(config, credentials, api_client=LocalApi())
        service._stream_url = lambda _: f"hls://http://127.0.0.1:{port}/index.m3u8"
        return service

    app = QApplication([])
    controller = GuiController(store.path, service_factory=factory)
    credentials = ApiCredentials("local", "local")
    controller._credentials = credentials
    controller._client = LocalApi()
    controller.refresh_missing_profiles = lambda: None
    window = DesktopWindow(controller)
    window.show()
    state = {"started": False, "closed_while_recording": False}
    start = time.monotonic()
    timer = QTimer(window)
    timer.setInterval(250)

    def tick():
        if time.monotonic() - start > 60:
            timer.stop()
            window.close()
            return
        if window.config and not state["started"]:
            state["started"] = True
            controller.start_monitoring(credentials)
        active = window.snapshot.get("active_sessions", [])
        if len(active) == 2 and all(s.get("status") == "RECORDING" for s in active):
            if all(any(p.stat().st_size > 18800 for p in Path(s["output_path"]).parent.glob("*.ts.part"))
                   for s in active):
                state["closed_while_recording"] = True
                timer.stop()
                window.close()

    timer.timeout.connect(tick)
    timer.start()
    app.exec()
    rows = SQLiteStore(root / "data").list_history()
    state["statuses"] = [r["status"] for r in rows]
    (root / "result.json").write_text(json.dumps(state), encoding="utf-8")
    return int(not state["closed_while_recording"] or len(rows) != 2
               or any(r["status"] != "COMPLETED" for r in rows))
