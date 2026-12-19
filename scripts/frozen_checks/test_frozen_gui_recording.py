"""Close the delivered GUI while two local synthetic recordings are active."""
import os
import json
import shutil
import sqlite3
import subprocess
import time
import pytest
from pathlib import Path

from test_m5_c3_worker import local_hls
from urllib.parse import urlsplit


@pytest.mark.parametrize("controls", [False, True], ids=["close", "desktop-controls"])
def test_frozen_gui_close_during_recording(local_hls, tmp_path, controls):
    root = Path(__file__).resolve().parents[2]
    portable = tmp_path / "portable 中文 space"
    delivery = Path(os.environ.get("TCR_TEST_DELIVERY_DIR", root / "dist" / "TwitCastingRecorder"))
    shutil.copytree(delivery, portable)
    gui = portable / "CastRec.exe"
    test_root = tmp_path / "gui 中文 space"
    marker = tmp_path / "close.marker"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg
    env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32") + os.pathsep + str(Path(ffmpeg).parent)
    port = urlsplit(local_hls.removeprefix("hls://")).port
    arguments = [str(gui), "--local-gui-diagnostic", "--allow-local-test", "--desktop",
                 "--hls-port", str(port), "--data-dir", str(test_root)]
    if controls:
        arguments.append("--exercise-desktop")
    process = subprocess.Popen(arguments, cwd=tmp_path, env=env)
    driver = None if controls else subprocess.Popen([
        "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
        str(root / "scripts" / "drive_frozen_monitor.ps1"), "-ProcessId", str(process.pid),
        "-CloseMarker", str(marker)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    database = test_root / "data" / "database" / "recorder.sqlite3"
    def sessions():
        if not database.exists():
            return []
        try:
            with sqlite3.connect(database, timeout=1) as db:
                db.row_factory = sqlite3.Row
                return [dict(row) for row in db.execute("SELECT status,output_path,error FROM sessions")]
        except sqlite3.Error:
            return []
    try:
        deadline = time.monotonic() + int(os.environ.get("TCR_TEST_GUI_TIMEOUT", "90"))
        while time.monotonic() < deadline:
            active = sessions() if database.exists() else []
            if controls and any(row["status"] in ("ERROR", "NEEDS_REVIEW") for row in active):
                raise AssertionError(f"Recording failed during GUI exercise: {active}")
            if len(active) == (3 if controls else 2) and all(
                row["status"] == "RECORDING"
                and (part := Path(row["output_path"]).parent / "segment_001.ts.part").exists()
                and part.stat().st_size > 18800 for row in active
            ):
                break
            assert process.poll() is None, "GUI exited before recording"
            if driver and driver.poll() is not None:
                raise AssertionError(driver.communicate())
            if controls and (test_root / "ui-exercise.json").exists():
                check = json.loads((test_root / "ui-exercise.json").read_text(encoding="utf-8"))
                assert check["checks"] == ["profile_add", "japanese_persisted", "english_persisted",
                                            "settings_saved"], check
            time.sleep(.2)
        else:
            exercise = test_root / "ui-exercise.json"
            detail = exercise.read_text(encoding="utf-8") if controls and exercise.exists() else "no exercise result"
            raise AssertionError(f"GUI recording timed out; {detail}; sessions={sessions()}")
        (test_root / "close.marker" if controls else marker).write_text("close", encoding="ascii")
        if driver:
            stdout, stderr = driver.communicate(timeout=15)
            assert driver.returncode == 0, (stdout, stderr)
        assert process.wait(timeout=75) == 0
        finished = sessions()
        assert len(finished) == (3 if controls else 2) and all(row["status"] == "COMPLETED" for row in finished), finished
        assert all(Path(row["output_path"]).is_file() for row in finished)
        print(f"Frozen GUI closed safely with {len(finished)} completed recordings.")
    finally:
        if driver and driver.poll() is None:
            driver.kill()
            driver.wait()
        if process.poll() is None:
            process.kill()  # Only the test-owned GUI; its Job Objects own its workers.
            process.wait(timeout=10)
