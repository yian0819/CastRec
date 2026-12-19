import logging
import threading
import time
from pathlib import Path

import pytest

from twitcasting_recorder.engine import EngineError, RecordingResult, StreamlinkEngine
from twitcasting_recorder.media import MediaValidation
from twitcasting_recorder.session import RecordingSession, SessionStatePersistenceError, SessionStatus


def ts_packet():
    return bytes([0x47]) + bytes(187)


class Reader:
    def __init__(self):
        self.close_calls = 0

    def close(self):
        self.close_calls += 1


class FakeEngine:
    def __init__(self, *, fail=False):
        self.reader = Reader()
        self.fail = fail

    def record_to_file(self, url, preferences, path, stop_event, *, on_reader_open,
                       on_recording, close_reader, on_reader_closed, **kwargs):
        on_reader_open(self.reader)
        path.parent.mkdir(parents=True, exist_ok=True)
        if self.fail:
            raise EngineError("synthetic reader failure")
        with path.open("xb") as output:
            output.write(ts_packet())
            on_recording()
            stop_event.wait(2)
        close_reader(self.reader)
        on_reader_closed()
        return RecordingResult(path, path.stat().st_size, 0)


def create_session(path, engine, validator=None, state_callback=None, logger=None):
    return RecordingSession(
        screen_id="tester", broadcast_id="movie-1", stream_url="hls://local",
        quality_preference=("live",), output_path=path, engine=engine,
        logger=logger or logging.getLogger("test.session.m2"),
        media_validator=validator or (lambda _: MediaValidation(True, "valid", "mpegts", 1.0)),
        state_callback=state_callback,
    )


def wait_for(predicate):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_success_validates_part_then_atomically_finalizes_once(tmp_path):
    final = tmp_path / "recording.ts"
    engine = FakeEngine()
    session = create_session(final, engine)
    session.start()
    assert wait_for(lambda: session.status == SessionStatus.RECORDING)
    assert session.snapshot()["output_path"].endswith("recording.ts.part")

    assert session.stop(timeout=2)
    assert session.stop(timeout=2)
    assert session.status == SessionStatus.COMPLETED
    assert session.snapshot()["output_path"] == str(final)
    assert engine.reader.close_calls == 1
    assert final.read_bytes() == ts_packet()
    assert not (tmp_path / "recording.ts.part").exists()


def test_stop_before_start_is_idempotent_and_creates_no_file(tmp_path):
    final = tmp_path / "recording.ts"
    session = create_session(final, FakeEngine())

    assert session.stop(timeout=0.01)
    assert session.stop(timeout=0.01)
    assert session.status == SessionStatus.ERROR
    assert "no output could be validated" in session.error
    assert not final.exists()
    assert not (tmp_path / "recording.ts.part").exists()


def test_initial_state_persistence_failure_prevents_recording_start(tmp_path):
    def fail_persistence(_snapshot):
        raise OSError("db unavailable")

    session = create_session(tmp_path / "recording.ts", FakeEngine(), state_callback=fail_persistence)

    with pytest.raises(SessionStatePersistenceError, match="SQLite session state update failed"):
        session.start()

    assert session.status == SessionStatus.NEEDS_REVIEW
    assert not session._thread.is_alive()
    assert not (tmp_path / "recording.ts.part").exists()


def test_database_failure_during_completed_commit_never_reports_success(tmp_path):
    final = tmp_path / "recording.ts"
    persisted_statuses = []

    def fail_completed_commit(snapshot):
        persisted_statuses.append(snapshot["status"])
        if snapshot["status"] == "COMPLETED":
            raise OSError("database write failed")

    session = create_session(final, FakeEngine(), state_callback=fail_completed_commit)
    session.start()
    assert wait_for(lambda: session.status == SessionStatus.RECORDING)
    assert session.stop(timeout=2)
    assert wait_for(lambda: session.status == SessionStatus.NEEDS_REVIEW)
    session._thread.join(2)

    assert session.status == SessionStatus.NEEDS_REVIEW
    assert final.is_file()  # validated media is preserved despite the DB failure
    assert session.snapshot()["output_path"] == str(final)
    assert "SQLite session state update failed" in session.error
    assert "COMPLETED" in persisted_statuses
    assert persisted_statuses[-1] == "NEEDS_REVIEW"


