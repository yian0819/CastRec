"""UI-independent application services shared by the CLI and future GUI."""

from __future__ import annotations

import logging
import sys
import threading
import time
from datetime import datetime, timezone
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from twitcasting_recorder.api_client import ApiCredentials, LiveResult, LiveStatus, RequestBudget, TwitCastingApiClient
from twitcasting_recorder.config import AppConfig, StreamerConfig, load_config
from twitcasting_recorder.engine import EngineError, ProbeResult, StreamlinkEngine
from twitcasting_recorder.file_manager import create_broadcast_path
from twitcasting_recorder.logging_config import create_app_logger
from twitcasting_recorder.media import MediaValidation, validate_transport_stream
from twitcasting_recorder.persistence import DataDirectoryLock, SQLiteStore
from twitcasting_recorder.session import RecordingSession, SessionStatus
from twitcasting_recorder.worker_process import ProcessStreamlinkEngine
from twitcasting_recorder.segmented_session import SegmentedRecordingSession
from twitcasting_recorder.local_control import ControlServer
from twitcasting_recorder.runtime import bundled_media_error, configure_tools, media_executable
from twitcasting_recorder.errors import Category, log_exception


class ApplicationError(RuntimeError):
    pass


@dataclass(frozen=True)
class ProbeReport:
    live_result: LiveResult
    stream_probe: ProbeResult | None = None
    error: str | None = None


def validate_configuration(path: str | Path) -> AppConfig:
    """Application use case for validating a local configuration file."""
    config = load_config(path)
    rows = SQLiteStore.read_initialized_streamers(config.data_dir)
    return replace(config, streamers=_streamers_from_rows(rows)) if rows is not None else config


def _streamers_from_rows(rows: list[dict]) -> tuple[StreamerConfig, ...]:
    return tuple(StreamerConfig(row["screen_id"], row["enabled"],
                                tuple(row["quality_preference"])) for row in rows)


