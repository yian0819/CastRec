"""Bounded local-only frozen worker endurance check. Run explicitly."""
import json
import os
from pathlib import Path
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from test_m5_c3_worker import local_hls, make_session, wait_for  # noqa: E402,F401
from scripts.measure_m5_i_resources import sample  # noqa: E402
from twitcasting_recorder.session import SessionStatus  # noqa: E402
from twitcasting_recorder.media import validate_transport_stream  # noqa: E402


def test_frozen_local_endurance(local_hls, tmp_path, monkeypatch):
    cli = Path(os.environ["TCR_TEST_DELIVERY_CLI"]).resolve()
    assert cli.is_file()
    import twitcasting_recorder.worker_process as workers
    monkeypatch.setattr(workers, "worker_command", lambda: [str(cli), "--recording-worker"])
    original_environment = workers.worker_environment
    def clean_environment():
        env = original_environment()
        for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"):
            env.pop(key, None)
        return env
    monkeypatch.setattr(workers, "worker_environment", clean_environment)
    session = make_session(tmp_path / "endurance.ts", local_hls, "endurance")
    session.start()
    samples = []
    try:
        wait_for(lambda: session.status == SessionStatus.RECORDING)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            time.sleep(min(5, max(0, deadline - time.monotonic())))
            assert session.status == SessionStatus.RECORDING
            samples.append({"bytes": session.temporary_path.stat().st_size,
                            "processes": sample(os.getpid())})
        assert samples[-1]["bytes"] > samples[0]["bytes"] > 0
        assert session.stop(20)
        assert session.status == SessionStatus.COMPLETED, session.error
        assert validate_transport_stream(session.output_path).valid
        print("ENDURANCE " + json.dumps({"seconds": 45, "samples": samples,
              "final_bytes": session.output_path.stat().st_size}))
    finally:
        session.stop(20)
