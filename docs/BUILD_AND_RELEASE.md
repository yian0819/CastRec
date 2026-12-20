# Build and release

Build on Windows x64 with Python 3.12, the pinned build requirements, and Inno
Setup. Use a new output directory for each build.

1. Collect the pinned corresponding sources with
   `python scripts/collect_corresponding_sources.py dist/castrec-sources`.
2. Download the official FFmpeg 8.1.1 source and verify the SHA-256 recorded in
   packaging/FFMPEG_BUILD_NOTICE.md. Build it with LLVM MinGW 20261215, GNU make
   and Git Bash using packaging/build_ffmpeg_minimal.sh.
3. Prepare media with `python packaging/prepare_media.py <prefix>/bin <new-media-dir>`.
4. Run `scripts/build_product_windows.ps1 -ISCC <compiler> -SourceMaterials
   <sources> -MediaDirectory <media-dir> -FFmpegSource <source.tar.xz>
   -OutputRoot <new-directory>`.

The output contains the GUI/CLI onedir, installer, portable ZIP, corresponding
sources and SHA-256 checksums. Do not package private data or test builds.