class RecorderService:
    """Coordinates streamer state; each RecordingSession owns its media lifecycle."""

    def __init__(
        self,
        config: AppConfig,
        credentials: ApiCredentials,
        *,
        api_client: TwitCastingApiClient | None = None,
        engine: StreamlinkEngine | None = None,
        logger: logging.Logger | None = None,
        media_validator: Callable[[Path], MediaValidation] = validate_transport_stream,
        segmented: bool | None = None,
    ):
        configure_tools(config.media_tools_dir)
        self._instance_lock = DataDirectoryLock(config.data_dir).acquire()
        try:
            self._store = SQLiteStore(config.data_dir, media_validator=media_validator)
            rows = self._store.load_or_seed_streamers(config.streamers)
            config = replace(config, streamers=_streamers_from_rows(rows))
            recovered = (self._store.recover_startup(config.recordings_dir) if config.recordings_dir
                         else self._store.recover_startup())
            stopped = self._store.stopped_broadcasts()
        except Exception:
            self._instance_lock.release()
            raise
        self.config = config
        self._api = api_client or TwitCastingApiClient(credentials, budget=RequestBudget())
        self._engine = engine or ProcessStreamlinkEngine(
            minimum_free_space_bytes=config.minimum_free_space_bytes,
            low_disk_action=config.low_disk_action,
        )
        self._segmented = (engine is None) if segmented is None else segmented
        self._media_validator = media_validator
        self._logger = logger or create_app_logger(config.data_dir)
        for item in recovered:
            self._logger.warning("startup recovery path=%s result=%s details=%s",
                                 item["path"], item["result"], item["details"])
        self._lock = threading.RLock()
        self._api_lock = threading.Lock()
        self._api_not_before = 0.0
        self._api_next_inspection_at = 0.0
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self._monitoring = False
        self._monitor_cursor = 0
        self._runtime_enabled = {streamer.screen_id: streamer.enabled for streamer in config.streamers}
        self._states: dict[str, LiveResult] = {}
        self._observations: dict[str, int] = {}
        self._checks = {}
        self._requested = set()
        self._checking = None
        self._observation_changed = threading.Condition(self._lock)
        self._sessions: dict[str, RecordingSession] = {}
        self._session_started: dict[str, float] = {}
        self._seen_broadcasts: dict[str, list[str]] = {streamer.screen_id: [] for streamer in config.streamers}
        for screen_id, broadcast_id in stopped:
            self._seen_broadcasts.setdefault(screen_id, []).append(broadcast_id)
        self._retiring_sessions: list[RecordingSession] = []
        self._stop_results: dict[str, bool] = {}
        self._control = None

    @property
    def streamer_ids(self) -> tuple[str, ...]:
        return tuple(streamer.screen_id for streamer in self.config.streamers)

    @property
    def enabled_streamer_ids(self) -> tuple[str, ...]:
        return tuple(screen_id for screen_id, enabled in self._runtime_enabled.items() if enabled)

    def _streamer_config(self, screen_id: str) -> StreamerConfig:
        for streamer in self.config.streamers:
            if streamer.screen_id == screen_id:
                return streamer
        raise ApplicationError(f"Unknown configured streamer: {screen_id}")

    def probe(self, screen_id: str | None = None) -> ProbeReport:
        enabled = self.enabled_streamer_ids
        if screen_id is None:
            if len(enabled) != 1:
                raise ApplicationError("Specify screen_id when probing multiple or zero enabled streamers")
            streamer = self._streamer_config(enabled[0])
        else:
            streamer = self._streamer_config(screen_id)
        result = self._inspect(streamer.screen_id)
        self._log_state(result)
        if result.status != LiveStatus.LIVE or not result.broadcast_id:
            return ProbeReport(result)
        try:
            streams = self._engine.probe(self._stream_url(streamer.screen_id))
            return ProbeReport(result, streams)
        except EngineError as exc:
            self._logger.error("stream probe failed screen_id=%s reason=%s", streamer.screen_id, exc)
            return ProbeReport(result, error=str(exc))

    def start_monitoring(self) -> None:
        if not any(self._runtime_enabled.values()):
            raise ApplicationError("At least one streamer must be enabled")
        missing = [name for name in ("ffmpeg", "ffprobe") if not media_executable(name)]
        if missing:
            if getattr(sys, "frozen", False):
                raise ApplicationError("; ".join(bundled_media_error(name) or name for name in missing))
            raise ApplicationError("Missing " + ", ".join(missing) +
                                   ". Install the tools and select their directory in Settings.")
        with self._lock:
            if self._monitor_thread and self._monitor_thread.is_alive():
                return
            if self._instance_lock is None or self._instance_lock._released:
                self._instance_lock = DataDirectoryLock(self.config.data_dir).acquire()
            self.config.data_dir.mkdir(parents=True, exist_ok=True)
            self._stop_event.clear()
            self._wake_event.clear()
            self._control = ControlServer(self.config.data_dir, self.stop_monitoring)
            self._control.start()
            self._monitoring = True
            self._monitor_thread = threading.Thread(
                target=self._monitor_loop, name="twitcasting-monitor", daemon=True
            )
            self._monitor_thread.start()

    def run_forever(self) -> None:
        self.start_monitoring()
        thread = self._monitor_thread
        try:
            while thread is not None and thread.is_alive():
                thread.join(timeout=0.5)
        except KeyboardInterrupt:
            self.stop_monitoring()
            raise
        finally:
            if self._control and self._control.requested.is_set():
                self._control.response_done.wait(310)

    def stop_monitoring(self, timeout: float = 20.0) -> bool:
        self._stop_event.set()
        self._wake_event.set()
        thread = self._monitor_thread
        deadline = time.monotonic() + timeout
        with self._lock:
            sessions = list(self._sessions.values()) + list(self._retiring_sessions)
            self._monitoring = False
        # The stop flag prevents new sessions even if an API request is in flight.
        # Signal existing workers before waiting for that request or any worker.
        for session in sessions:
            session.stop(timeout=0, reason="MONITOR_STOP")
        if thread and thread is not threading.current_thread():
            thread.join(max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                return False
        stopped = self._wait_sessions(sessions, deadline)
        if stopped:
            if self._control:
                self._control.close()
            self._release_instance_lock()
        return stopped

    def enable_streamer(self, screen_id: str) -> None:
        self._streamer_config(screen_id)
        self._store.set_streamer_enabled(screen_id, True)
        with self._lock:
            self._runtime_enabled[screen_id] = True
            self._states[screen_id] = LiveResult(LiveStatus.UNKNOWN, screen_id,
                                                 message="Waiting for the next API status check")
            self._requested.add(screen_id)
        self._wake_event.set()
        self._logger.info("streamer enabled screen_id=%s", screen_id)

    def disable_streamer(self, screen_id: str, timeout: float = 20.0) -> bool:
        self._streamer_config(screen_id)
        self._store.set_streamer_enabled(screen_id, False)
        with self._lock:
            self._runtime_enabled[screen_id] = False
            self._states[screen_id] = LiveResult(LiveStatus.UNKNOWN, screen_id,
                                                 message="Monitoring disabled")
            session = self._sessions.get(screen_id)
        self._wake_event.set()
        self._logger.info("streamer disabled screen_id=%s", screen_id)
        if session is None:
            return True
        return session.stop(timeout=timeout, reason="STREAMER_DISABLED")

    def stop_streamer(self, screen_id: str, timeout: float = 20.0) -> bool:
        """Stop monitoring this streamer and safely stop its current session."""
        return self.disable_streamer(screen_id, timeout)

    def update_streamers(self, streamers: tuple[StreamerConfig, ...]) -> None:
        """Apply list changes without interrupting unrelated recordings."""
        with self._lock:
            ids = {s.screen_id for s in streamers}
            active = {SessionStatus.STARTING, SessionStatus.RECORDING, SessionStatus.RECONNECTING,
                      SessionStatus.STOPPING, SessionStatus.FINALIZING}
            if any(sid not in ids and session.status in active for sid, session in self._sessions.items()):
                raise ApplicationError("Stop the streamer's recording before removing it")
            self._store.replace_streamers(streamers)
            self.config = replace(self.config, streamers=streamers)
            previous = self._runtime_enabled
            self._runtime_enabled = {s.screen_id: s.enabled for s in streamers}
            self._requested.update(s.screen_id for s in streamers
                                   if s.enabled and not previous.get(s.screen_id, False))
        self._wake_event.set()

    def request_inspection(self, screen_id: str) -> None:
        """Queue a normal budgeted inspection; repeated requests coalesce."""
        self._streamer_config(screen_id)
        with self._lock:
            if not self._monitoring or not self._runtime_enabled.get(screen_id):
                raise ApplicationError("Monitoring must be enabled before checking")
            if self._checking != screen_id:
                self._requested.add(screen_id)
        self._wake_event.set()

    def set_default_quality(self, preference: tuple[str, ...]) -> None:
        with self._lock:
            self.config = replace(self.config, default_quality=preference)

    def replace_api_client(self, client) -> None:
        """Swap verified credentials without interrupting active recordings."""
        with self._api_lock:
            self._api = client
        with self._lock:
            self._requested.update(sid for sid, enabled in self._runtime_enabled.items() if enabled)
        self._wake_event.set()

    def start_recording(self, screen_id: str) -> None:
        with self._lock:
            result = self._states.get(screen_id)
            if (not self._monitoring or not self._runtime_enabled.get(screen_id)
                    or not result or result.status != LiveStatus.LIVE or not result.broadcast_id):
                raise ApplicationError("A confirmed live broadcast and active monitoring are required")
            current = self._sessions.get(screen_id)
            if current and (current._thread.is_alive() or current.status in (
                    SessionStatus.STARTING, SessionStatus.RECORDING, SessionStatus.RECONNECTING,
                    SessionStatus.STOPPING, SessionStatus.FINALIZING)):
                raise ApplicationError("The previous recording is still active or finishing")
            self._start_session(self._streamer_config(screen_id), result.broadcast_id, manual=True)

    def stop_recording(self, screen_id: str, timeout: float = 20.0) -> bool:
        self._streamer_config(screen_id)
        with self._lock:
            session = self._sessions.get(screen_id)
        # A reconnecting session may need the service lock to leave its
        # confirmation wait. Never join its thread while holding that lock.
        return session.stop(timeout=timeout, reason="USER_STOP") if session else True

    def _monitor_loop(self) -> None:
        self._logger.info("monitor started streamers=%s", ",".join(self.streamer_ids))
        due = {}
        try:
            while not self._stop_event.is_set():
                # Clear before examining the queue so a concurrent wake cannot be lost.
                self._wake_event.clear()
                self._collect_retired()
                with self._lock:
                    targets = {s.screen_id: s for s in self.config.streamers
                               if self._runtime_enabled.get(s.screen_id, False)}
                    due = {sid: due.get(sid, 0) for sid in targets}
                    for sid in self._requested.intersection(targets):
                        due[sid] = min(due[sid], time.monotonic())
                    self._requested.clear()
                if not due:
                    self._wake_event.wait(self.config.poll_interval_seconds)
                    continue
                sid = min(due, key=due.get)
                delay = due[sid] - time.monotonic()
                if delay > 0:
                    self._wake_event.wait(delay)
                    continue
                streamer = targets[sid]
                with self._lock:
                    self._checking = sid
                if not self._stop_event.is_set():
                    try:
                        result = self._inspect(streamer.screen_id)
                    except Exception as exc:
                        result = LiveResult(LiveStatus.ERROR, streamer.screen_id,
                                            message=f"Unexpected API client failure ({type(exc).__name__})")
                        log_exception(self._logger, exc, Category.API, "inspect", streamer=streamer.screen_id)
                    if not self._stop_event.is_set():
                        with self._lock:
                            self._checking = None
                            if self._runtime_enabled.get(streamer.screen_id, False):
                                self._states[streamer.screen_id] = result
                                checked = datetime.now(timezone.utc).isoformat()
                                previous = self._checks.get(sid, {})
                                confirmed = result.status in (LiveStatus.LIVE, LiveStatus.OFFLINE)
                                self._checks[sid] = {
                                    "last_checked_at": checked,
                                    "last_success_at": checked if confirmed else previous.get("last_success_at"),
                                    "last_confirmed_status": result.status.value if confirmed else previous.get("last_confirmed_status"),
                                    "last_result": result.status.value,
                                    "failure_reason": None if confirmed else result.message,
                                    "auth_failed": result.http_status in (401, 403) or
                                        result.message == "Authentication must be renewed",
                                }
                                self._observations[streamer.screen_id] = self._observations.get(streamer.screen_id, 0) + 1
                                self._observation_changed.notify_all()
                        self._log_state(result)
                        try:
                            if result.status == LiveStatus.LIVE and result.broadcast_id:
                                self._start_session(streamer, result.broadcast_id)
                            elif result.status == LiveStatus.OFFLINE:
                                self._request_session_stop(streamer.screen_id)
                            # UNKNOWN and ERROR do not start or stop a healthy recording.
                        except Exception as exc:
                            log_exception(self._logger, exc, Category.RECORD, "dispatch",
                                          streamer=streamer.screen_id)
                due[sid] = time.monotonic() + self.config.poll_interval_seconds
        except Exception as exc:
            log_exception(self._logger, exc, Category.INTERNAL, "polling")
            with self._lock:
                for streamer in self.config.streamers:
                    if self._runtime_enabled.get(streamer.screen_id, False):
                        self._states[streamer.screen_id] = LiveResult(
                            LiveStatus.ERROR, streamer.screen_id,
                            message="Unexpected monitor coordinator failure",
                        )
        finally:
            with self._lock:
                self._checking = None
                self._monitoring = False
            self._logger.info("monitor stopped")

    def _start_session(self, streamer: StreamerConfig, broadcast_id: str, *, manual=False) -> None:
        screen_id = streamer.screen_id
        old_session: RecordingSession | None = None
        with self._lock:
            if not self._runtime_enabled.get(screen_id, False) or self._stop_event.is_set():
                return
            current = self._sessions.get(screen_id)
            if current and current.broadcast_id == broadcast_id and not manual:
                return
            seen = self._seen_broadcasts.setdefault(screen_id, [])
            if broadcast_id in seen and not manual:
                return
            options = {"recordings_dir": self.config.recordings_dir} if self.config.recordings_dir else {}
            output_path = create_broadcast_path(self.config.data_dir, screen_id,
                                                broadcast_id, self.config.timezone,
                                                reserved_directories=self._store.reserved_recording_directories(),
                                                **options)
            session_class = SegmentedRecordingSession if self._segmented else RecordingSession
            options = ({"store": self._store, "retry_check": self._confirm_retry, "confirm_end": self._confirm_end, "config": self.config}
                       if self._segmented else {})
            session = session_class(
                screen_id=screen_id,
                broadcast_id=broadcast_id,
                stream_url=self._stream_url(screen_id),
                quality_preference=streamer.quality_preference or self.config.default_quality,
                output_path=output_path,
                engine=self._engine,
                logger=self._logger,
                media_validator=self._media_validator,
                state_callback=self._store.save_session,
                **options,
            )
            # Do not publish a session or consume the broadcast ID if start fails.
            try:
                session.start()
            except Exception:
                # Do not repeatedly dispatch the same broadcast after a persistence failure.
                seen.append(broadcast_id)
                raise
            if current and current.status not in (SessionStatus.COMPLETED, SessionStatus.ERROR,
                                                   SessionStatus.NEEDS_REVIEW):
                old_session = current
                self._retiring_sessions.append(old_session)
            self._sessions[screen_id] = session
            self._session_started[screen_id] = time.monotonic()
            if broadcast_id not in seen:
                seen.append(broadcast_id)
            if len(seen) > 256:
                del seen[:-256]
        if old_session:
            # Request stop without blocking this global monitor coordinator.
            old_session.stop(timeout=0, reason="BROADCAST_CHANGED")
        self._logger.info("recording session dispatched screen_id=%s broadcast_id=%s",
                          screen_id, broadcast_id)

    def _confirm_end(self, screen_id, broadcast_id, stop_event):
        """Ask for at most two fresh budgeted observations after EOF."""
        deadline = time.monotonic() + 15
        with self._observation_changed:
            for attempt in range(2):
                if stop_event.is_set() or self._stop_event.is_set() or time.monotonic() >= deadline:
                    return "UNCONFIRMED"
                previous = self._observations.get(screen_id, 0)
                self._requested.add(screen_id)
                self._wake_event.set()
                while self._observations.get(screen_id, 0) == previous:
                    if stop_event.is_set() or self._stop_event.is_set() or time.monotonic() >= deadline:
                        return "UNCONFIRMED"
                    self._observation_changed.wait(0.1)
                result = self._states.get(screen_id)
                if result and result.status == LiveStatus.OFFLINE:
                    return "OFFLINE"
                if result and result.status == LiveStatus.LIVE and result.broadcast_id:
                    if result.broadcast_id != broadcast_id:
                        return "REPLACED"
                    if attempt:
                        return "LIVE"
                if not attempt:
                    self._observation_changed.wait_for(
                        lambda: stop_event.is_set() or self._stop_event.is_set(),
                        timeout=min(2, max(0, deadline - time.monotonic())))
            return "UNCONFIRMED"

    def _confirm_retry(self, screen_id, broadcast_id, stop_event):
        """Wait for a fresh regular poll, sharing the existing API request budget."""
        with self._observation_changed:
            previous = self._observations.get(screen_id, 0)
            self._requested.add(screen_id)
            self._wake_event.set()
            while (not stop_event.is_set() and not self._stop_event.is_set()
                   and self._runtime_enabled.get(screen_id, False)):
                if self._observations.get(screen_id, 0) > previous:
                    result = self._states.get(screen_id)
                    return bool(result and result.status == LiveStatus.LIVE and result.broadcast_id == broadcast_id)
                self._observation_changed.wait(0.1)
        return False

    def _request_session_stop(self, screen_id: str) -> None:
        with self._lock:
            session = self._sessions.get(screen_id)
        if session and session.status not in (SessionStatus.COMPLETED, SessionStatus.ERROR,
                                               SessionStatus.NEEDS_REVIEW):
            if not session.stop(timeout=0, reason="API_OFFLINE"):
                self._logger.info("recording stop requested screen_id=%s broadcast_id=%s",
                                  screen_id, session.broadcast_id)

    def _collect_retired(self) -> None:
        with self._lock:
            self._retiring_sessions = [session for session in self._retiring_sessions
                                       if session._thread.is_alive()]

    @staticmethod
    def _wait_sessions(sessions: list[RecordingSession], deadline: float) -> bool:
        for session in sessions:
            remaining = max(0.0, deadline - time.monotonic())
            if session._thread.ident is not None:
                session._thread.join(remaining)
        return all(not session._thread.is_alive() for session in sessions)

    def snapshot(self) -> dict:
        now = time.monotonic()
        with self._lock:
            states = dict(self._states)
            sessions = dict(self._sessions)
            started = dict(self._session_started)
            enabled = dict(self._runtime_enabled)
            monitoring = self._monitoring
            checks = dict(self._checks)
            checking = self._checking
        rates = [r.rate_limit for r in states.values() if r.rate_limit]
        successes = [c.get("last_success_at") for c in checks.values() if c.get("last_success_at")]
        streamer_status: dict[str, dict] = {}
        for streamer in self.config.streamers:
            screen_id = streamer.screen_id
            result = states.get(screen_id)
            session = sessions.get(screen_id)
            is_recording = bool(session and session.status == SessionStatus.RECORDING)
            streamer_status[screen_id] = {
                "enabled": enabled.get(screen_id, False),
                "live_status": result.status.value if result else LiveStatus.UNKNOWN.value,
                "message": result.message if result else "Monitoring has not started",
                "check": checks.get(screen_id, {}),
                "checking": monitoring and checking == screen_id,
                "session": session.snapshot() if session else None,
                "recording_seconds": int(now - started[screen_id]) if is_recording and screen_id in started else 0,
            }
        enabled_statuses = [streamer_status[s.screen_id] for s in self.config.streamers
                            if enabled.get(s.screen_id, False)]
        primary = enabled_statuses[0] if enabled_statuses else next(iter(streamer_status.values()), None)
        return {
            "monitoring": monitoring,
            "last_api_success": max(successes) if successes else None,
            "api_rate_remaining": min((r.remaining for r in rates if r.remaining is not None), default=None),
            "api_rate_reset": max((r.reset_epoch for r in rates if r.reset_epoch is not None), default=None),
            "live_status": primary["live_status"] if primary else LiveStatus.UNKNOWN.value,
            "message": primary["message"] if primary else "No configured streamers",
            "session": primary["session"] if primary else None,
            "recording_seconds": primary["recording_seconds"] if primary else 0,
            "streamers": streamer_status,
            "active_sessions": [value["session"] for value in streamer_status.values()
                                if value["session"] and value["session"]["status"]
                                in (SessionStatus.STARTING.value, SessionStatus.RECORDING.value,
                                    SessionStatus.RECONNECTING.value, SessionStatus.STOPPING.value,
                                    SessionStatus.FINALIZING.value)],
        }

    def _log_state(self, result: LiveResult) -> None:
        rate = result.rate_limit
        self._logger.info("monitor state screen_id=%s status=%s broadcast_id=%s http_status=%s "
                          "rate_remaining=%s rate_reset=%s message=%s",
                          result.screen_id, result.status.value, result.broadcast_id or "-",
                          result.http_status or "-", rate.remaining if rate else "-",
                          rate.reset_epoch if rate else "-", result.message)

    def _inspect(self, screen_id: str) -> LiveResult:
        """Serialize all API inspections and share server-provided backoff across targets."""
        with self._api_lock:
            now = time.monotonic()
            if self._api_not_before > now:
                return LiveResult(LiveStatus.UNKNOWN, screen_id, message="API request budget exhausted")
            delay = self._api_next_inspection_at - now
            if delay > 0:
                if threading.current_thread() is self._monitor_thread:
                    if self._stop_event.wait(delay):
                        raise ApplicationError("Monitoring stopped")
                else:
                    time.sleep(delay)
            result = self._api.inspect(screen_id)
            # Poll interval is per streamer. A separate short global spacing
            # protects clients that do not themselves provide a request budget.
            self._api_next_inspection_at = time.monotonic() + min(1.05, self.config.poll_interval_seconds)
            rate = result.rate_limit
            if rate and rate.remaining == 0 and rate.reset_epoch:
                wait_seconds = max(0, rate.reset_epoch - int(time.time()))
                self._api_not_before = max(self._api_not_before, time.monotonic() + wait_seconds)
            return result

    @staticmethod
    def _stream_url(screen_id: str) -> str:
        return f"https://twitcasting.tv/{screen_id}"

    def _release_instance_lock(self) -> None:
        with self._lock:
            guard, self._instance_lock = self._instance_lock, None
        if guard is not None:
            guard.release()

    def close(self) -> bool:
        """Stop work and release this service's data-directory lock."""
        result = self.stop_monitoring(timeout=90)
        if result:
            self._release_instance_lock()
        return result
