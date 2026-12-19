"""Capture the actual product window using isolated, credential-free configs."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtGui import QImage


def main():
    exe, output = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    if os.name != "nt" or not exe.is_file():
        raise SystemExit("Windows product EXE required")
    output.mkdir(parents=True, exist_ok=False)
    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    user.GetDC.restype = wintypes.HDC
    gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi.CreateCompatibleDC.restype = wintypes.HDC
    gdi.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi.SelectObject.restype = wintypes.HGDIOBJ
    user.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi.DeleteDC.argtypes = [wintypes.HDC]
    gdi.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                              ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    class Header(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
                    ("planes", wintypes.WORD), ("bits", wintypes.WORD), ("compression", wintypes.DWORD),
                    ("image_size", wintypes.DWORD), ("x", wintypes.LONG), ("y", wintypes.LONG),
                    ("used", wintypes.DWORD), ("important", wintypes.DWORD)]
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    def find(pid):
        found = []
        @callback_type
        def visit(hwnd, _):
            owner = wintypes.DWORD()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid and user.IsWindowVisible(hwnd):
                found.append(hwnd)
            return True
        user.EnumWindows(visit, 0)
        return found[0] if found else None
    def capture(hwnd, name):
        rect = wintypes.RECT()
        if not user.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise OSError("GetWindowRect failed")
        w, h = rect.right - rect.left, rect.bottom - rect.top
        dc = user.GetDC(hwnd)
        memory = gdi.CreateCompatibleDC(dc)
        bitmap = gdi.CreateCompatibleBitmap(dc, w, h)
        old = gdi.SelectObject(memory, bitmap)
        try:
            if not user.PrintWindow(hwnd, memory, 2):
                raise OSError("PrintWindow failed")
            gdi.SelectObject(memory, old)
            header = Header(ctypes.sizeof(Header), w, -h, 1, 32, 0, w*h*4, 0, 0, 0, 0)
            pixels = ctypes.create_string_buffer(w*h*4)
            if not gdi.GetDIBits(memory, bitmap, 0, h, pixels, ctypes.byref(header), 0):
                raise OSError("GetDIBits failed")
            image = QImage(pixels.raw, w, h, w*4, QImage.Format.Format_RGB32).copy()
            if not image.save(str(output / (name + ".png"))):
                raise OSError("Screenshot save failed")
        finally:
            gdi.SelectObject(memory, old)
            gdi.DeleteObject(bitmap)
            gdi.DeleteDC(memory)
            user.ReleaseDC(hwnd, dc)
    from twitcasting_recorder.api_client import StreamerProfile
    from twitcasting_recorder.persistence import SQLiteStore
    from twitcasting_recorder.config import StreamerConfig

    root = Path(tempfile.mkdtemp(prefix="tcr-m5i-window-"))

    def click(hwnd, x, y):
        user.PostMessageW(hwnd, 0x0201, 1, (y << 16) | x)
        user.PostMessageW(hwnd, 0x0202, 0, (y << 16) | x)
        time.sleep(1.2)

    for language, theme in (("zh-CN", "light"), ("ja-JP", "dark"), ("en-US", "light")):
        directory = root / language
        directory.mkdir()
        data = directory / "data"
        streamers = (StreamerConfig("demo_sora", True, ()), StreamerConfig("demo_mori", False, ()))
        store = SQLiteStore(data)
        store.load_or_seed_streamers(streamers)
        store.save_profile(StreamerProfile("10001", "demo_sora", "Sora / 空"))
        store.save_profile(StreamerProfile("10002", "demo_mori", "Mori / 森"))
        config = {"paths": {"data_dir": str(data), "recordings_dir": str(directory / "recordings")},
                  "monitor": {"poll_interval_seconds": 30}, "ui": {"language": language, "theme": theme},
                  "streamers": [{"screen_id": s.screen_id, "enabled": s.enabled} for s in streamers]}
        path = directory / "config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        process = subprocess.Popen([str(exe), "--config", str(path)], cwd=directory)
        hwnd = None
        try:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline and process.poll() is None:
                hwnd = find(process.pid)
                if hwnd:
                    break
                time.sleep(.2)
            if not hwnd:
                raise RuntimeError("Product window did not appear")
            time.sleep(2)
            capture(hwnd, language + "-" + theme + "-overview")
            click(hwnd, 100, 140)
            capture(hwnd, language + "-" + theme + "-detail")
            if language == "en-US":
                click(hwnd, 90, 590)
                capture(hwnd, language + "-history")
                click(hwnd, 90, 628)
                capture(hwnd, language + "-diagnostics")
                click(hwnd, 90, 665)
                modal = find(process.pid)
                if modal and modal != hwnd:
                    capture(modal, language + "-settings")
                    user.PostMessageW(modal, 0x0010, 0, 0)
                    time.sleep(1)
                click(hwnd, 1100, 100)
                modal = find(process.pid)
                if modal and modal != hwnd:
                    capture(modal, language + "-authentication")
                    user.PostMessageW(modal, 0x0010, 0, 0)
                    time.sleep(1)
        finally:
            if hwnd and process.poll() is None:
                user.PostMessageW(hwnd, 0x0010, 0, 0)
                process.wait(timeout=20)
    print("Isolated product screenshots:", output)


if __name__ == "__main__":
    main()
