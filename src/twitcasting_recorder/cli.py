"""Secondary CLI front end; application operations live in RecorderService."""

import argparse
import getpass
import shutil
import struct
import sys
import warnings
from collections.abc import Callable, Sequence
from pathlib import Path

from twitcasting_recorder.api_client import ApiCredentials, LiveStatus
from twitcasting_recorder.application import ApplicationError, RecorderService, validate_configuration
from twitcasting_recorder.persistence import InstanceAlreadyRunningError, PersistenceError
from twitcasting_recorder.config import ConfigurationError
from twitcasting_recorder.runtime import default_config_path, media_executable, configure_tools, bundled_media_error
from twitcasting_recorder.local_control import request_stop


def check_env(
    *,
    output: Callable[[str], object] | None = None,
    executable_lookup: Callable[[str], str | None] | None = None,
    python_version: tuple[int, int, int] | None = None,
    pointer_bits: int | None = None,
) -> int:
    """Report whether this environment meets the M0 Python/media-tool baseline."""
    write = output or print
    find_executable = executable_lookup or media_executable
    version = python_version or sys.version_info[:3]
    bits = pointer_bits or struct.calcsize("P") * 8

    print_status = True
    write("Checking CastRec environment...")
    write("")

    python_ok = version[:2] == (3, 12) and bits == 64
    python_label = f"Python {version[0]}.{version[1]}.{version[2]} ({bits}-bit)"
    write(f"[{'OK' if python_ok else 'UNSUPPORTED'}] {python_label}; requires Python 3.12, 64-bit")
    print_status = print_status and python_ok

    for name, executable in (("FFmpeg", "ffmpeg"), ("FFprobe", "ffprobe")):
        path = find_executable(executable)
        if path:
            write(f"[OK] {name}: {path}")
        else:
            detail = bundled_media_error(executable) if getattr(sys, "frozen", False) else None
            write(f"[MISSING] {name}" + (f": {detail}" if detail else ""))
            print_status = False

    write("")
    if not print_status:
        write("Environment check failed. Install or select the required tools, then try again.")
        return 1

    write("Environment check passed.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="twitcasting-recorder",
        description="CastRec diagnostic and automation CLI.",
    )
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("check-env", help="Check Python, FFmpeg, and FFprobe availability")
    commands.add_parser("runtime-check", help="Check bundled runtime resources without network access")
    check_config = commands.add_parser("check-config", help="Validate local configuration")
    probe = commands.add_parser("probe", help="Check API state and probe offered Streamlink qualities")
    run = commands.add_parser("run", help="Monitor enabled streamers and record each confirmed LIVE")
    stop = commands.add_parser("stop", help="Request a safe stop of a running instance")
    stop.add_argument("--data-dir", type=Path, help="Data directory of the running instance")
    stop.add_argument("--timeout", type=int, default=30, choices=range(1, 301))
    stop.add_argument("--config", type=Path, default=default_config_path())
    if not getattr(sys, "frozen", False):
        diagnostic = commands.add_parser("diagnose-local", help=argparse.SUPPRESS)
        diagnostic.add_argument("--allow-local-test", action="store_true", required=True)
        diagnostic.add_argument("--hls-port", type=int, required=True)
        diagnostic.add_argument("--data-dir", type=Path, required=True)
        diagnostic.add_argument("--streamers", type=int, choices=(1, 2), default=1)
    probe.add_argument("--screen-id", help="Probe one configured streamer (default: all enabled)")
    for command in (check_config, probe, run):
        command.add_argument("--config", type=Path, default=default_config_path(),
                             help="Configuration file path")
    return parser


def _prompt_credentials() -> ApiCredentials:
    try:
        client_id = input("Client ID: ").strip()
        if not client_id:
            raise ApplicationError("Client ID is required")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            client_secret = getpass.getpass("Client Secret (hidden): ")
        if not client_secret:
            raise ApplicationError("Client Secret is required")
        return ApiCredentials(client_id, client_secret)
    except getpass.GetPassWarning as exc:
        raise ApplicationError("Hidden Client Secret input is unavailable; no request was sent") from exc
    except (EOFError, KeyboardInterrupt) as exc:
        raise ApplicationError("Credential input cancelled; no request was sent") from exc


