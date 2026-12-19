"""Download and verify the pinned corresponding-source archives."""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

def main():
    manifest_path = Path(__file__).resolve().parents[1] / "packaging/source-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=False)
    for name, entry in manifest.items():
        target = root / name
        with urllib.request.urlopen(entry["url"], timeout=90) as response, target.open("xb") as out:
            while chunk := response.read(1024 * 1024):
                out.write(chunk)
        with target.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != entry["sha256"]:
                raise ValueError(f"Checksum mismatch: {name}")
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

if __name__ == "__main__":
    main()
