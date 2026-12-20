"""Stamp frozen distribution metadata with the source release version."""
import re
import sys
import tomllib
from pathlib import Path

root = Path(__file__).resolve().parents[1]
version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
internal = Path(sys.argv[1]) / "_internal"
matches = list(internal.glob("twitcasting_recorder-*.dist-info"))
if len(matches) != 1:
    raise SystemExit("Expected one CastRec distribution metadata directory")
folder = matches[0]
metadata = folder / "METADATA"
text = metadata.read_text(encoding="utf-8")
text, count = re.subn(r"(?m)^Version: .*$", "Version: " + version, text, count=1)
if count != 1:
    raise SystemExit("Missing version metadata")
metadata.write_text(text, encoding="utf-8")
target = internal / ("twitcasting_recorder-" + version + ".dist-info")
if folder != target:
    folder.rename(target)
