"""Convert fragmented MP4 input to TS without re-encoding, inside the worker."""
from __future__ import annotations

import subprocess
import threading

from twitcasting_recorder.runtime import media_executable, no_window_flags


class TransportReader:
    def __init__(self, source, ffmpeg=None):
        self.source = source
        self.ffmpeg = ffmpeg
        self.process = None
        self.feeder = None
        self.closing = threading.Event()
        self.read_lock = threading.Lock()
        self.start_lock = threading.Lock()
        self.started = False
        self.feed_error = None
        self.pending = bytearray()

    def _write_all(self, data):
        remaining = memoryview(data)
        while remaining:
            count = self.process.stdin.write(remaining)
            if not count:
                raise OSError("Converter input pipe closed")
            remaining = remaining[count:]

    def _feed(self, first):
        try:
            self._write_all(first)
            while not self.closing.is_set():
                chunk = self.source.read(65536)
                if not chunk:
                    break
                self._write_all(chunk)
        except Exception as exc:
            if not self.closing.is_set():
                self.feed_error = exc
        finally:
            try:
                self.process.stdin.close()
            except OSError:
                pass

    def read(self, size):
        if not self.started:
            first = self.source.read(65536)
            if not first:
                return b""
            while len(first) < 8:
                more = self.source.read(8 - len(first))
                if not more:
                    break
                first += more
            self.started = True
            if first[0] == 0x47:
                self.passthrough = True
                return first
            self.passthrough = False
            if len(first) < 8 or first[4:8] not in (b"ftyp", b"styp", b"moof", b"moov", b"free", b"sidx"):
                from twitcasting_recorder.engine import UnsupportedMediaFormatError
                raise UnsupportedMediaFormatError("Unrecognized stream container")
            executable = self.ffmpeg or media_executable("ffmpeg")
            if not executable:
                from twitcasting_recorder.engine import EngineError
                raise EngineError("FFmpeg is required for fragmented MP4 input")
            with self.start_lock:
                if self.closing.is_set():
                    return b""
                self.process = subprocess.Popen(
                    [executable, "-hide_banner", "-loglevel", "error", "-nostdin",
                     "-probesize", "1000000", "-analyzeduration", "1000000",
                     "-i", "pipe:0", "-map", "0:v?", "-map", "0:a?", "-c", "copy",
                     "-muxdelay", "0", "-muxpreload", "0", "-flush_packets", "1",
                     "-f", "mpegts", "pipe:1"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    shell=False, bufsize=0, creationflags=no_window_flags(),
                )
                self.feeder = threading.Thread(target=self._feed, args=(first,), daemon=True,
                                               name="transport-input")
                self.feeder.start()
        if self.passthrough:
            return self.source.read(size)
        with self.read_lock:
            while len(self.pending) < 188:
                data = self.process.stdout.read(size)
                if not data:
                    if self.feed_error:
                        raise OSError("Stream input failed") from self.feed_error
                    code = self.process.wait(timeout=5)
                    if code or self.pending:
                        raise OSError(f"FFmpeg transport conversion incomplete (exit={code})")
                    return b""
                self.pending.extend(data)
            count = len(self.pending) // 188 * 188
            data = bytes(self.pending[:count])
            del self.pending[:count]
            return data

    def close(self):
        with self.start_lock:
            if self.closing.is_set():
                return
            self.closing.set()
        try:
            self.source.close()
        finally:
            if self.process:
                def drain():
                    try:
                        with self.read_lock:
                            while self.process.stdout.read(65536):
                                pass
                    except (OSError, ValueError):
                        pass
                drainer = threading.Thread(target=drain, daemon=True, name="transport-drain")
                drainer.start()
                try:
                    code = self.process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.process.kill()  # Owned converter only; never a successful stop.
                    self.process.wait(timeout=5)
                    raise OSError("FFmpeg transport shutdown timed out") from None
                finally:
                    if self.feeder:
                        self.feeder.join(2)
                    drainer.join(2)
                    self.process.stdout.close()
                if code or (self.feeder and self.feeder.is_alive()) or drainer.is_alive():
                    raise OSError(f"FFmpeg transport shutdown failed (exit={code})")
