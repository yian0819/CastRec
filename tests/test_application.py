import logging
import threading
import time
from pathlib import Path

import pytest

from twitcasting_recorder.api_client import LiveResult, LiveStatus
from twitcasting_recorder.application import RecorderService, validate_configuration
from twitcasting_recorder.config import AppConfig, StreamerConfig
from twitcasting_recorder.engine import EngineError, ProbeResult, RecordingResult
from twitcasting_recorder.file_manager import create_broadcast_path
from twitcasting_recorder.media import MediaValidation
from twitcasting_recorder.persistence import PersistenceError, SQLiteStore
from twitcasting_recorder.session import SessionStatus


class FakeApi:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def inspect(self, screen_id):
        self.calls.append(screen_id)
        return self.result


class FakeReader:
    def close(self):
        pass


class FakeEngine:
    def __init__(self):
        self.probe_calls = []
        self.record_calls = []

    def probe(self, url):
        self.probe_calls.append(url)
        return ProbeResult(("quality_a", "quality_b"))

    def record_to_file(self, url, preferences, output_path, stop_event,
                       *, on_reader_open=None, on_recording=None, close_reader=None,
                       on_reader_closed=None, **kwargs):
        self.record_calls.append((url, preferences, output_path))
        reader = FakeReader()
        if on_reader_open:
            on_reader_open(reader)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("xb") as output:
            output.write(b"synthetic test media")
            output.flush()
            if on_recording:
                on_recording()
            stop_event.wait(3)
        if close_reader:
            close_reader(reader)
        else:
            reader.close()
        if on_reader_closed:
            on_reader_closed()
        return RecordingResult(output_path, output_path.stat().st_size, 0)


def make_config(data_dir: Path, *, enabled=True, streamers=None, interval=5):
    configured = tuple(streamers) if streamers is not None else (
        StreamerConfig("example_user", enabled, ("quality_a",)),
    )
    return AppConfig(data_dir, "Asia/Kuala_Lumpur", interval, configured)


def live_result(status, movie_id="movie-1"):
    return LiveResult(status, "example_user", movie_id if status == LiveStatus.LIVE else None,
                      f"test {status.value}")


