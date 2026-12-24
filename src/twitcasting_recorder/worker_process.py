"""Parent-side lifecycle for one isolated Streamlink recording worker."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from twitcasting_recorder.engine import EngineError, InsufficientDiskSpaceError, RecordingResult, StreamlinkEngine
from twitcasting_recorder.worker_job import WorkerJob
from twitcasting_recorder.runtime import no_window_flags, media_executable


class WorkerFailure(EngineError):
    def __init__(self, reason: str, *, retryable: bool = False, stage=None, exception_type=None, exit_code=None):
        details = [reason]
        if stage:
            details.append(f"stage={stage}")
        if exception_type:
            details.append(f"exception={exception_type}")
        if exit_code is not None:
            details.append(f"exit={exit_code}")
        super().__init__("; ".join(details))
        self.reason = reason
        self.retryable = retryable


def worker_command() -> list[str]:
    """Single launch point for a future frozen Windows executable."""
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).with_name("CastRecCLI.exe")
        return [str(executable), "--recording-worker"]
    return [sys.executable, "-m", "twitcasting_recorder.streamlink_worker"]


def worker_environment() -> dict[str, str]:
    # Use the same package as the parent even when an older wheel is installed.
    # Do not inherit application credentials or arbitrary Python startup hooks.
    allowed = ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE",
               "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    if not getattr(sys, "frozen", False):
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
    else:
        # PyInstaller's worker must inherit its bootloader environment.
        env.update({k: v for k, v in os.environ.items() if k.startswith("_PYI_")})
    return env


def verify_packet_alignment(path: Path, expected_bytes: int) -> None:
    """Check the closed file itself, not just the worker's reported counters."""
    try:
        if expected_bytes <= 0 or expected_bytes % 188 or path.stat().st_size != expected_bytes:
            raise EngineError("Worker file size is not a complete MPEG-TS packet sequence")
        with path.open("rb") as handle:
            while chunk := handle.read(188 * 512):
                if len(chunk) % 188 or any(chunk[i] != 0x47 for i in range(0, len(chunk), 188)):
                    raise EngineError("Worker file has invalid MPEG-TS packet alignment")
    except OSError as exc:
        raise EngineError(f"Cannot verify worker file ({type(exc).__name__})") from None


