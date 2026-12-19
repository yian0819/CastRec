"""M5-D tests use only temporary synthetic media and mock API decisions."""

import functools
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from twitcasting_recorder.config import AppConfig, ConfigurationError, StreamerConfig, load_config
from twitcasting_recorder.engine import RecordingResult
from twitcasting_recorder.persistence import SQLiteStore
from twitcasting_recorder.remux import RemuxError, probe_media, probe_segment, remux_segments, validate_output
from twitcasting_recorder.segmented_session import SegmentedRecordingSession
from twitcasting_recorder.session import SessionStatus
from twitcasting_recorder.worker_process import ProcessStreamlinkEngine, WorkerFailure
from test_m5_c3_worker import local_hls


def wait_for(predicate, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("condition timed out")


@pytest.fixture
def synthetic_ts(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe required")
    path = tmp_path / "source.ts"
    result = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                             "-i", "testsrc2=size=320x240:rate=10", "-f", "lavfi",
                             "-i", "sine=frequency=1000:sample_rate=44100", "-t", "3",
                             "-c:v", "libx264", "-preset", "ultrafast", "-g", "10",
                             "-c:a", "aac", "-f", "mpegts", str(path)], check=False)
    assert result.returncode == 0
    return path


@pytest.mark.parametrize("count", [1, 2])
def test_real_remux_and_duration(synthetic_ts, tmp_path, count):
    paths = [synthetic_ts]
    if count == 2:
        other = tmp_path / "second.ts"
        shutil.copyfile(synthetic_ts, other)
        paths.append(other)
    output = tmp_path / "final.mp4"
    info = remux_segments(paths, output, tmp_path / "temporary.part", "mp4", 2, threading.Event())
    assert info["ffmpeg_exit_code"] == 0
    assert output.stat().st_size > 0
    assert abs(probe_media(output)["duration"] - 3 * count) < 2 * count
    assert all(p.exists() for p in paths)
    print("remux", count, "source bytes", [p.stat().st_size for p in paths],
          "output bytes", output.stat().st_size, "duration", info["duration"], "exit", info["ffmpeg_exit_code"])


def test_real_matroska_remux(synthetic_ts, tmp_path):
    output = tmp_path / "final.mkv"
    info = remux_segments([synthetic_ts], output, tmp_path / "temp.part", "mkv", 2, threading.Event())
    assert info["ffmpeg_exit_code"] == 0 and "matroska" in info["format"]
    assert output.exists() and synthetic_ts.exists()


def test_remux_conflict_and_failure_preserve_sources(synthetic_ts, tmp_path, monkeypatch):
    output = tmp_path / "final.mp4"
    output.write_bytes(b"existing")
    with pytest.raises(RemuxError, match="already exists"):
        remux_segments([synthetic_ts], output, tmp_path / "temp.part", "mp4", 2, threading.Event())
    assert output.read_bytes() == b"existing" and synthetic_ts.exists()
    import twitcasting_recorder.remux as remux
    monkeypatch.setattr(remux.shutil, "which", lambda _: None)
    with pytest.raises(RemuxError):
        remux_segments([synthetic_ts], tmp_path / "new.mp4", tmp_path / "temp.part", "mp4", 2, threading.Event())
    assert synthetic_ts.exists()


def test_real_ffmpeg_failure_and_cancel_preserve_sources(synthetic_ts, tmp_path, monkeypatch):
    import twitcasting_recorder.remux as remux
    original_which = shutil.which
    info = probe_segment(synthetic_ts)
    monkeypatch.setattr(remux, "probe_segment", lambda _: info)
    monkeypatch.setattr(remux.shutil, "which", lambda name: os.sys.executable if name == "ffmpeg" else original_which(name))
    with pytest.raises(RemuxError, match="FFmpeg failed"):
        remux_segments([synthetic_ts], tmp_path / "out.mp4", tmp_path / "temp.part", "mp4", 2, threading.Event())
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(RemuxError, match="cancelled"):
        remux_segments([synthetic_ts], tmp_path / "out.mp4", tmp_path / "temp.part", "mp4", 2, cancelled)
    assert synthetic_ts.exists() and not (tmp_path / "out.mp4").exists()


