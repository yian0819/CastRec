"""Production filesystem policy for user data and recording destinations."""

from __future__ import annotations

import os
import shutil
import sys
import uuid
from pathlib import Path


class PathPolicyError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        super().__init__(code + (": " + detail if detail else ""))


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def _resolved(path: Path) -> Path:
    try:
        expanded = path.expanduser()
        if not expanded.is_absolute():
            raise PathPolicyError("path_invalid")
        return expanded.resolve()
    except PathPolicyError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise PathPolicyError("path_invalid") from exc


def _runtime_paths() -> tuple[Path, ...]:
    if getattr(sys, "frozen", False):
        # The executable directory can itself be a user's Downloads or a drive
        # root. Reserve that directory itself, and the internal resource tree.
        return (_resolved(Path(sys.executable).parent),
                _resolved(Path(sys._MEIPASS)))
    return (_resolved(Path(__file__).parent),)


def _system_paths() -> tuple[Path, ...]:
    if os.name != "nt":
        return ()
    paths = [os.environ.get(key) for key in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    root = os.environ.get("SystemDrive", "C:") + "\\"
    paths += [str(Path(root) / name) for name in ("System Volume Information", "$Recycle.Bin", "Boot")]
    return tuple(_resolved(Path(p)) for p in paths if p)


def cloud_sync_path(path: str | Path) -> bool:
    """A warning heuristic only. Never use a folder name to deny access."""
    if not str(path).strip():
        return False
    try:
        resolved = Path(path).expanduser().absolute()
        roots = [os.environ.get(k) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial", "Dropbox")]
        if any(_inside(resolved, _resolved(Path(root))) for root in roots if root):
            return True
        names = ("onedrive", "dropbox", "google drive", "icloud drive")
        return any(part.casefold() in names or any(part.casefold().startswith(n + " - ") for n in names)
                   for part in resolved.parts)
    except PathPolicyError:
        return False


def validate_paths(data_dir: Path, recordings_dir: Path | None) -> tuple[Path, Path | None]:
    """Resolve destinations without touching the filesystem or requiring a mounted drive."""
    data = _resolved(data_dir)
    recordings = _resolved(recordings_dir) if recordings_dir is not None else None
    runtime = _runtime_paths()
    system = _system_paths()
    for dest in (data, recordings or data / "recordings"):
        # The first frozen entry is the executable directory, which may be a
        # shared folder. Only that exact directory is reserved.
        if getattr(sys, "frozen", False):
            if dest == runtime[0] or _inside(dest, runtime[1]):
                raise PathPolicyError("path_runtime")
        elif _inside(dest, runtime[0]):
            raise PathPolicyError("path_runtime")
        if any(_inside(dest, protected) for protected in system):
            raise PathPolicyError("path_system")
    target = recordings or data / "recordings"
    if getattr(sys, "frozen", False):
        from twitcasting_recorder.runtime import default_config_path
        config_dir = _resolved(default_config_path().parent)
        if _inside(target, config_dir) and target != data / "recordings":
            raise PathPolicyError("path_overlap")
    if _inside(target, data) and target != data / "recordings":
        raise PathPolicyError("path_overlap")
    # A user folder or drive root may contain the data directory. Actual
    # session paths are checked for overlap before creating any files.
    return data, recordings


def _existing_directory(path: Path) -> Path:
    current = path
    while True:
        try:
            if not current.is_dir():
                # stat distinguishes inaccessible paths from missing ones.
                current.stat()
                raise PathPolicyError("path_invalid")
            return current
        except FileNotFoundError:
            if current.parent == current:
                raise PathPolicyError("path_unavailable") from None
            current = current.parent
        except OSError as exc:
            code = "path_unavailable" if getattr(exc, "winerror", None) in (3, 21, 53, 55, 67, 1167) else "path_access"
            raise PathPolicyError(code) from exc


def _probe_writable(directory: Path) -> None:
    # tempfile's Windows retry loop can mistake an ACL denial for a name
    # collision. Use a single exclusive create and delete-on-close on Windows.
    probe = directory / (".castrec-write-check-" + uuid.uuid4().hex)
    temporary = getattr(os, "O_TEMPORARY", 0)
    fd = os.open(probe, os.O_CREAT | os.O_EXCL | os.O_RDWR | temporary, 0o600)
    try:
        os.close(fd)
    finally:
        if not temporary:
            probe.unlink(missing_ok=True)


def check_destinations(data: Path, recordings: Path, minimum_bytes: int, disk_action: str) -> None:
    """Probe only on explicit settings save, never during configuration loading."""
    for path in (data, recordings):
        existing = _existing_directory(path)
        try:
            _probe_writable(existing)
        except OSError as exc:
            code = "path_unavailable" if getattr(exc, "winerror", None) in (3, 21, 53, 55, 67, 1167) else "path_access"
            raise PathPolicyError(code) from exc
    try:
        free = shutil.disk_usage(_existing_directory(recordings)).free
    except OSError as exc:
        raise PathPolicyError("path_unavailable") from exc
    if free < minimum_bytes and disk_action == "STOP_SAFELY":
        raise PathPolicyError("path_space")
