"""Capture only the test-owned frozen GUI window with synthetic profile data."""
import ctypes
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
    if os.name != "nt" or len(sys.argv) != 3:
        raise SystemExit("Usage: capture_frozen_m5f.py DELIVERY_DIRECTORY NEW_PNG")
    delivery, output = map(Path, sys.argv[1:])
    if output.exists():
        raise SystemExit("Output already exists")
    app = QApplication([])
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    with tempfile.TemporaryDirectory(prefix="tcr-ui-capture-") as temp:
        process = subprocess.Popen([
            str(delivery.resolve() / "CastRec.exe"), "--local-gui-diagnostic",
            "--allow-local-test", "--desktop", "--hls-port", "1", "--data-dir", str(Path(temp) / "test")
        ], cwd=temp)
        handle = None
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and process.poll() is None:
                found = []
                @callback_type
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
                raise RuntimeError("Test GUI window did not appear")
            time.sleep(3)
            image = app.primaryScreen().grabWindow(int(handle))
            if image.isNull():
                raise RuntimeError("Window capture unavailable")
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if not image.save(buffer, "PNG"):
                raise RuntimeError("PNG encoding failed")
            with output.open("xb") as f:
                f.write(bytes(buffer.data()))
        finally:
            if handle:
                user.PostMessageW(handle, 0x0010, 0, 0)
            try:
                process.wait(timeout=45)
            except subprocess.TimeoutExpired:
                process.kill()  # Only the test-owned process.
                process.wait()


if __name__ == "__main__":
    main()
