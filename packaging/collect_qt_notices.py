"""Copy upstream Qt/PySide license and attribution texts from source archives."""
import json
import hashlib
import sys
import tarfile
from pathlib import Path

def main():
    sources, destination = map(Path, sys.argv[1:])
    manifest = json.loads((sources / "manifest.json").read_text(encoding="utf-8"))
    expected = json.loads((Path(__file__).parent / "source-manifest.json").read_text(encoding="utf-8"))
    if manifest != expected:
        raise ValueError("Source manifest differs from pinned release")
    for name, entry in manifest.items():
        path = sources / name
        if not path.is_file():
            raise ValueError("Missing source archive")
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != entry["sha256"]:
                raise ValueError("Source checksum mismatch")
        if not name.startswith(("qtbase-", "qtsvg-", "pyside-setup-")):
            continue
        with tarfile.open(path) as archive:
            for member in archive:
                parts = Path(member.name).parts
                lower = member.name.lower()
                if not member.isfile() or len(parts) < 2 or ".." in parts or Path(member.name).is_absolute():
                    continue
                if not (("license" in lower and lower.endswith((".txt", ".md"))) or
                        lower.endswith(("attribution.json", "copying", "copyright"))):
                    continue
                target = destination / name.split(".tar.")[0] / Path(*parts[1:])
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open("wb") as out:
                    out.write(source.read())

if __name__ == "__main__":
    main()
