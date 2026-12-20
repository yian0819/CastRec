"""Read-only validation of finalized MPEG-TS recordings with FFprobe."""

from __future__ import annotations

import json
import shutil
import sys
import subprocess
from dataclasses import dataclass
from pathlib import Path
from twitcasting_recorder.runtime import bundled_media_error, media_executable, no_window_flags


@dataclass(frozen=True)
class MediaValidation:
    valid: bool
    reason: str
    format_name: str | None = None
    duration_seconds: float | None = None


def validate_transport_stream(path: Path, *, ffprobe: str | None = None,
                              runner=subprocess.run, timeout: int = 20) -> MediaValidation:
    executable = ffprobe or media_executable("ffprobe")
    if not executable:
        return MediaValidation(False, bundled_media_error("ffprobe") if getattr(sys, "frozen", False) else "FFprobe was not found on PATH")
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return MediaValidation(False, "Recording file is missing or empty")
        result = runner(
            [executable, "-v", "error", "-show_entries",
             "format=format_name,duration:stream=codec_type,codec_name", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            creationflags=no_window_flags(),
        )
    except subprocess.TimeoutExpired:
        return MediaValidation(False, "FFprobe timed out")
    except OSError:
        return MediaValidation(False, "FFprobe could not be started")
    if result.returncode != 0:
        return MediaValidation(False, "FFprobe rejected the recording")
    try:
        payload = json.loads(result.stdout)
        media_format = payload["format"]["format_name"]
        duration = float(payload["format"]["duration"])
        streams = payload["streams"]
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return MediaValidation(False, "FFprobe returned incomplete media metadata")
    if not isinstance(media_format, str):
        return MediaValidation(False, "FFprobe returned an invalid container name")
    if "mpegts" not in media_format.split(","):
        return MediaValidation(False, "Output is not MPEG-TS")
    if not isinstance(streams, list) or not any(
        isinstance(stream, dict) and stream.get("codec_type") == "video" for stream in streams
    ):
        return MediaValidation(False, "FFprobe did not find a video stream")
    if duration <= 0:
        return MediaValidation(False, "FFprobe reported a non-positive duration")
    return MediaValidation(True, "FFprobe validated MPEG-TS video", media_format, duration)
