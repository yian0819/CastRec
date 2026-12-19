"""Windows per-user product settings and public OAuth application configuration."""
import ctypes
import json
import os
import sys
import uuid
from pathlib import Path

PUBLIC_APP = Path(__file__).with_name("public_app.json")
PUBLIC_CALLBACK = "http://127.0.0.1:8765/callback"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "TwitCastingRecorder"
_app_mutex = None


def mark_running():
    """Allow the installer to detect the app without terminating its processes."""
    global _app_mutex
    if os.name != "nt" or _app_mutex:
        return
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    _app_mutex = kernel.CreateMutexW(None, False, r"Local\TwitCastingRecorder.Application")
    if not _app_mutex:
        raise OSError("Cannot create application marker")


def known_folder(identifier):
    if os.name != "nt":
        raise OSError("Windows Known Folders unavailable")
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("data", ctypes.c_ubyte * 16)]

    guid = GUID((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(identifier).bytes_le))
    result = ctypes.c_void_p()
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    ole = ctypes.WinDLL("ole32")
    shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD,
                                           wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    shell.SHGetKnownFolderPath.restype = ctypes.c_long
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    if shell.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(result)) != 0:
        raise OSError("Cannot locate Windows user folder")
    try:
        return Path(ctypes.wstring_at(result))
    finally:
        ole.CoTaskMemFree(result)


def user_paths():
    if os.name == "nt":
        local = known_folder("f1b32785-6fba-4fcf-9d55-7b8e7f157091")
        videos = known_folder("18989b1d-99b5-455b-841c-ab7c74e4ddfc")
    else:
        local = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
        videos = Path.home() / "Videos"
    return local / "TwitCastingRecorder", videos / "TwitCastingRecorder"


def public_app_id():
    try:
        data = json.loads(PUBLIC_APP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    value = data.get("client_id", "")
    return value if isinstance(value, str) and 1 <= len(value) <= 256 and not any(
        c.isspace() or ord(c) < 32 for c in value) else ""


def startup_command(*, hidden=False, monitor=False):
    import subprocess
    if not getattr(sys, "frozen", False):
        raise ValueError("Startup registration is available in the installed application only")
    args = [sys.executable, "--background"]
    if hidden:
        args.append("--hidden")
    if monitor:
        args.append("--auto-monitor")
    return subprocess.list2cmdline(args)


def set_startup(enabled, *, hidden=False, monitor=False):
    if os.name != "nt":
        raise OSError("Windows startup is unavailable")
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, startup_command(hidden=hidden, monitor=monitor))
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass
