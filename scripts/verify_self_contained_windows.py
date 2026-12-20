"""Exercise frozen workers with bundled media and a PATH stripped of developer tools.

The test runner and synthetic HLS generator remain development tools. Worker
processes receive only Windows System32 on PATH and no Python environment.
"""
import os
import sys
from pathlib import Path

import pytest

root = Path(__file__).resolve().parents[1]
delivery = Path(sys.argv[1]).resolve()
cli = delivery / "CastRecCLI.exe"
media = delivery / "_internal" / "media"
assert cli.is_file() and all((media / (name + ".exe")).is_file() for name in ("ffmpeg", "ffprobe"))
sys.path.insert(0, str(root / "src"))
os.environ.pop("TCR_TEST_USE_OPENH264", None)
os.environ["TCR_TEST_DELIVERY_CLI"] = str(cli)


class IsolatedWorkers:
    @pytest.fixture(autouse=True)
    def setup_workers(self, monkeypatch):
        import importlib
        from twitcasting_recorder import worker_process
        for module in ("application", "media", "remux", "transport_reader", "worker_process"):
            target = importlib.import_module("twitcasting_recorder." + module)
            monkeypatch.setattr(target, "media_executable", lambda n: str(media / (n + ".exe")))
        monkeypatch.setattr(worker_process, "worker_command", lambda: [str(cli), "--recording-worker"])
        original = worker_process.worker_environment

        def environment():
            env = original()
            for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
                env.pop(key, None)
            env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
            return env
        monkeypatch.setattr(worker_process, "worker_environment", environment)


if __name__ == "__main__":
    tests = root / "tests"
    cases = ["test_single_real_worker_stop", "test_two_real_workers_stop_independently",
             "test_service_worker_failure_isolated_and_global_stop",
             "test_real_worker_sqlite_finalization_failure", "test_real_worker_stdin_eof_preserves_part",
             "test_real_worker_stop_with_stalled_hls_reader"]
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider",
        *(str(tests / "test_m5_c3_worker.py") + "::" + c for c in cases),
        str(tests / "test_m5_h2_transport.py") + "::test_fragmented_hls_worker_stops_with_valid_ts",
        str(tests / "test_m5_d_recording.py") + "::test_real_hls_http_disconnect_then_reconnect",
        str(tests / "test_m5_h3_recordings.py") + "::test_manual_same_broadcast_new_quality_and_next_broadcast",
    ], plugins=[IsolatedWorkers()]))
