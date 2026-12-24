"""Conservative, cancellable stream-copy remux. Source files are never modified."""

from __future__ import annotations

import json
import hashlib
import math
import os
import shutil
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

from twitcasting_recorder.worker_job import WorkerJob
from twitcasting_recorder.runtime import media_executable, no_window_flags
from twitcasting_recorder.worker_process import verify_packet_alignment


from twitcasting_recorder.errors import Category


class RemuxError(RuntimeError):
    def __init__(self, message, category=Category.MEDIA):
        super().__init__(message)
        self.category = category


def _codec_hash(stream: dict):
    dump = stream.get("extradata")
    if stream.get("codec_name") in ("h264", "hevc") and dump:
        chunks = re.findall(r"^\s*[0-9a-fA-F]{8}: ([0-9a-fA-F ]+?)  ", dump, re.MULTILINE)
        try:
            data = bytes.fromhex(" ".join(chunks))
            if data.startswith(b"\x00\x00\x01") or data.startswith(b"\x00\x00\x00\x01"):
                # Annex B permits different start-code lengths and trailing zero bytes.
                units = [unit.rstrip(b"\x00") for unit in re.split(b"\x00\x00\x01", data) if unit.strip(b"\x00")]
                return hashlib.sha256(b"\x00".join(units)).hexdigest()
        except ValueError:
            pass
    return stream.get("extradata_hash")


def probe_media(path: Path) -> dict:
    executable = media_executable("ffprobe")
    if not executable:
        raise RemuxError("FFprobe unavailable")
    try:
        if not path.is_file() or path.stat().st_size == 0:
            raise RemuxError("Media file missing or empty")
        result = subprocess.run(
            [executable, "-v", "error", "-show_format", "-show_streams", "-show_data", "-show_data_hash",
             "sha256", "-of", "json", str(path)], capture_output=True, timeout=30, check=False,
            creationflags=no_window_flags())
        if result.returncode:
            raise RemuxError("FFprobe rejected media")
        data = json.loads(result.stdout)
        duration = float(data["format"]["duration"])
        streams = data["streams"]
        if not math.isfinite(duration) or duration <= 0 or not any(s.get("codec_type") == "video" for s in streams):
            raise RemuxError("Invalid media duration or missing video")
        fields = ("codec_type", "codec_name", "profile", "level", "width", "height", "pix_fmt",
                  "field_order", "sample_aspect_ratio", "avg_frame_rate", "r_frame_rate", "color_range", "color_space",
                  "sample_rate", "channels", "channel_layout", "extradata_hash")
        signature = [{**{k: s.get(k) for k in fields}, "extradata_hash": _codec_hash(s)}
                     for s in streams if s.get("codec_type") in ("video", "audio")]
        return {"duration": duration, "format": data["format"]["format_name"],
                "bit_rate": data["format"].get("bit_rate"), "streams": signature, "size": path.stat().st_size}
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as exc:
        raise RemuxError(f"Media probe failed ({type(exc).__name__})") from None


def probe_segment(path: Path) -> dict:
    try:
        verify_packet_alignment(path, path.stat().st_size)
    except (OSError, RuntimeError):
        raise RemuxError("Segment has invalid TS packets") from None
    info = probe_media(path)
    if "mpegts" not in info["format"].split(","):
        raise RemuxError("Segment is not MPEG-TS")
    return info


def validate_output(path: Path, sources: list[dict], container: str, tolerance: float) -> dict:
    info = probe_media(path)
    formats = info["format"].split(",")
    if not (("mp4" in formats and container == "mp4") or ("matroska" in formats and container == "mkv")):
        raise RemuxError("Output container does not match target")
    # Container conversion changes codec extradata representation (e.g. Annex B
    # to avcC, or AAC AudioSpecificConfig). Compare decoded stream parameters here.
    def parameters(streams):
        # r_frame_rate is a demuxer estimate and can change at concat boundaries.
        return [{k: v for k, v in s.items() if k not in ("extradata_hash", "r_frame_rate", "avg_frame_rate")} for s in streams]
    if not sources or any(parameters(info["streams"]) != parameters(s["streams"]) for s in sources):
        raise RemuxError("Output streams do not match source streams")
    if abs(info["duration"] - sum(s["duration"] for s in sources)) > tolerance * len(sources):
        raise RemuxError("Remux duration exceeds configured tolerance")
    return info


