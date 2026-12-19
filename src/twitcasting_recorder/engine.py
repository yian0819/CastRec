"""Streamlink adapter. It fetches media; it does not implement extraction."""

from __future__ import annotations

import threading
import shutil
import sys
import errno
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from streamlink import Streamlink
from twitcasting_recorder.transport_reader import TransportReader


def create_streamlink_session():
    import sys
    if not getattr(sys, "frozen", False):
        return Streamlink()
    # Frozen plugin discovery cannot rely on source files on disk.
    from streamlink.plugins.twitcasting import __plugin__ as twitcasting
    from streamlink.plugins.hls import __plugin__ as hls
    session = Streamlink(plugins_builtin=False)
    session.plugins.update({"twitcasting": twitcasting, "hls": hls})
    return session


class EngineError(RuntimeError):
    pass


class InsufficientDiskSpaceError(EngineError):
    pass


class StreamReadError(EngineError):
    pass


class RecordingWriteError(EngineError):
    pass


class UnsupportedMediaFormatError(EngineError):
    pass


class StreamUnavailableError(EngineError):
    pass


@dataclass(frozen=True)
class ProbeResult:
    stream_names: tuple[str, ...]


@dataclass(frozen=True)
class RecordingResult:
    output_path: Path
    bytes_written: int
    trailing_bytes_discarded: int
    termination_reason: str = "STOP"
    stream_name: str | None = None


class TsPacketWriter:
    """Write complete 188-byte MPEG-TS packets; leave no partial tail."""

    PACKET_SIZE = 188

    def __init__(self, output):
        self._output = output
        self._pending = bytearray()
        self.bytes_written = 0

    def write(self, data: bytes) -> None:
        self._pending.extend(data)
        full_size = len(self._pending) // self.PACKET_SIZE * self.PACKET_SIZE
        if not full_size:
            return
        packet_data = self._pending[:full_size]
        if any(packet_data[offset] != 0x47 for offset in range(0, full_size, self.PACKET_SIZE)):
            raise UnsupportedMediaFormatError("Streamlink output is not aligned MPEG-TS; refusing to write a .ts file")
        written = self._output.write(packet_data)
        if written != full_size:
            raise EngineError("Recording file write was incomplete")
        self._output.flush()
        self.bytes_written += full_size
        del self._pending[:full_size]

    @property
    def trailing_bytes(self) -> int:
        return len(self._pending)