@pytest.mark.parametrize("fault", ["timeout", "corrupt"])
def test_remux_process_timeout_and_corrupt_output(synthetic_ts, tmp_path, monkeypatch, fault):
    import twitcasting_recorder.remux as remux
    source = probe_segment(synthetic_ts)
    monkeypatch.setattr(remux, "probe_segment", lambda _: source)
    original_popen = subprocess.Popen
    real_which = shutil.which
    monkeypatch.setattr(remux.shutil, "which", lambda name: sys.executable if name == "ffmpeg" else real_which(name))

    def launch(args, **kwargs):
        if args[0] == sys.executable:
            code = ("import time; time.sleep(30)" if fault == "timeout"
                    else "import pathlib,sys; pathlib.Path(sys.argv[1]).write_bytes(b'broken')")
            return original_popen([sys.executable, "-c", code, str(tmp_path / "temp.part")], **kwargs)
        return original_popen(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    with pytest.raises(RemuxError):
        remux_segments([synthetic_ts], tmp_path / "out.mp4", tmp_path / "temp.part", "mp4", 2,
                       threading.Event(), timeout_seconds=0.15)
    assert synthetic_ts.exists() and not (tmp_path / "out.mp4").exists()


def test_corruption_duration_and_incompatible_streams(synthetic_ts, tmp_path, monkeypatch):
    import twitcasting_recorder.remux as remux
    output = tmp_path / "out.mp4"
    remux_segments([synthetic_ts], output, tmp_path / "temp.part", "mp4", 2, threading.Event())
    source = probe_segment(synthetic_ts)
    with pytest.raises(RemuxError, match="duration"):
        validate_output(output, [{**source, "duration": 100}], "mp4", 2)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not media")
    with pytest.raises(RemuxError):
        validate_output(broken, [source], "mp4", 2)
    other = {**source, "streams": [{**s, "codec_name": "different"} for s in source["streams"]]}
    values = iter([source, other])
    monkeypatch.setattr(remux, "probe_segment", lambda _: next(values))
    with pytest.raises(RemuxError, match="incompatible"):
        remux_segments([synthetic_ts, synthetic_ts], tmp_path / "other.mp4", tmp_path / "other.part",
                       "mp4", 2, threading.Event())
    assert synthetic_ts.exists() and not (tmp_path / "other.mp4").exists()


def make_session(tmp_path, engine, attempts, check=lambda *_: True, delay=1):
    config = AppConfig(tmp_path / "data", "UTC", 5, (StreamerConfig("alpha", True, ("live",)),),
                       reconnect_delay_seconds=delay, max_reconnect_attempts=attempts)
    store = SQLiteStore(config.data_dir)
    session = SegmentedRecordingSession(screen_id="alpha", broadcast_id="movie", stream_url="local",
                                        quality_preference=("live",), output_path=tmp_path / "recording.ts",
                                        engine=engine, logger=logging.getLogger("test.m5d"), store=store,
                                        retry_check=check, config=config, state_callback=store.save_session)
    return session, store


class FailingEngine:
    def __init__(self):
        self.calls = 0

    def record_to_file(self, *args, **kwargs):
        self.calls += 1
        raise WorkerFailure("NETWORK_ERROR", retryable=True)


@pytest.mark.parametrize("attempts", [0, 1, 3])
def test_retry_limit_and_persisted_attempts(tmp_path, attempts):
    engine = FailingEngine()
    session, store = make_session(tmp_path, engine, attempts)
    session.start()
    session._thread.join(15)
    assert not session._thread.is_alive()
    assert engine.calls == attempts + 1
    assert session.status == SessionStatus.NEEDS_REVIEW
    details = store.pipeline_details(session.session_id)
    assert len(details["segments"]) == attempts + 1
    assert len(details["retries"]) == attempts
    assert all(row["state"] == "FAILED" for row in details["retries"])
    assert not session.output_path.exists()


def test_stop_during_retry_wait_and_unconfirmed_live(tmp_path):
    engine = FailingEngine()
    session, store = make_session(tmp_path, engine, 3)
    session.start()
    wait_for(lambda: session.status == SessionStatus.RECONNECTING)
    started = time.monotonic()
    assert session.stop(5)
    assert time.monotonic() - started < 2
    assert engine.calls == 1
    assert store.pipeline_details(session.session_id)["retries"][0]["state"] == "CANCELLED"

    other = tmp_path / "other"
    other.mkdir()
    engine = FailingEngine()
    session, store = make_session(other, engine, 2, check=lambda *_: False)
    session.start()
    session._thread.join(8)
    assert engine.calls == 1
    assert store.pipeline_details(session.session_id)["retries"][0]["state"] == "UNCONFIRMED"


@pytest.mark.parametrize("decision", ["same", "offline", "unknown", "error", "changed"])
def test_coordinator_requires_fresh_same_broadcast_and_deduplicates(tmp_path, monkeypatch, decision):
    from twitcasting_recorder.api_client import LiveResult, LiveStatus
    from twitcasting_recorder.application import RecorderService
    engine = FailingEngine()
    config = AppConfig(tmp_path / "data", "UTC", 5, (StreamerConfig("alpha", True, ("live",)),),
                       reconnect_delay_seconds=1, max_reconnect_attempts=1)
    service = RecorderService(config, object(), api_client=object(), engine=engine, segmented=True,
                              logger=logging.getLogger("test.coordinator"))
    result = [LiveResult(LiveStatus.LIVE, "alpha", "movie", "mock")]
    monkeypatch.setattr(service, "_inspect", lambda _: result[0])
    service.start_monitoring()
    try:
        wait_for(lambda: "alpha" in service._sessions)
        original = service._sessions["alpha"]
        wait_for(lambda: original.status == SessionStatus.RECONNECTING)
        if decision == "changed":
            result[0] = LiveResult(LiveStatus.LIVE, "alpha", "other", "mock")
        elif decision != "same":
            result[0] = LiveResult(LiveStatus[decision.upper()], "alpha", message="mock")
        wait_for(lambda: not original._thread.is_alive(), 15)
        details = service._store.pipeline_details(original.session_id)
        assert len(details["segments"]) == (2 if decision == "same" else 1)
        assert details["retries"][0]["state"] in ("FAILED", "UNCONFIRMED", "CANCELLED")
        if decision == "same":
            before = engine.calls
            service._wake_event.set()
            time.sleep(0.3)
            assert engine.calls == before == 2
    finally:
        assert service.stop_monitoring(10)


def test_config_defaults_and_invalid_media(tmp_path):
    path = tmp_path / "config.json"
    payload = {"paths": {"data_dir": str(tmp_path / "data")}, "monitor": {"poll_interval_seconds": 5},
               "streamers": [], "timezone": "UTC"}
    path.write_text(json.dumps(payload), encoding="utf-8")
    config = load_config(path)
    assert config.target_container == "mp4" and config.duration_tolerance_seconds == 2
    for media in ({"target_container": "../mp4"}, {"duration_tolerance_seconds": -1},
                  {"duration_tolerance_seconds": True}):
        path.write_text(json.dumps({**payload, "media": media}), encoding="utf-8")
        with pytest.raises(ConfigurationError):
            load_config(path)


def test_legacy_database_migration_preserves_history(tmp_path):
    database = tmp_path / "database" / "recorder.sqlite3"
    database.parent.mkdir()
    with sqlite3.connect(database) as db:
        db.executescript("""
            CREATE TABLE streamers(screen_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL,
                quality_preference TEXT NOT NULL, updated_at TEXT NOT NULL);
            INSERT INTO streamers VALUES('alpha',1,'["live"]','old');
            CREATE TABLE sessions(session_id TEXT PRIMARY KEY,screen_id TEXT NOT NULL,
                broadcast_id TEXT NOT NULL,started_at TEXT NOT NULL,ended_at TEXT,status TEXT NOT NULL,
                error TEXT,output_path TEXT NOT NULL,updated_at TEXT NOT NULL);
            INSERT INTO sessions VALUES('old','alpha','movie','old',NULL,'NEEDS_REVIEW',
                'old failure','old.ts','old');
        """)
    store = SQLiteStore(tmp_path)
    assert store.load_or_seed_streamers(())[0]["screen_id"] == "alpha"
    assert store.list_history()[0]["session_id"] == "old"
    assert store.pipeline_details("old")["segments"] == []


def test_pipeline_crash_recovery_boundaries(synthetic_ts, tmp_path):
    store = SQLiteStore(tmp_path / "data")
    good = tmp_path / "good.mp4"
    remux_segments([synthetic_ts], good, tmp_path / "good.part", "mp4", 2, threading.Event())
    cases = [("RECORDING", "STARTING", False, False), ("RECONNECTING", "STARTING", False, False),
             ("FINALIZING", "REMUXING", False, False), ("FINALIZING", "VALIDATED", False, False),
             ("FINALIZING", "VALIDATED", True, False), ("FINALIZING", "VALIDATED", True, True)]
    for i, (status, phase, published, partial) in enumerate(cases):
        sid = str(i)
        source = tmp_path / f"segment_{i}.ts"
        shutil.copyfile(synthetic_ts, source)
        final = tmp_path / f"final_{i}.mp4"
        if published:
            shutil.copyfile(good, final)
        store.save_session({"session_id": sid, "screen_id": "alpha", "broadcast_id": "movie",
                            "started_at": "now", "status": status, "output_path": str(final)})
        store.save_segment({"session_id": sid, "number": 1, "broadcast_id": "movie", "retry_number": 0,
                            "started_at": "now", "path": source, "status": "VALIDATED", "quality": "live",
                            "engine_version": "test"})
        store.save_pipeline(sid, final, phase, tmp_path / f"temp_{i}.part",
                            validation={"tolerance": 2, "source_paths": [str(source)], "partial": partial}
                            if phase == "VALIDATED" else None)
    store.recover_startup()
    rows = {r["session_id"]: r["status"] for r in store.list_history()}
    assert rows == {"0": "NEEDS_REVIEW", "1": "NEEDS_REVIEW", "2": "NEEDS_REVIEW",
                    "3": "NEEDS_REVIEW", "4": "COMPLETED", "5": "NEEDS_REVIEW"}
    assert all((tmp_path / f"segment_{i}.ts").exists() for i in range(len(cases)))
    (tmp_path / "final_4.mp4").write_bytes(b"corrupt")
    store.recover_startup()
    assert next(r for r in store.list_history() if r["session_id"] == "4")["status"] == "NEEDS_REVIEW"


def test_sqlite_segment_failure_never_retries(tmp_path):
    engine = FailingEngine()
    session, store = make_session(tmp_path, engine, 3)
    with store._connect() as db:
        db.execute("CREATE TRIGGER reject_segment BEFORE UPDATE ON segments "
                   "BEGIN SELECT RAISE(ABORT, 'injected'); END")
    session.start()
    session._thread.join(5)
    assert not session._thread.is_alive()
    assert engine.calls == 1 and session.status == SessionStatus.NEEDS_REVIEW
    assert store.pipeline_details(session.session_id)["retries"] == []


def test_sqlite_final_update_failure_preserves_remux_and_sources(synthetic_ts, tmp_path):
    class LocalEngine:
        def record_to_file(self, url, preferences, path, stop, on_recording, **_kwargs):
            with path.open("xb") as out:
                out.write(synthetic_ts.read_bytes())
            on_recording()
            stop.wait(5)
            return RecordingResult(path, path.stat().st_size, 0, "STOP", "live")

    session, store = make_session(tmp_path, LocalEngine(), 0)
    with store._connect() as db:
        db.execute("CREATE TRIGGER reject_complete BEFORE UPDATE OF status ON sessions "
                   "WHEN NEW.status='COMPLETED' BEGIN SELECT RAISE(ABORT, 'injected'); END")
    session.start()
    wait_for(lambda: session.status == SessionStatus.RECORDING)
    assert session.stop(20)
    assert session.status == SessionStatus.NEEDS_REVIEW
    assert session.output_path.exists() and (tmp_path / "segment_001.ts").exists()
    assert store.list_history()[0]["status"] == "NEEDS_REVIEW"


def test_stop_during_remux_waits_for_worker_and_preserves_source(synthetic_ts, tmp_path, monkeypatch):
    import twitcasting_recorder.segmented_session as pipeline
    processing = threading.Event()

    class LocalEngine:
        def record_to_file(self, url, preferences, path, stop, on_recording, **_kwargs):
            with path.open("xb") as out:
                out.write(synthetic_ts.read_bytes())
            on_recording()
            return RecordingResult(path, path.stat().st_size, 0, "NATURAL_EOF")

    def cancelled(paths, output, temporary, container, tolerance, stop, on_validated):
        processing.set()
        assert stop.wait(10)
        raise RemuxError("Media processing cancelled")

    monkeypatch.setattr(pipeline, "remux_segments", cancelled)
    session, store = make_session(tmp_path, LocalEngine(), 0)
    session.start()
    # A stop during independently started media processing cancels it safely.
    assert processing.wait(15)
    assert session.stop(15)
    assert session.status == SessionStatus.NEEDS_REVIEW
    assert (tmp_path / "segment_001.ts").exists() and not session.output_path.exists()
    assert store.pipeline_details(session.session_id)["pipeline"]["state"] == "FAILED"


def test_real_hls_disconnect_reconnect_and_remux(local_hls, tmp_path):
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    segments = sorted((tmp_path / "hls").glob("*.ts"))
    assert len(segments) >= 2
    for path in segments:
        shutil.copyfile(path, snapshot / path.name)
    (snapshot / "index.m3u8").write_text(
        "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:0\n"
        + "".join(f"#EXTINF:1.0,\n{p.name}\n" for p in segments) + "#EXT-X-ENDLIST\n",
        encoding="utf-8")
    live = threading.Event()

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(tmp_path / "hls" if live.is_set() else snapshot), **kwargs)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    checks = []

    def confirm(*args):
        checks.append(args[:2])
        live.set()
        return True

    session, store = make_session(tmp_path, ProcessStreamlinkEngine(), 1, confirm)
    session._args = (f"hls://http://127.0.0.1:{server.server_port}/index.m3u8",
                     ("live",), session.temporary_path, session._event)
    session.start()
    try:
        second = tmp_path / "segment_002.ts.part"
        wait_for(lambda: second.exists() and second.stat().st_size > 18800, 40)
        assert session.stop(30)
        assert session.status == SessionStatus.COMPLETED, session.error
        details = store.pipeline_details(session.session_id)
        assert checks == [("alpha", "movie")]
        assert [s["status"] for s in details["segments"]] == ["VALIDATED", "VALIDATED"]
        assert all(s["quality"] == "live" and s["exit_code"] == 0 for s in details["segments"])
        assert details["retries"][0]["state"] == "SUCCEEDED"
        assert json.loads(details["pipeline"]["validation"])["output"]["ffmpeg_exit_code"] == 0
        assert session.output_path.exists()
        info = probe_media(session.output_path)
        assert info["duration"] > 0 and info["size"] > 0
        assert all(s["cleanup_state"] == "DELETED" and not Path(s["path"]).exists()
                   for s in details["segments"])
        print("HLS reconnect segments", [json.loads(s["probe"])["size"] for s in details["segments"]],
              "output", info["size"], "duration", info["duration"])
        store.recover_startup()
        assert store.list_history()[0]["status"] == "COMPLETED"
    finally:
        session.stop(30)
        server.shutdown()
        server.server_close()


