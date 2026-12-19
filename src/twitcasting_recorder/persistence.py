"""SQLite history/recovery store and per-data-directory process lock."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from twitcasting_recorder.security import redact_sensitive_text


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PersistenceError(RuntimeError):
    """A durable application-state operation failed."""


def sqlite_detail(exc: sqlite3.Error) -> str:
    # Trigger messages can contain arbitrary user data. Only include SQLite's
    # own constraint/column diagnostics when they match the expected grammar.
    name = getattr(exc, "sqlite_errorname", type(exc).__name__)
    message = str(exc)
    if re.fullmatch(r"(?:UNIQUE|NOT NULL) constraint failed: [A-Za-z0-9_., ]+", message):
        return f"{name}: {message}"
    return name


def redact_persisted_error(value: str | None) -> str | None:
    return redact_sensitive_text(value)


class InstanceAlreadyRunningError(RuntimeError):
    """Another application process already owns this data directory."""


class DataDirectoryLock:
    """A Windows byte-range lock (or POSIX flock) shared by owners in-process."""

    _registry_lock = threading.RLock()
    _registry: dict[str, dict] = {}

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir).resolve()
        self.path = self.data_dir / ".recorder.lock"
        self._key = os.path.normcase(str(self.path))
        self._released = False

    def acquire(self) -> "DataDirectoryLock":
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with self._registry_lock:
            shared = self._registry.get(self._key)
            if shared:
                shared["references"] += 1
                return self
            handle = self.path.open("a+b")
            try:
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (OSError, ImportError) as exc:
                handle.close()
                raise InstanceAlreadyRunningError(
                    f"Another CastRec instance is using data directory: {self.data_dir}"
                ) from exc
            self._registry[self._key] = {"handle": handle, "references": 1}
        return self

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        with self._registry_lock:
            shared = self._registry.get(self._key)
            if not shared:
                return
            shared["references"] -= 1
            if shared["references"]:
                return
            handle = shared["handle"]
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                handle.close()
                self._registry.pop(self._key, None)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_exc):
        self.release()

    def __del__(self):
        try:
            self.release()
        except Exception:
            pass


class SQLiteStore:
    """Persist non-secret streamer settings, session history, and recovery events."""

    ACTIVE_STATES = ("STARTING", "RECORDING", "STOPPING", "FINALIZING", "RECONNECTING")

    def __init__(self, data_dir: Path, *, media_validator=None):
        self.data_dir = Path(data_dir)
        self.database_path = self.data_dir / "database" / "recorder.sqlite3"
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        if media_validator is None:
            from twitcasting_recorder.media import validate_transport_stream
            media_validator = validate_transport_stream
        self._media_validator = media_validator
        self._initialize()

    @contextmanager
    def _connect(self):
        connection = None
        try:
            connection = sqlite3.connect(self.database_path, timeout=15)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout=15000")
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            raise PersistenceError(f"SQLite connection failed ({sqlite_detail(exc)})") from exc
        try:
            yield connection
            connection.commit()
        except sqlite3.Error as exc:
            connection.rollback()
            raise PersistenceError(f"SQLite operation failed ({sqlite_detail(exc)})") from exc
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self):
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS streamers (
                    screen_id TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
                    quality_preference TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS streamer_profiles (
                    screen_id TEXT PRIMARY KEY COLLATE NOCASE,
                    user_id TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    image_url TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    screen_id TEXT NOT NULL,
                    broadcast_id TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    status TEXT NOT NULL,
                    error TEXT,
                    output_path TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_started_idx ON sessions(started_at DESC);
                CREATE TABLE IF NOT EXISTS state_transitions (
                    id INTEGER PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    changed_at TEXT NOT NULL,
                    reason TEXT
                );
                CREATE TABLE IF NOT EXISTS recovery_events (
                    id INTEGER PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    detected_at TEXT NOT NULL,
                    result TEXT NOT NULL,
                    details TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS app_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS recording_pipeline (
                    session_id TEXT PRIMARY KEY,
                    final_path TEXT NOT NULL,
                    temporary_path TEXT,
                    state TEXT NOT NULL,
                    error TEXT,
                    validation TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS segments (
                    session_id TEXT NOT NULL,
                    number INTEGER NOT NULL,
                    broadcast_id TEXT NOT NULL,
                    retry_number INTEGER NOT NULL,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    path TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    reason TEXT,
                    quality TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    engine_version TEXT NOT NULL,
                    probe TEXT,
                    exit_code INTEGER,
                    error_class TEXT,
                    PRIMARY KEY(session_id, number)
                );
                CREATE TABLE IF NOT EXISTS reconnect_attempts (
                    session_id TEXT NOT NULL,
                    number INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    state TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(session_id, number)
                );
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(recording_pipeline)")}
            if "validation" not in columns:
                db.execute("ALTER TABLE recording_pipeline ADD COLUMN validation TEXT")
            columns = {row[1] for row in db.execute("PRAGMA table_info(segments)")}
            if "exit_code" not in columns:
                db.execute("ALTER TABLE segments ADD COLUMN exit_code INTEGER")
            if "error_class" not in columns:
                db.execute("ALTER TABLE segments ADD COLUMN error_class TEXT")
            if "cleanup_state" not in columns:
                db.execute("ALTER TABLE segments ADD COLUMN cleanup_state TEXT NOT NULL DEFAULT 'RETAINED'")
            columns = {row[1] for row in db.execute("PRAGMA table_info(streamer_profiles)")}
            if "is_live" not in columns:
                db.execute("ALTER TABLE streamer_profiles ADD COLUMN is_live INTEGER")

    def save_profile(self, profile):
        with self._connect() as db:
            existing = db.execute("SELECT screen_id FROM streamer_profiles WHERE user_id=?",
                                  (profile.user_id,)).fetchone()
            if existing and existing["screen_id"].casefold() != profile.screen_id.casefold():
                db.execute("DELETE FROM streamer_profiles WHERE user_id=?", (profile.user_id,))
            db.execute("""INSERT INTO streamer_profiles
                (screen_id, user_id, name, image_url, updated_at, is_live) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(screen_id) DO UPDATE SET user_id=excluded.user_id,
                name=excluded.name, image_url=excluded.image_url, updated_at=excluded.updated_at,
                is_live=excluded.is_live""",
                       (profile.screen_id, profile.user_id, profile.name, profile.image_url, utc_now(),
                        None if profile.is_live is None else int(profile.is_live)))

    def list_profiles(self):
        with self._connect() as db:
            return {r["screen_id"]: dict(r) for r in db.execute("SELECT * FROM streamer_profiles")}

    def save_pipeline(self, session_id, final_path, state, temporary_path=None, error=None, validation=None):
        with self._connect() as db:
            db.execute("""INSERT INTO recording_pipeline
                       (session_id,final_path,temporary_path,state,error,updated_at,validation) VALUES(?,?,?,?,?,?,?)
                       ON CONFLICT(session_id) DO UPDATE SET final_path=excluded.final_path,
                       temporary_path=excluded.temporary_path,state=excluded.state,error=excluded.error,
                       validation=COALESCE(excluded.validation,recording_pipeline.validation),
                       updated_at=excluded.updated_at""",
                       (session_id, str(final_path), str(temporary_path) if temporary_path else None,
                        state, redact_persisted_error(error), utc_now(),
                        json.dumps(validation) if validation else None))

    def save_segment(self, segment):
        with self._connect() as db:
            db.execute("""INSERT INTO segments
                       (session_id,number,broadcast_id,retry_number,started_at,ended_at,path,status,reason,
                        quality,engine,engine_version,probe,exit_code,error_class)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(session_id,number) DO UPDATE SET ended_at=excluded.ended_at,
                       path=excluded.path,status=excluded.status,reason=excluded.reason,probe=excluded.probe,
                       quality=excluded.quality,exit_code=excluded.exit_code,error_class=excluded.error_class""",
                       (segment["session_id"], segment["number"], segment["broadcast_id"],
                        segment["retry_number"], segment["started_at"], segment.get("ended_at"),
                        str(segment["path"]), segment["status"], redact_persisted_error(segment.get("reason")),
                        segment["quality"], "streamlink", segment["engine_version"],
                        json.dumps(segment["probe"]) if segment.get("probe") else None,
                        segment.get("exit_code"), redact_persisted_error(segment.get("error_class"))))

    def save_reconnect(self, session_id, number, reason, state):
        with self._connect() as db:
            db.execute("""INSERT INTO reconnect_attempts VALUES(?,?,?,?,?)
                       ON CONFLICT(session_id,number) DO UPDATE SET state=excluded.state,
                       updated_at=excluded.updated_at""",
                       (session_id, number, redact_persisted_error(reason), state, utc_now()))

    def set_segment_cleanup(self, session_id, number, state):
        if state not in ("RETAINED", "DELETE_PENDING", "DELETED"):
            raise ValueError("Invalid segment cleanup state")
        with self._connect() as db:
            result = db.execute("""UPDATE segments SET cleanup_state=?
                WHERE session_id=? AND number=? AND status='VALIDATED'
                AND EXISTS (SELECT 1 FROM sessions WHERE session_id=? AND status='COMPLETED')""",
                (state, session_id, number, session_id))
            if result.rowcount != 1:
                raise PersistenceError("Segment cleanup requires a completed session")

    def pipeline_details(self, session_id):
        with self._connect() as db:
            segments = [dict(row) for row in db.execute(
                "SELECT * FROM segments WHERE session_id=? ORDER BY number", (session_id,))]
            retries = [dict(row) for row in db.execute(
                "SELECT * FROM reconnect_attempts WHERE session_id=? ORDER BY number", (session_id,))]
            pipeline = db.execute("SELECT * FROM recording_pipeline WHERE session_id=?", (session_id,)).fetchone()
        return {"segments": segments, "retries": retries, "pipeline": dict(pipeline) if pipeline else None}

    @classmethod
    def read_initialized_streamers(cls, data_dir: Path) -> list[dict] | None:
        """Read the authoritative streamer list without creating or changing a database."""
        database_path = Path(data_dir) / "database" / "recorder.sqlite3"
        try:
            database_path.stat()
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise PersistenceError(
                f"Could not access persisted streamer database ({type(exc).__name__})"
            ) from exc
        db = None
        try:
            uri = database_path.resolve().as_uri() + "?mode=ro"
            db = sqlite3.connect(uri, uri=True, timeout=5)
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            required_columns = {
                "streamers": {"screen_id", "enabled", "quality_preference", "updated_at"},
                "sessions": {"session_id", "screen_id", "broadcast_id", "started_at", "ended_at",
                             "status", "error", "output_path", "updated_at"},
                "state_transitions": {"id", "session_id", "state", "changed_at", "reason"},
                "recovery_events": {"id", "path", "detected_at", "result", "details"},
                "app_metadata": {"key", "value"},
            }
            for table, columns in required_columns.items():
                if table not in tables:
                    raise PersistenceError(f"Persisted database schema is incomplete (missing {table})")
                actual = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                if not columns.issubset(actual):
                    raise PersistenceError(f"Persisted database schema is incomplete ({table} columns)")
            rows = [dict(zip(("screen_id", "enabled", "quality_preference", "updated_at"), row))
                    for row in db.execute("SELECT screen_id,enabled,quality_preference,updated_at "
                                          "FROM streamers ORDER BY screen_id")]
            initialized = False
            if "app_metadata" in tables:
                marker = db.execute("SELECT value FROM app_metadata WHERE key='streamers_initialized'").fetchone()
                initialized = bool(marker and marker[0] == "1")
            if not initialized and not rows:
                return None
            return cls._decode_streamer_rows(rows)
        except PersistenceError:
            raise
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise PersistenceError(f"Could not read persisted streamer settings ({type(exc).__name__})") from exc
        finally:
            if db is not None:
                db.close()

    @staticmethod
    def _decode_streamer_rows(rows: list[dict]) -> list[dict]:
        decoded = []
        for row in rows:
            try:
                preferences = json.loads(row["quality_preference"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise PersistenceError("Persisted streamer quality settings are invalid") from exc
            if not isinstance(preferences, list) or any(not isinstance(item, str) for item in preferences):
                raise PersistenceError("Persisted streamer quality settings are invalid")
            decoded.append({"screen_id": row["screen_id"], "enabled": bool(row["enabled"]),
                            "quality_preference": preferences})
        return decoded

    def load_or_seed_streamers(self, configured_streamers) -> list[dict]:
        """Use SQLite as the authority; seed it from legacy JSON only once."""
        with self._connect() as db:
            marker = db.execute("SELECT value FROM app_metadata WHERE key='streamers_initialized'").fetchone()
            rows = db.execute("SELECT screen_id,enabled,quality_preference,updated_at FROM streamers "
                              "ORDER BY screen_id").fetchall()
            if marker is None:
                now = utc_now()
                if not rows:
                    db.executemany("INSERT INTO streamers(screen_id,enabled,quality_preference,updated_at) "
                                   "VALUES(?,?,?,?)",
                                   [(streamer.screen_id, int(streamer.enabled),
                                     json.dumps(list(streamer.quality_preference), ensure_ascii=False), now)
                                    for streamer in configured_streamers])
                db.execute("INSERT INTO app_metadata(key,value) VALUES('streamers_initialized','1')")
                rows = db.execute("SELECT screen_id,enabled,quality_preference,updated_at FROM streamers "
                                  "ORDER BY screen_id").fetchall()
            return self._decode_streamer_rows([dict(row) for row in rows])

    def replace_streamers(self, streamers):
        """Persist an explicitly edited config, including enabled flags."""
        with self._connect() as db:
            db.execute("DELETE FROM streamers")
            now = utc_now()
            db.executemany("INSERT INTO streamers(screen_id,enabled,quality_preference,updated_at) VALUES(?,?,?,?)",
                           [(s.screen_id, int(s.enabled), json.dumps(list(s.quality_preference), ensure_ascii=False), now)
                            for s in streamers])
            db.execute("INSERT INTO app_metadata(key,value) VALUES('streamers_initialized','1') "
                       "ON CONFLICT(key) DO UPDATE SET value='1'")

    def set_streamer_enabled(self, screen_id: str, enabled: bool):
        with self._connect() as db:
            cursor = db.execute("UPDATE streamers SET enabled=?,updated_at=? WHERE screen_id=?",
                                (int(enabled), utc_now(), screen_id))
            if cursor.rowcount != 1:
                raise PersistenceError("Cannot update enabled state: streamer is not persisted")

    def list_streamers(self) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM streamers ORDER BY screen_id")]

    def reserved_recording_directories(self) -> set[str]:
        """Include historical paths even when the user has moved the files."""
        with self._connect() as db:
            rows = db.execute("""SELECT output_path FROM sessions
                UNION SELECT final_path FROM recording_pipeline
                UNION SELECT path FROM segments""").fetchall()
        return {os.path.normcase(os.path.abspath(Path(row[0]).parent)) for row in rows if row[0]}

    def stopped_broadcasts(self) -> list[tuple[str, str]]:
        """Restore explicit stop suppression across application restarts."""
        with self._connect() as db:
            return [tuple(row) for row in db.execute("""SELECT DISTINCT s.screen_id,s.broadcast_id
                FROM sessions s JOIN segments g ON g.session_id=s.session_id
                WHERE g.reason IN ('USER_STOP','MONITOR_STOP','STREAMER_DISABLED')""")]

    def save_session(self, snapshot: dict):
        now = utc_now()
        session_id = snapshot["session_id"]
        try:
            with self._connect() as db:
                old = db.execute("SELECT status FROM sessions WHERE session_id=?", (session_id,)).fetchone()
                db.execute("""INSERT INTO sessions(session_id,screen_id,broadcast_id,started_at,ended_at,
                           status,error,output_path,updated_at) VALUES(?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(session_id) DO UPDATE SET ended_at=excluded.ended_at,
                           status=excluded.status,error=excluded.error,output_path=excluded.output_path,
                           updated_at=excluded.updated_at""",
                           (session_id, snapshot["screen_id"], snapshot["broadcast_id"],
                            snapshot["started_at"], snapshot.get("ended_at"), snapshot["status"],
                            redact_persisted_error(snapshot.get("error")), snapshot["output_path"], now))
                if old is None or old["status"] != snapshot["status"]:
                    db.execute("INSERT INTO state_transitions(session_id,state,changed_at,reason) VALUES(?,?,?,?)",
                               (session_id, snapshot["status"], now,
                                redact_persisted_error(snapshot.get("error"))))
        except Exception as exc:
            # A commit can succeed before a later close/cleanup error is raised.
            # Re-read durable state before telling the session that persistence failed.
            try:
                with self._connect() as db:
                    row = db.execute("SELECT screen_id,broadcast_id,started_at,ended_at,status,error,output_path "
                                     "FROM sessions WHERE session_id=?", (session_id,)).fetchone()
                if row is not None and (
                    row["screen_id"] == snapshot["screen_id"]
                    and row["broadcast_id"] == snapshot["broadcast_id"]
                    and row["started_at"] == snapshot["started_at"]
                    and row["ended_at"] == snapshot.get("ended_at")
                    and row["status"] == snapshot["status"]
                    and row["error"] == redact_persisted_error(snapshot.get("error"))
                    and row["output_path"] == snapshot["output_path"]
                ):
                    return
            except Exception as verify_exc:
                raise PersistenceError(
                    f"SQLite session update failed and durable state could not be verified "
                    f"({type(verify_exc).__name__})"
                ) from exc
            if isinstance(exc, PersistenceError):
                raise
            raise PersistenceError(f"SQLite session update failed ({type(exc).__name__})") from exc

    def recover_startup(self, recordings_dir: Path | None = None) -> list[dict]:
        """Reconcile known outputs conservatively and index partials without deleting them."""
        recovered = []
        now = utc_now()
        recovered_session_ids: set[str] = set()
        with self._connect() as db:
            marks = ",".join("?" for _ in self.ACTIVE_STATES)
            rows = db.execute(f"SELECT * FROM sessions WHERE status IN ({marks})", self.ACTIVE_STATES).fetchall()
            for row in rows:
                pipeline = db.execute("SELECT * FROM recording_pipeline WHERE session_id=?",
                                      (row["session_id"],)).fetchone()
                if pipeline:
                    status, detail = self._recover_pipeline(db, row, pipeline)
                    self._transition_recovered(db, row, status, None if status == "COMPLETED" else detail,
                                               pipeline["final_path"], now, detail)
                    recovered_session_ids.add(row["session_id"])
                    recovered.append({"path": pipeline["final_path"], "result": status, "details": detail})
                    continue
                recorded_path = Path(row["output_path"])
                is_finalizing = row["status"] == "FINALIZING"
                if recorded_path.name.casefold().endswith(".part"):
                    final_path = Path(str(recorded_path)[:-5])
                    partial_path = recorded_path
                elif is_finalizing:
                    final_path = recorded_path
                    partial_path = recorded_path.with_name(recorded_path.name + ".part")
                else:
                    final_path = None
                    partial_path = recorded_path

                review_path = recorded_path
                if is_finalizing and final_path is not None:
                    final_state = self._path_state(final_path)
                    if final_state == "file":
                        valid, detail = self._validate_recovered_output(final_path)
                        if valid:
                            self._transition_recovered(db, row, "COMPLETED", None, str(final_path), now,
                                                       "Final TS revalidated after interrupted database update")
                            recovered_session_ids.add(row["session_id"])
                            recovered.append({"path": str(final_path), "result": "COMPLETED",
                                              "details": "Final TS revalidated after interrupted database update"})
                            continue
                        review_path = final_path
                        details = f"Final output failed recovery validation ({detail}); retained for review"
                    elif final_state == "inaccessible":
                        if self._path_state(partial_path) == "file":
                            review_path = partial_path
                        details = "Final output could not be accessed after interrupted finalization; retained for review"
                    elif self._path_state(partial_path) == "file":
                        review_path = partial_path
                        details = ("Final output is missing after interrupted finalization; "
                                   "partial output retained for manual review")
                    elif final_state == "not_file":
                        details = "Final output path is not a file after interrupted finalization; retained for review"
                    else:
                        details = "Final output is missing after interrupted finalization; no output file was found"
                elif self._path_state(recorded_path) == "file":
                    details = "Application restarted before finalization; partial output retained for manual review"
                elif self._path_state(recorded_path) == "inaccessible":
                    details = "Recorded active output could not be accessed; retained for manual review"
                else:
                    details = "Recorded active output is missing; retained for manual review"
                self._transition_recovered(db, row, "NEEDS_REVIEW", details, str(review_path), now, details)
                recovered_session_ids.add(row["session_id"])
                recovered.append({"path": str(review_path), "result": "NEEDS_REVIEW", "details": details})

            completed = db.execute("SELECT * FROM sessions WHERE status='COMPLETED'").fetchall()
            for row in completed:
                if row["session_id"] in recovered_session_ids:
                    continue
                pipeline = db.execute("SELECT * FROM recording_pipeline WHERE session_id=?",
                                      (row["session_id"],)).fetchone()
                if pipeline:
                    status, detail = self._recover_pipeline(db, row, pipeline)
                    if status != "COMPLETED":
                        self._transition_recovered(db, row, status, detail, pipeline["final_path"], now, detail)
                        recovered.append({"path": pipeline["final_path"], "result": status, "details": detail})
                    continue
                output = Path(row["output_path"])
                valid, detail = self._validate_recovered_output(output)
                if not valid:
                    reason = f"Previously completed output failed startup verification ({detail}); retained for review"
                    self._transition_recovered(db, row, "NEEDS_REVIEW", reason, row["output_path"], now, reason)
                    recovered_session_ids.add(row["session_id"])
                    recovered.append({"path": row["output_path"], "result": "NEEDS_REVIEW", "details": reason})

        roots = [self.data_dir / "recordings"]
        if recordings_dir and recordings_dir != roots[0]:
            roots.append(recordings_dir)
        for root in roots:
            recovered.extend(self._scan_partial_files(root, now))
        return recovered

    def _scan_partial_files(self, recordings: Path, now: str) -> list[dict]:
        recovered = []
        scan_errors: list[OSError] = []
        try:
            recording_metadata = recordings.stat()
        except FileNotFoundError:
            return recovered
        except OSError as exc:
            scan_errors.append(exc)
        else:
            if not stat.S_ISDIR(recording_metadata.st_mode):
                scan_errors.append(NotADirectoryError(str(recordings)))
        if not scan_errors:
            def on_scan_error(exc):
                scan_errors.append(exc)

            try:
                for root, _directories, filenames in os.walk(recordings, onerror=on_scan_error):
                    for filename in filenames:
                        if filename.casefold().endswith(".part"):
                            path = Path(root) / filename
                            detail = "Orphan partial file retained; no media validation or success claim performed"
                            with self._connect() as db:
                                cursor = db.execute(
                                    "INSERT OR IGNORE INTO recovery_events(path,detected_at,result,details) "
                                    "VALUES(?,?,?,?)", (str(path), now, "NEEDS_REVIEW", detail))
                                if cursor.rowcount:
                                    recovered.append({"path": str(path), "result": "NEEDS_REVIEW",
                                                      "details": detail})
            except OSError as exc:
                scan_errors.append(exc)
        for exc in scan_errors:
            error_path = Path(getattr(exc, "filename", None) or recordings)
            detail = f"Could not scan recording files during recovery ({type(exc).__name__}); files retained"
            with self._connect() as db:
                db.execute("INSERT INTO recovery_events(path,detected_at,result,details) VALUES(?,?,?,?) "
                           "ON CONFLICT(path) DO UPDATE SET detected_at=excluded.detected_at, "
                           "result=excluded.result,details=excluded.details",
                           (str(error_path), now, "NEEDS_REVIEW", detail))
            recovered.append({"path": str(error_path), "result": "NEEDS_REVIEW", "details": detail})
        return recovered

    @staticmethod
    def _recover_pipeline(db, row, pipeline):
        # Only a durably validated, published output is eligible for reconciliation.
        # Never open an active .part or interrupted remux temporary for promotion.
        from twitcasting_recorder.remux import RemuxError, probe_segment, validate_output
        if pipeline["state"] not in ("VALIDATED", "PUBLISHED") or not pipeline["validation"]:
            return "NEEDS_REVIEW", "Interrupted recording or media processing; files retained"
        try:
            settings = json.loads(pipeline["validation"])
            if settings.get("partial"):
                return "NEEDS_REVIEW", "Partial recording retained for review"
            segments = db.execute("SELECT path,status,cleanup_state,probe FROM segments WHERE session_id=? ORDER BY number",
                                  (row["session_id"],)).fetchall()
            valid_segments = [s for s in segments if s["status"] == "VALIDATED"]
            if not valid_segments or [s["path"] for s in valid_segments] != settings["source_paths"]:
                return "NEEDS_REVIEW", "Segment set is incomplete; files retained"
            sources = []
            for segment in valid_segments:
                path = Path(segment["path"])
                if segment["cleanup_state"] in ("DELETE_PENDING", "DELETED") and not path.exists():
                    if not segment["probe"]:
                        return "NEEDS_REVIEW", "Missing recorded segment validation metadata"
                    sources.append(json.loads(segment["probe"]))
                else:
                    sources.append(probe_segment(path))
            final = Path(pipeline["final_path"])
            validate_output(final, sources, final.suffix.lstrip("."), settings["tolerance"])
            return "COMPLETED", "Published output and source segments revalidated"
        except (RemuxError, OSError, ValueError, KeyError, TypeError):
            return "NEEDS_REVIEW", "Published output could not be revalidated; files retained"

    @staticmethod
    def _path_state(path: Path) -> str:
        try:
            metadata = path.stat()
        except FileNotFoundError:
            return "missing"
        except OSError:
            return "inaccessible"
        return "file" if stat.S_ISREG(metadata.st_mode) else "not_file"

    def _validate_recovered_output(self, path: Path) -> tuple[bool, str]:
        try:
            metadata = path.stat()
            if not stat.S_ISREG(metadata.st_mode):
                return False, "output is not a regular file"
            size = metadata.st_size
            if size == 0:
                return False, "file empty"
            if path.suffix.casefold() == ".ts" and size % 188:
                return False, f"TS packet boundary invalid ({size % 188} trailing bytes)"
            validation = self._media_validator(path)
            if not validation.valid:
                return False, validation.reason
            return True, "output revalidated"
        except FileNotFoundError:
            return False, "file missing"
        except OSError as exc:
            return False, f"file access failed ({type(exc).__name__})"
        except Exception as exc:
            return False, f"media validation failed ({type(exc).__name__})"

    @staticmethod
    def _transition_recovered(db, row, status: str, error: str | None,
                              output_path: str, changed_at: str, reason: str):
        old_status = row["status"]
        db.execute("UPDATE sessions SET status=?,ended_at=?,error=?,output_path=?,updated_at=? WHERE session_id=?",
                   (status, changed_at, redact_persisted_error(error), output_path, changed_at,
                    row["session_id"]))
        if status != old_status:
            db.execute("INSERT INTO state_transitions(session_id,state,changed_at,reason) VALUES(?,?,?,?)",
                       (row["session_id"], status, changed_at, redact_persisted_error(reason)))

    def list_history(self) -> list[dict]:
        with self._connect() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM sessions ORDER BY started_at DESC")]
            known = {row["output_path"] for row in rows}
            events = [dict(row) for row in db.execute("SELECT * FROM recovery_events ORDER BY detected_at DESC")]
        for row in events:
            if row["path"] in known:
                continue
            rows.append({"session_id": f"recovery:{row['id']}", "screen_id": Path(row["path"]).parent.parent.name,
                         "broadcast_id": "unknown", "started_at": row["detected_at"],
                         "ended_at": None, "status": row["result"], "error": row["details"],
                         "output_path": row["path"], "updated_at": row["detected_at"]})
        return rows
