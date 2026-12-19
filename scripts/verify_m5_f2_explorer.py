"""Open a new isolated streamer directory in Windows Explorer and inspect Shell windows."""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from PySide6.QtWidgets import QApplication, QPushButton
from twitcasting_recorder.desktop import DesktopWindow
from twitcasting_recorder.gui_controller import GuiConfigStore, GuiController
from twitcasting_recorder.file_manager import streamer_directory


def main():
    if os.name != "nt":
        raise SystemExit("Windows required")
    root = Path(tempfile.mkdtemp(prefix="TCR Explorer 録画 中文 "))
    store = GuiConfigStore(root / "config.json")
    store.save({"paths": {"data_dir": str(root / "data"), "recordings_dir": str(root / "recordings")},
                "monitor": {"poll_interval_seconds": 30}, "ui": {"language": "en-US"},
                "streamers": [{"screen_id": "alpha", "enabled": True}]})
    app = QApplication([])
    controller = GuiController(store.path)
    window = DesktopWindow(controller)
    errors = []
    window.warn = lambda key: errors.append(key)
    window.show()
    target = streamer_directory(root / "data", "alpha", root / "recordings").resolve()

    def wait(predicate, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return True
            time.sleep(.1)
        return False

    try:
        if not wait(lambda: window.config is not None, 15):
            raise RuntimeError("GUI configuration did not load")
        window.show_detail("alpha")
        buttons = [b for b in window.findChildren(QPushButton) if b.text() == "Open recording folder"]
        if len(buttons) != 1 or target.exists():
            raise RuntimeError("Unexpected test setup")
        buttons[0].click()
        def explorer_visible():
            command = "(New-Object -ComObject Shell.Application).Windows() | ForEach-Object { $_.LocationURL }"
            result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                    capture_output=True, text=True, timeout=8, creationflags=0x08000000)
            if result.returncode:
                raise RuntimeError("Windows Shell inspection failed")
            for line in result.stdout.splitlines():
                parsed = urlsplit(line.strip())
                if parsed.scheme == "file":
                    location = Path(url2pathname(unquote(parsed.path))).resolve()
                    if os.path.normcase(str(location)) == os.path.normcase(str(target)):
                        return True
            return False
        if not wait(target.is_dir, 15) or not wait(explorer_visible, 25):
            raise RuntimeError(f"Explorer window not observed; errors={errors}; target={target}")
        print(json.dumps({"explorer_opened": True, "target": str(target), "errors": errors}, ensure_ascii=True))
    finally:
        window.close()
        wait(lambda: not window.isVisible(), 40)


if __name__ == "__main__":
    main()
