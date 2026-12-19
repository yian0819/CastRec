"""Exercise release workers using a local API stub and the bundled media tools."""
import os
import sys
from pathlib import Path

import pytest

root = Path(__file__).resolve().parents[1]
delivery = Path(sys.argv[1]).resolve()
cli = delivery / "CastRecCLI.exe"
media = None
import shutil
if os.name != "nt" or not cli.is_file() or not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
    raise SystemExit("A built Windows product directory is required.")

os.environ.pop("TCR_TEST_USE_OPENH264", None)
os.environ["TCR_TEST_DELIVERY_CLI"] = str(cli)
sys.path.insert(0, str(root / "src"))


class FrozenWorkers:
    @pytest.fixture(autouse=True)
    def use_product_workers(self, monkeypatch):
        import twitcasting_recorder.worker_process as worker
        monkeypatch.setattr(worker, "worker_command", lambda: [str(cli), "--recording-worker"])
        original = worker.worker_environment
        def environment():
            env = original()
            for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
                env.pop(key, None)
            return env
        monkeypatch.setattr(worker, "worker_environment", environment)


if __name__ == "__main__":
    tests = root / "tests"
    cases = ["test_single_real_worker_stop", "test_two_real_workers_stop_independently",
             "test_service_worker_failure_isolated_and_global_stop",
             "test_real_worker_sqlite_finalization_failure", "test_real_worker_stdin_eof_preserves_part",
             "test_real_worker_stop_with_stalled_hls_reader", "test_parent_crash_cleans_owned_windows_job"]
    raise SystemExit(pytest.main(["-q", "-s", "-p", "no:cacheprovider",
        *(str(tests / "test_m5_c3_worker.py") + "::" + c for c in cases),
        str(tests / "test_m5_h2_transport.py") + "::test_fragmented_hls_worker_stops_with_valid_ts",
        str(tests / "test_m5_h3_recordings.py") + "::test_manual_same_broadcast_new_quality_and_next_broadcast",
        str(tests / "test_m5_h4_repeat.py") + "::test_twenty_manual_recordings_across_restarts",
        str(tests / "test_m5_d_recording.py") + "::test_real_hls_http_disconnect_then_reconnect",
        str(root / "scripts/frozen_checks/test_control.py")], plugins=[FrozenWorkers()]))
