"""Runtime paths shared by the portable GUI, CLI and media tools."""
import os
import shutil
import sys
from pathlib import Path

_tools_directory = None


def default_config_path() -> Path:
    if getattr(sys, "frozen", False):
        from twitcasting_recorder.product import user_paths
        return user_paths()[0] / "config.json"
    return Path("config.json")


def configure_tools(directory: str | None):
    global _tools_directory
    _tools_directory = directory or None


def media_executable(name: str) -> str | None:
    if getattr(sys, "frozen", False):
        bundled = Path(sys._MEIPASS) / "media" / (name + ".exe")
        if bundled.is_file() and not _tools_directory:
            return str(bundled)
    return shutil.which(name, path=_tools_directory) if _tools_directory else shutil.which(name)


def no_window_flags() -> int:
    import subprocess
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
