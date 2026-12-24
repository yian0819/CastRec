"""Background controller and config/file helpers for the PySide6 UI."""

from __future__ import annotations

import json
import logging
import os
import sys
import uuid
import threading
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from twitcasting_recorder.api_client import (ApiCredentials, LiveResult, RequestBudget,
                                             StreamerProfile, TwitCastingApiClient)
from twitcasting_recorder.auth import TokenVault
from twitcasting_recorder.profiles import AvatarCache, parse_identifier
from twitcasting_recorder.application import ApplicationError, RecorderService
from twitcasting_recorder.session import SessionStatePersistenceError
from twitcasting_recorder.config import AppConfig, ConfigurationError, StreamerConfig, load_config
from twitcasting_recorder.path_policy import check_destinations
from twitcasting_recorder.persistence import (
    DataDirectoryLock, InstanceAlreadyRunningError, PersistenceError, SQLiteStore,
)
from twitcasting_recorder.security import redact_sensitive_text
from twitcasting_recorder.errors import Category, describe_error
from twitcasting_recorder.diagnostics import make_report, MAX_EXPORT_BYTES


def redact_log_text(value: str) -> str:
    """Remove credential-shaped values before any log text reaches widgets."""
    return redact_sensitive_text(value) or ""


def default_config_payload() -> dict:
    from twitcasting_recorder.runtime import default_config_path
    from twitcasting_recorder.product import user_paths
    packaged_data, recordings = user_paths()
    return {
        "timezone": "Asia/Kuala_Lumpur",
        "paths": {"data_dir": str(packaged_data), "recordings_dir": str(recordings)},
        "monitor": {"poll_interval_seconds": 30},
        "recorder": {"reconnect_delay_seconds": 15, "max_reconnect_attempts": 0},
        "media": {"minimum_free_space_gb": 10, "low_disk_action": "STOP_SAFELY"},
        "streamers": [],
    }


