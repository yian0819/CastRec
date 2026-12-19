"""Windows integration check for Streamlink output and controlled stop.

The test creates a short-lived synthetic HLS source on loopback only. It
does not contact TwitCasting or write outside its temporary directory.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from twitcasting_recorder.engine import StreamlinkEngine
from twitcasting_recorder.api_client import LiveResult, LiveStatus
from twitcasting_recorder.application import RecorderService
from twitcasting_recorder.config import AppConfig, StreamerConfig
from twitcasting_recorder.session import RecordingSession, SessionStatus


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def _wait_for_hls(source_dir: Path, ffmpeg: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if ffmpeg.poll() is not None:
            raise AssertionError(
                f"synthetic HLS generator exited early with {ffmpeg.returncode}; "
                f"stderr: {(source_dir / 'ffmpeg.stderr').read_text(errors='replace')}"
            )
        if (source_dir / "index.m3u8").exists() and len(list(source_dir.glob("*.ts"))) >= 2:
            return
        time.sleep(0.1)
    raise AssertionError("FFmpeg did not produce a live HLS playlist and two segments")


@pytest.mark.skipif(os.name != "nt", reason="validates Windows CTRL_BREAK_EVENT semantics")
def test_cli_ctrl_break_experiment_is_not_accepted_as_safe_stop():
    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    streamlink_path = Path(sys.executable).with_name("streamlink.exe")
    if not ffmpeg_path or not ffprobe_path or not streamlink_path.exists():
        pytest.skip("FFmpeg, FFprobe, and the current venv's Streamlink are required")

    with tempfile.TemporaryDirectory(prefix="twitcasting-m1a-") as temporary:
        root = Path(temporary)
        source_dir = root / "source"
        recording_dir = root / "recordings" / "synthetic_broadcast_001"
        source_dir.mkdir()
        recording_dir.mkdir(parents=True)
        output_path = recording_dir / "recording.ts"

        generator_stderr = (source_dir / "ffmpeg.stderr").open("wb")
        generator = subprocess.Popen(
            [
                ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-re",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x240:rate=10",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=1000:sample_rate=44100",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "zerolatency",
                "-g",
                "10",
                "-c:a",
                "aac",
                "-f",
                "hls",
                "-hls_time",
                "1",
                "-hls_list_size",
                "6",
                "-hls_flags",
                "delete_segments+append_list",
                "-hls_segment_filename",
                str(source_dir / "source_%03d.ts"),
                str(source_dir / "index.m3u8"),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=generator_stderr,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )

        server: ThreadingHTTPServer | None = None
        recorder: subprocess.Popen[bytes] | None = None
        recorder_stderr = (root / "streamlink.stderr").open("wb")
        try:
            _wait_for_hls(source_dir, generator)

            handler = functools.partial(QuietHandler, directory=str(source_dir))
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            url = f"hls://http://127.0.0.1:{server.server_port}/index.m3u8"

            probe = subprocess.run(
                [str(streamlink_path), "--loglevel", "warning", "--json", url],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            assert probe.returncode == 0, probe.stderr
            probe_data = json.loads(probe.stdout)
            offered_streams = probe_data["streams"]
            assert "live" in offered_streams, probe.stdout

            recorder = subprocess.Popen(
                [
                    str(streamlink_path),
                    "--loglevel",
                    "warning",
                    "--hls-live-edge",
                    "2",
                    "--output",
                    str(output_path),
                    url,
                    "live",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=recorder_stderr,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if recorder.poll() is not None:
                    raise AssertionError(
                        f"Streamlink exited early with {recorder.returncode}; "
                        f"stderr: {(root / 'streamlink.stderr').read_text(errors='replace')}"
                    )
                if output_path.exists() and output_path.stat().st_size >= 188 * 500:
                    break
                time.sleep(0.1)
            else:
                raise AssertionError("Streamlink did not write enough transport-stream data")

            recorder.send_signal(signal.CTRL_BREAK_EVENT)
            try:
                recorder_exit = recorder.wait(timeout=25)
            except subprocess.TimeoutExpired:
                recorder.kill()
                recorder.wait(timeout=5)
                raise AssertionError("Streamlink did not exit after CTRL_BREAK_EVENT")

            assert output_path.is_file()
            assert output_path.stat().st_size >= 188 * 500
            assert list(recording_dir.glob("*.ts")) == [output_path]

            probe_media = subprocess.run(
                [
                    ffprobe_path,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=format_name,duration,size:stream=codec_type,codec_name",
                    "-of",
                    "json",
                    str(output_path),
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            assert probe_media.returncode == 0, probe_media.stderr
            media_info = json.loads(probe_media.stdout)
            assert media_info.get("streams"), probe_media.stdout
            assert {stream["codec_type"] for stream in media_info["streams"]} >= {"video", "audio"}
            assert int(media_info["format"]["size"]) > 0
            assert float(media_info["format"]["duration"]) > 0
            assert recorder_exit & 0xFFFFFFFF == 0xC000013A
            codecs = ",".join(stream["codec_name"] for stream in media_info["streams"])
            print(
                f"Rejected CLI stop experiment: streams={','.join(offered_streams)}; "
                f"output_bytes={output_path.stat().st_size}; "
                f"CTRL_BREAK_exit={recorder_exit} (0x{recorder_exit & 0xFFFFFFFF:08X}); "
                f"ffprobe={media_info['format']['format_name']}, duration={media_info['format']['duration']}s, codecs={codecs}"
            )
        finally:
            if recorder is not None and recorder.poll() is None:
                recorder.kill()
                recorder.wait(timeout=5)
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
            generator_stderr.close()
            recorder_stderr.close()


@pytest.mark.skipif(os.name != "nt", reason="M1 target and close semantics are Windows-specific")
def test_streamlink_api_session_closes_normally_with_complete_ts_packets():
    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    if not ffmpeg_path or not ffprobe_path:
        pytest.skip("FFmpeg and FFprobe are required")

    with tempfile.TemporaryDirectory(prefix="twitcasting-m1-stop-api-") as temporary:
        root = Path(temporary)
        source_dir = root / "source"
        output_dir = root / "recordings" / "synthetic_broadcast_002"
        source_dir.mkdir()
        output_dir.mkdir(parents=True)
        output_path = output_dir / "recording.ts"
        ffmpeg_stderr = (root / "ffmpeg.stderr").open("wb")
        generator = subprocess.Popen(
            [
                ffmpeg_path, "-hide_banner", "-loglevel", "error", "-re",
                "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10",
                "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=44100",
                "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                "-g", "10", "-c:a", "aac", "-f", "hls", "-hls_time", "1",
                "-hls_list_size", "6", "-hls_flags", "delete_segments+append_list",
                "-hls_segment_filename", str(source_dir / "source_%03d.ts"),
                str(source_dir / "index.m3u8"),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=ffmpeg_stderr,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        server: ThreadingHTTPServer | None = None
        session: RecordingSession | None = None
        logger = logging.getLogger("test.m1.streamlink.close")
        try:
            _wait_for_hls(source_dir, generator)
            handler = functools.partial(QuietHandler, directory=str(source_dir))
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            stream_url = f"hls://http://127.0.0.1:{server.server_port}/index.m3u8"
            session = RecordingSession(
                screen_id="synthetic_user",
                broadcast_id="synthetic_broadcast_002",
                stream_url=stream_url,
                quality_preference=("live",),
                output_path=output_path,
                engine=StreamlinkEngine(),
                logger=logger,
            )
            session.start()
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if session.status == SessionStatus.ERROR:
                    raise AssertionError(f"recording session failed: {session.error}")
                temporary_path = output_path.with_name(output_path.name + ".part")
                if temporary_path.exists() and temporary_path.stat().st_size >= 188 * 400:
                    break
                time.sleep(0.1)
            else:
                raise AssertionError("Streamlink API did not write the synthetic HLS stream")

            assert session.stop(timeout=20) is True
            assert session.status == SessionStatus.COMPLETED
            assert session.result is not None
            assert session.result.trailing_bytes_discarded < 188
            assert output_path.stat().st_size == session.result.bytes_written
            assert output_path.stat().st_size % 188 == 0
            assert not output_path.with_name(output_path.name + ".part").exists()
            assert list(output_dir.glob("*.ts")) == [output_path]

            probe = subprocess.run(
                [ffprobe_path, "-v", "error", "-show_entries",
                 "format=format_name,duration,size:stream=codec_type,codec_name",
                 "-of", "json", str(output_path)],
                capture_output=True, text=True, timeout=20, check=False,
            )
            assert probe.returncode == 0, probe.stderr
            media = json.loads(probe.stdout)
            assert {stream["codec_type"] for stream in media["streams"]} >= {"video", "audio"}
            assert float(media["format"]["duration"]) > 0
            print(
                f"M1 clean stop: status={session.status.value}; bytes={session.result.bytes_written}; "
                f"discarded_tail={session.result.trailing_bytes_discarded}; "
                f"ffprobe={media['format']['format_name']},duration={media['format']['duration']}s"
            )
        finally:
            if session is not None and session._thread.is_alive():
                session.stop(timeout=5)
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
            ffmpeg_stderr.close()


@pytest.mark.skipif(os.name != "nt", reason="validates the Windows M3 runtime target")
def test_two_service_sessions_record_local_hls_concurrently_and_finalize_independently():
    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    if not ffmpeg_path or not ffprobe_path:
        pytest.skip("FFmpeg and FFprobe are required")

    with tempfile.TemporaryDirectory(prefix="twitcasting-m3-concurrent-") as temporary:
        root = Path(temporary)
        source_dir = root / "source"
        source_dir.mkdir()
        stderr_handle = (root / "ffmpeg.stderr").open("wb")
        generator = subprocess.Popen(
            [ffmpeg_path, "-hide_banner", "-loglevel", "error", "-re",
             "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10",
             "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=44100",
             "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
             "-g", "10", "-c:a", "aac", "-f", "hls", "-hls_time", "1",
             "-hls_list_size", "6", "-hls_flags", "delete_segments+append_list",
             "-hls_segment_filename", str(source_dir / "source_%03d.ts"),
             str(source_dir / "index.m3u8")],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr_handle,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        server: ThreadingHTTPServer | None = None
        service: RecorderService | None = None
        try:
            _wait_for_hls(source_dir, generator)
            handler = functools.partial(QuietHandler, directory=str(source_dir))
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            source_url = f"hls://http://127.0.0.1:{server.server_port}/index.m3u8"

            class MockApi:
                def inspect(self, screen_id):
                    return LiveResult(LiveStatus.LIVE, screen_id, f"movie-{screen_id}", "mock LIVE")

            class LocalHlsEngine:
                def __init__(self):
                    self.delegate = StreamlinkEngine()

                def record_to_file(self, _url, preferences, output_path, stop_event, **callbacks):
                    return self.delegate.record_to_file(source_url, preferences, output_path,
                                                        stop_event, **callbacks)

            config = AppConfig(
                root / "data", "Asia/Kuala_Lumpur", 1,
                (StreamerConfig("alpha", True, ("live",)),
                 StreamerConfig("bravo", True, ("live",))),
                minimum_free_space_bytes=0,
            )
            service = RecorderService(config, object(), api_client=MockApi(),
                                      engine=LocalHlsEngine(), logger=logging.getLogger("test.m3.local_hls"))
            service.start_monitoring()

            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                entries = service.snapshot()["streamers"]
                if all(entry["session"] and entry["session"]["status"] == "RECORDING"
                       for entry in entries.values()):
                    paths = [Path(entry["session"]["output_path"])
                             for entry in entries.values()]
                    if all(path.is_file() and path.stat().st_size >= 188 * 100 for path in paths):
                        break
                time.sleep(0.1)
            else:
                raise AssertionError(f"both local HLS sessions did not record concurrently: {service.snapshot()}")

            assert service.stop_monitoring(timeout=25)
            entries = service.snapshot()["streamers"]
            assert {entry["session"]["status"] for entry in entries.values()} == {"COMPLETED"}
            final_paths = [Path(entry["session"]["output_path"]) for entry in entries.values()]
            assert len(set(final_paths)) == 2
            for final_path in final_paths:
                assert final_path.is_file()
                assert final_path.stat().st_size % 188 == 0
                assert not final_path.with_name(final_path.name + ".part").exists()
                probe = subprocess.run(
                    [ffprobe_path, "-v", "error", "-show_entries",
                     "format=format_name,duration:stream=codec_type", "-of", "json", str(final_path)],
                    capture_output=True, text=True, timeout=20, check=False,
                )
                assert probe.returncode == 0, probe.stderr
                media = json.loads(probe.stdout)
                assert "mpegts" in media["format"]["format_name"]
                assert float(media["format"]["duration"]) > 0
                assert any(stream["codec_type"] == "video" for stream in media["streams"])
        finally:
            if service is not None:
                service.stop_monitoring(timeout=5)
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
            stderr_handle.close()
