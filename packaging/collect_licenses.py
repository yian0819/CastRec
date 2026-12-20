"""Copy installed runtime distribution notices into a new delivery directory."""
import importlib.metadata as metadata
import shutil
import sys
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

destination = Path(sys.argv[1]) / "licenses"
destination.mkdir(exist_ok=False)
pending = ["PySide6", "streamlink", "tzdata", "certifi", "packaging", "setuptools"]
seen = set()
while pending:
    name = canonicalize_name(pending.pop())
    if name in seen:
        continue
    seen.add(name)
    dist = metadata.distribution(name)
    folder = destination / f"{name}-{dist.version}"
    folder.mkdir()
    (folder / "distribution.txt").write_text(
        f"{dist.metadata['Name']} {dist.version}\n"
        f"License: {dist.metadata.get('License-Expression') or dist.metadata.get('License') or 'See upstream'}\n",
        encoding="utf-8")
    for item in dist.files or []:
        if item.suffix.lower() in (".py", ".pyc", ".pyo"):
            continue
        parts = [part.lower() for part in item.parts]
        if ("licenses" in parts or item.name.lower().startswith(("license", "copying", "notice"))):
            source = Path(dist.locate_file(item))
            if source.is_file():
                target = folder / item.name
                if not target.exists():
                    shutil.copy2(source, target)
    for requirement in dist.requires or []:
        req = Requirement(requirement)
        if req.marker is None or req.marker.evaluate({"extra": ""}):
            pending.append(req.name)
python_license = Path(sys.base_prefix) / "LICENSE.txt"
if python_license.exists():
    shutil.copy2(python_license, destination / "Python-LICENSE.txt")
for source in (Path(__file__).parent / "licenses").glob("*.txt"):
    shutil.copy2(source, destination / source.name)

for name in ("ffmpeg-8.1.1", "llvm-mingw-20261215"):
    shutil.copytree(Path(__file__).parent / "licenses" / name, destination / name)
shutil.copy2(Path(__file__).parent / "FFMPEG_BUILD_NOTICE.md",
             destination / "ffmpeg-8.1.1" / "BUILD-NOTICE.md")
