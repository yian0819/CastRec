"""Exercise the separately frozen local-only Qt acceptance runner with synthetic HLS."""
import functools
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time


def main():
    exe = Path(sys.argv[1]).resolve()
    h4 = len(sys.argv) > 2 and sys.argv[2] == "--h4"
    root = Path(tempfile.mkdtemp(prefix="tcr-h4-stress-" if h4 else "tcr-h3-gui-"))
    hls = root / "hls"
    hls.mkdir()
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not exe.is_file():
        raise RuntimeError("FFmpeg or frozen test executable not found")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(hls))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-re", "-f", "lavfi",
               "-i", "testsrc2=size=320x240:rate=10", "-c:v", "libx264", "-preset",
               "ultrafast", "-tune", "zerolatency", "-g", "10", "-f", "hls",
               "-hls_time", "1", "-hls_list_size", "6", "-hls_flags",
               "delete_segments+append_list", str(hls / "index.m3u8")]
    with (root / "ffmpeg.log").open("w", encoding="utf-8") as log:
        generator = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=log,
                                     creationflags=flags)
        try:
            for _ in range(150):
                if generator.poll() is not None:
                    raise RuntimeError("Synthetic HLS generator exited")
                if (hls / "index.m3u8").exists() and len(list(hls.glob("*.ts"))) >= 2:
                    break
                time.sleep(.1)
            else:
                raise RuntimeError("Synthetic HLS did not start")
            result = subprocess.run([str(exe), "--local-h4-stress" if h4 else "--local-h3-ui", "--allow-local-test",
                                     str(server.server_port), str(root / "ui")],
                                    timeout=600 if h4 else 130, creationflags=flags)
            report = root / "ui" / "result.json"
            print("test_directory=", root, "exit=", result.returncode, flush=True)
            if not report.exists():
                raise RuntimeError("Frozen GUI runner produced no result")
            data = json.loads(report.read_text(encoding="utf-8"))
            print(json.dumps(data), flush=True)
            return int(bool(result.returncode or data.get("error")
                            or (data.get("completed") != 20 if h4 else data.get("step") != 6)))
        finally:
            generator.terminate()
            try:
                generator.wait(timeout=5)
            except subprocess.TimeoutExpired:
                generator.kill()
                generator.wait()
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
