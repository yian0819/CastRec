import logging
from dataclasses import replace
from pathlib import Path

import pytest

from twitcasting_recorder.api_client import LiveResult, LiveStatus
from twitcasting_recorder.application import RecorderService
from twitcasting_recorder.config import AppConfig, StreamerConfig
from twitcasting_recorder.engine import RecordingResult
from twitcasting_recorder.remux import probe_media
from twitcasting_recorder.session import SessionStatus
from twitcasting_recorder.worker_process import ProcessStreamlinkEngine
from test_m5_c3_worker import local_hls, wait_for
from test_m5_d_recording import synthetic_ts, make_session


def test_manual_same_broadcast_new_quality_and_next_broadcast(local_hls, tmp_path, monkeypatch):
    class ObservedEngine(ProcessStreamlinkEngine):
        def __init__(self):
            super().__init__()
            self.preferences = []

        def record_to_file(self, url, preferences, *args, **kwargs):
            self.preferences.append(tuple(preferences))
            return super().record_to_file(url, preferences, *args, **kwargs)

    engine = ObservedEngine()
    config = AppConfig(tmp_path / "data", "UTC", 5, (StreamerConfig("alpha", True, ("live",)),),
                       minimum_free_space_bytes=0)
    service = RecorderService(config, None, api_client=object(), engine=engine, segmented=True,
                              logger=logging.getLogger("test.h3"))
    broadcast = ["one"]
    monkeypatch.setattr(service, "_stream_url", lambda _: local_hls)
    monkeypatch.setattr(service, "_inspect", lambda sid: LiveResult(LiveStatus.LIVE, sid, broadcast[0], "mock"))
    def recording():
        s = service._sessions.get("alpha")
        return s and s.status == SessionStatus.RECORDING and any(
            p.stat().st_size > 18800 for p in s.output_path.parent.glob("*.ts.part"))
    try:
        service.start_monitoring()
        wait_for(recording)
        first = service._sessions["alpha"]
        assert service.stop_recording("alpha", 25)
        assert first.status == SessionStatus.COMPLETED
        assert first.output_path.is_file() and not (first.output_path.parent / "segment_001.ts").exists()
        assert probe_media(first.output_path)["duration"] > 0
        service.request_inspection("alpha")
        wait_for(lambda: service._observations.get("alpha", 0) >= 2)
        assert service._sessions["alpha"] is first and len(engine.preferences) == 1
        service.update_streamers((StreamerConfig("alpha", True, ("best",)),))
        service.start_recording("alpha")
        wait_for(recording)
        second = service._sessions["alpha"]
        assert second is not first and second.output_path.parent != first.output_path.parent
        with pytest.raises(RuntimeError, match="active or finishing"):
            service.start_recording("alpha")
        assert service.stop_recording("alpha", 25)
        assert second.status == SessionStatus.COMPLETED
        assert probe_media(second.output_path)["duration"] > 0 and first.output_path.exists()
        assert engine.preferences[:2] == [("live",), ("best",)]
        broadcast[0] = "two"
        service.request_inspection("alpha")
        wait_for(recording)
        assert service._sessions["alpha"].broadcast_id == "two"
    finally:
        service.close()


@pytest.mark.parametrize("keep,cleanup_failure", [(False, False), (True, False), (False, True)])
def test_retention_and_recovery(synthetic_ts, tmp_path, monkeypatch, keep, cleanup_failure):
    class LocalEngine:
        def record_to_file(self, url, preferences, path, stop, on_recording, **kwargs):
            path.write_bytes(synthetic_ts.read_bytes())
            on_recording()
            stop.wait(10)
            return RecordingResult(path, path.stat().st_size, 0, "STOP", "live")
    session, store = make_session(tmp_path, LocalEngine(), 0)
    session.config = replace(session.config, keep_original_segments=keep)
    original = Path.unlink
    def unlink(path, *args, **kwargs):
        if cleanup_failure and path.name == "segment_001.ts":
            raise PermissionError("injected")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "unlink", unlink)
    session.start()
    wait_for(lambda: session.status == SessionStatus.RECORDING)
    assert session.stop(25) and session.status == SessionStatus.COMPLETED
    source = session.output_path.parent / "segment_001.ts"
    assert source.exists() == (keep or cleanup_failure)
    state = store.pipeline_details(session.session_id)["segments"][0]["cleanup_state"]
    assert state == ("RETAINED" if keep else "DELETE_PENDING" if cleanup_failure else "DELETED")
    assert not store.recover_startup()
    assert store.list_history()[0]["status"] == "COMPLETED"
