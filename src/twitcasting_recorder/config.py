"""Configuration loading and validation, independent of the UI and CLI."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


SCREEN_ID_PATTERN = re.compile(r"(?:c:)?[A-Za-z0-9_]{1,100}\Z", re.ASCII)


class ConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class StreamerConfig:
    screen_id: str
    enabled: bool
    quality_preference: tuple[str, ...]


@dataclass(frozen=True)
class AppConfig:
    data_dir: Path
    timezone: str
    poll_interval_seconds: int
    streamers: tuple[StreamerConfig, ...]
    minimum_free_space_bytes: int = 10 * 1024**3
    low_disk_action: str = "STOP_SAFELY"
    reconnect_delay_seconds: int = 15
    max_reconnect_attempts: int = 0
    target_container: str = "mp4"
    duration_tolerance_seconds: float = 2.0
    media_tools_dir: str | None = None
    language: str = "zh-CN"
    default_quality: tuple[str, ...] = ("best",)
    recordings_dir: Path | None = None
    keep_original_segments: bool = False
    theme: str = "system"

    @property
    def recording_root(self) -> Path:
        return self.recordings_dir or self.data_dir / "recordings"

    @property
    def enabled_streamers(self) -> tuple[StreamerConfig, ...]:
        return tuple(streamer for streamer in self.streamers if streamer.enabled)


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path)
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigurationError(f"Cannot read configuration file: {config_path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigurationError(f"Configuration is not valid JSON: {exc.msg}") from exc

    if not isinstance(payload, dict):
        raise ConfigurationError("Configuration root must be a JSON object")
    paths = payload.get("paths")
    monitor = payload.get("monitor")
    raw_streamers = payload.get("streamers")
    if not isinstance(paths, dict) or not isinstance(paths.get("data_dir"), str) or not paths["data_dir"].strip():
        raise ConfigurationError("paths.data_dir must be a non-empty path")
    if not isinstance(monitor, dict):
        raise ConfigurationError("monitor must be an object")
    media = payload.get("media", {})
    recorder = payload.get("recorder", {})
    if not isinstance(recorder, dict):
        raise ConfigurationError("recorder must be an object")
    max_reconnect_attempts = recorder.get("max_reconnect_attempts", 0)
    if (isinstance(max_reconnect_attempts, bool)
            or not isinstance(max_reconnect_attempts, int)
            or max_reconnect_attempts < 0):
        raise ConfigurationError("recorder.max_reconnect_attempts must be a non-negative integer")
    reconnect_delay_seconds = recorder.get("reconnect_delay_seconds", 15)
    if (isinstance(reconnect_delay_seconds, bool)
            or not isinstance(reconnect_delay_seconds, int)
            or not 1 <= reconnect_delay_seconds <= 3600):
        raise ConfigurationError("recorder.reconnect_delay_seconds must be an integer from 1 to 3600")
    if not isinstance(media, dict):
        raise ConfigurationError("media must be an object")
    keep_original_segments = media.get("keep_original_segments", False)
    if not isinstance(keep_original_segments, bool):
        raise ConfigurationError("media.keep_original_segments must be a boolean")
    target_container = media.get("target_container", "mp4")
    tools_dir = media.get("tools_dir")
    if tools_dir is not None and (not isinstance(tools_dir, str) or not tools_dir.strip()):
        raise ConfigurationError("media.tools_dir must be a non-empty directory path or null")
    if target_container not in ("mp4", "mkv"):
        raise ConfigurationError("media.target_container must be mp4 or mkv")
    tolerance = media.get("duration_tolerance_seconds", 2)
    if (isinstance(tolerance, bool) or not isinstance(tolerance, (int, float))
            or not math.isfinite(tolerance) or tolerance < 0):
        raise ConfigurationError("media.duration_tolerance_seconds must be a finite non-negative number")
    minimum_gb = media.get("minimum_free_space_gb", 10)
    if (isinstance(minimum_gb, bool) or not isinstance(minimum_gb, (int, float))
            or not math.isfinite(minimum_gb) or minimum_gb <= 0):
        raise ConfigurationError("media.minimum_free_space_gb must be a positive number")
    low_disk_action = media.get("low_disk_action", "STOP_SAFELY")
    if low_disk_action not in ("STOP_SAFELY", "WARN_ONLY"):
        raise ConfigurationError("media.low_disk_action must be STOP_SAFELY or WARN_ONLY")
    interval = monitor.get("poll_interval_seconds")
    if isinstance(interval, bool) or not isinstance(interval, int) or not 5 <= interval <= 3600:
        raise ConfigurationError("monitor.poll_interval_seconds must be an integer from 5 to 3600")
    timezone = payload.get("timezone", "Asia/Kuala_Lumpur")
    if not isinstance(timezone, str) or not timezone.strip():
        raise ConfigurationError("timezone must be a non-empty IANA timezone name")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConfigurationError(f"timezone is not available: {timezone}") from exc
    if not isinstance(raw_streamers, list):
        raise ConfigurationError("streamers must be a list")
    ui = payload.get("ui", {})
    if not isinstance(ui, dict) or ui.get("language", "zh-CN") not in ("zh-CN", "ja-JP", "en-US"):
        raise ConfigurationError("ui.language must be zh-CN, ja-JP or en-US")
    if ui.get("theme", "system") not in ("system", "light", "dark"):
        raise ConfigurationError("ui.theme must be system, light or dark")
    default_quality = recorder.get("default_quality_preference", ["best"])
    if (not isinstance(default_quality, list) or
            any(not isinstance(v, str) or not v for v in default_quality) or
            len(set(default_quality)) != len(default_quality)):
        raise ConfigurationError("recorder.default_quality_preference must contain unique stream names")

    streamers: list[StreamerConfig] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_streamers):
        prefix = f"streamers[{index}]"
        if not isinstance(item, dict):
            raise ConfigurationError(f"{prefix} must be an object")
        screen_id = item.get("screen_id")
        if not isinstance(screen_id, str) or SCREEN_ID_PATTERN.fullmatch(screen_id) is None:
            raise ConfigurationError(f"{prefix}.screen_id must contain 1-100 ASCII letters, digits, or underscores")
        normalized = screen_id.casefold()
        if normalized in seen:
            raise ConfigurationError(f"Duplicate streamer screen_id: {screen_id}")
        seen.add(normalized)
        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ConfigurationError(f"{prefix}.enabled must be a boolean")
        preference = item.get("quality_preference", [])
        if not isinstance(preference, list) or any(not isinstance(value, str) or not value for value in preference):
            raise ConfigurationError(f"{prefix}.quality_preference must be a list of non-empty stream names")
        if len(set(preference)) != len(preference):
            raise ConfigurationError(f"{prefix}.quality_preference must not contain duplicates")
        streamers.append(StreamerConfig(screen_id, enabled, tuple(preference)))

    data_dir = Path(paths["data_dir"]).expanduser()
    project_dir = Path(__file__).resolve().parents[2]
    try:
        resolved_data_dir = data_dir.resolve()
        if resolved_data_dir.is_relative_to(project_dir.resolve()):
            raise ConfigurationError("paths.data_dir must be outside the project directory")
        if any(part.casefold().startswith("onedrive") for part in resolved_data_dir.parts):
            raise ConfigurationError("paths.data_dir must not be inside a OneDrive folder")
    except OSError as exc:
        raise ConfigurationError("paths.data_dir cannot be resolved") from exc

    recordings_dir = paths.get("recordings_dir")
    if recordings_dir is not None:
        if not isinstance(recordings_dir, str) or not recordings_dir.strip():
            raise ConfigurationError("paths.recordings_dir must be a non-empty path or null")
        recordings_dir = Path(recordings_dir).expanduser().resolve()
        if (recordings_dir.is_relative_to(project_dir.resolve()) or
                any(p.casefold().startswith("onedrive") for p in recordings_dir.parts)):
            raise ConfigurationError("paths.recordings_dir must be outside the project and OneDrive")
    return AppConfig(
        data_dir=resolved_data_dir,
        timezone=timezone,
        poll_interval_seconds=interval,
        streamers=tuple(streamers),
        minimum_free_space_bytes=int(minimum_gb * 1024**3),
        low_disk_action=low_disk_action,
        reconnect_delay_seconds=reconnect_delay_seconds,
        max_reconnect_attempts=max_reconnect_attempts,
        target_container=target_container,
        duration_tolerance_seconds=tolerance,
        media_tools_dir=tools_dir,
        language=ui.get("language", "zh-CN"),
        default_quality=tuple(default_quality),
        recordings_dir=recordings_dir,
        keep_original_segments=keep_original_segments,
        theme=ui.get("theme", "system"),
    )
