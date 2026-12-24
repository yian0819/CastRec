"""Private recording worker. Control is a bounded stdin protocol, never CLI secrets."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from pathlib import Path
from requests.exceptions import ConnectionError as RequestConnectionError, Timeout as RequestTimeout
from streamlink.exceptions import StreamError

from twitcasting_recorder.engine import source_label
from twitcasting_recorder.engine import (
    EngineError, InsufficientDiskSpaceError, RecordingWriteError, StreamlinkEngine, StreamReadError,
    StreamUnavailableError, UnsupportedMediaFormatError,
)

PROTOCOL_VERSION = 1
MAX_MESSAGE = 16384


def failure_kind(exc: Exception) -> str:
    cause = exc
    seen = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, (RequestConnectionError, RequestTimeout, TimeoutError, ConnectionError)):
            return "NETWORK_ERROR"
        cause = cause.__cause__ or cause.__context__
    if isinstance(exc, InsufficientDiskSpaceError):
        return "DISK_FULL"
    if isinstance(exc, UnsupportedMediaFormatError):
        return "UNSUPPORTED_FORMAT"
    if isinstance(exc, StreamUnavailableError):
        return "STREAM_UNAVAILABLE"
    if isinstance(exc.__cause__, StreamError) and getattr(exc, "stage", None) in ("open", "first_packet", "read"):
        return "READER_ERROR"
    if isinstance(exc, StreamReadError):
        cause = exc.__cause__ or exc.__context__
        return "READER_ERROR" if isinstance(cause, (OSError, StreamError)) else "ENGINE_ERROR"
    if isinstance(exc, (RecordingWriteError, OSError)):
        return "WRITE_ERROR"
    return "ENGINE_ERROR"


def diagnostic_fields(exc: Exception) -> dict:
    # Never serialize exception messages, which may contain signed URLs.
    cause = exc
    seen = set()
    while (cause.__cause__ or cause.__context__) is not None and id(cause) not in seen:
        seen.add(id(cause))
        cause = cause.__cause__ or cause.__context__
    name = type(cause).__name__
    stage = getattr(exc, "stage", None)
    return {"stage": stage if stage in {"resolve", "streams", "select", "open", "file_open",
                                       "first_packet", "read", "packet_write"} else "worker",
            "exception_type": name if re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,79}", name) else "Exception"}


def read_line() -> bytes:
    # Do not mix buffered stdin reads with the control listener.
    data = bytearray()
    while len(data) <= MAX_MESSAGE:
        char = os.read(0, 1)
        if not char or char == b"\n":
            return bytes(data) if char else b""
        data.extend(char)
    raise ValueError("message too long")


def _run() -> int:
    protocol_output = sys.stdout.buffer
    # Streamlink diagnostics may contain URLs. Never forward them to the parent.
    with open(os.devnull, "w", encoding="utf-8") as discard:
        sys.stdout = sys.stderr = discard
        output_lock = threading.Lock()

        def emit(kind: str, **fields) -> None:
            message = json.dumps({"version": PROTOCOL_VERSION, "kind": kind, **fields},
                                 ensure_ascii=True).encode("ascii") + b"\n"
            with output_lock:
                protocol_output.write(message)
                protocol_output.flush()

        stop = threading.Event()
        lock = threading.Lock()
        reader = None
        closed = False
        close_error = False
        reason = None
        warned = False

        def disk_warning(free: int) -> None:
            nonlocal warned
            if not warned:
                warned = True
                emit("DISK_WARNING", free_bytes=free)

        def close_reader(item=None) -> None:
            nonlocal closed, close_error
            with lock:
                target = item if item is not None else reader
                if target is None or closed:
                    return
                closed = True
                try:
                    target.close()
                except Exception:
                    close_error = True

        def opened(item) -> None:
            nonlocal reader
            with lock:
                reader = item
            if stop.is_set():
                close_reader(item)

        def listen() -> None:
            nonlocal reason
            try:
                line = read_line()
                reason = "STOP" if line == b"STOP" else ("PARENT_GONE" if not line else "INVALID_CONTROL")
            except (OSError, ValueError):
                reason = "CONTROL_ERROR"
            stop.set()
            close_reader()

        try:
            config = json.loads(read_line())
            if not isinstance(config, dict) or config.get("version") != PROTOCOL_VERSION:
                raise ValueError("invalid startup message")
            engine = StreamlinkEngine(minimum_free_space_bytes=config["minimum_free_space_bytes"],
                                      low_disk_action=config["low_disk_action"],
                                      ffmpeg_path=config.get("ffmpeg_path"))
            threading.Thread(target=listen, name="worker-control", daemon=True).start()
            result = engine.record_to_file(
                config["url"], tuple(config["preferences"]), Path(config["path"]), stop,
                on_reader_open=opened, on_first_packet=lambda: emit("READY"),
                on_sources=lambda names: emit("SOURCES", names=names),
                on_stream_selected=lambda name: emit("SELECTED", quality=source_label(name)),
                close_reader=close_reader,
                on_disk_warning=disk_warning,
                sync_on_close=True,
            )
            if reason != "STOP":
                if reason is None and not close_error and not result.trailing_bytes_discarded:
                    emit("ENDED", reason="NATURAL_EOF", bytes_written=result.bytes_written, trailing_bytes=0)
                    return 0
                emit("ERROR", reason=reason or "NATURAL_EOF")
                return 4
            if close_error:
                emit("ERROR", reason="READER_CLOSE_FAILED")
                return 17
            # TsPacketWriter never writes its incomplete pending packet. On an
            # acknowledged STOP it is safe to discard those unwritten bytes;
            # the parent still verifies the entire closed file and FFprobe.
            if not 0 <= result.trailing_bytes_discarded < 188:
                emit("ERROR", reason="INCOMPLETE_TS_TAIL")
                return 17
            emit("STOPPED", reason="STOP", bytes_written=result.bytes_written,
                 trailing_bytes=result.trailing_bytes_discarded)
            return 0
        except Exception as exc:
            # Never forward arbitrary exception strings, URLs or credentials.
            kind = failure_kind(exc)
            try:
                emit("ERROR", reason=kind, **diagnostic_fields(exc))
            except (OSError, ValueError):
                pass
            return 17


def main() -> int:
    try:
        return _run()
    finally:
        sys.stdout = sys.__stdout__
        sys.stderr = sys.__stderr__


if __name__ == "__main__":
    raise SystemExit(main())
