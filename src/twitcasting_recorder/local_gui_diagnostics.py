"""Explicit local-only GUI integration runner. Normal startup never uses it."""
import argparse
import secrets
import sys
from pathlib import Path

from twitcasting_recorder.api_client import ApiCredentials
from twitcasting_recorder.application import RecorderService
from twitcasting_recorder.local_diagnostics import LocalStatus


def main(argv):
    if argv[:1] == ["--polling-scenario"]:
        from twitcasting_recorder.local_polling_diagnostics import run
        return run(argv[1:])
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-local-test", action="store_true", required=True)
    parser.add_argument("--hls-port", type=int, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--exercise-desktop", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.hls_port <= 65535:
        return 2
    root = args.data_dir.resolve()
    root.mkdir(parents=True, exist_ok=False)
    from PySide6.QtWidgets import QApplication
    from twitcasting_recorder.gui import APP_STYLE, MainWindow
    from twitcasting_recorder.gui_controller import GuiConfigStore, GuiController
    store = GuiConfigStore(root / "config.json")
    store.save({"paths": {"data_dir": str(root / "data")}, "timezone": "Asia/Kuala_Lumpur",
                "monitor": {"poll_interval_seconds": 5},
                "media": {"minimum_free_space_gb": 0.001},
                "ui": {"language": "en-US"},
                "streamers": [{"screen_id": f"local_{n}", "enabled": True,
                               "quality_preference": ["live"]} for n in range(2)]})

    def factory(config, credentials):
        service = RecorderService(config, credentials, api_client=LocalStatus())
        service._stream_url = lambda _: f"hls://http://127.0.0.1:{args.hls_port}/index.m3u8"
        return service

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyleSheet(APP_STYLE)
    controller = GuiController(store.path, service_factory=factory)
    if args.desktop:
        from twitcasting_recorder.desktop import DesktopWindow
        controller._credentials = ApiCredentials("local", secrets.token_hex(32))
        controller._client = LocalStatus()
        window = DesktopWindow(controller)
    else:
        window = MainWindow(controller, credential_provider=lambda: ApiCredentials(
            "local", secrets.token_hex(32)))
    window.show()
    if args.exercise_desktop:
        if not args.desktop:
            raise ValueError("Desktop exercise requires the desktop diagnostic")
        _exercise_desktop(window, controller, args.data_dir)
    return app.exec()


def _exercise_desktop(window, controller, root):
    """Exercise real widgets only in the explicitly gated local diagnostic."""
    import json
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from twitcasting_recorder.desktop import Settings

    state = {"step": 0, "checks": []}
    timer = QTimer(window)
    timer.setInterval(200)

    def settings_accept():
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, Settings):
            dialog.container.setCurrentText("mkv")
            dialog.accept()
        else:
            QTimer.singleShot(100, settings_accept)

    def tick():
        try:
            step = state["step"]
            if step == 0 and window.config:
                window.input.setText("local_extra")
                window.add_btn.click()
                state["step"] = 1
            elif step == 1 and controller.config and len(controller.config.streamers) == 3:
                state["checks"].append("profile_add")
                window.languages.setCurrentIndex(window.languages.findData("ja-JP"))
                state["step"] = 2
            elif step == 2 and controller.config.language == "ja-JP":
                state["checks"].append("japanese_persisted")
                window.languages.setCurrentIndex(window.languages.findData("en-US"))
                state["step"] = 3
            elif step == 3 and controller.config.language == "en-US":
                state["checks"].append("english_persisted")
                state["step"] = 4
                QTimer.singleShot(100, settings_accept)
                window.settings()
            elif step == 4 and controller.config.target_container == "mkv":
                state["checks"].append("settings_saved")
                window.show_detail("local_extra")
                window.start_btn.click()
                state["step"] = 5
                (root / "ui-exercise.json").write_text(json.dumps(state), encoding="utf-8")
            elif step == 5 and (root / "close.marker").exists():
                timer.stop()
                window.close()
        except Exception as exc:
            state["error"] = type(exc).__name__
            (root / "ui-exercise.json").write_text(json.dumps(state), encoding="utf-8")
            timer.stop()
            window.close()
    timer.timeout.connect(tick)
    timer.start()
