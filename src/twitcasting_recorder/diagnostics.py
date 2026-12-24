"""Bounded, privacy-first diagnostic summaries for user review."""
import json
import platform
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from twitcasting_recorder.runtime import media_executable
from twitcasting_recorder.errors import Category

STARTED = datetime.now(timezone.utc)
MAX_EXPORT_BYTES = 64 * 1024


def log_summaries(log_dir: Path, limit=150):
    """Export only recognized metadata. Free-form log messages may contain names or URLs."""
    rows = []
    for name in ("recorder.log.5", "recorder.log.4", "recorder.log.3",
                 "recorder.log.2", "recorder.log.1", "recorder.log"):
        path = log_dir / name
        try:
            with path.open("rb") as handle:
                handle.seek(max(0, path.stat().st_size - 64 * 1024))
                lines = handle.read(64 * 1024).decode("utf-8", "replace").splitlines()
        except FileNotFoundError:
            continue
        except OSError:
            rows.append({"severity": "WARNING", "code": "TCR_FILESYSTEM"})
            continue
        for line in lines:
            match = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d) (INFO|WARNING|ERROR|CRITICAL|DEBUG|info|warning|error|critical|debug)\b", line)
            if not match:
                continue
            code = re.search(r"\bTCR_[A-Z_]+\b", line)
            rows.append({"time": match[1], "severity": match[2].upper(),
                         "code": code[0] if code and code[0] in
                         {"TCR_" + c.value for c in Category} else "TCR_EVENT"})
    return rows[-limit:]


def make_report(config, snapshot, auth_mode, version, build="source"):
    import shutil
    if config is None:
        return {"format": 1, "version": version, "build": build, "initialized": False,
                "logs": [{"severity": "ERROR", "code": "TCR_CONFIG"}]}
    root = config.recording_root
    try:
        parent = root
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        free = shutil.disk_usage(parent).free
        accessible = root.is_dir() if root.exists() else parent.is_dir()
    except OSError:
        free, accessible = None, False
    sessions = snapshot.get("active_sessions", [])
    report = {
        "format": 1, "version": version, "build": build, "os": platform.platform(),
        "python": platform.python_version() if not getattr(sys, "frozen", False) else "bundled",
        "uptime_seconds": int((datetime.now(timezone.utc) - STARTED).total_seconds()),
        "auth_mode": auth_mode, "monitoring": bool(snapshot.get("monitoring")),
        "last_api_success": snapshot.get("last_api_success"),
        "api_rate_remaining": snapshot.get("api_rate_remaining"),
        "api_rate_reset": snapshot.get("api_rate_reset"),
        "streamer_count": len(config.streamers), "active_session_count": len(sessions),
        "session_states": [s.get("status") if s.get("status") in
                           ("STARTING", "RECORDING", "RECONNECTING", "STOPPING", "FINALIZING")
                           else "UNKNOWN" for s in sessions[:100]],
        "tools": {name: bool(media_executable(name)) for name in ("ffmpeg", "ffprobe")},
        "recording_directory_accessible": accessible, "free_bytes": free,
        "settings": {"container": config.target_container, "poll_seconds": config.poll_interval_seconds,
                     "retries": config.max_reconnect_attempts, "theme": config.theme,
                     "language": config.language},
        "logs": log_summaries(config.data_dir / "logs"),
    }
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    while len(encoded.encode("utf-8")) > MAX_EXPORT_BYTES and report["logs"]:
        report["logs"] = report["logs"][len(report["logs"]) // 2 + 1:]
        encoded = json.dumps(report, ensure_ascii=False, indent=2)
    return report
