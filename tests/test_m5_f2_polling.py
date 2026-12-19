"""Production desktop/service polling with offline HTTP fixtures and local HLS."""
import io
import json
import os
import threading
import time
import pytest
from dataclasses import replace
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from twitcasting_recorder.api_client import ApiCredentials, RequestBudget, TwitCastingApiClient
from twitcasting_recorder.application import RecorderService
from twitcasting_recorder.desktop import DesktopWindow, live_state, quality_choice
from twitcasting_recorder.gui_controller import GuiConfigStore, GuiController
from twitcasting_recorder.i18n import translate
from twitcasting_recorder.engine import StreamlinkEngine
from twitcasting_recorder.file_manager import prepare_local_path, streamer_directory
from test_m5_c3_worker import local_hls


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    return QApplication.instance() or QApplication([])


class Response(io.BytesIO):
    status = 200
    headers = {}


class LocalApi:
    """Feed the real API parser without any network access."""
    def __init__(self):
        self.states = {"alpha": False, "bravo": False}
        self.calls = []
        self.lock = threading.Lock()

    def open(self, request, timeout):
        parts = urlsplit(request.full_url).path.split("/")
        sid = unquote(parts[2])
        with self.lock:
            self.calls.append((sid, len(parts) > 3))
            state = self.states[sid]
        if state == "timeout":
            raise URLError(TimeoutError())
        if state in ("401", "429"):
            raise HTTPError(request.full_url, int(state), "test", {}, io.BytesIO(b"{}"))
        if len(parts) > 3:
            data = {"movie": {"id": "movie-" + sid, "is_live": True}}
        else:
            data = {"user": {"id": sid, "screen_id": sid, "name": sid, "is_live": state}}
        return Response(json.dumps(data).encode())


def spin(app, predicate, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return
        time.sleep(.025)
    raise AssertionError("condition timed out")


def test_quality_fallback_and_legacy_choices():
    streams = dict.fromkeys(("360p", "720p60", "1080p", "best", "worst"))
    assert StreamlinkEngine.choose_stream(streams, ("720p",)) == "720p60"
    assert StreamlinkEngine.choose_stream(streams, ("480p",)) == "360p"
    assert StreamlinkEngine.choose_stream(streams, ("240p",)) == "360p"
    assert StreamlinkEngine.choose_stream(streams, ("best",)) == "1080p"
    assert StreamlinkEngine.choose_stream(streams, ("worst",)) == "360p"
    t = lambda key, **kw: translate("en-US", key, **kw)
    assert quality_choice(t, ("high", "live"), inherit=True).currentData() == ("high", "live")
    assert quality_choice(t, (), inherit=True).currentData() == ()


def test_directory_uses_recording_layout_and_preserves_files(tmp_path):
    root = tmp_path / "録画 中文 space"
    target = streamer_directory(tmp_path / "data", "c:alpha", root)
    assert prepare_local_path(target, create_directory=True) == target.resolve()
    assert target.is_dir()
    marker = target / "existing.ts"
    marker.write_bytes(b"keep")
    assert prepare_local_path(target, create_directory=True).is_dir()
    assert marker.read_bytes() == b"keep"
    try:
        prepare_local_path(marker / "invalid", create_directory=True)
    except OSError:
        pass
    else:
        raise AssertionError("a file cannot be used as a directory")


def test_continuous_desktop_polling_real_hls(local_hls, tmp_path):
    app = QApplication.instance() or QApplication([])
    store = GuiConfigStore(tmp_path / "config.json")
    store.save({"paths": {"data_dir": str(tmp_path / "data"), "recordings_dir": str(tmp_path / "録画 space")},
                "monitor": {"poll_interval_seconds": 5}, "media": {"minimum_free_space_gb": .001},
                "streamers": [{"screen_id": "alpha", "enabled": True}], "ui": {"language": "en-US"}})
    api = LocalApi()
    credentials = ApiCredentials("test", "test")
    client = TwitCastingApiClient(credentials, opener=api, budget=RequestBudget())
    services = []

    def factory(config, creds):
        # Shorten only the test clock; the production scheduler and HTTP parser are unchanged.
        service = RecorderService(replace(config, poll_interval_seconds=.2), creds, api_client=client)
        service._stream_url = lambda _: local_hls
        services.append(service)
        return service

    controller = GuiController(store.path, service_factory=factory)
    controller._credentials, controller._client = credentials, client
    window = DesktopWindow(controller)
    window.show()
    try:
        spin(app, lambda: window.config is not None)
        window.start()
        def state(sid):
            return window.snapshot.get("streamers", {}).get(sid, {})
        spin(app, lambda: state("alpha").get("live_status") == "OFFLINE")
        api.states["alpha"] = True
        spin(app, lambda: (state("alpha").get("session") or {}).get("status") == "RECORDING")
        spin(app, lambda: any(p.stat().st_size > 188 * 100 for p in (tmp_path / "録画 space").rglob("*.ts.part")))
        controller.lookup_profile("bravo", add=True)
        spin(app, lambda: state("bravo").get("live_status") == "OFFLINE")
        api.states["alpha"] = False
        spin(app, lambda: state("alpha").get("live_status") == "OFFLINE")
        spin(app, lambda: (state("alpha").get("session") or {}).get("status") == "COMPLETED")
        spin(app, lambda: len([c for c in api.calls if c == ("bravo", False)]) >= 3)
        api.states["alpha"] = "timeout"
        spin(app, lambda: (state("alpha").get("check") or {}).get("last_result") == "UNKNOWN")
        check = state("alpha")["check"]
        assert check["last_confirmed_status"] == "OFFLINE" and check["last_success_at"]
        assert live_state(window.snapshot, state("alpha")) in ("detection_failed", "checking")
        api.states["alpha"] = "429"
        spin(app, lambda: "rate limit" in ((state("alpha").get("check") or {}).get("failure_reason") or ""))
        api.states["alpha"] = "401"
        spin(app, lambda: (state("alpha").get("check") or {}).get("auth_failed"), timeout=25)
        assert services[0].snapshot()["monitoring"]
        assert len(services) == 1
        assert any(not current for _, current in api.calls)
        assert services[0].snapshot()["streamers"]["alpha"]["session"]["status"] == "COMPLETED"
        api.states["alpha"] = False
        recovered = TwitCastingApiClient(credentials, opener=api, budget=RequestBudget())
        services[0].replace_api_client(recovered)
        spin(app, lambda: (state("alpha").get("check") or {}).get("last_result") == "OFFLINE")
        assert services[0].snapshot()["monitoring"] and len(services) == 1
    finally:
        window.close()
        spin(app, lambda: not window.isVisible(), timeout=40)
