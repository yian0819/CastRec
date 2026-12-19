"""Capture the actual product GUI using an isolated, synthetic configuration."""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtWidgets import QApplication


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    delivery, output = map(Path, sys.argv[1:])
    if os.name != "nt" or output.exists():
        raise SystemExit("Windows and a new screenshot path are required")
    from twitcasting_recorder.api_client import StreamerProfile
    from twitcasting_recorder.config import StreamerConfig
    from twitcasting_recorder.persistence import SQLiteStore, DataDirectoryLock, InstanceAlreadyRunningError
    app = QApplication([])
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback, wintypes.LPARAM]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    with tempfile.TemporaryDirectory(prefix="tcr-product-") as temp:
        root = Path(temp) / "中文 space"
        root.mkdir()
        data = root / "data"
        store = SQLiteStore(data)
        store.load_or_seed_streamers((StreamerConfig("sora_demo", True, ("best",)),
                                      StreamerConfig("mori_demo", False, ("best",))))
        store.save_profile(StreamerProfile("demo-1", "sora_demo", "空そら"))
        store.save_profile(StreamerProfile("demo-2", "mori_demo", "森の音"))
        config = root / "config.json"
        config.write_text(json.dumps({"paths": {"data_dir": str(data), "recordings_dir": str(root / "recordings")},
            "monitor": {"poll_interval_seconds": 30}, "streamers": [], "ui": {"language": "zh-CN"}}),
            encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
        env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        process = subprocess.Popen([str(delivery.resolve() / "CastRec.exe"), "--config", str(config)],
                                   cwd=root, env=env)
        handle = None
        try:
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline and process.poll() is None:
                found = []
                @callback
                def visit(hwnd, _):
                    pid = wintypes.DWORD()
                    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    title = ctypes.create_unicode_buffer(256)
                    user.GetWindowTextW(hwnd, title, len(title))
                    if pid.value == process.pid and title.value == "CastRec":
                        found.append(hwnd)
                    return True
                user.EnumWindows(visit, 0)
                if found:
                    handle = found[0]
                    break
                app.processEvents()
                time.sleep(.2)
            if not handle:
                raise RuntimeError("Product GUI did not appear")
            time.sleep(3)
            try:
                lock = DataDirectoryLock(data).acquire()
            except InstanceAlreadyRunningError:
                pass
            else:
                lock.release()
                raise RuntimeError("GUI did not retain its data lock")
            image = app.primaryScreen().grabWindow(int(handle))
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if image.isNull() or not image.save(buffer, "PNG"):
                raise RuntimeError("Capture failed")
            with output.open("xb") as f:
                f.write(bytes(buffer.data()))
        finally:
            if handle:
                user.PostMessageW(handle, 0x0010, 0, 0)
            try:
                process.wait(timeout=45)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if process.returncode != 0:
            raise RuntimeError(f"GUI exit {process.returncode}")


if __name__ == "__main__":
    main()
