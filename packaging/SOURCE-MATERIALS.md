# Corresponding source

CastRec-Corresponding-Sources.zip accompanies the release. It contains pinned
Qt 6.12.1 qtbase and qtsvg, PySide/Shiboken 6.12.1, pycountry, certifi and
PyInstaller sources, plus FFmpeg 8.1.1 source and its build script. The
manifest records source origins and hashes; ffmpeg-binaries.json identifies
the shipped media executables.

Qt and PySide/Shiboken are LGPLv3. Their DLLs and extension modules remain
separate in _internal and can be replaced with interface-compatible builds.
pycountry and certifi source/data are separately replaceable. License texts
and notices are in licenses/. No restriction is imposed on modification or
reverse engineering for debugging modifications to LGPL components.

FFmpeg and FFprobe are separate executables under LGPL-2.1-or-later. See
FFMPEG_BUILD_NOTICE.md in the source repository and the included license texts
for build and source details.
