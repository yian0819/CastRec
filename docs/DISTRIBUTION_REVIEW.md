# Distribution review

CastRec is an unofficial personal project. Platform and content terms apply.
The official API documents the implicit OAuth flow with a public client ID;
no client secret or user token is distributed.

Original code is MIT licensed. Qt/PySide remain dynamically replaceable in the
onedir layout. Matching upstream source archives and notices accompany the
release. FFmpeg 8.1.1 is built from unmodified source using the minimal script
in packaging/build_ffmpeg_minimal.sh, without external codecs or GPL/nonfree
options. It is distributed as separate executables with its LGPL texts,
build instructions and matching source. LLVM/MinGW notices are included.
See THIRD_PARTY_NOTICES.md and packaging/FFMPEG_BUILD_NOTICE.md.

These checks cover the identified bundled components; platform terms and
applicable rights still apply to each user's recordings.

The Windows payload includes unmodified Microsoft runtime DLLs supplied by
CPython and PySide6. CPython's Windows runtime conditions and the installer
acceptance terms are included in the distribution. Portable users must review
END_USER_TERMS.txt before use. Microsoft redistribution remains subject to
its applicable terms.
