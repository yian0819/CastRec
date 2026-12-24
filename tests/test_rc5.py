import json
import logging
import subprocess
import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from test_m5_c3_worker import local_hls
from test_m5_d_recording import synthetic_ts, make_session, wait_for
from twitcasting_recorder.application import RecorderService
from twitcasting_recorder.api_client import LiveResult, LiveStatus
from twitcasting_recorder.config import AppConfig, StreamerConfig
from twitcasting_recorder.diagnostics import make_report
from twitcasting_recorder.engine import RecordingResult, StreamlinkEngine, source_label
from twitcasting_recorder.session import SessionStatus


class EOFEngine:
    def __init__(self, path):
        self.ts = path
        self.calls = 0

    def record_to_file(self, url, prefs, path, stop, on_recording, **kwargs):
        self.calls += 1
        path.write_bytes(self.ts.read_bytes())
        on_recording()
        return RecordingResult(path, path.stat().st_size, 0, "NATURAL_EOF", "hls_high")


@pytest.mark.parametrize("second,expected", [
    ("OFFLINE", "COMPLETED"), ("UNKNOWN", "NEEDS_REVIEW"),
    ("ERROR", "NEEDS_REVIEW"), ("LIVE", "NEEDS_REVIEW"),
    ("REPLACED", "NEEDS_REVIEW")])
def test_budgeted_end(synthetic_ts, tmp_path, second, expected):
    checks = []
    statuses = iter(["LIVE", "UNKNOWN" if second == "OFFLINE" else second, second])
    class API:
        def inspect(self, sid):
            checks.append(time.monotonic())
            state = next(statuses, second)
            if state == "REPLACED":
                return LiveResult(LiveStatus.LIVE, sid, "other", "stub")
            return LiveResult(LiveStatus(state), sid, "first" if state == "LIVE" else None, "stub")

    engine = EOFEngine(synthetic_ts)
    config = AppConfig(tmp_path / "data", "UTC", 30, (StreamerConfig("alpha", True, ("best",)),))
    service = RecorderService(config, None, api_client=API(), engine=engine, segmented=True,
                              logger=logging.getLogger("rc5"))
    try:
        service.start_monitoring()
        wait_for(lambda: service._store.list_history() and any(
            row["broadcast_id"] == "first" and row["status"] == expected
            for row in service._store.list_history()), 23)
        first = next(row for row in service._store.list_history() if row["broadcast_id"] == "first")
        if second == "OFFLINE":
            assert checks[2] - checks[1] >= 1.9
            wait_for(lambda: service._store.pipeline_details(first["session_id"])["segments"][0]["cleanup_state"] == "DELETED")
        details = service._store.pipeline_details(first["session_id"])
        assert details["segments"][0]["cleanup_state"] == ("DELETED" if second == "OFFLINE" else "RETAINED")
        if second != "REPLACED":
            assert engine.calls == 1
    finally:
        service.close()


def test_concurrent_offline_during_remux(synthetic_ts, tmp_path, monkeypatch):
    import twitcasting_recorder.remux as media
    original = media.subprocess.Popen
    barrier = threading.Barrier(3, timeout=12)
    release = threading.Event()
    sessions = []
    observed = []

    def start(args, **kw):
        if "-xerror" in args:
            args = list(args)
            args.insert(args.index("-i"), "-re")
        proc = original(args, **kw)
        if "-xerror" in args:
            observed.append(proc)
            barrier.wait()
            release.wait(8)
        return proc

    monkeypatch.setattr(media.subprocess, "Popen", start)
    for ext in ("mp4", "mkv"):
        session, _ = make_session(tmp_path / ext, EOFEngine(synthetic_ts), 0)
        session.config = replace(session.config, target_container=ext)
        session.output_path = session.output_path.with_suffix("." + ext)
        session.confirm_end = lambda *_: "OFFLINE"
        sessions.append(session)
    for session in sessions:
        session.start()
    try:
        barrier.wait()
        assert all(proc.poll() is None for proc in observed)
        for session in sessions:
            for reason in ("API_OFFLINE", "API_OFFLINE", "BROADCAST_CHANGED", "STREAMER_DISABLED", "MONITOR_STOP"):
                assert not session.stop(0, reason=reason)
                assert not session._media_cancel.is_set()
    finally:
        release.set()
    for session in sessions:
        session._thread.join(25)
        assert session.status == SessionStatus.COMPLETED, session.error
        assert session.output_path.stat().st_size > 0
        assert not session.output_path.with_name("segment_001.ts").exists()
    assert len(set(observed)) == 2


