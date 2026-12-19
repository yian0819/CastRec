"""Isolated M5-C1 Streamlink subprocess stop experiment.

This prototype is deliberately not imported by the production application.
Run with the project's Python 3.12 environment. It serves a local synthetic
HLS source and keeps every generated artifact in a newly-created temp folder.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "src"))

from streamlink import Streamlink  # noqa: E402
from twitcasting_recorder.engine import TsPacketWriter  # noqa: E402


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format: str, *_args: Any) -> None:
        pass


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    def handle_error(self, _request, _client_address) -> None:
        # Streamlink may close a completed HTTP response while the server thread
        # is preparing the next keep-alive read; this reset is expected locally.
        pass


def _write_json_new(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def _write_json_replace(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name(path.name + ".new")
    _write_json_new(temporary, value)
    os.replace(temporary, path)


def _reader_worker(args: argparse.Namespace) -> int:
    part_path = Path(args.part).resolve()
    ready_path = Path(args.ready).resolve()
    status_path = Path(args.status).resolve()
    reader = None
    output = None
    reader_lock = threading.Lock()
    reader_closed = threading.Event()
    reader_close_started = False
    reader_close_error: str | None = None
    stop_event = threading.Event()
    stop_reason: str | None = None
    stop_lock = threading.Lock()
    worker_error: str | None = None
    writer: TsPacketWriter | None = None
    return_code = 17

    def close_reader_once() -> None:
        nonlocal reader_close_error, reader_close_started
        with reader_lock:
            first_closer = not reader_close_started
            if first_closer:
                reader_close_started = True
        if not first_closer:
            reader_closed.wait()
            return
        try:
            if reader is not None:
                reader.close()
        except Exception as exc:  # diagnostic is type-only
            reader_close_error = type(exc).__name__
        finally:
            reader_closed.set()

    def stop_listener() -> None:
        nonlocal stop_reason
        try:
            line = sys.stdin.readline()
        except (OSError, ValueError):
            line = ""
        with stop_lock:
            if line.rstrip("\r\n") == "STOP":
                stop_reason = "STOP"
            elif line == "":
                stop_reason = "PARENT_GONE"
            else:
                stop_reason = "INVALID_STOP_MESSAGE"
            stop_event.set()
        if args.stop_delay_ms:
            time.sleep(args.stop_delay_ms / 1000)
        close_reader_once()

    try:
        session = Streamlink()
        streams = session.streams(args.url)
        if not streams:
            raise RuntimeError("Streamlink returned no streams")
        selected = args.quality if args.quality in streams else next(iter(streams))
        reader = streams[selected].open()
        output = part_path.open("xb")
        writer = TsPacketWriter(output)
        listener = threading.Thread(target=stop_listener, name="stdin-stop-listener", daemon=True)
        listener.start()
        _write_json_new(ready_path, {
            "ready": True,
            "pid": os.getpid(),
            "part_path": str(part_path),
            "protocol": "one UTF-8 line: STOP\\n; stdin EOF means parent unavailable",
        })

        while not stop_event.is_set():
            try:
                chunk = reader.read(64 * 1024)
            except Exception as exc:
                if stop_event.is_set():
                    break
                worker_error = f"reader_read_failed:{type(exc).__name__}"
                break
            if not chunk:
                if not stop_event.is_set():
                    worker_error = "reader_reached_eof_without_stop"
                break
            if stop_event.is_set():
                break
            writer.write(chunk)
            if args.crash_after_bytes and writer.bytes_written >= args.crash_after_bytes:
                output.flush()
                os.fsync(output.fileno())
                _write_json_replace(status_path, {
                    "state": "ABRUPT_EXIT_INJECTED",
                    "exit_code": 23,
                    "bytes_written": writer.bytes_written,
                    "part_path": str(part_path),
                })
                # Simulate a genuine abnormal process exit: no Python finally block.
                os._exit(23)

        if listener.is_alive():
            listener.join(timeout=5)
        close_reader_once()
        if reader_close_error:
            worker_error = f"reader_close_failed:{reader_close_error}"
        if output is not None:
            output.flush()
            os.fsync(output.fileno())
            output.close()
            output = None

        if worker_error:
            state = "ERROR"
            return_code = 17
        elif stop_reason == "STOP":
            state = "STOPPED"
            return_code = 0
        elif stop_reason == "PARENT_GONE":
            state = "PARENT_GONE"
            return_code = 3
        else:
            state = "ERROR"
            worker_error = worker_error or f"invalid_stop_protocol:{stop_reason}"
            return_code = 17
        _write_json_replace(status_path, {
            "state": state,
            "stop_reason": stop_reason,
            "reader_closed": reader_closed.is_set(),
            "file_closed": output is None,
            "bytes_written": writer.bytes_written if writer else 0,
            "trailing_bytes": writer.trailing_bytes if writer else 0,
            "error": worker_error,
            "part_path": str(part_path),
            "exit_code": return_code,
        })
        return return_code
    except BaseException as exc:
        worker_error = f"worker_failed:{type(exc).__name__}"
        try:
            close_reader_once()
        finally:
            if output is not None:
                try:
                    output.flush()
                    os.fsync(output.fileno())
                except OSError:
                    pass
                output.close()
                output = None
        try:
            _write_json_replace(status_path, {
                "state": "ERROR", "error": worker_error,
                "reader_closed": reader_closed.is_set(), "file_closed": output is None,
                "bytes_written": writer.bytes_written if writer else 0,
                "part_path": str(part_path), "exit_code": return_code,
            })
        except Exception:
            pass
        return return_code


@dataclass
class Child:
    name: str
    process: subprocess.Popen
    part: Path
    final: Path
    ready_path: Path
    status_path: Path
    stderr_path: Path


class Experiment:
    def __init__(self, root: Path, source_url: str, ffprobe: str):
        self.root = root
        self.source_url = source_url
        self.ffprobe = ffprobe
        self.children: list[Child] = []

    def start_child(self, name: str, *, stop_delay_ms: int = 0,
                    crash_after_bytes: int = 0) -> Child:
        task_dir = self.root / name
        task_dir.mkdir(parents=True, exist_ok=False)
        part = task_dir / "recording.ts.part"
        final = task_dir / "recording.ts"
        ready = task_dir / "ready.json"
        status = task_dir / "status.json"
        stderr = task_dir / "worker.stderr"
        stderr_handle = stderr.open("xb")
        arguments = [
            sys.executable, str(Path(__file__).resolve()), "--worker",
            "--url", self.source_url, "--part", str(part),
            "--ready", str(ready), "--status", str(status),
            "--quality", "live", "--stop-delay-ms", str(stop_delay_ms),
            "--crash-after-bytes", str(crash_after_bytes),
        ]
        try:
            process = subprocess.Popen(arguments, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                       stderr=stderr_handle, cwd=REPOSITORY_ROOT, close_fds=True)
        finally:
            stderr_handle.close()
        child = Child(name, process, part, final, ready, status, stderr)
        self.wait_ready(child)
        self.children.append(child)
        return child

    def cleanup_children(self) -> list[dict[str, Any]]:
        results = []
        for child in self.children:
            if child.process.poll() is not None:
                continue
            try:
                if child.process.stdin is not None:
                    child.process.stdin.write(b"STOP\n")
                    child.process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
            try:
                child.process.wait(timeout=10)
                results.append({"name": child.name, "exit_code": child.process.returncode})
            except subprocess.TimeoutExpired:
                results.append({"name": child.name, "state": "still_running_no_kill_sent"})
        return results

    @staticmethod
    def wait_ready(child: Child, timeout: float = 25) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if child.ready_path.is_file():
                return json.loads(child.ready_path.read_text(encoding="utf-8"))
            if child.process.poll() is not None:
                raise RuntimeError(f"{child.name} exited before ready: {child.process.returncode}; "
                                   f"{child.stderr_path.read_text(errors='replace')}")
            time.sleep(0.05)
        raise TimeoutError(f"{child.name} did not become ready")

    @staticmethod
    def wait_growth(child: Child, timeout: float = 25, minimum: int = 188 * 80) -> list[int]:
        deadline = time.monotonic() + timeout
        samples: list[int] = []
        while time.monotonic() < deadline:
            if child.process.poll() is not None:
                raise RuntimeError(f"{child.name} exited before recording growth: {child.process.returncode}")
            if child.part.is_file():
                size = child.part.stat().st_size
                if size >= minimum:
                    if not samples or size > samples[-1]:
                        samples.append(size)
                    if len(samples) >= 2:
                        return samples
            time.sleep(0.1)
        raise TimeoutError(f"{child.name} TS.part did not grow twice; sizes={samples}")

    def stop(self, child: Child, timeout: float = 20) -> dict[str, Any]:
        started = time.monotonic()
        try:
            if child.process.stdin is None:
                raise BrokenPipeError("stdin pipe unavailable")
            child.process.stdin.write(b"STOP\n")
            child.process.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            return {"state": "STOP_COMMUNICATION_FAILED", "error": type(exc).__name__,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                    "exit_code": child.process.poll(), "part_retained": child.part.exists(),
                    "final_exists": child.final.exists()}
        try:
            child.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"state": "STOP_TIMEOUT", "exit_code": None,
                    "elapsed_seconds": round(time.monotonic() - started, 3),
                    "part_retained": child.part.exists(), "final_exists": child.final.exists()}
        status = self.read_status(child)
        result = {"state": status.get("state"), "exit_code": child.process.returncode,
                  "status": status, "elapsed_seconds": round(time.monotonic() - started, 3),
                  "part_retained": child.part.exists(), "final_exists": child.final.exists()}
        if child.process.returncode == 0 and status.get("state") == "STOPPED":
            validation = self.validate_and_promote(child)
            result.update(validation)
            result["state"] = "COMPLETED" if validation.get("valid") else "NEEDS_REVIEW"
        else:
            result["state"] = "FAILED"
        return result

    def validate_and_promote(self, child: Child) -> dict[str, Any]:
        if child.final.exists():
            return {"valid": False, "reason": "final path already exists; refusing overwrite"}
        before = self.validate_media(child.part)
        if not before["valid"]:
            return {"valid": False, "reason": before["reason"], "part_retained": child.part.exists()}
        os.rename(child.part, child.final)
        after = self.validate_media(child.final)
        return {"valid": after["valid"], "part_retained": child.part.exists(),
                "final_exists": child.final.exists(), "final_path": str(child.final),
                "packet_aligned": before["packet_aligned"] and after["packet_aligned"],
                "bytes": after["bytes"], "ffprobe": after.get("ffprobe"),
                "reason": after.get("reason")}

    def validate_media(self, path: Path) -> dict[str, Any]:
        if not path.is_file():
            return {"valid": False, "reason": "file missing", "packet_aligned": False}
        size = path.stat().st_size
        packet_aligned = size > 0 and size % 188 == 0
        if packet_aligned:
            with path.open("rb") as handle:
                payload = handle.read()
            packet_aligned = all(payload[offset] == 0x47 for offset in range(0, len(payload), 188))
        if not packet_aligned:
            return {"valid": False, "reason": f"TS packet boundary/sync check failed ({size} bytes)",
                    "packet_aligned": False, "bytes": size}
        probe = subprocess.run(
            [self.ffprobe, "-v", "error", "-show_entries",
             "format=format_name,duration:stream=codec_type,codec_name", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=25, check=False,
        )
        if probe.returncode != 0:
            return {"valid": False, "reason": f"FFprobe exit {probe.returncode}: {probe.stderr.strip()}",
                    "packet_aligned": True, "bytes": size}
        try:
            media = json.loads(probe.stdout)
            stream_types = sorted({stream["codec_type"] for stream in media.get("streams", [])})
            duration = float(media["format"]["duration"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            return {"valid": False, "reason": f"invalid FFprobe JSON ({type(exc).__name__})",
                    "packet_aligned": True, "bytes": size}
        if "mpegts" not in media.get("format", {}).get("format_name", "").split(",") or duration <= 0:
            return {"valid": False, "reason": "FFprobe did not confirm MPEG-TS with positive duration",
                    "packet_aligned": True, "bytes": size, "ffprobe": media}
        if not {"video", "audio"}.issubset(stream_types):
            return {"valid": False, "reason": f"expected audio/video streams; got {stream_types}",
                    "packet_aligned": True, "bytes": size, "ffprobe": media}
        return {"valid": True, "packet_aligned": True, "bytes": size,
                "ffprobe": {"format": media["format"]["format_name"], "duration": duration,
                            "stream_types": stream_types}}

    @staticmethod
    def read_status(child: Child) -> dict[str, Any]:
        if not child.status_path.is_file():
            return {"state": "NO_STATUS_FILE"}
        return json.loads(child.status_path.read_text(encoding="utf-8"))


class SourceServer:
    def __init__(self, root: Path, ffmpeg: str):
        self.root = root
        self.source_dir = root / "synthetic_hls"
        self.source_dir.mkdir(parents=True, exist_ok=False)
        stderr = (self.source_dir / "ffmpeg.stderr").open("xb")
        self.generator = subprocess.Popen([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-re",
            "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10",
            "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=44100",
            "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
            "-g", "10", "-c:a", "aac", "-f", "hls", "-hls_time", "1",
            "-hls_list_size", "20", "-hls_flags", "append_list+independent_segments",
            "-hls_segment_filename", str(self.source_dir / "source_%03d.ts"),
            str(self.source_dir / "index.m3u8"),
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=stderr)
        stderr.close()
        handler = type("LocalHlsHandler", (QuietHandler,), {})
        self.server = QuietThreadingHTTPServer(
            ("127.0.0.1", 0),
            lambda *args, **kwargs: handler(*args, directory=str(self.source_dir), **kwargs),
        )
        self.server_thread = threading.Thread(target=self.server.serve_forever,
                                              name="m5-c1-hls-http", daemon=True)
        self.server_thread.start()
        self.url = f"hls://http://127.0.0.1:{self.server.server_port}/index.m3u8"

    def wait_ready(self, timeout: float = 25) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.generator.poll() is not None:
                raise RuntimeError(f"synthetic FFmpeg exited {self.generator.returncode}")
            if (self.source_dir / "index.m3u8").is_file() and len(list(self.source_dir.glob("*.ts"))) >= 2:
                return
            time.sleep(0.1)
        raise TimeoutError("synthetic FFmpeg did not create HLS segments")

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=5)
        # This signal only stops the local synthetic source generator, never a recorder child.
        if self.generator.poll() is None:
            self.generator.terminate()
            try:
                self.generator.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.generator.kill()
                self.generator.wait(timeout=5)


def _windows_wait_for_pid(pid: int, timeout: float) -> int:
    if os.name != "nt":
        raise RuntimeError("external PID wait helper is Windows-only")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    open_process.restype = ctypes.c_void_p
    handle = open_process(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        wait = kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        if wait != 0:
            raise TimeoutError(f"child PID {pid} did not exit; WaitForSingleObject={wait}")
        exit_code = ctypes.c_uint32()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return int(exit_code.value)
    finally:
        kernel32.CloseHandle(handle)


def _run_orphan_parent(args: argparse.Namespace) -> int:
    stderr_handle = Path(args.stderr).open("ab")
    child = subprocess.Popen([
        sys.executable, str(Path(__file__).resolve()), "--worker",
        "--url", args.url, "--part", args.part, "--ready", args.ready,
        "--status", args.status, "--quality", "live", "--stop-delay-ms", "0",
        "--crash-after-bytes", "0",
    ], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=stderr_handle,
       cwd=REPOSITORY_ROOT, close_fds=True)
    ready = Path(args.ready)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline and not ready.is_file():
        if child.poll() is not None:
            os._exit(92)
        time.sleep(0.05)
    if not ready.is_file():
        os._exit(93)
    _write_json_new(Path(args.pidfile), {"pid": child.pid})
    # Deliberately abandon the child. OS closes this parent's pipe writer;
    # the worker must treat EOF as PARENT_GONE and preserve .part.
    os._exit(0)


def run_all() -> dict[str, Any]:
    if os.name != "nt":
        raise RuntimeError("M5-C1 targets Windows process and pipe semantics")
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    streamlink_exe = Path(sys.executable).with_name("streamlink.exe")
    if not ffmpeg or not ffprobe or not streamlink_exe.is_file():
        raise RuntimeError("Requires venv Streamlink executable, FFmpeg, and FFprobe on PATH")

    root = Path(tempfile.mkdtemp(prefix="twitcasting-m5-c1-"))
    source = SourceServer(root, ffmpeg)
    def version_line(executable: str) -> str:
        result = subprocess.run([executable, "-version"], capture_output=True,
                                text=True, timeout=10, check=False)
        return result.stdout.splitlines()[0] if result.stdout else f"exit={result.returncode}: {result.stderr.strip()}"

    results: dict[str, Any] = {
        "environment": {"python": sys.version, "streamlink": Streamlink.__module__,
                        "streamlink_version": __import__("streamlink").__version__,
                        "ffmpeg": version_line(ffmpeg), "ffmpeg_path": ffmpeg,
                        "ffprobe": version_line(ffprobe), "ffprobe_path": ffprobe},
        "artifact_directory": str(root),
        "source_url": source.url,
        "production_recording_path_used": False,
        "reused_production_helper": "TsPacketWriter for 188-byte packet framing only",
    }
    experiment = None
    try:
        source.wait_ready()
        experiment = Experiment(root, source.url, ffprobe)

        single = experiment.start_child("single")
        results["single_growth_bytes"] = experiment.wait_growth(single)
        results["single_stop"] = experiment.stop(single)

        alpha = experiment.start_child("parallel_alpha")
        bravo = experiment.start_child("parallel_bravo")
        results["parallel_alpha_growth"] = experiment.wait_growth(alpha)
        results["parallel_bravo_growth"] = experiment.wait_growth(bravo)
        alpha_stop = experiment.stop(alpha)
        bravo_before = bravo.part.stat().st_size if bravo.part.exists() else 0
        bravo_alive_after_alpha_stop = bravo.process.poll() is None
        growth_deadline = time.monotonic() + 5
        bravo_after = bravo_before
        while time.monotonic() < growth_deadline and bravo_after <= bravo_before:
            time.sleep(0.1)
            if bravo.part.exists():
                bravo_after = bravo.part.stat().st_size
        results["parallel_alpha_stop"] = alpha_stop
        results["parallel_bravo_unaffected"] = {
            "alive_after_alpha_stop": bravo_alive_after_alpha_stop,
            "size_before": bravo_before, "size_after": bravo_after,
            "continued_growing": bravo_after > bravo_before,
        }
        results["parallel_bravo_stop"] = experiment.stop(bravo)

        channel = experiment.start_child("stop_channel_failure")
        experiment.wait_growth(channel)
        channel.process.stdin.close()
        channel.process.stdin = None
        channel.process.wait(timeout=20)
        results["stop_channel_failure"] = {
            "state": "STOP_COMMUNICATION_FAILED",
            "worker_exit_code": channel.process.returncode,
            "worker_status": experiment.read_status(channel),
            "part_retained": channel.part.is_file(), "final_exists": channel.final.exists(),
        }

        timeout_child = experiment.start_child("stop_timeout", stop_delay_ms=1800)
        experiment.wait_growth(timeout_child)
        results["stop_timeout"] = experiment.stop(timeout_child, timeout=0.2)
        results["stop_timeout"]["timeout_was_not_promoted"] = (
            timeout_child.part.is_file() and not timeout_child.final.exists()
        )
        try:
            timeout_child.process.wait(timeout=8)
            results["stop_timeout"]["late_worker_exit_code"] = timeout_child.process.returncode
            results["stop_timeout"]["late_worker_status"] = experiment.read_status(timeout_child)
        except subprocess.TimeoutExpired:
            results["stop_timeout"]["late_worker_exit_code"] = None
            results["stop_timeout"]["cleanup_note"] = "Worker remained alive; it was not force-killed"

        crash = experiment.start_child("abnormal_exit", crash_after_bytes=188 * 180)
        experiment.wait_ready(crash)
        crash.process.wait(timeout=20)
        try:
            if crash.process.stdin:
                crash.process.stdin.write(b"STOP\n")
                crash.process.stdin.flush()
                comm_error = None
            else:
                comm_error = "stdin unavailable"
        except (BrokenPipeError, OSError, ValueError) as exc:
            comm_error = type(exc).__name__
        results["abnormal_exit"] = {
            "exit_code": crash.process.returncode,
            "worker_status": experiment.read_status(crash),
            "stop_communication_error": comm_error,
            "part_retained": crash.part.is_file(), "final_exists": crash.final.exists(),
        }

        orphan_dir = root / "parent_exit"
        orphan_dir.mkdir()
        orphan_part = orphan_dir / "recording.ts.part"
        orphan_final = orphan_dir / "recording.ts"
        orphan_ready = orphan_dir / "ready.json"
        orphan_status = orphan_dir / "status.json"
        orphan_pidfile = orphan_dir / "child_pid.json"
        orphan_stderr = orphan_dir / "worker.stderr"
        orphan_parent = subprocess.run([
            sys.executable, str(Path(__file__).resolve()), "--orphan-parent",
            "--url", source.url, "--part", str(orphan_part), "--ready", str(orphan_ready),
            "--status", str(orphan_status), "--pidfile", str(orphan_pidfile),
            "--stderr", str(orphan_stderr),
        ], cwd=REPOSITORY_ROOT, capture_output=True, text=True, timeout=30, check=False)
        pid = json.loads(orphan_pidfile.read_text(encoding="utf-8"))["pid"]
        orphan_exit = _windows_wait_for_pid(pid, timeout=25)
        results["parent_early_exit"] = {
            "parent_exit_code": orphan_parent.returncode,
            "worker_pid": pid,
            "worker_exit_code": orphan_exit,
            "worker_status": json.loads(orphan_status.read_text(encoding="utf-8")),
            "part_retained": orphan_part.is_file(), "final_exists": orphan_final.exists(),
        }
        results["acceptance"] = {
            "single_completed": results["single_stop"].get("state") == "COMPLETED",
            "both_independent_completed": (
                results["parallel_alpha_stop"].get("state") == "COMPLETED"
                and results["parallel_bravo_stop"].get("state") == "COMPLETED"
                and results["parallel_bravo_unaffected"]["continued_growing"]
            ),
            "stop_failures_never_completed": (
                results["stop_channel_failure"]["worker_exit_code"] != 0
                and results["stop_channel_failure"]["part_retained"]
                and not results["stop_channel_failure"]["final_exists"]
                and results["stop_timeout"]["state"] == "STOP_TIMEOUT"
                and results["stop_timeout"]["timeout_was_not_promoted"]
                and results["abnormal_exit"]["exit_code"] == 23
                and results["abnormal_exit"]["part_retained"]
                and not results["abnormal_exit"]["final_exists"]
            ),
            "parent_exit_preserved_uncompleted_part": (
                results["parent_early_exit"]["worker_exit_code"] == 3
                and results["parent_early_exit"]["part_retained"]
                and not results["parent_early_exit"]["final_exists"]
            ),
        }
        return results
    finally:
        if experiment is not None:
            cleanup = experiment.cleanup_children()
            if cleanup:
                results["cleanup"] = cleanup
        source.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--orphan-parent", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--url")
    parser.add_argument("--part")
    parser.add_argument("--ready")
    parser.add_argument("--status")
    parser.add_argument("--pidfile")
    parser.add_argument("--stderr")
    parser.add_argument("--quality", default="live")
    parser.add_argument("--stop-delay-ms", type=int, default=0)
    parser.add_argument("--crash-after-bytes", type=int, default=0)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.worker:
        return _reader_worker(args)
    if args.orphan_parent:
        return _run_orphan_parent(args)
    report = run_all()
    print(json.dumps(report, indent=2, ensure_ascii=False))
    passed = all(report["acceptance"].values())
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
