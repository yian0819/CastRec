"""Explicit loopback-only integration runner; never used by normal GUI/CLI runs."""
from pathlib import Path

from twitcasting_recorder.api_client import LiveResult, LiveStatus, StreamerProfile
from twitcasting_recorder.application import RecorderService
from twitcasting_recorder.config import AppConfig, StreamerConfig


class LocalStatus:
    def inspect(self, screen_id):
        return LiveResult(LiveStatus.LIVE, screen_id, "local-" + screen_id, "Local diagnostic")

    def profile(self, screen_id):
        return StreamerProfile("local-" + screen_id, screen_id, "Demo " + screen_id, is_live=True)


def run_local(port: int, directory: Path, count: int) -> int:
    if not 1 <= port <= 65535 or count not in (1, 2):
        raise ValueError("Invalid local diagnostic parameters")
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    streamers = tuple(StreamerConfig(f"local_{i}", True, ("live",)) for i in range(count))
    config = AppConfig(directory, "Asia/Kuala_Lumpur", 5, streamers,
                       minimum_free_space_bytes=0, reconnect_delay_seconds=1, max_reconnect_attempts=1)
    service = RecorderService(config, None, api_client=LocalStatus())
    service._stream_url = lambda _: f"hls://http://127.0.0.1:{port}/index.m3u8"
    try:
        print("Local diagnostic running; use stop with the isolated data directory.", flush=True)
        service.run_forever()
    finally:
        if not service.close():
            return 1
    return 0