def _print_probe(report) -> int:
    result = report.live_result
    print(f"State: {result.status.value}")
    print(result.message)
    if result.broadcast_id:
        print(f"Broadcast ID: {result.broadcast_id}")
    if report.stream_probe:
        print("Streamlink streams: " + ", ".join(report.stream_probe.stream_names))
    if report.error:
        print(f"Streamlink probe error: {report.error}", file=sys.stderr)
        return 1
    if result.status in (LiveStatus.UNKNOWN, LiveStatus.ERROR):
        return 2
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.command == "diagnose-local":
        from twitcasting_recorder.local_diagnostics import run_local
        try:
            return run_local(args.hls_port, args.data_dir, args.streamers)
        except (ValueError, OSError, ApplicationError) as exc:
            print(f"Local diagnostic failed ({type(exc).__name__})", file=sys.stderr)
            return 2

    if args.command == "runtime-check":
        try:
            import sqlite3
            import ssl
            from zoneinfo import ZoneInfo
            import certifi
            from PySide6.QtCore import QLibraryInfo
            from twitcasting_recorder.engine import create_streamlink_session
            session = create_streamlink_session()
            for url in ("https://twitcasting.tv/example", "hls://http://127.0.0.1/test.m3u8"):
                session.resolve_url(url)
            ssl.create_default_context(cafile=certifi.where())
            ZoneInfo("Asia/Kuala_Lumpur")
            with sqlite3.connect(":memory:") as db:
                db.execute("SELECT 1").fetchone()
            platforms = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)) / "platforms"
            if not platforms.is_dir():
                raise RuntimeError("Qt platform plugins missing")
        except Exception as exc:
            print(f"Runtime check failed ({type(exc).__name__})", file=sys.stderr)
            return 1
        print("Runtime OK: Streamlink TwitCasting/HLS, TLS certificates, timezone, SQLite, Qt plugins")
        return 0

    if args.command == "check-env":
        return check_env()

    if args.command == "stop":
        try:
            if args.data_dir is None and not args.config.exists():
                print("Stop result: NOT_RUNNING")
                return 2
            directory = args.data_dir or validate_configuration(args.config).data_dir
            result = request_stop(directory, args.timeout,
                                  on_accepted=lambda: print("Stop request accepted; waiting for completion."))
        except (ConfigurationError, PersistenceError) as exc:
            print(f"Configuration error: {exc}", file=sys.stderr)
            return 2
        print(f"Stop result: {result}")
        return 0 if result == "STOPPED" else (3 if result == "TIMEOUT" else 2)

    if args.command == "check-config":
        try:
            config = validate_configuration(args.config)
            configure_tools(config.media_tools_dir)
        except (ConfigurationError, PersistenceError) as exc:
            print(f"Configuration error: {exc}", file=sys.stderr)
            return 2
        print(f"Configuration valid: {args.config}")
        print(f"Configured streamers: {len(config.streamers)}; enabled: {len(config.enabled_streamers)}")
        print(f"Data directory: {config.data_dir}")
        return 0

    if args.command in ("probe", "run"):
        try:
            config = validate_configuration(args.config)
            credentials = _prompt_credentials()
            service = RecorderService(config, credentials)
            if args.command == "probe":
                targets = ([args.screen_id] if args.screen_id else list(service.enabled_streamer_ids))
                if not targets:
                    raise ApplicationError("At least one streamer must be enabled")
                results = ([service.probe(args.screen_id)] if args.screen_id else
                           [service.probe() if len(targets) == 1 else service.probe(screen_id)
                            for screen_id in targets])
                return max((_print_probe(report) for report in results), default=0)
            print("Monitoring enabled streamers. Use the stop command or Ctrl+C for a controlled stop.")
            try:
                service.run_forever()
            except KeyboardInterrupt:
                pass
            if service.stop_monitoring():
                snapshot = service.snapshot()
                failures = []
                for screen_id, streamer in snapshot.get("streamers", {}).items():
                    session = streamer.get("session")
                    if session and session["status"] in ("ERROR", "NEEDS_REVIEW"):
                        failures.append(f"{screen_id}: {session['error']}")
                    if streamer["live_status"] == LiveStatus.ERROR.value:
                        failures.append(f"{screen_id}: {streamer['message']}")
                if failures:
                    print("Monitoring stopped with errors:\n" + "\n".join(failures), file=sys.stderr)
                    return 1
                print("Monitoring and recording stopped.")
                return 0
            print("Stop timed out; inspect the log and recording before closing this console.", file=sys.stderr)
            return 1
        except (ConfigurationError, ApplicationError, InstanceAlreadyRunningError, PersistenceError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"File or logging error: {exc}", file=sys.stderr)
            return 1

    print("CastRec")
    print("Run 'CastRecCLI --help' for diagnostic and automation commands.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
