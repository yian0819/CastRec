"""Verify a separately frozen local-only GUI closes during two recordings."""
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
from test_m5_c3_worker import local_hls


def test_frozen_close_with_active_workers(local_hls, tmp_path):
    exe = Path(os.environ["TCR_M5I_TEST_EXE"]).resolve()
    port = urlsplit(local_hls.removeprefix("hls://")).port
    output = tmp_path / "isolated 中文 data"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    process = subprocess.Popen([str(exe), "--local-m5i-ui", "--allow-local-test", "--close-recording",
                                str(port), str(output)], cwd=tmp_path, env=env)
    try:
        assert process.wait(timeout=90) == 0
        result = json.loads((output / "result.json").read_text(encoding="utf-8"))
        assert result["closed_while_recording"] and result["statuses"] == ["COMPLETED", "COMPLETED"]
    finally:
        if process.poll() is None:
            process.kill()  # This is only the isolated test process.
            process.wait(timeout=10)


if __name__ == "__main__":
    raise SystemExit(pytest.main(["-q", "-s", "-p", "no:cacheprovider", __file__]))
