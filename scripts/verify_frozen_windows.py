"""Run local synthetic HLS tests using the delivered worker executable.

The service and test fixtures run from source; recording workers are the actual
frozen CLI executable. No TwitCasting API is contacted.
"""
import os
import sys
from pathlib import Path

import pytest

root = Path(__file__).resolve().parents[1]
delivery = Path(os.environ.get("TCR_TEST_DELIVERY_DIR", root / "dist" / "TwitCastingRecorder")).resolve()
cli = delivery / "CastRecCLI.exe"
if os.name != "nt" or not cli.is_file():
    raise SystemExit("Build the Windows delivery directory first.")


class FrozenWorkers:
    @pytest.fixture(autouse=True)
    def use_frozen_worker(self, monkeypatch):
        import twitcasting_recorder.worker_process as worker
        original_environment = worker.worker_environment
        def environment():
            result = original_environment()
            result.pop("PYTHONPATH", None)
            result["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
            return result
        monkeypatch.setattr(worker, "worker_command", lambda: [str(cli), "--recording-worker"])
        monkeypatch.setattr(worker, "worker_environment", environment)


if __name__ == "__main__":
    sys.path.insert(0, str(root / "src"))
    os.environ["TCR_TEST_DELIVERY_CLI"] = str(cli)
    os.environ["TCR_TEST_DELIVERY_DIR"] = str(delivery)
    raise SystemExit(pytest.main([
        "-q", "-s", "-p", "no:cacheprovider",
        str(root / "tests/test_m5_c3_worker.py") + "::test_single_real_worker_stop",
        str(root / "tests/test_m5_c3_worker.py") + "::test_two_real_workers_stop_independently",
        str(root / "tests/test_m5_c3_worker.py") + "::test_service_worker_failure_isolated_and_global_stop",
        str(root / "tests/test_m5_c3_worker.py") + "::test_real_worker_sqlite_finalization_failure",
        str(root / "tests/test_m5_c3_worker.py") + "::test_real_worker_stdin_eof_preserves_part",
        str(root / "tests/test_m5_c3_worker.py") + "::test_real_worker_stop_with_stalled_hls_reader",
        str(root / "tests/test_m5_c3_worker.py") + "::test_parent_crash_cleans_owned_windows_job",
        str(root / "tests/test_m5_d_recording.py") + "::test_real_hls_http_disconnect_then_reconnect",
        str(root / "scripts/frozen_checks/test_control.py"),
        str(root / "scripts/frozen_checks/test_frozen_application.py"),
        str(root / "scripts/frozen_checks/test_frozen_desktop_startup.py"),
        str(root / "scripts/frozen_checks/test_frozen_gui_recording.py"),
    ], plugins=[FrozenWorkers()]))