def test_real_sqlite_completed_update_failure_preserves_file_and_recovers_review(tmp_path):
    from twitcasting_recorder.persistence import SQLiteStore

    data_dir = tmp_path / "data"
    store = SQLiteStore(data_dir, media_validator=lambda _: MediaValidation(True, "valid", "mpegts", 1.0))
    with store._connect() as db:
        db.execute("CREATE TRIGGER reject_completed BEFORE UPDATE OF status ON sessions "
                   "WHEN NEW.status='COMPLETED' BEGIN SELECT RAISE(ABORT, 'injected final write failure'); END")

    final = data_dir / "recordings" / "tester" / "movie-1" / "recording.ts"
    session = create_session(final, FakeEngine(), state_callback=store.save_session)
    session.start()
    assert wait_for(lambda: session.status == SessionStatus.RECORDING)
    assert session.stop(timeout=2)
    session._thread.join(2)

    row = next(item for item in store.list_history() if item["session_id"] == session.session_id)
    assert final.is_file()
    assert final.read_bytes() == ts_packet()
    assert session.status == SessionStatus.NEEDS_REVIEW
    assert row["status"] == "NEEDS_REVIEW"
    assert "SQLite session state update failed" in session.error
    assert "injected final write failure" not in row["error"]

    reopened = SQLiteStore(data_dir, media_validator=lambda _: MediaValidation(True, "valid", "mpegts", 1.0))
    reopened.recover_startup()
    recovered = next(item for item in reopened.list_history() if item["session_id"] == session.session_id)
    assert recovered["status"] == "NEEDS_REVIEW"
    assert recovered["output_path"] == str(final)
    assert final.is_file()


def test_sqlite_state_is_verified_after_commit_then_callback_raises(tmp_path):
    from twitcasting_recorder.persistence import SQLiteStore

    data_dir = tmp_path / "data"
    store = SQLiteStore(data_dir, media_validator=lambda _: MediaValidation(True, "valid", "mpegts", 1.0))
    original_save = store.save_session
    raised_after_commit = False

    def commit_then_raise(snapshot):
        nonlocal raised_after_commit
        original_save(snapshot)
        if snapshot["status"] == "COMPLETED" and not raised_after_commit:
            raised_after_commit = True
            raise OSError("simulated post-commit close failure")

    final = data_dir / "recordings" / "tester" / "movie-1" / "recording.ts"
    session = create_session(final, FakeEngine(), state_callback=commit_then_raise)
    session.start()
    assert wait_for(lambda: session.status == SessionStatus.RECORDING)
    assert session.stop(timeout=2)
    session._thread.join(2)

    row = next(item for item in store.list_history() if item["session_id"] == session.session_id)
    assert raised_after_commit
    assert session.status == SessionStatus.NEEDS_REVIEW
    assert row["status"] == "NEEDS_REVIEW"  # follow-up review state was durably committed
    assert final.is_file()


def test_real_recording_exception_is_redacted_in_log_and_sqlite(tmp_path):
    from twitcasting_recorder.logging_config import create_app_logger
    from twitcasting_recorder.persistence import SQLiteStore

    data_dir = tmp_path / "data"
    store = SQLiteStore(data_dir)
    logger = create_app_logger(data_dir, name=f"test.redaction.{tmp_path.name}")
    error = ("client_secret=secret_marker_92 access_token=token_marker_73 "
             "Authorization: Basic dXNlcjpzZWNyZXQ= Basic YW5vdGhlcl9zZWNyZXQ=")

    class SensitiveFailureEngine:
        def record_to_file(self, *args, **kwargs):
            raise EngineError(error)

    session = create_session(data_dir / "recordings" / "alpha" / "movie" / "recording.ts",
                             SensitiveFailureEngine(), state_callback=store.save_session, logger=logger)
    session.start()
    session._thread.join(2)
    logger.error("exception path", exc_info=(RuntimeError, RuntimeError(error), None))
    for handler in logger.handlers:
        handler.flush()
    log_path = data_dir / "logs" / "recorder.log"
    log_text = log_path.read_text(encoding="utf-8")
    persisted_error = next(item for item in store.list_history()
                           if item["session_id"] == session.session_id)["error"]

    for credential in ("secret_marker_92", "token_marker_73", "dXNlcjpzZWNyZXQ=", "YW5vdGhlcl9zZWNyZXQ="):
        assert credential not in log_text
        assert credential not in persisted_error
    assert "<redacted>" in log_text
    assert "<redacted>" in persisted_error
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)


