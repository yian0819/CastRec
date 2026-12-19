import json
import os
import subprocess
from pathlib import Path

from test_m5_c3_worker import local_hls
from urllib.parse import urlsplit


def test_frozen_desktop_continuous_polling(local_hls, tmp_path):
    bundle = Path(os.environ["TCR_F2_DIAGNOSTIC_BUNDLE"])
    port = urlsplit(local_hls.removeprefix("hls://")).port
    env = {k: v for k, v in os.environ.items() if k not in
           ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "QT_QPA_PLATFORM")}
    output = tmp_path / "中文 space"
    process = subprocess.Popen([str(bundle / "TwitCastingRecorder.exe"), "--local-gui-diagnostic",
                                "--polling-scenario", "--allow-local-test", "--hls-port", str(port),
                                "--data-dir", str(output)], cwd=tmp_path, env=env)
    try:
        assert process.wait(timeout=150) == 0
        result = json.loads((output / "result.json").read_text(encoding="utf-8"))
        print("Frozen GUI polling:", json.dumps(result, ensure_ascii=True))
        assert result["error"] is None, result
        assert result["checks"] == ["offline", "recording", "new_streamer_and_growing_hls",
                                     "offline_and_finalized", "timeout", "rate_limit",
                                     "auth_failure", "auth_recovered_without_restart"]
        assert result["output_bytes"] > 188 * 100
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
