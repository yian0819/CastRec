"""Copy license texts from the supplied FFmpeg source archive without extracting paths."""
import subprocess
import sys
import tarfile
from pathlib import Path

source, destination, ffmpeg = map(Path, sys.argv[1:])
destination.mkdir(parents=True, exist_ok=True)
wanted = ("COPYING.LGPLv3", "COPYING.LGPLv2.1", "COPYING.GPLv3", "COPYING.GPLv2", "LICENSE.md")
with tarfile.open(source, "r:gz") as archive:
    for name in wanted:
        matches = [m for m in archive.getmembers() if m.name.count("/") == 1
                   and m.name.endswith("/" + name) and m.isfile()]
        if matches:
            with archive.extractfile(matches[0]) as stream:
                (destination / name).write_bytes(stream.read())
result = subprocess.run([str(ffmpeg), "-buildconf"], capture_output=True, text=True, timeout=20)
(destination / "BUILD-CONFIG.txt").write_text(result.stdout + result.stderr, encoding="utf-8")
