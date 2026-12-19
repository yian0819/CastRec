import os
import subprocess
import sys
from pathlib import Path

import pytest

from twitcasting_recorder.config import StreamerConfig
from twitcasting_recorder.media import MediaValidation
from twitcasting_recorder.persistence import (
    DataDirectoryLock, InstanceAlreadyRunningError, PersistenceError, SQLiteStore,
)


def test_streamer_and_session_history_survive_store_reopen_without_credentials(tmp_path):
    data_dir = tmp_path / "data"
    first = SQLiteStore(data_dir)
    first.replace_streamers([StreamerConfig("alpha", False, ("best", "720p"))])
    first.save_session({
        "session_id": "session-1", "screen_id": "alpha", "broadcast_id": "movie-1",
        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": "2026-12-16T10:04:00+00:00",
        "status": "COMPLETED", "error": None, "output_path": str(data_dir / "recording.ts"),
    })

    reopened = SQLiteStore(data_dir)
    streamer = reopened.list_streamers()[0]
    assert streamer["screen_id"] == "alpha"
    assert streamer["enabled"] == 0
    assert streamer["quality_preference"] == '["best", "720p"]'
    assert streamer["updated_at"]
    record = reopened.list_history()[0]
    assert (record["status"], record["started_at"], record["ended_at"]) == (
        "COMPLETED", "2026-12-16T10:00:00+00:00", "2026-12-16T10:04:00+00:00"
    )
    assert record["output_path"] == str(data_dir / "recording.ts")


def test_persisted_session_errors_redact_credentials(tmp_path):
    store = SQLiteStore(tmp_path / "data")
    store.save_session({
        "session_id": "redact", "screen_id": "alpha", "broadcast_id": "movie-1",
        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": "2026-12-16T10:01:00+00:00",
        "status": "ERROR", "error": "client_secret=secret-value access_token=token-value "
        "Authorization: Basic dXNlcjpzZWNyZXQ", "output_path": "C:/recording.ts.part",
    })
    row = store.list_history()[0]
    assert "secret-value" not in row["error"]
    assert "token-value" not in row["error"]
    assert "dXNlcjpzZWNyZXQ" not in row["error"]
    assert "<redacted>" in row["error"]


def test_sqlite_write_failure_is_reported(tmp_path, monkeypatch):
    import twitcasting_recorder.persistence as persistence

    store = SQLiteStore(tmp_path / "data")
    original_connect = persistence.sqlite3.connect

    def fail_database(*args, **kwargs):
        raise persistence.sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(persistence.sqlite3, "connect", fail_database)
    with pytest.raises(PersistenceError, match="SQLite connection failed"):
        store.set_streamer_enabled("alpha", False)
    monkeypatch.setattr(persistence.sqlite3, "connect", original_connect)


def test_sqlite_writer_waits_for_other_transaction_without_losing_changes(tmp_path):
    import sqlite3
    import threading
    from concurrent.futures import ThreadPoolExecutor, TimeoutError

    store = SQLiteStore(tmp_path / "data")
    store.replace_streamers([StreamerConfig("alpha", True, ("best",))])
    blocker = sqlite3.connect(store.database_path)
    entered = threading.Event()
    try:
        blocker.execute("BEGIN IMMEDIATE")
        blocker.execute("UPDATE streamers SET quality_preference=? WHERE screen_id=?",
                        ('["720p"]', "alpha"))
        def update():
            entered.set()
            store.set_streamer_enabled("alpha", False)

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(update)
            assert entered.wait(2)
            try:
                with pytest.raises(TimeoutError):
                    future.result(timeout=0.15)
            finally:
                blocker.commit()
            future.result(timeout=5)
        row = store.list_streamers()[0]
        assert row["enabled"] == 0 and row["quality_preference"] == '["720p"]'
    finally:
        blocker.close()


def test_save_session_checks_database_after_post_commit_cleanup_error(tmp_path, monkeypatch):
    from contextlib import contextmanager

    store = SQLiteStore(tmp_path / "data")
    original_connect = store._connect
    failed_once = False

    @contextmanager
    def fail_after_commit_once():
        nonlocal failed_once
        with original_connect() as db:
            yield db
        if not failed_once:
            failed_once = True
            raise OSError("simulated connection cleanup error after commit")

    monkeypatch.setattr(store, "_connect", fail_after_commit_once)
    snapshot = {
        "session_id": "post-commit", "screen_id": "alpha", "broadcast_id": "movie-1",
        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": "2026-12-16T10:01:00+00:00",
        "status": "COMPLETED", "error": None, "output_path": "C:/recording.ts",
    }

    store.save_session(snapshot)

    assert failed_once
    monkeypatch.setattr(store, "_connect", original_connect)
    row = store.list_history()[0]
    assert row["status"] == "COMPLETED"
    assert row["output_path"] == snapshot["output_path"]