def test_reconnect_does_not_interrupt_other_streamer(local_hls, tmp_path, monkeypatch):
    from twitcasting_recorder.api_client import LiveResult, LiveStatus
    from twitcasting_recorder.application import RecorderService

    class Engine:
        def __init__(self):
            self.calls = []
            self.delegate = ProcessStreamlinkEngine()

        def record_to_file(self, url, preferences, path, stop, **kwargs):
            self.calls.append(url)
            if url == "alpha" and self.calls.count("alpha") == 1:
                raise WorkerFailure("NETWORK_ERROR", retryable=True)
            return self.delegate.record_to_file(local_hls, preferences, path, stop, **kwargs)

    engine = Engine()
    config = AppConfig(tmp_path / "data", "UTC", 5,
                       (StreamerConfig("alpha", True, ("live",)), StreamerConfig("bravo", True, ("live",))),
                       reconnect_delay_seconds=1, max_reconnect_attempts=1)
    service = RecorderService(config, object(), api_client=object(), engine=engine, segmented=True,
                              logger=logging.getLogger("test.concurrent.retry"))
    monkeypatch.setattr(service, "_stream_url", lambda sid: sid)
    monkeypatch.setattr(service, "_inspect", lambda sid: LiveResult(LiveStatus.LIVE, sid, sid, "mock"))
    service.start_monitoring()
    try:
        wait_for(lambda: "alpha" in service._sessions)
        service._wake_event.set()
        wait_for(lambda: len(service._sessions) == 2)
        alpha, bravo = service._sessions["alpha"], service._sessions["bravo"]
        wait_for(lambda: alpha.status == bravo.status == SessionStatus.RECORDING, 35)
        bravo_part = bravo.output_path.parent / "segment_001.ts.part"
        wait_for(lambda: bravo_part.exists() and bravo_part.stat().st_size > 18800)
        size = bravo_part.stat().st_size
        wait_for(lambda: bravo_part.stat().st_size > size)
        assert service.disable_streamer("alpha", 30)
        size = bravo_part.stat().st_size
        wait_for(lambda: bravo_part.stat().st_size > size)
        assert service.stop_monitoring(30)
        assert alpha.status == bravo.status == SessionStatus.COMPLETED
        assert engine.calls.count("alpha") == 2 and engine.calls.count("bravo") == 1
    finally:
        service.stop_monitoring(30)


