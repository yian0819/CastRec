"""Runtime paths shared by the portable GUI, CLI and media tools."""
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

_tools_directory = None
_verified = {}


def default_config_path() -> Path:
    if getattr(sys, "frozen", False):
        from twitcasting_recorder.product import user_paths
        return user_paths()[0] / "config.json"
    return Path("config.json")


def configure_tools(directory: str | None):
    global _tools_directory
    _tools_directory = directory or None


def bundled_media_error(name: str) -> str | None:
    if name not in ("ffmpeg", "ffprobe"):
        return "Unknown media tool"
    root = Path(sys._MEIPASS) / "media"
    executable = root / (name + ".exe")
    try:
        manifest = json.loads((root / "sha256.json").read_text(encoding="utf-8"))
        expected = manifest[name]
        stat = executable.stat()
        key = (str(executable), stat.st_size, stat.st_mtime_ns, expected)
        if key not in _verified:
            with executable.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != expected:
                return f"Bundled {name} is damaged; reinstall or extract the complete CastRec folder"
            _verified[key] = True
    except (OSError, ValueError, KeyError, TypeError):
        return f"Bundled {name} is missing or invalid; reinstall or extract the complete CastRec folder"
    return None


def media_executable(name: str) -> str | None:
    if name not in ("ffmpeg", "ffprobe"):
        return None
    if getattr(sys, "frozen", False):
        if bundled_media_error(name):
            return None
        return str(Path(sys._MEIPASS) / "media" / (name + ".exe"))
    return shutil.which(name, path=_tools_directory) if _tools_directory else shutil.which(name)


def no_window_flags() -> int:
    import subprocess
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
