"""Logical broadcast session with bounded retries and independently published segments."""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path
import threading
import uuid
import re
from fractions import Fraction

from twitcasting_recorder.engine import EngineError, source_label
from twitcasting_recorder.persistence import PersistenceError, utc_now
from twitcasting_recorder.remux import RemuxError, probe_segment, publish_new, remux_segments
from twitcasting_recorder.session import RecordingSession, SessionStatePersistenceError, SessionStatus
from twitcasting_recorder.worker_process import WorkerFailure
from twitcasting_recorder.errors import Category, log_exception


class SegmentedRecordingSession(RecordingSession):
    def __init__(self, *, store, retry_check, config, confirm_end=None, **kwargs):
        super().__init__(**kwargs)
        self.store = store
        self.retry_check = retry_check
        self.config = config
        self.output_path = self.output_path.parent / ("final." + config.target_container)
        self.temporary_path = self.output_path.with_name(".remux_" + uuid.uuid4().hex + ".part")
        self._media_cancel = threading.Event()
        self._segments = []
        self.retry_number = 0
        self.phase = "STARTING"
        self._persisted_status = None
        self.confirm_end = confirm_end
        self.actual_quality = None
        self.had_recording = False
        self.recorded_duration_seconds = 0.0

    def _quality_selected(self, quality):
        with self._lock:
            self.actual_quality = None if quality in ("best", "worst") else quality

    def _mark_recording(self):
        super()._mark_recording()
        with self._lock:
            if self.status == SessionStatus.RECORDING:
                self.phase = "RECORDING"
                self.had_recording = True

    def start(self):
        self.store.save_pipeline(self.session_id, self.output_path, "STARTING", self.temporary_path)
        super().start()

    def _publish_state_locked(self):
        if self._state_callback is None:
            return
        allowed = {
            None: {"STARTING"},
            "STARTING": {"RECORDING", "RECONNECTING", "STOPPING", "NEEDS_REVIEW", "ERROR"},
            "RECORDING": {"RECONNECTING", "STOPPING", "FINALIZING", "NEEDS_REVIEW", "ERROR"},
            "RECONNECTING": {"STARTING", "STOPPING", "FINALIZING", "NEEDS_REVIEW", "ERROR"},
            "STOPPING": {"FINALIZING", "NEEDS_REVIEW", "ERROR"},
            "FINALIZING": {"COMPLETED", "NEEDS_REVIEW", "ERROR"},
        }
        next_status = self.status.value
        if next_status != self._persisted_status and next_status not in allowed.get(self._persisted_status, set()):
            raise SessionStatePersistenceError("Invalid recording state transition")
        snapshot = {"screen_id": self.screen_id, "session_id": self.session_id,
                    "broadcast_id": self.broadcast_id, "status": self.status.value,
                    "output_path": str(self.output_path), "error": self.error,
                    "started_at": self.started_at, "ended_at": self.ended_at}
        try:
            self._state_callback(snapshot)
            self._persisted_status = next_status
            self._persistence_error = None
        except Exception as exc:
            self._persistence_error = f"SQLite session state update failed: {exc}" if isinstance(
                exc, PersistenceError) else f"SQLite session state update failed ({type(exc).__name__})"
            raise SessionStatePersistenceError(self._persistence_error) from exc

    def snapshot(self):
        with self._lock:
            return {"screen_id": self.screen_id, "session_id": self.session_id,
                    "broadcast_id": self.broadcast_id, "status": self.status.value,
                    "output_path": str(self.output_path), "error": self.error,
                    "started_at": self.started_at, "ended_at": self.ended_at,
                    "stop_reason": self.stop_reason, "retry_number": self.retry_number,
                    "phase": self.phase, "segment_count": len(self._segments),
                    "actual_quality": self.actual_quality, "had_recording": self.had_recording,
                    "recorded_duration_seconds": self.recorded_duration_seconds}

    def stop(self, timeout=15.0, *, reason="USER_STOP"):
        # Decide and signal under the transition lock, but join outside it.
        with self._lock:
            if self.status != SessionStatus.FINALIZING and not self._event.is_set():
                super().stop(0, reason=reason)
            thread = self._thread
        if thread.ident is not None:
            thread.join(timeout)
        return not thread.is_alive()

    def cancel_media(self):
        with self._lock:
            if self.status == SessionStatus.FINALIZING:
                self._media_cancel.set()

    def _transition(self, status, phase):
        with self._lock:
            self.status = status
            self.phase = phase
            self._publish_state_locked()

    def _run(self):
        valid_paths = []
        source_stats = {}
        incomplete = None
        unvalidated_media = False
        cancelled_wait = False
        try:
            for number in range(1, self.config.max_reconnect_attempts + 2):
                if self._event.is_set():
                    incomplete = "Stopped before the next segment"
                    break
                path = self.output_path.parent / f"segment_{number:03d}.ts"
                part = path.with_name(path.name + ".part")
                try:
                    engine_version = version("streamlink")
                except Exception:
                    engine_version = "unknown"
                segment = {"session_id": self.session_id, "number": number, "broadcast_id": self.broadcast_id,
                           "retry_number": number - 1, "started_at": utc_now(), "path": path,
                           "status": "STARTING", "quality": "unknown",
                           "engine_version": engine_version}
                self.store.save_segment(segment)
                try:
                    self.phase = "RECONNECTING" if number > 1 else "CONNECTING"
                    self.actual_quality = None
                    result = self._engine.record_to_file(
                        self._args[0], self._args[1], part, self._event,
                        on_recording=self._mark_recording, on_disk_warning=self._log_disk_warning,
                        on_quality_selected=self._quality_selected)
                    # A returned result means the worker exited cleanly and closed the file.
                    if self._stop_persistence_failed:
                        raise SessionStatePersistenceError("Stop state could not be persisted")
                    try:
                        info = probe_segment(result.output_path)
                    except RemuxError as exc:
                        raise RemuxError(str(exc), Category.INPUT) from exc
                    info["preferred"] = [source_label(n) for n in self._args[1][:10]]
                    info["offered"] = result.offered
                    video = next((s for s in info["streams"] if s["codec_type"] == "video"), {})
                    self._logger.info("quality preferred=%s offered=%s selected=%s dimensions=%sx%s",
                                      info["preferred"], result.offered, source_label(result.stream_name),
                                      video.get("width"), video.get("height"))
                    self.recorded_duration_seconds += info["duration"]
                    for stream in info.get("streams", []):
                        if stream.get("codec_type") == "video" and isinstance(stream.get("height"), int):
                            height = stream["height"]
                            try:
                                fps = float(Fraction(stream.get("avg_frame_rate") or "0"))
                            except (ValueError, ZeroDivisionError):
                                fps = 0
                            self.actual_quality = f"{height}p{round(fps)}" if fps > 0 else f"{height}p"
                            break
                    publish_new(part, path)
                    stat = path.stat()
                    source_stats[path] = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
                    end_reason = self.stop_reason if result.termination_reason == "STOP" else result.termination_reason
                    segment.update(status="VALIDATED", ended_at=utc_now(), reason=end_reason or result.termination_reason,
                                   probe=info, quality=result.stream_name or "unknown", exit_code=0)
                    self.store.save_segment(segment)
                    if number > 1:
                        self.store.save_reconnect(self.session_id, number - 1, "", "SUCCEEDED")
                    self._segments.append(path)
                    valid_paths.append(path)
                    if result.termination_reason == "STOP":
                        break
                    if result.termination_reason != "NATURAL_EOF":
                        incomplete = "Unconfirmed segment end"
                        break
                    failure = "NATURAL_EOF"
                    if self.confirm_end and not self._event.is_set():
                        self.phase = "CONFIRMING_END"
                        outcome = self.confirm_end(self.screen_id, self.broadcast_id, self._event)
                        if outcome == "OFFLINE":
                            break
                        if outcome == "REPLACED":
                            incomplete = "Broadcast replaced before end confirmation"
                            break
                    if self.stop_reason == "API_OFFLINE":
                        break
                except WorkerFailure as exc:
                    failure = str(exc)
                    unvalidated_media |= part.is_file() and part.stat().st_size > 0
                    segment.update(status="NEEDS_REVIEW", path=part, ended_at=utc_now(), reason=failure,
                                   error_class=exc.reason)
                    self.store.save_segment(segment)
                    if number > 1:
                        self.store.save_reconnect(self.session_id, number - 1, "", "FAILED")
                    if not exc.retryable:
                        incomplete = failure
                        break
                except Exception as exc:
                    segment.update(status="NEEDS_REVIEW", path=part if part.exists() else path, ended_at=utc_now(),
                                   reason=type(exc).__name__, error_class=type(exc).__name__)
                    self.store.save_segment(segment)
                    if number > 1:
                        self.store.save_reconnect(self.session_id, number - 1, "", "FAILED")
                    raise
                if self._event.is_set():
                    if failure == "NATURAL_EOF" and self.stop_reason == "API_OFFLINE":
                        break
                    incomplete = "Stopped after interrupted segment"
                    break
                if number > self.config.max_reconnect_attempts:
                    incomplete = f"Reconnect attempts exhausted: {failure}"
                    break
                self.retry_number = number
                self.store.save_reconnect(self.session_id, number, failure, "WAITING")
                self._logger.info("reconnect waiting session_id=%s attempt=%d reason=%s",
                                  self.session_id, number, failure)
                with self._lock:
                    if self._event.is_set():
                        self.store.save_reconnect(self.session_id, number, failure, "CANCELLED")
                        if failure != "NATURAL_EOF" or self.stop_reason != "API_OFFLINE":
                            incomplete = "Reconnect cancelled"
                        break
                    self._transition(SessionStatus.RECONNECTING, "WAITING")
                if self._event.wait(self.config.reconnect_delay_seconds):
                    self.store.save_reconnect(self.session_id, number, failure, "CANCELLED")
                    incomplete = "Reconnect cancelled"
                    cancelled_wait = True
                    break
                observation = self.retry_check(self.screen_id, self.broadcast_id, self._event)
                if self._event.is_set():
                    self.store.save_reconnect(self.session_id, number, failure, "CANCELLED")
                    incomplete = "Reconnect cancelled"
                    cancelled_wait = True
                    break
                if not observation:
                    self.store.save_reconnect(self.session_id, number, failure, "UNCONFIRMED")
                    incomplete = "Same broadcast LIVE could not be confirmed"
                    break
                with self._lock:
                    if self._event.is_set():
                        self.store.save_reconnect(self.session_id, number, failure, "CANCELLED")
                        incomplete = "Reconnect cancelled"
                        cancelled_wait = True
                        break
                    self.store.save_reconnect(self.session_id, number, failure, "CONFIRMED")
                    self._logger.info("reconnect confirmed session_id=%s attempt=%d", self.session_id, number)
                    self._transition(SessionStatus.STARTING, "STARTING")
            if (cancelled_wait and failure == "NATURAL_EOF" and self.stop_reason == "API_OFFLINE"):
                cancelled_wait = False
                incomplete = None
            if not valid_paths:
                raise RemuxError(incomplete or "No validated segments")
            if cancelled_wait:
                raise RemuxError(incomplete)
            if unvalidated_media and not incomplete:
                incomplete = "Interrupted segment retained for review"
            self._transition(SessionStatus.FINALIZING, "MEDIA_PROCESSING")
            self.store.save_pipeline(self.session_id, self.output_path, "REMUXING", self.temporary_path, incomplete)

            def validated(info):
                self.store.save_pipeline(self.session_id, self.output_path, "VALIDATED", self.temporary_path,
                                         incomplete, {"tolerance": self.config.duration_tolerance_seconds,
                                                      "output": info, "partial": bool(incomplete),
                                                      "source_paths": [str(p) for p in valid_paths]})

            try:
                remux_segments(valid_paths, self.output_path, self.temporary_path,
                               self.config.target_container, self.config.duration_tolerance_seconds,
                               self._media_cancel, validated)
            except RemuxError as exc:
                self.store.save_pipeline(self.session_id, self.output_path, "FAILED", self.temporary_path, str(exc))
                raise
            self.store.save_pipeline(self.session_id, self.output_path,
                                     "PARTIAL" if incomplete else "PUBLISHED", self.temporary_path, incomplete)
            with self._lock:
                self.status = SessionStatus.NEEDS_REVIEW if incomplete else SessionStatus.COMPLETED
                self.phase = self.status.value
                self.error = incomplete
                self._finish_locked()
            if (self.status == SessionStatus.COMPLETED and self.output_path.suffix.lower() in (".mp4", ".mkv")
                    and not self.config.keep_original_segments):
                self._cleanup_sources(valid_paths, source_stats)
            self._logger.info("media processing finished session_id=%s segments=%d result=%s",
                              self.session_id, len(valid_paths), self.status.value)
        except Exception as exc:
            category = (Category.DATABASE if isinstance(exc, (PersistenceError, SessionStatePersistenceError))
                        else exc.category if isinstance(exc, RemuxError)
                        else Category.WORKER if isinstance(exc, WorkerFailure)
                        else Category.RECORD if isinstance(exc, EngineError) else Category.INTERNAL)
            log_exception(self._logger, exc, category, "recording", streamer=self.screen_id,
                          session=self.session_id, transient=isinstance(exc, WorkerFailure) and exc.retryable)
            reason = str(exc) if isinstance(exc, (EngineError, RemuxError, SessionStatePersistenceError,
                                                   PersistenceError)) else type(exc).__name__
            self.phase = "NEEDS_REVIEW"
            self._finish_with_error(f"TCR_{category.value}: {reason}" if isinstance(exc, RemuxError) else reason, needs_review=True)

    def _cleanup_sources(self, paths, stats):
        """Delete only this successfully committed session's unchanged source files."""
        for path in paths:
            match = re.fullmatch(r"segment_(\d{3,})\.ts", path.name)
            number = int(match.group(1)) if match else -1
            try:
                if (path.parent != self.output_path.parent or path.is_symlink()
                        or number < 1 or path not in stats):
                    raise OSError("Unexpected source path")
                current = path.stat()
                identity = (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns)
                if identity != stats.get(path):
                    raise OSError("Source file changed")
                self.store.set_segment_cleanup(self.session_id, number, "DELETE_PENDING")
                path.unlink()
                self.store.set_segment_cleanup(self.session_id, number, "DELETED")
            except Exception as exc:
                self._logger.warning("source cleanup failed session_id=%s segment=%d error_type=%s",
                                     self.session_id, number, type(exc).__name__)
