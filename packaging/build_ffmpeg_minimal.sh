#!/usr/bin/env bash
set -euo pipefail
# Run in Git Bash with the pinned LLVM MinGW toolchain and GNU make on PATH.
# Arguments are an unpacked FFmpeg 8.1.1 source directory and a fresh install prefix.
src="$(cd "$1" && pwd)"
mkdir -p "$2"
prefix="$(cd "$2" && pwd)"
cd "$src"
./configure --prefix=/castrec-media --target-os=mingw32 --arch=x86_64 \
  --enable-cross-compile --cc=x86_64-w64-mingw32-clang \
  --ar=x86_64-w64-mingw32-ar --ranlib=x86_64-w64-mingw32-ranlib \
  --nm=x86_64-w64-mingw32-nm --strip=x86_64-w64-mingw32-strip \
  --disable-autodetect --disable-network --disable-doc --disable-debug \
  --disable-ffplay --disable-avdevice --disable-x86asm \
  --disable-shared --enable-static --extra-ldflags=-static \
  --disable-everything --enable-ffmpeg --enable-ffprobe \
  --enable-protocol=file,pipe \
  --enable-demuxer=hls,mpegts,mov,aac,concat,matroska \
  --enable-muxer=mpegts,mp4,mov,matroska \
  --enable-parser=h264,hevc,aac,ac3,mp3,opus,vorbis,vp8,vp9,av1,mpegvideo,mpeg4video \
  --enable-decoder=h264,hevc,aac,ac3,mp3,opus,vorbis,vp8,vp9,av1,mpeg2video,mpeg4,flac,alac \
  --enable-bsf=aac_adtstoasc,h264_mp4toannexb,hevc_mp4toannexb,extract_extradata,filter_units,remove_extra \
  --enable-filter=anull,null,format,aformat,aresample \
  --enable-swresample --enable-swscale
make -j8
mkdir -p "$prefix/bin"
cp ffmpeg.exe ffprobe.exe "$prefix/bin/"
