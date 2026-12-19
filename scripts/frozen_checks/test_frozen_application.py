"""End-to-end test of the delivered CLI and workers on loopback synthetic HLS."""
import functools
import json
import os
import shutil
import sqlite3
import subprocess
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from test_m5_c3_worker import local_hls
from twitcasting_recorder.remux import probe_media


def assert_exclusive_read(path):
    """Confirm no other process still holds this test output open on Windows."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise OSError(ctypes.get_last_error(), "Output still locked or inaccessible", str(path))
    kernel.CloseHandle(handle)


def test_frozen_service_reconnect_remux_and_stop(local_hls, tmp_path):
    cli = Path(os.environ["TCR_TEST_DELIVERY_CLI"])
    data = tmp_path / "中文 space recordings"
    blocked = threading.Event()

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if blocked.is_set() and self.path.endswith(".m3u8"):
                self.send_error(503)
            else:
                super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(tmp_path / "hls")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg
    env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32") + os.pathsep + str(Path(ffmpeg).parent)
    database = data / "database" / "recorder.sqlite3"

    def rows(query):
        if not database.exists():
            return []
        try:
            with sqlite3.connect(database, timeout=1) as db:
                db.row_factory = sqlite3.Row
                return [dict(r) for r in db.execute(query)]
        except sqlite3.Error:
            return []

    def wait(predicate, process, seconds=90):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if predicate():
                return
            assert process.poll() is None, f"Frozen service exited: {process.returncode}"
            time.sleep(.1)
        raise AssertionError("Frozen service condition timed out")

    process = subprocess.Popen(
        [str(cli), "diagnose-local", "--allow-local-test", "--hls-port", str(server.server_port),
         "--data-dir", str(data), "--streamers", "2"],
        cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        def first_segments_growing():
            segments = rows("SELECT path FROM segments WHERE number=1")
            return len(segments) == 2 and all(
                (p := Path(r["path"] + ".part")).exists() and p.stat().st_size > 18800 for r in segments)
        wait(first_segments_growing, process)
        blocked.set()
        wait(lambda: bool(rows("SELECT * FROM reconnect_attempts WHERE state='WAITING'")), process)
        blocked.clear()
        def all_recording():
            active = rows("""SELECT segments.path FROM segments JOIN sessions USING(session_id)
                             WHERE segments.status='STARTING' AND sessions.status='RECORDING'""")
            return len(active) == 2 and all(
                (p := Path(r["path"] + ".part")).exists() and p.stat().st_size > 18800 for r in active)
        wait(all_recording, process)
        assert rows("SELECT * FROM reconnect_attempts WHERE state='SUCCEEDED'") or rows(
            "SELECT * FROM reconnect_attempts WHERE state='CONFIRMED'")
        stop = subprocess.run([str(cli), "stop", "--data-dir", str(data), "--timeout", "60"],
                              cwd=tmp_path, env=env, capture_output=True, text=True, timeout=75)
        assert stop.returncode == 0, (stop.stdout, stop.stderr)
        assert "STOPPED" in stop.stdout
        assert process.wait(timeout=15) == 0
        sessions = rows("SELECT screen_id,status,error,output_path FROM sessions")
        segments = rows("SELECT number,status,reason,path FROM segments ORDER BY session_id,number")
        pipelines = rows("SELECT state,error,validation FROM recording_pipeline")
        assert len(sessions) == 2 and all(s["status"] in ("COMPLETED", "NEEDS_REVIEW") for s in sessions)
        assert len(segments) >= 3 and any(s["status"] == "VALIDATED" for s in segments)
        assert len(pipelines) == 2
        for session in sessions:
            path = Path(session["output_path"])
            assert path.exists(), (sessions, segments, pipelines)
            assert_exclusive_read(path)
            info = probe_media(path)
            print("Frozen output:", path.stat().st_size, "bytes,", info["duration"], "seconds")
        for pipeline in pipelines:
            validation = json.loads(pipeline["validation"])
            assert validation["output"]["ffmpeg_exit_code"] == 0
        print("Frozen service:", len(sessions), "sessions,", len(segments), "segments;", stop.stdout.strip())
        config = tmp_path / "restart.json"
        config.write_text(json.dumps({"paths": {"data_dir": str(data)}, "timezone": "Asia/Kuala_Lumpur",
                                      "monitor": {"poll_interval_seconds": 5}, "streamers": []}),
                          encoding="utf-8")
        root = Path(__file__).resolve().parents[2]
        history = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                  str(root / "scripts/verify_frozen_history.ps1"), "-Config", str(config)],
                                 cwd=tmp_path, capture_output=True, text=True, timeout=90)
        assert history.returncode == 0, (history.stdout, history.stderr)
        print(history.stdout.strip())
    finally:
        blocked.clear()
        if process.poll() is None:
            subprocess.run([str(cli), "stop", "--data-dir", str(data), "--timeout", "20"],
                           cwd=tmp_path, env=env, capture_output=True, timeout=30)
            try:
                process.wait(timeout=25)
            except subprocess.TimeoutExpired:
                process.kill()  # Only the process created by this test.
                process.wait(timeout=10)
        process.stdout.close()
        process.stderr.close()
        server.shutdown()
        server.server_close()
