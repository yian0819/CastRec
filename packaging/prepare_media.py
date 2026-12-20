"""Prepare verified media resources after running build_ffmpeg_minimal.sh."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path


def main():
    binaries = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[2]).resolve()
    output.mkdir(parents=True, exist_ok=False)
    manifest = {}
    for name in ("ffmpeg", "ffprobe"):
        source = binaries / (name + ".exe")
        version = subprocess.run([str(source), "-version"], capture_output=True, text=True, check=True).stdout
        if "--enable-gpl" in version or "--enable-nonfree" in version:
            raise ValueError("GPL/nonfree builds are not accepted")
        if "8.1.1" not in version or "--disable-autodetect" not in version:
            raise ValueError("Unexpected FFmpeg build")
        data = source.read_bytes()
        (output / source.name).write_bytes(data)
        manifest[name] = hashlib.sha256(data).hexdigest()
    (output / "sha256.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