def test_reader_error_is_error_and_partial_temp_is_preserved(tmp_path):
    final = tmp_path / "recording.ts"
    session = create_session(final, FakeEngine(fail=True))
    session.start()
    session._thread.join(2)

    assert session.status == SessionStatus.ERROR
    assert "synthetic reader failure" in session.error
    assert not final.exists()


def test_ffprobe_validation_failure_never_publishes_final_file(tmp_path):
    final = tmp_path / "recording.ts"
    session = create_session(final, FakeEngine(),
                             validator=lambda _: MediaValidation(False, "FFprobe rejected media"))
    session.start()
    assert wait_for(lambda: session.status == SessionStatus.RECORDING)
    assert session.stop(timeout=2)

    assert session.status == SessionStatus.ERROR
    assert session.error == "FFprobe rejected media"
    assert not final.exists()
    assert (tmp_path / "recording.ts.part").is_file()


def test_final_path_collision_preserves_existing_file(tmp_path):
    final = tmp_path / "recording.ts"
    final.write_bytes(b"keep")
    session = create_session(final, FakeEngine())
    session.start()
    assert wait_for(lambda: session.status == SessionStatus.RECORDING)
    assert session.stop(timeout=2)

    assert session.status == SessionStatus.ERROR
    assert final.read_bytes() == b"keep"
    assert (tmp_path / "recording.ts.part").is_file()


def test_reader_close_error_is_reported_not_success(tmp_path):
    class BadReader(Reader):
        def close(self):
            self.close_calls += 1
            raise OSError("close failed")

    class BadCloseEngine(FakeEngine):
        def __init__(self):
            super().__init__()
            self.reader = BadReader()

    final = tmp_path / "recording.ts"
    session = create_session(final, BadCloseEngine())
    session.start()
    assert wait_for(lambda: session.status == SessionStatus.RECORDING)
    assert session.stop(timeout=2)

    assert session.status == SessionStatus.ERROR
    assert "reader close failed" in session.error
    assert not final.exists()
    assert (tmp_path / "recording.ts.part").is_file()


def test_stop_timeout_is_bounded_while_reader_close_is_slow(tmp_path):
    class SlowReader(Reader):
        def close(self):
            self.close_calls += 1
            time.sleep(0.2)

    class SlowEngine(FakeEngine):
        def __init__(self):
            super().__init__()
            self.reader = SlowReader()

    final = tmp_path / "recording.ts"
    engine = SlowEngine()
    session = create_session(final, engine)
    session.start()
    assert wait_for(lambda: session.status == SessionStatus.RECORDING)

    started = time.monotonic()
    assert session.stop(timeout=0.01) is False
    assert time.monotonic() - started < 0.15
    assert wait_for(lambda: session.status in (SessionStatus.COMPLETED, SessionStatus.ERROR))
    assert engine.reader.close_calls == 1


def test_reader_read_exception_is_reported_and_reader_closed(tmp_path):
    class BadReader:
        def __init__(self):
            self.closed = False

        def read(self, size):
            raise RuntimeError("synthetic reader error")

        def close(self):
            self.closed = True

    class Stream:
        def __init__(self, reader):
            self.reader = reader

        def open(self):
            return self.reader

    reader = BadReader()
    engine = StreamlinkEngine(session_factory=lambda: type("S", (), {
        "streams": lambda self, url: {"live": Stream(reader)}
    })())
    final = tmp_path / "recording.ts"
    session = create_session(final, engine)
    session.start()
    session._thread.join(2)

    assert session.status == SessionStatus.ERROR
    assert "RuntimeError" in session.error
    assert reader.closed
    assert not final.exists()
