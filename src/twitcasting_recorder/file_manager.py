"""Safe output path creation for one broadcast recording."""

from __future__ import annotations

import re
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_SAFE_ID = re.compile(r"[^A-Za-z0-9_-]+")


class FileManagerError(ValueError):
    pass


def safe_component(value: str) -> str:
    cleaned = _SAFE_ID.sub("_", value).strip("._-")[:80]
    if not cleaned:
        raise FileManagerError("Identifier cannot be represented safely as a path component")
    return cleaned


def streamer_directory(data_dir: Path, screen_id: str, recordings_dir: Path | None = None) -> Path:
    return (recordings_dir or data_dir / "recordings") / safe_component(screen_id)


def prepare_local_path(path: str | Path, *, create_directory: bool = False) -> Path:
    """Prepare only explicitly requested directories; never create a history file."""
    target = Path(path).expanduser().resolve()
    if create_directory:
        target.mkdir(parents=True, exist_ok=True)
    if not target.exists() or (create_directory and not target.is_dir()):
        raise FileManagerError(f"Path does not exist or is invalid: {target}")
    return target


def create_broadcast_path(data_dir: Path, screen_id: str, broadcast_id: str, timezone_name: str,
                          *, recordings_dir: Path | None = None,
                          reserved_directories: set[str] | None = None) -> Path:
    try:
        timezone = ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise FileManagerError(f"Unknown configured timezone: {timezone_name}") from exc
    date_part = datetime.now(timezone).strftime("%Y%m%d")
    # Recheck at use time: removable drives and junction targets can change
    # after settings were saved.
    from twitcasting_recorder.path_policy import validate_paths
    data_dir, recordings_dir = validate_paths(data_dir, recordings_dir)
    root = (recordings_dir or data_dir / "recordings").resolve()
    directory = streamer_directory(data_dir, screen_id, recordings_dir) / f"{date_part}_{safe_component(broadcast_id)}"
    resolved_directory = directory.resolve()
    if not resolved_directory.is_relative_to(root):
        raise FileManagerError("Recording folder points outside the selected location")
    default_root = (data_dir / "recordings").resolve()
    if ((resolved_directory.is_relative_to(data_dir) and not resolved_directory.is_relative_to(default_root))
            or data_dir.is_relative_to(resolved_directory)):
        raise FileManagerError("Recording session overlaps application data")
    suffix = 1
    candidate = directory
    reserved = reserved_directories or set()
    while True:
        if os.path.normcase(os.path.abspath(candidate)) not in reserved:
            try:
                candidate.mkdir(parents=True, exist_ok=False)
                return candidate / "recording.ts"
            except FileExistsError:
                pass
        candidate = directory.with_name(f"{directory.name}_{suffix:02d}")
        suffix += 1
