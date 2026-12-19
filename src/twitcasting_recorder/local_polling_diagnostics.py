"""Local-only frozen diagnostic. Excluded from the product entry point."""
import argparse
import io
import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit


def run(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-local-test", action="store_true", required=True)
    parser.add_argument("--hls-port", type=int, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if not 1 <= args.hls_port <= 65535:
        raise ValueError("Invalid loopback port")
    root = args.data_dir.resolve()
    root.mkdir(parents=True, exist_ok=False)

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QLabel
    from twitcasting_recorder.api_client import ApiCredentials, RequestBudget, TwitCastingApiClient
    from twitcasting_recorder.application import RecorderService
    from twitcasting_recorder.desktop import DesktopWindow
    from twitcasting_recorder.gui_controller import GuiConfigStore, GuiController

    class Response(io.BytesIO):
        status = 200
        headers = {}

    class MockHttp:
        def __init__(self):
            self.states = {"alpha": False, "bravo": False}
            self.calls = []

        def open(self, request, timeout):
            parts = urlsplit(request.full_url).path.split("/")
            sid = unquote(parts[2])
            state = self.states[sid]
            self.calls.append([sid, str(state), len(parts) > 3])
            if state == "timeout":
                raise URLError(TimeoutError())
            if state in ("401", "429"):
                raise HTTPError(request.full_url, int(state), "local", {}, io.BytesIO(b"{}"))
            data = ({"movie": {"id": "movie-" + sid, "is_live": True}} if len(parts) > 3 else
                    {"user": {"id": sid, "screen_id": sid, "name": sid, "is_live": state}})
            return Response(json.dumps(data).encode())

    api = MockHttp()
    credentials = ApiCredentials("local-test", "local-test")
    client = TwitCastingApiClient(credentials, opener=api, budget=RequestBudget())
    store = GuiConfigStore(root / "config.json")
    store.save({"paths": {"data_dir": str(root / "data"), "recordings_dir": str(root / "録画 space")},
                "monitor": {"poll_interval_seconds": 5}, "media": {"minimum_free_space_gb": .001},
                "ui": {"language": "en-US"}, "streamers": [{"screen_id": "alpha", "enabled": True}]})
    services = []

    def factory(config, creds):
        service = RecorderService(config, creds, api_client=client)
        service._stream_url = lambda _: f"hls://http://127.0.0.1:{args.hls_port}/index.m3u8"
        services.append(service)
        return service

    app = QApplication.instance() or QApplication([])
    controller = GuiController(store.path, service_factory=factory)
    controller._credentials, controller._client = credentials, client
    window = DesktopWindow(controller)
    window.show()
    state = {"step": 0, "checks": [], "started": time.monotonic()}
    timer = QTimer(window)
    timer.setInterval(200)

    def finish(error=None):
        timer.stop()
        state.pop("started", None)
        state["error"] = error
        state["calls"] = api.calls
        (root / "result.json").write_text(json.dumps(state), encoding="utf-8")
        window.close()

    def tick():
        try:
            if time.monotonic() - state["started"] > 120:
                finish("scenario timed out")
                return
            streams = window.snapshot.get("streamers", {})
            alpha = streams.get("alpha", {})
            bravo = streams.get("bravo", {})
            session = alpha.get("session") or {}
            step = state["step"]
            if step == 0 and window.config:
                window.show_detail("alpha")
                window.start()
                state["step"] = 1
            elif step == 1 and alpha.get("live_status") == "OFFLINE":
                assert any("Offline" in w.text() for w in window.findChildren(QLabel))
                state["checks"].append("offline")
                api.states["alpha"] = True
                state["step"] = 2
            elif step == 2 and session.get("status") == "RECORDING":
                state["checks"].append("recording")
                controller.lookup_profile("bravo", add=True)
                state["step"] = 3
            elif step == 3 and bravo.get("live_status") == "OFFLINE":
                if any(p.stat().st_size > 188 * 100 for p in (root / "録画 space").rglob("*.ts.part")):
                    state["checks"].append("new_streamer_and_growing_hls")
                    api.states["alpha"] = False
                    state["step"] = 4
            elif step == 4 and alpha.get("live_status") == "OFFLINE" and session.get("status") == "COMPLETED":
                state["checks"].append("offline_and_finalized")
                state["output_bytes"] = Path(session["output_path"]).stat().st_size
                api.states["alpha"] = "timeout"
                state["step"] = 5
            elif step == 5 and "timed out" in ((alpha.get("check") or {}).get("failure_reason") or ""):
                state["checks"].append("timeout")
                api.states["alpha"] = "429"
                state["step"] = 6
            elif step == 6 and "rate limit" in ((alpha.get("check") or {}).get("failure_reason") or ""):
                state["checks"].append("rate_limit")
                api.states["alpha"] = "401"
                state["step"] = 7
            elif step == 7 and (alpha.get("check") or {}).get("auth_failed"):
                state["checks"].append("auth_failure")
                api.states["alpha"] = False
                services[0].replace_api_client(TwitCastingApiClient(
                    credentials, opener=api, budget=RequestBudget()))
                state["step"] = 8
            elif step == 8 and (alpha.get("check") or {}).get("last_result") == "OFFLINE":
                assert len([c for c in api.calls if c[0] == "bravo"]) >= 3
                assert window.snapshot.get("monitoring") and len(services) == 1
                state["checks"].append("auth_recovered_without_restart")
                finish()
        except Exception as exc:
            finish(type(exc).__name__)

    timer.timeout.connect(tick)
    timer.start()
    return app.exec()