class RecordingWorker:
    def __init__(self, *, command=None, startup_timeout=45.0, stop_timeout=15.0):
        self.command = command or worker_command
        self.startup_timeout = startup_timeout
        self.stop_timeout = stop_timeout
        self.process = None
        self.messages: list[dict] = []
        self.protocol_error = False
        self._guard = threading.Lock()
        self._job = None
        self._readers = []
        self._writers = []
        self.stop_sent = False
        self.failed = False

    def _read_protocol(self) -> None:
        try:
            while True:
                line = self.process.stdout.readline(16385)
                if not line:
                    return
                if len(line) > 16384 or not line.endswith(b"\n"):
                    raise ValueError("oversized protocol message")
                message = json.loads(line)
                if (not isinstance(message, dict) or message.get("version") != 1
                        or message.get("kind") not in ("READY", "STOPPED", "ENDED", "ERROR", "DISK_WARNING", "SELECTED", "SOURCES")):
                    raise ValueError("invalid protocol message")
                with self._guard:
                    if len(self.messages) >= 64:
                        raise ValueError("too many protocol messages")
                    self.messages.append(message)
        except (OSError, ValueError, TypeError):
            self.protocol_error = True
            # Continue draining so a broken protocol cannot block the worker.
            self._drain(self.process.stdout)

    @staticmethod
    def _drain(pipe) -> None:
        try:
            while pipe.read(8192):
                pass
        except (OSError, ValueError):
            pass

    def _send(self, data: bytes) -> None:
        errors = []
        done = threading.Event()
        def write():
            try:
                self.process.stdin.write(data + b"\n")
                self.process.stdin.flush()
            except (OSError, ValueError) as exc:
                errors.append(exc)
            finally:
                done.set()
        thread = threading.Thread(target=write, daemon=True, name="worker-control-write")
        self._writers.append(thread)
        thread.start()
        if not done.wait(self.stop_timeout):
            raise OSError("Worker control write timed out")
        if errors:
            raise errors[0]

    def run(self, config: dict, stop_event: threading.Event, on_ready=None, on_disk_warning=None,
            on_quality_selected=None) -> RecordingResult:
        started = time.monotonic()
        stop_at = None
        ready = False
        consumed = 0
        selected = None
        try:
            self._job = WorkerJob()
            self.process = subprocess.Popen(self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, shell=False, close_fds=True,
                                            env=worker_environment(), creationflags=no_window_flags())
            self._job.assign(self.process)
            for target in (self._read_protocol, lambda: self._drain(self.process.stderr)):
                thread = threading.Thread(target=target, daemon=True, name="worker-pipe")
                thread.start()
                self._readers.append(thread)
            self._send(json.dumps({"version": 1, **config}, ensure_ascii=True).encode("ascii"))
            while True:
                with self._guard:
                    messages = self.messages[consumed:]
                    consumed = len(self.messages)
                for message in messages:
                    kind = message["kind"]
                    if kind == "READY":
                        if ready:
                            self.protocol_error = True
                        ready = True
                        if on_ready and not stop_event.is_set():
                            on_ready()
                    elif kind == "DISK_WARNING" and on_disk_warning:
                        free = message.get("free_bytes")
                        if type(free) is int:
                            on_disk_warning(free)
                    elif kind == "SELECTED":
                        quality = message.get("quality")
                        if isinstance(quality, str) and len(quality) <= 100:
                            selected = quality
                            if on_quality_selected:
                                on_quality_selected(quality)
                now = time.monotonic()
                if self.protocol_error:
                    raise EngineError("Worker protocol error")
                if self.process.poll() is not None:
                    break
                if stop_event.is_set() and not self.stop_sent:
                    self.stop_sent = True
                    stop_at = now
                    try:
                        self._send(b"STOP")
                    except (OSError, ValueError):
                        raise EngineError("Worker STOP communication failed") from None
                if stop_at is not None and now - stop_at >= self.stop_timeout:
                    raise EngineError("Worker STOP timed out")
                if not ready and stop_at is None and now - started >= self.startup_timeout:
                    # Cleanup in finally must finish before this failure reaches
                    # the retry coordinator.
                    raise WorkerFailure("FIRST_PACKET_TIMEOUT" if selected else "STARTUP_TIMEOUT",
                                        retryable=True, stage="first_packet" if selected else "streams")
                time.sleep(0.02)
            for thread in self._readers:
                thread.join(2)
            if any(thread.is_alive() for thread in self._readers):
                raise EngineError("Worker pipe did not close")
            if self.protocol_error:
                raise EngineError("Worker protocol error")
            for message in self.messages[consumed:]:
                if message["kind"] == "SELECTED":
                    selected = message.get("quality")
            from twitcasting_recorder.engine import source_label
            offered = next((tuple(source_label(n) for n in m["names"][:40])
                            for m in self.messages if m["kind"] == "SOURCES"), ())
            terminal = [m for m in self.messages if m["kind"] in ("STOPPED", "ENDED", "ERROR")]
            if (ready and self.process.returncode == 0 and len(terminal) == 1
                    and terminal[0].get("kind") == "ENDED" and terminal[0].get("reason") == "NATURAL_EOF"):
                size = terminal[0].get("bytes_written")
                if type(size) is int and size > 0 and terminal[0].get("trailing_bytes") == 0:
                    verify_packet_alignment(Path(config["path"]), size)
                    return RecordingResult(Path(config["path"]), size, 0, "NATURAL_EOF", selected, offered)
            if (not ready or not self.stop_sent or self.process.returncode != 0 or len(terminal) != 1
                    or terminal[0].get("kind") != "STOPPED" or terminal[0].get("reason") != "STOP"):
                reason = terminal[0].get("reason") if len(terminal) == 1 else "NO_TERMINAL"
                # Only fixed, known worker codes may enter user-visible errors.
                if reason == "DISK_FULL":
                    raise InsufficientDiskSpaceError("Recording stopped: disk space insufficient")
                if reason in ("NATURAL_EOF", "NETWORK_ERROR", "READER_ERROR", "STREAM_UNAVAILABLE") and self.process.returncode in (4, 17):
                    terminal_message = terminal[0]
                    stage = terminal_message.get("stage")
                    exc_type = terminal_message.get("exception_type")
                    if stage not in ("resolve", "streams", "select", "open", "file_open", "first_packet",
                                     "read", "packet_write", "worker"):
                        stage = None
                    if not isinstance(exc_type, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,79}", exc_type):
                        exc_type = None
                    raise WorkerFailure(reason, retryable=True, stage=stage, exception_type=exc_type,
                                        exit_code=self.process.returncode)
                allowed = {"NATURAL_EOF", "PARENT_GONE", "INVALID_CONTROL", "CONTROL_ERROR", "NETWORK_ERROR",
                           "ENGINE_ERROR", "READER_ERROR", "WRITE_ERROR", "READER_CLOSE_FAILED",
                           "INCOMPLETE_TS_TAIL", "UNSUPPORTED_FORMAT", "STREAM_UNAVAILABLE"}
                terminal_message = terminal[0] if len(terminal) == 1 else {}
                stage = terminal_message.get("stage")
                exc_type = terminal_message.get("exception_type")
                if stage not in ("resolve", "streams", "select", "open", "file_open", "first_packet",
                                 "read", "packet_write", "worker"):
                    stage = None
                if not isinstance(exc_type, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,79}", exc_type):
                    exc_type = None
                raise WorkerFailure(reason if reason in allowed else "WORKER_FAILURE", stage=stage,
                                    exception_type=exc_type, exit_code=self.process.returncode)
            size = terminal[0].get("bytes_written")
            trailing = terminal[0].get("trailing_bytes")
            if (type(size) is not int or type(trailing) is not int or size <= 0
                    or not 0 <= trailing < 188):
                raise EngineError("Worker returned incomplete media")
            verify_packet_alignment(Path(config["path"]), size)
            return RecordingResult(Path(config["path"]), size, trailing, "STOP", selected, offered)
        except EngineError:
            self.failed = True
            raise
        except Exception as exc:
            self.failed = True
            raise EngineError(f"Worker lifecycle failed ({type(exc).__name__})") from None
        finally:
            # A forced exit is cleanup only, never a successful recording.
            if self.process is not None:
                if self.process.poll() is None:
                    try:
                        self.process.terminate()
                        self.process.wait(timeout=5)
                    except (OSError, subprocess.TimeoutExpired):
                        if self._job:
                            self._job.close()
                        try:
                            self.process.kill()
                            self.process.wait(timeout=5)
                        except (OSError, subprocess.TimeoutExpired):
                            # Do not return while an owned worker may still be writing.
                            self.process.wait()
                # Close the job before joining pipe readers, so any owned descendants
                # cannot keep inherited pipe ends open after the worker exits.
                if self._job:
                    self._job.close()
                for thread in self._readers:
                    thread.join(2)
                for thread in self._writers:
                    thread.join(2)
                for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
                    if pipe:
                        pipe.close()
                if os.name == "nt":
                    # Popen has already observed exit; release its owned Windows handle.
                    self.process._handle.Close()
            if self._job:
                self._job.close()


class ProcessStreamlinkEngine(StreamlinkEngine):
    """Production adapter. Probe stays in the existing engine; recording uses a worker."""

    def record_to_file(self, url, preferences, output_path, stop_event, *, on_recording=None,
                       on_disk_warning=None, on_quality_selected=None, **_callbacks):
        config = {"url": url, "preferences": list(preferences), "path": str(output_path),
                  "minimum_free_space_bytes": self._minimum_free_space_bytes,
                  "low_disk_action": self._low_disk_action, "ffmpeg_path": media_executable("ffmpeg")}
        return RecordingWorker().run(config, stop_event, on_recording, on_disk_warning, on_quality_selected)
