"""Local-only production worker integration and lifecycle fault tests."""

import functools
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from twitcasting_recorder.engine import EngineError
from twitcasting_recorder.media import validate_transport_stream
from twitcasting_recorder.session import RecordingSession, SessionStatus
from twitcasting_recorder.worker_process import ProcessStreamlinkEngine, RecordingWorker, verify_packet_alignment
from twitcasting_recorder.worker_process import worker_environment


def wait_for(predicate, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("condition did not become true")


@pytest.fixture
def local_hls(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe required")
    source = tmp_path / "hls"
    source.mkdir()
    codec = (["-c:v", "libopenh264"] if os.environ.get("TCR_TEST_USE_OPENH264")
             else ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency"])
    generator = subprocess.Popen([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-re",
        "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10",
        "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=44100",
        *codec,
        "-g", "10", "-c:a", "aac", "-f", "hls", "-hls_time", "1",
        "-hls_list_size", "6", "-hls_flags", "delete_segments+append_list",
        "-hls_segment_filename", str(source / "seg_%03d.ts"), str(source / "index.m3u8"),
    ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    server = None
    try:
        wait_for(lambda: (source / "index.m3u8").exists() and len(list(source.glob("*.ts"))) >= 2)
        handler = functools.partial(SimpleHTTPRequestHandler, directory=str(source))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"hls://http://127.0.0.1:{server.server_port}/index.m3u8"
    finally:
        if server:
            server.shutdown()
            server.server_close()
        generator.terminate()
        try:
            generator.wait(timeout=5)
        except subprocess.TimeoutExpired:
            generator.kill()
            generator.wait()


def make_session(path, url, name):
    import logging
    return RecordingSession(screen_id=name, broadcast_id=name, stream_url=url,
                            quality_preference=("live",), output_path=path,
                            engine=ProcessStreamlinkEngine(), logger=logging.getLogger("test.c3"))


def test_two_real_workers_stop_independently(local_hls, tmp_path, monkeypatch):
    import twitcasting_recorder.worker_process as workers
    instances = []
    def create_worker():
        worker = RecordingWorker()
        instances.append(worker)
        return worker
    monkeypatch.setattr(workers, "RecordingWorker", create_worker)
    a = make_session(tmp_path / "alpha.ts", local_hls, "alpha")
    b = make_session(tmp_path / "bravo.ts", local_hls, "bravo")
    a.start()
    b.start()
    try:
        wait_for(lambda: a.status == b.status == SessionStatus.RECORDING
                 and a.temporary_path.exists() and b.temporary_path.exists()
                 and a.temporary_path.stat().st_size > 18800 and b.temporary_path.stat().st_size > 18800)
        assert len(instances) == 2
        assert len({w.process.pid for w in instances}) == 2
        assert all(w.process.poll() is None for w in instances)
        print("worker PIDs:", [w.process.pid for w in instances])
        assert a._thread.is_alive() and b._thread.is_alive()
        assert a.stop(20)
        assert a.status == SessionStatus.COMPLETED, a.error
        before = b.temporary_path.stat().st_size
        wait_for(lambda: b.temporary_path.stat().st_size > before)
        assert b.stop(20)
        assert b.status == SessionStatus.COMPLETED, b.error
        assert all(w.process.returncode == 0 for w in instances)
        for session in (a, b):
            path = session.output_path
            verify_packet_alignment(path, path.stat().st_size)
            assert validate_transport_stream(path).valid
            assert not session.temporary_path.exists()
        print(f"validated alpha={a.output_path.stat().st_size} bravo={b.output_path.stat().st_size}")
    finally:
        a.stop(20)
        b.stop(20)


def test_single_real_worker_stop(local_hls, tmp_path):
    session = make_session(tmp_path / "single.ts", local_hls, "single")
    session.start()
    try:
        wait_for(lambda: session.temporary_path.exists() and session.temporary_path.stat().st_size > 18800)
        assert session.stop(20)
        assert session.status == SessionStatus.COMPLETED, session.error
        assert validate_transport_stream(session.output_path).valid
    finally:
        session.stop(20)


def test_service_worker_failure_isolated_and_global_stop(local_hls, tmp_path, monkeypatch):
    import logging
    import twitcasting_recorder.worker_process as workers
    from twitcasting_recorder.api_client import LiveResult, LiveStatus
    from twitcasting_recorder.application import RecorderService
    from twitcasting_recorder.config import AppConfig, StreamerConfig

    instances = []
    def create_worker():
        worker = RecordingWorker()
        instances.append(worker)
        return worker
    monkeypatch.setattr(workers, "RecordingWorker", create_worker)
    config = AppConfig(tmp_path / "data", "Asia/Kuala_Lumpur", 5, (
        StreamerConfig("alpha", True, ("live",)), StreamerConfig("bravo", True, ("live",))))
    service = RecorderService(config, object(), api_client=object(), segmented=False,
                              logger=logging.getLogger("test.service.c3"))
    monkeypatch.setattr(service, "_stream_url", lambda _: local_hls)
    monkeypatch.setattr(service, "_inspect", lambda sid: LiveResult(LiveStatus.LIVE, sid, sid, "mock"))
    service.start_monitoring()
    try:
        wait_for(lambda: "alpha" in service._sessions)
        service._wake_event.set()
        wait_for(lambda: len(service._sessions) == 2 and len(instances) == 2
                 and all(s.status == SessionStatus.RECORDING and s.temporary_path.exists()
                         and s.temporary_path.stat().st_size > 18800 for s in service._sessions.values()))
        alpha, bravo = service._sessions["alpha"], service._sessions["bravo"]
        instances[0].process.kill()  # Only the test-owned worker.
        wait_for(lambda: alpha.status == SessionStatus.ERROR)
        before = bravo.temporary_path.stat().st_size
        wait_for(lambda: bravo.temporary_path.stat().st_size > before)
        assert not alpha.output_path.exists() and alpha.temporary_path.exists()
        assert service.stop_monitoring(timeout=25)
        assert bravo.status == SessionStatus.COMPLETED, bravo.error
        assert validate_transport_stream(bravo.output_path).valid
        assert all(w.process.poll() is not None for w in instances)
        history = {r["screen_id"]: r["status"] for r in service._store.list_history()}
        assert history == {"alpha": "ERROR", "bravo": "COMPLETED"}
    finally:
        service.stop_monitoring(timeout=25)


def test_real_worker_sqlite_finalization_failure(local_hls, tmp_path):
    import logging
    from twitcasting_recorder.persistence import SQLiteStore
    store = SQLiteStore(tmp_path / "data")
    with store._connect() as db:
        db.execute("CREATE TRIGGER reject_completed BEFORE UPDATE OF status ON sessions "
                   "WHEN NEW.status='COMPLETED' BEGIN SELECT RAISE(ABORT, 'injected'); END")
    session = make_session(tmp_path / "recording.ts", local_hls, "alpha")
    session._state_callback = store.save_session
    session.start()
    try:
        wait_for(lambda: session.temporary_path.exists() and session.temporary_path.stat().st_size > 18800)
        assert session.stop(25)
        assert session.status == SessionStatus.NEEDS_REVIEW
        assert session.output_path.exists()
        assert store.list_history()[0]["status"] == "NEEDS_REVIEW"
        store.recover_startup()
        assert store.list_history()[0]["status"] == "NEEDS_REVIEW"
    finally:
        session.stop(25)


def test_real_worker_stdin_eof_preserves_part(local_hls, tmp_path):
    import json
    from twitcasting_recorder.worker_process import worker_command
    part = tmp_path / "disconnected.ts.part"
    process = subprocess.Popen(worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env=worker_environment())
    lines = queue.Queue()
    def read_ready():
        while line := process.stdout.readline():
            if json.loads(line)["kind"] in ("READY", "ERROR"):
                lines.put(line)
                return
        lines.put(b"{}")
    threading.Thread(target=read_ready, daemon=True).start()
    try:
        config = {"version": 1, "url": local_hls, "preferences": ["live"], "path": str(part),
                  "minimum_free_space_bytes": 0, "low_disk_action": "STOP_SAFELY"}
        process.stdin.write(json.dumps(config).encode() + b"\n")
        process.stdin.flush()
        assert json.loads(lines.get(timeout=35))["kind"] == "READY"
        assert part.stat().st_size > 0
        process.stdin.close()
        assert process.wait(timeout=20) != 0
        terminal = json.loads(process.stdout.readline())
        assert terminal["kind"] == "ERROR" and terminal["reason"] == "PARENT_GONE"
        assert part.exists() and not (tmp_path / "disconnected.ts").exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        for pipe in (process.stdin, process.stdout, process.stderr):
            pipe.close()


def test_real_worker_stop_with_stalled_hls_reader(local_hls, tmp_path):
    stalled = threading.Event()
    release = threading.Event()
    count_lock = threading.Lock()
    requests = 0

    class SlowHandler(SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            nonlocal requests
            if self.path.endswith(".ts"):
                with count_lock:
                    requests += 1
                    should_stall = requests >= 3
                if should_stall:
                    stalled.set()
                    release.wait(20)
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(SlowHandler, directory=str(tmp_path / "hls")))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    worker = RecordingWorker(stop_timeout=1.5)
    stop = threading.Event()
    outcome = []
    part = tmp_path / "stalled.ts.part"
    config = {"url": f"hls://http://127.0.0.1:{server.server_port}/index.m3u8",
              "preferences": ["live"], "path": str(part),
              "minimum_free_space_bytes": 0, "low_disk_action": "STOP_SAFELY"}

    def run():
        try:
            outcome.append(worker.run(config, stop))
        except EngineError as exc:
            outcome.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        assert stalled.wait(25), "HLS segment request did not stall"
        stop.set()
        thread.join(12)
        assert not thread.is_alive() and worker.process.poll() is not None
        assert outcome and not (tmp_path / "stalled.ts").exists()
        print("stalled reader outcome:", type(outcome[0]).__name__, str(outcome[0])[:100])
    finally:
        stop.set()
        release.set()
        thread.join(20)
        server.shutdown()
        server.server_close()


def test_worker_timeout_never_accepts_late_stop(tmp_path):
    code = ("import sys,time,json; sys.stdin.buffer.readline(); "
            "print(json.dumps({'version':1,'kind':'READY'}),flush=True); "
            "sys.stdin.buffer.readline(); time.sleep(30)")
    worker = RecordingWorker(command=lambda: [sys.executable, "-c", code], stop_timeout=0.15)
    stop = threading.Event()
    stop.set()
    with pytest.raises(EngineError, match="STOP timed out"):
        worker.run({"path": str(tmp_path / "x.ts.part")}, stop)
    assert worker.failed and worker.process.poll() is not None


def test_worker_abnormal_exit_is_not_success(tmp_path):
    code = "import sys,os; sys.stdin.buffer.readline(); os._exit(23)"
    worker = RecordingWorker(command=lambda: [sys.executable, "-c", code])
    with pytest.raises(EngineError, match="exit=23"):
        worker.run({"path": str(tmp_path / "x.ts.part")}, threading.Event())
    assert worker.failed
    assert not (tmp_path / "x.ts").exists()


def test_worker_broken_stop_pipe_is_failure(tmp_path, monkeypatch):
    code = ("import sys,time,json; sys.stdin.buffer.readline(); "
            "print(json.dumps({'version':1,'kind':'READY'}),flush=True); time.sleep(30)")
    worker = RecordingWorker(command=lambda: [sys.executable, "-c", code])
    send = worker._send
    def fail_stop(data):
        if data == b"STOP":
            raise BrokenPipeError()
        send(data)
    monkeypatch.setattr(worker, "_send", fail_stop)
    stop = threading.Event()
    with pytest.raises(EngineError, match="STOP communication failed"):
        worker.run({"path": str(tmp_path / "x.ts.part")}, stop, stop.set)
    assert worker.failed and worker.process.poll() is not None


@pytest.mark.parametrize("data", [b"x", b"\x00" * 188, b"G" * 187])
def test_invalid_ts_never_publishes(tmp_path, data):
    path = tmp_path / "x.ts.part"
    path.write_bytes(data)
    with pytest.raises(EngineError):
        verify_packet_alignment(path, len(data))
    assert path.exists() and not (tmp_path / "x.ts").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object ownership")
@pytest.mark.parametrize("blocked", [False, True], ids=["recording", "blocked-worker"])
def test_parent_crash_cleans_owned_windows_job(local_hls, tmp_path, blocked):
    import ctypes
    from ctypes import wintypes
    import json

    from twitcasting_recorder.persistence import SQLiteStore
    store = SQLiteStore(tmp_path / "data")
    part = tmp_path / "data" / "recordings" / "orphan.ts.part"
    config = {"version": 1, "url": local_hls, "preferences": ["live"], "path": str(part),
              "minimum_free_space_bytes": 0, "low_disk_action": "STOP_SAFELY"}
    # The helper owns the job; the test holds a process handle before the helper exits.
    code = """
import json, os, subprocess, sys
from twitcasting_recorder.worker_job import WorkerJob
from twitcasting_recorder.worker_process import worker_command
config = json.loads(sys.stdin.buffer.readline())
blocked = config.pop("blocked")
cmd = ([sys.executable, "-c", "import sys,time; sys.stdin.buffer.readline(); print('READY',flush=True); time.sleep(60)"]
       if blocked else ([os.environ["TCR_TEST_DELIVERY_CLI"], "--recording-worker"]
                        if os.environ.get("TCR_TEST_DELIVERY_CLI") else worker_command()))
if os.environ.get("TCR_TEST_DELIVERY_CLI"):
    os.environ.pop("PYTHONPATH", None)
    os.environ["PATH"] = os.path.join(os.environ["SystemRoot"], "System32")
job = WorkerJob()
p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
job.assign(p)
p.stdin.write(json.dumps(config).encode() + b"\n")
p.stdin.flush()
line = p.stdout.readline()
while line and b"READY" not in line and b"ERROR" not in line:
    line = p.stdout.readline()
print(p.pid if b"READY" in line else "FAILED", flush=True)
sys.stdin.buffer.readline()
os._exit(9)
"""
    # Escape the embedded newline in the helper source.
    code = code.replace('b"\n"', 'b"\\n"')
    parent = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=worker_environment())
    handle = None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    try:
        parent.stdin.write(json.dumps({**config, "blocked": blocked}).encode() + b"\n")
        parent.stdin.flush()
        lines = queue.Queue()
        threading.Thread(target=lambda: lines.put(parent.stdout.readline()), daemon=True).start()
        pid = int(lines.get(timeout=35).strip())
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        assert handle
        if not blocked:
            store.save_session({"session_id": "crash-test", "screen_id": "alpha",
                                "broadcast_id": "synthetic", "status": "RECORDING",
                                "output_path": str(part), "error": None,
                                "started_at": "2026-12-18T00:00:00+00:00", "ended_at": None})
        parent.stdin.write(b"EXIT\n")
        parent.stdin.flush()
        assert parent.wait(timeout=10) == 9
        assert kernel.WaitForSingleObject(handle, 10000) == 0
        assert not (part.parent / "orphan.ts").exists()
        if not blocked:
            assert part.exists()
            store.recover_startup()
            assert store.list_history()[0]["status"] == "NEEDS_REVIEW"
            assert part.exists()
    finally:
        if handle:
            kernel.CloseHandle(handle)
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=10)
        for pipe in (parent.stdin, parent.stdout, parent.stderr):
            pipe.close()
