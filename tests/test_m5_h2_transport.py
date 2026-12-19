import shutil
import subprocess
import threading
import time
import os
import functools
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from twitcasting_recorder.transport_reader import TransportReader
from twitcasting_recorder.media import validate_transport_stream


def wait_until(predicate, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.05)
    raise AssertionError("condition timed out")


def test_fragmented_hls_worker_stops_with_valid_ts(tmp_path):
    import logging
    from twitcasting_recorder.session import RecordingSession, SessionStatus
    from twitcasting_recorder.worker_process import ProcessStreamlinkEngine

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe required")
    codec = (["-c:v", "libopenh264"] if os.environ.get("TCR_TEST_USE_OPENH264")
             else ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency"])
    hls = tmp_path / "hls"
    hls.mkdir()
    generator = subprocess.Popen(
        [ffmpeg, "-v", "error", "-re", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10",
         *codec, "-g", "10", "-f", "hls", "-hls_time", "1", "-hls_list_size", "6",
         "-hls_segment_type", "fmp4", "-hls_segment_filename", "seg_%03d.m4s",
         "index.m3u8"], cwd=hls, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    server = None
    session = None
    try:
        wait_until(lambda: (hls / "index.m3u8").exists() and len(list(hls.glob("*.m4s"))) >= 2)
        server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(
            SimpleHTTPRequestHandler, directory=str(hls)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        session = RecordingSession(screen_id="test", broadcast_id="test",
            stream_url=f"hls://http://127.0.0.1:{server.server_port}/index.m3u8",
            quality_preference=("live",), output_path=tmp_path / "output.ts",
            engine=ProcessStreamlinkEngine(), logger=logging.getLogger("test.h2"))
        session.start()
        wait_until(lambda: session.status == SessionStatus.RECORDING and
                   session.temporary_path.exists() and session.temporary_path.stat().st_size > 18800)
        assert session.stop(25)
        assert session.status == SessionStatus.COMPLETED, session.error
        assert validate_transport_stream(session.output_path).valid
        print("fMP4 HLS converted TS bytes:", session.output_path.stat().st_size)
    finally:
        if session:
            session.stop(25)
        if server:
            server.shutdown()
            server.server_close()
        generator.terminate()
        try:
            generator.wait(5)
        except subprocess.TimeoutExpired:
            generator.kill()
            generator.wait()


def test_fragmented_mp4_stream_copied_to_transport_stream(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe required")
    source = tmp_path / "input.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=10",
                    "-t", "3", "-c:v", "libx264", "-preset", "ultrafast",
                    "-movflags", "frag_keyframe+empty_moov+default_base_moof", str(source)],
                   check=True, timeout=30)
    reader = TransportReader(source.open("rb"), ffmpeg)
    target = tmp_path / "output.ts"
    try:
        with target.open("xb") as out:
            while chunk := reader.read(65536):
                out.write(chunk)
    finally:
        reader.close()
    assert target.stat().st_size > 188
    assert target.stat().st_size % 188 == 0
    assert validate_transport_stream(target).valid
    assert reader.process.returncode == 0
