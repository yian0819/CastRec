"""Local-only frozen acceptance runner, imported exclusively by launcher_test."""
import json
import time
from pathlib import Path


def main(argv):
    if len(argv) != 3 or argv[0] != "--allow-local-test":
        return 2
    port = int(argv[1])
    if not 1 <= port <= 65535:
        return 2
    root = Path(argv[2]).resolve()
    root.mkdir(parents=True, exist_ok=False)
    from twitcasting_recorder.api_client import LiveResult, LiveStatus
    from twitcasting_recorder.application import RecorderService
    from twitcasting_recorder.config import AppConfig, StreamerConfig
    from twitcasting_recorder.remux import probe_media
    from twitcasting_recorder.session import SessionStatus

    config = AppConfig(root / "data", "UTC", 5, (StreamerConfig("alpha", True, ("best",)),),
                       minimum_free_space_bytes=0)
    service = None
    completed = []
    broadcast = ["same"]

    def wait(predicate):
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.1)
        raise TimeoutError("local recording did not reach expected state")

    def open_service():
        instance = RecorderService(config, None, api_client=object(), segmented=True)
        instance._stream_url = lambda _: f"hls://http://127.0.0.1:{port}/index.m3u8"
        instance._inspect = lambda sid: LiveResult(LiveStatus.LIVE, sid, broadcast[0], "local")
        instance.start_monitoring()
        return instance

    def recording():
        session = service._sessions.get("alpha")
        return session and session.status == SessionStatus.RECORDING and any(
            path.stat().st_size > 18800 for path in session.output_path.parent.glob("*.ts.part"))

    error = None
    try:
        service = open_service()
        for index in range(20):
            if index and index % 5 == 0:
                service.close()
                service = open_service()
                wait(lambda: service._observations.get("alpha", 0) > 0)
                assert "alpha" not in service._sessions
            if index:
                service.update_streamers((StreamerConfig("alpha", True, ("worst",) if index % 2 else ("best",)),))
                service.start_recording("alpha")
            wait(recording)
            session = service._sessions["alpha"]
            assert service.stop_recording("alpha", 30)
            assert session.status == SessionStatus.COMPLETED, session.error
            assert probe_media(session.output_path)["duration"] > 0
            completed.append((session.session_id, str(session.output_path)))
            before = service._observations.get("alpha", 0)
            service.request_inspection("alpha")
            wait(lambda: service._observations.get("alpha", 0) > before)
            assert service._sessions["alpha"] is session
        assert len(set(completed)) == 20
        assert len(service._store.list_history()) == 20
    except Exception as exc:
        error = type(exc).__name__ + ": " + str(exc)
    finally:
        if service:
            service.close()
    (root / "result.json").write_text(json.dumps({"completed": len(completed), "error": error}), encoding="utf-8")
    return int(error is not None)