def test_session_and_transition_rows_rollback_together(tmp_path):
    store = SQLiteStore(tmp_path / "data")
    with store._connect() as db:
        db.execute("CREATE TRIGGER reject_transition BEFORE INSERT ON state_transitions "
                   "BEGIN SELECT RAISE(ABORT, 'injected failure'); END")

    with pytest.raises(PersistenceError, match="SQLite operation failed"):
        store.save_session({
            "session_id": "transaction", "screen_id": "alpha", "broadcast_id": "movie-1",
            "started_at": "2026-12-16T10:00:00+00:00", "ended_at": None,
            "status": "STARTING", "error": None, "output_path": "C:/recording.ts.part",
        })

    assert store.list_history() == []


def test_crash_recovery_marks_active_session_for_review_and_preserves_partial(tmp_path):
    data_dir = tmp_path / "data"
    partial = data_dir / "recordings" / "alpha" / "movie-1" / "recording.ts.part"
    partial.parent.mkdir(parents=True)
    partial.write_bytes(b"partial unverified media")
    store = SQLiteStore(data_dir)
    store.save_session({
        "session_id": "interrupted", "screen_id": "alpha", "broadcast_id": "movie-1",
        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": None,
        "status": "RECORDING", "error": None, "output_path": str(partial),
    })

    restarted = SQLiteStore(data_dir)
    recovered = restarted.recover_startup()
    history = restarted.list_history()

    assert any(item["result"] == "NEEDS_REVIEW" for item in recovered)
    assert history[0]["status"] == "NEEDS_REVIEW"
    assert "restarted" in history[0]["error"]
    assert partial.read_bytes() == b"partial unverified media"
    assert not partial.with_suffix("").exists()
    assert len([item for item in restarted.list_history() if item["output_path"] == str(partial)]) == 1


@pytest.mark.parametrize("file_state, expected_detail", [
    ("missing", "file missing"),
    ("corrupt", "TS packet boundary invalid"),
])
def test_completed_rows_with_missing_or_corrupt_files_become_needs_review(
        tmp_path, file_state, expected_detail):
    data_dir = tmp_path / "data"
    output = data_dir / "recordings" / "alpha" / "movie-1" / "recording.ts"
    output.parent.mkdir(parents=True)
    if file_state == "corrupt":
        output.write_bytes(b"not-a-complete-ts-packet")
    store = SQLiteStore(data_dir, media_validator=lambda _: MediaValidation(True, "valid", "mpegts", 1))
    store.save_session({
        "session_id": file_state, "screen_id": "alpha", "broadcast_id": "movie-1",
        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": "2026-12-16T10:01:00+00:00",
        "status": "COMPLETED", "error": None, "output_path": str(output),
    })

    recovery = store.recover_startup()
    row = store.list_history()[0]

    assert row["status"] == "NEEDS_REVIEW"
    assert expected_detail in row["error"]
    assert output.exists() is (file_state == "corrupt")
    assert recovery[0]["result"] == "NEEDS_REVIEW"


def test_active_row_missing_part_and_final_is_needs_review(tmp_path):
    data_dir = tmp_path / "data"
    partial = data_dir / "recordings" / "alpha" / "movie-1" / "recording.ts.part"
    store = SQLiteStore(data_dir)
    store.save_session({
        "session_id": "missing", "screen_id": "alpha", "broadcast_id": "movie-1",
        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": None,
        "status": "RECORDING", "error": None, "output_path": str(partial),
    })

    store.recover_startup()
    row = store.list_history()[0]
    assert row["status"] == "NEEDS_REVIEW"
    assert "missing" in row["error"]


def test_finalizing_production_final_path_is_revalidated_and_bad_file_preserved(tmp_path):
    data_dir = tmp_path / "data"
    partial = data_dir / "recordings" / "alpha" / "movie-1" / "recording.ts.part"
    final = partial.with_name("recording.ts")
    final.parent.mkdir(parents=True)
    final.write_bytes(b"bad TS")
    store = SQLiteStore(data_dir)
    store.save_session({
        "session_id": "bad-rename-window", "screen_id": "alpha", "broadcast_id": "movie-1",
        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": None,
        "status": "FINALIZING", "error": None, "output_path": str(final),
    })

    store.recover_startup()
    row = store.list_history()[0]
    assert row["status"] == "NEEDS_REVIEW"
    assert row["output_path"] == str(final)
    assert "TS packet boundary invalid" in row["error"]
    assert final.read_bytes() == b"bad TS"


def test_finalizing_production_final_path_is_revalidated_before_completed(tmp_path):
    data_dir = tmp_path / "data"
    partial = data_dir / "recordings" / "alpha" / "movie-1" / "recording.ts.part"
    final = partial.with_name("recording.ts")
    final.parent.mkdir(parents=True)
    final.write_bytes((b"\x47" + bytes(187)) * 2)
    store = SQLiteStore(data_dir, media_validator=lambda _: MediaValidation(True, "mock FFprobe valid", "mpegts", 1))
    store.save_session({
        "session_id": "rename-window", "screen_id": "alpha", "broadcast_id": "movie-1",
        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": None,
        "status": "FINALIZING", "error": None, "output_path": str(final),
    })

    recovery = store.recover_startup()
    row = store.list_history()[0]
    assert row["status"] == "COMPLETED"
    assert row["output_path"] == str(final)
    assert not row["error"]
    assert recovery[0]["result"] == "COMPLETED"
    assert final.is_file()