def publish_new(source: Path, destination: Path) -> None:
    # Windows rename refuses existing targets. POSIX rename would overwrite.
    if os.name == "nt":
        os.rename(source, destination)
    else:
        os.link(source, destination)
        source.unlink()


def remux_segments(paths: list[Path], output: Path, temporary: Path, container: str,
                   tolerance: float, stop: object, on_validated=None, *, timeout_seconds=21600) -> dict:
    try:
        sources = [probe_segment(path) for path in paths]
    except RemuxError as exc:
        raise RemuxError(str(exc), Category.INPUT) from exc
    def source_parameters(source):
        return [{k: v for k, v in s.items() if k not in ("r_frame_rate", "avg_frame_rate")} for s in source["streams"]]
    if not sources or any(source_parameters(s) != source_parameters(sources[0]) for s in sources[1:]):
        raise RemuxError("Segment codecs or stream parameters are incompatible", Category.INPUT)
    executable = media_executable("ffmpeg")
    if not executable:
        raise RemuxError("FFmpeg unavailable")
    if output.exists() or temporary.exists():
        raise RemuxError("Remux target already exists")
    manifest = output.parent / f".concat_{uuid.uuid4().hex}.txt"
    job = WorkerJob()
    process = None
    manifest_created = False
    timestamp_error = threading.Event()
    stderr_reader = None
    try:
        with manifest.open("x", encoding="utf-8", newline="\n") as handle:
            manifest_created = True
            for path in paths:
                # concat demuxer quoting, including apostrophes in Windows paths.
                escaped = path.resolve().as_posix().replace("'", "'\\''")
                handle.write(f"file '{escaped}'\n")
        if stop.is_set():
            raise RemuxError("Media processing cancelled", Category.CANCELLED)
        process = subprocess.Popen(
            [executable, "-nostdin", "-hide_banner", "-loglevel", "warning", "-xerror", "-n", "-f", "concat",
             "-safe", "0", "-i", str(manifest), "-map", "0:v:0", "-map", "0:a?",
             "-c", "copy", "-f", "mp4" if container == "mp4" else "matroska", str(temporary)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, shell=False,
            creationflags=no_window_flags())
        job.assign(process)
        def inspect_warnings():
            try:
                while line := process.stderr.readline(4096):
                    text = line.lower()
                    if (b"non-monoton" in text or b"non monoton" in text
                            or b"timestamp discontinuity" in text or b"dts out of order" in text):
                        timestamp_error.set()
            except (OSError, ValueError):
                timestamp_error.set()
        stderr_reader = threading.Thread(target=inspect_warnings, daemon=True, name="ffmpeg-diagnostics")
        stderr_reader.start()
        deadline = time.monotonic() + timeout_seconds
        while process.poll() is None:
            if stop.wait(0.1):
                raise RemuxError("Media processing cancelled", Category.CANCELLED)
            if time.monotonic() > deadline:
                raise RemuxError("Media processing timed out", Category.TIMEOUT)
        if process.returncode != 0:
            raise RemuxError(f"FFmpeg failed (exit={process.returncode})")
        stderr_reader.join(5)
        if stderr_reader.is_alive() or timestamp_error.is_set():
            raise RemuxError("FFmpeg reported unsafe timestamps or diagnostics did not close")
        try:
            info = validate_output(temporary, sources, container, tolerance)
        except RemuxError as exc:
            raise RemuxError(str(exc), Category.VALIDATION) from exc
        info["ffmpeg_exit_code"] = process.returncode
        if stop.is_set():
            raise RemuxError("Media processing cancelled", Category.CANCELLED)
        if on_validated:
            on_validated(info)
        publish_new(temporary, output)
        return {**info, "ffmpeg_exit_code": process.returncode}
    except OSError as exc:
        raise RemuxError(f"Media processing failed ({type(exc).__name__})") from None
    finally:
        if process is not None:
            if process.poll() is None:
                process.kill()
                process.wait()
            if stderr_reader:
                stderr_reader.join(5)
            if process.stderr:
                process.stderr.close()
            if os.name == "nt":
                process._handle.Close()
        job.close()
        # Only the manifest created by this invocation is removed.
        if manifest_created:
            manifest.unlink(missing_ok=True)