def wait_for(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


@pytest.mark.parametrize("status", [LiveStatus.UNKNOWN, LiveStatus.ERROR, LiveStatus.OFFLINE])
def test_non_live_or_error_state_never_starts_recording(tmp_path, status):
    api = FakeApi(live_result(status))
    engine = FakeEngine()
    service = RecorderService(make_config(tmp_path / "data"), object(), api_client=api,
                              engine=engine, logger=logging.getLogger("test.nonlive"))

    service.start_monitoring()
    assert wait_for(lambda: bool(api.calls))
    assert service.stop_monitoring(timeout=3)

    assert engine.record_calls == []
    assert not (tmp_path / "data" / "recordings").exists()
    assert service.snapshot()["live_status"] == status.value


def test_manual_stop_releases_service_lock_while_retry_confirmation_exits(tmp_path):
    service = RecorderService(make_config(tmp_path / "data"), object(), api_client=FakeApi(None),
                              engine=FakeEngine(), logger=logging.getLogger("test.stop_retry"))
    stopping = threading.Event()
    entered = threading.Event()

    def confirm():
        with service._observation_changed:
            entered.set()
            service._confirm_retry("example_user", "movie-1", stopping)

    worker = threading.Thread(target=confirm)
    worker.start()
    assert entered.wait(2)

    class Session:
        def stop(self, timeout, reason):
            assert reason == "USER_STOP"
            stopping.set()
            worker.join(timeout)
            return not worker.is_alive()

    service._sessions["example_user"] = Session()
    try:
        assert service.stop_recording("example_user", timeout=1)
    finally:
        stopping.set()
        worker.join(2)
        service._sessions.clear()
        service.close()


def test_live_state_starts_one_independent_session_and_stops_it(tmp_path):
    api = FakeApi(live_result(LiveStatus.LIVE))
    engine = FakeEngine()
    service = RecorderService(make_config(tmp_path / "data"), object(), api_client=api,
                              engine=engine, logger=logging.getLogger("test.live"),
                              media_validator=lambda path: MediaValidation(True, "fake valid", "mpegts", 1.0))

    service.start_monitoring()
    assert wait_for(lambda: len(engine.record_calls) == 1)
    assert wait_for(lambda: service.snapshot()["session"]["status"] == SessionStatus.RECORDING.value)
    assert service.stop_monitoring(timeout=3)

    snapshot = service.snapshot()
    assert len(engine.record_calls) == 1
    assert snapshot["session"]["status"] == SessionStatus.COMPLETED.value
    assert Path(snapshot["session"]["output_path"]).is_file()
    assert snapshot["session"]["broadcast_id"] == "movie-1"
    persisted = SQLiteStore(service.config.data_dir).list_history()[0]
    assert persisted["session_id"] == snapshot["session"]["session_id"]
    assert persisted["status"] == "COMPLETED"
    assert persisted["started_at"] and persisted["ended_at"]
    assert persisted["output_path"] == snapshot["session"]["output_path"]


def test_probe_only_calls_streamlink_after_confirmed_live(tmp_path):
    api = FakeApi(live_result(LiveStatus.UNKNOWN))
    engine = FakeEngine()
    service = RecorderService(make_config(tmp_path / "data"), object(), api_client=api,
                              engine=engine, logger=logging.getLogger("test.probe"))

    report = service.probe()

    assert report.live_result.status == LiveStatus.UNKNOWN
    assert report.stream_probe is None
    assert engine.probe_calls == []


def test_probe_lists_real_adapter_stream_names_when_live(tmp_path):
    api = FakeApi(live_result(LiveStatus.LIVE))
    engine = FakeEngine()
    service = RecorderService(make_config(tmp_path / "data"), object(), api_client=api,
                              engine=engine, logger=logging.getLogger("test.probe.live"))

    report = service.probe()

    assert report.stream_probe.stream_names == ("quality_a", "quality_b")
    assert engine.probe_calls == ["https://twitcasting.tv/example_user"]


def test_sqlite_is_authoritative_for_cli_and_service_streamer_list(tmp_path):
    config_path = tmp_path / "config.json"
    payload = {
        "timezone": "Asia/Kuala_Lumpur",
        "paths": {"data_dir": str(tmp_path / "data")},
        "monitor": {"poll_interval_seconds": 5},
        "media": {"minimum_free_space_gb": 1, "low_disk_action": "STOP_SAFELY"},
        "streamers": [{"screen_id": "legacy_json", "enabled": True, "quality_preference": []}],
    }
    config_path.write_text(__import__("json").dumps(payload), encoding="utf-8")
    SQLiteStore(tmp_path / "data").replace_streamers([
        StreamerConfig("sqlite_owner", False, ("720p",)),
    ])

    effective = validate_configuration(config_path)
    service = RecorderService(effective, object(), api_client=FakeApi(live_result(LiveStatus.OFFLINE)),
                              engine=FakeEngine(), logger=logging.getLogger("test.sqlite.authority"))

    assert effective.streamers == (StreamerConfig("sqlite_owner", False, ("720p",)),)
    assert service.streamer_ids == ("sqlite_owner",)
    assert service.enabled_streamer_ids == ()
    assert service.close()


def test_configuration_validation_fails_closed_when_database_stat_is_denied(tmp_path, monkeypatch):
    import json

    config_path = tmp_path / "config.json"
    data_dir = tmp_path / "data"
    database_path = data_dir / "database" / "recorder.sqlite3"
    database_path.parent.mkdir(parents=True)
    database_path.touch()
    config_path.write_text(json.dumps({
        "paths": {"data_dir": str(data_dir)},
        "monitor": {"poll_interval_seconds": 30},
        "streamers": [{"screen_id": "json_owner", "enabled": True}],
    }), encoding="utf-8")
    original_stat = Path.stat

    def denied_stat(path, *args, **kwargs):
        if path == database_path:
            raise PermissionError("simulated database ACL denial")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", denied_stat)
    with pytest.raises(PersistenceError, match="Could not access persisted streamer database"):
        validate_configuration(config_path)


def test_m1_refuses_multiple_enabled_streamers_without_scheduler(tmp_path):
    streamers = (
        StreamerConfig("one", True, ("quality_a",)),
        StreamerConfig("two", True, ("quality_a",)),
    )
    api = FakeApi(live_result(LiveStatus.LIVE))
    service = RecorderService(make_config(tmp_path / "data", streamers=streamers, interval=0.05), object(),
                              api_client=api, engine=FakeEngine(),
                              logger=logging.getLogger("test.multi_streamer"))
    service.start_monitoring()
    assert wait_for(lambda: len(api.calls) >= 2)
    assert service.stop_monitoring(timeout=3)
    assert set(api.calls) == {"one", "two"}


def test_repeated_broadcast_output_path_never_overwrites(tmp_path):
    data_dir = tmp_path / "data"
    first = create_broadcast_path(data_dir, "example_user", "movie-1", "Asia/Kuala_Lumpur")
    first.write_bytes(b"existing recording")
    second = create_broadcast_path(data_dir, "example_user", "movie-1", "Asia/Kuala_Lumpur")

    assert first != second
    assert first.read_bytes() == b"existing recording"
    assert second.name == "recording.ts"


class PerStreamerApi:
    def __init__(self, results):
        self.results = results
        self.calls = []
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    def inspect(self, screen_id):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(0.01)
            self.calls.append(screen_id)
            value = self.results[screen_id]
            return LiveResult(value.status, screen_id, value.broadcast_id, value.message)
        finally:
            with self.lock:
                self.active -= 1


def two_streamer_config(data_dir, *, enabled=(True, True)):
    return make_config(data_dir, interval=0.05, streamers=(
        StreamerConfig("alpha", enabled[0], ("quality_a",)),
        StreamerConfig("bravo", enabled[1], ("quality_a",)),
    ))


def test_two_live_streamers_record_concurrently_and_have_independent_snapshots(tmp_path):
    api = PerStreamerApi({
        "alpha": live_result(LiveStatus.LIVE, "movie-a"),
        "bravo": live_result(LiveStatus.LIVE, "movie-b"),
    })
    engine = FakeEngine()
    service = RecorderService(two_streamer_config(tmp_path / "data"), object(), api_client=api,
                              engine=engine, logger=logging.getLogger("test.m3.two_live"),
                              media_validator=lambda _: MediaValidation(True, "valid", "mpegts", 1.0))

    service.start_monitoring()
    assert wait_for(lambda: len(engine.record_calls) == 2)
    assert wait_for(lambda: all(
        item["session"] and item["session"]["status"] == SessionStatus.RECORDING.value
        for item in service.snapshot()["streamers"].values()
    ))
    snapshot = service.snapshot()
    assert set(snapshot["streamers"]) == {"alpha", "bravo"}
    assert {value["session"]["broadcast_id"] for value in snapshot["streamers"].values()} == {
        "movie-a", "movie-b"
    }
    assert len({value["session"]["output_path"] for value in snapshot["streamers"].values()}) == 2
    assert api.max_active == 1  # one shared API coordinator; media workers run independently
    assert service.stop_monitoring(timeout=3)
    assert all(value["session"]["status"] == SessionStatus.COMPLETED.value
               for value in service.snapshot()["streamers"].values())


def test_one_streamer_session_failure_does_not_stop_other_streamer(tmp_path):
    class SelectiveFailureEngine(FakeEngine):
        def record_to_file(self, url, *args, **kwargs):
            if "alpha" in url:
                self.record_calls.append((url, args[0], args[1]))
                raise EngineError("synthetic alpha reader error")
            return super().record_to_file(url, *args, **kwargs)

    api = PerStreamerApi({
        "alpha": live_result(LiveStatus.LIVE, "movie-a"),
        "bravo": live_result(LiveStatus.LIVE, "movie-b"),
    })
    service = RecorderService(two_streamer_config(tmp_path / "data"), object(), api_client=api,
                              engine=SelectiveFailureEngine(),
                              logger=logging.getLogger("test.m3.failure_isolation"),
                              media_validator=lambda _: MediaValidation(True, "valid", "mpegts", 1.0))

    service.start_monitoring()
    assert wait_for(lambda: service.snapshot()["streamers"]["alpha"]["session"] is not None)
    assert wait_for(lambda: service.snapshot()["streamers"]["bravo"]["session"] is not None)
    assert wait_for(lambda: service.snapshot()["streamers"]["alpha"]["session"]["status"]
                    == SessionStatus.ERROR.value)
    assert wait_for(lambda: service.snapshot()["streamers"]["bravo"]["session"]["status"]
                    == SessionStatus.RECORDING.value)
    assert service.stop_monitoring(timeout=3)
    snapshot = service.snapshot()["streamers"]
    assert snapshot["alpha"]["session"]["status"] == SessionStatus.ERROR.value
    assert snapshot["bravo"]["session"]["status"] == SessionStatus.COMPLETED.value


def test_non_live_states_for_multiple_streamers_never_start_sessions(tmp_path):
    api = PerStreamerApi({
        "alpha": live_result(LiveStatus.LIVE, "movie-a"),
        "bravo": live_result(LiveStatus.UNKNOWN),
    })
    service = RecorderService(two_streamer_config(tmp_path / "data"), object(), api_client=api,
                              engine=FakeEngine(), logger=logging.getLogger("test.m3.fail_closed"),
                              media_validator=lambda _: MediaValidation(True, "valid", "mpegts", 1.0))

    service.start_monitoring()
    assert wait_for(lambda: len(api.calls) >= 2)
    assert wait_for(lambda: service.snapshot()["streamers"]["alpha"]["session"] is not None)
    assert service.stop_streamer("bravo", timeout=1)
    assert service.stop_monitoring(timeout=3)
    snapshot = service.snapshot()["streamers"]
    assert snapshot["alpha"]["session"]["status"] == SessionStatus.COMPLETED.value
    assert snapshot["bravo"]["session"] is None
    assert snapshot["bravo"]["live_status"] == LiveStatus.UNKNOWN.value


def test_disable_and_reenable_streamer_runtime(tmp_path):
    api = PerStreamerApi({
        "alpha": live_result(LiveStatus.LIVE, "movie-a"),
        "bravo": live_result(LiveStatus.OFFLINE),
    })
    service = RecorderService(two_streamer_config(tmp_path / "data", enabled=(True, False)), object(),
                              api_client=api, engine=FakeEngine(),
                              logger=logging.getLogger("test.m3.enable_disable"))

    service.start_monitoring()
    assert wait_for(lambda: "alpha" in api.calls)
    assert service.disable_streamer("alpha", timeout=3)
    assert service.snapshot()["streamers"]["alpha"]["enabled"] is False
    service.enable_streamer("bravo")
    assert wait_for(lambda: "bravo" in api.calls)
    assert service.snapshot()["streamers"]["bravo"]["enabled"] is True
    assert service.stop_monitoring(timeout=3)
    restarted = RecorderService(two_streamer_config(tmp_path / "data", enabled=(True, False)), object(),
                                api_client=api, engine=FakeEngine(),
                                logger=logging.getLogger("test.m3.enable_disable.restart"))
    assert restarted.snapshot()["streamers"]["alpha"]["enabled"] is False
    assert restarted.snapshot()["streamers"]["bravo"]["enabled"] is True
    assert restarted.close()


def test_repeated_live_observation_does_not_duplicate_broadcast_session(tmp_path):
    api = FakeApi(live_result(LiveStatus.LIVE, "movie-repeat"))
    engine = FakeEngine()
    config = make_config(tmp_path / "data", interval=0.05)
    service = RecorderService(config, object(), api_client=api, engine=engine,
                              logger=logging.getLogger("test.m3.deduplicate"),
                              media_validator=lambda _: MediaValidation(True, "valid", "mpegts", 1.0))

    service.start_monitoring()
    assert wait_for(lambda: len(api.calls) >= 3)
    assert len(engine.record_calls) == 1
    assert service.stop_monitoring(timeout=3)
    assert service.snapshot()["streamers"]["example_user"]["session"]["broadcast_id"] == "movie-repeat"