def test_finalizing_final_path_missing_is_needs_review_with_explicit_error(tmp_path):
    data_dir = tmp_path / "data"
    final = data_dir / "recordings" / "alpha" / "movie-1" / "recording.ts"
    store = SQLiteStore(data_dir)
    store.save_session({
        "session_id": "missing-final", "screen_id": "alpha", "broadcast_id": "movie-1",
        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": None,
        "status": "FINALIZING", "error": None, "output_path": str(final),
    })

    recovered = store.recover_startup()
    row = next(item for item in store.list_history() if item["session_id"] == "missing-final")
    assert row["status"] == "NEEDS_REVIEW"
    assert "Final output is missing" in row["error"]
    assert recovered[0]["result"] == "NEEDS_REVIEW"


def test_crash_before_rename_retains_part_and_marks_finalizing_row_for_review(tmp_path):
    data_dir = tmp_path / "data"
    final = data_dir / "recordings" / "alpha" / "movie-1" / "recording.ts"
    partial = final.with_name(final.name + ".part")
    partial.parent.mkdir(parents=True)
    partial.write_bytes(b"unverified part")
    store = SQLiteStore(data_dir)
    store.save_session({
        "session_id": "before-rename", "screen_id": "alpha", "broadcast_id": "movie-1",
        "started_at": "2026-12-16T10:00:00+00:00", "ended_at": None,
        "status": "FINALIZING", "error": None, "output_path": str(final),
    })

    recovered = store.recover_startup()
    row = next(item for item in store.list_history() if item["session_id"] == "before-rename")
    assert row["status"] == "NEEDS_REVIEW"
    assert row["output_path"] == str(partial)
    assert "partial output retained" in row["error"]
    assert partial.read_bytes() == b"unverified part"
    assert not final.exists()
    assert recovered[0]["result"] == "NEEDS_REVIEW"


def test_orphan_part_is_registered_and_preserved(tmp_path):
    data_dir = tmp_path / "data"
    orphan = data_dir / "recordings" / "alpha" / "movie-2" / "recording.ts.part"
    orphan.parent.mkdir(parents=True)
    original = b"orphan data must remain intact"
    orphan.write_bytes(original)
    store = SQLiteStore(data_dir)

    recovered = store.recover_startup()

    assert recovered[0]["path"] == str(orphan)
    assert recovered[0]["result"] == "NEEDS_REVIEW"
    assert orphan.read_bytes() == original
    assert store.list_history()[0]["status"] == "NEEDS_REVIEW"


def test_file_scan_permission_error_is_recorded_without_deleting_data(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    recordings = data_dir / "recordings"
    recordings.mkdir(parents=True)
    store = SQLiteStore(data_dir)
    original_scandir = os.scandir

    def denied_scan(path):
        if Path(path) == recordings:
            raise PermissionError("denied")
        return original_scandir(path)

    monkeypatch.setattr("twitcasting_recorder.persistence.os.scandir", denied_scan)
    recovered = store.recover_startup()
    assert recovered[0]["result"] == "NEEDS_REVIEW"
    assert "PermissionError" in recovered[0]["details"]
    assert recordings.is_dir()
    assert store.list_history()[0]["status"] == "NEEDS_REVIEW"


def test_data_directory_lock_rejects_second_process_then_releases(tmp_path):
    data_dir = tmp_path / "data"
    lock = DataDirectoryLock(data_dir).acquire()
    source = (
        "from twitcasting_recorder.persistence import DataDirectoryLock, InstanceAlreadyRunningError; "
        f"p={str(data_dir)!r}; "
        "\ntry:\n DataDirectoryLock(__import__('pathlib').Path(p)).acquire()\n"
        "except InstanceAlreadyRunningError as exc:\n print(str(exc)); raise SystemExit(3)\n"
        "print('ACQUIRED')"
    )
    environment = os.environ.copy()
    source_root = str(Path(__file__).resolve().parents[1] / "src")
    environment["PYTHONPATH"] = source_root + os.pathsep + environment.get("PYTHONPATH", "")
    try:
        denied = subprocess.run([sys.executable, "-c", source], capture_output=True, text=True,
                                timeout=10, check=False, env=environment)
        assert denied.returncode == 3
        assert "Another CastRec instance" in denied.stdout
    finally:
        lock.release()
    allowed = subprocess.run([sys.executable, "-c", source], capture_output=True, text=True,
                             timeout=10, check=False, env=environment)
    assert allowed.returncode == 0, allowed.stderr
    assert allowed.stdout.strip() == "ACQUIRED"


def test_lock_leases_in_same_process_release_independently(tmp_path):
    first = DataDirectoryLock(tmp_path / "data").acquire()
    second = DataDirectoryLock(tmp_path / "data").acquire()
    first.release()
    with DataDirectoryLock(tmp_path / "data"):
        second.release()