def test_real_hls_http_disconnect_then_reconnect(local_hls, tmp_path):
    disconnected = threading.Event()
    restored = threading.Event()
    failures = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path.endswith(".m3u8") and disconnected.is_set() and not restored.is_set():
                failures.append(self.path)
                self.send_error(503)
                return
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(tmp_path / "hls")))
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def confirm(*_args):
        restored.set()
        return True

    session, store = make_session(tmp_path, ProcessStreamlinkEngine(), 1, confirm)
    session._args = (f"hls://http://127.0.0.1:{server.server_port}/index.m3u8",
                     ("live",), session.temporary_path, session._event)
    session.start()
    try:
        first = tmp_path / "segment_001.ts.part"
        wait_for(lambda: first.exists() and first.stat().st_size > 18800, 35)
        disconnected.set()
        second = tmp_path / "segment_002.ts.part"
        wait_for(lambda: second.exists() and second.stat().st_size > 18800, 75)
        assert failures and restored.is_set()
        assert session.stop(30)
        details = store.pipeline_details(session.session_id)
        assert len(details["segments"]) == 2 and details["retries"][0]["state"] == "SUCCEEDED"
        assert session.status in (SessionStatus.COMPLETED, SessionStatus.NEEDS_REVIEW)
        assert session.output_path.exists(), session.error
        validation = json.loads(details["pipeline"]["validation"])["output"]
        print("HTTP disconnect:", len(failures), "failed requests; segment states",
              [s["status"] for s in details["segments"]],
              "sizes", [json.loads(s["probe"])["size"] for s in details["segments"] if s["status"] == "VALIDATED"],
              "output bytes", validation["size"], "duration", validation["duration"],
              "FFmpeg exit", validation["ffmpeg_exit_code"], "result", session.status.value)
    finally:
        restored.set()
        session.stop(30)
        server.shutdown()
        server.server_close()