class StreamlinkEngine:
    def __init__(self, *, session_factory: Callable[[], Streamlink] = create_streamlink_session,
                 minimum_free_space_bytes: int = 0, low_disk_action: str = "STOP_SAFELY",
                 disk_usage: Callable = shutil.disk_usage, ffmpeg_path=None):
        self._session_factory = session_factory
        self._minimum_free_space_bytes = minimum_free_space_bytes
        self._low_disk_action = low_disk_action
        self._disk_usage = disk_usage
        self._ffmpeg_path = ffmpeg_path

    def _check_disk_space(self, path: Path, on_disk_warning: Callable[[int], None] | None) -> None:
        try:
            free = self._disk_usage(path.parent).free
        except OSError as exc:
            raise EngineError(f"Cannot check free disk space ({type(exc).__name__})") from exc
        if free < self._minimum_free_space_bytes:
            if self._low_disk_action == "STOP_SAFELY":
                raise InsufficientDiskSpaceError(
                    f"Free disk space below configured minimum ({free} bytes available)"
                )
            if on_disk_warning:
                on_disk_warning(free)

    def probe(self, url: str) -> ProbeResult:
        try:
            session = self._session_factory()
            streams = session.streams(url)
        except Exception as exc:
            raise EngineError(f"Streamlink could not probe the target ({type(exc).__name__})") from exc
        if not streams:
            raise EngineError("Streamlink found no available streams")
        names = tuple(streams.keys())
        return ProbeResult(names)

    @staticmethod
    def choose_stream(streams: dict, preferences: tuple[str, ...] | list[str]) -> str:
        # TwitCasting's ws_* streams contain fragmented MP4, whereas this
        # recording pipeline requires MPEG-TS. Streamlink's best alias ranks
        # ws_main first. Prefer the plugin's HLS variants for this pipeline.
        hls = [name for name in streams if name.startswith("hls_")]
        if hls and any(name.startswith("ws_") for name in streams):
            ordered = [name for name in ("hls_high", "hls_medium", "hls_low") if name in hls]
            ordered.extend(name for name in hls if name not in ordered)
            for preference in preferences:
                if preference in ordered:
                    return preference
                if preference == "best":
                    return ordered[0]
                if preference == "worst":
                    return ordered[-1]
                # These names do not establish a pixel height. Choose the
                # lowest offered HLS variant rather than invent a resolution.
                if re.fullmatch(r"\d{2,4}p(?:\d+)?", preference, re.I):
                    return ordered[-1]
            raise EngineError("No compatible TwitCasting HLS quality was requested")
        if any(name.startswith("ws_") for name in streams) and not hls:
            ordered = [name for name in ("ws_main", "ws_mobilesource", "ws_base") if name in streams]
            ordered.extend(name for name in streams if name.startswith("ws_") and name not in ordered)
            if "best" in preferences or not preferences:
                return ordered[0]
            if "worst" in preferences:
                return ordered[-1]
            for preference in preferences:
                if preference in ordered:
                    return preference
            if any(re.fullmatch(r"\d{2,4}p(?:\d+)?", p, re.I) for p in preferences):
                return ordered[-1]
            raise EngineError("No matching TwitCasting stream")
        # Streamlink names may include frame rates (720p60) or alternate
        # encodings. Prefer an exact name before applying resolution fallback.
        def resolution(name):
            match = re.fullmatch(r"(\d{2,4})p(?:\d+(?:\.\d+)?)?(?:_[a-zA-Z0-9_]+)?", name, re.I)
            return int(match.group(1)) if match else None

        available = [(resolution(name), name) for name in streams if resolution(name) is not None]
        for name in preferences:
            if name in ("best", "worst") and available:
                height = (max if name == "best" else min)(value for value, _ in available)
                return next(stream for value, stream in available if value == height)
            if name in streams:
                if name in ("best", "worst"):
                    concrete = next((key for key, stream in streams.items()
                                     if key not in ("best", "worst") and stream is streams[name]), None)
                    if concrete:
                        return concrete
                return name
            target = resolution(name)
            if target is not None and available:
                lower = [item for item in available if item[0] <= target]
                height = max(item[0] for item in lower) if lower else min(item[0] for item in available)
                return next(stream for value, stream in available if value == height)
        if not preferences and len(streams) == 1:
            return next(iter(streams))
        if not preferences:
            raise EngineError("No quality preference configured; run probe and configure an offered stream name")
        raise EngineError("None of the configured quality preferences are currently offered by Streamlink")

    def record_to_file(
        self,
        url: str,
        preferences: tuple[str, ...] | list[str],
        output_path: Path,
        stop_event: threading.Event,
        *,
        on_reader_open: Callable[[object], None] | None = None,
        on_recording: Callable[[], None] | None = None,
        on_reader_closed: Callable[[], None] | None = None,
        close_reader: Callable[[object], None] | None = None,
        on_disk_warning: Callable[[int], None] | None = None,
        sync_on_close: bool = False,
        on_first_packet: Callable[[], None] | None = None,
        on_stream_selected: Callable[[str], None] | None = None,
    ) -> RecordingResult:
        reader = None
        stage = "resolve"
        try:
            session = self._session_factory()
            stage = "streams"
            streams = session.streams(url)
            if not streams:
                raise StreamUnavailableError("Streamlink found no available streams")
            stage = "select"
            selected = self.choose_stream(streams, preferences)
            if on_stream_selected:
                on_stream_selected(selected)
            stage = "open"
            reader = TransportReader(streams[selected].open(), self._ffmpeg_path)
            if on_reader_open:
                on_reader_open(reader)
            if stop_event.is_set():
                return RecordingResult(output_path, 0, 0)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            self._check_disk_space(output_path, on_disk_warning)
            stage = "file_open"
            with output_path.open("xb") as output:
                packet_writer = TsPacketWriter(output)
                if on_recording:
                    on_recording()
                while not stop_event.is_set():
                    self._check_disk_space(output_path, on_disk_warning)
                    stage = "first_packet" if not packet_writer.bytes_written else "read"
                    try:
                        data = reader.read(64 * 1024)
                    except (OSError, ValueError) as exc:
                        if stop_event.is_set():
                            break
                        raise StreamReadError(f"Streamlink reader failed ({type(exc).__name__})") from None
                    except Exception as exc:
                        raise StreamReadError(f"Streamlink reader failed ({type(exc).__name__})") from exc
                    if not data:
                        break
                    self._check_disk_space(output_path, on_disk_warning)
                    try:
                        before = packet_writer.bytes_written
                        stage = "packet_write"
                        packet_writer.write(data)
                        if before == 0 and packet_writer.bytes_written and on_first_packet:
                            on_first_packet()
                    except OSError as exc:
                        if exc.errno == errno.ENOSPC:
                            raise InsufficientDiskSpaceError("Recording file write failed: disk is full") from exc
                        raise RecordingWriteError(f"Recording file write failed ({type(exc).__name__})") from exc
                output.flush()
                if sync_on_close:
                    os.fsync(output.fileno())
                return RecordingResult(output_path, packet_writer.bytes_written, packet_writer.trailing_bytes)
        except EngineError as exc:
            exc.stage = stage
            raise
        except Exception as exc:
            if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                raise InsufficientDiskSpaceError("Recording file write failed: disk is full") from exc
            if stop_event.is_set():
                raise EngineError("Streamlink stream was closed during stop") from exc
            error = EngineError(f"Streamlink recording failed ({type(exc).__name__})")
            error.stage = stage
            raise error from exc
        finally:
            if reader is not None:
                try:
                    (close_reader or (lambda item: item.close()))(reader)
                except Exception as exc:
                    if sys.exc_info()[0] is None:
                        raise EngineError(f"Streamlink reader close failed ({type(exc).__name__})") from exc
                finally:
                    if on_reader_closed:
                        on_reader_closed()
