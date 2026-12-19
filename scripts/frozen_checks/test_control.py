"""Exercise the delivered CLI against a source service with an offline API stub."""
import os
import subprocess
from pathlib import Path

from twitcasting_recorder.api_client import ApiCredentials, LiveResult, LiveStatus
from twitcasting_recorder.application import RecorderService
from twitcasting_recorder.config import AppConfig, StreamerConfig
from twitcasting_recorder.persistence import DataDirectoryLock


def test_delivered_cli_stops_service(tmp_path):
    cli = Path(os.environ["TCR_TEST_DELIVERY_CLI"])
    class OfflineApi:
        def inspect(self, screen_id):
            return LiveResult(LiveStatus.OFFLINE, screen_id, message="local stub")
    config = AppConfig(tmp_path / "中文 space", "Asia/Kuala_Lumpur", 5,
                       (StreamerConfig("alpha", True, ()),))
    service = RecorderService(config, ApiCredentials("test", "test"), api_client=OfflineApi())
    service.start_monitoring()
    try:
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
        env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        result = subprocess.run([str(cli), "stop", "--data-dir", str(config.data_dir), "--timeout", "20"],
                                cwd=tmp_path, env=env, capture_output=True, text=True, timeout=35)
        assert result.returncode == 0, (result.stdout, result.stderr)
        assert "STOPPED" in result.stdout
        lock = DataDirectoryLock(config.data_dir).acquire()
        lock.release()
        assert not service.snapshot()["monitoring"]
        print("Frozen CLI stop:", result.stdout.strip())
    finally:
        service.close()