def test_quality_metadata_and_privacy():
    choose = StreamlinkEngine.choose_stream
    streams = {k: object() for k in ("hls_high", "hls_medium", "hls_low", "ws_main")}
    streams["best"] = streams["ws_main"]
    assert choose(streams, ["1080p"]) == "hls_high"
    assert choose(streams, ["480p"]) == "hls_medium"
    assert choose(streams, ["worst"]) == "hls_low"
    streams["hls_high"] = SimpleNamespace(height=720)
    streams["hls_low"] = SimpleNamespace(height=360)
    assert choose(streams, ["1080p"]) == "hls_high"
    assert choose(streams, ["240p"]) == "hls_low"
    assert choose({**streams, "480p60": object()}, ["540p"]) == "480p60"
    assert source_label("https://invalid/?token=test") == "unknown"


def test_missing_configuration_and_average_rate():
    from twitcasting_recorder.desktop import segment_description
    assert make_report(None, {}, "none", "test")["initialized"] is False
    data = {"streams": [{"codec_type": "video", "avg_frame_rate": "30/1", "r_frame_rate": "60/1"}]}
    text = segment_description({"probe": json.dumps(data)}, lambda k:k)
    assert "30.000 fps" in text and "60.000" not in text

def test_activation_startup_shutdown_and_scope(tmp_path):
    from PySide6.QtWidgets import QApplication, QWidget
    from twitcasting_recorder.activation import ActivationServer, endpoint
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window._closing = False
    window.config = None
    server = ActivationServer(window)
    assert endpoint(tmp_path) != endpoint(tmp_path / "other")

    def launch():
        return subprocess.Popen([sys.executable, "-c",
            "import sys; from pathlib import Path; from twitcasting_recorder.activation import request_restore; "
            "print('ready', flush=True); sys.exit(0 if request_restore(Path(sys.argv[1])) else 3)",
            str(tmp_path)], stdout=subprocess.PIPE)

    def wait_reply(proc):
        deadline = time.monotonic() + 8
        while proc.poll() is None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        proc.stdout.close()
        return proc.wait(timeout=1)

    request = launch()
    assert request.stdout.readline().strip() == b"ready"
    time.sleep(.15)
    server.bind(tmp_path)
    assert wait_reply(request) == 0 and server.pending
    window._closing = True
    assert wait_reply(launch()) == 3
    server.close()


def test_tray_while_worker_records(tmp_path, local_hls, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from twitcasting_recorder.desktop import DesktopWindow
    from twitcasting_recorder.gui_controller import GuiController
    from twitcasting_recorder.product_ui import DesktopIntegration
    from twitcasting_recorder.worker_process import ProcessStreamlinkEngine

    app = QApplication.instance() or QApplication([])
    controller = GuiController(tmp_path / "test.json")
    window = DesktopWindow(controller, defer_load=True)
    tray = DesktopIntegration(window, controller)
    monkeypatch.setattr(tray, "can_hide", lambda: True)
    controller._payload = {"ui": {"tray_close": True}}
    window.show()
    session, _ = make_session(tmp_path, ProcessStreamlinkEngine(), 0)
    session._args = (local_hls, *session._args[1:])
    session.start()
    part = tmp_path / "segment_001.ts.part"
    try:
        wait_for(lambda: session.had_recording and part.exists() and part.stat().st_size > 0)
        window.close()
        app.processEvents()
        assert not window.isVisible() and not window._closing
        before = part.stat().st_size
        wait_for(lambda: part.stat().st_size > before)
        tray.restore()
        assert window.isVisible() and session.status == SessionStatus.RECORDING
        monkeypatch.setattr(tray, "can_hide", lambda: False)
        window.close()
        assert window._closing
    finally:
        assert session.stop(30)
        tray.tray.hide()
        window.timer.stop()
        window.deleteLater()
        app.processEvents()
