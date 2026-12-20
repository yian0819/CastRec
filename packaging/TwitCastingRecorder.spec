# Run from the repository root using scripts/build_windows.ps1.
from PyInstaller.utils.hooks import collect_data_files, copy_metadata
import os

root = __import__("pathlib").Path(SPECPATH).parent
from pathlib import Path
media = Path(os.environ["TCR_MEDIA_DIR"]).resolve()
media_files = [(str(media / name), "media") for name in
               ("ffmpeg.exe", "ffprobe.exe", "sha256.json")]
for source, _ in media_files:
    if not Path(source).is_file():
        raise RuntimeError("Missing bundled media resource")
test_build = os.environ.get("TCR_LOCAL_TEST_BUILD") == "1"
a = Analysis(
    [str(root / "packaging" / ("launcher_test.py" if test_build else "launcher.py"))],
    pathex=[str(root / "src")],
    binaries=[],
    datas=media_files + collect_data_files("certifi", include_py_files=True) + collect_data_files("pycountry", include_py_files=True) + collect_data_files("tzdata") + copy_metadata("streamlink")
        + copy_metadata("twitcasting-recorder")
        + [(str(root / "src/twitcasting_recorder/public_app.json"), "twitcasting_recorder")],
    hiddenimports=[
        "streamlink.plugins.twitcasting", "streamlink.plugins.hls",
        "streamlink.stream.hls", "certifi", "tzdata", "sqlite3",
    ],
    # Trio's optional testing helpers otherwise pull pytest into the product.
    # The local diagnostic command is blocked by the frozen launcher.
    excludes=["pytest", "_pytest", "pluggy", "iniconfig", "trio.testing",
              "twitcasting_recorder.local_diagnostics"],
)
# Editable installs can record a developer's absolute path in direct_url.json.
# Distribution metadata needs METADATA, not installation provenance.
a.datas = [entry for entry in a.datas
           if not entry[0].replace("\\", "/").endswith(".dist-info/direct_url.json")]
# Virtual Keyboard is unused and has separate GPL/commercial terms.
def unused_qt(entry):
    name = entry[0].replace(chr(92), "/").casefold()
    return ("virtualkeyboard" in name or any(x in name for x in ("qt6pdf", "qt6qml", "qt6quick", "qt6opengl", "/qpdf.dll")))
a.binaries = [entry for entry in a.binaries if not unused_qt(entry)]
a.datas = [entry for entry in a.datas if not unused_qt(entry)]
# Keep these licensed modules replaceable as source files in _internal.
a.pure = [entry for entry in a.pure if entry[0].split(".")[0] not in ("pycountry", "certifi")]
pyz = PYZ(a.pure)
gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="CastRec",
          console=False, upx=False, disable_windowed_traceback=False, icon=str(root / "packaging" / "app.ico"))
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="CastRecCLI",
          console=True, upx=False)
bundle = COLLECT(gui, cli, a.binaries, a.datas, name="CastRec", upx=False)
