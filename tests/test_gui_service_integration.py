"""PySide6-to-RecorderService integration against loopback synthetic HLS only."""

import functools
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from twitcasting_recorder.api_client import ApiCredentials, LiveResult, LiveStatus
from twitcasting_recorder.application import RecorderService
from twitcasting_recorder.gui import MainWindow
from twitcasting_recorder.gui_controller import GuiController


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def wait_for_hls(source_dir, generator):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if generator.poll() is not None:
            raise AssertionError("Synthetic HLS generator exited early")
        if (source_dir / "index.m3u8").exists() and len(list(source_dir.glob("*.ts"))) >= 2:
            return
        time.sleep(0.1)
    raise AssertionError("Synthetic HLS source was not ready")


def spin_until(app, predicate, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.05)
    app.processEvents()
    return predicate()


@pytest.mark.skipif(os.name != "nt", reason="M4 Windows desktop integration smoke test")
def test_gui_controller_records_mock_live_and_safe_close_finalizes_hls():
    app = QApplication.instance() or QApplication([])
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("FFmpeg and FFprobe are required")

    with tempfile.TemporaryDirectory(prefix="twitcasting-m4-gui-hls-") as temporary:
        root = Path(temporary)
        source_dir = root / "hls"
        source_dir.mkdir()
        stderr_file = (root / "ffmpeg.stderr").open("wb")
        generator = subprocess.Popen(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-re",
             "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10",
             "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=44100",
             "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
             "-g", "10", "-c:a", "aac", "-f", "hls", "-hls_time", "1",
             "-hls_list_size", "6", "-hls_flags", "delete_segments+append_list",
             "-hls_segment_filename", str(source_dir / "segment_%03d.ts"),
             str(source_dir / "index.m3u8")],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr_file,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        server = None
        window = None
        controller = None
        try:
            wait_for_hls(source_dir, generator)
            handler = functools.partial(QuietHandler, directory=str(source_dir))
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            source_url = f"hls://http://127.0.0.1:{server.server_port}/index.m3u8"

            config_path = root / "config.json"
            config_path.write_text(json.dumps({
                "timezone": "Asia/Kuala_Lumpur",
                "paths": {"data_dir": str(root / "data")},
                "monitor": {"poll_interval_seconds": 5},
                "media": {"minimum_free_space_gb": 1, "low_disk_action": "STOP_SAFELY",
                          "keep_original_segments": True},
                "streamers": [{"screen_id": "synthetic", "enabled": True,
                               "quality_preference": ["live"]}],
            }), encoding="utf-8")

            class MockApi:
                def inspect(self, screen_id):
                    return LiveResult(LiveStatus.LIVE, screen_id, "synthetic-movie", "mock LIVE")

            services = []

            def service_factory(config, credentials):
                service = RecorderService(config, credentials, api_client=MockApi(),
                                          logger=logging.getLogger("test.gui.service.integration"))
                service._stream_url = lambda _screen_id: source_url
                services.append(service)
                return service

            controller = GuiController(config_path, service_factory=service_factory)
            window = MainWindow(controller, credential_provider=lambda: ApiCredentials("mock-id", "mock-secret"))
            window.show()
            assert spin_until(app, lambda: window._loaded)
            window._start_monitoring()
            assert spin_until(app, lambda: window.table.rowCount() == 1 and
                              window.table.item(0, 3).text() == "RECORDING")
            final_path = Path(window.table.item(0, 5).text())
            temporary_output = final_path.parent / "segment_001.ts.part"
            assert spin_until(app, lambda: temporary_output.is_file() and
                              temporary_output.stat().st_size >= 188 * 100)

            window.close()  # Close requests service shutdown; it does not force-close the session.
            assert spin_until(app, lambda: not window.isVisible())
            service = services[0]
            assert service.snapshot()["streamers"]["synthetic"]["session"]["status"] == "COMPLETED"
            final_path = Path(service.snapshot()["streamers"]["synthetic"]["session"]["output_path"])
            assert final_path.is_file()
            assert final_path.stat().st_size > 0
            source = final_path.parent / "segment_001.ts"
            assert source.is_file() and source.stat().st_size % 188 == 0
            assert not temporary_output.exists()
            checked = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                                      "format=format_name,duration:stream=codec_type", "-of", "json",
                                      str(final_path)], capture_output=True, text=True, timeout=20, check=False)
            assert checked.returncode == 0, checked.stderr
            payload = json.loads(checked.stdout)
            assert "mp4" in payload["format"]["format_name"]
            assert float(payload["format"]["duration"]) > 0
        finally:
            if window is not None and window.isVisible():
                window.close()
                if controller:
                    controller.close_executor()
            if server is not None:
                server.shutdown()
                server.server_close()
            if generator.poll() is None:
                generator.terminate()
                try:
                    generator.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    generator.kill()
                    generator.wait(timeout=5)
            stderr_file.close()
