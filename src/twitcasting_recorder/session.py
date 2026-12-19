"""One independently managed broadcast recording session."""

from __future__ import annotations

import logging
import os
import threading
import uuid
from enum import Enum
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from twitcasting_recorder.engine import EngineError, RecordingResult, StreamlinkEngine
from twitcasting_recorder.media import MediaValidation, validate_transport_stream


class SessionStatus(str, Enum):
    STARTING = "STARTING"
    RECORDING = "RECORDING"
    STOPPING = "STOPPING"
    RECONNECTING = "RECONNECTING"
    FINALIZING = "FINALIZING"
    COMPLETED = "COMPLETED"
    ERROR = "ERROR"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class SessionStatePersistenceError(RuntimeError):
    pass


class RecordingSession:
    def __init__(
        self,
        *,
        screen_id: str,
        broadcast_id: str,
        stream_url: str,
        quality_preference: tuple[str, ...],
        output_path: Path,
        engine: StreamlinkEngine,
        logger: logging.Logger,
        media_validator: Callable[[Path], MediaValidation] = validate_transport_stream,
        state_callback: Callable[[dict], None] | None = None,
    ):
        self.screen_id = screen_id
        self.broadcast_id = broadcast_id
        self.session_id = uuid.uuid4().hex
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.ended_at: str | None = None
        self.output_path = output_path
        self.temporary_path = output_path.with_name(output_path.name + ".part")
        self.status = SessionStatus.STARTING
        self.error: str | None = None
        self.stop_reason: str | None = None
        self.result: RecordingResult | None = None
        self._event = threading.Event()
        self._reader = None
        self._reader_close_started = False
        self._reader_close_error: str | None = None
        self._reader_close_done = threading.Event()
        self._disk_warning_logged = False
        self._lock = threading.RLock()
        self._engine = engine
        self._logger = logger
        self._media_validator = media_validator
        self._state_callback = state_callback
        self._persistence_error: str | None = None
        self._stop_persistence_failed = False
        self._args = (stream_url, quality_preference, self.temporary_path, self._event)
        self._thread = threading.Thread(target=self._run, name=f"record-{screen_id}-{broadcast_id}", daemon=True)

    def start(self) -> None:
        with self._lock:
            if self._thread.ident is None:
                try:
                    self._publish_state_locked()
                except SessionStatePersistenceError as exc:
                    self.status = SessionStatus.NEEDS_REVIEW
                    self.error = str(exc)
                    self.ended_at = datetime.now(timezone.utc).isoformat()
                    raise
                self._thread.start()

    def _run(self) -> None:
        try:
            self.result = self._engine.record_to_file(
                *self._args,
                on_reader_open=self._set_reader,
                on_recording=self._mark_recording,
                on_reader_closed=self._clear_reader,
                close_reader=self._close_reader_once,
                on_disk_warning=self._log_disk_warning,
            )
            if self._stop_persistence_failed:
                raise SessionStatePersistenceError("Stop state could not be persisted")
            if self.result.termination_reason != "STOP":
                raise EngineError("Recording ended without a confirmed stop")
            if self._reader_close_error:
                raise EngineError(f"Streamlink reader close failed ({self._reader_close_error})")
            if self._event.is_set() and self.result.bytes_written == 0 and not self.result.output_path.exists():
                with self._lock:
                    self.status = SessionStatus.ERROR
                    self.error = "Recording stopped before media was received; no output could be validated"
                    self._finish_locked()
                return
            media = self._media_validator(self.result.output_path)
            if not media.valid or self.result.bytes_written <= 0 or self.result.trailing_bytes_discarded:
                reason = media.reason if not media.valid else (
                    f"MPEG-TS tail incomplete ({self.result.trailing_bytes_discarded} trailing bytes)"
                    if self.result.trailing_bytes_discarded else "Recording contains no media bytes"
                )
                raise EngineError(reason)
            if self.output_path.exists():
                raise EngineError("Final recording path already exists; refusing to overwrite")
            with self._lock:
                self.status = SessionStatus.FINALIZING
                self._publish_state_locked()
            # Same-directory rename is atomic and Windows refuses an existing target.
            os.rename(self.temporary_path, self.output_path)
            with self._lock:
                self.status = SessionStatus.COMPLETED
                self.error = None
                self._finish_locked()
            self._logger.info(
                "recording completed screen_id=%s broadcast_id=%s bytes=%d duration_seconds=%s stop_reason=%s",
                self.screen_id,
                self.broadcast_id,
                self.result.bytes_written,
                media.duration_seconds,
                self.stop_reason,
            )
        except SessionStatePersistenceError as exc:
            self._finish_with_error(str(exc), needs_review=True)
        except EngineError as exc:
            reason = (f"Streamlink reader close failed ({self._reader_close_error})"
                      if self._reader_close_error else str(exc))
            self._finish_with_error(reason, needs_review=self._persistence_error is not None)
        except Exception as exc:
            self._finish_with_error(f"Unexpected recording failure ({type(exc).__name__})",
                                    needs_review=self._persistence_error is not None)

    def _set_reader(self, reader) -> None:
        with self._lock:
            self._reader = reader
            should_close = self._event.is_set()
        if should_close:
            self._close_reader_once(reader)

    def _close_reader_once(self, reader) -> None:
        with self._lock:
            if self._reader_close_started:
                first_closer = False
            else:
                self._reader_close_started = True
                first_closer = True
        if not first_closer:
            self._reader_close_done.wait()
            if self._reader_close_error:
                raise EngineError(f"Streamlink reader close failed ({self._reader_close_error})")
            return
        try:
            reader.close()
        except Exception as exc:
            with self._lock:
                self._reader_close_error = type(exc).__name__
        finally:
            self._reader_close_done.set()
        if self._reader_close_error:
            raise EngineError(f"Streamlink reader close failed ({self._reader_close_error})")

    def _clear_reader(self) -> None:
        with self._lock:
            self._reader = None

    def _log_disk_warning(self, free_bytes: int) -> None:
        with self._lock:
            if self._disk_warning_logged:
                return
            self._disk_warning_logged = True
        self._logger.warning("recording continues below configured free-space threshold "
                             "screen_id=%s broadcast_id=%s free_bytes=%d",
                             self.screen_id, self.broadcast_id, free_bytes)

    def _mark_recording(self) -> None:
        with self._lock:
            if not self._event.is_set():
                self.status = SessionStatus.RECORDING
                self._publish_state_locked()
        self._logger.info("recording started screen_id=%s broadcast_id=%s output=%s",
                          self.screen_id, self.broadcast_id, self.temporary_path)

    def stop(self, timeout: float = 15.0, *, reason: str = "USER_STOP") -> bool:
        with self._lock:
            if self.status in (SessionStatus.COMPLETED, SessionStatus.ERROR, SessionStatus.NEEDS_REVIEW):
                return not self._thread.is_alive()
            if self._thread.ident is None:
                self._event.set()
                self.status = SessionStatus.ERROR
                self.error = "Recording never started; no output could be validated"
                self.ended_at = datetime.now(timezone.utc).isoformat()
                try:
                    self._publish_state_locked()
                except SessionStatePersistenceError:
                    self.status = SessionStatus.NEEDS_REVIEW
                return True
            first_request = not self._event.is_set()
            if first_request:
                self.stop_reason = reason
            self.status = SessionStatus.STOPPING
            self._event.set()
            reader = self._reader
            try:
                self._publish_state_locked()
            except SessionStatePersistenceError as exc:
                self.error = str(exc)
                self._stop_persistence_failed = True
        if first_request:
            self._logger.info("recording stop requested screen_id=%s broadcast_id=%s",
                              self.screen_id, self.broadcast_id)
        if first_request and reader is not None:
            threading.Thread(
                target=self._close_reader_for_stop,
                args=(reader,),
                name=f"close-{self.screen_id}-{self.broadcast_id}",
                daemon=True,
            ).start()
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _close_reader_for_stop(self, reader) -> None:
        try:
            self._close_reader_once(reader)
        except EngineError:
            self._logger.error("stream reader close failed screen_id=%s broadcast_id=%s error=%s",
                               self.screen_id, self.broadcast_id, self._reader_close_error)

    def snapshot(self) -> dict:
        with self._lock:
            visible_path = (self.output_path if self.status in (SessionStatus.FINALIZING,
                                                                 SessionStatus.COMPLETED)
                            or (self.status == SessionStatus.NEEDS_REVIEW and self.output_path.exists())
                            else self.temporary_path)
            return {
                "screen_id": self.screen_id,
                "session_id": self.session_id,
                "broadcast_id": self.broadcast_id,
                "status": self.status.value,
                "output_path": str(visible_path),
                "error": self.error,
                "started_at": self.started_at,
                "ended_at": self.ended_at,
                "stop_reason": self.stop_reason,
            }

    def _finish_locked(self) -> None:
        self.ended_at = datetime.now(timezone.utc).isoformat()
        self._publish_state_locked()

    def _finish_with_error(self, reason: str, *, needs_review: bool) -> None:
        with self._lock:
            self.status = SessionStatus.NEEDS_REVIEW if needs_review else SessionStatus.ERROR
            self.error = reason
            self.ended_at = datetime.now(timezone.utc).isoformat()
            try:
                self._publish_state_locked()
            except SessionStatePersistenceError as exc:
                self.status = SessionStatus.NEEDS_REVIEW
                self.error = f"{reason}; {exc}"
        self._logger.error("recording failed screen_id=%s broadcast_id=%s reason=%s",
                           self.screen_id, self.broadcast_id, self.error)

    def _publish_state_locked(self) -> None:
        callback = self._state_callback
        if callback is None:
            return
        snapshot = {
            "screen_id": self.screen_id, "session_id": self.session_id,
            "broadcast_id": self.broadcast_id, "status": self.status.value,
            "output_path": str(self.output_path if self.status in (SessionStatus.FINALIZING,
                                                                     SessionStatus.COMPLETED)
                                or (self.status == SessionStatus.NEEDS_REVIEW and self.output_path.exists())
                                else self.temporary_path),
            "error": self.error, "started_at": self.started_at, "ended_at": self.ended_at,
        }
        try:
            callback(snapshot)
            self._persistence_error = None
        except Exception as exc:
            from twitcasting_recorder.persistence import PersistenceError
            detail = str(exc) if isinstance(exc, PersistenceError) else type(exc).__name__
            self._persistence_error = f"SQLite session state update failed: {detail}"
            self._logger.error("session state persistence failed session_id=%s error_type=%s",
                               self.session_id, type(exc).__name__)
            raise SessionStatePersistenceError(self._persistence_error) from exc
