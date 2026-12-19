import logging
import shutil
import pytest

from twitcasting_recorder.api_client import LiveResult, LiveStatus
from twitcasting_recorder.application import RecorderService
from twitcasting_recorder.config import AppConfig, StreamerConfig
from twitcasting_recorder.file_manager import create_broadcast_path
from twitcasting_recorder.persistence import PersistenceError, SQLiteStore
from twitcasting_recorder.remux import probe_media
from twitcasting_recorder.session import SessionStatus
from twitcasting_recorder.worker_process import ProcessStreamlinkEngine
from test_m5_c3_worker import local_hls, wait_for


def test_session_persistence_error_is_visible_to_gui():
    from twitcasting_recorder.gui_controller import _safe_error
    from twitcasting_recorder.session import SessionStatePersistenceError
    detail = _safe_error(SessionStatePersistenceError("SQLite operation failed: SQLITE_BUSY"))
    assert "SQLITE_BUSY" in detail


def test_acknowledged_stop_discards_only_unwritten_partial_packet(monkeypatch, tmp_path):
    import io
    import json
    import sys
    from types import SimpleNamespace
    from twitcasting_recorder import streamlink_worker as worker
    from twitcasting_recorder.engine import RecordingResult, TsPacketWriter

    output = io.BytesIO()
    writer = TsPacketWriter(output)
    writer.write((b"\x47" + bytes(187)) * 2 + b"partial")
    assert len(output.getvalue()) == 376 and writer.trailing_bytes == 7
    protocol = io.BytesIO()
    stdout = SimpleNamespace(buffer=protocol)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "__stdout__", stdout)
    messages = iter([json.dumps({"version": 1, "minimum_free_space_bytes": 0,
                                "low_disk_action": "STOP_SAFELY", "url": "local",
                                "preferences": ["best"], "path": str(tmp_path / "test.part")}).encode(), b"STOP"])
    monkeypatch.setattr(worker, "read_line", lambda: next(messages))
    monkeypatch.setattr(worker.threading.Thread, "start", lambda self: self.run())
    class Engine:
        def __init__(self, **kwargs):
            pass
        def record_to_file(self, *args, **kwargs):
            kwargs["on_first_packet"]()
            return RecordingResult(tmp_path / "test.part", writer.bytes_written, writer.trailing_bytes)
    monkeypatch.setattr(worker, "StreamlinkEngine", Engine)
    assert worker.main() == 0
    terminal = [json.loads(line) for line in protocol.getvalue().splitlines()][-1]
    assert terminal["kind"] == "STOPPED" and terminal["bytes_written"] == 376
    assert terminal["trailing_bytes"] == 7


def test_reserved_directories_survive_missing_files(tmp_path):
    store = SQLiteStore(tmp_path / "data")
    first = create_broadcast_path(tmp_path / "data", "alpha", "broadcast", "UTC")
    store.save_pipeline("old", first.parent / "final.mp4", "PUBLISHED")
    shutil.rmtree(first.parent)  # Only this test's empty directory.
    second = create_broadcast_path(tmp_path / "data", "alpha", "broadcast", "UTC",
                                   reserved_directories=store.reserved_recording_directories())
    assert second.parent != first.parent


def test_missing_historical_segment_path_is_not_reused(tmp_path):
    store = SQLiteStore(tmp_path / "data")
    first = create_broadcast_path(tmp_path / "data", "alpha", "same", "UTC")
    segment = dict(session_id="old", number=1, broadcast_id="same", retry_number=0,
                   started_at="2026-01-01", path=first.parent / "segment_001.ts",
                   status="VALIDATED", quality="best", engine="streamlink", engine_version="test")
    store.save_segment(segment)
    shutil.rmtree(first.parent)  # Empty test directory; history remains in SQLite.
    with pytest.raises(PersistenceError, match=r"UNIQUE constraint failed: segments.path"):
        store.save_segment({**segment, "session_id": "conflict"})
    second = create_broadcast_path(tmp_path / "data", "alpha", "same", "UTC",
                                   reserved_directories=store.reserved_recording_directories())
    store.save_segment({**segment, "session_id": "new", "path": second.parent / "segment_001.ts"})
    assert second.parent != first.parent


def test_twenty_manual_recordings_across_restarts(local_hls, tmp_path):
    class ObservedEngine(ProcessStreamlinkEngine):
        def __init__(self):
            super().__init__()
            self.preferences = []

        def record_to_file(self, url, preferences, *args, **kwargs):
            self.preferences.append(tuple(preferences))
            return super().record_to_file(url, preferences, *args, **kwargs)

    config = AppConfig(tmp_path / "data", "UTC", 5, (StreamerConfig("alpha", True, ("best",)),),
                       minimum_free_space_bytes=0)
    engine = ObservedEngine()
    broadcast = ["same"]
    sessions = []
    service = None

    def recording():
        s = service._sessions.get("alpha")
        return s and s.status == SessionStatus.RECORDING and any(
            p.stat().st_size > 18800 for p in s.output_path.parent.glob("*.ts.part"))

    def open_service():
        instance = RecorderService(config, None, api_client=object(), engine=engine, segmented=True,
                                   logger=logging.getLogger("test.h4"))
        instance._stream_url = lambda _: local_hls
        instance._inspect = lambda sid: LiveResult(LiveStatus.LIVE, sid, broadcast[0], "local")
        instance.start_monitoring()
        return instance

    try:
        service = open_service()
        for index in range(20):
            if index and index % 5 == 0:
                service.close()
                service = open_service()
                wait_for(lambda: service._observations.get("alpha", 0) > 0)
                assert "alpha" not in service._sessions
                preference = ("worst",) if index % 2 else ("best",)
                service.update_streamers((StreamerConfig("alpha", True, preference),))
                service.start_recording("alpha")
            elif index:
                preference = ("worst",) if index % 2 else ("best",)
                service.update_streamers((StreamerConfig("alpha", True, preference),))
                service.start_recording("alpha")
            wait_for(recording)
            session = service._sessions["alpha"]
            assert service.stop_recording("alpha", 25)
            assert session.status == SessionStatus.COMPLETED, session.error
            assert probe_media(session.output_path)["duration"] > 0
            assert not list(session.output_path.parent.glob("segment_*.ts"))
            sessions.append(session)
            # A fresh poll must not restart a manually stopped broadcast.
            before = service._observations.get("alpha", 0)
            service.request_inspection("alpha")
            wait_for(lambda: service._observations.get("alpha", 0) > before)
            assert service._sessions["alpha"] is session
        assert len({s.session_id for s in sessions}) == 20
        assert len({s.output_path.parent for s in sessions}) == 20
        assert len({s.output_path for s in sessions if s.output_path.exists()}) == 20
        assert len(service._store.list_history()) == 20
        assert {("best",), ("worst",)}.issubset(set(engine.preferences))
        broadcast[0] = "next"
        service.request_inspection("alpha")
        wait_for(recording)
        assert service._sessions["alpha"].broadcast_id == "next"
    finally:
        if service:
            service.close()