class GuiConfigStore:
    """Validate and atomically save GUI-edited settings without storing credentials."""

    def __init__(self, config_path: str | Path):
        self.path = Path(config_path)

    def _temporary_file(self):
        # Avoid tempfile's unbounded Windows retries on ACL denial.
        path = self.path.parent / (self.path.name + "." + uuid.uuid4().hex + ".tmp")
        flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0)
        return os.open(path, flags, 0o600), path

    def load(self) -> tuple[AppConfig, dict]:
        if not self.path.exists():
            payload = default_config_payload()
            return _config_from_payload(payload, self.path), payload
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        return load_config(self.path), payload

    def save(self, payload: dict) -> tuple[AppConfig, dict]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_path = self._temporary_file()
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            config = load_config(temporary_path)
            check_destinations(config.data_dir, config.recording_root,
                               config.minimum_free_space_bytes, config.low_disk_action)
            os.replace(temporary_path, self.path)
            return config, payload
        except Exception:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def validate(self, payload: dict) -> AppConfig:
        """Validate a candidate GUI config without replacing the saved file."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_path = self._temporary_file()
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            config = load_config(temporary_path)
            check_destinations(config.data_dir, config.recording_root,
                               config.minimum_free_space_bytes, config.low_disk_action)
            return config
        finally:
            temporary_path.unlink(missing_ok=True)

def _config_from_payload(payload: dict, path: Path) -> AppConfig:
    """Build the validated empty/default view model without writing a config file."""
    data_dir = Path(payload["paths"]["data_dir"]).expanduser()
    monitor = payload["monitor"]
    media = payload["media"]
    recorder = payload.get("recorder", {})
    streamers = tuple(StreamerConfig(item["screen_id"], item.get("enabled", True),
                                     tuple(item.get("quality_preference", [])))
                      for item in payload["streamers"])
    return AppConfig(
        data_dir=data_dir,
        timezone=payload.get("timezone", "Asia/Kuala_Lumpur"),
        poll_interval_seconds=monitor.get("poll_interval_seconds", 30),
        streamers=streamers,
        minimum_free_space_bytes=int(media.get("minimum_free_space_gb", 10) * 1024**3),
        low_disk_action=media.get("low_disk_action", "STOP_SAFELY"),
        reconnect_delay_seconds=recorder.get("reconnect_delay_seconds", 15),
        max_reconnect_attempts=recorder.get("max_reconnect_attempts", 0),
        target_container=media.get("target_container", "mp4"),
        duration_tolerance_seconds=media.get("duration_tolerance_seconds", 2),
        media_tools_dir=media.get("tools_dir"),
        language=payload.get("ui", {}).get("language", "zh-CN"),
        default_quality=tuple(recorder.get("default_quality_preference", ["best"])),
        recordings_dir=Path(payload["paths"]["recordings_dir"]).expanduser().resolve()
        if payload["paths"].get("recordings_dir") else None,
        keep_original_segments=media.get("keep_original_segments", False),
        theme=payload.get("ui", {}).get("theme", "system"),
    )


class GuiController(QObject):
    """Runs service operations and disk scans outside the Qt GUI thread."""

    activation_ready = Signal(object)
    secondary = Signal()
    config_ready = Signal(object, object)
    snapshot_ready = Signal(object)
    task_result = Signal(str, object)
    task_error = Signal(str, str)

    def __init__(self, config_path: str | Path, *,
                 service_factory: Callable = RecorderService, parent: QObject | None = None):
        super().__init__(parent)
        self.start_language = "zh-CN"
        self.store = GuiConfigStore(config_path)
        self._service_factory = service_factory
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="twitcasting-gui")
        self._lock = threading.RLock()
        self._service: RecorderService | None = None
        self._service_op_lock = threading.Lock()
        self._config: AppConfig | None = None
        self._payload: dict | None = None
        self._snapshot_pending = False
        self._closed = False
        self._instance_lock: DataDirectoryLock | None = None
        self._database: SQLiteStore | None = None
        self._budget = RequestBudget()
        self._credentials: ApiCredentials | None = None
        self._client = None
        self._expiry = None
        self._profiles = {}
        self._account = ""
        self._auth_expired = False
        self._cancel = threading.Event()

    @property
    def config(self) -> AppConfig | None:
        with self._lock:
            return self._config

    @property
    def payload(self) -> dict | None:
        with self._lock:
            return json.loads(json.dumps(self._payload)) if self._payload is not None else None

    @property
    def current_service(self):
        with self._lock:
            return self._service

    def load_configuration(self) -> None:
        def load_and_recover():
            config, payload = self.store.load()
            from twitcasting_recorder.logging_config import create_app_logger
            self.start_language = config.language
            try:
                new_lock = DataDirectoryLock(config.data_dir).acquire()
            except InstanceAlreadyRunningError:
                from twitcasting_recorder.activation import request_restore
                if request_restore(config.data_dir):
                    return None
                raise InstanceAlreadyRunningError("instance_busy") from None
            try:
                self.activation_ready.emit(config.data_dir)
                create_app_logger(config.data_dir)
                database = SQLiteStore(config.data_dir)
                rows = database.load_or_seed_streamers(config.streamers)
                recovered = (database.recover_startup(config.recordings_dir) if config.recordings_dir
                             else database.recover_startup())
                config = replace(config, streamers=tuple(
                    StreamerConfig(row["screen_id"], row["enabled"], tuple(row["quality_preference"]))
                    for row in rows))
                payload["streamers"] = [
                    {"screen_id": row["screen_id"], "enabled": row["enabled"],
                     "quality_preference": row["quality_preference"]} for row in rows
                ]
            except Exception:
                new_lock.release()
                raise
            old_lock = self._instance_lock
            self._instance_lock = new_lock
            self._database = database
            self._profiles = database.list_profiles()
            try:
                saved = TokenVault(config.data_dir).load()
                if saved:
                    credentials = ApiCredentials(access_token=saved[0])
                    client = TwitCastingApiClient(credentials, budget=self._budget)
                    verified = client.verify_credentials()
                    if isinstance(verified, LiveResult):
                        self._auth_expired = verified.http_status in (401, 403)
                    else:
                        self._credentials, self._client = credentials, client
                        self._expiry, self._account = saved[1], verified.name
            except ValueError:
                self._auth_expired = True  # Never use an unreadable or expired token.
            if old_lock is not None:
                old_lock.release()
            return config, payload
        self._submit("_config", load_and_recover)

    def start_monitoring(self, credentials: ApiCredentials) -> None:
        def start():
            with self._service_op_lock:
                with self._lock:
                    service = self._service
                if service is None:
                    config, payload = self.store.load()
                    if self._service_factory is RecorderService and self._client is not None:
                        service = self._service_factory(config, credentials, api_client=self._client)
                    else:
                        service = self._service_factory(config, credentials)
                    config = getattr(service, "config", config)
                    payload["streamers"] = [
                        {"screen_id": item.screen_id, "enabled": item.enabled,
                         "quality_preference": list(item.quality_preference)}
                        for item in config.streamers
                    ]
                    with self._lock:
                        self._config, self._payload, self._service = config, payload, service
                service.start_monitoring()
                return service.snapshot()
        self._submit("start_monitoring", start)

    @property
    def auth_info(self):
        with self._lock:
            import time
            expired = self._auth_expired or bool(self._expiry and self._expiry <= time.time())
            return {"mode": ("none" if expired else "token" if self._credentials and self._credentials.access_token else
                              "application" if self._credentials else "none"), "expiry": self._expiry,
                    "account": self._account, "expired": expired}

    def set_auth(self, credentials, expiry=None, persist=False):
        def change():
            with self._service_op_lock:
                service = self.current_service
                active = bool(service and service.snapshot().get("monitoring"))
                if active and credentials is None:
                    raise ValueError("Stop monitoring before clearing authentication")
                config = self.config
                if config is None:
                    raise ValueError("Configuration is not loaded")
                budget = RequestBudget()
                client = TwitCastingApiClient(credentials, budget=budget) if credentials else None
                account = ""
                if credentials and credentials.access_token:
                    verified = client.verify_credentials()
                    if isinstance(verified, LiveResult):
                        raise ValueError("Authentication failed")
                    account = verified.name
                vault = TokenVault(config.data_dir)
                if persist and credentials and credentials.access_token:
                    vault.save(credentials.access_token, expiry)
                else:
                    vault.clear()
                if active:
                    service.replace_api_client(client)
                with self._lock:
                    self._credentials, self._client, self._expiry = credentials, client, expiry
                    self._budget = budget
                    self._account, self._auth_expired = account, False
                    self._service = service if active else None
                if service and not active:
                    service.close()
                return self.auth_info
        self._submit("auth", change)

    def authorize(self, client_id, secret, persist):
        from twitcasting_recorder.auth import authorize
        def connect():
            token, expiry = authorize(client_id, secret, cancel=self._cancel)
            return ApiCredentials(access_token=token), expiry, persist
        self._submit("oauth_result", connect)

    def authorize_public(self, persist=True):
        from twitcasting_recorder.auth import authorize_public
        from twitcasting_recorder.product import public_app_id
        def connect():
            token, expiry = authorize_public(public_app_id(), cancel=self._cancel)
            return ApiCredentials(access_token=token), expiry, persist
        self._submit("oauth_result", connect)

    def lookup_profile(self, value, *, add=False):
        def lookup():
            identifier = parse_identifier(value)
            client = self._client
            if client is None:
                raise ValueError("Authentication required")
            result = client.profile(identifier)
            if isinstance(result, LiveResult):
                code = result.http_status
                raise ValueError("Account not found" if code == 404 else
                                 "Authentication failed" if code in (401, 403) else
                                 "API rate limit reached" if code == 429 else "Profile lookup failed")
            with self._service_op_lock:
                config = self.config
                if config is None or self._database is None:
                    raise ValueError("Configuration is not loaded")
                profiles = self._database.list_profiles()
                matching = next((p for p in profiles.values() if p["user_id"] == result.user_id), None)
                configured = {s.screen_id.casefold() for s in config.streamers}
                if add and ((matching and matching["screen_id"].casefold() in configured)
                            or result.screen_id.casefold() in configured):
                    raise ValueError("Account already added")
                self._database.save_profile(result)
                with self._lock:
                    self._profiles = self._database.list_profiles()
                if add:
                    payload = self.payload
                    payload["streamers"].append({"screen_id": result.screen_id, "enabled": True,
                        "quality_preference": []})
                    self._save_streamers(payload)
                return result
        self._submit("profile_add" if add else "profile_refresh", lookup)

    def profiles(self):
        with self._lock:
            return dict(self._profiles)

    def refresh_missing_profiles(self):
        def refresh():
            client, config, db = self._client, self.config, self._database
            if not client or not config or not db:
                return 0
            count = 0
            for streamer in config.streamers:
                if self._closed:
                    break
                if streamer.screen_id in self.profiles():
                    continue
                result = client.profile(streamer.screen_id)
                if isinstance(result, StreamerProfile) and result.screen_id.casefold() == streamer.screen_id.casefold():
                    db.save_profile(result)
                    count += 1
            with self._lock:
                self._profiles = db.list_profiles()
            return count
        self._submit("profiles_refresh", refresh)

    def set_language(self, language):
        def save():
            with self._service_op_lock:
                payload = self.payload
                payload["ui"] = dict(payload.get("ui", {}), language=language)
                config, payload = self.store.save(payload)
                self._set_config(replace(self.config, language=config.language), payload)
                return language
        self._submit("language", save)

    def set_theme(self, theme):
        def save():
            with self._service_op_lock:
                payload = self.payload
                payload["ui"] = dict(payload.get("ui", {}), theme=theme)
                config, payload = self.store.save(payload)
                self._set_config(replace(self.config, theme=config.theme), payload)
                return theme
        self._submit("theme", save)

    def avatar(self, screen_id, url):
        def load():
            config = self.config
            return screen_id, AvatarCache(config.data_dir).load(url) if config and url else None
        self._submit("avatar", load)

    def inspect_streamer(self, screen_id):
        def request():
            service = self.current_service
            if service is None:
                raise ApplicationError("Monitoring is not running")
            service.request_inspection(screen_id)
        self._submit("inspect_streamer", request)

    def set_default_quality(self, preference):
        def save():
            with self._service_op_lock:
                payload = self.payload
                payload.setdefault("recorder", {})["default_quality_preference"] = list(preference)
                config, payload = self.store.save(payload)
                service = self.current_service
                if service:
                    service.set_default_quality(config.default_quality)
                self._set_config(config, payload)
                return config
        self._submit("save_config", save)

    def prepare_open_path(self, path, create_directory=False):
        from twitcasting_recorder.file_manager import prepare_local_path
        def prepare():
            try:
                return str(prepare_local_path(path, create_directory=create_directory))
            except (OSError, ValueError) as exc:
                raise ApplicationError(f"{path}: {type(exc).__name__}") from None
        self._submit("open_path", prepare)

    def save_streamers(self, payload):
        def save():
            with self._service_op_lock:
                return self._save_streamers(payload)
        self._submit("streamers", save)

    def _save_streamers(self, payload):
        candidate = self.store.validate(payload)
        service = self.current_service
        if service:
            service.update_streamers(candidate.streamers)
        else:
            self._database.replace_streamers(candidate.streamers)
        try:
            _, saved = self.store.save(payload)
        except Exception:
            config, saved = self._refresh_streamers_from_database(candidate, payload)
            self._set_config(config, saved)
            raise ValueError("SQLite updated but configuration mirror could not be saved")
        self._set_config(candidate, saved)
        return candidate

    def record_control(self, screen_id, start):
        def control():
            service = self.current_service
            if not service:
                raise ValueError("Monitoring is not running")
            if start:
                service.start_recording(screen_id)
            elif not service.stop_recording(screen_id, timeout=30):
                raise ValueError("Recording has not stopped yet")
        self._submit("record_control", control)

    def stop_monitoring(self) -> None:
        def stop():
            with self._service_op_lock:
                service = self.current_service
                if service is None:
                    return True
                return service.stop_monitoring(timeout=30.0)
        self._submit("stop_monitoring", stop)

    def enable_streamer(self, screen_id: str) -> None:
        def enable():
            payload = self.payload
            if payload is None:
                raise ApplicationError("Load the configuration before changing streamer settings")
            config = self.config
            service = self.current_service
            if config is None:
                raise ApplicationError("Load the configuration before changing streamer settings")
            if service:
                service.enable_streamer(screen_id)
            else:
                SQLiteStore(config.data_dir).set_streamer_enabled(screen_id, True)
            for item in payload.get("streamers", []):
                if item.get("screen_id") == screen_id:
                    item["enabled"] = True
                    break
            else:
                raise ApplicationError(f"Unknown configured streamer: {screen_id}")
            try:
                config, payload = self.store.save(payload)
            except Exception as exc:
                config, payload = self._refresh_streamers_from_database(config, payload)
                self._set_config(config, payload)
                raise ApplicationError(
                    f"Streamer state was saved to SQLite, but the JSON mirror could not be updated "
                    f"({type(exc).__name__}); the displayed state reflects SQLite"
                ) from exc
            self._set_config(config, payload)
            return config
        self._submit("enable_streamer", lambda: self._serialized(enable))

    def disable_streamer(self, screen_id: str) -> None:
        def disable():
            payload = self.payload
            if payload is None:
                raise ApplicationError("Load the configuration before changing streamer settings")
            config = self.config
            service = self.current_service
            if config is None:
                raise ApplicationError("Load the configuration before changing streamer settings")
            stopped = service.disable_streamer(screen_id, timeout=30.0) if service else None
            if service is None:
                SQLiteStore(config.data_dir).set_streamer_enabled(screen_id, False)
            for item in payload.get("streamers", []):
                if item.get("screen_id") == screen_id:
                    item["enabled"] = False
                    break
            else:
                raise ApplicationError(f"Unknown configured streamer: {screen_id}")
            try:
                config, payload = self.store.save(payload)
            except Exception as exc:
                config, payload = self._refresh_streamers_from_database(config, payload)
                self._set_config(config, payload)
                raise ApplicationError(
                    f"Streamer state was saved to SQLite, but the JSON mirror could not be updated "
                    f"({type(exc).__name__}); the displayed state reflects SQLite"
                ) from exc
            self._set_config(config, payload)
            if stopped is None:
                stopped = True
            return {"config": config, "stopped": stopped}
        self._submit("disable_streamer", lambda: self._serialized(disable))

    def save_config(self, payload: dict) -> None:
        def save():
            from twitcasting_recorder.product import set_startup
            old = (self.payload or {}).get("ui", {})
            new = payload.get("ui", {})
            keys = ("startup", "hidden", "auto_monitor")
            changed = any(bool(old.get(k)) != bool(new.get(k)) for k in keys)
            if changed and (old.get("startup") or new.get("startup")):
                set_startup(bool(new.get("startup")), hidden=bool(new.get("hidden")),
                            monitor=bool(new.get("auto_monitor")))
            try:
                config, result_payload = self._persist_gui_config(payload)
            except Exception:
                if changed and (old.get("startup") or new.get("startup")):
                    set_startup(bool(old.get("startup")), hidden=bool(old.get("hidden")),
                                monitor=bool(old.get("auto_monitor")))
                raise
            self._set_config(config, result_payload)
            with self._lock:
                service = self._service
            if service is not None and not service.snapshot().get("monitoring"):
                with self._lock:
                    self._service = None
            return config
        self._submit("save_config", lambda: self._serialized(save))

    def _serialized(self, operation):
        with self._service_op_lock:
            return operation()

    @staticmethod
    def _refresh_streamers_from_database(config: AppConfig, payload: dict) -> tuple[AppConfig, dict]:
        rows = SQLiteStore(config.data_dir).load_or_seed_streamers(config.streamers)
        config = replace(config, streamers=tuple(
            StreamerConfig(row["screen_id"], row["enabled"], tuple(row["quality_preference"]))
            for row in rows))
        payload["streamers"] = [
            {"screen_id": row["screen_id"], "enabled": row["enabled"],
             "quality_preference": row["quality_preference"]} for row in rows
        ]
        return config, payload

    def _persist_gui_config(self, payload: dict) -> tuple[AppConfig, dict]:
        candidate = self.store.validate(payload)
        current_guard = self._instance_lock
        same_dir = current_guard is not None and current_guard.data_dir == candidate.data_dir.resolve()
        candidate_guard = current_guard if same_dir else DataDirectoryLock(candidate.data_dir).acquire()
        try:
            existing = SQLiteStore.read_initialized_streamers(candidate.data_dir) if not same_dir else None
            if existing is not None:
                payload = json.loads(json.dumps(payload))
                payload["streamers"] = [
                    {"screen_id": r["screen_id"], "enabled": r["enabled"],
                     "quality_preference": r["quality_preference"]} for r in existing]
                candidate = self.store.validate(payload)
            database = SQLiteStore(candidate.data_dir)
            previous = database.load_or_seed_streamers(candidate.streamers)
        except Exception:
            if not same_dir and candidate_guard is not None:
                candidate_guard.release()
            raise
        try:
            database.replace_streamers(candidate.streamers)
            config, result_payload = self.store.save(payload)
        except Exception as exc:
            try:
                previous_streamers = tuple(StreamerConfig(
                    row["screen_id"], row["enabled"], tuple(row["quality_preference"])
                ) for row in previous)
                database.replace_streamers(previous_streamers)
            except Exception as rollback_exc:
                if not same_dir and candidate_guard is not None:
                    candidate_guard.release()
                raise PersistenceError(
                    f"Configuration save failed and streamer database rollback failed "
                    f"({type(rollback_exc).__name__})"
                ) from exc
            if not same_dir and candidate_guard is not None:
                candidate_guard.release()
            raise
        if not same_dir:
            self._instance_lock = candidate_guard
            self.activation_ready.emit(candidate.data_dir)
            if current_guard is not None:
                current_guard.release()
        self._database = database
        return config, result_payload

    def request_snapshot(self) -> None:
        with self._lock:
            if self._snapshot_pending or self._closed:
                return
            service = self._service
            self._snapshot_pending = True
        def refresh():
            config = self.config
            snapshot = service.snapshot() if service else _empty_snapshot(config) if config else {}
            if config:
                import shutil
                path = config.recording_root
                while not path.exists() and path != path.parent:
                    path = path.parent
                try:
                    snapshot["free_gib"] = round(shutil.disk_usage(path).free / 1024**3, 1)
                except OSError:
                    snapshot["free_gib"] = None
                for state in snapshot.get("streamers", {}).values():
                    session = state.get("session") or {}
                    if session.get("status") != "RECORDING" or not session.get("output_path"):
                        continue
                    # Recording segments are created in the session directory.
                    part = Path(session["output_path"]).parent / f"segment_{session.get('retry_number', 0) + 1:03d}.ts.part"
                    try:
                        state["current_file_bytes"] = part.stat().st_size
                    except OSError:
                        pass  # The worker may still be opening or closing the file.
            return snapshot
        future = self._executor.submit(refresh)
        future.add_done_callback(self._snapshot_done)

    def _snapshot_done(self, future) -> None:
        try:
            snapshot = future.result()
            self.snapshot_ready.emit(snapshot)
        except Exception as exc:
            self.task_error.emit("snapshot", f"Could not refresh status ({type(exc).__name__})")
        finally:
            with self._lock:
                self._snapshot_pending = False

    def read_history(self) -> None:
        def read():
            config = self.config
            if config is None:
                return []
            database = self._database or SQLiteStore(config.data_dir)
            service = self.current_service
            live_sessions = {}
            if service is not None:
                service_snapshot = service.snapshot()
                for screen_id, streamer in service_snapshot.get("streamers", {}).items():
                    session = streamer.get("session")
                    if session:
                        live_sessions[session["session_id"]] = session
            entries = []
            for row in database.list_history():
                live = live_sessions.get(row["session_id"])
                status = row["status"]
                error = row.get("error")
                output_path = row["output_path"]
                if live and (live["status"] != status or live["output_path"] != output_path):
                    status = live["status"]
                    output_path = live["output_path"]
                    error = live.get("error") or (
                        "Live session state differs from SQLite history; review the logs and database status"
                    )
                timestamp = row.get("ended_at") or row.get("started_at") or ""
                try:
                    modified = datetime.fromisoformat(timestamp).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
                except ValueError:
                    modified = timestamp
                outcome = status.replace("_", " ").title()
                if live and status != row["status"]:
                    outcome += " (live state; SQLite update failed)"
                pipeline = database.pipeline_details(row["session_id"])
                try:
                    size = Path(output_path).stat().st_size if output_path else None
                except OSError:
                    size = None
                try:
                    validation = json.loads((pipeline["pipeline"] or {}).get("validation") or "{}")
                    media_duration = validation.get("output", {}).get("duration")
                except (ValueError, TypeError, AttributeError):
                    media_duration = None
                entries.append({"processing": (pipeline["pipeline"] or {}).get("state"),
                                "session_id": row["session_id"], "path": output_path, "streamer": row["screen_id"],
                                "size_bytes": size, "media_duration": media_duration,
                                "segments": pipeline["segments"], "retries": len(pipeline["retries"]),
                                "modified": modified, "started_at": row.get("started_at"),
                                "ended_at": row.get("ended_at"),
                                "error": redact_sensitive_text(error) or "",
                                "status": status, "outcome": outcome})
            return entries
        self._submit("history", read)

    def read_logs(self) -> None:
        def read():
            config = self.config
            if config is None:
                return ""
            log_dir = config.data_dir / "logs"
            lines: list[str] = []
            for path in sorted(log_dir.glob("recorder.log*")) if log_dir.exists() else []:
                try:
                    with path.open("rb") as handle:
                        handle.seek(max(0, path.stat().st_size - 1_000_000))
                        content = handle.read().decode("utf-8", errors="replace")
                    lines.extend(redact_log_text(line) for line in content.splitlines())
                except OSError:
                    continue
            return "\n".join(lines[-3000:])
        self._submit("logs", read)

    def diagnostics(self):
        def collect():
            from importlib.metadata import version, PackageNotFoundError
            try:
                app_version = version("twitcasting-recorder")
            except PackageNotFoundError:
                app_version = "source"
            service = self.current_service
            return make_report(self.config, service.snapshot() if service else {},
                               self.auth_info["mode"], app_version,
                               build="rc.5" if getattr(sys, "frozen", False) else "source")
        self._submit("diagnostics", collect)

    def export_diagnostics(self, path, report):
        def save():
            import json
            from pathlib import Path
            data = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8")
            if len(data) > MAX_EXPORT_BYTES:
                raise ValueError("Diagnostic report exceeds size limit")
            with Path(path).open("xb") as handle:
                handle.write(data)
            return True
        self._submit("diagnostics_saved", save)

    def _set_config(self, config: AppConfig, payload: dict) -> None:
        with self._lock:
            self._config, self._payload = config, payload

    def _submit(self, name: str, operation: Callable):
        with self._lock:
            if self._closed:
                return None
        future = self._executor.submit(operation)

        def complete(done):
            try:
                result = done.result()
                if name == "_config":
                    if result is None:
                        self.secondary.emit()
                        return
                    self._set_config(*result)
                    self.config_ready.emit(*result)
                else:
                    self.task_result.emit(name, result)
            except Exception as exc:
                category = (Category.DATABASE if isinstance(exc, (PersistenceError, SessionStatePersistenceError))
                            else Category.CONFIG if isinstance(exc, ConfigurationError)
                            else Category.FILESYSTEM if isinstance(exc, OSError)
                            else Category.GUI)
                record = describe_error(exc, category, name)
                logging.getLogger("twitcasting_recorder").error(
                    "%s operation=%s details=%s", record.code, name, record.details,
                    exc_info=(type(exc), exc, exc.__traceback__))
                message = _safe_error(exc)
                # Preserve expected user-facing validation messages for callers.
                if not isinstance(exc, ValueError):
                    message = f"{record.code}: {message}"
                self.task_error.emit(name, message)
        future.add_done_callback(complete)
        return future

    def close_executor(self) -> None:
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self._instance_lock is not None:
            self._instance_lock.release()
            self._instance_lock = None

    def shutdown(self):
        """Drain background operations and stop the service without blocking Qt."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._cancel.set()
        def finish():
            try:
                self._executor.shutdown(wait=True, cancel_futures=True)
                service = self.current_service
                stopped = service.close() if service else True
                if stopped:
                    if self._instance_lock:
                        self._instance_lock.release()
                        self._instance_lock = None
                else:
                    with self._lock:
                        self._closed = False
                        self._cancel.clear()
                        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="twitcasting-gui")
                if not stopped:
                    logging.getLogger("twitcasting_recorder").error("TCR_SHUTDOWN pending work; exit deferred")
                self.task_result.emit("shutdown", stopped)
            except Exception:
                with self._lock:
                    self._closed = False
                    self._cancel.clear()
                    self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="twitcasting-gui")
                self.task_result.emit("shutdown", False)
        threading.Thread(target=finish, name="twitcasting-shutdown", daemon=True).start()


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, (ConfigurationError, ApplicationError, InstanceAlreadyRunningError,
                        PersistenceError, SessionStatePersistenceError, ValueError)):
        return redact_log_text(str(exc))
    return f"Operation failed ({type(exc).__name__})"


def _empty_snapshot(config: AppConfig) -> dict:
    streamers = {
        streamer.screen_id: {
            "enabled": streamer.enabled, "live_status": "UNKNOWN",
            "message": "Monitoring has not started", "session": None,
            "recording_seconds": 0,
        } for streamer in config.streamers
    }
    return {"monitoring": False, "streamers": streamers, "active_sessions": []}
