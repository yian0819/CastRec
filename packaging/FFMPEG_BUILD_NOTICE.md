# FFmpeg 8.1.1 build

CastRec bundles locally built Windows x64 FFmpeg and FFprobe 8.1.1, licensed
under LGPL-2.1-or-later. The unmodified upstream source is
https://ffmpeg.org/releases/ffmpeg-8.1.1.tar.xz
(SHA-256 b6863adde98898f42602017462871b5f6333e65aec803fdd7a6308639c52edf3).

The build uses LLVM MinGW 20261215 UCRT x86_64, clang 23.1.8.
Toolchain release: https://github.com/mstorsjo/llvm-mingw/releases/tag/20261215
Toolchain archive SHA-256: 3a8a99a53ba23f48e8f9c41214e3170a97aeb1b0b7d9dd2eb4e2c514669a2797

The complete configure command and build procedure are in
build_ffmpeg_minimal.sh. No external codec libraries, GPL or nonfree options
are enabled. The tools use Windows system UCRT libraries. Network access is
handled by Streamlink; FFmpeg accepts file and pipe protocols. The build
includes HLS, MPEG-TS, MOV/fMP4, concat and Matroska demuxers and MPEG-TS,
MP4 and Matroska muxers. The application uses stream copy.

The corresponding-source release asset contains the exact upstream archive,
this build script and the binary hashes. License texts and LLVM/MinGW notices
are included under licenses. See https://ffmpeg.org/legal.html. Users may
replace the separate executables with compatible builds when developing;
update the local hash manifest accordingly. No FFmpeg libraries are linked
into CastRec.

Published build binary SHA-256 values

- ffmpeg.exe: f1bb989328a8bd664543ab7c6e51d848c51612d238d28c7c538586cfe3fddf1a
- ffprobe.exe: a135d9cd144ed10332490f01637abca1768276b6fb6eaffc1c390a9da95cdc2e
